"""What the database may never do to team spaces, their members and their conversations."""

import uuid

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from src.core.config import settings
from tests.test_rls import _runtime_db_url

SPACE = "INSERT INTO spaces(id,org_id,name,created_by) VALUES(:s,:o,'team',:u)"
MEMBER = (
    "INSERT INTO space_members(id,org_id,space_id,user_id,group_id,role) "
    "VALUES(gen_random_uuid(),:o,:s,:u,:g,:role)"
)
PLACED = "INSERT INTO space_conversations(org_id,conversation_id,space_id) VALUES(:o,:c,:s)"
TABLES = ("spaces", "space_members", "space_conversations")


@pytest_asyncio.fixture
async def world():  # noqa: ANN201
    """Two organizations, each with an owner, a colleague, a group, a conversation and a space."""
    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    sides = {
        name: {key: uuid.uuid4() for key in ("org", "owner", "colleague", "group", "conversation", "space")}
        for name in ("home", "away")
    }
    async with sessions() as s:
        for side in sides.values():
            await s.execute(
                text("INSERT INTO organizations(id,name,slug) VALUES(:o,'spaces',:slug)"),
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
            await s.execute(text(SPACE), dict(s=side["space"], o=side["org"], u=side["owner"]))
        await s.commit()
    yield sessions, sides["home"], sides["away"]
    async with sessions() as s:
        for side in sides.values():
            await s.execute(text("DELETE FROM organizations WHERE id=:o"), dict(o=side["org"]))
        await s.commit()
    await engine.dispose()


def _member(side, *, user=None, group=None, role="participant"):  # noqa: ANN001, ANN202
    return dict(o=side["org"], s=side["space"], u=user, g=group, role=role)


def _placed(side, *, space=None, conversation=None):  # noqa: ANN001, ANN202
    return dict(o=side["org"], c=conversation or side["conversation"], s=space or side["space"])


async def _count(sessions, table: str, side) -> int:  # noqa: ANN001
    async with sessions() as s:
        return await s.scalar(text(f"SELECT count(*) FROM {table} WHERE org_id=:o"), dict(o=side["org"]))


async def test_the_space_tables_force_row_security_and_hide_other_organizations(world) -> None:  # noqa: ANN001
    sessions, home, away = world
    async with sessions() as s:
        for side in (home, away):
            await s.execute(text(MEMBER), _member(side, user=side["colleague"]))
            await s.execute(text(PLACED), _placed(side))
        await s.commit()
        security = (
            await s.execute(
                text(
                    "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                    "WHERE relname = ANY(:names) ORDER BY relname"
                ),
                dict(names=list(TABLES)),
            )
        ).all()
    assert [tuple(row) for row in security] == [(name, True, True) for name in sorted(TABLES)]
    engine = create_async_engine(_runtime_db_url(), poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text("SELECT set_config('app.current_org_id', :o, true)"), dict(o=str(home["org"]))
            )
            for table in TABLES:
                visible = (await connection.scalars(text(f"SELECT org_id FROM {table}"))).all()
                assert set(visible) == {home["org"]}, table
    finally:
        await engine.dispose()


@pytest.mark.parametrize("recipient", ["user", "group"])
async def test_a_space_cannot_name_another_organizations_member(world, recipient: str) -> None:  # noqa: ANN001
    sessions, home, away = world
    other = {"user": away["colleague"]} if recipient == "user" else {"group": away["group"]}
    async with sessions() as s:
        with pytest.raises(IntegrityError, match="fk_space_member"):
            await s.execute(text(MEMBER), _member(home, **other))


async def test_a_space_cannot_hold_another_organizations_conversation_or_be_another_organizations(
    world,  # noqa: ANN001
) -> None:
    sessions, home, away = world
    async with sessions() as s:
        with pytest.raises(IntegrityError, match="fk_space_conversation_identity"):
            await s.execute(text(PLACED), _placed(home, conversation=away["conversation"]))
    async with sessions() as s:
        with pytest.raises(IntegrityError, match="fk_space_conversation_space"):
            await s.execute(text(PLACED), _placed(home, space=away["space"]))
    async with sessions() as s:
        with pytest.raises(IntegrityError, match="fk_space_member_space"):
            await s.execute(text(MEMBER), _member({**home, "space": away["space"]}, user=home["colleague"]))


async def test_a_member_is_one_person_or_one_group_with_a_known_role_and_a_group_never_manages(
    world,  # noqa: ANN001
) -> None:
    sessions, home, _ = world
    for wrong, constraint in (
        (_member(home), "ck_space_member_recipient"),
        (_member(home, user=home["colleague"], group=home["group"]), "ck_space_member_recipient"),
        (_member(home, user=home["colleague"], role="owner"), "ck_space_member_role"),
        (_member(home, group=home["group"], role="manager"), "ck_space_member_group_role"),
    ):
        async with sessions() as s:
            with pytest.raises(IntegrityError, match=constraint):
                await s.execute(text(MEMBER), wrong)
    async with sessions() as s:
        await s.execute(text(MEMBER), _member(home, user=home["colleague"], role="manager"))
        await s.execute(text(MEMBER), _member(home, group=home["group"], role="viewer"))
        await s.commit()
    assert await _count(sessions, "space_members", home) == 2


@pytest.mark.parametrize("recipient", ["user", "group"])
async def test_one_row_per_space_and_member(world, recipient: str) -> None:  # noqa: ANN001
    sessions, home, _ = world
    who = {"user": home["colleague"]} if recipient == "user" else {"group": home["group"]}
    async with sessions() as s:
        await s.execute(text(MEMBER), _member(home, **who))
        with pytest.raises(IntegrityError, match="uq_space_member"):
            await s.execute(text(MEMBER), _member(home, **who))


async def test_a_conversation_is_in_one_space_only(world) -> None:  # noqa: ANN001
    sessions, home, _ = world
    second = uuid.uuid4()
    async with sessions() as s:
        await s.execute(text(SPACE), dict(s=second, o=home["org"], u=home["owner"]))
        await s.execute(text(PLACED), _placed(home))
        with pytest.raises(IntegrityError, match="space_conversations_pkey"):
            await s.execute(text(PLACED), _placed(home, space=second))


@pytest.mark.parametrize(("table", "key"), [("users", "colleague"), ("groups", "group")])
async def test_members_leave_with_their_person_or_group(world, table: str, key: str) -> None:  # noqa: ANN001
    sessions, home, _ = world
    async with sessions() as s:
        await s.execute(text(MEMBER), _member(home, user=home["colleague"]))
        await s.execute(text(MEMBER), _member(home, group=home["group"]))
        await s.execute(text(f"DELETE FROM {table} WHERE id=:i"), dict(i=home[key]))
        await s.commit()
    assert await _count(sessions, "space_members", home) == 1


async def test_deleting_a_space_removes_its_members_and_placements_not_the_conversations(
    world,  # noqa: ANN001
) -> None:
    sessions, home, _ = world
    async with sessions() as s:
        await s.execute(text(MEMBER), _member(home, user=home["colleague"]))
        await s.execute(text(PLACED), _placed(home))
        await s.execute(text("DELETE FROM spaces WHERE id=:s"), dict(s=home["space"]))
        await s.commit()
        conversations = await s.scalar(
            text("SELECT count(*) FROM conversations WHERE id=:c"), dict(c=home["conversation"])
        )
    assert [await _count(sessions, table, home) for table in ("space_members", "space_conversations")] == [0, 0]
    assert conversations == 1


async def test_a_placement_outlives_the_conversation_row_like_a_share(world) -> None:  # noqa: ANN001
    sessions, home, _ = world
    async with sessions() as s:
        await s.execute(text(PLACED), _placed(home))
        await s.execute(text("DELETE FROM conversations WHERE id=:c"), dict(c=home["conversation"]))
        await s.commit()
    # The conversation's identity stays after its row is gone (an archive purge), so does the placement.
    assert await _count(sessions, "space_conversations", home) == 1


async def test_the_space_capability_is_known_to_the_database(world) -> None:  # noqa: ANN001
    sessions, home, _ = world
    async with sessions() as s:
        await s.execute(
            text("INSERT INTO organization_capabilities(org_id,capability) VALUES(:o,'spaces.create')"),
            dict(o=home["org"]),
        )
        await s.execute(
            text("INSERT INTO group_capabilities(group_id,capability) VALUES(:g,'spaces.create')"),
            dict(g=home["group"]),
        )
        await s.commit()
