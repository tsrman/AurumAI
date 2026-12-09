"""The details of a Hermes call, written to the backend for the turn's sender to open.

Hermes's events carry a short preview of the arguments and, where it reports them, a redacted
preview of the output and a duration (0.22.5 does not, on the API run path); they are
cleaned and cut here, before they leave the worker, and again by the backend on write. They go to a
route of their own, never to the conversation's public event channel and never through an activity
result, so Temporal's history does not hold them. A failure to write is logged and forgotten: the
cards do not depend on it, and a turn never fails for it.
"""

import logging
from collections.abc import Awaitable, Callable

import httpx

from src.config import settings
from src.redaction import MAX_ARGUMENTS, MAX_OUTPUT, bound

logger = logging.getLogger(__name__)


# Asks for a runner token that has not expired; none when there is not one.
TokenSource = Callable[[], Awaitable[str | None]]


class ToolDetails:
    def __init__(self, token: str, turn_id: str, fresh_token: TokenSource | None = None) -> None:
        self._token = token
        # Every token this writer has used: none of them may appear in what it sends.
        self._tokens = [token]
        self._turn_id = turn_id
        self._fresh_token = fresh_token

    @classmethod
    def for_turn(cls, token: str, turn_id: str, fresh_token: TokenSource | None = None) -> "ToolDetails | None":
        """The writer for a turn, or none where the token or the turn is not known. A run lasts
        longer than a runner token does, so `fresh_token` replaces one the backend refuses."""
        return cls(token, turn_id, fresh_token) if token and turn_id else None

    async def _renew(self) -> bool:
        """Take a token that has not expired; whether there is a different one."""
        if self._fresh_token is None:
            return False
        try:
            token = await self._fresh_token()
        except Exception:
            logger.warning("A fresh token for the details of a call could not be had")
            return False
        if not token or token == self._token:
            return False
        self._token = token
        self._tokens.append(token)
        return True

    def _url(self, suffix: str = "") -> str:
        return f"{settings.backend_api_url}/v1/internal/hermes/turns/{self._turn_id}/tool-details{suffix}"

    async def _send(self, method: str, url: str, body: dict[str, object] | None = None) -> None:
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.request(
                    method, url, headers={"Authorization": f"Bearer {self._token}"}, json=body
                )
                if response.status_code == 401 and await self._renew():
                    response = await client.request(
                        method, url, headers={"Authorization": f"Bearer {self._token}"}, json=body
                    )
            if response.status_code != 204:
                logger.warning("The backend did not take the details of a call (%s)", response.status_code)
        except httpx.HTTPError:
            logger.warning("The details of a call could not be sent")

    async def put(
        self,
        call_id: str,
        tool: str,
        status: str,
        duration_ms: int | None,
        arguments: str | None,
        output: str | None,
    ) -> None:
        secrets = list(self._tokens)
        body: dict[str, object] = {"tool": tool, "status": status}
        if duration_ms is not None:
            body["durationMs"] = duration_ms
        if arguments:
            body["arguments"] = bound(arguments, MAX_ARGUMENTS, secrets)[0]
        if output:
            body["output"] = bound(output, MAX_OUTPUT, secrets)[0]
        await self._send("PUT", self._url(f"/{call_id}"), body)

    async def clear(self) -> None:
        """What an earlier attempt of the turn wrote, before this one starts."""
        await self._send("DELETE", self._url())
