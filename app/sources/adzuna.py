"""Adzuna job search API (covers most Canadian job boards and employers).

Free key: https://developer.adzuna.com. Without a key this source is skipped.
Note: Adzuna only returns a short snippet of each description.
"""

import httpx

from .. import config
from .base import RawJob, parse_iso

API = "https://api.adzuna.com/v1/api/jobs/ca/search/{page}"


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
    r = await client.get(API.format(page=1), params=params)
    r.raise_for_status()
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
            location=location,
            url=j.get("redirect_url", ""),
            description=description,
            remote="remote" in f"{title} {description}".lower(),
            salary_min=int(smin) if smin else None,
            salary_max=int(smax) if smax else None,
            posted_at=parse_iso(j.get("created")),
        ))
    return jobs
