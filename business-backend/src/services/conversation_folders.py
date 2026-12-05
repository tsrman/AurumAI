"""A user's own folders for their conversations: two levels, owner only."""

from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.conversation import Conversation
from src.models.conversation_folder import ConversationFolder, ConversationFolderItem
from src.models.data_identity import ConversationIdentity

MAX_FOLDERS = 200


class FolderError(Exception):
    status = 422
    code = "folder_invalid"
    message = "The folder change is not allowed"


class FolderNotFound(FolderError):
    status = 404
    code = "folder_not_found"
    message = "Folder not found"


class FolderNameTaken(FolderError):
    status = 409
    code = "folder_name_taken"
    message = "A folder with this name already exists here"


class FolderLimit(FolderError):
    status = 409
    code = "folder_limit"
    message = "The folder limit is reached"


class FolderTooDeep(FolderError):
    code = "folder_too_deep"
    message = "Folders nest one level deep"


class ConversationFolderService:
    async def _lock(self, session: AsyncSession, user: UUID) -> None:
        """Serializes one user's folder writes until commit: two concurrent moves must not
        each pass the depth check and together build a third level or a cycle."""
        await session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(f"conversation-folders:{user}", 0)))
        )

    async def _owned(self, session: AsyncSession, org: UUID, user: UUID) -> list[ConversationFolder]:
        rows = await session.scalars(
            select(ConversationFolder)
            .where(ConversationFolder.org_id == org, ConversationFolder.user_id == user)
            .order_by(func.lower(ConversationFolder.name), ConversationFolder.id)
        )
        return list(rows)

    @staticmethod
    def _find(folders: list[ConversationFolder], folder: UUID) -> ConversationFolder:
        for row in folders:
            if row.id == folder:
                return row
        raise FolderNotFound

    def _check_place(
        self,
        folders: list[ConversationFolder],
        name: str,
        parent: UUID | None,
        moving: UUID | None = None,
    ) -> None:
        if parent is not None:
            if parent == moving:
                raise FolderTooDeep
            if self._find(folders, parent).parent_id is not None:
                raise FolderTooDeep
            if any(row.parent_id == moving for row in folders if moving is not None):
                raise FolderTooDeep
        if any(
            row.id != moving and row.parent_id == parent and row.name.lower() == name.lower()
            for row in folders
        ):
            raise FolderNameTaken

    async def list_with_counts(
        self, session: AsyncSession, org: UUID, user: UUID
    ) -> list[tuple[ConversationFolder, int]]:
        counted = await session.execute(
            select(ConversationFolderItem.folder_id, func.count())
            .join(
                ConversationIdentity,
                ConversationIdentity.id == ConversationFolderItem.conversation_id,
            )
            .join(Conversation, Conversation.id == ConversationFolderItem.conversation_id)
            .where(
                ConversationFolderItem.org_id == org,
                ConversationFolderItem.user_id == user,
                ConversationIdentity.lifecycle == "active",
                Conversation.org_id == org,
                Conversation.status != "deleted",
            )
            .group_by(ConversationFolderItem.folder_id)
        )
        counts: dict[UUID, int] = {row[0]: row[1] for row in counted}
        return [(row, counts.get(row.id, 0)) for row in await self._owned(session, org, user)]

    async def create(
        self, session: AsyncSession, org: UUID, user: UUID, name: str, parent: UUID | None
    ) -> ConversationFolder:
        await self._lock(session, user)
        folders = await self._owned(session, org, user)
        if len(folders) >= MAX_FOLDERS:
            raise FolderLimit
        self._check_place(folders, name, parent)
        folder = ConversationFolder(org_id=org, user_id=user, name=name, parent_id=parent)
        session.add(folder)
        await session.commit()
        return folder

    async def update(
        self,
        session: AsyncSession,
        org: UUID,
        user: UUID,
        folder_id: UUID,
        *,
        name: str | None,
        move: bool,
        parent: UUID | None,
    ) -> ConversationFolder:
        await self._lock(session, user)
        folders = await self._owned(session, org, user)
        folder = self._find(folders, folder_id)
        wanted_name = name if name is not None else folder.name
        wanted_parent = parent if move else folder.parent_id
        self._check_place(folders, wanted_name, wanted_parent, moving=folder.id)
        folder.name = wanted_name
        folder.parent_id = wanted_parent
        await session.commit()
        return folder

    async def delete(self, session: AsyncSession, org: UUID, user: UUID, folder_id: UUID) -> None:
        """Subfolders and memberships go with it by cascade; the conversations stay."""
        await self._lock(session, user)
        self._find(await self._owned(session, org, user), folder_id)
        await session.execute(
            delete(ConversationFolder).where(
                ConversationFolder.org_id == org,
                ConversationFolder.user_id == user,
                ConversationFolder.id == folder_id,
            )
        )
        await session.commit()

    async def assign(
        self,
        session: AsyncSession,
        org: UUID,
        user: UUID,
        conversation: UUID,
        folder_id: UUID | None,
    ) -> None:
        """The caller has checked that the conversation is the user's and active."""
        await self._lock(session, user)
        if folder_id is None:
            await session.execute(
                delete(ConversationFolderItem).where(
                    ConversationFolderItem.org_id == org,
                    ConversationFolderItem.user_id == user,
                    ConversationFolderItem.conversation_id == conversation,
                )
            )
        else:
            self._find(await self._owned(session, org, user), folder_id)
            await session.execute(
                insert(ConversationFolderItem)
                .values(org_id=org, user_id=user, conversation_id=conversation, folder_id=folder_id)
                .on_conflict_do_update(
                    index_elements=["org_id", "conversation_id"], set_={"folder_id": folder_id}
                )
            )
        await session.commit()

    async def folders_of(
        self, session: AsyncSession, org: UUID, conversations: list[UUID]
    ) -> dict[UUID, UUID]:
        if not conversations:
            return {}
        rows = await session.execute(
            select(ConversationFolderItem.conversation_id, ConversationFolderItem.folder_id).where(
                ConversationFolderItem.org_id == org,
                ConversationFolderItem.conversation_id.in_(conversations),
            )
        )
        return {row[0]: row[1] for row in rows}


conversation_folder_service = ConversationFolderService()
