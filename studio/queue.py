"""In-process job queue: enqueue plus a single-lane LLM worker."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import HTTPException

from studio.db import (
    claim_next_queued_job,
    connect_db,
    count_queued,
    fetch_item,
    fetch_job,
    insert_job_and_item,
    job_summary,
    mark_job_item_failed,
)
from studio.dochub import DochubError
from studio.models import MAX_QUEUED_PER_USER, TYPE_TITLE
from studio.worker_artifacts import ARTIFACT_TYPES, run_artifact
from studio.worker_html_poster import run_html_poster
from studio.worker_infographic import run_infographic

INTERRUPT_ERROR = "interrupted by restart"

MEDIA_TYPES = {"audio_overview", "video_overview"}
logger = logging.getLogger("studio")


def _error(status: int, error: str, message: str, **extra: Any) -> HTTPException:
    return HTTPException(
        status_code=status,
        detail={"error": error, "message": message, **extra},
    )


def default_title(typ: str, pins: list[dict]) -> str:
    first_path = pins[0]["path"] if pins else ""
    label = TYPE_TITLE.get(typ, typ)
    return f"{label} · {first_path}"


async def enqueue_job(
    *,
    user_id: str,
    typ: str,
    chat_id: str,
    pins: list[dict],
    title: str | None,
    instruction: str | None,
    previous_item_id: str | None,
) -> dict[str, Any]:
    resolved_title = title or default_title(typ, pins)
    async with connect_db() as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            if previous_item_id:
                previous = await fetch_item(db, previous_item_id, include_deleted=False)
                if (
                    previous is None
                    or previous["user_id"] != user_id
                    or previous["chat_id"] != chat_id
                ):
                    raise _error(404, "not_found", "Studio item not found.")
                if previous["status"] in {"queued", "running"}:
                    job = None
                    if previous.get("job_id"):
                        job = await fetch_job(db, previous["job_id"], user_id=user_id)
                    if job is None:
                        job = {
                            "id": previous.get("job_id"),
                            "type": previous["type"],
                            "status": previous["status"],
                            "item_id": previous["id"],
                            "chat_id": previous["chat_id"],
                            "created_at": previous["created_at"],
                        }
                    raise _error(
                        409,
                        "job_in_progress",
                        "This Studio item is already generating.",
                        job=job_summary(job),
                    )

            queued = await count_queued(db, user_id)
            if queued >= MAX_QUEUED_PER_USER:
                raise _error(
                    429,
                    "queue_full",
                    "You already have 2 Studio jobs waiting.",
                )

            job = await insert_job_and_item(
                db,
                user_id=user_id,
                chat_id=chat_id,
                typ=typ,
                title=resolved_title,
                pins=pins,
                instruction=instruction,
                previous_item_id=previous_item_id,
            )
            await db.commit()
            return job
        except Exception:
            await db.rollback()
            raise


async def recover_on_boot(app: Any) -> None:
    """Fail leftover running jobs; queued rows stay queued for FIFO drain."""
    async with connect_db() as db:
        cursor = await db.execute(
            "SELECT * FROM jobs WHERE status = 'running' ORDER BY created_at ASC"
        )
        running = [dict(row) for row in await cursor.fetchall()]
        for job in running:
            await mark_job_item_failed(
                db, job["id"], job["item_id"], INTERRUPT_ERROR
            )
        await db.commit()

    dochub = getattr(app.state, "dochub_client", None)
    if dochub is None:
        return
    for job in running:
        try:
            await dochub.delete_folder(
                job["user_id"],
                path=f"studio/{job['item_id']}",
                library="private",
            )
        except DochubError:
            pass


class JobQueue:
    def __init__(self) -> None:
        self.llm_sem = asyncio.Semaphore(1)
        self.media_sem = asyncio.Semaphore(1)
        self.wakeup = asyncio.Event()

    def notify(self) -> None:
        self.wakeup.set()

    def _semaphore_for(self, typ: str) -> asyncio.Semaphore:
        if typ in MEDIA_TYPES:
            return self.media_sem
        return self.llm_sem

    async def run(self, app: Any) -> None:
        while True:
            job = None
            try:
                while getattr(app.state, "hold_workers", False):
                    await asyncio.sleep(0.02)
                async with connect_db() as db:
                    job = await claim_next_queued_job(db)
                if job is None:
                    self.wakeup.clear()
                    try:
                        await asyncio.wait_for(self.wakeup.wait(), timeout=0.05)
                    except asyncio.TimeoutError:
                        pass
                    continue
                sem = self._semaphore_for(job["type"])
                async with sem:
                    while getattr(app.state, "hold_after_claim", False):
                        await asyncio.sleep(0.02)
                    dochub = getattr(app.state, "dochub_client", None)
                    llm = getattr(app.state, "llm_client", None)
                    comfy = getattr(app.state, "comfy_client", None)
                    typ = job["type"]
                    missing = []
                    if dochub is None:
                        missing.append("Dochub")
                    if typ in {"infographic", "html_poster"} | ARTIFACT_TYPES and llm is None:
                        missing.append("LLM")
                    if typ == "infographic" and comfy is None:
                        missing.append("ComfyUI")
                    if typ == "html_poster" and not missing:
                        await run_html_poster(job, dochub, llm)
                    elif typ == "infographic" and not missing:
                        await run_infographic(job, dochub, llm, comfy)
                    elif typ in ARTIFACT_TYPES and not missing:
                        await run_artifact(
                            job,
                            dochub,
                            llm,
                            tts_runner=getattr(app.state, "tts_runner", None),
                            tts_backend=getattr(app.state, "tts_backend", None),
                        )
                    elif typ in {"infographic", "html_poster"} | ARTIFACT_TYPES:
                        async with connect_db() as db:
                            await mark_job_item_failed(
                                db,
                                job["id"],
                                job["item_id"],
                                f"{' and '.join(missing)} client is not configured",
                            )
                            await db.commit()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("studio worker job failed")
                if job is not None:
                    try:
                        async with connect_db() as db:
                            await mark_job_item_failed(
                                db,
                                job["id"],
                                job["item_id"],
                                f"{type(exc).__name__}: {exc}",
                            )
                            await db.commit()
                    except Exception:
                        logger.exception("studio worker failed to mark job failed")
                await asyncio.sleep(0.05)
