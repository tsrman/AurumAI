"""The administrator's view of sharing: who shares with whom, and revocation. No titles
and no content, so the right to revoke is not a right to read."""

import uuid
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy import func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from src.core.auth import UserInfo
from src.core.authorization_dependencies import authorization_subject, require_org_admin
from src.core.dependencies import get_org_db_session
from src.models.conversation import Conversation
from src.models.conversation_share import ConversationShare
from src.models.data_identity import ConversationIdentity
from src.models.group import Group
from src.models.user import User
from src.routers.conversation_shares import refuse, share_response
from src.schemas.common import ApiResponse, Meta, Pagination
from src.schemas.conversation_share import AdminShareResponse, SharedUser
from src.services.conversation_shares import ShareError, conversation_share_service

router = APIRouter()


def _meta() -> Meta:
    return Meta(requestId=f"req_{uuid.uuid4().hex}", timestamp=datetime.now(timezone.utc).isoformat())


@router.get("/conversation-shares")
async def list_conversation_shares(
    limit: int = Query(default=50, ge=1, le=200),
    cursor: UUID | None = None,
    user: UserInfo = Depends(require_org_admin),
    session: AsyncSession = Depends(get_org_db_session),
) -> ApiResponse[list[AdminShareResponse]]:
    org = authorization_subject(user).org_id
    owner, recipient = aliased(User), aliased(User)
    statement = (
        select(ConversationShare, owner, recipient, Group)
        .join(
            ConversationIdentity,
            (ConversationIdentity.org_id == ConversationShare.org_id)
            & (ConversationIdentity.id == ConversationShare.conversation_id),
        )
        # Nobody reads a deleted conversation, so its shares are nothing to look after. An
        # archived one is listed: its shares apply again once it is restored.
        .join(
            Conversation,
            (Conversation.org_id == ConversationIdentity.org_id) & (Conversation.id == ConversationIdentity.id),
            isouter=True,
        )
        .join(owner, (owner.org_id == ConversationShare.org_id) & (owner.id == ConversationIdentity.user_id))
        .outerjoin(recipient, (recipient.org_id == ConversationShare.org_id) & (recipient.id == ConversationShare.user_id))
        .outerjoin(Group, (Group.org_id == ConversationShare.org_id) & (Group.id == ConversationShare.group_id))
        .where(ConversationShare.org_id == org, func.coalesce(Conversation.status, "") != "deleted")
    )
    if cursor is not None:
        after = (
            await session.execute(
                select(ConversationShare.created_at, ConversationShare.id).where(
                    ConversationShare.org_id == org, ConversationShare.id == cursor
                )
            )
        ).one_or_none()
        # A cursor whose share has just been revoked starts the list again.
        if after is not None:
            statement = statement.where(
                tuple_(ConversationShare.created_at, ConversationShare.id) < tuple_(*after)
            )
    rows = (
        await session.execute(
            statement.order_by(ConversationShare.created_at.desc(), ConversationShare.id.desc()).limit(limit + 1)
        )
    ).all()
    data = []
    for share, owned_by, shared_to, group in rows[:limit]:
        described = share_response((share, shared_to, group))
        data.append(
            AdminShareResponse(
                **described.model_dump(),
                conversationId=str(share.conversation_id),
                owner=SharedUser(id=str(owned_by.id), name=owned_by.full_name or owned_by.email, email=owned_by.email),
            )
        )
    more = len(rows) > limit
    return ApiResponse(data=data, meta=_meta(), pagination=Pagination(cursor=data[-1].id if more else None, hasMore=more))


@router.delete("/conversation-shares/{share_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_conversation_share(
    share_id: UUID,
    user: UserInfo = Depends(require_org_admin),
    session: AsyncSession = Depends(get_org_db_session),
) -> Response:
    subject = authorization_subject(user)
    share = await session.scalar(
        select(ConversationShare).where(ConversationShare.org_id == subject.org_id, ConversationShare.id == share_id)
    )
    try:
        await conversation_share_service.revoke(session, subject, share)
    except ShareError as error:
        refuse(error)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
