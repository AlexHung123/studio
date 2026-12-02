import json
import time

from fastapi.testclient import TestClient

from studio.comfyui import DEFAULT_ASPECT_RATIO, VERIFIED_ASPECT_RATIOS, prepare_workflow
from tests.conftest import TINY_PNG

HEADERS = {"X-User-Id": "1"}
INFOGRAPHIC = {
    "type": "infographic",
    "chatId": "chat-1",
    "pins": [{"library": "private", "path": "notes"}],
}

BLUEPRINT = {
    "infographic_metadata": {
        "title": "Q3 controls",
        "suggested_color_palette": ["#1a73e8", "#188038"],
        "overall_layout_flow": "compact 2x2 square",
    },
    "sections": [
        {
            "section_title": "Controls held",
            "statistic_or_fact": "Controls held through the quarter",
            "short_description": "No material exceptions in the review.",
            "visual_suggestion": "Green status pill",
        }
    ],
}

VISUAL_PROMPT = (
    "A highly detailed square infographic titled \"Q3 controls\" with a compact 2x2 "
    "layout, crisp labels, and only the supplied fact that controls held through the quarter."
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
    body = {**INFOGRAPHIC, **extra}
    res = client.post("/v1/studio/jobs", headers=HEADERS, json=body)
    assert res.status_code == 202, res.text
    return res.json()["job"]


def _enqueue_success(fake_llm):
    fake_llm.enqueue(content=json.dumps(BLUEPRINT), finish_reason="stop")
    fake_llm.enqueue(content=VISUAL_PROMPT, finish_reason="stop")


def test_verified_aspect_ratio_is_square_only():
    assert VERIFIED_ASPECT_RATIOS == {"square": "1:1 (Square)"}
    assert prepare_workflow(visual_prompt="x", orientation="Landscape")["14"]["inputs"][
        "aspect_ratio"
    ] == DEFAULT_ASPECT_RATIO
    assert prepare_workflow(visual_prompt="x", orientation="Square")["14"]["inputs"][
        "aspect_ratio"
    ] == "1:1 (Square)"
    first = prepare_workflow(visual_prompt="hello")
    second = prepare_workflow(visual_prompt="hello")
    assert first["23_24"]["inputs"]["value"] == "hello"
    assert first["23_7"]["inputs"]["seed"] != second["23_7"]["inputs"]["seed"]


def test_infographic_uploads_png_via_mocked_comfy(client, fake_dochub, fake_llm, fake_comfy):
    _enqueue_success(fake_llm)
    job = _create(client, title="Q3 poster", instruction="Focus on controls.")
    item = _poll_item(client, "chat-1", job["item_id"])
    assert item is not None
    assert item["status"] == "succeeded", item
    assert item["relative_path"] == f"studio/{item['id']}/infographic.png"
    assert item["content_type"] == "image/png"
    uploaded = fake_dochub.files_by_path[f"private:studio/{item['id']}/infographic.png"]
    assert uploaded == TINY_PNG
    assert f"private:studio/{item['id']}/blueprint.json" in fake_dochub.files_by_path

    assert len(fake_llm.requests) == 2
    blueprint_system = fake_llm.requests[0]["messages"][0]["content"]
    blueprint_user = fake_llm.requests[0]["messages"][1]["content"]
    visual_system = fake_llm.requests[1]["messages"][0]["content"]
    assert "Do not invent" in blueprint_system or "do not invent" in blueprint_system.lower()
    assert "Extract only from Sources" in blueprint_user or "only from Sources" in blueprint_system
    assert "Concise means fewer sections" in blueprint_system
    assert "no other text" in visual_system
    assert "Quote every exact on-image string" in visual_system
    assert "Orientation: Square" in blueprint_user
    assert "Visual Style: Auto-select" in blueprint_user
    assert "Level of Detail: Standard" in blueprint_user
    assert "Language: English" in blueprint_user
    assert "Focus on controls." in blueprint_user
    assert "[Source 1]" in blueprint_user

    assert len(fake_comfy.prompts) == 1
    submitted = fake_comfy.prompts[0]["prompt"]
    assert submitted["23_24"]["inputs"]["value"] == VISUAL_PROMPT
    assert submitted["14"]["inputs"]["aspect_ratio"] == "1:1 (Square)"
    assert isinstance(submitted["23_7"]["inputs"]["seed"], int)

    preview = client.get(f"/v1/studio/items/{item['id']}/content", headers=HEADERS)
    assert preview.status_code == 200
    assert preview.headers["content-type"].startswith("image/png")
    assert preview.content == TINY_PNG
    assert "content-disposition" not in {k.lower() for k in preview.headers}

    download = client.get(
        f"/v1/studio/items/{item['id']}/content",
        params={"download": "1"},
        headers=HEADERS,
    )
    assert "Q3poster.png" in download.headers.get("content-disposition", "")


def test_blueprint_prompt_forbids_invented_stats():
    from studio.blueprint import BLUEPRINT_SYSTEM_PROMPT, blueprint_user_prompt, parse_brief

    brief = parse_brief(None)
    user = blueprint_user_prompt(pack_text="[Source 1] private:notes/q3.md\nHello", brief=brief, title="T")
    combined = BLUEPRINT_SYSTEM_PROMPT + user
    assert "Do not invent" in combined
    assert "only from Sources" in combined


def test_invalid_blueprint_fails(client, fake_llm, fake_comfy):
    fake_llm.enqueue(content="not json at all", finish_reason="stop")
    job = _create(client)
    item = _poll_item(client, "chat-1", job["item_id"])
    assert item is not None
    assert item["status"] == "failed"
    assert "blueprint" in (item["last_error"] or "").lower()
    assert fake_comfy.prompts == []


def test_comfy_history_error_fails_job(client, fake_llm, fake_comfy):
    _enqueue_success(fake_llm)
    fake_comfy.history_error = "CUDA out of memory"
    job = _create(client)
    item = _poll_item(client, "chat-1", job["item_id"])
    assert item is not None
    assert item["status"] == "failed"
    assert "CUDA out of memory" in (item["last_error"] or "")
    assert fake_comfy.prompts


def test_delete_during_comfy_interrupts(client, fake_llm, fake_comfy):
    _enqueue_success(fake_llm)
    fake_comfy.never_complete = True
    created = client.post("/v1/studio/jobs", headers=HEADERS, json=INFOGRAPHIC)
    assert created.status_code == 202
    item_id = created.json()["job"]["item_id"]
    job_id = created.json()["job"]["id"]
    client.app.state.hold_workers = False
    if getattr(client.app.state, "job_queue", None):
        client.app.state.job_queue.notify()

    running = None
    for _ in range(80):
        job = client.get(f"/v1/studio/jobs/{job_id}", headers=HEADERS).json()["job"]
        if job["status"] == "running" and job.get("stage") == "comfyui" and fake_comfy.prompts:
            running = job
            break
        time.sleep(0.05)
    assert running is not None
    assert fake_comfy.prompts

    deleted = client.delete(f"/v1/studio/items/{item_id}", headers=HEADERS)
    assert deleted.status_code == 200

    body = None
    for _ in range(50):
        job = client.get(f"/v1/studio/jobs/{job_id}", headers=HEADERS)
        assert job.status_code == 200
        body = job.json()["job"]
        if body["status"] in {"succeeded", "failed"}:
            break
        time.sleep(0.05)
    assert body is not None
    assert body["status"] == "failed"
    assert body["last_error"] == "cancelled"
    assert fake_comfy.interrupts


def test_visual_prompt_system_encodes_typography_rules():
    from studio.blueprint import visual_prompt_system

    text = visual_prompt_system()
    assert "Quote every exact on-image string" in text
    assert "placement" in text
    assert "size hierarchy" in text
    assert "line breaks" in text
    assert "no other text" in text
    assert "Do not invent" in text
    assert "fine print" in text
    assert "Concise means fewer sections" in text
    assert "larger type" in text
    assert "one short line per block" in text
    assert "no footnotes" in text
    assert "not the same typography density" in text
    assert "do not copy dense or unquoted small type" in text


def test_blueprint_prompts_limit_label_density():
    from studio.blueprint import BLUEPRINT_SYSTEM_PROMPT, blueprint_user_prompt, parse_brief

    assert "Concise means fewer sections, larger type, one short line per block, and no footnotes" in BLUEPRINT_SYSTEM_PROMPT
    assert "Do not invent unquoted fine print" in BLUEPRINT_SYSTEM_PROMPT
    assert "short, quotable, and hierarchical" in BLUEPRINT_SYSTEM_PROMPT
    assert "Detailed adds sections, not smaller type or dense paragraphs" in BLUEPRINT_SYSTEM_PROMPT

    brief = parse_brief("Level of Detail: Concise")
    user = blueprint_user_prompt(pack_text="[Source 1] notes\nHello", brief=brief, title="T")
    assert "Level of Detail: Concise" in user
    assert "short, quotable, and hierarchical" in user
    assert "Concise means fewer sections, larger type, one short line per block, and no footnotes" in user
    assert "Do not invent statistics or facts" in user
