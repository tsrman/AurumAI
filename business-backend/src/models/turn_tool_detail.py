"""Details of the tool calls of a turn, read only by the person who sent it."""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKeyConstraint, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from src.core.database import Base
from src.models import interaction, user  # noqa: F401


class TurnToolDetail(Base):
    __tablename__ = "turn_tool_details"
    __table_args__ = (
        ForeignKeyConstraint(
            ["org_id", "turn_id"],
            ["interaction_turns.org_id", "interaction_turns.id"],
            name="fk_turn_tool_detail_turn",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["org_id", "user_id"], ["users.org_id", "users.id"], name="fk_turn_tool_detail_user", ondelete="CASCADE"
        ),
        CheckConstraint("status IN ('running', 'completed', 'failed')", name="ck_turn_tool_detail_status"),
        CheckConstraint(
            "char_length(coalesce(arguments_text, '')) <= 4096 AND char_length(coalesce(output_text, '')) <= 8192",
            name="ck_turn_tool_detail_text",
        ),
        Index("ix_turn_tool_details_conversation", "org_id", "conversation_id"),
    )

    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    turn_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    call_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    # The turn's sender, taken from the session token that wrote the row.
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    tool: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    arguments_text: Mapped[str | None] = mapped_column(Text)
    output_text: Mapped[str | None] = mapped_column(Text)
    arguments_truncated: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    output_truncated: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
