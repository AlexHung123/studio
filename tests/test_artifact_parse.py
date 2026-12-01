from studio.artifact_parse import (
    parse_audio_script,
    parse_flashcards,
    parse_mind_map,
    parse_quiz,
    parse_report,
    parse_slides,
)
from studio.slide_export import slides_to_pdf, slides_to_pptx
from studio.tts import detect_tts_backend, script_to_speech_text, synthesize_script, tts_needed_message


def test_parse_report_rejects_short_text():
    text, err = parse_report("too short")
    assert err is not None
    assert text == ""


def test_parse_quiz_from_fenced_json():
    payload, err = parse_quiz(
        """```json
        {"title": "Fees", "questions": [
          {"question": "When are fees due?", "choices": ["Now", "Later"], "answer": 1, "explanation": "Policy."}
        ]}
        ```"""
    )
    assert err is None
    assert payload["questions"][0]["answer"] == 1


def test_parse_flashcards_and_mind_map():
    cards, err = parse_flashcards(
        '{"cards": [{"front": "Term", "back": "Definition"}]}'
    )
    assert err is None
    assert cards["cards"][0]["front"] == "Term"
    tree, err = parse_mind_map(
        '{"title": "Policy", "root": {"label": "Policy", "children": [{"label": "Fees"}]}}'
    )
    assert err is None
    assert tree["root"]["children"][0]["label"] == "Fees"


def test_parse_audio_and_slides():
    script, err = parse_audio_script(
        '{"hosts":[{"id":"A","name":"Ada"},{"id":"B","name":"Bo"}],'
        '"lines":[{"host":"A","text":"Hello"},{"host":"B","text":"Welcome"}]}'
    )
    assert err is None
    assert len(script["lines"]) == 2
    deck, err = parse_slides(
        '{"title": "Deck", "slides": [{"title": "One", "bullets": ["Point"]}]}'
    )
    assert err is None
    assert deck["slides"][0]["bullets"] == ["Point"]


def test_slide_exports_are_real_files():
    deck = {
        "title": "Controls",
        "slides": [
            {"title": "Overview", "bullets": ["Held", "No exceptions"]},
            {"title": "Next", "bullets": ["Review"]},
        ],
    }
    pdf = slides_to_pdf(deck)
    assert pdf.startswith(b"%PDF-1.4")
    assert b"Overview" in pdf
    pptx = slides_to_pptx(deck)
    assert pptx[:2] == b"PK"
    from zipfile import ZipFile
    from io import BytesIO
    with ZipFile(BytesIO(pptx)) as zf:
        names = zf.namelist()
        assert "ppt/slides/slide1.xml" in names
        assert "Overview" in zf.read("ppt/slides/slide1.xml").decode("utf-8")


def test_tts_is_local_only_and_injectable(tmp_path, monkeypatch):
    monkeypatch.delenv("STUDIO_TTS_COMMAND", raising=False)
    monkeypatch.setattr("studio.tts.shutil.which", lambda name: None)
    assert detect_tts_backend() is None
    assert "say" in tts_needed_message()
    script = {
        "title": "Overview",
        "hosts": [{"id": "A", "name": "Ada"}, {"id": "B", "name": "Bo"}],
        "lines": [{"host": "A", "text": "Hello"}, {"host": "B", "text": "Welcome"}],
    }
    spoken = script_to_speech_text(script)
    assert "Ada: Hello" in spoken

    def runner(text, output):
        assert "Welcome" in text
        output.write_bytes(b"RIFFFAKE")

    audio = synthesize_script(script, runner=runner, backend="command")
    assert audio == b"RIFFFAKE"
