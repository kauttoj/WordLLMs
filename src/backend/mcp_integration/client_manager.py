"""MCP Client Manager — manages connections to external MCP servers.

Spawns MCP server subprocesses via stdio transport, discovers their tools,
and wraps them as LangChain StructuredTool objects for agent binding.
Server configs are persisted to a JSON file on disk.

Session lifetime is owned by one dedicated asyncio task per server (see
`_session_owner`). This is not decoration: `ClientSession.__aenter__` opens an
anyio task group in the *calling* task, and anyio refuses to unwind a cancel
scope from a different task than the one that entered it. Entering the stack in
the HTTP request that handled /connect and exiting it in the request that
handled /disconnect raises `RuntimeError: Attempted to exit cancel scope in a
different task...`, which used to surface as an unhandled 500 and left the
manager's registries half-mutated. One owner task per connection keeps every
enter/exit pair inside the same task.
"""

import asyncio
import hashlib
import json
import re
import uuid
from contextlib import AsyncExitStack
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import Tool as MCPTool

from ..profile_store import atomic_write_json

from langchain_core.tools import StructuredTool

# How long to wait for a server to spawn, initialize and list its tools.
_CONNECT_TIMEOUT = 30.0
# How long to wait for an owner task to unwind before force-cancelling it.
_TEARDOWN_TIMEOUT = 5.0
# How long a single tool call may run before we give up on the server.
_CALL_TIMEOUT = 120.0
# Providers reject tool names longer than this.
_MAX_TOOL_NAME_LEN = 64


def _sanitize_server_name(name: str) -> str:
    """Convert server name to a safe identifier for tool name prefixing."""
    return re.sub(r"[^a-z0-9]", "_", name.lower()).strip("_")


def _tool_prefix(server_name: str) -> str:
    return f"mcp_{_sanitize_server_name(server_name)}_"


def _build_tool_name(server_name: str, tool_name: str) -> str:
    """Full tool name, clamped to the provider limit.

    When the name is too long we keep as much of the prefix as possible and
    append a short hash of the full name, so the result stays stable across
    restarts and two long names can never collide.
    """
    full = f"{_tool_prefix(server_name)}{re.sub(r'[^a-zA-Z0-9_-]', '_', tool_name)}"
    if len(full) <= _MAX_TOOL_NAME_LEN:
        return full
    digest = hashlib.sha1(full.encode("utf-8")).hexdigest()[:8]
    return f"{full[: _MAX_TOOL_NAME_LEN - 9]}_{digest}"


@dataclass
class MCPServerConfig:
    id: str
    name: str
    command: str
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    auto_connect: bool = False  # Was connected last session → reconnect on startup


@dataclass
class MCPConnection:
    config: MCPServerConfig
    session: ClientSession
    tools: list[MCPTool]
    task: asyncio.Task
    stop: asyncio.Event


class MCPClientManager:
    """Manages connections to multiple MCP servers."""

    def __init__(self, config_path: Path):
        self._config_path = config_path
        self._configs: dict[str, MCPServerConfig] = {}
        self._connections: dict[str, MCPConnection] = {}
        # tool_full_name → (server_id, LangChain StructuredTool)
        self._langchain_tools: dict[str, tuple[str, StructuredTool]] = {}
        # server_id → last connection failure, surfaced by list_servers()
        self._last_errors: dict[str, str] = {}
        self._config_error: str | None = None
        self._load_configs()

    # --- Config Persistence ---

    def _load_configs(self) -> None:
        self._config_error = None
        if not self._config_path.exists():
            return
        try:
            data = json.loads(self._config_path.read_text(encoding="utf-8"))
            if not isinstance(data, list):
                raise TypeError(f"Expected a JSON list in {self._config_path.name}, got {type(data).__name__}")
            for entry in data:
                cfg = MCPServerConfig(**entry)
                self._configs[cfg.id] = cfg
        except (json.JSONDecodeError, OSError, TypeError) as e:
            self._config_error = f"Failed to load MCP configs from {self._config_path}: {e}"
            print(f"[MCP] {self._config_error}")

    def _save_configs(self) -> None:
        data = [asdict(cfg) for cfg in self._configs.values()]
        atomic_write_json(self._config_path, data)
        self._config_error = None

    def _assert_prefix_free(self, name: str, ignore_id: str | None = None) -> None:
        """Two server names that sanitize to the same prefix would silently
        overwrite each other's entries in _langchain_tools. Reject that up front."""
        prefix = _tool_prefix(name)
        if not prefix.strip("_"):
            raise ValueError(f"Server name '{name}' has no usable characters for a tool prefix")
        for cfg in self._configs.values():
            if cfg.id == ignore_id:
                continue
            if _tool_prefix(cfg.name) == prefix:
                raise ValueError(
                    f"Server name '{name}' collides with existing server '{cfg.name}' "
                    f"(both map to tool prefix '{prefix}')"
                )

    # --- Server CRUD ---

    def add_server(self, name: str, command: str, args: list[str] | None = None,
                   env: dict[str, str] | None = None) -> MCPServerConfig:
        self._assert_prefix_free(name)
        server_id = uuid.uuid4().hex[:12]
        cfg = MCPServerConfig(
            id=server_id,
            name=name,
            command=command,
            args=args or [],
            env=env or {},
        )
        self._configs[server_id] = cfg
        self._save_configs()
        print(f"[MCP] Added server '{name}' (id={server_id})")
        return cfg

    async def remove_server(self, server_id: str) -> str:
        """Remove a server config. Returns its tool-name prefix.

        The config is dropped in a `finally` so a failing teardown can never
        leave a server that the user is unable to delete.
        """
        if server_id not in self._configs:
            raise ValueError(f"MCP server not found: {server_id}")
        prefix = _tool_prefix(self._configs[server_id].name)
        try:
            if server_id in self._connections:
                await self.disconnect(server_id)
        except Exception as e:
            print(f"[MCP] Teardown failed while removing {server_id}, removing anyway: {e}")
        finally:
            self._configs.pop(server_id, None)
            self._last_errors.pop(server_id, None)
            self._save_configs()
            print(f"[MCP] Removed server {server_id}")
        return prefix

    def update_server(self, server_id: str, name: str | None = None,
                      command: str | None = None, args: list[str] | None = None,
                      env: dict[str, str] | None = None) -> MCPServerConfig:
        if server_id not in self._configs:
            raise ValueError(f"MCP server not found: {server_id}")
        cfg = self._configs[server_id]
        if name is not None and name != cfg.name:
            self._assert_prefix_free(name, ignore_id=server_id)
            cfg.name = name
        if command is not None:
            cfg.command = command
        if args is not None:
            cfg.args = args
        if env is not None:
            cfg.env = env
        self._save_configs()
        return cfg

    # --- Connection Lifecycle ---

    async def _session_owner(self, cfg: MCPServerConfig, ready: asyncio.Future,
                             stop: asyncio.Event) -> None:
        """Own one server connection start to finish, inside a single task.

        Opens the transport + session, hands them to `connect()` via `ready`,
        then parks on `stop` until told to shut down. Every context manager is
        entered and exited here, so anyio's cancel scopes never cross tasks.
        """
        params = StdioServerParameters(
            command=cfg.command,
            args=cfg.args,
            env=cfg.env if cfg.env else None,
        )
        try:
            async with AsyncExitStack() as stack:
                read_stream, write_stream = await stack.enter_async_context(
                    stdio_client(params)
                )
                session = await stack.enter_async_context(
                    ClientSession(read_stream, write_stream)
                )
                await session.initialize()
                tools_result = await session.list_tools()

                if ready.done():
                    # connect() already gave up (timeout/cancel) — unwind.
                    return
                ready.set_result((session, tools_result.tools))

                await stop.wait()
                print(f"[MCP] Shutting down session for '{cfg.name}'")
        except asyncio.CancelledError:
            print(f"[MCP] Session task for '{cfg.name}' cancelled")
            raise
        except Exception as e:
            print(f"[MCP] Session for '{cfg.name}' ended with error: {e}")
            if not ready.done():
                ready.set_exception(e)

    async def connect(self, server_id: str) -> list[dict[str, Any]]:
        """Connect to an MCP server, discover tools. Returns tool descriptors."""
        if server_id not in self._configs:
            raise ValueError(f"MCP server not found: {server_id}")
        if server_id in self._connections:
            raise ValueError(f"MCP server already connected: {server_id}")

        cfg = self._configs[server_id]
        self._assert_prefix_free(cfg.name, ignore_id=server_id)

        loop = asyncio.get_running_loop()
        ready: asyncio.Future = loop.create_future()
        stop = asyncio.Event()
        task = loop.create_task(self._session_owner(cfg, ready, stop))

        try:
            session, tools = await asyncio.wait_for(
                asyncio.shield(ready), timeout=_CONNECT_TIMEOUT
            )
        except BaseException as e:
            # Spawn failed, timed out, or the caller went away: tear the owner
            # task down from within itself via cancellation.
            stop.set()
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
            timed_out = isinstance(e, asyncio.TimeoutError)
            msg = (
                f"Timed out after {_CONNECT_TIMEOUT:.0f}s connecting to '{cfg.name}'"
                if timed_out else f"{type(e).__name__}: {e}"
            )
            self._last_errors[server_id] = msg
            if cfg.auto_connect:
                cfg.auto_connect = False
                self._save_configs()
            print(f"[MCP] Connect failed for '{cfg.name}': {msg}")
            if timed_out:
                raise RuntimeError(msg) from e
            raise

        self._connections[server_id] = MCPConnection(
            config=cfg, session=session, tools=tools, task=task, stop=stop
        )
        self._last_errors.pop(server_id, None)

        # Mark for auto-reconnect on next startup
        cfg.auto_connect = True
        self._save_configs()

        for mcp_tool in tools:
            wrapped = self._wrap_mcp_tool(server_id, cfg.name, mcp_tool)
            self._langchain_tools[wrapped.name] = (server_id, wrapped)

        print(f"[MCP] Connected to '{cfg.name}': {len(tools)} tool(s) discovered")
        return self._describe_tools(cfg.name, tools)

    async def disconnect(self, server_id: str, *, disable_auto_connect: bool = True) -> None:
        if server_id not in self._connections:
            raise ValueError(f"MCP server not connected: {server_id}")

        conn = self._connections[server_id]
        try:
            conn.stop.set()
            try:
                await asyncio.wait_for(asyncio.shield(conn.task), timeout=_TEARDOWN_TIMEOUT)
            except asyncio.TimeoutError:
                print(f"[MCP] '{conn.config.name}' did not shut down in "
                      f"{_TEARDOWN_TIMEOUT:.0f}s — cancelling")
                conn.task.cancel()
                try:
                    await conn.task
                except (asyncio.CancelledError, Exception):
                    pass
            print(f"[MCP] Disconnected from '{conn.config.name}'")
        finally:
            # Registry cleanup is unconditional: a teardown that throws must
            # never leave a dead connection or its tools registered.
            self._connections.pop(server_id, None)
            for name in [n for n, (sid, _) in self._langchain_tools.items() if sid == server_id]:
                del self._langchain_tools[name]
            if disable_auto_connect and server_id in self._configs:
                self._configs[server_id].auto_connect = False
                self._save_configs()

    async def disconnect_all(self) -> None:
        for sid in list(self._connections.keys()):
            try:
                await self.disconnect(sid, disable_auto_connect=False)
            except Exception as e:
                print(f"[MCP] Error disconnecting {sid}: {e}")

    async def auto_connect_servers(self) -> None:
        """Reconnect servers that were connected last session (concurrently)."""
        targets = [
            cfg for cfg in list(self._configs.values())
            if cfg.auto_connect and cfg.id not in self._connections
        ]
        if not targets:
            return

        async def _try_connect(cfg: MCPServerConfig) -> None:
            try:
                await self.connect(cfg.id)
            except Exception as e:
                # connect() already recorded last_error and cleared auto_connect
                print(f"[MCP] Auto-connect failed for '{cfg.name}': {e}")

        await asyncio.gather(*(_try_connect(cfg) for cfg in targets))

    async def reload_from(self, new_config_path: Path) -> None:
        """Disconnect everything, switch to a new mcp_servers.json, auto-connect.

        Called by the profile-switch orchestration in main.py.
        """
        await self.disconnect_all()
        self._configs.clear()
        self._langchain_tools.clear()
        self._last_errors.clear()
        self._config_path = new_config_path
        self._load_configs()
        await self.auto_connect_servers()

    # --- Tool Wrapping ---

    def _wrap_mcp_tool(self, server_id: str, server_name: str,
                       mcp_tool: MCPTool) -> StructuredTool:
        """Create a LangChain StructuredTool from an MCP tool definition.

        The MCP input schema is passed through verbatim as a JSON-schema dict
        (LangChain's `ArgsSchema = TypeBaseModel | dict`). Rebuilding it as a
        flat Pydantic model used to discard array item types, nested object
        shapes and enums, leaving the model to guess at argument structure.
        """
        schema = mcp_tool.input_schema or {"type": "object", "properties": {}}
        if not isinstance(schema, dict) or schema.get("type") != "object":
            schema = {"type": "object", "properties": {}}

        tool_name = _build_tool_name(server_name, mcp_tool.name)

        manager = self
        _server_id = server_id
        _tool_name = mcp_tool.name

        async def _execute(**kwargs: Any) -> str:
            return await manager.call_tool(_server_id, _tool_name, kwargs)

        return StructuredTool.from_function(
            coroutine=_execute,
            name=tool_name,
            description=mcp_tool.description or f"MCP tool: {mcp_tool.name}",
            args_schema=schema,
        )

    # --- Tool Execution ---

    async def call_tool(self, server_id: str, tool_name: str, args: dict[str, Any]) -> str:
        """Execute an MCP tool and return the result as a string."""
        if server_id not in self._connections:
            raise RuntimeError(f"MCP server not connected: {server_id}")

        conn = self._connections[server_id]
        try:
            result = await asyncio.wait_for(
                conn.session.call_tool(tool_name, args), timeout=_CALL_TIMEOUT
            )
        except asyncio.TimeoutError:
            raise RuntimeError(
                f"MCP tool '{tool_name}' on '{conn.config.name}' timed out "
                f"after {_CALL_TIMEOUT:.0f}s"
            ) from None

        if result.is_error:
            raise RuntimeError(
                f"MCP tool '{tool_name}' on '{conn.config.name}' returned error: "
                + " ".join(c.text for c in result.content if hasattr(c, "text"))
            )

        # Concatenate text content from the result
        parts = []
        for content_item in result.content:
            if hasattr(content_item, "text"):
                parts.append(content_item.text)
            else:
                parts.append(str(content_item))
        return "\n".join(parts)

    # --- Query Methods ---

    def resolve_langchain_tools(
        self, tool_names: list[str]
    ) -> tuple[list[StructuredTool], list[str]]:
        """Resolve MCP tool names to LangChain tools.

        Returns (resolved, missing). Missing names are never fatal here — a
        server that is down or deleted must not make every chat request fail;
        the caller reports them to the user and runs with what is available.
        """
        tools: list[StructuredTool] = []
        missing: list[str] = []
        for name in tool_names:
            entry = self._langchain_tools.get(name)
            if entry is None:
                missing.append(name)
            else:
                tools.append(entry[1])
        return tools, missing

    def is_connected(self, server_id: str) -> bool:
        return server_id in self._connections

    def _describe_tools(self, server_name: str, tools: list[MCPTool]) -> list[dict[str, Any]]:
        return [
            {
                "name": _build_tool_name(server_name, t.name),
                "original_name": t.name,
                "description": t.description or "",
            }
            for t in tools
        ]

    def list_servers(self) -> list[dict[str, Any]]:
        """Return all server configs with connection status and discovered tools."""
        if self._config_error:
            raise ValueError(self._config_error)
        result = []
        for cfg in self._configs.values():
            conn = self._connections.get(cfg.id)
            result.append({
                **asdict(cfg),
                "status": "connected" if conn else "disconnected",
                "tool_prefix": _tool_prefix(cfg.name),
                "last_error": self._last_errors.get(cfg.id),
                "tools": self._describe_tools(cfg.name, conn.tools) if conn else [],
            })
        return result

    def get_server_tools(self, server_id: str) -> list[dict[str, Any]]:
        if server_id not in self._configs:
            raise ValueError(f"MCP server not found: {server_id}")
        conn = self._connections.get(server_id)
        if conn is None:
            return []
        return self._describe_tools(conn.config.name, conn.tools)
