"""Pydantic payloads and shared constants."""

from typing import Literal

from pydantic import BaseModel

Library = Literal["private", "public"]

MAX_KNOWLEDGE_PINS = 5
MAX_TITLE_CHARS = 200
MAX_INSTRUCTION_CHARS = 4096
MAX_QUEUED_PER_USER = 2
LIST_ITEMS_CAP = 100
PHASE1_TYPES = frozenset({"infographic", "html_poster"})
IMPLEMENTED_TYPES = frozenset({
    "infographic",
    "html_poster",
    "report",
    "quiz",
    "flashcards",
    "mind_map",
    "audio_overview",
    "slides",
})
TYPE_TITLE = {
    "infographic": "Infographic",
    "html_poster": "HTML poster",
    "report": "Report",
    "quiz": "Quiz",
    "flashcards": "Flashcards",
    "mind_map": "Mind map",
    "audio_overview": "Audio overview",
    "slides": "Slide deck",
    "video_overview": "Video overview",
}


class StudioPin(BaseModel):
    library: Library
    path: str
