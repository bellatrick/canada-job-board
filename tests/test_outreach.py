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
