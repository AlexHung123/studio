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
TYPE_TITLE = {"infographic": "Infographic", "html_poster": "HTML poster"}


class StudioPin(BaseModel):
    library: Library
    path: str
