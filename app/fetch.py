"""Pull jobs from every source, save them, and score them for each user."""

import asyncio
import json
import logging
from datetime import timedelta
from pathlib import Path

import httpx
from sqlmodel import Session, select

from . import config
from .models import FetchRun, Job, User, UserJob, utcnow
from .scoring import lines, score_job
from .sources import adzuna
from .sources.base import RawJob, dedupe_key
from .sources.boards import FETCHERS

log = logging.getLogger(__name__)
COMPANIES_FILE = Path(__file__).parent / "companies.json"


def load_companies() -> list[dict]:
    return json.loads(COMPANIES_FILE.read_text())["companies"]


async def _collect(search_titles: list[str]) -> tuple[list[RawJob], list[str]]:
    results: list[RawJob] = []
    errors: list[str] = []
    sem = asyncio.Semaphore(8)
    adzuna_sem = asyncio.Semaphore(2)  # Adzuna rate-limits per key, so go gently

    async def run(label: str, coro, limit: asyncio.Semaphore = sem):
        async with limit:
            try:
                results.extend(await coro)
            except Exception as exc:  # one broken source shouldn't stop the rest
                detail = str(exc) if isinstance(exc, adzuna.AdzunaError) else exc.__class__.__name__
                errors.append(f"{label}: {detail}")
                log.warning("fetch failed for %s: %s", label, exc)

    headers = {"User-Agent": "canada-job-board/1.0 (personal job search)"}
    async with httpx.AsyncClient(timeout=25, headers=headers, follow_redirects=True) as client:
        tasks = [
            run(f"{c['source']}:{c['slug']}", FETCHERS[c["source"]](client, c["slug"], c["name"]))
            for c in load_companies()
        ]
        if adzuna.enabled():
            tasks += [
                run(f"adzuna:{t} ({where})", adzuna.search(client, t, where, km), adzuna_sem)
                for t in search_titles
                for where, km in config.ADZUNA_SEARCHES
            ]
            # Smaller job markets, so look back further than the default two weeks.
            tasks += [
                run(f"adzuna:{t} ({where})", adzuna.search(client, t, where, km, max_days_old=30), adzuna_sem)
                for t in config.RCIP_SEARCH_TERMS
                for where, km in config.RCIP_SEARCHES
            ]
        await asyncio.gather(*tasks)
    return results, errors


def save_jobs(session: Session, raw_jobs: list[RawJob]) -> tuple[int, int]:
    """Insert new jobs and refresh ones seen before. Returns (new, updated)."""
    now = utcnow()
    new = updated = 0
    seen_keys: set[str] = set()
    for raw in raw_jobs:
        key = dedupe_key(raw.title, raw.company)
        existing = session.exec(
            select(Job).where(Job.source == raw.source, Job.external_id == raw.external_id)
        ).first()
        if existing:
            existing.last_seen_at = now
            existing.description = raw.description or existing.description
            existing.salary_min = raw.salary_min or existing.salary_min
            existing.salary_max = raw.salary_max or existing.salary_max
            session.add(existing)
            updated += 1
            seen_keys.add(key)
            continue
        if key in seen_keys:
            continue
        # Same job already saved from another source: just mark it as still open.
        duplicate = session.exec(select(Job).where(Job.dedupe_key == key)).first()
        if duplicate:
            duplicate.last_seen_at = now
            session.add(duplicate)
            seen_keys.add(key)
            continue
        session.add(Job(
            source=raw.source, external_id=raw.external_id, dedupe_key=key,
            title=raw.title, company=raw.company, location=raw.location, url=raw.url,
            description=raw.description, remote=raw.remote,
            salary_min=raw.salary_min, salary_max=raw.salary_max,
            salary_text=raw.salary_text, posted_at=raw.posted_at,
            first_seen_at=now, last_seen_at=now,
        ))
        seen_keys.add(key)
        new += 1
    session.commit()
    return new, updated


def active_jobs_query():
    cutoff = utcnow() - timedelta(days=config.STALE_AFTER_DAYS)
    return select(Job).where(Job.last_seen_at >= cutoff)


def rescore_user(session: Session, user: User, only_new: bool = False) -> int:
    """Score active jobs for one user. Keeps each job's status and notes."""
    existing = {uj.job_id: uj for uj in session.exec(select(UserJob).where(UserJob.user_id == user.id))}
    count = 0
    for job in session.exec(active_jobs_query()):
        uj = existing.get(job.id)
        if uj and only_new:
            continue
        result = score_job(job, user)
        if not uj:
            uj = UserJob(user_id=user.id, job_id=job.id)
        uj.score = result.score
        uj.matched = ",".join(result.matched)
        uj.flags = ",".join(result.flags)
        session.add(uj)
        count += 1
    session.commit()
    return count


def run_fetch(session: Session) -> FetchRun:
    run = FetchRun()
    session.add(run)
    session.commit()

    users = list(session.exec(select(User)))
    titles = sorted({t for u in users for t in lines(u.target_titles)}, key=str.lower)
    raw_jobs, errors = asyncio.run(_collect(titles))
    new, updated = save_jobs(session, raw_jobs)
    for user in users:
        rescore_user(session, user, only_new=True)

    run.finished_at = utcnow()
    run.summary = f"{new} new, {updated} updated from {len(raw_jobs)} listings"
    if not adzuna.enabled():
        run.summary += " (Adzuna off: no API key)"
    if errors:
        run.summary += f". Failed: {', '.join(errors[:10])}"
    session.add(run)
    session.commit()
    session.refresh(run)
    return run
