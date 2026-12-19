"""The sandbox variant migration on a private database: whoever may use Hermes Agent keeps the
standard sandbox, the choices start unset, and the migration can be undone."""

import asyncio
import os
import sys
import uuid
from pathlib import Path

import asyncpg
import pytest
from sqlalchemy.engine import make_url

from src.core.config import settings

BEFORE = "20261211_tool_details"
AFTER = "20261219_sandbox_variant"


@pytest.mark.asyncio
async def test_hermes_users_keep_the_standard_sandbox_and_the_choices_start_unset() -> None:
    url = make_url(settings.DATABASE_URL)
    name = "sandbox_variant_" + uuid.uuid4().hex
    admin = await asyncpg.connect(
        url.set(drivername="postgresql", database="postgres").render_as_string(hide_password=False)
    )
    conn = None

    async def migrate(action: str, revision: str) -> None:
        env = {**os.environ, "APP_DATABASE_URL": url.set(database=name).render_as_string(hide_password=False)}
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "alembic", action, revision,
            cwd=Path(__file__).parents[2], env=env,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate()
        assert proc.returncode == 0, (stdout + stderr).decode()

    with_hermes, without, group_with, group_without = (uuid.uuid4() for _ in range(4))
    try:
        await admin.execute(f"CREATE DATABASE {name}")
        conn = await asyncpg.connect(
            url.set(drivername="postgresql", database=name).render_as_string(hide_password=False)
        )
        await conn.execute("CREATE SCHEMA partman; CREATE EXTENSION pg_partman SCHEMA partman")
        await migrate("upgrade", BEFORE)
        for org, slug in ((with_hermes, "a"), (without, "b")):
            await conn.execute("INSERT INTO organizations(id,name,slug) VALUES($1,$2,$2)", org, slug)
        for group, org, label in ((group_with, without, "g1"), (group_without, without, "g2")):
            await conn.execute("INSERT INTO groups(id,org_id,name) VALUES($1,$2,$3)", group, org, label)
        # The forced row level security hides these rows from the owner; the migration must not.
        await conn.execute("ALTER TABLE organization_capabilities NO FORCE ROW LEVEL SECURITY")
        await conn.execute("ALTER TABLE group_capabilities NO FORCE ROW LEVEL SECURITY")
        await conn.execute(
            "INSERT INTO organization_capabilities(org_id,capability) VALUES($1,'agents.hermes'),($1,'chat.send'),($2,'chat.send')",
            with_hermes, without,
        )
        await conn.execute(
            "INSERT INTO group_capabilities(group_id,capability) VALUES($1,'agents.hermes'),($2,'chat.send')",
            group_with, group_without,
        )
        await conn.execute("ALTER TABLE organization_capabilities FORCE ROW LEVEL SECURITY")
        await conn.execute("ALTER TABLE group_capabilities FORCE ROW LEVEL SECURITY")

        await migrate("upgrade", AFTER)

        await conn.execute("SET row_security = off")
        organizations = await conn.fetch(
            "SELECT org_id, capability FROM organization_capabilities WHERE capability = 'hermes.sandbox.standard'"
        )
        groups = await conn.fetch(
            "SELECT group_id FROM group_capabilities WHERE capability = 'hermes.sandbox.standard'"
        )
        assert [row["org_id"] for row in organizations] == [with_hermes]
        assert [row["group_id"] for row in groups] == [group_with]
        for table in ("organization_capabilities", "group_capabilities"):
            assert await conn.fetchval("SELECT relforcerowsecurity FROM pg_class WHERE relname=$1", table), table
        assert await conn.fetchval("SELECT count(*) FROM organization_settings WHERE hermes_sandbox_variant IS NOT NULL") == 0
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "INSERT INTO organization_settings(org_id, hermes_sandbox_variant) VALUES($1,'privileged')", with_hermes
            )

        await migrate("downgrade", BEFORE)
        assert await conn.fetchval("SELECT count(*) FROM organization_capabilities WHERE capability = 'hermes.sandbox.standard'") == 0
        assert await conn.fetchval("SELECT count(*) FROM group_capabilities WHERE capability = 'hermes.sandbox.standard'") == 0
        await migrate("upgrade", AFTER)
    finally:
        if conn is not None:
            await conn.close()
        await admin.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
        await admin.close()
