import json
import asyncio
from collections.abc import Awaitable, Callable
from typing import Any, AsyncGenerator, Dict
from uuid import UUID

from src.core.config import settings
from src.core.database import async_session
from src.services.llm_provider_url import ProviderUrlRefused, check_provider_url
from src.services.llm_providers import (
    ProviderError,
    ResolvedModel,
    apply_model_settings,
    resolve_model,
)


class LLMClient:
    def __init__(self) -> None:
        self.gateway_url = settings.LLM_GATEWAY_URL
        self.api_key = settings.GATEWAY_API_KEY

    @staticmethod
    async def _resolve(org_id: str | UUID, model_id: str) -> ResolvedModel:
        async with async_session() as session:
            session.info["org_id"] = str(org_id)
            try:
                return await resolve_model(session, UUID(str(org_id)), model_id)
            finally:
                await session.rollback()

    @staticmethod
    async def _provider_url(base_url: str) -> str:
        """The chat address of an added provider, checked again now: DNS may have changed."""
        try:
            checked = await check_provider_url(
                base_url,
                allow_http=settings.LLM_PROVIDER_ALLOW_HTTP,
                allowed_hosts=settings.llm_provider_allowed_hosts,
            )
        except ProviderUrlRefused as exc:
            raise ProviderError("provider_url_refused", exc.reason) from None
        return f"{checked}/chat/completions"

    async def stream_chat(
        self,
        request: Dict[str, Any],
        *,
        org_id: str | UUID | None = None,
        on_accepted: Callable[[], Awaitable[None]] | None = None,
    ) -> AsyncGenerator[str, None]:
        """Stream a chat completion from the provider of `request["model"]` for `org_id`.

        Without an organization the environment's gateway is used as before.
        """
        url = f"{self.gateway_url}/v1/chat/completions"
        key = self.api_key
        verify: bool | str = settings.gateway_verify
        if org_id is not None:
            try:
                resolved = await self._resolve(org_id, str(request.get("model") or ""))
            except ProviderError as exc:
                if exc.code == "no_provider_for_model" and settings.DEBUG:
                    async for chunk in self._mock_stream(request):
                        yield chunk
                    return
                raise
            request = apply_model_settings(request, resolved)
            if resolved.provider_slug is None:
                url = f"{resolved.base_url}/v1/chat/completions"
            else:
                url = await self._provider_url(resolved.base_url)
            key, verify = resolved.api_key, (
                settings.gateway_verify if resolved.provider_slug is None else True
            )
        elif settings.DEBUG and not key:
            async for chunk in self._mock_stream(request):
                yield chunk
            return

        import httpx
        async with httpx.AsyncClient(
            timeout=120.0, verify=verify, follow_redirects=False
        ) as client:
            async with client.stream(
                "POST",
                url,
                json=request,
                headers={
                    **({"Authorization": f"Bearer {key}"} if key or org_id is None else {}),
                    "Content-Type": "application/json",
                    "Accept": "text/event-stream",
                },
            ) as response:
                if response.is_error:
                    # Pull the body in before raising: on a streamed response
                    # httpx leaves it unread, so `exc.response.text` in the
                    # caller's except block raises ResponseNotRead instead of
                    # returning the gateway's error. That secondary exception
                    # killed chat_completions' handler (routers/chat.py) before
                    # it could log anything or yield its `{"error": ...}` chunk,
                    # so the SSE stream just ended — and conversation-runner,
                    # seeing a clean stream with no deltas, stored an *empty
                    # assistant message*. Every gateway failure (404 for a
                    # non-chat model, 401, 429, 5xx) surfaced in the UI as a
                    # blank reply with no error anywhere in the logs.
                    await response.aread()
                response.raise_for_status()
                if on_accepted is not None:
                    await on_accepted()
                async for line in response.aiter_lines():
                    if line.startswith("data: "):
                        data = line[6:]
                        if data == "[DONE]":
                            break
                        yield data

    async def _mock_stream(
        self,
        request: Dict[str, Any],
    ) -> AsyncGenerator[str, None]:
        text = "This is a test streaming response from the mock LLM. " * 5
        words = text.split()
        for word in words:
            chunk = {
                "id": "mock-chunk",
                "object": "chat.completion.chunk",
                "choices": [
                    {
                        "index": 0,
                        "delta": {"content": word + " "},
                        "finish_reason": None,
                    }
                ],
            }
            yield json.dumps(chunk)
            await asyncio.sleep(0.05)

        final = {
            "id": "mock-final",
            "object": "chat.completion.chunk",
            "choices": [
                {"index": 0, "delta": {}, "finish_reason": "stop"}
            ],
        }
        yield json.dumps(final)


llm_client = LLMClient()
