from typing import List, Literal, Optional, Tuple
from uuid import UUID
from sqlalchemy import Select, select, desc, func, and_, or_
from sqlalchemy.ext.asyncio import AsyncSession
from src.core.authorization_types import AuthorizationSubject
from src.models.conversation import Conversation
from src.models.conversation_share import ConversationShare
from src.models.conversation_folder import ConversationFolderItem
from src.models.data_identity import ConversationIdentity
from src.models.space import SpaceConversation
from src.repositories.base import BaseRepository
from src.services.conversation_access import in_my_spaces, shared_with


class ConversationRepository(BaseRepository[Conversation]):
    def __init__(self) -> None:
        super().__init__(Conversation)

    async def get(self, session: AsyncSession, obj_id: str) -> Optional[Conversation]:
        try:
            key = UUID(obj_id)
        except (ValueError, TypeError, AttributeError):
            return None
        timestamp = await session.scalar(select(ConversationIdentity.created_at).where(ConversationIdentity.id == key, ConversationIdentity.lifecycle == "active"))
        if timestamp is None:
            return None
        return await session.get(Conversation, {"id": key, "created_at": timestamp})

    async def list_by_user(
        self,
        session: AsyncSession,
        user_id: str,
        org_id: str,
        limit: int = 20,
        cursor: Optional[str] = None,
        folder: UUID | Literal["none"] | None = None,
    ) -> Tuple[List[Conversation], bool]:
        stmt = select(Conversation).join(ConversationIdentity, ConversationIdentity.id == Conversation.id).where(
            ConversationIdentity.lifecycle == "active",
            Conversation.user_id == user_id,
            Conversation.org_id == org_id,
            Conversation.status != "deleted",
        )

        if folder is not None:
            filed = select(ConversationFolderItem.conversation_id).where(
                ConversationFolderItem.org_id == org_id, ConversationFolderItem.user_id == user_id
            )
            if folder == "none":
                stmt = stmt.where(Conversation.id.not_in(filed))
            else:
                stmt = stmt.where(Conversation.id.in_(filed.where(ConversationFolderItem.folder_id == folder)))

        return await self._by_activity(session, stmt, limit, cursor)

    async def list_shared(
        self,
        session: AsyncSession,
        subject: AuthorizationSubject,
        limit: int = 20,
        cursor: Optional[str] = None,
    ) -> Tuple[List[Conversation], bool]:
        """Conversations of others that name this person in a share."""
        stmt = select(Conversation).join(ConversationIdentity, ConversationIdentity.id == Conversation.id).where(
            ConversationIdentity.lifecycle == "active",
            Conversation.org_id == subject.org_id,
            Conversation.user_id != subject.user_id,
            Conversation.status != "deleted",
            or_(
                Conversation.id.in_(select(ConversationShare.conversation_id).where(shared_with(subject))),
                Conversation.id.in_(select(SpaceConversation.conversation_id).where(in_my_spaces(subject))),
            ),
        )
        return await self._by_activity(session, stmt, limit, cursor)

    async def list_in_space(
        self,
        session: AsyncSession,
        org_id: UUID,
        space_id: UUID,
        limit: int = 20,
        cursor: Optional[str] = None,
    ) -> Tuple[List[Conversation], bool]:
        """The conversations in a space, by latest activity. Who may see them is the caller's to check."""
        stmt = select(Conversation).join(ConversationIdentity, ConversationIdentity.id == Conversation.id).where(
            ConversationIdentity.lifecycle == "active",
            Conversation.org_id == org_id,
            Conversation.status != "deleted",
            Conversation.id.in_(
                select(SpaceConversation.conversation_id).where(
                    SpaceConversation.org_id == org_id, SpaceConversation.space_id == space_id
                )
            ),
        )
        return await self._by_activity(session, stmt, limit, cursor)

    async def _by_activity(
        self, session: AsyncSession, stmt: Select[tuple[Conversation]], limit: int, cursor: Optional[str]
    ) -> Tuple[List[Conversation], bool]:
        # Sort by last activity, falling back to creation time for conversations
        # that haven't had a message yet (last_message_at is null until then).
        sort_key = func.coalesce(Conversation.last_message_at, Conversation.created_at)
        if cursor:
            try:
                cursor_conv = await self.get(session, cursor)
            except ValueError:
                cursor_conv = None
            if cursor_conv is not None:
                cursor_sort_key = cursor_conv.last_message_at or cursor_conv.created_at
                stmt = stmt.where(
                    or_(
                        sort_key < cursor_sort_key,
                        and_(sort_key == cursor_sort_key, Conversation.id < cursor_conv.id),
                    )
                )

        stmt = stmt.order_by(desc(sort_key), desc(Conversation.id)).limit(limit + 1)
        result = await session.execute(stmt)
        rows = list(result.scalars().all())
        has_more = len(rows) > limit
        return rows[:limit], has_more


conversation_repository = ConversationRepository()
