"""Team spaces: members with a role, and the conversations put in them.

Revision ID: 20261210_spaces
Revises: 20261209_removed_author

A space is another way of being named in a conversation, next to its shares. Every key
carries the organization, so the database refuses another organization's user, group,
conversation or space. A conversation's membership points at its identity, which an archive
purge keeps, so the archive format is unchanged and a restored conversation is in its space
again. A group never manages a space. Existing organizations are not given the capability
to create spaces.
"""

from collections.abc import Sequence

from alembic import op


revision: str = "20261210_spaces"
down_revision: str | None = "20261209_removed_author"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_CAPABILITIES = (
    "'admin.users.read', 'admin.users.write', 'agents.hermes', 'chat.send', 'conversations.share', "
    "'images.generate', 'sharing.manage', 'web.access', 'workspace.agents.create', "
    "'workspace.knowledge.create', 'workspace.skills.create'"
)
NEW_CAPABILITIES = OLD_CAPABILITIES.replace("'sharing.manage', ", "'sharing.manage', 'spaces.create', ")
CAPABILITY_CONSTRAINTS = (
    ("organization_capabilities", "ck_organization_capabilities_capability"),
    ("group_capabilities", "ck_group_capabilities_capability"),
)
TABLES = ("spaces", "space_members", "space_conversations")

STATEMENTS = (
    """
    CREATE TABLE spaces (
     id uuid PRIMARY KEY,
     org_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
     name varchar(100) NOT NULL, created_by uuid, created_at timestamptz NOT NULL DEFAULT now(),
     CONSTRAINT uq_spaces_org_id_id UNIQUE (org_id, id)
    )
    """,
    """
    CREATE TABLE space_members (
     id uuid PRIMARY KEY, org_id uuid NOT NULL, space_id uuid NOT NULL,
     user_id uuid, group_id uuid, role varchar(16) NOT NULL,
     created_by uuid, created_at timestamptz NOT NULL DEFAULT now(),
     CONSTRAINT fk_space_member_space FOREIGN KEY (org_id, space_id)
       REFERENCES spaces(org_id, id) ON DELETE CASCADE,
     CONSTRAINT fk_space_member_user FOREIGN KEY (org_id, user_id)
       REFERENCES users(org_id, id) ON DELETE CASCADE,
     CONSTRAINT fk_space_member_group FOREIGN KEY (org_id, group_id)
       REFERENCES groups(org_id, id) ON DELETE CASCADE,
     CONSTRAINT uq_space_member_user UNIQUE (org_id, space_id, user_id),
     CONSTRAINT uq_space_member_group UNIQUE (org_id, space_id, group_id),
     CONSTRAINT ck_space_member_recipient CHECK (num_nonnulls(user_id, group_id) = 1),
     CONSTRAINT ck_space_member_role CHECK (role IN ('manager', 'participant', 'viewer')),
     CONSTRAINT ck_space_member_group_role CHECK (NOT (role = 'manager' AND group_id IS NOT NULL))
    )
    """,
    "CREATE INDEX ix_space_members_user ON space_members (org_id, user_id) WHERE user_id IS NOT NULL",
    "CREATE INDEX ix_space_members_group ON space_members (org_id, group_id) WHERE group_id IS NOT NULL",
    """
    CREATE TABLE space_conversations (
     org_id uuid NOT NULL, conversation_id uuid NOT NULL, space_id uuid NOT NULL,
     added_by uuid, added_at timestamptz NOT NULL DEFAULT now(),
     PRIMARY KEY (org_id, conversation_id),
     CONSTRAINT fk_space_conversation_identity FOREIGN KEY (org_id, conversation_id)
       REFERENCES conversation_identities(org_id, id) ON DELETE CASCADE,
     CONSTRAINT fk_space_conversation_space FOREIGN KEY (org_id, space_id)
       REFERENCES spaces(org_id, id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX ix_space_conversations_space ON space_conversations (org_id, space_id)",
)


def _capabilities(values: str) -> None:
    for table, name in CAPABILITY_CONSTRAINTS:
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, f"capability IN ({values})")


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO aurum_ai_app")
        # The organization isolates; who may see a space is decided by the services.
        op.execute(
            f"CREATE POLICY {table}_org_isolation ON {table} "
            "USING (org_id::text = current_setting('app.current_org_id', true)) "
            "WITH CHECK (org_id::text = current_setting('app.current_org_id', true))"
        )
    _capabilities(NEW_CAPABILITIES)


def downgrade() -> None:
    # Fails instead of deleting data while the capability is granted.
    _capabilities(OLD_CAPABILITIES)
    for table in reversed(TABLES):
        op.drop_table(table)
