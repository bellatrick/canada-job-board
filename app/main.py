"""The website: login, ranked matches, job details, tracking, profile."""

import hmac
from datetime import timedelta
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func
from sqlmodel import Session, select
from starlette.middleware.sessions import SessionMiddleware

from . import ai, config
from .auth import LoginRequired, current_user, hash_password, verify_password
from .db import get_session
from .fetch import load_companies, rescore_user, run_fetch
from .models import STATUSES, Draft, FetchRun, Job, Resume, User, UserJob, utcnow
from .resume_text import ResumeError, extract_text
from .scoring import FLAG_LABELS, fill_cover_letter, lines, score_job, suggest_resume
from .sources import adzuna

app = FastAPI(title="Canada Job Board", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(
    SessionMiddleware,
    secret_key=config.SECRET_KEY,
    https_only=config.ON_VERCEL,
    same_site="lax",
    max_age=60 * 60 * 24 * 30,
)
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))

TABS = {
    "matches": ("Matches", ["new"]),
    "saved": ("Saved", ["saved"]),
    "applied": ("Applied", ["applied"]),
    "interviewing": ("Interviewing", ["interviewing"]),
    "closed": ("Closed", ["offer", "rejected"]),
    "hidden": ("Hidden", ["hidden"]),
}
STATUS_LABELS = {
    "new": "New", "saved": "Saved", "applied": "Applied", "interviewing": "Interviewing",
    "offer": "Offer", "rejected": "Rejected", "hidden": "Hidden",
}
MAX_RESUME_BYTES = 5 * 1024 * 1024
MIN_PASSWORD_LENGTH = 10


@app.exception_handler(LoginRequired)
async def login_required(request: Request, exc: LoginRequired):
    return RedirectResponse("/login", status_code=303)


def flash(request: Request, message: str, kind: str = "ok") -> None:
    request.session["flash"] = {"message": message, "kind": kind}


def render(request: Request, name: str, user: User | None = None, **context) -> HTMLResponse:
    context.update(
        user=user,
        flash=request.session.pop("flash", None),
        ai=ai.status(),
        flag_labels=FLAG_LABELS,
        status_labels=STATUS_LABELS,
    )
    return templates.TemplateResponse(request, name, context)


def split(csv: str) -> list[str]:
    return [part for part in (csv or "").split(",") if part]


# ---------- Login ----------

@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    return render(request, "login.html")


@app.post("/login")
def login(request: Request, username: str = Form(...), password: str = Form(...),
          session: Session = Depends(get_session)):
    user = session.exec(select(User).where(User.username == username.strip().lower())).first()
    if not user or not verify_password(password, user.password_hash):
        flash(request, "Wrong username or password.", "error")
        return RedirectResponse("/login", status_code=303)
    request.session["user_id"] = user.id
    return RedirectResponse("/jobs", status_code=303)


@app.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


@app.get("/")
def home():
    return RedirectResponse("/jobs", status_code=303)


@app.get("/healthz")
def healthz():
    return {"ok": True}


# ---------- Job lists ----------

def _tab_query(user: User, tab: str):
    statuses = TABS[tab][1]
    query = (
        select(UserJob, Job)
        .join(Job, Job.id == UserJob.job_id)
        .where(UserJob.user_id == user.id, UserJob.status.in_(statuses))
    )
    if tab == "matches":
        cutoff = utcnow() - timedelta(days=config.STALE_AFTER_DAYS)
        query = query.where(UserJob.score >= user.min_score, Job.last_seen_at >= cutoff)
    return query


@app.get("/jobs", response_class=HTMLResponse)
def jobs_page(request: Request, tab: str = "matches", q: str = "", sort: str = "score", role: str = "",
              user: User = Depends(current_user), session: Session = Depends(get_session)):
    if tab not in TABS:
        tab = "matches"
    roles = lines(user.target_titles)
    if role not in roles:
        role = ""
    query = _tab_query(user, tab)
    if role:
        # "matched" starts with the target title the job's title matched best.
        query = query.where((UserJob.matched == role) | UserJob.matched.like(f"{role},%"))
    if q.strip():
        like = f"%{q.strip().lower()}%"
        query = query.where(func.lower(Job.title).like(like) | func.lower(Job.company).like(like))
    if sort == "date":
        query = query.order_by(Job.first_seen_at.desc(), UserJob.score.desc())
    else:
        query = query.order_by(UserJob.score.desc(), Job.first_seen_at.desc())
    rows = session.exec(query.limit(200)).all()

    counts = {}
    for key in TABS:
        sub = _tab_query(user, key).subquery()
        counts[key] = session.exec(select(func.count()).select_from(sub)).one()
    last_run = session.exec(select(FetchRun).order_by(FetchRun.id.desc())).first()
    return render(
        request, "jobs.html", user,
        rows=[(uj, job, split(uj.matched), split(uj.flags)) for uj, job in rows],
        tab=tab, tabs=TABS, counts=counts, q=q, sort=sort, last_run=last_run,
        roles=roles, role=role,
        has_profile=bool(user.target_titles.strip() or user.keywords.strip()),
    )


def _get_user_job(session: Session, user: User, job_id: int) -> tuple[UserJob, Job]:
    job = session.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    uj = session.exec(select(UserJob).where(UserJob.user_id == user.id, UserJob.job_id == job_id)).first()
    if not uj:
        result = score_job(job, user)
        uj = UserJob(user_id=user.id, job_id=job.id, score=result.score,
                     matched=",".join(result.matched), flags=",".join(result.flags))
        session.add(uj)
        session.commit()
        session.refresh(uj)
    return uj, job


@app.post("/jobs/{job_id}/status")
def set_status(request: Request, job_id: int, status: str = Form(...),
               user: User = Depends(current_user), session: Session = Depends(get_session)):
    if status not in STATUSES:
        raise HTTPException(status_code=400, detail="Unknown status")
    uj, _ = _get_user_job(session, user, job_id)
    uj.status = status
    uj.updated_at = utcnow()
    if status == "applied" and not uj.applied_at:
        uj.applied_at = utcnow()
    session.add(uj)
    session.commit()
    if request.headers.get("HX-Request"):
        return HTMLResponse("")  # the row leaves the current list
    flash(request, f"Marked as {STATUS_LABELS[status].lower()}.")
    return RedirectResponse(f"/jobs/{job_id}", status_code=303)


@app.get("/jobs/{job_id}", response_class=HTMLResponse)
def job_detail(request: Request, job_id: int, user: User = Depends(current_user),
               session: Session = Depends(get_session)):
    uj, job = _get_user_job(session, user, job_id)
    resumes = list(session.exec(select(Resume).where(Resume.user_id == user.id).order_by(Resume.name)))
    matched = split(uj.matched)
    drafts = list(session.exec(
        select(Draft).where(Draft.user_id == user.id, Draft.job_id == job_id).order_by(Draft.id.desc())
    ))
    return render(
        request, "job_detail.html", user,
        uj=uj, job=job, matched=matched, flags=split(uj.flags),
        resumes=resumes, suggested=suggest_resume(job, resumes),
        cover_letter=fill_cover_letter(user.cover_letter_template, job, user, matched),
        drafts=drafts, statuses=STATUSES,
    )


@app.post("/jobs/{job_id}/notes")
def save_notes(request: Request, job_id: int, notes: str = Form(""),
               user: User = Depends(current_user), session: Session = Depends(get_session)):
    uj, _ = _get_user_job(session, user, job_id)
    uj.notes = notes
    uj.updated_at = utcnow()
    session.add(uj)
    session.commit()
    flash(request, "Notes saved.")
    return RedirectResponse(f"/jobs/{job_id}", status_code=303)


@app.post("/jobs/{job_id}/draft", response_class=HTMLResponse)
def draft_with_ai(request: Request, job_id: int, resume_id: int | None = Form(None),
                  questions: str = Form(""), user: User = Depends(current_user),
                  session: Session = Depends(get_session)):
    """Optional AI step. Only reachable when an API key is configured."""
    _, job = _get_user_job(session, user, job_id)
    resume = session.get(Resume, resume_id) if resume_id else None
    if resume and resume.user_id != user.id:
        resume = None
    try:
        if not resume:
            raise ai.AIError("Add a resume on your Profile page first, so the draft is based on your real experience.")
        text, st = ai.draft_application(job=job, user=user, resume_text=resume.content, questions=questions)
    except ai.AIError as exc:
        return templates.TemplateResponse(request, "_draft.html", {"error": str(exc), "draft": None})
    draft = Draft(user_id=user.id, job_id=job.id, resume_id=resume.id,
                  provider=st.provider, model=st.model, content=text)
    session.add(draft)
    session.commit()
    session.refresh(draft)
    return templates.TemplateResponse(request, "_draft.html", {"error": None, "draft": draft})


# ---------- Profile and resumes ----------

@app.get("/profile", response_class=HTMLResponse)
def profile_page(request: Request, user: User = Depends(current_user),
                 session: Session = Depends(get_session)):
    resumes = list(session.exec(select(Resume).where(Resume.user_id == user.id).order_by(Resume.name)))
    return render(request, "profile.html", user, resumes=resumes,
                  companies=load_companies(), adzuna_on=adzuna.enabled())


@app.post("/profile")
def save_profile(request: Request, target_titles: str = Form(""), keywords: str = Form(""),
                 exclude_keywords: str = Form(""), include_remote: bool = Form(False),
                 min_salary: str = Form(""), min_score: int = Form(25),
                 cover_letter_template: str = Form(""),
                 user: User = Depends(current_user), session: Session = Depends(get_session)):
    user.target_titles = target_titles.strip()
    user.keywords = keywords.strip()
    user.exclude_keywords = exclude_keywords.strip()
    user.include_remote = include_remote
    digits = "".join(ch for ch in min_salary if ch.isdigit())
    user.min_salary = int(digits) if digits else None
    user.min_score = max(0, min(100, min_score))
    if cover_letter_template.strip():
        user.cover_letter_template = cover_letter_template.strip()
    session.add(user)
    session.commit()
    count = rescore_user(session, user)
    flash(request, f"Profile saved. Re-ranked {count} jobs.")
    return RedirectResponse("/profile", status_code=303)


@app.post("/resumes")
async def add_resume(request: Request, name: str = Form(...), match_keywords: str = Form(""),
                     content: str = Form(""), file: UploadFile | None = File(None),
                     user: User = Depends(current_user), session: Session = Depends(get_session)):
    filename = ""
    text = content.strip()
    if file and file.filename:
        data = await file.read(MAX_RESUME_BYTES + 1)
        if len(data) > MAX_RESUME_BYTES:
            flash(request, "That file is larger than 5 MB.", "error")
            return RedirectResponse("/profile#resumes", status_code=303)
        try:
            text = extract_text(file.filename, data)
        except ResumeError as exc:
            flash(request, str(exc), "error")
            return RedirectResponse("/profile#resumes", status_code=303)
        filename = file.filename
    if not text:
        flash(request, "Upload a file or paste your resume text.", "error")
        return RedirectResponse("/profile#resumes", status_code=303)
    session.add(Resume(user_id=user.id, name=name.strip() or "Resume",
                       match_keywords=match_keywords.strip(), content=text, filename=filename))
    session.commit()
    flash(request, "Resume added.")
    return RedirectResponse("/profile#resumes", status_code=303)


@app.post("/resumes/{resume_id}/delete")
def delete_resume(request: Request, resume_id: int, user: User = Depends(current_user),
                  session: Session = Depends(get_session)):
    resume = session.get(Resume, resume_id)
    if resume and resume.user_id == user.id:
        session.delete(resume)
        session.commit()
        flash(request, "Resume deleted.")
    return RedirectResponse("/profile#resumes", status_code=303)


@app.post("/password")
def change_password(request: Request, current_password: str = Form(...), new_password: str = Form(...),
                    confirm_password: str = Form(...), user: User = Depends(current_user),
                    session: Session = Depends(get_session)):
    if not verify_password(current_password, user.password_hash):
        flash(request, "Your current password is wrong.", "error")
    elif len(new_password) < MIN_PASSWORD_LENGTH:
        flash(request, f"The new password needs at least {MIN_PASSWORD_LENGTH} characters.", "error")
    elif new_password != confirm_password:
        flash(request, "The two new passwords don't match.", "error")
    else:
        user.password_hash = hash_password(new_password)
        session.add(user)
        session.commit()
        flash(request, "Password changed.")
    return RedirectResponse("/profile#password", status_code=303)


# ---------- Fetching ----------

@app.post("/fetch")
def fetch_now(request: Request, user: User = Depends(current_user),
              session: Session = Depends(get_session)):
    run = run_fetch(session)
    flash(request, f"Fetch finished: {run.summary}.")
    return RedirectResponse("/jobs", status_code=303)


@app.get("/api/cron/fetch")
def cron_fetch(request: Request, session: Session = Depends(get_session)):
    """Called once a day by Vercel Cron, which sends 'Authorization: Bearer <CRON_SECRET>'."""
    expected = f"Bearer {config.CRON_SECRET}"
    given = request.headers.get("authorization", "")
    if not config.CRON_SECRET or not hmac.compare_digest(given, expected):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    run = run_fetch(session)
    return {"ok": True, "summary": run.summary}
