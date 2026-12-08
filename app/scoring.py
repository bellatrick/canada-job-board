"""Keyword-based match scoring (no AI). Scores run from 0 to 100."""

import re
from dataclasses import dataclass, field

from . import config
from .models import Job, Resume, User
from .sources.base import is_gta, is_hamilton, is_ontario, is_remote_canada, normalize, rcip_community


# Things worth knowing before applying, found by phrase search.
FLAG_PATTERNS = {
    "canadian_experience": (r"canadian (work )?experience", "Asks for Canadian experience"),
    "cpa": (r"\bcpa\b|chartered professional accountant", "Mentions CPA"),
    "french": (r"\bbilingual\b|\bfrench\b", "French / bilingual"),
    "clearance": (r"security clearance|reliability status|secret clearance", "Security clearance"),
    "sponsorship": (r"visa sponsorship|sponsor(ship)? (is )?available|\blmia\b", "Mentions sponsorship / LMIA"),
    "no_sponsorship": (
        r"(not|unable to|cannot|won't|will not) (provide |offer )?(visa )?sponsor"
        r"|must be (legally )?(eligible|authorized) to work in canada",
        "Must already be eligible to work in Canada",
    ),
    "hybrid": (r"\bhybrid\b", "Hybrid"),
    "contract": (r"\bcontract\b|\btemporary\b|\bmaternity leave\b", "Contract / temporary"),
}
FLAG_LABELS = {code: label for code, (_, label) in FLAG_PATTERNS.items()} | {
    "remote": "Remote",
    "hamilton": "Hamilton area",
    "gta": "Toronto area",
    "elsewhere_ontario": "Elsewhere in Ontario",
    "outside_ontario": "Outside Ontario",
    "outside_gta": "Outside the GTA",  # older scores, before the Ontario-wide search
    "below_salary": "Below your minimum salary",
    "rcip": "RCIP community",
}


WEAK_MATCH_CAP = 20

LOCATION_POINTS = {"hamilton": 10, "gta": 8, "elsewhere_ontario": 5, "outside_ontario": 0, "remote": 0}


def location_area(job: Job, flags: list[str]) -> str:
    """Work out which area a job is in and add its tag to flags."""
    loc = job.location or ""
    if job.remote or is_remote_canada(loc, job.remote):
        area = "remote"
    elif is_hamilton(loc):
        area = "hamilton"
    elif is_gta(loc):
        area = "gta"
    elif rcip_community(loc) in config.RCIP_OUTSIDE_ONTARIO or re.search(r"british columbia|,\s*BC\b", loc):
        area = "outside_ontario"
    # Adzuna is only searched in Ontario, so a vague Adzuna location is still Ontario.
    elif is_ontario(loc) or job.source == "adzuna":
        area = "elsewhere_ontario"
    else:
        area = "outside_ontario"
    flags.append(area)
    if area != "remote" and rcip_community(loc):
        flags.append("rcip")
    return area


@dataclass
class Score:
    score: int
    matched: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)


def lines(text: str) -> list[str]:
    return [line.strip() for line in (text or "").replace(",", "\n").splitlines() if line.strip()]


def _contains(haystack: str, phrase: str) -> bool:
    phrase = normalize(phrase)
    return bool(phrase) and re.search(rf"\b{re.escape(phrase)}\b", haystack) is not None


# Words too common in job titles to count as a match on their own.
GENERIC_TITLE_WORDS = {
    "senior", "sr", "junior", "jr", "intermediate", "staff", "lead", "associate", "specialist",
    "developer", "analyst", "manager", "coordinator", "officer", "consultant", "engineer", "of", "and",
}


def title_score(job_title: str, target: str) -> float:
    """1.0 when the target title appears in the job title, partial for word overlap."""
    jt, tt = normalize(job_title), normalize(target)
    if not tt:
        return 0.0
    if _contains(jt, tt):
        return 1.0
    target_words = set(tt.split()) - GENERIC_TITLE_WORDS or set(tt.split())
    overlap = target_words & set(jt.split())
    share = len(overlap) / len(target_words)
    # Sharing only one word of a longer title ("Platform Engineer" vs "Power Platform
    # Developer") is not a match.
    if len(target_words) > 1 and share <= 0.5:
        return 0.0
    return 0.8 * share


def score_job(job: Job, user: User) -> Score:
    title_n = normalize(job.title)
    text_n = normalize(f"{job.title} {job.description}")
    raw_text = f"{job.title}\n{job.description}".lower()
    matched: list[str] = []
    flags: list[str] = []

    # Excluded words in the title hide the job entirely.
    for word in lines(user.exclude_keywords):
        if _contains(title_n, word):
            return Score(0, [], [f"excluded:{word}"])

    # Title match: up to 50 points.
    best_title, best_target = 0.0, ""
    for target in lines(user.target_titles):
        s = title_score(job.title, target)
        if s > best_title:
            best_title, best_target = s, target
    # Keywords anywhere in the posting: 5 points each, up to 40.
    kw_hits = [kw for kw in lines(user.keywords) if _contains(text_n, kw)]

    # A partial title match ("Credit Documentation" vs "Documentation Specialist")
    # only counts when the posting also mentions at least one skill.
    if best_title < 1.0 and not kw_hits:
        best_title = 0.0
    points = 50 * best_title
    if best_title >= 0.5:
        matched.append(best_target)
    matched.extend(kw_hits)
    points += min(40, 5 * len(kw_hits))

    # Location, up to 10 points: Hamilton area 10, Toronto area 8, elsewhere in
    # Ontario 5. Remote in Canada counts as 10 when the profile allows it.
    area = location_area(job, flags)
    if area == "remote":
        points += 10 if user.include_remote else 0
    else:
        points += LOCATION_POINTS[area]

    if user.min_salary and job.salary_max and job.salary_max < user.min_salary:
        flags.append("below_salary")
        points -= 15

    for code, (pattern, _) in FLAG_PATTERNS.items():
        if re.search(pattern, raw_text):
            flags.append(code)

    # A job whose title matches none of the target titles needs strong keyword
    # evidence (three or more skills) to be shown; otherwise it stays under the
    # default cut-off. This keeps unrelated roles out of the list.
    if best_title < 0.5 and len(kw_hits) < 3:
        points = min(points, WEAK_MATCH_CAP)

    return Score(max(0, min(100, round(points))), matched, flags)


def suggest_resume(job: Job, resumes: list[Resume]) -> Resume | None:
    """Pick the resume whose match keywords appear most in the job posting."""
    if not resumes:
        return None
    text_n = normalize(f"{job.title} {job.title} {job.description}")

    def hits(r: Resume) -> int:
        return sum(1 for kw in lines(r.match_keywords) if _contains(text_n, kw))

    best = max(resumes, key=hits)
    return best if hits(best) > 0 else resumes[0]


def fill_cover_letter(template: str, job: Job, user: User, matched: list[str]) -> str:
    skills = [m for m in matched if m.lower() not in job.title.lower()][:3] or ["this kind of work"]
    if len(skills) > 1:
        skills_text = ", ".join(skills[:-1]) + " and " + skills[-1]
    else:
        skills_text = skills[0]
    values = {"title": job.title, "company": job.company, "skills": skills_text, "name": user.display_name}
    out = template
    for key, value in values.items():
        out = out.replace("{" + key + "}", value)
    return out
