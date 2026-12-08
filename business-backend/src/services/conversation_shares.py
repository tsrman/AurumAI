"""The owner's side of sharing: who is named, and the audit of every change."""

import uuid
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.authorization_types import AuthorizationSubject
from src.core.capability_catalog import Capability
from src.models.authorization_audit_event import AuthorizationAuditEvent
from src.models.conversation import Conversation
from src.models.conversation_share import ConversationShare
from src.models.group import Group
from src.models.space import SpaceConversation, SpaceMember
from src.models.user import User
from src.services.authorization import authorization_service

MAX_RECIPIENTS = 50
MAX_MATCHES = 20

Recipient = tuple[str, UUID]
"""("user" | "group", id)"""

ShareRow = tuple[ConversationShare, User | None, Group | None]


class ShareError(Exception):
    status = 422
    code = "share_invalid"
    message = "The sharing change is not allowed"


class ShareNotFound(ShareError):
    status = 404
    code = "share_not_found"
    message = "Share not found"


class ShareRecipientNotFound(ShareError):
    status = 404
    code = "share_recipient_not_found"
    message = "A recipient is not a user or group of this organization"


class ShareWithOwner(ShareError):
    code = "share_with_owner"
    message = "A conversation is not shared with its owner"


class ShareLimit(ShareError):
    code = "share_limit"
    message = f"A conversation is shared with at most {MAX_RECIPIENTS} users and groups"


class ShareRoleConflict(ShareError):
    code = "share_role_conflict"
    message = "A user or group has one role in a conversation"


class ShareParticipantHermes(ShareError):
    code = "share_participant_hermes"
    message = "A Hermes Agent conversation is shared for reading only"


class ShareNotAllowed(ShareError):
    status = 403
    code = "share_not_allowed"
    message = "Missing capability: conversations.share"


def _recipient(share: ConversationShare) -> Recipient:
    if share.user_id is not None:
        return "user", share.user_id
    assert share.group_id is not None
    return "group", share.group_id


def record_change(
    session: AsyncSession,
    actor: AuthorizationSubject,
    conversation_id: UUID,
    action: str,
    shares: list[ConversationShare],
) -> None:
    state = [
        {"principal_type": kind, "principal_id": str(principal), "role": share.role}
        for share in shares
        for kind, principal in [_recipient(share)]
    ]
    created = action == "share.create"
    session.add(
        AuthorizationAuditEvent(
            org_id=actor.org_id,
            actor_id=actor.user_id,
            action=action,
            resource_type="conversation",
            resource_id=str(conversation_id),
            before_state=[] if created else state,
            after_state=state if created else [],
            correlation_id=uuid.uuid4().hex,
        )
    )


def record_role_change(
    session: AsyncSession,
    actor: AuthorizationSubject,
    conversation_id: UUID,
    shares: list[ConversationShare],
    before: list[str],
) -> None:
    """Shares whose role changed: the state before and after, recipient by recipient."""

    def state(roles: list[str]) -> list[dict[str, str]]:
        return [
            {"principal_type": kind, "principal_id": str(principal), "role": role}
            for share, role in zip(shares, roles, strict=True)
            for kind, principal in [_recipient(share)]
        ]

    session.add(
        AuthorizationAuditEvent(
            org_id=actor.org_id,
            actor_id=actor.user_id,
            action="share.role",
            resource_type="conversation",
            resource_id=str(conversation_id),
            before_state=state(before),
            after_state=state([share.role for share in shares]),
            correlation_id=uuid.uuid4().hex,
        )
    )


def _like(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


class ConversationShareService:
    async def search_recipients(
        self, session: AsyncSession, actor: AuthorizationSubject, needle: str
    ) -> tuple[list[User], list[Group]]:
        """At most MAX_MATCHES in all, so the search is not a download of the directory.
        Groups take up to half, and whatever people do not fill."""
        pattern = _like(needle)
        groups = list(
            await session.scalars(
                select(Group)
                .where(Group.org_id == actor.org_id, Group.name.ilike(pattern, escape="\\"))
                .order_by(func.lower(Group.name), Group.id)
                .limit(MAX_MATCHES)
            )
        )
        users = list(
            await session.scalars(
                select(User)
                .where(
                    User.org_id == actor.org_id,
                    User.id != actor.user_id,
                    User.status == "active",
                    or_(User.email.ilike(pattern, escape="\\"), User.full_name.ilike(pattern, escape="\\")),
                )
                .order_by(func.lower(func.coalesce(User.full_name, User.email)), User.id)
                .limit(MAX_MATCHES)
            )
        )
        shown = groups[: max(MAX_MATCHES // 2, MAX_MATCHES - len(users))]
        return users[: MAX_MATCHES - len(shown)], shown

    async def shared_among(self, session: AsyncSession, org: UUID, conversation_ids: Sequence[UUID]) -> set[UUID]:
        """Which of these conversations are shared with anyone."""
        if not conversation_ids:
            return set()
        found = await session.scalars(
            select(ConversationShare.conversation_id)
            .where(ConversationShare.org_id == org, ConversationShare.conversation_id.in_(conversation_ids))
            .distinct()
        )
        # In a space that has anyone besides the owner: those people read it.
        placed = await session.scalars(
            select(SpaceConversation.conversation_id)
            .join(Conversation, (Conversation.org_id == SpaceConversation.org_id) & (Conversation.id == SpaceConversation.conversation_id))
            .where(
                SpaceConversation.org_id == org,
                SpaceConversation.conversation_id.in_(conversation_ids),
                exists().where(
                    SpaceMember.org_id == SpaceConversation.org_id,
                    SpaceMember.space_id == SpaceConversation.space_id,
                    or_(SpaceMember.group_id.is_not(None), SpaceMember.user_id != Conversation.user_id),
                ),
            )
        )
        return set(found) | set(placed)

    async def list(self, session: AsyncSession, org: UUID, conversation_id: UUID) -> list[ShareRow]:
        rows = await session.execute(
            select(ConversationShare, User, Group)
            .outerjoin(User, (User.org_id == ConversationShare.org_id) & (User.id == ConversationShare.user_id))
            .outerjoin(Group, (Group.org_id == ConversationShare.org_id) & (Group.id == ConversationShare.group_id))
            .where(ConversationShare.org_id == org, ConversationShare.conversation_id == conversation_id)
            .order_by(
                ConversationShare.group_id.is_not(None),
                func.lower(func.coalesce(User.full_name, User.email, Group.name)),
                ConversationShare.id,
            )
        )
        return [(share, user, group) for share, user, group in rows]

    async def replace(
        self,
        session: AsyncSession,
        actor: AuthorizationSubject,
        conversation: Conversation,
        roles: dict[Recipient, str],
        *,
        hermes: bool = False,
    ) -> None:
        """Makes the shares name exactly these, each with its role. The caller holds the
        conversation's write fence, so two changes of one conversation do not interleave.
        Adding someone, or making someone a participant, needs the capability to share;
        removing someone or lowering their role does not."""
        if ("user", actor.user_id) in roles:
            raise ShareWithOwner
        if len(roles) > MAX_RECIPIENTS:
            raise ShareLimit
        current = {_recipient(share): share for share, _, _ in await self.list(session, actor.org_id, conversation.id)}
        raised = {key for key, role in roles.items() if role == "participant" and getattr(current.get(key), "role", None) != "participant"}
        if hermes and raised:
            raise ShareParticipantHermes
        added = roles.keys() - current.keys()
        removed = [current[key] for key in current.keys() - roles.keys()]
        if (added or raised) and not await authorization_service.has_capability(
            session, actor, Capability.CONVERSATIONS_SHARE
        ):
            raise ShareNotAllowed
        if added:
            await self._check_recipients(session, actor.org_id, added)
        for share in removed:
            await session.delete(share)
        changed = [(current[key], roles[key]) for key in roles.keys() & current.keys() if current[key].role != roles[key]]
        before = [share.role for share, _ in changed]
        for share, role in changed:
            share.role = role
        created = [
            ConversationShare(
                org_id=actor.org_id,
                conversation_id=conversation.id,
                user_id=principal if kind == "user" else None,
                group_id=principal if kind == "group" else None,
                role=roles[(kind, principal)],
                created_by=actor.user_id,
            )
            for kind, principal in sorted(added)
        ]
        session.add_all(created)
        if created:
            record_change(session, actor, conversation.id, "share.create", created)
        if removed:
            record_change(session, actor, conversation.id, "share.revoke", removed)
        if changed:
            record_role_change(session, actor, conversation.id, [share for share, _ in changed], before)
        await session.commit()

    async def _check_recipients(self, session: AsyncSession, org: UUID, added: set[Recipient]) -> None:
        users = {principal for kind, principal in added if kind == "user"}
        groups = {principal for kind, principal in added if kind == "group"}
        found_users = await session.scalar(
            select(func.count()).select_from(User).where(User.org_id == org, User.id.in_(users), User.status == "active")
        )
        found_groups = await session.scalar(
            select(func.count()).select_from(Group).where(Group.org_id == org, Group.id.in_(groups))
        )
        if found_users != len(users) or found_groups != len(groups):
            raise ShareRecipientNotFound

    async def revoke(
        self, session: AsyncSession, actor: AuthorizationSubject, share: ConversationShare | None
    ) -> None:
        if share is None:
            raise ShareNotFound
        await session.delete(share)
        record_change(session, actor, share.conversation_id, "share.revoke", [share])
        await session.commit()


conversation_share_service = ConversationShareService()
