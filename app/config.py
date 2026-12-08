"""Settings, read from environment variables (and a local .env file)."""

import os
import secrets
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent
ON_VERCEL = bool(os.getenv("VERCEL"))


def _database_url() -> str:
    url = os.getenv("DATABASE_URL") or os.getenv("POSTGRES_URL") or ""
    if not url:
        if ON_VERCEL:
            # Vercel's filesystem is temporary: data here is lost between requests.
            # Connect a Postgres database (see README) for real use.
            return "sqlite:////tmp/jobs.db"
        (BASE_DIR / "data").mkdir(exist_ok=True)
        return f"sqlite:///{BASE_DIR / 'data' / 'jobs.db'}"
    # SQLAlchemy needs an explicit driver name for psycopg 3.
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


DATABASE_URL = _database_url()
# With no SECRET_KEY set, use a random one: safe, but logins reset whenever the app restarts.
SECRET_KEY_SET = bool(os.getenv("SECRET_KEY"))
SECRET_KEY = os.getenv("SECRET_KEY") or secrets.token_urlsafe(32)
CRON_SECRET = os.getenv("CRON_SECRET", "")

ADZUNA_APP_ID = os.getenv("ADZUNA_APP_ID", "")
ADZUNA_APP_KEY = os.getenv("ADZUNA_APP_KEY", "")

# Optional: Hunter.io key for the "Find emails" button on Outreach company pages.
HUNTER_API_KEY = os.getenv("HUNTER_API_KEY", "")

# Jobs not seen in a fetch for this many days are treated as closed.
STALE_AFTER_DAYS = int(os.getenv("STALE_AFTER_DAYS", "10"))

# Where to look. Jobs are ranked by area: Hamilton first, then the Greater
# Toronto Area, then anywhere else in Ontario. Jobs outside Ontario are kept
# only when they are remote in Canada.

# Hamilton and the towns right next to it (first choice).
HAMILTON_PLACES = [
    "hamilton", "stoney creek", "ancaster", "dundas", "waterdown", "flamborough",
    "binbrook", "glanbrook", "mount hope", "grimsby", "burlington",
]

# Adzuna searches: around Hamilton, then all of Ontario.
ADZUNA_SEARCHES = [
    ("Hamilton, Ontario", 60),
    ("Ontario", 0),
]

# Rural Community Immigration Pilot (RCIP) communities that list accountants and
# auditors as a priority occupation. Jobs there are tagged, and Adzuna is searched
# around each one for the terms below (set RCIP_SEARCH_TERMS to change or empty to stop).
RCIP_COMMUNITIES = {
    "North Bay": ["north bay", "nipissing"],
    "Thunder Bay": ["thunder bay"],
    "Sault Ste. Marie": ["sault ste", "algoma"],
    "West Kootenay": ["kootenay", "castlegar", "nelson", "trail", "rossland"],
}
RCIP_OUTSIDE_ONTARIO = {"West Kootenay"}
RCIP_SEARCHES = [
    ("North Bay, Ontario", 50),
    ("Thunder Bay, Ontario", 50),
    ("Sault Ste. Marie, Ontario", 50),
    ("Castlegar, British Columbia", 50),
]
RCIP_SEARCH_TERMS = [t.strip() for t in os.getenv("RCIP_SEARCH_TERMS", "Accountant,Auditor").split(",") if t.strip()]

# Greater Toronto Area place names (second choice: a train ride from Hamilton).
GTA_PLACES = [
    "toronto", "gta", "mississauga", "brampton", "markham", "vaughan",
    "richmond hill", "oakville", "milton", "pickering", "ajax",
    "whitby", "oshawa", "newmarket", "aurora", "scarborough", "north york",
    "etobicoke", "concord", "woodbridge", "thornhill", "stouffville",
    "caledon", "halton hills", "georgetown", "king city", "east gwillimbury",
]

# Other Ontario cities, used when a posting names a city but not the province.
ONTARIO_PLACES = [
    "ottawa", "kitchener", "waterloo", "cambridge", "guelph", "london", "brantford",
    "st. catharines", "st catharines", "niagara", "welland", "barrie", "kingston",
    "windsor", "peterborough", "sudbury", "thunder bay", "sarnia", "belleville",
    "orillia", "woodstock", "stratford", "cornwall", "north bay", "sault ste",
]
