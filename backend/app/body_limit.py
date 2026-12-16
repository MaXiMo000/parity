"""Rejects any request whose declared Content-Length exceeds MAX_BODY_BYTES
before its body is read, and any streamed (chunked) body without a
Content-Length, which could not be measured first. Browsers always send
Content-Length for the JSON bodies this API accepts."""

from __future__ import annotations

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

MAX_BODY_BYTES = 2 * 1024 * 1024  # 2 MiB


class MaxBodySizeMiddleware:
    def __init__(self, app: ASGIApp, max_bytes: int = MAX_BODY_BYTES) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            headers = Headers(scope=scope)
            content_length = headers.get("content-length")
            if content_length is None and "transfer-encoding" in headers:
                response = JSONResponse({"detail": "a request body needs a Content-Length"}, status_code=411)
                await response(scope, receive, send)
                return
            if content_length is not None:
                try:
                    length = int(content_length)
                except ValueError:
                    length = None
                if length is not None and length > self.max_bytes:
                    response = JSONResponse(
                        {"detail": f"request body exceeds the {self.max_bytes}-byte limit"},
                        status_code=413,
                    )
                    await response(scope, receive, send)
                    return
        await self.app(scope, receive, send)
