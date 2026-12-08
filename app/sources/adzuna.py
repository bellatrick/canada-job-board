"""Adzuna job search API (covers most Canadian job boards and employers).

Free key: https://developer.adzuna.com. Without a key this source is skipped.
Note: Adzuna only returns a short snippet of each description.
"""

import asyncio

import httpx

from .. import config
from .base import RawJob, parse_iso

API = "https://api.adzuna.com/v1/api/jobs/ca/search/{page}"


# Adzuna limits how many requests a key can make per minute. On "too many requests" or a
# temporary server error, wait and try again a couple of times before giving up.
RETRY_STATUSES = {429, 500, 502, 503, 504}
RETRY_WAITS = (3, 8)


class AdzunaError(Exception):
    """An Adzuna request failed; the message says how, e.g. 'HTTP 429 (too many requests)'."""


async def _get_with_retry(client: httpx.AsyncClient, url: str, params: dict) -> httpx.Response:
    for attempt in range(len(RETRY_WAITS) + 1):
        r = await client.get(url, params=params)
        if r.status_code not in RETRY_STATUSES or attempt == len(RETRY_WAITS):
            break
        try:
            wait = min(float(r.headers.get("Retry-After", "")), 20)
        except ValueError:
            wait = RETRY_WAITS[attempt]
        await asyncio.sleep(wait)
    if r.status_code >= 400:
        reason = {429: "too many requests", 401: "check the Adzuna keys", 400: "bad request"}.get(r.status_code, "")
        raise AdzunaError(f"HTTP {r.status_code}" + (f" ({reason})" if reason else ""))
    return r


def enabled() -> bool:
    return bool(config.ADZUNA_APP_ID and config.ADZUNA_APP_KEY)


async def search(client: httpx.AsyncClient, what: str, where: str = "Hamilton, Ontario",
                 distance_km: int = 60, max_days_old: int = 14) -> list[RawJob]:
    params = {
        "app_id": config.ADZUNA_APP_ID,
        "app_key": config.ADZUNA_APP_KEY,
        "what_phrase": what,
        "where": where,
        "max_days_old": max_days_old,
        "results_per_page": 50,
        "sort_by": "date",
        "content-type": "application/json",
    }
    if distance_km:  # 0 means the whole place named in `where`, such as a province
        params["distance"] = distance_km
    r = await _get_with_retry(client, API.format(page=1), params)
    # Adzuna often names only the town and district ("Castlegar, Central Kootenay"),
    # so add the province from the search when the place is outside Ontario.
    province = where.split(",")[-1].strip() if "," in where and "ontario" not in where.lower() else ""
    jobs = []
    for j in r.json().get("results", []):
        smin, smax = j.get("salary_min"), j.get("salary_max")
        location = (j.get("location") or {}).get("display_name", "")
        title = j.get("title", "")
        description = j.get("description", "")
        jobs.append(RawJob(
            source="adzuna",
            external_id=str(j["id"]),
            title=title.strip(),
            company=(j.get("company") or {}).get("display_name", "Unknown"),
            location=f"{location}, {province}" if province and province.lower() not in location.lower() else location,
            url=j.get("redirect_url", ""),
            description=description,
            remote="remote" in f"{title} {description}".lower(),
            salary_min=int(smin) if smin else None,
            salary_max=int(smax) if smax else None,
            posted_at=parse_iso(j.get("created")),
        ))
    return jobs
