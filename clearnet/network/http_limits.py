"""Shared ASGI request-body limit middleware for ClearNet HTTP services."""

from __future__ import annotations

import json
from typing import Any


class _BodyTooLarge(Exception):
    pass


class BodySizeLimitMiddleware:
    """Reject oversized request bodies (Content-Length and chunked/streamed) with HTTP 413."""

    def __init__(self, app: Any, max_body_bytes: int = 1_000_000) -> None:
        self.app = app
        self.max_body_bytes = int(max_body_bytes)

    async def _send_413(self, send: Any) -> None:
        body = json.dumps({"detail": "request body too large"}).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        for raw_key, raw_val in scope.get("headers") or []:
            if raw_key.lower() == b"content-length":
                try:
                    if int(raw_val) > self.max_body_bytes:
                        await self._send_413(send)
                        return
                except (TypeError, ValueError):
                    pass
                break

        received = 0
        response_started = False

        async def limited_receive() -> dict[str, Any]:
            nonlocal received
            message = await receive()
            if message.get("type") == "http.request":
                chunk = message.get("body") or b""
                received += len(chunk)
                if received > self.max_body_bytes:
                    raise _BodyTooLarge()
            return message

        async def tracked_send(message: dict[str, Any]) -> None:
            nonlocal response_started
            if message.get("type") == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracked_send)
        except _BodyTooLarge:
            if not response_started:
                await self._send_413(send)
