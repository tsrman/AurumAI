"""Finding whom to share with, and the administrator's control over shares."""

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from httpx import ASGITransport
from sqlalchemy import select

from src.core.auth import UserInfo, get_current_user
from src.core.capability_catalog import Capability
from src.core.config import settings
from src.core.dependencies import get_org_db_session
from src.core.keycloak import keycloak_client
from src.middleware.error_handler import setup_exception_handlers
from src.models.authorization_audit_event import AuthorizationAuditEvent
from src.models.group import Group
from src.models.organization import Organization
from src.models.user import User
from src.routers import admin_conversation_shares
from tests.sharing_support import Team, code, conversation, grant, share


@pytest.fixture
async def sharing(team: Team) -> Team:
    await grant(team.db, team.org, Capability.CONVERSATIONS_SHARE)
    return team


async def _search(team: Team, needle: str, person=None) -> httpx.Response:  # noqa: ANN001
    return await (person or team.owner).http.get("/v1/share-recipients", params={"search": needle})


async def test_recipients_are_found_by_name_or_address_without_the_caller(sharing: Team) -> None:
    found = (await _search(sharing, "FRIE")).json()["data"]
    assert found == {"users": [{"id": sharing.friend.id, "name": "Friend", "email": sharing.friend.user.email}], "groups": []}
    assert [g["name"] for g in (await _search(sharing, "analy")).json()["data"]["groups"]] == ["Analysts"]
    everyone = (await _search(sharing, "@example.com")).json()["data"]["users"]
    assert sharing.owner.id not in {u["id"] for u in everyone} and len(everyone) == 3


async def test_the_search_leaks_neither_other_organizations_nor_the_whole_directory(sharing: Team) -> None:
    other = Organization(name="Other", slug=f"other-{uuid.uuid4().hex[:8]}")
    sharing.db.add(other)
    await sharing.db.commit()
    sharing.db.add_all(
        [
            User(keycloak_id=uuid.uuid4(), email=f"friend-{uuid.uuid4().hex}@other.test", org_id=other.id),
            Group(org_id=other.id, name="Analysts abroad"),
            User(keycloak_id=uuid.uuid4(), email=f"gone-{uuid.uuid4().hex}@example.com", org_id=sharing.org.id, status="disabled"),
            *[
                User(keycloak_id=uuid.uuid4(), email=f"crowd{i}-{uuid.uuid4().hex[:6]}@example.com", org_id=sharing.org.id)
                for i in range(30)
            ],
            *[Group(org_id=sharing.org.id, name=f"crowd {i}") for i in range(30)],
        ]
    )
    await sharing.db.commit()

    assert (await _search(sharing, "other.test")).json()["data"]["users"] == []
    assert (await _search(sharing, "abroad")).json()["data"]["groups"] == []
    assert (await _search(sharing, "gone-")).json()["data"]["users"] == []
    crowd = (await _search(sharing, "crowd")).json()["data"]
    assert len(crowd["users"]) + len(crowd["groups"]) == 20 and crowd["users"] and crowd["groups"]
    for wildcard in ("%%", "__"):
        assert (await _search(sharing, wildcard)).json()["data"] == {"users": [], "groups": []}
    for short in ("a", " a ", ""):
        assert (await _search(sharing, short)).status_code in (400, 422)


async def test_searching_needs_the_capability(team: Team) -> None:
    assert (await _search(team, "friend")).status_code == 403


def _admin(db, org_id: uuid.UUID, user_id: uuid.UUID, role: str = "org_admin") -> httpx.AsyncClient:  # noqa: ANN001
    async def session():  # noqa: ANN202
        yield db

    app = FastAPI()
    setup_exception_handlers(app)
    app.include_router(admin_conversation_shares.router, prefix="/v1/admin")
    app.dependency_overrides[get_current_user] = lambda: UserInfo(user_id=str(user_id), org_id=str(org_id), role=role)
    app.dependency_overrides[get_org_db_session] = session
    return httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def test_an_administrator_sees_who_shares_with_whom_and_never_what(sharing: Team) -> None:
    conv = await conversation(sharing.owner, "Salary review of Anna")
    await share(sharing.owner, conv, users=[sharing.friend.id], groups=[str(sharing.group.id)])
    org, admin = sharing.org.id, sharing.stranger.user.id

    async with _admin(sharing.db, org, admin) as http:
        first = (await http.get("/v1/admin/conversation-shares?limit=1")).json()
        second = await http.get(f"/v1/admin/conversation-shares?limit=1&cursor={first['pagination']['cursor']}")
        rows = first["data"] + second.json()["data"]

    assert second.json()["pagination"]["hasMore"] is False
    assert {r["conversationId"] for r in rows} == {conv}
    assert all(r["owner"] == {"id": sharing.owner.id, "name": "Owner", "email": sharing.owner.user.email} for r in rows)
    assert sorted((r["user"] or r["group"])["name"] for r in rows) == ["Analysts", "Friend"]
    assert all(set(r) == {"id", "conversationId", "owner", "user", "group", "role", "createdAt"} for r in rows)
    assert "Salary" not in str(rows)


async def test_an_administrator_revokes_a_share_and_it_is_audited(sharing: Team) -> None:
    conv = await conversation(sharing.owner)
    share_id = (await share(sharing.owner, conv, users=[sharing.friend.id])).json()["data"][0]["id"]
    admin = sharing.stranger.user.id

    async with _admin(sharing.db, sharing.org.id, admin) as http:
        assert (await http.delete(f"/v1/admin/conversation-shares/{share_id}")).status_code == 204
        again = await http.delete(f"/v1/admin/conversation-shares/{share_id}")

    assert again.status_code == 404 and code(again) == "share_not_found"
    assert (await sharing.friend.http.get(f"/v1/conversations/{conv}")).status_code == 403
    event = await sharing.db.scalar(
        select(AuthorizationAuditEvent).where(
            AuthorizationAuditEvent.resource_id == conv, AuthorizationAuditEvent.action == "share.revoke"
        )
    )
    assert event.actor_id == admin


async def test_another_organization_and_ordinary_members_get_nothing(sharing: Team) -> None:
    conv = await conversation(sharing.owner)
    share_id = (await share(sharing.owner, conv, users=[sharing.friend.id])).json()["data"][0]["id"]

    async with _admin(sharing.db, uuid.uuid4(), uuid.uuid4()) as foreign:
        assert (await foreign.get("/v1/admin/conversation-shares")).json()["data"] == []
        assert (await foreign.delete(f"/v1/admin/conversation-shares/{share_id}")).status_code == 404
    async with _admin(sharing.db, sharing.org.id, sharing.friend.user.id, role="member") as member:
        assert (await member.get("/v1/admin/conversation-shares")).status_code == 403
        assert (await member.delete(f"/v1/admin/conversation-shares/{share_id}")).status_code == 403


@pytest.mark.parametrize("audience,expected", [("admin-ui", 200), ("business-ui", 401)])
async def test_a_business_token_does_not_open_the_administrators_list(
    team: Team, audience: str, expected: int, monkeypatch
) -> None:
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    monkeypatch.setattr(settings, "KEYCLOAK_CLIENT_ID", "admin-ui")

    async def signing_key(_):  # noqa: ANN001, ANN202
        return private.public_key()

    monkeypatch.setattr(keycloak_client, "get_signing_key", signing_key)
    token = jwt.encode(
        {
            "sub": team.owner.id,
            "org_id": str(team.org.id),
            "role": "org_admin",
            "iss": settings.KEYCLOAK_ISSUER or f"{settings.KEYCLOAK_URL}/realms/{settings.KEYCLOAK_REALM}",
            "exp": datetime.now(UTC) + timedelta(seconds=300),
            "aud": audience,
        },
        private,
        algorithm="RS256",
        headers={"kid": "k"},
    )
    http = _admin(team.db, team.org.id, team.owner.user.id)
    del http._transport.app.dependency_overrides[get_current_user]  # type: ignore[attr-defined]

    async with http:
        response = await http.get("/v1/admin/conversation-shares", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == expected, response.text


def test_each_route_lives_in_one_application() -> None:
    from pathlib import Path

    source = Path(__file__).parents[2] / "src"
    assert "admin_conversation_shares" in (source / "main_admin.py").read_text()
    assert "admin_conversation_shares" not in (source / "main_business.py").read_text()


async def test_the_administrators_list_leaves_out_deleted_conversations(sharing: Team) -> None:
    """A deleted conversation cannot be read by anyone, so there is nothing to revoke."""
    gone, kept = await conversation(sharing.owner, "Gone"), await conversation(sharing.owner, "Kept")
    for conv in (gone, kept):
        await share(sharing.owner, conv, users=[sharing.friend.id])
    sharing.db.info.pop("conversation_fence", None)
    assert (await sharing.owner.http.delete(f"/v1/conversations/{gone}")).status_code == 204

    async with _admin(sharing.db, sharing.org.id, sharing.stranger.user.id) as http:
        listed = (await http.get("/v1/admin/conversation-shares")).json()["data"]

    assert [row["conversationId"] for row in listed] == [kept]
