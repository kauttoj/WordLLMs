from typing import Any
from langchain_anthropic import ChatAnthropic

try:
    from .effort import resolve_effort, supports_sampling_params, model_max_output_tokens
except ImportError:
    from effort import resolve_effort, supports_sampling_params, model_max_output_tokens


def create_anthropic_model(
    model: str,
    credentials: dict[str, Any],
    temperature: float,
    timeout: int | None = None,
    max_retries: int = 3,
    reasoning_effort: str = "medium",
) -> ChatAnthropic:
    """Create an Anthropic chat model.

    Legacy path (WORDLLMS_USE_LEGACY=1). langchain_anthropic forwards `effort`
    straight into `output_config.effort` with no per-model gating, and
    Anthropic's API hard-400s on a tier the model doesn't support -- clamp via
    resolve_effort first and omit the key entirely when unsupported.
    """
    api_key = credentials["api_key"]

    kwargs: dict[str, Any] = {
        "model": model,
        "api_key": api_key,
        # Thinking tokens draw from this same ceiling (see providers/base.py), so match
        # the model's max_output_tokens (64k on Haiku 4.5, 128k on Claude 4.6/4.7/5.5).
        "max_tokens": model_max_output_tokens(f"anthropic/{model}", model),
        "max_retries": max_retries,
    }
    if supports_sampling_params(f"anthropic/{model}", model):
        kwargs["temperature"] = temperature
    resolved = resolve_effort("anthropic", f"anthropic/{model}", model, reasoning_effort)
    if resolved.effective is not None:
        kwargs["effort"] = resolved.effective
    if timeout is not None:
        kwargs["timeout"] = timeout
    return ChatAnthropic(**kwargs)
