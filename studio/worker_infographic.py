"""Stub infographic worker: skip the LLM, upload fixed HTML to Dochub."""

from __future__ import annotations

import json
from typing import Any

from studio.db import (
    connect_db,
    fetch_item,
    job_should_cancel,
    mark_job_item_cancelled,
    mark_job_item_failed,
    mark_job_item_succeeded,
)
from studio.dochub import DochubClient, DochubError

STUB_HTML = b"<html><body><h1>stub</h1></body></html>"


def stub_markdown(item: dict[str, Any], pins: list[dict]) -> str:
    title = item.get("title") or "Infographic"
    pin_list = ", ".join(f"`{pin['library']}:{pin['path']}`" for pin in pins)
    lines = [
        "---",
        f"studio_item_id: {item['id']}",
        f"studio_type: {item['type']}",
        f"chat_id: {item['chat_id']}",
        f"title: {title}",
        "---",
        "",
        f"# {title}",
        "",
        f"Studio infographic from pins: {pin_list}.",
    ]
    return "\n".join(lines) + "\n"


async def run_infographic_stub(job: dict[str, Any], dochub: DochubClient) -> None:
    async with connect_db() as db:
        item = await fetch_item(db, job["item_id"], include_deleted=True)
        if item is None:
            await mark_job_item_failed(db, job["id"], job["item_id"], "item missing")
            await db.commit()
            return
        pins_raw = item.get("pins_json") or "[]"
        pins = json.loads(pins_raw) if isinstance(pins_raw, str) else list(pins_raw)
        markdown = stub_markdown(item, pins)
        relative_path = f"studio/{item['id']}/infographic.html"
        if await job_should_cancel(db, job_id=job["id"], item_id=item["id"]):
            await mark_job_item_cancelled(db, job["id"], item["id"])
            await db.commit()
            return

    try:
        result = await dochub.upload_file(
            job["user_id"],
            file_bytes=STUB_HTML,
            filename="infographic.html",
            markdown=markdown,
            relative_path=relative_path,
            library="private",
            content_type="text/html",
        )
    except DochubError as exc:
        async with connect_db() as db:
            await mark_job_item_failed(db, job["id"], item["id"], str(exc))
            await db.commit()
        return
    except Exception as exc:
        async with connect_db() as db:
            await mark_job_item_failed(db, job["id"], item["id"], str(exc))
            await db.commit()
        return

    file_id = result["file"]["id"]
    async with connect_db() as db:
        if await job_should_cancel(db, job_id=job["id"], item_id=item["id"]):
            try:
                await dochub.delete_folder(
                    job["user_id"],
                    path=f"studio/{item['id']}",
                    library="private",
                )
            except DochubError:
                pass
            await mark_job_item_cancelled(db, job["id"], item["id"])
            await db.commit()
            return
        await mark_job_item_succeeded(
            db,
            job["id"],
            item["id"],
            dochub_file_id=file_id,
            relative_path=relative_path,
            content_type="text/html",
        )
        await db.commit()
