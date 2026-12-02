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


def _normalize_relpath(path: str) -> str:
    return path.replace("\\", "/").strip("/")


_DOCUMENT_EXTS = frozenset(
    {
        "ppt",
        "pptx",
        "pdf",
        "doc",
        "docx",
        "xls",
        "xlsx",
        "xlsm",
        "odt",
        "odp",
        "ods",
        "rtf",
        "txt",
        "htm",
        "html",
        "png",
        "jpg",
        "jpeg",
        "gif",
        "webp",
        "svg",
        "csv",
        "json",
        "xml",
        "md",
    }
)


def _markdown_alias(path: str) -> str:
    """Inbox file pin → markdown sibling (foo.pptx → foo.md). Unchanged otherwise."""
    path = _normalize_relpath(path)
    if not path:
        return ""
    name = path.rsplit("/", 1)[-1]
    if "." not in name:
        return path
    stem, ext = name.rsplit(".", 1)
    if not stem or ext.lower() not in _DOCUMENT_EXTS or ext.lower() == "md":
        return path
    parent, _, _ = path.rpartition("/")
    return f"{parent}/{stem}.md" if parent else f"{stem}.md"


def _node_matches_pin(node: dict, pin_path: str) -> bool:
    pin_path = _normalize_relpath(pin_path)
    node_path = _normalize_relpath(str(node.get("path") or ""))
    name = str(node.get("name") or "")
    file_meta = node.get("file") if isinstance(node.get("file"), dict) else {}
    inbox = _normalize_relpath(str(file_meta.get("inbox_relpath") or ""))
    markdown = _normalize_relpath(str(file_meta.get("markdown_relpath") or ""))
    pin_name = pin_path.rsplit("/", 1)[-1] if pin_path else ""
    pin_md = _markdown_alias(pin_path)
    if pin_path and pin_path in {node_path, inbox, markdown}:
        return True
    if pin_md and pin_md != pin_path and pin_md in {node_path, inbox, markdown}:
        return True
    pin_md_name = pin_md.rsplit("/", 1)[-1] if pin_md else ""
    if pin_name and name in {pin_name, pin_md_name} and (
        not node_path
        or node_path.endswith("/" + pin_name)
        or node_path == pin_name
        or (pin_md_name and (node_path.endswith("/" + pin_md_name) or node_path == pin_md_name))
    ):
        return True
    return False


def _child_for_pin(node: dict, pin_path: str) -> dict | None:
    for child in node.get("children") or []:
        if isinstance(child, dict) and _node_matches_pin(child, pin_path):
            return child
    return None


async def _tree_node(dochub: DochubClient, user_id: str, library: str, path: str) -> dict | None:
    try:
        tree_body = await dochub.get_tree(user_id, library=library, path=path)
    except DochubError:
        return None
    node = tree_body.get("tree")
    return node if isinstance(node, dict) else None


async def _tree_node_for_pin(
    dochub: DochubClient, user_id: str, library: str, path: str
) -> dict | None:
    """Dochub /v1/tree is folder-scoped: a file pin 404s with 'folder not found'."""
    node = await _tree_node(dochub, user_id, library, path)
    if node is not None:
        if path and node.get("type") == "dir" and not _node_matches_pin(node, path):
            child = _child_for_pin(node, path)
            if child is not None:
                return child
        return node
    pin_path = _normalize_relpath(path)
    if not pin_path or "/" not in pin_path:
        return None
    parent, _, _ = pin_path.rpartition("/")
    parent_node = await _tree_node(dochub, user_id, library, parent)
    if parent_node is None:
        return None
    return _child_for_pin(parent_node, pin_path)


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
        node = await _tree_node_for_pin(dochub, user_id, library, path)
        found: list[dict] = []
        if isinstance(node, dict):
            _collect_markdown_files(node, found)
        added = 0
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
            added += 1
            if len(candidates) >= MAX_FILES:
                break
        if added == 0:
            # File pins 404 on /v1/tree; if the tree node also lacks
            # markdown_relpath, still try the conventional .md sibling.
            alias = _markdown_alias(path)
            if (
                alias
                and alias != _normalize_relpath(path)
                and not _should_drop(library, path, alias)
            ):
                key = (library, alias)
                if key not in seen:
                    seen.add(key)
                    candidates.append(key)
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
