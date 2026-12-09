"""The details of a Hermes call, as tool-worker writes them: only for the conversation's active
turn, cleaned and bounded, one row per call, and cleared when an attempt starts again."""

import uuid
from typing import Any

from sqlalchemy import select

from src.models.turn_tool_detail import TurnToolDetail
from src.services.redaction import MAX_ARGUMENTS, MAX_OUTPUT


def _path(env: Any, call: str = "hermes-0123456789abcdef", turn: uuid.UUID | None = None) -> str:
    return f"/turns/{turn or env.turn_id}/tool-details/{call}"


async def _rows(env: Any) -> list[TurnToolDetail]:
    async with env.sessions() as db:
        return list((await db.scalars(select(TurnToolDetail).order_by(TurnToolDetail.call_id))).all())


async def test_a_call_is_stored_cleaned_and_bounded_for_the_sender(hermes_env) -> None:
    response = await hermes_env.internal(
        "PUT",
        _path(hermes_env),
        json={
            "tool": "hermes.terminal",
            "status": "completed",
            "durationMs": 1200,
            "arguments": "curl -H 'Authorization: " + "Bearer abc123SECRETtoken987' https://x.test",
            "output": "ok\n" + "y" * (MAX_OUTPUT + 500),
        },
    )
    assert response.status_code == 204, response.text
    [row] = await _rows(hermes_env)
    assert (row.org_id, row.turn_id, row.conversation_id, row.user_id) == (
        hermes_env.org_id, hermes_env.turn_id, hermes_env.conversation_id, hermes_env.user_id,
    )
    assert (row.tool, row.status, row.duration_ms) == ("hermes.terminal", "completed", 1200)
    assert "abc123SECRETtoken987" not in (row.arguments_text or "")
    assert "curl" in (row.arguments_text or "") and row.arguments_truncated is False
    assert len(row.output_text or "") == MAX_OUTPUT and row.output_truncated is True


async def test_a_second_write_for_the_call_replaces_the_first(hermes_env) -> None:
    await hermes_env.internal("PUT", _path(hermes_env), json={"tool": "hermes.terminal", "status": "running", "arguments": "ls"})
    await hermes_env.internal(
        "PUT", _path(hermes_env), json={"tool": "hermes.terminal", "status": "completed", "arguments": "ls", "output": "a b"}
    )
    [row] = await _rows(hermes_env)
    assert (row.status, row.output_text) == ("completed", "a b")


async def test_only_the_active_turn_of_the_token_s_conversation_takes_details(hermes_env) -> None:
    other = await hermes_env.internal("PUT", _path(hermes_env, turn=uuid.uuid4()), json={"tool": "hermes.files", "status": "completed"})
    assert other.status_code == 403 and other.json()["error"]["message"]["code"] == "hermes_turn_inactive"
    await hermes_env.finish_turn()
    done = await hermes_env.internal("PUT", _path(hermes_env), json={"tool": "hermes.files", "status": "completed"})
    assert done.status_code == 403
    assert await _rows(hermes_env) == []


async def test_the_body_cannot_name_a_person_a_turn_or_a_status_it_does_not_know(hermes_env) -> None:
    for body in (
        {"tool": "hermes.files", "status": "completed", "userId": str(uuid.uuid4())},
        {"tool": "hermes.files", "status": "completed", "orgId": str(uuid.uuid4())},
        {"tool": "hermes.files", "status": "weird"},
        {"tool": "", "status": "completed"},
        {"tool": "hermes.files", "status": "completed", "durationMs": -1},
    ):
        response = await hermes_env.internal("PUT", _path(hermes_env), json=body)
        assert response.status_code in (400, 422), body
    assert await _rows(hermes_env) == []


async def test_a_turn_keeps_at_most_fifty_calls_but_a_known_call_can_still_be_updated(hermes_env) -> None:
    for number in range(50):
        ok = await hermes_env.internal(
            "PUT", _path(hermes_env, call=f"call-{number}"), json={"tool": "hermes.files", "status": "completed"}
        )
        assert ok.status_code == 204
    refused = await hermes_env.internal("PUT", _path(hermes_env, call="call-50"), json={"tool": "hermes.files", "status": "completed"})
    assert refused.status_code == 409 and refused.json()["error"]["message"]["code"] == "hermes_details_limit"
    again = await hermes_env.internal(
        "PUT", _path(hermes_env, call="call-3"), json={"tool": "hermes.files", "status": "failed"}
    )
    assert again.status_code == 204
    assert len(await _rows(hermes_env)) == 50


async def test_a_new_attempt_clears_what_the_last_one_wrote(hermes_env) -> None:
    await hermes_env.internal("PUT", _path(hermes_env), json={"tool": "hermes.files", "status": "completed"})
    cleared = await hermes_env.internal("DELETE", f"/turns/{hermes_env.turn_id}/tool-details")
    assert cleared.status_code == 204
    assert await _rows(hermes_env) == []


async def test_arguments_that_are_too_long_are_cut_with_a_flag(hermes_env) -> None:
    await hermes_env.internal(
        "PUT", _path(hermes_env), json={"tool": "hermes.terminal", "status": "completed", "arguments": "z" * (MAX_ARGUMENTS * 3)}
    )
    [row] = await _rows(hermes_env)
    assert len(row.arguments_text or "") == MAX_ARGUMENTS and row.arguments_truncated is True


async def test_a_call_the_backend_runs_keeps_what_it_asked_for_the_turns_sender(hermes_env) -> None:
    from src.services import tool_details

    write = tool_details.ToolDetailWrite("web_read", "running", arguments="https://example.com/a?token=" + "abc123SECRET9")
    async with hermes_env.sessions() as db:
        await tool_details.note(db, hermes_env.org_id, hermes_env.conversation_id, hermes_env.turn_id, "call-1", write)
        done = tool_details.ToolDetailWrite("web_read", "completed", 40, arguments=write.arguments)
        await tool_details.note(db, hermes_env.org_id, hermes_env.conversation_id, hermes_env.turn_id, "call-1", done)
    [row] = await _rows(hermes_env)
    assert (row.call_id, row.tool, row.status, row.duration_ms, row.user_id) == (
        "call-1", "web_read", "completed", 40, hermes_env.user_id,
    )
    assert "abc123SECRET9" not in (row.arguments_text or "") and "example.com" in (row.arguments_text or "")
    assert row.output_text is None


async def test_a_card_that_cannot_be_kept_never_fails_the_call(hermes_env) -> None:
    from src.services import tool_details

    async with hermes_env.sessions() as db:
        for number in range(tool_details.MAX_CALLS + 3):
            await tool_details.note(
                db, hermes_env.org_id, hermes_env.conversation_id, hermes_env.turn_id, f"call-{number}",
                tool_details.ToolDetailWrite("web_search", "completed", arguments="q"),
            )
        # A turn nobody sent keeps nothing, and says nothing.
        await tool_details.note(
            db, hermes_env.org_id, hermes_env.conversation_id, uuid.uuid4(), "orphan",
            tool_details.ToolDetailWrite("web_search", "completed", arguments="q"),
        )
    assert len(await _rows(hermes_env)) == tool_details.MAX_CALLS
