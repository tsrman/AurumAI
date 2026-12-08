"""People of one organization, each with an HTTP client, for the sharing tests."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.auth import UserInfo, get_current_user, get_current_user_or_session
from src.core.capability_catalog import Capability
from src.core.dependencies import get_org_db_session, get_service_db_session
from src.middleware.error_handler import setup_exception_handlers
from src.models.group import Group
from src.models.organization import Organization
from src.models.organization_capability import OrganizationCapability
from src.models.user import User
from src.models.user_group import UserGroup
from src.routers import (
    chat,
    conversation_files,
    conversation_folders,
    conversation_images,
    conversation_shares,
    hermes_previews,
    questions,
    spaces,
    turns,
    web_sources,
)

ROUTERS = (
    chat,
    conversation_folders,
    conversation_shares,
    conversation_files,
    conversation_images,
    hermes_previews,
    questions,
    spaces,
    turns,
    web_sources,
)


@dataclass
class Person:
    user: User
    http: httpx.AsyncClient
    claims: dict
    id: str


@dataclass
class Team:
    db: AsyncSession
    org: Organization
    owner: Person
    friend: Person
    member: Person
    stranger: Person
    group: Group


def client_for(db: AsyncSession, org: Organization, user: User, claims: dict) -> httpx.AsyncClient:
    # Read now: a route that rolls the shared test session back expires the rows.
    user_id, org_id = str(user.id), str(org.id)

    def identity() -> UserInfo:
        return UserInfo(user_id=user_id, org_id=org_id, role="member", raw_claims=dict(claims))

    async def session():  # noqa: ANN202
        yield db

    app = FastAPI()
    # The platform's own error shape, as the interfaces receive it.
    setup_exception_handlers(app)
    for module in ROUTERS:
        app.include_router(module.router, prefix="/v1")
    app.dependency_overrides[get_current_user] = identity
    app.dependency_overrides[get_current_user_or_session] = identity
    app.dependency_overrides[get_org_db_session] = session
    app.dependency_overrides[get_service_db_session] = session
    return httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def grant(db: AsyncSession, org: Organization, *capabilities: Capability) -> None:
    db.add_all([OrganizationCapability(org_id=org.id, capability=c.value) for c in capabilities])
    await db.commit()


@pytest_asyncio.fixture
async def team(db: AsyncSession, test_org: Organization) -> AsyncIterator[Team]:
    """An owner, a friend, a colleague who is in a group, and a colleague who is in nothing."""
    await grant(db, test_org, Capability.CHAT_SEND)
    people = {}
    for name in ("owner", "friend", "member", "stranger"):
        user = User(
            keycloak_id=uuid.uuid4(),
            email=f"{name}-{uuid.uuid4().hex[:8]}@example.com",
            full_name=name.title(),
            org_id=test_org.id,
        )
        db.add(user)
        await db.commit()
        claims: dict = {}
        people[name] = Person(user, client_for(db, test_org, user, claims), claims, str(user.id))
    group = Group(org_id=test_org.id, name="Analysts")
    db.add(group)
    await db.commit()
    db.add(UserGroup(user_id=people["member"].user.id, group_id=group.id))
    await db.commit()
    yield Team(db, test_org, group=group, **people)
    for person in people.values():
        await person.http.aclose()


async def conversation(person: Person, title: str = "Plan") -> str:
    made = await person.http.post("/v1/conversations", json={"title": title, "model": "m"})
    assert made.status_code == 200 or made.status_code == 201, made.text
    return str(made.json()["data"]["id"])


async def share(person: Person, conv: str, *, users=(), groups=(), participants=(), participant_groups=()) -> httpx.Response:  # noqa: ANN001
    return await person.http.put(
        f"/v1/conversations/{conv}/shares",
        json={
            "userIds": list(users),
            "groupIds": list(groups),
            "participantUserIds": list(participants),
            "participantGroupIds": list(participant_groups),
        },
    )


def code(response: httpx.Response) -> str:
    return str(response.json()["error"]["code"])


async def create_space(person: Person, name: str = "Analytics") -> httpx.Response:
    return await person.http.post("/v1/spaces", json={"name": name})


async def make_space(person: Person, name: str = "Analytics") -> str:
    made = await create_space(person, name)
    assert made.status_code == 201, made.text
    return str(made.json()["data"]["id"])


async def space_members(
    person: Person,
    space: str,
    *,
    managers=(),  # noqa: ANN001
    participants=(),  # noqa: ANN001
    participant_groups=(),  # noqa: ANN001
    viewers=(),  # noqa: ANN001
    viewer_groups=(),  # noqa: ANN001
) -> httpx.Response:
    return await person.http.put(
        f"/v1/spaces/{space}/members",
        json={
            "managerUserIds": list(managers),
            "participantUserIds": list(participants),
            "participantGroupIds": list(participant_groups),
            "viewerUserIds": list(viewers),
            "viewerGroupIds": list(viewer_groups),
        },
    )
