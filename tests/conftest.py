"""Shared fixtures: tmp SQLite and an in-memory fake Dochub."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from fastapi.testclient import TestClient

from studio.app import create_app
from studio.dochub import DochubClient
from studio.llm import LlmClient

def make_dir(
    name: str, path: str, children: list | None = None, wiki: bool = False
) -> dict:
    node: dict = {
        "type": "dir",
        "name": name,
        "path": path,
        "children": children or [],
    }
    if wiki:
        node["wiki"] = True
    return node


def make_file(
    name: str,
    path: str,
    markdown_relpath: str | None = None,
    inbox_relpath: str | None = None,
) -> dict:
    return {
        "type": "file",
        "name": name,
        "path": path,
        "file": {
            "id": path or name,
            "original_filename": name,
            "inbox_relpath": inbox_relpath or "",
            "markdown_relpath": markdown_relpath or "",
            "size_bytes": 0,
        },
    }


def node_at_path(root: dict | None, path: str) -> dict | None:
    if root is None:
        return None
    if not path:
        return root
    current = root
    for part in path.split("/"):
        if not part:
            continue
        current = next(
            (
                child
                for child in (current.get("children") or [])
                if child.get("name") == part
            ),
            None,
        )
        if current is None:
            return None
    return current





def seed_default_sources(fake: "FakeDochub", *user_ids: str) -> None:
    if not user_ids:
        user_ids = ("1", "2")
    for user_id in user_ids:
        fake.trees[(user_id, "private")] = make_dir(
            "",
            "",
            [
                make_dir(
                    "notes",
                    "notes",
                    [
                        make_file(
                            "q3.md",
                            "notes/q3.md",
                            markdown_relpath="notes/q3.md",
                        )
                    ],
                )
            ],
        )
        fake.documents[(user_id, "private", "notes/q3.md")] = (
            "# Q3\nControls and findings from the quarterly review.\n"
        )


class FakeLLM:
    def __init__(self) -> None:
        self.requests: list[dict] = []
        self._queue: list[tuple[int, dict]] = []
        self.app = FastAPI()
        self._bind()

    def enqueue(
        self,
        *,
        content: str,
        finish_reason: str = "stop",
        status_code: int = 200,
    ) -> None:
        self._queue.append(
            (
                status_code,
                {
                    "choices": [
                        {
                            "finish_reason": finish_reason,
                            "message": {"role": "assistant", "content": content},
                        }
                    ]
                },
            )
        )

    def enqueue_error(self, *, status_code: int, body: dict) -> None:
        self._queue.append((status_code, body))

    def _bind(self) -> None:
        fake = self

        @fake.app.post("/v1/chat/completions")
        async def chat_completions(request: Request):
            payload = await request.json()
            fake.requests.append(payload)
            if fake._queue:
                status, body = fake._queue.pop(0)
            else:
                status, body = 200, {
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {
                                "role": "assistant",
                                "content": (
                                    "<!DOCTYPE html><html><head><title>Default</title></head>"
                                    "<body><div>" + ("x" * 180) + "</div></body></html>"
                                ),
                            },
                        }
                    ]
                }
            return JSONResponse(status_code=status, content=body)


def attach_clients(app, fake_dochub: "FakeDochub", fake_llm: FakeLLM) -> None:
    app.state.dochub_client = DochubClient(
        transport=httpx.ASGITransport(app=fake_dochub.app),
        base_url="http://dochub",
    )
    app.state.llm_client = LlmClient(
        transport=httpx.ASGITransport(app=fake_llm.app),
        base_url="http://llm/v1",
    )


class FakeDochub:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.files_by_path: dict[str, bytes] = {}
        self.uploads: list[dict] = []
        self.folder_deletes: list[dict] = []
        self.trees: dict[tuple[str, str], dict] = {}
        self.documents: dict[tuple[str, str, str], str] = {}
        self.document_errors: dict[tuple[str, str, str], int] = {}
        self.app = FastAPI()
        self._bind()

    def _bind(self) -> None:
        fake = self
        counter = {"n": 0}

        @fake.app.post("/v1/files")
        async def upload(
            request: Request,
            file: UploadFile = File(),
            markdown: UploadFile | None = File(default=None),
            relative_path: str = Form(),
            library: str = Form("private"),
        ):
            counter["n"] += 1
            file_id = f"file_{counter['n']:04d}"
            data = await file.read()
            fake.files[file_id] = data
            fake.files_by_path[f"{library}:{relative_path}"] = data
            fake.uploads.append(
                {
                    "library": library,
                    "user_id": request.headers.get("x-user-id"),
                    "relative_path": relative_path,
                    "file_id": file_id,
                    "filename": file.filename,
                }
            )
            return JSONResponse(
                status_code=202,
                content={"file": {"id": file_id}, "task": {"id": f"task_{file_id}"}},
            )

        @fake.app.get("/v1/files/{file_id}/content")
        async def content(file_id: str, tree: str = "inbox"):
            data = fake.files.get(file_id)
            if data is None:
                return Response(status_code=404)
            return Response(content=data, media_type="application/octet-stream")

        @fake.app.post("/v1/folders/delete")
        async def delete_folder(request: Request, payload: dict):
            path = str(payload.get("path") or "")
            library = str(payload.get("library") or "private")
            prefix = f"{library}:{path}"
            for key in list(fake.files_by_path):
                if key == prefix or key.startswith(prefix.rstrip("/") + "/"):
                    del fake.files_by_path[key]
            fake.folder_deletes.append(
                {
                    "path": path,
                    "library": library,
                    "user_id": request.headers.get("x-user-id"),
                }
            )
            return {"ok": True}

        @fake.app.get("/v1/tree")
        async def tree(request: Request, library: str = "private", path: str = ""):
            user_id = request.headers.get("x-user-id") or ""
            root = fake.trees.get((user_id, library))
            node = node_at_path(root, path)
            if node is None:
                return JSONResponse(status_code=404, content={"error": "not_found"})
            return {
                "user_id": user_id,
                "library": library,
                "tree": node,
            }

        @fake.app.get("/v1/documents")
        async def documents(
            request: Request,
            path: str,
            library: str = "private",
            max_bytes: int | None = None,
            line_numbers: str = "0",
        ):
            user_id = request.headers.get("x-user-id") or ""
            key = (user_id, library, path)
            if key in fake.document_errors:
                return JSONResponse(
                    status_code=fake.document_errors[key],
                    content={"error": "not_found"},
                )
            if key not in fake.documents:
                return JSONResponse(status_code=404, content={"error": "not_found"})
            text = fake.documents[key]
            if max_bytes is not None and max_bytes >= 0:
                encoded = text.encode("utf-8")
                if len(encoded) > max_bytes:
                    text = encoded[:max_bytes].decode("utf-8", errors="ignore")
            return {
                "user_id": user_id,
                "document": {"path": path, "text": text, "bytes": len(text.encode("utf-8"))},
            }


@pytest.fixture
def studio_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data = tmp_path / "studio-data"
    data.mkdir()
    monkeypatch.setenv("STUDIO_DATA", str(data))
    return data


@pytest.fixture(autouse=True)
def _isolate_studio_data(studio_data: Path) -> Path:
    return studio_data


@pytest.fixture
def fake_dochub() -> FakeDochub:
    fake = FakeDochub()
    seed_default_sources(fake)
    return fake


@pytest.fixture
def fake_llm() -> FakeLLM:
    return FakeLLM()


@pytest.fixture
def client(studio_data: Path, fake_dochub: FakeDochub, fake_llm: FakeLLM) -> TestClient:
    app = create_app()
    app.state.hold_workers = True
    attach_clients(app, fake_dochub, fake_llm)
    with TestClient(app) as test_client:
        yield test_client
