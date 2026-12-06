"""A runner working for a participant acts in a conversation that is not that person's only
while they take part in it and the newest turn is theirs.

No API grants the participant role yet, so these shares and turns are written directly.
"""

import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from uuid import UUID

import httpx
import pytest
import pytest_asyncio
from fastapi import Depends, FastAPI, HTTPException
from httpx import ASGITransport
from sqlalchemy import delete, select

from src.core.auth import UserInfo, get_current_user_or_session
from src.core.capability_catalog import Capability
from src.core.dependencies import get_service_db_session, load_session_identity
from src.middleware.error_handler import setup_exception_handlers
from src.models.conversation_share import ConversationShare
from src.models.interaction import InteractionTurn
from src.models.message import Message
from src.models.organization_capability import OrganizationCapability
from src.routers import chat
from src.schemas.interaction import TurnLimits
from tests.sharing_support import Person, Team, conversation


def _identity(team: Team, person: Person, conv: str) -> UserInfo:
    return UserInfo(
        user_id=person.id,
        org_id=str(team.org.id),
        role="member",
        raw_claims={"type": "session", "conversation_id": conv},
    )


async def _admitted(team: Team, person: Person, conv: str) -> bool:
    user = _identity(team, person, conv)
    try:
        await load_session_identity(user, team.db)
    except HTTPException as refused:
        assert refused.status_code == 403
        return False
    return True


async def _takes_part(team: Team, conv: str, person: Person, role: str = "participant") -> None:
    team.db.add(
        ConversationShare(
            org_id=team.org.id, conversation_id=UUID(conv), user_id=UUID(person.id), role=role
        )
    )
    await team.db.commit()


async def _turn(team: Team, conv: str, sender: Person, status: str = "active", age: int = 0) -> UUID:
    at = datetime.now(timezone.utc) - timedelta(minutes=age)
    turn = InteractionTurn(
        id=uuid.uuid4(),
        org_id=team.org.id,
        conversation_id=UUID(conv),
        owner_id=UUID(team.owner.id),
        actor_id=UUID(sender.id),
        status=status,
        limits=TurnLimits().model_dump(),
        created_at=at,
        terminal_at=None if status == "active" else at,
    )
    team.db.add(turn)
    await team.db.commit()
    return turn.id


@pytest_asyncio.fixture
async def runner(team: Team) -> AsyncIterator[object]:
    """A client authenticating as the runner of one person in one conversation."""
    clients: list[httpx.AsyncClient] = []

    def start(person: Person, conv: str) -> httpx.AsyncClient:
        user_id, org_id = person.id, str(team.org.id)

        def identity() -> UserInfo:
            return UserInfo(
                user_id=user_id, org_id=org_id, role="member",
                raw_claims={"type": "session", "conversation_id": conv},
            )

        async def session(user: UserInfo = Depends(get_current_user_or_session)):  # noqa: ANN202
            team.db.info["org_id"] = org_id
            await load_session_identity(user, team.db)
            yield team.db

        app = FastAPI()
        setup_exception_handlers(app)
        app.include_router(chat.router, prefix="/v1")
        app.dependency_overrides[get_current_user_or_session] = identity
        app.dependency_overrides[get_service_db_session] = session
        clients.append(httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test"))
        return clients[-1]

    yield start
    for client in clients:
        await client.aclose()


@pytest.mark.parametrize("status", ["active", "completed"])
async def test_a_participant_is_admitted_while_the_newest_turn_is_theirs(team: Team, status: str) -> None:
    conv = await conversation(team.owner)
    await _takes_part(team, conv, team.friend)
    await _turn(team, conv, team.friend, status)

    assert await _admitted(team, team.friend, conv)
    assert await _admitted(team, team.owner, conv)


async def test_the_next_turn_of_someone_else_ends_the_participants_admission(team: Team) -> None:
    conv = await conversation(team.owner)
    await _takes_part(team, conv, team.friend)
    await _turn(team, conv, team.friend, "completed", age=5)
    await _turn(team, conv, team.owner, "completed", age=1)

    assert not await _admitted(team, team.friend, conv)


@pytest.mark.parametrize("without", ["share", "role", "turn", "capability"])
async def test_nothing_less_admits_someone_else(team: Team, without: str) -> None:
    conv = await conversation(team.owner)
    if without != "share":
        await _takes_part(team, conv, team.friend, "viewer" if without == "role" else "participant")
    if without != "turn":
        await _turn(team, conv, team.friend)
    if without == "capability":
        await team.db.execute(delete(OrganizationCapability).where(
            OrganizationCapability.capability == Capability.CHAT_SEND.value
        ))
        await team.db.commit()

    assert not await _admitted(team, team.friend, conv)


async def test_the_participants_runner_reads_the_history_and_stores_the_answer(team: Team, runner, monkeypatch) -> None:  # noqa: ANN001
    async def published(*args) -> None:  # noqa: ANN002
        return None

    monkeypatch.setattr(chat.event_bus, "publish", published)
    conv = await conversation(team.owner)
    await _takes_part(team, conv, team.friend)
    turn = await _turn(team, conv, team.friend)
    client = runner(team.friend, conv)

    # What a runner takes from the conversation is the same for both of them.
    owners = (await runner(team.owner, conv).get(f"/v1/conversations/{conv}")).json()["data"]
    read = await client.get(f"/v1/conversations/{conv}")
    stored = await client.post(
        f"/v1/conversations/{conv}/messages",
        json={"turn_id": str(turn), "role": "assistant", "content": "done", "model": "m"},
    )
    scored = await client.patch(
        f"/v1/conversations/{conv}/messages/{turn}/score", json={"score": 1.0, "reason": "faithful"}
    )

    assert (read.status_code, stored.status_code, scored.status_code) == (200, 201, 200), (
        read.text, stored.text, scored.text,
    )
    seen = read.json()["data"]
    assert seen["temperature"] is not None and seen["temperature"] == owners["temperature"]
    assert seen["messages"] == owners["messages"]
    status = await team.db.scalar(select(InteractionTurn.status).where(InteractionTurn.id == turn))
    assert status == "completed"


async def test_a_token_that_did_not_send_the_turn_stores_nothing(team: Team, runner) -> None:  # noqa: ANN001
    conv = await conversation(team.owner)
    await _takes_part(team, conv, team.friend)
    turn = await _turn(team, conv, team.friend)
    client = runner(team.owner, conv)

    refused = await client.post(
        f"/v1/conversations/{conv}/messages",
        json={"turn_id": str(turn), "role": "assistant", "content": "not mine", "model": "m"},
    )

    assert refused.status_code == 403, refused.text
    assert await team.db.scalar(select(Message.id).where(Message.turn_id == turn)) is None
    status = await team.db.scalar(select(InteractionTurn.status).where(InteractionTurn.id == turn))
    assert status == "active"


async def test_a_participant_stores_nothing_for_a_turn_that_does_not_exist(team: Team, runner) -> None:  # noqa: ANN001
    conv = await conversation(team.owner)
    await _takes_part(team, conv, team.friend)
    await _turn(team, conv, team.friend)
    client = runner(team.friend, conv)

    refused = await client.post(
        f"/v1/conversations/{conv}/messages",
        json={"turn_id": str(uuid.uuid4()), "role": "assistant", "content": "x", "model": "m"},
    )

    assert refused.status_code == 403, refused.text
