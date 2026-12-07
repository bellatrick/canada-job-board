from unittest.mock import patch

import pytest
from sqlmodel import Session, SQLModel, create_engine, select

from app import outreach as ox
from app.models import Company, OutreachSettings, User


def make_user():
    return User(id=1, username="a", display_name="Ada Obi", password_hash="x")


def make_company(**kw):
    defaults = dict(name="Acme Cloud", city="Hamilton, ON",
                    focus="Power Platform, Dynamics 365", email="hello@acme.ca")
    return Company(**(defaults | kw))


def test_fill_template():
    text = ox.fill_template("Hi {contact}, I'm {name}. {company} does {focus}.",
                            user=make_user(), company=make_company())
    assert text == "Hi Hiring Team, I'm Ada Obi. Acme Cloud does Power Platform."
    named = ox.fill_template("Hi {contact}", user=make_user(), company=make_company(), contact_name="Sam")
    assert named == "Hi Sam"


def test_company_area():
    assert ox.company_area(make_company(city="Burlington, ON")) == "hamilton"
    assert ox.company_area(make_company(city="Mississauga, ON")) == "gta"
    assert ox.company_area(make_company(city="Ottawa, ON")) == "elsewhere_ontario"


def test_email_validation():
    assert ox.is_valid_email("hello@acme.ca")
    assert not ox.is_valid_email("hello@acme")
    assert not ox.is_valid_email("a@b.ca, c@d.ca")
    assert not ox.is_valid_email("")


def test_gmail_link_encodes_everything():
    url = ox.gmail_compose_url("a@b.ca", "Hello & welcome", "Line 1\nLine 2")
    assert url.startswith("https://mail.google.com/mail/?view=cm&fs=1&to=a%40b.ca")
    assert "Hello%20%26%20welcome" in url and "Line%201%0ALine%202" in url


def test_secret_round_trip():
    token = ox.encrypt_secret("abcdabcdabcdabcd")
    assert "abcd" not in token
    assert ox.decrypt_secret(token) == "abcdabcdabcdabcd"
    assert ox.decrypt_secret("not-a-token") is None
    assert ox.normalize_app_password("abcd efgh ijkl mnop") == "abcdefghijklmnop"


def test_build_message_rejects_bad_input():
    with pytest.raises(ox.OutreachError):
        ox.build_message(sender="me@gmail.com", sender_name="Me", to="nope", subject="Hi", body="x")
    with pytest.raises(ox.OutreachError):
        ox.build_message(sender="me@gmail.com", sender_name="Me", to="a@b.ca", subject="Hi\nBcc: x@y.z", body="x")


def test_send_uses_gmail_with_stored_password():
    settings = OutreachSettings(user_id=1, gmail_address="me@gmail.com",
                                gmail_app_password=ox.encrypt_secret("abcdabcdabcdabcd"))
    with patch("app.outreach.smtplib.SMTP_SSL") as smtp_cls:
        smtp = smtp_cls.return_value.__enter__.return_value
        ox.send_via_gmail(settings, "Ada Obi", "hello@acme.ca", "Hello", "Body",
                          attachment=("resume.pdf", b"%PDF", "application/pdf"))
    smtp.login.assert_called_once_with("me@gmail.com", "abcdabcdabcdabcd")
    sent = smtp.send_message.call_args[0][0]
    assert sent["To"] == "hello@acme.ca" and sent["From"] == "Ada Obi <me@gmail.com>"
    assert [p.get_filename() for p in sent.iter_attachments()] == ["resume.pdf"]


def test_send_without_settings_explains():
    with pytest.raises(ox.OutreachError, match="app password"):
        ox.send_via_gmail(OutreachSettings(user_id=1), "Ada", "a@b.ca", "Hi", "Body")


def test_seed_is_idempotent_and_emails_are_valid():
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        first = ox.seed_companies(session)
        assert first == len(ox.load_partners())
        assert ox.seed_companies(session) == 0
        for company in session.exec(select(Company)):
            assert not company.email or ox.is_valid_email(company.email), company.name
            assert not company.email or company.email_source, f"{company.name} email needs a source"


def test_send_button_needs_a_readable_password():
    assert not ox.can_send(OutreachSettings(user_id=1))
    assert not ox.can_send(OutreachSettings(user_id=1, gmail_address="me@gmail.com"))
    assert not ox.can_send(OutreachSettings(user_id=1, gmail_address="me@gmail.com",
                                            gmail_app_password="unreadable-token"))
    assert ox.can_send(OutreachSettings(user_id=1, gmail_address="me@gmail.com",
                                        gmail_app_password=ox.encrypt_secret("abcdabcdabcdabcd")))


def test_user_group_and_accounting_template():
    from app.models import DEFAULT_ACCOUNTING_BODY, DEFAULT_OUTREACH_BODY
    accountant = User(id=2, username="b", display_name="Tunde", password_hash="x",
                      target_titles="Staff Accountant\nInternal Auditor", keywords="IFRS")
    dev = User(id=3, username="c", display_name="Ada", password_hash="x",
               target_titles="Power Platform Developer", keywords="Power Automate")
    assert ox.user_group(accountant) == "accounting"
    assert ox.user_group(dev) == "microsoft"
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(accountant)
        session.commit()
        # An untouched Microsoft template is switched to the accounting one.
        session.add(OutreachSettings(user_id=2))
        session.commit()
        assert ox.get_settings(session, accountant).body_template == DEFAULT_ACCOUNTING_BODY
        # An edited template is left alone.
        s = ox.get_settings(session, accountant)
        s.body_template = "My own words"
        session.add(s)
        session.commit()
        assert ox.get_settings(session, accountant).body_template == "My own words"
    assert DEFAULT_OUTREACH_BODY != DEFAULT_ACCOUNTING_BODY


def test_seed_sets_groups():
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        ox.seed_companies(session)
        groups = {c.category for c in session.exec(select(Company))}
    assert groups == {"microsoft", "accounting", "recruiter"}


def test_upgrade_adds_category_to_old_database(tmp_path):
    from sqlalchemy import inspect, text
    from app import db
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE company (id INTEGER PRIMARY KEY, name VARCHAR NOT NULL, city VARCHAR)"))
        conn.execute(text("INSERT INTO company (name, city) VALUES ('Old Co', 'Toronto, ON')"))
    db._upgrade(engine)
    assert "category" in {c["name"] for c in inspect(engine).get_columns("company")}
    with engine.connect() as conn:
        assert conn.execute(text("SELECT category FROM company")).scalar() == "microsoft"
    db._upgrade(engine)  # running it again is harmless


def test_seed_fills_new_details_without_overwriting():
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(Company(name="Engelen Information Solutions", city="Ontario", website=""))
        session.add(Company(name="Dynamics Square", city="Toronto, ON", website="https://mine.example"))
        session.commit()
        ox.seed_companies(session)
        engelen = session.exec(select(Company).where(Company.name == "Engelen Information Solutions")).one()
        square = session.exec(select(Company).where(Company.name == "Dynamics Square")).one()
    assert engelen.city == "Guelph, ON" and engelen.website == "https://www.engelen.ca"
    assert square.website == "https://mine.example" and square.city == "Toronto, ON"


SAMPLE_HUNTER = {
    "data": {
        "domain": "acme.ca", "pattern": "{first}.{last}",
        "emails": [
            {"value": "info@acme.ca", "type": "generic", "confidence": 90, "sources": [{"uri": "https://acme.ca/contact"}]},
            {"value": "jo.lee@acme.ca", "type": "personal", "confidence": 80, "first_name": "Jo", "last_name": "Lee",
             "position": "HR Manager", "department": "hr", "verification": {"status": "valid"},
             "sources": [{"uri": "https://acme.ca/team"}, {"uri": "https://news.example/acme"}]},
            {"value": "dev@acme.ca", "type": "personal", "confidence": 95, "department": "it", "sources": []},
        ],
    },
    "meta": {"results": 3},
}


def test_company_domain():
    assert ox.company_domain(make_company(website="https://www.RedBitDev.com/about")) == "redbitdev.com"
    assert ox.company_domain(make_company(website="acme.ca")) == "acme.ca"
    assert ox.company_domain(make_company(website="", careers_url="https://jobs.acme.ca/x")) == "jobs.acme.ca"
    assert ox.company_domain(make_company(website="")) == ""


def test_parse_domain_search_puts_hiring_contacts_first():
    rows, pattern, total = ox.parse_domain_search(SAMPLE_HUNTER)
    assert [r["email"] for r in rows] == ["jo.lee@acme.ca", "dev@acme.ca", "info@acme.ca"]
    jo = rows[0]
    assert jo["name"] == "Jo Lee" and jo["verified"] == "valid" and jo["source"] == "https://acme.ca/team"
    assert jo["source_count"] == 2 and pattern == "{first}.{last}" and total == 3


def test_hunter_errors_are_plain():
    import asyncio
    import httpx

    class FakeClient:
        def __init__(self, status): self.status = status
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def get(self, url, params=None, headers=None):
            return httpx.Response(self.status, json={"errors": [{"details": "nope"}]}, request=httpx.Request("GET", url))

    with pytest.raises(ox.OutreachError, match="key"):
        asyncio.run(ox.hunter_domain_search("acme.ca", api_key=""))
    for status, words in ((401, "didn't accept"), (429, "limit"), (400, "nope")):
        with patch("app.outreach.httpx.AsyncClient", lambda timeout: FakeClient(status)):
            with pytest.raises(ox.OutreachError, match=words):
                asyncio.run(ox.hunter_domain_search("acme.ca", api_key="k"))


def test_profile_can_change_display_name(tmp_path, monkeypatch):
    import importlib
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'n.db'}")
    monkeypatch.setenv("SECRET_KEY", "t")
    from app import config, db
    importlib.reload(config); importlib.reload(db)
    import app.main as main
    importlib.reload(main)
    from fastapi.testclient import TestClient
    from app.auth import hash_password
    db.init_db()
    with Session(db.engine) as s:
        s.add(User(username="partner", display_name="Partner Name", password_hash=hash_password("longpassword1")))
        s.commit()
    c = TestClient(main.app)
    c.post("/login", data={"username": "partner", "password": "longpassword1"})
    r = c.post("/profile", data={"display_name": "  Kolade  ", "min_score": "25"})
    assert "Kolade" in r.text and "Partner Name" not in r.text
