"""Shared utility functions for agent modules."""

import asyncio
from typing import Any, Sequence

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langgraph.types import interrupt


def extract_text_from_content(content) -> str:
    """Extract text string from message content (handles both string and list formats).

    Anthropic models return content as either:
    - str: Simple text response
    - list[dict]: List of content blocks like [{"type": "text", "text": "..."}]

    This helper normalizes both formats to a plain string, following LangChain's
    recommended approach for handling provider differences.

    Args:
        content: Either a string or a list of content blocks from an AI message

    Returns:
        Extracted text as a string. Empty string if no text content found.
    """
    if isinstance(content, str):
        return content
    elif isinstance(content, list):
        text_parts = []
        for block in content:
            if isinstance(block, dict) and block.get('type') == 'text':
                text_parts.append(block.get('text', ''))
        return ''.join(text_parts)
    return ""


def get_stop_reason(response) -> str:
    """Extract stop/finish reason from a message's response metadata (provider-agnostic).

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


def latest_ai_message_with_tools(messages: Sequence[BaseMessage]) -> AIMessage | None:
    """Return the most recent AIMessage carrying tool_calls, walking backward."""
    for msg in reversed(messages):
        if isinstance(msg, AIMessage) and getattr(msg, "tool_calls", None):
            return msg
    return None


def classify_tool_calls(
    tool_calls: Sequence[dict[str, Any]],
    client_tool_names: set[str],
) -> tuple[bool, bool]:
    """Return (has_non_client, has_client) for a batch of tool calls."""
    has_non_client = any(tc["name"] not in client_tool_names for tc in tool_calls)
    has_client = any(tc["name"] in client_tool_names for tc in tool_calls)
    return has_non_client, has_client


async def execute_server_tool(tool, args: dict[str, Any], call_id: str, log_prefix: str = "[Tools]") -> ToolMessage:
    """Invoke a single server/MCP tool asynchronously and wrap its result or error."""
    print(f"{log_prefix}   Server Tool: {tool.name}")
    try:
        res = await tool.ainvoke(args)
        print(f"{log_prefix}   Result: {str(res)[:100]}...")
        return ToolMessage(tool_call_id=call_id, content=str(res))
    except Exception as e:
        print(f"{log_prefix}   ERROR: {str(e)}")
        return ToolMessage(tool_call_id=call_id, content=f"Error: {str(e)}")


async def execute_non_client_tools(
    tool_calls: Sequence[dict[str, Any]],
    server_tool_map: dict[str, Any],
    client_tool_names: set[str],
    *,
    write_todos_tool: Any = None,
    log_prefix: str = "[Tools]",
) -> list[ToolMessage]:
    """Execute all non-client tool calls (server/MCP, write_todos, unknown) without calling interrupt().

    Independent server/MCP tools run concurrently via asyncio.gather while
    preserving the original call order in the returned ToolMessages.
    Running this in a separate LangGraph step before client_tools_node ensures
    server/MCP tools never re-execute when client tool interrupts resume.
    """
    non_client = [tc for tc in tool_calls if tc["name"] not in client_tool_names]
    if not non_client:
        return []

    available = sorted(set(server_tool_map) | client_tool_names)
    slots: list[list[ToolMessage] | None] = [None] * len(non_client)
    async_tasks: list[tuple[int, Any]] = []

    for idx, tc in enumerate(non_client):
        name = tc["name"]
        if write_todos_tool is not None and name == "write_todos":
            cmd = write_todos_tool.invoke(tc)
            todos = cmd.update["todos"]
            slots[idx] = list(cmd.update["messages"])
            summary = " | ".join(f"[{t['status']}] {t['content']}" for t in todos)
            print(f"{log_prefix}   Todo Tool: write_todos -> {len(todos)} item(s): {summary}")
        elif name in server_tool_map:
            async_tasks.append((idx, execute_server_tool(server_tool_map[name], tc["args"], tc["id"], log_prefix)))
        else:
            print(f"{log_prefix}   WARNING: Unknown tool '{name}'")
            slots[idx] = [
                ToolMessage(
                    tool_call_id=tc["id"],
                    content=f"Error: Unknown tool '{name}'. Available tools: {', '.join(available)}",
                )
            ]

    if async_tasks:
        gathered = await asyncio.gather(*(coro for _, coro in async_tasks))
        for (idx, _), tm in zip(async_tasks, gathered):
            slots[idx] = [tm]

    results: list[ToolMessage] = []
    for slot in slots:
        if slot:
            results.extend(slot)
    return results


def execute_client_tools_via_interrupt(
    tool_calls: Sequence[dict[str, Any]],
    client_tool_names: set[str],
    *,
    log_prefix: str = "[Tools]",
) -> list[ToolMessage]:
    """Pause via LangGraph interrupt() for each client tool call and return ToolMessages.

    Must run in its own graph node after server tools have already been
    checkpointed, because LangGraph restarts the node from the top on each
    Command(resume=...) — only interrupt() calls belong here.
    """
    results: list[ToolMessage] = []
    for tc in tool_calls:
        if tc["name"] not in client_tool_names:
            continue
        print(f"{log_prefix}   Client Tool PAUSE: {tc['name']}")
        tool_result = interrupt({
            "type": "client_tool_call",
            "name": tc["name"],
            "args": tc["args"],
            "id": tc["id"],
        })
        print(f"{log_prefix}   Client Tool RESUME: {tc['name']} -> {str(tool_result)[:100]}...")
        results.append(ToolMessage(tool_call_id=tc["id"], content=str(tool_result)))
    return results


def build_interrupt_sse_events(
    session_id: str,
    interrupt_data: dict[str, Any],
    speaker: str | None = None,
) -> list[dict[str, Any]]:
    """Build the (tool_call, client_tool_call) SSE event pair for a client-tool interrupt."""
    tool_call_data: dict[str, Any] = {
        "name": interrupt_data["name"],
        "args": interrupt_data["args"],
    }
    if speaker is not None:
        tool_call_data["speaker"] = speaker
    return [
        {"event": "tool_call", "data": tool_call_data},
        {
            "event": "client_tool_call",
            "data": {
                "session_id": session_id,
                "tool_calls": [{
                    "name": interrupt_data["name"],
                    "args": interrupt_data["args"],
                    "call_id": interrupt_data["id"],
                }],
            },
        },
    ]
