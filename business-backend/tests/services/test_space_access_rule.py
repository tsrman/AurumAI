"""In a conversation of a space a turn may use only what every member of the space can read."""

import uuid
from dataclasses import replace
from uuid import UUID

import pytest
import pytest_asyncio
from sqlalchemy import delete

from src.core.auth import UserInfo
from src.core.authorization_dependencies import authorization_subject
from src.core.authorization_types import AuthorizationSubject, ResourceType
from src.core.capability_catalog import Capability
from src.core.dependencies import load_session_identity
from src.models.user_group import UserGroup
from src.services.authorization import authorization_service
from tests.services.test_shared_conversation_access import GRANTED_TYPES, _grant, _of, _readable, _resource
from tests.sharing_support import Team, conversation, grant, make_space, space_members, team

__all__ = ["team"]


@pytest_asyncio.fixture
async def spaces(team: Team) -> Team:
    await grant(team.db, team.org, Capability.SPACES_CREATE, Capability.CONVERSATIONS_SHARE)
    return team


async def _placed(
    team: Team, *, participants=(), viewers=(), groups=()  # noqa: ANN001
) -> tuple[str, str, AuthorizationSubject]:
    space = await make_space(team.owner)
    set_ = await space_members(
        team.owner, space, managers=[team.owner.id], participants=participants, viewers=viewers, viewer_groups=groups
    )
    assert set_.status_code == 200, set_.text
    conv = await conversation(team.owner)
    put = await team.owner.http.put(f"/v1/conversations/{conv}/space", json={"spaceId": space})
    assert put.status_code == 200, put.text
    subject = await authorization_service.in_conversation(team.db, _of(team, team.owner), UUID(conv))
    return conv, space, subject


async def test_a_conversation_alone_in_a_space_is_not_limited_for_anyone_else(spaces: Team) -> None:
    conv, _, subject = await _placed(spaces)
    private = str(uuid.uuid4())
    await _grant(spaces, ResourceType.WORKFLOW, private, spaces.owner)

    assert subject.shared_conversation == UUID(conv)
    assert await _readable(spaces, subject, ResourceType.WORKFLOW, private) == {private}


@pytest.mark.parametrize("kind", GRANTED_TYPES)
@pytest.mark.parametrize("role", ["participant", "viewer"])
async def test_every_member_of_the_space_must_be_able_to_read_the_resource(
    spaces: Team, kind: ResourceType, role: str
) -> None:
    named = {"participants": [spaces.friend.id]} if role == "participant" else {"viewers": [spaces.friend.id]}
    _, _, subject = await _placed(spaces, **named)
    private, common = await _resource(spaces, kind), await _resource(spaces, kind)
    await _grant(spaces, kind, private, spaces.owner)
    await _grant(spaces, kind, common, spaces.owner, spaces.friend)

    assert await _readable(spaces, subject, kind, private, common) == {common}


async def test_the_members_of_a_group_in_the_space_count_as_they_are_at_each_request(spaces: Team) -> None:
    _, _, subject = await _placed(spaces, groups=[str(spaces.group.id)])
    private = str(uuid.uuid4())
    await _grant(spaces, ResourceType.WORKFLOW, private, spaces.owner)
    assert await _readable(spaces, subject, ResourceType.WORKFLOW, private) == set()

    await spaces.db.execute(delete(UserGroup).where(UserGroup.user_id == UUID(spaces.member.id)))
    await spaces.db.commit()
    assert await _readable(spaces, subject, ResourceType.WORKFLOW, private) == {private}

    spaces.db.add(UserGroup(user_id=UUID(spaces.stranger.id), group_id=spaces.group.id))
    await spaces.db.commit()
    assert await _readable(spaces, subject, ResourceType.WORKFLOW, private) == set()


async def test_an_administrator_among_the_members_restricts_nothing_of_the_organization(spaces: Team) -> None:
    spaces.friend.user.role = "org_admin"
    await spaces.db.commit()
    _, _, subject = await _placed(spaces, viewers=[spaces.friend.id])
    private = str(uuid.uuid4())
    await _grant(spaces, ResourceType.WORKFLOW, private, spaces.owner)

    # The administrator may read everything, so the limit comes from the other readers: none here.
    assert await _readable(spaces, subject, ResourceType.WORKFLOW, private) == {private}


async def test_a_member_who_leaves_or_a_conversation_taken_out_lifts_the_limit(spaces: Team) -> None:
    conv, space, subject = await _placed(spaces, participants=[spaces.friend.id])
    private = str(uuid.uuid4())
    await _grant(spaces, ResourceType.WORKFLOW, private, spaces.owner)
    assert await _readable(spaces, subject, ResourceType.WORKFLOW, private) == set()

    await space_members(spaces.owner, space, managers=[spaces.owner.id])
    assert await _readable(spaces, subject, ResourceType.WORKFLOW, private) == {private}

    await space_members(spaces.owner, space, managers=[spaces.owner.id], viewers=[spaces.friend.id])
    assert await _readable(spaces, subject, ResourceType.WORKFLOW, private) == set()
    assert (await spaces.owner.http.delete(f"/v1/conversations/{conv}/space")).status_code == 204
    assert await authorization_service.in_conversation(spaces.db, _of(spaces, spaces.owner), UUID(conv)) == _of(
        spaces, spaces.owner
    )


async def test_the_sender_still_needs_their_own_access_in_a_space(spaces: Team) -> None:
    _, _, subject = await _placed(spaces, participants=[spaces.friend.id])
    theirs = str(uuid.uuid4())
    await _grant(spaces, ResourceType.WORKFLOW, theirs, spaces.friend)
    sender = replace(subject, user_id=UUID(spaces.friend.id))

    assert await _readable(spaces, sender, ResourceType.WORKFLOW, theirs) == set()


async def test_a_runner_session_carries_the_limit_of_its_space(spaces: Team) -> None:
    conv, _, _ = await _placed(spaces, participants=[spaces.friend.id])
    user = UserInfo(
        user_id=spaces.owner.id,
        org_id=str(spaces.org.id),
        role="member",
        raw_claims={"type": "session", "conversation_id": conv},
    )

    await load_session_identity(user, spaces.db)

    assert authorization_subject(user).shared_conversation == UUID(conv)
