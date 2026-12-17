from typing import Any
from langchain_openai import ChatOpenAI

try:
    from .effort import resolve_effort
except ImportError:
    from effort import resolve_effort


def _needs_responses_api(model: str) -> bool:
    return model.startswith(("gpt-5.", "gpt-6"))


def create_openai_model(
    model: str,
    credentials: dict[str, Any],
    temperature: float,
    timeout: int | None = None,
    max_retries: int = 3,
    reasoning_effort: str = "medium",
) -> ChatOpenAI:
    """Create an OpenAI chat model. Legacy path (WORDLLMS_USE_LEGACY=1)."""
    api_key = credentials["api_key"]
    base_url = credentials.get("base_url")

    resolved = resolve_effort("openai", f"openai/{model}", model, reasoning_effort)
    kwargs: dict[str, Any] = {
        "model": model,
        "api_key": api_key,
        "max_retries": max_retries,
    }
    if resolved.effective is not None:
        kwargs["reasoning_effort"] = resolved.effective
    if not (resolved.effective not in (None, "none") and model.startswith(("gpt-5", "gpt-6", "o1", "o3", "o4"))):
        kwargs["temperature"] = temperature
    if timeout is not None:
        kwargs["timeout"] = timeout
    if base_url:
        kwargs["base_url"] = base_url
    elif _needs_responses_api(model):
        kwargs["use_responses_api"] = True

    return ChatOpenAI(**kwargs)
