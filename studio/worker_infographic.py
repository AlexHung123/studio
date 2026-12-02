"""Infographic worker: pack_sources → blueprint → visual_prompt → comfyui → upload PNG."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Any

from studio.blueprint import (
    BLUEPRINT_SYSTEM_PROMPT,
    blueprint_user_prompt,
    extract_json_object,
    parse_brief,
    validate_blueprint,
    visual_prompt_system,
)
from studio.comfyui import ComfyClient, ComfyError, prepare_workflow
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
from studio.llm import LlmClient, LlmError, LlmOverflowError
from studio.pack import PackError, pack_sources
from studio.worker_html_poster import sidecar_markdown

logger = logging.getLogger("studio")

TIMEOUT_ERROR = "timed out after 600s"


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


async def _fail(
    job: dict[str, Any], error: str, *, stage: str | None, files_packed: int | None = None
) -> None:
    async with connect_db() as db:
        await mark_job_item_failed(db, job["id"], job["item_id"], error)
        await db.commit()
    log_transition(job, status="failed", stage=stage, last_error=error, files_packed=files_packed)


async def _cancelled(db, job: dict[str, Any]) -> bool:
    return await job_should_cancel(db, job_id=job["id"], item_id=job["item_id"])


async def _set_stage(job: dict[str, Any], item_id: str, stage: str, files_packed: int | None) -> None:
    async with connect_db() as db:
        await set_job_item_stage(db, job["id"], item_id, stage)
        await db.commit()
    log_transition(job, status="running", stage=stage, files_packed=files_packed)


async def _run_infographic(
    job: dict[str, Any],
    dochub: DochubClient,
    llm: LlmClient,
    comfy: ComfyClient,
) -> None:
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
                job,
                status="failed",
                stage="pack_sources",
                last_error="cancelled",
                files_packed=files_packed,
            )
            return
        await db.commit()

    instruction = item.get("instruction") or job.get("instruction")
    brief = parse_brief(instruction)
    await _set_stage(job, item["id"], "blueprint", files_packed)
    stage = "blueprint"

    try:
        blueprint_result = await llm.chat_completions(
            [
                {"role": "system", "content": BLUEPRINT_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": blueprint_user_prompt(
                        pack_text=packed.prompt_text(),
                        brief=brief,
                        title=item.get("title"),
                    ),
                },
            ]
        )
    except LlmOverflowError:
        await _fail(job, "context overflow", stage="blueprint", files_packed=files_packed)
        return
    except LlmError as exc:
        await _fail(job, str(exc), stage="blueprint", files_packed=files_packed)
        return

    try:
        blueprint = validate_blueprint(extract_json_object(blueprint_result.get("content") or ""))
    except ValueError as exc:
        await _fail(job, str(exc), stage="blueprint", files_packed=files_packed)
        return

    await _set_stage(job, item["id"], "visual_prompt", files_packed)
    stage = "visual_prompt"
    try:
        visual_result = await llm.chat_completions(
            [
                {"role": "system", "content": visual_prompt_system()},
                {
                    "role": "user",
                    "content": json.dumps(blueprint, ensure_ascii=False),
                },
            ]
        )
    except LlmOverflowError:
        await _fail(job, "context overflow", stage="visual_prompt", files_packed=files_packed)
        return
    except LlmError as exc:
        await _fail(job, str(exc), stage="visual_prompt", files_packed=files_packed)
        return

    visual_prompt = (visual_result.get("content") or "").strip()
    if not visual_prompt:
        await _fail(job, "empty visual prompt", stage="visual_prompt", files_packed=files_packed)
        return

    async with connect_db() as db:
        if await _cancelled(db, job):
            await mark_job_item_cancelled(db, job["id"], item["id"])
            await db.commit()
            log_transition(
                job,
                status="failed",
                stage="visual_prompt",
                last_error="cancelled",
                files_packed=files_packed,
            )
            return

    await _set_stage(job, item["id"], "comfyui", files_packed)
    stage = "comfyui"
    settings = load_settings()
    workflow = prepare_workflow(
        visual_prompt=visual_prompt,
        orientation=brief["orientation"],
    )
    async def should_cancel() -> bool:
        async with connect_db() as db:
            return await _cancelled(db, job)

    try:
        png = await comfy.generate_png(
            workflow,
            timeout_s=settings.infographic_timeout_s,
            should_cancel=should_cancel,
        )
    except ComfyError as exc:
        if exc.cancelled:
            async with connect_db() as db:
                await mark_job_item_cancelled(db, job["id"], item["id"])
                await db.commit()
            log_transition(
                job,
                status="failed",
                stage="comfyui",
                last_error="cancelled",
                files_packed=files_packed,
            )
            return
        message = str(exc)
        if message.startswith("timed out after"):
            message = TIMEOUT_ERROR
        await _fail(job, message, stage="comfyui", files_packed=files_packed)
        return

    if not png:
        await _fail(job, "empty image", stage="comfyui", files_packed=files_packed)
        return

    relative_path = f"studio/{item['id']}/infographic.png"
    markdown = sidecar_markdown(item, pins)

    await _set_stage(job, item["id"], "upload", files_packed)
    stage = "upload"
    async with connect_db() as db:
        if await _cancelled(db, job):
            await mark_job_item_cancelled(db, job["id"], item["id"])
            await db.commit()
            log_transition(
                job,
                status="failed",
                stage="upload",
                last_error="cancelled",
                files_packed=files_packed,
            )
            return

    try:
        result = await dochub.upload_file(
            job["user_id"],
            file_bytes=png,
            filename="infographic.png",
            markdown=markdown,
            relative_path=relative_path,
            library="private",
            content_type="image/png",
        )
    except DochubError as exc:
        await _fail(job, str(exc), stage="upload", files_packed=files_packed)
        return
    except Exception as exc:
        await _fail(job, str(exc), stage="upload", files_packed=files_packed)
        return

    try:
        await dochub.upload_file(
            job["user_id"],
            file_bytes=json.dumps(blueprint, ensure_ascii=False, indent=2).encode("utf-8"),
            filename="blueprint.json",
            markdown=markdown,
            relative_path=f"studio/{item['id']}/blueprint.json",
            library="private",
            content_type="application/json",
        )
    except Exception:
        pass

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
                job,
                status="failed",
                stage="upload",
                last_error="cancelled",
                files_packed=files_packed,
            )
            return
        await mark_job_item_succeeded(
            db,
            job["id"],
            item["id"],
            dochub_file_id=file_id,
            relative_path=relative_path,
            content_type="image/png",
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

    log_transition(job, status="succeeded", stage="upload", files_packed=files_packed)


async def run_infographic(
    job: dict[str, Any],
    dochub: DochubClient,
    llm: LlmClient,
    comfy: ComfyClient,
    *,
    timeout_s: int | None = None,
) -> None:
    settings = load_settings()
    limit = settings.infographic_timeout_s if timeout_s is None else timeout_s
    try:
        await asyncio.wait_for(
            _run_infographic(job, dochub, llm, comfy),
            timeout=limit,
        )
    except asyncio.TimeoutError:
        try:
            await comfy.interrupt()
        except Exception:
            pass
        await _fail(job, TIMEOUT_ERROR, stage=job.get("stage") or "comfyui")
