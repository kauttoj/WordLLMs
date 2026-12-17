import os
from typing import Any, Literal
from urllib.parse import urlparse, urlunparse

import litellm
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.utils.function_calling import convert_to_openai_tool
from langchain_litellm import ChatLiteLLM
from pydantic import PrivateAttr

try:
    from .effort import (
        resolve_effort,
        display_effort,
        supports_sampling_params,
        model_max_output_tokens,
    )
except ImportError:  # direct execution (python main.py)
    from effort import (
        resolve_effort,
        display_effort,
        supports_sampling_params,
        model_max_output_tokens,
    )

# CLAUDE.md says "crash hard and often when assumptions are not met".
# drop_params is the ONE explicit exception: litellm silently drops params
# unsupported by the target provider (e.g. reasoning_effort on Groq, thinking_*
# on non-reasoning models, use_responses_api on non-OpenAI). This eliminates
# the per-provider parameter switch logic we used to maintain. Do NOT replicate
# silent fallbacks anywhere else in the codebase.
litellm.drop_params = True

_IN_DOCKER = os.environ.get("RUNNING_IN_DOCKER") == "1"
# Default ON: route all LLM calls through ChatLiteLLM so drop_params handles
# unsupported provider params. Set WORDLLMS_USE_LEGACY=1 to fall back to the
# old per-provider LangChain classes (e.g. for emergency rollback).
_USE_LITELLM = os.environ.get("WORDLLMS_USE_LEGACY") != "1"


class _TaggedChatLiteLLM(ChatLiteLLM):
    """ChatLiteLLM subclass that attaches WordLLMs metadata and preserves provider fields.

    - `extra="forbid"` ensures unknown top-level kwargs (e.g. passing
      `reasoning_effort`, `timeout`, or `api_version` directly instead of via
      `model_kwargs` / `request_timeout`) fail loudly at construction time
      instead of being silently swallowed by Pydantic.
    - WordLLMs metadata tags live on Pydantic `PrivateAttr` fields.
    - `_create_message_dicts()` re-attaches `provider_specific_fields` (e.g. Gemini 3/4
      `thought_signature` on assistant messages and tool calls) which langchain-litellm
      strips when converting `AIMessage.tool_calls` back to OpenAI-format dicts.
    """
    model_config = {**ChatLiteLLM.model_config, "extra": "forbid"}
    _wordllms_provider: str | None = PrivateAttr(default=None)
    _wordllms_raw_model: str | None = PrivateAttr(default=None)
    _wordllms_effort: str | None = PrivateAttr(default=None)

    def _create_message_dicts(
        self, messages: list[BaseMessage], stop: list[str] | None
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        message_dicts, params = super()._create_message_dicts(messages, stop)
        for msg, msg_dict in zip(messages, message_dicts):
            if not isinstance(msg, AIMessage):
                continue
            psf = msg.additional_kwargs.get("provider_specific_fields")
            if psf and "provider_specific_fields" not in msg_dict:
                msg_dict["provider_specific_fields"] = psf
            raw_tcs = msg.additional_kwargs.get("tool_calls")
            if raw_tcs and msg_dict.get("tool_calls"):
                by_id = {
                    tc.get("id"): tc
                    for tc in raw_tcs
                    if isinstance(tc, dict) and tc.get("id")
                }
                for out_tc in msg_dict["tool_calls"]:
                    raw = by_id.get(out_tc.get("id"))
                    if not raw:
                        continue
                    if raw.get("provider_specific_fields") and "provider_specific_fields" not in out_tc:
                        out_tc["provider_specific_fields"] = raw["provider_specific_fields"]
                    raw_fn = raw.get("function")
                    out_fn = out_tc.get("function")
                    if (
                        isinstance(raw_fn, dict)
                        and isinstance(out_fn, dict)
                        and raw_fn.get("provider_specific_fields")
                        and "provider_specific_fields" not in out_fn
                    ):
                        out_fn["provider_specific_fields"] = raw_fn["provider_specific_fields"]
        return message_dicts, params


def fix_localhost_for_docker(url: str) -> str:
    """Rewrite localhost/127.0.0.1 to host.docker.internal when in Docker."""
    if not _IN_DOCKER:
        return url
    parsed = urlparse(url)
    if parsed.hostname in ("localhost", "127.0.0.1"):
        replaced = parsed._replace(netloc=parsed.netloc.replace(parsed.hostname, "host.docker.internal"))
        return urlunparse(replaced)
    return url


def _normalize_lmstudio_base_url(url: str) -> str:
    """Ensure base_url points to OpenAI-compatible /v1 endpoint.

    Strips LMStudio's native /api/v1/... prefix and any extra path
    segments (e.g. /v1/chat) that would cause the OpenAI SDK to
    produce a doubled path like /v1/chat/chat/completions.
    """
    url = url.rstrip("/")
    for marker in ["/api/v1", "/v1"]:
        idx = url.find(marker)
        if idx != -1:
            return url[:idx] + "/v1"
    return url + "/v1"


def _extract_azure_resource_name(endpoint: str) -> str:
    """Extract Azure resource name from any Azure endpoint URL."""
    host = urlparse(endpoint).hostname
    if not host:
        raise ValueError(f"Cannot parse Azure endpoint URL: {endpoint}")
    return host.split(".")[0]


def get_provider(model: BaseChatModel) -> str:
    """Read the WordLLMs provider tag attached to the model.

    All models constructed via `create_model()` are tagged with
    `_wordllms_provider`. Code that branches on provider should call this
    helper instead of `isinstance(model, ChatOpenAI/...)` so behavior works
    uniformly across the legacy per-provider path and the ChatLiteLLM path.
    """
    p = getattr(model, "_wordllms_provider", None)
    if not p:
        legacy = _LEGACY_TAGS.get(id(model))
        if legacy:
            return legacy[0]
        raise AttributeError(
            f"Model {type(model).__name__} missing _wordllms_provider tag. "
            "All models must be created via providers.base.create_model()."
        )
    return p


def get_model_name(model: BaseChatModel) -> str:
    """Extract the bare model name (without litellm provider prefix).

    For ChatLiteLLM, `model.model` is the prefixed string like "openai/gpt-4o";
    we strip the prefix for clean logs and `litellm.token_counter` (which
    accepts both forms but bare is cleaner).
    """
    raw = getattr(model, "_wordllms_raw_model", None)
    if raw:
        return raw
    legacy = _LEGACY_TAGS.get(id(model))
    if legacy:
        return legacy[1]
    name = (
        getattr(model, 'model_name', None)
        or getattr(model, 'model', None)
        or getattr(model, 'deployment_name', None)
    )
    if not name:
        raise AttributeError(
            f"{model.__class__.__name__} has no usable model name "
            f"(model_name={getattr(model, 'model_name', 'MISSING')}, "
            f"model={getattr(model, 'model', 'MISSING')}, "
            f"deployment_name={getattr(model, 'deployment_name', 'MISSING')})"
        )
    return name.split("/", 1)[1] if "/" in name else name


def get_effective_effort(model: BaseChatModel) -> str | None:
    """Read the WordLLMs effort tag attached to the model, for the cost footer.

    Returns None (never raises) when the tag is absent -- e.g. legacy-path
    models, or providers that never carry a reasoning effort (groq) -- so the
    footer degrades to "no label" rather than lying about what was applied.
    """
    return getattr(model, "_wordllms_effort", None)


def _is_litellm_model(model: BaseChatModel) -> bool:
    """Return whether this model is the unified ChatLiteLLM wrapper."""
    return isinstance(model, _TaggedChatLiteLLM)


def bind_tools_compat(
    model: BaseChatModel,
    tools: list[Any],
    *,
    tool_choice: Any | None = None,
):
    """Bind tools without leaking `strict` as a top-level LiteLLM param.

    ChatLiteLLM.bind_tools() forwards unknown kwargs into the eventual model
    request. OpenAI strict tool schemas therefore need to be injected into each
    function definition before binding, not passed as bind_tools(strict=True).
    """
    provider = get_provider(model)
    kwargs: dict[str, Any] = {}
    if tool_choice is not None:
        kwargs["tool_choice"] = tool_choice

    if provider == "openai":
        if _is_litellm_model(model):
            formatted_tools = [
                convert_to_openai_tool(tool, strict=True)
                for tool in tools
            ]
            return model.bind_tools(formatted_tools, **kwargs)
        return model.bind_tools(tools, strict=True, **kwargs)

    return model.bind_tools(tools, **kwargs)


def with_structured_output_compat(model: BaseChatModel, schema: Any, include_raw: bool = False):
    """Structured output binding that picks the safest mechanism per provider.

    - OpenAI: default `json_schema` (strict structured outputs).
    - Anthropic / Azure-Claude with native structured output: `method="json_schema"`.
      Claude 5.5 Opus/Sonnet/Fable have `thinking_always_on=True` and
      `supports_forced_tool_use=False`, so `method="function_calling"` emits a
      UserWarning and silently downgrades forced `tool_choice` to `auto`.
      LiteLLM's AnthropicConfig strips `strict` and enforces `additionalProperties: false`
      automatically when `method="json_schema"` is used.
    - Other non-OpenAI LiteLLM providers (Gemini, TogetherAI, Ollama, Groq, LM Studio,
      Azure non-Claude): `method="function_calling"` to avoid provider rejection of
      nested `response_format.json_schema.strict`.

    When `include_raw=True`, the returned runnable yields a dict of
    `{"raw", "parsed", "parsing_error"}` so the caller can recover token usage
    from the raw AIMessage for cost accounting.
    """
    if _is_litellm_model(model):
        provider = get_provider(model)
        if provider == "openai":
            return model.with_structured_output(schema, include_raw=include_raw)
        raw_model = get_model_name(model)
        if provider == "anthropic" or (provider == "azure" and raw_model.lower().startswith("claude")):
            from litellm.llms.anthropic.chat.transformation import AnthropicConfig
            if AnthropicConfig().uses_native_structured_output(raw_model):
                return model.with_structured_output(schema, method="json_schema", include_raw=include_raw)
        return model.with_structured_output(schema, method="function_calling", include_raw=include_raw)
    return model.with_structured_output(schema, include_raw=include_raw)


def _tag_legacy(model: BaseChatModel, provider: str, raw_model: str) -> BaseChatModel:
    """Attach WordLLMs metadata to a legacy per-provider model object.

    Uses object.__setattr__ to bypass Pydantic's strict attribute checks on
    the legacy LangChain provider classes. The litellm path uses the
    `_TaggedChatLiteLLM` subclass instead.
    """
    try:
        object.__setattr__(model, "_wordllms_provider", provider)
        object.__setattr__(model, "_wordllms_raw_model", raw_model)
    except (AttributeError, TypeError):
        # Fallback: stash in a module-level WeakKeyDictionary if direct set fails.
        _LEGACY_TAGS[id(model)] = (provider, raw_model)
    return model


_LEGACY_TAGS: dict[int, tuple[str, str]] = {}


def _import_provider(name: str):
    """Import a legacy provider module, handling both package and direct execution."""
    module_name = f"provider_{name}"
    try:
        return __import__(f".{module_name}", globals(), locals(), [f"create_{name}_model"], 1)
    except ImportError:
        return __import__(module_name, globals(), locals(), [f"create_{name}_model"], 0)


# --- LiteLLM unified factory -------------------------------------------------

def _create_model_litellm(
    provider: str,
    model: str,
    credentials: dict[str, Any],
    temperature: float,
    timeout: int | None,
    max_retries: int,
    reasoning_effort: str,
) -> _TaggedChatLiteLLM:
    """Build a single ChatLiteLLM covering all 8 providers.

    Provider-specific quirks (Azure 3-way dispatch, Anthropic max_tokens,
    LMStudio dummy api_key + URL normalization, Docker localhost rewriting) are
    handled here. `litellm.drop_params=True` strips any params the target
    provider doesn't support.

    IMPORTANT: `ChatLiteLLM` only forwards its explicit Pydantic fields
    (`model`, `request_timeout`, `max_tokens`, `temperature`, `base_model`,
    `api_key`, `api_base`, etc.) plus `model_kwargs` to `litellm.completion()`.
    LiteLLM-only params (`reasoning_effort`, `api_version`,
    `allowed_openai_params`) MUST live in `model_kwargs`.
    """
    kwargs: dict[str, Any] = {"max_retries": max_retries}
    model_kwargs: dict[str, Any] = {}
    if timeout is not None:
        kwargs["request_timeout"] = timeout

    # Whether this provider receives `reasoning_effort` (groq/ollama/lmstudio
    # currently have no effort UI in Settings and omit it).
    send_effort = False

    if provider == "openai":
        litellm_model = f"openai/{model}"
        kwargs["api_key"] = credentials["api_key"]
        if credentials.get("base_url"):
            kwargs["api_base"] = credentials["base_url"]
        send_effort = True

    elif provider == "azure":
        endpoint = credentials.get("endpoint", "")
        if not endpoint:
            raise ValueError("Azure endpoint is required. Set it in Settings.")
        resource = _extract_azure_resource_name(endpoint)
        kwargs["api_key"] = credentials["api_key"]
        if model.startswith("gpt-"):
            deployment = credentials.get("deployment_name")
            litellm_model = f"azure/{deployment or model}"
            kwargs["api_base"] = f"https://{resource}.openai.azure.com"
            model_kwargs["api_version"] = credentials.get("api_version") or "2025-04-01-preview"
            if deployment and deployment != model:
                kwargs["base_model"] = model
        elif model.startswith("claude-"):
            litellm_model = f"azure_ai/{model}"
            kwargs["api_base"] = f"https://{resource}.services.ai.azure.com/anthropic"
            # Anthropic's extended/adaptive thinking counts thinking tokens against
            # this same ceiling; use the model's max output limit (up to 128k) so
            # high/xhigh/max effort has headroom without exceeding older 64k models.
            kwargs["max_tokens"] = model_max_output_tokens(litellm_model, model)
        else:
            litellm_model = f"azure_ai/{model}"
            kwargs["api_base"] = f"https://{resource}.services.ai.azure.com/openai/v1/"
        send_effort = True

    elif provider == "gemini":
        litellm_model = f"gemini/{model}"
        kwargs["api_key"] = credentials["api_key"]
        # litellm natively maps `reasoning_effort` to `thinkingConfig.thinkingBudget`
        # on Gemini 2.5 and `thinkingConfig.thinkingLevel` on Gemini 3+/4.
        send_effort = True

    elif provider == "groq":
        litellm_model = f"groq/{model}"
        kwargs["api_key"] = credentials["api_key"]
        # reasoning_effort intentionally NOT set; drop_params would drop it anyway

    elif provider == "ollama":
        litellm_model = f"ollama_chat/{model}"
        kwargs["api_base"] = fix_localhost_for_docker(
            credentials.get("base_url", "http://localhost:11434")
        )

    elif provider == "lmstudio":
        litellm_model = f"lm_studio/{model or 'default'}"
        kwargs["api_key"] = "not-needed"
        kwargs["api_base"] = fix_localhost_for_docker(
            _normalize_lmstudio_base_url(credentials.get("base_url", "http://localhost:1234/v1"))
        )

    elif provider == "anthropic":
        litellm_model = f"anthropic/{model}"
        kwargs["api_key"] = credentials["api_key"]
        # See azure_ai/claude- branch above: match the model's max_output_tokens
        # (64k for Haiku 4.5, 128k for Claude 4.6/4.7/5.5).
        kwargs["max_tokens"] = model_max_output_tokens(litellm_model, model)
        send_effort = True

    elif provider == "togetherai":
        litellm_model = f"together_ai/{model}"
        kwargs["api_key"] = credentials["api_key"]
        # litellm keeps a static allowlist of together_ai models it believes support
        # function calling. Models not on it (e.g. zai-org/GLM-5.1,
        # nvidia/nemotron-3-ultra-550b-a55b, and any user custom model) have their
        # tools/tool_choice SILENTLY dropped under drop_params=True, so the model
        # only sees tool descriptions in the system prompt and "calls" them as text.
        # Force these params through; Together's API supports them natively. No-op for
        # plain chat (tools absent) and for already-supported models like Qwen.
        model_kwargs["allowed_openai_params"] = ["tools", "tool_choice"]
        send_effort = True

    else:
        raise ValueError(f"Unknown provider: {provider}")

    resolved = None
    if send_effort:
        resolved = resolve_effort(provider, litellm_model, model, reasoning_effort)
        if resolved.base_model and not kwargs.get("base_model"):
            kwargs["base_model"] = resolved.base_model
        if resolved.effective is not None:
            model_kwargs["reasoning_effort"] = resolved.effective
            if resolved.force_param:
                # Guard against double-sending on providers that translate
                # `reasoning_effort` themselves (e.g. Anthropic turns it into
                # `thinking` and rejects the raw key if also allow-listed).
                litellm_prov, litellm_submodel = litellm_model.split("/", 1)
                supported_params = (
                    litellm.get_supported_openai_params(
                        model=litellm_submodel,
                        custom_llm_provider=litellm_prov,
                        base_model=kwargs.get("base_model"),
                    )
                    or []
                )
                if "reasoning_effort" not in supported_params:
                    allowed = model_kwargs.setdefault("allowed_openai_params", [])
                    if "reasoning_effort" not in allowed:
                        allowed.append("reasoning_effort")

    if model_kwargs:
        kwargs["model_kwargs"] = model_kwargs

    # Omit `temperature` for models that deprecate/reject sampling params:
    # - Claude 4.7+/5.5/Fable (`supports_sampling_params: False`) -- litellm still
    #   forwards temperature=1.0, which newer Anthropic API versions reject with 400.
    # - OpenAI/Azure reasoning models when reasoning is active (gpt-6*, gpt-5*, o1/o3/o4)
    #   restrict sampling parameters.
    # - Gemini 3+/4 when at the default 1.0 (avoids litellm DeprecationWarning on every call).
    omit_temperature = not supports_sampling_params(litellm_model, model)
    if (
        not omit_temperature
        and provider in ("openai", "azure")
        and resolved is not None
        and resolved.effective not in (None, "none")
        and model.startswith(("gpt-5", "gpt-6", "o1", "o3", "o4"))
    ):
        omit_temperature = True
    if (
        not omit_temperature
        and provider == "gemini"
        and model.startswith(("gemini-3", "gemini-4"))
        and temperature == 1.0
    ):
        omit_temperature = True
    if not omit_temperature:
        kwargs["temperature"] = temperature

    chat = _TaggedChatLiteLLM(model=litellm_model, **kwargs)
    chat._wordllms_provider = provider
    chat._wordllms_raw_model = model
    chat._wordllms_effort = display_effort(resolved) if resolved is not None else None
    return chat


# --- Legacy per-provider factory dispatch -----------------------------------

def _create_model_legacy(
    provider: str,
    model: str,
    credentials: dict[str, Any],
    temperature: float,
    timeout: int | None,
    max_retries: int,
    reasoning_effort: str,
) -> BaseChatModel:
    """Original per-provider dispatch path. Tags the returned model so
    downstream `get_provider(model)` works regardless of which path built it."""
    if provider == "openai":
        mod = _import_provider("openai")
        m = mod.create_openai_model(model, credentials, temperature, timeout, max_retries, reasoning_effort)
    elif provider == "azure":
        mod = _import_provider("azure")
        m = mod.create_azure_model(model, credentials, temperature, timeout, max_retries, reasoning_effort)
    elif provider == "gemini":
        mod = _import_provider("gemini")
        m = mod.create_gemini_model(model, credentials, temperature, timeout, max_retries, reasoning_effort)
    elif provider == "groq":
        mod = _import_provider("groq")
        m = mod.create_groq_model(model, credentials, temperature, timeout, max_retries)
    elif provider == "ollama":
        mod = _import_provider("ollama")
        m = mod.create_ollama_model(model, credentials, temperature, timeout, max_retries)
    elif provider == "lmstudio":
        mod = _import_provider("lmstudio")
        m = mod.create_lmstudio_model(model, credentials, temperature, timeout, max_retries)
    elif provider == "anthropic":
        mod = _import_provider("anthropic")
        m = mod.create_anthropic_model(model, credentials, temperature, timeout, max_retries, reasoning_effort)
    elif provider == "togetherai":
        mod = _import_provider("togetherai")
        m = mod.create_togetherai_model(model, credentials, temperature, timeout, max_retries)
    else:
        raise ValueError(f"Unknown provider: {provider}")

    return _tag_legacy(m, provider, model)


def create_model(
    provider: Literal["openai", "azure", "gemini", "groq", "ollama", "lmstudio", "anthropic", "togetherai"],
    model: str,
    credentials: dict[str, Any],
    temperature: float = 1.0,
    timeout: int | None = None,
    max_retries: int = 3,
    reasoning_effort: str = "medium",
) -> BaseChatModel:
    """Factory function to create a chat model based on provider.

    Phase A: dispatches on env var `WORDLLMS_USE_LITELLM=1` to the new
    ChatLiteLLM-based factory. Default (unset/0) keeps the legacy per-provider
    code path intact for safe rollout.

    `max_retries` defaults to 3 -- no call site should assume an LLM call
    succeeds on the first try. This only feeds langchain_litellm's own retry
    decorator, which covers Timeout/APIError/APIConnectionError/RateLimitError;
    it does NOT cover litellm.InternalServerError (e.g. upstream 500s), so
    `agents/llm_retry.py`'s wrappers separately retry on that class of error.
    """
    if _USE_LITELLM:
        return _create_model_litellm(
            provider, model, credentials, temperature, timeout, max_retries, reasoning_effort
        )
    return _create_model_legacy(
        provider, model, credentials, temperature, timeout, max_retries, reasoning_effort
    )
