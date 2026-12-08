from app.models import Job, Resume, User
from app.scoring import fill_cover_letter, score_job, suggest_resume, title_score
from app.sources.base import dedupe_key, is_gta, is_hamilton, is_ontario, is_remote_canada, parse_salary, strip_html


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
                    company="Acme", location="Hamilton, ON", url="https://example.com", description="")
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


def test_location_ranking_prefers_hamilton_then_toronto_then_ontario():
    def score(location, source="test"):
        return score_job(make_job(location=location, source=source), make_user())
    hamilton = score("Hamilton, ON")
    burlington = score("Burlington, Ontario")
    toronto = score("Toronto, ON")
    ottawa = score("Ottawa, ON")
    vancouver = score("Vancouver, BC")
    assert hamilton.score == burlington.score > toronto.score > ottawa.score > vancouver.score
    assert "hamilton" in hamilton.flags
    assert "gta" in toronto.flags
    assert "elsewhere_ontario" in ottawa.flags
    assert "outside_ontario" in vancouver.flags
    # Adzuna is only searched in Ontario, so a vague location still counts as Ontario.
    assert "elsewhere_ontario" in score("", source="adzuna").flags


def test_location_helpers():
    assert is_gta("Mississauga, Ontario")
    assert not is_gta("Vancouver, BC")
    assert is_hamilton("Stoney Creek, Ontario")
    assert not is_hamilton("Toronto, ON")
    assert is_ontario("Kitchener, ON")
    assert is_ontario("London, Ontario")
    assert is_ontario("Guelph")
    assert not is_ontario("Calgary, AB")
    assert not is_ontario("Remote - based on the East Coast")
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


def test_adzuna_retries_then_reports_status(monkeypatch):
    import asyncio
    import httpx
    from app.sources import adzuna

    monkeypatch.setattr(adzuna, "RETRY_WAITS", (0, 0))
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) < 3:
            return httpx.Response(429)
        return httpx.Response(200, json={"results": []})

    async def go(h):
        async with httpx.AsyncClient(transport=httpx.MockTransport(h)) as c:
            return await adzuna._get_with_retry(c, "https://api.adzuna.com/x", {})

    assert asyncio.run(go(handler)).status_code == 200 and len(calls) == 3
    try:
        asyncio.run(go(lambda r: httpx.Response(401)))
        raise AssertionError("should have raised")
    except adzuna.AdzunaError as exc:
        assert "HTTP 401" in str(exc)


def test_pager():
    from app.pagination import Pager
    p = Pager(page=6, total=300, path="/jobs", params={"tab": "matches", "q": ""})
    assert p.pages == 12 and p.offset == 125 and (p.first_item, p.last_item) == (126, 150)
    assert p.window() == [1, None, 5, 6, 7, None, 12]
    assert p.url(2) == "/jobs?tab=matches&page=2" and p.url(1) == "/jobs?tab=matches"
    assert Pager(page=99, total=10, path="/x").page == 1
    assert Pager(page=1, total=0, path="/x").window() == [1]
    assert Pager(page=1, total=84, path="/x").window() == [1, 2, 3, 4]


def test_rcip_communities_are_tagged():
    north_bay = score_job(make_job(source="adzuna", location="North Bay, Nipissing region"), make_user())
    assert "rcip" in north_bay.flags and "elsewhere_ontario" in north_bay.flags
    castlegar = score_job(make_job(source="adzuna", location="Castlegar, Central Kootenay, British Columbia"), make_user())
    assert "rcip" in castlegar.flags and "outside_ontario" in castlegar.flags
    assert "rcip" not in score_job(make_job(location="Toronto, ON"), make_user()).flags
