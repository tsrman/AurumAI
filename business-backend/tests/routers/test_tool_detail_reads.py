"""Who may open the details of a tool call: the person who sent the turn, and no one else, however
the conversation is shared with them."""

import uuid

import pytest
from sqlalchemy import text

from src.core.capability_catalog import Capability
from tests.sharing_support import Team, conversation, grant, share

TURN = (
    "INSERT INTO interaction_turns(id,org_id,conversation_id,owner_id,actor_id,status,limits) "
    "VALUES(:t,:o,:c,:owner,:actor,'completed','{}')"
)
DETAIL = (
    "INSERT INTO turn_tool_details(org_id,turn_id,call_id,conversation_id,user_id,tool,status,duration_ms,"
    "arguments_text,output_text,output_truncated) "
    "VALUES(:o,:t,:call,:c,:u,'hermes.terminal','completed',1500,'ls -la','total 0',true)"
)


@pytest.fixture
async def world(team: Team):  # noqa: ANN001, ANN201
    """Owner's conversation, shared with a participant and a viewer; one turn sent by the owner,
    one by the participant, one whose sender was removed. Each has a detailed call."""
    await grant(team.db, team.org, Capability.CONVERSATIONS_SHARE)
    conv = await conversation(team.owner, "Contract review")
    assert (await share(team.owner, conv, users=[team.member.id], participants=[team.friend.id])).status_code == 200
    ids = {name: uuid.uuid4() for name in ("by_owner", "by_friend", "by_nobody")}
    senders = {"by_owner": team.owner.user.id, "by_friend": team.friend.user.id, "by_nobody": None}
    for name, turn in ids.items():
        await team.db.execute(
            text(TURN),
            dict(t=turn, o=team.org.id, c=uuid.UUID(conv), owner=team.owner.user.id, actor=senders[name]),
        )
        await team.db.execute(
            text(DETAIL),
            dict(o=team.org.id, t=turn, call="call-1", c=uuid.UUID(conv), u=senders[name] or team.owner.user.id),
        )
    await team.db.commit()
    return team, conv, {name: str(value) for name, value in ids.items()}


def _list(conv: str, turn: str) -> str:
    return f"/v1/conversations/{conv}/turns/{turn}/tool-details"


async def test_the_sender_lists_and_opens_the_details_of_their_turn(world) -> None:  # noqa: ANN001
    team, conv, ids = world

    listed = await team.owner.http.get(_list(conv, ids["by_owner"]))
    opened = await team.owner.http.get(f"{_list(conv, ids['by_owner'])}/call-1")

    assert listed.json()["data"] == [
        {"callId": "call-1", "tool": "hermes.terminal", "status": "completed", "durationMs": 1500}
    ]
    assert opened.json()["data"] == {
        "callId": "call-1", "tool": "hermes.terminal", "status": "completed", "durationMs": 1500,
        "arguments": "ls -la", "output": "total 0", "argumentsTruncated": False, "outputTruncated": True,
    }
    own = await team.friend.http.get(f"{_list(conv, ids['by_friend'])}/call-1")
    assert own.status_code == 200 and own.json()["data"]["arguments"] == "ls -la"


@pytest.mark.parametrize(
    ("reader", "turn"),
    [
        ("owner", "by_friend"),  # the owner of the conversation does not read a participant's turn
        ("friend", "by_owner"),  # nor does a participant read the owner's
        ("member", "by_owner"),  # a viewer reads neither
        ("member", "by_friend"),
        ("owner", "by_nobody"),  # a turn whose sender is not recorded has no readable details
        ("friend", "by_nobody"),
    ],
)
async def test_nobody_but_the_sender_sees_a_call(world, reader: str, turn: str) -> None:  # noqa: ANN001
    team, conv, ids = world
    http = getattr(team, reader).http

    listed = await http.get(_list(conv, ids[turn]))
    opened = await http.get(f"{_list(conv, ids[turn])}/call-1")

    assert listed.status_code == 200 and listed.json()["data"] == []
    assert opened.status_code == 404


async def test_someone_without_access_to_the_conversation_finds_nothing(world) -> None:  # noqa: ANN001
    team, conv, ids = world

    for url in (_list(conv, ids["by_owner"]), f"{_list(conv, ids['by_owner'])}/call-1"):
        assert (await team.stranger.http.get(url)).status_code == 404


async def test_a_call_that_does_not_exist_or_belongs_to_another_turn_is_not_found(world) -> None:  # noqa: ANN001
    team, conv, ids = world

    assert (await team.owner.http.get(f"{_list(conv, ids['by_owner'])}/call-2")).status_code == 404
    assert (await team.owner.http.get(f"{_list(conv, str(uuid.uuid4()))}/call-1")).status_code == 404
