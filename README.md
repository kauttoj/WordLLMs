<div align="center">
  <a href="https://github.com/kauttoj/WordLLMs">
    <img src="./public/logo.svg" alt="Logo" height="100">
  </a>

  <h2 align="center">WordLLMs</h2>
  <p align="center">
    AI Agents and Multi-Agent collaboration inside Microsoft Word
    <br />
    <a href="https://github.com/kauttoj/WordLLMs/blob/master/LICENSE">
      <img src="https://img.shields.io/github/license/kauttoj/WordLLMs?style=flat-square" alt="license" />
    </a>
    <a href="https://github.com/kauttoj/WordLLMs/releases">
      <img src="https://img.shields.io/github/v/release/kauttoj/WordLLMs?style=flat-square" alt="release" />
    </a>
    <a href="https://github.com/kauttoj/WordLLMs/stargazers">
      <img src="https://img.shields.io/github/stars/kauttoj/WordLLMs?style=flat-square" alt="stars" />
    </a>
    <br />
    <a href="#features">Features</a> •
    <a href="#getting-started">Getting Started</a> •
    <a href="#installation">Installation</a> •
    <a href="#usage">Usage</a>
  </p>
</div>

> Starting from [Word GPT Plus](https://github.com/Kuingsmile/word-GPT-Plus), WordLLMs is a complete overhaul with a Python backend, multi-agent orchestration, revised tools, file attachments, GUI enhancements and support for all major Large Language Model (LLM) providers including local models.

WordLLMs is self-hosted, running locally on your machine storing all data on your device. No data is shared or stored elsewhere, except in two situations:

- LLM API calls: You must choose some providers for LLMs, which can include official OpenAI, Anthropic, Google endpoints, or their Azure counterparts. You can also use a local, self-hosted models.

- Web search: If you enable web search tool, LLM sends web queries to Tavily service (https://app.tavily.com). You can disable web search tool completely.

If you use a self-hosted LLM running LMstudio or Ollama, you can run the WordLLMs fully offline.

## Introduction

WordLLMs brings the full power of modern LLMs directly into Microsoft Word. It's a free alternative to MS Copilot. Chat with any model, let an autonomous agent read and edit your document, or have multiple AI experts collaborate on a task — all without leaving Word.

The application is powered by a **Python/FastAPI backend** using **LangChain** and **LangGraph** for agent orchestration, with a **Vue 3** frontend that communicates via Server-Sent Events for real-time streaming.

![Image](./public/screenshot.png)

## Features

### 8 AI Providers, All Latest Models (updated regularly)

| Provider | Example Models | Notes |
|----------|---------------|-------|
| **OpenAI** | GPT-6.3 Astra, GPT-6.2 Astra/Sol, GPT-6 Luna, GPT-5.5, GPT-4.1 | Compatible with DeepSeek and other OpenAI-compatible APIs via custom base URL |
| **Anthropic** | Claude Opus 5.5, Claude Sonnet 5.5, Claude Haiku 5.5, Claude Fable 5.2, Claude Opus 4.7 | Full adaptive-thinking & reasoning-effort support |
| **Google Gemini** | Gemini 4 Carbon, Gemini 4 Neon, Gemini 4 Hydrogen, Gemini 3.1 Pro, Gemini 3 Flash | `thinking_level`, `xhigh` effort, and multi-turn `thought_signature` support |
| **Azure** | OpenAI (`gpt-*`), Anthropic (`claude-*`), and custom Azure AI Services models | 3-way routing for Azure OpenAI & Azure AI Foundry deployments |
| **Groq** | Llama 3.3/3.1, Llama 4 Scout, Qwen3-32B, Kimi-K2, GPT-OSS-120B | Ultra-fast inference |
| **Together AI** | GLM-5.1, MiniMax-M2.7, Gemma 4 31B, Qwen3.5-397B | Native tool calling and reasoning effort across open models |
| **Ollama** | Qwen3, Llama 4, or any locally loaded model | Local deployment, fully private (automatic 10× timeout multiplier) |
| **LM Studio** | Any locally loaded model | Local deployment, fully private (configurable `<think>` filtering, 10× timeout multiplier) |

All providers support **custom model names** — enter any model your endpoint serves.

### Three Operating Modes

#### Chat (Ask) Mode
Straightforward conversation with any LLM without document-editing tools. Optionally check **Include Selection** to send highlighted text, or **Include Document** to include the full current Word document fresh on every turn. Use it for Q&A, brainstorming, translation, or content generation.

#### Agent Mode
An autonomous LangGraph agent with access to **28 Word tools** (plus 4 server tools, optional Todo List planning, and any connected MCP tools) that can read, write, search, and format your Word document. The agent plans multi-step actions, executes them, and reports results — all in a single conversation turn.

- Reads your document or selection, then makes targeted edits (with **Read Only** toggle for safe exploration)
- Multi-step reasoning with configurable iteration limit (1–500 steps, default 120)
- Opt-in **Agent Todo List** (`write_todos`) for structured multi-step task planning
- Web search (Tavily) and URL fetching for research tasks

#### Multi-Agent Mode
**2–4 LLM experts collaborate** on your document, each potentially from a different provider. Two collaboration strategies are available:

**Parallel Mode** — All experts analyze the document independently and concurrently (or sequentially when parallelization is disabled). A synthesizer agent aggregates their feedback and makes the final edits. Best for getting diverse perspectives quickly.

**Collaborative Mode** — Experts engage in a multi-round (Round Robin-type) discussion (1–50 rounds, default 3), building on and critiquing each other's points. An overseer agent evaluates after each round and decides whether to continue or conclude, then performs final edits. Best for iterative refinement of complex tasks.

Key multi-agent capabilities:
- **Mix providers freely**: e.g., Expert 1 = Claude Opus 5.5, Expert 2 = GPT-6.3 Astra, Overseer = Gemini 4 Carbon
- **Per-role reasoning effort**: Inherit from provider settings or override effort per expert/overseer
- **Tool access control**: Experts get read & selection access only; only the overseer/synthesizer can write
- **Per-expert private memory**: In collaborative mode, each expert maintains private analytical notes across rounds
- **Structured expert output**: Uses combined native tools + JSON schema in a single LLM call per collaborative expert turn
- **Optional full history & auto-switch**: Give experts cross-turn conversation history, or auto-switch back to Agent mode after a collaborative run finishes

### 28 Document Tools + Server Tools

The agent (and multi-agent) modes can manipulate your Word document through Office.js:

**Reading (6)** — Get selected text, full document content, document properties, selection/range formatting info, table structure info, text search with context

**Selection & Navigation (4)** — Find and select text, select range between text anchors, select entire document, jump to bookmark

**Writing & Formatting (18)** — Insert/replace/append/delete text, search-and-replace (whole document or selection, with tracked changes), insert paragraphs with built-in styles, character formatting (bold, italic, underline, font, size, color, highlight), clear formatting, paragraph formatting (alignment, spacing, indentation), apply Word styles, insert tables, bulleted/numbered lists, page breaks, images (URL or base64, with backend CORS/format proxy), bookmarks, content controls, and review comments

**General Server Tools (4 + optional Todo)** — Web search (Tavily), URL fetching, math calculations, date/time, and opt-in Agent Todo List (`write_todos`)

### MCP Server Integration

Extend your agent with **any MCP (Model Context Protocol) server**. MCP is an open standard for connecting AI tools to external services. WordLLMs can connect to any MCP-compliant server and make its tools available to agents.

- Connect to any MCP server by providing its startup command
- Discovered tools are automatically available in agent and multi-agent modes
- Enable/disable individual MCP tools per session
- Auto-reconnects previously connected servers on backend startup
- Example use cases: academic paper search (Mendeley), file system access, database queries, custom APIs

### Quick Actions

One-click operations on selected text via customizable toolbar buttons, for example:

- **Translate** — Using LLM capabilities
- **Polish** — Professional writing improvement
- **Academic** — Scholarly writing enhancement
- **Summarize** — Concise summaries
- **Grammar** — Proofread and correct
- **3 custom slots** — Define your own quick action buttons with custom user prompts (`${language}` placeholder) and icons
- **Custom role (System Prompt Presets)** — Define custom behavioral instructions to steer LLMs (injected into the system prompt across all modes)

### Conversation & Profile Management

- **Unified Profile Folder** — All persistent data (`conversations.db`, `attachments/`, `settings.json`, `prompts.json`, `mcp_servers.json`, plus optional `model_costs.json` and `model_efforts.json`) lives in one folder on disk (default `~/Documents/WordLLMs`, switchable in Settings → General)
- **Per-document conversations** — Each `.docx` file remembers its own active conversation thread via Word document settings
- **Edit**, **retry**, and **fork** conversations into branches from any turn
- **Persistent file attachments** — Upload documents (PDF, DOCX, XLSX, CSV, code, etc., via MarkItDown) or images once; stored server-side so attachments survive reloads, forks, and edits
- **Cross-mode continuity** — Switch seamlessly between Ask, Agent, and Multi-Agent modes within the same conversation thread
- **API Cost Display** — Shows estimated per-response (and per-bubble in multi-agent) cost in USD or EUR, along with confirmed reasoning effort

### Customization

- **System prompt presets** — Save and switch between multiple behavioral role presets
- **Per-provider settings** — API keys, temperature, max context window, reasoning effort tiers, custom base URLs, API versions, and `<think>` filtering (LM Studio)
- **Custom models** — Add any model name for any provider (with optional `model_costs.json` and `model_efforts.json` overrides in the profile folder)
- **Agent iteration limit** — 1 to 500 steps (default 120)
- **Configurable timeouts** — 5 to 300 seconds in Settings (default 90s; automatic 10× multiplier for local Ollama/LM Studio models)
- **API cost currency** — Display response costs in USD or EUR with configurable conversion rate

## Getting Started

### Requirements

#### Software

- Microsoft Word 2016/2019 (retail version), Word 2021, or Microsoft 365
- [Edge WebView2 Runtime](https://developer.microsoft.com/en-us/microsoft-edge/webview2/)
- Python 3.10+ (for the backend)
- Node.js 20+ (only for building from source)

> **Note**: Works only with .docx files (not compatible with older .doc format)

#### API Access

You need an API key from at least one provider:

- **OpenAI**: [OpenAI Platform](https://platform.openai.com/account/api-keys)
- **Anthropic**: [Anthropic Console](https://console.anthropic.com/)
- **Azure OpenAI**: [Azure OpenAI Service](https://go.microsoft.com/fwlink/?linkid=2222006)
- **Google Gemini**: [Google AI Studio](https://developers.generativeai.google/)
- **Groq**: [Groq Console](https://console.groq.com/keys)
- **Together AI**: [Together AI Console](https://api.together.xyz/settings/api-keys)
- **Ollama / LM Studio**: No API key needed — runs locally

## Installation

WordLLMs is essentially a "mini" website inside Word; Word only presents it. As a result, you need to serve the WordLLMs application outside Word. Choose the method that best suits your needs below. An easier, executable version (Method 3) might be added later.

### Method 1: Docker Deployment (Recommended)

0. **Install Docker desktop** https://www.docker.com/products/docker-desktop

1. **Choose a folder on your PC** where WordLLMs will store your profile data (conversations, attachments, settings, prompts, and MCP configs). For example: `C:\Users\YourName\Documents\WordLLMs`

   Create the folder first if it doesn't exist.

2. Pull and run the Docker image. On Windows you can simply run the included [`launch_docker.cmd`](./launch_docker.cmd) script (which defaults to `%USERPROFILE%\Documents\WordLLMs`), or open **Command Prompt** and run:


```cmd
docker pull kauttoj/wordllms
docker run -d --name wordllms -p 3000:8000 ^
  -v "C:\Users\YourName\Documents\WordLLMs:/app/data" ^
  -e "WORDLLMS_HOST_PATH=C:\Users\YourName\Documents\WordLLMs" ^
  kauttoj/wordllms
```

Replace `C:\Users\YourName\Documents\WordLLMs` with the folder you chose in step 1. Keep the `:/app/data` part exactly as shown — that is the path inside the container and must not be changed. Passing `WORDLLMS_HOST_PATH` lets the Settings UI display your Windows path directly.

> **Note**: All persistent data (`conversations.db`, `attachments/`, `settings.json`, `prompts.json`, `mcp_servers.json`) is stored inside your profile folder. The `-v` flag links your Windows folder to `/app/data` inside the container. Without it, all data is permanently lost when the container is removed. In Docker mode, the Profile Folder picker in Settings is restricted to folders inside the mounted directory.

Now, the app should be running in the background. You should see this in the Docker:

![Image](./public/docker0.png)

Later, when you restart your app, click run in Docker

![Image](./public/docker2.png)

or run this command in console:


```

docker start wordllms

```

which restarts the old container without creating a new one. You can learn more at https://www.docker.com/blog/getting-started-with-docker-desktop

How to update new version? First stop (if not stopped) and remove the container from Docker (delete button) or with console:


```

docker stop wordllms
docker rm wordllms

```

Then repeat those same two pull and run commands as above (or run `launch_docker.cmd --pull` on Windows).

Your settings, prompts, conversation history, attachments, and MCP server configs are stored in the profile folder you chose in step 1 and are automatically reloaded by the new container. In the rare case that a new version introduces a breaking change incompatible with your existing data, the app will move your old files to an `archive_<timestamp>` subfolder in that same directory and start fresh automatically.

3. Your mounted folder is used automatically as the active **Profile Folder** (visible in **Settings → General → Profile Folder**). You can also organize separate profiles into subfolders under your mounted folder and switch between them from Settings.

4. Download [manifest.xml](https://github.com/kauttoj/WordLLMs/blob/master/release/self-hosted/manifest.xml).
5. [Optional: Edit `manifest.xml` if you changed the host port in the `docker run` command (e.g., if you used `-p 8080:8000`, replace `localhost:3000` with `localhost:8080`).]
6. Proceed to the [Add-in Installation Guide](#add-in-installation-guide).

> All processing happens in the container, it's the "brains" of the app. You need to run the Docker image (or Python app) each time you use WordLLMs. You either do this via terminal OR Docker desktop client.

### Method 2: Build from Source

*Requires Node.js 20+ and Python 3.10+*

1. Clone and install dependencies:

```bash
git clone https://github.com/kauttoj/WordLLMs.git
cd WordLLMs
yarn install
pip install -r requirements.txt
```

2. Build the frontend:
```bash
yarn build
```


3. Start the backend (serves both the API and built frontend static files):
```bash
uvicorn src.backend.main:app --host 0.0.0.0 --port 3000
```


4. Download [manifest.xml](https://github.com/kauttoj/WordLLMs/blob/master/release/self-hosted/manifest.xml) and update the URLs to match your server address.
5. Proceed to the [Add-in Installation Guide](#add-in-installation-guide).

## Add-in Installation Guide

You will need to sideload the add-in into Microsoft Word.

Full instructions from Microsoft: [Sideload Office Add-ins](https://learn.microsoft.com/en-us/office/dev/add-ins/testing/create-a-network-shared-folder-catalog-for-task-pane-and-content-add-ins)

1. Go to the folder where you saved the `manifest.xml` file, for example `C:\Users\username\Documents\WordLLMs`.
2. Open the context menu for the folder (right-click the folder) and select **Properties**.
3. Within the **Properties** dialog box, select the **Sharing** tab, and then select **Share**.

4. Within the **Network access** dialog box, add yourself and any other users you want to share, choose the **Share** button. When you see confirmation that your folder is shared, note the **full network path** displayed immediately following the folder name.

5. Open a new document in Word, choose the **File** tab, and then choose **Options**.
6. Choose **Trust Center**, and then choose the **Trust Center Settings** button.
7. Choose **Trusted Add-in Catalogs**.
8. In the **Catalog Url** box, enter the **full network path** and then choose **Add Catalog**.
9. Select the **Show in Menu** check box, and then choose **OK**.

10. Close and then restart Word.
11. For older Word: Click **Insert** > **My Add-ins** > **Shared Folder**, choose **WordLLMs**, and then choose **Add**.
For current Word: Click **Home** > **Add-ins** > **Advanced** at bottom > click **WordLLMs**. See images.
12. Enjoy!

## Usage

For a full user-friendly tutorial covering all features, see the **[Usage Instructions](./USAGE_INSTRUCTIONS.md)**.

### Getting Started

After opening WordLLMs, click the **Settings** button on the homepage to configure your preferred AI providers and API keys.

### Chat Mode

Type your message and press Enter. Responses stream in real time. Use the quick action buttons for common tasks like translation or polishing.

### Agent Mode

Switch to Agent mode and give the AI instructions that involve your document:

* *"Read the entire document and create a summary at the beginning"*
* *"Format all section headings as Heading 2 and make them blue"*
* *"Search the web for recent statistics on X and insert them after paragraph 3"*
* *"Create a table comparing the three approaches mentioned in the document"*

The agent will plan its steps, use the appropriate tools, and report back. You can watch tool calls and results in real time.

### Multi-Agent Mode

Switch to Multi-Agent mode and configure:

1. **Number of experts** (2–4)
2. **Strategy**: Parallel or Collaborative
3. **Model per expert**: Pick a different provider/model (and optional reasoning effort) for each expert
4. **Max rounds** (collaborative mode): 1–50 (default 3)

Then give your task. Examples:

* *"Review this document for logical consistency, grammar, and tone"* (parallel — each expert focuses on a different aspect)
* *"Debate the pros and cons of the approach described in this document"* (collaborative — experts discuss across rounds)
* *"Rewrite the introduction to be more engaging"* (parallel — get multiple rewrites, synthesizer picks the best)

### Quick Actions

Click the toolbar buttons for instant operations on selected text. The first 5 slots come pre-configured (Translate, Polish, Academic, Summary, Grammar). The remaining 3 slots are customizable with your own user prompts (`${language}` placeholder) and icons. Reusable role/system prompt presets are configured separately under **Settings → System Prompts**.

### Custom Models

For each AI provider:

1. Go to **Settings** > select your provider
2. Enter a custom model name and click **Add**
3. The model appears in the model dropdown

### Configuration Tips

* **Temperature**: Lower (0.3–0.5) for factual tasks, higher (0.7–1.0) for creative tasks (mainly relevant for non-reasoning models)
* **Reasoning Effort**: Control how deeply reasoning models think (`none`, `low`, `medium`, `high`, `xhigh`, `max` — filtered automatically to tiers supported by the selected model)
* **Max Context Window**: Controls how much conversation history is kept before older turns are trimmed
* **Custom Base URL**: Use for OpenAI-compatible services (DeepSeek, local proxies, etc.)
* **Agent Max Iterations**: Increase for complex multi-step tasks (default 120, up to 500)

### Using MCP Servers

WordLLMs supports the [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) — an open standard that lets you connect external tools and data sources to your AI agents. Any MCP-compliant server works out of the box.

#### How It Works

The Python backend acts as an MCP client. When you add a server, the backend spawns it as a subprocess (via stdio transport), discovers its tools, and makes them available to agents as regular server-side tools. The browser never communicates with MCP servers directly — everything goes through the backend.

#### Adding an MCP Server

1. Go to **Settings** > **MCP** tab
2. Fill in the server details:
* **Server name**: A friendly name (e.g., "Mendeley")
* **Command**: The executable to run (e.g., `python`, `npx`, `node`)
* **Arguments**: Command-line arguments, space-separated (e.g., `-m mendeley_mcp`)
* **Environment variables**: Any required env vars as `KEY=VALUE`, comma-separated


3. Click **Add Server**
4. Click **Connect** — the backend will start the server and discover its tools
5. Discovered tools appear with checkboxes — newly discovered tools are enabled by default
6. Toggle individual tools on/off as needed, or use **Enable all** / **Disable all** per server

Your per-tool choices persist. Disconnecting and reconnecting a server, or restarting the app,
never re-enables a tool you switched off — only tools seen for the first time are auto-enabled.

#### Example: Mendeley Academic Papers

[Mendeley MCP](https://github.com/pallaprolus/mendeley-mcp) gives your agent access to your Mendeley library and the Mendeley catalog of 100M+ academic papers.

**Setup:**

1. Install the Mendeley MCP server:
```bash
pip install "mendeley-mcp>=0.8"

```


2. Get your Mendeley API credentials:
* Go to [Mendeley Developer Portal](https://dev.mendeley.com/)
* Create an application to get your Client ID and Client Secret


3. In WordLLMs, go to **Settings** > **MCP** tab and add:
* **Server name**: `Mendeley`
* **Command**: `python`
* **Arguments**: `-m mendeley_mcp`
* **Environment variables**: `MENDELEY_CLIENT_ID=your_id, MENDELEY_CLIENT_SECRET=your_secret`


4. Click **Add Server**, then **Connect**

**Available tools after connecting:**

| Tool | Description |
| --- | --- |
| `mendeley_search_library` | Search your personal Mendeley library |
| `mendeley_get_document` | Get full details of a document |
| `mendeley_list_documents` | Browse documents with folder filtering |
| `mendeley_list_folders` | Navigate your collections |
| `mendeley_search_catalog` | Search 100M+ papers in Mendeley's catalog |
| `mendeley_get_by_doi` | Find a paper by DOI |
| `mendeley_add_document` | Add a paper to your library |

**Example agent prompts:**

* *"Search Mendeley for recent papers on transformer architectures and insert a summary table into my document"*
* *"Find papers by Smith et al. on climate change and add their citations to the references section"*
* *"Look up DOI 10.1234/example and insert the abstract after paragraph 2"*

#### Finding More MCP Servers

MCP is an open ecosystem. You can find servers for various services:

* [MCP Server Registry](https://github.com/modelcontextprotocol/servers) — Official list of MCP servers
* Any MCP-compliant server that supports stdio transport will work with WordLLMs

#### Troubleshooting MCP

* **Connection fails**: Make sure the server command is installed and accessible from your terminal. Try running the command manually first. The real spawn/handshake error is shown in the MCP tab under the server, and the server stays in the list so you can fix or delete it.
* **No tools discovered**: The server may require authentication or configuration via environment variables. Check the server's documentation.
* **Tool execution errors**: Errors from MCP tools are shown directly in the agent's response. Check the backend console for detailed logs (lines prefixed with `[MCP]`).
* **Server disconnects**: If a server process dies, the next tool call will fail with an error. Click **Connect** again in Settings to restart it.
* **A broken server never blocks chatting**: enabled tools whose server is disconnected or deleted are skipped for that request and reported as a warning — the message still goes through. Settings > MCP lists them under **Enabled tools from unavailable servers**, where you can remove them individually or all at once.
* **A failed send never loses your text**: if a request fails before it reaches the backend, the message (and its attachments) is put back in the composer so you can retry or edit it.

## Architecture

```mermaid
graph TD
    subgraph Word["Microsoft Word (Office.js)"]
        FE["Vue 3 Frontend (TypeScript)\nAsk · Agent · Multi-Agent UI\n28 Word tools via Office.js\nSSE streaming client"]
    end

    FE -- "SSE & REST" --> Agents

    subgraph Backend["Python Backend (FastAPI)"]
        Agents["LangGraph Agents\nSingle Agent (+ TodoWrite) · Multi-Agent parallel/collab"]
        Providers["LiteLLM / LangChain Providers\nOpenAI · Anthropic · Gemini · Azure\nGroq · Together AI · Ollama · LM Studio\nEffort Resolution · Cost Pricing"]
        Tools["Server Tools & Utilities\nTavily Search · URL Fetch · Math · Date · Image Proxy"]
        MCP["MCP Client Manager\nConnects to external MCP servers\nDynamic tool discovery"]
        Profile["Profile Folder Storage\nSQLite (conversations.db) · Attachments\nsettings.json · prompts.json · mcp_servers.json"]
        Agents --> Providers
        Agents --> Tools
        Agents --> MCP
        Agents --> Profile
    end

    MCP -- "stdio" --> MCPServers["MCP Servers\nMendeley · Filesystem · Custom"]
```

## Privacy & Security

* **Local profile storage**: API keys, settings, prompts, attachments, and conversation history are stored locally in your chosen Profile Folder (`settings.json` with `0o600` permissions on POSIX, mirrored to browser `localStorage` as a cache). Credentials are never sent to any server other than the AI provider you configured.
* **Direct connection**: The backend communicates directly with AI providers (and Tavily if you enable web search). There are no intermediary servers.
* **Local models**: Ollama and LM Studio run entirely on your machine — your data never leaves your network.
* **Conversation history**: Stored in a local SQLite database (`conversations.db`) inside your profile folder.

## Contributing

If you have a suggestion that would make this better, please fork the repo and create a pull request.

## Acknowledgements

WordLLMs started from [Word GPT Plus](https://github.com/Kuingsmile/word-GPT-Plus) by [Kuingsmile](https://github.com/Kuingsmile). Thanks for the original project that provided the foundation for this work.

## License

MIT License

## Show your support

Give a star if you find this app useful.
