"""SQLite schema and helpers (spec §7.1)."""

from __future__ import annotations

import secrets
from pathlib import Path

import aiosqlite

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


async def init_db(path: str | Path) -> None:
    db_path = Path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    async with aiosqlite.connect(db_path) as db:
        await db.executescript(SCHEMA)
        await db.commit()
