"""A conversation put in a space is read, and written in, by its members as if it were shared."""

import uuid
from uuid import UUID

import pytest
from sqlalchemy import delete, select

from src.core.auth import UserInfo
from src.core.capability_catalog import Capability
from src.models.authorization_audit_event import AuthorizationAuditEvent
from src.models.conversation import Conversation
from src.models.organization_capability import OrganizationCapability
from src.models.user_group import UserGroup
from src.services.conversation_access import ConversationRole, conversation_access
from tests.sharing_support import Person, Team, code, conversation, grant, make_space, share, space_members


@pytest.fixture
async def spaces(team: Team) -> Team:
    await grant(team.db, team.org, Capability.SPACES_CREATE, Capability.CONVERSATIONS_SHARE)
    return team


async def _role(team: Team, person: Person, conv: str):  # noqa: ANN202
    user = UserInfo(user_id=person.id, org_id=str(team.org.id), role="member", raw_claims=dict(person.claims))
    access = await conversation_access.resolve(team.db, user, UUID(conv))
    return access.role if access else None


async def _put(person: Person, conv: str, space: str):  # noqa: ANN202
    return await person.http.put(f"/v1/conversations/{conv}/space", json={"spaceId": space})


async def _placed(team: Team, *, viewers=(), participants=(), participant_groups=(), viewer_groups=()) -> tuple[str, str]:  # noqa: ANN001
    """A conversation of the owner, in a space the owner manages."""
    space = await make_space(team.owner)
    set_ = await space_members(
        team.owner, space, managers=[team.owner.id], participants=participants, viewers=viewers,
        participant_groups=participant_groups, viewer_groups=viewer_groups,
    )
    assert set_.status_code == 200, set_.text
    conv = await conversation(team.owner)
    put = await _put(team.owner, conv, space)
    assert put.status_code == 200, put.text
    return conv, space


async def test_members_take_part_in_the_conversation_by_their_role(spaces: Team) -> None:
    conv, _ = await _placed(
        spaces, participants=[spaces.friend.id], viewer_groups=[str(spaces.group.id)]
    )

    roles = [await _role(spaces, p, conv) for p in (spaces.owner, spaces.friend, spaces.member, spaces.stranger)]

    assert roles == [ConversationRole.OWNER, ConversationRole.PARTICIPANT, ConversationRole.VIEWER, None]
    assert (await spaces.friend.http.get(f"/v1/conversations/{conv}")).status_code == 200
    assert (await spaces.stranger.http.get(f"/v1/conversations/{conv}")).status_code in (403, 404)


async def test_a_space_manager_who_is_not_the_owner_takes_part_but_does_not_own(spaces: Team) -> None:
    space = await make_space(spaces.owner)
    await space_members(spaces.owner, space, managers=[spaces.owner.id, spaces.friend.id])
    conv = await conversation(spaces.owner)
    await _put(spaces.owner, conv, space)

    assert await _role(spaces, spaces.friend, conv) is ConversationRole.PARTICIPANT
    assert (await spaces.friend.http.get(f"/v1/conversations/{conv}/shares")).status_code == 403
    assert (await spaces.friend.http.delete(f"/v1/conversations/{conv}")).status_code in (403, 404)


async def test_the_strongest_role_of_a_share_and_a_space_wins(spaces: Team) -> None:
    conv, _ = await _placed(spaces, viewers=[spaces.friend.id], participant_groups=[str(spaces.group.id)])
    await share(spaces.owner, conv, participants=[spaces.stranger.id], users=[spaces.member.id])

    assert [await _role(spaces, p, conv) for p in (spaces.friend, spaces.member, spaces.stranger)] == [
        ConversationRole.VIEWER,
        ConversationRole.PARTICIPANT,  # a viewer by a share, a participant through the space's group
        ConversationRole.PARTICIPANT,
    ]


async def test_the_role_follows_the_space_at_each_request(spaces: Team) -> None:
    conv, space = await _placed(spaces, participant_groups=[str(spaces.group.id)])
    assert await _role(spaces, spaces.member, conv) is ConversationRole.PARTICIPANT

    await spaces.db.execute(delete(UserGroup).where(UserGroup.user_id == spaces.member.user.id))
    await spaces.db.commit()
    assert await _role(spaces, spaces.member, conv) is None

    await space_members(spaces.owner, space, managers=[spaces.owner.id], viewers=[spaces.friend.id])
    assert await _role(spaces, spaces.friend, conv) is ConversationRole.VIEWER
    assert (await spaces.owner.http.delete(f"/v1/conversations/{conv}/space")).status_code == 204
    assert await _role(spaces, spaces.friend, conv) is None

    again, _ = await _placed(spaces, viewers=[spaces.friend.id])
    await spaces.db.execute(
        delete(OrganizationCapability).where(
            OrganizationCapability.org_id == spaces.org.id, OrganizationCapability.capability == Capability.CHAT_SEND.value
        )
    )
    await spaces.db.commit()
    assert await _role(spaces, spaces.friend, again) is None


async def test_a_deleted_conversation_does_not_reach_the_members(spaces: Team) -> None:
    conv, _ = await _placed(spaces, participants=[spaces.friend.id])

    assert (await spaces.owner.http.delete(f"/v1/conversations/{conv}")).status_code in (200, 204)

    assert await _role(spaces, spaces.friend, conv) is None


async def test_only_the_owner_puts_a_conversation_in_a_space(spaces: Team) -> None:
    space = await make_space(spaces.owner)
    await space_members(spaces.owner, space, managers=[spaces.owner.id], participants=[spaces.friend.id])
    conv = await conversation(spaces.owner)

    for person in (spaces.friend, spaces.stranger):
        assert (await _put(person, conv, space)).status_code == 403


async def test_the_owner_must_take_part_in_the_space_and_may_share(spaces: Team) -> None:
    space = await make_space(spaces.owner)
    await space_members(spaces.owner, space, managers=[spaces.owner.id], viewers=[spaces.friend.id])
    theirs = await conversation(spaces.friend)
    mine = await conversation(spaces.stranger)

    viewer = await _put(spaces.friend, theirs, space)
    outsider = await _put(spaces.stranger, mine, space)
    missing = await _put(spaces.owner, await conversation(spaces.owner), str(uuid.uuid4()))

    assert (viewer.status_code, code(viewer)) == (403, "space_not_member")
    assert (outsider.status_code, code(outsider)) == (404, "space_not_found")
    assert (missing.status_code, code(missing)) == (404, "space_not_found")


async def test_putting_a_conversation_in_a_space_needs_the_capability_to_share(team: Team) -> None:
    await grant(team.db, team.org, Capability.SPACES_CREATE)
    space = await make_space(team.owner)
    conv = await conversation(team.owner)

    refused = await _put(team.owner, conv, space)

    assert refused.status_code == 403
    assert code(refused) == "space_conversation_not_allowed"


async def test_a_conversation_is_in_one_space_and_may_be_put_there_again(spaces: Team) -> None:
    conv, space = await _placed(spaces)
    other = await make_space(spaces.owner, "Other")

    again = await _put(spaces.owner, conv, space)
    moved = await _put(spaces.owner, conv, other)

    assert again.status_code == 200
    assert (moved.status_code, code(moved)) == (409, "conversation_in_space")
    assert (await spaces.owner.http.delete(f"/v1/conversations/{conv}/space")).status_code == 204
    assert (await _put(spaces.owner, conv, other)).status_code == 200


async def test_the_owner_or_a_manager_takes_a_conversation_out_and_nobody_else(spaces: Team) -> None:
    space = await make_space(spaces.owner)
    await space_members(
        spaces.owner, space, managers=[spaces.owner.id, spaces.friend.id], participants=[spaces.member.id]
    )
    mine = await conversation(spaces.owner)
    hers = await conversation(spaces.member)
    await _put(spaces.owner, mine, space)
    await _put(spaces.member, hers, space)

    stranger = await spaces.stranger.http.delete(f"/v1/conversations/{mine}/space")
    participant = await spaces.member.http.delete(f"/v1/conversations/{mine}/space")
    manager = await spaces.friend.http.delete(f"/v1/conversations/{hers}/space")
    owner = await spaces.owner.http.delete(f"/v1/conversations/{mine}/space")
    nothing = await spaces.owner.http.delete(f"/v1/conversations/{mine}/space")

    assert (stranger.status_code, participant.status_code, manager.status_code, owner.status_code) == (404, 403, 204, 204)
    assert (nothing.status_code, code(nothing)) == (404, "space_not_found")
    assert await _role(spaces, spaces.friend, hers) is None


async def test_putting_and_taking_out_are_audited(spaces: Team) -> None:
    conv, space = await _placed(spaces)
    await spaces.owner.http.delete(f"/v1/conversations/{conv}/space")

    events = (
        await spaces.db.scalars(
            select(AuthorizationAuditEvent).where(
                AuthorizationAuditEvent.resource_id == conv, AuthorizationAuditEvent.resource_type == "conversation"
            )
        )
    ).all()

    assert sorted(event.action for event in events) == ["space.add", "space.remove"]
    added = next(event for event in events if event.action == "space.add")
    assert added.after_state == [{"space_id": space}]


async def test_a_space_lists_its_conversations_for_its_members(spaces: Team) -> None:
    conv, space = await _placed(spaces, participants=[spaces.friend.id], viewers=[spaces.member.id])
    elsewhere = await conversation(spaces.owner, "Not in the space")
    gone = await conversation(spaces.owner, "Deleted")
    await _put(spaces.owner, gone, space)
    await spaces.owner.http.delete(f"/v1/conversations/{gone}")

    seen = {}
    for name in ("owner", "friend", "member"):
        listed = await getattr(spaces, name).http.get(f"/v1/spaces/{space}/conversations")
        assert listed.status_code == 200, listed.text
        seen[name] = [(row["id"], row["access"], row["owner"]["name"]) for row in listed.json()["data"]]

    assert seen == {
        "owner": [(conv, "owner", "Owner")],
        "friend": [(conv, "participant", "Owner")],
        "member": [(conv, "viewer", "Owner")],
    }
    assert elsewhere not in str(seen)
    assert (await spaces.stranger.http.get(f"/v1/spaces/{space}/conversations")).status_code == 404
    counted = (await spaces.owner.http.get(f"/v1/spaces/{space}")).json()["data"]
    assert counted["conversationCount"] == 1


async def test_what_is_in_a_space_is_listed_among_the_conversations_shared_with_a_member(spaces: Team) -> None:
    conv, _ = await _placed(spaces, participants=[spaces.friend.id], viewers=[spaces.member.id])
    await share(spaces.owner, conv, users=[spaces.member.id])

    friend = (await spaces.friend.http.get("/v1/shared-conversations")).json()["data"]
    member = (await spaces.member.http.get("/v1/shared-conversations")).json()["data"]
    owner = (await spaces.owner.http.get("/v1/shared-conversations")).json()["data"]
    stranger = (await spaces.stranger.http.get("/v1/shared-conversations")).json()["data"]

    assert [(row["id"], row["access"]) for row in friend] == [(conv, "participant")]
    assert [(row["id"], row["access"]) for row in member] == [(conv, "viewer")]
    assert owner == [] and stranger == []


async def test_a_conversation_in_a_space_with_others_counts_as_shared(spaces: Team) -> None:
    alone = await make_space(spaces.owner, "Alone")
    first = await conversation(spaces.owner, "Alone")
    await _put(spaces.owner, first, alone)
    conv, _ = await _placed(spaces, viewers=[spaces.friend.id])

    listed = (await spaces.owner.http.get("/v1/conversations")).json()["data"]
    flags = {row["id"]: row["shared"] for row in listed}

    assert flags[conv] is True
    assert flags[first] is False


async def test_a_member_may_start_a_turn_only_as_a_participant(spaces: Team) -> None:
    from src.services.conversation_access import conversation_access as access

    conv, _ = await _placed(spaces, participants=[spaces.friend.id], viewers=[spaces.member.id])
    row = await spaces.db.scalar(select(Conversation).where(Conversation.id == UUID(conv)))
    assert row is not None

    from src.core.authorization_dependencies import authorization_subject

    def subject(person: Person):  # noqa: ANN202
        return authorization_subject(
            UserInfo(user_id=person.id, org_id=str(spaces.org.id), role="member", raw_claims=dict(person.claims))
        )

    assert [await access.may_send(spaces.db, subject(p), row) for p in (spaces.owner, spaces.friend, spaces.member, spaces.stranger)] == [
        True, True, False, False,
    ]


async def test_a_conversation_says_which_space_it_is_in_to_its_owner_and_the_members_only(spaces: Team) -> None:
    conv, space = await _placed(spaces, viewers=[spaces.friend.id])
    await share(spaces.owner, conv, users=[spaces.stranger.id])
    other = await conversation(spaces.owner, "Elsewhere")

    owner = (await spaces.owner.http.get("/v1/conversations")).json()["data"]
    mine = {row["id"]: row["space"] for row in owner}
    one = (await spaces.owner.http.get(f"/v1/conversations/{conv}")).json()["data"]
    member = (await spaces.friend.http.get(f"/v1/conversations/{conv}")).json()["data"]
    reader = (await spaces.stranger.http.get(f"/v1/conversations/{conv}")).json()["data"]
    listed = (await spaces.friend.http.get(f"/v1/spaces/{space}/conversations")).json()["data"]

    assert mine[conv] == {"id": space, "name": "Analytics"}
    assert mine[other] is None
    assert one["space"] == member["space"] == {"id": space, "name": "Analytics"}
    # Someone who reads it through a share alone does not learn of a space they are not in.
    assert reader["space"] is None
    assert [row["space"] for row in listed] == [{"id": space, "name": "Analytics"}]
