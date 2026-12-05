"""A user's own folders and which conversation is in which."""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKeyConstraint, Index, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from src.core.database import Base
from src.models import data_identity  # noqa: F401
from src.models.base import OrgScopedLeadingIndexModel


class ConversationFolder(OrgScopedLeadingIndexModel):
    __tablename__ = "conversation_folders"
    __table_args__ = (
        UniqueConstraint("org_id", "id", "user_id", name="uq_conversation_folder_owner"),
        ForeignKeyConstraint(["org_id", "user_id"], ["users.org_id", "users.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(
            ["org_id", "parent_id", "user_id"],
            ["conversation_folders.org_id", "conversation_folders.id", "conversation_folders.user_id"],
            ondelete="CASCADE",
        ),
        Index("ix_conversation_folders_parent", "org_id", "parent_id", "user_id"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    name: Mapped[str] = mapped_column(String(100), nullable=False)


class ConversationFolderItem(Base):
    __tablename__ = "conversation_folder_items"
    __table_args__ = (
        ForeignKeyConstraint(
            ["org_id", "conversation_id", "user_id"],
            [
                "conversation_identities.org_id",
                "conversation_identities.id",
                "conversation_identities.user_id",
            ],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["org_id", "folder_id", "user_id"],
            ["conversation_folders.org_id", "conversation_folders.id", "conversation_folders.user_id"],
            ondelete="CASCADE",
        ),
        Index("ix_conversation_folder_items_folder", "org_id", "user_id", "folder_id"),
    )

    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    folder_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
