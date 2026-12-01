"""Pin-scoped source pack (spec section 5.6)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from studio.dochub import DochubClient, DochubError

MAX_PINS = 5
MAX_FILES = 8
MAX_BYTES = 8192
ZERO_SOURCES = "No readable sources under the pinned folders."


class PackError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass
class PackResult:
    files: list[dict[str, str]] = field(default_factory=list)
    files_total: int = 0
    files_packed: int = 0

    def prompt_text(self) -> str:
        blocks = [
            f"[Source {index}] {item['label']}\n{item['text']}"
            for index, item in enumerate(self.files, start=1)
        ]
        return "\n\n".join(blocks)


def _segments(path: str) -> list[str]:
    return [part for part in path.replace("\\", "/").split("/") if part]


def _has_segment(path: str, name: str) -> bool:
    return name in _segments(path)


def _markdown_relpath(node: dict) -> str:
    file_meta = node.get("file") or {}
    value = file_meta.get("markdown_relpath")
    if not isinstance(value, str):
        return ""
    return value.strip()


def _is_structured_knowledge_node(node: dict | None) -> bool:
    if not node or node.get("type") != "dir":
        return False
    if node.get("wiki"):
        return True
    wiki_dir = next(
        (
            child
            for child in (node.get("children") or [])
            if child.get("type") == "dir" and child.get("name") == "wiki"
        ),
        None,
    )
    if wiki_dir is None:
        return False
    return any(
        child.get("type") == "file"
        and (
            child.get("name") == "index.md"
            or str(child.get("path") or "").replace("\\", "/").endswith("wiki/index.md")
        )
        for child in (wiki_dir.get("children") or [])
    )


def _wiki_child(node: dict) -> dict | None:
    return next(
        (
            child
            for child in (node.get("children") or [])
            if child.get("type") == "dir" and child.get("name") == "wiki"
        ),
        None,
    )


def _collect_markdown_files(node: dict, out: list[dict]) -> None:
    if node.get("type") == "file":
        if _markdown_relpath(node):
            out.append(node)
        return
    if node.get("type") != "dir":
        return
    if _is_structured_knowledge_node(node):
        wiki = _wiki_child(node)
        if wiki is not None:
            _collect_markdown_files(wiki, out)
            return
    for child in node.get("children") or []:
        _collect_markdown_files(child, out)


def _should_drop(library: str, path: str, markdown_relpath: str) -> bool:
    if _has_segment(path, "studio") or _has_segment(markdown_relpath, "studio"):
        return True
    if library == "public" and (
        _has_segment(path, "sfc") or _has_segment(markdown_relpath, "sfc")
    ):
        return True
    return False


def _is_binary(text: str) -> bool:
    return "\0" in text


async def pack_sources(
    user_id: str,
    pins: list[dict],
    dochub: DochubClient,
) -> PackResult:
    candidates: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    for pin in pins[:MAX_PINS]:
        library = pin.get("library") or "private"
        path = pin.get("path") or ""
        try:
            tree_body = await dochub.get_tree(user_id, library=library, path=path)
        except DochubError:
            continue
        node = tree_body.get("tree")
        if not isinstance(node, dict):
            continue
        found: list[dict] = []
        _collect_markdown_files(node, found)
        for file_node in found:
            rel = _markdown_relpath(file_node)
            node_path = str(file_node.get("path") or "")
            if _should_drop(library, node_path, rel):
                continue
            key = (library, rel)
            if key in seen:
                continue
            seen.add(key)
            candidates.append(key)
            if len(candidates) >= MAX_FILES:
                break
        if len(candidates) >= MAX_FILES:
            break

    packed: list[dict[str, str]] = []
    for library, rel in candidates:
        try:
            body = await dochub.get_document(
                user_id,
                path=rel,
                library=library,
                max_bytes=MAX_BYTES,
                line_numbers=False,
            )
        except DochubError:
            continue
        document = body.get("document") if isinstance(body, dict) else None
        text = document.get("text") if isinstance(document, dict) else None
        if not isinstance(text, str) or not text.strip() or _is_binary(text):
            continue
        packed.append({"label": f"{library}:{rel}", "text": text})

    if not packed:
        raise PackError(ZERO_SOURCES)
    return PackResult(files=packed, files_total=len(candidates), files_packed=len(packed))
