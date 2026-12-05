import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import BigInteger, DateTime, Float, ForeignKey, Index, JSON, Numeric, String, Text, ForeignKeyConstraint, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func
from src.models import data_identity  # noqa: F401
from src.models.base import OrgScopedLeadingIndexModel


# The keys of `Conversation.extra` the platform writes itself. The conversation API neither
# sets nor drops them.
SERVER_EXTRA_KEYS = ("agent_definition_id", "hermes_agent_definition_id", "copied_from")


class Conversation(OrgScopedLeadingIndexModel):
    __tablename__ = "conversations"
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True, server_default=func.now())
    __table_args__ = (
        ForeignKeyConstraint(["org_id", "id", "created_at"], ["conversation_identities.org_id", "conversation_identities.id", "conversation_identities.created_at"], ondelete="CASCADE"),
        # The sidebar list: one person's conversations, newest activity first.
        Index(
            "ix_conversations_user_activity",
            "org_id",
            "user_id",
            text("(COALESCE(last_message_at, created_at)) DESC"),
            text("id DESC"),
        ),
        {"postgresql_partition_by": "RANGE(created_at)"},
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str | None] = mapped_column(String(500))
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    mode: Mapped[str | None] = mapped_column(String(20), default="chat")
    system_prompt: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str | None] = mapped_column(String(20), default="active")
    temperature: Mapped[float | None] = mapped_column(Float)
    extra: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=dict)
    token_count_in: Mapped[int | None] = mapped_column(BigInteger, default=0)
    token_count_out: Mapped[int | None] = mapped_column(BigInteger, default=0)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(10, 6), default=0)
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    @property
    def agent_definition_id(self) -> uuid.UUID | None:
        """The administrator's agent the conversation last ran on, so the composer keeps it
        chosen. Kept in `extra` (no new column, so the archive format is untouched); a stale id
        is harmless, the agent is resolved afresh on every turn."""
        raw = (self.extra or {}).get("agent_definition_id")
        try:
            return uuid.UUID(str(raw)) if raw else None
        except ValueError:
            return None

    @agent_definition_id.setter
    def agent_definition_id(self, value: uuid.UUID | None) -> None:
        extra = dict(self.extra or {})
        if value is None:
            extra.pop("agent_definition_id", None)
        else:
            extra["agent_definition_id"] = str(value)
        self.extra = extra

    @property
    def hermes_agent_definition_id(self) -> uuid.UUID | None:
        """The administrator's Hermes agent whose workspace this conversation holds. Set on its
        first Hermes agent turn and never cleared: the workspace belongs to that agent."""
        raw = (self.extra or {}).get("hermes_agent_definition_id")
        try:
            return uuid.UUID(str(raw)) if raw else None
        except ValueError:
            return None

    @hermes_agent_definition_id.setter
    def hermes_agent_definition_id(self, value: uuid.UUID) -> None:
        self.extra = {**(self.extra or {}), "hermes_agent_definition_id": str(value)}
