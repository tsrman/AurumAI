"""How many messages the conversation responses say a conversation holds."""

import uuid

import pytest

from src.core.capability_catalog import Capability
from src.models.access_grant import AccessGrant
from src.models.message import Message
from tests.sharing_support import Person, Team, conversation, grant, share


async def _said(team: Team, conv: str, turns: int) -> None:
    for number in range(turns):
        turn = uuid.uuid4()
        for role in ("user", "assistant"):
            team.db.add(
                Message(
                    org_id=team.org.id,
                    conversation_id=uuid.UUID(conv),
                    turn_id=turn,
                    user_id=team.owner.user.id if role == "user" else None,
                    role=role,
                    content=f"{role} {number}",
                )
            )
            await team.db.commit()


async def _counts(person: Person, path: str = "/v1/conversations") -> dict[str, int]:
    got = await person.http.get(path)
    assert got.status_code == 200, got.text
    return {row["title"]: row["messageCount"] for row in got.json()["data"]}


@pytest.fixture
async def talked(team: Team):  # noqa: ANN201
    """A long conversation, a short one and an empty one of the owner's."""
    await grant(team.db, team.org, Capability.CONVERSATIONS_SHARE)
    team.db.add(
        AccessGrant(
            org_id=team.org.id, resource_type="model", resource_id="m", principal_type="organization",
            principal_id=team.org.id, permission="read", created_via="provisioning",
        )
    )
    await team.db.commit()
    ids = {title: await conversation(team.owner, title) for title in ("Long", "Short", "Empty")}
    await _said(team, ids["Long"], 3)
    await _said(team, ids["Short"], 1)
    return team, ids


async def test_the_list_counts_each_conversations_own_messages(talked) -> None:  # noqa: ANN001
    team, _ = talked

    assert await _counts(team.owner) == {"Long": 6, "Short": 2, "Empty": 0}


async def test_one_conversation_counts_all_its_messages_whatever_the_page(talked) -> None:  # noqa: ANN001
    team, ids = talked

    whole = (await team.owner.http.get(f"/v1/conversations/{ids['Long']}")).json()["data"]
    page = (await team.owner.http.get(f"/v1/conversations/{ids['Long']}?limit=1")).json()["data"]

    assert whole["messageCount"] == len(whole["messages"]["data"]) == 6
    assert page["messageCount"] == 6 and len(page["messages"]["data"]) == 1


async def test_a_change_to_a_conversation_answers_with_its_count(talked) -> None:  # noqa: ANN001
    team, ids = talked
    folder = (await team.owner.http.post("/v1/conversation-folders", json={"name": "Work"})).json()["data"]["id"]

    renamed = await team.owner.http.patch(f"/v1/conversations/{ids['Short']}", json={"title": "Brief"})
    filed = await team.owner.http.put(f"/v1/conversations/{ids['Short']}/folder", json={"folderId": folder})

    assert renamed.json()["data"]["messageCount"] == 2
    assert filed.json()["data"]["messageCount"] == 2


async def test_a_reader_and_their_copy_are_told_the_count(talked) -> None:  # noqa: ANN001
    team, ids = talked
    assert (await share(team.owner, ids["Long"], users=[team.friend.id])).status_code == 200

    listed = await _counts(team.friend, "/v1/shared-conversations")
    read = (await team.friend.http.get(f"/v1/conversations/{ids['Long']}")).json()["data"]
    copied = await team.friend.http.post(f"/v1/conversations/{ids['Long']}/copy", json={"title": "Mine"})

    assert listed == {"Long": 6}
    assert read["messageCount"] == 6
    assert copied.status_code == 201, copied.text
    assert copied.json()["data"]["messageCount"] == 6
    assert await _counts(team.friend) == {"Mine": 6}


async def test_no_conversation_response_claims_totals_nobody_records(talked) -> None:  # noqa: ANN001
    team, ids = talked
    assert (await share(team.owner, ids["Long"], users=[team.friend.id])).status_code == 200

    listed = (await team.owner.http.get("/v1/conversations")).json()["data"]
    read = (await team.owner.http.get(f"/v1/conversations/{ids['Long']}")).json()["data"]
    shared = (await team.friend.http.get("/v1/shared-conversations")).json()["data"]

    for row in (*listed, read, *shared):
        assert not {"tokenCount", "costUsd"} & row.keys()


async def test_no_message_response_claims_usage_nobody_records(talked) -> None:  # noqa: ANN001
    team, ids = talked
    conv = ids["Long"]
    assert (await share(team.owner, conv, users=[team.friend.id])).status_code == 200

    own = (await team.owner.http.get(f"/v1/conversations/{conv}")).json()["data"]
    viewed = (await team.friend.http.get(f"/v1/conversations/{conv}")).json()["data"]
    copied = await team.friend.http.post(f"/v1/conversations/{conv}/copy")
    assert copied.status_code == 201, copied.text
    copy = (await team.friend.http.get(f"/v1/conversations/{copied.json()['data']['id']}")).json()["data"]

    for data in (own, viewed, copy):
        messages = data["messages"]["data"]
        assert messages
        for message in messages:
            assert not {"tokensIn", "tokensOut", "costUsd", "latencyMs"} & message.keys()
