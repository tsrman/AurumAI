"""Who, besides its owner, may read a conversation."""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKeyConstraint, Index, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from src.core.database import Base
from src.models import data_identity, group, user  # noqa: F401


class ConversationShare(Base):
    __tablename__ = "conversation_shares"
    __table_args__ = (
        ForeignKeyConstraint(
            ["org_id", "conversation_id"],
            ["conversation_identities.org_id", "conversation_identities.id"],
            name="fk_conversation_share_conversation",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["org_id", "user_id"],
            ["users.org_id", "users.id"],
            name="fk_conversation_share_user",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["org_id", "group_id"],
            ["groups.org_id", "groups.id"],
            name="fk_conversation_share_group",
            ondelete="CASCADE",
        ),
        UniqueConstraint("org_id", "conversation_id", "user_id", name="uq_conversation_share_user"),
        UniqueConstraint("org_id", "conversation_id", "group_id", name="uq_conversation_share_group"),
        CheckConstraint("num_nonnulls(user_id, group_id) = 1", name="ck_conversation_share_recipient"),
        CheckConstraint("role IN ('viewer', 'participant')", name="ck_conversation_share_role"),
        Index("ix_conversation_shares_user", "org_id", "user_id", postgresql_where=text("user_id IS NOT NULL")),
        Index("ix_conversation_shares_group", "org_id", "group_id", postgresql_where=text("group_id IS NOT NULL")),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    group_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="viewer", server_default="viewer")
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
