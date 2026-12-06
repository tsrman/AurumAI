"""A turn's activities run only on the runner of the turn's sender."""

from datetime import timedelta

import pytest
from temporalio import activity
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from src.actor_binding import ActorBinding
from src.config import settings
from src.workflows.conversation import ConversationInput, ConversationWorkflow
from src.workflows.evaluator import EvaluationWorkflow
from tests.test_conversation_tool_loop import (
    _make_get_session_token,
    _make_list_available_skills,
    _make_publish_event,
    mock_get_conversation_temperature,
    mock_load_conversation_state,
    mock_record_langfuse_score,
    mock_record_message_score,
)


def _recorders():  # noqa: ANN202
    stored: list[tuple[str, str | None]] = []
    failed: list[str] = []
    asked: list[str] = []

    @activity.defn(name="llm_call")
    async def llm_call(
        request: dict,
        turn_id: str | None = None,
        publish_events: bool = True,
        hide_tool_call_tag: bool = False,
    ) -> str:
        asked.append(str(turn_id))
        return "an answer"

    @activity.defn(name="persist_assistant_message")
    async def persist_assistant_message(
        content: str,
        model: str | None = None,
        turn_id: str | None = None,
        tool_calls: list | None = None,
        tool_results: dict | None = None,
    ) -> None:
        stored.append((content, turn_id))

    @activity.defn(name="fail_interaction_turn")
    async def fail_interaction_turn(turn_id: str, reason: str | None = None) -> None:
        failed.append(turn_id)

    return llm_call, persist_assistant_message, fail_interaction_turn, stored, failed, asked


async def _run(messages: list[dict], runner_user: str, monkeypatch: pytest.MonkeyPatch):  # noqa: ANN202
    monkeypatch.setattr(settings, "user_id", runner_user)
    monkeypatch.setattr("src.workflows.conversation.settings.evaluator_enabled", False)
    monkeypatch.setattr("src.workflows.activities.get_langfuse", lambda: None)
    llm_call, persist, fail, stored, failed, asked = _recorders()
    publish, events = _make_publish_event()
    async with await WorkflowEnvironment.start_time_skipping() as env:
        async with Worker(
            env.client,
            task_queue="test-tq",
            interceptors=[ActorBinding()],
            workflows=[ConversationWorkflow, EvaluationWorkflow],
            activities=[
                llm_call, persist, fail, publish,
                mock_load_conversation_state, _make_list_available_skills([]), _make_get_session_token(None),
                mock_get_conversation_temperature, mock_record_langfuse_score, mock_record_message_score,
            ],
        ):
            handle = await env.client.start_workflow(
                ConversationWorkflow.run,
                ConversationInput(conversation_id="conv-actor"),
                id="conversation-conv-actor",
                task_queue="test-tq",
            )
            for message in messages:
                await handle.signal(ConversationWorkflow.user_message, message)
            await env.sleep(timedelta(seconds=settings.idle_ttl_seconds + 10))
            await handle.result()
    return stored, failed, asked, events


def _turn(turn_id: str, actor: str | None) -> dict:
    message = {"role": "user", "content": "hi", "turn_id": turn_id, "model": "m"}
    if actor is not None:
        message["actor_id"] = actor
    return message


@pytest.mark.asyncio
async def test_a_turn_runs_on_the_runner_of_its_sender(monkeypatch):
    stored, failed, _, _ = await _run([_turn("t1", "alice")], "alice", monkeypatch)

    assert stored == [("an answer", "t1")] and failed == []


@pytest.mark.asyncio
async def test_a_turn_of_another_sender_is_refused_and_the_next_one_still_runs(monkeypatch):
    stored, failed, asked, events = await _run(
        [_turn("t1", "alice"), _turn("t2", "bob")], "bob", monkeypatch
    )

    # Nothing of alice's turn ran, even the closing of it; bob's ran in full.
    assert stored == [("an answer", "t2")]
    assert "t1" not in asked and failed == []
    assert [e for e in events if e[1].get("turn_id") == "t2" and e[0] == "done"]


@pytest.mark.asyncio
async def test_a_turn_without_a_sender_is_not_checked(monkeypatch):
    stored, _, _, _ = await _run([_turn("t1", None)], "anyone", monkeypatch)

    assert stored == [("an answer", "t1")]


@pytest.mark.asyncio
async def test_the_judge_of_a_turn_is_refused_on_the_runner_that_replaced_its_own(monkeypatch):
    monkeypatch.setattr("src.workflows.conversation.settings.evaluator_enabled", True)
    monkeypatch.setattr(settings, "user_id", "alice")
    monkeypatch.setattr("src.workflows.activities.get_langfuse", lambda: None)
    llm_call, persist, fail, stored, failed, asked = _recorders()

    @activity.defn(name="get_evaluator_config")
    async def get_evaluator_config() -> dict:
        # The runner is replaced just before the judge is called.
        settings.user_id = "bob"
        return {"enabled": True, "model": "judge"}

    publish, _ = _make_publish_event()
    async with await WorkflowEnvironment.start_time_skipping() as env:
        async with Worker(
            env.client,
            task_queue="test-tq",
            interceptors=[ActorBinding()],
            workflows=[ConversationWorkflow, EvaluationWorkflow],
            activities=[
                llm_call, persist, fail, publish, get_evaluator_config,
                mock_load_conversation_state, _make_list_available_skills([]), _make_get_session_token(None),
                mock_get_conversation_temperature, mock_record_langfuse_score, mock_record_message_score,
            ],
        ):
            handle = await env.client.start_workflow(
                ConversationWorkflow.run,
                ConversationInput(conversation_id="conv-actor"),
                id="conversation-conv-actor",
                task_queue="test-tq",
            )
            await handle.signal(ConversationWorkflow.user_message, _turn("t1", "alice"))
            await env.sleep(timedelta(seconds=settings.idle_ttl_seconds + 10))
            await handle.result()

    assert stored == [("an answer", "t1")]
    # The turn's own model call, and no call of the judge's.
    assert asked == ["t1"]
