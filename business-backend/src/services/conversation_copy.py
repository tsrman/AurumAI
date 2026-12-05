"""A private copy of a conversation, for its owner or someone it is shared with.

The copy takes the messages and what they show: its images and files become the copier's
own uploads, under keys of the new conversation. It takes none of what the source's owner
arranged or ran: prompt, agent, knowledge, skills, previews, sources or workflow state.
"""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.authorization_types import AuthorizationSubject
from src.models.conversation import Conversation
from src.models.conversation_file import ConversationFile
from src.models.conversation_image import ConversationImage
from src.models.data_identity import ConversationIdentity
from src.models.message import Message
from src.models.organization_settings import OrganizationSettings
from src.repositories.conversation_repository import conversation_repository
from src.repositories.message_repository import message_repository
from src.services.file_uploads import (
    MAX_UPLOAD_BYTES_PER_CONVERSATION,
    MAX_UPLOADS_PER_CONVERSATION,
    uploaded_file_key,
)
from src.services.conversation_files import FileKind
from src.services.image_uploads import uploaded_image_key
from src.services.model_access import allowed_model_ids
from src.services.object_storage import object_storage

logger = logging.getLogger(__name__)

MAX_COPY_MESSAGES = 2000
# A copy's files count as its owner's uploads, and every upload goes into a new sandbox.
MAX_COPY_FILES = MAX_UPLOADS_PER_CONVERSATION
MAX_COPY_BYTES = MAX_UPLOAD_BYTES_PER_CONVERSATION
TITLE_SUFFIX = " (copy)"
_TITLE_LENGTH = 500
_PAGE = 500
# What of a message's own notes stays true in another conversation.
_KEPT_EXTRA = ("failed", "faithfulness_score", "faithfulness_reason")


class CopyError(Exception):
    status = 422
    code = "copy_refused"
    message = "The conversation cannot be copied"


class TooManyMessages(CopyError):
    code = "copy_too_many_messages"
    message = f"A copy holds at most {MAX_COPY_MESSAGES} messages"


class TooManyFiles(CopyError):
    code = "copy_too_many_files"
    message = f"A copy holds at most {MAX_COPY_FILES} files"


class TooLarge(CopyError):
    code = "copy_too_large"
    message = f"A copy holds at most {MAX_COPY_BYTES // (1024 * 1024)} MB of images and files"


class ModelUnavailable(CopyError):
    status = 409
    code = "copy_model_unavailable"
    message = "You may use neither the conversation's model nor the organization's default"


class SourceUnavailable(CopyError):
    status = 404
    code = "copy_source_unavailable"
    message = "The conversation is no longer available to copy"


class StorageFailed(CopyError):
    status = 502
    code = "copy_storage_failed"
    message = "The images and files could not be copied. Try again"


class CopyStorage(Protocol):
    async def copy(self, source: str, key: str) -> None: ...

    async def delete(self, key: str) -> None: ...


@dataclass(frozen=True, slots=True)
class CopiedConversation:
    conversation: Conversation
    replaced_model: str | None


@dataclass(frozen=True, slots=True)
class _Attachment:
    id: UUID
    source_key: str
    key: str
    turn_id: UUID
    values: dict[str, Any]


def _ids(raw: object) -> list[str]:
    return [str(item) for item in raw] if isinstance(raw, list) else []


def _files(raw: object) -> list[dict[str, Any]]:
    return [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []


def _extra(source: dict[str, Any], images: dict[str, str], files: dict[str, str]) -> dict[str, Any]:
    extra = {key: source[key] for key in _KEPT_EXTRA if key in source}
    shown = [images[i] for i in _ids(source.get("image_ids")) if i in images]
    if shown:
        extra["image_ids"] = shown
    attached = [
        {**item, "fileId": files[str(item.get("fileId"))]}
        for item in _files(source.get("files"))
        if str(item.get("fileId")) in files
    ]
    if attached:
        extra["files"] = attached
    return extra


def _message(source: dict[str, Any], **placed: Any) -> Message:
    # Tokens and cost stay zero: the usage was counted where it happened.
    return Message(tokens_in=0, tokens_out=0, cost_usd=0, **source, **placed)


async def _commit(session: AsyncSession) -> None:
    await session.commit()


class ConversationCopyService:
    async def copy(
        self,
        session: AsyncSession,
        subject: AuthorizationSubject,
        source: Conversation,
        still_readable: Callable[[], Awaitable[bool]],
        *,
        title: str | None = None,
    ) -> CopiedConversation:
        """Copies a conversation the caller may read. `still_readable` is asked again just
        before the copy is written, since copying the objects takes time."""
        storage: CopyStorage = object_storage
        org, source_id = subject.org_id, source.id
        if title is None and source.title is not None:
            title = source.title[: _TITLE_LENGTH - len(TITLE_SUFFIX)] + TITLE_SUFFIX
        model, replaced = await self._model(session, subject, source.model)
        messages = await self._messages(session, source_id)
        new_id = uuid.uuid4()
        images, files = await self._attachments(session, org, source_id, new_id, messages)
        # Nothing stays locked or open in the database while the objects are copied.
        await session.commit()

        written: list[str] = []
        try:
            for attachment in (*images.values(), *files.values()):
                # Listed first: a failed write may still have left an object.
                written.append(attachment.key)
                try:
                    await storage.copy(attachment.source_key, attachment.key)
                except Exception as error:
                    logger.warning("conversation copy: object copy failed", exc_info=True)
                    raise StorageFailed from error
            if not await still_readable():
                raise SourceUnavailable
            await self._write(session, subject, new_id, source_id, title, model, messages, images, files)
        except BaseException:
            await session.rollback()
            await asyncio.shield(self._discard(storage, written))
            raise
        try:
            await _commit(session)
        except BaseException:
            # The commit may have happened. Objects go only when the copy surely did not.
            if await self._absent(session, new_id):
                await asyncio.shield(self._discard(storage, written))
            else:
                logger.error("conversation copy %s: commit unclear, its objects are kept", new_id)
            raise
        copied = await conversation_repository.get(session, str(new_id))
        assert copied is not None
        return CopiedConversation(copied, replaced)

    async def _model(
        self, session: AsyncSession, subject: AuthorizationSubject, wanted: str
    ) -> tuple[str, str | None]:
        default = await session.scalar(
            select(OrganizationSettings.default_model).where(OrganizationSettings.org_id == subject.org_id)
        )
        allowed = await allowed_model_ids(
            session,
            str(subject.org_id),
            [wanted, *([default] if default else [])],
            user_id=str(subject.user_id),
            role=subject.role,
        )
        if wanted in allowed:
            return wanted, None
        if default and default in allowed:
            return default, wanted
        raise ModelUnavailable

    async def _messages(self, session: AsyncSession, source_id: UUID) -> list[dict[str, Any]]:
        """The source's messages as plain values, in the order they are read in."""
        found: list[dict[str, Any]] = []
        cursor: str | None = None
        while True:
            page = await message_repository.list_by_conversation(session, str(source_id), limit=_PAGE, cursor=cursor)
            found += [
                dict(
                    turn_id=m.turn_id,
                    user_id=m.user_id,
                    role=m.role,
                    content=m.content,
                    model=m.model,
                    tool_calls=m.tool_calls,
                    tool_results=m.tool_results,
                    extra=dict(m.extra or {}),
                )
                for m in page
            ]
            if len(found) > MAX_COPY_MESSAGES:
                raise TooManyMessages
            if len(page) < _PAGE:
                return found
            cursor = str(page[-1].id)

    async def _attachments(
        self, session: AsyncSession, org: UUID, source_id: UUID, new_id: UUID, messages: list[dict[str, Any]]
    ) -> tuple[dict[str, _Attachment], dict[str, _Attachment]]:
        """The sent images and files the messages show, by their old id, each with its new
        id and key. Listed in the order the messages first show them."""
        turns = {m["turn_id"]: uuid.uuid4() for m in messages if m["turn_id"] is not None}
        shown_images: dict[str, None] = {}
        shown_files: dict[str, None] = {}
        for m in messages:
            m["turn_id"] = turns.get(m["turn_id"])
            shown_images.update(dict.fromkeys(_ids(m["extra"].get("image_ids"))))
            shown_files.update(dict.fromkeys(str(f.get("fileId")) for f in _files(m["extra"].get("files"))))
        image_rows = {
            str(row.id): row
            for row in await session.scalars(
                select(ConversationImage).where(
                    ConversationImage.org_id == org,
                    ConversationImage.conversation_id == source_id,
                    ConversationImage.turn_id.in_(tuple(turns)),
                )
            )
        }
        file_rows = {
            str(row.id): row
            for row in await session.scalars(
                select(ConversationFile).where(
                    ConversationFile.org_id == org,
                    ConversationFile.conversation_id == source_id,
                    ConversationFile.turn_id.in_(tuple(turns)),
                )
            )
        }
        images: dict[str, _Attachment] = {}
        for old in shown_images:
            if (image := image_rows.get(old)) is None:
                continue
            new = uuid.uuid4()
            images[old] = _Attachment(
                new,
                image.storage_key,
                uploaded_image_key(org, new_id, new, image.storage_key.rsplit(".", 1)[1]),
                turns[image.turn_id],
                dict(content_type=image.content_type, size_bytes=image.size_bytes, width=image.width, height=image.height),
            )
        files: dict[str, _Attachment] = {}
        for old in shown_files:
            if (file := file_rows.get(old)) is None:
                continue
            new = uuid.uuid4()
            kind = FileKind(file.content_type, file.storage_key.rsplit(".", 1)[1])
            files[old] = _Attachment(
                new,
                file.storage_key,
                uploaded_file_key(org, new_id, new, kind),
                turns[file.turn_id],
                dict(name=file.name, content_type=file.content_type, size_bytes=file.size_bytes, sha256=file.sha256),
            )
        if len(files) > MAX_COPY_FILES:
            raise TooManyFiles
        if sum(a.values["size_bytes"] for a in (*images.values(), *files.values())) > MAX_COPY_BYTES:
            raise TooLarge
        return images, files

    async def _write(
        self,
        session: AsyncSession,
        subject: AuthorizationSubject,
        new_id: UUID,
        source_id: UUID,
        title: str | None,
        model: str,
        messages: list[dict[str, Any]],
        images: dict[str, _Attachment],
        files: dict[str, _Attachment],
    ) -> None:
        # The database's clock, so that the next turn comes after what was copied.
        began = await session.scalar(select(func.clock_timestamp()))
        assert isinstance(began, datetime)
        # One transaction gives every row the same now(); the order needs its own instants.
        at = [began + timedelta(microseconds=number) for number in range(1, len(messages) + 1)]
        session.add(
            Conversation(
                id=new_id,
                org_id=subject.org_id,
                user_id=subject.user_id,
                title=title,
                model=model,
                extra={"copied_from": str(source_id)},
                created_at=began,
                last_message_at=at[-1] if at else None,
            )
        )
        await session.flush()
        image_ids = {old: str(a.id) for old, a in images.items()}
        file_ids = {old: str(a.id) for old, a in files.items()}
        for message, instant in zip(messages, at, strict=True):
            session.add(
                _message(
                    {**message, "extra": _extra(message["extra"], image_ids, file_ids)},
                    id=uuid.uuid4(),
                    org_id=subject.org_id,
                    conversation_id=new_id,
                    created_at=instant,
                )
            )
        tables: tuple[tuple[type[ConversationImage] | type[ConversationFile], dict[str, _Attachment]], ...] = (
            (ConversationImage, images),
            (ConversationFile, files),
        )
        for table, attachments in tables:
            # In message order, which also fixes the names equal files get in a sandbox.
            for number, attachment in enumerate(attachments.values()):
                session.add(
                    table(
                        id=attachment.id,
                        org_id=subject.org_id,
                        conversation_id=new_id,
                        turn_id=attachment.turn_id,
                        origin="uploaded",
                        storage_key=attachment.key,
                        created_at=began + timedelta(microseconds=number),
                        **attachment.values,
                    )
                )
        await session.flush()

    async def _absent(self, session: AsyncSession, conversation_id: UUID) -> bool:
        try:
            await session.rollback()
            found = await session.scalar(
                select(ConversationIdentity.id).where(ConversationIdentity.id == conversation_id)
            )
        except Exception:
            logger.warning("conversation copy: could not check what was committed", exc_info=True)
            return False
        return found is None

    async def _discard(self, storage: CopyStorage, keys: list[str]) -> None:
        for key in keys:
            try:
                await storage.delete(key)
            except Exception:
                logger.warning("conversation copy: object %s was left behind", key, exc_info=True)


conversation_copy_service = ConversationCopyService()
