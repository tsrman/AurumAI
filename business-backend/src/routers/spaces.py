"""Team spaces and their members. What a space's conversations let a member do is decided
where conversations are read, not here."""

import uuid
from datetime import datetime, timezone
from typing import NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.auth import UserInfo
from src.core.authorization_dependencies import authorization_subject, require_capability
from src.core.capability_catalog import Capability
from src.core.dependencies import get_org_db_session
from src.core.exceptions import PlatformException
from src.schemas.common import ApiResponse, Meta
from src.schemas.conversation_share import SharedGroup, SharedUser
from src.schemas.space import SpaceMemberResponse, SpaceMembers, SpaceName, SpaceResponse
from src.services.spaces import MemberRow, SpaceError, SpaceRoleConflict, SpaceView, space_service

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
