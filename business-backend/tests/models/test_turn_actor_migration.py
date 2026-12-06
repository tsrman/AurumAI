"""The sender migration on a private database that already has turns."""

import asyncio
import os
import sys
import uuid
from pathlib import Path

import asyncpg
import pytest
from sqlalchemy.engine import make_url

from src.core.config import settings

BEFORE = "20261206_conversation_shares"
AFTER = "20261207_turn_actor"


@pytest.mark.asyncio
async def test_running_turns_become_their_owners_and_a_participants_turn_blocks_downgrade() -> None:
    url = make_url(settings.DATABASE_URL)
    name = "turn_actor_" + uuid.uuid4().hex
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

    org, owner, other = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    running, ended = uuid.uuid4(), uuid.uuid4()
    try:
        await admin.execute(f"CREATE DATABASE {name}")
        conn = await asyncpg.connect(
            url.set(drivername="postgresql", database=name).render_as_string(hide_password=False)
        )
        await conn.execute("CREATE SCHEMA partman; CREATE EXTENSION pg_partman SCHEMA partman")
        await migrate("upgrade", BEFORE)
        await conn.execute("INSERT INTO organizations(id,name,slug) VALUES($1,'a','a')", org)
        for person in (owner, other):
            await conn.execute(
                "INSERT INTO users(id,org_id,keycloak_id,email) VALUES($1,$2,$3,$4)",
                person, org, uuid.uuid4(), f"{person}@test.invalid",
            )
        for turn, status in ((running, "active"), (ended, "completed")):
            conversation = uuid.uuid4()
            await conn.execute(
                "INSERT INTO conversations(id,org_id,user_id,model) VALUES($1,$2,$3,'m')", conversation, org, owner
            )
            await conn.execute(
                "INSERT INTO interaction_turns(id,org_id,conversation_id,owner_id,status,limits,terminal_at) "
                "VALUES($1,$2,$3,$4,$5::text,'{}',CASE WHEN $5::text='active' THEN NULL ELSE now() END)",
                turn, org, conversation, owner, status,
            )

        await migrate("upgrade", AFTER)

        senders = {row["id"]: row["actor_id"] for row in await conn.fetch("SELECT id,actor_id FROM interaction_turns")}
        assert senders == {running: owner, ended: None}
        assert await conn.fetchval("SELECT relforcerowsecurity FROM pg_class WHERE relname='interaction_turns'")

        # A replica of the previous release, still running, knows nothing of senders.
        old_running, old_ended = uuid.uuid4(), uuid.uuid4()
        for turn, status in ((old_running, "active"), (old_ended, "completed")):
            conversation = uuid.uuid4()
            await conn.execute(
                "INSERT INTO conversations(id,org_id,user_id,model) VALUES($1,$2,$3,'m')", conversation, org, owner
            )
            await conn.execute(
                "INSERT INTO interaction_turns(id,org_id,conversation_id,owner_id,status,limits,terminal_at) "
                "VALUES($1,$2,$3,$4,$5::text,'{}',CASE WHEN $5::text='active' THEN NULL ELSE now() END)",
                turn, org, conversation, owner, status,
            )
        inserted = await conn.fetch(
            "SELECT id,actor_id FROM interaction_turns WHERE id=ANY($1::uuid[])", [old_running, old_ended]
        )
        assert {row["id"]: row["actor_id"] for row in inserted} == {old_running: owner, old_ended: None}

        await conn.execute("UPDATE interaction_turns SET actor_id=$1 WHERE id=$2", other, running)
        assert "would lose their sender" in await migrate("downgrade", BEFORE, success=False)
        # A removed sender's running turn must not quietly become the owner's.
        await conn.execute("UPDATE interaction_turns SET actor_id=NULL WHERE id=$1", running)
        assert "would lose their sender" in await migrate("downgrade", BEFORE, success=False)
        await conn.execute("UPDATE interaction_turns SET actor_id=owner_id WHERE id=$1", running)
        await migrate("downgrade", BEFORE)
        await migrate("upgrade", AFTER)
    finally:
        if conn is not None:
            await conn.close()
        await admin.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
        await admin.close()
