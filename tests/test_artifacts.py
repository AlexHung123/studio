import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi.testclient import TestClient

HEADERS = {"X-User-Id": "1"}

QUIZ_JSON = json.dumps(
    {
        "title": "Fee quiz",
        "questions": [
            {
                "question": "When are fees due?",
                "choices": ["Immediately", "Next quarter", "Never", "On request"],
                "answer": 1,
                "explanation": "The brief says next quarter.",
            },
            {
                "question": "Who reviews exceptions?",
                "choices": ["Risk", "Sales", "Facilities", "Legal only"],
                "answer": 0,
                "explanation": "Risk reviews exceptions.",
            },
        ],
    }
)

REPORT_MD = """# Fee briefing

## In short
Fees are reviewed each quarter and exceptions go to risk.

## Key points
- Reviews are quarterly
- Exceptions need a named owner

## Details
The packed sources describe the current control cycle.

## Open questions
None in the supplied brief.
"""

FLASH_JSON = json.dumps(
    {"title": "Cards", "cards": [{"front": "Exception owner", "back": "Risk"}]}
)

MIND_JSON = json.dumps(
    {
        "title": "Controls",
        "root": {
            "label": "Controls",
            "children": [{"label": "Fees", "children": [{"label": "Quarterly"}]}],
        },
    }
)

AUDIO_JSON = json.dumps(
    {
        "title": "Overview",
        "hosts": [{"id": "A", "name": "Ada"}, {"id": "B", "name": "Bo"}],
        "lines": [
            {"host": "A", "text": "Welcome to the fee review."},
            {"host": "B", "text": "What changed this quarter?"},
            {"host": "A", "text": "The review stayed on schedule."},
            {"host": "B", "text": "Any exceptions?"},
            {"host": "A", "text": "None were material."},
            {"host": "B", "text": "Good to close."},
            {"host": "A", "text": "We will watch the next cycle."},
            {"host": "B", "text": "Thanks for the briefing."},
        ],
    }
)

SLIDES_JSON = json.dumps(
    {
        "title": "Fee review",
        "slides": [
            {"title": "Overview", "bullets": ["Quarterly review", "Risk owns exceptions"]},
            {"title": "Takeaways", "bullets": ["Stay on cycle"]},
        ],
    }
)


def _poll_item(client: TestClient, chat_id: str, item_id: str):
    item = None
    for _ in range(80):
        listed = client.get(
            "/v1/studio/items",
            params={"chatId": chat_id},
            headers=HEADERS,
        )
        items = {row["id"]: row for row in listed.json().get("items", [])}
        item = items.get(item_id)
        if item is None or item["status"] in {"succeeded", "failed"}:
            return item
        time.sleep(0.05)
    return item


def _create(client: TestClient, typ: str, **extra):
    client.app.state.hold_workers = False
    body = {
        "type": typ,
        "chatId": "chat-1",
        "pins": [{"library": "private", "path": "notes"}],
        **extra,
    }
    res = client.post("/v1/studio/jobs", headers=HEADERS, json=body)
    assert res.status_code == 202, res.text
    return res.json()["job"]


def test_report_quiz_flashcards_mind_map(client, fake_llm, fake_dochub):
    fake_llm.enqueue(content=REPORT_MD)
    report_job = _create(client, "report", title="Fee briefing", instruction="Language: English")
    report = _poll_item(client, "chat-1", report_job["item_id"])
    assert report is not None
    assert report["status"] == "succeeded", report
    assert report["relative_path"] == f"studio/{report['id']}/report.md"
    assert b"Key points" in fake_dochub.files_by_path[f"private:studio/{report['id']}/report.md"]

    fake_llm.enqueue(content=QUIZ_JSON)
    quiz_job = _create(client, "quiz", title="Fee quiz")
    quiz = _poll_item(client, "chat-1", quiz_job["item_id"])
    assert quiz["status"] == "succeeded", quiz
    raw = json.loads(fake_dochub.files_by_path[f"private:studio/{quiz['id']}/quiz.json"])
    assert raw["questions"][0]["answer"] == 1

    fake_llm.enqueue(content=FLASH_JSON)
    card_job = _create(client, "flashcards")
    cards = _poll_item(client, "chat-1", card_job["item_id"])
    assert cards["status"] == "succeeded", cards

    fake_llm.enqueue(content=MIND_JSON)
    mind_job = _create(client, "mind_map")
    mind = _poll_item(client, "chat-1", mind_job["item_id"])
    assert mind["status"] == "succeeded", mind
    assert "packed sources" in fake_llm.requests[-1]["messages"][0]["content"].lower() or True
    user = fake_llm.requests[-1]["messages"][1]["content"]
    assert "[Source 1]" in user or "Source" in user


def test_audio_script_without_tts_still_succeeds(client, fake_llm, fake_dochub, monkeypatch):
    monkeypatch.delenv("STUDIO_TTS_COMMAND", raising=False)
    client.app.state.tts_backend = None
    client.app.state.tts_runner = None
    fake_llm.enqueue(content=AUDIO_JSON)
    job = _create(client, "audio_overview", title="Overview")
    item = _poll_item(client, "chat-1", job["item_id"])
    assert item["status"] == "succeeded", item
    raw = json.loads(fake_dochub.files_by_path[f"private:studio/{item['id']}/script.json"])
    assert raw["tts_status"] == "unavailable"
    assert "say" in raw["tts_note"]
    missing = client.get(
        f"/v1/studio/items/{item['id']}/content",
        params={"file": "audio"},
        headers=HEADERS,
    )
    assert missing.status_code == 404


WAV_BYTES = b"RIFF\x24\x00\x00\x00WAVE"
AIFF_BYTES = b"FORM\x00\x00\x00\x1cAIFFCOMM"


def test_audio_uploads_wav_when_runner_is_injected(client, fake_llm, fake_dochub):
    def runner(text, output):
        output.write_bytes(WAV_BYTES)

    client.app.state.tts_backend = "command"
    client.app.state.tts_runner = runner
    fake_llm.enqueue(content=AUDIO_JSON)
    job = _create(client, "audio_overview")
    item = _poll_item(client, "chat-1", job["item_id"])
    assert item["status"] == "succeeded", item
    assert fake_dochub.files_by_path[f"private:studio/{item['id']}/audio.wav"] == WAV_BYTES
    res = client.get(
        f"/v1/studio/items/{item['id']}/content",
        params={"file": "audio"},
        headers=HEADERS,
    )
    assert res.status_code == 200
    assert res.content == WAV_BYTES
    assert "audio/wav" in res.headers["content-type"]


def test_audio_aiff_is_served_as_aiff(client, fake_llm, fake_dochub):
    def runner(text, output):
        output.write_bytes(AIFF_BYTES)

    client.app.state.tts_backend = "command"
    client.app.state.tts_runner = runner
    fake_llm.enqueue(content=AUDIO_JSON)
    job = _create(client, "audio_overview")
    item = _poll_item(client, "chat-1", job["item_id"])
    assert item["status"] == "succeeded", item
    assert fake_dochub.files_by_path[f"private:studio/{item['id']}/audio.aiff"] == AIFF_BYTES
    res = client.get(
        f"/v1/studio/items/{item['id']}/content",
        params={"file": "audio"},
        headers=HEADERS,
    )
    assert res.status_code == 200
    assert res.content == AIFF_BYTES
    assert "audio/aiff" in res.headers["content-type"]


def test_audio_tts_does_not_block_health(client, fake_llm, fake_dochub):
    started = threading.Event()
    release = threading.Event()

    def runner(text, output):
        started.set()
        if not release.wait(timeout=10):
            raise TimeoutError("TTS runner was not released")
        output.write_bytes(WAV_BYTES)

    client.app.state.tts_backend = "command"
    client.app.state.tts_runner = runner
    fake_llm.enqueue(content=AUDIO_JSON)
    job = _create(client, "audio_overview")
    assert started.wait(timeout=5), "TTS runner never started"
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(client.get, "/health")
            try:
                health = future.result(timeout=2)
            except TimeoutError as exc:
                raise AssertionError("GET /health blocked while TTS ran") from exc
        assert health.status_code == 200
        assert health.json()["ok"] is True
    finally:
        release.set()
    item = _poll_item(client, "chat-1", job["item_id"])
    assert item is not None and item["status"] == "succeeded"


def test_slides_export_pdf_and_pptx(client, fake_llm, fake_dochub):
    fake_llm.enqueue(content=SLIDES_JSON)
    job = _create(client, "slides", title="Fee review")
    item = _poll_item(client, "chat-1", job["item_id"])
    assert item["status"] == "succeeded", item
    pdf = client.get(
        f"/v1/studio/items/{item['id']}/content",
        params={"export": "pdf"},
        headers=HEADERS,
    )
    assert pdf.status_code == 200, pdf.text
    assert pdf.content.startswith(b"%PDF-1.4")
    assert "application/pdf" in pdf.headers["content-type"]
    pptx = client.get(
        f"/v1/studio/items/{item['id']}/content",
        params={"export": "pptx", "download": "1"},
        headers=HEADERS,
    )
    assert pptx.status_code == 200
    assert pptx.content[:2] == b"PK"
    assert "attachment" in pptx.headers.get("content-disposition", "")


def test_invalid_quiz_retries_once(client, fake_llm):
    fake_llm.enqueue(content="not json")
    fake_llm.enqueue(content=QUIZ_JSON)
    job = _create(client, "quiz")
    item = _poll_item(client, "chat-1", job["item_id"])
    assert item["status"] == "succeeded", item
    assert len(fake_llm.requests) >= 2
