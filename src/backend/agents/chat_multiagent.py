import re
import sys
import json
import pickle
import uuid
import asyncio
from datetime import datetime
from pathlib import Path
from typing import Any, AsyncGenerator, Annotated, Literal, List, TypedDict, Dict
from pydantic import BaseModel, Field, ConfigDict

from langchain_core.messages import BaseMessage, HumanMessage, AIMessage, ToolMessage, SystemMessage
from langchain_core.language_models.chat_models import BaseChatModel
from langgraph.graph import StateGraph, END, START
from langgraph.graph.message import add_messages
from langgraph.types import interrupt, Command
from langgraph.checkpoint.memory import MemorySaver

# Import ThinkingRouter and utilities from agents
try:
    from .utils import extract_text_from_content
    from .context import trim_to_fit
    from .llm_retry import invoke_with_timeout, ainvoke_with_timeout, LLM_RETRY_POLICY
    from ..providers.base import bind_tools_compat, get_model_name, get_provider, with_structured_output_compat
    from ..prompts.system_prompts import (
        generate_multiagent_expert_prompt,
        generate_multiagent_synthesizer_prompt,
        format_expert_responses_message,
        generate_multiagent_overseer_prompt,
        generate_multiagent_overseer_final_prompt,
        inject_behavior,
    )
    from ..schemas import to_langchain_messages
    from .. import pricing
except ImportError:
    from agents.utils import extract_text_from_content
    from agents.context import trim_to_fit
    from agents.llm_retry import invoke_with_timeout, ainvoke_with_timeout, LLM_RETRY_POLICY
    from providers.base import bind_tools_compat, get_model_name, get_provider, with_structured_output_compat
    from prompts.system_prompts import (
        generate_multiagent_expert_prompt,
        generate_multiagent_synthesizer_prompt,
        format_expert_responses_message,
        generate_multiagent_overseer_prompt,
        generate_multiagent_overseer_final_prompt,
        inject_behavior,
    )
    from schemas import to_langchain_messages
    import pricing

# Max retries when an expert LLM returns empty content (transient provider quirk)
MAX_EMPTY_RETRIES = 2


class ToolBroker:
    """Batches client tool requests from parallel async experts for SSE interrupt.

    Each expert coroutine calls request_client_tool() which suspends on an
    asyncio.Future. When ALL active experts are either done or waiting for
    client tools, the monitor loop detects this (via wait_all_blocked()) and
    yields a batched client_tool_call SSE event. On resume, resolve_results()
    resolves the futures so experts can continue.
    """

    def __init__(self):
        self._pending_futures: dict[str, asyncio.Future] = {}   # call_id → Future
        self._pending_requests: list[dict] = []                  # queued tool calls
        self._active_count: int = 0        # experts still running
        self._waiting_count: int = 0       # experts blocked on client tools
        self._all_blocked = asyncio.Event()

    def register_expert(self):
        self._active_count += 1

    def expert_completed(self):
        """Mark an expert as finished (text response or exception)."""
        self._active_count -= 1
        if self._waiting_count >= self._active_count:
            self._all_blocked.set()

    async def request_client_tool(self, expert_name: str, tool_call: dict) -> str:
        """Called by expert coroutine. Blocks until frontend returns the result."""
        call_id = tool_call["id"]
        loop = asyncio.get_running_loop()
        future = loop.create_future()
        self._pending_futures[call_id] = future
        self._pending_requests.append({
            "name": tool_call["name"],
            "args": tool_call["args"],
            "call_id": call_id,
            "speaker": expert_name,
        })
        self._waiting_count += 1
        if self._waiting_count >= self._active_count:
            self._all_blocked.set()
        return await future

    def resolve_results(self, tool_results: list[dict]):
        """Called on resume. Resolves pending Futures by call_id."""
        for tr in tool_results:
            future = self._pending_futures.pop(tr["call_id"], None)
            if future and not future.done():
                future.set_result(tr["result"])
        self._waiting_count = 0
        self._all_blocked.clear()

    def has_pending_requests(self) -> bool:
        return bool(self._pending_requests)

    def take_pending_requests(self) -> list[dict]:
        reqs = sorted(self._pending_requests, key=lambda r: r["speaker"])
        self._pending_requests.clear()
        return reqs

    async def wait_all_blocked(self):
        """Wait until all active experts are blocked on client tools (or all done)."""
        await self._all_blocked.wait()

    def cancel_all(self):
        """Cancel all pending futures (cleanup on error)."""
        for future in self._pending_futures.values():
            if not future.done():
                future.cancel()
        self._pending_futures.clear()
        self._pending_requests.clear()

def _parse_expert_tags(text: str) -> "ExpertOutput | None":
    """Try to parse <public>...</public> and <private>...</private> tags from text.

    Returns ExpertOutput if both tags are found and public is non-empty, None otherwise.
    """
    public_match = re.search(r'<public>(.*?)</public>', text, re.DOTALL)
    private_match = re.search(r'<private>(.*?)</private>', text, re.DOTALL)
    if not public_match or not private_match:
        return None
    public_response = public_match.group(1).strip()
    private_memory = private_match.group(1).strip()
    if not public_response:
        return None
    return ExpertOutput(public_response=public_response, private_memory=private_memory)

def merge_parallel_responses(existing: Dict[str, str], updates: Dict[str, str]) -> Dict[str, str]:
    """Merge expert responses instead of replacing the entire dict."""
    return {**existing, **updates}

# --- Provider-aware combined tools + structured output binding ---

def _strip_additional_properties(schema: dict) -> dict:
    """Recursively remove `additionalProperties` and `title` from a JSON schema.

    Gemini's SDK rejects these fields in client-side validation.
    """
    schema = schema.copy()
    schema.pop("additionalProperties", None)
    schema.pop("title", None)
    if "properties" in schema:
        schema["properties"] = {
            k: _strip_additional_properties(v) if isinstance(v, dict) else v
            for k, v in schema["properties"].items()
        }
    for container_key in ("$defs", "items"):
        if container_key in schema and isinstance(schema[container_key], dict):
            schema[container_key] = _strip_additional_properties(schema[container_key])
    return schema


def _dump_empty_content_debug(messages, response, model, tools, label: str):
    """Save a pickle file with full LLM call context when empty content is received.

    The pickle contains everything needed to reproduce the call:
    messages, response, model class/name, tool names, and metadata.
    """
    ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    dump_dir = Path(__file__).resolve().parent.parent / "data" / "debug_dumps"
    dump_dir.mkdir(parents=True, exist_ok=True)
    path = dump_dir / f"empty_content_{label}_{ts}.pkl"
    model_name = get_model_name(model)
    payload = {
        "timestamp": datetime.now().isoformat(),
        "label": label,
        "model_class": model.__class__.__name__,
        "model_name": model_name,
        "tool_names": [t.name for t in tools],
        "messages": messages,
        "response": response,
        "response_content": response.content,
        "response_metadata": getattr(response, 'response_metadata', {}),
        "stop_reason": _get_stop_reason(response),
    }
    try:
        with open(path, "wb") as f:
            pickle.dump(payload, f)
        print(f"[MultiAgent:CollabExpert]   Debug dump saved: {path}")
    except Exception as exc:
        print(f"[MultiAgent:CollabExpert]   Failed to save debug dump: {exc}")


def _get_stop_reason(response) -> str:
    """Extract stop/finish reason from response metadata (provider-agnostic).

    Anthropic uses 'stop_reason', OpenAI/Gemini/Groq use 'finish_reason'.
    Returns 'unknown' if metadata is missing or has no recognized key.
    """
    try:
        meta = getattr(response, 'response_metadata', None)
        if not isinstance(meta, dict):
            return 'unknown'
        return meta.get('stop_reason') or meta.get('finish_reason') or 'unknown'
    except Exception:
        return 'unknown'


def bind_tools_and_schema(model: BaseChatModel, tools: list, schema: type[BaseModel]):
    """Bind both tools AND structured output to a model in a single call.

    When the model makes tool calls, the structured output constraint doesn't apply.
    When the model responds with text (no tool calls), the response is constrained
    to the JSON schema.

    LiteLLM path: unified OpenAI-style `response_format={"type":"json_schema",...}`
    everywhere. litellm.drop_params=True strips response_format for providers that
    don't support it; litellm internally translates to provider-native equivalents
    (Anthropic tool-use schema, Gemini response_schema) where supported.

    Legacy path: same unified call still works because legacy ChatOpenAI accepts
    response_format directly; legacy ChatAnthropic / ChatGoogleGenerativeAI ignore
    response_format silently (langchain dispatches it as a no-op kwarg for
    non-OpenAI subclasses) — for those providers we previously bound
    output_config/generation_config explicitly. The legacy path predates this
    refactor and may produce un-constrained output for non-OpenAI providers when
    the env flag is OFF; this is acceptable because Phase A only validates the
    NEW (litellm) path.
    """
    json_schema = schema.model_json_schema()
    provider = get_provider(model)

    if provider == "gemini":
        # Gemini's server rejects additionalProperties / title even through litellm.
        json_schema = _strip_additional_properties(json_schema)

    # Only include "strict" key for OpenAI — Azure rejects it, Anthropic rejects it,
    # and litellm doesn't strip nested fields inside response_format.json_schema.
    json_schema_payload: dict = {"name": schema.__name__.lower(), "schema": json_schema}
    if provider == "openai":
        json_schema_payload["strict"] = True

    return bind_tools_compat(model, tools).bind(
        response_format={"type": "json_schema", "json_schema": json_schema_payload}
    )


# --- 1. Schemas ---

class ExpertOutput(BaseModel):
    """Structured output for collaborative experts."""
    model_config = ConfigDict(extra="forbid")

    public_response: str = Field(description="Response to share with the user, other experts, and Overseer.")
    private_memory: str = Field(description="Brief personal notes to remember for the next discussion round (key points, open questions, or items to revisit).")

class OverseerDecision(BaseModel):
    """Structured output for the overseer's decision."""
    decision: Literal["CONTINUE", "CONCLUDE"] = Field(description="Whether to continue discussion or provide final answer.")
    reasoning_feedback: str = Field(description="Reasoning for the decision and feedback to the experts.")

# --- 2. State Definition ---

class MultiAgentState(TypedDict):
    # Shared conversation history (visible to all in collaborative)
    messages: Annotated[List[BaseMessage], add_messages]

    # Cross-turn history from ConversationStore (read-only, injected at start)
    # Contains public messages from all past turns. Each node prepends this
    # after system prompt so personas see prior conversation context.
    cross_turn_history: List[BaseMessage]

    # Configuration & Context
    mode: Literal["parallel", "collaborative"]
    max_rounds: int
    current_round: int
    language: str
    additional_system_prompt: str

    # State for Parallel Mode
    parallel_responses: Annotated[Dict[str, str], merge_parallel_responses]  # { "Expert_1": "response text..." }

    # State for Collaborative Mode
    current_expert_index: int  # Pointer to which expert is acting
    expert_memories: Dict[str, str]  # { "0": "memory...", "1": "..." } keys are str(index)

    # Whether experts receive cross-turn conversation history
    expert_full_history: bool

    # Internal routing flag
    next_node: str | None

    # Track which node called tools (for routing tool results back correctly)
    last_tool_caller: str | None  # "expert" | "synthesizer" | "overseer"

# --- 3. Node Definitions ---

def get_model(config: dict, role: str, index: int = 0) -> BaseChatModel:
    """Helper to retrieve models passed via runtime config."""
    if role == "expert":
        return config["configurable"]["expert_models"][index]
    elif role == "overseer":
        return config["configurable"]["overseer_model"]
    elif role == "synthesizer":
        return config["configurable"]["synthesizer_model"]
    raise ValueError(f"Unknown role {role}")

def _append_cost(model: BaseChatModel, response) -> dict | None:
    """Price one LLM call and return its cost dict.

    Falls back to pricing.unknown_cost(model) when usage can't be determined,
    so the caller always gets a non-None payload to attach to its bubble.
    """
    usage = pricing.usage_details_from_message(response)
    return pricing.compute_cost(
        model,
        input_tokens=usage["input_tokens"],
        output_tokens=usage["output_tokens"],
        cache_read_input_tokens=usage["cache_read_input_tokens"] or 0,
        cache_creation_input_tokens=usage["cache_creation_input_tokens"] or 0,
    ) or pricing.unknown_cost(model)


def _record_cost(model: BaseChatModel, response) -> dict | None:
    """Price this in-graph LLM call and stash the result onto the response.

    Each multiagent LLM call (expert/synthesizer/overseer) prices itself and
    attaches the cost to its own response message via
    response_metadata["wordllms_cost"], so the stream processor can read it
    back per-bubble without needing model context. Returns the cost too.
    """
    cost = _append_cost(model, response)
    response.response_metadata["wordllms_cost"] = cost
    return cost


def get_llm_timeout(config: dict) -> int:
    return config["configurable"]["llm_timeout"]

def get_max_context_tokens(config: dict, role: str, index: int = 0) -> int:
    """Helper to retrieve per-role max_context_tokens from runtime config."""
    if role == "expert":
        return config["configurable"]["expert_max_context_tokens"][index]
    elif role == "overseer":
        return config["configurable"]["overseer_max_context_tokens"]
    elif role == "synthesizer":
        return config["configurable"]["synthesizer_max_context_tokens"]
    raise ValueError(f"Unknown role {role}")

def get_tools_list(config: dict, role: str) -> list:
    """Helper to retrieve tools passed via runtime config."""
    if role == "expert":
        return (config["configurable"]["expert_server_tools"] or []) + (config["configurable"]["expert_client_tools"] or [])
    elif role == "supervisor":
        return (config["configurable"]["supervisor_server_tools"] or []) + (config["configurable"]["supervisor_client_tools"] or [])
    return []


# -- Helper: Message Filtering --

def _get_collab_public_history(messages: List[BaseMessage]) -> List[BaseMessage]:
    """Get collaborative public history: excludes SystemMessages and tool interactions."""
    return [m for m in messages
            if not isinstance(m, SystemMessage)
            and not isinstance(m, ToolMessage)
            and not (isinstance(m, AIMessage) and getattr(m, 'tool_calls', None))]

def _get_current_expert_tool_chain(messages: List[BaseMessage]) -> List[BaseMessage]:
    """Extract the current expert's tool interaction chain from the end of messages.

    Walks backward collecting ToolMessages and AIMessages with tool_calls,
    stopping at an AIMessage without tool_calls (previous expert's final
    response) or a HumanMessage.
    """
    chain = []
    for msg in reversed(messages):
        if isinstance(msg, HumanMessage):
            break
        if isinstance(msg, AIMessage) and not msg.tool_calls:
            break
        chain.insert(0, msg)
    return chain

# def _adapt_collab_history_for_expert(
#         messages: List[BaseMessage], 
#         current_agent_name: str, 
#         convert_own: bool = False) -> List[BaseMessage]:
#     """Convert other agents' AIMessages to HumanMessages for role alternation.

#     LLM APIs (Gemini, Claude) require or expect alternating user/model turns.
#     Consecutive model-role messages degrade tool-calling behavior (Gemini) or
#     cause outright rejection (Claude). This converts other agents' AIMessages
#     to HumanMessages while keeping the current agent's own messages as AIMessages.

#     When convert_own=True, ALL AIMessages are converted (including the current
#     agent's own). Used by Overseer/FinalAnswer nodes whose own prior decisions
#     are feedback context, not assistant continuations.
#     """
#     result = []
#     for msg in messages:
#         if isinstance(msg, AIMessage) and (msg.name != current_agent_name or convert_own):
#             display_name = msg.name
#             content = f"[message from {display_name}]\n{msg.content}"
#             result.append(HumanMessage(content=content, name=msg.name))
#         else:
#             result.append(msg)
#     return result

def _merge_human_content(left, right, separator: str):
    """Safely concatenate two HumanMessage contents (str or multimodal block list)."""
    if isinstance(left, str) and isinstance(right, str):
        return left + separator + right
    left_blocks = [{"type": "text", "text": left}] if isinstance(left, str) else list(left)
    right_blocks = [{"type": "text", "text": right}] if isinstance(right, str) else list(right)
    return left_blocks + [{"type": "text", "text": separator}] + right_blocks


def _adapt_collab_history_for_expert(
    messages: List[BaseMessage],
    current_agent_name: str,
    convert_own: bool = False,
) -> List[BaseMessage]:
    """Convert other agents' AIMessages to HumanMessages for Anthropic-compliant
    role alternation, with full speaker attribution preserved in message content.

    The Anthropic API requires strictly alternating user/assistant roles. In
    collaborative mode, multiple expert AIMessages appear consecutively in the
    shared public history, which produces invalid consecutive assistant turns.

    This function fixes the sequence in two passes:

    Pass 1 — Role conversion:
        Foreign AIMessages (from agents other than current_agent_name) are
        converted to HumanMessages with a "[SpeakerName]:" prefix so
        participants know who said what. Own AIMessages are kept as AIMessages
        so Claude retains continuity of its own prior reasoning.
        When convert_own=True (Overseer/FinalAnswer nodes), ALL AIMessages are
        converted — the overseer treats prior responses as context, not as its
        own assistant continuations.
        Note: no name= kwarg is set on HumanMessages. The name field is only
        valid on AIMessages in the Anthropic API; passing it on HumanMessages
        triggers silent malformed-message behavior that contributes to empty
        responses with output_config active.

    Pass 2 — Consecutive-role merge:
        After conversion, multiple foreign responses become consecutive
        HumanMessages. These are merged into a single HumanMessage with a
        blank-line separator. Speaker labels in content preserve attribution.
        This guarantees strict H→A→H→A alternation regardless of how many
        agents have spoken or how many rounds have elapsed.

    Important: this function operates on the output of _get_collab_public_history,
    which already strips SystemMessages, ToolMessages, and AIMessages with
    tool_calls. The caller is responsible for ensuring cross_turn_history
    prepended before this output does not itself create a consecutive-HumanMessage
    boundary (merge at the join point if needed).

    Args:
        messages:           Public history from _get_collab_public_history.
        current_agent_name: Name of the calling agent (e.g. "Expert_2", "Overseer").
        convert_own:        If True, convert own AIMessages too. Default False.

    Returns:
        List[BaseMessage] with strict alternating roles and speaker attribution
        preserved inside message content.
    """
    # ── Pass 1: Role conversion ──────────────────────────────────────────────
    adapted: List[BaseMessage] = []

    for msg in messages:
        if isinstance(msg, AIMessage):
            is_own = (not convert_own) and (msg.name == current_agent_name)
            if is_own:
                adapted.append(msg)
            else:
                adapted.append(
                    HumanMessage(content=f"[{msg.name}]:\n{msg.content}")
                )
        else:
            adapted.append(msg)

    # ── Pass 2: Merge consecutive HumanMessages ───────────────────────────────
    merged: List[BaseMessage] = []
    separator = "\n\n" + "─" * 6 + "\n\n"

    for msg in adapted:
        if merged and isinstance(merged[-1], HumanMessage) and isinstance(msg, HumanMessage):
            merged[-1] = HumanMessage(
                content=_merge_human_content(merged[-1].content, msg.content, separator)
            )
        else:
            merged.append(msg)

    return merged


def _format_message_counts(messages: List[BaseMessage]) -> str:
    """Format message list as count with type breakdown."""
    counts = {"system": 0, "human": 0, "ai": 0, "tool_call": 0, "tool_result": 0}
    for m in messages:
        if isinstance(m, SystemMessage):
            counts["system"] += 1
        elif isinstance(m, HumanMessage):
            counts["human"] += 1
        elif isinstance(m, ToolMessage):
            counts["tool_result"] += 1
        elif isinstance(m, AIMessage) and getattr(m, 'tool_calls', None):
            counts["tool_call"] += 1
        elif isinstance(m, AIMessage):
            counts["ai"] += 1
    parts = [f"{v} {k}" for k, v in counts.items() if v > 0]
    return f"{len(messages)} ({', '.join(parts)})"

def _get_synthesizer_context(messages: List[BaseMessage]) -> tuple[List[BaseMessage], List[BaseMessage]]:
    """Build synthesizer's message context for parallel mode.

    Returns (conversation_history, synth_tool_chain) as separate lists so the
    caller can insert expert responses between them.

    conversation_history: everything up to and including the last HumanMessage
        (no SystemMessages). Expert tool interactions excluded.
    synth_tool_chain: synthesizer's own AIMessages + ToolMessages from the
        current round (identified by name='Synthesizer').
    """
    # Find last HumanMessage = boundary of frontend conversation history
    last_human_idx = -1
    for i, msg in enumerate(messages):
        if isinstance(msg, HumanMessage):
            last_human_idx = i

    if last_human_idx < 0:
        return [], []

    # Conversation history (no SystemMessages)
    history = [m for m in messages[:last_human_idx + 1]
               if not isinstance(m, SystemMessage)]

    # Synthesizer's own messages from current round
    synth_chain = []
    synth_started = False
    for msg in messages[last_human_idx + 1:]:
        if isinstance(msg, AIMessage) and getattr(msg, 'name', None) == "Synthesizer":
            synth_started = True
        if synth_started:
            synth_chain.append(msg)

    return history, synth_chain

# -- Shared Tools Nodes --

async def tool_node(state: MultiAgentState, config):
    """Handles ALL tool calls from the last AI message.

    Server tools execute inline. Client tools interrupt for frontend
    execution via Office.js.

    Async on purpose: MCP tools are coroutine-only StructuredTools and cannot
    be driven from a sync node (see chat_agent.tool_node).
    """
    last_msg = state["messages"][-1]

    caller = state.get("last_tool_caller")
    if caller not in ("expert", "synthesizer", "overseer"):
        raise ValueError(f"tool_node: unknown last_tool_caller {caller!r}")
    role = "expert" if caller == "expert" else "supervisor"

    server_tool_map = {t.name: t for t in (config["configurable"][f"{role}_server_tools"] or [])}
    all_client_tool_names = {t.name for t in (config["configurable"][f"{role}_client_tools"] or [])}

    print(f"[MultiAgent:Tools] Processing {len(last_msg.tool_calls)} tool call(s)")
    print(f"[MultiAgent:Tools]   Mode: {state['mode']}, Caller: {state.get('last_tool_caller', 'unknown')}")

    results = []
    for tc in last_msg.tool_calls:
        if tc["name"] in server_tool_map:
            print(f"[MultiAgent:Tools]   Server Tool: {tc['name']}")
            try:
                res = await server_tool_map[tc["name"]].ainvoke(tc["args"])
                print(f"[MultiAgent:Tools]   Result: {str(res)[:100]}...")
                results.append(ToolMessage(tool_call_id=tc["id"], content=str(res)))
            except Exception as e:
                print(f"[MultiAgent:Tools]   ERROR: {str(e)}")
                results.append(ToolMessage(tool_call_id=tc["id"], content=f"Error: {str(e)}"))
        elif tc["name"] in all_client_tool_names:
            print(f"[MultiAgent:Tools]   Client Tool PAUSE: {tc['name']}")
            tool_result_data = interrupt({
                "type": "client_tool_call",
                "name": tc["name"],
                "args": tc["args"],
                "id": tc["id"]
            })
            print(f"[MultiAgent:Tools]   Client Tool RESUME: {tc['name']} -> {str(tool_result_data)[:100]}...")
            results.append(ToolMessage(tool_call_id=tc["id"], content=str(tool_result_data)))
        else:
            available = sorted(set(server_tool_map) | all_client_tool_names)
            print(f"[MultiAgent:Tools]   WARNING: Unknown tool '{tc['name']}'")
            results.append(ToolMessage(tool_call_id=tc["id"],
                content=f"Error: Unknown tool '{tc['name']}'. Available tools: {', '.join(available)}"))

    return {"messages": results}

# -- Parallel Mode Nodes --

def parallel_expert_node(state: MultiAgentState, config):
    """Runs a single expert for parallel mode."""
    idx = state["current_expert_index"]
    model = get_model(config, "expert", idx)
    tools = get_tools_list(config, "expert")

    expert_name = f"Expert_{idx+1}"
    total_experts = len(config["configurable"]["expert_models"])

    model_name = get_model_name(model)
    print(f"[MultiAgent:ParallelExpert] Starting {expert_name} ({idx+1}/{total_experts})")
    print(f"[MultiAgent:ParallelExpert]   Model: {model.__class__.__name__} (model_name: {model_name})")
    print(f"[MultiAgent:ParallelExpert]   Tools: {[t.name for t in tools]}")

    # Experts are stateless across tasks: only see current user query
    user_messages = [m for m in state["messages"] if isinstance(m, HumanMessage)]
    print(f"[MultiAgent:ParallelExpert]   User messages: {len(user_messages)}")

    system_prompt = generate_multiagent_expert_prompt(
        expert_name, idx, total_experts, 1, False, "", "parallel", state["language"],
        tools=get_tools_list(config, "expert"),
    )
    system_prompt = inject_behavior(system_prompt, state.get("additional_system_prompt", "") or None)

    # Inject public-only cross-turn history if enabled
    if state.get("expert_full_history", False):
        cross_turn_public = _get_collab_public_history(state.get("cross_turn_history", []))
        print(f"[MultiAgent:ParallelExpert]   Cross-turn history: {len(cross_turn_public)} messages")
        system_prompt += "\n\nConversation history from prior turns is included for context. The most recent user message is your current task."
        sep = "\n\n" + "─" * 6 + "\n\n"
        if (cross_turn_public and user_messages
                and isinstance(cross_turn_public[-1], HumanMessage)
                and isinstance(user_messages[0], HumanMessage)):
            merged = HumanMessage(content=cross_turn_public[-1].content + sep + user_messages[0].content)
            history = cross_turn_public[:-1] + [merged] + user_messages[1:]
        else:
            history = cross_turn_public + user_messages
    else:
        history = user_messages

    messages = [SystemMessage(content=system_prompt)] + history

    # Trim to fit context window
    max_ctx = get_max_context_tokens(config, "expert", idx)
    messages = trim_to_fit(messages, model_name, max_ctx)

    print(f"[MultiAgent:ParallelExpert]   Invoking model...")
    model_with_tools = bind_tools_compat(model, tools)
    response = invoke_with_timeout(model_with_tools, messages, get_llm_timeout(config), label=expert_name)
    _record_cost(model, response)

    # If tool calls, add to history temporarily for execution
    if response.tool_calls:
        print(f"[MultiAgent:ParallelExpert]   Response has {len(response.tool_calls)} tool call(s): {[tc['name'] for tc in response.tool_calls]}")
        return {
            "messages": [response],
            "last_tool_caller": "expert"
        }

    # Text response: Store in separate dict
    content_text = extract_text_from_content(response.content)
    print(f"[MultiAgent:ParallelExpert]   Response text: {content_text[:100]}...")
    return {
        "messages": [response],
        "parallel_responses": {expert_name: content_text},
        "current_expert_index": idx + 1,
    }

def parallel_tool_post_processing_node(state: MultiAgentState, config):
    """Refines tool output in parallel mode."""
    idx = state["current_expert_index"]
    model = get_model(config, "expert", idx)
    tools = get_tools_list(config, "expert")

    expert_name = f"Expert_{idx+1}"
    total_experts = len(config["configurable"]["expert_models"])

    model_name = get_model_name(model)
    print(f"[MultiAgent:ParallelPostProcess] Post-processing for {expert_name}")
    print(f"[MultiAgent:ParallelPostProcess]   Model: {model.__class__.__name__} (model_name: {model_name})")

    system_prompt = generate_multiagent_expert_prompt(
        expert_name, idx, total_experts, 1, False, "", "parallel", state["language"],
        tools=get_tools_list(config, "expert"),
    )

    # Experts are stateless across tasks: user messages + own tool chain only
    user_messages = [m for m in state["messages"] if isinstance(m, HumanMessage)]
    expert_tool_chain = _get_current_expert_tool_chain(state["messages"])

    # Inject public-only cross-turn history if enabled
    if state.get("expert_full_history", False):
        cross_turn_public = _get_collab_public_history(state.get("cross_turn_history", []))
        system_prompt += "\n\nConversation history from prior turns is included for context. The most recent user message is your current task."
        sep = "\n\n" + "─" * 6 + "\n\n"
        if (cross_turn_public and user_messages
                and isinstance(cross_turn_public[-1], HumanMessage)
                and isinstance(user_messages[0], HumanMessage)):
            merged = HumanMessage(content=cross_turn_public[-1].content + sep + user_messages[0].content)
            history = cross_turn_public[:-1] + [merged] + user_messages[1:]
        else:
            history = cross_turn_public + user_messages
    else:
        history = user_messages

    messages = [SystemMessage(content=system_prompt)] + history + expert_tool_chain
    print(f"[MultiAgent:ParallelPostProcess]   Message history: {_format_message_counts(messages)}")

    # Trim to fit context window
    max_ctx = get_max_context_tokens(config, "expert", idx)
    messages = trim_to_fit(messages, model_name, max_ctx)

    print(f"[MultiAgent:ParallelPostProcess]   Invoking model for refinement...")
    model_with_tools = bind_tools_compat(model, tools)
    response = invoke_with_timeout(model_with_tools, messages, get_llm_timeout(config), label=f"{expert_name}:PostProcess")
    _record_cost(model, response)

    # If more tool calls, track caller for routing
    if response.tool_calls:
        print(f"[MultiAgent:ParallelPostProcess]   Response has {len(response.tool_calls)} more tool call(s): {[tc['name'] for tc in response.tool_calls]}")
        return {
            "messages": [response],
            "last_tool_caller": "expert"
        }

    # Text response: finalize expert output
    content_text = extract_text_from_content(response.content)
    print(f"[MultiAgent:ParallelPostProcess]   Final response: {content_text[:100]}...")
    print(f"[MultiAgent:ParallelPostProcess]   Moving to next expert (index {idx+1})")
    return {
        "messages": [response],
        "parallel_responses": {expert_name: content_text},
        "current_expert_index": idx + 1
    }

# -- Async Parallel Expert Execution (outside LangGraph) --

async def _run_single_expert_async(
    idx: int,
    model: BaseChatModel,
    server_tools: list,
    client_tool_names: set[str],
    all_tools: list,
    broker: ToolBroker,
    total_experts: int,
    language: str,
    expert_full_history: bool,
    cross_turn_history: list[BaseMessage],
    user_messages: list[BaseMessage],
    max_context_tokens: int,
    llm_timeout: int,
    max_tool_rounds: int,
    additional_system_prompt: str = "",
) -> tuple[str, str, list[dict], dict | None]:
    """Run a single expert asynchronously outside LangGraph.

    Server tools execute inline. Client tools suspend on ToolBroker futures.
    Returns (expert_name, response_text, buffered_sse_events, cost). ``cost``
    aggregates this expert's own tool-round LLM calls into one same-bubble,
    same-speaker total (never merged with any other expert's cost).
    On failure, calls broker.expert_completed() and re-raises.
    """
    expert_name = f"Expert_{idx+1}"
    tool_events: list[dict] = []
    expert_costs: list[dict | None] = []

    try:
        model_name = get_model_name(model)
        print(f"[MultiAgent:AsyncExpert] Starting {expert_name} ({idx+1}/{total_experts})")
        print(f"[MultiAgent:AsyncExpert]   Model: {model.__class__.__name__} ({model_name})")

        # Build system prompt (same as parallel_expert_node)
        system_prompt = generate_multiagent_expert_prompt(
            expert_name, idx, total_experts, 1, False, "", "parallel", language,
            tools=all_tools,
        )
        system_prompt = inject_behavior(system_prompt, additional_system_prompt or None)

        # Build message history (same logic as parallel_expert_node)
        if expert_full_history:
            cross_turn_public = _get_collab_public_history(cross_turn_history)
            system_prompt += "\n\nConversation history from prior turns is included for context. The most recent user message is your current task."
            sep = "\n\n" + "─" * 6 + "\n\n"
            if (cross_turn_public and user_messages
                    and isinstance(cross_turn_public[-1], HumanMessage)
                    and isinstance(user_messages[0], HumanMessage)):
                merged = HumanMessage(content=cross_turn_public[-1].content + sep + user_messages[0].content)
                history = cross_turn_public[:-1] + [merged] + user_messages[1:]
            else:
                history = cross_turn_public + user_messages
        else:
            history = list(user_messages)

        messages = [SystemMessage(content=system_prompt)] + history
        messages = trim_to_fit(messages, model_name, max_context_tokens)

        # Bind ALL tools (same as sequential mode)
        if all_tools:
            model_with_tools = bind_tools_compat(model, all_tools)
        else:
            model_with_tools = model

        server_tool_map = {t.name: t for t in server_tools}

        for tool_round in range(max_tool_rounds):
            print(f"[MultiAgent:AsyncExpert]   {expert_name} round {tool_round+1}")
            response = await ainvoke_with_timeout(
                model_with_tools, messages, llm_timeout, label=expert_name
            )
            expert_costs.append(_append_cost(model, response))

            if not response.tool_calls:
                content_text = extract_text_from_content(response.content)
                if not content_text and tool_round == 0:
                    print(f"[MultiAgent:AsyncExpert]   {expert_name}: empty response, retrying...")
                    continue
                if not content_text:
                    content_text = "(Expert provided tool results but no final summary.)"
                print(f"[MultiAgent:AsyncExpert]   {expert_name} done: {content_text[:100]}...")
                broker.expert_completed()
                return expert_name, content_text, tool_events, pricing.aggregate_costs(expert_costs)

            # Process tool calls
            print(f"[MultiAgent:AsyncExpert]   {expert_name} tool calls: {[tc['name'] for tc in response.tool_calls]}")
            tool_results = []
            for tc in response.tool_calls:
                tool_events.append({
                    "event": "tool_call",
                    "data": {"name": tc["name"], "args": tc["args"], "speaker": expert_name}
                })

                if tc["name"] in server_tool_map:
                    # Server tool: execute inline
                    try:
                        res = await server_tool_map[tc["name"]].ainvoke(tc["args"])
                        result_str = str(res)
                    except Exception as e:
                        result_str = f"Error: {str(e)}"
                    tool_results.append(ToolMessage(tool_call_id=tc["id"], content=result_str))
                elif tc["name"] in client_tool_names:
                    # Client tool: suspend on broker future
                    result_str = await broker.request_client_tool(expert_name, tc)
                    tool_results.append(ToolMessage(tool_call_id=tc["id"], content=result_str))
                else:
                    available = sorted(set(server_tool_map) | client_tool_names)
                    result_str = f"Error: Unknown tool '{tc['name']}'. Available tools: {', '.join(available)}"
                    tool_results.append(ToolMessage(tool_call_id=tc["id"], content=result_str))

            messages.append(response)
            messages.extend(tool_results)

        raise TimeoutError(f"{expert_name} exceeded max tool rounds ({max_tool_rounds})")

    except Exception:
        broker.expert_completed()
        raise


def synthesizer_node(state: MultiAgentState, config):
    """Combines parallel outputs."""
    model = get_model(config, "synthesizer")
    tools = get_tools_list(config, "supervisor")

    model_name = get_model_name(model)
    print(f"[MultiAgent:Synthesizer] Starting synthesis")
    print(f"[MultiAgent:Synthesizer]   Model: {model.__class__.__name__} (model_name: {model_name})")
    print(f"[MultiAgent:Synthesizer]   Tools: {[t.name for t in tools]}")
    print(f"[MultiAgent:Synthesizer]   Expert responses to combine: {list(state['parallel_responses'].keys())}")

    prompt = generate_multiagent_synthesizer_prompt(state["language"], tools=tools)
    prompt = inject_behavior(prompt, state.get("additional_system_prompt", "") or None)

    # Build expert responses as text for a HumanMessage
    expert_data = [{"expert": k, "response": v} for k, v in state["parallel_responses"].items()]
    expert_text = format_expert_responses_message(expert_data)

    # Conversation history (ends with user HumanMessage) + synthesizer's own tool chain
    cross_turn = state.get("cross_turn_history", [])
    conv_history, synth_tool_chain = _get_synthesizer_context(state["messages"])

    # Merge expert responses into last HumanMessage (the user query)
    # Same pattern as collaborative: consecutive HumanMessages get merged
    sep = "\n\n" + "─" * 6 + "\n\n"
    if conv_history and isinstance(conv_history[-1], HumanMessage):
        conv_history[-1] = HumanMessage(
            content=_merge_human_content(conv_history[-1].content, expert_text, sep)
        )
    else:
        conv_history.append(HumanMessage(content=expert_text))

    # Cross-turn boundary merge (same as overseer_node / final_answer_node)
    if (cross_turn and conv_history
            and isinstance(cross_turn[-1], HumanMessage)
            and isinstance(conv_history[0], HumanMessage)):
        merged = HumanMessage(content=_merge_human_content(cross_turn[-1].content, conv_history[0].content, sep))
        history = cross_turn[:-1] + [merged] + conv_history[1:]
    else:
        history = cross_turn + conv_history

    messages = [SystemMessage(content=prompt)] + history + synth_tool_chain

    # Trim to fit context window
    max_ctx = get_max_context_tokens(config, "synthesizer")
    messages = trim_to_fit(messages, model_name, max_ctx)

    print(f"[MultiAgent:Synthesizer]   Invoking model...")
    model_with_tools = bind_tools_compat(model, tools)
    response = invoke_with_timeout(model_with_tools, messages, get_llm_timeout(config), label="Synthesizer")
    _record_cost(model, response)

    # Tag the synthesizer response
    response.name = "Synthesizer"

    # Track caller for routing
    if response.tool_calls:
        print(f"[MultiAgent:Synthesizer]   Response has {len(response.tool_calls)} tool call(s): {[tc['name'] for tc in response.tool_calls]}")
        return {
            "messages": [response],
            "last_tool_caller": "synthesizer"
        }

    content_text = extract_text_from_content(response.content)
    print(f"[MultiAgent:Synthesizer]   Final response: {content_text[:100]}...")
    return {"messages": [response]}

# -- Collaborative Mode Nodes --

def collab_expert_node(state: MultiAgentState, config):
    """Runs the current expert in the collaborative cycle.

    Combined mode (default): Binds both tools AND structured output (ExpertOutput)
    on a single LLM call. When the model calls tools, the structured output
    constraint doesn't apply. When the model responds with text (no tool calls),
    the response is JSON conforming to ExpertOutput.

    Legacy mode: Binds tools only (no structured output). Free-text responses
    are parsed inline for <public>/<private> XML tags. If parsing fails, a cheap
    formatter model extracts the structured output.
    """
    idx = state["current_expert_index"]
    model = get_model(config, "expert", idx)
    tools = get_tools_list(config, "expert")
    legacy_mode = config["configurable"].get("legacy_mode", False)

    expert_name = f"Expert_{idx+1}"
    total_experts = len(config["configurable"]["expert_models"])
    memory = state["expert_memories"].get(str(idx), "")

    model_name = get_model_name(model)
    mode_label = "legacy" if legacy_mode else "combined"
    print(f"[MultiAgent:CollabExpert] Starting {expert_name} ({idx+1}/{total_experts}) [{mode_label}]")
    print(f"[MultiAgent:CollabExpert]   Round: {state['current_round']}/{state['max_rounds']}")
    print(f"[MultiAgent:CollabExpert]   Model: {model.__class__.__name__} (model_name: {model_name})")
    print(f"[MultiAgent:CollabExpert]   Tools: {[t.name for t in tools]}")
    print(f"[MultiAgent:CollabExpert]   Memory: {memory[:50] if memory else 'None'}...")

    system_prompt = generate_multiagent_expert_prompt(
        expert_name, idx, total_experts, state["current_round"],
        True, memory, "collaborative", state["language"],
        legacy_mode=legacy_mode,
        tools=tools,
    )
    system_prompt = inject_behavior(system_prompt, state.get("additional_system_prompt", "") or None)

    # Current task discussion + own tool chain
    public_history = _get_collab_public_history(state["messages"])
    public_history = _adapt_collab_history_for_expert(public_history, expert_name)
    own_tool_chain = _get_current_expert_tool_chain(state["messages"])

    # Inject public-only cross-turn history if enabled
    if state.get("expert_full_history", False):
        cross_turn_public = _get_collab_public_history(state.get("cross_turn_history", []))
        print(f"[MultiAgent:CollabExpert]   Cross-turn history: {len(cross_turn_public)} messages")
        system_prompt += "\n\nConversation history from prior turns is included for context. The most recent user message is your current task."
        sep = "\n\n" + "─" * 6 + "\n\n"
        if (cross_turn_public and public_history
                and isinstance(cross_turn_public[-1], HumanMessage)
                and isinstance(public_history[0], HumanMessage)):
            merged = HumanMessage(content=_merge_human_content(cross_turn_public[-1].content, public_history[0].content, sep))
            history = cross_turn_public[:-1] + [merged] + public_history[1:]
        else:
            history = cross_turn_public + public_history
    else:
        history = public_history

    messages = [SystemMessage(content=system_prompt)] + history + own_tool_chain
    print(f"[MultiAgent:CollabExpert]   Message history: {_format_message_counts(messages)}")

    # Trim to fit context window
    max_ctx = get_max_context_tokens(config, "expert", idx)
    messages = trim_to_fit(messages, model_name, max_ctx)

    if legacy_mode:
        # Legacy mode Step 1: tools only, no structured output
        print(f"[MultiAgent:CollabExpert]   Invoking model (tools only, legacy mode)...")
        if tools:
            bound_model = bind_tools_compat(model, tools)
        else:
            bound_model = model
        expert_cost = None
        for empty_attempt in range(MAX_EMPTY_RETRIES + 1):
            response = invoke_with_timeout(bound_model, messages, get_llm_timeout(config), label=expert_name)
            expert_cost = _record_cost(model, response)
            print(f"[MultiAgent:CollabExpert]   Stop reason: {_get_stop_reason(response)}")
            response.name = expert_name

            if response.tool_calls:
                print(f"[MultiAgent:CollabExpert]   Response has {len(response.tool_calls)} tool call(s): {[tc['name'] for tc in response.tool_calls]}")
                return {
                    "messages": [response],
                    "last_tool_caller": "expert"
                }

            # Free text: try inline tag parsing, then formatter fallback
            content_text = extract_text_from_content(response.content)
            if content_text:
                print(f"[MultiAgent:CollabExpert]   Free text response (legacy): {content_text[:200]}...")
                break

            # Empty content — retry or raise
            if empty_attempt < MAX_EMPTY_RETRIES:
                print(f"[MultiAgent:CollabExpert]   WARNING: Empty content (attempt {empty_attempt+1}/{MAX_EMPTY_RETRIES+1}), retrying...")
            else:
                _dump_empty_content_debug(messages, response, model, tools, expert_name)
                raise ValueError(f"{expert_name} returned empty content in legacy mode after {MAX_EMPTY_RETRIES+1} attempts. stop_reason={_get_stop_reason(response)}, content type={type(response.content).__name__}, repr={repr(response.content)[:500]}")

        # Step A: Try parsing <public>/<private> XML tags
        output = _parse_expert_tags(content_text)

        if output is None:
            # Step B: Tags not found — use cheap formatter model
            print(f"[MultiAgent:CollabExpert]   Tag parsing failed, using formatter model...")
            formatter_model_obj = config["configurable"].get("formatter_model")
            if formatter_model_obj is None:
                raise ValueError(
                    f"{expert_name} response did not contain valid <public>/<private> tags "
                    f"and no formatter model is configured. Configure a Formatter Model in "
                    f"Settings -> Multi-Agent. Response preview: {content_text[:300]}"
                )
            formatter_model_name = get_model_name(formatter_model_obj)
            print(f"[MultiAgent:CollabExpert]   Formatter: {formatter_model_obj.__class__.__name__} ({formatter_model_name})")

            # include_raw=True is required to recover usage_metadata from the raw AIMessage
            # for cost accounting — do not "simplify" this back to a bare parsed object.
            structured_formatter = with_structured_output_compat(
                formatter_model_obj, ExpertOutput, include_raw=True
            )
            format_messages = [HumanMessage(content=(
                f"Extract the public response and private notes from the text below.\n"
                f"- public_response: The expert's analysis and recommendations (visible to others)\n"
                f"- private_memory: Brief personal notes to carry over to the next round (not shared)\n\n"
                f"---\n\n"
                f"{content_text}\n"
            ))]
            formatted = invoke_with_timeout(
                structured_formatter, format_messages, get_llm_timeout(config), label=f"{expert_name}_formatter"
            )
            formatter_cost = _record_cost(formatter_model_obj, formatted["raw"])
            # Same-bubble merge: this expert turn cost two LLM calls (the expert
            # itself + the formatter fallback), both billed to one public bubble.
            expert_cost = pricing.aggregate_costs([expert_cost, formatter_cost])
            output = formatted["parsed"]
            if output is None:
                raise ValueError(
                    f"{expert_name} formatter model failed to parse a valid ExpertOutput "
                    f"(parsing_error={formatted['parsing_error']!r}). Configure a different "
                    f"Formatter Model in Settings -> Multi-Agent. Raw response preview: "
                    f"{extract_text_from_content(formatted['raw'].content)[:300]}"
                )
            print(f"[MultiAgent:CollabExpert]   Formatter extracted - Public: {output.public_response[:200]}...")
            print(f"[MultiAgent:CollabExpert]   Formatter extracted - Memory: {output.private_memory[:100]}...")
        else:
            print(f"[MultiAgent:CollabExpert]   Tag parsing succeeded")
            print(f"[MultiAgent:CollabExpert]   Public response: {output.public_response[:200]}...")
            print(f"[MultiAgent:CollabExpert]   Private memory: {output.private_memory[:100]}...")

        # Create XML-tagged message for shared history (same as combined mode)
        public_content = f"<{expert_name}>\n{output.public_response}\n</{expert_name}>"
        public_msg = AIMessage(content=public_content, name=expert_name)
        public_msg.response_metadata["wordllms_cost"] = expert_cost

        next_idx = idx + 1
        print(f"[MultiAgent:CollabExpert]   Moving to next expert (index {next_idx})")

        return {
            "messages": [public_msg],
            "expert_memories": {str(idx): output.private_memory},
            "current_expert_index": next_idx
        }
    else:
        # Combined mode: bind both tools and structured output schema on a single call
        print(f"[MultiAgent:CollabExpert]   Invoking model (tools + structured output)...")
        bound_model = bind_tools_and_schema(model, tools, ExpertOutput)
        expert_cost = None
        for empty_attempt in range(MAX_EMPTY_RETRIES + 1):
            response = invoke_with_timeout(bound_model, messages, get_llm_timeout(config), label=expert_name)
            expert_cost = _record_cost(model, response)
            print(f"[MultiAgent:CollabExpert]   Stop reason: {_get_stop_reason(response)}")

            # Tag message with expert name
            response.name = expert_name

            # Tool calls: route to tool execution (structured output doesn't apply)
            if response.tool_calls:
                print(f"[MultiAgent:CollabExpert]   Response has {len(response.tool_calls)} tool call(s): {[tc['name'] for tc in response.tool_calls]}")
                return {
                    "messages": [response],
                    "last_tool_caller": "expert"
                }

            # Text response: parse structured JSON output
            raw_json = extract_text_from_content(response.content)
            if raw_json:
                print(f"[MultiAgent:CollabExpert]   Raw JSON response: {raw_json[:200]}...")
                break

            # Empty content — retry or raise
            if empty_attempt < MAX_EMPTY_RETRIES:
                print(f"[MultiAgent:CollabExpert]   WARNING: Empty content (attempt {empty_attempt+1}/{MAX_EMPTY_RETRIES+1}), retrying...")
            else:
                print(f"[MultiAgent:CollabExpert]   ERROR: Empty text extracted from response")
                print(f"[MultiAgent:CollabExpert]   response.content type={type(response.content).__name__}, repr={repr(response.content)[:500]}")
                print(f"[MultiAgent:CollabExpert]   response_metadata: {response.response_metadata}")
                _dump_empty_content_debug(messages, response, model, tools, expert_name)
                raise ValueError(f"{expert_name} returned empty content (no text to parse as JSON) after {MAX_EMPTY_RETRIES+1} attempts. stop_reason={_get_stop_reason(response)}, content type={type(response.content).__name__}, repr={repr(response.content)[:500]}")
        output = ExpertOutput.model_validate_json(raw_json)

        print(f"[MultiAgent:CollabExpert]   Public response: {output.public_response[:200]}...")
        print(f"[MultiAgent:CollabExpert]   Private memory: {output.private_memory[:100]}...")

        # Create XML-tagged message for shared history
        public_content = f"<{expert_name}>\n{output.public_response}\n</{expert_name}>"
        public_msg = AIMessage(content=public_content, name=expert_name)
        public_msg.response_metadata["wordllms_cost"] = expert_cost

        next_idx = idx + 1
        print(f"[MultiAgent:CollabExpert]   Moving to next expert (index {next_idx})")

        return {
            "messages": [public_msg],
            "expert_memories": {str(idx): output.private_memory},
            "current_expert_index": next_idx
        }


def overseer_node(state: MultiAgentState, config):
    """Overseer evaluates the round."""
    model = get_model(config, "overseer")
    total_experts = len(config["configurable"]["expert_models"])

    model_name = get_model_name(model)
    print(f"[MultiAgent:Overseer] Evaluating round {state['current_round']}/{state['max_rounds']}")
    print(f"[MultiAgent:Overseer]   Model: {model.__class__.__name__} (model_name: {model_name})")

    system_prompt = generate_multiagent_overseer_prompt(
        total_experts, state["current_round"], state["max_rounds"], state["language"]
    )
    system_prompt = inject_behavior(system_prompt, state.get("additional_system_prompt", "") or None)

    cross_turn = state.get("cross_turn_history", [])
    public_history = _get_collab_public_history(state["messages"])
    adapted_public = _adapt_collab_history_for_expert(public_history, "Overseer", convert_own=True)
    # Cross-turn history + public history only (no tool interactions)
    sep = "\n\n" + "─" * 6 + "\n\n"
    if (cross_turn and adapted_public
            and isinstance(cross_turn[-1], HumanMessage)
            and isinstance(adapted_public[0], HumanMessage)):
        merged_boundary = HumanMessage(content=_merge_human_content(cross_turn[-1].content, adapted_public[0].content, sep))
        history = cross_turn[:-1] + [merged_boundary] + adapted_public[1:]
        print(f"[MultiAgent:Overseer] adapted cross-turn content")
    else:
        history = cross_turn + adapted_public
    messages = [SystemMessage(content=system_prompt)] + history

    print(f"[MultiAgent:Overseer]   Message history: {_format_message_counts(messages)}")

    # Trim to fit context window
    max_ctx = get_max_context_tokens(config, "overseer")
    messages = trim_to_fit(messages, model_name, max_ctx)

    print(f"[MultiAgent:Overseer]   Invoking decider...")
    # include_raw=True is required to recover usage_metadata from the raw AIMessage
    # for cost accounting — do not "simplify" this back to a bare parsed object.
    decider = with_structured_output_compat(model, OverseerDecision, include_raw=True)
    decided = invoke_with_timeout(decider, messages, get_llm_timeout(config), label="Overseer")
    overseer_cost = _record_cost(model, decided["raw"])
    output: OverseerDecision = decided["parsed"]
    if output is None:
        raise ValueError(
            f"Overseer model failed to parse a valid OverseerDecision "
            f"(parsing_error={decided['parsing_error']!r}). Raw response preview: "
            f"{extract_text_from_content(decided['raw'].content)[:300]}"
        )

    print(f"[MultiAgent:Overseer]   Decision: {output.decision}")
    print(f"[MultiAgent:Overseer]   Reasoning: {output.reasoning_feedback[:100]}...")

    # Store decision + reasoning so final_answer model has useful context
    decision_content = f"{output.decision}: {output.reasoning_feedback}"
    feedback_msg = AIMessage(content=decision_content, name="Overseer")
    feedback_msg.response_metadata["wordllms_cost"] = overseer_cost

    if output.decision == "CONCLUDE" or state["current_round"] >= state["max_rounds"]:
        print(f"[MultiAgent:Overseer]   -> Moving to final_answer")
        return {
            "messages": [feedback_msg],
            "next_node": "final_answer"
        }
    else:
        print(f"[MultiAgent:Overseer]   -> Starting round {state['current_round'] + 1}")
        return {
            "messages": [feedback_msg],
            "next_node": "expert_loop",
            "current_round": state["current_round"] + 1,
            "current_expert_index": 0
        }

def final_answer_node(state: MultiAgentState, config):
    """Produces the final text response."""
    model = get_model(config, "overseer")
    tools = get_tools_list(config, "supervisor")

    model_name = get_model_name(model)
    print(f"[MultiAgent:FinalAnswer] Starting final answer generation")
    print(f"[MultiAgent:FinalAnswer]   Model: {model.__class__.__name__} (model_name: {model_name})")
    print(f"[MultiAgent:FinalAnswer]   Tools: {[t.name for t in tools]}")

    system_prompt = generate_multiagent_overseer_final_prompt(state["language"], tools=tools)
    system_prompt = inject_behavior(system_prompt, state.get("additional_system_prompt", "") or None)

    # Cross-turn history + public history + own tool chain (final_answer uses write tools)
    cross_turn = state.get("cross_turn_history", [])
    public_history = _get_collab_public_history(state["messages"])    
    adapted_public = _adapt_collab_history_for_expert(public_history, "Overseer", convert_own=True)    
    own_tool_chain = _get_current_expert_tool_chain(state["messages"])    
    sep = "\n\n" + "─" * 6 + "\n\n"
    if (cross_turn and adapted_public
            and isinstance(cross_turn[-1], HumanMessage)
            and isinstance(adapted_public[0], HumanMessage)):
        merged_boundary = HumanMessage(content=_merge_human_content(cross_turn[-1].content, adapted_public[0].content, sep))
        history = cross_turn[:-1] + [merged_boundary] + adapted_public[1:]
        print(f"[MultiAgent:FinalAnswer]   Adapted cross-turn content")
    else:
        history = cross_turn + adapted_public
    messages = [SystemMessage(content=system_prompt)] + history + own_tool_chain
    print(f"[MultiAgent:FinalAnswer]   Message history: {_format_message_counts(messages)}")

    # Trim to fit context window
    max_ctx = get_max_context_tokens(config, "overseer")
    messages = trim_to_fit(messages, model_name, max_ctx)

    print(f"[MultiAgent:FinalAnswer]   Invoking model...")
    model_with_tools = bind_tools_compat(model, tools)
    response = invoke_with_timeout(model_with_tools, messages, get_llm_timeout(config), label="FinalAnswer")
    _record_cost(model, response)
    response.name = "Overseer"

    # Track caller for routing
    if response.tool_calls:
        print(f"[MultiAgent:FinalAnswer]   Response has {len(response.tool_calls)} tool call(s): {[tc['name'] for tc in response.tool_calls]}")
        return {
            "messages": [response],
            "last_tool_caller": "overseer"
        }

    content_text = extract_text_from_content(response.content)
    print(f"[MultiAgent:FinalAnswer]   Final response: {content_text[:100]}...")
    return {"messages": [response]}

# --- 4. Routing Logic ---

def route_parallel(state: MultiAgentState, config):
    last_msg = state["messages"][-1]

    if isinstance(last_msg, AIMessage) and last_msg.tool_calls:
        print(f"[MultiAgent:Route:Parallel] -> tools ({last_msg.tool_calls[0]['name']})")
        return "tools"

    # No tool calls: check if more experts need to run or move to synthesizer
    current_idx = state["current_expert_index"]
    total_experts = len(config["configurable"]["expert_models"])

    if current_idx < total_experts:
        print(f"[MultiAgent:Route:Parallel] -> parallel_expert (expert {current_idx+1}/{total_experts})")
        return "parallel_expert"
    print(f"[MultiAgent:Route:Parallel] -> synthesizer (all experts done)")
    return "synthesizer"

def route_collaborative(state: MultiAgentState, config):
    """Route after collab_expert: tools, next expert, or overseer."""
    last_msg = state["messages"][-1]

    if isinstance(last_msg, AIMessage) and last_msg.tool_calls:
        print(f"[MultiAgent:Route:Collaborative] -> tools ({last_msg.tool_calls[0]['name']})")
        return "tools"

    # Both legacy and combined: expert finished. Check if more experts remain.
    current_idx = state["current_expert_index"]
    total_experts = len(config["configurable"]["expert_models"])

    if current_idx < total_experts:
        print(f"[MultiAgent:Route:Collaborative] -> collab_expert (expert {current_idx+1}/{total_experts})")
        return "collab_expert"
    print(f"[MultiAgent:Route:Collaborative] -> overseer (all experts done)")
    return "overseer"

def route_overseer(state: MultiAgentState):
    next_node = state["next_node"]
    print(f"[MultiAgent:Route:Overseer] -> {next_node}")
    return next_node

def route_synthesizer(state: MultiAgentState):
    """Route synthesizer output - check for tool calls or end."""
    last_msg = state["messages"][-1]

    if isinstance(last_msg, AIMessage) and last_msg.tool_calls:
        print(f"[MultiAgent:Route:Synthesizer] -> tools ({last_msg.tool_calls[0]['name']})")
        return "tools"

    print(f"[MultiAgent:Route:Synthesizer] -> end (no tool calls)")
    return "end"

def route_final_answer(state: MultiAgentState):
    """Route final_answer output - check for tool calls or end."""
    last_msg = state["messages"][-1]

    if isinstance(last_msg, AIMessage) and last_msg.tool_calls:
        print(f"[MultiAgent:Route:FinalAnswer] -> tools ({last_msg.tool_calls[0]['name']})")
        return "tools"

    print(f"[MultiAgent:Route:FinalAnswer] -> end (no tool calls)")
    return "end"

def route_start(state: MultiAgentState, config):
    mode = state["mode"]
    print(f"[MultiAgent:Route:Start] Mode: {mode}")
    if mode == "parallel":
        # If experts already completed (async parallel pre-computed), skip to synthesizer
        total_experts = len(config["configurable"]["expert_models"])
        if state["parallel_responses"] and state["current_expert_index"] >= total_experts:
            print(f"[MultiAgent:Route:Start] -> synthesizer (experts pre-completed)")
            return "synthesizer_direct"
        print(f"[MultiAgent:Route:Start] -> parallel_expert")
        return "parallel_router"
    print(f"[MultiAgent:Route:Start] -> collab_expert")
    return "collab_router"


def route_after_tools(state: MultiAgentState):
    """Route tool results back to the correct mode-specific node."""
    caller = state.get("last_tool_caller", "expert")
    mode = state["mode"]

    print(f"[MultiAgent:Route:AfterTools] Caller: {caller}, Mode: {mode}")

    if caller == "synthesizer":
        print(f"[MultiAgent:Route:AfterTools] -> synthesizer")
        return "synthesizer"
    elif caller == "overseer":
        print(f"[MultiAgent:Route:AfterTools] -> final_answer")
        return "final_answer"
    else:  # expert
        if mode == "parallel":
            print(f"[MultiAgent:Route:AfterTools] -> parallel_post_process")
            return "parallel_post_process"
        print(f"[MultiAgent:Route:AfterTools] -> collab_expert")
        return "collab_expert"

# --- 5. Graph Construction ---

def _build_graph():
    """Build and compile the unified multiagent graph.

    Both legacy and combined collaborative modes use the same graph structure.
    The legacy vs combined distinction is handled inside collab_expert_node.
    """
    workflow = StateGraph(MultiAgentState)

    # Nodes
    workflow.add_node("tools", tool_node)

    workflow.add_node("parallel_expert", parallel_expert_node, retry_policy=LLM_RETRY_POLICY)
    workflow.add_node("parallel_post_process", parallel_tool_post_processing_node, retry_policy=LLM_RETRY_POLICY)
    workflow.add_node("synthesizer", synthesizer_node, retry_policy=LLM_RETRY_POLICY)

    workflow.add_node("collab_expert", collab_expert_node, retry_policy=LLM_RETRY_POLICY)
    workflow.add_node("overseer", overseer_node, retry_policy=LLM_RETRY_POLICY)
    workflow.add_node("final_answer", final_answer_node, retry_policy=LLM_RETRY_POLICY)

    # Edges
    workflow.add_conditional_edges(START, route_start, {
        "parallel_router": "parallel_expert",
        "synthesizer_direct": "synthesizer",  # Skip experts (async parallel pre-computed)
        "collab_router": "collab_expert"
    })

    # Parallel
    workflow.add_conditional_edges("parallel_expert", route_parallel, {
        "tools": "tools",
        "parallel_post_process": "parallel_post_process",
        "parallel_expert": "parallel_expert",
        "synthesizer": "synthesizer"
    })
    workflow.add_conditional_edges("tools", route_after_tools, {
        "parallel_post_process": "parallel_post_process",
        "collab_expert": "collab_expert",
        "synthesizer": "synthesizer",
        "final_answer": "final_answer"
    })
    workflow.add_conditional_edges("parallel_post_process", route_parallel, {
        "tools": "tools",
        "parallel_expert": "parallel_expert",
        "synthesizer": "synthesizer"
    })
    workflow.add_conditional_edges("synthesizer", route_synthesizer, {
        "tools": "tools",
        "end": END
    })

    # Collaborative (unified for both legacy and combined modes)
    workflow.add_conditional_edges("collab_expert", route_collaborative, {
        "tools": "tools",
        "collab_expert": "collab_expert",
        "overseer": "overseer"
    })

    workflow.add_conditional_edges("overseer", route_overseer, {
        "final_answer": "final_answer",
        "expert_loop": "collab_expert"
    })
    workflow.add_conditional_edges("final_answer", route_final_answer, {
        "tools": "tools",
        "end": END
    })

    return workflow.compile(checkpointer=MemorySaver())


# Single compiled graph (both legacy and combined use same structure)
graph = _build_graph()


def _get_graph(legacy: bool = False):
    """Select the compiled graph. Now unified for both modes."""
    return graph

# --- 6. Helper: Stream Processor ---

async def _process_multiagent_stream(event_stream, valid_tool_names: set[str] | None = None):
    """Process LangGraph events and yield complete message/tool_call events.

    No token-by-token streaming: each 'message' event is a complete, self-contained
    text bubble. Each 'tool_call' event is a complete tool invocation. The frontend
    creates one GUI bubble per event with no accumulation logic.
    """
    current_speaker = None
    current_round = None  # Track round number for collaborative mode

    async for event in event_stream:
        # Track speaker changes on chain start
        if event["event"] == "on_chain_start":
            node = event.get("metadata", {}).get("langgraph_node", "")
            input_data = event["data"].get("input")

            if node == "parallel_expert":
                expert_idx = input_data.get("current_expert_index", 0) if isinstance(input_data, dict) else 0
                current_speaker = f"Expert_{expert_idx + 1}"
            elif node == "parallel_post_process":
                if isinstance(input_data, dict):
                    expert_idx = input_data.get("current_expert_index", 0)
                    current_speaker = f"Expert_{expert_idx + 1}"
            elif node == "tools":
                if isinstance(input_data, dict):
                    caller = input_data.get("last_tool_caller", "expert")
                    if caller == "expert":
                        expert_idx = input_data.get("current_expert_index", 0)
                        current_speaker = f"Expert_{expert_idx + 1}"
                    elif caller == "synthesizer":
                        current_speaker = "Synthesizer"
                    elif caller == "overseer":
                        current_speaker = "Overseer"
            elif node == "synthesizer":
                current_speaker = "Synthesizer"
            elif node == "collab_expert":
                expert_idx = input_data.get("current_expert_index", 0) if isinstance(input_data, dict) else 0
                current_speaker = f"Expert_{expert_idx + 1}"
                current_round = input_data.get("current_round", 1) if isinstance(input_data, dict) else 1
            elif node == "overseer":
                current_speaker = "Overseer"
            elif node == "final_answer":
                current_speaker = "Overseer"

        elif event["event"] == "on_tool_start":
            tool_name = event.get("name", "?")
            if valid_tool_names is not None and tool_name not in valid_tool_names:
                print(f"[MultiAgentStream] SKIP unknown tool_call: {tool_name}")
                continue
            if not current_speaker:
                raise ValueError(f"[MultiAgentStream] BUG: Emitting tool_call with speaker=None (tool={tool_name}). Every multiagent event must have a valid speaker.")
            yield {"event": "tool_call", "data": {"name": tool_name, "args": event.get("data", {}).get("input"), "speaker": current_speaker}}

        elif event["event"] == "on_chain_end":
            node = event.get("metadata", {}).get("langgraph_node", "")
            output = event["data"].get("output")

            # Only process dict outputs (node-level), skip string outputs (model-level)
            if not isinstance(output, dict):
                continue

            msgs = output.get("messages", [])
            parallel_resp = output.get("parallel_responses", {})

            # Per-call cost stashed onto the response by _record_cost, read back here
            # so each bubble carries its own price instead of a single turn-level sum.
            msg_cost = msgs[0].response_metadata.get("wordllms_cost") if msgs else None

            if node == "parallel_expert":
                if parallel_resp:
                    # No tool calls — emit complete expert response from parallel_responses
                    expert_name = list(parallel_resp.keys())[0]
                    content_text = list(parallel_resp.values())[0]
                    if content_text:
                        yield {"event": "message", "data": {"content": content_text, "speaker": expert_name, "cost": msg_cost}}
                elif msgs:
                    # Has tool calls — emit pre-tool text if any (e.g. "Let me search...")
                    content = extract_text_from_content(msgs[0].content)
                    if content:
                        if not current_speaker:
                            raise ValueError(f"[MultiAgentStream] BUG: Emitting message with speaker=None (node=parallel_expert). Every multiagent event must have a valid speaker.")
                        yield {"event": "message", "data": {"content": content, "speaker": current_speaker, "cost": msg_cost}}

            elif node == "parallel_post_process":
                if parallel_resp:
                    # Final response (no more tools) — emit from messages
                    expert_name = list(parallel_resp.keys())[0]
                    content_text = extract_text_from_content(msgs[0].content) if msgs else ""
                    if content_text:
                        yield {"event": "message", "data": {"content": content_text, "speaker": expert_name, "cost": msg_cost}}
                elif msgs:
                    # Has tool calls — emit pre-tool text if any
                    content = extract_text_from_content(msgs[0].content)
                    if content:
                        if not current_speaker:
                            raise ValueError(f"[MultiAgentStream] BUG: Emitting message with speaker=None (node=parallel_post_process). Every multiagent event must have a valid speaker.")
                        yield {"event": "message", "data": {"content": content, "speaker": current_speaker, "cost": msg_cost}}

            elif node == "collab_expert":
                if msgs:
                    last_output_msg = msgs[0]
                    if isinstance(last_output_msg, AIMessage) and not getattr(last_output_msg, 'tool_calls', None):
                        speaker = getattr(last_output_msg, 'name', None) or current_speaker or "Expert"
                        content_text = extract_text_from_content(last_output_msg.content)
                        # Strip XML expert tags used for LLM context (not for GUI display)
                        for tag in [f"<{speaker}>", f"</{speaker}>"]:
                            content_text = content_text.replace(tag, "")
                        content_text = content_text.strip()
                        if content_text:
                            yield {"event": "message", "data": {"content": content_text, "speaker": speaker, "round": current_round, "cost": msg_cost}}

            elif node == "overseer":
                if msgs:
                    full_content = extract_text_from_content(msgs[0].content)
                    if full_content:
                        # Extract just the decision word (before colon) for the GUI
                        decision = full_content.split(":")[0].strip()
                        yield {"event": "overseer_decision", "data": {"decision": decision, "speaker": "Overseer", "cost": msg_cost}}

            elif node == "synthesizer":
                if msgs and msgs[0].content:
                    content_text = extract_text_from_content(msgs[0].content)
                    if content_text:
                        yield {"event": "message", "data": {"content": content_text, "speaker": "Synthesizer", "cost": msg_cost}}

            elif node == "final_answer":
                if msgs:
                    content = extract_text_from_content(msgs[0].content)
                    if content:
                        yield {"event": "message", "data": {"content": content, "speaker": "Overseer", "cost": msg_cost}}


# --- 7. Result Extraction Helper ---

def _extract_multiagent_public_response(config, mode: str, active_graph=None) -> AIMessage | None:
    """Extract the public response from a completed multiagent graph execution.

    Parallel mode: last AIMessage from Synthesizer with no tool_calls.
    Collaborative mode: last AIMessage from Overseer with no tool_calls.
    """
    g = active_graph or graph
    snapshot = g.get_state(config)
    all_msgs = snapshot.values.get("messages", [])

    target_name = "Synthesizer" if mode == "parallel" else "Overseer"

    for msg in reversed(all_msgs):
        if (isinstance(msg, AIMessage)
                and getattr(msg, 'name', None) == target_name
                and not msg.tool_calls):
            return msg

    return None


def _extract_consigliere_tool_interactions(config, mode: str, active_graph=None) -> list[BaseMessage]:
    """Extract overseer/synthesizer tool interactions from a completed graph.

    Returns AIMessages with tool_calls and their ToolMessage results that
    belong to the consigliere persona (synthesizer in parallel mode, overseer
    in collaborative mode).  Expert tool interactions are excluded.
    """
    g = active_graph or graph
    snapshot = g.get_state(config)
    all_msgs = snapshot.values.get("messages", [])
    target_name = "Synthesizer" if mode == "parallel" else "Overseer"

    # Collect tool_call IDs belonging to the consigliere persona
    consigliere_call_ids: set[str] = set()
    result: list[BaseMessage] = []

    for msg in all_msgs:
        if isinstance(msg, AIMessage) and msg.tool_calls and getattr(msg, 'name', None) == target_name:
            result.append(msg)
            for tc in msg.tool_calls:
                if tc["id"]:
                    consigliere_call_ids.add(tc["id"])
        elif isinstance(msg, ToolMessage) and msg.tool_call_id in consigliere_call_ids:
            result.append(msg)

    return result


# --- 7b. Async Parallel Expert Orchestration ---

_parallel_session_cache: dict[str, dict] = {}


async def _monitor_parallel_experts(
    tasks: list[asyncio.Task],
    broker: ToolBroker,
    parallel_responses: dict[str, str],
    session_id: str,
) -> AsyncGenerator[dict[str, Any], None]:
    """Monitor expert tasks and yield SSE events.

    When an expert finishes, ALL its events (tool calls + final message) are
    yielded as one atomic block immediately. No partial events leak during
    computation — the expert buffers everything internally and returns it all
    on completion. Different experts' blocks never interleave.

    - All done → yield _experts_done.
    - All blocked on client tools → yield batched client_tool_call + _need_resume.
    """
    remaining = [t for t in tasks if not t.done()]
    blocker_task: asyncio.Task | None = None

    try:
        while remaining:
            # Create a sentinel task that fires when all active experts are blocked
            if blocker_task is None or blocker_task.done():
                blocker_task = asyncio.create_task(broker.wait_all_blocked())

            waitables = set(remaining) | {blocker_task}
            done, _ = await asyncio.wait(waitables, return_when=asyncio.FIRST_COMPLETED)

            # Collect all newly-completed experts from this wait() batch
            completed_experts = []
            for t in done:
                if t is blocker_task:
                    continue
                expert_name, content_text, tool_events, cost = t.result()  # raises on failure
                parallel_responses[expert_name] = content_text
                completed_experts.append((expert_name, content_text, tool_events, cost))

            # Yield each completed expert's events as an atomic block immediately
            for expert_name, content_text, tool_events, cost in completed_experts:
                print(f"[MultiAgent:ParallelAsync] {expert_name} completed — flushing events")
                for te in tool_events:
                    yield te
                yield {"event": "message", "data": {"content": content_text, "speaker": expert_name, "cost": cost}}

            remaining = [t for t in tasks if not t.done()]

            # Check if all remaining experts are blocked on client tools
            if remaining and blocker_task in done and broker.has_pending_requests():
                pending_reqs = broker.take_pending_requests()
                print(f"[MultiAgent:ParallelAsync] Batched client tool interrupt: {len(pending_reqs)} call(s)")

                # Do NOT yield tool_call events here — they are already buffered in
                # each expert's tool_events list and will appear when the expert
                # fully completes. Only yield client_tool_call to trigger frontend
                # tool execution.
                yield {
                    "event": "client_tool_call",
                    "data": {
                        "session_id": session_id,
                        "tool_calls": pending_reqs,
                    }
                }
                yield {"event": "_need_resume", "data": {}}
                return

        # All experts done
        yield {"event": "_experts_done", "data": {"parallel_responses": parallel_responses}}

    except Exception:
        # Cancel all remaining tasks on any failure
        for t in tasks:
            if not t.done():
                t.cancel()
        if blocker_task and not blocker_task.done():
            blocker_task.cancel()
        broker.cancel_all()
        raise
    finally:
        if blocker_task and not blocker_task.done():
            blocker_task.cancel()


async def _run_parallel_experts(
    expert_models: list[BaseChatModel],
    server_tools: list,
    client_tool_names: set[str],
    all_expert_tools: list,
    total_experts: int,
    language: str,
    expert_full_history: bool,
    cross_turn_history: list[BaseMessage],
    user_messages: list[BaseMessage],
    expert_max_context_tokens: list[int],
    llm_timeout: int,
    session_id: str,
    max_tool_rounds: int,
    additional_system_prompt: str = "",
) -> AsyncGenerator[dict[str, Any], None]:
    """Run all experts in parallel and yield SSE events.

    Delegates to _monitor_parallel_experts for the event loop.
    Stores session in _parallel_session_cache if client tools need interrupt.
    """
    broker = ToolBroker()
    for _ in range(total_experts):
        broker.register_expert()

    tasks = []
    for idx in range(total_experts):
        task = asyncio.create_task(_run_single_expert_async(
            idx=idx,
            model=expert_models[idx].model_copy(),
            server_tools=server_tools,
            client_tool_names=client_tool_names,
            all_tools=all_expert_tools,
            broker=broker,
            total_experts=total_experts,
            language=language,
            expert_full_history=expert_full_history,
            cross_turn_history=cross_turn_history,
            user_messages=user_messages,
            max_context_tokens=expert_max_context_tokens[idx],
            llm_timeout=llm_timeout,
            max_tool_rounds=max_tool_rounds,
            additional_system_prompt=additional_system_prompt,
        ))
        tasks.append(task)

    parallel_responses: dict[str, str] = {}

    # Store session for potential resume
    _parallel_session_cache[session_id] = {
        "broker": broker,
        "tasks": tasks,
        "parallel_responses": parallel_responses,
    }

    try:
        async for event in _monitor_parallel_experts(tasks, broker, parallel_responses, session_id):
            yield event
    except Exception:
        _parallel_session_cache.pop(session_id, None)
        raise


async def _resume_parallel_experts(
    session_id: str,
    tool_results: list[dict],
) -> AsyncGenerator[dict[str, Any], None]:
    """Resume parallel experts after frontend returns batched client tool results."""
    session = _parallel_session_cache.get(session_id)
    if not session:
        raise RuntimeError(f"Parallel session '{session_id}' not found (server restart?)")

    broker: ToolBroker = session["broker"]
    tasks: list[asyncio.Task] = session["tasks"]
    parallel_responses: dict[str, str] = session["parallel_responses"]

    # Resolve all pending futures
    broker.resolve_results(tool_results)

    try:
        async for event in _monitor_parallel_experts(tasks, broker, parallel_responses, session_id):
            yield event
    except Exception:
        _parallel_session_cache.pop(session_id, None)
        raise


# --- 8. Exported Functions (API) ---

_session_config_cache = {}
_session_graph_cache = {}  # Maps thread_id -> compiled graph reference

async def stream_multiagent(
    mode: Literal["parallel", "collaborative"],
    expert_models: list[BaseChatModel],
    overseer_model: BaseChatModel,
    synthesizer_model: BaseChatModel,
    messages: list,
    max_rounds: int,
    use_expert_memory: bool,
    expert_server_tools: list,
    expert_client_tools: list,
    supervisor_server_tools: list,
    supervisor_client_tools: list,
    recursion_limit: int,
    expert_max_context_tokens: list[int],
    overseer_max_context_tokens: int,
    synthesizer_max_context_tokens: int,
    llm_timeout: int,
    language: str = "English",
    additional_system_prompt: str | None = None,
    conversation_id: str | None = None,
    conversation_store: Any = None,
    legacy_mode: bool = False,
    formatter_model: BaseChatModel | None = None,
    expert_full_history: bool = False,
    use_expert_parallelization: bool = True,
) -> AsyncGenerator[dict[str, Any], None]:

    # Log model configuration at entry point
    expert_model_names = [get_model_name(m) for m in expert_models]
    overseer_model_name = get_model_name(overseer_model)
    synthesizer_model_name = get_model_name(synthesizer_model)
    active_graph = _get_graph(legacy_mode)
    print(f"[stream_multiagent] Starting {mode} mode (legacy={legacy_mode})")
    print(f"[stream_multiagent]   Expert models: {[f'{type(m).__name__} ({n})' for m, n in zip(expert_models, expert_model_names)]}")
    print(f"[stream_multiagent]   Overseer: {type(overseer_model).__name__} ({overseer_model_name})")
    print(f"[stream_multiagent]   Synthesizer: {type(synthesizer_model).__name__} ({synthesizer_model_name})")
    if formatter_model:
        print(f"[stream_multiagent]   Formatter: {type(formatter_model).__name__} ({get_model_name(formatter_model)})")

    use_store = bool(conversation_id and conversation_store)
    turn = None
    cross_turn_history: list[BaseMessage] = []

    if use_store:
        turn = conversation_store.start_turn(conversation_id)
        cross_turn_history = conversation_store.get_history_for_consigliere(conversation_id)
        print(f"[MultiAgent] Conversation store turn {turn}, consigliere history: {len(cross_turn_history)}")

        # Store user message(s)
        for msg in to_langchain_messages(messages):
            if isinstance(msg, HumanMessage):
                conversation_store.add_user_message(
                    conversation_id, turn, msg,
                    "parallel" if mode == "parallel" else "collaborative",
                )
        yield {"event": "turn", "data": {"turn": turn}}

    thread_id = str(uuid.uuid4())

    config = {
        "configurable": {
            "thread_id": thread_id,
            "expert_models": expert_models,
            "overseer_model": overseer_model,
            "synthesizer_model": synthesizer_model,
            "expert_server_tools": expert_server_tools,
            "expert_client_tools": expert_client_tools,
            "supervisor_server_tools": supervisor_server_tools,
            "supervisor_client_tools": supervisor_client_tools,
            "expert_max_context_tokens": expert_max_context_tokens,
            "overseer_max_context_tokens": overseer_max_context_tokens,
            "synthesizer_max_context_tokens": synthesizer_max_context_tokens,
            "llm_timeout": llm_timeout,
            "legacy_mode": legacy_mode,
            "formatter_model": formatter_model,
        },
        "recursion_limit": recursion_limit
    }
    _session_config_cache[thread_id] = config
    _session_graph_cache[thread_id] = active_graph

    print(f"[stream_multiagent] Expert tools: {len(expert_server_tools)} server + {len(expert_client_tools)} client = {len(expert_server_tools) + len(expert_client_tools)} total | server: {[t.name for t in expert_server_tools]} | client: {[t.name for t in expert_client_tools]}")
    print(f"[stream_multiagent] Supervisor tools: {len(supervisor_server_tools)} server + {len(supervisor_client_tools)} client = {len(supervisor_server_tools) + len(supervisor_client_tools)} total | server: {[t.name for t in supervisor_server_tools]} | client: {[t.name for t in supervisor_client_tools]}")

    if use_store:
        conversation_store.register_thread(thread_id, conversation_id, turn, 0)

    initial_state = {
        "messages": to_langchain_messages(messages),
        "cross_turn_history": cross_turn_history,
        "mode": mode,
        "max_rounds": max_rounds,
        "current_round": 1,
        "language": language,
        "additional_system_prompt": additional_system_prompt or "",
        "parallel_responses": {},
        "current_expert_index": 0,
        "expert_memories": {},
        "expert_full_history": expert_full_history,
        "next_node": None,
        "last_tool_caller": None
    }

    all_tool_names = (
        {t.name for t in expert_server_tools} | {t.name for t in expert_client_tools}
        | {t.name for t in supervisor_server_tools} | {t.name for t in supervisor_client_tools}
    )

    # --- Async parallel expert execution (outside LangGraph) ---
    if mode == "parallel" and use_expert_parallelization:
        print(f"[stream_multiagent] Using TRUE parallel expert execution (ToolBroker)")

        lc_messages = to_langchain_messages(messages)
        user_messages = [m for m in lc_messages if isinstance(m, HumanMessage)]
        all_expert_tools = (expert_server_tools or []) + (expert_client_tools or [])
        client_tool_names = {t.name for t in (expert_client_tools or [])}

        try:
            parallel_responses = None
            async for event in _run_parallel_experts(
                expert_models=expert_models,
                server_tools=expert_server_tools or [],
                client_tool_names=client_tool_names,
                all_expert_tools=all_expert_tools,
                total_experts=len(expert_models),
                language=language,
                expert_full_history=expert_full_history,
                cross_turn_history=cross_turn_history,
                user_messages=user_messages,
                expert_max_context_tokens=expert_max_context_tokens,
                llm_timeout=llm_timeout,
                session_id=thread_id,
                max_tool_rounds=recursion_limit,
                additional_system_prompt=additional_system_prompt or "",
            ):
                if event["event"] == "_experts_done":
                    parallel_responses = event["data"]["parallel_responses"]
                elif event["event"] == "_need_resume":
                    # Client tools needed — SSE stream must end so frontend can execute
                    # Expert tasks stay alive in _parallel_session_cache
                    # Store synthesizer context for resume_multiagent
                    if thread_id in _parallel_session_cache:
                        _parallel_session_cache[thread_id].update({
                            "initial_state": initial_state,
                            "conversation_id": conversation_id,
                            "conversation_store": conversation_store,
                            "turn": turn,
                            "use_store": use_store,
                            "all_tool_names": all_tool_names,
                            "mode": mode,
                        })
                    _session_config_cache[thread_id] = config
                    _session_graph_cache[thread_id] = active_graph
                    return
                else:
                    yield event

            if parallel_responses is None:
                raise RuntimeError("Parallel expert execution finished without producing responses")

            # Clean up parallel session cache
            _parallel_session_cache.pop(thread_id, None)

            # Inject pre-computed results into initial state for synthesizer
            initial_state["parallel_responses"] = parallel_responses
            initial_state["current_expert_index"] = len(expert_models)
            print(f"[stream_multiagent] Parallel experts done: {list(parallel_responses.keys())}. Proceeding to synthesizer.")

        except Exception as e:
            _parallel_session_cache.pop(thread_id, None)
            if use_store:
                conversation_store.rollback_response(conversation_id, turn)
                conversation_store.unregister_thread(thread_id)
            yield {"event": "error", "data": {"error": str(e)}}
            _session_config_cache.pop(thread_id, None)
            _session_graph_cache.pop(thread_id, None)
            return

    # --- LangGraph execution (sequential experts or synthesizer-only after parallel) ---
    try:
        event_stream = active_graph.astream_events(initial_state, config=config, version="v2")

        async for sse_event in _process_multiagent_stream(event_stream, all_tool_names):
            yield sse_event

        snapshot = active_graph.get_state(config)
        if snapshot.tasks and snapshot.tasks[0].interrupts:
            interrupt_data = snapshot.tasks[0].interrupts[0].value

            # Determine speaker from state for GUI display
            state_values = snapshot.values
            caller = state_values.get("last_tool_caller")
            if caller == "expert":
                idx = state_values.get("current_expert_index", 0)
                speaker = f"Expert_{idx + 1}"
            elif caller == "synthesizer":
                speaker = "Synthesizer"
            elif caller == "overseer":
                speaker = "Overseer"
            else:
                speaker = None

            yield {
                "event": "tool_call",
                "data": {
                    "name": interrupt_data["name"],
                    "args": interrupt_data["args"],
                    "speaker": speaker
                }
            }

            yield {
                "event": "client_tool_call",
                "data": {
                    "session_id": thread_id,
                    "tool_calls": [{
                        "name": interrupt_data["name"],
                        "args": interrupt_data["args"],
                        "call_id": interrupt_data["id"]
                    }]
                }
            }
        else:
            # Store consigliere results if conversation store is active
            if use_store:
                persona = "synthesizer" if mode == "parallel" else "overseer"

                # Store consigliere tool interactions (AIMessage+tool_calls, ToolMessage)
                tool_msgs = _extract_consigliere_tool_interactions(config, mode, active_graph)
                if tool_msgs:
                    conversation_store.add_consigliere_messages(
                        conversation_id, turn, persona, mode, tool_msgs,
                    )

                # Store final public response
                public_response = _extract_multiagent_public_response(config, mode, active_graph)
                if public_response:
                    conversation_store.add_public_response(
                        conversation_id, turn, persona, mode, public_response,
                    )
                conversation_store.unregister_thread(thread_id)
            # No turn-level cost here: each bubble already carries its own price
            # via data["cost"] on the "message"/"overseer_decision" SSE events.
            yield {"event": "done", "data": {"finish_reason": "stop"}}
            _session_config_cache.pop(thread_id, None)
            _session_graph_cache.pop(thread_id, None)

    except Exception as e:
        if use_store:
            conversation_store.rollback_response(conversation_id, turn)
            conversation_store.unregister_thread(thread_id)
        yield {"event": "error", "data": {"error": str(e)}}
        _session_config_cache.pop(thread_id, None)
        _session_graph_cache.pop(thread_id, None)


async def resume_multiagent(
    multiagent_session_id: str,
    tool_results: list[dict],
    conversation_store: Any = None,
) -> AsyncGenerator[dict[str, Any], None]:

    # --- Check for parallel expert session first ---
    parallel_session = _parallel_session_cache.get(multiagent_session_id)
    if parallel_session:
        print(f"[resume_multiagent] Resuming parallel expert session {multiagent_session_id}")
        try:
            parallel_responses = None
            async for event in _resume_parallel_experts(multiagent_session_id, tool_results):
                if event["event"] == "_experts_done":
                    parallel_responses = event["data"]["parallel_responses"]
                elif event["event"] == "_need_resume":
                    # More client tools needed — store updated context and return
                    return
                else:
                    yield event

            if parallel_responses is None:
                raise RuntimeError("Parallel expert resume finished without producing responses")

            # All experts done — transition to synthesizer via LangGraph
            ctx = _parallel_session_cache.pop(multiagent_session_id, {})
            initial_state = ctx.get("initial_state", {})
            initial_state["parallel_responses"] = parallel_responses
            initial_state["current_expert_index"] = len(
                _session_config_cache.get(multiagent_session_id, {})
                .get("configurable", {})
                .get("expert_models", [])
            )
            conv_id = ctx.get("conversation_id")
            conv_store = ctx.get("conversation_store")
            turn = ctx.get("turn")
            use_store = ctx.get("use_store", False)
            all_tool_names = ctx.get("all_tool_names", set())
            mode = ctx.get("mode", "parallel")

            print(f"[resume_multiagent] Parallel experts done: {list(parallel_responses.keys())}. Running synthesizer.")

            # Run synthesizer via LangGraph (route_start will skip to synthesizer)
            config = _session_config_cache.get(multiagent_session_id)
            active_graph = _session_graph_cache.get(multiagent_session_id)
            if not config or not active_graph:
                raise RuntimeError("LangGraph session context lost after parallel experts")

            event_stream = active_graph.astream_events(initial_state, config=config, version="v2")
            async for sse_event in _process_multiagent_stream(event_stream, all_tool_names):
                yield sse_event

            # Check for synthesizer interrupt (client tools)
            snapshot = active_graph.get_state(config)
            if snapshot.tasks and snapshot.tasks[0].interrupts:
                interrupt_data = snapshot.tasks[0].interrupts[0].value
                yield {
                    "event": "tool_call",
                    "data": {"name": interrupt_data["name"], "args": interrupt_data["args"], "speaker": "Synthesizer"}
                }
                yield {
                    "event": "client_tool_call",
                    "data": {
                        "session_id": multiagent_session_id,
                        "tool_calls": [{"name": interrupt_data["name"], "args": interrupt_data["args"], "call_id": interrupt_data["id"]}]
                    }
                }
            else:
                # Synthesizer done — store results
                if use_store and conv_store:
                    persona = "synthesizer" if mode == "parallel" else "overseer"
                    tool_msgs = _extract_consigliere_tool_interactions(config, mode, active_graph)
                    if tool_msgs:
                        conv_store.add_consigliere_messages(conv_id, turn, persona, mode, tool_msgs)
                    public_response = _extract_multiagent_public_response(config, mode, active_graph)
                    if public_response:
                        conv_store.add_public_response(conv_id, turn, persona, mode, public_response)
                    conv_store.unregister_thread(multiagent_session_id)
                # No turn-level cost here: each bubble already carries its own price
                # via data["cost"] on the "message"/"overseer_decision" SSE events.
                yield {"event": "done", "data": {"finish_reason": "stop"}}
                _session_config_cache.pop(multiagent_session_id, None)
                _session_graph_cache.pop(multiagent_session_id, None)

        except Exception as e:
            _parallel_session_cache.pop(multiagent_session_id, None)
            if conversation_store:
                mapping = conversation_store.lookup_thread(multiagent_session_id)
                if mapping:
                    conversation_store.rollback_response(mapping.conversation_id, mapping.turn)
                    conversation_store.unregister_thread(multiagent_session_id)
            yield {"event": "error", "data": {"error": str(e)}}
            _session_config_cache.pop(multiagent_session_id, None)
            _session_graph_cache.pop(multiagent_session_id, None)
        return

    # --- Standard LangGraph resume (sequential experts, synthesizer, or collaborative) ---
    config = _session_config_cache.get(multiagent_session_id)
    active_graph = _session_graph_cache.get(multiagent_session_id)
    if not config or not active_graph:
        yield {"event": "error", "data": {"error": "Session context lost (server restart?)"}}
        return

    cfg = config["configurable"]
    all_tool_names = {t.name for t in
        cfg.get("expert_server_tools", []) + cfg.get("expert_client_tools", [])
        + cfg.get("supervisor_server_tools", []) + cfg.get("supervisor_client_tools", [])}

    result_str = tool_results[0]["result"]

    try:
        event_stream = active_graph.astream_events(
            Command(resume=result_str),
            config=config,
            version="v2"
        )

        async for sse_event in _process_multiagent_stream(event_stream, all_tool_names):
            yield sse_event

        snapshot = active_graph.get_state(config)
        if snapshot.tasks and snapshot.tasks[0].interrupts:
            interrupt_data = snapshot.tasks[0].interrupts[0].value

            state_values = snapshot.values
            caller = state_values.get("last_tool_caller")
            if caller == "expert":
                idx = state_values.get("current_expert_index", 0)
                speaker = f"Expert_{idx + 1}"
            elif caller == "synthesizer":
                speaker = "Synthesizer"
            elif caller == "overseer":
                speaker = "Overseer"
            else:
                speaker = None

            yield {
                "event": "tool_call",
                "data": {
                    "name": interrupt_data["name"],
                    "args": interrupt_data["args"],
                    "speaker": speaker
                }
            }

            yield {
                "event": "client_tool_call",
                "data": {
                    "session_id": multiagent_session_id,
                    "tool_calls": [{
                        "name": interrupt_data["name"],
                        "args": interrupt_data["args"],
                        "call_id": interrupt_data["id"]
                    }]
                }
            }
        else:
            # Store consigliere results if conversation store is active
            if conversation_store:
                mapping = conversation_store.lookup_thread(multiagent_session_id)
                if mapping:
                    state_mode = snapshot.values.get("mode", "parallel")
                    persona = "synthesizer" if state_mode == "parallel" else "overseer"

                    # Store consigliere tool interactions
                    tool_msgs = _extract_consigliere_tool_interactions(config, state_mode, active_graph)
                    if tool_msgs:
                        conversation_store.add_consigliere_messages(
                            mapping.conversation_id, mapping.turn,
                            persona, state_mode, tool_msgs,
                        )

                    # Store final public response
                    public_response = _extract_multiagent_public_response(config, state_mode, active_graph)
                    if public_response:
                        conversation_store.add_public_response(
                            mapping.conversation_id, mapping.turn,
                            persona, state_mode, public_response,
                        )
                    conversation_store.unregister_thread(multiagent_session_id)
            # No turn-level cost here: each bubble already carries its own price
            # via data["cost"] on the "message"/"overseer_decision" SSE events.
            yield {"event": "done", "data": {"finish_reason": "stop"}}
            _session_config_cache.pop(multiagent_session_id, None)
            _session_graph_cache.pop(multiagent_session_id, None)

    except Exception as e:
        if conversation_store:
            mapping = conversation_store.lookup_thread(multiagent_session_id)
            if mapping:
                conversation_store.rollback_response(mapping.conversation_id, mapping.turn)
                conversation_store.unregister_thread(multiagent_session_id)
        yield {"event": "error", "data": {"error": str(e)}}
        _session_config_cache.pop(multiagent_session_id, None)
        _session_graph_cache.pop(multiagent_session_id, None)
