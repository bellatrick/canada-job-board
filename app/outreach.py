"""Cold outreach: the company list, email templates, Gmail links and sending.

Emails are only ever sent one at a time, when a user clicks Send.
"""

import base64
import hashlib
import json
import re
import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import quote, urlencode

from cryptography.fernet import Fernet, InvalidToken
from sqlmodel import Session, select

from . import config
from .models import (DEFAULT_ACCOUNTING_BODY, DEFAULT_ACCOUNTING_SUBJECT, DEFAULT_OUTREACH_BODY,
                     DEFAULT_OUTREACH_SUBJECT, Company, OutreachSettings, User)
from .sources.base import is_gta, is_hamilton

PARTNERS_FILE = Path(__file__).parent / "partners.json"
GMAIL_SMTP_HOST = "smtp.gmail.com"
GMAIL_SMTP_PORT = 465

_EMAIL_RE = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[A-Za-z]{2,}$")


class OutreachError(Exception):
    """A problem the user can fix, with a plain message."""


# ---------- Company list ----------

def load_partners() -> list[dict]:
    return json.loads(PARTNERS_FILE.read_text())["companies"]


_FILLABLE = ("website", "careers_url", "focus", "email", "email_source")


def seed_companies(session: Session) -> int:
    """Add built-in companies that aren't in the database yet, and fill in details the
    built-in list has gained since (empty fields only, so nothing a user typed is lost).
    Returns how many companies were added."""
    existing = {c.name.lower(): c for c in session.exec(select(Company))}
    added = 0
    changed = False
    for item in load_partners():
        current = existing.get(item["name"].lower())
        if current is not None:
            if current.added_by is None:
                for field in _FILLABLE:
                    if item.get(field) and not getattr(current, field):
                        setattr(current, field, item[field])
                        changed = True
                if item.get("city") and current.city in ("", "Ontario") and item["city"] != current.city:
                    current.city = item["city"]
                    changed = True
                if changed:
                    session.add(current)
            continue
        session.add(Company(**{k: item.get(k, "") for k in (
            "name", "city", "focus", "website", "email", "email_source", "careers_url", "notes")},
                            category=item.get("category") or "microsoft"))
        added += 1
    if added or changed:
        session.commit()
    return added


def company_area(company: Company) -> str:
    if is_hamilton(company.city):
        return "hamilton"
    if is_gta(company.city):
        return "gta"
    return "elsewhere_ontario"


def is_valid_email(address: str) -> bool:
    return bool(_EMAIL_RE.match((address or "").strip()))


# ---------- Templates ----------

def fill_template(template: str, *, user: User, company: Company, contact_name: str = "") -> str:
    focus = company.focus.split(",")[0].split("(")[0].strip() or "Microsoft solutions"
    values = {
        "name": user.display_name,
        "company": company.name,
        "focus": focus,
        "contact": contact_name.strip() or "Hiring Team",
    }
    out = template
    for key, value in values.items():
        out = out.replace("{" + key + "}", value)
    return out


_ACCOUNTING_RE = re.compile(r"\b(account\w*|audit\w*|cpa|ifrs|aspe|bookkeep\w*|tax|controller|finance|financial)\b", re.I)


def user_group(user: User) -> str:
    """Guess which company group suits a user from their search profile."""
    profile = f"{user.target_titles or ''}\n{user.keywords or ''}"
    return "accounting" if _ACCOUNTING_RE.search(profile) else "microsoft"


def default_templates(user: User) -> tuple[str, str]:
    if user_group(user) == "accounting":
        return DEFAULT_ACCOUNTING_SUBJECT, DEFAULT_ACCOUNTING_BODY
    return DEFAULT_OUTREACH_SUBJECT, DEFAULT_OUTREACH_BODY


def get_settings(session: Session, user: User) -> OutreachSettings:
    settings = session.exec(select(OutreachSettings).where(OutreachSettings.user_id == user.id)).first()
    subject, body = default_templates(user)
    if not settings:
        settings = OutreachSettings(user_id=user.id, subject_template=subject, body_template=body)
        session.add(settings)
        session.commit()
        session.refresh(settings)
    elif ((settings.subject_template, settings.body_template) == (DEFAULT_OUTREACH_SUBJECT, DEFAULT_OUTREACH_BODY)
          and subject != DEFAULT_OUTREACH_SUBJECT):
        # Still on the untouched Microsoft template, but the profile is accounting: switch to that default.
        settings.subject_template, settings.body_template = subject, body
        session.add(settings)
        session.commit()
    return settings


# ---------- Links that open a pre-filled draft ----------

def gmail_compose_url(to: str, subject: str, body: str) -> str:
    query = urlencode({"view": "cm", "fs": "1", "to": to, "su": subject, "body": body}, quote_via=quote)
    return f"https://mail.google.com/mail/?{query}"


def mailto_url(to: str, subject: str, body: str) -> str:
    return f"mailto:{quote(to, safe='@')}?subject={quote(subject)}&body={quote(body)}"


# ---------- App password storage ----------

def _fernet() -> Fernet:
    key = base64.urlsafe_b64encode(hashlib.sha256(f"gmail:{config.SECRET_KEY}".encode()).digest())
    return Fernet(key)


def encrypt_secret(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt_secret(token: str) -> str | None:
    """None when the token can't be read, for example after SECRET_KEY changed."""
    try:
        return _fernet().decrypt(token.encode()).decode()
    except (InvalidToken, ValueError):
        return None


def normalize_app_password(value: str) -> str:
    # Google shows app passwords as four groups of four letters, with spaces.
    return re.sub(r"\s+", "", value or "")


def can_send(settings: OutreachSettings) -> bool:
    """True only when a Gmail address is saved and its app password can still be read."""
    return bool(
        settings.gmail_address
        and settings.gmail_app_password
        and decrypt_secret(settings.gmail_app_password) is not None
    )


# ---------- Sending ----------

def build_message(*, sender: str, sender_name: str, to: str, subject: str, body: str) -> EmailMessage:
    if not is_valid_email(to):
        raise OutreachError("That email address doesn't look right.")
    if "\n" in subject or "\r" in subject:
        raise OutreachError("The subject must be a single line.")
    if not subject.strip() or not body.strip():
        raise OutreachError("Write a subject and a message first.")
    msg = EmailMessage()
    msg["From"] = f"{sender_name} <{sender}>" if sender_name else sender
    msg["To"] = to.strip()
    msg["Subject"] = subject.strip()
    msg.set_content(body)
    return msg


def send_via_gmail(settings: OutreachSettings, sender_name: str, to: str, subject: str, body: str,
                   attachment: tuple[str, bytes, str] | None = None) -> None:
    """Send one email through the user's own Gmail account. Raises OutreachError on failure."""
    if not can_send(settings):
        raise OutreachError("Add your Gmail address and app password on the Outreach settings page first.")
    password = decrypt_secret(settings.gmail_app_password)
    if not password:
        raise OutreachError("Your saved app password can no longer be read. Please enter it again in settings.")
    msg = build_message(sender=settings.gmail_address, sender_name=sender_name, to=to,
                        subject=subject, body=body)
    if attachment:
        filename, data, mime = attachment
        maintype, _, subtype = mime.partition("/")
        msg.add_attachment(data, maintype=maintype or "application",
                           subtype=subtype or "octet-stream", filename=filename)
    try:
        with smtplib.SMTP_SSL(GMAIL_SMTP_HOST, GMAIL_SMTP_PORT,
                              context=ssl.create_default_context(), timeout=20) as smtp:
            smtp.login(settings.gmail_address, password)
            smtp.send_message(msg)
    except smtplib.SMTPAuthenticationError:
        raise OutreachError(
            "Gmail refused the sign-in. Check the Gmail address and create a new app password "
            "(it needs 2-Step Verification turned on)."
        ) from None
    except (smtplib.SMTPException, OSError) as exc:
        raise OutreachError(f"The email could not be sent ({exc.__class__.__name__}). Try again in a minute.") from None
