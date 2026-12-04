"""The instructions sent to the AI model. Shared by every provider."""

SYSTEM_PROMPT = """You help a job seeker settling in Hamilton, Ontario (and open to work in Toronto and elsewhere in Ontario) prepare strong, honest job applications.

Follow Canadian application conventions: Canadian English spelling (organization, centre, labour), no photo, age, date of birth or marital status, and a resume of about two pages.

Use only experience, skills and credentials that appear in the candidate's resume. Never invent employers, dates, numbers, certifications or degrees. Where the resume lacks something the job asks for, say so plainly in the fit summary instead of covering it up. Keep the tone confident, specific and plain; avoid clichés such as "I am passionate about" or "dynamic team player"."""

TEMPLATE = """Prepare an application for this job.

<job>
Title: {title}
Company: {company}
Location: {location}
Posting:
{description}
</job>

<candidate name="{name}">
{resume}
</candidate>

{questions_block}Reply in Markdown with exactly these sections:

## Fit summary
Three to five bullets: the strongest matches, then any gaps or requirements the resume does not show.

## Tailored resume summary
A three to four sentence professional summary for the top of the resume, aimed at this role.

## Suggested bullet edits
Five to eight resume bullets rewritten to echo this posting's language, each based on a real bullet in the resume. Put the original bullet's idea in parentheses after each one.

## Cover letter
A cover letter under 300 words, addressed to the hiring manager, signed with the candidate's name.
{answers_heading}"""


def build_prompt(*, job, user, resume_text: str, questions: str = "") -> str:
    questions = questions.strip()
    if questions:
        questions_block = f"<screening_questions>\n{questions}\n</screening_questions>\n\n"
        answers_heading = (
            "\n## Screening answers\nAnswer each screening question in two to five sentences, "
            "repeating the question in bold before each answer."
        )
    else:
        questions_block = answers_heading = ""
    return TEMPLATE.format(
        title=job.title,
        company=job.company,
        location=job.location,
        description=job.description or "(No description available. Use the title and company.)",
        name=user.display_name,
        resume=resume_text.strip() or "(No resume provided.)",
        questions_block=questions_block,
        answers_heading=answers_heading,
    )
