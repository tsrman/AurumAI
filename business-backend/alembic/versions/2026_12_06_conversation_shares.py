"""Sharing a conversation with users and groups of the organization.

Revision ID: 20261206_conversation_shares
Revises: 20261205_conversation_folders

Shares live in their own table, so the archive format is unchanged. They point at the
conversation's identity, which an archive purge keeps, so a restored conversation is shared
again. Every key carries the organization: the database refuses another organization's
conversation, user or group. Existing organizations are not given the new capability.
"""

from collections.abc import Sequence

from alembic import op


revision: str = "20261206_conversation_shares"
down_revision: str | None = "20261205_conversation_folders"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_CAPABILITIES = (
    "'admin.users.read', 'admin.users.write', 'agents.hermes', 'chat.send', 'images.generate', "
    "'sharing.manage', 'web.access', 'workspace.agents.create', "
    "'workspace.knowledge.create', 'workspace.skills.create'"
)
NEW_CAPABILITIES = OLD_CAPABILITIES.replace("'chat.send', ", "'chat.send', 'conversations.share', ")
CAPABILITY_CONSTRAINTS = (
    ("organization_capabilities", "ck_organization_capabilities_capability"),
    ("group_capabilities", "ck_group_capabilities_capability"),
)

STATEMENTS = (
    """
    CREATE TABLE conversation_shares (
     id uuid PRIMARY KEY, org_id uuid NOT NULL, conversation_id uuid NOT NULL,
     user_id uuid, group_id uuid, role varchar(16) NOT NULL DEFAULT 'viewer',
     created_by uuid, created_at timestamptz NOT NULL DEFAULT now(),
     CONSTRAINT fk_conversation_share_conversation FOREIGN KEY (org_id, conversation_id)
       REFERENCES conversation_identities(org_id, id) ON DELETE CASCADE,
     CONSTRAINT fk_conversation_share_user FOREIGN KEY (org_id, user_id)
       REFERENCES users(org_id, id) ON DELETE CASCADE,
     CONSTRAINT fk_conversation_share_group FOREIGN KEY (org_id, group_id)
       REFERENCES groups(org_id, id) ON DELETE CASCADE,
     CONSTRAINT uq_conversation_share_user UNIQUE (org_id, conversation_id, user_id),
     CONSTRAINT uq_conversation_share_group UNIQUE (org_id, conversation_id, group_id),
     CONSTRAINT ck_conversation_share_recipient CHECK (num_nonnulls(user_id, group_id) = 1),
     CONSTRAINT ck_conversation_share_role CHECK (role = 'viewer')
    )
    """,
    "CREATE INDEX ix_conversation_shares_user ON conversation_shares (org_id, user_id) WHERE user_id IS NOT NULL",
    "CREATE INDEX ix_conversation_shares_group ON conversation_shares (org_id, group_id) WHERE group_id IS NOT NULL",
)


def _capabilities(values: str) -> None:
    for table, name in CAPABILITY_CONSTRAINTS:
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, f"capability IN ({values})")


def upgrade() -> None:
    op.create_unique_constraint("uq_groups_org_id_id", "groups", ["org_id", "id"])
    for statement in STATEMENTS:
        op.execute(statement)
    op.execute("ALTER TABLE conversation_shares ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE conversation_shares FORCE ROW LEVEL SECURITY")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON conversation_shares TO aurum_ai_app")
    # The organization isolates; who may read a conversation is decided by the services.
    op.execute(
        "CREATE POLICY conversation_shares_org_isolation ON conversation_shares "
        "USING (org_id::text = current_setting('app.current_org_id', true)) "
        "WITH CHECK (org_id::text = current_setting('app.current_org_id', true))"
    )
    _capabilities(NEW_CAPABILITIES)


def downgrade() -> None:
    # Fails instead of deleting data while the capability is granted.
    _capabilities(OLD_CAPABILITIES)
    op.drop_table("conversation_shares")
    op.drop_constraint("uq_groups_org_id_id", "groups", type_="unique")
