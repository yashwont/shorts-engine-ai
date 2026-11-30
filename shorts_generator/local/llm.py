"""Local LLM backend — OpenAI or Gemini, selected by LLM_PROVIDER."""
import time

from ..config import (
    GEMINI_FALLBACK_MODEL,
    GEMINI_MODEL,
    LLM_PROVIDER,
    OPENAI_MODEL,
    require_gemini_key,
    require_openai_key,
)

RETRY_DELAYS = (2, 5, 12, 30)  # seconds between attempts (5 attempts total)
PRIMARY_COOLDOWN_SECONDS = 300
_primary_down_until: dict = {}  # model -> unix time until which it's skipped
_TRANSIENT_MARKERS =("503", "429", "500", "UNAVAILABLE", "RESOURCE_EXHAUSTED",
                      "OVERLOADED", "TIMEOUT", "TIMED OUT", "CONNECTION")


def _is_transient(err: Exception) -> bool:
    code = getattr(err, "code", None) or getattr(err, "status_code", None)
    if code in (429, 500, 502, 503, 504):
        return True
    text = str(err).upper()
    return any(m in text for m in _TRANSIENT_MARKERS)


def _is_model_missing(err: Exception) -> bool:
    code = getattr(err, "code", None) or getattr(err, "status_code", None)
    return code == 404 or "NOT_FOUND" in str(err).upper()


def _with_retries(fn, label: str = "llm"):
    """Call fn(), retrying transient errors with backoff. Re-raises the last one."""
    for attempt, delay in enumerate((*RETRY_DELAYS, None), 1):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            if delay is None or not _is_transient(e):
                raise
            print(f"[llm] {label} transient error (attempt {attempt}): retrying in {delay}s", flush=True)
            time.sleep(delay)


def call_openai_llm(prompt: str) -> str:
    """OpenAI Chat Completions backend used by --mode local."""
    try:
        from openai import OpenAI  # type: ignore
    except ImportError as e:
        raise RuntimeError(
            "openai is required for --mode local. Install it with:\n"
            "    pip install -r requirements-local.txt"
        ) from e

    client = OpenAI(api_key=require_openai_key())
    response = client.chat.completions.create(
        model=OPENAI_MODEL,
        temperature=0.7,
        messages=[{"role": "user", "content": prompt}],
    )
    return response.choices[0].message.content or ""


def call_gemini_llm(prompt: str) -> str:
    """Gemini backend used by --mode local when LLM_PROVIDER=gemini."""
    try:
        from google import genai  # type: ignore
    except ImportError as e:
        raise RuntimeError(
            "google-genai is required for LLM_PROVIDER=gemini. Install it with:\n"
            "    pip install -r requirements-local.txt"
        ) from e

    client = genai.Client(api_key=require_gemini_key())

    def generate(model: str) -> str:
        response = client.models.generate_content(
            model=model,
            contents=prompt,
            config={
                "temperature": 0.2,
                "response_mime_type": "application/json",
                "max_output_tokens": 8192,
            },
        )
        return response.text or ""

    # Primary model first, then the fallback (if different and set).
    models = [GEMINI_MODEL]
    if GEMINI_FALLBACK_MODEL and GEMINI_FALLBACK_MODEL != GEMINI_MODEL:
        models.append(GEMINI_FALLBACK_MODEL)

    # If the primary just exhausted its retries, go straight to the fallback for a
    # while instead of burning ~50s of backoff on every call.
    if len(models) > 1 and time.time() < _primary_down_until.get(models[0], 0):
        models = models[1:]

    last_err: Exception | None = None
    for model in models:
        try:
            return _with_retries(lambda: generate(model), label=model)
        except Exception as e:  # noqa: BLE001
            if _is_transient(e) and len(models) > 1 and model == models[0]:
                _primary_down_until[model] = time.time() + PRIMARY_COOLDOWN_SECONDS
            # Overloaded or retired/unknown model: try the next one. Anything else is fatal.
            if not (_is_transient(e) or _is_model_missing(e)):
                raise
            if last_err is None or _is_transient(e):
                last_err = e  # keep the most informative error (the overload, not a 404)
            if model != models[-1]:
                print(f"[llm] {model} unavailable; falling back to {models[-1]}", flush=True)
    if last_err is None:
        raise RuntimeError("LLM request failed without a recorded exception")

    raise last_err


def call_local_llm(prompt: str) -> str:
    """Dispatch to the configured local LLM provider."""
    provider = (LLM_PROVIDER or "openai").strip().lower()
    if provider == "openai":
        return call_openai_llm(prompt)
    if provider == "gemini":
        return call_gemini_llm(prompt)
    raise RuntimeError(
        f"Unknown LLM_PROVIDER={provider!r}. Use 'openai' or 'gemini'."
    )
