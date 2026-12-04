"""Optional AI drafting.

Turns on automatically when ANTHROPIC_API_KEY or OPENAI_API_KEY is set.
Set AI_PROVIDER=claude or AI_PROVIDER=openai to choose when both are set.
With no key, the app works normally and the AI button is hidden.
"""

import os
from dataclasses import dataclass

from .prompts import SYSTEM_PROMPT, build_prompt


class AIError(Exception):
    """A readable error to show the user."""


@dataclass
class AIStatus:
    enabled: bool
    provider: str = ""
    model: str = ""


def status() -> AIStatus:
    choice = os.getenv("AI_PROVIDER", "").strip().lower()
    has_claude = bool(os.getenv("ANTHROPIC_API_KEY"))
    has_openai = bool(os.getenv("OPENAI_API_KEY"))
    if choice in ("claude", "anthropic") and has_claude or (not choice and has_claude):
        return AIStatus(True, "claude", os.getenv("CLAUDE_MODEL") or "claude-opus-5-5")
    if choice == "openai" and has_openai or (not choice and has_openai):
        return AIStatus(True, "openai", os.getenv("OPENAI_MODEL") or "gpt-5")
    return AIStatus(False)


def draft_application(*, job, user, resume_text: str, questions: str = "") -> tuple[str, AIStatus]:
    """Write a tailored application draft. Returns (markdown text, provider info)."""
    st = status()
    if not st.enabled:
        raise AIError("AI is off. Add ANTHROPIC_API_KEY or OPENAI_API_KEY to turn it on.")
    prompt = build_prompt(job=job, user=user, resume_text=resume_text, questions=questions)
    if st.provider == "claude":
        from .claude import generate
    else:
        from .openai_provider import generate
    return generate(SYSTEM_PROMPT, prompt, st.model), st
