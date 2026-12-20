"""A request goes to the provider of its model, under the provider's own id and key."""

import functools
import json
from typing import Any

import httpx
import pytest

from src.core.config import settings
from src.services.llm_client import LLMClient
from src.services.llm_providers import ProviderError, ResolvedModel


def _serve(monkeypatch: pytest.MonkeyPatch, seen: list[httpx.Request]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        body = 'data: {"choices": []}\n\ndata: [DONE]\n\n'
        return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})

    real = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", functools.partial(real, transport=httpx.MockTransport(handler))
    )


async def _chunks(client: LLMClient, request: dict[str, Any], org: str | None) -> list[str]:
    return [chunk async for chunk in client.stream_chat(request, org_id=org)]


async def test_an_added_providers_model_is_sent_there_with_its_key_and_its_own_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[httpx.Request] = []
    _serve(monkeypatch, seen)

    async def resolved(org_id: object, model_id: str) -> ResolvedModel:
        return ResolvedModel(
            model_id, "openai/gpt-4o", "https://api.router.example/v1", "sk-router", "router",
            {"top_p": 0.5}, "Be brief.",
        )

    async def checked(base_url: str) -> str:
        return base_url + "/chat/completions"

    client = LLMClient()
    monkeypatch.setattr(client, "_resolve", resolved)
    monkeypatch.setattr(client, "_provider_url", checked)
    await _chunks(client, {"model": "router/openai/gpt-4o", "messages": [{"role": "user", "content": "hi"}]}, "org")
    [request] = seen
    assert str(request.url) == "https://api.router.example/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer sk-router"
    sent = json.loads(request.content)
    assert sent["model"] == "openai/gpt-4o" and sent["top_p"] == 0.5
    assert sent["messages"][0] == {"role": "system", "content": "Be brief."}


async def test_a_model_of_the_environments_gateway_uses_the_gateway(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[httpx.Request] = []
    _serve(monkeypatch, seen)
    monkeypatch.setattr(settings, "GATEWAY_API_KEY", "gateway-key")

    async def resolved(org_id: object, model_id: str) -> ResolvedModel:
        return ResolvedModel(model_id, model_id, "https://gateway.example", "gateway-key", None)

    client = LLMClient()
    monkeypatch.setattr(client, "_resolve", resolved)
    await _chunks(client, {"model": "gpt-4o", "messages": []}, "org")
    [request] = seen
    assert str(request.url) == "https://gateway.example/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer gateway-key"


async def test_a_hidden_model_never_reaches_a_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[httpx.Request] = []
    _serve(monkeypatch, seen)

    async def refused(org_id: object, model_id: str) -> ResolvedModel:
        raise ProviderError("model_hidden")

    client = LLMClient()
    monkeypatch.setattr(client, "_resolve", refused)
    with pytest.raises(ProviderError):
        await _chunks(client, {"model": "gpt-4o", "messages": []}, "org")
    assert seen == []


async def test_without_any_provider_development_gets_the_mock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "DEBUG", True)

    async def none(org_id: object, model_id: str) -> ResolvedModel:
        raise ProviderError("no_provider_for_model")

    client = LLMClient()
    monkeypatch.setattr(client, "_resolve", none)
    monkeypatch.setattr("src.services.llm_client.asyncio.sleep", _no_sleep)
    assert await _chunks(client, {"model": "x", "messages": []}, "org")


async def _no_sleep(_: float) -> None:
    return None
