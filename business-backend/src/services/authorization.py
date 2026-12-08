from collections.abc import Sequence
from dataclasses import dataclass, replace
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from src.core.authorization_types import (
    AccessPermission,
    AuthorizationSubject,
    ResourceRef,
    ResourceType,
)
from src.core.capability_catalog import Capability
from src.models.conversation_share import ConversationShare
from src.models.space import SpaceConversation
from src.repositories.access_grant_repository import (
    AccessGrantRepository,
    access_grant_repository,
)
from src.repositories.capability_repository import (
    CapabilityRepository,
    capability_repository,
)


@dataclass(frozen=True, slots=True)
class CapabilityAccessDenied(Exception):
    capability: Capability


@dataclass(frozen=True, slots=True)
class ResourceAccessDenied(Exception):
    resource: ResourceRef
    permission: AccessPermission


class AuthorizationService:
    def __init__(
        self,
        *,
        capabilities: CapabilityRepository = capability_repository,
        grants: AccessGrantRepository = access_grant_repository,
    ) -> None:
        self._capabilities = capabilities
        self._grants = grants

    async def in_conversation(
        self,
        session: AsyncSession,
        subject: AuthorizationSubject,
        conversation_id: UUID,
    ) -> AuthorizationSubject:
        """The subject as it acts in this conversation: limited by the other members when
        anyone else can read it, unchanged otherwise."""
        shared = await session.scalar(
            select(ConversationShare.id)
            .where(
                ConversationShare.org_id == subject.org_id,
                ConversationShare.conversation_id == conversation_id,
            )
            .limit(1)
        )
        if shared is None:
            # A conversation in a space is read by the space's members.
            shared = await session.scalar(
                select(SpaceConversation.conversation_id)
                .where(
                    SpaceConversation.org_id == subject.org_id,
                    SpaceConversation.conversation_id == conversation_id,
                )
                .limit(1)
            )
        return subject if shared is None else replace(subject, shared_conversation=conversation_id)

    async def effective_capabilities(
        self,
        session: AsyncSession,
        subject: AuthorizationSubject,
    ) -> set[Capability]:
        if subject.is_org_admin:
            return set(Capability)
        return await self._capabilities.effective_for_subject(session, subject)

    async def has_capability(
        self,
        session: AsyncSession,
        subject: AuthorizationSubject,
        capability: Capability,
    ) -> bool:
        return capability in await self.effective_capabilities(session, subject)

    async def require_capability(
        self,
        session: AsyncSession,
        subject: AuthorizationSubject,
        capability: Capability,
    ) -> None:
        if not await self.has_capability(session, subject, capability):
            raise CapabilityAccessDenied(capability)

    async def can_access(
        self,
        session: AsyncSession,
        subject: AuthorizationSubject,
        resource: ResourceRef,
        permission: AccessPermission,
        *,
        resource_org_id: UUID | None,
    ) -> bool:
        if resource_org_id is not None and resource_org_id != subject.org_id:
            return False
        administers = subject.is_org_admin and resource_org_id == subject.org_id
        if self._grants.limited_by_members(subject, resource.resource_type, permission):
            return bool(
                await self._grants.permitted_ids(
                    session, subject, resource.resource_type, permission, [resource.resource_id],
                    allow_admin_bypass=administers,
                )
            )
        if administers:
            return True
        return await self._grants.has_access(session, subject, resource, permission)

    async def require_access(
        self,
        session: AsyncSession,
        subject: AuthorizationSubject,
        resource: ResourceRef,
        permission: AccessPermission,
        *,
        resource_org_id: UUID | None,
    ) -> None:
        if not await self.can_access(
            session,
            subject,
            resource,
            permission,
            resource_org_id=resource_org_id,
        ):
            raise ResourceAccessDenied(resource, permission)

    async def accessible_resource_ids(
        self,
        session: AsyncSession,
        subject: AuthorizationSubject,
        resource_type: ResourceType,
        permission: AccessPermission,
        resource_ids: Sequence[str],
    ) -> set[str]:
        if self._grants.limited_by_members(subject, resource_type, permission):
            return await self._grants.permitted_ids(
                session, subject, resource_type, permission, resource_ids,
                allow_admin_bypass=subject.is_org_admin,
            )
        if subject.is_org_admin:
            return set(resource_ids)
        return await self._grants.accessible_resource_ids(
            session,
            subject,
            resource_type,
            permission,
            resource_ids,
        )

    def accessible_resource_predicate(
        self,
        subject: AuthorizationSubject,
        resource_type: ResourceType,
        permission: AccessPermission,
        resource_id: ColumnElement[str],
        *,
        allow_admin_bypass: bool = True,
    ) -> ColumnElement[bool]:
        return self._grants.accessible_resource_predicate(
            subject,
            resource_type,
            permission,
            resource_id,
            allow_admin_bypass=allow_admin_bypass,
        )


authorization_service = AuthorizationService()
