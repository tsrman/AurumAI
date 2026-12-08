"""Team spaces: who belongs to one and which conversations are in it."""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from src.core.database import Base
from src.models import data_identity, group, user  # noqa: F401


class Space(Base):
    __tablename__ = "spaces"
    __table_args__ = (UniqueConstraint("org_id", "id", name="uq_spaces_org_id_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SpaceMember(Base):
    __tablename__ = "space_members"
    __table_args__ = (
        ForeignKeyConstraint(
            ["org_id", "space_id"], ["spaces.org_id", "spaces.id"], name="fk_space_member_space", ondelete="CASCADE"
        ),
        ForeignKeyConstraint(
            ["org_id", "user_id"], ["users.org_id", "users.id"], name="fk_space_member_user", ondelete="CASCADE"
        ),
        ForeignKeyConstraint(
            ["org_id", "group_id"], ["groups.org_id", "groups.id"], name="fk_space_member_group", ondelete="CASCADE"
        ),
        UniqueConstraint("org_id", "space_id", "user_id", name="uq_space_member_user"),
        UniqueConstraint("org_id", "space_id", "group_id", name="uq_space_member_group"),
        CheckConstraint("num_nonnulls(user_id, group_id) = 1", name="ck_space_member_recipient"),
        CheckConstraint("role IN ('manager', 'participant', 'viewer')", name="ck_space_member_role"),
        CheckConstraint("NOT (role = 'manager' AND group_id IS NOT NULL)", name="ck_space_member_group_role"),
        Index("ix_space_members_user", "org_id", "user_id", postgresql_where=text("user_id IS NOT NULL")),
        Index("ix_space_members_group", "org_id", "group_id", postgresql_where=text("group_id IS NOT NULL")),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    space_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    group_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SpaceConversation(Base):
    """A conversation is in at most one space. The key is the conversation's identity, which an
    archive purge keeps, so a restored conversation is in its space again."""

    __tablename__ = "space_conversations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["org_id", "conversation_id"],
            ["conversation_identities.org_id", "conversation_identities.id"],
            name="fk_space_conversation_identity",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["org_id", "space_id"],
            ["spaces.org_id", "spaces.id"],
            name="fk_space_conversation_space",
            ondelete="CASCADE",
        ),
        Index("ix_space_conversations_space", "org_id", "space_id"),
    )

    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    space_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    added_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    added_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
