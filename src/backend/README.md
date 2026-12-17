# Python Backend for WordLLMs

FastAPI backend that handles all LLM/AI calls, tool orchestration, MCP server connections, file attachments, profile persistence, and API cost estimation. Supports chat (Ask), single-agent, and multi-agent modes with unified SQLite conversation history.

## Setup

```bash
# Install dependencies (from project root, using the repo virtualenv)
.venv\Scripts\pip.exe install -r requirements.txt
```

## Running

### Option 1: Command Line
```bash
# From project root
.venv\Scripts\uvicorn.exe src.backend.main:app --host 0.0.0.0 --port 8000

# With auto-reload for development
.venv\Scripts\uvicorn.exe src.backend.main:app --host 0.0.0.0 --port 8000 --reload

# Or serve on port 3000 (matching release/self-hosted/manifest.xml)
.venv\Scripts\uvicorn.exe src.backend.main:app --host 0.0.0.0 --port 3000
```

### Option 2: VSCode Tasks
Press `Ctrl+Shift+P` → "Tasks: Run Task" → Select:
- **Start Python Backend** — Run without reload
- **Start Python Backend (Reload)** — Run with auto-reload

### Option 3: VSCode Debug
Press `F5` or go to Run & Debug panel, select:
- **Python: Debug Backend** — Debug mode
- **Python: Debug Backend (Reload)** — Debug with auto-reload

## API Endpoints

### Chat & Agent (SSE Streaming)
| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/chat` | POST | Chat completion (SSE streaming, no tools, optional per-turn `document_content`) |
| `/api/agent` | POST | LangGraph agent with tools and optional `write_todos` (SSE streaming) |
| `/api/agent/continue` | POST | Resume paused agent after client-side Word tool execution |
| `/api/multiagent` | POST | Multi-expert orchestration (parallel or collaborative) |
| `/api/multiagent/continue` | POST | Resume multiagent after client tool results |

### Thread, Conversation & Attachment Management
| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/threads` | GET | List conversation threads (annotates attachment `available` status) |
| `/api/threads/{thread_id}` | GET | Retrieve a single thread |
| `/api/threads` | POST | Save/update a thread |
| `/api/threads/{thread_id}` | DELETE | Delete a thread and its attachment folder |
| `/api/conversation/edit` | POST | Edit user message in-place at a specific turn |
| `/api/conversation/truncate` | POST | Truncate conversation entries from a given turn onward |
| `/api/conversation/fork` | POST | Fork conversation (and attachments) up to a specific turn |
| `/api/context-stats/{id}` | GET | Get character and estimated token counts for a conversation |
| `/api/attachments` | POST | Upload and parse attachments once (150 MB total cap); returns attachment IDs |

### Profile Persistence
| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/profile` | GET | Full profile snapshot (`path`, `host_path`, `browse_root`, `settings`, `prompts`, `active_streams`) |
| `/api/profile/path` | POST | Switch active profile folder (returns `409` if any SSE stream is active) |
| `/api/profile/settings` | PUT | Replace `settings.json` in the active profile folder |
| `/api/profile/prompts` | PUT | Replace `prompts.json` in the active profile folder |
| `/api/profile/browse-dir` | GET | List subdirectories for the profile folder picker (clamped to mount root in Docker) |

### MCP Server Management
| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/mcp/servers` | GET | List configured MCP servers with connection status, errors, and discovered tools |
| `/api/mcp/servers` | POST | Add a new stdio MCP server config |
| `/api/mcp/servers/{server_id}` | PUT | Update an existing MCP server config |
| `/api/mcp/servers/{server_id}` | DELETE | Disconnect and remove an MCP server config |
| `/api/mcp/servers/{server_id}/connect` | POST | Spawn server subprocess, initialize session, and discover tools |
| `/api/mcp/servers/{server_id}/disconnect` | POST | Cleanly disconnect an MCP server |
| `/api/mcp/servers/{server_id}/tools` | GET | List tools discovered from a connected MCP server |

### Discovery, Capabilities, Utilities & Static
| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/health` | GET | Health check |
| `/api/tools` | GET | Tool manifest: `name`, `description`, `kind` (`client`/`server`), `category` (`read`/`select`/`write`/`server`) |
| `/api/model-capabilities` | GET | Query supported reasoning-effort tiers (`?provider=<p>&model=<m>`) |
| `/api/proxy/image` | GET | SSRF-guarded remote image fetch + PNG transcode fallback for `insert_image` (`?url=<url>`) |
| `/` | GET | Serve built frontend from `/dist` (after `yarn build`) |

## Architecture

```
src/backend/
├── main.py                      # FastAPI app, endpoints, lifespan MCP auto-connect, CORS, static serving
├── schemas.py                   # Pydantic request/response models
├── profile_store.py             # Active profile folder ownership, settings/prompts JSON, DATA_VERSION check
├── conversation_store.py        # SQLite-backed unified consigliere history & GUI threads
├── attachment_store.py          # Server-side attachment persistence per conversation
├── file_processing.py           # File parsing (MarkItDown) & unified user-content composition
├── image_proxy.py               # SSRF-guarded remote image fetcher & Pillow PNG transcoder
├── pricing.py                   # litellm cost calculation & model_costs.json overrides
├── mcp_integration/
│   └── client_manager.py        # Dedicated-task stdio MCP client & LangChain tool wrapper
├── agents/
│   ├── chat_agent.py            # Chat & single-agent LangGraph StateGraph, ThinkingRouter, TodoWrite
│   ├── chat_multiagent.py       # Multi-expert parallel & collaborative orchestration, ToolBroker
│   ├── context.py               # Model-specific token counting, trimming, stale doc-read dedup
│   ├── llm_retry.py             # Sync/async timeout enforcement & tenacity / LangGraph RetryPolicy
│   └── utils.py                 # Text content extraction & stop-reason helpers
├── prompts/
│   └── system_prompts.py        # All system prompt generators, inject_behavior(), inject_document()
├── providers/
│   ├── base.py                  # Unified ChatLiteLLM factory (create_model) + WORDLLMS_USE_LEGACY=1 fallback
│   ├── effort.py                # Reasoning-effort capability resolution & model_efforts.json overrides
│   ├── provider_openai.py       # Legacy OpenAI module
│   ├── provider_anthropic.py    # Legacy Anthropic module
│   ├── provider_azure.py        # Legacy Azure OpenAI / AI Services module
│   ├── provider_gemini.py       # Legacy Google Gemini module
│   ├── provider_groq.py         # Legacy Groq module
│   ├── provider_togetherai.py   # Legacy Together AI module
│   ├── provider_ollama.py       # Legacy Ollama module
│   └── provider_lmstudio.py     # Legacy LM Studio module
└── tools/
    ├── __init__.py              # Tool registry & expert/supervisor category splits
    ├── web.py                   # web_search (Tavily), fetch_url
    ├── calculator.py            # Safe math eval
    ├── date.py                  # Current date/time
    └── word_tools.py            # 28 client-side Word tool schemas (single source of truth)
```

### Providers

By default, `providers/base.py` creates `_TaggedChatLiteLLM` (`langchain-litellm`) instances for all **8 providers** with `litellm.drop_params = True`. Setting `WORDLLMS_USE_LEGACY=1` falls back to the legacy per-provider LangChain classes:

| Provider | LiteLLM Model Prefix | Legacy Module / Class |
|----------|----------------------|-----------------------|
| OpenAI | `openai/<model>` | `provider_openai.py` (`ChatOpenAI`) |
| Anthropic | `anthropic/<model>` | `provider_anthropic.py` (`ChatAnthropic`) |
| Azure | `azure/<deployment>` (`gpt-*`) or `azure_ai/<model>` | `provider_azure.py` (`AzureChatOpenAI` / Foundry) |
| Google Gemini | `gemini/<model>` | `provider_gemini.py` (`ChatGoogleGenerativeAI`) |
| Groq | `groq/<model>` | `provider_groq.py` (`ChatGroq`) |
| Together AI | `together_ai/<model>` | `provider_togetherai.py` (`ChatOpenAI`) |
| Ollama | `ollama_chat/<model>` | `provider_ollama.py` (`ChatOllama`) |
| LM Studio | `lm_studio/<model>` | `provider_lmstudio.py` (`ChatOpenAI`) |

`providers/effort.py` resolves reasoning-effort tiers (`none`, `low`, `medium`, `high`, `xhigh`, `max`) using `model_efforts.json` overrides, litellm capability metadata, base-model name inference, and conservative fallbacks.

### Tools

**Server-side tools** (run on backend):
- `web_search` — Tavily API search (requires `tavily_api_key`; skipped if not configured)
- `fetch_url` — HTTP fetch with HTML-to-text conversion
- `calculate` — Safe math expression evaluation
- `get_current_date` — Current local/UTC/ISO/Unix date and time
- `write_todos` — Opt-in TodoWrite planning tool in single-agent mode (`enable_todos=True`)
- **MCP tools** (`mcp_<server>_<tool>`) — Dynamically discovered from connected stdio MCP servers

**Client-side Word tools** (28 tools, executed in browser via Office.js):

`tools/word_tools.py` is the single source of truth for every Word tool's name, description, schema, and category. It splits them into `READ_TOOLS` (6), `SELECT_TOOLS` (4), and `WRITE_TOOLS` (18), and derives `CLIENT_TOOL_CATEGORY` from that split. `tools/__init__.py` derives `READ_ONLY_WORD_TOOLS` / `WRITE_WORD_TOOLS` from it, which is how multi-agent mode restricts expert access (experts get read + select + server/MCP tools; supervisors get everything the user enabled).

The frontend holds only the Office.js executors (`src/frontend/utils/wordTools.ts`) and fetches names and descriptions from `/api/tools`; a parity check fails loudly if the two registries ever diverge.

### Execution Modes

**Chat & Single Agent** (`agents/chat_agent.py`):
- `stream_chat()` for simple chat (with optional per-turn `document_content` injection)
- `stream_agent()` / `resume_agent()` for the LangGraph `StateGraph` (`agent` → `tools` loop) with client-tool `interrupt()`/`Command(resume=...)` and optional `write_todos`
- `ThinkingRouter` routes `<think>...</think>` blocks for reasoning models

**Multi-Agent** (`agents/chat_multiagent.py`):
- **Parallel mode**: 2–4 experts run concurrently (via `ToolBroker` batching client tool calls) or sequentially; Synthesizer combines results and applies document edits
- **Collaborative mode**: Experts discuss across rounds (1–50) with private memory in Combined (tools + JSON schema) or Legacy (`<public>`/`<private>` XML + optional Formatter fallback) mode; Overseer evaluates rounds and performs final actions
- Expert/supervisor tool separation (experts get read + select tools, supervisor gets everything enabled)

### Conversation History & Profile Storage

- **Profile folder** (`profile_store.py`): Stores `conversations.db`, `attachments/`, `settings.json`, `prompts.json`, `mcp_servers.json`, optional `model_costs.json` / `model_efforts.json`, and `data_version.json`.
- **Conversation store** (`conversation_store.py`): SQLite WAL-mode unified "consigliere" model maintains cross-mode history:
  - **Public entries**: User messages + final consigliere responses (visible to all consigliere personas)
  - **Consigliere entries**: Tool interactions from chat/agent/overseer/synthesizer
  - Expert messages are task-scoped and never stored in long-term history
  - Linked across mode switches via `conversation_id`

### SSE Streaming, Timeouts & Retries

- Event types: `text`, `thinking`, `tool_call`, `client_tool_call`, `message`, `overseer_decision`, `turn`, `warning`, `error`, `done`
- Per-call timeout configurable (`llm_timeout`, default 90s, min 5s); local providers (`ollama`, `lmstudio`) automatically receive a 10× timeout multiplier
- Retries via LangGraph `LLM_RETRY_POLICY` and tenacity (`llm_retry.py`): 4 total attempts (1 initial + 3 retries), including `TimeoutError` and transient upstream 5xx errors

## Debugging

Set breakpoints in Python files and use the VSCode debug configurations:
- [main.py](main.py) — API endpoints, SSE streaming
- [agents/chat_agent.py](agents/chat_agent.py) — Chat & single-agent logic, tool execution
- [agents/chat_multiagent.py](agents/chat_multiagent.py) — Multi-expert orchestration
- [providers/base.py](providers/base.py) & [providers/effort.py](providers/effort.py) — Model factory & reasoning effort
- [tools/](tools/) — Tool implementations & schemas

### Disable Streaming for Easier Debugging

1. Open [agents/chat_agent.py](agents/chat_agent.py)
2. Change `ENABLE_STREAM = True` to `ENABLE_STREAM = False` (line 33)
3. Restart the server

Remember to re-enable streaming before production use.

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `WORDLLMS_PROFILE_DIR` | *(unset)* | Highest-priority override for the active profile folder path |
| `DATA_DIR` | *(unset; `/app/data` in Docker)* | Legacy/Docker profile folder override (fallback if `WORDLLMS_PROFILE_DIR` is unset; otherwise uses `~/.wordllms/profile.json` or `~/Documents/WordLLMs`) |
| `RUNNING_IN_DOCKER` | *(unset; `1` in Docker)* | Clamps profile folder browsing to the mounted volume and rewrites `localhost`/`127.0.0.1` to `host.docker.internal` for local LLM providers |
| `WORDLLMS_HOST_PATH` | *(unset)* | Host-side filesystem path mapped to `/app/data` in Docker (used by the UI to display Windows/host paths) |
| `WORDLLMS_USE_LEGACY` | *(unset)* | Set to `1` to bypass `ChatLiteLLM` and fall back to legacy per-provider LangChain classes |

All provider credentials and model parameters are stored in the profile's `settings.json` and passed per request from the frontend.

## Logs

Server logs appear in the terminal. Key log prefixes:
- `[ProfileStore]` — Active profile path, switches, data version archiving
- `[AttachmentStore]` — Orphan attachment folder cleanup
- `[effort]` — `model_efforts.json` load status and per-call effort resolution
- `[pricing]` — Cost calculation warnings (non-fatal)
- `[MCP]` — MCP server lifecycle and tool discovery
- `[Graph:Agent]` / `[Graph:Tools]` / `[MultiAgent:*]` — Agent execution traces
