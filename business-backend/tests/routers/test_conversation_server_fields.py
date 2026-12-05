"""What a conversation's owner may not set through the conversation API: the fields the
platform keeps for itself. The Hermes agent that owns the conversation's workspace decides
which limits its sandbox runs under, and deleting has its own route that cancels the turn."""

import uuid

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from src.middleware.error_handler import setup_exception_handlers
from src.models.conversation import Conversation
from src.models.organization import Organization
from src.models.user import User
from src.repositories.conversation_repository import conversation_repository
from tests.routers.test_conversations import client as bare_client  # noqa: F401  (fixture)

SERVER_KEYS = ("hermes_agent_definition_id", "agent_definition_id")


@pytest.fixture
def client(bare_client: httpx.AsyncClient) -> httpx.AsyncClient:  # noqa: F811
    """With the platform's error handlers, so refusals carry the status a deployment sends."""
    setup_exception_handlers(bare_client._transport.app)  # type: ignore[attr-defined]
    return bare_client


async def _bound_conversation(db: AsyncSession, org: Organization, user: User) -> tuple[Conversation, dict[str, str]]:
    kept = {key: str(uuid.uuid4()) for key in SERVER_KEYS}
    conv = Conversation(org_id=org.id, user_id=user.id, title="Bound", model="m", extra={**kept, "note": "old"})
    db.add(conv)
    await db.commit()
    await db.refresh(conv)
    return conv, kept


@pytest.mark.parametrize(
    ("metadata", "own"),
    [({"source": "widget"}, {"source": "widget"}), ({}, {}), (None, {})],
)
async def test_replacing_metadata_keeps_what_the_platform_stored(
    client: httpx.AsyncClient, db: AsyncSession, test_org: Organization, test_user: User,
    metadata: dict[str, str] | None, own: dict[str, str],
) -> None:
    conv, kept = await _bound_conversation(db, test_org, test_user)

    response = await client.patch(f"/v1/conversations/{conv.id}", json={"metadata": metadata})

    assert response.status_code == 200
    await db.refresh(conv)
    assert conv.extra == {**own, **kept}


@pytest.mark.parametrize("key", SERVER_KEYS)
@pytest.mark.parametrize("value", ["11111111-1111-1111-1111-111111111111", None])
async def test_an_owner_cannot_write_a_platform_key(
    client: httpx.AsyncClient, db: AsyncSession, test_org: Organization, test_user: User,
    key: str, value: str | None,
) -> None:
    conv, kept = await _bound_conversation(db, test_org, test_user)

    updated = await client.patch(f"/v1/conversations/{conv.id}", json={"metadata": {key: value}})
    created = await client.post("/v1/conversations", json={"model": "m", "metadata": {key: value}})

    assert (updated.status_code, created.status_code) == (400, 400)
    await db.refresh(conv)
    assert conv.extra == {**kept, "note": "old"}


async def test_a_new_conversation_keeps_the_callers_own_metadata(
    client: httpx.AsyncClient, db: AsyncSession,
) -> None:
    created = await client.post("/v1/conversations", json={"model": "m", "metadata": {"source": "widget"}})

    conv = await conversation_repository.get(db, created.json()["data"]["id"])
    assert conv is not None and conv.extra == {"source": "widget"}


@pytest.mark.parametrize("body", [{"status": "deleted"}, {"status": "anything"}, {"title": "t", "status": "active"}])
async def test_status_is_not_changed_by_an_update(
    client: httpx.AsyncClient, db: AsyncSession, test_org: Organization, test_user: User,
    body: dict[str, str],
) -> None:
    conv, _ = await _bound_conversation(db, test_org, test_user)

    response = await client.patch(f"/v1/conversations/{conv.id}", json=body)

    assert response.status_code == 400
    await db.refresh(conv)
    assert (conv.status, conv.title) == ("active", "Bound")
