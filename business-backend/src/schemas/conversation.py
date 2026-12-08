from typing import Annotated, Optional, List, Any, Literal
from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from src.models.conversation import SERVER_EXTRA_KEYS


def _callers_keys_only(metadata: dict[str, Any]) -> dict[str, Any]:
    reserved = sorted(set(metadata) & set(SERVER_EXTRA_KEYS))
    if reserved:
        raise ValueError(f"metadata keys set by the platform: {', '.join(reserved)}")
    return metadata


ClientMetadata = Annotated[dict[str, Any], AfterValidator(_callers_keys_only)]


class ConversationCreate(BaseModel):
    title: Optional[str] = "New conversation"
    model: str
    system_prompt: Optional[str] = None
    metadata: Optional[ClientMetadata] = Field(default_factory=dict)


class ConversationUpdate(BaseModel):
    # A field this route does not change is refused, not silently ignored. In particular
    # `status`: deleting has its own route, which also cancels the active turn.
    model_config = ConfigDict(extra="forbid")

    title: Optional[str] = None
    system_prompt: Optional[str] = None
    # Replaces the caller's own metadata; the platform's keys stay.
    metadata: Optional[ClientMetadata] = None
    # None (explicitly sent, distinguished from "field omitted" via
    # exclude_unset=True in the router) clears the override and falls back to
    # the organization default.
    temperature: Optional[float] = Field(default=None, ge=0, le=2)


class ConversationSpace(BaseModel):
    """The team space a conversation is in, for its owner and the members of that space."""

    id: str
    name: str


class ConversationResponse(BaseModel):
    id: str
    title: Optional[str]
    model: str
    status: str
    lastMessageAt: Optional[str]
    createdAt: str
    messageCount: int = 0
    # Always the resolved value (conversation override, else organization
    # default, else the platform default) — never null, so the runner and UI
    # never need to know about the cascade.
    temperature: float = 0.7
    # The agent the conversation runs on, so the composer keeps it chosen:
    # "hermes" once a Hermes Agent session was opened for it.
    agent: Optional[Literal["hermes"]] = None
    # The administrator's agent the conversation last ran on (None for plain chat).
    agentDefinitionId: Optional[str] = None
    # The user's folder the conversation is filed in.
    folderId: Optional[str] = None
    # Whether the owner shares it with anyone; always false for everybody else.
    shared: bool = False
    space: Optional[ConversationSpace] = None


class AttachedFile(BaseModel):
    fileId: str
    name: str
    contentType: str
    sizeBytes: int


class SharedPreview(BaseModel):
    previewId: str
    port: int


class PersonName(BaseModel):
    id: str
    name: str


class MessageResponse(BaseModel):
    id: str
    role: str
    content: Optional[str]
    model: Optional[str]
    toolCalls: Optional[List[Any]]
    # Keyed by tool_calls[].call_id — see conversation-runner's
    # ConversationWorkflow, which builds this alongside tool_calls before
    # calling persist_assistant_message.
    toolResults: Optional[dict[str, Any]] = None
    createdAt: str
    faithfulnessScore: Optional[float] = None
    faithfulnessReason: Optional[str] = None
    turnId: Optional[str] = None
    sourceIds: List[str] = Field(default_factory=list)
    unsupportedSourceIds: List[str] = Field(default_factory=list)
    # Images this assistant turn generated, verified against the turn.
    imageIds: List[str] = Field(default_factory=list)
    # Files the answer's agent attached: {fileId, name, contentType, sizeBytes}.
    files: List[AttachedFile] = Field(default_factory=list)
    # Apps the answer's Hermes Agent shared from its sandbox: {previewId, port}.
    previews: List[SharedPreview] = Field(default_factory=list)
    # The reason a failed turn ended with: shown, never sent back to a model.
    failed: bool = False
    # Who wrote a user message. Set where a conversation is read.
    author: Optional[PersonName] = None
