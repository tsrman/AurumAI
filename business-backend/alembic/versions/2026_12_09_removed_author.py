"""Removing a user keeps what they wrote in conversations that are not theirs.

A participant's messages carry their id. When an operator removes the user, the foreign
key blanks that id, and the two guards of `messages` (the identity guard and the archive
fence) treated the blanking as a write into the conversation: they lock the conversation's
registry row, which the role that runs the cascade may only read. Both now let that one
change through when the cascade itself makes it (a nested trigger), and still fence every
other write.
"""

from alembic import op
from sqlalchemy import text

revision = "20261209_removed_author"
down_revision = "20261208_waiting_sender"
branch_labels = None
depends_on = None

FUNCTIONS = ("platform_identity_messages", "platform_fence_messages")
# Inserted right after the function's first BEGIN.
CASCADE = """
          IF TG_OP='UPDATE' AND pg_trigger_depth() > 1 AND OLD.user_id IS NOT NULL AND NEW.user_id IS NULL
             AND to_jsonb(NEW) - 'user_id' = to_jsonb(OLD) - 'user_id' THEN RETURN NEW; END IF;"""


def _definition(name: str) -> str:
    return str(op.get_bind().execute(text(f"SELECT pg_get_functiondef('public.{name}'::regproc)")).scalar_one())


def upgrade() -> None:
    for name in FUNCTIONS:
        definition = _definition(name)
        assert CASCADE not in definition
        patched = definition.replace("BEGIN\n", "BEGIN" + CASCADE + "\n", 1)
        assert patched != definition
        op.execute(patched)


def downgrade() -> None:
    for name in FUNCTIONS:
        definition = _definition(name)
        assert CASCADE in definition
        op.execute(definition.replace("BEGIN" + CASCADE + "\n", "BEGIN\n", 1))
