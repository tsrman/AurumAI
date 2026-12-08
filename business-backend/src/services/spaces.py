"""Team spaces: the people and groups in them, and the audit of every change."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import func, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.authorization_types import AuthorizationSubject
from src.core.capability_catalog import Capability
from src.models.authorization_audit_event import AuthorizationAuditEvent
from src.models.conversation import Conversation
from src.models.group import Group
from src.models.space import Space, SpaceConversation, SpaceMember
from src.models.user import User
from src.models.user_group import UserGroup
from src.services.authorization import authorization_service
from src.services.conversation_access import named_in_space

MAX_MEMBERS = 200

RANK = {"manager": 3, "participant": 2, "viewer": 1}

Member = tuple[str, UUID]
"""("user" | "group", id)"""

MemberRow = tuple[SpaceMember, User | None, Group | None]


class SpaceError(Exception):
    status = 422
    code = "space_invalid"
    message = "The change to the space is not allowed"


class SpaceNotFound(SpaceError):
    status = 404
    code = "space_not_found"
    message = "Space not found"


class SpaceManagerOnly(SpaceError):
    status = 403
    code = "space_manager_only"
    message = "Only a manager of the space may do this"


class SpaceMemberNotFound(SpaceError):
    status = 404
    code = "space_member_not_found"
    message = "A member is not a user or group of this organization, or not in this space"


class SpaceMemberLimit(SpaceError):
    code = "space_member_limit"
    message = f"A space has at most {MAX_MEMBERS} members"


class SpaceRoleConflict(SpaceError):
    code = "space_role_conflict"
    message = "A user or group has one role in a space"


class SpaceNotAMember(SpaceError):
    status = 403
    code = "space_not_member"
    message = "Only a manager or participant of the space may put a conversation in it"


class SpaceConversationNotAllowed(SpaceError):
    status = 403
    code = "space_conversation_not_allowed"
    message = "Missing capability: conversations.share"


class ConversationInSpace(SpaceError):
    status = 409
    code = "conversation_in_space"
    message = "The conversation is in another space; take it out first"


class SpaceLastManager(SpaceError):
    code = "space_last_manager"
    message = "A space keeps at least one manager"


@dataclass(frozen=True, slots=True)
class SpaceView:
    space: Space
    role: str
    member_count: int
    conversation_count: int


def _member(row: SpaceMember) -> Member:
    if row.user_id is not None:
        return "user", row.user_id
    assert row.group_id is not None
    return "group", row.group_id


def _state(rows: Sequence[SpaceMember]) -> list[dict[str, str]]:
    return [
        {"principal_type": kind, "principal_id": str(principal), "role": row.role}
        for row in rows
        for kind, principal in [_member(row)]
    ]


class SpaceService:
    def _audit(
        self,
        session: AsyncSession,
        actor: AuthorizationSubject,
        space_id: UUID,
        action: str,
        before: list[dict[str, str]],
        after: list[dict[str, str]],
    ) -> None:
        # Names of spaces and the members' ids only: never a conversation's title or content.
        session.add(
            AuthorizationAuditEvent(
                org_id=actor.org_id,
                actor_id=actor.user_id,
                action=action,
                resource_type="space",
                resource_id=str(space_id),
                before_state=before,
                after_state=after,
                correlation_id=uuid.uuid4().hex,
            )
        )

    async def role_of(self, session: AsyncSession, subject: AuthorizationSubject, space_id: UUID) -> str | None:
        """The strongest role this person's own name and their groups give them, as of now."""
        groups = select(UserGroup.group_id).where(UserGroup.user_id == subject.user_id)
        roles = await session.scalars(
            select(SpaceMember.role).where(
                SpaceMember.org_id == subject.org_id,
                SpaceMember.space_id == space_id,
                or_(SpaceMember.user_id == subject.user_id, SpaceMember.group_id.in_(groups)),
            )
        )
        return max(roles, key=RANK.__getitem__, default=None)

    async def get(self, session: AsyncSession, subject: AuthorizationSubject, space_id: UUID) -> SpaceView:
        """A space the caller is in; for anyone else it does not exist."""
        views = await self._views(session, subject, space_id)
        if not views:
            raise SpaceNotFound
        return views[0]

    async def mine(self, session: AsyncSession, subject: AuthorizationSubject) -> list[SpaceView]:
        return await self._views(session, subject, None)

    async def _views(
        self, session: AsyncSession, subject: AuthorizationSubject, space_id: UUID | None
    ) -> list[SpaceView]:
        groups = select(UserGroup.group_id).where(UserGroup.user_id == subject.user_id)
        mine = select(SpaceMember.space_id).where(
            SpaceMember.org_id == subject.org_id,
            or_(SpaceMember.user_id == subject.user_id, SpaceMember.group_id.in_(groups)),
        )
        query = select(Space).where(Space.org_id == subject.org_id, Space.id.in_(mine))
        if space_id is not None:
            query = query.where(Space.id == space_id)
        spaces = list(await session.scalars(query.order_by(func.lower(Space.name), Space.id)))
        views = []
        for space in spaces:
            role = await self.role_of(session, subject, space.id)
            assert role is not None
            members = await session.scalar(
                select(func.count()).select_from(SpaceMember).where(
                    SpaceMember.org_id == space.org_id, SpaceMember.space_id == space.id
                )
            )
            conversations = await session.scalar(
                select(func.count())
                .select_from(SpaceConversation)
                .join(
                    Conversation,
                    (Conversation.org_id == SpaceConversation.org_id)
                    & (Conversation.id == SpaceConversation.conversation_id),
                )
                .where(
                    SpaceConversation.org_id == space.org_id,
                    SpaceConversation.space_id == space.id,
                    Conversation.status != "deleted",
                )
            )
            views.append(SpaceView(space, role, members or 0, conversations or 0))
        return views

    async def create(self, session: AsyncSession, actor: AuthorizationSubject, name: str) -> SpaceView:
        space = Space(org_id=actor.org_id, name=name, created_by=actor.user_id)
        session.add(space)
        await session.flush()
        session.add(
            SpaceMember(
                org_id=actor.org_id, space_id=space.id, user_id=actor.user_id, role="manager", created_by=actor.user_id
            )
        )
        self._audit(session, actor, space.id, "space.create", [], [{"name": name}])
        await session.commit()
        return await self.get(session, actor, space.id)

    async def _managed(self, session: AsyncSession, actor: AuthorizationSubject, space_id: UUID) -> Space:
        """Locks the space, so two changes of it do not interleave."""
        role = await self.role_of(session, actor, space_id)
        if role is None:
            raise SpaceNotFound
        if role != "manager":
            raise SpaceManagerOnly
        return await self._locked(session, actor.org_id, space_id)

    async def _locked(self, session: AsyncSession, org: UUID, space_id: UUID) -> Space:
        space = await session.scalar(select(Space).where(Space.org_id == org, Space.id == space_id).with_for_update())
        if space is None:
            raise SpaceNotFound
        return space

    async def rename(self, session: AsyncSession, actor: AuthorizationSubject, space_id: UUID, name: str) -> SpaceView:
        space = await self._managed(session, actor, space_id)
        before = space.name
        space.name = name
        self._audit(session, actor, space.id, "space.rename", [{"name": before}], [{"name": name}])
        await session.commit()
        return await self.get(session, actor, space_id)

    async def delete(self, session: AsyncSession, actor: AuthorizationSubject, space_id: UUID) -> None:
        """The conversations stay with their owners."""
        space = await self._managed(session, actor, space_id)
        self._audit(session, actor, space.id, "space.delete", [{"name": space.name}], [])
        await session.delete(space)
        await session.commit()

    async def list_members(self, session: AsyncSession, actor: AuthorizationSubject, space_id: UUID) -> list[MemberRow]:
        if await self.role_of(session, actor, space_id) is None:
            raise SpaceNotFound
        return await self._rows(session, actor.org_id, space_id)

    async def _rows(self, session: AsyncSession, org: UUID, space_id: UUID) -> list[MemberRow]:
        rows = await session.execute(
            select(SpaceMember, User, Group)
            .outerjoin(User, (User.org_id == SpaceMember.org_id) & (User.id == SpaceMember.user_id))
            .outerjoin(Group, (Group.org_id == SpaceMember.org_id) & (Group.id == SpaceMember.group_id))
            .where(SpaceMember.org_id == org, SpaceMember.space_id == space_id)
            .order_by(
                SpaceMember.group_id.is_not(None),
                func.lower(func.coalesce(User.full_name, User.email, Group.name)),
                SpaceMember.id,
            )
        )
        return [(member, user, group) for member, user, group in rows]

    async def replace_members(
        self, session: AsyncSession, actor: AuthorizationSubject, space_id: UUID, roles: dict[Member, str]
    ) -> None:
        """Makes the members exactly these, each with its role."""
        await self._managed(session, actor, space_id)
        if len(roles) > MAX_MEMBERS:
            raise SpaceMemberLimit
        if "manager" not in roles.values():
            raise SpaceLastManager
        current = {_member(member): member for member, _, _ in await self._rows(session, actor.org_id, space_id)}
        added = roles.keys() - current.keys()
        if added:
            await self._check_members(session, actor.org_id, added)
        removed = [current[key] for key in current.keys() - roles.keys()]
        changed = [(current[key], roles[key]) for key in roles.keys() & current.keys() if current[key].role != roles[key]]
        before = _state(removed + [member for member, _ in changed])
        for member in removed:
            await session.delete(member)
        for member, role in changed:
            member.role = role
        created = [
            SpaceMember(
                org_id=actor.org_id,
                space_id=space_id,
                user_id=principal if kind == "user" else None,
                group_id=principal if kind == "group" else None,
                role=roles[(kind, principal)],
                created_by=actor.user_id,
            )
            for kind, principal in sorted(added)
        ]
        session.add_all(created)
        after = _state([member for member, _ in changed] + created)
        if before or after:
            self._audit(session, actor, space_id, "space.members", before, after)
        await session.commit()

    async def _check_members(self, session: AsyncSession, org: UUID, added: set[Member]) -> None:
        users = {principal for kind, principal in added if kind == "user"}
        groups = {principal for kind, principal in added if kind == "group"}
        found_users = await session.scalar(
            select(func.count()).select_from(User).where(User.org_id == org, User.id.in_(users), User.status == "active")
        )
        found_groups = await session.scalar(
            select(func.count()).select_from(Group).where(Group.org_id == org, Group.id.in_(groups))
        )
        if found_users != len(users) or found_groups != len(groups):
            raise SpaceMemberNotFound

    async def remove_member(
        self, session: AsyncSession, actor: AuthorizationSubject, space_id: UUID, member_id: UUID
    ) -> None:
        """A manager removes anyone; a member removes themselves (the row that names them)."""
        role = await self.role_of(session, actor, space_id)
        if role is None:
            raise SpaceNotFound
        member = await self._member_row(session, actor.org_id, space_id, member_id)
        if role != "manager" and member.user_id != actor.user_id:
            raise SpaceManagerOnly
        await self._drop(session, actor, space_id, member)

    async def _member_row(self, session: AsyncSession, org: UUID, space_id: UUID, member_id: UUID) -> SpaceMember:
        await self._locked(session, org, space_id)
        member = await session.scalar(
            select(SpaceMember).where(
                SpaceMember.org_id == org, SpaceMember.space_id == space_id, SpaceMember.id == member_id
            )
        )
        if member is None:
            raise SpaceMemberNotFound
        return member

    async def _drop(
        self, session: AsyncSession, actor: AuthorizationSubject, space_id: UUID, member: SpaceMember
    ) -> None:
        if member.role == "manager":
            managers = await session.scalar(
                select(func.count()).select_from(SpaceMember).where(
                    SpaceMember.org_id == actor.org_id, SpaceMember.space_id == space_id, SpaceMember.role == "manager"
                )
            )
            if (managers or 0) <= 1:
                raise SpaceLastManager
        self._audit(session, actor, space_id, "space.members", _state([member]), [])
        await session.delete(member)
        await session.commit()

    async def directory(
        self, session: AsyncSession, org: UUID, limit: int, cursor: UUID | None
    ) -> list[tuple[Space, User | None, int, int, int]]:
        """Every space of the organization, newest first, with its creator and its sizes. One
        more than the limit comes back so that the caller can tell whether there is a next page."""
        members = (
            select(
                SpaceMember.space_id,
                func.count().label("members"),
                func.count().filter(SpaceMember.role == "manager").label("managers"),
            )
            .where(SpaceMember.org_id == org)
            .group_by(SpaceMember.space_id)
            .subquery()
        )
        conversations = (
            select(SpaceConversation.space_id, func.count().label("conversations"))
            .join(
                Conversation,
                (Conversation.org_id == SpaceConversation.org_id) & (Conversation.id == SpaceConversation.conversation_id),
            )
            .where(SpaceConversation.org_id == org, Conversation.status != "deleted")
            .group_by(SpaceConversation.space_id)
            .subquery()
        )
        query = (
            select(
                Space,
                User,
                func.coalesce(members.c.members, 0),
                func.coalesce(members.c.managers, 0),
                func.coalesce(conversations.c.conversations, 0),
            )
            .outerjoin(User, (User.org_id == Space.org_id) & (User.id == Space.created_by))
            .outerjoin(members, members.c.space_id == Space.id)
            .outerjoin(conversations, conversations.c.space_id == Space.id)
            .where(Space.org_id == org)
        )
        if cursor is not None:
            after = (
                await session.execute(select(Space.created_at, Space.id).where(Space.org_id == org, Space.id == cursor))
            ).one_or_none()
            # A cursor whose space has just been deleted starts the list again.
            if after is not None:
                query = query.where(tuple_(Space.created_at, Space.id) < tuple_(*after))
        rows = await session.execute(query.order_by(Space.created_at.desc(), Space.id.desc()).limit(limit + 1))
        return [tuple(row) for row in rows]  # type: ignore[misc]

    async def members_as_admin(self, session: AsyncSession, org: UUID, space_id: UUID) -> list[MemberRow]:
        if await session.scalar(select(Space.id).where(Space.org_id == org, Space.id == space_id)) is None:
            raise SpaceNotFound
        return await self._rows(session, org, space_id)

    async def name_manager(
        self, session: AsyncSession, admin: AuthorizationSubject, space_id: UUID, user_id: UUID
    ) -> None:
        """An administrator repairs a space left without a manager: the person becomes one, or
        is added as one. Nothing else about the space changes."""
        await self._locked(session, admin.org_id, space_id)
        existing = await session.scalar(
            select(SpaceMember).where(
                SpaceMember.org_id == admin.org_id, SpaceMember.space_id == space_id, SpaceMember.user_id == user_id
            )
        )
        if existing is None:
            await self._check_members(session, admin.org_id, {("user", user_id)})
            existing = SpaceMember(
                org_id=admin.org_id, space_id=space_id, user_id=user_id, role="manager", created_by=admin.user_id
            )
            session.add(existing)
            before: list[dict[str, str]] = []
        elif existing.role == "manager":
            return
        else:
            before = _state([existing])
            existing.role = "manager"
        self._audit(session, admin, space_id, "space.members", before, _state([existing]))
        await session.commit()

    async def remove_member_as_admin(
        self, session: AsyncSession, admin: AuthorizationSubject, space_id: UUID, member_id: UUID
    ) -> None:
        await self._drop(session, admin, space_id, await self._member_row(session, admin.org_id, space_id, member_id))

    async def delete_as_admin(self, session: AsyncSession, admin: AuthorizationSubject, space_id: UUID) -> None:
        space = await self._locked(session, admin.org_id, space_id)
        self._audit(session, admin, space.id, "space.delete", [{"name": space.name}], [])
        await session.delete(space)
        await session.commit()

    async def of_conversations(
        self, session: AsyncSession, subject: AuthorizationSubject, conversation_ids: Sequence[UUID]
    ) -> dict[UUID, tuple[UUID, str]]:
        """The space of each of these conversations, for those it is not a secret from: the
        owner, and the members of that space."""
        if not conversation_ids:
            return {}
        rows = (
            await session.execute(
                select(SpaceConversation.conversation_id, Space.id, Space.name, Conversation.user_id)
                .join(Space, (Space.org_id == SpaceConversation.org_id) & (Space.id == SpaceConversation.space_id))
                .join(
                    Conversation,
                    (Conversation.org_id == SpaceConversation.org_id)
                    & (Conversation.id == SpaceConversation.conversation_id),
                )
                .where(SpaceConversation.org_id == subject.org_id, SpaceConversation.conversation_id.in_(conversation_ids))
            )
        ).all()
        mine = set(
            await session.scalars(
                select(SpaceMember.space_id).where(
                    named_in_space(subject), SpaceMember.space_id.in_({row[1] for row in rows})
                )
            )
        )
        return {
            conversation: (space, name)
            for conversation, space, name, owner in rows
            if owner == subject.user_id or space in mine
        }

    async def put_conversation(
        self, session: AsyncSession, actor: AuthorizationSubject, conversation: Conversation, space_id: UUID
    ) -> None:
        """The owner's act, which discloses the conversation to every member. The caller holds
        the conversation's write fence."""
        role = await self.role_of(session, actor, space_id)
        if role is None:
            raise SpaceNotFound
        if role == "viewer":
            raise SpaceNotAMember
        if not await authorization_service.has_capability(session, actor, Capability.CONVERSATIONS_SHARE):
            raise SpaceConversationNotAllowed
        space = await session.scalar(
            select(Space).where(Space.org_id == actor.org_id, Space.id == space_id).with_for_update()
        )
        if space is None:
            raise SpaceNotFound
        placed = await session.scalar(
            select(SpaceConversation).where(
                SpaceConversation.org_id == actor.org_id, SpaceConversation.conversation_id == conversation.id
            )
        )
        if placed is not None:
            if placed.space_id == space_id:
                return
            raise ConversationInSpace
        session.add(
            SpaceConversation(
                org_id=actor.org_id, conversation_id=conversation.id, space_id=space_id, added_by=actor.user_id
            )
        )
        self._conversation_audit(session, actor, conversation.id, "space.add", [], [{"space_id": str(space_id)}])
        await session.commit()

    async def take_out(self, session: AsyncSession, actor: AuthorizationSubject, conversation_id: UUID) -> None:
        """The owner takes their conversation out; a manager takes out any in their space.
        Anyone else does not learn that it is in one."""
        placed = await session.scalar(
            select(SpaceConversation)
            .where(SpaceConversation.org_id == actor.org_id, SpaceConversation.conversation_id == conversation_id)
            .with_for_update()
        )
        if placed is None:
            raise SpaceNotFound
        owner = await session.scalar(
            select(Conversation.user_id).where(Conversation.org_id == actor.org_id, Conversation.id == conversation_id)
        )
        role = await self.role_of(session, actor, placed.space_id)
        if owner != actor.user_id:
            if role is None:
                raise SpaceNotFound
            if role != "manager":
                raise SpaceManagerOnly
        self._conversation_audit(
            session, actor, conversation_id, "space.remove", [{"space_id": str(placed.space_id)}], []
        )
        await session.delete(placed)
        await session.commit()

    def _conversation_audit(
        self,
        session: AsyncSession,
        actor: AuthorizationSubject,
        conversation_id: UUID,
        action: str,
        before: list[dict[str, str]],
        after: list[dict[str, str]],
    ) -> None:
        session.add(
            AuthorizationAuditEvent(
                org_id=actor.org_id,
                actor_id=actor.user_id,
                action=action,
                resource_type="conversation",
                resource_id=str(conversation_id),
                before_state=before,
                after_state=after,
                correlation_id=uuid.uuid4().hex,
            )
        )


space_service = SpaceService()
