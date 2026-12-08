"""The website: login, ranked matches, job details, tracking, profile."""

import json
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
from . import outreach as ox
from .models import (COMPANY_GROUPS, OUTREACH_STATUSES, STATUSES, Company, EmailLookup, Draft, FetchRun, Job, Outreach, Resume,
                     User, UserJob, utcnow)
from .pagination import Pager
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
OUTREACH_STATUS_LABELS = {
    "not_contacted": "Not contacted", "emailed": "Emailed", "follow_up": "Follow up",
    "replied": "Replied", "not_interested": "Not interested",
}
GROUP_LABELS = {"microsoft": "Microsoft partners", "accounting": "Accounting firms", "recruiter": "Recruiters"}
AREA_LABELS = {"hamilton": "Hamilton area", "gta": "Toronto area", "elsewhere_ontario": "Elsewhere in Ontario"}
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
              rcip: bool = False, page: int = 1, user: User = Depends(current_user), session: Session = Depends(get_session)):
    if tab not in TABS:
        tab = "matches"
    roles = lines(user.target_titles)
    if role not in roles:
        role = ""
    query = _tab_query(user, tab)
    if role:
        # "matched" starts with the target title the job's title matched best.
        query = query.where((UserJob.matched == role) | UserJob.matched.like(f"{role},%"))
    if rcip:
        query = query.where(UserJob.flags.like("%rcip%"))
    if q.strip():
        like = f"%{q.strip().lower()}%"
        query = query.where(func.lower(Job.title).like(like) | func.lower(Job.company).like(like))
    if sort == "date":
        query = query.order_by(Job.first_seen_at.desc(), UserJob.score.desc())
    else:
        query = query.order_by(UserJob.score.desc(), Job.first_seen_at.desc())
    total = session.exec(select(func.count()).select_from(query.order_by(None).subquery())).one()
    pager = Pager(page=page, total=total, path="/jobs",
                  params={"tab": tab, "q": q.strip(), "sort": sort if sort != "score" else "", "role": role, "rcip": "1" if rcip else ""})
    rows = session.exec(query.offset(pager.offset).limit(pager.per_page)).all()

    counts = {}
    for key in TABS:
        sub = _tab_query(user, key).subquery()
        counts[key] = session.exec(select(func.count()).select_from(sub)).one()
    last_run = session.exec(select(FetchRun).order_by(FetchRun.id.desc())).first()
    return render(
        request, "jobs.html", user,
        rows=[(uj, job, split(uj.matched), split(uj.flags)) for uj, job in rows],
        tab=tab, tabs=TABS, counts=counts, q=q, sort=sort, last_run=last_run,
        roles=roles, role=role, rcip=rcip, pager=pager,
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
                 cover_letter_template: str = Form(""), display_name: str = Form(""),
                 user: User = Depends(current_user), session: Session = Depends(get_session)):
    name = " ".join(display_name.split())[:60]
    if name:
        user.display_name = name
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


# ---------- Cold outreach ----------

def _get_outreach(session: Session, user: User, company_id: int) -> tuple[Outreach, Company]:
    company = session.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")
    row = session.exec(select(Outreach).where(Outreach.user_id == user.id,
                                              Outreach.company_id == company_id)).first()
    if not row:
        row = Outreach(user_id=user.id, company_id=company_id)
        session.add(row)
        session.commit()
        session.refresh(row)
    return row, company


@app.get("/outreach", response_class=HTMLResponse)
def outreach_page(request: Request, area: str = "", status: str = "", group: str = "", page: int = 1,
                  user: User = Depends(current_user), session: Session = Depends(get_session)):
    ox.seed_companies(session)
    if group not in GROUP_LABELS and group != "all":
        group = ox.user_group(user)
    mine = {o.company_id: o for o in session.exec(select(Outreach).where(Outreach.user_id == user.id))}
    rows = []
    for company in session.exec(select(Company).order_by(Company.name)):
        o = mine.get(company.id)
        st = o.status if o else "not_contacted"
        c_area = ox.company_area(company)
        if (area and c_area != area) or (status and st != status):
            continue
        if group != "all" and company.category != group:
            continue
        email = (o.contact_email if o and o.contact_email else company.email)
        rows.append((company, o, st, c_area, email))
    order = {"hamilton": 0, "gta": 1, "elsewhere_ontario": 2}
    rows.sort(key=lambda r: (order[r[3]], r[0].name.lower()))
    pager = Pager(page=page, total=len(rows), path="/outreach",
                  params={"group": group, "area": area, "status": status})
    return render(request, "outreach.html", user, rows=rows[pager.offset:pager.offset + pager.per_page],
                  pager=pager, area=area, status=status, group=group,
                  group_labels=GROUP_LABELS, area_labels=AREA_LABELS, outreach_labels=OUTREACH_STATUS_LABELS,
                  can_send=ox.can_send(ox.get_settings(session, user)))


@app.post("/outreach/companies")
def add_company(request: Request, name: str = Form(...), category: str = Form("microsoft"),
                city: str = Form(""), focus: str = Form(""),
                website: str = Form(""), email: str = Form(""), careers_url: str = Form(""),
                user: User = Depends(current_user), session: Session = Depends(get_session)):
    name = name.strip()
    email = email.strip()
    if not name:
        flash(request, "Give the company a name.", "error")
    elif email and not ox.is_valid_email(email):
        flash(request, "That email address doesn't look right.", "error")
    elif session.exec(select(Company).where(func.lower(Company.name) == name.lower())).first():
        flash(request, f"{name} is already on the list.", "error")
    else:
        company = Company(name=name, category=category if category in COMPANY_GROUPS else "microsoft",
                          city=city.strip(), focus=focus.strip(), website=website.strip(),
                          email=email, careers_url=careers_url.strip(), added_by=user.id,
                          notes=f"Added by {user.display_name}.")
        session.add(company)
        session.commit()
        flash(request, f"Added {name}.")
        return RedirectResponse(f"/outreach/{company.id}", status_code=303)
    return RedirectResponse("/outreach", status_code=303)


@app.get("/outreach/settings", response_class=HTMLResponse)
def outreach_settings_page(request: Request, user: User = Depends(current_user),
                           session: Session = Depends(get_session)):
    settings = ox.get_settings(session, user)
    password_ok = bool(settings.gmail_app_password) and ox.decrypt_secret(settings.gmail_app_password) is not None
    return render(request, "outreach_settings.html", user, settings=settings, password_ok=password_ok,
                  secret_key_set=config.SECRET_KEY_SET)


@app.post("/outreach/settings")
def save_outreach_settings(request: Request, subject_template: str = Form(""), body_template: str = Form(""),
                           gmail_address: str = Form(""), gmail_app_password: str = Form(""),
                           remove_password: bool = Form(False),
                           user: User = Depends(current_user), session: Session = Depends(get_session)):
    settings = ox.get_settings(session, user)
    if subject_template.strip():
        settings.subject_template = " ".join(subject_template.split())
    if body_template.strip():
        settings.body_template = body_template.strip()
    address = gmail_address.strip().lower()
    if address and not ox.is_valid_email(address):
        flash(request, "That Gmail address doesn't look right.", "error")
        return RedirectResponse("/outreach/settings", status_code=303)
    settings.gmail_address = address
    password = ox.normalize_app_password(gmail_app_password)
    if remove_password:
        settings.gmail_app_password = ""
    elif password:
        if len(password) != 16:
            flash(request, "A Gmail app password is 16 letters. Copy it again from your Google account.", "error")
            return RedirectResponse("/outreach/settings", status_code=303)
        settings.gmail_app_password = ox.encrypt_secret(password)
    session.add(settings)
    session.commit()
    flash(request, "Outreach settings saved.")
    return RedirectResponse("/outreach/settings", status_code=303)


@app.get("/outreach/{company_id}", response_class=HTMLResponse)
def outreach_company(request: Request, company_id: int, user: User = Depends(current_user),
                     session: Session = Depends(get_session)):
    row, company = _get_outreach(session, user, company_id)
    settings = ox.get_settings(session, user)
    to = row.contact_email or company.email
    subject = ox.fill_template(settings.subject_template, user=user, company=company, contact_name=row.contact_name)
    body = ox.fill_template(settings.body_template, user=user, company=company, contact_name=row.contact_name)
    lookup = session.exec(select(EmailLookup).where(EmailLookup.company_id == company.id)).first()
    found = json.loads(lookup.results_json) if lookup else []
    return render(request, "outreach_company.html", user, row=row, company=company, to=to,
                  lookup=lookup, found=found, domain=ox.company_domain(company),
                  hunter_ready=bool(config.HUNTER_API_KEY),
                  subject=subject, body=body, can_send=ox.can_send(settings),
                  area_label=AREA_LABELS[ox.company_area(company)],
                  group_label=GROUP_LABELS.get(company.category, ""),
                  statuses=OUTREACH_STATUSES, outreach_labels=OUTREACH_STATUS_LABELS)


@app.post("/outreach/{company_id}/details")
def save_outreach_details(request: Request, company_id: int, status: str = Form("not_contacted"),
                          contact_name: str = Form(""), contact_email: str = Form(""), notes: str = Form(""),
                          user: User = Depends(current_user), session: Session = Depends(get_session)):
    row, _ = _get_outreach(session, user, company_id)
    contact_email = contact_email.strip()
    if contact_email and not ox.is_valid_email(contact_email):
        flash(request, "That email address doesn't look right.", "error")
        return RedirectResponse(f"/outreach/{company_id}", status_code=303)
    if status in OUTREACH_STATUSES:
        row.status = status
    row.contact_name = contact_name.strip()
    row.contact_email = contact_email
    row.notes = notes
    row.updated_at = utcnow()
    session.add(row)
    session.commit()
    flash(request, "Saved.")
    return RedirectResponse(f"/outreach/{company_id}", status_code=303)


def _mark_emailed(session: Session, row: Outreach) -> None:
    row.status = "emailed"
    row.last_emailed_at = utcnow()
    row.updated_at = utcnow()
    session.add(row)
    session.commit()


@app.post("/outreach/{company_id}/mark-emailed")
def mark_emailed(request: Request, company_id: int, user: User = Depends(current_user),
                 session: Session = Depends(get_session)):
    row, company = _get_outreach(session, user, company_id)
    _mark_emailed(session, row)
    flash(request, f"Marked {company.name} as emailed.")
    return RedirectResponse(f"/outreach/{company_id}", status_code=303)


@app.post("/outreach/{company_id}/send")
async def send_outreach(request: Request, company_id: int, to: str = Form(...), subject: str = Form(...),
                        body: str = Form(...), attachment: UploadFile | None = File(None),
                        user: User = Depends(current_user), session: Session = Depends(get_session)):
    row, company = _get_outreach(session, user, company_id)
    settings = ox.get_settings(session, user)
    file = None
    if attachment and attachment.filename:
        data = await attachment.read(MAX_RESUME_BYTES + 1)
        if len(data) > MAX_RESUME_BYTES:
            flash(request, "The attachment is larger than 5 MB.", "error")
            return RedirectResponse(f"/outreach/{company_id}", status_code=303)
        file = (Path(attachment.filename).name, data, attachment.content_type or "application/octet-stream")
    try:
        ox.send_via_gmail(settings, user.display_name, to, subject, body, attachment=file)
    except ox.OutreachError as exc:
        flash(request, str(exc), "error")
        return RedirectResponse(f"/outreach/{company_id}", status_code=303)
    if to.strip().lower() != (company.email or "").lower():
        row.contact_email = to.strip()
    _mark_emailed(session, row)
    flash(request, f"Sent to {to.strip()} from {settings.gmail_address}. It's in your Gmail Sent folder.")
    return RedirectResponse(f"/outreach/{company_id}", status_code=303)


@app.post("/outreach/{company_id}/find-emails")
async def find_emails(request: Request, company_id: int, refresh: bool = Form(False),
                      user: User = Depends(current_user), session: Session = Depends(get_session)):
    _, company = _get_outreach(session, user, company_id)
    domain = ox.company_domain(company)
    back = RedirectResponse(f"/outreach/{company_id}#find-emails", status_code=303)
    lookup = session.exec(select(EmailLookup).where(EmailLookup.company_id == company.id)).first()
    if lookup and domain and lookup.domain == domain and not refresh:
        flash(request, "Showing the saved results (no Hunter credit used).")
        return back
    try:
        # No website on file: let Hunter look the company up by name.
        payload = await ox.hunter_domain_search(domain) if domain else \
            await ox.hunter_domain_search(company=company.name)
    except ox.OutreachError as exc:
        flash(request, str(exc), "error")
        return back
    if not domain:
        domain = ox.found_domain(payload)
        if not domain:
            flash(request, f"Hunter couldn't find a website for {company.name}. Add it below and try again.", "error")
            return back
        company.website = f"https://{domain}"
        session.add(company)
        flash_note = f" Hunter matched the website {domain} and saved it; check it's the right company."
    else:
        flash_note = ""
    rows, pattern, total = ox.parse_domain_search(payload)
    lookup = lookup or EmailLookup(company_id=company.id)
    lookup.domain, lookup.pattern, lookup.total = domain, pattern, total
    lookup.results_json = json.dumps(rows)
    lookup.fetched_at = utcnow()
    session.add(lookup)
    session.commit()
    flash(request, (f"Hunter found {total} email{'s' if total != 1 else ''} for {domain}."
                    if rows else f"Hunter has no emails for {domain}.") + flash_note)
    return back


@app.post("/outreach/{company_id}/use-email")
def use_found_email(request: Request, company_id: int, email: str = Form(...), name: str = Form(""),
                    source: str = Form(""), user: User = Depends(current_user),
                    session: Session = Depends(get_session)):
    row, company = _get_outreach(session, user, company_id)
    email = email.strip()
    if not ox.is_valid_email(email):
        flash(request, "That email address doesn't look right.", "error")
        return RedirectResponse(f"/outreach/{company_id}", status_code=303)
    row.contact_email = email
    if name.strip():
        row.contact_name = name.strip().split()[0]
    row.updated_at = utcnow()
    session.add(row)
    if not company.email:  # share it so the other person sees an address too
        company.email, company.email_source = email, source.strip()
        session.add(company)
    session.commit()
    flash(request, f"Using {email} for {company.name}.")
    return RedirectResponse(f"/outreach/{company_id}", status_code=303)


@app.post("/outreach/{company_id}/website")
def set_company_website(request: Request, company_id: int, website: str = Form(...),
                        user: User = Depends(current_user), session: Session = Depends(get_session)):
    _, company = _get_outreach(session, user, company_id)
    url = website.strip()
    if url and "://" not in url:
        url = "https://" + url
    probe = Company(name="", website=url)
    domain = ox.company_domain(probe)
    if not domain or "." not in domain or " " in url:
        flash(request, "That doesn't look like a website. Try something like redbitdev.com.", "error")
    else:
        company.website = url
        session.add(company)
        session.commit()
        flash(request, f"Saved the website. You can now find emails at {domain}.")
    return RedirectResponse(f"/outreach/{company_id}#find-emails", status_code=303)
