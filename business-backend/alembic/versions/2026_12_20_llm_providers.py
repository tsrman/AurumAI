"""LLM providers and per-model settings managed in the Admin GUI.

Revision ID: 20261220_llm_providers
Revises: 20261219_sandbox_variant

An organization adds OpenAI-compatible providers (base URL and a sealed API key) and, per
model, a display name, default parameters, a system prompt and a hidden flag. Both tables
are isolated by organization. The gateway from the environment is not a row: it stays the
default provider and its models are described by model settings alone.
"""

from collections.abc import Sequence

from alembic import op


revision: str = "20261220_llm_providers"
down_revision: str | None = "20261219_sandbox_variant"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATEMENTS = (
    """
    CREATE TABLE llm_providers (
     id uuid NOT NULL, org_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
     slug varchar(40) NOT NULL, name varchar(120) NOT NULL, base_url varchar(512) NOT NULL,
     api_key_sealed text, enabled boolean NOT NULL DEFAULT true,
     created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
     PRIMARY KEY (id),
     CONSTRAINT uq_llm_providers_org_slug UNIQUE (org_id, slug),
     CONSTRAINT ck_llm_providers_slug CHECK (slug ~ '^[a-z0-9]([a-z0-9-]{0,38}[a-z0-9])?$')
    )
    """,
    """
    CREATE TABLE llm_model_settings (
     org_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
     model_id varchar(255) NOT NULL, display_name varchar(120),
     temperature double precision, top_p double precision, max_tokens integer,
     reasoning_effort varchar(16), system_prompt text,
     hidden boolean NOT NULL DEFAULT false,
     updated_at timestamptz NOT NULL DEFAULT now(),
     PRIMARY KEY (org_id, model_id),
     CONSTRAINT ck_llm_model_settings_temperature CHECK (temperature IS NULL OR temperature BETWEEN 0 AND 2),
     CONSTRAINT ck_llm_model_settings_top_p CHECK (top_p IS NULL OR top_p BETWEEN 0 AND 1),
     CONSTRAINT ck_llm_model_settings_max_tokens CHECK (max_tokens IS NULL OR max_tokens BETWEEN 1 AND 2000000),
     CONSTRAINT ck_llm_model_settings_effort CHECK (
       reasoning_effort IS NULL OR reasoning_effort IN ('minimal', 'low', 'medium', 'high')),
     CONSTRAINT ck_llm_model_settings_prompt CHECK (char_length(coalesce(system_prompt, '')) <= 20000)
    )
    """,
)
TABLES = ("llm_providers", "llm_model_settings")


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO aurum_ai_app")
        op.execute(
            f"CREATE POLICY {table}_org_isolation ON {table} "
            "USING (org_id::text = current_setting('app.current_org_id', true)) "
            "WITH CHECK (org_id::text = current_setting('app.current_org_id', true))"
        )


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"DROP TABLE IF EXISTS {table}")
