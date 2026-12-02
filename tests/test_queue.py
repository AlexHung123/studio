import time

HEADERS = {"X-User-Id": "1"}
INFOGRAPHIC = {
    "type": "infographic",
    "chatId": "chat-1",
    "pins": [{"library": "private", "path": "notes"}],
}
HTML_POSTER = {
    "type": "html_poster",
    "chatId": "chat-1",
    "pins": [{"library": "private", "path": "notes"}],
}


def _poll_item(client, chat_id, item_id, headers=HEADERS):
    item = None
    for _ in range(50):
        listed = client.get(
            "/v1/studio/items",
            params={"chatId": chat_id},
            headers=headers,
        )
        items = {row["id"]: row for row in listed.json().get("items", [])}
        item = items.get(item_id)
        if item is None or item["status"] in {"succeeded", "failed"}:
            return item
        time.sleep(0.05)
    return item


def test_delete_cancels_before_upload(client, fake_dochub):
    created = client.post("/v1/studio/jobs", headers=HEADERS, json=HTML_POSTER)
    assert created.status_code == 202
    item_id = created.json()["job"]["item_id"]
    job_id = created.json()["job"]["id"]

    deleted = client.delete(f"/v1/studio/items/{item_id}", headers=HEADERS)
    assert deleted.status_code == 200
    assert deleted.json() == {"ok": True, "id": item_id}

    again = client.delete(f"/v1/studio/items/{item_id}", headers=HEADERS)
    assert again.status_code == 200
    assert again.json() == {"ok": True, "id": item_id}

    listed = client.get(
        "/v1/studio/items", params={"chatId": "chat-1"}, headers=HEADERS
    )
    assert all(row["id"] != item_id for row in listed.json()["items"])

    client.app.state.hold_workers = False
    if getattr(client.app.state, "job_queue", None):
        client.app.state.job_queue.notify()

    for _ in range(50):
        job = client.get(f"/v1/studio/jobs/{job_id}", headers=HEADERS)
        assert job.status_code == 200
        body = job.json()["job"]
        if body["status"] in {"succeeded", "failed"}:
            break
        time.sleep(0.05)
    assert body["status"] == "failed"
    assert body["last_error"] == "cancelled"
    path = f"private:studio/{item_id}/poster.html"
    assert path not in fake_dochub.files_by_path
    assert not any(
        upload.get("relative_path") == f"studio/{item_id}/poster.html"
        for upload in fake_dochub.uploads
    )


def test_delete_wrong_user_404(client, fake_dochub):
    created = client.post("/v1/studio/jobs", headers=HEADERS, json=INFOGRAPHIC)
    item_id = created.json()["job"]["item_id"]
    res = client.delete(f"/v1/studio/items/{item_id}", headers={"X-User-Id": "2"})
    assert res.status_code == 404
    listed = client.get(
        "/v1/studio/items", params={"chatId": "chat-1"}, headers=HEADERS
    )
    assert any(row["id"] == item_id for row in listed.json()["items"])


def test_delete_after_upload_removes_dochub_folder(client, fake_dochub):
    client.app.state.hold_workers = False
    created = client.post("/v1/studio/jobs", headers=HEADERS, json=HTML_POSTER)
    item_id = created.json()["job"]["item_id"]
    item = _poll_item(client, "chat-1", item_id)
    assert item is not None and item["status"] == "succeeded"
    path = f"private:studio/{item_id}/poster.html"
    assert path in fake_dochub.files_by_path

    deleted = client.delete(f"/v1/studio/items/{item_id}", headers=HEADERS)
    assert deleted.status_code == 200
    assert path not in fake_dochub.files_by_path
    assert any(
        entry.get("path") == f"studio/{item_id}"
        and entry.get("library") == "private"
        and entry.get("user_id") == "1"
        for entry in fake_dochub.folder_deletes
    )
    listed = client.get(
        "/v1/studio/items", params={"chatId": "chat-1"}, headers=HEADERS
    )
    assert all(row["id"] != item_id for row in listed.json()["items"])


def test_content_download_filename(client, fake_dochub):
    client.app.state.hold_workers = False
    created = client.post(
        "/v1/studio/jobs",
        headers=HEADERS,
        json={**HTML_POSTER, "title": "Q3 controls!"},
    )
    item_id = created.json()["job"]["item_id"]
    item = _poll_item(client, "chat-1", item_id)
    assert item is not None and item["status"] == "succeeded"

    preview = client.get(f"/v1/studio/items/{item_id}/content", headers=HEADERS)
    assert preview.status_code == 200
    assert "content-disposition" not in {k.lower() for k in preview.headers}

    download = client.get(
        f"/v1/studio/items/{item_id}/content",
        params={"download": "1"},
        headers=HEADERS,
    )
    assert download.status_code == 200
    disposition = download.headers.get("content-disposition")
    assert disposition is not None
    assert "attachment" in disposition
    assert "Q3controls.html" in disposition
    assert "Q3 controls" not in disposition

    empty = client.post(
        "/v1/studio/jobs",
        headers=HEADERS,
        json={**HTML_POSTER, "chatId": "chat-2", "title": "!!!"},
    )
    empty_id = empty.json()["job"]["item_id"]
    empty_item = _poll_item(client, "chat-2", empty_id)
    assert empty_item is not None and empty_item["status"] == "succeeded"
    fallback = client.get(
        f"/v1/studio/items/{empty_id}/content",
        params={"download": "1"},
        headers=HEADERS,
    )
    assert "poster.html" in fallback.headers.get("content-disposition", "")



def _seed_job_and_item(
    *,
    status: str,
    created_at: str,
    item_id: str,
    job_id: str,
    user_id: str = "1",
    chat_id: str = "chat-1",
    title: str = "Seeded",
    typ: str = "html_poster",
):
    import asyncio
    import json

    from studio.config import load_settings
    from studio.db import connect_db, init_db

    async def _write():
        path = load_settings().sqlite_path
        await init_db(path)
        pins = json.dumps([{"library": "private", "path": "notes"}])
        async with connect_db() as db:
            await db.execute(
                """
                INSERT INTO jobs (
                  id, user_id, item_id, chat_id, type, status, stage, last_error,
                  instruction, previous_item_id, cancel_requested, files_packed, files_total,
                  pins_json, created_at, started_at, finished_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'upload', NULL, NULL, NULL, 0, NULL, NULL, ?, ?, ?, NULL)
                """,
                (job_id, user_id, item_id, chat_id, typ, status, pins, created_at,
                 created_at if status == "running" else None),
            )
            await db.execute(
                """
                INSERT INTO items (
                  id, user_id, chat_id, type, title, status, stage, job_id, source_count,
                  files_packed, files_total, pins_json, dochub_file_id, dochub_markdown_file_id,
                  relative_path, content_type, last_error, created_at, updated_at, deleted_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'upload', ?, 1, NULL, NULL, ?, NULL, NULL, NULL, NULL, NULL, ?, ?, NULL)
                """,
                (item_id, user_id, chat_id, typ, title, status, job_id, pins, created_at, created_at),
            )
            await db.commit()

    asyncio.run(_write())


def _app_client(fake_dochub, *, hold_workers=True, hold_after_claim=False):
    from fastapi.testclient import TestClient

    from studio.app import create_app
    from tests.conftest import FakeLLM, attach_clients

    app = create_app()
    app.state.hold_workers = hold_workers
    app.state.hold_after_claim = hold_after_claim
    attach_clients(app, fake_dochub, FakeLLM())
    return TestClient(app)


def test_boot_marks_running_interrupted(studio_data, fake_dochub):
    item_id = "aaaaaaaaaaaaaaaa"
    job_id = "job_aaaaaaaaaaaaaaaa"
    _seed_job_and_item(
        status="running",
        created_at="2026-12-01T00:00:00.000000Z",
        item_id=item_id,
        job_id=job_id,
    )
    fake_dochub.files_by_path[f"private:studio/{item_id}/infographic.html"] = b"<html></html>"

    with _app_client(fake_dochub, hold_workers=True) as client:
        item = client.get(f"/v1/studio/items/{item_id}", headers=HEADERS)
        assert item.status_code == 200
        body = item.json()
        assert body["status"] == "failed"
        assert body["last_error"] == "interrupted by restart"
        job = client.get(f"/v1/studio/jobs/{job_id}", headers=HEADERS)
        assert job.status_code == 200
        job_body = job.json()["job"]
        assert job_body["status"] == "failed"
        assert job_body["last_error"] == "interrupted by restart"
        assert not any(
            upload.get("relative_path") == f"studio/{item_id}/infographic.html"
            for upload in fake_dochub.uploads
        )
        assert any(
            entry.get("path") == f"studio/{item_id}"
            and entry.get("library") == "private"
            and entry.get("user_id") == "1"
            for entry in fake_dochub.folder_deletes
        )


def test_unhandled_worker_error_fails_job_and_drains_next(client, fake_dochub):
    real_upload = client.app.state.dochub_client.upload_file
    uploads = {"n": 0}

    async def wrapped(user_id, **kwargs):
        body = await real_upload(user_id, **kwargs)
        uploads["n"] += 1
        if uploads["n"] == 1:
            return {"file": {}}
        return body

    client.app.state.dochub_client.upload_file = wrapped
    first = client.post("/v1/studio/jobs", headers=HEADERS, json=HTML_POSTER)
    second = client.post("/v1/studio/jobs", headers=HEADERS, json=HTML_POSTER)
    assert first.status_code == 202
    assert second.status_code == 202
    client.app.state.hold_workers = False
    if getattr(client.app.state, "job_queue", None):
        client.app.state.job_queue.notify()

    first_item = _poll_item(client, "chat-1", first.json()["job"]["item_id"])
    second_item = _poll_item(client, "chat-1", second.json()["job"]["item_id"])
    assert first_item is not None
    assert first_item["status"] == "failed"
    assert second_item is not None
    assert second_item["status"] == "succeeded"


def test_boot_requeues_fifo_and_llm_sem_is_one(studio_data, fake_dochub):
    first_item = "bbbbbbbbbbbbbbbb"
    second_item = "cccccccccccccccc"
    first_job = "job_bbbbbbbbbbbbbbbb"
    second_job = "job_cccccccccccccccc"
    _seed_job_and_item(
        status="queued",
        created_at="2026-12-01T00:00:01.000000Z",
        item_id=first_item,
        job_id=first_job,
        title="First",
    )
    _seed_job_and_item(
        status="queued",
        created_at="2026-12-01T00:00:02.000000Z",
        item_id=second_item,
        job_id=second_job,
        title="Second",
    )

    with _app_client(fake_dochub, hold_workers=True) as client:
        first = client.get(f"/v1/studio/items/{first_item}", headers=HEADERS).json()
        second = client.get(f"/v1/studio/items/{second_item}", headers=HEADERS).json()
        assert first["status"] == "queued"
        assert second["status"] == "queued"

        client.app.state.hold_after_claim = True
        client.app.state.hold_workers = False
        if getattr(client.app.state, "job_queue", None):
            client.app.state.job_queue.notify()

        running = None
        for _ in range(50):
            first = client.get(f"/v1/studio/items/{first_item}", headers=HEADERS).json()
            second = client.get(f"/v1/studio/items/{second_item}", headers=HEADERS).json()
            if first["status"] == "running":
                running = first
                break
            time.sleep(0.05)
        assert running is not None
        assert first["id"] == first_item
        assert first["status"] == "running"
        assert second["status"] == "queued"

        client.app.state.hold_after_claim = False
        first = _poll_item(client, "chat-1", first_item)
        second = _poll_item(client, "chat-1", second_item)
        assert first is not None and first["status"] == "succeeded"
        assert second is not None and second["status"] == "succeeded"
