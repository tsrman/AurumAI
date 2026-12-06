"""Who sent a turn, apart from who owns its conversation; participant shares.

Revision ID: 20261207_turn_actor
Revises: 20261206_conversation_shares

``owner_id`` stays the conversation's owner. ``actor_id`` names the sender, the owner
included. Turns that ended before this migration keep none, so that archives written before
it still describe them; a turn still running is its owner's.

During a rolling upgrade replicas of the previous release start turns without a sender; a
trigger gives such a running turn its owner. It can go once no replica older than this
revision can exist.
"""

from collections.abc import Sequence

from alembic import op


revision: str = "20261207_turn_actor"
down_revision: str | None = "20261206_conversation_shares"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _roles(condition: str) -> None:
    op.drop_constraint("ck_conversation_share_role", "conversation_shares", type_="check")
    op.create_check_constraint("ck_conversation_share_role", "conversation_shares", condition)


def upgrade() -> None:
    op.execute("ALTER TABLE interaction_turns ADD COLUMN actor_id uuid")
    # The migration's role owns the table and is subject to its forced row security.
    op.execute("ALTER TABLE interaction_turns NO FORCE ROW LEVEL SECURITY")
    op.execute("UPDATE interaction_turns SET actor_id = owner_id WHERE status = 'active'")
    op.execute("ALTER TABLE interaction_turns FORCE ROW LEVEL SECURITY")
    # Removing a sender keeps the turn; only the reference to them is cleared.
    op.execute(
        "ALTER TABLE interaction_turns ADD CONSTRAINT fk_interaction_turn_actor "
        "FOREIGN KEY (org_id, actor_id) REFERENCES users(org_id, id) ON DELETE SET NULL (actor_id)"
    )
    op.execute(
        "CREATE INDEX ix_interaction_turns_actor ON interaction_turns (org_id, actor_id) "
        "WHERE actor_id IS NOT NULL"
    )
    op.execute(
        "CREATE FUNCTION public.platform_default_turn_sender() RETURNS trigger LANGUAGE plpgsql "
        "SET search_path = pg_catalog, public AS $$ BEGIN NEW.actor_id := NEW.owner_id; RETURN NEW; END $$"
    )
    # Inserts only: a sender cleared by their removal stays cleared. An ended turn without a
    # sender is how a restore writes an archive that predates senders.
    op.execute(
        "CREATE TRIGGER sender_default BEFORE INSERT ON interaction_turns FOR EACH ROW "
        "WHEN (NEW.actor_id IS NULL AND NEW.status = 'active') "
        "EXECUTE FUNCTION public.platform_default_turn_sender()"
    )
    _roles("role IN ('viewer', 'participant')")


def downgrade() -> None:
    # Fails instead of deleting data while somebody participates.
    _roles("role = 'viewer'")
    op.execute("ALTER TABLE interaction_turns NO FORCE ROW LEVEL SECURITY")
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM interaction_turns WHERE actor_id <> owner_id "
        "OR (actor_id IS NULL AND status = 'active')) "
        "THEN RAISE EXCEPTION 'turns sent by participants would lose their sender'; END IF; END $$"
    )
    op.execute("ALTER TABLE interaction_turns FORCE ROW LEVEL SECURITY")
    op.execute("DROP TRIGGER sender_default ON interaction_turns")
    op.execute("DROP FUNCTION public.platform_default_turn_sender()")
    op.execute("DROP INDEX ix_interaction_turns_actor")
    op.execute("ALTER TABLE interaction_turns DROP CONSTRAINT fk_interaction_turn_actor")
    op.execute("ALTER TABLE interaction_turns DROP COLUMN actor_id")
