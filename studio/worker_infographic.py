"""Infographic worker: pack_sources → generate → validate → upload."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Any

from studio.config import load_settings
from studio.db import (
    connect_db,
    fetch_item,
    job_should_cancel,
    mark_job_item_cancelled,
    mark_job_item_failed,
    mark_job_item_succeeded,
    set_files_packed,
    set_job_item_stage,
)
from studio.dochub import DochubClient, DochubError
from studio.html_validate import extract_html, validate_html
from studio.llm import LlmClient, LlmError, LlmOverflowError
from studio.pack import PackError, pack_sources
from studio.skill import load_skill_and_skeleton

logger = logging.getLogger("studio")

TIMEOUT_ERROR = "timed out after 180s"
USER_CLOSING = "Replace every `REPLACE:`; return one HTML document only."


def sidecar_markdown(item: dict[str, Any], pins: list[dict]) -> str:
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


def log_transition(
    job: dict[str, Any],
    *,
    status: str,
    stage: str | None,
    last_error: str | None = None,
    files_packed: int | None = None,
) -> None:
    duration_ms = None
    started = job.get("started_at")
    if started:
        try:
            start = datetime.fromisoformat(str(started).replace("Z", "+00:00"))
            duration_ms = int(
                (datetime.now(timezone.utc) - start).total_seconds() * 1000
            )
        except ValueError:
            duration_ms = None
    logger.info(
        json.dumps(
            {
                "service": "studio",
                "job_id": job.get("id"),
                "item_id": job.get("item_id"),
                "user_id": job.get("user_id"),
                "chat_id": job.get("chat_id"),
                "type": job.get("type"),
                "status": status,
                "stage": stage,
                "duration_ms": duration_ms,
                "files_packed": files_packed,
                "last_error": last_error,
            },
            ensure_ascii=False,
        )
    )


def build_user_prompt(
    *,
    title: str,
    instruction: str | None,
    pack_text: str,
    skeleton: str,
) -> str:
    parts = [f"Title: {title}"]
    if instruction:
        parts.append(f"Instruction:\n{instruction}")
    parts.append(pack_text)
    parts.append(f"Skeleton:\n{skeleton}")
    parts.append(USER_CLOSING)
    return "\n\n".join(parts)


async def _fail(job: dict[str, Any], error: str, *, stage: str | None, files_packed: int | None = None) -> None:
    async with connect_db() as db:
        await mark_job_item_failed(db, job["id"], job["item_id"], error)
        await db.commit()
    log_transition(
        job, status="failed", stage=stage, last_error=error, files_packed=files_packed
    )


async def _cancel(job: dict[str, Any], *, stage: str | None, files_packed: int | None = None) -> None:
    async with connect_db() as db:
        await mark_job_item_cancelled(db, job["id"], job["item_id"])
        await db.commit()
    log_transition(
        job, status="failed", stage=stage, last_error="cancelled", files_packed=files_packed
    )


async def _cancelled(db, job: dict[str, Any]) -> bool:
    return await job_should_cancel(db, job_id=job["id"], item_id=job["item_id"])


async def _run_infographic(
    job: dict[str, Any],
    dochub: DochubClient,
    llm: LlmClient,
) -> None:
    settings = load_settings()
    files_packed: int | None = None
    stage = "pack_sources"

    async with connect_db() as db:
        item = await fetch_item(db, job["item_id"], include_deleted=True)
        if item is None:
            await mark_job_item_failed(db, job["id"], job["item_id"], "item missing")
            await db.commit()
            log_transition(job, status="failed", stage=stage, last_error="item missing")
            return
        if await _cancelled(db, job):
            await mark_job_item_cancelled(db, job["id"], item["id"])
            await db.commit()
            log_transition(job, status="failed", stage=stage, last_error="cancelled")
            return
        pins_raw = item.get("pins_json") or "[]"
        pins = json.loads(pins_raw) if isinstance(pins_raw, str) else list(pins_raw)
        await set_job_item_stage(db, job["id"], item["id"], "pack_sources")
        await db.commit()
    log_transition(job, status="running", stage="pack_sources")

    try:
        packed = await pack_sources(job["user_id"], pins, dochub)
    except PackError as exc:
        await _fail(job, exc.message, stage="pack_sources")
        return

    files_packed = packed.files_packed
    async with connect_db() as db:
        await set_files_packed(
            db, job["id"], item["id"], packed.files_packed, packed.files_total
        )
        if await _cancelled(db, job):
            await mark_job_item_cancelled(db, job["id"], item["id"])
            await db.commit()
            log_transition(
                job, status="failed", stage="pack_sources", last_error="cancelled",
                files_packed=files_packed,
            )
            return
        await db.commit()

    try:
        skill, skeleton = load_skill_and_skeleton(settings.data_dir)
    except FileNotFoundError as exc:
        await _fail(job, str(exc), stage="generate", files_packed=files_packed)
        return

    user_prompt = build_user_prompt(
        title=item.get("title") or "Infographic",
        instruction=item.get("instruction") or job.get("instruction"),
        pack_text=packed.prompt_text(),
        skeleton=skeleton,
    )
    messages = [
        {"role": "system", "content": skill},
        {"role": "user", "content": user_prompt},
    ]

    stage = "generate"
    async with connect_db() as db:
        await set_job_item_stage(db, job["id"], item["id"], "generate")
        await db.commit()
    log_transition(job, status="running", stage="generate", files_packed=files_packed)

    html = ""
    finish_reason = None
    retried = False
    while True:
        try:
            result = await llm.chat_completions(messages)
        except LlmOverflowError:
            await _fail(job, "context overflow", stage="generate", files_packed=files_packed)
            return
        except LlmError as exc:
            await _fail(job, str(exc), stage="generate", files_packed=files_packed)
            return

        html = extract_html(result.get("content") or "")
        finish_reason = result.get("finish_reason")

        stage = "validate"
        async with connect_db() as db:
            await set_job_item_stage(db, job["id"], item["id"], "validate")
            await db.commit()
        log_transition(job, status="running", stage="validate", files_packed=files_packed)

        check = validate_html(html, finish_reason=finish_reason)
        if check.ok:
            break
        if check.retryable and not retried:
            retried = True
            messages = [
                *messages,
                {"role": "user", "content": check.error or "HTML validation failed."},
            ]
            stage = "generate"
            async with connect_db() as db:
                await set_job_item_stage(db, job["id"], item["id"], "generate")
                await db.commit()
            log_transition(job, status="running", stage="generate", files_packed=files_packed)
            continue
        await _fail(
            job,
            check.error or "empty HTML",
            stage="validate",
            files_packed=files_packed,
        )
        return

    relative_path = f"studio/{item['id']}/infographic.html"
    markdown = sidecar_markdown(item, pins)

    stage = "upload"
    async with connect_db() as db:
        if await _cancelled(db, job):
            await mark_job_item_cancelled(db, job["id"], item["id"])
            await db.commit()
            log_transition(
                job, status="failed", stage="validate", last_error="cancelled",
                files_packed=files_packed,
            )
            return
        await set_job_item_stage(db, job["id"], item["id"], "upload")
        await db.commit()
    log_transition(job, status="running", stage="upload", files_packed=files_packed)

    try:
        result = await dochub.upload_file(
            job["user_id"],
            file_bytes=html.encode("utf-8"),
            filename="infographic.html",
            markdown=markdown,
            relative_path=relative_path,
            library="private",
            content_type="text/html",
        )
    except DochubError as exc:
        await _fail(job, str(exc), stage="upload", files_packed=files_packed)
        return
    except Exception as exc:
        await _fail(job, str(exc), stage="upload", files_packed=files_packed)
        return

    file_id = result["file"]["id"]
    previous_id = job.get("previous_item_id")
    async with connect_db() as db:
        if await _cancelled(db, job):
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
            log_transition(
                job, status="failed", stage="upload", last_error="cancelled",
                files_packed=files_packed,
            )
            return
        await mark_job_item_succeeded(
            db,
            job["id"],
            item["id"],
            dochub_file_id=file_id,
            relative_path=relative_path,
            content_type="text/html",
            previous_item_id=previous_id,
        )
        await db.commit()

    if previous_id:
        try:
            await dochub.delete_folder(
                job["user_id"],
                path=f"studio/{previous_id}",
                library="private",
            )
        except DochubError:
            pass

    log_transition(
        job, status="succeeded", stage="upload", files_packed=files_packed
    )


async def run_infographic(
    job: dict[str, Any],
    dochub: DochubClient,
    llm: LlmClient,
    *,
    timeout_s: int | None = None,
) -> None:
    settings = load_settings()
    limit = settings.infographic_timeout_s if timeout_s is None else timeout_s
    try:
        await asyncio.wait_for(
            _run_infographic(job, dochub, llm),
            timeout=limit,
        )
    except asyncio.TimeoutError:
        await _fail(job, TIMEOUT_ERROR, stage=job.get("stage") or "generate")
