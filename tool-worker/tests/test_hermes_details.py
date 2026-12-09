"""What the worker sends the backend of a call: cleaned, bounded, and never able to fail a turn."""


import httpx
import pytest

from src import hermes_details
from src.hermes_details import ToolDetails
from src.redaction import MAX_ARGUMENTS

TOKEN = "runner-token-9f8e7d6c5b4a"
TURN = "11111111-1111-1111-1111-111111111111"


@pytest.fixture
def backend(monkeypatch: pytest.MonkeyPatch):  # noqa: ANN201
    sent: list[httpx.Request] = []
    state = {"status": 204}

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        if state["status"] == 0:
            raise httpx.ConnectError("down")
        return httpx.Response(state["status"])

    real = httpx.AsyncClient
    monkeypatch.setattr(
        hermes_details.httpx, "AsyncClient", lambda **kwargs: real(transport=httpx.MockTransport(handler), **kwargs)
    )
    return sent, state


@pytest.mark.asyncio
async def test_a_call_is_sent_cleaned_to_the_turn_s_route_with_the_runner_token(backend) -> None:
    sent, _ = backend
    await ToolDetails(TOKEN, TURN).put(
        "hermes-1-0", "hermes.terminal", "completed", 1234,
        "curl -H 'Authorization: " + f"Bearer abcdefSECRET123456' --token {TOKEN} https://x.test", "done " + "o" * 10,
    )

    [request] = sent
    assert request.method == "PUT"
    assert request.url.path == f"/v1/internal/hermes/turns/{TURN}/tool-details/hermes-1-0"
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    body = request.content.decode()
    assert "abcdefSECRET123456" not in body and TOKEN not in body.replace(f"Bearer {TOKEN}", "")
    assert '"durationMs":1234' in body.replace(" ", "") and '"status":"completed"' in body.replace(" ", "")


@pytest.mark.asyncio
async def test_text_is_cut_before_it_is_sent(backend) -> None:
    sent, _ = backend
    await ToolDetails(TOKEN, TURN).put("hermes-1-0", "hermes.terminal", "completed", None, "z" * (MAX_ARGUMENTS * 5), None)

    assert len(sent[0].content) < MAX_ARGUMENTS * 2


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [0, 409, 500, 403])
async def test_a_backend_that_refuses_or_is_down_never_fails_the_turn(backend, status: int) -> None:
    _, state = backend
    state["status"] = status
    details = ToolDetails(TOKEN, TURN)

    await details.put("hermes-1-0", "hermes.terminal", "failed", None, "ls", None)
    await details.clear()


@pytest.mark.asyncio
async def test_clear_deletes_what_an_earlier_attempt_wrote(backend) -> None:
    sent, _ = backend
    await ToolDetails(TOKEN, TURN).clear()

    assert (sent[0].method, sent[0].url.path) == ("DELETE", f"/v1/internal/hermes/turns/{TURN}/tool-details")


def test_without_a_token_there_is_no_writer() -> None:
    assert ToolDetails.for_turn("", TURN) is None
    assert isinstance(ToolDetails.for_turn(TOKEN, TURN), ToolDetails)
    assert ToolDetails.for_turn(TOKEN, "") is None


@pytest.mark.asyncio
async def test_an_expired_token_is_replaced_for_the_writes_of_a_long_run(monkeypatch: pytest.MonkeyPatch) -> None:
    fresh_token = "fresh-runner-token-5a4b3c2d1e0f"
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(204 if request.headers["Authorization"] == f"Bearer {fresh_token}" else 401)

    real = httpx.AsyncClient
    monkeypatch.setattr(
        hermes_details.httpx, "AsyncClient", lambda **kwargs: real(transport=httpx.MockTransport(handler), **kwargs)
    )
    asked = 0

    async def fresh() -> str | None:
        nonlocal asked
        asked += 1
        return fresh_token

    writer = ToolDetails.for_turn(TOKEN, TURN, fresh)
    assert writer is not None
    await writer.put("hermes-1-0", "hermes.terminal", "completed", None, "ls", None)
    # The next call goes out with the new token at once: nothing asks again.
    await writer.put("hermes-1-1", "hermes.terminal", "completed", None, "pwd", None)

    assert [request.headers["Authorization"] for request in sent] == [
        f"Bearer {TOKEN}", f"Bearer {fresh_token}", f"Bearer {fresh_token}",
    ]
    assert asked == 1


@pytest.mark.asyncio
async def test_neither_the_old_nor_the_new_token_is_ever_sent_in_a_call(monkeypatch: pytest.MonkeyPatch) -> None:
    fresh_token = "fresh-runner-token-5a4b3c2d1e0f"
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(204)

    real = httpx.AsyncClient
    monkeypatch.setattr(
        hermes_details.httpx, "AsyncClient", lambda **kwargs: real(transport=httpx.MockTransport(handler), **kwargs)
    )

    async def fresh() -> str | None:
        return fresh_token

    writer = ToolDetails(TOKEN, TURN, fresh)
    assert await writer._renew() is True
    await writer.put("hermes-1-0", "hermes.terminal", "completed", None, f"echo {TOKEN} {fresh_token}", None)

    body = sent[0].content.decode()
    assert TOKEN not in body and fresh_token not in body


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", ["same", None, "error"])
async def test_a_token_that_cannot_be_renewed_leaves_the_write_refused_and_the_turn_alone(
    backend, answer: str | None
) -> None:
    sent, state = backend
    state["status"] = 401

    async def fresh() -> str | None:
        if answer == "error":
            raise RuntimeError("the workflow is gone")
        return TOKEN if answer == "same" else None

    await ToolDetails(TOKEN, TURN, fresh).put("hermes-1-0", "hermes.terminal", "completed", None, "ls", None)

    # Asked once, not again and again: a token that did not change is not tried twice.
    assert len(sent) == 1
