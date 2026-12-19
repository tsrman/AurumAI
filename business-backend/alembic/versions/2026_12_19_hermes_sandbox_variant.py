"""The Hermes sandbox variant: the right to the standard one, and the organization's and agents' choice.

Revision ID: 20261219_sandbox_variant
Revises: 20261211_tool_details

The sandbox now comes in a standard and a minimal variant (no Python, Node.js or browser). The
hermes.sandbox.standard capability keeps the standard one from users who lack it, and an
organization or a Hermes agent may choose one. Whoever may use Hermes Agent today is given the
capability, so nothing changes until an administrator withdraws it: the organizations and
groups that hold agents.hermes also receive it. The choices start unset (the default variant).
"""

from collections.abc import Sequence

from alembic import op


revision: str = "20261219_sandbox_variant"
down_revision: str | None = "20261211_tool_details"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_CAPABILITIES = (
    "'admin.users.read', 'admin.users.write', 'agents.hermes', 'chat.send', 'conversations.share', "
    "'images.generate', 'sharing.manage', 'spaces.create', 'web.access', 'workspace.agents.create', "
    "'workspace.knowledge.create', 'workspace.skills.create'"
)
NEW_CAPABILITIES = OLD_CAPABILITIES.replace(
    "'conversations.share', ", "'conversations.share', 'hermes.sandbox.standard', "
)
CAPABILITY_TABLES = (
    ("organization_capabilities", "ck_organization_capabilities_capability", "org_id"),
    ("group_capabilities", "ck_group_capabilities_capability", "group_id"),
)


def upgrade() -> None:
    for table, name, owner in CAPABILITY_TABLES:
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, f"capability IN ({NEW_CAPABILITIES})")
        # The backfill reads every organization's rows, which the forced policy would hide.
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(
            f"INSERT INTO {table} ({owner}, capability) "
            f"SELECT {owner}, 'hermes.sandbox.standard' FROM {table} WHERE capability = 'agents.hermes' "
            "ON CONFLICT DO NOTHING"
        )
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE organization_settings ADD COLUMN hermes_sandbox_variant text")
    op.execute(
        "ALTER TABLE organization_settings ADD CONSTRAINT ck_organization_settings_hermes_sandbox_variant "
        "CHECK (hermes_sandbox_variant IS NULL OR hermes_sandbox_variant IN ('standard','minimal'))"
    )
    op.execute("ALTER TABLE agent_definitions ADD COLUMN hermes_sandbox_variant varchar(16)")
    op.execute(
        "ALTER TABLE agent_definitions ADD CONSTRAINT ck_agent_definitions_hermes_sandbox_variant "
        "CHECK (hermes_sandbox_variant IS NULL OR hermes_sandbox_variant IN ('standard', 'minimal'))"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE agent_definitions DROP CONSTRAINT ck_agent_definitions_hermes_sandbox_variant")
    op.execute("ALTER TABLE agent_definitions DROP COLUMN hermes_sandbox_variant")
    op.execute("ALTER TABLE organization_settings DROP CONSTRAINT ck_organization_settings_hermes_sandbox_variant")
    op.execute("ALTER TABLE organization_settings DROP COLUMN hermes_sandbox_variant")
    for table, name, _ in CAPABILITY_TABLES:
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"DELETE FROM {table} WHERE capability = 'hermes.sandbox.standard'")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, f"capability IN ({OLD_CAPABILITIES})")
