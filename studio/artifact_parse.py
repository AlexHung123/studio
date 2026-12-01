"""Parse and validate LLM artifact payloads. No live model calls."""

from __future__ import annotations

import json
import re
from typing import Any


FENCE_RE = re.compile(r"^```(?:json|markdown|md)?\s*|\s*```$", re.IGNORECASE)


def strip_fences(text: str) -> str:
    value = (text or "").strip()
    if value.startswith("```"):
        value = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", value)
        value = re.sub(r"\s*```$", "", value)
    return value.strip()


def extract_json(text: str) -> Any:
    value = strip_fences(text)
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        start_obj = value.find("{")
        start_arr = value.find("[")
        starts = [index for index in (start_obj, start_arr) if index >= 0]
        if not starts:
            raise
        start = min(starts)
        decoder = json.JSONDecoder()
        parsed, _ = decoder.raw_decode(value[start:])
        return parsed


def _as_str(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def parse_report(text: str) -> tuple[str, str | None]:
    markdown = strip_fences(text)
    if len(markdown) < 40:
        return "", "report is too short"
    return markdown, None


def parse_quiz(text: str) -> tuple[dict[str, Any], str | None]:
    try:
        data = extract_json(text)
    except (json.JSONDecodeError, ValueError):
        return {}, "quiz JSON was invalid"
    if not isinstance(data, dict):
        return {}, "quiz JSON was invalid"
    questions = data.get("questions")
    if not isinstance(questions, list) or len(questions) < 1:
        return {}, "quiz needs at least one question"
    cleaned: list[dict[str, Any]] = []
    for raw in questions:
        if not isinstance(raw, dict):
            return {}, "quiz question is invalid"
        question = _as_str(raw.get("question") or raw.get("prompt"))
        choices = raw.get("choices") or raw.get("options") or []
        if not question or not isinstance(choices, list) or len(choices) < 2:
            return {}, "quiz question is invalid"
        options = [_as_str(item) for item in choices]
        if any(not item for item in options):
            return {}, "quiz question is invalid"
        answer = raw.get("answer", raw.get("correct", 0))
        if isinstance(answer, str) and answer.strip().isdigit():
            answer = int(answer.strip())
        if isinstance(answer, str):
            try:
                answer = options.index(answer.strip())
            except ValueError:
                answer = 0
        if not isinstance(answer, int) or answer < 0 or answer >= len(options):
            return {}, "quiz answer is invalid"
        cleaned.append(
            {
                "question": question,
                "choices": options,
                "answer": answer,
                "explanation": _as_str(raw.get("explanation")),
            }
        )
    title = _as_str(data.get("title")) or "Quiz"
    return {"title": title, "questions": cleaned}, None


def parse_flashcards(text: str) -> tuple[dict[str, Any], str | None]:
    try:
        data = extract_json(text)
    except (json.JSONDecodeError, ValueError):
        return {}, "flashcards JSON was invalid"
    if not isinstance(data, dict):
        return {}, "flashcards JSON was invalid"
    cards = data.get("cards") or data.get("flashcards")
    if not isinstance(cards, list) or len(cards) < 1:
        return {}, "flashcards need at least one card"
    cleaned: list[dict[str, str]] = []
    for raw in cards:
        if not isinstance(raw, dict):
            return {}, "flashcard is invalid"
        front = _as_str(raw.get("front") or raw.get("term") or raw.get("question"))
        back = _as_str(raw.get("back") or raw.get("definition") or raw.get("answer"))
        if not front or not back:
            return {}, "flashcard is invalid"
        cleaned.append({"front": front, "back": back})
    title = _as_str(data.get("title")) or "Flashcards"
    return {"title": title, "cards": cleaned}, None


def _parse_node(raw: Any, *, depth: int = 0) -> dict[str, Any] | None:
    if depth > 8 or not isinstance(raw, dict):
        return None
    label = _as_str(raw.get("label") or raw.get("title") or raw.get("name"))
    if not label:
        return None
    children_raw = raw.get("children") or []
    children: list[dict[str, Any]] = []
    if isinstance(children_raw, list):
        for child in children_raw:
            parsed = _parse_node(child, depth=depth + 1)
            if parsed:
                children.append(parsed)
    return {"label": label, "children": children}


def parse_mind_map(text: str) -> tuple[dict[str, Any], str | None]:
    try:
        data = extract_json(text)
    except (json.JSONDecodeError, ValueError):
        return {}, "mind map JSON was invalid"
    if not isinstance(data, dict):
        return {}, "mind map JSON was invalid"
    root = data.get("root") if isinstance(data.get("root"), dict) else data
    parsed = _parse_node(root)
    if parsed is None:
        return {}, "mind map needs a root label"
    title = _as_str(data.get("title")) or parsed["label"]
    return {"title": title, "root": parsed}, None


def parse_audio_script(text: str) -> tuple[dict[str, Any], str | None]:
    try:
        data = extract_json(text)
    except (json.JSONDecodeError, ValueError):
        return {}, "audio script JSON was invalid"
    if not isinstance(data, dict):
        return {}, "audio script JSON was invalid"
    lines_raw = data.get("lines") or data.get("script") or []
    if not isinstance(lines_raw, list) or len(lines_raw) < 2:
        return {}, "audio script needs at least two lines"
    hosts_raw = data.get("hosts") or []
    hosts: list[dict[str, str]] = []
    if isinstance(hosts_raw, list):
        for index, raw in enumerate(hosts_raw[:2]):
            if isinstance(raw, dict):
                host_id = _as_str(raw.get("id")) or ("A" if index == 0 else "B")
                name = _as_str(raw.get("name")) or ("Host A" if host_id == "A" else "Host B")
                hosts.append({"id": host_id, "name": name})
    if len(hosts) < 2:
        hosts = [{"id": "A", "name": "Host A"}, {"id": "B", "name": "Host B"}]
    valid_ids = {host["id"] for host in hosts}
    lines: list[dict[str, str]] = []
    for raw in lines_raw:
        if not isinstance(raw, dict):
            return {}, "audio script line is invalid"
        host = _as_str(raw.get("host") or raw.get("speaker") or raw.get("id"))
        if host not in valid_ids:
            host = hosts[len(lines) % 2]["id"]
        text_line = _as_str(raw.get("text") or raw.get("line"))
        if not text_line:
            return {}, "audio script line is invalid"
        lines.append({"host": host, "text": text_line})
    if len(lines) < 2:
        return {}, "audio script needs at least two lines"
    title = _as_str(data.get("title")) or "Audio overview"
    return {"title": title, "hosts": hosts, "lines": lines}, None


def parse_slides(text: str) -> tuple[dict[str, Any], str | None]:
    try:
        data = extract_json(text)
    except (json.JSONDecodeError, ValueError):
        return {}, "slides JSON was invalid"
    if not isinstance(data, dict):
        return {}, "slides JSON was invalid"
    slides_raw = data.get("slides") or data.get("outline") or []
    if not isinstance(slides_raw, list) or len(slides_raw) < 1:
        return {}, "slide deck needs at least one slide"
    slides: list[dict[str, Any]] = []
    for raw in slides_raw:
        if not isinstance(raw, dict):
            return {}, "slide is invalid"
        title = _as_str(raw.get("title") or raw.get("heading"))
        bullets_raw = raw.get("bullets") or raw.get("points") or raw.get("items") or []
        bullets = [_as_str(item) for item in bullets_raw] if isinstance(bullets_raw, list) else []
        bullets = [item for item in bullets if item]
        body = _as_str(raw.get("body"))
        if not title and not bullets and not body:
            return {}, "slide is invalid"
        slides.append(
            {
                "title": title or f"Slide {len(slides) + 1}",
                "bullets": bullets,
                "notes": _as_str(raw.get("notes")),
                "body": body,
            }
        )
    title = _as_str(data.get("title")) or (slides[0]["title"] if slides else "Slide deck")
    return {"title": title, "slides": slides}, None
