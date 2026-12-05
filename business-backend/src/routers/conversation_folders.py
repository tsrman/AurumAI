"""A user's own conversation folders. Filing a conversation is in routers/chat.py."""

import uuid
from datetime import datetime, timezone
from typing import NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.auth import UserInfo, get_current_user
from src.core.dependencies import get_org_db_session
from src.core.exceptions import PlatformException
from src.models.conversation_folder import ConversationFolder
from src.schemas.common import ApiResponse, Meta
from src.schemas.conversation_folder import FolderCreate, FolderResponse, FolderUpdate
from src.services.conversation_folders import FolderError, conversation_folder_service

router = APIRouter()


def _meta() -> Meta:
    return Meta(requestId=f"req_{uuid.uuid4().hex}", timestamp=datetime.now(timezone.utc).isoformat())


def refuse(error: FolderError) -> NoReturn:
    raise PlatformException(error.code, error.message, error.status) from None


def _owner(user: UserInfo) -> tuple[UUID, UUID]:
    return UUID(user.org_id or ""), UUID(user.user_id)


def _response(folder: ConversationFolder, count: int = 0) -> FolderResponse:
    return FolderResponse(
        id=str(folder.id),
        name=folder.name,
        parentId=str(folder.parent_id) if folder.parent_id else None,
        conversationCount=count,
    )


@router.get("/conversation-folders")
async def list_folders(
    user: UserInfo = Depends(get_current_user),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[list[FolderResponse]]:
    rows = await conversation_folder_service.list_with_counts(session, *_owner(user))
    return ApiResponse(data=[_response(folder, count) for folder, count in rows], meta=_meta())


@router.post("/conversation-folders", status_code=status.HTTP_201_CREATED)
async def create_folder(
    data: FolderCreate,
    user: UserInfo = Depends(get_current_user),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[FolderResponse]:
    try:
        folder = await conversation_folder_service.create(session, *_owner(user), data.name, data.parentId)
    except FolderError as error:
        refuse(error)
    return ApiResponse(data=_response(folder), meta=_meta())


@router.patch("/conversation-folders/{folder_id}")
async def update_folder(
    folder_id: UUID,
    data: FolderUpdate,
    user: UserInfo = Depends(get_current_user),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[FolderResponse]:
    org, owner = _owner(user)
    try:
        folder = await conversation_folder_service.update(
            session,
            org,
            owner,
            folder_id,
            name=data.name,
            move="parentId" in data.model_fields_set,
            parent=data.parentId,
        )
    except FolderError as error:
        refuse(error)
    counts = {row.id: count for row, count in await conversation_folder_service.list_with_counts(session, org, owner)}
    return ApiResponse(data=_response(folder, counts.get(folder.id, 0)), meta=_meta())


@router.delete("/conversation-folders/{folder_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_folder(
    folder_id: UUID,
    user: UserInfo = Depends(get_current_user),
    session: AsyncSession = Depends(get_org_db_session),
) -> Response:
    try:
        await conversation_folder_service.delete(session, *_owner(user), folder_id)
    except FolderError as error:
        refuse(error)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
