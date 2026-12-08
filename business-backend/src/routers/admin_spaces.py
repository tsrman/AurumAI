"""The administrator's view of team spaces: how many people and conversations each has, and
repair when a space has lost its manager. No titles and no content, so the right to repair a
space is not a right to read it."""

import uuid
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.auth import UserInfo
from src.core.authorization_dependencies import authorization_subject, require_org_admin
from src.core.dependencies import get_org_db_session
from src.routers.spaces import member_response, refuse
from src.schemas.common import ApiResponse, Meta, Pagination
from src.schemas.conversation_share import SharedUser
from src.schemas.space import AdminSpaceResponse, NewManager, SpaceMemberResponse
from src.services.spaces import SpaceError, space_service

router = APIRouter()


def _meta() -> Meta:
    return Meta(requestId=f"req_{uuid.uuid4().hex}", timestamp=datetime.now(timezone.utc).isoformat())


@router.get("/spaces")
async def list_spaces(
    limit: int = Query(default=50, ge=1, le=200),
    cursor: UUID | None = None,
    user: UserInfo = Depends(require_org_admin),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[list[AdminSpaceResponse]]:
    rows = await space_service.directory(session, authorization_subject(user).org_id, limit, cursor)
    data = [
        AdminSpaceResponse(
            id=str(space.id),
            name=space.name,
            creator=(
                SharedUser(id=str(creator.id), name=creator.full_name or creator.email, email=creator.email)
                if creator
                else None
            ),
            memberCount=members,
            managerCount=managers,
            conversationCount=conversations,
            createdAt=space.created_at.isoformat(),
        )
        for space, creator, members, managers, conversations in rows[:limit]
    ]
    more = len(rows) > limit
    return ApiResponse(data=data, meta=_meta(), pagination=Pagination(cursor=data[-1].id if more else None, hasMore=more))


@router.get("/spaces/{space_id}/members")
async def list_space_members(
    space_id: UUID,
    user: UserInfo = Depends(require_org_admin),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[list[SpaceMemberResponse]]:
    try:
        rows = await space_service.members_as_admin(session, authorization_subject(user).org_id, space_id)
    except SpaceError as error:
        refuse(error)
    return ApiResponse(data=[member_response(row) for row in rows], meta=_meta())


@router.post("/spaces/{space_id}/managers", status_code=status.HTTP_204_NO_CONTENT)
async def name_space_manager(
    space_id: UUID,
    body: NewManager,
    user: UserInfo = Depends(require_org_admin),
    session: AsyncSession = Depends(get_org_db_session),
) -> Response:
    try:
        await space_service.name_manager(session, authorization_subject(user), space_id, body.userId)
    except SpaceError as error:
        refuse(error)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/spaces/{space_id}/members/{member_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_space_member(
    space_id: UUID,
    member_id: UUID,
    user: UserInfo = Depends(require_org_admin),
    session: AsyncSession = Depends(get_org_db_session),
) -> Response:
    try:
        await space_service.remove_member_as_admin(session, authorization_subject(user), space_id, member_id)
    except SpaceError as error:
        refuse(error)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/spaces/{space_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_space(
    space_id: UUID,
    user: UserInfo = Depends(require_org_admin),
    session: AsyncSession = Depends(get_org_db_session),
) -> Response:
    try:
        await space_service.delete_as_admin(session, authorization_subject(user), space_id)
    except SpaceError as error:
        refuse(error)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
