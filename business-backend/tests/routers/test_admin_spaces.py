"""The administrator's view of spaces: who made them, how big they are, and repair. Never titles."""

import uuid

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport
from sqlalchemy import select

from src.core.auth import UserInfo, get_current_user
from src.core.capability_catalog import Capability
from src.core.dependencies import get_org_db_session
from src.middleware.error_handler import setup_exception_handlers
from src.models.authorization_audit_event import AuthorizationAuditEvent
from src.routers import admin_spaces
from tests.sharing_support import Team, code, conversation, grant, make_space, space_members


@pytest.fixture
async def spaces(team: Team) -> Team:
    await grant(team.db, team.org, Capability.CONVERSATIONS_SHARE, Capability.SPACES_CREATE)
    return team


def _admin(db, org_id: uuid.UUID, user_id: uuid.UUID, role: str = "org_admin") -> httpx.AsyncClient:  # noqa: ANN001
    async def session():  # noqa: ANN202
        yield db

    app = FastAPI()
    setup_exception_handlers(app)
    app.include_router(admin_spaces.router, prefix="/v1/admin")
    app.dependency_overrides[get_current_user] = lambda: UserInfo(user_id=str(user_id), org_id=str(org_id), role=role)
    app.dependency_overrides[get_org_db_session] = session
    return httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def test_an_administrator_sees_the_spaces_with_their_sizes_and_never_a_conversation(spaces: Team) -> None:
    space = await make_space(spaces.owner, "Quarterly close")
    await space_members(spaces.owner, space, managers=[spaces.owner.id], participants=[spaces.friend.id])
    conv = await conversation(spaces.owner, "Salary review of Anna")
    assert (await spaces.owner.http.put(f"/v1/conversations/{conv}/space", json={"spaceId": space})).status_code == 200
    await make_space(spaces.owner, "Another")

    async with _admin(spaces.db, spaces.org.id, spaces.stranger.user.id) as http:
        first = (await http.get("/v1/admin/spaces?limit=1")).json()
        second = (await http.get(f"/v1/admin/spaces?limit=1&cursor={first['pagination']['cursor']}")).json()
        rows = first["data"] + second["data"]

    assert second["pagination"]["hasMore"] is False
    closing = next(r for r in rows if r["name"] == "Quarterly close")
    assert closing["creator"] == {"id": spaces.owner.id, "name": "Owner", "email": spaces.owner.user.email}
    assert (closing["memberCount"], closing["managerCount"], closing["conversationCount"]) == (2, 1, 1)
    assert all(set(r) == {"id", "name", "creator", "memberCount", "managerCount", "conversationCount", "createdAt"} for r in rows)
    assert "Salary" not in str(rows)


async def test_a_member_who_is_not_an_administrator_is_refused(spaces: Team) -> None:
    async with _admin(spaces.db, spaces.org.id, spaces.owner.user.id, role="member") as http:
        assert (await http.get("/v1/admin/spaces")).status_code == 403


async def test_an_administrator_names_a_manager_and_it_is_audited(spaces: Team) -> None:
    space = await make_space(spaces.owner)
    admin = spaces.stranger.user.id
    async with _admin(spaces.db, spaces.org.id, admin) as http:
        added = await http.post(f"/v1/admin/spaces/{space}/managers", json={"userId": spaces.friend.id})
        again = await http.post(f"/v1/admin/spaces/{space}/managers", json={"userId": spaces.friend.id})
        unknown = await http.post(f"/v1/admin/spaces/{space}/managers", json={"userId": str(uuid.uuid4())})

    assert added.status_code == 204 and again.status_code == 204
    assert code(unknown) == "space_member_not_found"
    members = (await spaces.friend.http.get(f"/v1/spaces/{space}/members")).json()["data"]
    assert [m["role"] for m in members if m["user"] and m["user"]["id"] == spaces.friend.id] == ["manager"]
    event = await spaces.db.scalar(
        select(AuthorizationAuditEvent).where(
            AuthorizationAuditEvent.resource_id == space,
            AuthorizationAuditEvent.action == "space.members",
            AuthorizationAuditEvent.actor_id == admin,
        )
    )
    assert event is not None


async def test_an_existing_member_becomes_a_manager_without_a_second_row(spaces: Team) -> None:
    space = await make_space(spaces.owner)
    await space_members(spaces.owner, space, managers=[spaces.owner.id], viewers=[spaces.friend.id])
    async with _admin(spaces.db, spaces.org.id, spaces.stranger.user.id) as http:
        assert (await http.post(f"/v1/admin/spaces/{space}/managers", json={"userId": spaces.friend.id})).status_code == 204
    members = (await spaces.owner.http.get(f"/v1/spaces/{space}/members")).json()["data"]
    assert sorted(m["role"] for m in members) == ["manager", "manager"]


async def test_an_administrator_removes_a_member_but_not_the_last_manager(spaces: Team) -> None:
    space = await make_space(spaces.owner)
    await space_members(spaces.owner, space, managers=[spaces.owner.id], participants=[spaces.friend.id])
    members = (await spaces.owner.http.get(f"/v1/spaces/{space}/members")).json()["data"]
    by_user = {m["user"]["id"]: m["id"] for m in members}
    async with _admin(spaces.db, spaces.org.id, spaces.stranger.user.id) as http:
        last = await http.delete(f"/v1/admin/spaces/{space}/members/{by_user[spaces.owner.id]}")
        removed = await http.delete(f"/v1/admin/spaces/{space}/members/{by_user[spaces.friend.id]}")
        gone = await http.delete(f"/v1/admin/spaces/{space}/members/{by_user[spaces.friend.id]}")
    assert last.status_code == 422 and code(last) == "space_last_manager"
    assert removed.status_code == 204
    assert code(gone) == "space_member_not_found"


async def test_an_administrator_deletes_a_space_and_the_conversations_stay(spaces: Team) -> None:
    space = await make_space(spaces.owner)
    conv = await conversation(spaces.owner)
    await spaces.owner.http.put(f"/v1/conversations/{conv}/space", json={"spaceId": space})
    async with _admin(spaces.db, spaces.org.id, spaces.stranger.user.id) as http:
        assert (await http.delete(f"/v1/admin/spaces/{space}")).status_code == 204
        again = await http.delete(f"/v1/admin/spaces/{space}")
    assert again.status_code == 404 and code(again) == "space_not_found"
    assert (await spaces.owner.http.get(f"/v1/conversations/{conv}")).status_code == 200
    event = await spaces.db.scalar(
        select(AuthorizationAuditEvent).where(
            AuthorizationAuditEvent.resource_id == space, AuthorizationAuditEvent.action == "space.delete"
        )
    )
    assert event.actor_id == spaces.stranger.user.id


async def test_an_administrator_lists_the_members_of_a_space_they_are_not_in(spaces: Team) -> None:
    space = await make_space(spaces.owner)
    await space_members(
        spaces.owner, space, managers=[spaces.owner.id], participant_groups=[str(spaces.group.id)], viewers=[spaces.friend.id]
    )
    async with _admin(spaces.db, spaces.org.id, spaces.stranger.user.id) as http:
        listed = await http.get(f"/v1/admin/spaces/{space}/members")
        unknown = await http.get(f"/v1/admin/spaces/{uuid.uuid4()}/members")
    names = sorted((m["user"] or m["group"])["name"] for m in listed.json()["data"])
    assert names == ["Analysts", "Friend", "Owner"]
    assert unknown.status_code == 404 and code(unknown) == "space_not_found"
