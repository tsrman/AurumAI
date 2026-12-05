"""A user's own folders for their conversations.

Revision ID: 20261205_conversation_folders
Revises: 20261111_cascade_lookup_indexes

Membership lives in its own table: a column on ``conversations`` would need a new archive
format. It points at the conversation's identity, which an archive purge keeps, so a restored
conversation is back in its folder. Both keys carry the owner, so the database itself refuses
another user's conversation or parent folder.
"""

from collections.abc import Sequence

from alembic import op


revision: str = "20261205_conversation_folders"
down_revision: str | None = "20261111_cascade_lookup_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("conversation_folders", "conversation_folder_items")
STATEMENTS = (
    """
    CREATE TABLE conversation_folders (
     id uuid PRIMARY KEY, org_id uuid NOT NULL, user_id uuid NOT NULL, parent_id uuid,
     name varchar(100) NOT NULL,
     created_at timestamptz NOT NULL DEFAULT now(),
     updated_at timestamptz NOT NULL DEFAULT now(),
     CONSTRAINT uq_conversation_folder_owner UNIQUE (org_id, id, user_id),
     CONSTRAINT fk_conversation_folder_user FOREIGN KEY (org_id, user_id)
       REFERENCES users(org_id, id) ON DELETE CASCADE,
     CONSTRAINT fk_conversation_folder_parent FOREIGN KEY (org_id, parent_id, user_id)
       REFERENCES conversation_folders(org_id, id, user_id) ON DELETE CASCADE,
     CONSTRAINT ck_conversation_folder_parent CHECK (parent_id <> id),
     CONSTRAINT ck_conversation_folder_name CHECK (length(name) >= 1)
    )
    """,
    """
    CREATE UNIQUE INDEX uq_conversation_folder_sibling_name
      ON conversation_folders (org_id, user_id, parent_id, lower(name)) NULLS NOT DISTINCT
    """,
    "CREATE INDEX ix_conversation_folders_parent ON conversation_folders (org_id, parent_id, user_id)",
    """
    CREATE TABLE conversation_folder_items (
     org_id uuid NOT NULL, conversation_id uuid NOT NULL, user_id uuid NOT NULL,
     folder_id uuid NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
     PRIMARY KEY (org_id, conversation_id),
     CONSTRAINT fk_folder_item_conversation FOREIGN KEY (org_id, conversation_id, user_id)
       REFERENCES conversation_identities(org_id, id, user_id) ON DELETE CASCADE,
     CONSTRAINT fk_folder_item_folder FOREIGN KEY (org_id, folder_id, user_id)
       REFERENCES conversation_folders(org_id, id, user_id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX ix_conversation_folder_items_folder ON conversation_folder_items (org_id, user_id, folder_id)",
)


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO aurum_ai_app")
        # The organization isolates; every query also filters on the owning user.
        op.execute(
            f"CREATE POLICY {table}_org_isolation ON {table} "
            "USING (org_id::text = current_setting('app.current_org_id', true)) "
            "WITH CHECK (org_id::text = current_setting('app.current_org_id', true))"
        )


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)
