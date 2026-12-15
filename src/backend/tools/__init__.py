import sys
from pathlib import Path
from typing import Any

_THIS_DIR = Path(__file__).parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

try:
    from .web import create_web_search_tool, fetch_url_tool
    from .calculator import calculate_tool
    from .date import get_current_date_tool
    from .word_tools import CLIENT_TOOLS as _CLIENT_TOOL_LIST, CLIENT_TOOL_CATEGORY
except ImportError:
    from web import create_web_search_tool, fetch_url_tool
    from calculator import calculate_tool
    from date import get_current_date_tool
    from word_tools import CLIENT_TOOLS as _CLIENT_TOOL_LIST, CLIENT_TOOL_CATEGORY

# Server-side tools that don't require per-request credentials
SERVER_TOOLS = {
    "fetch_url": fetch_url_tool,
    "calculate": calculate_tool,
    "get_current_date": get_current_date_tool,
}

# Client-side Word tools — schemas only, executed via frontend Office.js
CLIENT_TOOLS = {t.name: t for t in _CLIENT_TOOL_LIST}

# Combined lookup for all known tools (excludes dynamic web_search)
ALL_TOOLS = {**SERVER_TOOLS, **CLIENT_TOOLS}

# Tool categorization for multiagent system, derived from CLIENT_TOOL_CATEGORY
# so the split can never drift from the actual tool definitions.
READ_ONLY_WORD_TOOLS = {n for n, c in CLIENT_TOOL_CATEGORY.items() if c != "write"}
WRITE_WORD_TOOLS = {n for n, c in CLIENT_TOOL_CATEGORY.items() if c == "write"}
EXPERT_WORD_TOOLS = READ_ONLY_WORD_TOOLS  # decision: experts keep selection tools

def _build_server_tools(tavily_api_key: str | None = None) -> dict:
    """Build server tools dict, including web_search only if Tavily key is available."""
    tools = dict(SERVER_TOOLS)
    if tavily_api_key:
        tools["web_search"] = create_web_search_tool(tavily_api_key)
    return tools


def get_tools(tool_names: list[str], tavily_api_key: str | None = None,
              mcp_manager: "Any | None" = None) -> tuple[list, list, list[str]]:
    """Get tool instances by name, separated by execution location.

    MCP tools (names starting with 'mcp_') are resolved via the MCPClientManager
    and treated as server-side tools. An MCP tool whose server is down or has
    been deleted is *skipped and reported*, never fatal: those names live in the
    browser's localStorage, so raising here would make every subsequent request
    fail until the user hand-edited storage. Unknown non-MCP names still raise —
    that is a code bug, not user state.

    Returns:
        (server_tools, client_tools, warnings) — server tools run in Python,
        client tools are schema-only stubs executed via frontend RPC, warnings
        are human-readable strings the caller should surface to the user.
    """
    # Only create the Tavily tool if web_search is actually requested
    need_web_search = "web_search" in tool_names
    all_server = _build_server_tools(tavily_api_key) if need_web_search else dict(SERVER_TOOLS)
    server = []
    client = []
    warnings: list[str] = []
    mcp_names = [n for n in tool_names if n.startswith("mcp_")]
    if mcp_names:
        if not mcp_manager:
            raise ValueError("MCP tools requested but no MCP manager available")
        resolved, missing = mcp_manager.resolve_langchain_tools(mcp_names)
        server.extend(resolved)
        if missing:
            warnings.append(
                "MCP tool(s) unavailable and skipped for this request (server not "
                f"connected or removed): {', '.join(missing)}"
            )
            print(f"[tools] Skipping unavailable MCP tool(s): {', '.join(missing)}")
    for name in tool_names:
        if name.startswith("mcp_"):
            continue  # handled above
        elif name in all_server:
            server.append(all_server[name])
        elif name in CLIENT_TOOLS:
            client.append(CLIENT_TOOLS[name])
        elif name == "web_search" and not tavily_api_key:
            print("[tools] Skipping web_search: no Tavily API key configured")
            continue
        else:
            raise ValueError(f"Unknown tool: {name}. Available: {list({**all_server, **CLIENT_TOOLS}.keys())}")
    return server, client, warnings


__all__ = [
    "get_tools",
    "SERVER_TOOLS",
    "CLIENT_TOOLS",
    "ALL_TOOLS",
    "READ_ONLY_WORD_TOOLS",
    "WRITE_WORD_TOOLS",
    "EXPERT_WORD_TOOLS",
    "CLIENT_TOOL_CATEGORY",
]
