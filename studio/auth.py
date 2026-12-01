"""X-User-Id auth for every Studio route except GET /health."""

from __future__ import annotations

from typing import Annotated

from fastapi import Header, HTTPException
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

UNAUTHORIZED = {"error": "unauthorized", "message": "X-User-Id is required"}


def require_user_id(
    x_user_id: Annotated[str | None, Header()] = None,
) -> str:
    if x_user_id is None or not x_user_id.strip():
        raise HTTPException(status_code=401, detail=dict(UNAUTHORIZED))
    return x_user_id.strip()


class RequireUserIdMiddleware:
    """Reject any non-/health request that is missing X-User-Id."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path") or ""
        if path == "/health":
            await self.app(scope, receive, send)
            return
        headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope.get("headers") or []
        }
        user_id = headers.get("x-user-id", "")
        if not user_id.strip():
            response = JSONResponse(status_code=401, content=UNAUTHORIZED)
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


def http_error_response(status_code: int, detail: object) -> Response:
    if isinstance(detail, dict):
        return JSONResponse(status_code=status_code, content=detail)
    return JSONResponse(
        status_code=status_code,
        content={"error": "error", "message": str(detail)},
    )
