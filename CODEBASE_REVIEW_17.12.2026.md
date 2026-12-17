# Codebase review, 17.12.2026

Review of dead code, duplicated code and unnecessary complexity in `src/`, with the main focus on the backend. It also lists bugs that were found along the way. No source file was changed during the review.

## 1. How to use this file

**Reviewed state:** commit `3bd8892` on `master` plus 29 modified, uncommitted files. All line numbers refer to that working tree. They shift as soon as you start editing, so search for the named function or symbol and use the line number only as a starting point.

**Out of scope:** `.venv`, `dist`, `node_modules`.

**Paths:** backend paths are relative to `src/backend/`, frontend paths to `src/frontend/`, unless they start with another folder or are a root document.

**Evidence labels**

| Label | Meaning |
|---|---|
| RAN | Reproduced by running the real function from `src/` with stand-in modules |
| READ | Confirmed by reading the code or counting references; not executed |
| REPORTED | Found by one review pass and plausible, but not checked a second time. Check before editing |
| UNVERIFIED | Depends on library or provider behaviour that nobody checked |

**Size:** about 800 lines look dead and about 1,300 lines are repeated. These are estimates, and the two groups overlap with the removals in section 4.

### Decisions already made by the owner

| Topic | Decision |
|---|---|
| Legacy provider path (`WORDLLMS_USE_LEGACY`) | Remove (section 4.1) |
| Legacy collaborative mode, including the Formatter role | Remove (section 4.2) |
| Sequential experts (`useExpertParallelization` off) | **Keep.** Experts must still run strictly one at a time (section 4.3) |

### Project rules that apply to the edits

- Errors must reach the user with the real message. The only deliberate exceptions are `litellm.drop_params = True` and best-effort pricing.
- Dependencies stay at the latest version. Do not pin `litellm` or `langchain` back.
- Use `.venv\Scripts\python.exe` explicitly.
- Live LLM tests: cheapest Haiku model and as few calls as possible.
- Locale keys stay sorted.

## 2. Recommended order of work

1. Commit the 29 modified files first, so every later change can be reviewed and reverted separately.
2. Fix the bugs in section 3, starting with BUG-1 to BUG-3.
3. Do the two approved removals (section 4). This deletes some code that would otherwise need refactoring.
4. Remove the dead code in section 5.
5. Remove the import fallbacks (DEAD-1) together with the matching test changes.
6. Add the small shared helpers from section 6 (DUP-3 to DUP-10).
7. Merge the run/resume drivers (DUP-1, DUP-2) last, one mode at a time. These carry the highest risk.

After steps 2, 3 and 7, test by hand: chat, single agent with a Word tool, parallel experts, sequential experts, collaborative mode, stop and retry, and a message with an attached image.

## 3. Bugs

### BUG-1. Chat streaming loses text on screen and in history (RAN)

`agents/chat_agent.py:566-570`, in `stream_chat`:

```python
if accumulated_content and text_chunk.startswith(accumulated_content):
    delta = text_chunk[len(accumulated_content):]
else:
    delta = text_chunk
accumulated_content = text_chunk      # overwrites instead of appending
```

This has two effects:

- **History keeps only the last chunk.** Later turns do not see earlier chat answers. The cost estimate is also too low when the provider sends no usage data.
- **Characters disappear on screen** when a chunk starts with the whole previous chunk. Two identical chunks in a row lose the second one.

Result with the chunks `"Total: "`, `"1"`, `"10"`, `" items"`, newline, two newlines, `"Done."`:

| | Text |
|---|---|
| Model sent | `Total: 110 items`, three newlines, `Done.` |
| User saw | `Total: 10 items`, two newlines, `Done.` |
| History stored | `Done.` |

The code has been there since the initial commit (`9cc8654`).

**Fix:** remove the `startswith` check and append every chunk:

```python
accumulated_content += text_chunk
for event_type, content in think_router.process(text_chunk):
```

Do not use `accumulated_content += delta` with the `startswith` check left in place. That was tested too, and it still turns `"1"`, `"10"` into `10` at the start of an answer. The plain append gave the correct text on screen and in history in both tests.

The check was presumably meant for providers that send the full text so far in every chunk. No such provider was identified. After the fix, confirm with one short live chat that text is not doubled.

### BUG-2. Images are counted as text, so image messages can fail (RAN)

`agents/context.py:118` converts non-string content with `str(msg.content)`, so base64 image data is counted as ordinary text.

Measured on the real `trim_to_fit` with a 128k context limit (budget 102,400 tokens) and a `cl100k` stand-in for the token counter:

| Image size | Tokens counted | Result |
|---|---|---|
| 20 KB | 19,655 | ok |
| 100 KB | 97,688 | ok, but almost the whole budget |
| 200 KB | 195,763 | `ValueError: Context budget exceeded…` |
| 500 KB | 489,948 | same error |

**Fix:** `conversation_store.py:42-93` already has a converter and counter that give images a flat cost (`_IMAGE_TOKENS_ESTIMATE = 1200`). Move that logic to one place, for example `agents/context.py`, and use it from both.

### BUG-3. Server and MCP tools run again each time a Word tool pauses the agent (READ, plus LangGraph docs)

`tool_node` in `agents/chat_agent.py:143-199` and `agents/chat_multiagent.py:555-604`.

LangGraph restarts the whole node from the beginning after each `interrupt()`. Tool results are kept only in a local list, so they are lost on every restart. If the model asks for one web search and three Word calls in one message, the search runs four times. This spends Tavily credits and repeats any side effects of MCP tools. The docstring at `chat_agent.py:146-149`, which says execution continues from the last interrupt, is wrong.

**Fix, preferred:** run server and MCP tools in a separate graph step whose results are saved before the step that calls `interrupt()`.

**Fix, smaller:** cache results by session and tool-call id.

Optional improvement on top: send all Word calls in one `interrupt()`. The frontend already loops over an array (`api/backend.ts:643`). The resume code reads only `tool_results[0]` (`chat_agent.py:898`, `chat_multiagent.py:2182`) and would then have to match results by `call_id`.

### BUG-4. Collaborative mode loses the private notes of all experts but one (READ)

`agents/chat_multiagent.py:289` declares `expert_memories: Dict[str, str]` without a reducer. Each expert returns only its own entry (lines 1094 and 1148), which replaces the whole dictionary. Line 954 then reads an empty string for the other experts.

**Fix:** use the same pattern as `parallel_responses` (line 285), for example `Annotated[Dict[str, str], merge_parallel_responses]`. Give the reducer a neutral name, since both fields would use it.

### BUG-5. Stopping a parallel run does not stop the experts (READ)

`agents/chat_multiagent.py`: `_monitor_parallel_experts` (1644) catches `Exception` (1712), which does not include cancellation. The expert tasks created in `_run_parallel_experts` (1753) therefore keep running and keep making paid calls after the user presses stop.

**Fix:** cancel the expert tasks in a `finally` block unless the function ended because it is waiting for a tool result from the frontend. In that case the tasks must stay alive. Also expire sessions that are never resumed.

### BUG-6. Sequential experts lose the System Prompt preset after a tool call (READ)

`parallel_tool_post_processing_node` (`agents/chat_multiagent.py:676-741`) rebuilds the prompt at line 689 without calling `inject_behavior`. Every other expert path calls it (630, 784, 878, 970, 1165, 1236).

**Fix:** build the prompt in one shared function (see DUP-3).

### BUG-7. Joining history fails when a message contains an image (READ)

Three of the seven copies of the history join, at `agents/chat_multiagent.py:641`, `706` and `794`, use `a.content + sep + b.content`. With an image, `content` is a list and this raises `TypeError`. The other copies use `_merge_human_content`, which handles lists. The failure needs "expert full history" on and prior history that ends in a user message.

**Fix:** use `_merge_human_content` everywhere (see DUP-4).

### BUG-8. MCP servers do not reconnect after a clean restart (READ)

On shutdown, `lifespan` calls `disconnect_all()`, which calls `disconnect()`. That sets `auto_connect = False` and saves it (`mcp_integration/client_manager.py:315`). Switching profiles through `reload_from` (335) does the same.

**Fix:** change `auto_connect` only when the user disconnects a server, not during shutdown or a profile switch.

### BUG-9. Parsing a large upload blocks other requests (READ)

`attachment_store.py:144-181` holds the global `_lock` while `parse_file` runs (line 162). Async request handlers take the same lock through `load_for_injection` (190) and `available_ids` (232).

**Fix:** parse outside the lock and hold it only while updating the index.

### BUG-10. Smaller inconsistencies (READ unless marked)

| Location | Problem |
|---|---|
| `agents/chat_multiagent.py:821-825` | Empty replies are retried only in the async expert path, not in the sequential one |
| `agents/chat_multiagent.py:1010, 1104` | `expert_cost` is overwritten on each retry, so empty attempts are not priced. The single agent adds them up |
| `mcp_integration/client_manager.py:101-117` | The config is not saved atomically, and a malformed file is only printed, never shown to the user |
| `pages/HomePage.vue:1777-1782` | "Include document" reads raw `body.text`, while the Word tool `getDocumentContent` uses parsed and sanitized text |
| `pages/HomePage.vue:892-917` | This config loader lacks the `useExpertParallelization` and `expertFullHistory` defaults and the error logging that `SettingsPage.vue:1610-1640` has |
| `api/backend.ts:451, 559, 831` | Most providers are sent `filter_thinking: false`, but the display setting applies to every provider (`HomePage.vue:2230`). Raw `<think>` text can therefore enter stored history |
| `main.py:367-375` | One local provider in a multi-agent request gives every role the 10× timeout |
| `agents/chat_multiagent.py:167-195` | `_dump_empty_content_debug` (called at 1031 and 1131) pickles the full conversation to `src/backend/data/debug_dumps`. That is outside the profile folder and nothing cleans it up. Remove it, or make it opt-in |

## 4. Approved removals

### 4.1 Legacy provider path (about 500 lines)

**Delete the files** `providers/provider_openai.py`, `provider_anthropic.py`, `provider_azure.py`, `provider_gemini.py`, `provider_groq.py`, `provider_ollama.py`, `provider_lmstudio.py` and `provider_togetherai.py` (395 lines).

**Edit `providers/base.py`:**

| Symbol | Line | Action |
|---|---|---|
| `_USE_LITELLM` and its comment | 37-39 | Remove |
| `_LEGACY_TAGS` lookup in `get_provider` | 138 | Remove; keep the `AttributeError` |
| `_LEGACY_TAGS` lookup and attribute fallback in `get_model_name` | 158 onwards | Remove; raise if the tag is missing |
| `_is_litellm_model` | 186 | Remove |
| Non-litellm branch in `bind_tools_compat` | 209 | Keep only the litellm branch |
| Non-litellm branch in `with_structured_output_compat` | 238, 248 | Keep only the litellm branch |
| `_tag_legacy`, `_LEGACY_TAGS`, `_import_provider` | 251, 267, 270 | Remove |
| `_create_model_legacy` | 455-493 | Remove |
| Switch in `create_model` | 496-523 | Merge with `_create_model_litellm`. The docstring at 507 names a variable that does not exist |

**Edit `providers/__init__.py`:** export only `create_model`. It currently imports legacy modules at every startup.

**Watch out:**

- The fake models in `test/pricing_cost_test.py` are not `_TaggedChatLiteLLM` instances; they only carry the two `_wordllms_*` tags. Keep reading the tags with `getattr`, and do not add an `isinstance` check.
- `requirements.txt`: in `src/`, only the deleted files import `langchain-openai`, `langchain-anthropic`, `langchain-google-genai`, `langchain-groq`, `langchain-ollama` and `langchain-together`. Before removing a package or its SDK (`anthropic`, `google-genai`, `groq`, `ollama`), check `pip show <package>` for "Required-by". Keep `openai`: `test/streaming_test.py` and `test/together_toolcall_debug.py` import it.

**Docs:** `AGENTS.md:107, 109, 121`; `src/backend/README.md:112-121, 132-143, 215`; comment in `test/pricing_cost_test.py:20-26`.

### 4.2 Legacy collaborative mode and the Formatter role (about 200 lines)

**Backend**

| File | Lines | Action |
|---|---|---|
| `agents/chat_multiagent.py` | 127 | Remove `_parse_expert_tags` |
| | 938-967 | Remove legacy text in the docstring, `legacy_mode` and `mode_label` |
| | 1000-1096 | Remove the `if legacy_mode:` branch and de-indent the `else` body (1097-1150) |
| | 1304, 1381-1382, 1427, 1446 | Update comments |
| | 1450, 1849-1855 | Remove `_get_graph(legacy)` and its use (also in DEAD-4) |
| | 1839-1840, 1891-1892 | Remove the parameters and config entries |
| `main.py` | 371-372, 420-430, 467-468 | Remove the formatter model and the `legacy_mode` argument |
| `schemas.py` | 194, 204 | Remove `operating_mode` and `formatter` |
| `prompts/system_prompts.py` | 233, 247, 355 onwards | Remove the `legacy_mode` parameter and branch. Keep the combined "Response format" text |

Keep `with_structured_output_compat`. The overseer still uses it.

**Frontend**

| File | Lines |
|---|---|
| `components/MultiAgentSettings.vue` | 110-154 (formatter), 160-169 (mode selector), 243-276 (computed values), 377 |
| `pages/HomePage.vue` | 897-899, 1613-1618, 1622, 1630, 2122, 2136-2137 |
| `pages/SettingsPage.vue` | 968, 1615-1617 |
| `api/backend.ts` | 776, 785, 809, 819, 827 |
| `api/types.ts` | 164, 172, 186, 208 |
| `i18n/locales/en.json` | 175, 176, 180-183 |

**Watch out:** saved profiles can still contain `operatingMode: 'legacy'` and `formatter`. They must load without an error. Drop the two keys when the frontend loads the config.

**Tests:** `test/multiagent_stack_test.py:19, 86-90, 96`.

**Docs:** `AGENTS.md:235, 237`; `README.md:87`; `USAGE_INSTRUCTIONS.md:256, 294`; `src/backend/README.md:172`.

### 4.3 Sequential experts stay

Keep the `useExpertParallelization` setting (`components/MultiAgentSettings.vue:194`) and its behaviour.

- **Required:** fix BUG-6 and BUG-7 by sharing the prompt and history code (DUP-3, DUP-4).
- **Optional, ask the owner first:** run sequential mode through the async parallel runner with a concurrency of 1. This would save about 170 lines and remove the separate code path. Experts would then have to register with `ToolBroker` when they start, because otherwise the broker waits for experts that have not started yet.

## 5. Dead code

### Backend

**DEAD-1. Import fallbacks (about 80 lines, READ).** `except ImportError` blocks and `sys.path` changes meant for `python src/backend/main.py`. That command cannot work, because `main.py:16` uses an unguarded relative import. The fallbacks also hide real errors: during the review, an "Access is denied" error from a dependency appeared as `No module named 'agents'`.

- Remove from: `main.py:11-14`, `agents/__init__.py:5-13`, `agents/chat_agent.py:24`, `agents/chat_multiagent.py:35`, `attachment_store.py:39`, `conversation_store.py:34`, `pricing.py:30`, `prompts/system_prompts.py:16`, `providers/base.py:19`, `providers/__init__.py:5-23`, `tools/__init__.py:6-19`. Also remove the `__main__` block at `main.py:821`.
- Keep `image_proxy.py:117`. It checks for Pillow.
- Four tests depend on the fallbacks: `dec2026_compatibility_test.py`, `effort_verification.py`, `multiagent_stack_test.py` and `together_patch_verify.py`. Switch them to `backend.…` imports, as `pricing_cost_test.py` does.
- Fix the start command in `AGENTS.md:30`. The `uvicorn` command works. `.vscode/tasks.json:9, 26` uses `backend.main:app`, the other start paths use `src.backend.main:app`.

**DEAD-2. `schemas.py` (READ)**

- Eight `*Credentials` classes and their union (34-70)
- `from_langchain_message` (93), `AgentSessionInfo` (171), `SSEEvent` (175)
- `MultiAgentRequest.filter_thinking` (210)
- `use_expert_memory` (196), which is passed along but never read. Also remove it in `main.py:453`, `agents/chat_multiagent.py:1825`, `api/backend.ts:778, 821`, `api/types.ts:166` and `pages/HomePage.vue:1624`

**DEAD-3. `agents/chat_agent.py` (READ)**

- `chat_complete` (417) and `get_session_info` (993, also exported in `agents/__init__.py`)
- Parameter `tool_names` (668, passed at `main.py:303`)
- `AgentState.todos` (88, 162, 170, 199), which is written but never read
- Unused imports `sys`, `json`, `Literal` (1, 4, 5)
- The non-streaming branch behind `ENABLE_STREAM` (33, 512-538), reachable only by editing the source. It is documented in `AGENTS.md:221` and `src/backend/README.md:202`, so update both

**DEAD-4. `agents/chat_multiagent.py` (READ)**

- Commented-out function (388-411)
- `_get_stop_reason` (198-210), a copy of the helper in `agents/utils.py`
- `_get_graph` (1450), `_session_graph_cache` (1816) and `active_graph` (1849), which always refer to the same global graph
- Unused imports `sys`, `json` (2, 3)
- Graph edge at 1407 that is never returned
- The non-parallel case at 2144, unreachable because `mode` is always `"parallel"` there
- Outdated "Phase A" text (225-232)

**DEAD-5. Other backend files (READ)**

| File | Unused |
|---|---|
| `conversation_store.py` | `rollback_turn` (540), `db_path` property (346) |
| `pricing.py` | `usage_from_message` (189) |
| `profile_store.py` | Three properties (179-191). The default folder in the docstring (18) is also wrong; the real default is `~/Documents/WordLLMs` |
| `providers/effort.py` | `ResolvedEffort.reason` (71) |
| `prompts/system_prompts.py` | Parameters `expert_index` (226) and `use_memory` (229) |
| `tools/calculator.py` | `SAFE_OPERATORS` (7) |
| `tools/__init__.py` | `ALL_TOOLS`, `READ_ONLY_WORD_TOOLS`, `EXPERT_WORD_TOOLS` (31-37). `WRITE_WORD_TOOLS` is used |
| `file_processing.py` | `char_limit` and truncation in `parse_file`; the only caller passes 0 |
| `mcp_integration/client_manager.py` | `is_mcp_tool` (433) |

`AGENTS.md` lists `rollback_turn` and `ALL_TOOLS`, so update it as well.

**DEAD-6. Needs an owner decision**

- `PUT /api/mcp/servers/{id}` (`main.py:534`) and `GET /api/mcp/servers/{id}/tools` (`main.py:584`) have no caller in the frontend. With them would go `update_server`, `is_connected`, `get_server_tools` and `MCPServerUpdateRequest`. They are documented in `src/backend/README.md:74, 78`, so an external client could be using them.
- Requests without a `conversation_id` are never sent by the UI. Making the field required would remove the `use_store` fallbacks in `agents/chat_agent.py` (377-412, 495-504, 744-751). `test/pricing_cost_test.py` uses this path.

### Frontend

**DEAD-7. Code (READ unless marked)**

| File | Unused |
|---|---|
| `api/union.ts` | Only forwards to `backend.ts`. Change the import at `HomePage.vue:584` and delete the file. Update `AGENTS.md:51, 66` |
| `api/backend.ts` | `checkBackendHealth` (691); `mapProvider` (160), which returns its input; the SSE cases `tool_result` and `new_block` with `onNewBlock`, which the backend never sends |
| `pages/HomePage.vue` | Speaker colours (939-955), `cleanupFailedResponseAndSave` (1924), empty `adjustTextareaHeight` (1192) and its 5 calls, `getThreadCreatedAt` (2363; the backend ignores the value), checkpoint leftovers (5, 784, 1733, 2457) |
| `pages/HomePage.vue` | Insert modes `newLine` and `NoAction`, and `initData` (2356). REPORTED |
| `pages/HomePage.vue` | Separate synthesizer config (1609-1611, 1629), always equal to the overseer config |
| `pages/checkPointsPage.vue`, `api/types.ts` | Checkpoint leftovers (94, 99) and (103) |
| `api/profile.ts` | `profileError` (93); `profileLoaded` (91, 279), which is never read |
| `utils/enum.ts`, `api/profile.ts` | `enableProxy` and `proxy` (90-91) and (66) |
| `types/index.d.ts` | `ToolInputSchema`, `ToolProperty`, `WordToolDefinition` |
| `utils/settingPreset.ts` | Hidden singular `*CustomModel` settings, `systemPrompt`, `userPrompt`. Keep the storage keys that the migration reads. REPORTED |
| `pages/SettingsPage.vue` | Unused imports (890, 902). REPORTED |
| `api/config.ts` | `setBackendUrl` has no caller, but `AGENTS.md:52` documents it for separate dev servers. Keep it or remove both |
| Other | `forceNew`, `dangerouslyAllowBrowser`, `assets/logo.webp`. REPORTED |

**DEAD-8. Translations**

- `i18n/locales/zh-cn.json` is never loaded, because `i18n/index.ts` imports only `en`. Either delete it or load it. It is mentioned in `AGENTS.md:82, 256, 262, 317`. Keep the `'zh-cn'` entry in `utils/constant.ts:18`: it is a reply language, not a UI language.
- These 28 keys in `en.json` have no match in the code: `activePrompt`, `addPrompt`, `availableTools`, `builtinPrompts`, `builtinPromptsDescription`, `collaborativeMode`, `conversationSaved`, `emptyAPIKey`, `failedToProcessAction`, `mcpConnected`, `mcpDisconnected`, `multiagentAddExpert`, `noToolsAvailable`, `parallelMode`, `quickSettings`, `selectPrompt`, `selectTextPrompt`, `settingClickToShow`, `settingClose`, `settingEnableProxy`, `settingOllamaEndpoint`, `settingOpen`, `settingProxy`, `settingProxyHost`, `settingProxyPassword`, `settingProxyPort`, `settingProxyProtocol`, `settingProxyUsername`.
- `add`, `connect`, `disconnect`, `remove` and `result` have no `t('…')` call, but they are common words. Check for dynamic use first.
- Some keys are built at runtime from setting names, so open every settings tab after removing keys.

## 6. Duplicated code

Percentages are line similarity between the copies. The "Keep" notes are real differences between the copies that a merge must preserve.

### Backend

**DUP-1. Multi-agent run and finish code, three copies (about 130 lines).** `agents/chat_multiagent.py` 1997-2071, 2116-2167 and 2184-2268 (68% between the first and third). Extract one `_drive_graph(...)` generator.

**DUP-2. `stream_agent` and `resume_agent` (70-90 lines).** `agents/chat_agent.py` 772-860 and 900-991 (85%). Extract `_run_agent_graph(...)`. Also extract a helper for the interrupt events; that pair appears five times across both agent files.

**DUP-3. Expert prompt and call logic, three copies (about 80 lines).** `agents/chat_multiagent.py` 608-674, 676-741 (69%) and 745-863. One shared prompt builder also fixes BUG-6.

**DUP-4. History join, seven copies (45-60 lines).** `agents/chat_multiagent.py` 641, 706, 794, 902, 986, 1175, 1247. Extract `_join_histories()` and one separator constant. This also fixes BUG-7.

**DUP-5. Tool execution, three copies (about 45 lines).** `agents/chat_agent.py:166-197`, `agents/chat_multiagent.py:578-602` and `833-854`. Do this together with BUG-3.

**DUP-6. `main.py` (about 85 lines)**

| What | Where | Suggestion |
|---|---|---|
| `create_model` calls | 249, 283, 328, 384, 395, 407, 423 (the last goes with 4.2) | `_build_model(cfg, timeout)` |
| SSE wrappers | 5 endpoints | One helper. Keep: JSON serialization stays inside the `try`, so that its errors reach the user |
| Attachment lookup | 117-124 and 656-663 (identical) | One function |
| Profile binding | 58-68 and 745-757 | One function. Keep: attachments folder before the database, cleanup last |

**DUP-7. Usage to cost, five copies (about 35 lines).** `agents/chat_agent.py` 528-536, 599-613, 838-848, 968-978 and `agents/chat_multiagent.py` 312-325. Add `pricing.cost_from_usage(...)`. Keep: multi-agent mode passes no messages, so it shows `-` instead of an estimate.

**DUP-8. `conversation_store.py`.** Character totals are recomputed in six places (412, 548, 573, 608, 637, 672). Load-or-cache appears four times (421, 486, 528, 628), and row-to-dict twice (729, 753). Each needs one private method.

**DUP-9. JSON load and save.** `profile_store.py:82-96`, `attachment_store.py:89-101` and `mcp_integration/client_manager.py:101-117`. Use the atomic writer from `profile_store.py` everywhere. This also fixes part of BUG-10.

**DUP-10. Small repeats**

- `convert_messages` (`agents/chat_agent.py:355`) does the same as `to_langchain_messages` (`schemas.py:73`).
- The provider `Literal` appears four times in `schemas.py` (110, 128, 157, 182) and again in `providers/base.py`.
- Local providers are listed in `main.py:45` and in `pricing.py`.
- litellm prefixes are listed in `pricing.py:36` and `providers/effort.py:53`.
- `route_synthesizer` and `route_final_answer` (`agents/chat_multiagent.py:1319, 1330`) are identical.

### Frontend

| ID | What | Where |
|---|---|---|
| DUP-11 | Tool loop, 80-100 lines | `api/backend.ts` 587-688 and 851-955 → `runToolLoop` |
| DUP-12 | Credentials per provider | `api/backend.ts` 108-158 and 713-771 |
| DUP-13 | Provider switches | `pages/HomePage.vue` 1035-1149 and 1423-1558 |
| DUP-14 | Failure handling for send and retry (81%) | `pages/HomePage.vue` 1353-1380 and 2078-2103 |
| DUP-15 | Effort logic | `pages/SettingsPage.vue` 1111-1178 and `components/MultiAgentSettings.vue` 302-373 |
| DUP-16 | Multi-agent config loader | `pages/HomePage.vue` 892-917 and `pages/SettingsPage.vue` 1610-1640 → one `readMultiAgentConfig()`. Also fixes part of BUG-10 |
| DUP-17 | Range trimming (identical) | `utils/wordTools.ts` 777-797 and 901-921 |
| DUP-18 | Fetch and error handling | `api/` modules → one `apiJson()` helper |

### Long functions

These should shrink through the merges above. Splitting them only to make them shorter is not needed.

| Function | Lines |
|---|---|
| `stream_multiagent` | 254 |
| `collab_expert_node` | 216 (about half after 4.2) |
| `stream_agent` | 201 |
| `resume_multiagent` | 195 |
| `stream_chat` | 184 |
| `_create_model_litellm` | 170 |
| `generate_multiagent_expert_prompt` | 152 |

`agents/chat_multiagent.py` also has 121 `print(` lines and `agents/chat_agent.py` has 31. Python's `logging` with levels would let most of them be switched off.

## 7. Efficiency

REPORTED unless marked. None of these is urgent compared with section 3.

| Location | Problem | Suggestion |
|---|---|---|
| `agents/context.py:90` | Recounts all messages after each removed segment. A replica took 1.3 s instead of 0.03 s to trim 150k to 102k tokens | Count each segment once and subtract |
| `agents/chat_agent.py:220`, `agents/chat_multiagent.py:1443, 1815` | Graph checkpoints and session caches are never cleared for stopped runs. The multi-agent cache holds models with their API keys | Delete on finish, error and stop, plus an expiry time |
| `tool_node`, both files | Independent server tools run one after another | `asyncio.gather`, together with BUG-3 |
| MCP startup | Servers connect one at a time | Connect them concurrently. Each server must keep its own task |
| `conversation_store.py:741` | The history list sends all messages of up to 50 threads to show a 100-character preview | Return only the preview. It is taken from the **last** message |
| `conversation_store.py`, `fork_conversation` | Commits after every copied row | One transaction |
| `image_proxy.py` | DNS lookup and PNG conversion block the event loop | `asyncio.to_thread` |
| `attachment_store.py:133` | Each upload is base64-decoded twice | Decode once |
| `pages/HomePage.vue:190` | Markdown of every message is rendered again for each streamed chunk (not measured) | Cache the output of finished messages |
| `api/backend.ts:234, 270, 275`, `pages/HomePage.vue:1737, 1800` | `console.log` for every chunk (READ) | Remove |
| Whole backend | No `cache_control` is set for Claude (READ). Whether litellm adds it is UNVERIFIED | Check, then consider prompt caching for long documents |

## 8. Structure

REPORTED. Treat these as suggestions that need a check first.

- **Private library imports** can break on any upgrade, which matters because dependencies always follow the latest version: `langgraph._internal._retry` (`agents/llm_retry.py:19`), litellm internals (`providers/effort.py:28-32`) and `langchain_tavily._utilities` (`tools/web.py:3`). Replace them with public APIs where these exist, or cover them with one import test.
- **Two layers of retries:** the model has `max_retries=3` under a graph-level retry of 4 attempts. A request that keeps failing may be tried far more often than intended (exact number UNVERIFIED). Keep one layer.
- **Timeouts on sync calls** (`agents/llm_retry.py:70-99`) stop waiting but cannot cancel the request.
- **Provider facts are spread over many files.** One table per provider (litellm prefix, local or cloud, credentials) would cover most of DUP-10.
- **Structured output** is decided in two places (`providers/base.py:220-248` and `agents/chat_multiagent.py:213-249`).
- **Cost calculation** might be able to use litellm's own `response_cost` instead of the code in `pricing.py` (UNVERIFIED). The manual price overrides must keep working.
- **Workarounds that may be outdated** with current library versions, all UNVERIFIED: forced `tools` for Together AI, Claude `max_tokens`, the temperature rules and `_strip_additional_properties`. Remove one only after a test shows that it is no longer needed.
- **`fetch_url` has no check for private addresses**, unlike `image_proxy.py`. Adding it would be safer but would also block intranet pages. Owner decision.

## 9. Leave as it is

These look unusual but have a good reason:

- Global `litellm.drop_params = True`
- `_TaggedChatLiteLLM` with `extra="forbid"`
- The order of effort overrides and inference in `providers/effort.py`
- The tool manifest parity check between backend and frontend
- Re-attaching Gemini thought signatures
- Reading `model_costs.json` and `model_efforts.json` fresh on each use

## 10. What was and was not tested

**Run:** BUG-1 with two possible fixes, and BUG-2. Both used the real functions from `src/` with stand-in modules. BUG-2 used a `cl100k` token counter, so real counts differ by model.

**Not run:** the backend server, the frontend build, lint, the scripts in `test/` and all live LLM calls. Importing the full backend failed in the review environment with "Access is denied" errors from packages in `.venv`. If you see the same error, check the permissions of `.venv` first.

`test/` is ignored by git, so changes there will not appear in a diff.
