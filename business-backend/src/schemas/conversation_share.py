from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from src.schemas.conversation import ConversationResponse, PersonName


class ShareRecipients(BaseModel):
    """Everyone the conversation is to be shared with; whoever is left out loses access."""

    model_config = ConfigDict(extra="forbid")

    # Who may read.
    userIds: list[UUID] = []
    groupIds: list[UUID] = []
    # Who may also send turns. A person or group is named in one of the two lists.
    participantUserIds: list[UUID] = []
    participantGroupIds: list[UUID] = []


class SharedUser(BaseModel):
    id: str
    name: str
    email: str


class SharedGroup(BaseModel):
    id: str
    name: str


class ShareResponse(BaseModel):
    id: str
    role: Literal["viewer", "participant"]
    user: Optional[SharedUser] = None
    group: Optional[SharedGroup] = None
    createdAt: str


class AdminShareResponse(ShareResponse):
    conversationId: str
    owner: SharedUser


class ShareRecipientMatches(BaseModel):
    users: list[SharedUser]
    groups: list[SharedGroup]


class SharedConversationResponse(ConversationResponse):
    """A conversation as someone it is shared with sees it."""

    access: Literal["viewer", "participant"] = "viewer"
    owner: PersonName


class CopyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # By default the source's title, marked as a copy.
    title: Optional[str] = Field(default=None, min_length=1, max_length=500)


class CopiedConversationResponse(ConversationResponse):
    copiedFrom: str
    # The source's model, when the caller may not use it and the copy got the default.
    replacedModel: Optional[str] = None
