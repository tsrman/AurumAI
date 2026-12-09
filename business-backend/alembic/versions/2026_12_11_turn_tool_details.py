"""Details of the tool calls of a turn, for the person who sent it.

Revision ID: 20261211_tool_details
Revises: 20261210_spaces

A card in the chat names a tool call; its details say what was asked and what came back. They
are written already cleaned of credentials and cut to a bound, belong to a turn (a purge of the
conversation removes its turns and so them) and are read only by the turn's sender. They are not
part of the archive format.
"""

from collections.abc import Sequence

from alembic import op


revision: str = "20261211_tool_details"
down_revision: str | None = "20261210_spaces"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATEMENTS = (
    """
    CREATE TABLE turn_tool_details (
     org_id uuid NOT NULL, turn_id uuid NOT NULL, call_id varchar(128) NOT NULL,
     conversation_id uuid NOT NULL, user_id uuid NOT NULL,
     tool varchar(64) NOT NULL, status varchar(16) NOT NULL, duration_ms integer,
     arguments_text text, output_text text,
     arguments_truncated boolean NOT NULL DEFAULT false, output_truncated boolean NOT NULL DEFAULT false,
     created_at timestamptz NOT NULL DEFAULT now(),
     PRIMARY KEY (org_id, turn_id, call_id),
     CONSTRAINT fk_turn_tool_detail_turn FOREIGN KEY (org_id, turn_id)
       REFERENCES interaction_turns(org_id, id) ON DELETE CASCADE,
     CONSTRAINT fk_turn_tool_detail_user FOREIGN KEY (org_id, user_id)
       REFERENCES users(org_id, id) ON DELETE CASCADE,
     CONSTRAINT ck_turn_tool_detail_status CHECK (status IN ('running', 'completed', 'failed')),
     CONSTRAINT ck_turn_tool_detail_text CHECK (
       char_length(coalesce(arguments_text, '')) <= 4096 AND char_length(coalesce(output_text, '')) <= 8192
     )
    )
    """,
    "CREATE INDEX ix_turn_tool_details_conversation ON turn_tool_details (org_id, conversation_id)",
)


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)
    op.execute("ALTER TABLE turn_tool_details ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE turn_tool_details FORCE ROW LEVEL SECURITY")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON turn_tool_details TO aurum_ai_app")
    # The organization isolates; who may read a detail is decided by the service.
    op.execute(
        "CREATE POLICY turn_tool_details_org_isolation ON turn_tool_details "
        "USING (org_id::text = current_setting('app.current_org_id', true)) "
        "WITH CHECK (org_id::text = current_setting('app.current_org_id', true))"
    )


def downgrade() -> None:
    op.drop_table("turn_tool_details")
