from typing import Any
from urllib.parse import urlparse

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_openai import AzureChatOpenAI, ChatOpenAI

try:
    from .effort import resolve_effort, supports_sampling_params, model_max_output_tokens
except ImportError:
    from effort import resolve_effort, supports_sampling_params, model_max_output_tokens


def _needs_responses_api(model: str) -> bool:
    return model.startswith(("gpt-5.", "gpt-6"))


def _detect_model_type(model: str) -> str:
    """Auto-detect Azure model type from model name."""
    if model.startswith("gpt-"):
        return "azure_openai"
    if model.startswith("claude-"):
        return "anthropic"
    return "ai_services"


def _extract_resource_name(endpoint: str) -> str:
    """Extract Azure resource name from any Azure endpoint URL.

    Handles:
      - https://X.openai.azure.com/...
      - https://X.services.ai.azure.com/...
    """
    host = urlparse(endpoint).hostname
    if not host:
        raise ValueError(f"Cannot parse Azure endpoint URL: {endpoint}")
    return host.split(".")[0]


def create_azure_model(
    model: str,
    credentials: dict[str, Any],
    temperature: float,
    timeout: int | None = None,
    max_retries: int = 3,
    reasoning_effort: str = "medium",
) -> BaseChatModel:
    """Create an Azure chat model, auto-detecting type from model name."""
    endpoint = credentials.get("endpoint", "")
    if not endpoint:
        raise ValueError("Azure endpoint is required. Set it in Settings.")

    resource = _extract_resource_name(endpoint)
    model_type = _detect_model_type(model)

    if model_type == "anthropic":
        return _create_anthropic_model(model, resource, credentials, temperature, timeout, max_retries, reasoning_effort)
    elif model_type == "ai_services":
        return _create_ai_services_model(model, resource, credentials, temperature, timeout, max_retries, reasoning_effort)
    else:
        return _create_azure_openai_model(model, resource, credentials, temperature, timeout, max_retries, reasoning_effort)


def _create_azure_openai_model(
    model: str,
    resource: str,
    credentials: dict[str, Any],
    temperature: float,
    timeout: int | None = None,
    max_retries: int = 3,
    reasoning_effort: str = "medium",
) -> AzureChatOpenAI:
    """Azure OpenAI models (GPT series) via AzureChatOpenAI."""
    resolved = resolve_effort("azure", f"azure/{model}", model, reasoning_effort)
    kwargs: dict[str, Any] = {
        "azure_deployment": credentials.get("deployment_name") or model,
        "azure_endpoint": f"https://{resource}.openai.azure.com",
        "api_key": credentials["api_key"],
        "api_version": credentials.get("api_version") or "2025-04-01-preview",
        "max_retries": max_retries,
    }
    if resolved.effective is not None:
        kwargs["reasoning_effort"] = resolved.effective
    if not (resolved.effective not in (None, "none") and model.startswith(("gpt-5", "gpt-6", "o1", "o3", "o4"))):
        kwargs["temperature"] = temperature
    if _needs_responses_api(model):
        kwargs["use_responses_api"] = True
    if timeout is not None:
        kwargs["timeout"] = timeout
    return AzureChatOpenAI(**kwargs)


def _create_ai_services_model(
    model: str,
    resource: str,
    credentials: dict[str, Any],
    temperature: float,
    timeout: int | None = None,
    max_retries: int = 3,
    reasoning_effort: str = "medium",
) -> ChatOpenAI:
    """Azure AI Services models (DeepSeek, Llama, Mistral, etc.) via OpenAI-compatible endpoint."""
    kwargs: dict[str, Any] = {
        "model": model,
        "api_key": credentials["api_key"],
        "base_url": f"https://{resource}.services.ai.azure.com/openai/v1/",
        "temperature": temperature,
        "max_retries": max_retries,
        "reasoning_effort": reasoning_effort,
    }
    if timeout is not None:
        kwargs["timeout"] = timeout
    return ChatOpenAI(**kwargs)


def _create_anthropic_model(
    model: str,
    resource: str,
    credentials: dict[str, Any],
    temperature: float,
    timeout: int | None = None,
    max_retries: int = 3,
    reasoning_effort: str = "medium",
) -> BaseChatModel:
    """Anthropic Foundry models (Claude series) hosted on Azure.

    Legacy path (WORDLLMS_USE_LEGACY=1). langchain_anthropic forwards `effort`
    straight into `output_config.effort` with no per-model gating, and
    Anthropic's API hard-400s on a tier the model doesn't support -- clamp via
    resolve_effort first and omit the key entirely when unsupported.
    """
    from langchain_anthropic import ChatAnthropic

    kwargs: dict[str, Any] = {
        "model": model,
        "api_key": credentials["api_key"],
        "anthropic_api_url": f"https://{resource}.services.ai.azure.com/anthropic",
        # Match the model's max_output_tokens (64k on Haiku 4.5, 128k on Claude 4.6/4.7/5.5).
        "max_tokens": model_max_output_tokens(f"azure_ai/{model}", model),
        "max_retries": max_retries,
    }
    if supports_sampling_params(f"azure_ai/{model}", model):
        kwargs["temperature"] = temperature
    resolved = resolve_effort("azure", f"azure_ai/{model}", model, reasoning_effort)
    if resolved.effective is not None:
        kwargs["effort"] = resolved.effective
    if timeout is not None:
        kwargs["timeout"] = timeout
    return ChatAnthropic(**kwargs)
