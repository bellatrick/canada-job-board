from app.models import Job, Resume, User
from app.scoring import fill_cover_letter, score_job, suggest_resume, title_score
from app.sources.base import dedupe_key, is_gta, is_remote_canada, parse_salary, strip_html


def make_user(**kw):
    defaults = dict(
        username="t", display_name="Test User", password_hash="x",
        target_titles="Technical Writer\nStaff Accountant\nInternal Auditor",
        keywords="Power Automate\ninternal audit\nIFRS\ndocumentation",
        exclude_keywords="Director\nIntern",
    )
    return User(**(defaults | kw))


def make_job(**kw):
    defaults = dict(source="test", external_id="1", dedupe_key="k", title="Technical Writer",
                    company="Acme", location="Toronto, ON", url="https://example.com", description="")
    return Job(**(defaults | kw))


def test_exact_title_scores_high():
    result = score_job(make_job(description="You will own documentation for our API."), make_user())
    assert result.score >= 60
    assert "Technical Writer" in result.matched
    assert "documentation" in result.matched


def test_unrelated_job_scores_low():
    result = score_job(make_job(title="Line Cook", description="Prepare food."), make_user())
    assert result.score <= 15


def test_excluded_title_scores_zero():
    result = score_job(make_job(title="Director, Technical Writing"), make_user())
    assert result.score == 0


def test_exclude_matches_whole_words_only():
    # "Intern" must not hide "Internal Auditor".
    result = score_job(make_job(title="Internal Auditor"), make_user())
    assert result.score >= 60


def test_partial_title_overlap():
    assert title_score("Senior Technical Writer", "Technical Writer") == 1.0
    assert 0 < title_score("Writer, Technical Documentation", "Technical Writer") < 1.0
    assert title_score("Technical Support Representative", "Technical Writer") == 0
    assert title_score("Senior Platform Engineer", "Power Platform Developer") == 0
    assert 0 < title_score("Power Platform Consultant", "Power Platform Developer") < 1.0
    assert 0 < title_score("Senior Accountant", "Staff Accountant") < 1.0
    assert title_score("Line Cook", "Technical Writer") == 0


def test_flags():
    job = make_job(description="CPA required. Canadian experience is an asset. Hybrid. "
                               "Must be legally eligible to work in Canada.")
    flags = score_job(job, make_user()).flags
    assert {"cpa", "canadian_experience", "hybrid", "no_sponsorship"} <= set(flags)


def test_salary_below_minimum_is_flagged():
    job = make_job(salary_min=40000, salary_max=45000)
    result = score_job(job, make_user(min_salary=60000))
    assert "below_salary" in result.flags


def test_outside_gta_gets_no_location_points():
    inside = score_job(make_job(), make_user()).score
    outside = score_job(make_job(location="Vancouver, BC"), make_user()).score
    assert outside < inside


def test_location_helpers():
    assert is_gta("Mississauga, Ontario")
    assert not is_gta("Vancouver, BC")
    assert is_remote_canada("Remote (Canada)")
    assert not is_remote_canada("Remote - US")
    assert not is_remote_canada("Remote - CA")  # California, not Canada


def test_parse_salary():
    assert parse_salary("Salary: $70,000 - $85,000 per year") == (70000, 85000)
    assert parse_salary("CA$118.4K – CA$148K".replace("CA$", "$")) == (118400, 148000)
    assert parse_salary("$25 gift card") == (None, None)


def test_strip_html_handles_double_escaping():
    assert strip_html("&lt;p&gt;Hello &amp;amp; welcome&lt;/p&gt;") == "Hello & welcome"


def test_dedupe_key_ignores_company_suffix():
    assert dedupe_key("Staff Accountant", "Acme Inc.") == dedupe_key("staff accountant", "ACME")


def test_suggest_resume():
    audit = Resume(user_id=1, name="Audit", match_keywords="audit, SOX")
    writer = Resume(user_id=1, name="Writing", match_keywords="documentation, writer")
    job = make_job(title="Internal Auditor", description="SOX testing")
    assert suggest_resume(job, [writer, audit]).name == "Audit"
    assert suggest_resume(job, []) is None


def test_cover_letter_fill():
    text = fill_cover_letter("{title} at {company}: {skills}. {name}", make_job(), make_user(),
                             ["Technical Writer", "documentation", "IFRS"])
    assert text == "Technical Writer at Acme: documentation and IFRS. Test User"


def test_unrelated_title_with_few_keywords_stays_below_cutoff():
    job = make_job(title="Software Engineer, Cloud", description="Write documentation. Uses IFRS data.")
    user = make_user()
    assert score_job(job, user).score < user.min_score


def test_unrelated_title_with_many_keywords_is_shown():
    job = make_job(title="Business Systems Analyst",
                   description="Build Power Automate flows, support internal audit, write documentation.")
    user = make_user()
    assert score_job(job, user).score >= user.min_score


def test_partial_title_match_needs_a_keyword():
    user = make_user(target_titles="Documentation Specialist", keywords="technical writing\nuser guides")
    plain = make_job(title="Manager, Credit Documentation", description="Review loan files.", location="Toronto, ON")
    assert score_job(plain, user).score < user.min_score
    backed = make_job(title="Manager, Product Documentation", description="Own our user guides.", location="Toronto, ON")
    assert score_job(backed, user).score >= user.min_score
