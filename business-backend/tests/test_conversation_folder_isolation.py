"""What the database and concurrent requests may never do to conversation folders."""

import asyncio
import uuid
from contextlib import asynccontextmanager

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from src.core.config import settings
from src.services.conversation_folders import FolderError, conversation_folder_service
from tests.test_rls import _runtime_db_url


@pytest_asyncio.fixture
async def owners():  # noqa: ANN201
    """Two committed users of one organization and one of another, each with a folder."""
    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    org, other_org = uuid.uuid4(), uuid.uuid4()
    people = {"mine": (org, uuid.uuid4()), "neighbour": (org, uuid.uuid4()), "outsider": (other_org, uuid.uuid4())}
    folders = {name: uuid.uuid4() for name in people}
    async with sessions() as s:
        for each in (org, other_org):
            await s.execute(text("INSERT INTO organizations(id,name,slug) VALUES(:o,'folders',:slug)"), dict(o=each, slug=str(each)))
        for name, (its_org, user) in people.items():
            await s.execute(
                text("INSERT INTO users(id,org_id,keycloak_id,email) VALUES(:u,:o,:k,:e)"),
                dict(u=user, o=its_org, k=uuid.uuid4(), e=f"{user}@test.invalid"),
            )
            await s.execute(
                text("INSERT INTO conversation_folders(id,org_id,user_id,name) VALUES(:f,:o,:u,:n)"),
                dict(f=folders[name], o=its_org, u=user, n=name),
            )
        await s.commit()
    yield sessions, people, folders
    async with sessions() as s:
        for each in (org, other_org):
            await s.execute(text("DELETE FROM organizations WHERE id=:o"), dict(o=each))
        await s.commit()
    await engine.dispose()


async def test_folder_tables_force_row_security_and_hide_other_organizations(owners) -> None:  # noqa: ANN001
    sessions, people, folders = owners
    async with sessions() as s:
        security = (
            await s.execute(
                text(
                    "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                    "WHERE relname IN ('conversation_folders','conversation_folder_items') ORDER BY relname"
                )
            )
        ).all()
    assert [tuple(row) for row in security] == [
        ("conversation_folder_items", True, True),
        ("conversation_folders", True, True),
    ]
    engine = create_async_engine(_runtime_db_url(), poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text("SELECT set_config('app.current_org_id', :o, true)"), dict(o=str(people["mine"][0]))
            )
            visible = set((await connection.scalars(text("SELECT id FROM conversation_folders"))).all())
    finally:
        await engine.dispose()
    assert visible == {folders["mine"], folders["neighbour"]}


async def test_the_database_refuses_another_users_parent_folder(owners) -> None:  # noqa: ANN001
    sessions, people, folders = owners
    org, user = people["mine"]
    async with sessions() as s:
        with pytest.raises(IntegrityError, match="conversation_folder"):
            await s.execute(
                text("INSERT INTO conversation_folders(id,org_id,user_id,parent_id,name) VALUES(:f,:o,:u,:p,'x')"),
                dict(f=uuid.uuid4(), o=org, u=user, p=folders["neighbour"]),
            )


async def test_the_database_refuses_filing_another_users_conversation(owners) -> None:  # noqa: ANN001
    sessions, people, folders = owners
    org, neighbour = people["neighbour"]
    conversation = uuid.uuid4()
    async with sessions() as s:
        await s.execute(
            text("INSERT INTO conversations(id,org_id,user_id,model,created_at,updated_at) VALUES(:c,:o,:u,'m',now(),now())"),
            dict(c=conversation, o=org, u=neighbour),
        )
        with pytest.raises(IntegrityError, match="fk_folder_item_conversation"):
            await s.execute(
                text("INSERT INTO conversation_folder_items(org_id,conversation_id,user_id,folder_id) VALUES(:o,:c,:u,:f)"),
                dict(o=org, c=conversation, u=people["mine"][1], f=folders["mine"]),
            )


async def test_two_opposite_moves_at_once_cannot_make_a_cycle(owners) -> None:  # noqa: ANN001
    sessions, people, folders = owners
    org, user = people["mine"]
    for attempt in range(5):
        async with sessions() as s:
            first = await conversation_folder_service.create(s, org, user, f"first{attempt}", None)
            second = await conversation_folder_service.create(s, org, user, f"second{attempt}", None)

        async def move(folder: uuid.UUID, under: uuid.UUID) -> str:
            async with sessions() as s:
                try:
                    await conversation_folder_service.update(s, org, user, folder, name=None, move=True, parent=under)
                except FolderError as error:
                    return error.code
                return "moved"

        outcomes = await asyncio.gather(move(first.id, second.id), move(second.id, first.id))

        assert sorted(outcomes) == ["folder_too_deep", "moved"]


async def test_a_user_manages_folders_under_the_rls_constrained_app_role(owners) -> None:  # noqa: ANN001
    sessions, people, _ = owners
    org, user = people["mine"]
    conversation = uuid.uuid4()
    async with sessions() as s:
        await s.execute(
            text("INSERT INTO conversations(id,org_id,user_id,model,status,created_at,updated_at) VALUES(:c,:o,:u,'m','active',now(),now())"),
            dict(c=conversation, o=org, u=user),
        )
        await s.commit()
    engine = create_async_engine(_runtime_db_url(), poolclass=NullPool)
    app = async_sessionmaker(engine, expire_on_commit=False)

    @asynccontextmanager
    async def as_app():  # noqa: ANN202
        async with app() as s:
            assert await s.scalar(text("SELECT current_user")) == "aurum_ai_app"
            await s.execute(text("SELECT set_config('app.current_org_id', :o, false)"), dict(o=str(org)))
            yield s

    try:
        async with as_app() as s:
            top = await conversation_folder_service.create(s, org, user, "top", None)
        async with as_app() as s:
            sub = await conversation_folder_service.create(s, org, user, "sub", top.id)
        async with as_app() as s:
            await conversation_folder_service.assign(s, org, user, conversation, sub.id)
        async with as_app() as s:
            await conversation_folder_service.assign(s, org, user, conversation, top.id)
        async with as_app() as s:
            counts = {row.name: count for row, count in await conversation_folder_service.list_with_counts(s, org, user)}
            assert (counts["top"], counts["sub"]) == (1, 0)
        async with as_app() as s:
            await conversation_folder_service.update(s, org, user, sub.id, name="renamed", move=True, parent=None)
        async with as_app() as s:
            await conversation_folder_service.assign(s, org, user, conversation, None)
        async with as_app() as s:
            await conversation_folder_service.assign(s, org, user, conversation, top.id)
        async with as_app() as s:
            await conversation_folder_service.delete(s, org, user, top.id)
        async with as_app() as s:
            assert await conversation_folder_service.folders_of(s, org, [conversation]) == {}
    finally:
        await engine.dispose()
