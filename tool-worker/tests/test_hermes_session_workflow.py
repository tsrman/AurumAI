import asyncio
import uuid
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import timedelta
from typing import Any, AsyncIterator

import pytest
from temporalio import activity, workflow
from temporalio.client import Client
from temporalio.exceptions import ApplicationError
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import UnsandboxedWorkflowRunner, Worker

from src import hermes_session_workflow

from src.hermes_session_workflow import (
    HEARTBEAT_THROTTLE,
    ANSWER_SIGNAL,
    CANCEL_SIGNAL,
    HERMES_SESSION_WORKFLOW,
    RESULT_SIGNAL,
    TURN_SIGNAL,
    HermesSessionInput,
    HermesSessionWorkflow,
    HermesTurn,
)

TOOLS = "tools-test"
RUNNER = "session-test"
SESSION = "a" * 32


@workflow.defn(name="FakeConversation")
class FakeConversation:
    """Stands in for ConversationWorkflow: collects the session's answers."""

    def __init__(self) -> None:
        self.results: list[dict[str, Any]] = []

    @workflow.signal(name=RESULT_SIGNAL)
    def result(self, result: dict[str, Any]) -> None:
        self.results.append(result)

    @workflow.query
    def answers(self) -> list[dict[str, Any]]:
        return self.results

    @workflow.run
    async def run(self, expected: int) -> list[dict[str, Any]]:
        await workflow.wait_condition(lambda: len(self.results) >= expected)
        return self.results


class Fakes:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.instructions: list[str] = []
        self.run_tokens: list[str] = []
        self.run_errors: list[str] = []
        self.prepare_error: str | None = None
        self.hydrate_fails = False
        self.hydrate_gone = False
        self.inputs_fail = False
        self.block_run = False
        # Each runner token handed out is a different one, as the runner's expire and are replaced.
        self.rotating_tokens = False
        self.issued = 0
        self.run_cancelled = False
        self.answered: list[tuple[Any, ...]] = []

    def activities(self) -> list[Any]:
        @activity.defn(name="get_session_token")
        async def get_session_token() -> str:
            if self.rotating_tokens:
                self.issued += 1
                return f"runner-token-{self.issued}"
            return "runner-token"

        @activity.defn(name="hermes_prepare_sandbox")
        async def prepare(token: str, org_id: str, conversation_id: str, model: str, turn_id: str) -> str:
            self.calls.append(f"prepare:{token}:{model}")
            if self.prepare_error:
                raise ApplicationError(self.prepare_error, type=self.prepare_error, non_retryable=True)
            return SESSION

        @activity.defn(name="hermes_bind_turn")
        async def bind(token: str, session_id: str, turn_id: str, execution_id: str, *correlation: Any) -> None:
            self.calls.append(":".join(["bind", turn_id, execution_id, *map(str, correlation)]))

        @activity.defn(name="hermes_unbind_turn")
        async def unbind(token: str, session_id: str) -> None:
            self.calls.append("unbind")

        @activity.defn(name="hermes_run_turn")
        async def run(
            session_id: str,
            turn_id: str,
            conversation_id: str,
            text: str,
            history: list[Any],
            org_id: str,
            parent_workflow_id: str,
            agent_instructions: str = "",
            token: str = "",
        ) -> dict[str, Any]:
            self.calls.append(f"run:{turn_id}:{text}:{len(history)}")
            self.instructions.append(agent_instructions)
            self.run_tokens.append(token)
            # A workflow node's turn publishes no chat progress.
            assert org_id == ("" if turn_id.startswith("node-") else "org-1")
            if self.run_errors:
                code = self.run_errors.pop(0)
                raise ApplicationError(code, type=code, non_retryable=True)
            if self.block_run:
                try:
                    while self.block_run:
                        activity.heartbeat()
                        await asyncio.sleep(0.1)
                except asyncio.CancelledError:
                    self.run_cancelled = True
                    raise
            return {"status": "completed", "output": f"answer to {text}"}

        @activity.defn(name="hermes_answer_question")
        async def answer(session_id: str, run_id: str, prompt_id: str, generation: int, text: str) -> str:
            self.answered.append((session_id, run_id, prompt_id, generation, text))
            self.block_run = False
            return "answered"

        @activity.defn(name="hermes_load_memory")
        async def load_memory(token: str, session_id: str) -> dict[str, Any]:
            self.calls.append("load_memory")
            return {"memory": {"version": 1, "sha256": "a"}, "user": {"version": 0, "sha256": "b"}}

        @activity.defn(name="hermes_save_memory")
        async def save_memory(token: str, session_id: str, loaded: dict[str, Any]) -> dict[str, str]:
            self.calls.append(f"save_memory:{loaded['memory']['version']}")
            return {"memory": "stored", "user": "unchanged"}

        @activity.defn(name="hermes_hydrate_skills")
        async def hydrate_skills(token: str, session_id: str) -> dict[str, int]:
            self.calls.append("hydrate_skills")
            if self.hydrate_gone:
                self.hydrate_gone = False
                raise ApplicationError("hermes_sandbox_not_found", type="hermes_sandbox_not_found", non_retryable=True)
            if self.hydrate_fails:
                raise ApplicationError("hermes_skills_failed", type="hermes_skills_failed", non_retryable=True)
            return {"hydrated": 1, "skipped": 0}

        @activity.defn(name="hermes_sync_inputs")
        async def sync_inputs(token: str, session_id: str) -> dict[str, int]:
            self.calls.append("sync_inputs")
            if self.inputs_fail:
                raise ApplicationError("hermes_inputs_unavailable", type="hermes_inputs_unavailable", non_retryable=True)
            return {"written": 1, "kept": 0}

        @activity.defn(name="hermes_save_skills")
        async def save_skills(token: str, session_id: str) -> dict[str, int]:
            self.calls.append("save_skills")
            return {"drafted": 1}

        @activity.defn(name="hermes_retire_sandbox")
        async def retire(session_id: str) -> None:
            self.calls.append(f"retire:{session_id}")

        @activity.defn(name="hermes_close_session")
        async def close(token: str, session_id: str) -> None:
            self.calls.append(f"close:{session_id}")

        return [
            prepare, bind, unbind, run, answer, load_memory, save_memory, hydrate_skills, sync_inputs, save_skills,
            retire, close,
        ], [get_session_token]


@asynccontextmanager
async def _stack(env: WorkflowEnvironment, fakes: Fakes) -> AsyncIterator[Client]:
    tool_activities, runner_activities = fakes.activities()
    async with (
        Worker(
            env.client,
            task_queue=TOOLS,
            workflows=[HermesSessionWorkflow],
            activities=tool_activities,
            max_heartbeat_throttle_interval=HEARTBEAT_THROTTLE,
        ),
        Worker(env.client, task_queue=RUNNER, workflows=[FakeConversation], activities=runner_activities),
    ):
        yield env.client


def _turn(parent: str, turn_id: str = "turn-1", **overrides: Any) -> dict[str, Any]:
    return asdict(
        HermesTurn(
            turn_id=turn_id,
            execution_id="exec-1",
            model="hermes-model",
            text=overrides.pop("text", "hello"),
            history=[{"role": "user", "content": "earlier"}],
            parent_workflow_id=parent,
            parent_task_queue=RUNNER,
            **overrides,
        )
    )


async def _hand_off(client: Client, parent: str, turn: dict[str, Any], *, idle: int = 1800) -> Any:
    return await client.start_workflow(
        HERMES_SESSION_WORKFLOW,
        asdict(HermesSessionInput(org_id="org-1", conversation_id="conv-1", idle_seconds=idle)),
        id="hermes-session-conv-1",
        task_queue=TOOLS,
        start_signal=TURN_SIGNAL,
        start_signal_args=[turn],
    )


async def _parent(client: Client, expected: int = 1) -> tuple[str, Any]:
    parent = f"conversation-{uuid.uuid4()}"
    handle = await client.start_workflow("FakeConversation", expected, id=parent, task_queue=RUNNER)
    return parent, handle


@pytest.mark.asyncio
async def test_a_turn_is_prepared_bound_run_and_unbound() -> None:
    fakes = Fakes()
    async with await WorkflowEnvironment.start_time_skipping() as env, _stack(env, fakes) as client:
        parent, handle = await _parent(client)
        await _hand_off(client, parent, _turn(parent))

        [result] = await handle.result()

    assert result == {"turn_id": "turn-1", "status": "completed", "output": "answer to hello"}
    # The memory goes in after binding and comes back, with the skills the
    # turn wrote, before unbinding.
    assert fakes.calls == [
        "prepare:runner-token:hermes-model",
        "bind:turn-1:exec-1",
        "load_memory",
        "hydrate_skills",
        "sync_inputs",
        "run:turn-1:hello:1",
        "save_memory:1",
        "save_skills",
        "unbind",
    ]


@pytest.mark.asyncio
async def test_an_agents_instructions_reach_the_run_and_a_plain_turn_sends_none() -> None:
    fakes = Fakes()
    async with await WorkflowEnvironment.start_time_skipping() as env, _stack(env, fakes) as client:
        parent, handle = await _parent(client, 2)
        await _hand_off(client, parent, _turn(parent, "turn-1", agent_instructions="You are the finance analyst."))
        await _hand_off(client, parent, _turn(parent, "turn-2"))

        await handle.result()

    assert fakes.instructions == ["You are the finance analyst.", ""]


@pytest.mark.asyncio
async def test_the_run_gets_the_runner_token_to_keep_the_details_of_its_calls() -> None:
    fakes = Fakes()
    async with await WorkflowEnvironment.start_time_skipping() as env, _stack(env, fakes) as client:
        parent, handle = await _parent(client, 2)
        await _hand_off(client, parent, _turn(parent, "turn-1", agent_instructions="You are the finance analyst."))
        await _hand_off(client, parent, _turn(parent, "turn-2"))

        await handle.result()

    # An agent's instructions stay where they were, and a plain turn sends none.
    assert fakes.instructions == ["You are the finance analyst.", ""]
    assert fakes.run_tokens == ["runner-token", "runner-token"]


@pytest.mark.asyncio
async def test_a_turn_whose_files_cannot_be_put_into_the_sandbox_does_not_run() -> None:
    fakes = Fakes()
    fakes.inputs_fail = True
    async with await WorkflowEnvironment.start_time_skipping() as env, _stack(env, fakes) as client:
        parent, handle = await _parent(client)
        await _hand_off(client, parent, _turn(parent))

        [result] = await handle.result()

    assert result["status"] == "failed" and result["error"] == "hermes_inputs_unavailable"
    assert not any(call.startswith("run") for call in fakes.calls)
    assert fakes.calls[-1] == "unbind"


@pytest.mark.asyncio
async def test_a_turn_whose_platform_skills_cannot_be_brought_up_to_date_does_not_run() -> None:
    fakes = Fakes()
    fakes.hydrate_fails = True
    async with await WorkflowEnvironment.start_time_skipping() as env, _stack(env, fakes) as client:
        parent, handle = await _parent(client)
        await _hand_off(client, parent, _turn(parent))

        [result] = await handle.result()

    assert result["status"] == "failed" and result["error"] == "hermes_skills_failed"
    assert not any(call.startswith("run") for call in fakes.calls)
    assert fakes.calls[-1] == "unbind"


@pytest.mark.asyncio
async def test_a_sandbox_gone_before_its_skills_are_hydrated_is_prepared_again_once() -> None:
    fakes = Fakes()
    fakes.hydrate_gone = True
    async with await WorkflowEnvironment.start_time_skipping() as env, _stack(env, fakes) as client:
        parent, handle = await _parent(client)
        await _hand_off(client, parent, _turn(parent))

        [result] = await handle.result()

    assert result["status"] == "completed"
    assert [call.split(":")[0] for call in fakes.calls] == [
        "prepare", "bind", "load_memory", "hydrate_skills", "prepare", "bind", "load_memory", "hydrate_skills",
        "sync_inputs", "run", "save_memory", "save_skills", "unbind",
    ]


@pytest.mark.asyncio
async def test_workflow_nodes_of_one_turn_run_one_after_another_under_their_own_keys() -> None:
    fakes = Fakes()
    async with await WorkflowEnvironment.start_time_skipping() as env, _stack(env, fakes) as client:
        parent, handle = await _parent(client, expected=2)
        node = {"workflow_run_id": "run-9", "workflow_phase": "node", "publish_progress": False}
        session = await _hand_off(
            client, parent, _turn(parent, run_key="node-a", workflow_node_key="research", text="a", **node)
        )
        await session.signal(
            TURN_SIGNAL, _turn(parent, run_key="node-b", workflow_node_key="writing", text="b", **node)
        )

        results = await handle.result()

    # Same chat turn, two node executions: neither is taken for a repeat of the other.
    assert [result["turn_id"] for result in results] == ["node-a", "node-b"]
    assert [call for call in fakes.calls if call.startswith(("bind", "run"))] == [
        "bind:turn-1:exec-1:run-9:node:research",
        "run:node-a:a:1",
        "bind:turn-1:exec-1:run-9:node:writing",
        "run:node-b:b:1",
    ]


@pytest.mark.asyncio
async def test_turns_run_one_after_another_in_one_session() -> None:
    fakes = Fakes()
    async with await WorkflowEnvironment.start_time_skipping() as env, _stack(env, fakes) as client:
        parent, handle = await _parent(client, expected=2)
        session = await _hand_off(client, parent, _turn(parent))
        await session.signal(TURN_SIGNAL, _turn(parent, "turn-2", text="again"))
        # A repeated hand-off of the same turn is not run twice.
        await session.signal(TURN_SIGNAL, _turn(parent, "turn-2", text="again"))

        results = await handle.result()

    assert [r["turn_id"] for r in results] == ["turn-1", "turn-2"]
    assert [call for call in fakes.calls if call.startswith("run")] == ["run:turn-1:hello:1", "run:turn-2:again:1"]


@pytest.mark.asyncio
async def test_a_cancelled_turn_stops_its_run_and_still_unbinds() -> None:
    fakes = Fakes()
    fakes.block_run = True
    async with await WorkflowEnvironment.start_time_skipping() as env, _stack(env, fakes) as client:
        parent, handle = await _parent(client)
        session = await _hand_off(client, parent, _turn(parent))
        for _ in range(100):
            if any(call.startswith("run") for call in fakes.calls):
                break
            await asyncio.sleep(0.05)
        await session.signal(CANCEL_SIGNAL, "turn-1")

        [result] = await handle.result()

    assert result == {"turn_id": "turn-1", "status": "cancelled"}
    assert fakes.run_cancelled
    assert fakes.calls[-1] == "unbind"


@pytest.mark.asyncio
async def test_a_sandbox_retired_before_the_run_is_prepared_again_once() -> None:
    fakes = Fakes()
    fakes.run_errors = ["hermes_sandbox_not_found"]
    async with await WorkflowEnvironment.start_time_skipping() as env, _stack(env, fakes) as client:
        parent, handle = await _parent(client)
        await _hand_off(client, parent, _turn(parent))

        [result] = await handle.result()

    assert result["status"] == "completed"
    assert [call.split(":")[0] for call in fakes.calls] == [
        # The replacement sandbox gets the user's files again.
        "prepare", "bind", "load_memory", "hydrate_skills", "sync_inputs", "run",
        "prepare", "bind", "load_memory", "hydrate_skills", "sync_inputs", "run",
        "save_memory", "save_skills", "unbind",
    ]


@pytest.mark.asyncio
async def test_a_failure_is_reported_with_its_code() -> None:
    fakes = Fakes()
    fakes.prepare_error = "hermes_capacity_exhausted"
    async with await WorkflowEnvironment.start_time_skipping() as env, _stack(env, fakes) as client:
        parent, handle = await _parent(client)
        await _hand_off(client, parent, _turn(parent))

        [result] = await handle.result()

    assert result == {"turn_id": "turn-1", "status": "failed", "error": "hermes_capacity_exhausted"}
    assert "unbind" not in fakes.calls


@pytest.mark.asyncio
async def test_an_idle_session_retires_its_sandbox_closes_and_ends() -> None:
    fakes = Fakes()
    async with await WorkflowEnvironment.start_time_skipping() as env, _stack(env, fakes) as client:
        parent, handle = await _parent(client)
        session = await _hand_off(client, parent, _turn(parent), idle=600)
        await handle.result()

        await env.sleep(timedelta(seconds=700))
        await session.result()

    assert fakes.calls[-2:] == [f"retire:{SESSION}", f"close:{SESSION}"]


@pytest.mark.asyncio
async def test_without_a_runner_to_ask_for_a_token_the_turn_fails_instead_of_hanging(monkeypatch) -> None:
    # The test server does not skip time while an activity task waits.
    monkeypatch.setattr(hermes_session_workflow, "_TOKEN_WAIT", timedelta(seconds=2))
    fakes = Fakes()
    tool_activities, _ = fakes.activities()
    async with await WorkflowEnvironment.start_time_skipping() as env:
        async with (
            Worker(
                env.client,
                task_queue=TOOLS,
                workflows=[HermesSessionWorkflow],
                activities=tool_activities,
                # Unsandboxed, so the shortened wait applies.
                workflow_runner=UnsandboxedWorkflowRunner(),
            ),
            # The conversation's workflow runs, but no worker serves its runner activities.
            Worker(env.client, task_queue="answers-only", workflows=[FakeConversation]),
        ):
            parent = f"conversation-{uuid.uuid4()}"
            handle = await env.client.start_workflow("FakeConversation", 1, id=parent, task_queue="answers-only")
            await _hand_off(env.client, parent, _turn(parent))

            [result] = await handle.result()

    assert result["status"] == "failed"
    assert fakes.calls == []


@pytest.mark.asyncio
async def test_a_turn_handed_off_again_after_its_answer_is_not_run_twice() -> None:
    fakes = Fakes()
    async with await WorkflowEnvironment.start_time_skipping() as env, _stack(env, fakes) as client:
        parent, handle = await _parent(client, expected=2)
        session = await _hand_off(client, parent, _turn(parent))
        for _ in range(200):
            if (await handle.query("answers")):
                break
            await asyncio.sleep(0.05)
        await session.signal(TURN_SIGNAL, _turn(parent))
        await session.signal(TURN_SIGNAL, _turn(parent, "turn-2"))

        results = await handle.result()

    assert [r["turn_id"] for r in results] == ["turn-1", "turn-2"]
    assert [call for call in fakes.calls if call.startswith("run")] == ["run:turn-1:hello:1", "run:turn-2:hello:1"]


@pytest.mark.asyncio
async def test_a_vanished_conversation_does_not_end_the_session() -> None:
    fakes = Fakes()
    async with await WorkflowEnvironment.start_time_skipping() as env, _stack(env, fakes) as client:
        session = await _hand_off(client, "conversation-gone", _turn("conversation-gone"))
        parent, handle = await _parent(client)
        await session.signal(TURN_SIGNAL, _turn(parent, "turn-2"))

        [result] = await handle.result()

    assert result["turn_id"] == "turn-2" and result["status"] == "completed"


@pytest.mark.asyncio
async def test_an_answer_reaches_the_running_turn_and_others_are_ignored() -> None:
    fakes = Fakes()
    fakes.block_run = True
    async with await WorkflowEnvironment.start_time_skipping() as env, _stack(env, fakes) as client:
        parent, handle = await _parent(client)
        session = await _hand_off(client, parent, _turn(parent))
        for _ in range(100):
            if any(call.startswith("run") for call in fakes.calls):
                break
            await asyncio.sleep(0.05)
        answer = {"run_id": "run_1", "prompt_id": "p1", "execution_generation": 1, "answer": "Rome"}
        await session.signal(ANSWER_SIGNAL, {**answer, "turn_id": "another-turn"})
        await session.signal(ANSWER_SIGNAL, {**answer, "turn_id": "turn-1"})

        [result] = await handle.result()

    assert result["status"] == "completed"
    assert fakes.answered == [(SESSION, "run_1", "p1", 1, "Rome")]


@pytest.mark.asyncio
async def test_a_long_run_keeps_a_runner_token_fresh_for_the_details_of_its_calls() -> None:
    from src.hermes_session_workflow import DETAILS_TOKEN_QUERY

    fakes = Fakes()
    fakes.rotating_tokens = True
    fakes.block_run = True
    async with await WorkflowEnvironment.start_time_skipping() as env, _stack(env, fakes) as client:
        parent, handle = await _parent(client)
        # A runner token lives 30 minutes and a run longer; here the token is replaced every second.
        session = await _hand_off(client, parent, _turn(parent, token_refresh_seconds=1))
        while not fakes.run_tokens:
            await asyncio.sleep(0.05)
        first = fakes.run_tokens[0]
        later = first
        for _ in range(200):
            later = await session.query(DETAILS_TOKEN_QUERY, result_type=str)
            if later != first:
                break
            await asyncio.sleep(0.1)
        fakes.block_run = False
        await handle.result()

    assert later.startswith("runner-token-") and later != first
