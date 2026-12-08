"""Shared helpers for job sources."""

import html
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .. import config


@dataclass
class RawJob:
    source: str
    external_id: str
    title: str
    company: str
    location: str
    url: str
    description: str = ""
    remote: bool = False
    salary_min: int | None = None
    salary_max: int | None = None
    salary_text: str = ""
    posted_at: datetime | None = None
    extra: dict = field(default_factory=dict)


_TAG_RE = re.compile(r"<[^>]+>")
_BLOCK_RE = re.compile(r"</?(p|div|br|li|ul|ol|h[1-6]|tr)[^>]*>", re.I)
_SPACE_RE = re.compile(r"[ \t\xa0]+")
_NEWLINES_RE = re.compile(r"\n\s*\n+")


def strip_html(text: str | None) -> str:
    if not text:
        return ""
    text = html.unescape(text)  # Greenhouse double-escapes its HTML
    text = _BLOCK_RE.sub("\n", text)
    text = _TAG_RE.sub("", text)
    text = html.unescape(text)
    text = _SPACE_RE.sub(" ", text)
    return _NEWLINES_RE.sub("\n\n", text).strip()


def normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def dedupe_key(title: str, company: str) -> str:
    """Same title at the same company counts as one job across sources."""
    company = re.sub(r"\b(inc|ltd|llc|corp|corporation|limited|co)\b", "", normalize(company))
    return f"{normalize(company).strip()}|{normalize(title)}"


def _mentions(location: str, places: list[str]) -> bool:
    loc = location.lower()
    return any(re.search(rf"\b{re.escape(place)}\b", loc) for place in places)


def is_hamilton(location: str) -> bool:
    return _mentions(location, config.HAMILTON_PLACES)


def is_gta(location: str) -> bool:
    return _mentions(location, config.GTA_PLACES)


def rcip_community(location: str) -> str:
    """Name of the RCIP community a location is in, or ''."""
    for name, places in config.RCIP_COMMUNITIES.items():
        if _mentions(location, places):
            return name
    return ""


# "ON" only counts in capitals after a comma ("Ottawa, ON"), so the word "on" doesn't match.
_ON_RE = re.compile(r",\s*ON\b")


def is_ontario(location: str) -> bool:
    return (
        bool(re.search(r"\bontario\b", location, re.I))
        or bool(_ON_RE.search(location))
        or is_hamilton(location)
        or is_gta(location)
        or _mentions(location, config.ONTARIO_PLACES)
    )


_CANADA_RE = re.compile(r"\b(canada|canadian|ontario)\b", re.I)


def is_remote_canada(location: str, remote_flag: bool = False) -> bool:
    loc = location.lower()
    remote = remote_flag or "remote" in loc
    return remote and bool(_CANADA_RE.search(location))


_MONEY_RE = re.compile(r"\$\s?(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s?([kK])?")


def parse_salary(text: str) -> tuple[int | None, int | None]:
    """Find yearly salary amounts like '$70,000 - $85,000' or '$90K' in text."""
    values = []
    for number, k in _MONEY_RE.findall(text or ""):
        value = float(number.replace(",", ""))
        if k:
            value *= 1000
        if 20_000 <= value <= 500_000:
            values.append(int(value))
    if not values:
        return None, None
    return min(values), max(values)


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt
