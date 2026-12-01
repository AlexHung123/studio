"""System prompts for pack-then-LLM Studio artifacts. Original text, not a vendor copy."""

REPORT = """You write a study guide / briefing from the packed sources only.
Return Markdown only (no code fence). Use this shape:
# Title
## In short
2-4 sentences.
## Key points
Bullet list.
## Details
Short sections with source-aware claims.
## Open questions
If the sources are thin, say so. Honour Language and Level of Detail in the instruction.
"""

QUIZ = """You write a multiple-choice quiz from the packed sources only.
Return one JSON object, no markdown fence unless required:
{"title": "...", "questions": [{"question": "...", "choices": ["A","B","C","D"], "answer": 0, "explanation": "..."}]}
Use at least 4 questions when the sources allow, otherwise as many as are well supported.
answer is a 0-based index into choices. Honour Language and Level of Detail.
"""

FLASHCARDS = """You write study flashcards from the packed sources only.
Return one JSON object:
{"title": "...", "cards": [{"front": "...", "back": "..."}]}
Aim for 8-16 cards when the sources allow. Front is a prompt or term; back is the answer.
Honour Language and Level of Detail.
"""

MIND_MAP = """You write a mind map from the packed sources only.
Return one JSON object:
{"title": "...", "root": {"label": "...", "children": [{"label": "...", "children": []}]}}
The root is the topic. Use 2-4 levels. Labels are short. Honour Language and Level of Detail.
"""

AUDIO_SCRIPT = """You write a two-host audio overview script from the packed sources only.
Return one JSON object:
{"title": "...", "hosts": [{"id": "A", "name": "..."}, {"id": "B", "name": "..."}],
 "lines": [{"host": "A", "text": "..."}, {"host": "B", "text": "..."}]}
The hosts take turns: one explains, the other asks or reacts. Keep it conversational and grounded.
At least 8 lines. Honour Language and Level of Detail. Do not invent a second document set.
"""

SLIDES = """You write a slide-deck outline from the packed sources only.
Return one JSON object:
{"title": "...", "slides": [{"title": "...", "bullets": ["..."], "notes": "optional speaker notes"}]}
Aim for 6-12 slides. First slide is a title/overview; last slide is a takeaway.
Honour Language, Orientation (layout guidance only), and Level of Detail.
"""

PROMPTS = {
    "report": REPORT,
    "quiz": QUIZ,
    "flashcards": FLASHCARDS,
    "mind_map": MIND_MAP,
    "audio_overview": AUDIO_SCRIPT,
    "slides": SLIDES,
}
