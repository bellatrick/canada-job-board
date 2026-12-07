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

I am eligible to work in Canada and settling in Hamilton, Ontario. Thank you for considering my application. I look forward to speaking with you.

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


# ---------- Cold outreach ----------

OUTREACH_STATUSES = ["not_contacted", "emailed", "follow_up", "replied", "not_interested"]
COMPANY_GROUPS = ["microsoft", "accounting", "recruiter"]

DEFAULT_OUTREACH_SUBJECT = "{name}: Microsoft 365 and Power Platform skills, settling in Hamilton"

DEFAULT_OUTREACH_BODY = """Hello {contact},

I'm {name}, and I'm settling in Hamilton, Ontario. I've followed {company}'s work with {focus}, and I'd love to contribute to your team.

[Two or three sentences: what you have built or improved with Microsoft tools, with one concrete result.]

I'm eligible to work in Canada and can work on site in Hamilton or Toronto, or remotely. If you have a role now or expect one soon, could we have a short call? I'd be glad to send my resume.

Thank you for your time,
{name}"""

DEFAULT_ACCOUNTING_SUBJECT = "{name}: accountant settling in Hamilton, interested in {company}"

DEFAULT_ACCOUNTING_BODY = """Hello {contact},

I'm {name}, an accounting professional settling in Hamilton, Ontario. I'm reaching out because {company}'s work in {focus} matches my experience, and I'd value the chance to join your team.

[Two or three sentences: your accounting or audit experience, standards you know (IFRS, ASPE), tools you use, and one concrete result.]

I'm eligible to work in Canada [and working towards the CPA designation]. I can work in Hamilton, Burlington or Toronto. If you're hiring now or expect to soon, could we have a short call? I'd be glad to send my resume.

Thank you for your time,
{name}"""


class Company(SQLModel, table=True):
    """A company to approach directly, shared by both users."""

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(index=True, unique=True)
    category: str = Field(default="microsoft", index=True)  # one of COMPANY_GROUPS
    city: str = ""
    focus: str = ""
    website: str = ""
    email: str = ""  # a public address the company publishes itself
    email_source: str = ""  # the page where that address appears
    careers_url: str = ""
    notes: str = Field(default="", sa_column=Column(Text))
    added_by: int | None = None  # user id, or None for the built-in list
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class Outreach(SQLModel, table=True):
    """One user's contact with one company."""

    __table_args__ = (UniqueConstraint("user_id", "company_id"),)

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    company_id: int = Field(foreign_key="company.id", index=True)
    status: str = Field(default="not_contacted", index=True)
    contact_name: str = ""
    contact_email: str = ""  # overrides the company's public address
    notes: str = Field(default="", sa_column=Column(Text))
    last_emailed_at: NaiveDatetime | None = None
    updated_at: NaiveDatetime = Field(default_factory=utcnow)


class OutreachSettings(SQLModel, table=True):
    """Per-user email template and optional Gmail sending details."""

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", unique=True)
    subject_template: str = DEFAULT_OUTREACH_SUBJECT
    body_template: str = Field(default=DEFAULT_OUTREACH_BODY, sa_column=Column(Text))
    gmail_address: str = ""
    gmail_app_password: str = ""  # encrypted with the app's SECRET_KEY, never shown


class EmailLookup(SQLModel, table=True):
    """Saved result of a Hunter.io domain search, so a repeat look doesn't spend another credit."""

    id: int | None = Field(default=None, primary_key=True)
    company_id: int = Field(foreign_key="company.id", unique=True)
    domain: str = ""
    pattern: str = ""
    total: int = 0
    results_json: str = Field(default="[]", sa_column=Column(Text))
    fetched_at: NaiveDatetime = Field(default_factory=utcnow)
