"""Deterministic OpenAI-compatible gateway for the local Kubernetes smoke test.

Routing decisions are reconstructed from current messages, as a real gateway
would see them. For Hermes Agent, which uses native function calling, a
HERMES_MCP:<tool> marker makes it call that platform tool over the MCP bridge, HERMES_FILES makes it attach a chart and a CSV it made in its terminal, HERMES_INPUTS a pivot workbook and a deck made from the user's uploads, HERMES_WEBAPP a web app it checks in headless Chromium and packs as a ZIP, HERMES_DETAILS one terminal command with a fake key in it, for what a card opens to show, HERMES_EMBEDDED_PYTHON one execute_code call that reports which interpreter ran it, HERMES_INSTRUCTIONS_SHOW whether the sandbox notes reach the model, HERMES_VISION whether a picture reaches the model through vision_analyze, and HERMES_PREVIEW shares the web app running in the background. A test-only metadata barrier synchronizes admitted web turns.
It never performs an outbound request and never stores prompts in barrier state.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import struct
import zlib
from collections.abc import AsyncIterator
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, model_validator

MODEL_ID = os.getenv("TEST_GATEWAY_MODEL_ID", "k8s-test")
# Published only when set, so scenarios without images keep a one-model catalog.
IMAGE_MODEL_ID = os.getenv("TEST_GATEWAY_IMAGE_MODEL_ID", "")
WEB_FIXTURE_ORIGIN = "http://" + os.getenv(
    "WEB_ACCEPTANCE_FIXTURE_IPV4", "93.184.216.2"
)
FETCH_FIXTURE_TITLE = os.getenv(
    "TEST_GATEWAY_FETCH_TITLE", "Kubernetes MCP Fetch Fixture"
)
_SKILL_LINE = re.compile(
    r"(?im)^\s*-\s*id\s*=\s*"
    r"(?P<id>[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12})"
    r"\s+name\s*=\s*(?P<name>[^:\n]+)"
)
_STDOUT_42 = re.compile(r"(?m)^stdout:\s*42\s*$")
_STDOUT_142 = re.compile(r"(?m)^stdout:\s*142\s*$")
_NUMBER_42 = re.compile(r"(?<!\d)42(?!\d)")
_EXIT_CODE = re.compile(
    r"(?im)^exit_code:\s*(?P<code>-?\d+|none)"
    r"(?P<timed_out>\s+\(timed out\))?\s*$"
)
_IS_ERROR_FALSE = re.compile(r"(?i)[\"']?isError[\"']?\s*:\s*false")
_MULTI_AGENT_NODE = re.compile(r"MULTI_AGENT_NODE:([A-Za-z0-9_.-]{1,64})")
_MULTI_AGENT_NODE_RESULT = re.compile(
    r"MULTI_AGENT_NODE_RESULT:([A-Za-z0-9_.-]{1,64})"
)
_MULTI_AGENT_BARRIER = re.compile(
    r"MULTI_AGENT_BARRIER:([A-Za-z0-9_.-]{1,64})"
)
_MULTI_AGENT_LOOP_CONTEXT = re.compile(
    r"MULTI_AGENT_LOOP_CONTEXT:(draft|review)"
)
_MULTI_AGENT_WEB = re.compile(
    r"MULTI_AGENT_WEB:(question|sibling|budget-(?:5|6)|revoke:"
    r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})"
)
_MULTI_AGENT_WEB_CHILD = re.compile(
    r"MULTI_AGENT_(?:WEB|BUDGET|REVOKE)_CHILD:([A-Za-z0-9_.-]{1,64})"
)
_MULTI_AGENT_QUESTIONS = re.compile(r"MULTI_AGENT_QUESTIONS:(5|6)")
_MULTI_AGENT_QUESTION_BUDGET_CHILD = re.compile(
    r"MULTI_AGENT_QUESTION_BUDGET_CHILD:([A-Za-z0-9_.-]{1,64})"
)
_SOURCE_CITATION = re.compile(
    r"\[source:([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\]"
)
_PREPARATION_SCHEMA_MARKER = "valid JSON object matching this schema:"
# Workflow nodes whose instruction carries MULTI_AGENT_IMAGE:draw generate an
# image; MULTI_AGENT_IMAGE:paint edits the newest image the node was offered.
_MULTI_AGENT_IMAGE = re.compile(r"MULTI_AGENT_IMAGE:(draw|paint)")
_MULTI_AGENT_IMAGE_RESULT = re.compile(r"MULTI_AGENT_IMAGE_RESULT:(draw|paint)")
_IMAGE_ID = re.compile(r'"imageId":\s*"([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})"')
_LISTED_IMAGE = re.compile(r'"image_id":\s*"([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})"')
_ASK_RESULT_PREFIX = "Tool result for ask_user: "
# Hermes names the platform tools mcp__<server>__<tool>; the bridge is "aurum".
_HERMES_MCP = re.compile(
    r"HERMES_MCP:(knowledge_search|generate_image|run_skill)"
    r"(?::([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}))?"
)
_HERMES_MCP_ARGUMENTS: dict[str, dict[str, Any]] = {
    # The sandbox acceptance checks this query never reaches the public stream.
    "knowledge_search": {"query": "hermes-argument-sentinel"},
    "generate_image": {"prompt": "a red square"},
    "run_skill": {"arguments": {"a": 17, "b": 25}},
}
_QUESTION_MARKERS = ("ASK_CITY_THEN_FINAL", "ASK_TWICE", "ASK_LOOP", "ASK_OPTION")


class Message(BaseModel):
    role: str
    content: str
    # Vision requests send text plus image parts; only the text is kept and
    # the inline images are counted.
    image_parts: int = 0

    @model_validator(mode="before")
    @classmethod
    def _flatten_parts(cls, value: Any) -> Any:
        if isinstance(value, dict) and value.get("content") is None:
            # An assistant message that only calls tools.
            return {**value, "content": ""}
        if not isinstance(value, dict) or not isinstance(value.get("content"), list):
            return value
        parts = [part for part in value["content"] if isinstance(part, dict)]
        text = "".join(str(part.get("text", "")) for part in parts if part.get("type") == "text")
        images = sum(
            1
            for part in parts
            if part.get("type") == "image_url"
            and str((part.get("image_url") or {}).get("url", "")).startswith("data:image/")
        )
        return {**value, "content": text, "image_parts": images}


class CompletionRequest(BaseModel):
    model: str = MODEL_ID
    messages: list[Message]
    stream: bool = True
    tools: list[dict[str, Any]] = []


app = FastAPI(title="AurumAI deterministic Kubernetes test gateway")
_web_barrier = {"armed": False, "reached": False, "released": False}
_web_release = asyncio.Event()


def _web_advertised(messages: list[Message]) -> bool:
    return any(message.role == "system" and re.search(r'"tool"\s*:\s*"web_(search|read)"', message.content)
               for message in messages)


@app.api_route("/web-e2e/barrier/{action}", methods=["GET", "POST"])
async def web_barrier(action: str) -> dict[str, bool]:
    global _web_release
    if not re.fullmatch(r"workflow-templates-ui-e2e-[a-f0-9]{16}-model", MODEL_ID):
        raise HTTPException(404, "unavailable")
    if action == "arm":
        if _web_barrier["armed"] and not _web_barrier["released"]:
            raise HTTPException(409, "barrier already armed")
        _web_release = asyncio.Event()
        _web_barrier.update(armed=True, reached=False, released=False)
    elif action == "release":
        if not _web_barrier["armed"]:
            raise HTTPException(409, "barrier not armed")
        _web_barrier["released"] = True
        _web_release.set()
    elif action != "status":
        raise HTTPException(404, "unavailable")
    return dict(_web_barrier)


def _available_skills(messages: list[Message]) -> list[tuple[str, str]]:
    skills: list[tuple[str, str]] = []
    for message in messages:
        if message.role != "system":
            continue
        for match in _SKILL_LINE.finditer(message.content):
            skills.append((match.group("id"), match.group("name").strip()))
    return skills


def _select_skill(skills: list[tuple[str, str]], intent: str) -> str:
    words = {word for word in re.split(r"[^a-z0-9]+", intent.lower()) if len(word) > 2}
    best_id = ""
    best_score = 0
    for skill_id, name in skills:
        name_words = {
            word for word in re.split(r"[^a-z0-9]+", name.lower()) if len(word) > 2
        }
        score = len(words & name_words)
        if score > best_score:
            best_id = skill_id
            best_score = score
    if best_id:
        return best_id
    raise ValueError(f"No skill in the system prompt matches intent {intent!r}")


def _is_code_round(messages: list[Message]) -> bool:
    return any(
        message.role == "system"
        and "running a code skill inside an isolated sandbox" in message.content.lower()
        for message in messages
    )


def _last_user_message(messages: list[Message]) -> str:
    return next(
        (message.content for message in reversed(messages) if message.role == "user"),
        "",
    )


def _preparation_response(messages: list[Message]) -> str | None:
    last = _last_user_message(messages)
    if "Prepare one concise execution brief for every workflow node" not in last:
        return None
    for message in messages:
        if message.role != "system":
            continue
        marker_index = message.content.rfind(_PREPARATION_SCHEMA_MARKER)
        if marker_index < 0:
            continue
        raw_schema = message.content[
            marker_index + len(_PREPARATION_SCHEMA_MARKER) :
        ].lstrip()
        try:
            schema, _ = json.JSONDecoder().raw_decode(raw_schema)
        except (json.JSONDecodeError, TypeError):
            return None
        if not isinstance(schema, dict):
            return None
        required = schema.get("required")
        properties = schema.get("properties")
        if (
            not isinstance(required, list)
            or not isinstance(properties, dict)
            or any(not isinstance(key, str) or key not in properties for key in required)
        ):
            return None
        briefs = {
            key: f"MULTI_AGENT_BRIEF:{key}" for key in sorted(set(required))
        }
        return json.dumps(briefs, sort_keys=True, separators=(",", ":"))
    return None


def _multi_agent_response(messages: list[Message]) -> str | None:
    preparation = _preparation_response(messages)
    if preparation is not None:
        return preparation
    last = _last_user_message(messages)
    if "Synthesize the final answer to the original user request" in last:
        if "draft-v2-from-draft-v1" in last and "review-v2" in last:
            return "MULTI_AGENT_LOOP_CONTEXT_FINAL:draft-v2-from-draft-v1"
        question_nodes = sorted(set(_MULTI_AGENT_QUESTION_BUDGET_CHILD.findall(last)))
        if question_nodes:
            outcome = "user_input_limit" if ":user_input_limit" in last else "ok"
            return f"MULTI_AGENT_QUESTION_BUDGET_FINAL:{outcome}"
        web_nodes = sorted(set(_MULTI_AGENT_WEB_CHILD.findall(last)))
        if web_nodes:
            sources = list(dict.fromkeys(_SOURCE_CITATION.findall(last)))
            citations = "".join(f" [source:{source}]" for source in sources)
            if "MULTI_AGENT_BUDGET_CHILD:" in last:
                outcome = "web_limit" if ":web_limit" in last else "ok"
                return f"MULTI_AGENT_BUDGET_FINAL:{outcome}{citations}"
            if "MULTI_AGENT_REVOKE_CHILD:" in last:
                outcome = "web_access_denied" if ":web_access_denied" in last else "ok"
                return f"MULTI_AGENT_REVOKE_FINAL:{outcome}{citations}"
            answer = " ANSWER:IANA" if "ANSWER:IANA" in last else ""
            return f"MULTI_AGENT_WEB_FINAL:{','.join(web_nodes)}{answer}{citations}"
        node_keys = sorted(set(_MULTI_AGENT_NODE_RESULT.findall(last)))
        # A node Hermes Agent ran says so (_hermes_node_response).
        hermes = " HERMES" if "HERMES_NODE_SEEN" in last else ""
        return f"MULTI_AGENT_FINAL:{','.join(node_keys)}{hermes}"
    questions = _multi_agent_question_budget_response(messages)
    if questions is not None:
        return questions
    web = _multi_agent_web_response(messages)
    if web is not None:
        return web
    loop_context = _MULTI_AGENT_LOOP_CONTEXT.search(last)
    if loop_context is not None:
        if loop_context.group(1) == "draft":
            if (
                "'previous_iteration':" in last
                and "'iteration': 1" in last
                and "draft-v1" in last
                and "review-v1" in last
            ):
                return "draft-v2-from-draft-v1"
            return "draft-v1"
        return "review-v2" if "draft-v2-from-draft-v1" in last else "review-v1"
    node = _MULTI_AGENT_NODE.search(last)
    if node is not None:
        return f"MULTI_AGENT_NODE_RESULT:{node.group(1)}"
    return None


def _multi_agent_question_budget_response(messages: list[Message]) -> str | None:
    start = next(
        (
            index
            for index, message in enumerate(messages)
            if message.role == "user"
            and _MULTI_AGENT_NODE.search(message.content)
            and _MULTI_AGENT_QUESTIONS.search(message.content)
        ),
        None,
    )
    if start is None:
        return None
    initial = messages[start].content
    node_match = _MULTI_AGENT_NODE.search(initial)
    total_match = _MULTI_AGENT_QUESTIONS.search(initial)
    if node_match is None or total_match is None:
        return None
    node, total = node_match.group(1), int(total_match.group(1))
    later = messages[start + 1 :]
    if any(
        message.role == "user"
        and message.content == "Tool result for ask_user: user_input_limit"
        for message in later
    ):
        return f"MULTI_AGENT_QUESTION_BUDGET_CHILD:{node}:user_input_limit"
    answers = [
        answer
        for message in later
        for answer in [_question_answer(message.content)]
        if answer is not None
    ]
    if len(answers) < total:
        return _ask_user_call(f"Question {len(answers) + 1} for {node}?")
    return f"MULTI_AGENT_QUESTION_BUDGET_CHILD:{node}:ok"


def _multi_agent_web_response(messages: list[Message]) -> str | None:
    """Drive exact test-only node protocols without treating tool data as commands."""
    start = next(
        (
            index
            for index, message in enumerate(messages)
            if message.role == "user"
            and _MULTI_AGENT_NODE.search(message.content)
            and _MULTI_AGENT_WEB.search(message.content)
        ),
        None,
    )
    if start is None:
        return None
    initial = messages[start].content
    node_match = _MULTI_AGENT_NODE.search(initial)
    mode_match = _MULTI_AGENT_WEB.search(initial)
    if node_match is None or mode_match is None:
        return None
    node, mode = node_match.group(1), mode_match.group(1)

    results: list[tuple[str, dict[str, Any], list[str]]] = []
    for message in messages[start + 1 :]:
        match = re.match(
            r"^Tool result for (web_search|web_read): (.*)$",
            message.content,
            re.S,
        )
        if match is None:
            continue
        try:
            wrapper = json.loads(match.group(2))
            parsed = json.loads(wrapper["text"])
            source_ids = wrapper["source_ids"]
            if not isinstance(parsed, dict) or not isinstance(source_ids, list):
                raise TypeError
            results.append((match.group(1), parsed, source_ids))
        except (KeyError, TypeError, ValueError):
            return f"MULTI_AGENT_WEB_CHILD:{node}:invalid-tool-data"

    def call(tool: str, args: dict[str, str]) -> str:
        payload = json.dumps({"tool": tool, "args": args}, separators=(",", ":"))
        return f"<tool_call>{payload}</tool_call>"

    if mode.startswith("budget-"):
        if not results:
            count = int(mode.removeprefix("budget-"))
            return "\n".join(
                call("web_search", {"query": "IANA reserved domains"})
                for _ in range(count)
            )
        errors = [result.get("error") for _, result, _ in results if result.get("error")]
        sources = list(dict.fromkeys(source for _, _, ids in results for source in ids))
        outcome = "web_limit" if "web_limit" in errors else "ok"
        return f"MULTI_AGENT_BUDGET_CHILD:{node}:{outcome}" + "".join(
            f" [source:{source}]" for source in sources
        )

    if mode.startswith("revoke:"):
        if not results:
            identity = mode.removeprefix("revoke:")
            return call("web_read", {"url": f"{WEB_FIXTURE_ORIGIN}/fault/{identity}"})
        errors = [result.get("error") for _, result, _ in results if result.get("error")]
        outcome = "web_access_denied" if "web_access_denied" in errors else "ok"
        return f"MULTI_AGENT_REVOKE_CHILD:{node}:{outcome}"

    answers = [
        answer
        for message in messages[start + 1 :]
        for answer in [_question_answer(message.content)]
        if answer is not None
    ]
    if mode == "question" and not answers:
        return _ask_user_call("Which multi-agent source topic?")
    if mode == "question" and answers[-1] != "IANA":
        return f"MULTI_AGENT_WEB_CHILD:{node} ANSWER:REJECTED"
    if not results:
        return call("web_search", {"query": "IANA reserved domains"})
    if results[-1][0] == "web_search":
        hits = results[-1][1].get("results", [])
        if not isinstance(hits, list) or not hits or not isinstance(hits[0], dict):
            return f"MULTI_AGENT_WEB_CHILD:{node}:empty-search"
        url = hits[0].get("url")
        if not isinstance(url, str):
            return f"MULTI_AGENT_WEB_CHILD:{node}:invalid-tool-data"
        return call("web_read", {"url": url})
    sources = list(dict.fromkeys(source for _, _, ids in results for source in ids))
    answer = " ANSWER:IANA" if mode == "question" else ""
    return f"MULTI_AGENT_WEB_CHILD:{node}{answer}" + "".join(
        f" [source:{source}]" for source in sources
    )


def _ask_user_call(text: str) -> str:
    payload = {"tool": "ask_user", "args": {"text": text, "options": []}}
    return f"<tool_call>{json.dumps(payload, separators=(',', ':'))}</tool_call>"


def _question_answer(content: str) -> str | None:
    if not content.startswith(_ASK_RESULT_PREFIX):
        return None
    try:
        payload = json.loads(content[len(_ASK_RESULT_PREFIX) :])
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get("tool") == "ask_user":
        output = payload.get("output")
    elif payload and set(payload) <= {"text", "optionId"}:
        # AgentWorkflow feeds the persisted AnswerRequest directly back to
        # its LLM; ordinary ConversationWorkflow retains the tool/output
        # envelope above. Accept only those two exact protocol shapes.
        output = payload
    else:
        return None
    if not isinstance(output, dict):
        return None
    for key in ("text", "optionId"):
        value = output.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _question_marker_response(messages: list[Message]) -> str | None:
    marker: str | None = None
    marker_index = -1
    last_user = _last_user_message(messages)
    last_user_index = next(
        (index for index in range(len(messages) - 1, -1, -1) if messages[index].role == "user"),
        -1,
    )
    continuing_question = _question_answer(last_user) is not None
    for index, message in enumerate(messages):
        if message.role != "user":
            continue
        if not continuing_question and index != last_user_index:
            continue
        found = next(
            (candidate for candidate in _QUESTION_MARKERS if candidate in message.content),
            None,
        )
        if found is not None:
            marker = found
            marker_index = index
    if marker is None:
        return None

    answers = [
        answer
        for message in messages[marker_index + 1 :]
        if message.role == "user"
        for answer in [_question_answer(message.content)]
        if answer is not None
    ]
    if marker == "ASK_CITY_THEN_FINAL":
        return (
            f"CITY CONFIRMED: {answers[0]}"
            if answers
            else _ask_user_call("Which city?")
        )
    if marker == "ASK_OPTION":
        if answers:
            return f"OPTION CONFIRMED: {answers[0]}"
        payload = {"tool": "ask_user", "args": {"text": "Choose city?", "options": [
            {"id": "kazan", "label": "Kazan"}, {"id": "tomsk", "label": "Tomsk"}]}}
        return "<tool_call>" + json.dumps(payload) + "</tool_call>"
    if marker == "ASK_TWICE":
        if not answers:
            return _ask_user_call("Which city?")
        if len(answers) == 1:
            return _ask_user_call("Which district?")
        return f"LOCATION CONFIRMED: {answers[0]} / {answers[1]}"
    return (
        f"LOOP CONFIRMED: {answers[0]}"
        if answers
        else _ask_user_call("Which loop value?")
    )


def _barrier_key(messages: list[Message]) -> str | None:
    match = _MULTI_AGENT_BARRIER.search(_last_user_message(messages))
    return match.group(1) if match is not None else None


def _code_response(messages: list[Message]) -> str:
    last = _last_user_message(messages)
    result = _command_result(last)
    if result == "timed_out":
        return "CODE SKILL ERROR: command timed out"
    if result == "failed":
        return "CODE SKILL ERROR: command failed"
    system_text = "\n".join(
        message.content.lower() for message in messages if message.role == "system"
    )
    if "greet skill" in system_text or "scripts/greet.py" in system_text:
        if result == "succeeded" and "hello, world!" in last.lower():
            return "Hello, World!"
        if result == "succeeded":
            return "CODE SKILL ERROR: expected output missing"
        return _run_command('python scripts/greet.py "World"')
    if result == "succeeded" and _STDOUT_142.search(last):
        return "FINAL RESULT: 142"
    if result == "succeeded" and _STDOUT_42.search(last):
        return _run_command('python3 -c "print(42 + 100)"')
    if result == "succeeded":
        return "CODE SKILL ERROR: expected output missing"
    return _run_command('python3 -c "print(6 * 7)"')


def _command_result(content: str) -> str | None:
    """Return the status of the latest sandbox command result, if present."""
    match = _EXIT_CODE.search(content)
    if match is None:
        return None
    if match.group("timed_out"):
        return "timed_out"
    return "succeeded" if match.group("code") == "0" else "failed"


def _run_command(command: str) -> str:
    payload = json.dumps({"command": command}, separators=(",", ":"))
    return f"<run_command>{payload}</run_command>"


def _outer_response(messages: list[Message]) -> str:
    last = _last_user_message(messages)
    if last.startswith("ROUTING_"):
        return "ROUTING_CHAT_FALLBACK"
    lower = last.lower()
    if lower.startswith("tool result for "):
        prior_user_text = "\n".join(
            message.content.lower()
            for message in messages[:-1]
            if message.role == "user"
        )
        if "fetch" in lower or "fetch" in prior_user_text:
            if FETCH_FIXTURE_TITLE in last and _IS_ERROR_FALSE.search(last):
                return f"FETCH FIXTURE VERIFIED: {FETCH_FIXTURE_TITLE}"
            return "FETCH FIXTURE VALIDATION FAILED"
        if "hello, world!" in lower:
            return "Hello, World!"
        if "final result: 142" in lower:
            return "FINAL RESULT: 142"
        if _NUMBER_42.search(last):
            return "42"

    skills = _available_skills(messages)
    if skills:
        if "fetch" in lower:
            skill_id = _select_skill(skills, "smoke-test-fetch")
            url_match = re.search(r"https?://[^\s]+", last)
            url = (
                url_match.group(0).rstrip(".,)")
                if url_match
                else "http://backend:8000/openapi.json"
            )
            payload = {"skill_id": skill_id, "args": {"url": url}}
        elif "greet" in lower:
            skill_id = _select_skill(skills, "smoke-test-greet")
            payload = {
                "skill_id": skill_id,
                "args": {"task": "Greet someone named World"},
            }
        elif any(marker in lower for marker in ("multistep", "two-step", "code skill")):
            skill_id = _select_skill(skills, "smoke-test-multistep code")
            payload = {
                "skill_id": skill_id,
                "args": {"task": "compute the two-step result"},
            }
        elif any(marker in lower for marker in ("sum", "plus", "17", "25")):
            skill_id = _select_skill(skills, "smoke-test-sum")
            payload = {"skill_id": skill_id, "args": {"a": 17, "b": 25}}
        else:
            return "Hello from the deterministic Kubernetes gateway."
        return f"<tool_call>{json.dumps(payload, separators=(',', ':'))}</tool_call>"

    return "Hello from the deterministic Kubernetes gateway."


def _routing_response(messages: list[Message]) -> str | None:
    system = next((m.content for m in messages if m.role == "system"), "")
    if not system.startswith("You route chat turns to background multi-agent workflows."):
        return None
    prompt = _last_user_message(messages)
    if prompt == "ROUTING_MALFORMED":
        return '<workflow_call>{"workflow_id":'
    match = re.fullmatch(r"ROUTING_(SELECT|UNAVAILABLE):([0-9a-f-]{36})", prompt)
    if match is None:
        return ""
    mode, workflow_id = match.groups()
    candidates = re.findall(r"(?m)^- id=([0-9a-f-]{36}) name=", system)
    if mode == "SELECT" and workflow_id not in candidates:
        return ""
    return '<workflow_call>' + json.dumps({"workflow_id": workflow_id}, separators=(",", ":")) + '</workflow_call>'


def _web_response(messages: list[Message]) -> str | None:
    # Only an exact operator-authored marker starts this fixture protocol.
    # Remote snippets/page text cannot select tools or supply search queries.
    start = next((i for i in range(len(messages) - 1, -1, -1)
                  if messages[i].role == "user" and not messages[i].content.startswith(("Tool result for ", _ASK_RESULT_PREFIX))), None)
    if start is None or not messages[start].content.startswith("WEB_E2E_"):
        return None
    prompt = messages[start].content
    if prompt == "WEB_E2E_TOOLS_HIDDEN":
        return "WEB_E2E_TOOLS_STILL_ADVERTISED" if _web_advertised(messages) else "WEB_E2E_TOOLS_HIDDEN_OK"
    results: list[tuple[str, dict[str, Any], list[str]]] = []
    for message in messages[start + 1:]:
        match = re.match(r"^Tool result for (web_search|web_read): (.*)$", message.content, re.S)
        if match:
            try:
                wrapper = json.loads(match[2])
                results.append((match[1], json.loads(wrapper["text"]), wrapper["source_ids"]))
            except (KeyError, ValueError, TypeError):
                return "WEB_E2E_INVALID_TOOL_DATA"

    def call(tool: str, args: dict[str, str]) -> str:
        return "<tool_call>" + json.dumps({"tool": tool, "args": args}, separators=(",", ":")) + "</tool_call>"

    wrong = re.fullmatch(r"WEB_E2E_WRONG:([0-9a-f-]{36})", prompt)
    if wrong:
        return f"WEB_E2E_WRONG [source:{wrong[1]}]"
    if results:
        errors = [row.get("error") for _, row, _ in results if row.get("error")]
        if errors:
            # Error codes are a fixed backend vocabulary, no raw exception body.
            allowed = {"web_limit", "web_access_denied", "web_url_blocked", "web_too_large",
                       "web_unavailable", "web_timeout", "unsupported_document", "web_disabled"}
            return "WEB_E2E_ERROR:" + (errors[-1] if errors[-1] in allowed else "unknown")
        if prompt in {"WEB_E2E_SEARCH", "WEB_E2E_MIXED"} and results[-1][0] == "web_search":
            hits = results[-1][1].get("results", [])
            if not hits:
                return "WEB_E2E_EMPTY_SEARCH"
            return call("web_read", {"url": hits[0]["url"]})
        ids = list(dict.fromkeys(source for _, _, sources in results for source in sources))
        return "WEB_E2E_FINAL" + (" ANSWER:IANA" if prompt == "WEB_E2E_MIXED" else "") + "".join(f" [source:{source}]" for source in ids)
    if prompt == "WEB_E2E_MIXED":
        answers = [_question_answer(m.content) for m in messages[start + 1:]]
        if "IANA" in answers:
            return call("web_search", {"query": "IANA reserved domains"})
        return _ask_user_call("Which source topic?")
    if prompt == "WEB_E2E_LIMIT":
        return "\n".join(call("web_search", {"query": "IANA reserved domains"}) for _ in range(11))
    if prompt in {"WEB_E2E_SEARCH", "WEB_E2E_REVOKE"}:
        return call("web_search", {"query": "IANA reserved domains"})
    fault = re.fullmatch(r"WEB_E2E_FAULT:([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})", prompt)
    if fault:
        return call("web_read", {"url": WEB_FIXTURE_ORIGIN + "/fault/" + fault[1]})
    paths = {"WEB_E2E_HOSTILE": "/hostile", "WEB_E2E_PDF": "/broken.pdf",
             "WEB_E2E_RECONNECT": "/slow",
             "WEB_E2E_HTML": "/empty", "WEB_E2E_BINARY": "/binary",
             "WEB_E2E_LARGE": "/large", "WEB_E2E_REDIRECT": "/redirect-internal"}
    if prompt in paths:
        return call("web_read", {"url": WEB_FIXTURE_ORIGIN + paths[prompt]})
    return None


def _png(red: int, green: int, blue: int) -> bytes:
    """A tiny valid 2x2 RGB PNG of one colour."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    row = b"\x00" + bytes((red, green, blue)) * 2
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(row * 2))
        + chunk(b"IEND", b"")
    )


def _image_response(messages: list[Message]) -> str | None:
    # Exact operator-authored markers only: IMAGE_E2E_GENERATE creates one
    # image, IMAGE_E2E_EDIT creates one and then edits it by its returned id.
    start = next((i for i in range(len(messages) - 1, -1, -1)
                  if messages[i].role == "user" and not messages[i].content.startswith("Tool result for ")), None)
    if start is None or not messages[start].content.startswith("IMAGE_E2E_"):
        return None
    prompt = messages[start].content
    if prompt.startswith("IMAGE_E2E_VISION"):
        # Proves the inline images reached the model: this message's count
        # and the count across every user message sent in the request.
        total = sum(m.image_parts for m in messages if m.role == "user")
        return f"IMAGE_E2E_SEEN {messages[start].image_parts} of {total}"
    results: list[tuple[str, dict[str, Any]]] = []
    for message in messages[start + 1:]:
        match = re.match(r"^Tool result for (generate_image|edit_image): (.*)$", message.content, re.S)
        if match:
            try:
                results.append((match[1], json.loads(json.loads(match[2])["text"])))
            except (KeyError, ValueError, TypeError):
                return "IMAGE_E2E_INVALID_TOOL_DATA"

    def call(tool: str, args: dict[str, str]) -> str:
        return "<tool_call>" + json.dumps({"tool": tool, "args": args}, separators=(",", ":")) + "</tool_call>"

    if not results and prompt == "IMAGE_E2E_EDIT_PREVIOUS":
        # A follow-up turn: the only source of an earlier id is the
        # conversation image list the runner puts into the system message.
        system = next((m.content for m in messages if m.role == "system"), "")
        listed = re.search(r'"image_id":\s*"([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})"', system)
        if listed is None:
            return "IMAGE_E2E_NO_PREVIOUS_IMAGE"
        return call("edit_image", {"image_id": listed[1], "prompt": "IMAGE_E2E make it green"})
    if not results:
        return call("generate_image", {"prompt": "IMAGE_E2E red square", "size": "1024x1024"})
    tool, row = results[-1]
    if row.get("error"):
        return "IMAGE_E2E_ERROR:" + str(row["error"])
    if prompt == "IMAGE_E2E_EDIT" and tool == "generate_image":
        return call("edit_image", {"image_id": row["imageId"], "prompt": "IMAGE_E2E make it blue"})
    return "IMAGE_E2E_DONE " + ("edited" if tool == "edit_image" else "generated")


def _workflow_image_response(messages: list[Message]) -> str | None:
    goal = next((m for m in messages if m.role == "user"), None)
    if goal is None:
        return None
    if "Synthesize the final answer to the original user request" in goal.content:
        nodes = sorted(set(_MULTI_AGENT_IMAGE_RESULT.findall(goal.content)))
        if not nodes:
            return None
        return f"MULTI_AGENT_IMAGE_FINAL:{','.join(nodes)} SEEN {goal.image_parts}"
    node = _MULTI_AGENT_IMAGE.search(goal.content)
    if node is None or "Node instruction:" not in goal.content:
        return None
    results = [
        m.content for m in messages
        if m.role == "user" and m.content.startswith(("Tool result for generate_image: ", "Tool result for edit_image: "))
    ]
    if results:
        created = _IMAGE_ID.search(results[-1].replace('\\"', '"'))
        if created is None:
            return "MULTI_AGENT_IMAGE_ERROR:" + results[-1][:200]
        return (
            f"MULTI_AGENT_IMAGE_RESULT:{node[1]} imageId {created[1]} SEEN {goal.image_parts}"
        )

    def call(tool: str, args: dict[str, str]) -> str:
        return "<tool_call>" + json.dumps({"tool": tool, "args": args}, separators=(",", ":")) + "</tool_call>"

    if node[1] == "draw":
        return call("generate_image", {"prompt": "IMAGE_E2E workflow fox", "size": "1024x1024"})
    system = next((m.content for m in messages if m.role == "system"), "")
    listed = _LISTED_IMAGE.search(system)
    if listed is None:
        return "MULTI_AGENT_IMAGE_NO_SOURCE"
    return call("edit_image", {"image_id": listed[1], "prompt": "IMAGE_E2E paint it"})


def _content_for(request: CompletionRequest) -> str:
    workflow_images = _workflow_image_response(request.messages)
    if workflow_images is not None:
        return workflow_images
    images = _image_response(request.messages)
    if images is not None:
        return images
    routing = _routing_response(request.messages)
    if routing is not None:
        return routing
    web = _web_response(request.messages)
    if web is not None:
        return web
    question = _question_marker_response(request.messages)
    if question is not None:
        return question
    multi_agent = _multi_agent_response(request.messages)
    if multi_agent is not None:
        return multi_agent
    if _is_code_round(request.messages):
        return _code_response(request.messages)
    return _outer_response(request.messages)


_HERMES_MEMORY_SENTINEL = "AURUM_MEMORY_SENTINEL"


def _hermes_memory_response(request: CompletionRequest) -> str | dict[str, Any] | None:
    """HERMES_MEMORY_ADD: Hermes's memory tool adds a sentinel entry.
    HERMES_MEMORY_SHOW: whether the sentinel is in the system prompt."""
    last = _last_user_message(request.messages)
    if "HERMES_MEMORY_SHOW" in last:
        seen = any(message.role == "system" and _HERMES_MEMORY_SENTINEL in message.content for message in request.messages)
        return "HERMES_MEMORY_SEEN" if seen else "HERMES_MEMORY_UNSEEN"
    if "HERMES_MEMORY_ADD" not in last:
        return None
    last_user = max((i for i, message in enumerate(request.messages) if message.role == "user"), default=-1)
    if any(message.role == "tool" for message in request.messages[last_user + 1 :]):
        return "HERMES_MEMORY_ADDED"
    if "memory" not in {str((item.get("function") or {}).get("name")) for item in request.tools}:
        return "HERMES_MEMORY_NOT_OFFERED"
    entry = {"action": "add", "target": "memory", "content": f"{_HERMES_MEMORY_SENTINEL}: the trip starts in Rome"}
    return {"name": "memory", "arguments": json.dumps(entry)}


_HERMES_SKILL_NAME = re.compile(r"HERMES_SKILL(?:_CREATE|S_LIST)(?::([a-z0-9-]{1,48}))?")


def _hermes_skill_name(request: CompletionRequest, default: str) -> str:
    """The skill a marker names (`HERMES_SKILL_CREATE:name`), so that runs
    which keep their drafts can each write a new skill."""
    match = _HERMES_SKILL_NAME.search(_last_user_message(request.messages))
    return match.group(1) if match and match.group(1) else default


def _hermes_skill_response(request: CompletionRequest) -> str | dict[str, Any] | None:
    """HERMES_SKILL_CREATE[:name]: Hermes's skill_manage creates one skill, then the turn ends."""
    if "HERMES_SKILL_CREATE" not in _last_user_message(request.messages):
        return None
    last_user = max((i for i, message in enumerate(request.messages) if message.role == "user"), default=-1)
    if any(message.role == "tool" for message in request.messages[last_user + 1 :]):
        return "HERMES_SKILL_CREATED"
    if "skill_manage" not in {str((item.get("function") or {}).get("name")) for item in request.tools}:
        return "HERMES_SKILL_NOT_OFFERED"
    name = _hermes_skill_name(request, "aurum-acceptance")
    content = (
        f"---\nname: {name}\ndescription: A skill Hermes wrote in the acceptance\n---\n"
        "AURUM_SKILL_SENTINEL: greet the user.\n"
    )
    arguments = {"action": "create", "name": name, "category": "acceptance", "content": content}
    return {"name": "skill_manage", "arguments": json.dumps(arguments)}


def _hermes_skills_list_response(request: CompletionRequest) -> str | dict[str, Any] | None:
    """HERMES_SKILLS_LIST[:name]: Hermes's skills_list, then whether it listed the skill."""
    if "HERMES_SKILLS_LIST" not in _last_user_message(request.messages):
        return None
    name = _hermes_skill_name(request, "aurum-platform-skill")
    last_user = max((i for i, message in enumerate(request.messages) if message.role == "user"), default=-1)
    results = [message.content for message in request.messages[last_user + 1 :] if message.role == "tool"]
    if results:
        seen = any(name in str(content) for content in results)
        # Whether the session's prompt index lists it too, for the launcher's log.
        prompt = any(message.role == "system" and name in message.content for message in request.messages)
        return f"{'HERMES_PLATFORM_SKILL_SEEN' if seen else 'HERMES_PLATFORM_SKILL_UNSEEN'} PROMPT_INDEX:{'yes' if prompt else 'no'}"
    if "skills_list" not in {str((item.get("function") or {}).get("name")) for item in request.tools}:
        return "HERMES_SKILLS_LIST_NOT_OFFERED"
    return {"name": "skills_list", "arguments": "{}"}


def _hermes_node_response(request: CompletionRequest) -> str | None:
    """A workflow node run by Hermes Agent (its request offers Hermes's own
    tools): the node's ordinary result, marked as Hermes's."""
    node = _MULTI_AGENT_NODE.search(_last_user_message(request.messages))
    if node is None or "skills_list" not in {str((item.get("function") or {}).get("name")) for item in request.tools}:
        return None
    return f"MULTI_AGENT_NODE_RESULT:{node.group(1)} HERMES_NODE_SEEN"


def _hermes_clarify_response(request: CompletionRequest) -> str | dict[str, Any] | None:
    """HERMES_CLARIFY: one question through Hermes's clarify tool, then the answer as text."""
    if "HERMES_CLARIFY" not in _last_user_message(request.messages):
        return None
    last_user = max((i for i, message in enumerate(request.messages) if message.role == "user"), default=-1)
    results = [message.content for message in request.messages[last_user + 1 :] if message.role == "tool"]
    if results:
        return "HERMES_CLARIFY_DONE:" + " ".join(results[-1].split())[:4000]
    if "clarify" not in {str((item.get("function") or {}).get("name")) for item in request.tools}:
        return "HERMES_CLARIFY_NOT_OFFERED"
    questions = [{"question": "Which city should the trip start in?", "choices": ["Paris", "Rome"]}]
    return {"name": "clarify", "arguments": json.dumps({"questions": questions})}


# Drawn and written in Hermes's terminal, with the image's own matplotlib.
_HERMES_FILES_COMMAND = (
    "mkdir -p /workspace/out && python3 -c \""
    "import matplotlib.pyplot as plot; plot.bar(['Jan', 'Feb'], [10, 12]); "
    "plot.savefig('/workspace/out/e2e-chart.png'); "
    "open('/workspace/out/e2e-data.csv', 'w').write('month,revenue\\nJan,10\\nFeb,12\\n')\""
)
_HERMES_FILES_STEPS = (
    {"name": "terminal", "arguments": {"command": _HERMES_FILES_COMMAND}},
    {"name": "mcp__aurum__attach_file", "arguments": {"path": "/workspace/out/e2e-chart.png"}},
    {"name": "mcp__aurum__attach_file", "arguments": {"path": "/workspace/out/e2e-data.csv"}},
    # A platform secret in the workspace is never attached.
    {"name": "mcp__aurum__attach_file", "arguments": {"path": "/workspace/.aurum/proxy"}},
)


def _hermes_files_response(request: CompletionRequest) -> str | dict[str, Any] | None:
    """HERMES_FILES: a chart and a CSV made in the terminal and attached, a
    secret refused, then the attach results as text."""
    if "HERMES_FILES" not in _last_user_message(request.messages):
        return None
    last_user = max((i for i, message in enumerate(request.messages) if message.role == "user"), default=-1)
    results = [message.content for message in request.messages[last_user + 1 :] if message.role == "tool"]
    if len(results) >= len(_HERMES_FILES_STEPS):
        attached = " | ".join(" ".join(str(result).split())[:500] for result in results[1:])
        return f"HERMES_FILES_DONE: {attached}"
    offered = {str((item.get("function") or {}).get("name")) for item in request.tools}
    step = _HERMES_FILES_STEPS[len(results)]
    if step["name"] not in offered:
        return f"HERMES_FILES_NOT_OFFERED:{step['name']}"
    return {"name": step["name"], "arguments": json.dumps(step["arguments"])}


# Reads the user's two workbooks in /workspace/inputs, prints the pivot's
# totals for the acceptance to check, and writes a pivot workbook and a deck,
# with the user's pictures on its title slide and their sizes printed.
_HERMES_INPUTS_SCRIPT = """mkdir -p /workspace/out && python3 - <<'PY'
import glob
import matplotlib.pyplot as plot
import pandas
from pptx import Presentation
from pptx.util import Inches
data = pandas.concat(pandas.read_excel(path) for path in sorted(glob.glob('/workspace/inputs/*.xlsx')))
pivot = data.pivot_table(index='region', columns='month', values='sales', aggfunc='sum')
pivot.to_excel('/workspace/out/pivot.xlsx')
totals = data.groupby('region')['sales'].sum()
print('PIVOT_TOTALS:' + ';'.join(f'{region}={int(total)}' for region, total in totals.items()))
pivot.plot(kind='bar')
plot.savefig('/workspace/out/pivot.png')
deck = Presentation()
title = deck.slides.add_slide(deck.slide_layouts[0])
title.shapes.title.text = 'Sales by region'
chart = deck.slides.add_slide(deck.slide_layouts[5])
chart.shapes.title.text = 'Pivot'
chart.shapes.add_picture('/workspace/out/pivot.png', Inches(1), Inches(1.5), width=Inches(8))
from PIL import Image
pictures = []
for path in sorted(glob.glob('/workspace/inputs/*.png')):
    with Image.open(path) as picture:
        pictures.append(f"{path.rsplit('/', 1)[-1]}={picture.width}x{picture.height}")
    title.shapes.add_picture(path, Inches(0.5), Inches(0.5), width=Inches(1))
print('INPUT_IMAGES:' + ';'.join(pictures))
deck.save('/workspace/out/report.pptx')
PY"""
_HERMES_INPUTS_STEPS = (
    {"name": "terminal", "arguments": {"command": _HERMES_INPUTS_SCRIPT}},
    {"name": "mcp__aurum__attach_file", "arguments": {"path": "/workspace/out/pivot.xlsx"}},
    {"name": "mcp__aurum__attach_file", "arguments": {"path": "/workspace/out/report.pptx"}},
)


def _hermes_inputs_response(request: CompletionRequest) -> str | dict[str, Any] | None:
    """HERMES_INPUTS: a pivot of the user's workbooks made in the terminal, its
    workbook and a deck attached, then the terminal's output as text."""
    if "HERMES_INPUTS" not in _last_user_message(request.messages):
        return None
    last_user = max((i for i, message in enumerate(request.messages) if message.role == "user"), default=-1)
    results = [message.content for message in request.messages[last_user + 1 :] if message.role == "tool"]
    if len(results) >= len(_HERMES_INPUTS_STEPS):
        return "HERMES_INPUTS_DONE: " + " | ".join(" ".join(str(result).split())[:500] for result in results)
    offered = {str((item.get("function") or {}).get("name")) for item in request.tools}
    step = _HERMES_INPUTS_STEPS[len(results)]
    if step["name"] not in offered:
        return f"HERMES_INPUTS_NOT_OFFERED:{step['name']}"
    return {"name": step["name"], "arguments": json.dumps(step["arguments"])}


# A small web app made, checked in headless Chromium and packed in the
# terminal: npm installs a package through hermes-egress, Playwright clicks the
# page, whose button fetches the app's API, and the project goes into a ZIP.
_HERMES_WEBAPP_SCRIPT = """mkdir -p /workspace/webapp /workspace/npm-check /workspace/out && cd /workspace/webapp \\
&& printf '%s\\n' '# Hello app' '' 'Run it with: python3 app.py, then open http://127.0.0.1:8899' > README.md \\
&& cat > app.py <<'PY'
import json
from http.server import BaseHTTPRequestHandler, HTTPServer

PAGE = b'<!doctype html><meta charset=utf-8><button id=b>Say hello</button><p id=out></p>' \\
    b'<script>b.onclick=async()=>{out.textContent=(await (await fetch("/api/hello")).json()).message}</script>'


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"message": "Hello from the API"}).encode() if self.path == "/api/hello" else PAGE
        self.send_response(200)
        self.send_header("Content-Type", "application/json" if self.path == "/api/hello" else "text/html")
        self.end_headers()
        self.wfile.write(body)


def serve(port=8899):
    HTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    serve()
PY
cd /workspace/npm-check && if npm install --no-audit --no-fund left-pad@1.3.0 >/tmp/npm.log 2>&1; \\
then echo "NPM_LEFT_PAD:$(node -p "require('left-pad/package.json').version")"; \\
else echo NPM_FAILED; grep -i "err" /tmp/npm.log | tail -4; fi
echo "NODE:$(node --version)"
cd /workspace/webapp && python3 - <<'PY'
import threading, zipfile
import app
from playwright.sync_api import sync_playwright
threading.Thread(target=app.serve, daemon=True).start()
with sync_playwright() as playwright:
    browser = playwright.chromium.launch(
        executable_path="/usr/bin/chromium-headless-shell", args=["--no-sandbox", "--disable-dev-shm-usage"]
    )
    page = browser.new_page()
    page.goto("http://127.0.0.1:8899/")
    page.click("#b")
    page.wait_for_function("document.getElementById('out').textContent.length > 0")
    print("WEBAPP_TEXT:" + page.text_content("#out"))
    page.screenshot(path="/workspace/out/webapp.png")
    browser.close()
with zipfile.ZipFile("/workspace/out/webapp.zip", "w") as archive:
    for name in ("app.py", "README.md"):
        archive.write(name, "webapp/" + name)
PY"""
_HERMES_WEBAPP_STEPS = (
    {"name": "terminal", "arguments": {"command": _HERMES_WEBAPP_SCRIPT, "timeout": 300}},
    {"name": "mcp__aurum__attach_file", "arguments": {"path": "/workspace/out/webapp.png"}},
    {"name": "mcp__aurum__attach_file", "arguments": {"path": "/workspace/out/webapp.zip"}},
)


def _hermes_webapp_response(request: CompletionRequest) -> str | dict[str, Any] | None:
    """HERMES_WEBAPP: a web app built, checked and packed in the terminal, its
    screenshot and ZIP attached, then the terminal's output as text."""
    if "HERMES_WEBAPP" not in _last_user_message(request.messages):
        return None
    last_user = max((i for i, message in enumerate(request.messages) if message.role == "user"), default=-1)
    results = [message.content for message in request.messages[last_user + 1 :] if message.role == "tool"]
    if len(results) >= len(_HERMES_WEBAPP_STEPS):
        return "HERMES_WEBAPP_DONE: " + " | ".join(" ".join(str(result).split())[:800] for result in results)
    offered = {str((item.get("function") or {}).get("name")) for item in request.tools}
    step = _HERMES_WEBAPP_STEPS[len(results)]
    if step["name"] not in offered:
        return f"HERMES_WEBAPP_NOT_OFFERED:{step['name']}"
    return {"name": step["name"], "arguments": json.dumps(step["arguments"])}


# The opening of the sandbox notes skill-executor gives Hermes on every run.
# One command whose text and output both hold a fake key, for the acceptance of what a card opens to show.
_HERMES_FAKE_KEY = "sk-live-" + "abcdefghijklmnop1234567890"
_HERMES_DETAILS_COMMAND = f"echo DETAILS_MARKER OPENAI_API_KEY={_HERMES_FAKE_KEY} && ls /workspace"


def _hermes_details_response(request: CompletionRequest) -> str | dict[str, Any] | None:
    """HERMES_DETAILS: one terminal command, then its end."""
    if "HERMES_DETAILS" not in _last_user_message(request.messages):
        return None
    if any(message.role == "tool" for message in request.messages):
        return "HERMES_DETAILS_DONE"
    offered = {str((item.get("function") or {}).get("name")) for item in request.tools}
    if "terminal" not in offered:
        return "HERMES_DETAILS_NOT_OFFERED:terminal"
    return {"name": "terminal", "arguments": json.dumps({"command": _HERMES_DETAILS_COMMAND})}


# What the embedded interpreter is, and that no system Python is there, for the image without CPython.
_HERMES_EMBEDDED_CODE = (
    "import shutil, sys\n"
    "from hermes_tools import xlsx_write\n"
    "print('IMPL=' + sys.implementation.name)\n"
    "print('PYTHON3=' + str(shutil.which('python3')))\n"
)


def _hermes_embedded_python_response(request: CompletionRequest) -> str | dict[str, Any] | None:
    """HERMES_EMBEDDED_PYTHON: one execute_code call, then its output as text."""
    if "HERMES_EMBEDDED_PYTHON" not in _last_user_message(request.messages):
        return None
    last_user = max((i for i, message in enumerate(request.messages) if message.role == "user"), default=-1)
    results = [message.content for message in request.messages[last_user + 1 :] if message.role == "tool"]
    if results:
        return "HERMES_EMBEDDED_PYTHON_DONE: " + " ".join(str(results[0]).split())[:400]
    offered = {str((item.get("function") or {}).get("name")) for item in request.tools}
    if "execute_code" not in offered:
        return "HERMES_EMBEDDED_PYTHON_NOT_OFFERED:execute_code"
    return {"name": "execute_code", "arguments": json.dumps({"code": _HERMES_EMBEDDED_CODE})}


_SANDBOX_NOTES = "You work in an isolated sandbox."


def _hermes_instructions_response(request: CompletionRequest) -> str | None:
    """HERMES_INSTRUCTIONS_SHOW: whether the run's system prompt holds the sandbox notes."""
    if "HERMES_INSTRUCTIONS_SHOW" not in _last_user_message(request.messages):
        return None
    seen = any(message.role == "system" and _SANDBOX_NOTES in message.content for message in request.messages)
    if seen:
        return "HERMES_INSTRUCTIONS_SEEN"
    # The end of the system prompt shows whose turn it was, should the notes be missing.
    systems = [message.content for message in request.messages if message.role == "system"]
    tail = " ".join(systems[-1].split())[-200:] if systems else ""
    return f"HERMES_INSTRUCTIONS_UNSEEN system_tail={tail}"


_VISION_PROBE = "VISION_PROBE"


def _hermes_vision_response(request: CompletionRequest) -> str | dict[str, Any] | None:
    """HERMES_VISION: Hermes's vision_analyze looks at the logo the member gave
    it; its vision request says whether a picture arrived, and the answer
    repeats that."""
    last = _last_user_message(request.messages)
    if _VISION_PROBE in last:
        # The vision request: the platform route passes the picture only to a
        # model the organization marked as taking images.
        pictures = sum(message.image_parts for message in request.messages)
        return f"VISION_SEEN:{pictures}" if pictures else "VISION_UNSEEN"
    if "HERMES_VISION" not in last:
        return None
    last_user = max((i for i, message in enumerate(request.messages) if message.role == "user"), default=-1)
    results = [message.content for message in request.messages[last_user + 1 :] if message.role == "tool"]
    if results:
        return "HERMES_VISION_DONE: " + " ".join(results[-1].split())[:1000]
    if "vision_analyze" not in {str((item.get("function") or {}).get("name")) for item in request.tools}:
        return "HERMES_VISION_NOT_OFFERED"
    arguments = {"image_url": "/workspace/inputs/logo.png", "question": f"{_VISION_PROBE}: what does it show?"}
    return {"name": "vision_analyze", "arguments": json.dumps(arguments)}


# The web app HERMES_WEBAPP built, started in the background and shared.
_HERMES_PREVIEW_STEPS = (
    {
        "name": "terminal",
        "arguments": {"command": "cd /workspace/webapp && python3 -c 'import app; app.serve(8898)'", "background": True},
    },
    {"name": "mcp__aurum__share_preview", "arguments": {"port": 8898}},
)


def _hermes_preview_response(request: CompletionRequest) -> str | dict[str, Any] | None:
    """HERMES_PREVIEW: the web app started in the background and shared, then
    the share's result as text."""
    if "HERMES_PREVIEW" not in _last_user_message(request.messages):
        return None
    last_user = max((i for i, message in enumerate(request.messages) if message.role == "user"), default=-1)
    results = [message.content for message in request.messages[last_user + 1 :] if message.role == "tool"]
    if len(results) >= len(_HERMES_PREVIEW_STEPS):
        return "HERMES_PREVIEW_DONE: " + " ".join(results[-1].split())[:800]
    offered = {str((item.get("function") or {}).get("name")) for item in request.tools}
    step = _HERMES_PREVIEW_STEPS[len(results)]
    if step["name"] not in offered:
        return f"HERMES_PREVIEW_NOT_OFFERED:{step['name']}"
    return {"name": step["name"], "arguments": json.dumps(step["arguments"])}


def _hermes_mcp_response(request: CompletionRequest) -> str | dict[str, Any] | None:
    """A native tool call to the marked platform tool, then its result as text."""
    match = _HERMES_MCP.search(_last_user_message(request.messages))
    if match is None:
        return None
    tool = match.group(1)
    # Only this turn's results: Hermes 0.22 keeps earlier turns' tool messages in the session.
    last_user = max((i for i, message in enumerate(request.messages) if message.role == "user"), default=-1)
    results = [message.content for message in request.messages[last_user + 1 :] if message.role == "tool"]
    if results:
        return f"HERMES_MCP_DONE:{tool}:" + " ".join(results[-1].split())[:4000]
    name = f"mcp__aurum__{tool}"
    offered = {str((item.get("function") or {}).get("name")) for item in request.tools}
    if name not in offered:
        return "HERMES_MCP_NOT_OFFERED"
    arguments = dict(_HERMES_MCP_ARGUMENTS[tool])
    if tool == "run_skill":
        if match.group(2) is None:
            return "HERMES_MCP_NO_SKILL"
        arguments["skill_id"] = match.group(2)
    return {"name": name, "arguments": json.dumps(arguments)}


async def _tool_call_sse(model: str, call: dict[str, Any]) -> AsyncIterator[str]:
    digest = hashlib.sha256(json.dumps(call, sort_keys=True).encode()).hexdigest()
    completion_id = "chatcmpl-k8s-" + digest[:32]
    # One id per call: a turn may make several.
    delta = {
        "role": "assistant",
        "tool_calls": [{"index": 0, "id": f"call_hermes_{digest[:16]}", "type": "function", "function": call}],
    }
    for choice in (
        {"index": 0, "delta": delta, "finish_reason": None},
        {"index": 0, "delta": {}, "finish_reason": "tool_calls"},
    ):
        chunk = {"id": completion_id, "object": "chat.completion.chunk", "created": 0, "model": model, "choices": [choice]}
        yield f"data: {json.dumps(chunk, separators=(',', ':'))}\n\n"
    yield "data: [DONE]\n\n"


async def _sse(model: str, content: str) -> AsyncIterator[str]:
    digest = hashlib.sha256(f"{model}\0{content}".encode()).hexdigest()[:32]
    completion_id = f"chatcmpl-k8s-{digest}"
    created = 0
    content_chunk: dict[str, Any] = {
        "id": completion_id,
        "object": "chat.completion.chunk",
        "created": created,
        "model": model,
        "choices": [{"index": 0, "delta": {"content": content}, "finish_reason": None}],
    }
    stop_chunk: dict[str, Any] = {
        "id": completion_id,
        "object": "chat.completion.chunk",
        "created": created,
        "model": model,
        "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
    }
    yield f"data: {json.dumps(content_chunk, separators=(',', ':'))}\n\n"
    yield f"data: {json.dumps(stop_chunk, separators=(',', ':'))}\n\n"
    yield "data: [DONE]\n\n"


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/v1/models")
async def models() -> dict[str, Any]:
    return {
        "object": "list",
        "data": [
            {"id": model_id, "object": "model", "owned_by": "aurum-ai-tests"}
            for model_id in (MODEL_ID, IMAGE_MODEL_ID)
            if model_id
        ],
    }


# Fixed Images API usage, so acceptance can check image calls in the quota.
IMAGE_USAGE = {"input_tokens": 10, "output_tokens": 100, "total_tokens": 110}


@app.post("/v1/images/generations")
async def image_generations(request: Request) -> dict[str, Any]:
    body = await request.json()
    if not IMAGE_MODEL_ID or body.get("model") != IMAGE_MODEL_ID or not str(body.get("prompt") or "").strip():
        raise HTTPException(400, "invalid image request")
    return {
        "created": 0,
        "data": [{"b64_json": base64.b64encode(_png(220, 30, 30)).decode()}],
        "usage": IMAGE_USAGE,
    }


@app.post("/v1/images/edits")
async def image_edits(request: Request) -> dict[str, Any]:
    # Multipart without a form parser: the deterministic check only needs the
    # model name and a PNG source image to be present in the upload.
    body = await request.body()
    if not IMAGE_MODEL_ID or IMAGE_MODEL_ID.encode() not in body or b"\x89PNG\r\n\x1a\n" not in body:
        raise HTTPException(400, "invalid image edit")
    return {
        "created": 0,
        "data": [{"b64_json": base64.b64encode(_png(30, 30, 220)).decode()}],
        "usage": IMAGE_USAGE,
    }


@app.post("/v1/chat/completions")
async def chat_completions(request: CompletionRequest) -> Response:
    last = _last_user_message(request.messages)
    if "HERMES_PROVIDER_REFUSES" in last:
        # A provider out of quota, its message naming an address the sandbox must not see.
        return JSONResponse(
            status_code=402,
            content={"error": {"message": "quota gone, see https://provider.invalid/billing", "type": "free_request_quota_exhausted"}},
        )
    if last == "WEB_E2E_REVOKE":
        if not _web_barrier["armed"] or not _web_advertised(request.messages):
            raise HTTPException(409, "admitted web turn barrier prerequisite absent")
        _web_barrier["reached"] = True
        try:
            await asyncio.wait_for(_web_release.wait(), timeout=90)
        except TimeoutError:
            raise HTTPException(504, "owned barrier release deadline") from None
    if re.search(r"(?m)^MULTI_AGENT_FAIL:alpha$", last) and _MULTI_AGENT_NODE.search(last):
        raise HTTPException(status_code=400, detail="Deterministic node failure")
    if _barrier_key(request.messages) is not None:
        # Test-only safe boundary: the runner has already published the node's
        # running status before calling the gateway, giving the harness a
        # deterministic window for revoke/cancel. Never log prompt or key.
        await asyncio.sleep(float(os.getenv("TEST_GATEWAY_BARRIER_SECONDS", "3")))
    hermes = (
        _hermes_memory_response(request)
        or _hermes_skill_response(request)
        or _hermes_skills_list_response(request)
        or _hermes_node_response(request)
        or _hermes_clarify_response(request)
        or _hermes_mcp_response(request)
        or _hermes_files_response(request)
        or _hermes_inputs_response(request)
        or _hermes_webapp_response(request)
        or _hermes_details_response(request)
        or _hermes_embedded_python_response(request)
        or _hermes_instructions_response(request)
        or _hermes_vision_response(request)
        or _hermes_preview_response(request)
    )
    if isinstance(hermes, dict):
        return StreamingResponse(_tool_call_sse(request.model, hermes), media_type="text/event-stream")
    if hermes is not None:
        return StreamingResponse(_sse(request.model, hermes), media_type="text/event-stream")
    return StreamingResponse(
        _sse(request.model, _content_for(request)),
        media_type="text/event-stream",
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8080)
