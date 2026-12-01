"""Studio FastAPI application."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler as fastapi_http_exception_handler
from starlette.responses import JSONResponse

from studio.auth import RequireUserIdMiddleware, http_error_response, require_user_id
from studio.config import load_settings
from studio.db import (
    connect_db,
    fetch_item,
    fetch_job,
    init_db,
    item_public,
    job_public,
    job_summary,
    list_items,
)
from studio.models import (
    MAX_INSTRUCTION_CHARS,
    MAX_TITLE_CHARS,
    PHASE1_TYPES,
)
from studio.pins import validate_pins
from studio.queue import enqueue_job


def _error(status: int, error: str, message: str, **extra: Any) -> None:
    raise HTTPException(
        status_code=status,
        detail={"error": error, "message": message, **extra},
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = load_settings()
    await init_db(settings.sqlite_path)
    yield


def create_app() -> FastAPI:
    load_settings()
    app = FastAPI(title="studio", lifespan=lifespan)
    app.add_middleware(RequireUserIdMiddleware)

    @app.exception_handler(HTTPException)
    async def unwrap_http_exception(request: Request, exc: HTTPException):
        if isinstance(exc.detail, dict):
            return http_error_response(exc.status_code, exc.detail)
        return await fastapi_http_exception_handler(request, exc)

    @app.get("/health")
    def health() -> dict:
        return {
            "ok": True,
            "service": "studio",
            "queue": {"llm": 0, "media": 0},
            "llm_busy": False,
            "media_busy": False,
        }

    @app.post("/v1/studio/jobs")
    async def create_job(
        request: Request,
        user_id: Annotated[str, Depends(require_user_id)],
    ) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:
            _error(400, "bad_request", "Invalid JSON")
        if not isinstance(body, dict):
            _error(400, "bad_request", "Invalid JSON")

        typ = body.get("type") if isinstance(body.get("type"), str) else ""
        if typ not in PHASE1_TYPES:
            _error(400, "unsupported_type", "Studio type is not available.")

        chat_id = body.get("chatId") if isinstance(body.get("chatId"), str) else ""
        chat_id = chat_id.strip()
        if not chat_id:
            _error(400, "bad_request", "chatId is required.")

        title = body.get("title").strip() if isinstance(body.get("title"), str) else ""
        if len(title) > MAX_TITLE_CHARS:
            _error(400, "bad_request", "Title is too long.")

        instruction = (
            body.get("instruction") if isinstance(body.get("instruction"), str) else ""
        )
        if instruction and len(instruction) > MAX_INSTRUCTION_CHARS:
            _error(400, "bad_request", "Instruction is too long.")

        pins = validate_pins(body.get("pins"))

        previous_item_id = body.get("previousItemId")
        if isinstance(previous_item_id, str) and previous_item_id.strip():
            previous_item_id = previous_item_id.strip()
        else:
            previous_item_id = None

        job = await enqueue_job(
            user_id=user_id,
            typ=typ,
            chat_id=chat_id,
            pins=pins,
            title=title or None,
            instruction=instruction or None,
            previous_item_id=previous_item_id,
        )
        return JSONResponse(status_code=202, content={"job": job_summary(job)})

    @app.get("/v1/studio/jobs/{job_id}")
    async def get_job(
        job_id: str,
        user_id: Annotated[str, Depends(require_user_id)],
    ) -> dict:
        async with connect_db() as db:
            job = await fetch_job(db, job_id, user_id=user_id)
            if job is None:
                _error(404, "not_found", "Studio job not found.")
            item = await fetch_item(db, job["item_id"], include_deleted=True)
            if item is not None and item["user_id"] != user_id:
                item = None
        return {
            "job": job_public(job),
            "item": item_public(item) if item is not None else None,
        }

    @app.get("/v1/studio/items")
    async def get_items(
        user_id: Annotated[str, Depends(require_user_id)],
        chatId: str | None = None,
    ) -> dict:
        chat_id = chatId.strip() if isinstance(chatId, str) else ""
        if not chat_id:
            _error(400, "bad_request", "chatId is required.")
        async with connect_db() as db:
            rows = await list_items(db, user_id=user_id, chat_id=chat_id)
        return {"items": [item_public(row) for row in rows]}

    @app.get("/v1/studio/items/{item_id}")
    async def get_item(
        item_id: str,
        user_id: Annotated[str, Depends(require_user_id)],
    ) -> dict:
        async with connect_db() as db:
            item = await fetch_item(db, item_id, include_deleted=False)
        if item is None or item["user_id"] != user_id:
            _error(404, "not_found", "Studio item not found.")
        return item_public(item)

    return app


app = create_app()
