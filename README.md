# Canada Job Board

A private job board for two people job hunting in Ontario: Hamilton first, then Toronto and the rest of the province. It collects jobs from several sources every day, ranks them against each person's profile, and tracks applications. AI drafting is optional and turns on when you add an API key.

## What it does

- **Collects jobs** from Adzuna (most Canadian employers and job boards) and from public company boards (Greenhouse, Lever, Ashby). Adzuna is searched around Hamilton and across Ontario; company-board jobs are kept only if they are in Ontario or remote in Canada.
- **Ranks jobs** for each person by keyword match, from 0 to 100: target titles (up to 50), skills found in the posting (up to 40), location (up to 10: Hamilton area 10, Toronto area 8, elsewhere in Ontario 5).
- **Flags things to know** before applying: Canadian experience, CPA, French, security clearance, sponsorship, contract roles.
- **Tracks applications**: Matches, Saved, Applied, Interviewing, Closed, Hidden, with notes per job.
- **Suggests a resume version** for each job and fills in a cover letter starter from your template.
- **Cold outreach**: lists of Microsoft partners, accounting firms and recruiters in Ontario (Hamilton first) with public emails where they exist, a per-person tracker (not contacted, emailed, follow up, replied), an email template, and either "Open in Gmail" or one-click sending from your own Gmail.
- **Optional AI draft**: a fit summary, tailored resume summary, bullet edits, cover letter, and screening answers, written by Claude or OpenAI.

You always submit applications yourself. The site never applies for you.

## Run it on your computer

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
cp .env.example .env
```

Edit `.env` and set `SECRET_KEY`. Then add the two accounts and start the site:

```bash
.venv/bin/python -m app.cli add-user yourname "Your Name"
.venv/bin/python -m app.cli add-user partner "Partner Name"
.venv/bin/uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000, log in, fill in your Profile, then press **Fetch and update jobs**.

Run the tests with `.venv/bin/python -m pytest`.

## Settings

All settings are environment variables (in `.env` locally, in Project Settings on Vercel).

| Variable | Needed | What it does |
|---|---|---|
| `SECRET_KEY` | Yes | Signs login cookies. Use a long random string. |
| `DATABASE_URL` | On Vercel | Postgres connection string. Empty locally means a SQLite file in `data/`. |
| `CRON_SECRET` | On Vercel | Protects the daily fetch endpoint. |
| `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` | Recommended | Free key from https://developer.adzuna.com. Without it only company boards are searched. |
| `HUNTER_API_KEY` | Optional | Key from https://hunter.io. Adds a Find emails button to each Outreach company, listing emails Hunter found on the web with their sources. Each new search uses one Hunter credit; results are saved. |
| `ANTHROPIC_API_KEY` | Optional | Turns on AI drafting with Claude. |
| `OPENAI_API_KEY` | Optional | Turns on AI drafting with OpenAI. |
| `AI_PROVIDER` | Optional | `claude` or `openai`, if both keys are set. Claude is used by default. |
| `CLAUDE_MODEL` | Optional | Default `claude-opus-5-5`. Use `claude-sonnet-5-5` or `claude-haiku-5-5` for lower cost. |
| `OPENAI_MODEL` | Optional | Default `gpt-5`. Set it to a model your account has. |

## Deploy to Vercel

1. In Vercel, choose **Add New → Project** and import this GitHub repository. No build settings are needed.
2. Open the project's **Storage** tab and add a **Neon Postgres** database. This sets `DATABASE_URL` for you. Vercel cannot keep a SQLite file, so this step is required.
3. In **Settings → Environment Variables**, add `SECRET_KEY`, `CRON_SECRET`, the two Adzuna values, and optionally an AI key.
4. Redeploy so the variables take effect.
5. Create the two accounts from your computer, pointed at the live database:

```bash
DATABASE_URL="<the Neon connection string>" .venv/bin/python -m app.cli add-user yourname "Your Name"
```

`vercel.json` schedules a fetch every day at 11:00 UTC (early morning in Toronto) through Vercel Cron.

## Adding companies

Edit `app/companies.json`. Each entry needs the board type and the company's name in its board URL, for example `jobs.lever.co/<slug>` or `jobs.ashbyhq.com/<slug>`. Large employers that use Workday (banks, the Big Four) have no public feed; Adzuna covers those.

## Cold outreach

The **Outreach** page lists companies from `app/partners.json` in three groups (Microsoft partners, accounting firms, recruiters), plus any you add on the page. Each person sees the group that matches their profile first, and gets a matching starter email template. Only emails a company publishes itself are listed, each with the page it came from; companies without one point to their contact or careers page.

Each person can send in two ways:

- **Open in Gmail** opens a filled-in draft in Gmail (or your mail app). No setup.
- **Send from my Gmail** sends straight from the app. Each person adds their Gmail address and a Gmail app password under Outreach → Email settings (Google account → Security → 2-Step Verification → App passwords). The password is encrypted with `SECRET_KEY`, so set `SECRET_KEY` in Vercel first; if it changes, re-enter the app password.

Emails go one at a time, only when you click Send.

## Privacy

The repository is public, so nothing personal lives in it. Resumes are stored as text in the database, uploaded files are not kept, and `.env`, `data/` and `resumes/` are ignored by Git. There is no sign-up page: accounts are created only with the command above.

## Project layout

```
app/main.py          pages and routes (also the Vercel entry point)
app/models.py        database tables
app/fetch.py         collects, de-duplicates and scores jobs
app/scoring.py       keyword ranking and flags
app/outreach.py      cold outreach: company list, templates, Gmail sending
app/partners.json    Microsoft partners in Ontario for outreach
app/sources/         Adzuna and company-board fetchers
app/ai/              optional AI drafting (claude.py, openai_provider.py, prompts.py)
app/templates/       HTML pages
app/cli.py           add users, set passwords, run a fetch
vercel.json          Vercel settings (time limit, daily fetch)
```
