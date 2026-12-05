"""A user's own folders for their conversations."""

import uuid

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.auth import UserInfo, get_current_user, get_current_user_or_session
from src.core.dependencies import get_org_db_session, get_service_db_session
from src.middleware.error_handler import setup_exception_handlers
from src.models.organization import Organization
from src.models.user import User
from src.routers import chat, conversation_folders

FOLDERS = "/v1/conversation-folders"


def _client(db: AsyncSession, org: Organization, user: User) -> httpx.AsyncClient:
    identity = UserInfo(user_id=str(user.id), org_id=str(org.id), role="member", raw_claims={})

    async def override():  # noqa: ANN202
        yield db

    app = FastAPI()
    # The platform's own error shape, as the Business UI receives it.
    setup_exception_handlers(app)
    app.include_router(chat.router, prefix="/v1")
    app.include_router(conversation_folders.router, prefix="/v1")
    app.dependency_overrides[get_current_user] = lambda: identity
    app.dependency_overrides[get_current_user_or_session] = lambda: identity
    app.dependency_overrides[get_org_db_session] = override
    app.dependency_overrides[get_service_db_session] = override
    return httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.fixture
async def client(db: AsyncSession, test_org: Organization, test_user: User):  # noqa: ANN201
    async with _client(db, test_org, test_user) as http:
        yield http


@pytest.fixture
async def stranger(db: AsyncSession, test_org: Organization):  # noqa: ANN201
    """Another member of the same organization."""
    user = User(keycloak_id=uuid.uuid4(), email=f"{uuid.uuid4().hex}@example.com", org_id=test_org.id)
    db.add(user)
    await db.commit()
    async with _client(db, test_org, user) as http:
        yield http


async def _folder(client: httpx.AsyncClient, name: str, parent: str | None = None) -> str:
    made = await client.post(FOLDERS, json={"name": name, "parentId": parent})
    assert made.status_code == 201, made.text
    return str(made.json()["data"]["id"])


async def _conversation(client: httpx.AsyncClient, title: str) -> str:
    made = await client.post("/v1/conversations", json={"title": title, "model": "m"})
    return str(made.json()["data"]["id"])


async def _file(client: httpx.AsyncClient, conversation: str, folder: str | None) -> httpx.Response:
    return await client.put(f"/v1/conversations/{conversation}/folder", json={"folderId": folder})


async def _listed(client: httpx.AsyncClient, query: str = "") -> dict[str, str | None]:
    got = await client.get(f"/v1/conversations{query}")
    assert got.status_code == 200, got.text
    return {row["title"]: row["folderId"] for row in got.json()["data"]}


async def _folders(client: httpx.AsyncClient) -> dict[str, dict]:
    return {row["name"]: row for row in (await client.get(FOLDERS)).json()["data"]}


def _code(response: httpx.Response) -> str:
    return str(response.json()["error"]["code"])


async def test_folders_are_created_nested_renamed_and_listed(client: httpx.AsyncClient) -> None:
    work = await _folder(client, "  Work  ")
    reports = await _folder(client, "Reports", work)

    renamed = await client.patch(f"{FOLDERS}/{reports}", json={"name": "Reviews"})

    listed = await _folders(client)
    assert renamed.status_code == 200
    assert listed["Work"] == {"id": work, "name": "Work", "parentId": None, "conversationCount": 0}
    assert listed["Reviews"]["parentId"] == work


async def test_a_conversation_is_filed_moved_and_taken_out(client: httpx.AsyncClient) -> None:
    work, home = await _folder(client, "Work"), await _folder(client, "Home")
    first = await _conversation(client, "first")
    await _conversation(client, "second")

    assert (await _file(client, first, work)).status_code == 200
    assert await _listed(client) == {"first": work, "second": None}
    assert await _listed(client, "?folder=none") == {"second": None}
    assert await _listed(client, f"?folder={work}") == {"first": work}

    await _file(client, first, home)
    assert await _listed(client, f"?folder={work}") == {}
    assert (await _folders(client))["Home"]["conversationCount"] == 1

    out = await _file(client, first, None)
    assert out.json()["data"]["folderId"] is None
    assert await _listed(client, "?folder=none") == {"first": None, "second": None}


async def test_a_folder_list_pages_with_the_usual_cursor(client: httpx.AsyncClient) -> None:
    work = await _folder(client, "Work")
    for title in ("a", "b", "c"):
        await _file(client, await _conversation(client, title), work)

    first = await client.get(f"/v1/conversations?folder={work}&limit=2")
    rest = await client.get(
        f"/v1/conversations?folder={work}&limit=2&cursor={first.json()['pagination']['cursor']}"
    )

    titles = [row["title"] for page in (first, rest) for row in page.json()["data"]]
    assert sorted(titles) == ["a", "b", "c"] and rest.json()["pagination"]["hasMore"] is False


async def test_deleting_a_folder_keeps_its_conversations_and_removes_subfolders(
    client: httpx.AsyncClient,
) -> None:
    work = await _folder(client, "Work")
    reports = await _folder(client, "Reports", work)
    await _file(client, await _conversation(client, "top"), work)
    await _file(client, await _conversation(client, "nested"), reports)

    deleted = await client.delete(f"{FOLDERS}/{work}")

    assert deleted.status_code == 204
    assert await _folders(client) == {}
    assert await _listed(client, "?folder=none") == {"top": None, "nested": None}


async def test_a_deleted_conversation_is_neither_listed_nor_counted(client: httpx.AsyncClient) -> None:
    work = await _folder(client, "Work")
    gone = await _conversation(client, "gone")
    await _file(client, gone, work)

    await client.delete(f"/v1/conversations/{gone}")

    assert await _listed(client, f"?folder={work}") == {}
    assert (await _folders(client))["Work"]["conversationCount"] == 0
    assert (await _file(client, gone, work)).status_code == 410


@pytest.mark.parametrize("name", ["", "   ", "x" * 101])
async def test_a_folder_needs_a_name_of_reasonable_length(client: httpx.AsyncClient, name: str) -> None:
    assert (await client.post(FOLDERS, json={"name": name})).status_code == 400


async def test_sibling_names_differ_ignoring_case(client: httpx.AsyncClient) -> None:
    work = await _folder(client, "Work")
    home = await _folder(client, "Home")
    await _folder(client, "Work", work)  # the same name one level down is another place

    twice = await client.post(FOLDERS, json={"name": "work"})
    renamed = await client.patch(f"{FOLDERS}/{home}", json={"name": "WORK"})
    own_case = await client.patch(f"{FOLDERS}/{home}", json={"name": "HOME"})

    assert (twice.status_code, _code(twice)) == (409, "folder_name_taken")
    assert (renamed.status_code, _code(renamed)) == (409, "folder_name_taken")
    assert own_case.status_code == 200


async def test_folders_nest_no_deeper_than_one_level(client: httpx.AsyncClient) -> None:
    work = await _folder(client, "Work")
    reports = await _folder(client, "Reports", work)
    home = await _folder(client, "Home")

    third = await client.post(FOLDERS, json={"name": "Deep", "parentId": reports})
    with_children = await client.patch(f"{FOLDERS}/{work}", json={"parentId": home})
    into_itself = await client.patch(f"{FOLDERS}/{home}", json={"parentId": home})
    moved = await client.patch(f"{FOLDERS}/{reports}", json={"parentId": home})
    to_top = await client.patch(f"{FOLDERS}/{reports}", json={"parentId": None})

    for refused in (third, with_children, into_itself):
        assert (refused.status_code, _code(refused)) == (422, "folder_too_deep")
    assert moved.json()["data"]["parentId"] == home
    assert to_top.json()["data"]["parentId"] is None


async def test_a_user_has_a_bounded_number_of_folders(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.services import conversation_folders as service

    monkeypatch.setattr(service, "MAX_FOLDERS", 2)
    await _folder(client, "a")
    await _folder(client, "b")

    third = await client.post(FOLDERS, json={"name": "c"})

    assert (third.status_code, _code(third)) == (409, "folder_limit")


async def test_folders_and_their_contents_belong_to_one_user(
    client: httpx.AsyncClient, stranger: httpx.AsyncClient
) -> None:
    mine = await _folder(client, "Mine")
    my_conversation = await _conversation(client, "secret")
    await _file(client, my_conversation, mine)
    theirs = await _folder(stranger, "Mine")  # names are per user
    their_conversation = await _conversation(stranger, "theirs")

    assert list(await _folders(stranger)) == ["Mine"]
    assert (await _folders(stranger))["Mine"]["id"] == theirs
    assert await _listed(stranger, f"?folder={mine}") == {}
    attempts = [
        await stranger.patch(f"{FOLDERS}/{mine}", json={"name": "taken"}),
        await stranger.delete(f"{FOLDERS}/{mine}"),
        await stranger.post(FOLDERS, json={"name": "inside", "parentId": mine}),
        await stranger.patch(f"{FOLDERS}/{theirs}", json={"parentId": mine}),
        await _file(stranger, their_conversation, mine),
        await _file(stranger, my_conversation, theirs),
        await _file(stranger, my_conversation, None),
    ]
    assert [attempt.status_code for attempt in attempts] == [404, 404, 404, 404, 404, 403, 403]
    assert await _listed(client, f"?folder={mine}") == {"secret": mine}


async def test_moving_a_conversation_leaves_its_activity_alone(client: httpx.AsyncClient) -> None:
    work = await _folder(client, "Work")
    conversation = await _conversation(client, "kept")
    before = (await client.get("/v1/conversations")).json()["data"][0]

    after = (await _file(client, conversation, work)).json()["data"]

    assert (after["lastMessageAt"], after["createdAt"]) == (before["lastMessageAt"], before["createdAt"])
