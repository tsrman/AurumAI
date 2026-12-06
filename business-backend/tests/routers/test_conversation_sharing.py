"""An owner decides who may read a conversation."""

import uuid

import pytest
from sqlalchemy import select

from src.core.capability_catalog import Capability
from src.models.authorization_audit_event import AuthorizationAuditEvent
from src.models.organization import Organization
from src.models.user import User
from src.services.conversation_access import ConversationRole, conversation_access
from tests.sharing_support import Team, code, conversation, grant, share
from src.core.auth import UserInfo


@pytest.fixture
async def sharing(team: Team) -> Team:
    await grant(team.db, team.org, Capability.CONVERSATIONS_SHARE)
    return team


async def _role(team: Team, person, conv: str):  # noqa: ANN001, ANN202
    user = UserInfo(user_id=person.id, org_id=str(team.org.id), role="member", raw_claims=dict(person.claims))
    access = await conversation_access.resolve(team.db, user, uuid.UUID(conv))
    return access.role if access else None


async def _shares(team: Team, conv: str) -> list[dict]:
    got = await team.owner.http.get(f"/v1/conversations/{conv}/shares")
    assert got.status_code == 200, got.text
    return got.json()["data"]


async def test_a_conversation_is_shared_with_people_and_groups(sharing: Team) -> None:
    conv = await conversation(sharing.owner)

    shared = await share(sharing.owner, conv, users=[sharing.friend.id], groups=[str(sharing.group.id)])

    assert shared.status_code == 200, shared.text
    rows = await _shares(sharing, conv)
    assert shared.json()["data"] == rows
    people = [row["user"] for row in rows if row["user"]]
    assert people == [{"id": sharing.friend.id, "name": "Friend", "email": sharing.friend.user.email}]
    assert [row["group"] for row in rows if row["group"]] == [{"id": str(sharing.group.id), "name": "Analysts"}]
    assert {row["role"] for row in rows} == {"viewer"}
    assert [await _role(sharing, p, conv) for p in (sharing.owner, sharing.friend, sharing.member, sharing.stranger)] == [
        ConversationRole.OWNER,
        ConversationRole.VIEWER,
        ConversationRole.VIEWER,
        None,
    ]


async def test_the_set_is_replaced_and_one_share_can_be_removed(sharing: Team) -> None:
    conv = await conversation(sharing.owner)
    await share(sharing.owner, conv, users=[sharing.friend.id, sharing.stranger.id])
    first = {row["user"]["id"]: row["id"] for row in await _shares(sharing, conv)}

    await share(sharing.owner, conv, users=[sharing.friend.id], groups=[str(sharing.group.id)])
    rows = await _shares(sharing, conv)

    assert {row["id"] for row in rows if row["user"]} == {first[sharing.friend.id]}
    assert await _role(sharing, sharing.stranger, conv) is None

    removed = await sharing.owner.http.delete(f"/v1/conversations/{conv}/shares/{first[sharing.friend.id]}")
    assert removed.status_code == 204
    assert await _role(sharing, sharing.friend, conv) is None
    again = await sharing.owner.http.delete(f"/v1/conversations/{conv}/shares/{first[sharing.friend.id]}")
    assert again.status_code == 404 and code(again) == "share_not_found"


async def test_creating_and_revoking_are_audited(sharing: Team) -> None:
    conv = await conversation(sharing.owner)
    await share(sharing.owner, conv, users=[sharing.friend.id])
    await share(sharing.owner, conv)

    events = (
        await sharing.db.scalars(
            select(AuthorizationAuditEvent).where(AuthorizationAuditEvent.resource_id == conv)
        )
    ).all()

    assert sorted(e.action for e in events) == ["share.create", "share.revoke"]
    created = next(e for e in events if e.action == "share.create")
    assert (created.resource_type, str(created.actor_id)) == ("conversation", sharing.owner.id)
    assert created.after_state == [{"principal_type": "user", "principal_id": sharing.friend.id, "role": "viewer"}]


async def test_only_the_owner_manages_shares(sharing: Team) -> None:
    conv = await conversation(sharing.owner)
    await share(sharing.owner, conv, users=[sharing.friend.id])
    share_id = (await _shares(sharing, conv))[0]["id"]

    for person in (sharing.friend, sharing.stranger):
        assert (await person.http.get(f"/v1/conversations/{conv}/shares")).status_code == 403
        assert (await share(person, conv, users=[sharing.stranger.id])).status_code == 403
        assert (await person.http.delete(f"/v1/conversations/{conv}/shares/{share_id}")).status_code == 403


async def test_widening_needs_the_capability_and_narrowing_does_not(team: Team) -> None:
    conv = await conversation(team.owner)

    refused = await share(team.owner, conv, users=[team.friend.id])

    assert refused.status_code == 403
    await grant(team.db, team.org, Capability.CONVERSATIONS_SHARE)
    await share(team.owner, conv, users=[team.friend.id, team.stranger.id])
    from sqlalchemy import delete
    from src.models.organization_capability import OrganizationCapability

    await team.db.execute(
        delete(OrganizationCapability).where(
            OrganizationCapability.org_id == team.org.id,
            OrganizationCapability.capability == Capability.CONVERSATIONS_SHARE.value,
        )
    )
    await team.db.commit()
    narrowed = await share(team.owner, conv, users=[team.friend.id])
    assert narrowed.status_code == 200, narrowed.text
    assert (await share(team.owner, conv, users=[team.friend.id, team.stranger.id])).status_code == 403


async def test_recipients_must_be_others_of_this_organization(sharing: Team) -> None:
    conv = await conversation(sharing.owner)
    other = Organization(name="Other", slug=f"other-{uuid.uuid4().hex[:8]}")
    sharing.db.add(other)
    await sharing.db.commit()
    outsider = User(keycloak_id=uuid.uuid4(), email=f"{uuid.uuid4().hex}@example.com", org_id=other.id)
    sharing.db.add(outsider)
    await sharing.db.commit()

    for wrong in ({"users": [str(outsider.id)]}, {"users": [str(uuid.uuid4())]}, {"groups": [str(uuid.uuid4())]}):
        response = await share(sharing.owner, conv, **wrong)
        assert response.status_code == 404 and code(response) == "share_recipient_not_found"
    mine = await share(sharing.owner, conv, users=[sharing.owner.id])
    assert mine.status_code == 422 and code(mine) == "share_with_owner"
    many = await share(sharing.owner, conv, users=[str(uuid.uuid4()) for _ in range(51)])
    assert many.status_code == 422 and code(many) == "share_limit"
    assert await _shares(sharing, conv) == []


async def test_a_session_token_never_reads_through_a_share(sharing: Team) -> None:
    conv = await conversation(sharing.owner)
    await share(sharing.owner, conv, users=[sharing.friend.id])

    sharing.friend.claims.update(type="session", conversation_id=conv)

    assert await _role(sharing, sharing.friend, conv) is None


async def test_a_viewer_needs_to_be_allowed_to_chat_and_the_conversation_to_exist(sharing: Team) -> None:
    conv = await conversation(sharing.owner)
    await share(sharing.owner, conv, users=[sharing.friend.id])
    await sharing.owner.http.delete(f"/v1/conversations/{conv}")
    assert await _role(sharing, sharing.friend, conv) is None

    other = await conversation(sharing.owner)
    await share(sharing.owner, other, users=[sharing.friend.id])
    from sqlalchemy import delete
    from src.models.organization_capability import OrganizationCapability

    await sharing.db.execute(delete(OrganizationCapability).where(OrganizationCapability.org_id == sharing.org.id))
    await sharing.db.commit()
    assert await _role(sharing, sharing.friend, other) is None


async def test_the_owner_sees_which_conversations_are_shared(sharing: Team) -> None:
    owner = sharing.owner
    shared_one, private = await conversation(owner, "Shared"), await conversation(owner, "Private")
    await share(owner, shared_one, users=[sharing.friend.id], groups=[str(sharing.group.id)])

    async def marks() -> dict[str, bool]:
        listed = await owner.http.get("/v1/conversations")
        return {row["id"]: row["shared"] for row in listed.json()["data"]}

    async def opened(person, conv: str) -> bool:  # noqa: ANN001
        sharing.db.info.pop("conversation_fence", None)
        return (await person.http.get(f"/v1/conversations/{conv}")).json()["data"]["shared"]

    assert await marks() == {shared_one: True, private: False}
    assert (await opened(owner, shared_one), await opened(owner, private)) == (True, False)
    renamed = await owner.http.patch(f"/v1/conversations/{shared_one}", json={"title": "Renamed"})
    assert renamed.json()["data"]["shared"] is True
    # Whom else it is shared with is the owner's business.
    assert await opened(sharing.friend, shared_one) is False
    theirs = await sharing.friend.http.get("/v1/shared-conversations")
    assert [row["shared"] for row in theirs.json()["data"]] == [False]

    await share(owner, shared_one)
    assert await marks() == {shared_one: False, private: False}


async def test_nobody_can_be_made_a_participant_yet(sharing: Team) -> None:
    """The database knows the role before the application grants it."""
    conv = await conversation(sharing.owner)

    refused = await sharing.owner.http.put(
        f"/v1/conversations/{conv}/shares",
        json={"userIds": [sharing.friend.id], "groupIds": [], "role": "participant"},
    )

    assert (refused.status_code, code(refused)) == (400, "VALIDATION_ERROR"), refused.text
    assert await _shares(sharing, conv) == []
