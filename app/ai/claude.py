"""Claude provider, using the official Anthropic SDK. Reads ANTHROPIC_API_KEY."""

import anthropic

from . import AIError

# Models that support server-side refusal fallbacks (the API retries a declined
# request on another model inside the same call).
FALLBACK_MODELS = {
    "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5",
    "claude-fable-5-2", "claude-fable-5-1",
}


def generate(system: str, prompt: str, model: str) -> str:
    # Stay under Vercel's function time limit; one retry on transient errors.
    client = anthropic.Anthropic(timeout=240.0, max_retries=1)
    request = dict(
        model=model,
        max_tokens=16000,
        system=system,
        messages=[{"role": "user", "content": prompt}],
    )
    try:
        if model in FALLBACK_MODELS:
            response = client.beta.messages.create(
                **request,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        else:
            response = client.messages.create(**request)
    except anthropic.AuthenticationError:
        raise AIError("The Anthropic API key was rejected. Check ANTHROPIC_API_KEY.")
    except anthropic.PermissionDeniedError:
        raise AIError("This Anthropic API key isn't allowed to use that model.")
    except anthropic.NotFoundError:
        raise AIError(f"Claude model '{model}' was not found. Check CLAUDE_MODEL.")
    except anthropic.RateLimitError:
        raise AIError("Claude is rate limited right now, or the account is out of credits. Try again shortly.")
    except anthropic.APIStatusError as exc:
        raise AIError(f"Claude returned an error ({exc.status_code}): {exc.message}")
    except anthropic.APIConnectionError:
        raise AIError("Couldn't reach the Claude API. Check the connection and try again.")

    if response.stop_reason == "refusal":
        raise AIError("Claude declined to write this draft.")
    text = "".join(block.text for block in response.content if block.type == "text").strip()
    if not text:
        raise AIError("Claude returned an empty draft. Try again.")
    if response.stop_reason == "max_tokens":
        text += "\n\n[The draft was cut off at the length limit.]"
    return text
