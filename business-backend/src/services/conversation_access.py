"""Who may read a conversation: its owner, and those it is shared with.

Computed on every request and never carried in a token, so a revoked share or a left group
takes effect at once. A viewer only reads. A participant also sends turns, and nothing more:
the conversation's settings, files and sharing stay with the owner.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import TypeVar
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import ColumnElement, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.auth import UserInfo
from src.core.authorization_dependencies import authorization_subject
from src.core.authorization_types import AuthorizationSubject
from src.core.capability_catalog import Capability
from src.models.conversation import Conversation
from src.models.conversation_share import ConversationShare
from src.models.data_identity import ConversationIdentity
from src.models.interaction import InteractionTurn
from src.models.space import SpaceConversation, SpaceMember
from src.models.user_group import UserGroup
from src.services.authorization import authorization_service


T = TypeVar("T")


class ConversationRole(StrEnum):
    OWNER = "owner"
    VIEWER = "viewer"
    PARTICIPANT = "participant"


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


def named_in_space(subject: AuthorizationSubject) -> ColumnElement[bool]:
    """The space memberships that name this person, directly or through a group."""
    groups = select(UserGroup.group_id).where(UserGroup.user_id == subject.user_id)
    return (SpaceMember.org_id == subject.org_id) & or_(
        SpaceMember.user_id == subject.user_id, SpaceMember.group_id.in_(groups)
    )


def in_my_spaces(subject: AuthorizationSubject) -> ColumnElement[bool]:
    """The conversations that are in a space this person belongs to."""
    return SpaceConversation.space_id.in_(select(SpaceMember.space_id).where(named_in_space(subject))) & (
        SpaceConversation.org_id == subject.org_id
    )


# A manager of a space writes in its conversations as a participant does, no more.
SPACE_ROLE = {"manager": "participant", "participant": "participant", "viewer": "viewer"}


class ConversationAccessService:
    async def session_participation(
        self, session: AsyncSession, subject: AuthorizationSubject, conversation_id: UUID
    ) -> UUID | None:
        """For a session token: None in the person's own conversation, the conversation's id
        where they take part in another's, and a refusal otherwise. Taking part lasts while
        the share and the capability do and the newest turn is theirs: the running one, or
        the one that just ended and may still be evaluated."""
        owner = await session.scalar(
            select(ConversationIdentity.user_id).where(
                ConversationIdentity.org_id == subject.org_id, ConversationIdentity.id == conversation_id
            )
        )
        # A conversation that does not exist is the fence's to refuse.
        if owner is None or owner == subject.user_id:
            return None
        share = await self._share_role(session, subject, conversation_id)
        newest_sender = await session.scalar(
            select(InteractionTurn.actor_id)
            .where(
                InteractionTurn.org_id == subject.org_id,
                InteractionTurn.conversation_id == conversation_id,
            )
            .order_by((InteractionTurn.status == "active").desc(), InteractionTurn.created_at.desc())
            .limit(1)
        )
        if (
            share != ConversationRole.PARTICIPANT
            or newest_sender != subject.user_id
            or not await authorization_service.has_capability(session, subject, Capability.CHAT_SEND)
        ):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
        return conversation_id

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
        role = await self.share_role(session, user, conversation)
        return ConversationAccess(conversation, role) if role is not None else None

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
            if access is None or access.role is ConversationRole.OWNER:
                raise
            return await load(owner_id=access.conversation.user_id)

    async def may_send(self, session: AsyncSession, subject: AuthorizationSubject, conversation: Conversation) -> bool:
        """Whether this person may start a turn in the conversation: its owner, or someone
        a share makes a participant. Checked where the turn is started, in its transaction."""
        if conversation.user_id == subject.user_id:
            return True
        if conversation.org_id != subject.org_id or conversation.status == "deleted":
            return False
        return await self._share_role(
            session, subject, conversation.id
        ) is ConversationRole.PARTICIPANT and await authorization_service.has_capability(
            session, subject, Capability.CHAT_SEND
        )

    async def participates(self, session: AsyncSession, subject: AuthorizationSubject, conversation_id: UUID) -> bool:
        """Whether a share makes this person a participant right now (the capability to
        send is checked by the caller)."""
        return await self._share_role(session, subject, conversation_id) is ConversationRole.PARTICIPANT

    async def may_view(self, session: AsyncSession, user: UserInfo, conversation: Conversation) -> bool:
        """For someone who is not the owner."""
        return await self.share_role(session, user, conversation) is not None

    async def share_role(
        self, session: AsyncSession, user: UserInfo, conversation: Conversation
    ) -> ConversationRole | None:
        """The one answer to what a share lets this person do, for someone who is not the
        owner: participant if any share naming them, directly or through a group, says so,
        else viewer, else None."""
        # A runner's or sandbox's token carries a person's identity. Following their shares
        # with it would let a tool read everything ever shared with them.
        if user.raw_claims.get("type") == "session":
            # Except the one conversation its runner takes part in (see session_participation).
            return ConversationRole.PARTICIPANT if user.participant_in == conversation.id else None
        subject = authorization_subject(user)
        if conversation.org_id != subject.org_id or conversation.status == "deleted":
            return None
        role = await self._share_role(session, subject, conversation.id)
        if role is None or not await authorization_service.has_capability(session, subject, Capability.CHAT_SEND):
            return None
        return role

    async def roles_of(
        self, session: AsyncSession, subject: AuthorizationSubject, conversation_ids: list[UUID]
    ) -> dict[UUID, ConversationRole]:
        """What shares let this person do in each of these conversations."""
        rows = await session.execute(
            select(ConversationShare.conversation_id, ConversationShare.role).where(
                shared_with(subject), ConversationShare.conversation_id.in_(conversation_ids)
            )
        )
        placed = await session.execute(
            select(SpaceConversation.conversation_id, SpaceMember.role)
            .join(SpaceMember, (SpaceMember.org_id == SpaceConversation.org_id) & (SpaceMember.space_id == SpaceConversation.space_id))
            .where(named_in_space(subject), SpaceConversation.conversation_id.in_(conversation_ids))
        )
        found: dict[UUID, ConversationRole] = {}
        for conversation_id, role in [*rows, *((c, SPACE_ROLE[r]) for c, r in placed)]:
            if role == "participant" or conversation_id not in found:
                found[conversation_id] = ConversationRole(role)
        return found

    async def _share_role(
        self, session: AsyncSession, subject: AuthorizationSubject, conversation_id: UUID
    ) -> ConversationRole | None:
        active = (
            (ConversationIdentity.org_id == subject.org_id)
            & (ConversationIdentity.id == conversation_id)
            & (ConversationIdentity.lifecycle == "active")
        )
        roles = set(
            await session.scalars(
                select(ConversationShare.role)
                .join(
                    ConversationIdentity,
                    (ConversationIdentity.org_id == ConversationShare.org_id)
                    & (ConversationIdentity.id == ConversationShare.conversation_id),
                )
                .where(shared_with(subject), ConversationShare.conversation_id == conversation_id, active)
            )
        )
        in_spaces = await session.scalars(
            select(SpaceMember.role)
            .join(
                SpaceConversation,
                (SpaceConversation.org_id == SpaceMember.org_id) & (SpaceConversation.space_id == SpaceMember.space_id),
            )
            .join(
                ConversationIdentity,
                (ConversationIdentity.org_id == SpaceConversation.org_id)
                & (ConversationIdentity.id == SpaceConversation.conversation_id),
            )
            .where(named_in_space(subject), SpaceConversation.conversation_id == conversation_id, active)
        )
        roles |= {SPACE_ROLE[role] for role in in_spaces}
        if "participant" in roles:
            return ConversationRole.PARTICIPANT
        return ConversationRole.VIEWER if roles else None


conversation_access = ConversationAccessService()
