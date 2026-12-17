from typing import Any
from langchain_google_genai import ChatGoogleGenerativeAI

try:
    from .effort import resolve_effort
except ImportError:
    from effort import resolve_effort

_LEGACY_GEMINI_THINKING_BUDGET = {
    "none": 0,
    "minimal": 512,
    "low": 2048,
    "medium": 8192,
    "high": 24576,
    "xhigh": 24576,
    "max": 24576,
}


def _legacy_gemini_thinking_budget(effective: str | None) -> int | None:
    if effective is None:
        return None
    return _LEGACY_GEMINI_THINKING_BUDGET.get(effective, _LEGACY_GEMINI_THINKING_BUDGET["high"])


def create_gemini_model(
    model: str,
    credentials: dict[str, Any],
    temperature: float,
    timeout: int | None = None,
    max_retries: int = 3,
    reasoning_effort: str = "medium",
) -> ChatGoogleGenerativeAI:
    """Create a Google Gemini chat model. Legacy path (WORDLLMS_USE_LEGACY=1)."""
    kwargs: dict[str, Any] = {
        "model": model,
        "google_api_key": credentials["api_key"],
        "max_retries": max_retries,
    }
    if not (model.startswith(("gemini-3", "gemini-4")) and temperature == 1.0):
        kwargs["temperature"] = temperature
    if timeout is not None:
        kwargs["timeout"] = timeout
    resolved = resolve_effort("gemini", f"gemini/{model}", model, reasoning_effort)
    if model.startswith("gemini-2.5"):
        budget = _legacy_gemini_thinking_budget(resolved.effective)
        if budget is not None:
            kwargs["thinking_budget"] = budget
    elif resolved.effective is not None:
        kwargs["thinking_level"] = resolved.effective
    return ChatGoogleGenerativeAI(**kwargs)
