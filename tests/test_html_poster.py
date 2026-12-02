import time
from pathlib import Path

from fastapi.testclient import TestClient

HEADERS = {"X-User-Id": "1"}
HTML_POSTER = {
    "type": "html_poster",
    "chatId": "chat-1",
    "pins": [{"library": "private", "path": "notes"}],
}

REPO = Path(__file__).resolve().parents[1]
SKILL_DIR = REPO / "studio" / "skills" / "infographic"
SKILL_MD = SKILL_DIR / "SKILL.md"
REFERENCE_MD = SKILL_DIR / "references" / "design-and-rendering.md"

FORBIDDEN_RENDERER_TERMS = (
    "poster_save",
    "render_poster.js",
    "CHROME_PATH",
    "captureScreenshot",
    "printToPDF",
    "remote-debugging-port",
)


def _assert_studio_html_skill_text(text: str) -> None:
    lowered = text.lower()
    for term in FORBIDDEN_RENDERER_TERMS:
        assert term not in text, term
    assert "do not call any renderer, chrome" in lowered
    assert "never chart.js" in lowered or "no chart.js" in lowered
    assert "never mermaid" in lowered or "no mermaid" in lowered
    assert "cdn" in lowered
    assert "pinned knowledge" in lowered
    assert "html stepper" in lowered
    assert "source: supplied brief" in lowered
    assert "88px" in text

VALID_HTML = """<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>Studio poster</title>
<style>body{font-family:sans-serif;width:1080px;max-width:100%}</style>
</head>
<body>
<div class="poster">
<h1>Q3 controls</h1>
<p class="in-short">In short: controls held through the quarter with no material exceptions reported in the review.</p>
<footer>Source: supplied brief</footer>
</div>
</body>
</html>
"""

REMOTE_HTML = VALID_HTML.replace(
    "<h1>Q3 controls</h1>",
    '<h1>Q3 controls</h1><img src="https://evil">',
)


def _poll_item(client: TestClient, chat_id: str, item_id: str, headers=HEADERS):
    item = None
    for _ in range(80):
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


def _create(client: TestClient, **extra):
    client.app.state.hold_workers = False
    body = {**HTML_POSTER, **extra}
    res = client.post("/v1/studio/jobs", headers=HEADERS, json=body)
    assert res.status_code == 202, res.text
    return res.json()["job"]


def test_packaged_skill_and_reference_are_studio_html_only():
    assert SKILL_MD.is_file()
    assert REFERENCE_MD.is_file()
    skill = SKILL_MD.read_text(encoding="utf-8")
    reference = REFERENCE_MD.read_text(encoding="utf-8")
    _assert_studio_html_skill_text(skill)
    _assert_studio_html_skill_text(reference)
    assert "Extract and classify the pack" in skill
    assert "Visual-form routing" in reference
    assert "Anti-patterns" in reference
    assert "Content fidelity" in reference
    assert "HTML constraints checklist" in reference


def test_boot_copies_skill_into_data_dir(client, studio_data: Path):
    dest = studio_data / "skills" / "infographic"
    assert (dest / "SKILL.md").is_file()
    assert (dest / "assets" / "poster-template.html").is_file()
    assert (dest / "references" / "design-and-rendering.md").is_file()
    _assert_studio_html_skill_text((dest / "SKILL.md").read_text(encoding="utf-8"))
    _assert_studio_html_skill_text(
        (dest / "references" / "design-and-rendering.md").read_text(encoding="utf-8")
    )


def test_load_skill_and_skeleton_joins_reference(studio_data: Path):
    from studio.skill import load_skill_and_skeleton, sync_infographic_skill

    sync_infographic_skill(studio_data)
    prompt, skeleton = load_skill_and_skeleton(studio_data)
    _assert_studio_html_skill_text(prompt)
    assert "# Infographic (Studio)" in prompt
    assert "# Design and Rendering Reference" in prompt
    assert prompt.index("# Infographic (Studio)") < prompt.index(
        "# Design and Rendering Reference"
    )
    assert "REPLACE:" in skeleton
    assert "<!DOCTYPE html>" in skeleton


def test_load_skill_and_skeleton_requires_reference(tmp_path: Path):
    from studio.skill import load_skill_and_skeleton, sync_infographic_skill

    sync_infographic_skill(tmp_path)
    (tmp_path / "skills" / "infographic" / "references" / "design-and-rendering.md").unlink()
    try:
        load_skill_and_skeleton(tmp_path)
    except FileNotFoundError as exc:
        assert "Infographic skill is not installed" in str(exc)
    else:
        raise AssertionError("expected FileNotFoundError")


def test_mock_llm_complete_html_succeeds(client, fake_dochub, fake_llm):
    fake_llm.enqueue(content=VALID_HTML, finish_reason="stop")
    job = _create(client, title="Q3 poster", instruction="Focus on controls.")
    item = _poll_item(client, "chat-1", job["item_id"])
    assert item is not None
    assert item["status"] == "succeeded"
    assert item["files_packed"] == 1
    assert item["files_total"] == 1
    assert item["relative_path"] == f"studio/{item['id']}/poster.html"
    uploaded = fake_dochub.files_by_path[f"private:studio/{item['id']}/poster.html"]
    assert b"</html>" in uploaded
    assert len(fake_llm.requests) == 1
    payload = fake_llm.requests[0]
    assert payload["model"] == "Qwen3.8-Flash-Next-oQ4e-mtp"
    assert payload["temperature"] == 0.3
    assert payload["max_tokens"] == 8192
    assert payload["messages"][0]["role"] == "system"
    system = payload["messages"][0]["content"]
    _assert_studio_html_skill_text(system)
    assert "# Infographic (Studio)" in system
    assert "# Design and Rendering Reference" in system
    user = payload["messages"][1]["content"]
    assert "Q3 poster" in user
    assert "Focus on controls." in user
    assert "[Source 1]" in user
    assert "REPLACE:" in user
    preview = client.get(f"/v1/studio/items/{item['id']}/content", headers=HEADERS)
    assert preview.status_code == 200
    csp = preview.headers.get("content-security-policy", "")
    assert "script-src 'none'" in csp
    assert "script-src 'unsafe-inline'" not in csp


def test_finish_reason_length_fails_truncated_without_retry(client, fake_llm):
    fake_llm.enqueue(content=VALID_HTML, finish_reason="length")
    job = _create(client)
    item = _poll_item(client, "chat-1", job["item_id"])
    assert item is not None
    assert item["status"] == "failed"
    assert item["last_error"] == "truncated HTML"
    assert len(fake_llm.requests) == 1


def test_remote_src_retries_once_then_fails(client, fake_llm):
    fake_llm.enqueue(content=REMOTE_HTML, finish_reason="stop")
    fake_llm.enqueue(content=REMOTE_HTML, finish_reason="stop")
    job = _create(client)
    item = _poll_item(client, "chat-1", job["item_id"])
    assert item is not None
    assert item["status"] == "failed"
    assert "self-contained" in (item["last_error"] or "")
    assert len(fake_llm.requests) == 2
    retry_user = fake_llm.requests[1]["messages"][-1]["content"]
    assert "self-contained" in retry_user


def test_context_overflow_fails_without_retry(client, fake_llm):
    fake_llm.enqueue_error(
        status_code=400,
        body={"error": {"code": "context_length_exceeded", "message": "too long"}},
    )
    job = _create(client)
    item = _poll_item(client, "chat-1", job["item_id"])
    assert item is not None
    assert item["status"] == "failed"
    assert item["last_error"] == "context overflow"
    assert len(fake_llm.requests) == 1


def test_previous_item_success_hides_previous(client, fake_dochub, fake_llm):
    fake_llm.enqueue(content=VALID_HTML)
    first = _create(client, title="First")
    first_item = _poll_item(client, "chat-1", first["item_id"])
    assert first_item is not None and first_item["status"] == "succeeded"
    first_id = first_item["id"]
    assert first_id != first["id"]

    fake_llm.enqueue(content=VALID_HTML)
    second = _create(client, title="Second", previousItemId=first_id)
    assert second["item_id"] != first_id
    second_item = _poll_item(client, "chat-1", second["item_id"])
    assert second_item is not None and second_item["status"] == "succeeded"
    assert second_item["id"] != first_id

    listed = client.get(
        "/v1/studio/items", params={"chatId": "chat-1"}, headers=HEADERS
    )
    ids = [row["id"] for row in listed.json()["items"]]
    assert second_item["id"] in ids
    assert first_id not in ids
    gone = client.get(f"/v1/studio/items/{first_id}", headers=HEADERS)
    assert gone.status_code == 404
    assert any(
        entry.get("path") == f"studio/{first_id}"
        and entry.get("library") == "private"
        and entry.get("user_id") == "1"
        for entry in fake_dochub.folder_deletes
    )
    assert f"private:studio/{second_item['id']}/poster.html" in fake_dochub.files_by_path


def test_previous_item_failed_regen_leaves_previous(client, fake_dochub, fake_llm):
    fake_llm.enqueue(content=VALID_HTML)
    first = _create(client, title="Keep me")
    first_item = _poll_item(client, "chat-1", first["item_id"])
    assert first_item is not None and first_item["status"] == "succeeded"
    first_id = first_item["id"]
    deletes_before = list(fake_dochub.folder_deletes)

    fake_llm.enqueue(content=VALID_HTML, finish_reason="length")
    second = _create(client, title="Regen", previousItemId=first_id)
    second_item = _poll_item(client, "chat-1", second["item_id"])
    assert second_item is not None
    assert second_item["status"] == "failed"
    assert second_item["last_error"] == "truncated HTML"
    assert second_item["id"] != first_id

    listed = client.get(
        "/v1/studio/items", params={"chatId": "chat-1"}, headers=HEADERS
    )
    items = {row["id"]: row for row in listed.json()["items"]}
    assert first_id in items
    assert items[first_id]["status"] == "succeeded"
    assert second_item["id"] in items
    assert not any(
        entry.get("path") == f"studio/{first_id}" and entry not in deletes_before
        for entry in fake_dochub.folder_deletes
    )
    assert f"private:studio/{first_id}/poster.html" in fake_dochub.files_by_path
