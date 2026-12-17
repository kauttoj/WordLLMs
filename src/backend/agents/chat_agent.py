import re
import uuid
from typing import TYPE_CHECKING, Any, AsyncGenerator, Annotated, Callable, List, TypedDict

if TYPE_CHECKING:
    from ..conversation_store import ConversationStore
from langchain_core.messages import BaseMessage, HumanMessage, AIMessage, ToolMessage, SystemMessage
from langchain_core.language_models.chat_models import BaseChatModel
from langchain.agents.middleware.todo import write_todos
from langgraph.graph import StateGraph, END, START
from langgraph.graph.message import add_messages
from langgraph.types import Command
from langgraph.checkpoint.memory import MemorySaver

from ..schemas import Message, to_langchain_messages
from .utils import (
    build_interrupt_sse_events,
    classify_tool_calls,
    execute_client_tools_via_interrupt,
    execute_non_client_tools,
    extract_text_from_content,
    get_stop_reason,
    latest_ai_message_with_tools,
)
from .context import trim_to_fit
from .llm_retry import invoke_with_timeout, ainvoke_with_timeout, astream_with_timeout, LLM_RETRY_POLICY
from ..providers.base import bind_tools_compat, get_model_name
from .. import pricing

# Max retries when the agent LLM returns empty content and no tool calls (e.g. a
# high-reasoning-effort model exhausting its token budget on internal thinking
# before producing any visible output).
MAX_EMPTY_RETRIES = 2

# --- Legacy ThinkingRouter (Preserved & Required for DeepSeek/Open Source) ---
class ThinkingRouter:
    """
    Routes streamed text into ("thinking", ...) and ("text", ...) events.
    Essential for DeepSeek R1 and other models that stream <think> tags.
    """
    def __init__(self, enabled: bool = True):
        self.enabled = enabled
        self.in_think = False
        self.buffer = ""
        self.think_start = "<think>"
        self.think_end = "</think>"

    def process(self, chunk: str) -> list[tuple[str, str]]:
        if not self.enabled: return [("text", chunk)]
        self.buffer += chunk
        results = []
        while True:
            if self.in_think:
                end_idx = self.buffer.find(self.think_end)
                if end_idx != -1:
                    content = self.buffer[:end_idx]
                    if content: results.append(("thinking", content))
                    self.in_think = False
                    self.buffer = self.buffer[end_idx + len(self.think_end):]
                else:
                    break # Wait for more data
            else:
                start_idx = self.buffer.find(self.think_start)
                if start_idx != -1:
                    before = self.buffer[:start_idx]
                    if before: results.append(("text", before))
                    self.in_think = True
                    self.buffer = self.buffer[start_idx + len(self.think_start):]
                else:
                    if self.buffer: results.append(("text", self.buffer))
                    self.buffer = ""
                    break
        return results

    def flush(self):
        if self.buffer: return [("thinking" if self.in_think else "text", self.buffer)]
        return []

# --- 1. Define State and Schema ---

class AgentState(TypedDict):
    messages: Annotated[List[BaseMessage], add_messages]

# --- 2. Define Nodes ---

def agent_node(state: AgentState, config):
    """The generic ReAct agent that CANNOT see the structured output schema."""
    # Retrieve tools and model from config (passed via runtime)
    tools = config["configurable"].get("server_tools", [])
    # We add 'client_tools' just as definitions so the LLM knows they exist
    client_tools = config["configurable"].get("client_tools", [])
    model = config["configurable"]["model"]

    # Log model info
    model_name = get_model_name(model)
    print(f"[Graph:Agent] Using model: {type(model).__name__} (model_name: {model_name})")

    # Trim messages to fit context window before invoking
    max_ctx = config["configurable"]["max_context_tokens"]
    trimmed = trim_to_fit(state["messages"], model_name, max_ctx)

    # Bind all tools (server + client)
    model_with_tools = bind_tools_compat(model, tools + client_tools)

    llm_timeout = config["configurable"]["llm_timeout"]

    response = None
    for empty_attempt in range(MAX_EMPTY_RETRIES + 1):
        response = invoke_with_timeout(model_with_tools, trimmed, llm_timeout, label="Agent")
        _record_usage(config, response)

        if response.tool_calls:
            print(f"[Graph:Agent] Response has {len(response.tool_calls)} tool call(s): {[tc['name'] for tc in response.tool_calls]}")
            break

        content = extract_text_from_content(response.content)
        preview = content[:150].replace('\n', ' ') if content else ""
        print(f"[Graph:Agent] Response text ({len(content)} chars): {preview}...")

        if content:
            break

        stop_reason = get_stop_reason(response)
        if empty_attempt < MAX_EMPTY_RETRIES:
            print(f"[Graph:Agent]   WARNING: Empty response (stop_reason={stop_reason}, attempt {empty_attempt + 1}/{MAX_EMPTY_RETRIES + 1}), retrying...")
        else:
            raise RuntimeError(
                f"Agent LLM returned an empty response (no text, no tool calls) after "
                f"{MAX_EMPTY_RETRIES + 1} attempt(s). stop_reason={stop_reason}. This usually "
                "means the model exhausted its token budget on internal reasoning before "
                "producing any visible output -- try a lower reasoning effort or a larger "
                "max_tokens budget."
            )

    return {"messages": [response]}

async def server_tools_node(state: AgentState, config):
    """Execute non-client tool calls (server/MCP, write_todos, unknown) in one checkpointed step.

    Separated from client_tools_node so server/MCP tools never re-run when
    LangGraph restarts client_tools_node after an interrupt() resume.
    """
    server_tools = config["configurable"].get("server_tools", [])
    server_tool_map = {t.name: t for t in server_tools}
    client_tool_names = {t.name for t in config["configurable"].get("client_tools", [])}

    last_msg = state["messages"][-1]
    print(f"[Graph:Tools] Processing non-client tool calls from {len(last_msg.tool_calls)} call(s)")
    results = await execute_non_client_tools(
        last_msg.tool_calls,
        server_tool_map,
        client_tool_names,
        write_todos_tool=write_todos,
        log_prefix="[Graph:Tools]",
    )
    return {"messages": results} if results else {}


def client_tools_node(state: AgentState, config):
    """Pause via LangGraph interrupt() for each client tool call in the latest AI turn."""
    client_tool_names = {t.name for t in config["configurable"].get("client_tools", [])}
    ai_msg = latest_ai_message_with_tools(state["messages"])
    if ai_msg is None:
        return {}
    results = execute_client_tools_via_interrupt(
        ai_msg.tool_calls,
        client_tool_names,
        log_prefix="[Graph:Tools]",
    )
    return {"messages": results} if results else {}

# --- 3. Build Graph ---

def route_agent(state: AgentState, config):
    """Decides where to go after the Agent speaks."""
    last_msg = state["messages"][-1]
    if not last_msg.tool_calls:
        return END
    client_tool_names = {t.name for t in config["configurable"].get("client_tools", [])}
    has_non_client, has_client = classify_tool_calls(last_msg.tool_calls, client_tool_names)
    if has_non_client:
        return "server_tools"
    if has_client:
        return "client_tools"
    return END


def route_after_server_tools(state: AgentState, config):
    """After server tools finish, run client tools if the triggering AI message had any."""
    ai_msg = latest_ai_message_with_tools(state["messages"])
    if ai_msg is None:
        return "agent"
    client_tool_names = {t.name for t in config["configurable"].get("client_tools", [])}
    _, has_client = classify_tool_calls(ai_msg.tool_calls, client_tool_names)
    return "client_tools" if has_client else "agent"


workflow = StateGraph(AgentState)

workflow.add_node("agent", agent_node, retry_policy=LLM_RETRY_POLICY)
workflow.add_node("server_tools", server_tools_node)
workflow.add_node("client_tools", client_tools_node)

workflow.add_edge(START, "agent")
workflow.add_conditional_edges("agent", route_agent, {
    "server_tools": "server_tools",
    "client_tools": "client_tools",
    END: END,
})
workflow.add_conditional_edges("server_tools", route_after_server_tools, {
    "client_tools": "client_tools",
    "agent": "agent",
})
workflow.add_edge("client_tools", "agent")

# Global Checkpointer (In-memory for now)
checkpointer = MemorySaver()
graph = workflow.compile(checkpointer=checkpointer)

# Track which AIMessage's text has been emitted per session,
# preventing duplicate text emission during multi-tool resume cycles.
_UNSET = object()  # sentinel: distinguishes "not tracked" from "tracked with id=None"
_emitted_ai_msg_id: dict[str, Any] = {}  # session_id → last emitted AIMessage.id
# session_id → accumulated {input_tokens, output_tokens} across all agent LLM
# calls of one response (including resume cycles after client-tool interrupts).
_session_usage: dict[str, dict[str, int]] = {}


def _record_usage(config, response) -> None:
    """Accumulate one agent LLM call's tokens (including prompt cache) into the session total.

    Read straight off the response object rather than from graph events:
    invoke_with_timeout runs .invoke() in a worker thread, and relying on
    on_chat_model_end made cost capture silently fail. Keyed by session so the
    total survives resume cycles after client-tool interrupts.
    """
    session_id = config["configurable"].get("thread_id")
    if not session_id:
        return
    usage = pricing.usage_details_from_message(response)
    in_tok = usage["input_tokens"]
    out_tok = usage["output_tokens"]
    if not in_tok and not out_tok:
        return
    acc = _session_usage.setdefault(session_id, {})
    acc["input_tokens"] = acc.get("input_tokens", 0) + (in_tok or 0)
    acc["output_tokens"] = acc.get("output_tokens", 0) + (out_tok or 0)
    if usage["cache_read_input_tokens"]:
        acc["cache_read_input_tokens"] = acc.get("cache_read_input_tokens", 0) + usage["cache_read_input_tokens"]
    if usage["cache_creation_input_tokens"]:
        acc["cache_creation_input_tokens"] = acc.get("cache_creation_input_tokens", 0) + usage["cache_creation_input_tokens"]


def _mark_ai_msg_emitted(session_id: str, snapshot) -> None:
    """Record the latest AIMessage's id so _emit_text_if_new skips it next time."""
    for msg in reversed(snapshot.values.get("messages", [])):
        if isinstance(msg, AIMessage):
            _emitted_ai_msg_id[session_id] = msg.id
            break


def _emit_text_if_new(session_id: str, snapshot, filter_thinking: bool):
    """Return a text SSE event from the latest AIMessage, or None if already emitted."""
    all_msgs = snapshot.values.get("messages", [])
    for msg in reversed(all_msgs):
        if isinstance(msg, AIMessage):
            if _emitted_ai_msg_id.get(session_id, _UNSET) == msg.id:
                return None
            content = extract_text_from_content(msg.content)
            if content:
                content = remove_thinking_tags(content, filter_thinking)
            if content:
                _emitted_ai_msg_id[session_id] = msg.id
                return {"event": "text", "data": {"content": content}}
            break
    return None


def _last_ai_message(messages) -> AIMessage | None:
    """The final tool-call-free AIMessage, or None if there isn't one."""
    for msg in reversed(messages):
        if isinstance(msg, AIMessage) and not msg.tool_calls:
            return msg
    return None


def _last_ai_text(messages) -> str:
    """Text of the final tool-call-free AIMessage, for token estimation fallback."""
    msg = _last_ai_message(messages)
    return extract_text_from_content(msg.content) if msg else ""


# --- 4. Helper: Stream Processor ---

async def _process_graph_stream(
    event_stream,
    think_router: ThinkingRouter,
    valid_tool_names: set[str] | None = None,
) -> AsyncGenerator[dict[str, Any], None]:
    """Consumes graph events and yields SSE-compatible chunks."""

    text_chars = 0  # accumulate text chunk sizes for summary logging
    accumulated_text = ""  # accumulate full text for preview logging

    async for event in event_stream:
        evt_type = event.get("event", "?")
        node = event.get("metadata", {}).get("langgraph_node", "?")

        # 1. Stream Agent Text (The "Thinking" or "Drafting" phase)
        # We look for output from the 'agent' node specifically.
        if evt_type == "on_chat_model_stream" and node == "agent":
            chunk = event["data"]["chunk"]
            if hasattr(chunk, "content") and chunk.content:
                # Extract text before passing to ThinkingRouter (handles both string and list content)
                text_chunk = extract_text_from_content(chunk.content)
                text_chars += len(text_chunk)
                accumulated_text += text_chunk
                # Route through thinking filter
                for type_, content in think_router.process(text_chunk):
                    yield {"event": type_, "data": {"content": content}}

        elif evt_type == "on_chat_model_end" and node == "agent":
            # Summary with preview: one line per agent turn instead of per-chunk
            preview = accumulated_text[:150].replace('\n', ' ') if accumulated_text else ""
            print(f"[GraphStream] agent text done ({text_chars} chars, preview: {preview}...)")
            text_chars = 0
            accumulated_text = ""

        # 2. Handle Server Tool Execution Events (Optional: UI feedback)
        elif evt_type == "on_tool_start":
            tool_name = event.get("name", "?")
            if valid_tool_names is not None and tool_name not in valid_tool_names:
                print(f"[GraphStream] SKIP unknown tool_call: {tool_name}")
                continue
            print(f"[GraphStream] EMIT tool_call: {tool_name}")
            yield {"event": "tool_call", "data": {"name": tool_name, "args": event.get("data", {}).get("input")}}

    # Flush thinking buffer
    for type_, content in think_router.flush():
        yield {"event": type_, "data": {"content": content}}

# --- 5. Shared Helpers (Message Conversion & System Prompt) ---

def remove_thinking_tags(text: str, enabled: bool = True) -> str:
    """Remove <think>...</think> tags from a complete string."""
    if not enabled:
        return text
    text = re.sub(r'<think>.*?</think>', '', text, flags=re.DOTALL)
    return text.strip()


def _log_conversation_length(messages: list[BaseMessage], prefix: str = "[agent]") -> None:
    """Log a breakdown of message types in the conversation."""
    counts: dict[str, int] = {}
    for m in messages:
        counts[m.type] = counts.get(m.type, 0) + 1
    parts = [f"{v} {k}" for k, v in sorted(counts.items(), key=lambda x: -x[1])]
    print(f"{prefix} conversation length is {len(messages)} ({', '.join(parts)})")


def inject_system_prompt_if_needed(
    messages: list[Message],
    language: str | None,
    prompt_generator: Callable
) -> list[Message]:
    """Inject system prompt if language provided and no existing system message."""
    if language is None:
        print("[prompt] No language provided, using custom prompt from frontend")
        return messages

    # Skip injection if this is a continuation (has assistant messages)
    if has_assistant_messages(messages):
        print("[prompt] Continuation turn detected (has assistant messages)")
        # Remove any system messages from history to avoid duplicates
        filtered = [msg for msg in messages if msg.role != "system"]
        if len(filtered) < len(messages):
            print(f"[prompt] Filtered {len(messages) - len(filtered)} system messages from history")
        return filtered

    if messages and messages[0].role == "system":
        print("[prompt] System message already present, not injecting")
        return messages

    system_content = prompt_generator(language)
    print(f"[prompt] Injecting system prompt for language: {language}")
    print(f"[prompt] Prompt preview: {system_content[:100]}...")
    system_message = Message(role="system", content=system_content)
    return [system_message] + messages


def has_assistant_messages(messages: list[Message]) -> bool:
    """Check if message history contains any assistant responses.

    This indicates a continuation turn rather than the first turn.
    """
    return any(msg.role == "assistant" for msg in messages)


# --- 6. stream_chat (Simple Chat, No Tools) ---

async def stream_chat(
    model: BaseChatModel,
    messages: list[Message],
    max_context_tokens: int,
    llm_timeout: int,
    filter_thinking: bool = True,
    language: str | None = None,
    additional_system_prompt: str | None = None,
    conversation_id: str | None = None,
    conversation_store: "ConversationStore | None" = None,
    document_content: str | None = None,
) -> AsyncGenerator[dict[str, Any], None]:
    """Stream a simple chat response (no tools).

    Uses ConversationStore for cross-mode history when conversation_id is
    provided.  Chat and agent share the same consigliere history — the only
    difference is chat doesn't bind tools.
    """
    print(f"[stream_chat] Starting with model: {type(model).__name__}, filter_thinking: {filter_thinking}, messages: {len(messages)}, language: {language}")

    from ..prompts.system_prompts import generate_chat_system_prompt, inject_behavior, inject_document

    use_store = bool(conversation_id and conversation_store)
    turn = None

    if use_store:
        assert conversation_id is not None and conversation_store is not None
        turn = conversation_store.start_turn(conversation_id)
        history = conversation_store.get_history_for_consigliere(conversation_id)
        print(f"[stream_chat] Conversation store turn {turn}, consigliere history: {len(history)} messages")

        # Determine system prompt
        system_content = None
        if language:
            system_content = generate_chat_system_prompt(language)
            conversation_store.set_system_prompt(conversation_id, system_content)
        elif messages and messages[0].role == "system":
            system_content = messages[0].content
            conversation_store.set_system_prompt(conversation_id, system_content)
            messages = messages[1:]
        else:
            system_content = conversation_store.get_system_prompt(conversation_id)

        # Store the user message(s) immediately — before any further prompt
        # augmentation that could throw, so a failure never leaves start_turn()'s
        # counter increment without a matching stored message (a "phantom turn").
        new_user_msgs = to_langchain_messages(messages)
        for msg in new_user_msgs:
            if isinstance(msg, HumanMessage):
                conversation_store.add_user_message(conversation_id, turn, msg, "chat")
        yield {"event": "turn", "data": {"turn": turn}}

        # Inject behavioral instructions after identity paragraph
        if system_content and isinstance(system_content, str):
            system_content = inject_behavior(system_content, additional_system_prompt)
            # Append the current document fresh every turn — never persisted.
            system_content = inject_document(system_content, document_content)

        # Build: system prompt + consigliere history + new user message
        lc_messages = []
        if system_content:
            lc_messages.append(SystemMessage(content=system_content))
        lc_messages += history
        lc_messages += new_user_msgs
    else:
        # Fallback: no store, use messages as-is (legacy / dev mode)
        messages_to_use = inject_system_prompt_if_needed(
            messages, language, generate_chat_system_prompt
        )
        lc_messages = to_langchain_messages(messages_to_use)
        if document_content and lc_messages and isinstance(lc_messages[0], SystemMessage):
            lc_messages[0] = SystemMessage(
                content=inject_document(lc_messages[0].content, document_content)
            )

    _log_conversation_length(lc_messages, prefix="[stream_chat]")

    # Trim to fit context window
    model_name = get_model_name(model)
    lc_messages = trim_to_fit(lc_messages, model_name, max_context_tokens)

    think_router = ThinkingRouter(enabled=filter_thinking)
    accumulated_content = ""
    chunk_count = 0
    final_usage = None
    final_stop_reason = None

    print("[stream_chat] Starting to stream chunks from model.astream()...")
    try:
        async for chunk in astream_with_timeout(model, lc_messages, llm_timeout, label="Chat"):
            chunk_count += 1
            if chunk_count <= 3 or chunk_count % 10 == 0:
                print(f"[stream_chat] Chunk {chunk_count} received")

            # litellm emits a final usage-only chunk (empty content) — capture it
            # independently of the content check below.
            chunk_usage = getattr(chunk, "usage_metadata", None)
            if chunk_usage:
                final_usage = chunk_usage
            chunk_stop_reason = get_stop_reason(chunk)
            if chunk_stop_reason != "unknown":
                final_stop_reason = chunk_stop_reason

            if hasattr(chunk, "content") and chunk.content:
                text_chunk = extract_text_from_content(chunk.content)

                if text_chunk:
                    accumulated_content += text_chunk

                    for event_type, content in think_router.process(text_chunk):
                        if content:
                            yield {"event": event_type, "data": {"content": content}}

        content_preview = accumulated_content[:200].replace('\n', ' ') if accumulated_content else ""
        print(f"[stream_chat] Stream completed. Total chunks: {chunk_count}, accumulated length: {len(accumulated_content)} (preview: {content_preview}...)")

    except Exception as e:
        print(f"[stream_chat] ERROR during streaming: {type(e).__name__}: {e}")
        if use_store:
            conversation_store.rollback_response(conversation_id, turn)
        import traceback
        traceback.print_exc()
        raise

    for event_type, content in think_router.flush():
        if content:
            yield {"event": event_type, "data": {"content": content}}

    # Store the final chat response
    if use_store and accumulated_content:
        final_text = remove_thinking_tags(accumulated_content, enabled=filter_thinking)
        conversation_store.add_public_response(
            conversation_id, turn, "chat", "chat",
            AIMessage(content=final_text),
        )

    cost = pricing.cost_from_usage(
        model, final_usage, lc_messages=lc_messages, output_text=accumulated_content,
    )
    yield {"event": "done", "data": {"finish_reason": final_stop_reason or "unknown", "cost": cost}}


# --- 7. Result Extraction Helper ---

def _store_single_agent_results(store, conversation_id, turn, config, pre_turn_count):
    """Extract and store results from a completed single agent turn.

    Consigliere tool interactions: AIMessages with tool_calls + ToolMessages.
    Public: The agent's final AIMessage (no tool_calls).
    """
    snapshot = graph.get_state(config)
    all_msgs = snapshot.values.get("messages", [])
    new_msgs = all_msgs[pre_turn_count:]

    tool_interactions = [
        msg for msg in new_msgs
        if isinstance(msg, ToolMessage)
        or (isinstance(msg, AIMessage) and msg.tool_calls)
    ]
    if tool_interactions:
        store.add_consigliere_messages(
            conversation_id, turn, "agent", "agent", tool_interactions
        )

    # Last AIMessage without tool_calls is the agent's final response
    final_msg = None
    for msg in reversed(new_msgs):
        if isinstance(msg, AIMessage) and not msg.tool_calls:
            final_msg = msg
            break

    if final_msg is None:
        raise RuntimeError(
            f"No final AIMessage found in single agent turn {turn} "
            f"for conversation {conversation_id}. "
            f"new_msgs types: {[type(m).__name__ for m in new_msgs]}"
        )

    store.add_public_response(
        conversation_id, turn, "agent", "agent", final_msg,
    )


def _cleanup_agent_session(session_id: str) -> None:
    """Release per-session tracking state and in-memory checkpointer entries."""
    _emitted_ai_msg_id.pop(session_id, None)
    _session_usage.pop(session_id, None)
    if hasattr(checkpointer, "delete_thread"):
        checkpointer.delete_thread(session_id)


async def _run_agent_graph(
    graph_input: Any,
    *,
    model: BaseChatModel,
    session_id: str,
    server_tools: list,
    client_tools: list,
    max_context_tokens: int,
    llm_timeout: int,
    recursion_limit: int,
    filter_thinking: bool,
    conversation_store: "ConversationStore | None",
) -> AsyncGenerator[dict[str, Any], None]:
    """Drive the single-agent LangGraph for both initial runs and client-tool resumes."""
    config = {
        "configurable": {
            "thread_id": session_id,
            "model": model,
            "server_tools": server_tools,
            "client_tools": client_tools,
            "max_context_tokens": max_context_tokens,
            "llm_timeout": llm_timeout,
        },
        "recursion_limit": recursion_limit,
    }

    think_router = ThinkingRouter(enabled=filter_thinking)
    all_tool_names = {t.name for t in server_tools} | {t.name for t in client_tools}
    paused_for_interrupt = False

    try:
        event_stream = graph.astream_events(graph_input, config=config, version="v2")

        text_emitted = False
        async for sse_event in _process_graph_stream(event_stream, think_router, all_tool_names):
            if sse_event.get("event") == "text":
                text_emitted = True
            yield sse_event

        snapshot = graph.get_state(config)
        if snapshot.tasks and snapshot.tasks[0].interrupts:
            paused_for_interrupt = True
            interrupt_data = snapshot.tasks[0].interrupts[0].value

            # Emit agent text before tool_call — de-duplicated so the same
            # AIMessage text is never sent twice across resume cycles.
            if not text_emitted:
                text_event = _emit_text_if_new(session_id, snapshot, filter_thinking)
                if text_event:
                    yield text_event
            else:
                _mark_ai_msg_emitted(session_id, snapshot)

            for ev in build_interrupt_sse_events(session_id, interrupt_data):
                yield ev
        else:
            # No interrupt = agent is done
            if not text_emitted:
                final_msg = _last_ai_message(snapshot.values.get("messages", []))
                if final_msg:
                    content = extract_text_from_content(final_msg.content)
                    if content:
                        content = remove_thinking_tags(content, filter_thinking)
                    if content:
                        yield {"event": "text", "data": {"content": content}}

            if conversation_store:
                mapping = conversation_store.lookup_thread(session_id)
                if mapping:
                    _store_single_agent_results(
                        conversation_store,
                        mapping.conversation_id,
                        mapping.turn,
                        config,
                        mapping.pre_turn_message_count,
                    )
                    conversation_store.unregister_thread(session_id)

            usage = _session_usage.pop(session_id, {})
            final_msgs = snapshot.values.get("messages", [])
            cost = pricing.cost_from_usage(
                model, usage, lc_messages=final_msgs, output_text=_last_ai_text(final_msgs),
            )
            last_ai_msg = _last_ai_message(final_msgs)
            finish_reason = get_stop_reason(last_ai_msg) if last_ai_msg else "unknown"
            yield {"event": "done", "data": {"finish_reason": finish_reason, "cost": cost}}

    except Exception as e:
        if conversation_store:
            mapping = conversation_store.lookup_thread(session_id)
            if mapping:
                conversation_store.rollback_response(mapping.conversation_id, mapping.turn)
                conversation_store.unregister_thread(session_id)
        yield {"event": "error", "data": {"error": str(e)}}
    finally:
        if not paused_for_interrupt:
            _cleanup_agent_session(session_id)


# --- 8. Exported Functions (API Hooks) ---

async def stream_agent(
    model: BaseChatModel,
    messages: list[Message],
    tools: list,
    max_context_tokens: int,
    llm_timeout: int,
    recursion_limit: int,
    client_tools: list | None = None,
    filter_thinking: bool = True,
    language: str | None = None,
    additional_system_prompt: str | None = None,
    thread_id: str | None = None,
    conversation_id: str | None = None,
    conversation_store: "ConversationStore | None" = None,
    enable_todos: bool = False,
) -> AsyncGenerator[dict[str, Any], None]:
    """Entry point for new agent request.

    Uses ConversationStore for cross-mode consigliere history.
    Agent is part of the consigliere persona (same history as chat,
    overseer, synthesizer).
    """
    from ..prompts.system_prompts import generate_agent_system_prompt, inject_behavior

    model_name = get_model_name(model)
    print(f"[stream_agent] Starting with model: {type(model).__name__} (model_name: {model_name})")

    # Opt-in TodoWrite capability -- appended to the server tool list here so
    # it propagates naturally into all_tools (system prompt), config (binding
    # + execution), and all_tool_names (SSE tool_call filter) below.
    if enable_todos:
        tools = list(tools) + [write_todos]

    resolved_client_tools = list(client_tools or [])
    all_tools = list(tools) + resolved_client_tools

    use_store = bool(conversation_id and conversation_store)

    if use_store:
        assert conversation_id is not None and conversation_store is not None
        turn = conversation_store.start_turn(conversation_id)
        session_id = str(uuid.uuid4())
        print(f"[agent] Conversation store turn {turn}, internal thread: {session_id}")

        history = conversation_store.get_history_for_consigliere(conversation_id)

        if language:
            system_content = generate_agent_system_prompt(language, tools=all_tools, enable_todos=enable_todos)
            conversation_store.set_system_prompt(conversation_id, system_content)
        elif messages and messages[0].role == "system":
            system_content = messages[0].content
            conversation_store.set_system_prompt(conversation_id, system_content)
            messages = messages[1:]
        else:
            system_content = conversation_store.get_system_prompt(conversation_id)

        # Store user message(s) immediately so a failure never leaves a phantom turn.
        new_user_msgs = to_langchain_messages(messages)
        for msg in new_user_msgs:
            if isinstance(msg, HumanMessage):
                conversation_store.add_user_message(conversation_id, turn, msg, "agent")
        yield {"event": "turn", "data": {"turn": turn}}

        if system_content and isinstance(system_content, str):
            system_content = inject_behavior(system_content, additional_system_prompt)

        lc_messages = []
        if system_content:
            lc_messages.append(SystemMessage(content=system_content))
        lc_messages += history
        lc_messages += new_user_msgs

        conversation_store.register_thread(session_id, conversation_id, turn, len(lc_messages))
    else:
        session_id = thread_id or str(uuid.uuid4())
        _gen = lambda lang: generate_agent_system_prompt(lang, tools=all_tools, enable_todos=enable_todos)
        messages_to_use = inject_system_prompt_if_needed(messages, language, _gen)
        lc_messages = to_langchain_messages(messages_to_use)

    _log_conversation_length(lc_messages, prefix="[agent] Sending")
    print(f"[stream_agent] Tools: {len(tools)} server + {len(resolved_client_tools)} client = {len(all_tools)} total | server: {[t.name for t in tools]} | client: {[t.name for t in resolved_client_tools]}")

    async for event in _run_agent_graph(
        {"messages": lc_messages},
        model=model,
        session_id=session_id,
        server_tools=tools,
        client_tools=resolved_client_tools,
        max_context_tokens=max_context_tokens,
        llm_timeout=llm_timeout,
        recursion_limit=recursion_limit,
        filter_thinking=filter_thinking,
        conversation_store=conversation_store if use_store else None,
    ):
        yield event


async def resume_agent(
    model: BaseChatModel,
    session_id: str,
    tool_results: list[dict],
    server_tools: list,
    client_tools: list,
    max_context_tokens: int,
    llm_timeout: int,
    recursion_limit: int,
    filter_thinking: bool = True,
    conversation_store=None,
    enable_todos: bool = False,
) -> AsyncGenerator[dict[str, Any], None]:
    """Entry point for resuming a paused agent."""
    # Rebuild the same opt-in TodoWrite capability -- tools are rebuilt fresh
    # from the request on every resume.
    if enable_todos:
        server_tools = list(server_tools) + [write_todos]

    result_str = tool_results[0]["result"]

    async for event in _run_agent_graph(
        Command(resume=result_str),
        model=model,
        session_id=session_id,
        server_tools=server_tools,
        client_tools=client_tools,
        max_context_tokens=max_context_tokens,
        llm_timeout=llm_timeout,
        recursion_limit=recursion_limit,
        filter_thinking=filter_thinking,
        conversation_store=conversation_store,
    ):
        yield event
