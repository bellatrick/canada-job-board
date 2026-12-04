"""Public company job boards: Greenhouse, Lever and Ashby.

These need no API key. Each company is listed in app/companies.json.
Only jobs in the Greater Toronto Area or remote in Canada are kept.
"""

from datetime import datetime, timezone

import httpx

from .base import RawJob, is_gta, is_remote_canada, parse_iso, parse_salary, strip_html


def _keep(job: RawJob) -> bool:
    return is_gta(job.location) or is_remote_canada(job.location, job.remote)


async def fetch_greenhouse(client: httpx.AsyncClient, slug: str, name: str) -> list[RawJob]:
    r = await client.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs", params={"content": "true"})
    r.raise_for_status()
    jobs = []
    for j in r.json().get("jobs", []):
        location = (j.get("location") or {}).get("name", "")
        description = strip_html(j.get("content"))
        smin, smax = parse_salary(description)
        job = RawJob(
            source="greenhouse",
            external_id=str(j["id"]),
            title=j.get("title", "").strip(),
            company=j.get("company_name") or name,
            location=location,
            url=j.get("absolute_url", ""),
            description=description,
            remote="remote" in location.lower(),
            salary_min=smin,
            salary_max=smax,
            posted_at=parse_iso(j.get("first_published") or j.get("updated_at")),
        )
        if _keep(job):
            jobs.append(job)
    return jobs


async def fetch_lever(client: httpx.AsyncClient, slug: str, name: str) -> list[RawJob]:
    r = await client.get(f"https://api.lever.co/v0/postings/{slug}", params={"mode": "json"})
    r.raise_for_status()
    jobs = []
    for j in r.json():
        cats = j.get("categories") or {}
        locations = cats.get("allLocations") or [cats.get("location", "")]
        location = "; ".join(loc for loc in locations if loc)
        parts = [j.get("descriptionPlain", "")]
        for section in j.get("lists") or []:
            parts.append(section.get("text", ""))
            parts.append(strip_html(section.get("content", "")))
        parts.append(j.get("additionalPlain", ""))
        description = "\n\n".join(p for p in parts if p).strip()
        sr = j.get("salaryRange") or {}
        smin, smax = sr.get("min"), sr.get("max")
        if not smin:
            smin, smax = parse_salary(description)
        created = j.get("createdAt")
        job = RawJob(
            source="lever",
            external_id=j["id"],
            title=j.get("text", "").strip(),
            company=name,
            location=location,
            url=j.get("hostedUrl", ""),
            description=description,
            remote=j.get("workplaceType") == "remote",
            salary_min=int(smin) if smin else None,
            salary_max=int(smax) if smax else None,
            posted_at=datetime.fromtimestamp(created / 1000, tz=timezone.utc).replace(tzinfo=None) if created else None,
        )
        # Lever gives a country code; use it for remote jobs with a vague location.
        if j.get("country") == "CA" and job.remote and "canada" not in location.lower():
            job.location = f"{location} (Canada)".strip()
        if _keep(job):
            jobs.append(job)
    return jobs


async def fetch_ashby(client: httpx.AsyncClient, slug: str, name: str) -> list[RawJob]:
    r = await client.get(
        f"https://api.ashbyhq.com/posting-api/job-board/{slug}",
        params={"includeCompensation": "true"},
    )
    r.raise_for_status()
    jobs = []
    for j in r.json().get("jobs", []):
        if j.get("isListed") is False:
            continue
        locations = [j.get("location", "")]
        for sec in j.get("secondaryLocations") or []:
            locations.append(sec.get("location", ""))
        address = ((j.get("address") or {}).get("postalAddress") or {})
        country = address.get("addressCountry", "")
        location = "; ".join(loc for loc in locations if loc)
        if country and country.lower() not in location.lower():
            location = f"{location} ({country})"
        description = j.get("descriptionPlain") or strip_html(j.get("descriptionHtml"))
        comp = (j.get("compensation") or {}).get("compensationTierSummary") or ""
        smin, smax = parse_salary(comp.replace("CA$", "$")) if comp else parse_salary(description)
        job = RawJob(
            source="ashby",
            external_id=j["id"],
            title=j.get("title", "").strip(),
            company=name,
            location=location,
            url=j.get("jobUrl", ""),
            description=description,
            remote=bool(j.get("isRemote")),
            salary_min=smin,
            salary_max=smax,
            salary_text=comp,
            posted_at=parse_iso(j.get("publishedAt")),
        )
        if _keep(job):
            jobs.append(job)
    return jobs


FETCHERS = {"greenhouse": fetch_greenhouse, "lever": fetch_lever, "ashby": fetch_ashby}
