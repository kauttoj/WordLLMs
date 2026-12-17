"""Reasoning-effort capability resolution — single source of truth for both
"what tiers may the UI offer for this model?" (``supported_ladder``, backing
``GET /api/model-capabilities``) and "what do we actually send at runtime?"
(``resolve_effort``, called from ``providers/base.py``). Both share one
internal capability lookup so the dropdown and the runtime clamp cannot
diverge.

Why this exists: litellm resolves reasoning-effort support by looking the
model string up in its own capability map. For any name it doesn't recognize
(custom models, Azure deployment names that don't match the canonical model
id) the lookup misses, ``reasoning_effort`` drops out of litellm's supported
params, and because ``litellm.drop_params = True`` is set globally
(``providers/base.py``), the param is silently discarded — the call succeeds
and the user's setting is quietly ignored. This module makes that failure
visible (via ``source``/``warnings``) and forces the param through
(``force_param``) instead of letting it vanish.

User overrides (``model_efforts.json`` in the profile folder, mirroring
``model_costs.json``) always win over litellm's map — litellm lags vendor
releases and simply doesn't know about custom/partner deployments.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import litellm
from litellm.litellm_core_utils.reasoning_effort_capability import (
    _declared_effort_flags,
    declared_reasoning_efforts,
    resolve_supported_reasoning_efforts,
)

EFFORT_LADDER: tuple[str, ...] = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
# Shown when nothing is known about a model's reasoning capability: the
# smallest set that virtually every reasoning-capable model accepts.
CONSERVATIVE: tuple[str, ...] = ("none", "low", "medium", "high")

# Many together_ai entries in litellm.model_cost still lack supports_reasoning
# metadata (e.g. together_ai/zai-org/GLM-5.1), though newer entries like
# together_ai/moonshotai/Kimi-K3 and together_ai/zai-org/GLM-5.3 now carry it.
# We check litellm first and only fall back to CONSERVATIVE + force_param when
# litellm has no reasoning metadata for a together_ai model.
_TOGETHER_PROVIDERS = frozenset({"together_ai", "togetherai"})

# WordLLMs provider -> litellm custom_llm_provider prefix, for the read-only
# capabilities endpoint which has no credentials and must guess a plausible
# litellm model id from the bare model name alone. `resolve_effort` (called
# from the real model factory in base.py) is instead given the exact litellm
# model id already built there -- this guess only feeds `supported_ladder`.
_PROVIDER_LITELLM_PREFIX = {
    "openai": "openai",
    "gemini": "gemini",
    "groq": "groq",
    "anthropic": "anthropic",
    "togetherai": "together_ai",
}


@dataclass(frozen=True)
class ResolvedEffort:
    """Result of resolving a requested effort tier against a model's ladder."""
    requested: str
    effective: str | None   # None => caller omits the param entirely
    status: str             # applied | clamped | unsupported
    force_param: bool       # push past litellm's drop_params via allowed_openai_params
    base_model: str | None  # resolved alias/inference target, if any
    source: str             # override | litellm | inferred | fallback
    reason: str


_MODEL_EFFORTS_PATH: Path | None = None

# The override file is re-read on every lookup (so hand-edits apply with no
# restart), which means naive logging would repeat the same line on every single
# request. Instead we track a cheap file signature: whenever it changes we log
# one status line and clear the set of already-reported problems, so each
# distinct problem is logged once per version of the file and a fixed file is
# announced as fixed. _UNSET (not None) is the initial value so that "no file
# configured" is still a state worth logging once.
_UNSET = object()
_file_sig: Any = _UNSET
_reported: set[str] = set()


def configure_model_efforts_path(path: Any) -> None:
    """Point this module at the active profile's model_efforts.json (called from main)."""
    global _MODEL_EFFORTS_PATH, _file_sig
    _MODEL_EFFORTS_PATH = Path(path)
    # Force the next read to log its status -- the profile (and so the file)
    # may have changed even if the new file happens to have the same mtime/size.
    _file_sig = _UNSET


def _warn(msg: str) -> None:
    """Log an override-file problem once per version of the file."""
    if msg not in _reported:
        _reported.add(msg)
        print(f"[effort] WARNING: {msg}")


def _reject(warnings: list[str], msg: str) -> None:
    """Record a bad override entry for the Settings UI and log it once."""
    warnings.append(msg)
    _warn(msg)


def _load_overrides() -> tuple[dict[str, Any], list[str]]:
    """Read the override file fresh (so hand-edits apply without a restart).

    Returns ({}, []) when absent. Unlike ``pricing._load_overrides`` (which is
    allowed to crash because its callers wrap pricing in try/except), a
    malformed file here must NOT crash LLM calls -- a parse failure is caught,
    logged loudly, and surfaced as a warning string so it shows up in Settings.
    """
    global _file_sig
    path = _MODEL_EFFORTS_PATH
    try:
        st = path.stat() if path is not None else None
    except OSError:
        st = None
    sig = (str(path), st.st_mtime_ns, st.st_size) if st is not None else (str(path), None, None)
    changed = sig != _file_sig
    if changed:
        _file_sig = sig
        _reported.clear()

    if path is None or st is None:
        if changed:
            where = f" ({path})" if path is not None else ""
            print(
                f"[effort] no model_efforts.json{where} -- effort tiers come from "
                "litellm's built-in capability data only"
            )
        return {}, []

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("expected a JSON object at the top level")
    except Exception as e:
        msg = f"model_efforts.json is malformed and was ignored: {type(e).__name__}: {e}"
        _warn(f"{msg} [{path}]")
        return {}, [msg]

    if changed:
        # Keys starting with '_' or '/' are the documented way to comment an
        # entry out (no provider is named that), so they aren't real overrides.
        keys = [k for k in data if isinstance(k, str) and not k.startswith(("_", "/"))]
        print(
            f"[effort] loaded model_efforts.json ({path}): {len(keys)} user override(s) "
            f"-- these win over litellm's built-in data" + (f": {', '.join(sorted(keys))}" if keys else "")
        )
    return data, []


def log_override_status() -> None:
    """Log where effort data currently comes from. Called at startup and profile switch."""
    _load_overrides()


def _capability_lookup_with_key(
    litellm_model_id: str | None, bare_model: str | None
) -> tuple[dict[str, Any], str] | tuple[None, None]:
    """Try litellm_model_id then bare_model; exact model_cost hit first, then get_model_info.

    Returns ``(entry, matched_key)`` so callers can pass ``"key"`` to litellm's
    ``resolve_supported_reasoning_efforts`` (needed for bare-twin inheritance on
    prefixed keys like ``azure/gpt-5-mini``).

    model_cost is checked first purely to keep the logs clean: it is a plain
    dict lookup, whereas ``get_model_info`` prints a red "Provider List" banner
    to stderr on every miss. Only when both exact keys miss do we pay that cost
    for get_model_info's extra name normalization.
    """
    for key in (litellm_model_id, bare_model):
        if key and litellm.model_cost.get(key):
            return litellm.model_cost[key], key
    for key in (litellm_model_id, bare_model):
        if not key:
            continue
        try:
            info = litellm.get_model_info(model=key)
        except Exception:
            info = None
        if info:
            return info, key
    return None, None


def _capability_lookup(litellm_model_id: str | None, bare_model: str | None) -> dict[str, Any] | None:
    """Single internal capability probe shared by effort/sampling/token lookups."""
    entry, _ = _capability_lookup_with_key(litellm_model_id, bare_model)
    return entry


def _order(tiers: Any) -> list[str]:
    """Order an arbitrary tier collection per EFFORT_LADDER."""
    return [t for t in EFFORT_LADDER if t in tiers]


def _ladder_from_entry(
    entry: dict[str, Any] | None,
    model_name: str | None = None,
    matched_key: str | None = None,
) -> list[str]:
    """Derive a supported-tiers ladder from a litellm model_cost/get_model_info entry.

    Delegates capability discovery to litellm's own
    ``resolve_supported_reasoning_efforts`` (which honors ``reasoning_effort_levels``,
    ``supports_*_reasoning_effort`` flags, bare-twin inheritance, and Azure GPT-5's
    ``none`` opt-in rule), then applies minimal verified runtime guards:
    - Exclude ``"minimal"`` unless explicitly declared (avoids opt-out ``minimal``
      on Anthropic models where litellm maps it to ``low``).
    - Exclude ``"none"`` when thinking cannot be disabled (``thinking_always_on``
      on Claude 5.x, or Gemini 4 always-on models).
    - Exclude ``"max"`` on OpenAI/Azure Chat Completions (litellm notes ``max`` on
      GPT-6 is Responses API-only and Chat Completions returns HTTP 400).
    """
    if not entry:
        return []
    info = {**entry, "key": matched_key} if matched_key and "key" not in entry else entry
    resolved = resolve_supported_reasoning_efforts(info, deployment_is_mapped=True)
    if resolved == ():
        return []

    explicit_levels = declared_reasoning_efforts(info)
    if resolved is None:
        # Mapped reasoning model with supports_reasoning=True but no per-level flags
        # (e.g. claude-haiku-4-5, together_ai/zai-org/GLM-5.3).
        tiers = {"none", "low", "medium", "high"}
        if entry.get("supports_adaptive_thinking") and entry.get("supports_max_reasoning_effort") is not False:
            tiers.add("max")
    else:
        tiers = set(resolved)
        # Keep "minimal" only when explicitly listed in reasoning_effort_levels
        # or explicitly opted in via supports_minimal_reasoning_effort=True.
        if (
            "minimal" in tiers
            and explicit_levels is None
            and _declared_effort_flags(info).get("minimal") is not True
        ):
            tiers.discard("minimal")

    litellm_provider = entry.get("litellm_provider")

    # Exclude "none" when the model cannot disable thinking:
    # - Anthropic 5.x always-on models mark `thinking_always_on: True`
    # - Gemini 4 models are thinking-always-on ("none" silently maps to thinkingLevel="low")
    is_gemini_always_on = (
        litellm_provider in ("gemini", "vertex_ai")
        and bool(model_name)
        and "gemini-4" in model_name.lower()
    )
    if entry.get("thinking_always_on") is True or is_gemini_always_on:
        tiers.discard("none")

    # OpenAI / Azure Chat Completions refuse "max" on GPT-6 (Responses API only);
    # ChatLiteLLM currently uses Chat Completions (use_responses_api=False).
    if litellm_provider in ("openai", "azure") and explicit_levels is None:
        tiers.discard("max")

    return _order(tiers)


def supports_sampling_params(litellm_model_id: str | None, bare_model: str | None) -> bool:
    """Return False when the model explicitly rejects sampling params (e.g. temperature).

    Anthropic Claude 4.7+/5.5/Fable entries declare `supports_sampling_params: False`.
    litellm's AnthropicConfig still forwards `temperature=1.0`, which Anthropic's newer API
    versions reject with HTTP 400 -- callers should omit `temperature` entirely.
    """
    entry = _capability_lookup(litellm_model_id, bare_model)
    if entry and entry.get("supports_sampling_params") is False:
        return False
    return True


def model_max_output_tokens(
    litellm_model_id: str | None,
    bare_model: str | None,
    *,
    default: int = 64000,
    cap: int = 128000,
) -> int:
    """Best-effort max_output_tokens from litellm's capability map, clamped to `cap`."""
    entry = _capability_lookup(litellm_model_id, bare_model)
    if entry:
        raw = entry.get("max_output_tokens") or entry.get("max_tokens")
        if isinstance(raw, int) and raw > 0:
            return min(raw, cap)
    return default


_BASE_MODEL_CANDIDATES: list[str] | None = None
_BASE_MODEL_COST_SIG: tuple[int, int] | None = None
_MIN_BASE_MODEL_LEN = 4


def _base_model_candidates() -> list[str]:
    """Memoized, longest-first list of bare (unprefixed) litellm model_cost keys.

    Invalidated automatically when litellm's background model_cost refresh
    replaces or expands ``litellm.model_cost`` after startup.
    """
    global _BASE_MODEL_CANDIDATES, _BASE_MODEL_COST_SIG
    sig = (id(litellm.model_cost), len(litellm.model_cost))
    if _BASE_MODEL_CANDIDATES is None or sig != _BASE_MODEL_COST_SIG:
        candidates = [
            k for k in litellm.model_cost.keys()
            if isinstance(k, str) and "/" not in k and len(k) >= _MIN_BASE_MODEL_LEN
        ]
        candidates.sort(key=len, reverse=True)
        _BASE_MODEL_CANDIDATES = candidates
        _BASE_MODEL_COST_SIG = sig
    return _BASE_MODEL_CANDIDATES


def _infer_base_model(name: str) -> str | None:
    """Longest known bare model key occurring case-insensitively as a substring of `name`.

    E.g. "haagahelia-gpt-5.5-prod" -> "gpt-5.5". Longest-first ordering means a
    more specific match (e.g. "gpt-5.5") wins over a shorter one ("gpt-5").
    """
    if not name:
        return None
    lowered = name.lower()
    for cand in _base_model_candidates():
        if cand.lower() in lowered:
            return cand
    return None


def _fallback_via_inference(
    name: str, warnings: list[str]
) -> tuple[list[str], str, str | None, list[str], bool, str | None]:
    """Base-model name inference, or the conservative ladder if nothing matches."""
    inferred = _infer_base_model(name)
    if inferred:
        cap, matched_key = _capability_lookup_with_key(inferred, inferred)
        ladder = _ladder_from_entry(cap, model_name=inferred, matched_key=matched_key) if cap else []
        default = cap.get("default_reasoning_effort") if cap else None
        return ladder, "inferred", inferred, warnings, True, default
    print(f"[effort] no capability data found for model='{name}'; using conservative fallback")
    return list(CONSERVATIVE), "fallback", None, warnings, True, None


def _resolve_capability(
    provider: str, litellm_model_id: str | None, bare_model: str,
) -> tuple[list[str], str, str | None, list[str], bool, str | None]:
    """Core precedence chain shared by ``supported_ladder`` and ``resolve_effort``.

    Returns (ladder, source, base_model, warnings, force_param, preferred_default_effort).
    Precedence: model_efforts.json override (explicit ladder, then base_model
    alias) -> litellm map hit (with togetherai fallback when litellm omits
    reasoning metadata) -> name-based inference -> conservative fallback.
    """
    overrides, warnings = _load_overrides()
    key = f"{provider}:{bare_model}"
    entry = overrides.get(key)

    # An override tells us what the model supports, but litellm still decides
    # whether the param survives drop_params. If litellm doesn't recognize the
    # real model name, the param must be forced through or the override would
    # be silently discarded -- precisely the bug this module exists to fix.
    def _override_force() -> bool:
        return _capability_lookup(litellm_model_id, bare_model) is None

    if isinstance(entry, dict) and "supported_efforts" in entry:
        raw = entry["supported_efforts"]
        if isinstance(raw, list) and all(isinstance(t, str) and t in EFFORT_LADDER for t in raw):
            # [] is a meaningful, valid declaration of "no reasoning tiers".
            return _order(raw), "override", None, warnings, _override_force(), entry.get("default_effort")
        _reject(warnings, f"model_efforts.json entry '{key}' has an invalid supported_efforts list; ignored")

    elif isinstance(entry, dict) and "base_model" in entry:
        alias = entry.get("base_model")
        if isinstance(alias, str) and alias:
            cap, matched_key = _capability_lookup_with_key(alias, alias)
            if cap is not None:
                default = entry.get("default_effort") or cap.get("default_reasoning_effort")
                return (
                    _ladder_from_entry(cap, model_name=alias, matched_key=matched_key),
                    "override",
                    alias,
                    warnings,
                    _override_force(),
                    default,
                )
            _reject(
                warnings,
                f"model_efforts.json base_model alias '{alias}' for '{key}' is unknown to "
                "litellm; falling back to name inference",
            )
            return _fallback_via_inference(bare_model or litellm_model_id or "", warnings)
        _reject(warnings, f"model_efforts.json entry '{key}' has an invalid base_model; ignored")

    elif entry is not None:
        _reject(warnings, f"model_efforts.json entry '{key}' has neither supported_efforts nor base_model; ignored")

    cap, matched_key = _capability_lookup_with_key(litellm_model_id, bare_model)
    if cap is not None:
        ladder = _ladder_from_entry(cap, model_name=bare_model or litellm_model_id, matched_key=matched_key)
        # Together AI rows in litellm.model_cost frequently omit supports_reasoning
        # even for thinking models (e.g. GLM-5.1). Honor litellm whenever it DOES
        # provide a non-empty ladder (e.g. Kimi-K3, GLM-5.3), otherwise fall back
        # conservatively and force the param through.
        if provider in _TOGETHER_PROVIDERS and not ladder:
            return list(CONSERVATIVE), "fallback", None, warnings, True, None
        return ladder, "litellm", None, warnings, False, cap.get("default_reasoning_effort")

    if provider in _TOGETHER_PROVIDERS:
        return list(CONSERVATIVE), "fallback", None, warnings, True, None

    return _fallback_via_inference(bare_model or litellm_model_id or "", warnings)


def _pick_default(ladder: list[str], override_default: str | None) -> str:
    """The dropdown's default selection for a given ladder."""
    if override_default and override_default in ladder:
        return override_default
    if "medium" in ladder:
        return "medium"
    if ladder:
        return ladder[len(ladder) // 2]
    return "medium"


def _guess_litellm_model_id(provider: str, model: str) -> str | None:
    """Best-effort litellm model id for the credential-free capabilities endpoint.

    Mirrors only the name-based part of ``providers/base.py``'s Azure 3-way
    dispatch (it can't replicate the deployment_name-dependent part without
    credentials, but that doesn't affect capability data).
    """
    if not model:
        return None
    if provider == "azure":
        return f"azure/{model}" if model.startswith("gpt-") else f"azure_ai/{model}"
    prefix = _PROVIDER_LITELLM_PREFIX.get(provider)
    return f"{prefix}/{model}" if prefix else None


def supported_ladder(provider: str, model: str) -> dict[str, Any]:
    """What effort tiers may the UI offer for (provider, model)?

    Pure, credential-free, no upstream call. Backs GET /api/model-capabilities.
    """
    litellm_model_id = _guess_litellm_model_id(provider, model)
    ladder, source, base_model, warnings, _force, override_default = _resolve_capability(
        provider, litellm_model_id, model
    )
    return {
        "provider": provider,
        "model": model,
        "base_model": base_model,
        "supported_efforts": list(ladder),
        "default_effort": _pick_default(ladder, override_default),
        "source": source,
        "warnings": warnings,
    }


# Human-readable gloss for the terse `source` token, so a log reader can tell
# at a glance whether a tier came from the user's JSON or from litellm, and
# whether it is trustworthy (the last two force the param through but cannot be
# confirmed as honored -- see display_effort).
_SOURCE_LABEL = {
    "override": "from user model_efforts.json",
    "litellm": "from litellm built-in data",
    "inferred": "INFERRED from model name, unconfirmed",
    "fallback": "conservative FALLBACK, unconfirmed",
}


def _log_resolution(
    provider: str, bare_model: str, base_model: str | None,
    source: str, requested: str, effective: str | None, status: str,
) -> None:
    """Emit exactly one log line per resolve_effort() call."""
    base_part = base_model or bare_model
    label = _SOURCE_LABEL.get(source, source)
    print(
        f"[effort] provider={provider} model={bare_model} base={base_part} "
        f"src={source} ({label}) requested={requested} effective={effective} status={status}"
    )


def resolve_effort(
    provider: str, litellm_model_id: str, bare_model: str, requested: str,
) -> ResolvedEffort:
    """What do we actually send at runtime? Clamps `requested` to what the model supports.

    Called once per model construction in ``providers/base.py``. Never raises:
    a stale/garbage `requested` value (e.g. leftover localStorage) is treated
    as "medium" rather than propagated.
    """
    ladder, source, base_model, warnings, force_param, _override_default = _resolve_capability(
        provider, litellm_model_id, bare_model
    )

    reason_bits = list(warnings)
    stale = requested not in EFFORT_LADDER
    working = "medium" if stale else requested
    if stale:
        reason_bits.append(f"requested tier '{requested}' is not a recognized effort value; substituted 'medium'")

    if not ladder:
        result = ResolvedEffort(
            requested=requested, effective=None, status="unsupported", force_param=False,
            base_model=base_model, source=source,
            reason="; ".join(reason_bits) or "model has no reasoning-effort tiers",
        )
        _log_resolution(provider, bare_model, base_model, source, requested, None, "unsupported")
        return result

    if working in ladder:
        effective = working
    else:
        # Nearest lower tier present in ladder, else the lowest tier present.
        idx = EFFORT_LADDER.index(working)
        lower_tiers = [t for t in EFFORT_LADDER[:idx] if t in ladder]
        effective = lower_tiers[-1] if lower_tiers else ladder[0]

    status = "applied" if (not stale and effective == working) else "clamped"
    result = ResolvedEffort(
        requested=requested, effective=effective, status=status, force_param=force_param,
        base_model=base_model, source=source, reason="; ".join(reason_bits) or "resolved",
    )
    _log_resolution(provider, bare_model, base_model, source, requested, effective, status)
    return result


def display_effort(r: ResolvedEffort) -> str | None:
    """The effort label for the cost footer -- only when we KNOW it was honored.

    `inferred`/`fallback` force the param through but we can never confirm the
    target actually applied it (unknown model to litellm); the footer must not
    label a cost with an effort we can't confirm was honored.
    """
    if r.status in ("applied", "clamped") and r.source in ("override", "litellm"):
        return r.effective
    return None
