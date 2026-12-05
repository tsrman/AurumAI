"""Who may read a conversation: its owner, and those it is shared with.

Computed on every request and never carried in a token, so a revoked share or a left group
takes effect at once. A share only ever lets someone read; writing stays with the owner.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import TypeVar
from uuid import UUID

from sqlalchemy import ColumnElement, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.auth import UserInfo
from src.core.authorization_dependencies import authorization_subject
from src.core.authorization_types import AuthorizationSubject
from src.core.capability_catalog import Capability
from src.models.conversation import Conversation
from src.models.conversation_share import ConversationShare
from src.models.data_identity import ConversationIdentity
from src.models.user_group import UserGroup
from src.services.authorization import authorization_service


T = TypeVar("T")


class ConversationRole(StrEnum):
    OWNER = "owner"
    VIEWER = "viewer"


@dataclass(frozen=True, slots=True)
class ConversationAccess:
    conversation: Conversation
    role: ConversationRole


def shared_with(subject: AuthorizationSubject) -> ColumnElement[bool]:
    """The shares that name this person, directly or through a group."""
    groups = select(UserGroup.group_id).where(UserGroup.user_id == subject.user_id)
    return (ConversationShare.org_id == subject.org_id) & or_(
        ConversationShare.user_id == subject.user_id, ConversationShare.group_id.in_(groups)
    )


class ConversationAccessService:
    async def resolve(
        self, session: AsyncSession, user: UserInfo, conversation_id: UUID
    ) -> ConversationAccess | None:
        """The caller's role, or None. What an owner may do with a deleted conversation is
        the route's business; for anyone else a deleted or archived one does not exist."""
        subject = authorization_subject(user)
        conversation = await session.scalar(
            select(Conversation).where(
                Conversation.org_id == subject.org_id, Conversation.id == conversation_id
            )
        )
        if conversation is None:
            return None
        if conversation.user_id == subject.user_id:
            return ConversationAccess(conversation, ConversationRole.OWNER)
        if await self.may_view(session, user, conversation):
            return ConversationAccess(conversation, ConversationRole.VIEWER)
        return None

    async def owner_to_read(self, session: AsyncSession, user: UserInfo, conversation_id: UUID) -> UUID:
        """Whose rows a read of this conversation returns: for a viewer the owner's. Anyone
        else stays the caller, for whom the owner filters find nothing. Only for reads."""
        access = await self.resolve(session, user, conversation_id)
        return access.conversation.user_id if access else authorization_subject(user).user_id

    async def read(
        self,
        session: AsyncSession,
        user: UserInfo,
        conversation_id: UUID,
        load: Callable[..., Awaitable[T]],
        missing: type[Exception],
    ) -> T:
        """Runs an owner-filtered read as the caller and, if that finds nothing, once more
        for the owner of a conversation shared with them. The owner's path is the first
        call alone. Only for reads."""
        try:
            return await load()
        except missing:
            access = await self.resolve(session, user, conversation_id)
            if access is None or access.role is not ConversationRole.VIEWER:
                raise
            return await load(owner_id=access.conversation.user_id)

    async def may_view(self, session: AsyncSession, user: UserInfo, conversation: Conversation) -> bool:
        """For someone who is not the owner."""
        # A runner's or sandbox's token carries a person's identity. Following their shares
        # with it would let a tool read everything ever shared with them.
        if user.raw_claims.get("type") == "session":
            return False
        subject = authorization_subject(user)
        if conversation.org_id != subject.org_id or conversation.status == "deleted":
            return False
        found = await session.scalar(
            select(ConversationShare.id)
            .join(
                ConversationIdentity,
                (ConversationIdentity.org_id == ConversationShare.org_id)
                & (ConversationIdentity.id == ConversationShare.conversation_id),
            )
            .where(
                shared_with(subject),
                ConversationShare.conversation_id == conversation.id,
                ConversationIdentity.lifecycle == "active",
            )
            .limit(1)
        )
        return found is not None and await authorization_service.has_capability(
            session, subject, Capability.CHAT_SEND
        )


conversation_access = ConversationAccessService()
