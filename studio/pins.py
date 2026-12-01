"""Pin validation. Rules match Next src/lib/studio/pins.ts and spec §5.5."""

from __future__ import annotations

from fastapi import HTTPException

from studio.models import MAX_KNOWLEDGE_PINS

MAX_SEGMENT = 200
MAX_PATH = 500


def _error(status: int, error: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"error": error, "message": message})


def _is_knowledge_library(value: object) -> bool:
    return value == "private" or value == "public"


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 for ch in value)


def _sanitize_path_segment(name: str) -> str | None:
    trimmed = name.strip()
    if not trimmed:
        return None
    if trimmed in {".", ".."}:
        return None
    if len(trimmed) > MAX_SEGMENT:
        return None
    if "/" in trimmed or "\\" in trimmed:
        return None
    if _has_control_chars(trimmed):
        return None
    return trimmed


def is_safe_relative_path(path: str) -> bool:
    if not isinstance(path, str) or not path or len(path) > MAX_PATH:
        return False
    if path.startswith("/") or "\\" in path:
        return False
    return all(_sanitize_path_segment(part) == part for part in path.split("/"))


def path_has_studio_segment(path: str) -> bool:
    return "studio" in [part for part in path.split("/") if part]


def path_has_public_sfc_segment(path: str) -> bool:
    return any(part == "sfc" for part in path.split("/") if part)


def is_reserved_studio_source(pin: dict) -> bool:
    if path_has_studio_segment(pin["path"]):
        return True
    if pin["library"] == "public" and path_has_public_sfc_segment(pin["path"]):
        return True
    return False


def validate_pins(pins: object) -> list[dict]:
    if not isinstance(pins, list) or len(pins) == 0:
        raise _error(400, "bad_request", "Pin a Knowledge folder first.")
    if len(pins) > MAX_KNOWLEDGE_PINS:
        raise _error(400, "bad_request", "You can pin up to 5 folders or files.")

    out: list[dict] = []
    for item in pins:
        if not item or not isinstance(item, dict):
            raise _error(400, "bad_request", "library must be private or public")
        if not _is_knowledge_library(item.get("library")):
            raise _error(400, "bad_request", "library must be private or public")
        raw_path = item.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise _error(400, "bad_request", "path is required")
        path = raw_path.strip().lstrip("/").rstrip("/")
        if not is_safe_relative_path(path):
            raise _error(400, "bad_path", "Invalid path")
        pin = {"library": item["library"], "path": path}
        if path_has_studio_segment(path):
            raise _error(400, "bad_path", "Studio artifacts cannot be used as sources.")
        if is_reserved_studio_source(pin):
            raise _error(400, "bad_path", "Invalid path")
        out.append(pin)
    return out
