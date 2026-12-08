"""The spaces migration on a private database: existing organizations stay as they were, and the
migration is undone only while no organization holds the capability."""

import asyncio
import os
import sys
import uuid
from pathlib import Path

import asyncpg
import pytest
from sqlalchemy.engine import make_url

from src.core.config import settings

BEFORE = "20261209_removed_author"
AFTER = "20261210_spaces"


@pytest.mark.asyncio
async def test_existing_organizations_get_no_space_capability_and_a_granted_one_blocks_downgrade() -> None:
    url = make_url(settings.DATABASE_URL)
    name = "spaces_" + uuid.uuid4().hex
    admin = await asyncpg.connect(
        url.set(drivername="postgresql", database="postgres").render_as_string(hide_password=False)
    )
    conn = None

    async def migrate(action: str, revision: str, *, success: bool = True) -> str:
        env = {**os.environ, "APP_DATABASE_URL": url.set(database=name).render_as_string(hide_password=False)}
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "alembic", action, revision,
            cwd=Path(__file__).parents[2], env=env,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate()
        assert (proc.returncode == 0) == success, (stdout + stderr).decode()
        return (stdout + stderr).decode()

    org = uuid.uuid4()
    try:
        await admin.execute(f"CREATE DATABASE {name}")
        conn = await asyncpg.connect(
            url.set(drivername="postgresql", database=name).render_as_string(hide_password=False)
        )
        await conn.execute("CREATE SCHEMA partman; CREATE EXTENSION pg_partman SCHEMA partman")
        await migrate("upgrade", BEFORE)
        await conn.execute("INSERT INTO organizations(id,name,slug) VALUES($1,'a','a')", org)
        await conn.execute("INSERT INTO organization_capabilities(org_id,capability) VALUES($1,'chat.send')", org)

        await migrate("upgrade", AFTER)

        assert await conn.fetchval("SELECT array_agg(capability) FROM organization_capabilities") == ["chat.send"]
        for table in ("spaces", "space_members", "space_conversations"):
            assert await conn.fetchval(
                "SELECT relforcerowsecurity FROM pg_class WHERE relname=$1", table
            ), table

        await conn.execute("INSERT INTO organization_capabilities(org_id,capability) VALUES($1,'spaces.create')", org)
        await migrate("downgrade", BEFORE, success=False)
        await conn.execute("DELETE FROM organization_capabilities WHERE capability='spaces.create'")
        await migrate("downgrade", BEFORE)
        assert await conn.fetchval("SELECT to_regclass('spaces')") is None
        await migrate("upgrade", AFTER)
    finally:
        if conn is not None:
            await conn.close()
        await admin.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
        await admin.close()
