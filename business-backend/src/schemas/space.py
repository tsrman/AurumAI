from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.schemas.conversation import ConversationResponse, PersonName
from src.schemas.conversation_share import SharedGroup, SharedUser

SpaceRole = Literal["manager", "participant", "viewer"]


class SpaceName(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)

    @field_validator("name")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("A space needs a name")
        return value


class SpaceMembers(BaseModel):
    """Everyone the space is for; whoever is left out leaves it. A group is never a manager."""

    model_config = ConfigDict(extra="forbid")

    managerUserIds: list[UUID] = []
    participantUserIds: list[UUID] = []
    participantGroupIds: list[UUID] = []
    viewerUserIds: list[UUID] = []
    viewerGroupIds: list[UUID] = []


class SpaceResponse(BaseModel):
    id: str
    name: str
    # The caller's role: the strongest one their own name and their groups give them.
    role: SpaceRole
    memberCount: int
    conversationCount: int
    createdAt: str


class SpaceMemberResponse(BaseModel):
    id: str
    role: SpaceRole
    user: Optional[SharedUser] = None
    group: Optional[SharedGroup] = None
    createdAt: str


class SpaceRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    spaceId: UUID


class SpaceConversationResponse(ConversationResponse):
    """A conversation of a space as a member sees it."""

    access: Literal["owner", "participant", "viewer"]
    owner: PersonName


class AdminSpaceResponse(BaseModel):
    """What an administrator sees of a space: sizes and creator, never a conversation."""

    id: str
    name: str
    creator: Optional[SharedUser]
    memberCount: int
    managerCount: int
    conversationCount: int
    createdAt: str


class NewManager(BaseModel):
    model_config = ConfigDict(extra="forbid")

    userId: UUID
