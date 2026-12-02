"""Pack-then-LLM workers for report, quiz, flashcards, mind_map, audio, and slides."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Any, Callable

from studio.artifact_parse import (
    parse_audio_script,
    parse_flashcards,
    parse_mind_map,
    parse_quiz,
    parse_report,
    parse_slides,
)
from studio.artifact_prompts import PROMPTS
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
from studio.slide_export import slides_to_pdf, slides_to_pptx
from studio.tts import TtsError, audio_format, synthesize_script, tts_needed_message

logger = logging.getLogger("studio")

TIMEOUT_ERROR = "timed out after 180s"
ARTIFACT_TYPES = frozenset(
    {"report", "quiz", "flashcards", "mind_map", "audio_overview", "slides"}
)

Parser = Callable[[str], tuple[Any, str | None]]

SPECS: dict[str, dict[str, Any]] = {
    "report": {
        "filename": "report.md",
        "content_type": "text/markdown; charset=utf-8",
        "parser": parse_report,
        "as_json": False,
    },
    "quiz": {
        "filename": "quiz.json",
        "content_type": "application/json",
        "parser": parse_quiz,
        "as_json": True,
    },
    "flashcards": {
        "filename": "flashcards.json",
        "content_type": "application/json",
        "parser": parse_flashcards,
        "as_json": True,
    },
    "mind_map": {
        "filename": "mind_map.json",
        "content_type": "application/json",
        "parser": parse_mind_map,
        "as_json": True,
    },
    "audio_overview": {
        "filename": "script.json",
        "content_type": "application/json",
        "parser": parse_audio_script,
        "as_json": True,
    },
    "slides": {
        "filename": "slides.json",
        "content_type": "application/json",
        "parser": parse_slides,
        "as_json": True,
    },
}


def sidecar_markdown(item: dict[str, Any], pins: list[dict], body: str = "") -> str:
    title = item.get("title") or item.get("type") or "Studio artifact"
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
        f"Studio {item.get('type')} from pins: {pin_list}.",
    ]
    if body:
        lines.extend(["", body])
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
            duration_ms = int((datetime.now(timezone.utc) - start).total_seconds() * 1000)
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


def build_user_prompt(*, title: str, instruction: str | None, pack_text: str) -> str:
    parts = [f"Title: {title}"]
    if instruction:
        parts.append(f"Instruction:\n{instruction}")
    parts.append(pack_text)
    parts.append("Use only the packed sources. Return the artifact in the requested format.")
    return "\n\n".join(parts)


async def _fail(job: dict[str, Any], error: str, *, stage: str | None, files_packed: int | None = None) -> None:
    async with connect_db() as db:
        await mark_job_item_failed(db, job["id"], job["item_id"], error)
        await db.commit()
    log_transition(job, status="failed", stage=stage, last_error=error, files_packed=files_packed)


async def _cancelled(db, job: dict[str, Any]) -> bool:
    return await job_should_cancel(db, job_id=job["id"], item_id=job["item_id"])


def _payload_bytes(parsed: Any, as_json: bool) -> bytes:
    if as_json:
        return json.dumps(parsed, ensure_ascii=False, indent=2).encode("utf-8")
    return str(parsed).encode("utf-8")


def encode_slide_export(deck: dict[str, Any], kind: str) -> bytes:
    if kind == "pdf":
        return slides_to_pdf(deck)
    if kind == "pptx":
        return slides_to_pptx(deck)
    raise ValueError(f"unsupported export {kind}")


async def _run_artifact(
    job: dict[str, Any],
    dochub: DochubClient,
    llm: LlmClient,
    *,
    tts_runner=None,
    tts_backend: str | None = None,
) -> None:
    typ = job["type"]
    spec = SPECS.get(typ)
    if spec is None:
        await _fail(job, "Studio type is not available.", stage=None)
        return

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
        await set_files_packed(db, job["id"], item["id"], packed.files_packed, packed.files_total)
        if await _cancelled(db, job):
            await mark_job_item_cancelled(db, job["id"], item["id"])
            await db.commit()
            log_transition(
                job, status="failed", stage="pack_sources", last_error="cancelled",
                files_packed=files_packed,
            )
            return
        await db.commit()

    user_prompt = build_user_prompt(
        title=item.get("title") or typ,
        instruction=item.get("instruction") or job.get("instruction"),
        pack_text=packed.prompt_text(),
    )
    messages = [
        {"role": "system", "content": PROMPTS[typ]},
        {"role": "user", "content": user_prompt},
    ]

    stage = "generate"
    async with connect_db() as db:
        await set_job_item_stage(db, job["id"], item["id"], "generate")
        await db.commit()
    log_transition(job, status="running", stage="generate", files_packed=files_packed)

    parser: Parser = spec["parser"]
    parsed: Any = None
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
        parsed, error = parser(result.get("content") or "")
        if error is None:
            break
        if not retried:
            retried = True
            messages = [
                *messages,
                {"role": "assistant", "content": result.get("content") or ""},
                {"role": "user", "content": f"The previous output was invalid: {error}. Return a corrected artifact only."},
            ]
            continue
        await _fail(job, error, stage="validate", files_packed=files_packed)
        return

    stage = "validate"
    async with connect_db() as db:
        await set_job_item_stage(db, job["id"], item["id"], "validate")
        await db.commit()
    log_transition(job, status="running", stage="validate", files_packed=files_packed)

    companion_bytes: bytes | None = None
    companion_name = ""
    companion_type = ""
    tts_note = ""
    if typ == "audio_overview":
        stage = "tts"
        async with connect_db() as db:
            await set_job_item_stage(db, job["id"], item["id"], "tts")
            await db.commit()
        log_transition(job, status="running", stage="tts", files_packed=files_packed)
        try:
            companion_bytes = await asyncio.to_thread(
                synthesize_script,
                parsed,
                runner=tts_runner,
                backend=tts_backend,
            )
        except TtsError as exc:
            await _fail(job, str(exc), stage="tts", files_packed=files_packed)
            return
        if companion_bytes:
            ext, companion_type = audio_format(companion_bytes)
            companion_name = f"audio.{ext}"
        else:
            tts_note = tts_needed_message()
            if isinstance(parsed, dict):
                parsed = {**parsed, "tts_status": "unavailable", "tts_note": tts_note}

    file_bytes = _payload_bytes(parsed, spec["as_json"])
    relative_path = f"studio/{item['id']}/{spec['filename']}"
    markdown = sidecar_markdown(
        item,
        pins,
        body=tts_note or (parsed[:2000] if typ == "report" else ""),
    )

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
            file_bytes=file_bytes,
            filename=spec["filename"],
            markdown=markdown,
            relative_path=relative_path,
            library="private",
            content_type=spec["content_type"].split(";")[0],
        )
        companion_id = None
        if companion_bytes and companion_name:
            audio_path = f"studio/{item['id']}/{companion_name}"
            audio = await dochub.upload_file(
                job["user_id"],
                file_bytes=companion_bytes,
                filename=companion_name,
                markdown=sidecar_markdown(item, pins, body="Audio overview speech."),
                relative_path=audio_path,
                library="private",
                content_type=companion_type,
            )
            companion_id = audio["file"]["id"]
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
                    job["user_id"], path=f"studio/{item['id']}", library="private"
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
            content_type=spec["content_type"].split(";")[0],
            previous_item_id=previous_id,
            companion_file_id=companion_id,
        )
        await db.commit()

    if previous_id:
        try:
            await dochub.delete_folder(
                job["user_id"], path=f"studio/{previous_id}", library="private"
            )
        except DochubError:
            pass

    log_transition(job, status="succeeded", stage="upload", files_packed=files_packed)


async def run_artifact(
    job: dict[str, Any],
    dochub: DochubClient,
    llm: LlmClient,
    *,
    timeout_s: int | None = None,
    tts_runner=None,
    tts_backend: str | None = None,
) -> None:
    settings = load_settings()
    limit = settings.html_poster_timeout_s if timeout_s is None else timeout_s
    try:
        await asyncio.wait_for(
            _run_artifact(
                job,
                dochub,
                llm,
                tts_runner=tts_runner,
                tts_backend=tts_backend,
            ),
            timeout=limit,
        )
    except asyncio.TimeoutError:
        await _fail(job, TIMEOUT_ERROR, stage=job.get("stage") or "generate")
