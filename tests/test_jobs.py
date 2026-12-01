import time

from fastapi.testclient import TestClient

import aiosqlite

from studio.config import load_settings

HEADERS = {"X-User-Id": "1"}
INFOGRAPHIC = {
    "type": "infographic",
    "chatId": "chat-1",
    "pins": [{"library": "private", "path": "notes"}],
}


def test_create_job_202(client):
    res = client.post(
        "/v1/studio/jobs",
        headers={"X-User-Id": "1"},
        json={
            "type": "infographic",
            "chatId": "chat-1",
            "pins": [{"library": "private", "path": "notes"}],
        },
    )
    assert res.status_code == 202
    job = res.json()["job"]
    assert job["status"] == "queued"
    assert job["item_id"]
    listed = client.get(
        "/v1/studio/items",
        params={"chatId": "chat-1"},
        headers={"X-User-Id": "1"},
    )
    assert listed.status_code == 200
    item = listed.json()["items"][0]
    assert "dochub_file_id" not in item
    assert item["source_count"] == 1
    assert item["job_id"] == job["id"]


def test_wrong_user_404(client):
    created = client.post(
        "/v1/studio/jobs",
        headers={"X-User-Id": "1"},
        json={
            "type": "infographic",
            "chatId": "chat-1",
            "pins": [{"library": "private", "path": "notes"}],
        },
    )
    item_id = created.json()["job"]["item_id"]
    res = client.get(f"/v1/studio/items/{item_id}", headers={"X-User-Id": "2"})
    assert res.status_code == 404


def test_queue_cap_429(client):
    body = {
        "type": "infographic",
        "chatId": "chat-1",
        "pins": [{"library": "private", "path": "notes"}],
    }
    assert client.post("/v1/studio/jobs", headers={"X-User-Id": "1"}, json=body).status_code == 202
    assert client.post("/v1/studio/jobs", headers={"X-User-Id": "1"}, json=body).status_code == 202
    third = client.post("/v1/studio/jobs", headers={"X-User-Id": "1"}, json=body)
    assert third.status_code == 429
    assert third.json()["error"] == "queue_full"


def test_unsupported_type(client):
    res = client.post(
        "/v1/studio/jobs",
        headers={"X-User-Id": "1"},
        json={
            "type": "video_overview",
            "chatId": "chat-1",
            "pins": [{"library": "private", "path": "notes"}],
        },
    )
    assert res.status_code == 400
    assert res.json()["error"] == "unsupported_type"


def test_quiz_type_accepted(client):
    res = client.post(
        "/v1/studio/jobs",
        headers={"X-User-Id": "1"},
        json={
            "type": "quiz",
            "chatId": "chat-1",
            "pins": [{"library": "private", "path": "notes"}],
        },
    )
    assert res.status_code == 202, res.text
    assert res.json()["job"]["type"] == "quiz"


def test_html_poster_type_accepted(client):
    res = client.post(
        "/v1/studio/jobs",
        headers={"X-User-Id": "1"},
        json={
            "type": "html_poster",
            "chatId": "chat-1",
            "pins": [{"library": "private", "path": "notes"}],
        },
    )
    assert res.status_code == 202
    assert res.json()["job"]["type"] == "html_poster"
    item_id = res.json()["job"]["item_id"]
    item = client.get(f"/v1/studio/items/{item_id}", headers={"X-User-Id": "1"}).json()
    if "item" in item:
        item = item["item"]
    assert item["title"] == "HTML poster · notes"


def test_missing_chat_id(client: TestClient):
    res = client.post("/v1/studio/jobs", headers=HEADERS, json={
        "type": "infographic",
        "pins": [{"library": "private", "path": "notes"}],
    })
    assert res.status_code == 400
    assert res.json() == {"error": "bad_request", "message": "chatId is required."}


def test_list_items_without_chat_id_returns_all_for_user(client: TestClient):
    first = client.post("/v1/studio/jobs", headers=HEADERS, json=INFOGRAPHIC)
    time.sleep(0.01)
    second = client.post(
        "/v1/studio/jobs",
        headers=HEADERS,
        json={**INFOGRAPHIC, "chatId": "chat-2"},
    )
    other = client.post(
        "/v1/studio/jobs",
        headers={"X-User-Id": "2"},
        json=INFOGRAPHIC,
    )
    first_id = first.json()["job"]["item_id"]
    second_id = second.json()["job"]["item_id"]
    other_id = other.json()["job"]["item_id"]

    chat1 = client.get("/v1/studio/items", params={"chatId": "chat-1"}, headers=HEADERS)
    assert chat1.status_code == 200
    assert [item["id"] for item in chat1.json()["items"]] == [first_id]

    chat2 = client.get("/v1/studio/items", params={"chatId": "chat-2"}, headers=HEADERS)
    assert [item["id"] for item in chat2.json()["items"]] == [second_id]

    listed = client.get("/v1/studio/items", headers=HEADERS)
    assert listed.status_code == 200
    ids = [item["id"] for item in listed.json()["items"]]
    assert ids[0] == second_id
    assert first_id in ids
    assert other_id not in ids
    assert {item["chat_id"] for item in listed.json()["items"]} == {"chat-1", "chat-2"}

    listed_all = client.get(
        "/v1/studio/items",
        params={"all": "1", "chatId": "chat-1"},
        headers=HEADERS,
    )
    assert listed_all.status_code == 200
    assert {item["id"] for item in listed_all.json()["items"]} == {first_id, second_id}

    other_list = client.get("/v1/studio/items", headers={"X-User-Id": "2"})
    assert other_list.status_code == 200
    other_ids = [item["id"] for item in other_list.json()["items"]]
    assert other_ids == [other_id]
    assert first_id not in other_ids
    assert second_id not in other_ids

    import asyncio

    async def soft_delete():
        path = load_settings().sqlite_path
        async with aiosqlite.connect(path) as db:
            await db.execute(
                "UPDATE items SET deleted_at = ? WHERE id = ?",
                ("2026-12-01T00:00:00Z", first_id),
            )
            await db.commit()

    asyncio.run(soft_delete())
    after_delete = client.get("/v1/studio/items", headers=HEADERS)
    after_ids = [item["id"] for item in after_delete.json()["items"]]
    assert first_id not in after_ids
    assert second_id in after_ids
    assert other_id not in after_ids


def test_empty_pins_rejected_before_enqueue(client: TestClient):
    res = client.post("/v1/studio/jobs", headers=HEADERS, json={
        "type": "infographic",
        "chatId": "chat-1",
        "pins": [],
    })
    assert res.status_code == 400
    assert res.json() == {
        "error": "bad_request",
        "message": "Pin a Knowledge folder first.",
    }


def test_create_job_requires_auth(client: TestClient):
    res = client.post("/v1/studio/jobs", json=INFOGRAPHIC)
    assert res.status_code == 401


def test_default_title_and_get_item(client: TestClient):
    res = client.post("/v1/studio/jobs", headers=HEADERS, json=INFOGRAPHIC)
    job = res.json()["job"]
    assert job["type"] == "infographic"
    assert job["chat_id"] == "chat-1"
    assert job["id"].startswith("job_")
    assert "replace" not in job
    item_res = client.get(f"/v1/studio/items/{job['item_id']}", headers=HEADERS)
    assert item_res.status_code == 200
    item = item_res.json()
    if "item" in item:
        item = item["item"]
    assert item["title"] == "Infographic · notes"
    assert item["status"] == "queued"
    assert item["job_id"] == job["id"]
    assert item["pins"] == [{"library": "private", "path": "notes"}]
    assert "dochub_file_id" not in item


def test_get_job_same_user(client: TestClient):
    created = client.post("/v1/studio/jobs", headers=HEADERS, json=INFOGRAPHIC)
    job_id = created.json()["job"]["id"]
    res = client.get(f"/v1/studio/jobs/{job_id}", headers=HEADERS)
    assert res.status_code == 200
    body = res.json()
    assert body["job"]["id"] == job_id
    assert body["job"]["status"] == "queued"
    other = client.get(f"/v1/studio/jobs/{job_id}", headers={"X-User-Id": "2"})
    assert other.status_code == 404


def test_queue_cap_is_per_user_not_chat(client: TestClient):
    body = dict(INFOGRAPHIC)
    assert client.post("/v1/studio/jobs", headers=HEADERS, json=body).status_code == 202
    body2 = {**body, "chatId": "chat-2"}
    assert client.post("/v1/studio/jobs", headers=HEADERS, json=body2).status_code == 202
    third = client.post("/v1/studio/jobs", headers=HEADERS, json=body)
    assert third.status_code == 429
    assert third.json() == {
        "error": "queue_full",
        "message": "You already have 2 Studio jobs waiting.",
    }
    other_user = client.post(
        "/v1/studio/jobs",
        headers={"X-User-Id": "2"},
        json=body,
    )
    assert other_user.status_code == 202


def test_previous_item_wrong_user_or_chat_404(client: TestClient):
    created = client.post("/v1/studio/jobs", headers=HEADERS, json=INFOGRAPHIC)
    item_id = created.json()["job"]["item_id"]
    other_user = client.post(
        "/v1/studio/jobs",
        headers={"X-User-Id": "2"},
        json={**INFOGRAPHIC, "previousItemId": item_id},
    )
    assert other_user.status_code == 404
    assert other_user.json()["message"] == "Studio item not found."
    other_chat = client.post(
        "/v1/studio/jobs",
        headers=HEADERS,
        json={**INFOGRAPHIC, "chatId": "chat-2", "previousItemId": item_id},
    )
    assert other_chat.status_code == 404


def test_previous_item_in_progress_409(client: TestClient):
    created = client.post("/v1/studio/jobs", headers=HEADERS, json=INFOGRAPHIC)
    item_id = created.json()["job"]["item_id"]
    job = created.json()["job"]
    res = client.post(
        "/v1/studio/jobs",
        headers=HEADERS,
        json={**INFOGRAPHIC, "previousItemId": item_id},
    )
    assert res.status_code == 409
    body = res.json()
    assert body["error"] == "job_in_progress"
    assert body["message"] == "This Studio item is already generating."
    assert body["job"]["id"] == job["id"]
    assert body["job"]["item_id"] == item_id
    assert "replace" not in body["job"]


def test_instruction_and_title_limits(client: TestClient):
    ok = client.post(
        "/v1/studio/jobs",
        headers=HEADERS,
        json={**INFOGRAPHIC, "instruction": "字" * 4096, "title": "Custom"},
    )
    assert ok.status_code == 202
    item_id = ok.json()["job"]["item_id"]
    item = client.get(f"/v1/studio/items/{item_id}", headers=HEADERS).json()
    if "item" in item:
        item = item["item"]
    assert item["title"] == "Custom"

    long_instruction = client.post(
        "/v1/studio/jobs",
        headers=HEADERS,
        json={**INFOGRAPHIC, "instruction": "a" * 4097},
    )
    assert long_instruction.status_code == 400
    assert long_instruction.json() == {
        "error": "bad_request",
        "message": "Instruction is too long.",
    }

    long_title = client.post(
        "/v1/studio/jobs",
        headers=HEADERS,
        json={**INFOGRAPHIC, "title": "t" * 201},
    )
    assert long_title.status_code == 400
    assert long_title.json() == {
        "error": "bad_request",
        "message": "Title is too long.",
    }


def test_list_order_and_excludes_deleted(client: TestClient):
    first = client.post("/v1/studio/jobs", headers=HEADERS, json=INFOGRAPHIC)
    time.sleep(0.01)
    second = client.post("/v1/studio/jobs", headers=HEADERS, json=INFOGRAPHIC)
    first_id = first.json()["job"]["item_id"]
    second_id = second.json()["job"]["item_id"]
    listed = client.get("/v1/studio/items", params={"chatId": "chat-1"}, headers=HEADERS)
    ids = [item["id"] for item in listed.json()["items"]]
    assert ids[0] == second_id
    assert first_id in ids

    import asyncio

    async def soft_delete():
        path = load_settings().sqlite_path
        async with aiosqlite.connect(path) as db:
            await db.execute(
                "UPDATE items SET deleted_at = ? WHERE id = ?",
                ("2026-12-01T00:00:00Z", first_id),
            )
            await db.commit()

    asyncio.run(soft_delete())
    listed = client.get("/v1/studio/items", params={"chatId": "chat-1"}, headers=HEADERS)
    ids = [item["id"] for item in listed.json()["items"]]
    assert first_id not in ids
    assert second_id in ids
    gone = client.get(f"/v1/studio/items/{first_id}", headers=HEADERS)
    assert gone.status_code == 404


def test_html_poster_job_uploads_private_studio_html(client, fake_dochub):
    client.app.state.hold_workers = False
    res = client.post(
        "/v1/studio/jobs",
        headers={"X-User-Id": "1"},
        json={
            "type": "html_poster",
            "chatId": "chat-1",
            "pins": [{"library": "private", "path": "notes"}],
        },
    )
    item_id = res.json()["job"]["item_id"]
    # poll
    item = None
    for _ in range(50):
        listed = client.get(
            "/v1/studio/items",
            params={"chatId": "chat-1"},
            headers={"X-User-Id": "1"},
        )
        item = listed.json()["items"][0]
        if item["status"] in {"succeeded", "failed"}:
            break
        time.sleep(0.05)
    assert item["status"] == "succeeded"
    assert item["relative_path"] == f"studio/{item_id}/poster.html"
    uploaded = fake_dochub.files_by_path[f"private:studio/{item_id}/poster.html"]
    assert b"<html" in uploaded
    content = client.get(
        f"/v1/studio/items/{item_id}/content",
        headers={"X-User-Id": "1"},
    )
    assert content.status_code == 200
    assert "text/html" in content.headers["content-type"]
    assert b"<html" in content.content
    assert any(u.get("library") == "private" and u.get("user_id") == "1" for u in fake_dochub.uploads)



def test_item_includes_instruction_and_can_be_renamed(client: TestClient):
    created = client.post(
        "/v1/studio/jobs",
        headers=HEADERS,
        json={**INFOGRAPHIC, "instruction": "Language: English\nFocus on controls."},
    )
    assert created.status_code == 202
    item_id = created.json()["job"]["item_id"]

    item = client.get(f"/v1/studio/items/{item_id}", headers=HEADERS).json()
    if "item" in item:
        item = item["item"]
    assert item["instruction"] == "Language: English\nFocus on controls."
    listed = client.get("/v1/studio/items", params={"chatId": "chat-1"}, headers=HEADERS)
    assert listed.status_code == 200
    match = next(row for row in listed.json()["items"] if row["id"] == item_id)
    assert match["instruction"] == "Language: English\nFocus on controls."

    renamed = client.patch(
        f"/v1/studio/items/{item_id}",
        headers=HEADERS,
        json={"title": "Cloud native overview"},
    )
    assert renamed.status_code == 200
    body = renamed.json()
    if "item" in body:
        body = body["item"]
    assert body["title"] == "Cloud native overview"
    assert body["instruction"] == "Language: English\nFocus on controls."
    assert body["id"] == item_id

    again = client.get(f"/v1/studio/items/{item_id}", headers=HEADERS).json()
    if "item" in again:
        again = again["item"]
    assert again["title"] == "Cloud native overview"

    empty = client.patch(
        f"/v1/studio/items/{item_id}",
        headers=HEADERS,
        json={"title": "   "},
    )
    assert empty.status_code == 400
    too_long = client.patch(
        f"/v1/studio/items/{item_id}",
        headers=HEADERS,
        json={"title": "t" * 201},
    )
    assert too_long.status_code == 400
    other = client.patch(
        f"/v1/studio/items/{item_id}",
        headers={"X-User-Id": "2"},
        json={"title": "Stolen"},
    )
    assert other.status_code == 404
