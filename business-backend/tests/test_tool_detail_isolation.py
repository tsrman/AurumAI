"""What the database may never do to the details of a tool call."""

import uuid

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from src.core.config import settings
from tests.test_rls import _runtime_db_url

TURN = (
    "INSERT INTO interaction_turns(id,org_id,conversation_id,owner_id,actor_id,status,limits) "
    "VALUES(:t,:o,:c,:u,:u,'completed','{}')"
)
DETAIL = (
    "INSERT INTO turn_tool_details(org_id,turn_id,call_id,conversation_id,user_id,tool,status) "
    "VALUES(:o,:t,:call,:c,:u,'hermes.terminal',:status)"
)


@pytest_asyncio.fixture
async def world():  # noqa: ANN201
    """Two organizations, each with a person, a conversation and a finished turn."""
    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    sides = {
        name: {key: uuid.uuid4() for key in ("org", "user", "conversation", "turn")} for name in ("home", "away")
    }
    async with sessions() as s:
        for side in sides.values():
            await s.execute(
                text("INSERT INTO organizations(id,name,slug) VALUES(:o,'details',:slug)"),
                dict(o=side["org"], slug=str(side["org"])),
            )
            await s.execute(
                text("INSERT INTO users(id,org_id,keycloak_id,email) VALUES(:u,:o,:k,:e)"),
                dict(u=side["user"], o=side["org"], k=uuid.uuid4(), e=f"{side['user']}@test.invalid"),
            )
            await s.execute(
                text("INSERT INTO conversations(id,org_id,user_id,model) VALUES(:c,:o,:u,'m')"),
                dict(c=side["conversation"], o=side["org"], u=side["user"]),
            )
            await s.execute(text(TURN), dict(t=side["turn"], o=side["org"], c=side["conversation"], u=side["user"]))
        await s.commit()
    yield sessions, sides["home"], sides["away"]
    async with sessions() as s:
        for side in sides.values():
            await s.execute(text("DELETE FROM organizations WHERE id=:o"), dict(o=side["org"]))
        await s.commit()
    await engine.dispose()


def _detail(side, *, call="call-1", status="completed", **override):  # noqa: ANN001, ANN202
    return {
        "o": side["org"], "t": side["turn"], "c": side["conversation"], "u": side["user"],
        "call": call, "status": status, **override,
    }


async def _count(sessions, side) -> int:  # noqa: ANN001
    async with sessions() as s:
        return await s.scalar(text("SELECT count(*) FROM turn_tool_details WHERE org_id=:o"), dict(o=side["org"]))


async def test_the_table_forces_row_security_and_hides_other_organizations(world) -> None:  # noqa: ANN001
    sessions, home, away = world
    async with sessions() as s:
        for side in (home, away):
            await s.execute(text(DETAIL), _detail(side))
        await s.commit()
        flags = (
            await s.execute(
                text("SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname='turn_tool_details'")
            )
        ).one()
    assert tuple(flags) == (True, True)
    engine = create_async_engine(_runtime_db_url(), poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text("SELECT set_config('app.current_org_id', :o, true)"), dict(o=str(home["org"]))
            )
            assert set((await connection.scalars(text("SELECT org_id FROM turn_tool_details"))).all()) == {home["org"]}
    finally:
        await engine.dispose()


async def test_a_detail_cannot_name_another_organizations_turn_or_person(world) -> None:  # noqa: ANN001
    sessions, home, away = world
    async with sessions() as s:
        with pytest.raises(IntegrityError, match="fk_turn_tool_detail_turn"):
            await s.execute(text(DETAIL), _detail(home, t=away["turn"]))
    async with sessions() as s:
        with pytest.raises(IntegrityError, match="fk_turn_tool_detail_user"):
            await s.execute(text(DETAIL), _detail(home, u=away["user"]))


async def test_a_call_has_one_detail_with_a_known_status_and_bounded_text(world) -> None:  # noqa: ANN001
    sessions, home, _ = world
    async with sessions() as s:
        await s.execute(text(DETAIL), _detail(home))
        await s.commit()
    async with sessions() as s:
        with pytest.raises(IntegrityError, match="turn_tool_details_pkey"):
            await s.execute(text(DETAIL), _detail(home))
    async with sessions() as s:
        with pytest.raises(IntegrityError, match="ck_turn_tool_detail_status"):
            await s.execute(text(DETAIL), _detail(home, call="call-2", status="weird"))
    async with sessions() as s:
        with pytest.raises(IntegrityError, match="ck_turn_tool_detail_text"):
            await s.execute(
                text(
                    "INSERT INTO turn_tool_details(org_id,turn_id,call_id,conversation_id,user_id,tool,status,"
                    "output_text) VALUES(:o,:t,'c3',:c,:u,'x','completed',repeat('a',20000))"
                ),
                _detail(home),
            )


async def test_details_go_with_their_turn_and_with_their_person(world) -> None:  # noqa: ANN001
    sessions, home, away = world
    async with sessions() as s:
        for side in (home, away):
            await s.execute(text(DETAIL), _detail(side))
        await s.commit()
    async with sessions() as s:
        await s.execute(text("DELETE FROM interaction_turns WHERE id=:t"), dict(t=home["turn"]))
        await s.commit()
    assert await _count(sessions, home) == 0
    assert await _count(sessions, away) == 1
    async with sessions() as s:
        await s.execute(text("DELETE FROM interaction_turns WHERE id=:t"), dict(t=away["turn"]))
        await s.execute(text(TURN), dict(t=away["turn"], o=away["org"], c=away["conversation"], u=away["user"]))
        await s.execute(text(DETAIL), _detail(away))
        await s.commit()
        await s.execute(text("UPDATE interaction_turns SET actor_id=NULL WHERE id=:t"), dict(t=away["turn"]))
        await s.execute(text("DELETE FROM users WHERE id=:u"), dict(u=away["user"]))
        await s.commit()
    assert await _count(sessions, away) == 0
