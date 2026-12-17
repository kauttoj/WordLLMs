from typing import Any, Literal
from pydantic import BaseModel, Field

from langchain_core.messages import (
    BaseMessage,
    HumanMessage,
    AIMessage,
    SystemMessage,
)

class Attachment(BaseModel):
    """A reference to a previously-uploaded attachment (see POST /api/attachments)."""
    id: str
    filename: str


class AttachmentFile(BaseModel):
    """A raw file to upload. Base64 crosses the wire exactly once, here."""
    filename: str
    data: str  # base64-encoded file content


class AttachmentUploadRequest(BaseModel):
    """POST /api/attachments body."""
    conversation_id: str
    files: list[AttachmentFile]


class Message(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str | list[dict[str, Any]]  # str for text, list for multimodal (images)


ProviderName = Literal[
    "openai", "azure", "gemini", "groq", "ollama", "lmstudio", "anthropic", "togetherai"
]


def to_langchain_messages(messages: list[Message]) -> list[BaseMessage]:
    """Convert API Message schema objects to LangChain BaseMessage objects."""
    converted: list[BaseMessage] = []

    for msg in messages:
        if msg.role == "user":
            converted.append(HumanMessage(content=msg.content))

        elif msg.role == "assistant":
            converted.append(AIMessage(content=msg.content))

        elif msg.role == "system":
            converted.append(SystemMessage(content=msg.content))

        else:
            raise ValueError(f"Unsupported message role: {msg.role}")

    return converted


class ChatRequest(BaseModel):
    messages: list[Message]
    provider: ProviderName
    model: str
    credentials: dict[str, Any]
    temperature: float = Field(default=1.0, ge=0, le=2)
    reasoning_effort: str = "medium"
    max_context_tokens: int = Field(default=128000, ge=4000)
    llm_timeout: int = Field(default=90, ge=5)  # Seconds per LLM API call
    filter_thinking: bool = Field(default=True)
    language: str | None = None  # If provided, backend generates default system prompt
    additional_system_prompt: str | None = None  # Appended to system prompt as behavioral instructions
    conversation_id: str | None = None  # Enables unified cross-mode conversation history
    attachments: list[Attachment] = Field(default_factory=list)
    attachment_char_limit: int = Field(default=100000, ge=500)  # Per-file char limit
    document_content: str | None = None  # Current Word document text (chat mode "Include document"); refreshed every turn, never persisted


class AgentRequest(BaseModel):
    messages: list[Message]
    provider: ProviderName
    model: str
    credentials: dict[str, Any]
    tools: list[str] = Field(default_factory=list)
    thread_id: str | None = None
    conversation_id: str | None = None  # Enables unified cross-mode conversation history
    recursion_limit: int = Field(default=120, ge=1)
    temperature: float = Field(default=1.0, ge=0, le=2)
    reasoning_effort: str = "medium"
    max_context_tokens: int = Field(default=128000, ge=4000)
    llm_timeout: int = Field(default=90, ge=5)  # Seconds per LLM API call
    filter_thinking: bool = Field(default=True)
    language: str | None = None  # If provided, backend generates default system prompt
    additional_system_prompt: str | None = None  # Appended to system prompt as behavioral instructions
    attachments: list[Attachment] = Field(default_factory=list)
    attachment_char_limit: int = Field(default=100000, ge=500)  # Per-file char limit
    tavily_api_key: str | None = None  # API key for Tavily web search (cross-provider)
    enable_todos: bool = False  # Opt-in TodoWrite capability (single agent mode only)


class ClientToolResult(BaseModel):
    call_id: str
    name: str
    result: str


class AgentContinueRequest(BaseModel):
    session_id: str
    tool_results: list[ClientToolResult]
    provider: ProviderName
    model: str
    credentials: dict[str, Any]
    temperature: float = Field(default=1, ge=0, le=2)
    reasoning_effort: str = "medium"
    max_context_tokens: int = Field(default=128000, ge=4000)
    llm_timeout: int = Field(default=90, ge=5)  # Seconds per LLM API call
    filter_thinking: bool = Field(default=True)
    recursion_limit: int = Field(default=120, ge=1)
    tavily_api_key: str | None = None
    tools: list[str] = Field(default_factory=list)
    enable_todos: bool = False  # Opt-in TodoWrite capability (single agent mode only)


class MultiAgentExpertConfig(BaseModel):
    """Configuration for one expert model."""
    provider: ProviderName
    model: str
    credentials: dict[str, Any]
    temperature: float = Field(default=1, ge=0, le=2)
    reasoning_effort: str = "medium"
    max_context_tokens: int = Field(default=128000, ge=4000)


class MultiAgentRequest(BaseModel):
    """Request for multiagent processing."""
    messages: list[Message]
    mode: Literal["parallel", "collaborative"]
    max_rounds: int = Field(default=3, ge=1, le=50)
    expert_full_history: bool = Field(default=False)  # Give experts cross-turn conversation history
    use_expert_parallelization: bool = Field(default=True)  # True = async parallel, False = sequential LangGraph
    conversation_id: str | None = None  # Enables unified cross-mode conversation history

    experts: list[MultiAgentExpertConfig] = Field(min_length=2, max_length=4)
    overseer: MultiAgentExpertConfig
    synthesizer: MultiAgentExpertConfig | None = None  # If None, use overseer

    tools: list[str] = Field(default_factory=list)

    recursion_limit: int = Field(default=120, ge=1)
    llm_timeout: int = Field(default=90, ge=5)  # Seconds per LLM API call
    language: str | None = None  # If provided, used for system prompt language
    additional_system_prompt: str | None = None  # Appended to system prompt as behavioral instructions
    attachments: list[Attachment] = Field(default_factory=list)
    attachment_char_limit: int = Field(default=100000, ge=500)  # Per-file char limit
    tavily_api_key: str | None = None


class MultiAgentContinueRequest(BaseModel):
    """Resume multiagent after client tool execution."""
    session_id: str
    tool_results: list[ClientToolResult]


# --- Thread & History Path Models ---

class SerializedMessage(BaseModel):
    """A single message in a thread's display history."""
    role: Literal["user", "assistant", "system", "tool_call"]
    content: str
    timestamp: float
    metadata: dict[str, Any] | None = None
    toolName: str | None = None
    attachments: list[dict[str, Any]] | None = None  # [{"id": ..., "filename": ...}]; "available" added on read
    cost: dict[str, Any] | None = None  # Response API cost footer, persisted across reloads
    turn: int | None = None  # Backend ConversationStore turn (user messages), authoritative for edit/fork/retry


class ThreadSaveRequest(BaseModel):
    """Save or update a GUI display thread."""
    id: str
    title: str
    messages: list[SerializedMessage]
    mode: str
    provider: str | None = None
    model: str | None = None
    messageCount: int = 0
    createdAt: str | None = None
    updatedAt: str | None = None


class ProfilePathRequest(BaseModel):
    """Request to switch the active profile folder."""
    path: str


class EditMessageRequest(BaseModel):
    """Edit a user message in-place at a specific turn."""
    conversation_id: str
    turn: int = Field(ge=1)
    new_content: str
    attachments: list[Attachment] = Field(default_factory=list)
    attachment_char_limit: int = Field(default=100000, ge=500)


class TruncateRequest(BaseModel):
    """Truncate conversation entries from a given turn onward."""
    conversation_id: str
    from_turn: int = Field(ge=1)


class ForkRequest(BaseModel):
    """Fork conversation entries up to a given turn into a new conversation."""
    source_conversation_id: str
    target_conversation_id: str
    up_to_turn: int = Field(ge=1)


# --- MCP Server Models ---

class MCPServerAddRequest(BaseModel):
    """Add a new MCP server configuration."""
    name: str
    command: str
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)


class MCPServerUpdateRequest(BaseModel):
    """Update an existing MCP server configuration."""
    name: str | None = None
    command: str | None = None
    args: list[str] | None = None
    env: dict[str, str] | None = None
