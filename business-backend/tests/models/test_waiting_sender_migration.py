"""The waiting-turn function gains the sender and keeps its grants, both ways."""

import asyncio
import os
import sys
import uuid
from pathlib import Path

import asyncpg
import pytest
from sqlalchemy.engine import make_url

from src.core.config import settings

BEFORE = "20261207_turn_actor"
AFTER = "20261208_waiting_sender"
QUERY = "SELECT * FROM public.protected_interaction_waits(NULL, 300)"


@pytest.mark.asyncio
async def test_the_function_is_replaced_and_restored_with_its_grants() -> None:
    url = make_url(settings.DATABASE_URL)
    name = "waiting_sender_" + uuid.uuid4().hex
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

    async def shape() -> tuple[list[str], bool, bool]:
        columns = [
            row["name"]
            for row in await conn.fetch(
                "SELECT u.name FROM pg_proc p, "
                "unnest(p.proargnames, p.proargmodes) WITH ORDINALITY AS u(name, mode, n) "
                "WHERE p.proname = 'protected_interaction_waits' AND u.mode = 't' ORDER BY u.n"
            )
        ]
        app = await conn.fetchval(
            "SELECT has_function_privilege('aurum_ai_app', 'public.protected_interaction_waits(uuid,integer)', 'EXECUTE')"
        )
        public = await conn.fetchval(
            "SELECT has_function_privilege('public', 'public.protected_interaction_waits(uuid,integer)', 'EXECUTE')"
        )
        return columns, app, public

    try:
        await admin.execute(f"CREATE DATABASE {name}")
        conn = await asyncpg.connect(
            url.set(drivername="postgresql", database=name).render_as_string(hide_password=False)
        )
        await conn.execute("CREATE SCHEMA partman; CREATE EXTENSION pg_partman SCHEMA partman")
        await migrate("upgrade", BEFORE)
        before = await shape()
        await migrate("upgrade", AFTER)
        after = await shape()
        await conn.fetch(QUERY)
        await migrate("downgrade", BEFORE)
        restored = await shape()
        await migrate("upgrade", AFTER)
        again = await shape()
    finally:
        if conn is not None:
            await conn.close()
        await admin.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
        await admin.close()

    assert "actor_id" not in before[0] and "actor_id" in after[0]
    assert [c for c in after[0] if c != "actor_id"] == before[0]
    assert restored == before and again == after
    assert before[1:] == (True, False) and after[1:] == (True, False)
