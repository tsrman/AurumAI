"""What someone a conversation is shared with as a participant may do, and no more."""

import uuid

import pytest
from sqlalchemy import select

from src.core.capability_catalog import Capability
from src.models.conversation import Conversation
from src.models.interaction import InteractionTurn
from tests.sharing_support import Team, conversation, grant, share


@pytest.fixture
async def world(team: Team, monkeypatch):  # noqa: ANN001, ANN201
    from src.services.interaction import interaction_service

    async def signalled(*_, **__):  # noqa: ANN002, ANN003, ANN202
        return None

    monkeypatch.setattr(interaction_service, "signal_turn_cancel", signalled)
    await grant(team.db, team.org, Capability.CONVERSATIONS_SHARE)
    conv = await conversation(team.owner, "Contract review")
    return team, conv


async def _roles(team: Team, conv: str) -> dict[str, str]:
    shown = (await team.owner.http.get(f"/v1/conversations/{conv}/shares")).json()["data"]
    return {(row["user"] or row["group"])["id"]: row["role"] for row in shown}


async def test_the_owner_names_participants_beside_viewers(world) -> None:  # noqa: ANN001
    team, conv = world

    saved = await team.owner.http.put(
        f"/v1/conversations/{conv}/shares",
        json={"userIds": [team.friend.id], "participantUserIds": [team.member.id]},
    )

    assert saved.status_code == 200, saved.text
    assert await _roles(team, conv) == {team.friend.id: "viewer", team.member.id: "participant"}
    again = await team.owner.http.put(
        f"/v1/conversations/{conv}/shares", json={"participantUserIds": [team.friend.id, team.member.id]}
    )
    assert again.status_code == 200
    assert set((await _roles(team, conv)).values()) == {"participant"}
    lowered = await team.owner.http.put(f"/v1/conversations/{conv}/shares", json={"userIds": [team.friend.id]})
    assert lowered.status_code == 200 and await _roles(team, conv) == {team.friend.id: "viewer"}


async def test_nobody_is_both_viewer_and_participant(world) -> None:  # noqa: ANN001
    team, conv = world

    refused = await team.owner.http.put(
        f"/v1/conversations/{conv}/shares",
        json={"userIds": [team.friend.id], "participantUserIds": [team.friend.id]},
    )

    assert refused.status_code == 422 and refused.json()["error"]["code"] == "share_role_conflict", refused.text
    assert await _roles(team, conv) == {}


async def test_a_participant_is_seen_as_such_by_the_person_and_the_listing(world) -> None:  # noqa: ANN001
    team, conv = world
    await team.owner.http.put(f"/v1/conversations/{conv}/shares", json={"participantUserIds": [team.friend.id]})

    opened = (await team.friend.http.get(f"/v1/conversations/{conv}")).json()["data"]
    listed = (await team.friend.http.get("/v1/shared-conversations")).json()["data"]

    assert opened["access"] == "participant" and opened["agentDefinitionId"] is None
    assert [row["access"] for row in listed] == ["participant"]


class _Admitted(Exception):
    """Raised where a turn would start, once everything before it has let the sender through."""


@pytest.fixture
def admitted(monkeypatch):  # noqa: ANN001, ANN201
    from src.services.quota import QuotaService

    async def preflight(*_, **__):  # noqa: ANN002, ANN003, ANN202
        raise _Admitted

    async def allowed(*_, **__):  # noqa: ANN002, ANN003, ANN202
        return None

    monkeypatch.setattr(QuotaService, "preflight", preflight)
    from src.routers import chat

    monkeypatch.setattr(chat, "ensure_model_allowed", allowed)


def _turn(conv: str, **extra) -> dict:  # noqa: ANN003
    return {"conversation_id": conv, "messages": [{"role": "user", "content": "hi"}], "model": "m", **extra}


async def _sends(person, conv: str, **extra):  # noqa: ANN001, ANN202
    try:
        return await person.http.post("/v1/chat/stream", json=_turn(conv, **extra))
    except _Admitted:
        return None


async def test_a_participant_gets_as_far_as_a_viewer_does_not(world, admitted) -> None:  # noqa: ANN001
    team, conv = world
    await share(team.owner, conv, users=[team.friend.id], participants=[team.member.id])

    assert await _sends(team.member, conv) is None
    await team.db.rollback()
    refused = await _sends(team.friend, conv)
    assert refused is not None and refused.status_code == 403
    stranger = await _sends(team.stranger, conv)
    assert stranger is not None and stranger.status_code in (403, 404)


@pytest.mark.parametrize(
    "extra",
    [
        {"model": "other"},
        {"workflow_id": str(uuid.uuid4())},
        {"agent": "hermes"},
        {"agent_definition_id": str(uuid.uuid4())},
        {"messages": [{"role": "user", "content": "x", "image_ids": [str(uuid.uuid4())]}]},
    ],
)
async def test_a_participant_cannot_change_how_the_conversation_answers(world, admitted, extra) -> None:  # noqa: ANN001
    team, conv = world
    await share(team.owner, conv, participants=[team.friend.id])

    refused = await _sends(team.friend, conv, **extra)

    assert refused is not None and refused.status_code == 403, refused and refused.text
    row = await team.db.scalar(select(Conversation).where(Conversation.id == uuid.UUID(conv)))
    await team.db.refresh(row)
    assert (row.model, row.agent_definition_id) == ("m", None)


async def test_a_participants_turn_is_theirs_and_owned_by_the_conversation(world) -> None:  # noqa: ANN001
    from src.core.authorization_dependencies import authorization_subject
    from src.core.auth import UserInfo
    from src.services.interaction import InteractionNotFound, interaction_service

    team, conv = world
    await share(team.owner, conv, users=[team.friend.id], participants=[team.member.id])
    org = team.org.id

    def subject(person):  # noqa: ANN001, ANN202
        return authorization_subject(UserInfo(user_id=person.id, org_id=str(org), role="member", raw_claims={}))

    turn_id = uuid.uuid4()
    turn = await interaction_service.begin_turn(team.db, subject(team.member), uuid.UUID(conv), turn_id, None)
    await team.db.commit()

    assert (turn.owner_id, turn.actor_id) == (uuid.UUID(team.owner.id), uuid.UUID(team.member.id))
    for outsider in (team.friend, team.stranger):
        with pytest.raises(InteractionNotFound):
            await interaction_service.begin_turn(team.db, subject(outsider), uuid.UUID(conv), uuid.uuid4(), None)
        await team.db.rollback()
    # Only the sender or the owner stops it.
    assert await team.friend.http.post(f"/v1/chat/{conv}/cancel") is not None
    await team.db.rollback()
    still = await team.db.scalar(select(InteractionTurn.status).where(InteractionTurn.id == turn_id))
    assert still == "active"
    assert (await team.member.http.post(f"/v1/chat/{conv}/cancel")).status_code == 204
    assert await team.db.scalar(select(InteractionTurn.status).where(InteractionTurn.id == turn_id)) != "active"


async def test_a_participant_stops_only_their_own_turn_and_the_owner_any(world) -> None:  # noqa: ANN001
    from src.core.authorization_dependencies import authorization_subject
    from src.core.auth import UserInfo
    from src.services.interaction import interaction_service

    team, conv = world
    await share(team.owner, conv, participants=[team.friend.id, team.member.id])

    def subject(person):  # noqa: ANN001, ANN202
        return authorization_subject(UserInfo(user_id=person.id, org_id=str(team.org.id), role="member", raw_claims={}))

    turn_id = uuid.uuid4()
    await interaction_service.begin_turn(team.db, subject(team.member), uuid.UUID(conv), turn_id, None)
    await team.db.commit()

    assert (await team.friend.http.post(f"/v1/chat/{conv}/cancel")).status_code == 204
    assert await team.db.scalar(select(InteractionTurn.status).where(InteractionTurn.id == turn_id)) == "active"
    assert (await team.owner.http.post(f"/v1/chat/{conv}/cancel")).status_code == 204
    assert await team.db.scalar(select(InteractionTurn.status).where(InteractionTurn.id == turn_id)) != "active"


async def test_a_hermes_conversation_is_not_shared_for_writing_or_written_in(world, admitted) -> None:  # noqa: ANN001
    team, conv = world
    await share(team.owner, conv, participants=[team.friend.id])
    from src.routers import chat, conversation_shares

    refused_at_send = None

    async def hermes_now(session, org, ids):  # noqa: ANN001, ANN202
        return set(ids)

    import pytest as _pytest

    with _pytest.MonkeyPatch.context() as patch:
        patch.setattr(chat, "_hermes_conversations", hermes_now)
        patch.setattr(conversation_shares, "_hermes_conversations", hermes_now)
        refused_at_send = await _sends(team.friend, conv)
        again = await team.owner.http.put(
            f"/v1/conversations/{conv}/shares", json={"participantUserIds": [team.friend.id, team.member.id]}
        )

    assert refused_at_send is not None and refused_at_send.status_code == 403
    assert again.status_code == 422 and again.json()["error"]["code"] == "share_participant_hermes", again.text
    assert (await _roles(team, conv)) == {team.friend.id: "participant"}


def test_the_runner_of_a_participant_never_opens_a_hermes_session() -> None:
    from fastapi import HTTPException

    from src.core.auth import UserInfo
    from src.routers.hermes_internal import _runner

    conv = uuid.uuid4()
    claims = {"type": "session", "conversation_id": str(conv)}
    own = UserInfo(user_id=str(uuid.uuid4()), org_id=str(uuid.uuid4()), role="member", raw_claims=claims)
    assert _runner(own)[1] == conv

    own.participant_in = conv
    with pytest.raises(HTTPException) as refused:
        _runner(own)
    assert refused.value.status_code == 403


async def test_everyone_with_the_conversation_follows_a_participants_turn_until_access_ends(world) -> None:  # noqa: ANN001
    from src.core.authorization_dependencies import authorization_subject
    from src.core.auth import UserInfo
    from src.services.interaction import interaction_service

    team, conv = world
    await share(team.owner, conv, users=[team.friend.id], participants=[team.member.id])
    sender = authorization_subject(
        UserInfo(user_id=team.member.id, org_id=str(team.org.id), role="member", raw_claims={})
    )
    turn_id = uuid.uuid4()
    await interaction_service.begin_turn(team.db, sender, uuid.UUID(conv), turn_id, None)
    await team.db.commit()

    for person in (team.owner, team.member, team.friend):
        active = (await person.http.get(f"/v1/conversations/{conv}/turns/active")).json()["data"]
        shown = (await person.http.get(f"/v1/conversations/{conv}/turns/{turn_id}")).json()["data"]
        assert str(active["turnId"] if "turnId" in active else active["turn_id"]) == str(turn_id)
        assert shown is not None

    await team.owner.http.put(f"/v1/conversations/{conv}/shares", json={"userIds": [team.friend.id]})
    gone = await team.member.http.get(f"/v1/conversations/{conv}/turns/{turn_id}")
    assert gone.status_code in (403, 404)
    assert (await team.friend.http.get(f"/v1/conversations/{conv}/turns/{turn_id}")).status_code == 200


async def test_a_turn_names_who_it_answers_to_everyone_who_follows_it(world) -> None:  # noqa: ANN001
    from src.core.auth import UserInfo
    from src.core.authorization_dependencies import authorization_subject
    from src.services.interaction import interaction_service

    team, conv = world
    await share(team.owner, conv, users=[team.friend.id], participants=[team.member.id])
    member = authorization_subject(
        UserInfo(user_id=team.member.id, org_id=str(team.org.id), role="member", raw_claims={})
    )
    own = authorization_subject(
        UserInfo(user_id=team.owner.id, org_id=str(team.org.id), role="member", raw_claims={})
    )

    async def whose() -> dict[str, dict]:
        shown = {}
        for label, person in (("owner", team.owner), ("member", team.member), ("friend", team.friend)):
            data = (await person.http.get(f"/v1/conversations/{conv}/turns/active")).json()["data"]
            shown[label] = data["actor"]
        return shown

    first = uuid.uuid4()
    await interaction_service.begin_turn(team.db, member, uuid.UUID(conv), first, None)
    await team.db.commit()
    named = {"id": team.member.id, "name": team.member.user.full_name or team.member.user.email}
    assert await whose() == {"owner": named, "member": named, "friend": named}

    # A turn the owner sent names the owner.
    await interaction_service.cancel_active_turn(team.db, own, uuid.UUID(conv))
    await team.db.commit()
    await interaction_service.begin_turn(team.db, own, uuid.UUID(conv), uuid.uuid4(), None)
    await team.db.commit()
    mine = {"id": team.owner.id, "name": team.owner.user.full_name or team.owner.user.email}
    assert await whose() == {"owner": mine, "member": mine, "friend": mine}


async def test_a_turn_of_someone_no_longer_taking_part_does_not_block_the_conversation(world) -> None:  # noqa: ANN001
    from src.core.auth import UserInfo
    from src.core.authorization_dependencies import authorization_subject
    from src.services.interaction import InteractionConflict, interaction_service

    team, conv = world
    await share(team.owner, conv, users=[team.friend.id], participants=[team.member.id])
    member = authorization_subject(
        UserInfo(user_id=team.member.id, org_id=str(team.org.id), role="member", raw_claims={})
    )
    own = authorization_subject(
        UserInfo(user_id=team.owner.id, org_id=str(team.org.id), role="member", raw_claims={})
    )
    stuck = uuid.uuid4()
    await interaction_service.begin_turn(team.db, member, uuid.UUID(conv), stuck, None)
    await team.db.commit()

    # While they take part, their turn holds the conversation.
    with pytest.raises(InteractionConflict):
        await interaction_service.begin_turn(team.db, own, uuid.UUID(conv), uuid.uuid4(), None)
    await team.db.rollback()

    # Once they do not, their runner can no longer store the answer, so the turn is closed
    # for the next one instead of holding the conversation for ever.
    await team.owner.http.put(f"/v1/conversations/{conv}/shares", json={"userIds": [team.friend.id]})
    fresh = uuid.uuid4()
    await interaction_service.begin_turn(team.db, own, uuid.UUID(conv), fresh, None)
    await team.db.commit()
    assert await team.db.scalar(select(InteractionTurn.status).where(InteractionTurn.id == stuck)) == "cancelled"
    assert await team.db.scalar(select(InteractionTurn.status).where(InteractionTurn.id == fresh)) == "active"


async def test_without_the_capability_to_share_an_owner_can_lower_a_role_but_not_raise_one(world) -> None:  # noqa: ANN001
    from sqlalchemy import delete

    from src.models.organization_capability import OrganizationCapability

    team, conv = world
    await share(team.owner, conv, users=[team.friend.id], participants=[team.member.id])
    await team.db.execute(
        delete(OrganizationCapability).where(OrganizationCapability.capability == Capability.CONVERSATIONS_SHARE.value)
    )
    await team.db.commit()

    raised = await team.owner.http.put(
        f"/v1/conversations/{conv}/shares", json={"participantUserIds": [team.friend.id, team.member.id]}
    )
    lowered = await team.owner.http.put(
        f"/v1/conversations/{conv}/shares", json={"userIds": [team.friend.id, team.member.id]}
    )

    assert raised.status_code == 403 and raised.json()["error"]["code"] == "share_not_allowed", raised.text
    assert lowered.status_code == 200 and set((await _roles(team, conv)).values()) == {"viewer"}


async def test_a_viewer_by_name_who_is_a_participant_by_group_is_a_participant_everywhere(world) -> None:  # noqa: ANN001
    from src.core.authorization_dependencies import authorization_subject
    from src.core.auth import UserInfo
    from src.services.interaction import interaction_service

    team, conv = world
    saved = await share(team.owner, conv, users=[team.member.id], participant_groups=[str(team.group.id)])
    assert saved.status_code == 200, saved.text

    opened = (await team.member.http.get(f"/v1/conversations/{conv}")).json()["data"]
    listed = (await team.member.http.get("/v1/shared-conversations")).json()["data"]
    sender = authorization_subject(
        UserInfo(user_id=team.member.id, org_id=str(team.org.id), role="member", raw_claims={})
    )
    turn = await interaction_service.begin_turn(team.db, sender, uuid.UUID(conv), uuid.uuid4(), None)

    assert opened["access"] == "participant" and [row["access"] for row in listed] == ["participant"]
    assert turn.actor_id == uuid.UUID(team.member.id)
