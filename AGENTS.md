# AGENTS.md

This file provides guidance to coding agents when working with code in this repository.

## Project Overview

WordLLMs is a Microsoft Word Add-in (Vue 3 + TypeScript frontend, Python FastAPI backend) that integrates AI chat, single-agent, and multi-agent LLM workflows directly into Microsoft Word with Office.js document manipulation tools. It supports **8 AI providers** (OpenAI, Anthropic, Azure OpenAI / Azure AI Services, Google Gemini, Groq, Together AI, Ollama, LM Studio) and external MCP servers.

## Run Environment

Windows 11. **Always** use the repo virtualenv explicitly for Python commands — `.venv\Scripts\python.exe` and `.venv\Scripts\pip.exe` — rather than bare `python`/`pip`.

## Development Commands

### Frontend (Vue 3 Add-in)
```bash
yarn dev          # Start dev server on port 3000
yarn build        # Production build to /dist
yarn serve        # Preview production build on port 3000
yarn lint         # Run ESLint (note: use `npx eslint src/frontend` to skip root/venv files)
yarn lint:fix     # Run ESLint with auto-fix
yarn lint:style   # Run Stylelint on Vue/CSS files
yarn lint:dpdm    # Check for circular dependencies
```

### Backend (Python FastAPI Server)
```bash
# From project root (using repo virtualenv)
.venv\Scripts\pip.exe install -r requirements.txt
.venv\Scripts\python.exe src/backend/main.py          # Start backend on port 8000
# or
.venv\Scripts\uvicorn.exe src.backend.main:app --host 0.0.0.0 --port 8000 --reload
```

### Live LLM Testing Policy
If a test makes **real** API calls, use the cheapest Haiku model and the minimum number of calls needed to prove the point. Never loop, benchmark, or fan out against a paid model when a stub or single call suffices.

## Architecture

### Core Technologies
- **Vue 3** with Composition API and TypeScript
- **Vite** + **TailwindCSS v4** for build and styling
- **Office.js** for Word document interaction and per-document settings (`Office.context.document.settings`)
- **FastAPI** (Python) backend with SSE streaming and static asset serving from `/dist`
- **LangChain** + **LangGraph** for agent and multi-agent orchestration
- **LiteLLM** (`langchain-litellm` / `litellm`) for unified provider access, token counting, reasoning-effort capabilities, and cost calculation
- **SQLite** + **profile-folder JSON files** (`profile_store.py`, `conversation_store.py`, `attachment_store.py`) for all persistent data

### Execution Model
All LLM requests run on the Python FastAPI backend and stream to the frontend over Server-Sent Events (SSE).
- **Browser Mode is deprecated**: `src/frontend/api/union.ts` is a thin shim that forwards everything to `src/frontend/api/backend.ts`. No client-side LangChain models or tools remain.
- Backend URL defaults to same origin (`""`) in `src/frontend/api/config.ts` and can be overridden via `setBackendUrl('http://localhost:8000')` for separate dev servers.

### Key Directories

#### Frontend (Vue/TypeScript)
```
src/frontend/
├── api/
│   ├── backend.ts            # Backend API client with SSE streaming (parseSSEStream)
│   ├── config.ts             # Backend URL configuration (leaf module)
│   ├── profile.ts            # Profile bootstrap + localStorage write-through sync
│   ├── toolManifest.ts       # GET /api/tools cache + strict parity check vs wordToolExecutors
│   ├── toolNames.ts          # camelCase <-> snake_case mapping (MCP passthrough)
│   ├── modelCapabilities.ts  # GET /api/model-capabilities cache for reasoning effort
│   ├── union.ts              # Thin legacy shim forwarding to backend.ts
│   ├── common.ts             # Word document insertion helpers
│   └── types.ts              # Provider/agent/multiagent option interfaces
├── utils/
│   ├── wordTools.ts          # Office.js executors for the 28 Word tools (wordToolExecutors)
│   ├── wordFormatter.ts      # Markdown-to-Word formatting helpers
│   ├── generalTools.ts       # GeneralToolName union type (implementations live in backend)
│   ├── documentSettings.ts   # Per-document active threadId in Office.context.document.settings
│   ├── settingPreset.ts      # Declarative settings schema + defaults
│   ├── enum.ts               # localStorage key constants
│   └── constant.ts           # Providers, model lists, default Quick Actions & System Prompts
├── pages/
│   ├── HomePage.vue          # Main Ask / Agent / MultiAgent interface
│   ├── SettingsPage.vue      # 7-tab settings UI (General, API, Multi-Agent, Quick Actions, System Prompts, Tools, MCP)
│   └── checkPointsPage.vue   # Conversation history drawer/list component
├── components/               # Reusable UI components (MultiAgentSettings, SettingCard, etc.)
└── i18n/locales/             # en.json, zh-cn.json (ESLint enforces sorted keys)
```

#### Backend (Python/FastAPI)
```
src/backend/
├── main.py                   # FastAPI app, SSE & REST endpoints, lifespan MCP startup, static serving
├── schemas.py                # Pydantic request/response models
├── profile_store.py          # Active profile folder ownership, DATA_VERSION compatibility check
├── conversation_store.py     # SQLite-backed unified consigliere history + GUI display threads
├── attachment_store.py       # Per-conversation server-side attachment storage (150 MB upload cap)
├── file_processing.py        # MarkItDown parsing + single user-content composer
├── image_proxy.py            # SSRF-guarded remote image fetcher + Pillow PNG transcoder
├── pricing.py                # litellm cost calculation + model_costs.json overrides
├── mcp_integration/
│   └── client_manager.py     # Dedicated-task stdio MCP client & LangChain tool wrapper
├── prompts/
│   └── system_prompts.py     # All system prompt generators (chat, agent, multiagent, inject_behavior, inject_document)
├── agents/
│   ├── chat_agent.py         # stream_chat, stream_agent, resume_agent, ThinkingRouter, TodoWrite support
│   ├── chat_multiagent.py    # Parallel & collaborative multi-expert orchestration + ToolBroker
│   ├── context.py            # Model-specific token counting, trimming, stale doc-read dedup
│   ├── llm_retry.py          # Sync/async timeout enforcement + tenacity / LangGraph RetryPolicy
│   └── utils.py              # Content text extraction & stop-reason normalization
├── providers/
│   ├── base.py               # Unified ChatLiteLLM factory (create_model) + WORDLLMS_USE_LEGACY=1 fallback
│   ├── effort.py             # Reasoning-effort capability resolution + model_efforts.json overrides
│   └── provider_*.py         # Legacy per-provider modules (openai, anthropic, azure, gemini, groq, togetherai, ollama, lmstudio)
└── tools/
    ├── __init__.py           # Tool registry (SERVER_TOOLS, CLIENT_TOOLS, ALL_TOOLS, category splits)
    ├── word_tools.py         # Single source of truth for all 28 client-side Word tool schemas
    ├── web.py                # web_search (Tavily API), fetch_url
    ├── calculator.py         # calculate_tool (safe math eval)
    └── date.py               # get_current_date_tool
```

### AI Provider Integration

- `src/backend/providers/base.py` routes all 8 providers (`openai`, `anthropic`, `azure`, `gemini`, `groq`, `togetherai`, `ollama`, `lmstudio`) through `_TaggedChatLiteLLM` (`langchain-litellm`) by default.
- `litellm.drop_params = True` is enabled globally (a deliberate exception to fail-loud) so unsupported provider params are dropped cleanly; `WORDLLMS_USE_LEGACY=1` falls back to legacy per-provider LangChain classes.
- Provider quirks handled in `providers/base.py`:
  - **Signature preservation**: `_TaggedChatLiteLLM._create_message_dicts()` re-attaches `provider_specific_fields` (Gemini 3/4 `thought_signature`) on assistant messages and tool calls, and `ConversationStore._serialize_message()` persists `additional_kwargs` (`provider_specific_fields`, `thinking_blocks`, `reasoning_items`, `reasoning_content`) across SQLite turns.
  - **Sampling param gating**: `temperature` is omitted when `supports_sampling_params` is `False` (Claude 4.7+/5.5/Fable), on active-reasoning OpenAI/Azure GPT-5/6/o-series models, and on Gemini 3+/4 at default `1.0`.
  - **Azure**: 3-way dispatch (`gpt-*` → Azure OpenAI with default `api_version="2025-04-01-preview"`, `claude-*` → Azure AI Anthropic with dynamic `max_tokens` up to `128000`, other models → Azure AI OpenAI-compatible v1).
  - **Anthropic**: dynamic `max_tokens` via `model_max_output_tokens()` (`64000` on Haiku 4.5, `128000` on Claude 4.6/4.7/5.5) to leave full headroom for adaptive thinking.
  - **Gemini**: passes `reasoning_effort` via `model_kwargs` for all Gemini generations — `litellm` natively maps it to `thinkingConfig.thinkingBudget` on Gemini 2.5 and `thinkingConfig.thinkingLevel` on Gemini 3+/4 (including `minimal` on Gemini 3 Flash and `xhigh` on Gemini 4 Neon/Hydrogen).
  - **Together AI**: forces `allowed_openai_params=["tools", "tool_choice"]` (and `reasoning_effort` only when litellm lacks capability metadata for that model) so models absent from litellm's static allowlist still get native tool calling.
  - **Strict kwarg forwarding**: `_TaggedChatLiteLLM` enforces `extra="forbid"` with Pydantic `PrivateAttr` tags; LiteLLM-only params (`reasoning_effort`, Azure `api_version`, `allowed_openai_params`) live in `model_kwargs`, and `timeout` maps to `request_timeout`.
  - **Ollama / LM Studio**: `RUNNING_IN_DOCKER=1` rewrites `localhost`/`127.0.0.1` to `host.docker.internal`; local providers automatically get a 10× timeout multiplier in `main.py`.
- Helper functions: `get_provider()`, `get_model_name()`, `get_effective_effort()`, `bind_tools_compat()`, `with_structured_output_compat()`.

### Reasoning Effort

`src/backend/providers/effort.py` is the single source of truth for reasoning-effort capabilities, backing both `GET /api/model-capabilities` (used by `SettingsPage.vue` and `MultiAgentSettings.vue`) and runtime clamping in `providers/base.py`.
- Effort ladder: `none`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max`.
- Precedence: (1) `model_efforts.json` `supported_efforts` → `override`; (2) `model_efforts.json` `base_model` alias; (3) litellm capability map via `litellm.litellm_core_utils.reasoning_effort_capability.resolve_supported_reasoning_efforts()` → `litellm` (honoring `reasoning_effort_levels`, all `supports_*_reasoning_effort` flags, `default_reasoning_effort`, and bare-twin inheritance; keeping `minimal` only when explicitly declared; excluding `none` on `thinking_always_on` / Gemini 4 always-on models and `max` on OpenAI/Azure Chat Completions; Together AI falls through to conservative fallback when litellm has no reasoning metadata for that model); (4) longest-substring base-model inference → `inferred`; (5) conservative `none/low/medium/high` → `fallback`.
- Cases `inferred`/`fallback` pass `base_model` (when inferred) and force `reasoning_effort` through via `allowed_openai_params` only when not already in `litellm.get_supported_openai_params()`, show an amber notice in Settings, and omit the effort tag from the cost footer (since confirmation is not guaranteed).
- `model_efforts.json` is read fresh per lookup (no restart needed); a malformed file is logged and ignored, never fatal.
- Multi-agent roles inherit effort from provider settings unless overridden per role.

### Agent Tools System

**Tool definitions — single source of truth**:
- `src/backend/tools/word_tools.py` owns all **28 client-side Word tools** (`READ_TOOLS`: 6, `SELECT_TOOLS`: 4, `WRITE_TOOLS`: 18) — name, description, JSON schema, and category (`read` / `select` / `write`), enforced by `assert len(CLIENT_TOOL_CATEGORY) == len(CLIENT_TOOLS) == 28`.
- `GET /api/tools` publishes the manifest (`name`, `description`, `kind`, `category`); `src/frontend/api/toolManifest.ts` caches it and asserts bidirectional parity against `wordToolExecutors`, failing loudly on drift.
- The frontend holds Office.js executors only (`src/frontend/utils/wordTools.ts`) — no schemas, descriptions, or i18n keys for tool names.
- `insert_image` fetches URLs in the browser first and falls back to `GET /api/proxy/image` (`src/backend/image_proxy.py`), which enforces SSRF public-IP checks and transcodes non-native formats (WEBP, AVIF, etc.) to PNG via Pillow.

**Server-side tools** (`src/backend/tools/`):
- `web_search` — Tavily API search (requires `tavilyApiKey`; skipped if key is unset)
- `fetch_url` — HTTP fetch with HTML-to-text extraction
- `calculate` — safe math expression evaluation
- `get_current_date` — local/UTC/ISO/Unix date-time
- `write_todos` — opt-in single-agent TodoWrite tool (`enable_todos`, from `langchain.agents.middleware.todo`), injected directly in `chat_agent.py`

**Name mapping**: `toBackendName()` / `toFrontendName()` in `src/frontend/api/toolNames.ts` converts camelCase ↔ snake_case for Word and general tools, while passing `mcp_*` names through untouched.

### MCP Integration

`src/backend/mcp_integration/client_manager.py` manages external stdio MCP servers (persisted in `<profile>/mcp_servers.json`):
- Each connected server owns one dedicated `asyncio.Task` (`_session_owner`) that enters and exits the `AsyncExitStack` (required by anyio's cancel-scope task affinity).
- Wrapped tools are named `mcp_<sanitized_server_name>_<tool>` (clamped to 64 chars with SHA-1 suffix; prefix collisions rejected on add/update), passing MCP `inputSchema` verbatim as a JSON-schema dict.
- Missing/disconnected MCP tools are skipped and surfaced as SSE `warning` events (never fatal).
- Every LangGraph `tool_node` is `async` (`await tool.ainvoke(...)`) because MCP `StructuredTool`s are coroutine-only.
- Per-tool enablement uses `enabledMcpTools` + `knownMcpTools` so reconnecting never re-enables a tool the user opted out of.

### Conversation History (Consigliere Model)

Implemented in `src/backend/conversation_store.py` (SQLite WAL-mode DB at `<profile>/conversations.db`, in-memory read cache, per-conversation threading locks):

**Core concept**: Chat LLM, single agent, overseer, and synthesizer are all the same "consigliere" persona sharing one long-term history. Experts are task-scoped workers whose messages never enter long-term history.

**Two separate histories exist**:
- **Frontend `history` array** (`HomePage.vue`, saved to SQLite `threads` table via `/api/threads`): GUI display only. Shows everything including expert messages, tool calls, and overseer decisions.
- **Backend `ConversationStore` (`entries` table)**: LLM context only. Stores consigliere-relevant messages.

**Visibility rules**:
- `"public"` — User messages + consigliere final text responses. Visible to all consigliere personas.
- `"consigliere"` — Tool interactions (`AIMessage` with `tool_calls` + `ToolMessage` results) from chat/agent/overseer/synthesizer. Visible to consigliere personas, never to experts.
- Expert tool calls and intermediate messages are never stored in `ConversationStore`.

**What gets stored per mode**:
| Mode | Stored in ConversationStore |
|------|----------------------------|
| Chat | user message (public) + assistant response (public) |
| Agent | user message (public) + final response (public) + tool interactions (consigliere) |
| Parallel | user message (public) + synthesizer final response (public) + synthesizer tool interactions (consigliere) |
| Collaborative | user message (public) + overseer final answer (public) + overseer tool interactions (consigliere) |

**What each persona sees**:
- **Chat/Agent/Overseer/Synthesizer**: Full consigliere history via `get_history_for_consigliere()`.
- **Experts**: Current task's user query + peer discussion + own tool chain (or cross-turn public history when `expert_full_history=True`).

**Key methods** (`ConversationStore`):
`start_turn`, `add_user_message`, `add_public_response`, `add_consigliere_messages`, `get_history_for_consigliere`, `get_context_stats`, `rollback_turn`, `rollback_response`, `edit_user_message`, `truncate_from_turn`, `fork_conversation`, `save_thread`, `get_thread`, `list_threads`, `delete_thread`, `switch_database`.

**Frontend sends only the new user message** (+ system message if custom prompt). All prior context comes from `ConversationStore`, keyed by `conversationId` (from `threadId`, persisted per Word document in `Office.context.document.settings` via `src/frontend/utils/documentSettings.ts`).

### File Attachments

Attachment bytes are uploaded once via `POST /api/attachments` and stored server-side in `<profile>/attachments/<conversation_id>/` (`attachment_store.py`, 150 MB per-upload cap).
- Text/document files are parsed untruncated via MarkItDown (`file_processing.py`); images are stored as raw bytes.
- Downstream requests (`/api/chat`, `/api/agent`, `/api/multiagent`, `/api/conversation/edit`) pass `{id, filename}` refs only. `inject_attachments()` resolves refs and calls `compose_user_content()` applying `attachment_char_limit` at injection time.
- Unresolvable attachment IDs return HTTP `400` (never silently dropped). `GET /api/threads` annotates refs with `available: bool`.
- Forking copies the attachment folder (`copy_conversation`), deleting a thread removes it, and startup/profile switch runs `sweep_orphans()`.

### Backend Communication & Error Handling

**SSE Streaming**:
- Format: `event: <type>\ndata: <json>\n\n`
- Event types: `text`, `thinking`, `tool_call`, `client_tool_call`, `message`, `overseer_decision`, `turn`, `warning`, `error`, `done`.
- `parseSSEStream()` in `src/frontend/api/backend.ts` parses events and dispatches callbacks.

**Error Handling Philosophy**:
- **Fail loudly**: Errors propagate to the user with the real error message — no silent catches, no generic "Something went wrong".
- SSE parse failures break the loop and surface; HTTP errors include status code and body.
- Only deliberate exceptions: cost computation (`pricing.py`) and `litellm.drop_params = True`.

**Streaming & Thinking Control**:
- `ENABLE_STREAM` flag in `src/backend/agents/chat_agent.py` (line 33).
- `ThinkingRouter` routes `<think>...</think>` blocks into `thinking` vs `text` SSE events (`filter_thinking`, default `true`; configurable for LM Studio via `lmstudioFilterThinking`).
- `context.py` handles model-specific token counting, message trimming (reserving 20% for output, atomic tool-call segments), and deduplicating older `get_document_content` tool outputs.

### Agent & Multi-Agent System

**Single Agent** (`src/backend/agents/chat_agent.py`):
- LangGraph `StateGraph` with `agent` → `tools` loop, `MemorySaver` checkpointer, and `LLM_RETRY_POLICY` (1 initial + 3 retries, including `TimeoutError`, failing fast on non-retryable litellm 4xx errors).
- `agent_node`: trims context, binds server + client tools via `bind_tools_compat()`, retries empty responses up to `MAX_EMPTY_RETRIES=2`.
- `tool_node` (async): executes `write_todos` and server/MCP tools inline; calls `interrupt()` for client-side Word tools, resumed via `resume_agent()`.
- Iteration limit: `recursion_limit` (default: `120`, GUI range `1–500` in Settings → General → "Agent Max Iterations").
- Opt-in **TodoWrite** (`enable_todos=True`): binds `write_todos` and appends `WRITE_TODOS_SYSTEM_PROMPT`.

**Multi-Agent** (`src/backend/agents/chat_multiagent.py`):
- 2–4 experts + Overseer/Synthesizer (+ optional Formatter for legacy collaborative mode).
- **Parallel mode**: experts run concurrently via `ToolBroker` (batching client tool calls) or sequentially when `use_expert_parallelization=False`; Synthesizer aggregates and acts.
- **Collaborative mode**: multi-round discussion (1–50 rounds, default 3) with per-expert private memory, Combined (tools + JSON schema) or Legacy (`<public>`/`<private>` XML tags + formatter fallback) operating mode, and Overseer evaluation + final action phase.
- Tool split derived in `main.py` from `CLIENT_TOOL_CATEGORY`: experts receive `read` + `select` + server/MCP tools; supervisors receive the full enabled tool list.

**System Prompts** (`src/backend/prompts/system_prompts.py`):
- `generate_chat_system_prompt(language)`
- `generate_agent_system_prompt(language, tools=None, enable_todos=False)`
- `generate_multiagent_expert_prompt(...)`
- `generate_multiagent_synthesizer_prompt(language, tools=None)` + `format_expert_responses_message(...)`
- `generate_multiagent_overseer_prompt(...)` & `generate_multiagent_overseer_final_prompt(...)`
- `inject_behavior(prompt, behavior)` — injects active Role/System Prompt preset as `# Behavior`
- `inject_document(prompt, document)` — appends current Word document in `<document>` tags (Chat mode "Include Document", per-turn, never persisted)

**Important**: Never name a local wrapper the same as an imported library function (e.g., `create_agent`) to avoid infinite recursion.

## Important Patterns

### Frontend & Settings System
- App boots via `bootstrapProfile()` then mounts inside `Office.onReady()` (or directly outside Word) in `src/frontend/main.ts`.
- Path alias `@/` maps to `src/frontend/`.
- i18n locale files (`en.json`, `zh-cn.json`) must have sorted keys (enforced by ESLint).
- Declarative settings in `src/frontend/utils/settingPreset.ts` (`'input'`, `'select'`, `'inputNum'`, `'checkbox'`); provider-prefixed keys render only for that provider.
- **Adding a new setting**:
  1. Add key to `src/frontend/utils/enum.ts`
  2. Add key to `PROFILE_SETTING_KEYS` (and `JSON_ENCODED_KEYS` if JSON-encoded) in `src/frontend/api/profile.ts` if it should persist in `settings.json`
  3. Register in `Setting_Names` and `settingPreset` in `src/frontend/utils/settingPreset.ts`
  4. Add i18n labels in `src/frontend/i18n/locales/{en,zh-cn}.json` (keep keys sorted)
  5. Wire through `api/types.ts`, `pages/HomePage.vue`, `api/backend.ts`, `src/backend/schemas.py`, and backend logic

## Profile Folder Persistence & Docker Deployment

### Profile Folder (`src/backend/profile_store.py`)
All persistent user data lives in one **profile folder** on disk. Startup resolution order:
1. `WORDLLMS_PROFILE_DIR` env var
2. `DATA_DIR` env var (Docker / legacy)
3. `~/.wordllms/profile.json` pointer file
4. Default `~/Documents/WordLLMs`

Files inside the profile folder:
- `conversations.db` — SQLite conversation history & GUI threads
- `attachments/<conversation_id>/` — uploaded attachment files & `index.json`
- `settings.json` — API keys, model/provider/agent/tool/multiagent settings (`0o600` on POSIX)
- `prompts.json` — Quick Action slots, System Prompt presets, active system prompt ID
- `mcp_servers.json` — MCP server configs
- `model_costs.json` — optional, hand-edited per-model price overrides
- `model_efforts.json` — optional, hand-edited per-model reasoning-effort overrides
- `data_version.json` — schema version marker

Browser-only state (not persisted in the profile folder):
- UI-only preferences (`chatMode`, panel sizes, `enableMarkdown`, `horizontalToolCalls`) in `localStorage`
- Per-document active `threadId` in `Office.context.document.settings`

**Compatibility check** (`src/backend/profile_store.py`):
- Bump `DATA_VERSION` on breaking schema changes.
- `ProfileStore._check_data_compatibility()` runs on startup and profile switch; on mismatch, `*.db`, `*.db-*`, `*.json`, and `attachments/` move to `archive_<timestamp>/` and the app starts fresh.

### Deployment
- **Word Add-in manifest**: `release/self-hosted/manifest.xml` (points to `http://localhost:3000`).
- **Docker image**: `kauttoj/wordllms` (multi-stage build in `Dockerfile`; CI workflow in `.github/workflows/docker.yml`).
- `Dockerfile` sets `ENV DATA_DIR=/app/data` and `ENV RUNNING_IN_DOCKER=1`. Mount host volume to `/app/data` and pass `WORDLLMS_HOST_PATH` for host path display (automated by `launch_docker.cmd` / `rebuild_docker.cmd`):
  ```cmd
  docker run -d --name wordllms -p 3000:8000 -v "C:\your\local\path:/app/data" -e "WORDLLMS_HOST_PATH=C:\your\local\path" kauttoj/wordllms
  ```
- **Static assets**: Backend serves built frontend from `/dist` with `Cache-Control: no-cache, no-store, must-revalidate`. CORS currently allows all origins (`allow_origins=["*"]`) — restrict in production.

## API Cost Display

- **Chat / Agent**: Cost renders as a footer on the **last bubble** of a response, carried on the SSE `done` event (`{amount, currency, model, provider, source, estimated, effort}`). Agent mode accumulates usage across resume cycles in `_session_usage`.
- **Multi-Agent**: Each LLM call is priced individually (`response_metadata["wordllms_cost"]`) and rides on that bubble's own `message` or `overseer_decision` SSE event (multi-agent `done` carries no cost). Same-bubble multi-call turns merge via `pricing.aggregate_costs()`, never across distinct bubbles.
- **Computation** (`src/backend/pricing.py`): Uses `litellm.cost_per_token()` with `usage_metadata` token counts including `cache_read_input_tokens` and `cache_creation_input_tokens` (handling `langchain-litellm >=0.12.0`'s 5m/1h ephemeral split), falling back to `litellm.token_counter` (`estimated=True`). `source` is `auto` | `manual` | `unknown` (`unknown` displays `-`, never `$0`; unmapped cloud models returning `$0` are treated as `unknown`). All pricing logic is wrapped in `try/except` so pricing can never break a response.
- **Price overrides**: `<profile>/model_costs.json` (hand-edited, read fresh per call), keyed `"<provider>:<bare_model>"` with per-1M-token rates:
  ```jsonc
  {
    "openai:gpt-5.4":       { "input_per_1m": 2.50, "output_per_1m": 10.0, "currency": "USD" },
    "ollama:llama4:latest": { "input_per_1m": 0,    "output_per_1m": 0,    "currency": "USD" }
  }
  ```
- **Display**: General settings `costDisplayCurrency` (`USD`/`EUR`) and `costCurrencyRate` (EUR per 1 USD). Token counts are not shown; confirmed effort tier is appended (e.g. `0.014€ (high)`).

## Language

- While the codebase includes Chinese locale files (`zh-cn.json`), development concentrates on English.
