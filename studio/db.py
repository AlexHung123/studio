"""SQLite schema and helpers (spec §7.1)."""

from __future__ import annotations

import json
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator

import aiosqlite

from studio.config import load_settings
from studio.models import LIST_ITEMS_CAP

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  item_id TEXT NOT NULL,
  chat_id TEXT NOT NULL,
  type TEXT NOT NULL,
  status TEXT NOT NULL,          -- queued | running | succeeded | failed
  stage TEXT,
  last_error TEXT,
  instruction TEXT,
  previous_item_id TEXT,
  cancel_requested INTEGER NOT NULL DEFAULT 0,
  files_packed INTEGER,
  files_total INTEGER,
  pins_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  started_at TEXT,
  finished_at TEXT
);
CREATE INDEX IF NOT EXISTS jobs_user_chat ON jobs(user_id, chat_id, created_at);
CREATE INDEX IF NOT EXISTS jobs_item_status ON jobs(item_id, status);
CREATE INDEX IF NOT EXISTS jobs_user_queued ON jobs(user_id, status);

CREATE TABLE IF NOT EXISTS items (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  chat_id TEXT NOT NULL,
  type TEXT NOT NULL,
  title TEXT NOT NULL,
  status TEXT NOT NULL,          -- queued | running | succeeded | failed
  stage TEXT,
  job_id TEXT,
  source_count INTEGER NOT NULL, -- pin count
  files_packed INTEGER,
  files_total INTEGER,
  pins_json TEXT NOT NULL,
  dochub_file_id TEXT,           -- Studio-internal / Next server-only; omit from HTTP item JSON

  dochub_markdown_file_id TEXT,
  relative_path TEXT,
  content_type TEXT,
  last_error TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  deleted_at TEXT
);
CREATE INDEX IF NOT EXISTS items_user_chat ON items(user_id, chat_id, deleted_at, updated_at);
"""


def new_item_id() -> str:
    return secrets.token_hex(8)


def new_job_id() -> str:
    return "job_" + secrets.token_hex(8)


def now_iso() -> str:
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="microseconds")
        .replace("+00:00", "Z")
    )


def _row_dict(row: aiosqlite.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {key: row[key] for key in row.keys()}


def job_summary(job: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": job["id"],
        "type": job["type"],
        "status": job["status"],
        "item_id": job["item_id"],
        "chat_id": job["chat_id"],
        "created_at": job["created_at"],
    }


def job_public(job: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": job["id"],
        "type": job["type"],
        "status": job["status"],
        "stage": job.get("stage"),
        "item_id": job["item_id"],
        "chat_id": job["chat_id"],
        "created_at": job["created_at"],
        "started_at": job.get("started_at"),
        "finished_at": job.get("finished_at"),
        "last_error": job.get("last_error"),
        "files_packed": job.get("files_packed"),
        "files_total": job.get("files_total"),
    }


def item_public(item: dict[str, Any]) -> dict[str, Any]:
    pins = item.get("pins")
    if pins is None:
        raw = item.get("pins_json") or "[]"
        pins = json.loads(raw) if isinstance(raw, str) else raw
    return {
        "id": item["id"],
        "type": item["type"],
        "title": item["title"],
        "status": item["status"],
        "stage": item.get("stage"),
        "job_id": item.get("job_id"),
        "chat_id": item["chat_id"],
        "source_count": item["source_count"],
        "files_packed": item.get("files_packed"),
        "files_total": item.get("files_total"),
        "pins": pins,
        "content_type": item.get("content_type"),
        "relative_path": item.get("relative_path"),
        "created_at": item["created_at"],
        "updated_at": item["updated_at"],
        "last_error": item.get("last_error"),
        "instruction": item.get("instruction"),
    }


BUSY_TIMEOUT_MS = 5000
_initialized_paths: set[Path] = set()


async def _configure_connection(db: aiosqlite.Connection) -> None:
    cursor = await db.execute("PRAGMA journal_mode=WAL")
    await cursor.fetchone()
    await db.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")


def _resolved_db_path(path: str | Path | None = None) -> Path:
    raw = Path(path) if path is not None else load_settings().sqlite_path
    return raw.expanduser().resolve()


async def init_db(path: str | Path) -> None:
    db_path = _resolved_db_path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    async with aiosqlite.connect(db_path) as db:
        await _configure_connection(db)
        await db.executescript(SCHEMA)
        await db.commit()
    _initialized_paths.add(db_path)


@asynccontextmanager
async def connect_db(path: str | Path | None = None) -> AsyncIterator[aiosqlite.Connection]:
    db_path = _resolved_db_path(path)
    if db_path not in _initialized_paths:
        await init_db(db_path)
    db = await aiosqlite.connect(db_path)
    db.row_factory = aiosqlite.Row
    await _configure_connection(db)
    try:
        yield db
    finally:
        await db.close()


async def count_queued(db: aiosqlite.Connection, user_id: str) -> int:
    cursor = await db.execute(
        "SELECT COUNT(*) AS n FROM jobs WHERE user_id = ? AND status = 'queued'",
        (user_id,),
    )
    row = await cursor.fetchone()
    return int(row["n"] if row else 0)


async def fetch_job(
    db: aiosqlite.Connection, job_id: str, *, user_id: str
) -> dict[str, Any] | None:
    cursor = await db.execute(
        "SELECT * FROM jobs WHERE id = ? AND user_id = ?",
        (job_id, user_id),
    )
    return _row_dict(await cursor.fetchone())


async def fetch_item(
    db: aiosqlite.Connection,
    item_id: str,
    *,
    include_deleted: bool = False,
) -> dict[str, Any] | None:
    sql = """
        SELECT items.*, jobs.instruction AS instruction
        FROM items
        LEFT JOIN jobs ON jobs.id = items.job_id
        WHERE items.id = ?
        """
    if not include_deleted:
        sql += " AND items.deleted_at IS NULL"
    cursor = await db.execute(sql, (item_id,))
    return _row_dict(await cursor.fetchone())


async def list_items(
    db: aiosqlite.Connection, *, user_id: str, chat_id: str, limit: int = LIST_ITEMS_CAP
) -> list[dict[str, Any]]:
    cursor = await db.execute(
        """
        SELECT items.*, jobs.instruction AS instruction
        FROM items
        LEFT JOIN jobs ON jobs.id = items.job_id
        WHERE items.user_id = ? AND items.chat_id = ? AND items.deleted_at IS NULL
        ORDER BY items.updated_at DESC
        LIMIT ?
        """,
        (user_id, chat_id, limit),
    )
    rows = await cursor.fetchall()
    return [_row_dict(row) for row in rows if row is not None]


async def list_items_for_user(
    db: aiosqlite.Connection, *, user_id: str, limit: int = LIST_ITEMS_CAP
) -> list[dict[str, Any]]:
    cursor = await db.execute(
        """
        SELECT items.*, jobs.instruction AS instruction
        FROM items
        LEFT JOIN jobs ON jobs.id = items.job_id
        WHERE items.user_id = ? AND items.deleted_at IS NULL
        ORDER BY items.updated_at DESC
        LIMIT ?
        """,
        (user_id, limit),
    )
    rows = await cursor.fetchall()
    return [_row_dict(row) for row in rows if row is not None]


async def rename_item(
    db: aiosqlite.Connection,
    item_id: str,
    *,
    user_id: str,
    title: str,
) -> dict[str, Any] | None:
    item = await fetch_item(db, item_id, include_deleted=False)
    if item is None or item["user_id"] != user_id:
        return None
    now = now_iso()
    await db.execute(
        """
        UPDATE items
        SET title = ?, updated_at = ?
        WHERE id = ? AND user_id = ? AND deleted_at IS NULL
        """,
        (title, now, item_id, user_id),
    )
    return await fetch_item(db, item_id, include_deleted=False)


async def insert_job_and_item(
    db: aiosqlite.Connection,
    *,
    user_id: str,
    chat_id: str,
    typ: str,
    title: str,
    pins: list[dict],
    instruction: str | None,
    previous_item_id: str | None,
) -> dict[str, Any]:
    job_id = new_job_id()
    item_id = new_item_id()
    created = now_iso()
    pins_json = json.dumps(pins, ensure_ascii=False)
    await db.execute(
        """
        INSERT INTO jobs (
          id, user_id, item_id, chat_id, type, status, stage, last_error,
          instruction, previous_item_id, cancel_requested, files_packed, files_total,
          pins_json, created_at, started_at, finished_at
        ) VALUES (?, ?, ?, ?, ?, 'queued', NULL, NULL, ?, ?, 0, NULL, NULL, ?, ?, NULL, NULL)
        """,
        (job_id, user_id, item_id, chat_id, typ, instruction, previous_item_id, pins_json, created),
    )
    await db.execute(
        """
        INSERT INTO items (
          id, user_id, chat_id, type, title, status, stage, job_id, source_count,
          files_packed, files_total, pins_json, dochub_file_id, dochub_markdown_file_id,
          relative_path, content_type, last_error, created_at, updated_at, deleted_at
        ) VALUES (?, ?, ?, ?, ?, 'queued', NULL, ?, ?, NULL, NULL, ?, NULL, NULL, NULL, NULL, NULL, ?, ?, NULL)
        """,
        (item_id, user_id, chat_id, typ, title, job_id, len(pins), pins_json, created, created),
    )
    return {
        "id": job_id,
        "type": typ,
        "status": "queued",
        "stage": None,
        "item_id": item_id,
        "chat_id": chat_id,
        "created_at": created,
        "started_at": None,
        "finished_at": None,
        "last_error": None,
        "files_packed": None,
        "files_total": None,
    }



LLM_TYPES = (
    "infographic",
    "html_poster",
    "mind_map",
    "quiz",
    "report",
    "flashcards",
    "slides",
)
MEDIA_TYPES = ("audio_overview", "video_overview")


async def claim_next_queued_job(db: aiosqlite.Connection) -> dict[str, Any] | None:
    await db.execute("BEGIN IMMEDIATE")
    try:
        cursor = await db.execute(
            "SELECT * FROM jobs WHERE status = 'queued' ORDER BY created_at ASC LIMIT 1"
        )
        row = await cursor.fetchone()
        if row is None:
            await db.rollback()
            return None
        job = _row_dict(row)
        now = now_iso()
        await db.execute(
            "UPDATE jobs SET status = 'running', stage = 'pack_sources', started_at = ? WHERE id = ?",
            (now, job["id"]),
        )
        await db.execute(
            "UPDATE items SET status = 'running', stage = 'pack_sources', updated_at = ? WHERE id = ?",
            (now, job["item_id"]),
        )
        await db.commit()
        assert job is not None
        job["status"] = "running"
        job["stage"] = "pack_sources"
        job["started_at"] = now
        return job
    except Exception:
        await db.rollback()
        raise


async def job_should_cancel(
    db: aiosqlite.Connection, *, job_id: str, item_id: str
) -> bool:
    job_row = await db.execute(
        "SELECT cancel_requested FROM jobs WHERE id = ?", (job_id,)
    )
    job = await job_row.fetchone()
    if job is not None and int(job["cancel_requested"] or 0) != 0:
        return True
    item = await fetch_item(db, item_id, include_deleted=True)
    if item is not None and item.get("deleted_at"):
        return True
    return False



async def set_job_item_stage(
    db: aiosqlite.Connection, job_id: str, item_id: str, stage: str
) -> None:
    now = now_iso()
    await db.execute("UPDATE jobs SET stage = ? WHERE id = ?", (stage, job_id))
    await db.execute(
        "UPDATE items SET stage = ?, updated_at = ? WHERE id = ?",
        (stage, now, item_id),
    )


async def set_files_packed(
    db: aiosqlite.Connection,
    job_id: str,
    item_id: str,
    files_packed: int,
    files_total: int,
) -> None:
    now = now_iso()
    await db.execute(
        "UPDATE jobs SET files_packed = ?, files_total = ? WHERE id = ?",
        (files_packed, files_total, job_id),
    )
    await db.execute(
        """
        UPDATE items
        SET files_packed = ?, files_total = ?, updated_at = ?
        WHERE id = ?
        """,
        (files_packed, files_total, now, item_id),
    )


async def mark_job_item_cancelled(
    db: aiosqlite.Connection, job_id: str, item_id: str
) -> None:
    now = now_iso()
    await db.execute(
        "UPDATE jobs SET status = 'failed', last_error = 'cancelled', finished_at = ? WHERE id = ?",
        (now, job_id),
    )
    await db.execute(
        "UPDATE items SET status = 'failed', last_error = 'cancelled', updated_at = ? WHERE id = ?",
        (now, item_id),
    )


async def mark_job_item_failed(
    db: aiosqlite.Connection, job_id: str, item_id: str, error: str
) -> None:
    now = now_iso()
    await db.execute(
        "UPDATE jobs SET status = 'failed', last_error = ?, finished_at = ? WHERE id = ?",
        (error, now, job_id),
    )
    await db.execute(
        "UPDATE items SET status = 'failed', last_error = ?, updated_at = ? WHERE id = ?",
        (error, now, item_id),
    )


async def mark_job_item_succeeded(
    db: aiosqlite.Connection,
    job_id: str,
    item_id: str,
    *,
    dochub_file_id: str,
    relative_path: str,
    content_type: str = "text/html",
    previous_item_id: str | None = None,
    companion_file_id: str | None = None,
) -> None:
    now = now_iso()
    await db.execute(
        """
        UPDATE jobs
        SET status = 'succeeded', stage = NULL, last_error = NULL, finished_at = ?
        WHERE id = ?
        """,
        (now, job_id),
    )
    await db.execute(
        """
        UPDATE items
        SET status = 'succeeded', stage = NULL, last_error = NULL, updated_at = ?,
            dochub_file_id = ?, relative_path = ?, content_type = ?,
            dochub_markdown_file_id = COALESCE(?, dochub_markdown_file_id)
        WHERE id = ?
        """,
        (now, dochub_file_id, relative_path, content_type, companion_file_id, item_id),
    )
    if previous_item_id:
        await db.execute(
            """
            UPDATE items
            SET deleted_at = ?, updated_at = ?
            WHERE id = ? AND deleted_at IS NULL
            """,
            (now, now, previous_item_id),
        )


async def lane_health(db: aiosqlite.Connection) -> dict[str, Any]:
    placeholders = ",".join("?" * len(LLM_TYPES))
    media_placeholders = ",".join("?" * len(MEDIA_TYPES))
    llm_row = await (
        await db.execute(
            f"""
            SELECT
              SUM(CASE WHEN status IN ('queued', 'running') THEN 1 ELSE 0 END) AS depth,
              SUM(CASE WHEN status = 'running' THEN 1 ELSE 0 END) AS busy
            FROM jobs
            WHERE type IN ({placeholders})
            """,
            LLM_TYPES,
        )
    ).fetchone()
    media_row = await (
        await db.execute(
            f"""
            SELECT
              SUM(CASE WHEN status IN ('queued', 'running') THEN 1 ELSE 0 END) AS depth,
              SUM(CASE WHEN status = 'running' THEN 1 ELSE 0 END) AS busy
            FROM jobs
            WHERE type IN ({media_placeholders})
            """,
            MEDIA_TYPES,
        )
    ).fetchone()
    llm = int(llm_row["depth"] or 0) if llm_row else 0
    media = int(media_row["depth"] or 0) if media_row else 0
    return {
        "llm": llm,
        "media": media,
        "llm_busy": bool(llm_row and int(llm_row["busy"] or 0) > 0),
        "media_busy": bool(media_row and int(media_row["busy"] or 0) > 0),
    }



async def soft_delete_item(
    db: aiosqlite.Connection, item_id: str, *, user_id: str
) -> dict[str, Any] | None:
    item = await fetch_item(db, item_id, include_deleted=True)
    if item is None or item["user_id"] != user_id:
        return None
    if item.get("deleted_at"):
        return item
    now = now_iso()
    await db.execute(
        "UPDATE items SET deleted_at = ?, updated_at = ? WHERE id = ?",
        (now, now, item_id),
    )
    if item.get("job_id"):
        await db.execute(
            "UPDATE jobs SET cancel_requested = 1 WHERE id = ?",
            (item["job_id"],),
        )
    item["deleted_at"] = now
    return item
