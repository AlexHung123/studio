"""Blueprint and visual-prompt instructions for the PNG infographic worker."""

from __future__ import annotations

import json
import re
from typing import Any

from studio.comfyui import example_visual_prompt

DEFAULT_LANGUAGE = "English"
DEFAULT_ORIENTATION = "Square"
DEFAULT_VISUAL_STYLE = "Auto-select"
DEFAULT_DETAIL = "Standard"

BLUEPRINT_SYSTEM_PROMPT = """Role: expert data visualization specialist and infographic content designer.
Task: Analyze [Sources] and generate a structured JSON blueprint. Strictly adhere to layout/aesthetic/density.

Guidelines:
- Extract data, claims, numbers, names, and thresholds only from Sources. Do not invent source stats or facts.
- If a figure is not in Sources, omit it or mark it as unavailable. Never fabricate numbers.
- Orientation Landscape = horizontal 3-4 sections; Portrait = vertical; Square = compact 2x2 or circular.
- Level of Detail still follows the user's choice (Concise, Standard, or Detailed).
- At every Level of Detail, keep on-image copy short, quotable, and hierarchical: short section titles, short facts, and short descriptions. Do not invent unquoted fine print, footnotes, credits, captions, or decorative lettering.
- Concise means fewer sections, larger type, one short line per block, and no footnotes.
- Standard and Detailed may include more sections, but each label must stay short and large enough to render. Detailed adds sections, not smaller type or dense paragraphs.
- Translate Visual Style into color, iconography, and mood for the downstream image engine.

Output JSON only (no markdown commentary) using this schema:
{
  "infographic_metadata": {
    "title": "",
    "suggested_color_palette": [],
    "overall_layout_flow": ""
  },
  "sections": [
    {
      "section_title": "",
      "statistic_or_fact": "",
      "short_description": "",
      "visual_suggestion": ""
    }
  ]
}
"""

FENCE = re.compile(r"^```(?:json)?\s*\n(.*)\n```\s*$", re.IGNORECASE | re.DOTALL)
FENCE_SEARCH = re.compile(r"```(?:json)?\s*\n?(.*?)```", re.IGNORECASE | re.DOTALL)


def parse_brief(instruction: str | None) -> dict[str, str]:
    language = DEFAULT_LANGUAGE
    orientation = DEFAULT_ORIENTATION
    visual_style = DEFAULT_VISUAL_STYLE
    detail = DEFAULT_DETAIL
    if instruction:
        for raw in instruction.splitlines():
            if ":" not in raw:
                continue
            key, value = raw.split(":", 1)
            key_l = key.strip().lower()
            value = value.strip()
            if not value:
                continue
            if key_l == "language":
                language = value
            elif key_l == "orientation":
                lowered = value.lower()
                if lowered in {"square", "landscape", "portrait"}:
                    orientation = lowered.title()
                else:
                    orientation = value
            elif key_l in {"visual style", "style"}:
                visual_style = value
            elif key_l in {"level of detail", "detail"}:
                detail = value
    return {
        "language": language,
        "orientation": orientation,
        "visual_style": visual_style,
        "detail": detail,
        "custom_instructions": instruction or "",
    }


def blueprint_user_prompt(*, pack_text: str, brief: dict[str, str], title: str | None) -> str:
    custom = brief["custom_instructions"] or "(none)"
    title_line = f"Title hint: {title}\n" if title else ""
    return (
        f"{title_line}"
        f"Language: {brief['language']}\n"
        f"Orientation: {brief['orientation']}\n"
        f"Visual Style: {brief['visual_style']}\n"
        f"Level of Detail: {brief['detail']}\n"
        f"Custom Instructions: {custom}\n\n"
        "Extract only from Sources. Do not invent statistics or facts.\n"
        "Keep on-image copy short, quotable, and hierarchical. "
        "Concise means fewer sections, larger type, one short line per block, and no footnotes.\n\n"
        f"Sources:\n{pack_text}"
    )


def visual_prompt_system() -> str:
    sample = example_visual_prompt()
    return (
        "You expand a structured infographic JSON blueprint into one long visual "
        "generation prompt for an image model. Write a single prompt in the "
        "same visual style and sectioned structure as the example below, not the "
        "same typography density. Use only facts from the blueprint (which itself "
        "comes from Sources). Do not invent statistics. Return only the visual "
        "prompt text, with no JSON and no markdown fences.\n\n"
        "Typography rules for the image model (follow these even if the example is denser):\n"
        "- Quote every exact on-image string (the words that must appear in the picture).\n"
        "- Give placement, size hierarchy (large titles vs short supporting lines), "
        "and line breaks for those quoted strings.\n"
        "- Prefer few large labels and short lines (about 4-6 major labels) with "
        "generous margins. Small secondary type is unreliable.\n"
        "- Honour the blueprint's Level of Detail: Concise means fewer sections, "
        "larger type, one short line per block, and no footnotes. Standard and "
        "Detailed may add sections, but each label must stay short and large enough "
        "to render.\n"
        "- Do not invent statistics, credits, footnotes, captions, bottle labels, "
        "or other fine print. Do not use leftover language that invites dense poster "
        "credits or fine print.\n"
        '- End the visual prompt with an explicit instruction such as "no other text".\n\n'
        "Example of expected visual style and sectioned structure "
        "(do not copy its facts, and do not copy dense or unquoted small type):\n\n"
        f"{sample}"
    )


def extract_json_object(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    if not raw:
        raise ValueError("empty blueprint")
    matched = FENCE.match(raw)
    if matched:
        raw = matched.group(1).strip()
    else:
        searched = FENCE_SEARCH.search(raw)
        if searched:
            raw = searched.group(1).strip()
    start = raw.find("{")
    end = raw.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("invalid blueprint JSON")
    try:
        data = json.loads(raw[start : end + 1])
    except json.JSONDecodeError as exc:
        raise ValueError("invalid blueprint JSON") from exc
    if not isinstance(data, dict):
        raise ValueError("invalid blueprint JSON")
    return data


def validate_blueprint(data: dict[str, Any]) -> dict[str, Any]:
    meta = data.get("infographic_metadata")
    sections = data.get("sections")
    if not isinstance(meta, dict) or not isinstance(sections, list):
        raise ValueError("invalid blueprint JSON")
    return data
