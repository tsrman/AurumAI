"""Team spaces and their members. What a space's conversations let a member do is decided
where conversations are read, not here."""

import uuid
from datetime import datetime, timezone
from typing import Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.auth import UserInfo
from src.core.authorization_dependencies import authorization_subject, require_capability
from src.core.capability_catalog import Capability
from src.core.dependencies import get_org_db_session
from src.core.exceptions import PlatformException
from src.repositories.conversation_repository import conversation_repository
from src.routers.chat import (
    _conv_response,
    _get_owned_conversation,
    _hermes_conversations,
    _message_counts,
    _spaces_of,
)
from src.schemas.common import ApiResponse, Meta, Pagination
from src.schemas.conversation_share import SharedGroup, SharedUser
from src.schemas.space import (
    SpaceConversationResponse,
    SpaceMemberResponse,
    SpaceMembers,
    SpaceName,
    SpaceRef,
    SpaceResponse,
)
from src.services.conversation_access import conversation_access
from src.services.organization_model_settings import organization_model_settings_service
from src.services.people import names_of
from src.services.spaces import MemberRow, SpaceError, SpaceNotFound, SpaceRoleConflict, SpaceView, space_service

router = APIRouter()


def _meta() -> Meta:
    return Meta(requestId=f"req_{uuid.uuid4().hex}", timestamp=datetime.now(timezone.utc).isoformat())


def refuse(error: SpaceError) -> NoReturn:
    raise PlatformException(error.code, error.message, error.status) from None


def space_response(view: SpaceView) -> SpaceResponse:
    return SpaceResponse(
        id=str(view.space.id),
        name=view.space.name,
        role="manager" if view.role == "manager" else "participant" if view.role == "participant" else "viewer",
        memberCount=view.member_count,
        conversationCount=view.conversation_count,
        createdAt=view.space.created_at.isoformat(),
    )


def member_response(row: MemberRow) -> SpaceMemberResponse:
    member, user, group = row
    return SpaceMemberResponse(
        id=str(member.id),
        role="manager" if member.role == "manager" else "participant" if member.role == "participant" else "viewer",
        user=SharedUser(id=str(user.id), name=user.full_name or user.email, email=user.email) if user else None,
        group=SharedGroup(id=str(group.id), name=group.name) if group else None,
        createdAt=member.created_at.isoformat(),
    )


async def _members(session: AsyncSession, user: UserInfo, space_id: UUID) -> ApiResponse[list[SpaceMemberResponse]]:
    try:
        rows = await space_service.list_members(session, authorization_subject(user), space_id)
    except SpaceError as error:
        refuse(error)
    return ApiResponse(data=[member_response(row) for row in rows], meta=_meta())


@router.post("/spaces", status_code=status.HTTP_201_CREATED)
async def create_space(
    data: SpaceName,
    user: UserInfo = Depends(require_capability(Capability.SPACES_CREATE)),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[SpaceResponse]:
    view = await space_service.create(session, authorization_subject(user), data.name)
    return ApiResponse(data=space_response(view), meta=_meta())


@router.get("/spaces")
async def list_spaces(
    user: UserInfo = Depends(require_capability(Capability.CHAT_SEND)),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[list[SpaceResponse]]:
    """The spaces the caller is in, directly or through a group."""
    views = await space_service.mine(session, authorization_subject(user))
    return ApiResponse(data=[space_response(view) for view in views], meta=_meta())


@router.get("/spaces/{space_id}")
async def get_space(
    space_id: UUID,
    user: UserInfo = Depends(require_capability(Capability.CHAT_SEND)),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[SpaceResponse]:
    try:
        view = await space_service.get(session, authorization_subject(user), space_id)
    except SpaceError as error:
        refuse(error)
    return ApiResponse(data=space_response(view), meta=_meta())


@router.patch("/spaces/{space_id}")
async def rename_space(
    space_id: UUID,
    data: SpaceName,
    user: UserInfo = Depends(require_capability(Capability.CHAT_SEND)),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[SpaceResponse]:
    try:
        view = await space_service.rename(session, authorization_subject(user), space_id, data.name)
    except SpaceError as error:
        refuse(error)
    return ApiResponse(data=space_response(view), meta=_meta())


@router.delete("/spaces/{space_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_space(
    space_id: UUID,
    user: UserInfo = Depends(require_capability(Capability.CHAT_SEND)),
    session: AsyncSession = Depends(get_org_db_session),
) -> Response:
    try:
        await space_service.delete(session, authorization_subject(user), space_id)
    except SpaceError as error:
        refuse(error)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/spaces/{space_id}/members")
async def list_space_members(
    space_id: UUID,
    user: UserInfo = Depends(require_capability(Capability.CHAT_SEND)),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[list[SpaceMemberResponse]]:
    return await _members(session, user, space_id)


@router.put("/spaces/{space_id}/members")
async def replace_space_members(
    space_id: UUID,
    data: SpaceMembers,
    user: UserInfo = Depends(require_capability(Capability.CHAT_SEND)),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[list[SpaceMemberResponse]]:
    named = (
        [("user", i, "manager") for i in data.managerUserIds]
        + [("user", i, "participant") for i in data.participantUserIds]
        + [("group", i, "participant") for i in data.participantGroupIds]
        + [("user", i, "viewer") for i in data.viewerUserIds]
        + [("group", i, "viewer") for i in data.viewerGroupIds]
    )
    roles = {(kind, i): role for kind, i, role in named}
    if len(roles) != len(named):
        refuse(SpaceRoleConflict())
    try:
        await space_service.replace_members(session, authorization_subject(user), space_id, roles)
    except SpaceError as error:
        refuse(error)
    return await _members(session, user, space_id)


@router.delete("/spaces/{space_id}/members/{member_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_space_member(
    space_id: UUID,
    member_id: UUID,
    user: UserInfo = Depends(require_capability(Capability.CHAT_SEND)),
    session: AsyncSession = Depends(get_org_db_session),
) -> Response:
    try:
        await space_service.remove_member(session, authorization_subject(user), space_id, member_id)
    except SpaceError as error:
        refuse(error)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/spaces/{space_id}/conversations")
async def list_space_conversations(
    space_id: UUID,
    limit: int = Query(default=20, ge=1, le=100),
    cursor: UUID | None = None,
    user: UserInfo = Depends(require_capability(Capability.CHAT_SEND)),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[list[SpaceConversationResponse]]:
    """The conversations in a space, by latest activity, each with the caller's access to it."""
    subject = authorization_subject(user)
    if await space_service.role_of(session, subject, space_id) is None:
        refuse(SpaceNotFound())
    conversations, has_more = await conversation_repository.list_in_space(
        session, subject.org_id, space_id, limit, str(cursor) if cursor else None
    )
    ids = [c.id for c in conversations]
    temperature = await organization_model_settings_service.default_temperature(session, subject.org_id)
    hermes = await _hermes_conversations(session, user.org_id or "", ids)
    owners = await names_of(session, subject.org_id, [c.user_id for c in conversations])
    counts = await _message_counts(session, user, ids)
    roles = await conversation_access.roles_of(session, subject, ids)
    spaces = await _spaces_of(session, user, ids)
    data = []
    for conv in conversations:
        described = _conv_response(
            conv, temperature, hermes=conv.id in hermes, messages=counts.get(conv.id, 0), space=spaces.get(conv.id)
        ).model_dump()
        if conv.user_id != subject.user_id:
            described["agentDefinitionId"] = None
        role = roles.get(conv.id)
        access: Literal["owner", "participant", "viewer"] = (
            "owner" if conv.user_id == subject.user_id else "participant" if role and role.value == "participant" else "viewer"
        )
        data.append(SpaceConversationResponse(**described, owner=owners[conv.user_id], access=access))
    return ApiResponse(
        data=data,
        meta=_meta(),
        pagination=Pagination(cursor=str(conversations[-1].id) if conversations and has_more else None, hasMore=has_more),
    )


@router.put("/conversations/{conversation_id}/space")
async def put_conversation_in_space(
    conversation_id: str,
    data: SpaceRef,
    user: UserInfo = Depends(require_capability(Capability.CHAT_SEND)),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[SpaceResponse]:
    """The owner puts a conversation in a space, which every member of it then reads."""
    conv = await _get_owned_conversation(session, conversation_id, user, write=True)
    subject = authorization_subject(user)
    try:
        await space_service.put_conversation(session, subject, conv, data.spaceId)
        view = await space_service.get(session, subject, data.spaceId)
    except SpaceError as error:
        refuse(error)
    return ApiResponse(data=space_response(view), meta=_meta())


@router.delete("/conversations/{conversation_id}/space", status_code=status.HTTP_204_NO_CONTENT)
async def take_conversation_out_of_space(
    conversation_id: UUID,
    user: UserInfo = Depends(require_capability(Capability.CHAT_SEND)),
    session: AsyncSession = Depends(get_org_db_session),
) -> Response:
    try:
        await space_service.take_out(session, authorization_subject(user), conversation_id)
    except SpaceError as error:
        refuse(error)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
