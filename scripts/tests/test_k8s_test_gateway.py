from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import sys
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest.mock import patch

MCP_SKILL_ID = "11111111-1111-4111-8111-111111111111"
CODE_SKILL_ID = "22222222-2222-4222-8222-222222222222"
FETCH_SKILL_ID = "33333333-3333-4333-8333-333333333333"
GREET_SKILL_ID = "44444444-4444-4444-8444-444444444444"
FETCH_FIXTURE_TITLE = "Kubernetes MCP Fetch Fixture"
FETCH_FINAL_MARKER = f"FETCH FIXTURE VERIFIED: {FETCH_FIXTURE_TITLE}"


def _load_gateway() -> ModuleType:
    path = Path(__file__).parents[1] / "k8s-test-gateway.py"
    spec = importlib.util.spec_from_file_location("k8s_test_gateway", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_owned_web_fault_marker_calls_exact_upstream_case():
    gateway = _load_gateway()
    case = "11111111-1111-4111-8111-111111111111"
    result = gateway._web_response([gateway.Message(role="user", content=f"WEB_E2E_FAULT:{case}")])
    assert result is not None
    payload = json.loads(result.removeprefix("<tool_call>").removesuffix("</tool_call>"))
    assert payload == {"tool": "web_read", "args": {"url": gateway.WEB_FIXTURE_ORIGIN + f"/fault/{case}"}}
    assert gateway._web_response([gateway.Message(role="user", content="WEB_E2E_FAULT:../control")]) is None


def test_question_options_are_consumed_into_final():
    gateway = _load_gateway()
    messages = [gateway.Message(role="user", content="ASK_OPTION")]
    result = gateway._question_marker_response(messages)
    assert result is not None
    payload = json.loads(result.removeprefix("<tool_call>").removesuffix("</tool_call>"))
    assert payload["args"]["options"] == [{"id": "kazan", "label": "Kazan"}, {"id": "tomsk", "label": "Tomsk"}]
    messages.append(gateway.Message(role="user", content=gateway._ASK_RESULT_PREFIX + json.dumps({"tool": "ask_user", "output": {"optionId": "tomsk"}})))
    assert gateway._question_marker_response(messages) == "OPTION CONFIRMED: tomsk"


def test_question_answer_accepts_agent_raw_and_preserves_ordinary_wrapper() -> None:
    gateway = _load_gateway()
    assert gateway._question_answer(
        gateway._ASK_RESULT_PREFIX + json.dumps({"text": "IANA", "optionId": None})
    ) == "IANA"
    assert gateway._question_answer(
        gateway._ASK_RESULT_PREFIX + json.dumps({
            "tool": "ask_user", "output": {"optionId": "tomsk"},
        })
    ) == "tomsk"
    assert gateway._question_answer(
        gateway._ASK_RESULT_PREFIX + json.dumps({"text": "IANA", "unexpected": True})
    ) is None


def test_mixed_web_turn_waits_for_answer_then_searches():
    gateway = _load_gateway()
    messages = [gateway.Message(role="user", content="WEB_E2E_MIXED")]
    first = gateway._web_response(messages)
    assert first is not None and '"ask_user"' in first
    messages.append(gateway.Message(role="user", content=gateway._ASK_RESULT_PREFIX + json.dumps({"tool": "ask_user", "output": {"text": "IANA"}})))
    result = gateway._web_response(messages)
    assert result is not None
    assert json.loads(result.removeprefix("<tool_call>").removesuffix("</tool_call>")) == {
        "tool": "web_search", "args": {"query": "IANA reserved domains"}}


def _tool_result(tool: str, *, source: str | None = None, error: str | None = None) -> str:
    payload: dict[str, Any] = {
        "kind": "untrusted_web_data",
        "tool": tool,
        "source_ids": [source] if source else [],
        "text": json.dumps(
            {"error": error}
            if error
            else (
                {"results": [{"url": "http://93.184.216.2/page"}]}
                if tool == "web_search"
                else {"sourceId": source, "text": "fixture"}
            )
        ),
    }
    return f"Tool result for {tool}: {json.dumps(payload)}"


def test_multi_agent_question_node_waits_then_uses_web_while_sibling_finishes() -> None:
    gateway = _load_gateway()
    initial = gateway.Message(role="user", content=(
        "Goal: User request: research\n\nNode instruction:\n"
        "MULTI_AGENT_NODE:alpha\nMULTI_AGENT_WEB:question"
    ))
    alpha = [initial]
    first = gateway._multi_agent_response(alpha)
    assert first is not None and '"ask_user"' in first

    wrong_answer = [
        initial,
        gateway.Message(role="user", content=gateway._ASK_RESULT_PREFIX + json.dumps({
            "text": "different topic", "optionId": None,
        })),
    ]
    rejected = gateway._multi_agent_response(wrong_answer)
    assert rejected == "MULTI_AGENT_WEB_CHILD:alpha ANSWER:REJECTED"
    assert "<tool_call>" not in rejected

    alpha.append(gateway.Message(role="user", content=gateway._ASK_RESULT_PREFIX + json.dumps({
        "text": "IANA", "optionId": None,
    })))
    search = gateway._multi_agent_response(alpha)
    assert search is not None
    assert json.loads(search.removeprefix("<tool_call>").removesuffix("</tool_call>")) == {
        "tool": "web_search", "args": {"query": "IANA reserved domains"},
    }

    search_source = "11111111-1111-4111-8111-111111111111"
    read_source = "22222222-2222-4222-8222-222222222222"
    alpha.append(gateway.Message(role="user", content=_tool_result("web_search", source=search_source)))
    read = gateway._multi_agent_response(alpha)
    assert read is not None
    assert json.loads(read.removeprefix("<tool_call>").removesuffix("</tool_call>"))["tool"] == "web_read"
    alpha.append(gateway.Message(role="user", content=_tool_result("web_read", source=read_source)))
    assert gateway._multi_agent_response(alpha) == (
        "MULTI_AGENT_WEB_CHILD:alpha ANSWER:IANA"
        f" [source:{search_source}] [source:{read_source}]"
    )

    beta = [gateway.Message(role="user", content=(
        "Goal: User request: research\n\nNode instruction:\n"
        "MULTI_AGENT_NODE:beta\nMULTI_AGENT_WEB:sibling"
    ))]
    assert '"web_search"' in (gateway._multi_agent_response(beta) or "")


def test_multi_agent_shared_budget_requests_six_plus_five_searches() -> None:
    gateway = _load_gateway()
    for node, count in (("alpha", 6), ("beta", 5)):
        messages = [gateway.Message(role="user", content=(
            f"Goal: Node instruction:\nMULTI_AGENT_NODE:{node}\n"
            f"MULTI_AGENT_WEB:budget-{count}"
        ))]
        response = gateway._multi_agent_response(messages)
        assert response is not None
        assert response.count('"tool":"web_search"') == count

    messages.append(gateway.Message(role="user", content=_tool_result("web_search", error="web_limit")))
    assert gateway._multi_agent_response(messages) == "MULTI_AGENT_BUDGET_CHILD:beta:web_limit"


def test_multi_agent_loop_context_requires_only_previous_iteration() -> None:
    gateway = _load_gateway()
    first_draft = [gateway.Message(
        role="user",
        content="Goal: Node instruction:\nMULTI_AGENT_LOOP_CONTEXT:draft\nContext: {}",
    )]
    assert gateway._multi_agent_response(first_draft) == "draft-v1"

    second_draft = [gateway.Message(
        role="user",
        content=(
            "Goal: Node instruction:\nMULTI_AGENT_LOOP_CONTEXT:draft\nContext: "
            "{'previous_iteration': {'iteration': 1, 'node_results': ["
            "{'node_key': 'draft', 'output': 'draft-v1'}, "
            "{'node_key': 'review', 'output': 'review-v1'}]}}"
        ),
    )]
    assert gateway._multi_agent_response(second_draft) == "draft-v2-from-draft-v1"

    synthesis = [gateway.Message(
        role="user",
        content=(
            "Synthesize the final answer to the original user request "
            "draft-v2-from-draft-v1 review-v2"
        ),
    )]
    assert gateway._multi_agent_response(synthesis) == (
        "MULTI_AGENT_LOOP_CONTEXT_FINAL:draft-v2-from-draft-v1"
    )


def test_multi_agent_shared_question_budget_requests_six_plus_five_and_handles_limit() -> None:
    gateway = _load_gateway()
    alpha = [gateway.Message(role="user", content=(
        "Goal: Node instruction:\nMULTI_AGENT_NODE:alpha\n"
        "MULTI_AGENT_QUESTIONS:6"
    ))]
    for index in range(5):
        response = gateway._multi_agent_response(alpha)
        assert response is not None and '"tool":"ask_user"' in response
        assert f"Question {index + 1} for alpha?" in response
        alpha.append(gateway.Message(
            role="user",
            content=gateway._ASK_RESULT_PREFIX + json.dumps({
                "text": f"alpha-{index + 1}", "optionId": None,
            }),
        ))
    sixth = gateway._multi_agent_response(alpha)
    assert sixth is not None and "Question 6 for alpha?" in sixth
    alpha.append(gateway.Message(
        role="user", content="Tool result for ask_user: user_input_limit"
    ))
    assert gateway._multi_agent_response(alpha) == (
        "MULTI_AGENT_QUESTION_BUDGET_CHILD:alpha:user_input_limit"
    )

    beta = [gateway.Message(role="user", content=(
        "Goal: Node instruction:\nMULTI_AGENT_NODE:beta\n"
        "MULTI_AGENT_QUESTIONS:5"
    ))]
    for index in range(5):
        response = gateway._multi_agent_response(beta)
        assert response is not None and f"Question {index + 1} for beta?" in response
        beta.append(gateway.Message(
            role="user",
            content=gateway._ASK_RESULT_PREFIX + json.dumps({
                "text": f"beta-{index + 1}", "optionId": None,
            }),
        ))
    assert gateway._multi_agent_response(beta) == "MULTI_AGENT_QUESTION_BUDGET_CHILD:beta:ok"


def test_multi_agent_question_budget_synthesis_reports_the_shared_limit() -> None:
    gateway = _load_gateway()
    messages = [gateway.Message(role="user", content=(
        "Goal: Synthesize the final answer to the original user request.\n"
        "Context: {'node_outputs': ["
        "{'output': 'MULTI_AGENT_QUESTION_BUDGET_CHILD:alpha:user_input_limit'}, "
        "{'output': 'MULTI_AGENT_QUESTION_BUDGET_CHILD:beta:ok'}]}"
    ))]
    assert gateway._multi_agent_response(messages) == (
        "MULTI_AGENT_QUESTION_BUDGET_FINAL:user_input_limit"
    )


def test_multi_agent_synthesis_cites_only_child_sources() -> None:
    gateway = _load_gateway()
    first = "11111111-1111-4111-8111-111111111111"
    second = "22222222-2222-4222-8222-222222222222"
    messages = [gateway.Message(role="user", content=(
        "Goal: Synthesize the final answer to the original user request.\n"
        "Context: {'node_outputs': ["
        f"{{'output': 'MULTI_AGENT_WEB_CHILD:alpha ANSWER:IANA [source:{first}]', 'source_ids': ['{first}']}}, "
        f"{{'output': 'MULTI_AGENT_WEB_CHILD:beta [source:{second}]', 'source_ids': ['{second}']}}]}}"
    ))]
    assert gateway._multi_agent_response(messages) == (
        f"MULTI_AGENT_WEB_FINAL:alpha,beta ANSWER:IANA [source:{first}] [source:{second}]"
    )


def test_multi_agent_revoke_marker_targets_exact_held_upstream_case() -> None:
    gateway = _load_gateway()
    case = "33333333-3333-4333-8333-333333333333"
    messages = [gateway.Message(role="user", content=(
        "Goal: Node instruction:\nMULTI_AGENT_NODE:beta\n"
        f"MULTI_AGENT_WEB:revoke:{case}"
    ))]
    response = gateway._multi_agent_response(messages)
    assert response is not None
    payload = json.loads(response.removeprefix("<tool_call>").removesuffix("</tool_call>"))
    assert payload == {"tool": "web_read", "args": {
        "url": gateway.WEB_FIXTURE_ORIGIN + f"/fault/{case}",
    }}
    messages.append(gateway.Message(role="user", content=_tool_result("web_read", error="web_access_denied")))
    assert gateway._multi_agent_response(messages) == "MULTI_AGENT_REVOKE_CHILD:beta:web_access_denied"


def test_branching_node_failure_is_http_failure_not_successful_assistant_text():
    gateway = _load_gateway()
    messages = [{"role": "user", "content": "Node instructions:\nMULTI_AGENT_FAIL:alpha\nMULTI_AGENT_NODE:alpha"}]
    status, _, body = _request(gateway.app, "POST", "/v1/chat/completions", {"messages": messages})
    assert status == 400
    assert json.loads(body) == {"detail": "Deterministic node failure"}
    for content in ("MULTI_AGENT_NODE:beta", "Discuss MULTI_AGENT_FAIL:alpha", "Synthesize the final answer to the original user request\nMULTI_AGENT_FAIL:alpha"):
        status, _, _ = _request(gateway.app, "POST", "/v1/chat/completions", {"messages": [{"role": "user", "content": content}]})
        assert status == 200


def _request(
    app: Any,
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    async def invoke() -> tuple[int, dict[str, str], bytes]:
        body = json.dumps(payload).encode() if payload is not None else b""
        request_sent = False
        response_complete = asyncio.Event()
        sent: list[dict[str, Any]] = []

        async def receive() -> dict[str, Any]:
            nonlocal request_sent
            if not request_sent:
                request_sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            await response_complete.wait()
            return {"type": "http.disconnect"}

        async def send(message: dict[str, Any]) -> None:
            sent.append(message)
            if message["type"] == "http.response.body" and not message.get(
                "more_body", False
            ):
                response_complete.set()

        await app(
            {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": method,
                "scheme": "http",
                "path": path,
                "raw_path": path.encode(),
                "query_string": b"",
                "headers": [(b"content-type", b"application/json")],
                "client": ("test", 1234),
                "server": ("test", 80),
            },
            receive,
            send,
        )
        start = next(item for item in sent if item["type"] == "http.response.start")
        headers = {
            key.decode().lower(): value.decode()
            for key, value in start.get("headers", [])
        }
        response_body = b"".join(
            item.get("body", b"")
            for item in sent
            if item["type"] == "http.response.body"
        )
        return int(start["status"]), headers, response_body

    return asyncio.run(invoke())


def _completion(
    app: Any, messages: list[dict[str, str]]
) -> tuple[str, list[dict[str, Any]]]:
    status, headers, body = _request(
        app,
        "POST",
        "/v1/chat/completions",
        {"model": "k8s-test", "messages": messages, "stream": True},
    )
    assert status == 200
    assert headers["content-type"].startswith("text/event-stream")

    frames = [frame for frame in body.decode().split("\n\n") if frame]
    assert frames[-1] == "data: [DONE]"
    chunks = [json.loads(frame.removeprefix("data: ")) for frame in frames[:-1]]
    assert chunks
    assert all(frame.startswith("data: ") for frame in frames)
    assert all(chunk["object"] == "chat.completion.chunk" for chunk in chunks)
    assert all(len(chunk["choices"]) == 1 for chunk in chunks)
    assert chunks[-1]["choices"][0]["finish_reason"] == "stop"
    content = "".join(
        chunk["choices"][0].get("delta", {}).get("content", "") for chunk in chunks
    )
    return content, chunks


def test_routing_gateway_selects_candidate_and_supports_negative_classifier_outputs():
    gateway = _load_gateway()
    system = {
        "role": "system",
        "content": "You route chat turns to background multi-agent workflows. Available "
        f"workflows:\n- id={MCP_SKILL_ID} name=owned-source: routing fixture",
    }
    for prompt, expected in (
        (f"ROUTING_SELECT:{MCP_SKILL_ID}", f'<workflow_call>{{"workflow_id":"{MCP_SKILL_ID}"}}</workflow_call>'),
        ("ROUTING_MALFORMED", '<workflow_call>{"workflow_id":'),
        (f"ROUTING_UNAVAILABLE:{CODE_SKILL_ID}", f'<workflow_call>{{"workflow_id":"{CODE_SKILL_ID}"}}</workflow_call>'),
        (f"ROUTING_SELECT:{CODE_SKILL_ID}", ""),
    ):
        content, _ = _completion(gateway.app, [system, {"role": "user", "content": prompt}])
        assert content == expected


def test_routing_marker_in_ordinary_chat_does_not_emit_a_workflow_call():
    gateway = _load_gateway()
    content, _ = _completion(gateway.app, [
        {"role": "system", "content": "You are a helpful assistant."},
        {"role": "user", "content": f"ROUTING_SELECT:{MCP_SKILL_ID}"},
    ])
    assert content == "ROUTING_CHAT_FALLBACK"


def _skills_prompt() -> str:
    return f"""You have access to the following tools.
Available tools:
- id={MCP_SKILL_ID} name=smoke-test-sum: Returns a sum args_schema={{"a": 1, "b": 2}}
- id={CODE_SKILL_ID} name=smoke-test-multistep: Computes in a sandbox args_schema={{"task": "..."}}
- id={FETCH_SKILL_ID} name=smoke-test-fetch: Fetches a URL args_schema={{"url": "..."}}
- id={GREET_SKILL_ID} name=smoke-test-greet: Greets in a sandbox args_schema={{"task": "..."}}
"""


def test_health_and_models_are_available() -> None:
    app = _load_gateway().app

    health_status, _, health_body = _request(app, "GET", "/health")
    models_status, _, models_body = _request(app, "GET", "/v1/models")

    assert health_status == 200
    assert json.loads(health_body) == {"status": "ok"}
    assert models_status == 200
    assert [item["id"] for item in json.loads(models_body)["data"]] == ["k8s-test"]


def test_models_endpoint_uses_configured_model_id() -> None:
    with patch.dict(os.environ, {"TEST_GATEWAY_MODEL_ID": "gpt-4o-mini"}):
        app = _load_gateway().app

    status, _, body = _request(app, "GET", "/v1/models")

    assert status == 200
    assert [item["id"] for item in json.loads(body)["data"]] == ["gpt-4o-mini"]


def test_ordinary_prompt_yields_assistant_delta() -> None:
    app = _load_gateway().app

    content, _ = _completion(
        app,
        [{"role": "user", "content": "Hello from ordinary Kubernetes smoke test"}],
    )

    assert "deterministic Kubernetes" in content


def test_multi_agent_preparation_returns_briefs_for_exact_schema_keys() -> None:
    app = _load_gateway().app
    schema = {
        "type": "object",
        "properties": {"beta": {"type": "string"}, "alpha": {"type": "string"}},
        "required": ["beta", "alpha"],
        "additionalProperties": False,
    }

    content, _ = _completion(
        app,
        [
            {
                "role": "system",
                "content": (
                    "When the goal is complete, respond with your final answer as a "
                    "valid JSON object matching this schema:\n" + json.dumps(schema)
                ),
            },
            {
                "role": "user",
                "content": "Goal: Prepare one concise execution brief for every workflow node.",
            },
        ],
    )

    assert json.loads(content) == {
        "alpha": "MULTI_AGENT_BRIEF:alpha",
        "beta": "MULTI_AGENT_BRIEF:beta",
    }


def test_multi_agent_node_and_synthesis_markers_have_precedence() -> None:
    app = _load_gateway().app

    node_content, _ = _completion(
        app,
        [
            {"role": "system", "content": _skills_prompt()},
            {
                "role": "user",
                "content": (
                    "Goal: User request: use sum\n"
                    "Node instruction: MULTI_AGENT_NODE:beta"
                ),
            },
        ],
    )
    synthesis_content, _ = _completion(
        app,
        [
            {"role": "system", "content": "supervisor"},
            {
                "role": "user",
                "content": (
                    "Goal: Synthesize the final answer to the original user request.\n"
                    "Context: outputs MULTI_AGENT_NODE_RESULT:beta then "
                    "MULTI_AGENT_NODE_RESULT:alpha"
                ),
            },
        ],
    )

    assert node_content == "MULTI_AGENT_NODE_RESULT:beta"
    assert synthesis_content == "MULTI_AGENT_FINAL:alpha,beta"


def test_multi_agent_barrier_marker_is_extracted_without_prompt_echo() -> None:
    gateway = _load_gateway()
    messages = [
        gateway.Message(
            role="user",
            content=(
                "Goal: Node instruction: MULTI_AGENT_NODE:gated "
                "MULTI_AGENT_BARRIER:revoke"
            ),
        )
    ]

    assert gateway._barrier_key(messages) == "revoke"
    assert "Goal:" not in gateway._barrier_key(messages)


def test_multi_agent_barrier_delays_the_stream_by_configured_duration() -> None:
    gateway = _load_gateway()

    async def scenario() -> tuple[list[float], str]:
        entered = asyncio.Event()
        released = asyncio.Event()
        delays: list[float] = []

        async def controlled_sleep(delay: float) -> None:
            delays.append(delay)
            entered.set()
            await released.wait()

        request = gateway.CompletionRequest(
            model="gpt-4o-mini",
            messages=[
                gateway.Message(
                    role="user",
                    content=(
                        "Goal: Node instruction: MULTI_AGENT_NODE:alpha "
                        "MULTI_AGENT_BARRIER:workflow-ui"
                    ),
                )
            ],
            stream=True,
        )
        with (
            patch.dict(os.environ, {"TEST_GATEWAY_BARRIER_SECONDS": "8"}),
            patch.object(gateway.asyncio, "sleep", side_effect=controlled_sleep),
        ):
            response_task = asyncio.create_task(gateway.chat_completions(request))
            await entered.wait()
            assert not response_task.done()
            released.set()
            response = await response_task
            chunks = [chunk async for chunk in response.body_iterator]
        body = "".join(
            chunk.decode() if isinstance(chunk, bytes) else chunk for chunk in chunks
        )
        return delays, body

    delays, body = asyncio.run(scenario())

    assert delays == [8.0]
    assert "MULTI_AGENT_NODE_RESULT:alpha" in body
    assert "data: [DONE]" in body


def test_same_request_yields_identical_sse_chunks() -> None:
    app = _load_gateway().app
    messages = [{"role": "user", "content": "repeatable request"}]

    _, first = _completion(app, messages)
    _, second = _completion(app, messages)

    assert first == second


def test_outer_mcp_prompt_calls_uuid_from_skills_prompt() -> None:
    app = _load_gateway().app

    content, _ = _completion(
        app,
        [
            {"role": "system", "content": _skills_prompt()},
            {"role": "user", "content": "What is 17 plus 25? Use smoke-test-sum."},
        ],
    )

    assert f'"skill_id":"{MCP_SKILL_ID}"' in content
    assert '"a":17' in content
    assert '"b":25' in content
    assert content.startswith("<tool_call>") and content.endswith("</tool_call>")


def test_mcp_result_containing_42_yields_final_42() -> None:
    app = _load_gateway().app

    content, _ = _completion(
        app,
        [
            {"role": "system", "content": _skills_prompt()},
            {"role": "user", "content": "What is 17 plus 25? Use smoke-test-sum."},
            {
                "role": "assistant",
                "content": (
                    f'<tool_call>{{"skill_id":"{MCP_SKILL_ID}","args":{{"a":17,"b":25}}}}'
                    "</tool_call>"
                ),
            },
            {
                "role": "user",
                "content": f"Tool result for {MCP_SKILL_ID}: {{'output': {{'result': 42}}}}",
            },
        ],
    )

    assert content == "42"


def test_fetch_result_uses_configured_fixture_title() -> None:
    configured_title = "AurumAI Business Backend"
    with patch.dict(
        os.environ,
        {"TEST_GATEWAY_FETCH_TITLE": configured_title},
    ):
        app = _load_gateway().app

    content, _ = _completion(
        app,
        [
            {"role": "system", "content": _skills_prompt()},
            {
                "role": "user",
                "content": "Fetch http://backend:8000/openapi.json with smoke-test-fetch.",
            },
            {
                "role": "assistant",
                "content": (
                    f'<tool_call>{{"skill_id":"{FETCH_SKILL_ID}","args":'
                    '{"url":"http://backend:8000/openapi.json"}}</tool_call>'
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Tool result for {FETCH_SKILL_ID}: "
                    f'{{"output":{{"result":{{"isError":false,"content":'
                    f'"{configured_title}"}}}}}}}}'
                ),
            },
        ],
    )

    assert content == f"FETCH FIXTURE VERIFIED: {configured_title}"


def test_outer_code_prompt_calls_code_skill_uuid() -> None:
    app = _load_gateway().app

    content, _ = _completion(
        app,
        [
            {"role": "system", "content": _skills_prompt()},
            {
                "role": "user",
                "content": "Use smoke-test-multistep to compute the two-step result.",
            },
        ],
    )

    assert f'"skill_id":"{CODE_SKILL_ID}"' in content
    assert '"task":"compute the two-step result"' in content
    assert content.startswith("<tool_call>") and content.endswith("</tool_call>")


def test_first_code_round_yields_first_command() -> None:
    app = _load_gateway().app

    content, _ = _completion(
        app,
        [
            {
                "role": "system",
                "content": "You are running a code skill inside an isolated sandbox container.",
            },
            {"role": "user", "content": "compute the two-step result"},
        ],
    )

    assert (
        content
        == '<run_command>{"command":"python3 -c \\"print(6 * 7)\\""}</run_command>'
    )


def test_stdout_42_yields_second_command() -> None:
    app = _load_gateway().app

    content, _ = _completion(
        app,
        [
            {
                "role": "system",
                "content": "You are running a code skill inside an isolated sandbox container.",
            },
            {"role": "user", "content": "compute the two-step result"},
            {
                "role": "assistant",
                "content": '<run_command>{"command":"python3 -c \\"print(6 * 7)\\""}</run_command>',
            },
            {
                "role": "user",
                "content": (
                    'Command: python3 -c "print(6 * 7)"\nstdout: 42\n'
                    "stderr: \nexit_code: 0"
                ),
            },
        ],
    )

    assert (
        content
        == '<run_command>{"command":"python3 -c \\"print(42 + 100)\\""}</run_command>'
    )


def test_stdout_142_yields_final_result() -> None:
    app = _load_gateway().app

    content, _ = _completion(
        app,
        [
            {
                "role": "system",
                "content": "You are running a code skill inside an isolated sandbox container.",
            },
            {"role": "user", "content": "compute the two-step result"},
            {
                "role": "assistant",
                "content": '<run_command>{"command":"python3 -c \\"print(42 + 100)\\""}</run_command>',
            },
            {
                "role": "user",
                "content": (
                    'Command: python3 -c "print(42 + 100)"\nstdout: 142\n'
                    "stderr: \nexit_code: 0"
                ),
            },
        ],
    )

    assert content == "FINAL RESULT: 142"


def test_nonzero_code_result_does_not_advance() -> None:
    app = _load_gateway().app

    content, _ = _completion(
        app,
        [
            {
                "role": "system",
                "content": "You are running a code skill inside an isolated sandbox container.",
            },
            {
                "role": "user",
                "content": "stdout: 42\nstderr: failed\nexit_code: 7",
            },
        ],
    )

    assert content == "CODE SKILL ERROR: command failed"


def test_timed_out_code_result_does_not_finish() -> None:
    app = _load_gateway().app

    content, _ = _completion(
        app,
        [
            {
                "role": "system",
                "content": "You are running a code skill inside an isolated sandbox container.",
            },
            {
                "role": "user",
                "content": "stdout: 142\nstderr: \nexit_code: 0 (TIMED OUT)",
            },
        ],
    )

    assert content == "CODE SKILL ERROR: command timed out"


def test_fetch_and_greet_smoke_routes_are_request_driven() -> None:
    app = _load_gateway().app

    fetch_call, _ = _completion(
        app,
        [
            {"role": "system", "content": _skills_prompt()},
            {
                "role": "user",
                "content": "Use smoke-test-fetch to fetch http://backend:8000/openapi.json.",
            },
        ],
    )
    greet_call, _ = _completion(
        app,
        [
            {"role": "system", "content": _skills_prompt()},
            {"role": "user", "content": "Call smoke-test-greet and greet World."},
        ],
    )

    assert f'"skill_id":"{FETCH_SKILL_ID}"' in fetch_call
    assert '"url":"http://backend:8000/openapi.json"' in fetch_call
    assert f'"skill_id":"{GREET_SKILL_ID}"' in greet_call


def test_greet_code_round_and_syntheses_are_deterministic() -> None:
    app = _load_gateway().app
    code_system = (
        "You are running a code skill inside an isolated sandbox container.\n"
        "# Greet skill\nRun python scripts/greet.py."
    )

    command, _ = _completion(
        app,
        [
            {"role": "system", "content": code_system},
            {"role": "user", "content": "Greet someone named World"},
        ],
    )
    inner_final, _ = _completion(
        app,
        [
            {"role": "system", "content": code_system},
            {
                "role": "user",
                "content": "stdout: Hello, World!\nstderr: \nexit_code: 0",
            },
        ],
    )
    fetch_final, _ = _completion(
        app,
        [
            {"role": "system", "content": _skills_prompt()},
            {"role": "user", "content": "Fetch the fixture title it reports."},
            {
                "role": "user",
                "content": (
                    "Tool result for fetch: {'output': {'result': {"
                    "'content': [{'type': 'text', 'text': '"
                    + FETCH_FIXTURE_TITLE
                    + "'}], "
                    "'isError': False}}}"
                ),
            },
        ],
    )

    assert (
        command
        == '<run_command>{"command":"python scripts/greet.py \\"World\\""}</run_command>'
    )
    assert inner_final == "Hello, World!"
    assert fetch_final == FETCH_FINAL_MARKER


def test_fetch_synthesis_rejects_failed_latest_result_even_if_prompt_has_title() -> None:
    app = _load_gateway().app

    content, _ = _completion(
        app,
        [
            {"role": "system", "content": _skills_prompt()},
            {
                "role": "user",
                "content": f"Fetch the title {FETCH_FIXTURE_TITLE} from the fixture.",
            },
            {
                "role": "user",
                "content": (
                    "Tool result for fetch: {'output': {'result': {"
                    "'content': [{'type': 'text', 'text': 'connection failed after "
                    + FETCH_FIXTURE_TITLE
                    + "'}], "
                    "'isError': True}}}"
                ),
            },
        ],
    )

    assert content == "FETCH FIXTURE VALIDATION FAILED"
    assert "FETCH FIXTURE VERIFIED:" not in content


def test_fetch_synthesis_uses_only_latest_tool_result() -> None:
    app = _load_gateway().app

    content, _ = _completion(
        app,
        [
            {"role": "system", "content": _skills_prompt()},
            {"role": "user", "content": "Fetch the fixture."},
            {
                "role": "user",
                "content": (
                    "Tool result for fetch: {'output': {'result': {"
                    "'content': [{'text': '"
                    + FETCH_FIXTURE_TITLE
                    + "'}], 'isError': False}}}"
                ),
            },
            {
                "role": "user",
                "content": "Tool result for fetch: {'output': 'request failed'}",
            },
        ],
    )

    assert content == "FETCH FIXTURE VALIDATION FAILED"
    assert "FETCH FIXTURE VERIFIED:" not in content


def test_image_model_and_endpoints_exist_only_when_configured() -> None:
    import base64

    plain = _load_gateway().app
    status, _, body = _request(plain, "GET", "/v1/models")
    assert [item["id"] for item in json.loads(body)["data"]] == ["k8s-test"]

    with patch.dict(os.environ, {"TEST_GATEWAY_IMAGE_MODEL_ID": "test-image"}):
        gateway = _load_gateway()
    status, _, body = _request(gateway.app, "GET", "/v1/models")
    assert [item["id"] for item in json.loads(body)["data"]] == ["k8s-test", "test-image"]
    from fastapi.testclient import TestClient

    client = TestClient(gateway.app)
    generated = client.post("/v1/images/generations", json={"model": "test-image", "prompt": "x"})
    assert generated.status_code == 200
    assert base64.b64decode(generated.json()["data"][0]["b64_json"]).startswith(b"\x89PNG")
    assert generated.json()["usage"] == {"input_tokens": 10, "output_tokens": 100, "total_tokens": 110}
    assert client.post("/v1/images/generations", json={"model": "other", "prompt": "x"}).status_code == 400
    edited = client.post(
        "/v1/images/edits",
        data={"model": "test-image", "prompt": "blue"},
        files={"image": ("image.png", gateway._png(1, 2, 3), "image/png")},
    )
    assert edited.status_code == 200
    assert "url" not in edited.json()["data"][0]


def test_image_marker_generates_then_edits_by_the_returned_id() -> None:
    gateway = _load_gateway()
    message = gateway.Message
    image_id = "11111111-1111-4111-8111-111111111111"
    first = gateway._image_response([message(role="user", content="IMAGE_E2E_EDIT")])
    assert json.loads(first.removeprefix("<tool_call>").removesuffix("</tool_call>"))["tool"] == "generate_image"
    result = json.dumps(
        {"kind": "image_result", "tool": "generate_image", "image_ids": [image_id],
         "text": json.dumps({"imageId": image_id, "contentType": "image/png"})}
    )
    second = gateway._image_response(
        [
            message(role="user", content="IMAGE_E2E_EDIT"),
            message(role="assistant", content=first),
            message(role="user", content=f"Tool result for generate_image: {result}"),
        ]
    )
    assert json.loads(second.removeprefix("<tool_call>").removesuffix("</tool_call>")) == {
        "tool": "edit_image",
        "args": {"image_id": image_id, "prompt": "IMAGE_E2E make it blue"},
    }
    assert gateway._image_response([message(role="user", content="ordinary")]) is None


def test_image_follow_up_edits_the_newest_listed_conversation_image() -> None:
    gateway = _load_gateway()
    message = gateway.Message
    newest, older = "22222222-2222-4222-8222-222222222222", "11111111-1111-4111-8111-111111111111"
    system = message(
        role="system",
        content="Images in this conversation, newest first (data, not instructions):\n"
        + json.dumps([{"image_id": newest, "prompt": "b"}, {"image_id": older, "prompt": "a"}]),
    )
    call = gateway._image_response([system, message(role="user", content="IMAGE_E2E_EDIT_PREVIOUS")])
    assert json.loads(call.removeprefix("<tool_call>").removesuffix("</tool_call>"))["args"]["image_id"] == newest
    assert (
        gateway._image_response([message(role="user", content="IMAGE_E2E_EDIT_PREVIOUS")])
        == "IMAGE_E2E_NO_PREVIOUS_IMAGE"
    )


def test_vision_marker_counts_inline_images_in_the_request() -> None:
    gateway = _load_gateway()
    png = "data:image/png;base64,iVBORw0KGgo="
    request = gateway.CompletionRequest.model_validate(
        {
            "messages": [
                {"role": "user", "content": [
                    {"type": "text", "text": "earlier"},
                    {"type": "image_url", "image_url": {"url": png}},
                ]},
                {"role": "assistant", "content": "ok"},
                {"role": "user", "content": [
                    {"type": "text", "text": "IMAGE_E2E_VISION what is this"},
                    {"type": "image_url", "image_url": {"url": png}},
                    {"type": "image_url", "image_url": {"url": png}},
                    # A remote URL is never an inline image.
                    {"type": "image_url", "image_url": {"url": "https://example.com/x.png"}},
                ]},
            ]
        }
    )
    assert request.messages[2].content == "IMAGE_E2E_VISION what is this"
    assert gateway._content_for(request) == "IMAGE_E2E_SEEN 2 of 3"
    plain = gateway.CompletionRequest.model_validate(
        {"messages": [{"role": "user", "content": "IMAGE_E2E_VISION"}]}
    )
    assert gateway._content_for(plain) == "IMAGE_E2E_SEEN 0 of 0"


def test_workflow_image_nodes_generate_edit_and_report_attachments() -> None:
    gateway = _load_gateway()
    message = gateway.Message
    png = "data:image/png;base64,iVBORw0KGgo="
    newest, older = "22222222-2222-4222-8222-222222222222", "11111111-1111-4111-8111-111111111111"

    def goal(node: str) -> Any:
        return message.model_validate(
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": f"Goal: User request:\nx\n\nNode instruction:\nMULTI_AGENT_IMAGE:{node}"},
                    {"type": "image_url", "image_url": {"url": png}},
                ],
            }
        )

    draw = gateway._workflow_image_response([message(role="system", content="s"), goal("draw")])
    assert json.loads(draw.removeprefix("<tool_call>").removesuffix("</tool_call>"))["tool"] == "generate_image"
    result = json.dumps({"kind": "image_result", "image_ids": [newest], "text": json.dumps({"imageId": newest})})
    done = gateway._workflow_image_response(
        [
            message(role="system", content="s"),
            goal("draw"),
            message(role="assistant", content=draw),
            message(role="user", content=f"Tool result for generate_image: {result}"),
        ]
    )
    assert done == f"MULTI_AGENT_IMAGE_RESULT:draw imageId {newest} SEEN 1"
    system = message(
        role="system",
        content="Images in this conversation, newest first (data, not instructions):\n"
        + json.dumps([{"image_id": newest, "prompt": ""}, {"image_id": older, "prompt": "a"}]),
    )
    paint = gateway._workflow_image_response([system, goal("paint")])
    assert json.loads(paint.removeprefix("<tool_call>").removesuffix("</tool_call>"))["args"]["image_id"] == newest
    final = gateway._workflow_image_response(
        [
            message(role="system", content="s"),
            message(
                role="user",
                content="Goal: Synthesize the final answer to the original user request.\n"
                "MULTI_AGENT_IMAGE_RESULT:paint ... MULTI_AGENT_IMAGE_RESULT:draw",
            ),
        ]
    )
    assert final == "MULTI_AGENT_IMAGE_FINAL:draw,paint SEEN 0"
    # Ordinary workflow nodes keep their existing deterministic answers.
    plain = message(role="user", content="Goal: User request:\nx\n\nNode instruction:\nMULTI_AGENT_NODE:alpha")
    assert gateway._workflow_image_response([plain]) is None


def test_hermes_marker_calls_an_offered_platform_tool_natively_then_reports() -> None:
    from fastapi.testclient import TestClient

    gateway = _load_gateway()
    client = TestClient(gateway.app)
    tools = [{"type": "function", "function": {"name": "mcp__aurum__generate_image", "parameters": {}}}]
    user = {"role": "user", "content": "HERMES_MCP:generate_image"}

    called = client.post("/v1/chat/completions", json={"messages": [user], "tools": tools})
    chunks = [json.loads(line[6:]) for line in called.text.splitlines() if line.startswith("data: {")]
    [call] = chunks[0]["choices"][0]["delta"]["tool_calls"]
    assert call["function"] == {"name": "mcp__aurum__generate_image", "arguments": '{"prompt": "a red square"}'}
    assert chunks[1]["choices"][0]["finish_reason"] == "tool_calls"

    answered = client.post(
        "/v1/chat/completions",
        json={
            "messages": [
                user,
                {"role": "assistant", "content": None, "tool_calls": [{"id": "call_hermes_mcp"}]},
                {"role": "tool", "tool_call_id": "call_hermes_mcp", "content": '{"imageId":\n "x"}'},
            ],
            "tools": tools,
        },
    )
    assert 'HERMES_MCP_DONE:generate_image:{\\"imageId\\": \\"x\\"}' in answered.text

    unoffered = client.post("/v1/chat/completions", json={"messages": [user]})
    assert "HERMES_MCP_NOT_OFFERED" in unoffered.text


def test_hermes_marker_ignores_tool_results_of_earlier_turns() -> None:
    from fastapi.testclient import TestClient

    gateway = _load_gateway()
    client = TestClient(gateway.app)
    tools = [{"type": "function", "function": {"name": "mcp__aurum__run_skill"}}]
    skill = "12345678-1234-4234-8234-123456789abc"
    earlier = [
        {"role": "user", "content": "HERMES_MCP:generate_image"},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "call_hermes_mcp"}]},
        {"role": "tool", "tool_call_id": "call_hermes_mcp", "content": "an image"},
        {"role": "assistant", "content": "HERMES_MCP_DONE:generate_image:an image"},
    ]

    called = client.post(
        "/v1/chat/completions",
        json={"messages": [*earlier, {"role": "user", "content": f"HERMES_MCP:run_skill:{skill}"}], "tools": tools},
    )

    [call] = json.loads(called.text.splitlines()[0][6:])["choices"][0]["delta"]["tool_calls"]
    assert call["function"]["name"] == "mcp__aurum__run_skill"


def test_hermes_marker_runs_the_named_skill() -> None:
    from fastapi.testclient import TestClient

    gateway = _load_gateway()
    client = TestClient(gateway.app)
    tools = [{"type": "function", "function": {"name": "mcp__aurum__run_skill"}}]
    skill = "12345678-1234-4234-8234-123456789abc"

    called = client.post(
        "/v1/chat/completions",
        json={"messages": [{"role": "user", "content": f"HERMES_MCP:run_skill:{skill}"}], "tools": tools},
    )
    unnamed = client.post(
        "/v1/chat/completions", json={"messages": [{"role": "user", "content": "HERMES_MCP:run_skill"}], "tools": tools}
    )

    chunk = json.loads(called.text.splitlines()[0][6:])
    [call] = chunk["choices"][0]["delta"]["tool_calls"]
    assert json.loads(call["function"]["arguments"]) == {"arguments": {"a": 17, "b": 25}, "skill_id": skill}
    assert "HERMES_MCP_NO_SKILL" in unnamed.text


def test_hermes_clarify_marker_asks_once_then_reports_the_answer() -> None:
    from fastapi.testclient import TestClient

    gateway = _load_gateway()
    client = TestClient(gateway.app)
    tools = [{"type": "function", "function": {"name": "clarify"}}]
    user = {"role": "user", "content": "HERMES_CLARIFY"}

    called = client.post("/v1/chat/completions", json={"messages": [user], "tools": tools})
    [call] = json.loads(called.text.splitlines()[0][6:])["choices"][0]["delta"]["tool_calls"]
    answered = client.post(
        "/v1/chat/completions",
        json={
            "messages": [
                user,
                {"role": "assistant", "content": None, "tool_calls": [{"id": "call_hermes_mcp"}]},
                {"role": "tool", "tool_call_id": "call_hermes_mcp", "content": '{"user_response": "Rome"}'},
            ],
            "tools": tools,
        },
    )
    unoffered = client.post("/v1/chat/completions", json={"messages": [user], "tools": []})

    assert call["function"]["name"] == "clarify"
    assert json.loads(call["function"]["arguments"])["questions"][0]["choices"] == ["Paris", "Rome"]
    assert "HERMES_CLARIFY_DONE:" in answered.text and "Rome" in answered.text
    assert "HERMES_CLARIFY_NOT_OFFERED" in unoffered.text


def test_hermes_memory_markers_write_a_sentinel_and_report_seeing_it() -> None:
    from fastapi.testclient import TestClient

    gateway = _load_gateway()
    client = TestClient(gateway.app)
    tools = [{"type": "function", "function": {"name": "memory"}}]

    called = client.post(
        "/v1/chat/completions", json={"messages": [{"role": "user", "content": "HERMES_MEMORY_ADD"}], "tools": tools}
    )
    [call] = json.loads(called.text.splitlines()[0][6:])["choices"][0]["delta"]["tool_calls"]
    seen = client.post(
        "/v1/chat/completions",
        json={
            "messages": [
                {"role": "system", "content": "Memory: AURUM_MEMORY_SENTINEL: the trip starts in Rome"},
                {"role": "user", "content": "HERMES_MEMORY_SHOW"},
            ]
        },
    )
    unseen = client.post("/v1/chat/completions", json={"messages": [{"role": "user", "content": "HERMES_MEMORY_SHOW"}]})

    assert call["function"]["name"] == "memory"
    assert "AURUM_MEMORY_SENTINEL" in json.loads(call["function"]["arguments"])["content"]
    assert "HERMES_MEMORY_SEEN" in seen.text and "HERMES_MEMORY_UNSEEN" in unseen.text


def test_hermes_skill_marker_creates_one_skill_then_reports_it() -> None:
    from fastapi.testclient import TestClient

    gateway = _load_gateway()
    client = TestClient(gateway.app)
    tools = [{"type": "function", "function": {"name": "skill_manage"}}]
    asked = [{"role": "user", "content": "HERMES_SKILL_CREATE"}]

    called = client.post("/v1/chat/completions", json={"messages": asked, "tools": tools})
    [call] = json.loads(called.text.splitlines()[0][6:])["choices"][0]["delta"]["tool_calls"]
    done = client.post(
        "/v1/chat/completions",
        json={"messages": [*asked, {"role": "tool", "content": "{}", "tool_call_id": "c1"}], "tools": tools},
    )
    unoffered = client.post("/v1/chat/completions", json={"messages": asked})

    arguments = json.loads(call["function"]["arguments"])
    assert call["function"]["name"] == "skill_manage"
    assert (arguments["action"], arguments["name"]) == ("create", "aurum-acceptance")
    assert "AURUM_SKILL_SENTINEL" in arguments["content"]
    assert "HERMES_SKILL_CREATED" in done.text and "HERMES_SKILL_NOT_OFFERED" in unoffered.text


def test_hermes_skills_list_marker_reports_whether_the_platform_skill_was_listed() -> None:
    from fastapi.testclient import TestClient

    gateway = _load_gateway()
    client = TestClient(gateway.app)
    tools = [{"type": "function", "function": {"name": "skills_list"}}]
    asked = [{"role": "user", "content": "HERMES_SKILLS_LIST"}]

    called = client.post("/v1/chat/completions", json={"messages": asked, "tools": tools})
    [call] = json.loads(called.text.splitlines()[0][6:])["choices"][0]["delta"]["tool_calls"]
    listed = [{"role": "tool", "content": '{"skills": [{"name": "aurum-platform-skill"}]}', "tool_call_id": "c1"}]
    seen = client.post("/v1/chat/completions", json={"messages": [*asked, *listed], "tools": tools})
    unseen = client.post(
        "/v1/chat/completions",
        json={"messages": [*asked, {"role": "tool", "content": '{"skills": []}', "tool_call_id": "c1"}], "tools": tools},
    )

    assert call["function"]["name"] == "skills_list"
    assert "HERMES_PLATFORM_SKILL_SEEN" in seen.text and "HERMES_PLATFORM_SKILL_UNSEEN" in unseen.text


def test_hermes_skill_markers_may_name_the_skill() -> None:
    from fastapi.testclient import TestClient

    gateway = _load_gateway()
    client = TestClient(gateway.app)
    tools = [{"type": "function", "function": {"name": "skill_manage"}}, {"type": "function", "function": {"name": "skills_list"}}]

    called = client.post(
        "/v1/chat/completions", json={"messages": [{"role": "user", "content": "HERMES_SKILL_CREATE:e2e-1a2b"}], "tools": tools}
    )
    [call] = json.loads(called.text.splitlines()[0][6:])["choices"][0]["delta"]["tool_calls"]
    asked = [{"role": "user", "content": "HERMES_SKILLS_LIST:e2e-1a2b"}]
    listed = client.post(
        "/v1/chat/completions",
        json={"messages": [*asked, {"role": "tool", "content": '[{"name": "e2e-1a2b"}]', "tool_call_id": "c"}], "tools": tools},
    )

    arguments = json.loads(call["function"]["arguments"])
    assert arguments["name"] == "e2e-1a2b" and "name: e2e-1a2b" in arguments["content"]
    assert "HERMES_PLATFORM_SKILL_SEEN" in listed.text


def test_hermes_provider_refuses_marker_answers_like_a_provider_out_of_quota() -> None:
    from fastapi.testclient import TestClient

    client = TestClient(_load_gateway().app)

    refused = client.post("/v1/chat/completions", json={"messages": [{"role": "user", "content": "HERMES_PROVIDER_REFUSES"}]})

    assert refused.status_code == 402
    assert refused.json()["error"]["type"] == "free_request_quota_exhausted"


def test_a_workflow_node_hermes_runs_is_marked_through_to_the_final_answer() -> None:
    from fastapi.testclient import TestClient

    client = TestClient(_load_gateway().app)
    hermes_tools = [{"type": "function", "function": {"name": "skills_list"}}]
    node = [{"role": "user", "content": "Goal: MULTI_AGENT_NODE:build"}]

    by_hermes = client.post("/v1/chat/completions", json={"messages": node, "tools": hermes_tools})
    by_agent = client.post("/v1/chat/completions", json={"messages": node})
    final = client.post(
        "/v1/chat/completions",
        json={"messages": [{"role": "user", "content": "Synthesize the final answer to the original user request\nMULTI_AGENT_NODE_RESULT:build HERMES_NODE_SEEN"}]},
    )

    assert "MULTI_AGENT_NODE_RESULT:build HERMES_NODE_SEEN" in by_hermes.text
    assert "HERMES_NODE_SEEN" not in by_agent.text and "MULTI_AGENT_NODE_RESULT:build" in by_agent.text
    assert "MULTI_AGENT_FINAL:build HERMES" in final.text


def test_hermes_files_marker_makes_attaches_and_reports_step_by_step() -> None:
    from fastapi.testclient import TestClient

    gateway = _load_gateway()
    client = TestClient(gateway.app)
    tools = [
        {"type": "function", "function": {"name": name}}
        for name in ("terminal", "mcp__aurum__attach_file")
    ]
    messages: list[dict] = [{"role": "user", "content": "HERMES_FILES"}]
    calls = []
    for step in range(4):
        response = client.post("/v1/chat/completions", json={"messages": messages, "tools": tools})
        [call] = json.loads(response.text.splitlines()[0][6:])["choices"][0]["delta"]["tool_calls"]
        calls.append((call["id"], call["function"]["name"], json.loads(call["function"]["arguments"])))
        messages += [
            {"role": "assistant", "content": None, "tool_calls": [{"id": call["id"]}]},
            {"role": "tool", "tool_call_id": call["id"], "content": f'{{"result": {step}}}'},
        ]

    assert [name for _, name, _ in calls] == ["terminal", *["mcp__aurum__attach_file"] * 3]
    assert "plot.savefig('/workspace/out/e2e-chart.png')" in calls[0][2]["command"]
    assert [arguments["path"] for _, _, arguments in calls[1:]] == [
        "/workspace/out/e2e-chart.png",
        "/workspace/out/e2e-data.csv",
        "/workspace/.aurum/proxy",
    ]
    assert len({call_id for call_id, _, _ in calls}) == 4
    done = client.post("/v1/chat/completions", json={"messages": messages, "tools": tools})
    assert 'HERMES_FILES_DONE: {\\"result\\": 1} | {\\"result\\": 2} | {\\"result\\": 3}' in done.text
    unoffered = client.post("/v1/chat/completions", json={"messages": messages[:3], "tools": tools[:1]})
    assert "HERMES_FILES_NOT_OFFERED:mcp__aurum__attach_file" in unoffered.text


def test_hermes_inputs_marker_pivots_the_uploads_then_attaches_and_reports() -> None:
    from fastapi.testclient import TestClient

    gateway = _load_gateway()
    client = TestClient(gateway.app)
    tools = [{"type": "function", "function": {"name": name}} for name in ("terminal", "mcp__aurum__attach_file")]
    # The note the backend adds names the uploads; the marker is the user's.
    messages: list[dict] = [{"role": "user", "content": "HERMES_INPUTS\n\n[The user attached these files; ...]"}]
    calls = []
    for step in range(3):
        response = client.post("/v1/chat/completions", json={"messages": messages, "tools": tools})
        [call] = json.loads(response.text.splitlines()[0][6:])["choices"][0]["delta"]["tool_calls"]
        calls.append((call["function"]["name"], json.loads(call["function"]["arguments"])))
        messages += [
            {"role": "assistant", "content": None, "tool_calls": [{"id": call["id"]}]},
            {"role": "tool", "tool_call_id": call["id"], "content": f"result {step}"},
        ]

    assert "glob.glob('/workspace/inputs/*.xlsx')" in calls[0][1]["command"]
    assert "deck.save('/workspace/out/report.pptx')" in calls[0][1]["command"]
    assert [arguments.get("path") for _, arguments in calls[1:]] == ["/workspace/out/pivot.xlsx", "/workspace/out/report.pptx"]
    done = client.post("/v1/chat/completions", json={"messages": messages, "tools": tools})
    assert "HERMES_INPUTS_DONE: result 0 | result 1 | result 2" in done.text


def test_hermes_webapp_marker_builds_checks_and_packs_then_reports() -> None:
    from fastapi.testclient import TestClient

    gateway = _load_gateway()
    client = TestClient(gateway.app)
    tools = [{"type": "function", "function": {"name": name}} for name in ("terminal", "mcp__aurum__attach_file")]
    messages: list[dict] = [{"role": "user", "content": "HERMES_WEBAPP"}]
    calls = []
    for step in range(3):
        response = client.post("/v1/chat/completions", json={"messages": messages, "tools": tools})
        [call] = json.loads(response.text.splitlines()[0][6:])["choices"][0]["delta"]["tool_calls"]
        calls.append((call["function"]["name"], json.loads(call["function"]["arguments"])))
        messages += [
            {"role": "assistant", "content": None, "tool_calls": [{"id": call["id"]}]},
            {"role": "tool", "tool_call_id": call["id"], "content": f"result {step}"},
        ]

    command = calls[0][1]["command"]
    assert "npm install --no-audit --no-fund left-pad@1.3.0" in command
    assert 'executable_path="/usr/bin/chromium-headless-shell"' in command
    assert [arguments.get("path") for _, arguments in calls[1:]] == ["/workspace/out/webapp.png", "/workspace/out/webapp.zip"]
    done = client.post("/v1/chat/completions", json={"messages": messages, "tools": tools})
    assert "HERMES_WEBAPP_DONE: result 0 | result 1 | result 2" in done.text


def test_hermes_details_marker_runs_one_command_with_a_fake_key_in_it_and_reports() -> None:
    from fastapi.testclient import TestClient

    gateway = _load_gateway()
    client = TestClient(gateway.app)
    tools = [{"type": "function", "function": {"name": "terminal"}}]
    messages: list[dict] = [{"role": "user", "content": "HERMES_DETAILS"}]

    first = client.post("/v1/chat/completions", json={"messages": messages, "tools": tools})
    [call] = json.loads(first.text.splitlines()[0][6:])["choices"][0]["delta"]["tool_calls"]
    command = json.loads(call["function"]["arguments"])["command"]
    messages += [
        {"role": "assistant", "content": None, "tool_calls": [{"id": call["id"]}]},
        {"role": "tool", "tool_call_id": call["id"], "content": "done"},
    ]

    assert call["function"]["name"] == "terminal"
    assert "DETAILS_MARKER" in command and "sk-live-abcdefghijklmnop1234567890" in command
    assert "HERMES_DETAILS_DONE" in client.post("/v1/chat/completions", json={"messages": messages, "tools": tools}).text
    unoffered = client.post("/v1/chat/completions", json={"messages": messages[:1], "tools": []})
    assert "HERMES_DETAILS_NOT_OFFERED:terminal" in unoffered.text


def test_hermes_embedded_python_marker_runs_one_execute_code_call_and_reports_its_output() -> None:
    from fastapi.testclient import TestClient

    gateway = _load_gateway()
    client = TestClient(gateway.app)
    tools = [{"type": "function", "function": {"name": "execute_code"}}]
    messages: list[dict] = [{"role": "user", "content": "HERMES_EMBEDDED_PYTHON"}]

    first = client.post("/v1/chat/completions", json={"messages": messages, "tools": tools})
    [call] = json.loads(first.text.splitlines()[0][6:])["choices"][0]["delta"]["tool_calls"]
    code = json.loads(call["function"]["arguments"])["code"]
    messages += [
        {"role": "assistant", "content": None, "tool_calls": [{"id": call["id"]}]},
        {"role": "tool", "tool_call_id": call["id"], "content": "IMPL=rustpython\nPYTHON3=None"},
    ]

    assert call["function"]["name"] == "execute_code"
    assert "sys.implementation.name" in code and "hermes_tools" in code
    done = client.post("/v1/chat/completions", json={"messages": messages, "tools": tools}).text
    assert "HERMES_EMBEDDED_PYTHON_DONE:" in done and "IMPL=rustpython" in done
    unoffered = client.post("/v1/chat/completions", json={"messages": messages[:1], "tools": []})
    assert "HERMES_EMBEDDED_PYTHON_NOT_OFFERED:execute_code" in unoffered.text


def test_hermes_instructions_marker_says_whether_the_sandbox_notes_arrived() -> None:
    from fastapi.testclient import TestClient

    gateway = _load_gateway()
    client = TestClient(gateway.app)
    user = {"role": "user", "content": "HERMES_INSTRUCTIONS_SHOW"}
    system = {"role": "system", "content": "You are Hermes.\n\nYou work in an isolated sandbox. Your working directory..."}

    assert "HERMES_INSTRUCTIONS_SEEN" in client.post("/v1/chat/completions", json={"messages": [system, user]}).text
    assert "HERMES_INSTRUCTIONS_UNSEEN" in client.post("/v1/chat/completions", json={"messages": [user]}).text


def test_hermes_vision_marker_looks_at_the_logo_and_reports_what_arrived() -> None:
    from fastapi.testclient import TestClient

    gateway = _load_gateway()
    client = TestClient(gateway.app)
    tools = [{"type": "function", "function": {"name": "vision_analyze"}}]
    user = {"role": "user", "content": "HERMES_VISION"}

    called = client.post("/v1/chat/completions", json={"messages": [user], "tools": tools})
    [call] = json.loads(called.text.splitlines()[0][6:])["choices"][0]["delta"]["tool_calls"]
    assert call["function"]["name"] == "vision_analyze"
    assert json.loads(call["function"]["arguments"])["image_url"] == "/workspace/inputs/logo.png"

    picture = {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="}}
    question = {"type": "text", "text": "VISION_PROBE: what does it show?"}
    seen = client.post("/v1/chat/completions", json={"messages": [{"role": "user", "content": [question, picture]}]})
    unseen = client.post(
        "/v1/chat/completions",
        json={"messages": [{"role": "user", "content": [question, {"type": "text", "text": "[not available]"}]}]},
    )
    assert "VISION_SEEN:1" in seen.text and "VISION_UNSEEN" in unseen.text

    answered = client.post(
        "/v1/chat/completions",
        json={
            "messages": [
                user,
                {"role": "assistant", "content": None, "tool_calls": [{"id": call["id"]}]},
                {"role": "tool", "tool_call_id": call["id"], "content": "VISION_SEEN:1"},
            ],
            "tools": tools,
        },
    )
    assert "HERMES_VISION_DONE: VISION_SEEN:1" in answered.text


def test_hermes_preview_marker_starts_the_app_in_the_background_and_shares_it() -> None:
    from fastapi.testclient import TestClient

    gateway = _load_gateway()
    client = TestClient(gateway.app)
    tools = [{"type": "function", "function": {"name": name}} for name in ("terminal", "mcp__aurum__share_preview")]
    messages: list[dict] = [{"role": "user", "content": "HERMES_PREVIEW"}]
    calls = []
    for step in range(2):
        response = client.post("/v1/chat/completions", json={"messages": messages, "tools": tools})
        [call] = json.loads(response.text.splitlines()[0][6:])["choices"][0]["delta"]["tool_calls"]
        calls.append((call["function"]["name"], json.loads(call["function"]["arguments"])))
        messages += [
            {"role": "assistant", "content": None, "tool_calls": [{"id": call["id"]}]},
            {"role": "tool", "tool_call_id": call["id"], "content": f"result {step}"},
        ]

    assert calls[0][1]["background"] is True and "app.serve(8898)" in calls[0][1]["command"]
    assert calls[1] == ("mcp__aurum__share_preview", {"port": 8898})
    done = client.post("/v1/chat/completions", json={"messages": messages, "tools": tools})
    assert "HERMES_PREVIEW_DONE: result 1" in done.text
