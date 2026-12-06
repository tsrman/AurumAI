"""A waiting turn names its sender, whose runner is the one that waits.

``owner_id`` stays in the result for replicas of the previous release.
"""

from alembic import op

revision = "20261208_waiting_sender"
down_revision = "20261207_turn_actor"
branch_labels = None
depends_on = None

_SIGNATURE = "public.protected_interaction_waits(uuid,integer)"

_WITH_SENDER = """
        CREATE FUNCTION public.protected_interaction_waits(
            p_conversation_id uuid,
            p_settlement_grace_seconds integer
        )
        RETURNS TABLE (
            org_id uuid,
            conversation_id uuid,
            owner_id uuid,
            actor_id uuid,
            question_status text,
            expires_at timestamptz,
            settlement_until timestamptz,
            reconciliation boolean
        )
        LANGUAGE sql
        VOLATILE
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
            WITH clock AS (
                SELECT clock_timestamp() AS now
            ), waits AS (
                SELECT t.org_id,
                       t.conversation_id,
                       t.owner_id,
                       coalesce(t.actor_id, t.owner_id) AS actor_id,
                       q.status::text AS question_status,
                       q.expires_at,
                       CASE
                           WHEN q.status = 'answered'
                           THEN q.answered_at
                           ELSE q.expires_at
                       END + make_interval(
                           secs => greatest(
                               1, least(p_settlement_grace_seconds, 86400)
                           )
                       ) AS settlement_until,
                       (
                           q.status = 'expired'
                           OR (q.status = 'pending' AND clock.now >= q.expires_at)
                       ) AS reconciliation,
                       clock.now
                  FROM public.interaction_turns AS t
                  JOIN public.user_questions AS q
                    ON q.org_id = t.org_id
                   AND q.turn_id = t.id
                 CROSS JOIN clock
                 WHERE t.status = 'active'
                   AND q.consumed_at IS NULL
                   AND (
                       p_conversation_id IS NULL
                       OR t.conversation_id = p_conversation_id
                   )
            )
            SELECT waits.org_id,
                   waits.conversation_id,
                   waits.owner_id,
                   waits.actor_id,
                   waits.question_status,
                   waits.expires_at,
                   waits.settlement_until,
                   waits.reconciliation
              FROM waits
             WHERE (
                       waits.question_status = 'pending'
                       AND waits.now < waits.expires_at
                   )
                OR (
                       (
                           waits.question_status = 'answered'
                           OR waits.reconciliation
                       )
                       AND waits.now < waits.settlement_until
                   )
             ORDER BY waits.org_id, waits.conversation_id, waits.expires_at;
        $$
"""

_WITHOUT_SENDER = """
        CREATE FUNCTION public.protected_interaction_waits(
            p_conversation_id uuid,
            p_settlement_grace_seconds integer
        )
        RETURNS TABLE (
            org_id uuid,
            conversation_id uuid,
            owner_id uuid,
            question_status text,
            expires_at timestamptz,
            settlement_until timestamptz,
            reconciliation boolean
        )
        LANGUAGE sql
        VOLATILE
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
            WITH clock AS (
                SELECT clock_timestamp() AS now
            ), waits AS (
                SELECT t.org_id,
                       t.conversation_id,
                       t.owner_id,
                       q.status::text AS question_status,
                       q.expires_at,
                       CASE
                           WHEN q.status = 'answered'
                           THEN q.answered_at
                           ELSE q.expires_at
                       END + make_interval(
                           secs => greatest(
                               1, least(p_settlement_grace_seconds, 86400)
                           )
                       ) AS settlement_until,
                       (
                           q.status = 'expired'
                           OR (q.status = 'pending' AND clock.now >= q.expires_at)
                       ) AS reconciliation,
                       clock.now
                  FROM public.interaction_turns AS t
                  JOIN public.user_questions AS q
                    ON q.org_id = t.org_id
                   AND q.turn_id = t.id
                 CROSS JOIN clock
                 WHERE t.status = 'active'
                   AND q.consumed_at IS NULL
                   AND (
                       p_conversation_id IS NULL
                       OR t.conversation_id = p_conversation_id
                   )
            )
            SELECT waits.org_id,
                   waits.conversation_id,
                   waits.owner_id,
                   waits.question_status,
                   waits.expires_at,
                   waits.settlement_until,
                   waits.reconciliation
              FROM waits
             WHERE (
                       waits.question_status = 'pending'
                       AND waits.now < waits.expires_at
                   )
                OR (
                       (
                           waits.question_status = 'answered'
                           OR waits.reconciliation
                       )
                       AND waits.now < waits.settlement_until
                   )
             ORDER BY waits.org_id, waits.conversation_id, waits.expires_at;
        $$
"""


def _replace(definition: str) -> None:
    # The result columns change, which CREATE OR REPLACE cannot do.
    op.execute(f"DROP FUNCTION {_SIGNATURE}")
    op.execute(definition)
    op.execute(f"REVOKE ALL ON FUNCTION {_SIGNATURE} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {_SIGNATURE} TO aurum_ai_app")


def upgrade() -> None:
    _replace(_WITH_SENDER)


def downgrade() -> None:
    _replace(_WITHOUT_SENDER)
