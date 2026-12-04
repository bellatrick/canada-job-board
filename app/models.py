"""Database tables."""

from datetime import datetime, timezone

from pydantic import NaiveDatetime

from sqlalchemy import Column, Text, UniqueConstraint
from sqlmodel import Field, SQLModel


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


DEFAULT_EXCLUDES = "Director\nVice President\nVP\nHead of\nChief\nIntern\nCo-op"

DEFAULT_COVER_LETTER = """Dear Hiring Manager,

I am writing to apply for the {title} position at {company}. My experience with {skills} aligns closely with what you are looking for, and I would welcome the chance to contribute to your team.

[Add one or two sentences about a specific achievement that matches this role.]

I am eligible to work in Canada and based in the Greater Toronto Area. Thank you for considering my application. I look forward to speaking with you.

Sincerely,
{name}"""


class User(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    username: str = Field(index=True, unique=True)
    display_name: str
    password_hash: str
    # Search profile (one per user)
    target_titles: str = Field(default="", sa_column=Column(Text))  # one per line
    keywords: str = Field(default="", sa_column=Column(Text))  # one per line
    exclude_keywords: str = Field(default=DEFAULT_EXCLUDES, sa_column=Column(Text))
    include_remote: bool = True
    min_salary: int | None = None
    min_score: int = 25
    cover_letter_template: str = Field(default=DEFAULT_COVER_LETTER, sa_column=Column(Text))
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class Resume(SQLModel, table=True):
    """A resume version, e.g. 'Audit' or 'Power Platform'."""

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    name: str
    match_keywords: str = ""  # comma-separated; used to suggest this resume for a job
    content: str = Field(default="", sa_column=Column(Text))
    filename: str = ""
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class Job(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("source", "external_id"),)

    id: int | None = Field(default=None, primary_key=True)
    source: str  # adzuna | greenhouse | lever | ashby
    external_id: str
    dedupe_key: str = Field(index=True)
    title: str
    company: str
    location: str = ""
    url: str
    description: str = Field(default="", sa_column=Column(Text))
    remote: bool = False
    salary_min: int | None = None
    salary_max: int | None = None
    salary_text: str = ""
    posted_at: NaiveDatetime | None = None
    first_seen_at: NaiveDatetime = Field(default_factory=utcnow)
    last_seen_at: NaiveDatetime = Field(default_factory=utcnow, index=True)


STATUSES = ["new", "saved", "applied", "interviewing", "offer", "rejected", "hidden"]


class UserJob(SQLModel, table=True):
    """One user's view of one job: match score, status, notes."""

    __table_args__ = (UniqueConstraint("user_id", "job_id"),)

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    job_id: int = Field(foreign_key="job.id", index=True)
    score: int = 0
    matched: str = ""  # comma-separated matched terms
    flags: str = ""  # comma-separated flag codes
    status: str = Field(default="new", index=True)
    notes: str = Field(default="", sa_column=Column(Text))
    applied_at: NaiveDatetime | None = None
    updated_at: NaiveDatetime = Field(default_factory=utcnow)


class Draft(SQLModel, table=True):
    """An AI-written application draft for a job."""

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    job_id: int = Field(foreign_key="job.id", index=True)
    resume_id: int | None = None
    provider: str
    model: str
    content: str = Field(default="", sa_column=Column(Text))
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class FetchRun(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    started_at: NaiveDatetime = Field(default_factory=utcnow)
    finished_at: NaiveDatetime | None = None
    summary: str = Field(default="", sa_column=Column(Text))
