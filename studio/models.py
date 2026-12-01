"""Pydantic payloads shared by Studio routes."""

from typing import Literal

from pydantic import BaseModel

Library = Literal["private", "public"]

MAX_KNOWLEDGE_PINS = 5


class StudioPin(BaseModel):
    library: Library
    path: str
