"""In a shared conversation a turn may use only what every member can read."""

import uuid
from dataclasses import replace
from uuid import UUID

import pytest
import pytest_asyncio
from sqlalchemy import String, cast, delete, select

from src.core.auth import UserInfo
from src.core.authorization_dependencies import authorization_subject
from src.core.authorization_types import (
    AccessPermission,
    AuthorizationSubject,
    PrincipalType,
    ResourceRef,
    ResourceType,
)
from src.core.capability_catalog import Capability
from src.core.dependencies import load_session_identity
from src.models.access_grant import AccessGrant
from src.models.agent_definition import AgentDefinition
from src.models.conversation_share import ConversationShare
from src.models.knowledge_base import KnowledgeBase
from src.models.skill import Skill
from src.models.user_group import UserGroup
from src.repositories.agent_definition_repository import agent_definition_repository
from src.repositories.knowledge_base_repository import knowledge_base_repository
from src.repositories.skill_repository import skill_repository
from src.services.agent_authorization import AgentAuthorizationService, AgentDependencyAccessDenied
from src.services.authorization import authorization_service
from src.services.resource_registry import ResourceRegistry
from tests.sharing_support import Person, Team, conversation, grant, share, team

__all__ = ["team"]

GRANTED_TYPES = (
    ResourceType.SKILL,
    ResourceType.KNOWLEDGE_BASE,
    ResourceType.AGENT_DEFINITION,
    ResourceType.WORKFLOW,
)


async def _catalog() -> list[dict[str, str]]:
    return [{"id": "m"}]


agents_service = AgentAuthorizationService(registry=ResourceRegistry(model_catalog=_catalog))


@pytest_asyncio.fixture
async def sharing(team: Team) -> Team:
    await grant(team.db, team.org, Capability.CONVERSATIONS_SHARE)
    return team


def _of(team: Team, person: Person, role: str = "member") -> AuthorizationSubject:
    return AuthorizationSubject(UUID(person.id), UUID(str(team.org.id)), role)


async def _grant(team: Team, kind: ResourceType, resource: object, *people: Person, permission: str = "read") -> None:
    team.db.add_all(
        AccessGrant(
            org_id=team.org.id,
            resource_type=kind.value,
            resource_id=str(resource),
            principal_type=PrincipalType.USER.value,
            principal_id=UUID(person.id),
            permission=permission,
            created_via="provisioning",
        )
        for person in people
    )
    await team.db.commit()


async def _skill(team: Team, *, org: bool = True, attached_to: str | None = None) -> UUID:
    skill = Skill(
        id=uuid.uuid4(),
        org_id=team.org.id if org else None,
        name=f"skill-{uuid.uuid4().hex[:8]}",
        type="mcp",
        owning_conversation_id=UUID(attached_to) if attached_to else None,
    )
    team.db.add(skill)
    await team.db.commit()
    return skill.id


async def _resource(team: Team, kind: ResourceType) -> str:
    return str(await _skill(team)) if kind is ResourceType.SKILL else str(uuid.uuid4())


async def _shared(team: Team, *friends: Person, groups: tuple[str, ...] = ()) -> tuple[str, AuthorizationSubject]:
    conv = await conversation(team.owner)
    response = await share(team.owner, conv, users=[p.id for p in friends], groups=list(groups))
    assert response.status_code == 200, response.text
    subject = await authorization_service.in_conversation(team.db, _of(team, team.owner), UUID(conv))
    return conv, subject


async def _readable(team: Team, subject: AuthorizationSubject, kind: ResourceType, *ids: str) -> set[str]:
    together = await authorization_service.accessible_resource_ids(
        team.db, subject, kind, AccessPermission.READ, list(ids)
    )
    one_by_one = {
        item
        for item in ids
        if await authorization_service.can_access(
            team.db, subject, ResourceRef(kind, item), AccessPermission.READ, resource_org_id=subject.org_id
        )
    }
    assert together == one_by_one
    return together


async def test_a_conversation_nobody_else_can_read_changes_nothing(sharing: Team) -> None:
    conv = await conversation(sharing.owner)
    subject = _of(sharing, sharing.owner)

    assert await authorization_service.in_conversation(sharing.db, subject, UUID(conv)) == subject


@pytest.mark.parametrize("kind", GRANTED_TYPES)
@pytest.mark.parametrize("sender", ["member", "org_admin"])
async def test_every_member_must_be_able_to_read_the_resource(
    sharing: Team, kind: ResourceType, sender: str
) -> None:
    _, subject = await _shared(sharing, sharing.friend)
    subject = replace(subject, role=sender)
    private, common = await _resource(sharing, kind), await _resource(sharing, kind)
    await _grant(sharing, kind, private, sharing.owner)
    await _grant(sharing, kind, common, sharing.owner, sharing.friend)

    assert await _readable(sharing, subject, kind, private, common) == {common}


async def test_the_sender_still_needs_their_own_access(sharing: Team) -> None:
    _, subject = await _shared(sharing, sharing.friend)
    theirs = str(uuid.uuid4())
    await _grant(sharing, ResourceType.WORKFLOW, theirs, sharing.friend)

    assert await _readable(sharing, subject, ResourceType.WORKFLOW, theirs) == set()


async def test_an_administrator_among_the_readers_restricts_nothing_of_the_organization(sharing: Team) -> None:
    sharing.friend.user.role = "org_admin"
    await sharing.db.commit()
    _, subject = await _shared(sharing, sharing.friend)
    local, global_skill = str(await _skill(sharing)), str(await _skill(sharing, org=False))
    await _grant(sharing, ResourceType.SKILL, local, sharing.owner)
    await _grant(sharing, ResourceType.SKILL, global_skill, sharing.owner)

    assert await authorization_service.accessible_resource_ids(
        sharing.db, subject, ResourceType.SKILL, AccessPermission.READ, [local, global_skill]
    ) == {local}


async def test_a_member_without_a_role_is_an_ordinary_member(sharing: Team) -> None:
    sharing.friend.user.role = None
    await sharing.db.commit()
    _, subject = await _shared(sharing, sharing.friend)
    private = str(uuid.uuid4())
    await _grant(sharing, ResourceType.WORKFLOW, private, sharing.owner)

    assert await _readable(sharing, subject, ResourceType.WORKFLOW, private) == set()


async def test_models_and_writing_follow_the_sender_alone(sharing: Team) -> None:
    _, subject = await _shared(sharing, sharing.friend)
    base = str(uuid.uuid4())
    await _grant(sharing, ResourceType.MODEL, "m", sharing.owner)
    await _grant(sharing, ResourceType.KNOWLEDGE_BASE, base, sharing.owner, permission="write")

    assert await authorization_service.accessible_resource_ids(
        sharing.db, subject, ResourceType.MODEL, AccessPermission.READ, ["m"]
    ) == {"m"}
    assert await authorization_service.accessible_resource_ids(
        sharing.db, subject, ResourceType.KNOWLEDGE_BASE, AccessPermission.WRITE, [base]
    ) == {base}


async def test_group_membership_counts_as_it_is_at_each_request(sharing: Team) -> None:
    _, subject = await _shared(sharing, groups=(str(sharing.group.id),))
    private = str(uuid.uuid4())
    await _grant(sharing, ResourceType.WORKFLOW, private, sharing.owner)
    assert await _readable(sharing, subject, ResourceType.WORKFLOW, private) == set()

    await sharing.db.execute(delete(UserGroup).where(UserGroup.user_id == UUID(sharing.member.id)))
    await sharing.db.commit()
    assert await _readable(sharing, subject, ResourceType.WORKFLOW, private) == {private}

    sharing.db.add(UserGroup(user_id=UUID(sharing.stranger.id), group_id=sharing.group.id))
    await sharing.db.commit()
    assert await _readable(sharing, subject, ResourceType.WORKFLOW, private) == set()


async def test_a_grant_to_a_members_group_counts(sharing: Team) -> None:
    _, subject = await _shared(sharing, sharing.member)
    base = str(uuid.uuid4())
    await _grant(sharing, ResourceType.WORKFLOW, base, sharing.owner)
    sharing.db.add(
        AccessGrant(
            org_id=sharing.org.id,
            resource_type=ResourceType.WORKFLOW.value,
            resource_id=base,
            principal_type=PrincipalType.GROUP.value,
            principal_id=sharing.group.id,
            permission="read",
            created_via="provisioning",
        )
    )
    await sharing.db.commit()

    assert await _readable(sharing, subject, ResourceType.WORKFLOW, base) == {base}


async def test_the_attached_files_of_the_conversation_belong_to_all_its_members(sharing: Team) -> None:
    conv, subject = await _shared(sharing, sharing.friend)
    base = KnowledgeBase(org_id=sharing.org.id, name="attached", owning_conversation_id=UUID(conv))
    sharing.db.add(base)
    await sharing.db.commit()
    skill = await _skill(sharing, attached_to=conv)
    await _grant(sharing, ResourceType.KNOWLEDGE_BASE, base.id, sharing.owner)
    await _grant(sharing, ResourceType.SKILL, skill, sharing.owner)

    assert await knowledge_base_repository.get_accessible(sharing.db, subject, base.id) is not None
    listed = await skill_repository.list_accessible_by_org(sharing.db, subject, conversation_id=UUID(conv))
    assert [item.id for item in listed] == [skill]
    # Only a member of this conversation gets them that way.
    outsider = replace(subject, user_id=UUID(sharing.stranger.id))
    assert await knowledge_base_repository.get_accessible(sharing.db, outsider, base.id) is None


@pytest.mark.parametrize("sender", ["member", "org_admin"])
async def test_resource_lists_offer_only_what_every_member_reads(sharing: Team, sender: str) -> None:
    conv, subject = await _shared(sharing, sharing.friend)
    subject = replace(subject, role=sender)
    private, common = await _skill(sharing), await _skill(sharing)
    await _grant(sharing, ResourceType.SKILL, private, sharing.owner)
    await _grant(sharing, ResourceType.SKILL, common, sharing.owner, sharing.friend)
    agents = [
        AgentDefinition(
            org_id=sharing.org.id, name=name, model_id="m", system_prompt="p", temperature=0.5,
            skill_ids=[], knowledge_base_ids=[],
        )
        for name in ("private", "common")
    ]
    sharing.db.add_all(agents)
    await sharing.db.commit()
    await _grant(sharing, ResourceType.AGENT_DEFINITION, agents[0].id, sharing.owner)
    await _grant(sharing, ResourceType.AGENT_DEFINITION, agents[1].id, sharing.owner, sharing.friend)

    skills = await skill_repository.list_accessible_by_org(sharing.db, subject, conversation_id=UUID(conv))
    assert [item.id for item in skills] == [common]
    listed = await agent_definition_repository.list_accessible(sharing.db, subject)
    assert [item.name for item in listed] == ["common"]
    predicate = authorization_service.accessible_resource_predicate(
        subject, ResourceType.SKILL, AccessPermission.READ, cast(Skill.id, String)
    )
    assert set((await sharing.db.execute(select(Skill.id).where(predicate))).scalars()) == {common}


@pytest.mark.parametrize("sender", ["member", "org_admin"])
async def test_an_agent_needs_every_dependency_readable_by_all(sharing: Team, sender: str) -> None:
    _, subject = await _shared(sharing, sharing.friend)
    subject = replace(subject, role=sender)
    skill = await _skill(sharing)
    base = KnowledgeBase(org_id=sharing.org.id, name="contracts")
    sharing.db.add(base)
    await sharing.db.commit()
    # The model is the sender's own affair: the friend has no grant for it.
    await _grant(sharing, ResourceType.MODEL, "m", sharing.owner)
    await _grant(sharing, ResourceType.SKILL, skill, sharing.owner, sharing.friend)
    await _grant(sharing, ResourceType.KNOWLEDGE_BASE, base.id, sharing.owner)
    needs = dict(agent_id=uuid.uuid4(), model_id="m", skill_ids=[skill], knowledge_base_ids=[base.id])

    with pytest.raises(AgentDependencyAccessDenied):
        await agents_service.require_dependencies(sharing.db, subject, **needs)

    await _grant(sharing, ResourceType.KNOWLEDGE_BASE, base.id, sharing.friend)
    await agents_service.require_dependencies(sharing.db, subject, **needs)


async def test_a_runner_session_carries_the_limit_of_its_conversation(sharing: Team) -> None:
    shared, _ = await _shared(sharing, sharing.friend)
    private = await conversation(sharing.owner)

    for conv, limit in ((shared, UUID(shared)), (private, None)):
        user = UserInfo(
            user_id=sharing.owner.id,
            org_id=str(sharing.org.id),
            role="member",
            raw_claims={"type": "session", "conversation_id": conv},
        )
        await load_session_identity(user, sharing.db)
        assert authorization_subject(user).shared_conversation == limit


async def test_removing_the_last_share_lifts_the_limit(sharing: Team) -> None:
    conv, _ = await _shared(sharing, sharing.friend)
    await sharing.db.execute(delete(ConversationShare).where(ConversationShare.conversation_id == UUID(conv)))
    await sharing.db.commit()
    subject = _of(sharing, sharing.owner)

    assert await authorization_service.in_conversation(sharing.db, subject, UUID(conv)) == subject
