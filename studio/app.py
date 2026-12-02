"""Studio FastAPI application."""

from __future__ import annotations

import asyncio
import logging
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exception_handlers import http_exception_handler as fastapi_http_exception_handler
from fastapi.responses import Response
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
    lane_health,
    list_items,
    list_items_for_user,
    rename_item,
    soft_delete_item,
)
from studio.dochub import DochubClient, DochubError
from studio.llm import LlmClient
from studio.comfyui import ComfyClient
from studio.skill import sync_infographic_skill
from studio.artifact_parse import parse_slides
from studio.models import (
    MAX_INSTRUCTION_CHARS,
    MAX_TITLE_CHARS,
    IMPLEMENTED_TYPES,
)
from studio.slide_export import slides_to_pdf, slides_to_pptx
from studio.tts import audio_format
from studio.pins import validate_pins
from studio.queue import JobQueue, enqueue_job, recover_on_boot

logger = logging.getLogger("studio")

HTML_PAGE_HEADERS = {
    "Content-Type": "text/html; charset=utf-8",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'none'; "
        "style-src 'unsafe-inline'; img-src data:; frame-ancestors 'self'"
    ),
    "Cache-Control": "private, no-store",
}



_UNSAFE_FILENAME = re.compile(r"[^A-Za-z0-9._-]")


def safe_download_filename(
    title: str | None, *, default: str = "infographic.html"
) -> str:
    suffix = Path(default).suffix or ".html"
    stem = _UNSAFE_FILENAME.sub("", title or "")[:80]
    if not stem:
        return default
    if stem.lower().endswith(suffix.lower()):
        return stem
    return f"{stem}{suffix}"


def _error(status: int, error: str, message: str, **extra: Any) -> None:
    raise HTTPException(
        status_code=status,
        detail={"error": error, "message": message, **extra},
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = load_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    sync_infographic_skill(settings.data_dir)
    await init_db(settings.sqlite_path)
    owned_client = False
    owned_llm = False
    owned_comfy = False
    if getattr(app.state, "dochub_client", None) is None:
        app.state.dochub_client = DochubClient(settings)
        owned_client = True
    if getattr(app.state, "llm_client", None) is None:
        app.state.llm_client = LlmClient(settings)
        owned_llm = True
    if getattr(app.state, "comfy_client", None) is None:
        app.state.comfy_client = ComfyClient(settings)
        owned_comfy = True
    queue = getattr(app.state, "job_queue", None) or JobQueue()
    app.state.job_queue = queue
    if not hasattr(app.state, "hold_workers"):
        app.state.hold_workers = False
    if not hasattr(app.state, "hold_after_claim"):
        app.state.hold_after_claim = False
    await recover_on_boot(app)
    task = asyncio.create_task(queue.run(app), name="studio-llm-worker")
    app.state.worker_task = task
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception:
            logger.exception("studio worker task failed")
        if owned_client:
            await app.state.dochub_client.aclose()
        if owned_llm:
            await app.state.llm_client.aclose()
        if owned_comfy:
            await app.state.comfy_client.aclose()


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
    async def health() -> dict:
        async with connect_db() as db:
            counts = await lane_health(db)
        return {
            "ok": True,
            "service": "studio",
            "queue": {"llm": counts["llm"], "media": counts["media"]},
            "llm_busy": counts["llm_busy"],
            "media_busy": counts["media_busy"],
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
        if typ not in IMPLEMENTED_TYPES:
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
        queue = getattr(request.app.state, "job_queue", None)
        if queue is not None:
            queue.notify()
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
        list_all_flag: Annotated[str | None, Query(alias="all")] = None,
    ) -> dict:
        chat_id = chatId.strip() if isinstance(chatId, str) else ""
        list_all = list_all_flag == "1" or not chat_id
        async with connect_db() as db:
            if list_all:
                rows = await list_items_for_user(db, user_id=user_id)
            else:
                rows = await list_items(db, user_id=user_id, chat_id=chat_id)
        return {"items": [item_public(row) for row in rows]}

    @app.get("/v1/studio/items/{item_id}/content")
    async def get_item_content(
        item_id: str,
        request: Request,
        user_id: Annotated[str, Depends(require_user_id)],
        download: str | None = None,
    ) -> Response:
        async with connect_db() as db:
            item = await fetch_item(db, item_id, include_deleted=False)
        if item is None or item["user_id"] != user_id:
            _error(404, "not_found", "Studio item not found.")
        file_id = item.get("dochub_file_id")
        if not file_id:
            _error(404, "not_found", "Studio item not found.")
        dochub = getattr(request.app.state, "dochub_client", None)
        if dochub is None:
            _error(503, "unavailable", "Studio is unavailable.")
        export = (request.query_params.get("export") or "").strip().lower()
        kind = (request.query_params.get("file") or "").strip().lower()
        if kind == "audio":
            audio_id = item.get("dochub_markdown_file_id")
            if not audio_id:
                _error(404, "not_found", "Audio is not available for this item.")
            try:
                audio = await dochub.get_file_content(user_id, audio_id)
            except DochubError:
                _error(404, "not_found", "Audio is not available for this item.")
            ext, audio_type = audio_format(audio)
            headers = {
                "Content-Type": audio_type,
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "private, no-store",
            }
            if download == "1":
                filename = safe_download_filename(
                    item.get("title"), default=f"overview.{ext}"
                )
                headers["Content-Disposition"] = f'attachment; filename="{filename}"'
            return Response(content=audio, headers=headers)
        try:
            body = await dochub.get_file_content(user_id, file_id)
        except DochubError:
            _error(404, "not_found", "Studio item not found.")
        if export in {"pdf", "pptx"}:
            if item.get("type") != "slides":
                _error(400, "bad_request", "Exports are only available for slide decks.")
            try:
                deck, err = parse_slides(body.decode("utf-8"))
            except Exception:
                deck, err = {}, "slides JSON was invalid"
            if err:
                _error(400, "bad_request", err)
            if export == "pdf":
                exported = slides_to_pdf(deck)
                content_type = "application/pdf"
                default_name = "slides.pdf"
            else:
                exported = slides_to_pptx(deck)
                content_type = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
                default_name = "slides.pptx"
            headers = {
                "Content-Type": content_type,
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "private, no-store",
            }
            if download == "1" or True:
                filename = safe_download_filename(item.get("title"), default=default_name)
                headers["Content-Disposition"] = f'attachment; filename="{filename}"'
            return Response(content=exported, headers=headers)
        content_type = item.get("content_type") or "application/octet-stream"
        default_names = {
            "infographic": "infographic.png" if str(content_type).startswith("image/") else "infographic.html",
            "html_poster": "poster.html",
            "report": "report.md",
            "quiz": "quiz.json",
            "flashcards": "flashcards.json",
            "mind_map": "mind_map.json",
            "audio_overview": "script.json",
            "slides": "slides.json",
        }
        default_name = default_names.get(str(item.get("type") or ""), "artifact.bin")
        if isinstance(content_type, str) and content_type.startswith("image/"):
            headers = {
                "Content-Type": content_type,
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "private, no-store",
            }
        elif isinstance(content_type, str) and content_type.startswith("text/html"):
            headers = dict(HTML_PAGE_HEADERS)
        else:
            headers = {
                "Content-Type": content_type,
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "private, no-store",
            }
        if download == "1":
            filename = safe_download_filename(item.get("title"), default=default_name)
            headers["Content-Disposition"] = f'attachment; filename="{filename}"'
        return Response(content=body, headers=headers)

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

    @app.patch("/v1/studio/items/{item_id}")
    async def patch_item(
        item_id: str,
        request: Request,
        user_id: Annotated[str, Depends(require_user_id)],
    ) -> dict:
        try:
            body = await request.json()
        except Exception:
            _error(400, "bad_request", "Invalid JSON")
        if not isinstance(body, dict):
            _error(400, "bad_request", "Invalid JSON")
        title = body.get("title") if isinstance(body.get("title"), str) else None
        if title is None:
            _error(400, "bad_request", "title is required.")
        title = title.strip()
        if not title:
            _error(400, "bad_request", "title is required.")
        if len(title) > MAX_TITLE_CHARS:
            _error(400, "bad_request", "Title is too long.")
        async with connect_db() as db:
            item = await rename_item(db, item_id, user_id=user_id, title=title)
            if item is None:
                _error(404, "not_found", "Studio item not found.")
            await db.commit()
        return item_public(item)

    @app.delete("/v1/studio/items/{item_id}")
    async def delete_item(
        item_id: str,
        request: Request,
        user_id: Annotated[str, Depends(require_user_id)],
    ) -> dict:
        async with connect_db() as db:
            item = await soft_delete_item(db, item_id, user_id=user_id)
            if item is None:
                _error(404, "not_found", "Studio item not found.")
            await db.commit()
        dochub = getattr(request.app.state, "dochub_client", None)
        if dochub is not None:
            try:
                await dochub.delete_folder(
                    user_id,
                    path=f"studio/{item_id}",
                    library="private",
                )
            except DochubError:
                pass
        return {"ok": True, "id": item_id}

    return app


app = create_app()
