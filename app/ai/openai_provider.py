"""OpenAI provider, using the official OpenAI SDK. Reads OPENAI_API_KEY.

Set OPENAI_MODEL to the model you want (a general writing model works best
for cover letters; coding models such as Codex are a poor fit).
"""

import openai

from . import AIError


def generate(system: str, prompt: str, model: str) -> str:
    client = openai.OpenAI(timeout=240.0, max_retries=1)
    try:
        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
        )
    except openai.AuthenticationError:
        raise AIError("The OpenAI API key was rejected. Check OPENAI_API_KEY.")
    except openai.PermissionDeniedError:
        raise AIError("This OpenAI API key isn't allowed to use that model.")
    except openai.NotFoundError:
        raise AIError(f"OpenAI model '{model}' was not found. Check OPENAI_MODEL.")
    except openai.RateLimitError:
        raise AIError("OpenAI is rate limited right now, or the account is out of credits. Try again shortly.")
    except openai.APIStatusError as exc:
        raise AIError(f"OpenAI returned an error ({exc.status_code}).")
    except openai.APIConnectionError:
        raise AIError("Couldn't reach the OpenAI API. Check the connection and try again.")

    choice = response.choices[0]
    text = (choice.message.content or "").strip()
    if not text:
        raise AIError("OpenAI returned an empty draft. Try again.")
    if choice.finish_reason == "length":
        text += "\n\n[The draft was cut off at the length limit.]"
    return text
