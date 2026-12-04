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
SECRET_KEY = os.getenv("SECRET_KEY") or secrets.token_urlsafe(32)
CRON_SECRET = os.getenv("CRON_SECRET", "")

ADZUNA_APP_ID = os.getenv("ADZUNA_APP_ID", "")
ADZUNA_APP_KEY = os.getenv("ADZUNA_APP_KEY", "")

# Jobs not seen in a fetch for this many days are treated as closed.
STALE_AFTER_DAYS = int(os.getenv("STALE_AFTER_DAYS", "10"))

# Greater Toronto Area place names used to keep company-board jobs local.
GTA_PLACES = [
    "toronto", "gta", "mississauga", "brampton", "markham", "vaughan",
    "richmond hill", "oakville", "burlington", "milton", "pickering", "ajax",
    "whitby", "oshawa", "newmarket", "aurora", "scarborough", "north york",
    "etobicoke", "concord", "woodbridge", "thornhill", "stouffville",
    "caledon", "halton hills", "georgetown", "king city", "east gwillimbury",
]
