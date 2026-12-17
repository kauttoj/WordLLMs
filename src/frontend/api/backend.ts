/**
 * HTTP client for Python backend API calls.
 * Replaces direct LangChain usage with backend API calls.
 *
 * Server-side tools (web_search, calculate, etc.) execute in Python.
 * Client-side Word tools use an RPC pattern: the backend pauses when
 * the LLM calls a Word tool, sends a `client_tool_call` SSE event,
 * and the frontend executes the Office.js code then calls
 * /api/agent/continue with the results.
 */

import { message as messageUtil } from '@/utils/message'
import { formatOfficeError, getWordTool } from '@/utils/wordTools'

import { getBackendUrl, setBackendUrl } from './config'
import { toBackendName, toFrontendName } from './toolNames'
import { AgentOptions, MultiAgentExpertConfig, MultiAgentOptions, ProviderOptions } from './types'

// Re-exported so existing call sites importing from '@/api/backend' keep working.
export { getBackendUrl, setBackendUrl }

interface BackendMessage {
  role: 'system' | 'user' | 'assistant'
  content: string
}

interface BackendCredentials {
  api_key?: string
  base_url?: string
  endpoint?: string
  api_version?: string
  deployment_name?: string
}

interface FileAttachment {
  id: string
  filename: string
}

interface ChatRequestBody {
  messages: BackendMessage[]
  provider: string
  model: string
  credentials: BackendCredentials
  temperature: number
  reasoning_effort?: string
  max_context_tokens: number
  llm_timeout: number
  filter_thinking?: boolean
  language?: string
  additional_system_prompt?: string
  conversation_id?: string
  attachments?: FileAttachment[]
  attachment_char_limit?: number
  document_content?: string
}

interface AgentRequestBody extends ChatRequestBody {
  tools: string[]
  thread_id?: string
  conversation_id?: string
  recursion_limit: number
  enable_todos?: boolean
  tavily_api_key?: string
}

interface AgentContinueRequestBody {
  session_id: string
  tool_results: { call_id: string; name: string; result: string }[]
  provider: string
  model: string
  credentials: BackendCredentials
  temperature: number
  reasoning_effort?: string
  max_context_tokens: number
  llm_timeout: number
  filter_thinking?: boolean
  recursion_limit: number
  enable_todos?: boolean
  tavily_api_key?: string
  tools: string[]
}

interface ClientToolCall {
  call_id: string
  name: string
  args: any
}

function convertMessages(messages: any[]): BackendMessage[] {
  return messages.map(msg => {
    // Handle LangChain message objects
    if (typeof msg._getType === 'function') {
      const type = msg._getType()
      return {
        role: type === 'human' ? 'user' : type === 'ai' ? 'assistant' : 'system',
        content: typeof msg.content === 'string' ? msg.content : '',
      }
    }
    // Handle plain objects
    return {
      role: msg.role || 'user',
      content: msg.content || '',
    }
  })
}

function buildCredentials(options: ProviderOptions | AgentOptions | MultiAgentExpertConfig): BackendCredentials {
  const creds: BackendCredentials = {}

  if (options.provider === 'openai' && 'config' in options && options.config) {
    creds.api_key = options.config.apiKey
    if (options.config.baseURL) {
      creds.base_url = options.config.baseURL
    }
  } else if (options.provider === 'azure') {
    const opts = options as any
    creds.api_key = opts.azureAPIKey
    creds.endpoint = opts.azureAPIEndpoint
    creds.api_version = opts.azureAPIVersion
    creds.deployment_name = opts.azureDeploymentName
  } else if (options.provider === 'gemini') {
    const opts = options as any
    creds.api_key = opts.geminiAPIKey
  } else if (options.provider === 'groq') {
    const opts = options as any
    creds.api_key = opts.groqAPIKey
  } else if (options.provider === 'ollama') {
    const opts = options as any
    creds.base_url = opts.ollamaEndpoint
  } else if (options.provider === 'lmstudio') {
    const opts = options as any
    creds.base_url = opts.lmstudioEndpoint
  } else if (options.provider === 'anthropic') {
    const opts = options as any
    creds.api_key = opts.anthropicAPIKey
  } else if (options.provider === 'togetherai') {
    const opts = options as any
    creds.api_key = opts.togetheraiAPIKey
  }

  return creds
}

function getModelName(options: ProviderOptions | AgentOptions | MultiAgentExpertConfig): string {
  if (options.provider === 'lmstudio') {
    if ('lmstudioModel' in options && options.lmstudioModel) return options.lmstudioModel
    return 'default'
  }
  if ('model' in options && options.model) return options.model
  if ('anthropicModel' in options && options.anthropicModel) return options.anthropicModel
  if ('ollamaModel' in options && options.ollamaModel) return options.ollamaModel
  if ('groqModel' in options && options.groqModel) return options.groqModel
  if ('geminiModel' in options && options.geminiModel) return options.geminiModel
  if ('togetheraiModel' in options && options.togetheraiModel) return options.togetheraiModel
  if ('azureDeploymentName' in options && options.azureDeploymentName) return options.azureDeploymentName
  throw new Error(`No model configured for provider "${options.provider}". Select a model in Settings.`)
}

// ---------------------------------------------------------------------------
// SSE stream parser
// ---------------------------------------------------------------------------

/**
 * Cost/usage of one full AI response, computed on the backend (litellm).
 * `amount` is in `currency` units; null means the price is unknown (e.g. local
 * models with no override) and the UI shows "-". The frontend converts `amount`
 * to the user's chosen display currency.
 */
export interface CostInfo {
  amount: number | null
  currency: string
  model: string
  provider: string
  source: 'auto' | 'manual' | 'unknown'
  estimated: boolean
  effort?: string | null
}

interface ParseSSEOptions {
  onText: (content: string, speaker?: string) => void
  onMessage?: (content: string, speaker?: string, round?: number, cost?: CostInfo) => void
  onToolCall?: (name: string, args: any, speaker?: string) => void
  onClientToolCall?: (sessionId: string, toolCalls: ClientToolCall[]) => void
  onError?: (error: string) => void
  onWarning?: (payload: WarningPayload) => void
  onOverseerDecision?: (decision: string, cost?: CostInfo) => void
  onCost?: (cost: CostInfo) => void
  onTurn?: (turn: number) => void
  abortSignal?: AbortSignal
}

async function parseSSEStream(response: Response, options: ParseSSEOptions): Promise<void> {
  const reader = response.body?.getReader()
  if (!reader) throw new Error('No response body')

  const decoder = new TextDecoder()
  let buffer = ''
  let fullContent = ''
  let currentSpeaker = ''
  let inThinkingBlock = false
  let currentEvent = ''
  let currentData = ''

  try {
    while (true) {
      if (options.abortSignal?.aborted) break

      const { done, value } = await reader.read()
      if (done) break

      buffer += decoder.decode(value, { stream: true })

      // Parse SSE events
      const lines = buffer.split('\n')
      buffer = lines.pop() || '' // Keep incomplete line in buffer

      for (const line of lines) {
        if (line.startsWith('event:')) {
          currentEvent = line.slice(6).trim()
        } else if (line.startsWith('data:')) {
          currentData = line.slice(5).trim()
        } else if (line.trim() === '' && currentEvent && currentData) {
          // End of event, process it
          try {
            const data = JSON.parse(currentData)

            switch (currentEvent) {
              case 'thinking':
                if (data.content) {
                  // Reset content when speaker changes (multiagent)
                  if (data.speaker && data.speaker !== currentSpeaker) {
                    fullContent = ''
                    inThinkingBlock = false
                    currentSpeaker = data.speaker
                  }
                  if (!inThinkingBlock) {
                    fullContent += '<think>'
                    inThinkingBlock = true
                  }
                  fullContent += data.content
                  options.onText(fullContent, data.speaker)
                }
                break
              case 'text':
                if (data.content) {
                  // Reset content when speaker changes (multiagent)
                  if (data.speaker && data.speaker !== currentSpeaker) {
                    fullContent = ''
                    inThinkingBlock = false
                    currentSpeaker = data.speaker
                  }
                  if (inThinkingBlock) {
                    fullContent += '</think>'
                    inThinkingBlock = false
                  }
                  fullContent += data.content
                  options.onText(fullContent, data.speaker)
                }
                break
              case 'tool_call':
                fullContent = ''
                if (options.onToolCall) {
                  options.onToolCall(data.name, data.args, data.speaker)
                }
                break
              case 'client_tool_call':
                fullContent = ''
                if (options.onClientToolCall) {
                  options.onClientToolCall(data.session_id, data.tool_calls)
                }
                break
              case 'message':
                // Complete message event (multiagent mode) — NOT accumulated into fullContent
                if (data.content && options.onMessage) {
                  options.onMessage(data.content, data.speaker, data.round, data.cost)
                }
                break
              case 'overseer_decision':
                if (options.onOverseerDecision) {
                  options.onOverseerDecision(data.decision, data.cost)
                }
                break
              case 'turn':
                if (typeof data.turn === 'number' && options.onTurn) {
                  options.onTurn(data.turn)
                }
                break
              case 'warning':
                if (options.onWarning) {
                  options.onWarning(data)
                }
                break
              case 'error':
                if (options.onError) {
                  options.onError(data.error)
                }
                break
              case 'done':
                // Close any open thinking block before stream ends
                if (inThinkingBlock) {
                  fullContent += '</think>'
                  inThinkingBlock = false
                  options.onText(fullContent, data.speaker)
                }
                // Cost of the full response (attaches to the last bubble)
                if (data.cost && options.onCost) {
                  options.onCost(data.cost)
                }
                break
            }
          } catch (parseError) {
            const errorMsg = `Failed to parse SSE event. Data: ${currentData.substring(0, 100)}`
            console.error('[Backend] SSE Parse Error:', parseError, 'Data:', currentData)
            if (options.onError) {
              options.onError(errorMsg)
            }
            // Don't continue processing - this is a fatal error
            break
          }

          currentEvent = ''
          currentData = ''
        }
      }
    }
  } finally {
    reader.releaseLock()
  }
}

// ---------------------------------------------------------------------------
// Warning helper — the `warning` SSE event carries either file truncation
// details or a plain message (e.g. MCP tools skipped for this request).
// ---------------------------------------------------------------------------

interface TruncationWarning {
  filename: string
  original_chars: number
  truncated_chars: number
}

interface WarningPayload {
  warnings?: TruncationWarning[]
  message?: string
}

function formatTruncationWarning(warnings: TruncationWarning[]): string {
  const lines = warnings.map(w => {
    const pct = Math.round((w.truncated_chars / w.original_chars) * 100)
    return `${w.filename}: ${w.truncated_chars.toLocaleString()} / ${w.original_chars.toLocaleString()} chars (${pct}% kept)`
  })
  return `File content truncated:\n${lines.join('\n')}`
}

function handleWarning(payload: WarningPayload) {
  const parts: string[] = []
  if (payload?.warnings?.length) {
    parts.push(formatTruncationWarning(payload.warnings))
  }
  if (payload?.message) {
    parts.push(payload.message)
  }
  if (parts.length === 0) {
    return
  }
  messageUtil.warning(parts.join('\n'), 8000)
}

// ---------------------------------------------------------------------------
// Attachment upload — base64 crosses the wire exactly once, at upload time.
// Everything downstream (thread records, request bodies) carries {id, filename}.
// ---------------------------------------------------------------------------

export interface UploadedAttachment {
  id: string
  filename: string
  kind: string
  chars: number
}

export async function uploadAttachments(
  conversationId: string,
  files: { filename: string; data: string }[],
): Promise<UploadedAttachment[]> {
  const backendUrl = getBackendUrl()
  const response = await fetch(`${backendUrl}/api/attachments`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ conversation_id: conversationId, files }),
  })
  if (!response.ok) {
    let detail = await response.text()
    try {
      detail = JSON.parse(detail).detail ?? detail
    } catch {
      // Not JSON — the raw body is the best detail available.
    }
    throw new Error(detail)
  }
  const data = await response.json()
  return data.attachments ?? []
}

// ---------------------------------------------------------------------------
// Chat streaming (no tools)
// ---------------------------------------------------------------------------

export async function streamChatFromBackend(options: ProviderOptions, language?: string): Promise<void> {
  const backendUrl = getBackendUrl()

  const body: ChatRequestBody = {
    messages: convertMessages(options.messages),
    provider: options.provider,
    model: getModelName(options),
    credentials: buildCredentials(options),
    temperature: options.temperature,
    reasoning_effort: options.reasoningEffort,
    max_context_tokens: options.maxContextTokens,
    llm_timeout: options.llmTimeout,
    filter_thinking: options.lmstudioFilterThinking ?? true,
  }

  // Add language if provided (signals backend to generate default prompt)
  if (language) {
    body.language = language
  }

  // Add additional system prompt (persistent behavioral instructions)
  if (options.additionalSystemPrompt) {
    body.additional_system_prompt = options.additionalSystemPrompt
  }

  // Add conversation_id for cross-mode consigliere history
  if (options.conversationId) {
    body.conversation_id = options.conversationId
  }

  if (options.attachments?.length) {
    body.attachments = options.attachments
    body.attachment_char_limit = options.attachmentCharLimit
  }

  if (options.documentContent) {
    body.document_content = options.documentContent
  }

  try {
    console.log('[Backend] Starting chat request:', {
      provider: body.provider,
      model: body.model,
      messageCount: body.messages.length,
    })

    const response = await fetch(`${backendUrl}/api/chat`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal: options.abortSignal,
    })

    console.log('[Backend] Response received:', {
      ok: response.ok,
      status: response.status,
      contentType: response.headers.get('content-type'),
    })

    if (!response.ok) {
      const errorText = await response.text()
      console.error('[Backend] HTTP Error:', response.status, errorText)
      throw new Error(`Backend returned ${response.status}: ${errorText.substring(0, 200)}`)
    }

    await parseSSEStream(response, {
      onText: options.onStream,
      onWarning: handleWarning,
      onError: error => {
        options.errorIssue.value = error
      },
      onCost: options.onCost,
      onTurn: options.onTurn,
      abortSignal: options.abortSignal,
    })
  } catch (error: any) {
    if (error.name === 'AbortError' || options.abortSignal?.aborted) {
      throw error
    }
    options.errorIssue.value = error.message || 'Network request failed'
    console.error('[Backend] Chat error:', error)
  } finally {
    options.loading.value = false
  }
}

// ---------------------------------------------------------------------------
// Agent streaming with client-side Word tool execution loop
// ---------------------------------------------------------------------------

/**
 * Execute a single client-side Word tool via Office.js.
 * Returns the string result (or error message).
 */
async function executeClientTool(tc: ClientToolCall): Promise<string> {
  const frontendName = toFrontendName(tc.name)
  const result = await getWordTool(frontendName)(tc.args)
  return String(result)
}

interface ToolLoopConfig {
  initialUrl: string
  initialBody: any
  continueUrl: string
  buildContinueBody: (sessionId: string, toolResults: { call_id: string; name: string; result: string }[]) => any
  sseCallbacks: Omit<ParseSSEOptions, 'onClientToolCall' | 'onError' | 'onWarning' | 'abortSignal'>
  onToolResult?: (name: string, result: string) => void
  errorIssue: { value: any }
  loading: { value: boolean }
  abortSignal?: AbortSignal
  logLabel: string
}

async function runToolLoop(cfg: ToolLoopConfig): Promise<void> {
  let requestUrl = cfg.initialUrl
  let requestBody = cfg.initialBody

  try {
    while (true) {
      if (cfg.abortSignal?.aborted) break

      console.log(`[Backend] Starting ${cfg.logLabel} request:`, { url: requestUrl })

      const response = await fetch(requestUrl, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(requestBody),
        signal: cfg.abortSignal,
      })

      if (!response.ok) {
        const errorText = await response.text()
        console.error('[Backend] HTTP Error:', response.status, errorText)
        throw new Error(`Backend returned ${response.status}: ${errorText.substring(0, 200)}`)
      }

      let pendingClientCalls: ClientToolCall[] | null = null
      let sessionId: string | null = null

      await parseSSEStream(response, {
        ...cfg.sseCallbacks,
        onWarning: handleWarning,
        onClientToolCall: (sid, toolCalls) => {
          sessionId = sid
          pendingClientCalls = toolCalls
        },
        onError: error => {
          if (error.includes('recursion') || error.includes('RecursionError')) {
            cfg.errorIssue.value = 'recursionLimitExceeded'
          } else {
            cfg.errorIssue.value = error
          }
        },
        abortSignal: cfg.abortSignal,
      })

      if (!pendingClientCalls || !sessionId) break

      console.log('[Backend] Executing', pendingClientCalls.length, 'client-side Word tool(s)')
      const toolResults: { call_id: string; name: string; result: string }[] = []

      for (const tc of pendingClientCalls) {
        console.log('[Backend] Executing client tool:', tc.name, tc.args)
        try {
          const result = await executeClientTool(tc)
          cfg.onToolResult?.(tc.name, result)
          toolResults.push({ call_id: tc.call_id, name: tc.name, result })
        } catch (err: any) {
          const errMsg = formatOfficeError(err)
          console.error('[Backend] Client tool error:', tc.name, err, 'debugInfo:', err?.debugInfo)
          cfg.onToolResult?.(tc.name, errMsg)
          toolResults.push({ call_id: tc.call_id, name: tc.name, result: errMsg })
        }
      }

      requestUrl = cfg.continueUrl
      requestBody = cfg.buildContinueBody(sessionId, toolResults)
    }
  } catch (error: any) {
    if (error.name === 'AbortError' || cfg.abortSignal?.aborted) {
      throw error
    }
    cfg.errorIssue.value = error.message || 'Network request failed'
    console.error(`[Backend] ${cfg.logLabel} error:`, error)
  } finally {
    cfg.loading.value = false
  }
}

export async function streamAgentFromBackend(options: AgentOptions, language?: string): Promise<void> {
  const backendUrl = getBackendUrl()

  // Map frontend camelCase tool names to backend snake_case.
  const toolNames: string[] = (options.tools ?? []).map(toBackendName)
  // MCP tools are already in backend format — append directly (unmapped).
  if (options.mcpTools) {
    toolNames.push(...options.mcpTools)
  }

  // Build the initial agent request
  const agentBody: AgentRequestBody = {
    messages: convertMessages(options.messages),
    provider: options.provider,
    model: getModelName(options),
    credentials: buildCredentials(options),
    temperature: options.temperature,
    reasoning_effort: options.reasoningEffort,
    max_context_tokens: options.maxContextTokens,
    llm_timeout: options.llmTimeout,
    filter_thinking: options.lmstudioFilterThinking ?? true,
    tools: toolNames,
    thread_id: options.threadId,
    conversation_id: options.conversationId,
    recursion_limit: options.recursionLimit,
    enable_todos: options.enableTodos ?? false,
    tavily_api_key: localStorage.getItem('tavilyApiKey') || undefined,
  }

  // Add language if provided (signals backend to generate default prompt)
  if (language) {
    agentBody.language = language
  }

  // Add additional system prompt (persistent behavioral instructions)
  if (options.additionalSystemPrompt) {
    agentBody.additional_system_prompt = options.additionalSystemPrompt
  }

  if (options.attachments?.length) {
    agentBody.attachments = options.attachments
    agentBody.attachment_char_limit = options.attachmentCharLimit
  }

  // RPC loop: stream → if client_tool_call → execute Office.js → continue → repeat
  await runToolLoop({
    initialUrl: `${backendUrl}/api/agent`,
    initialBody: agentBody,
    continueUrl: `${backendUrl}/api/agent/continue`,
    buildContinueBody: (sessionId, toolResults): AgentContinueRequestBody => ({
      session_id: sessionId,
      tool_results: toolResults,
      provider: agentBody.provider,
      model: agentBody.model,
      credentials: agentBody.credentials,
      temperature: agentBody.temperature,
      reasoning_effort: agentBody.reasoning_effort,
      max_context_tokens: agentBody.max_context_tokens,
      llm_timeout: agentBody.llm_timeout,
      filter_thinking: agentBody.filter_thinking,
      recursion_limit: agentBody.recursion_limit,
      enable_todos: agentBody.enable_todos,
      tavily_api_key: agentBody.tavily_api_key,
      tools: agentBody.tools,
    }),
    sseCallbacks: {
      onText: options.onStream,
      onToolCall: options.onToolCall,
      onCost: options.onCost,
      onTurn: options.onTurn,
    },
    errorIssue: options.errorIssue,
    loading: options.loading,
    abortSignal: options.abortSignal,
    logLabel: 'agent',
  })
}

export async function fetchContextStats(conversationId: string): Promise<{ chars: number; tokens: number }> {
  const resp = await fetch(`${getBackendUrl()}/api/context-stats/${conversationId}`)
  if (!resp.ok) throw new Error(`Context stats failed: ${resp.status}`)
  return resp.json()
}

// ---------------------------------------------------------------------------
// MultiAgent streaming with client-side Word tool execution loop
// ---------------------------------------------------------------------------

function buildExpertConfig(expert: MultiAgentExpertConfig): any {
  return {
    provider: expert.provider,
    model: getModelName(expert),
    credentials: buildCredentials(expert),
    temperature: expert.temperature,
    reasoning_effort: expert.reasoningEffort,
    max_context_tokens: expert.maxContextTokens,
  }
}

interface MultiAgentRequestBody {
  messages: BackendMessage[]
  mode: 'parallel' | 'collaborative'
  max_rounds: number
  expert_full_history?: boolean
  use_expert_parallelization?: boolean
  conversation_id?: string
  experts: any[]
  overseer: any
  synthesizer?: any
  tools: string[]
  recursion_limit: number
  llm_timeout: number
  language?: string
  additional_system_prompt?: string
  attachments?: FileAttachment[]
  attachment_char_limit?: number
  tavily_api_key?: string
}

interface MultiAgentContinueRequestBody {
  session_id: string
  tool_results: { call_id: string; name: string; result: string }[]
}

export async function streamMultiAgentFromBackend(options: MultiAgentOptions): Promise<void> {
  const backendUrl = getBackendUrl()

  // Build expert configurations
  const expertConfigs = options.experts.map(buildExpertConfig)
  const overseerConfig = buildExpertConfig(options.overseer)
  const synthesizerConfig = options.synthesizer ? buildExpertConfig(options.synthesizer) : null

  // Map frontend camelCase tool names to backend snake_case; MCP names are
  // already in backend format and are concatenated unmapped.
  const tools = (options.tools ?? []).map(toBackendName).concat(options.mcpTools ?? [])

  // Build the initial multiagent request
  const multiAgentBody: MultiAgentRequestBody = {
    messages: convertMessages(options.messages),
    mode: options.mode,
    max_rounds: options.maxRounds,
    expert_full_history: options.expertFullHistory ?? false,
    use_expert_parallelization: options.useExpertParallelization ?? true,
    experts: expertConfigs,
    overseer: overseerConfig,
    synthesizer: synthesizerConfig,
    tools,
    recursion_limit: options.recursionLimit,
    llm_timeout: options.llmTimeout,
    language: options.language,
    conversation_id: options.conversationId,
    tavily_api_key: localStorage.getItem('tavilyApiKey') || undefined,
  }

  // Add additional system prompt (persistent behavioral instructions)
  if (options.additionalSystemPrompt) {
    multiAgentBody.additional_system_prompt = options.additionalSystemPrompt
  }

  if (options.attachments?.length) {
    multiAgentBody.attachments = options.attachments
    multiAgentBody.attachment_char_limit = options.attachmentCharLimit
  }

  // RPC loop: stream → if client_tool_call → execute Office.js → continue → repeat
  await runToolLoop({
    initialUrl: `${backendUrl}/api/multiagent`,
    initialBody: multiAgentBody,
    continueUrl: `${backendUrl}/api/multiagent/continue`,
    buildContinueBody: (sessionId, toolResults): MultiAgentContinueRequestBody => ({
      session_id: sessionId,
      tool_results: toolResults,
    }),
    sseCallbacks: {
      onText: (fullContent: string, speaker?: string) => {
        console.error('[MultiAgent] Unexpected text event received - multiagent should only emit message events')
        options.onStream(fullContent, speaker)
      },
      onMessage: (content: string, speaker?: string, round?: number, cost?: CostInfo) => {
        options.onMessage?.(content, speaker, round, cost)
      },
      onToolCall: (name: string, args: any, speaker?: string) => {
        options.onToolCall?.(name, args, speaker)
      },
      onOverseerDecision: (decision: string, cost?: CostInfo) => {
        options.onOverseerDecision?.(decision, cost)
      },
      onCost: options.onCost,
      onTurn: options.onTurn,
    },
    onToolResult: options.onToolResult,
    errorIssue: options.errorIssue,
    loading: options.loading,
    abortSignal: options.abortSignal,
    logLabel: 'multiagent',
  })
}

// ---------------------------------------------------------------------------
// Thread CRUD (GUI display history, stored in backend SQLite)
// ---------------------------------------------------------------------------

import type { BotMetadata } from './types'

export interface SerializedMessage {
  role: 'user' | 'assistant' | 'system' | 'tool_call'
  content: string
  timestamp: number
  metadata?: BotMetadata
  toolName?: string
  attachments?: { id: string; filename: string; available?: boolean }[]
  cost?: CostInfo // Response cost, shown on the last bubble; persisted across reloads
  turn?: number // Backend ConversationStore turn (user messages only) — authoritative for edit/fork/retry
}

export interface BackendThread {
  id: string
  title: string
  messages: SerializedMessage[]
  mode: string
  provider: string
  model: string
  messageCount: number
  createdAt: string
  updatedAt: string
}

export async function fetchThreadList(limit: number = 50): Promise<BackendThread[]> {
  const backendUrl = getBackendUrl()
  const response = await fetch(`${backendUrl}/api/threads?limit=${limit}`)
  if (!response.ok) {
    throw new Error(`Failed to list threads: ${response.status}`)
  }
  const data = await response.json()
  return data.threads ?? []
}

export async function fetchThread(threadId: string): Promise<BackendThread | null> {
  const backendUrl = getBackendUrl()
  const response = await fetch(`${backendUrl}/api/threads/${encodeURIComponent(threadId)}`)
  if (!response.ok) {
    throw new Error(`Failed to get thread: ${response.status}`)
  }
  const data = await response.json()
  return data.thread ?? null
}

export async function saveThreadToBackend(thread: BackendThread): Promise<void> {
  const backendUrl = getBackendUrl()
  const response = await fetch(`${backendUrl}/api/threads`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(thread),
  })
  if (!response.ok) {
    const errorText = await response.text()
    throw new Error(`Failed to save thread: ${response.status} ${errorText.substring(0, 200)}`)
  }
}

export async function deleteThreadFromBackend(threadId: string): Promise<boolean> {
  const backendUrl = getBackendUrl()
  const response = await fetch(`${backendUrl}/api/threads/${encodeURIComponent(threadId)}`, {
    method: 'DELETE',
  })
  if (!response.ok) {
    throw new Error(`Failed to delete thread: ${response.status}`)
  }
  const data = await response.json()
  return data.deleted ?? false
}

// ---------------------------------------------------------------------------
// Conversation edit / fork
// ---------------------------------------------------------------------------

export async function editConversationMessage(
  conversationId: string,
  turn: number,
  newContent: string,
  attachments?: { id: string; filename: string }[],
  attachmentCharLimit?: number,
): Promise<void> {
  const backendUrl = getBackendUrl()
  const response = await fetch(`${backendUrl}/api/conversation/edit`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      conversation_id: conversationId,
      turn,
      new_content: newContent,
      attachments,
      attachment_char_limit: attachmentCharLimit,
    }),
  })
  if (!response.ok) {
    const errorText = await response.text()
    throw new Error(`Failed to edit message: ${response.status} ${errorText.substring(0, 200)}`)
  }
}

export async function truncateConversation(conversationId: string, fromTurn: number): Promise<void> {
  const backendUrl = getBackendUrl()
  const response = await fetch(`${backendUrl}/api/conversation/truncate`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ conversation_id: conversationId, from_turn: fromTurn }),
  })
  if (!response.ok) {
    const errorText = await response.text()
    throw new Error(`Failed to truncate conversation: ${response.status} ${errorText.substring(0, 200)}`)
  }
}

export async function forkConversation(
  sourceConversationId: string,
  targetConversationId: string,
  upToTurn: number,
): Promise<void> {
  const backendUrl = getBackendUrl()
  const response = await fetch(`${backendUrl}/api/conversation/fork`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      source_conversation_id: sourceConversationId,
      target_conversation_id: targetConversationId,
      up_to_turn: upToTurn,
    }),
  })
  if (!response.ok) {
    const errorText = await response.text()
    throw new Error(`Failed to fork conversation: ${response.status} ${errorText.substring(0, 200)}`)
  }
}

// Profile path / browse helpers now live in api/profile.ts.

// ---------------------------------------------------------------------------
// MCP Server Management
// ---------------------------------------------------------------------------

export interface McpToolInfo {
  name: string // Full name: mcp_<server>_<tool>
  original_name: string // Original MCP tool name
  description: string
}

export interface McpServerInfo {
  id: string
  name: string
  command: string
  args: string[]
  env: Record<string, string>
  auto_connect: boolean
  status: 'connected' | 'disconnected'
  tool_prefix: string // 'mcp_<sanitized server name>_' — owns this server's tool names
  last_error: string | null // why the last connect attempt failed, if it did
  tools: McpToolInfo[]
}

/** Extract the backend's `detail` message from an error response body. */
async function mcpErrorText(response: Response): Promise<string> {
  const text = await response.text()
  try {
    const parsed = JSON.parse(text)
    if (typeof parsed?.detail === 'string') return parsed.detail
  } catch {
    // not JSON — fall through to the raw body
  }
  return text.substring(0, 300)
}

export async function fetchMcpServers(): Promise<McpServerInfo[]> {
  const backendUrl = getBackendUrl()
  const response = await fetch(`${backendUrl}/api/mcp/servers`)
  if (!response.ok) throw new Error(`Failed to list MCP servers: ${response.status}`)
  const data = await response.json()
  return data.servers ?? []
}

export async function addMcpServer(config: {
  name: string
  command: string
  args: string[]
  env: Record<string, string>
}): Promise<McpServerInfo> {
  const backendUrl = getBackendUrl()
  const response = await fetch(`${backendUrl}/api/mcp/servers`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(config),
  })
  if (!response.ok) {
    throw new Error(`Failed to add MCP server: ${await mcpErrorText(response)}`)
  }
  const data = await response.json()
  return data.server
}

/** Deletes a server and returns its tool-name prefix, so the caller can drop
 *  the server's tools from the enabled set — including tools of a server that
 *  is currently disconnected and therefore reports no tool list. */
export async function deleteMcpServer(serverId: string): Promise<string> {
  const backendUrl = getBackendUrl()
  const response = await fetch(`${backendUrl}/api/mcp/servers/${encodeURIComponent(serverId)}`, {
    method: 'DELETE',
  })
  if (!response.ok) {
    throw new Error(`Failed to delete MCP server: ${await mcpErrorText(response)}`)
  }
  const data = await response.json()
  return data.tool_prefix ?? ''
}

export async function connectMcpServer(serverId: string): Promise<McpToolInfo[]> {
  const backendUrl = getBackendUrl()
  const response = await fetch(`${backendUrl}/api/mcp/servers/${encodeURIComponent(serverId)}/connect`, {
    method: 'POST',
  })
  if (!response.ok) {
    throw new Error(`Failed to connect MCP server: ${await mcpErrorText(response)}`)
  }
  const data = await response.json()
  return data.tools ?? []
}

export async function disconnectMcpServer(serverId: string): Promise<void> {
  const backendUrl = getBackendUrl()
  const response = await fetch(`${backendUrl}/api/mcp/servers/${encodeURIComponent(serverId)}/disconnect`, {
    method: 'POST',
  })
  if (!response.ok) {
    throw new Error(`Failed to disconnect MCP server: ${await mcpErrorText(response)}`)
  }
}
