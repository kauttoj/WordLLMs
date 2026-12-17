import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncGenerator

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse

from .schemas import (
    ChatRequest, AgentRequest, AgentContinueRequest,
    MultiAgentRequest, MultiAgentContinueRequest,
    ThreadSaveRequest, ProfilePathRequest,
    EditMessageRequest, TruncateRequest, ForkRequest,
    MCPServerAddRequest, MCPServerUpdateRequest,
    AttachmentUploadRequest,
)
from .file_processing import compose_user_content
from . import attachment_store
from .image_proxy import ImageProxyError, fetch_image
from .providers import create_model
from .tools import get_tools, CLIENT_TOOLS, SERVER_TOOLS, CLIENT_TOOL_CATEGORY
from .agents import stream_chat, stream_agent, resume_agent
from .agents.chat_multiagent import stream_multiagent, resume_multiagent
from .conversation_store import ConversationStore
from .mcp_integration import MCPClientManager
from .profile_store import ProfileStore, get_browse_root, resolve_initial_profile_dir
from . import pricing
from .providers import effort

import logging

logger = logging.getLogger(__name__)

DIST_DIR = Path(__file__).parent.parent.parent / "dist"

# Local inference providers run on CPU and can be extremely slow.
# Multiply their timeout to avoid premature disconnects.
_LOCAL_TIMEOUT_MULTIPLIER = 10

def adjust_timeout_for_provider(timeout: int, provider: str) -> int:
    if provider in effort.LOCAL_PROVIDERS:
        adjusted = timeout * _LOCAL_TIMEOUT_MULTIPLIER
        logger.info(f"Local provider '{provider}': timeout {timeout}s -> {adjusted}s")
        return adjusted
    return timeout


def _build_model(cfg, timeout: int):
    """Instantiate a ChatLiteLLM from any request/role config object."""
    return create_model(
        provider=cfg.provider,
        model=cfg.model,
        credentials=cfg.credentials,
        temperature=cfg.temperature,
        timeout=timeout,
        reasoning_effort=cfg.reasoning_effort,
    )


def _configure_profile_paths() -> None:
    """Point attachment, pricing, and effort modules at the active profile folder."""
    attachment_store.configure_attachments_dir(profile_store.attachments_path)
    pricing.configure_model_costs_path(profile_store.model_costs_path)
    effort.configure_model_efforts_path(profile_store.model_efforts_path)
    effort.log_override_status()


# Profile store — owns the active profile folder and its JSON files.
# Configure attachment_store before ConversationStore so delete_thread() always
# targets the active profile's attachments folder, then sweep orphans last.
profile_store = ProfileStore(resolve_initial_profile_dir())
_configure_profile_paths()
conversation_store = ConversationStore(db_path=str(profile_store.db_path))
mcp_manager = MCPClientManager(config_path=profile_store.mcp_config_path)
attachment_store.sweep_orphans(conversation_store.list_known_ids())


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Auto-connect MCP servers on startup, clean disconnect on shutdown."""
    await mcp_manager.auto_connect_servers()
    yield
    await mcp_manager.disconnect_all()


app = FastAPI(
    title="WordLLMs Backend (LangGraph)",
    version="2.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

def _resolve_attachments_or_400(conversation_id: str, attachments) -> list[dict]:
    """Load attachment items for a conversation, raising HTTP 400 if any ref is missing."""
    refs = [{"id": a.id, "filename": a.filename} for a in attachments]
    items, missing_ids = attachment_store.load_for_injection(conversation_id, refs)
    if missing_ids:
        missing_filenames = [a.filename for a in attachments if a.id in missing_ids]
        raise HTTPException(
            status_code=400,
            detail=f"Attachment content missing on server: {', '.join(missing_filenames)}",
        )
    return items


def inject_attachments(request: ChatRequest | AgentRequest | MultiAgentRequest) -> list[dict]:
    """Resolve attachment refs to server-stored content and inject into the last user message.

    Attachments are id references only (see POST /api/attachments) — base64
    already crossed the wire at upload time. Mutates request.messages in-place
    via `compose_user_content`, the single code path shared with the
    /api/conversation/edit handler, so a message restored from history is
    byte-identical to a freshly sent one.

    Raises HTTPException(400) — never sends silently — if conversation_id is
    missing, if any referenced attachment is missing on server, or if the
    target user message isn't plain text.

    Returns list of truncation warnings (empty if none).
    """
    if not request.attachments:
        return []

    if not request.conversation_id:
        raise HTTPException(
            status_code=400,
            detail="conversation_id is required when attachments are present",
        )

    items = _resolve_attachments_or_400(request.conversation_id, request.attachments)

    # Find last user message
    user_msg = None
    for msg in reversed(request.messages):
        if msg.role == "user":
            user_msg = msg
            break
    if user_msg is None:
        raise HTTPException(status_code=400, detail="No user message found to attach files to")
    if not isinstance(user_msg.content, str):
        raise HTTPException(
            status_code=400,
            detail="User message content must be plain text before attachments are injected",
        )

    user_msg.content, truncation_warnings = compose_user_content(
        user_msg.content, items, request.attachment_char_limit,
    )
    return truncation_warnings


def sse_response(event_generator: AsyncGenerator[dict, None]) -> StreamingResponse:
    async def encode_sse():
        async for event in event_generator:
            event_type = event["event"]
            data = event["data"] if isinstance(event["data"], str) else json.dumps(event["data"])
            yield f"event: {event_type}\ndata: {data}\n\n".encode("utf-8")
    return StreamingResponse(encode_sse(), media_type="text/event-stream")


async def _tracked(gen: AsyncGenerator[dict, None]) -> AsyncGenerator[dict, None]:
    """Wrap an SSE generator so the active-streams counter is bumped while it runs.

    The counter is read by GET /api/profile and gates POST /api/profile/path.
    Increment happens on first iteration; decrement runs in finally so it fires
    even on client disconnect or generator-close.
    """
    profile_store.increment_active_streams()
    try:
        async for ev in gen:
            yield ev
    finally:
        profile_store.decrement_active_streams()

@app.get("/api/health")
async def health_check():
    return {"status": "ok", "service": "wordllms-backend-langgraph"}

@app.get("/api/tools")
async def list_tools():
    tools = [
        {"name": n, "description": t.description, "kind": "client",
         "category": CLIENT_TOOL_CATEGORY[n]}
        for n, t in CLIENT_TOOLS.items()
    ] + [
        {"name": n, "description": t.description, "kind": "server",
         "category": "server"}
        for n, t in SERVER_TOOLS.items()
    ]
    tools.append({"name": "web_search", "kind": "server", "category": "server",
                  "description": "Search the web for current information."})
    return {"tools": tools}

@app.get("/api/model-capabilities")
async def model_capabilities(provider: str, model: str = ""):
    """What reasoning-effort tiers does (provider, model) support?

    Pure capability lookup: takes no credentials and makes no upstream call.
    Backs the Settings reasoning-effort dropdown so it only offers tiers the
    selected model actually supports.
    """
    return effort.supported_ladder(provider, model)

@app.get("/api/proxy/image")
async def proxy_image(url: str):
    """Fetch a remote image server-side for the `insert_image` Word tool.

    The add-in cannot fetch most image URLs itself (CORS, hotlink protection),
    and Word cannot decode every format the web serves. See image_proxy.py.
    """
    try:
        image = await fetch_image(url)
    except ImageProxyError as exc:
        # A bad URL is the caller's problem, not a server fault — 400 keeps the
        # message intact for the LLM instead of surfacing as a generic 500.
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "base64": image.base64,
        "contentType": image.content_type,
        "sourceContentType": image.source_content_type,
        "converted": image.converted,
        "byteSize": image.byte_size,
    }

@app.get("/api/context-stats/{conversation_id}")
async def context_stats(conversation_id: str):
    chars, tokens = conversation_store.get_context_stats(conversation_id)
    return {"chars": chars, "tokens": tokens}

@app.post("/api/attachments")
def upload_attachments(request: AttachmentUploadRequest):
    """Upload attachment files once; returns ids to reference from /api/chat,
    /api/agent, /api/multiagent, and /api/conversation/edit.

    Sync `def` (not `async def`) so FastAPI runs it in its threadpool — parsing
    (MarkItDown, base64 decode) must never block the event loop.
    """
    try:
        files = [{"filename": f.filename, "data": f.data} for f in request.files]
        results = attachment_store.save_attachments(request.conversation_id, files)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"attachments": results}

def _sse_stream(
    event_gen_factory,
    truncation_warnings: list[dict] | None = None,
) -> StreamingResponse:
    """Wrap an async event-generator factory with SSE encoding, tracking, and error forwarding.

    JSON serialization stays inside the try block so serialization errors reach
    the client as an SSE error event rather than dropping the stream silently.
    """
    async def generate():
        if truncation_warnings:
            yield {"event": "warning", "data": json.dumps({"warnings": truncation_warnings})}
        try:
            async for event in event_gen_factory():
                yield {"event": event["event"], "data": json.dumps(event["data"])}
        except Exception as e:
            yield {"event": "error", "data": json.dumps({"error": str(e)})}
    return sse_response(_tracked(generate()))


# --- Chat Endpoint (Standard Stream) ---
@app.post("/api/chat")
async def chat_completion(request: ChatRequest):
    truncation_warnings = inject_attachments(request)
    llm_timeout = adjust_timeout_for_provider(request.llm_timeout, request.provider)

    async def run():
        model = _build_model(request, llm_timeout)
        async for event in stream_chat(
            model=model,
            messages=request.messages,
            filter_thinking=request.filter_thinking,
            language=request.language,
            additional_system_prompt=request.additional_system_prompt,
            conversation_id=request.conversation_id,
            conversation_store=conversation_store,
            max_context_tokens=request.max_context_tokens,
            llm_timeout=llm_timeout,
            document_content=request.document_content,
        ):
            yield event

    return _sse_stream(run, truncation_warnings)


# --- Agent Endpoint (LangGraph Start) ---
@app.post("/api/agent")
async def agent_completion(request: AgentRequest):
    truncation_warnings = inject_attachments(request)
    llm_timeout = adjust_timeout_for_provider(request.llm_timeout, request.provider)

    async def run():
        model = _build_model(request, llm_timeout)
        if not request.tools:
            raise ValueError("No tools provided — frontend must send the active tool list")
        server_tools, client_tools, tool_warnings = get_tools(
            request.tools, tavily_api_key=request.tavily_api_key, mcp_manager=mcp_manager,
        )
        for warning in tool_warnings:
            yield {"event": "warning", "data": {"message": warning}}

        async for event in stream_agent(
            model=model,
            messages=request.messages,
            tools=server_tools,
            client_tools=client_tools,
            recursion_limit=request.recursion_limit,
            filter_thinking=request.filter_thinking,
            language=request.language,
            additional_system_prompt=request.additional_system_prompt,
            thread_id=request.thread_id,
            conversation_id=request.conversation_id,
            conversation_store=conversation_store,
            max_context_tokens=request.max_context_tokens,
            llm_timeout=llm_timeout,
            enable_todos=request.enable_todos,
        ):
            yield event

    return _sse_stream(run, truncation_warnings)


# --- Agent Continue Endpoint (LangGraph Resume) ---
@app.post("/api/agent/continue")
async def agent_continue(request: AgentContinueRequest):
    llm_timeout = adjust_timeout_for_provider(request.llm_timeout, request.provider)

    async def run():
        model = _build_model(request, llm_timeout)
        if not request.tools:
            raise ValueError("No tools in continue request — frontend must send the original tool list")
        # Unavailable MCP tools are logged by get_tools; no warning event here,
        # the initial /api/agent call already told the user about them.
        server_tools, client_tools, _ = get_tools(
            request.tools, tavily_api_key=request.tavily_api_key, mcp_manager=mcp_manager,
        )
        async for event in resume_agent(
            model=model,
            session_id=request.session_id,
            tool_results=[tr.model_dump() for tr in request.tool_results],
            server_tools=server_tools,
            client_tools=client_tools,
            filter_thinking=request.filter_thinking,
            conversation_store=conversation_store,
            max_context_tokens=request.max_context_tokens,
            llm_timeout=llm_timeout,
            recursion_limit=request.recursion_limit,
            enable_todos=request.enable_todos,
        ):
            yield event

    return _sse_stream(run)


@app.post("/api/multiagent")
async def multiagent_completion(request: MultiAgentRequest):
    truncation_warnings = inject_attachments(request)

    async def run():
        # 1. Instantiate Expert models (apply local-provider timeout multiplier per role)
        expert_models = []
        expert_max_context_tokens = []
        expert_llm_timeouts = []
        for cfg in request.experts:
            role_timeout = adjust_timeout_for_provider(request.llm_timeout, cfg.provider)
            expert_models.append(_build_model(cfg, role_timeout))
            expert_max_context_tokens.append(cfg.max_context_tokens)
            expert_llm_timeouts.append(role_timeout)

        # 2. Instantiate Overseer model
        overseer_llm_timeout = adjust_timeout_for_provider(request.llm_timeout, request.overseer.provider)
        overseer_model = _build_model(request.overseer, overseer_llm_timeout)
        overseer_max_context_tokens = request.overseer.max_context_tokens

        # 3. Instantiate Synthesizer model (Parallel mode only; defaults to overseer)
        if request.synthesizer:
            synthesizer_llm_timeout = adjust_timeout_for_provider(request.llm_timeout, request.synthesizer.provider)
            synthesizer_model = _build_model(request.synthesizer, synthesizer_llm_timeout)
            synthesizer_max_context_tokens = request.synthesizer.max_context_tokens
        else:
            synthesizer_model = overseer_model
            synthesizer_max_context_tokens = overseer_max_context_tokens
            synthesizer_llm_timeout = overseer_llm_timeout

        # 4. Resolve Tools — experts get read + select + server/MCP; supervisors get all
        supervisor_names = list(request.tools)
        expert_names = [
            n for n in request.tools
            if n not in CLIENT_TOOLS or CLIENT_TOOL_CATEGORY[n] != "write"
        ]
        expert_server_tools, expert_client_tools, _ = get_tools(
            expert_names, tavily_api_key=request.tavily_api_key, mcp_manager=mcp_manager,
        )
        supervisor_server_tools, supervisor_client_tools, tool_warnings = get_tools(
            supervisor_names, tavily_api_key=request.tavily_api_key, mcp_manager=mcp_manager,
        )
        for warning in tool_warnings:
            yield {"event": "warning", "data": {"message": warning}}

        # 5. Start the LangGraph Multi-Agent Stream
        async for event in stream_multiagent(
            mode=request.mode,
            expert_models=expert_models,
            overseer_model=overseer_model,
            synthesizer_model=synthesizer_model,
            messages=request.messages,
            max_rounds=request.max_rounds,
            expert_server_tools=expert_server_tools,
            expert_client_tools=expert_client_tools,
            supervisor_server_tools=supervisor_server_tools,
            supervisor_client_tools=supervisor_client_tools,
            recursion_limit=request.recursion_limit,
            language=request.language,
            additional_system_prompt=request.additional_system_prompt,
            conversation_id=request.conversation_id,
            conversation_store=conversation_store,
            expert_max_context_tokens=expert_max_context_tokens,
            overseer_max_context_tokens=overseer_max_context_tokens,
            synthesizer_max_context_tokens=synthesizer_max_context_tokens,
            llm_timeout=request.llm_timeout,
            expert_llm_timeouts=expert_llm_timeouts,
            overseer_llm_timeout=overseer_llm_timeout,
            synthesizer_llm_timeout=synthesizer_llm_timeout,
            expert_full_history=request.expert_full_history,
            use_expert_parallelization=request.use_expert_parallelization,
        ):
            yield event

    return _sse_stream(run, truncation_warnings)


@app.post("/api/multiagent/continue")
async def multiagent_continue(request: MultiAgentContinueRequest):
    async def run():
        # Session restoration happens via chat_multiagent's internal cache.
        async for event in resume_multiagent(
            multiagent_session_id=request.session_id,
            tool_results=[tr.model_dump() for tr in request.tool_results],
            conversation_store=conversation_store,
        ):
            yield event

    return _sse_stream(run)


# --- MCP Server Management Endpoints ---
#
# Every handler funnels failures through _mcp_error so the frontend gets the
# real message in `detail` with a meaningful status, instead of an unhandled
# exception rendering as an opaque 500 traceback.

def _mcp_error(e: Exception) -> HTTPException:
    """Map an MCP manager failure to an HTTP error carrying the real message."""
    if isinstance(e, HTTPException):
        return e
    status = 404 if "not found" in str(e).lower() else 400 if isinstance(e, ValueError) else 502
    return HTTPException(status_code=status, detail=f"{type(e).__name__}: {e}")


@app.get("/api/mcp/servers")
async def list_mcp_servers():
    """List all configured MCP servers with status and discovered tools."""
    try:
        return {"servers": mcp_manager.list_servers()}
    except Exception as e:
        raise _mcp_error(e)


@app.post("/api/mcp/servers")
async def add_mcp_server(request: MCPServerAddRequest):
    """Add a new MCP server configuration."""
    try:
        cfg = mcp_manager.add_server(
            name=request.name,
            command=request.command,
            args=request.args,
            env=request.env,
        )
    except Exception as e:
        raise _mcp_error(e)
    return {"server": {**cfg.__dict__, "status": "disconnected", "tools": []}}


@app.put("/api/mcp/servers/{server_id}")
async def update_mcp_server(server_id: str, request: MCPServerUpdateRequest):
    """Update an existing MCP server configuration."""
    try:
        cfg = mcp_manager.update_server(
            server_id,
            name=request.name,
            command=request.command,
            args=request.args,
            env=request.env,
        )
    except Exception as e:
        raise _mcp_error(e)
    return {"server": {**cfg.__dict__, "status": "connected" if mcp_manager.is_connected(server_id) else "disconnected"}}


@app.delete("/api/mcp/servers/{server_id}")
async def delete_mcp_server(server_id: str):
    """Remove an MCP server configuration (disconnects if connected).

    Returns the server's tool-name prefix so the frontend can drop its tools
    from the enabled set without re-implementing the name sanitizer.
    """
    try:
        tool_prefix = await mcp_manager.remove_server(server_id)
    except Exception as e:
        raise _mcp_error(e)
    return {"ok": True, "tool_prefix": tool_prefix}


@app.post("/api/mcp/servers/{server_id}/connect")
async def connect_mcp_server(server_id: str):
    """Connect to an MCP server and discover its tools."""
    try:
        tools = await mcp_manager.connect(server_id)
    except Exception as e:
        raise _mcp_error(e)
    return {"tools": tools}


@app.post("/api/mcp/servers/{server_id}/disconnect")
async def disconnect_mcp_server(server_id: str):
    """Disconnect from an MCP server."""
    try:
        await mcp_manager.disconnect(server_id)
    except Exception as e:
        raise _mcp_error(e)
    return {"ok": True}


@app.get("/api/mcp/servers/{server_id}/tools")
async def list_mcp_server_tools(server_id: str):
    """List tools discovered from a connected MCP server."""
    try:
        tools = mcp_manager.get_server_tools(server_id)
    except Exception as e:
        raise _mcp_error(e)
    return {"tools": tools}


# --- Thread CRUD Endpoints (GUI display history) ---

def _annotate_attachments(thread: dict) -> dict:
    """Mark each message attachment ref with whether its content still resolves on disk.

    Operates on the freshly-deserialized dict returned by ConversationStore
    (json.loads per call), not the stored DB row, so this never mutates what's
    persisted — only the response.
    """
    available = attachment_store.available_ids(thread["id"])
    for msg in thread.get("messages", []):
        atts = msg.get("attachments")
        if not atts:
            continue
        for att in atts:
            att["available"] = att.get("id") in available if "id" in att else False
    return thread


@app.get("/api/threads")
async def list_threads(limit: int = 50):
    threads = conversation_store.list_threads(limit=limit)
    threads = [_annotate_attachments(t) for t in threads]
    return {"threads": threads}


@app.get("/api/threads/{thread_id}")
async def get_thread(thread_id: str):
    thread = conversation_store.get_thread(thread_id)
    if thread is None:
        return {"thread": None}
    thread = _annotate_attachments(thread)
    return {"thread": thread}


@app.post("/api/threads")
async def save_thread(request: ThreadSaveRequest):
    thread_data = {
        "id": request.id,
        "title": request.title,
        "messages": [m.model_dump(exclude_none=True) for m in request.messages],
        "mode": request.mode,
        "provider": request.provider or "",
        "model": request.model or "",
        "messageCount": request.messageCount,
        "createdAt": request.createdAt or "",
        "updatedAt": request.updatedAt or "",
    }
    conversation_store.save_thread(thread_data)
    return {"ok": True}


@app.delete("/api/threads/{thread_id}")
async def delete_thread(thread_id: str):
    deleted = conversation_store.delete_thread(thread_id)
    return {"deleted": deleted}


# --- Conversation Edit/Fork Endpoints ---

@app.post("/api/conversation/edit")
async def edit_message(request: EditMessageRequest):
    items = _resolve_attachments_or_400(request.conversation_id, request.attachments)
    content, _truncation_warnings = compose_user_content(
        request.new_content, items, request.attachment_char_limit,
    )
    try:
        conversation_store.edit_user_message(
            request.conversation_id, request.turn, content,
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {"ok": True}


@app.post("/api/conversation/truncate")
async def truncate_conversation(request: TruncateRequest):
    conversation_store.truncate_from_turn(request.conversation_id, request.from_turn)
    return {"ok": True}


@app.post("/api/conversation/fork")
async def fork_conversation(request: ForkRequest):
    conversation_store.fork_conversation(
        request.source_conversation_id,
        request.target_conversation_id,
        request.up_to_turn,
    )
    # So the forked thread's attachment refs still resolve to content.
    attachment_store.copy_conversation(request.source_conversation_id, request.target_conversation_id)
    return {"ok": True}


# --- Profile Endpoints ---

@app.get("/api/profile")
async def get_profile():
    """Full snapshot: path + settings + prompts + active_streams.

    Called once at app startup by the frontend to hydrate the profile store,
    and again after a profile switch.
    """
    return profile_store.snapshot()


def _enforce_browse_root(target: Path) -> Path:
    """Reject paths that escape the volume mount when running in Docker."""
    root = get_browse_root()
    if root is None:
        return target
    try:
        target.resolve().relative_to(root)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Profile must live under the mounted volume {root}. "
                "Pick a subfolder of the host directory you mounted."
            ),
        )
    return target


@app.post("/api/profile/path")
async def set_profile_path(request: ProfilePathRequest):
    """Switch the active profile folder.

    Refuses with 409 if any SSE stream is currently active — the user must
    wait for ongoing work to finish before switching.
    """
    new_path = request.path.strip()
    if not new_path:
        raise HTTPException(status_code=400, detail="Profile path is required")
    target = Path(new_path).expanduser()
    if not target.is_absolute():
        raise HTTPException(status_code=400, detail="Profile path must be absolute")
    _enforce_browse_root(target)

    try:
        profile_store.rebind(target)
    except RuntimeError as e:
        # Active streams — frontend should have disabled the UI, but enforce here too.
        raise HTTPException(status_code=409, detail=str(e))

    # Repoint attachment/pricing/effort paths first so delete_thread never touches the old profile,
    # then reopen DB & MCP, and sweep orphans last against the new DB's known_ids.
    _configure_profile_paths()
    conversation_store.switch_database(str(profile_store.db_path))
    await mcp_manager.reload_from(profile_store.mcp_config_path)
    attachment_store.sweep_orphans(conversation_store.list_known_ids())

    return profile_store.snapshot()


@app.put("/api/profile/settings")
async def save_profile_settings(payload: dict):
    """Replace settings.json with the given dict. Frontend owns the schema."""
    profile_store.save_settings(payload)
    return {"ok": True}


@app.put("/api/profile/prompts")
async def save_profile_prompts(payload: dict):
    """Replace prompts.json with the given dict. Frontend owns the schema."""
    profile_store.save_prompts(payload)
    return {"ok": True}


@app.get("/api/profile/browse-dir")
async def browse_directory(path: str = ""):
    """Directory listing for the profile-folder picker. Folders only.

    In Docker, browsing is clamped to the volume mount so the user can't
    pick a container-only path.
    """
    root = get_browse_root()
    target = Path(path).expanduser() if path else (root or profile_store.path)
    _enforce_browse_root(target)
    if not target.exists() or not target.is_dir():
        raise HTTPException(status_code=400, detail=f"Directory not found: {target}")
    try:
        entries = [
            {"name": item.name, "path": str(item), "is_dir": True}
            for item in sorted(target.iterdir(), key=lambda x: x.name.lower())
            if item.is_dir()
        ]
        # Suppress 'parent_path' once we hit the browse root so the UI can't
        # navigate above it.
        at_root = root is not None and target.resolve() == root
        parent = None if (at_root or target.parent == target) else str(target.parent)
        return {"current_path": str(target), "parent_path": parent, "entries": entries}
    except PermissionError:
        raise HTTPException(status_code=403, detail=f"Permission denied: {target}")


# Serve static files
if DIST_DIR.exists():
    _NO_CACHE = {"Cache-Control": "no-cache, no-store, must-revalidate"}

    @app.get("/{path:path}")
    async def serve_static(path: str):
        file_path = DIST_DIR / path
        if file_path.exists() and file_path.is_file():
            return FileResponse(file_path, headers=_NO_CACHE)
        # Only serve index.html for SPA navigation routes, not missing asset files
        if "." in path.split("/")[-1]:
            raise HTTPException(status_code=404, detail=f"Not found: {path}")
        return FileResponse(DIST_DIR / "index.html", headers=_NO_CACHE)

    @app.get("/")
    async def serve_index():
        return FileResponse(DIST_DIR / "index.html", headers=_NO_CACHE)