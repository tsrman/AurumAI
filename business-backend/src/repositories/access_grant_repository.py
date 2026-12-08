from collections.abc import Sequence
from typing import Any

from sqlalchemy import String, and_, cast, column, exists, false, func, or_, select, true, values
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, aliased
from sqlalchemy.sql.elements import ColumnElement

from src.core.authorization_types import (
    AccessPermission,
    AuthorizationSubject,
    PrincipalType,
    ResourceRef,
    ResourceType,
)
from src.models.access_grant import AccessGrant
from src.models.conversation import Conversation
from src.models.conversation_share import ConversationShare
from src.models.space import SpaceConversation, SpaceMember
from src.models.knowledge_base import KnowledgeBase
from src.models.skill import Skill
from src.models.user import User
from src.models.user_group import UserGroup


class AccessGrantRepository:
    @staticmethod
    def _principal_clause(subject: AuthorizationSubject) -> ColumnElement[bool]:
        group_ids = select(UserGroup.group_id).where(
            UserGroup.user_id == subject.user_id
        )
        return or_(
            and_(
                AccessGrant.principal_type == PrincipalType.ORGANIZATION.value,
                AccessGrant.principal_id == subject.org_id,
            ),
            and_(
                AccessGrant.principal_type == PrincipalType.USER.value,
                AccessGrant.principal_id == subject.user_id,
            ),
            and_(
                AccessGrant.principal_type == PrincipalType.GROUP.value,
                AccessGrant.principal_id.in_(group_ids),
            ),
        )

    @staticmethod
    def _permission_values(required: AccessPermission) -> tuple[str, ...]:
        if required is AccessPermission.READ:
            return (AccessPermission.READ.value, AccessPermission.WRITE.value)
        return (AccessPermission.WRITE.value,)

    async def has_access(
        self,
        session: AsyncSession,
        subject: AuthorizationSubject,
        resource: ResourceRef,
        required: AccessPermission,
    ) -> bool:
        statement = select(AccessGrant.id).where(
            AccessGrant.org_id == subject.org_id,
            AccessGrant.resource_type == resource.resource_type.value,
            AccessGrant.resource_id == resource.resource_id,
            AccessGrant.permission.in_(self._permission_values(required)),
            self._principal_clause(subject),
        ).limit(1)
        return (await session.execute(statement)).scalar_one_or_none() is not None

    async def accessible_resource_ids(
        self,
        session: AsyncSession,
        subject: AuthorizationSubject,
        resource_type: ResourceType,
        required: AccessPermission,
        resource_ids: Sequence[str],
    ) -> set[str]:
        if not resource_ids:
            return set()
        statement = (
            select(AccessGrant.resource_id)
            .where(
                AccessGrant.org_id == subject.org_id,
                AccessGrant.resource_type == resource_type.value,
                AccessGrant.resource_id.in_(resource_ids),
                AccessGrant.permission.in_(self._permission_values(required)),
                self._principal_clause(subject),
            )
            .distinct()
        )
        result = await session.execute(statement)
        return set(result.scalars())

    def accessible_resource_predicate(
        self,
        subject: AuthorizationSubject,
        resource_type: ResourceType,
        required: AccessPermission,
        resource_id: ColumnElement[str],
        *,
        allow_admin_bypass: bool = True,
    ) -> ColumnElement[bool]:
        own: ColumnElement[bool] = (
            true()
            if subject.is_org_admin and allow_admin_bypass
            else exists(
                select(AccessGrant.id).where(
                    AccessGrant.org_id == subject.org_id,
                    AccessGrant.resource_type == resource_type.value,
                    AccessGrant.resource_id == resource_id,
                    AccessGrant.permission.in_(self._permission_values(required)),
                    self._principal_clause(subject),
                )
            )
        )
        if not self.limited_by_members(subject, resource_type, required):
            return own
        return or_(
            self._attached_to_the_conversation(subject, resource_type, resource_id),
            and_(own, self._every_member_reads(subject, resource_type, resource_id)),
        )

    @staticmethod
    def limited_by_members(
        subject: AuthorizationSubject, resource_type: ResourceType, required: AccessPermission
    ) -> bool:
        """Whether the other members of a shared conversation have a say. Models are the
        sender's own affair, and so is writing."""
        return (
            subject.shared_conversation is not None
            and required is AccessPermission.READ
            and resource_type is not ResourceType.MODEL
        )

    @staticmethod
    def _is_member(subject: AuthorizationSubject, user_id: InstrumentedAttribute[Any]) -> ColumnElement[bool]:
        """The owner of the shared conversation and everyone it is shared with, as of now."""
        conversation = subject.shared_conversation
        owner = select(Conversation.user_id).where(
            Conversation.org_id == subject.org_id, Conversation.id == conversation
        )
        named = select(ConversationShare.user_id).where(
            ConversationShare.org_id == subject.org_id,
            ConversationShare.conversation_id == conversation,
            ConversationShare.user_id.is_not(None),
        )
        grouped = (
            select(UserGroup.user_id)
            .join(ConversationShare, ConversationShare.group_id == UserGroup.group_id)
            .where(
                ConversationShare.org_id == subject.org_id,
                ConversationShare.conversation_id == conversation,
            )
        )
        space = select(SpaceConversation.space_id).where(
            SpaceConversation.org_id == subject.org_id, SpaceConversation.conversation_id == conversation
        )
        space_named = select(SpaceMember.user_id).where(
            SpaceMember.org_id == subject.org_id, SpaceMember.space_id.in_(space), SpaceMember.user_id.is_not(None)
        )
        space_grouped = (
            select(UserGroup.user_id)
            .join(SpaceMember, SpaceMember.group_id == UserGroup.group_id)
            .where(SpaceMember.org_id == subject.org_id, SpaceMember.space_id.in_(space))
        )
        return or_(
            user_id.in_(owner),
            user_id.in_(named),
            user_id.in_(grouped),
            user_id.in_(space_named),
            user_id.in_(space_grouped),
        )

    def _every_member_reads(
        self,
        subject: AuthorizationSubject,
        resource_type: ResourceType,
        resource_id: ColumnElement[str],
    ) -> ColumnElement[bool]:
        # Aliases and explicit correlation: the resource may be a column of a query two
        # levels out, over the very table named here.
        member = aliased(User)
        held = aliased(AccessGrant)
        membership = aliased(UserGroup)
        granted = exists(
            select(held.id)
            .where(
                held.org_id == subject.org_id,
                held.resource_type == resource_type.value,
                held.resource_id == resource_id,
                held.permission.in_(self._permission_values(AccessPermission.READ)),
                or_(
                    and_(
                        held.principal_type == PrincipalType.ORGANIZATION.value,
                        held.principal_id == subject.org_id,
                    ),
                    and_(held.principal_type == PrincipalType.USER.value, held.principal_id == member.id),
                    and_(
                        held.principal_type == PrincipalType.GROUP.value,
                        held.principal_id.in_(
                            select(membership.group_id)
                            .where(membership.user_id == member.id)
                            .correlate_except(membership)
                        ),
                    ),
                ),
            )
            .correlate_except(held)
        )
        # Administrators read everything of their organization, but not global skills.
        local: ColumnElement[bool] = true()
        if resource_type is ResourceType.SKILL:
            skill = aliased(Skill)
            local = exists(
                select(skill.id)
                .where(cast(skill.id, String) == resource_id, skill.org_id == subject.org_id)
                .correlate_except(skill)
            )
        administrator = and_(func.coalesce(member.role, "member") == "org_admin", local)
        return ~exists(
            select(member.id)
            .where(
                member.org_id == subject.org_id,
                self._is_member(subject, member.id),
                ~or_(administrator, granted),
            )
            .correlate_except(member)
        )

    def _attached_to_the_conversation(
        self,
        subject: AuthorizationSubject,
        resource_type: ResourceType,
        resource_id: ColumnElement[str],
    ) -> ColumnElement[bool]:
        """The files attached to the conversation, and the skill that searches them, are
        every member's by their membership; their grants name the owner alone."""
        model: type[Skill] | type[KnowledgeBase]
        if resource_type is ResourceType.SKILL:
            model = Skill
        elif resource_type is ResourceType.KNOWLEDGE_BASE:
            model = KnowledgeBase
        else:
            return false()
        owned = aliased(model)
        sender = aliased(User)
        return and_(
            exists(
                select(owned.id)
                .where(
                    cast(owned.id, String) == resource_id,
                    owned.org_id == subject.org_id,
                    owned.owning_conversation_id == subject.shared_conversation,
                )
                .correlate_except(owned)
            ),
            exists(
                select(sender.id).where(
                    sender.org_id == subject.org_id,
                    sender.id == subject.user_id,
                    self._is_member(subject, sender.id),
                )
            ),
        )

    async def permitted_ids(
        self,
        session: AsyncSession,
        subject: AuthorizationSubject,
        resource_type: ResourceType,
        required: AccessPermission,
        resource_ids: Sequence[str],
        *,
        allow_admin_bypass: bool,
    ) -> set[str]:
        """Those of the ids that pass the predicate, in one query."""
        if not resource_ids:
            return set()
        asked = values(column("id", String), name="asked").data([(item,) for item in set(resource_ids)])
        statement = select(asked.c.id).where(
            self.accessible_resource_predicate(
                subject, resource_type, required, asked.c.id, allow_admin_bypass=allow_admin_bypass
            )
        )
        return set((await session.execute(statement)).scalars())


access_grant_repository = AccessGrantRepository()
