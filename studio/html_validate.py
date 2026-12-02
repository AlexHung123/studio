"""Infographic HTML validation (mirrors Next savePoster.ts plus truncation rules)."""

from __future__ import annotations

import re
from dataclasses import dataclass

POSTER_HTML_MAX_CHARS = 200_000
MIN_BODY_CHARS = 200

HTMLISH = re.compile(
    r"<(?:!DOCTYPE|html|body|div|section|style|header|article)\b",
    re.IGNORECASE,
)
REMOTE_TAG = re.compile(
    r"<(?:script|link|img|iframe|source|video|audio)\b[^>]*\b(?:src|href)\s*=\s*[\"']\s*(?:https?:|//)",
    re.IGNORECASE,
)
REMOTE_UNQUOTED = re.compile(
    r"<(?:script|link|img|iframe|source|video|audio)\b[^>]*\b(?:src|href)\s*=\s*(?:https?:|//)",
    re.IGNORECASE,
)
REMOTE_CSS = re.compile(r"url\(\s*[\"']?(?:https?:|//)", re.IGNORECASE)
CSS_IMPORT = re.compile(r"@import\b", re.IGNORECASE)
SCRIPT_TAG = re.compile(r"<script\b", re.IGNORECASE)
EVENT_HANDLER = re.compile(r"\son[a-z]+\s*=", re.IGNORECASE)
JAVASCRIPT_URL = re.compile(r"\bjavascript\s*:", re.IGNORECASE)
FENCE = re.compile(r"^```(?:html)?\s*\n(.*)\n```\s*$", re.IGNORECASE | re.DOTALL)
FENCE_SEARCH = re.compile(r"```(?:html)?\s*\n?(.*?)```", re.IGNORECASE | re.DOTALL)

REMOTE_ERROR = (
    "Poster HTML must be self-contained: no scripts, event handlers, "
    "remote assets, or javascript URLs. Inline CSS and use no CDN."
)
HTMLISH_ERROR = "Pass a complete HTML document, not Markdown or plain text"
EMPTY_ERROR = "empty HTML"
TRUNCATED_ERROR = "truncated HTML"


@dataclass(frozen=True)
class ValidateResult:
    ok: bool
    error: str | None = None
    retryable: bool = False


def extract_html(text: str) -> str:
    raw = (text or "").strip()
    if not raw:
        return ""
    matched = FENCE.match(raw)
    if matched:
        return matched.group(1).strip()
    searched = FENCE_SEARCH.search(raw)
    if searched:
        return searched.group(1).strip()
    return raw


def has_remote_poster_asset(html: str) -> bool:
    return bool(
        REMOTE_TAG.search(html)
        or REMOTE_UNQUOTED.search(html)
        or REMOTE_CSS.search(html)
        or CSS_IMPORT.search(html)
        or SCRIPT_TAG.search(html)
        or EVENT_HANDLER.search(html)
        or JAVASCRIPT_URL.search(html)
    )


def validate_html(html: str, *, finish_reason: str | None = None) -> ValidateResult:
    if (finish_reason or "").lower() == "length":
        return ValidateResult(False, TRUNCATED_ERROR, retryable=False)

    text = (html or "").strip()
    if not text:
        return ValidateResult(False, EMPTY_ERROR, retryable=False)
    if len(text) < MIN_BODY_CHARS:
        return ValidateResult(False, TRUNCATED_ERROR, retryable=False)

    lowered = text.lower()
    if "<html" in lowered and "</html>" not in lowered:
        return ValidateResult(False, TRUNCATED_ERROR, retryable=False)

    if len(text) > POSTER_HTML_MAX_CHARS:
        return ValidateResult(
            False,
            f"HTML exceeds {POSTER_HTML_MAX_CHARS} characters",
            retryable=False,
        )
    if not HTMLISH.search(text):
        return ValidateResult(False, HTMLISH_ERROR, retryable=True)
    if has_remote_poster_asset(text):
        return ValidateResult(False, REMOTE_ERROR, retryable=True)
    return ValidateResult(True)
