"""Sharing a conversation. Reading a shared one goes through the ordinary routes."""

import uuid
from datetime import datetime, timezone
from typing import NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.auth import UserInfo, get_current_user
from src.core.authorization_dependencies import authorization_subject, require_any_capability, require_capability
from src.core.capability_catalog import Capability
from src.core.dependencies import get_org_db_session
from src.core.exceptions import PlatformException
from src.models.conversation import Conversation
from src.models.conversation_share import ConversationShare
from src.models.user import User
from src.repositories.conversation_repository import conversation_repository
from src.routers.chat import (
    _conv_response,
    _get_owned_conversation,
    _hermes_conversations,
    _message_counts,
    _readable_conversation,
    _spaces_of,
)
from src.schemas.common import ApiResponse, Meta, Pagination
from src.schemas.conversation_share import (
    CopiedConversationResponse,
    CopyRequest,
    SharedConversationResponse,
    SharedGroup,
    SharedUser,
    ShareRecipientMatches,
    ShareRecipients,
    ShareResponse,
)
from src.services.authorization import authorization_service
from src.services.conversation_access import conversation_access
from src.services.conversation_copy import CopyError, conversation_copy_service
from src.services.conversation_shares import ShareError, ShareRoleConflict, ShareRow, conversation_share_service
from src.services.organization_model_settings import organization_model_settings_service
from src.services.people import names_of

router = APIRouter()


def _meta() -> Meta:
    return Meta(requestId=f"req_{uuid.uuid4().hex}", timestamp=datetime.now(timezone.utc).isoformat())


def refuse(error: ShareError) -> NoReturn:
    raise PlatformException(error.code, error.message, error.status) from None


def _person(user: User) -> SharedUser:
    return SharedUser(id=str(user.id), name=user.full_name or user.email, email=user.email)


def share_response(row: ShareRow) -> ShareResponse:
    share, user, group = row
    return ShareResponse(
        id=str(share.id),
        role="participant" if share.role == "participant" else "viewer",
        user=_person(user) if user else None,
        group=SharedGroup(id=str(group.id), name=group.name) if group else None,
        createdAt=share.created_at.isoformat(),
    )


async def _listing(session: AsyncSession, org: UUID, conversation_id: UUID) -> ApiResponse[list[ShareResponse]]:
    rows = await conversation_share_service.list(session, org, conversation_id)
    return ApiResponse(data=[share_response(row) for row in rows], meta=_meta())


@router.get("/share-recipients")
async def search_share_recipients(
    search: str = Query(max_length=200),
    # People are looked up to share a conversation and to fill a space.
    user: UserInfo = Depends(require_any_capability(Capability.CONVERSATIONS_SHARE, Capability.SPACES_CREATE)),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[ShareRecipientMatches]:
    needle = search.strip()
    if len(needle) < 2:
        raise PlatformException("share_search_too_short", "Type at least two characters", 422)
    users, groups = await conversation_share_service.search_recipients(session, authorization_subject(user), needle)
    return ApiResponse(
        data=ShareRecipientMatches(
            users=[_person(found) for found in users],
            groups=[SharedGroup(id=str(group.id), name=group.name) for group in groups],
        ),
        meta=_meta(),
    )


@router.get("/shared-conversations")
async def list_shared_conversations(
    limit: int = Query(default=20, ge=1, le=100),
    cursor: UUID | None = None,
    user: UserInfo = Depends(get_current_user),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[list[SharedConversationResponse]]:
    """What others have shared with the caller, by latest activity."""
    subject = authorization_subject(user)
    conversations: list[Conversation] = []
    has_more = False
    if await authorization_service.has_capability(session, subject, Capability.CHAT_SEND):
        conversations, has_more = await conversation_repository.list_shared(
            session, subject, limit, str(cursor) if cursor else None
        )
    temperature = await organization_model_settings_service.default_temperature(session, subject.org_id)
    hermes = await _hermes_conversations(session, user.org_id or "", [c.id for c in conversations])
    owners = await names_of(session, subject.org_id, [c.user_id for c in conversations])
    counts = await _message_counts(session, user, [c.id for c in conversations])
    roles = await conversation_access.roles_of(session, subject, [c.id for c in conversations])
    spaces = await _spaces_of(session, user, [c.id for c in conversations])
    data = []
    for conv in conversations:
        described = _conv_response(
            conv, temperature, hermes=conv.id in hermes, messages=counts.get(conv.id, 0), space=spaces.get(conv.id)
        ).model_dump()
        described["agentDefinitionId"] = None
        data.append(SharedConversationResponse(**described, owner=owners[conv.user_id], access="participant" if roles[conv.id].value == "participant" else "viewer"))
    return ApiResponse(
        data=data,
        meta=_meta(),
        pagination=Pagination(
            cursor=str(conversations[-1].id) if conversations and has_more else None, hasMore=has_more
        ),
    )


@router.post("/conversations/{conversation_id}/copy", status_code=status.HTTP_201_CREATED)
async def copy_conversation(
    conversation_id: str,
    data: CopyRequest | None = None,
    user: UserInfo = Depends(require_capability(Capability.CHAT_SEND)),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[CopiedConversationResponse]:
    """A private copy of one's own or a shared conversation, to continue in."""
    if user.raw_claims.get("type") == "session":
        raise HTTPException(status_code=403, detail="Access denied")
    source, _ = await _readable_conversation(session, conversation_id, user)
    source_id = str(source.id)

    async def still_readable() -> bool:
        try:
            await _readable_conversation(session, source_id, user)
        except HTTPException:
            return False
        return True

    subject = authorization_subject(user)
    try:
        copied = await conversation_copy_service.copy(
            session, subject, source, still_readable, title=data.title if data else None
        )
    except CopyError as error:
        raise PlatformException(error.code, error.message, error.status) from None
    temperature = await organization_model_settings_service.default_temperature(session, subject.org_id)
    copy_id = copied.conversation.id
    counts = await _message_counts(session, user, [copy_id])
    return ApiResponse(
        data=CopiedConversationResponse(
            **_conv_response(copied.conversation, temperature, messages=counts.get(copy_id, 0)).model_dump(),
            copiedFrom=source_id,
            replacedModel=copied.replaced_model,
        ),
        meta=_meta(),
    )


@router.get("/conversations/{conversation_id}/shares")
async def list_shares(
    conversation_id: str,
    user: UserInfo = Depends(get_current_user),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[list[ShareResponse]]:
    conv = await _get_owned_conversation(session, conversation_id, user)
    return await _listing(session, conv.org_id, conv.id)


@router.put("/conversations/{conversation_id}/shares")
async def replace_shares(
    conversation_id: str,
    data: ShareRecipients,
    user: UserInfo = Depends(get_current_user),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[list[ShareResponse]]:
    conv = await _get_owned_conversation(session, conversation_id, user, write=True)
    org, conv_id = conv.org_id, conv.id
    readers = [("user", i) for i in data.userIds] + [("group", i) for i in data.groupIds]
    writers = [("user", i) for i in data.participantUserIds] + [("group", i) for i in data.participantGroupIds]
    if len(set(readers) | set(writers)) != len(readers) + len(writers):
        refuse(ShareRoleConflict())
    roles = {**dict.fromkeys(readers, "viewer"), **dict.fromkeys(writers, "participant")}
    hermes = conv.id in await _hermes_conversations(session, str(org), [conv.id])
    try:
        await conversation_share_service.replace(session, authorization_subject(user), conv, roles, hermes=hermes)
    except ShareError as error:
        refuse(error)
    return await _listing(session, org, conv_id)


@router.delete("/conversations/{conversation_id}/shares/{share_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_share(
    conversation_id: str,
    share_id: UUID,
    user: UserInfo = Depends(get_current_user),
    session: AsyncSession = Depends(get_org_db_session),
) -> Response:
    conv = await _get_owned_conversation(session, conversation_id, user, write=True)
    share = await session.scalar(
        select(ConversationShare).where(
            ConversationShare.org_id == conv.org_id,
            ConversationShare.conversation_id == conv.id,
            ConversationShare.id == share_id,
        )
    )
    try:
        await conversation_share_service.revoke(session, authorization_subject(user), share)
    except ShareError as error:
        refuse(error)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
