"""What the database may never do to conversation shares."""

import uuid

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from src.core.config import settings
from tests.test_rls import _runtime_db_url

SHARE = (
    "INSERT INTO conversation_shares(id,org_id,conversation_id,user_id,group_id,role) "
    "VALUES(gen_random_uuid(),:o,:c,:u,:g,:role)"
)


@pytest_asyncio.fixture
async def world():  # noqa: ANN201
    """Two organizations, each with an owner, a colleague, a group and one conversation."""
    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    sides = {
        name: {key: uuid.uuid4() for key in ("org", "owner", "colleague", "group", "conversation")}
        for name in ("home", "away")
    }
    async with sessions() as s:
        for side in sides.values():
            await s.execute(
                text("INSERT INTO organizations(id,name,slug) VALUES(:o,'shares',:slug)"),
                dict(o=side["org"], slug=str(side["org"])),
            )
            for person in ("owner", "colleague"):
                await s.execute(
                    text("INSERT INTO users(id,org_id,keycloak_id,email) VALUES(:u,:o,:k,:e)"),
                    dict(u=side[person], o=side["org"], k=uuid.uuid4(), e=f"{side[person]}@test.invalid"),
                )
            await s.execute(
                text("INSERT INTO groups(id,org_id,name) VALUES(:g,:o,'team')"),
                dict(g=side["group"], o=side["org"]),
            )
            await s.execute(
                text("INSERT INTO conversations(id,org_id,user_id,model) VALUES(:c,:o,:u,'m')"),
                dict(c=side["conversation"], o=side["org"], u=side["owner"]),
            )
        await s.commit()
    yield sessions, sides["home"], sides["away"]
    async with sessions() as s:
        for side in sides.values():
            await s.execute(text("DELETE FROM organizations WHERE id=:o"), dict(o=side["org"]))
        await s.commit()
    await engine.dispose()


def _share(side, *, user=None, group=None, role="viewer"):  # noqa: ANN001, ANN202
    return dict(o=side["org"], c=side["conversation"], u=user, g=group, role=role)


async def _count(sessions, side) -> int:  # noqa: ANN001
    async with sessions() as s:
        return await s.scalar(
            text("SELECT count(*) FROM conversation_shares WHERE org_id=:o"), dict(o=side["org"])
        )


async def test_the_share_table_forces_row_security_and_hides_other_organizations(world) -> None:  # noqa: ANN001
    sessions, home, away = world
    async with sessions() as s:
        await s.execute(text(SHARE), _share(home, user=home["colleague"]))
        await s.execute(text(SHARE), _share(away, user=away["colleague"]))
        await s.commit()
        security = (
            await s.execute(
                text("SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname='conversation_shares'")
            )
        ).one()
    assert tuple(security) == (True, True)
    engine = create_async_engine(_runtime_db_url(), poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text("SELECT set_config('app.current_org_id', :o, true)"), dict(o=str(home["org"]))
            )
            visible = (await connection.scalars(text("SELECT org_id FROM conversation_shares"))).all()
    finally:
        await engine.dispose()
    assert visible == [home["org"]]


@pytest.mark.parametrize("recipient", ["user", "group"])
async def test_a_share_cannot_name_another_organizations_recipient(world, recipient: str) -> None:  # noqa: ANN001
    sessions, home, away = world
    other = {"user": away["colleague"]} if recipient == "user" else {"group": away["group"]}
    async with sessions() as s:
        with pytest.raises(IntegrityError, match="fk_conversation_share"):
            await s.execute(text(SHARE), _share(home, **other))


async def test_a_share_has_exactly_one_recipient_and_only_views(world) -> None:  # noqa: ANN001
    sessions, home, _ = world
    for wrong, constraint in (
        (_share(home), "ck_conversation_share_recipient"),
        (_share(home, user=home["colleague"], group=home["group"]), "ck_conversation_share_recipient"),
        (_share(home, user=home["colleague"], role="participant"), "ck_conversation_share_role"),
    ):
        async with sessions() as s:
            with pytest.raises(IntegrityError, match=constraint):
                await s.execute(text(SHARE), wrong)


@pytest.mark.parametrize("recipient", ["user", "group"])
async def test_one_row_per_conversation_and_recipient(world, recipient: str) -> None:  # noqa: ANN001
    sessions, home, _ = world
    who = {"user": home["colleague"]} if recipient == "user" else {"group": home["group"]}
    async with sessions() as s:
        await s.execute(text(SHARE), _share(home, **who))
        with pytest.raises(IntegrityError, match="uq_conversation_share"):
            await s.execute(text(SHARE), _share(home, **who))


@pytest.mark.parametrize(
    ("table", "key"), [("users", "colleague"), ("groups", "group"), ("conversations", "conversation")]
)
async def test_shares_leave_with_their_recipient_but_outlive_the_conversation_row(
    world, table: str, key: str  # noqa: ANN001
) -> None:
    sessions, home, _ = world
    async with sessions() as s:
        await s.execute(text(SHARE), _share(home, user=home["colleague"]))
        await s.execute(text(SHARE), _share(home, group=home["group"]))
        await s.execute(text(f"DELETE FROM {table} WHERE id=:i"), dict(i=home[key]))
        await s.commit()
    # The conversation's identity stays after its row is gone (an archive purge), and so do shares.
    assert await _count(sessions, home) == (2 if table == "conversations" else 1)
