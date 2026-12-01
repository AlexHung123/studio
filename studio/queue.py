"""In-process job queue. Task 3 only enqueues; the worker is a no-op until Task 4."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from studio.db import (
    connect_db,
    count_queued,
    fetch_item,
    fetch_job,
    insert_job_and_item,
    job_summary,
)
from studio.models import MAX_QUEUED_PER_USER, TYPE_TITLE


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
