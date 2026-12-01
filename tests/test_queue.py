import time

HEADERS = {"X-User-Id": "1"}
INFOGRAPHIC = {
    "type": "infographic",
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
    created = client.post("/v1/studio/jobs", headers=HEADERS, json=INFOGRAPHIC)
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
    path = f"private:studio/{item_id}/infographic.html"
    assert path not in fake_dochub.files_by_path
    assert not any(
        upload.get("relative_path") == f"studio/{item_id}/infographic.html"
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
    created = client.post("/v1/studio/jobs", headers=HEADERS, json=INFOGRAPHIC)
    item_id = created.json()["job"]["item_id"]
    item = _poll_item(client, "chat-1", item_id)
    assert item is not None and item["status"] == "succeeded"
    path = f"private:studio/{item_id}/infographic.html"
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
        json={**INFOGRAPHIC, "title": "Q3 controls!"},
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
        json={**INFOGRAPHIC, "chatId": "chat-2", "title": "!!!"},
    )
    empty_id = empty.json()["job"]["item_id"]
    empty_item = _poll_item(client, "chat-2", empty_id)
    assert empty_item is not None and empty_item["status"] == "succeeded"
    fallback = client.get(
        f"/v1/studio/items/{empty_id}/content",
        params={"download": "1"},
        headers=HEADERS,
    )
    assert "infographic.html" in fallback.headers.get("content-disposition", "")
