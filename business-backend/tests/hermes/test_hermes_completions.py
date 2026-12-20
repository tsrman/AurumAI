"""Hermes native-tools completions: boundary, live gates, streaming and images."""

import base64
import json
import struct
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpx
import pytest
from httpx import ASGITransport

from src.core.capability_catalog import Capability
from src.core.config import settings
from src.services.hermes_session_token import hermes_session_token_service
from src.services.image_uploads import OMITTED_IMAGE_NOTE
from src.services.session_token import session_token_service

from tests.hermes.conftest import MODEL, scripted_stream

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "Search the web",
            "parameters": {"type": "object", "properties": {"q": {"type": "string"}}},
        },
    }
]
TOOL_CALL_CHUNKS = [
    json.dumps(
        {
            "choices": [
                {
                    "index": 0,
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": "call_1",
                                "type": "function",
                                "function": {"name": "web_search", "arguments": '{"q":'},
                            }
                        ]
                    },
                }
            ]
        }
    ),
    json.dumps(
        {
            "choices": [
                {
                    "index": 0,
                    "delta": {"tool_calls": [{"index": 0, "function": {"arguments": '"x"}'}}]},
                    "finish_reason": "tool_calls",
                }
            ]
        }
    ),
    json.dumps(
        {
            "choices": [],
            "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
        }
    ),
]


def _png(width: int = 2, height: int = 2) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + struct.pack(">II", width, height) + b"\x08\x02\x00\x00\x00"


def _image_part(data: bytes, mime: str = "image/png") -> dict[str, object]:
    encoded = base64.b64encode(data).decode()
    return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}"}}


async def _token(env, **correlation: object) -> str:  # noqa: ANN001
    return (await env.open_session(**correlation))["token"]


def _forged(env, session_id: str, **overrides: object) -> str:  # noqa: ANN001
    values: dict[str, object] = {
        "org_id": env.org_id,
        "user_id": env.user_id,
        "conversation_id": env.conversation_id,
        "generation": 1,
        "session_id": uuid.UUID(session_id),
        "token_version": 1,
        "expires_at": datetime.now(timezone.utc) + timedelta(hours=1),
        **overrides,
    }
    return hermes_session_token_service.issue(**values).token  # type: ignore[arg-type]


def _body(**overrides: object) -> dict[str, object]:
    return {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": "You are Hermes."},
            {"role": "user", "content": "Find x"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_0",
                        "type": "function",
                        "function": {"name": "web_search", "arguments": '{"q":"x"}'},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_0", "content": "results"},
        ],
        "tools": TOOLS,
        "tool_choice": "auto",
        "stream": True,
        "stream_options": {"include_usage": False},
        "user": "ignored-unknown-field",
        **overrides,
    }


async def _post(env, token: str | None, body: dict[str, object]) -> httpx.Response:  # noqa: ANN001
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx.AsyncClient(transport=ASGITransport(app=env.app), base_url="http://test") as client:
        return await client.post("/v1/hermes/chat/completions", json=body, headers=headers)


async def test_streams_native_tool_calls_unchanged_with_live_checks_and_quota(hermes_env) -> None:
    requests: list[dict[str, object]] = []
    with patch(
        "src.services.completion_stream.llm_client.stream_chat",
        side_effect=scripted_stream(TOOL_CALL_CHUNKS, requests),
    ):
        response = await _post(hermes_env, await _token(hermes_env), _body())

    assert response.status_code == 200
    data_lines = [line[6:] for line in response.text.splitlines() if line.startswith("data: ")]
    assert data_lines == [*TOOL_CALL_CHUNKS, "[DONE]"]
    [upstream] = requests
    assert upstream["tools"] == TOOLS
    assert upstream["tool_choice"] == "auto"
    assert upstream["stream"] is True
    assert upstream["stream_options"] == {"include_usage": True}
    assert "user" not in upstream
    assert upstream["messages"][2] == {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": "call_0",
                "type": "function",
                "function": {"name": "web_search", "arguments": '{"q":"x"}'},
            }
        ],
    }
    assert upstream["messages"][3] == {"role": "tool", "content": "results", "tool_call_id": "call_0"}
    [reservation] = hermes_env.quota.reservations
    assert reservation["conversation_id"] == hermes_env.conversation_id
    assert reservation["model"] == MODEL
    assert (
        reservation["workflow_run_id"],
        reservation["workflow_phase"],
        reservation["workflow_node_key"],
    ) == (None, None, None)
    assert hermes_env.quota.completed == [(reservation["request_id"], 11, 7, 18)]
    [(org, model, _)] = hermes_env.granted_models
    assert (org, model) == (str(hermes_env.org_id), MODEL)


async def test_workflow_correlation_in_the_body_is_never_billed(hermes_env) -> None:
    requests: list[dict[str, object]] = []
    body = _body(workflow_run_id="00000000-0000-0000-0000-000000000001", workflow_phase="node")
    with patch(
        "src.services.completion_stream.llm_client.stream_chat",
        side_effect=scripted_stream(TOOL_CALL_CHUNKS, requests),
    ):
        response = await _post(hermes_env, await _token(hermes_env), body)

    assert response.status_code == 200
    assert hermes_env.quota.reservations[0]["workflow_run_id"] is None
    assert "workflow_run_id" not in requests[0]


@pytest.mark.parametrize(
    ("phase", "node_key"), [("node", "research"), ("supervisor_synthesize", None)]
)
async def test_calls_are_billed_to_the_bound_workflow_correlation(
    hermes_env, phase: str, node_key: str | None
) -> None:
    run_id = await hermes_env.add_workflow_run()
    correlation = {"workflowRunId": str(run_id), "workflowPhase": phase}
    if node_key is not None:
        correlation["workflowNodeKey"] = node_key
    requests: list[dict[str, object]] = []
    with patch(
        "src.services.completion_stream.llm_client.stream_chat",
        side_effect=scripted_stream(TOOL_CALL_CHUNKS, requests),
    ):
        response = await _post(hermes_env, await _token(hermes_env, **correlation), _body())

    assert response.status_code == 200
    [reservation] = hermes_env.quota.reservations
    assert reservation["workflow_run_id"] == run_id
    assert reservation["workflow_phase"] == phase
    assert reservation["workflow_node_key"] == node_key


async def test_route_is_absent_while_the_operator_switch_is_off(hermes_env, monkeypatch) -> None:
    token = await _token(hermes_env)
    monkeypatch.setattr(settings, "HERMES_ENABLED", False)

    response = await _post(hermes_env, token, _body())

    assert response.status_code == 404


@pytest.mark.parametrize("kind", ["missing", "runner", "garbage"])
async def test_only_hermes_session_tokens_are_accepted(hermes_env, kind: str) -> None:
    token = {
        "missing": None,
        "runner": session_token_service.issue(
            str(hermes_env.conversation_id), str(hermes_env.user_id), str(hermes_env.org_id)
        ),
        "garbage": "not-a-token",
    }[kind]

    response = await _post(hermes_env, token, _body())

    assert response.status_code == 401


async def test_expired_token_is_rejected(hermes_env) -> None:
    opened = await hermes_env.open_session()
    token = _forged(
        hermes_env, opened["sessionId"], expires_at=datetime.now(timezone.utc) - timedelta(seconds=5)
    )

    response = await _post(hermes_env, token, _body())

    assert response.status_code == 401
    assert "expired" in response.text


async def test_expired_session_revokes_its_tokens(hermes_env) -> None:
    opened = await hermes_env.open_session()
    await hermes_env.expire_session(opened["sessionId"])

    response = await _post(hermes_env, opened["token"], _body())

    assert response.status_code == 403
    assert "hermes_session_revoked" in response.text


async def test_closing_revokes_and_reopening_rotates_tokens(hermes_env) -> None:
    first = await hermes_env.open_session()
    second = await hermes_env.open_session()
    rotated = await _post(hermes_env, first["token"], _body())
    closed = await hermes_env.internal("POST", f"/sessions/{second['sessionId']}/close")
    after_close = await _post(hermes_env, second["token"], _body())

    assert second["sessionId"] == first["sessionId"]
    assert rotated.status_code == 403 and "hermes_session_revoked" in rotated.text
    assert closed.status_code == 204
    assert after_close.status_code == 403 and "hermes_session_revoked" in after_close.text
    assert hermes_env.quota.reservations == []


async def test_a_forged_session_id_is_rejected(hermes_env) -> None:
    await hermes_env.open_session()

    response = await _post(hermes_env, _forged(hermes_env, str(uuid.uuid4())), _body())

    assert response.status_code == 403
    assert "hermes_session_revoked" in response.text


@pytest.mark.parametrize("capability", [Capability.AGENTS_HERMES, Capability.CHAT_SEND])
async def test_live_capability_revocation_denies_the_next_call(hermes_env, capability) -> None:
    token = await _token(hermes_env)
    await hermes_env.revoke(capability)

    response = await _post(hermes_env, token, _body())

    assert response.status_code == 403
    assert "hermes_access_denied" in response.text
    assert hermes_env.quota.reservations == []


async def test_token_is_useless_between_turns(hermes_env) -> None:
    opened = await hermes_env.open_session()
    unbound = await hermes_env.internal("DELETE", f"/sessions/{opened['sessionId']}/turn")
    between = await _post(hermes_env, opened["token"], _body())

    assert unbound.status_code == 204
    assert between.status_code == 403 and "hermes_turn_inactive" in between.text


async def test_token_stops_when_the_bound_turn_ends(hermes_env) -> None:
    token = await _token(hermes_env)
    await hermes_env.finish_turn()

    response = await _post(hermes_env, token, _body())

    assert response.status_code == 403
    assert "hermes_turn_inactive" in response.text
    assert hermes_env.quota.reservations == []


async def test_stale_conversation_generation_is_fenced(hermes_env) -> None:
    opened = await hermes_env.open_session()

    response = await _post(hermes_env, _forged(hermes_env, opened["sessionId"], generation=2), _body())

    assert response.status_code in (404, 409)
    assert hermes_env.quota.reservations == []


@pytest.mark.parametrize(
    "message",
    [
        {"role": "tool", "content": "orphan result"},
        {"role": "user", "content": None},
        {
            "role": "user",
            "content": "x",
            "tool_calls": [
                {"id": "c", "type": "function", "function": {"name": "web_search", "arguments": "{}"}}
            ],
        },
        {"role": "assistant", "content": [_image_part(_png())]},
        {
            "role": "user",
            "content": [{"type": "image_url", "image_url": {"url": "https://attacker.example/a.png"}}],
        },
    ],
)
async def test_malformed_or_unsafe_messages_are_rejected(hermes_env, message) -> None:
    response = await _post(hermes_env, await _token(hermes_env), _body(messages=[message]))

    assert response.status_code == 400
    assert hermes_env.quota.reservations == []


async def test_tools_are_bounded_and_unique(hermes_env, monkeypatch) -> None:
    monkeypatch.setattr(settings, "HERMES_MAX_TOOLS", 1)
    two = [TOOLS[0], {**TOOLS[0], "function": {**TOOLS[0]["function"], "name": "other"}}]

    too_many = await _post(hermes_env, await _token(hermes_env), _body(tools=two))
    duplicate = await _post(hermes_env, await _token(hermes_env), _body(tools=[TOOLS[0], TOOLS[0]]))

    assert too_many.status_code == 400
    assert duplicate.status_code == 400


async def test_invalid_image_bytes_are_rejected(hermes_env) -> None:
    body = _body(messages=[{"role": "user", "content": [_image_part(b"not an image")]}])

    response = await _post(hermes_env, await _token(hermes_env), body)

    assert response.status_code == 422
    assert "hermes_invalid_image" in response.text


async def test_image_declared_with_another_type_is_rejected(hermes_env) -> None:
    body = _body(messages=[{"role": "user", "content": [_image_part(_png(), "image/webp")]}])

    response = await _post(hermes_env, await _token(hermes_env), body)

    assert response.status_code == 422


@pytest.mark.parametrize("vision", [False, True])
async def test_images_reach_only_vision_models_and_only_the_newest(
    hermes_env, monkeypatch, vision: bool
) -> None:
    async def vision_enabled(session, org_id, model):  # noqa: ANN001, ANN202
        return vision

    monkeypatch.setattr("src.routers.hermes.vision_enabled", vision_enabled)
    monkeypatch.setattr("src.services.hermes_completions.MAX_VISION_IMAGES_PER_REQUEST", 1)
    older, newer = _image_part(_png(1, 1)), _image_part(_png(3, 3))
    body = _body(
        messages=[
            {"role": "user", "content": [{"type": "text", "text": "first"}, older]},
            {"role": "user", "content": [newer]},
        ]
    )
    requests: list[dict[str, object]] = []
    with patch(
        "src.services.completion_stream.llm_client.stream_chat",
        side_effect=scripted_stream(TOOL_CALL_CHUNKS, requests),
    ):
        response = await _post(hermes_env, await _token(hermes_env), body)

    assert response.status_code == 200
    first, second = requests[0]["messages"]
    note = {"type": "text", "text": OMITTED_IMAGE_NOTE}
    assert first["content"] == [{"type": "text", "text": "first"}, note]
    assert second["content"] == ([newer] if vision else [note])


async def test_replayed_assistant_extras_are_dropped_not_rejected(hermes_env) -> None:
    body = _body(
        messages=[
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "hello", "refusal": None, "reasoning_content": "hidden"},
            {"role": "user", "content": "again"},
        ]
    )
    requests: list[dict[str, object]] = []
    with patch(
        "src.services.completion_stream.llm_client.stream_chat",
        side_effect=scripted_stream(TOOL_CALL_CHUNKS, requests),
    ):
        response = await _post(hermes_env, await _token(hermes_env), body)

    assert response.status_code == 200
    assert requests[0]["messages"][1] == {"role": "assistant", "content": "hello"}


async def test_an_unstreamed_request_gets_one_json_completion(hermes_env) -> None:
    requests: list[dict[str, object]] = []
    body = _body()
    del body["stream"]
    with patch(
        "src.services.completion_stream.llm_client.stream_chat",
        side_effect=scripted_stream(TOOL_CALL_CHUNKS, requests),
    ):
        response = await _post(hermes_env, await _token(hermes_env), body)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    completion = response.json()
    assert completion["object"] == "chat.completion"
    [choice] = completion["choices"]
    assert choice["finish_reason"] == "tool_calls"
    assert choice["message"] == {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {"id": "call_1", "type": "function", "function": {"name": "web_search", "arguments": '{"q":"x"}'}}
        ],
    }
    assert completion["usage"]["total_tokens"] == 18
    assert requests[0]["stream"] is True
    [reservation] = hermes_env.quota.reservations
    assert hermes_env.quota.completed == [(reservation["request_id"], 11, 7, 18)]


async def test_an_unstreamed_request_reports_upstream_failure(hermes_env) -> None:
    async def failing(request, *, org_id=None, on_accepted=None):  # noqa: ANN001, ANN202
        response = httpx.Response(500, request=httpx.Request("POST", "http://gateway/v1/chat/completions"), text="boom")
        raise httpx.HTTPStatusError("gateway failed", request=response.request, response=response)
        yield ""  # pragma: no cover

    body = _body()
    del body["stream"]
    with patch("src.services.completion_stream.llm_client.stream_chat", side_effect=failing):
        response = await _post(hermes_env, await _token(hermes_env), body)

    assert response.status_code == 502
    assert response.json()["error"]["message"] == "upstream_error 500"
    assert hermes_env.quota.cancelled == [hermes_env.quota.reservations[0]["request_id"]]


async def test_an_upstream_failure_reaches_the_sandbox_as_status_and_type_only(hermes_env) -> None:
    async def refused(request, *, org_id=None, on_accepted=None):  # noqa: ANN001, ANN202
        response = httpx.Response(
            402,
            request=httpx.Request("POST", "https://provider.example/v1/chat/completions"),
            json={"error": {"message": "free quota at https://provider.example is gone", "type": "free_request_quota_exhausted"}},
        )
        raise httpx.HTTPStatusError("Client error '402' for url 'https://provider.example'", request=response.request, response=response)
        yield ""  # pragma: no cover

    with patch("src.services.completion_stream.llm_client.stream_chat", side_effect=refused):
        response = await _post(hermes_env, await _token(hermes_env), _body())

    [error] = [json.loads(line[6:])["error"] for line in response.text.splitlines() if line.startswith("data: {")]
    assert error == {"message": "upstream_error 402 free_request_quota_exhausted", "type": "upstream_error"}
    assert "provider.example" not in response.text
