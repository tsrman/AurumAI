"""The chat route refuses a turn of a shared conversation that a reader could not make."""

import uuid

import pytest
import pytest_asyncio

from src.core.capability_catalog import Capability
from src.models.access_grant import AccessGrant
from src.models.agent_definition import AgentDefinition
from src.routers import chat
from src.services.resource_registry import resource_registry
from src.services.workflow_authorization import WorkflowDefinitionNotReadable
from src.services.workflow_run import workflow_run_service
from tests.sharing_support import Team, conversation, grant, share


@pytest_asyncio.fixture
async def sharing(team: Team) -> Team:
    await grant(team.db, team.org, Capability.CONVERSATIONS_SHARE)
    return team


async def _agent(team: Team) -> str:
    agent = AgentDefinition(
        org_id=team.org.id, name="Contracts", model_id="m", system_prompt="p", temperature=0.5,
        skill_ids=[], knowledge_base_ids=[],
    )
    team.db.add(agent)
    await team.db.commit()
    for kind, resource in (("agent_definition", str(agent.id)), ("model", "m")):
        team.db.add(
            AccessGrant(
                org_id=team.org.id, resource_type=kind, resource_id=resource, principal_type="user",
                principal_id=uuid.UUID(team.owner.id), permission="read", created_via="provisioning",
            )
        )
    await team.db.commit()
    return str(agent.id)


async def test_an_agent_a_reader_may_not_use_stops_working_once_shared(sharing: Team, monkeypatch) -> None:
    async def catalog() -> list[dict[str, str]]:
        return [{"id": "m"}]

    monkeypatch.setattr(resource_registry, "_model_catalog", catalog)
    agent = await _agent(sharing)
    conv = await conversation(sharing.owner)
    reached: list[str] = []

    class Reached(Exception):
        pass

    async def past_authorization(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        reached.append("quota")
        raise Reached

    from src.services.quota import QuotaService

    monkeypatch.setattr(QuotaService, "preflight", past_authorization)
    turn = {
        "conversation_id": conv,
        "messages": [{"role": "user", "content": "hi"}],
        "model": "m",
        "agent_definition_id": agent,
    }
    try:
        await sharing.owner.http.post("/v1/chat/stream", json=turn)
    except Reached:
        pass
    assert reached == ["quota"]
    await sharing.db.rollback()

    assert (await share(sharing.owner, conv, users=[sharing.friend.id])).status_code == 200
    refused = await sharing.owner.http.post("/v1/chat/stream", json=turn)

    assert refused.status_code == 404, refused.text
    assert reached == ["quota"]


@pytest.mark.parametrize("shared", [False, True])
async def test_workflows_are_chosen_and_started_as_the_conversation_limits(
    sharing: Team, monkeypatch, shared: bool
) -> None:
    conv = await conversation(sharing.owner)
    if shared:
        assert (await share(sharing.owner, conv, users=[sharing.friend.id])).status_code == 200
    limits: dict[str, object] = {}

    async def classify(session, quota, user, request, subject):  # noqa: ANN001, ANN202
        limits["routing"] = subject.shared_conversation
        return None

    async def start(session, subject, *args):  # noqa: ANN001, ANN002, ANN202
        limits["start"] = subject.shared_conversation
        raise WorkflowDefinitionNotReadable(args[0])

    monkeypatch.setattr(chat, "_maybe_classify_workflow", classify)
    monkeypatch.setattr(workflow_run_service, "create_authorized_run", start)
    turn = {"conversation_id": conv, "messages": [{"role": "user", "content": "hi"}], "model": "m"}
    await sharing.owner.http.post("/v1/chat/stream", json=turn)
    await sharing.db.rollback()
    started = await sharing.owner.http.post("/v1/chat/stream", json={**turn, "workflow_id": str(uuid.uuid4())})

    assert started.status_code == 404, started.text
    expected = uuid.UUID(conv) if shared else None
    assert limits == {"routing": expected, "start": expected}
