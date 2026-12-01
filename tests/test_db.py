import aiosqlite

from studio.config import load_settings
from studio.db import init_db

JOB_COLUMNS = {
    "id",
    "user_id",
    "item_id",
    "chat_id",
    "type",
    "status",
    "stage",
    "last_error",
    "instruction",
    "previous_item_id",
    "cancel_requested",
    "files_packed",
    "files_total",
    "pins_json",
    "created_at",
    "started_at",
    "finished_at",
}

ITEM_COLUMNS = {
    "id",
    "user_id",
    "chat_id",
    "type",
    "title",
    "status",
    "stage",
    "job_id",
    "source_count",
    "files_packed",
    "files_total",
    "pins_json",
    "dochub_file_id",
    "dochub_markdown_file_id",
    "relative_path",
    "content_type",
    "last_error",
    "created_at",
    "updated_at",
    "deleted_at",
}


async def test_init_db_schema(studio_data):
    path = load_settings().sqlite_path
    await init_db(path)
    await init_db(path)  # idempotent

    async with aiosqlite.connect(path) as db:
        jobs = {
            row[1]: row
            for row in await (await db.execute("PRAGMA table_info(jobs)")).fetchall()
        }
        items = {
            row[1]: row
            for row in await (await db.execute("PRAGMA table_info(items)")).fetchall()
        }
        assert set(jobs) == JOB_COLUMNS
        assert set(items) == ITEM_COLUMNS
        assert "dochub_file_id" in items
        assert jobs["cancel_requested"][3] == 1  # notnull
        assert jobs["cancel_requested"][4] == "0"
        assert items["source_count"][3] == 1

        job_indexes = {
            row[1]
            for row in await (await db.execute("PRAGMA index_list(jobs)")).fetchall()
        }
        item_indexes = {
            row[1]
            for row in await (await db.execute("PRAGMA index_list(items)")).fetchall()
        }
        assert {"jobs_user_chat", "jobs_item_status", "jobs_user_queued"} <= job_indexes
        assert "items_user_chat" in item_indexes
