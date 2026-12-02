from studio.html_validate import (
    REMOTE_ERROR,
    TRUNCATED_ERROR,
    extract_html,
    validate_html,
)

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


def test_extract_html_strips_fence():
    fenced = "```html\n" + VALID_HTML + "\n```"
    assert extract_html(fenced).startswith("<!DOCTYPE html>")
    assert extract_html(VALID_HTML).startswith("<!DOCTYPE html>")


def test_validate_html_accepts_self_contained_document():
    check = validate_html(VALID_HTML, finish_reason="stop")
    assert check.ok
    assert check.error is None


def test_validate_html_rejects_truncated_and_empty():
    assert validate_html(VALID_HTML, finish_reason="length").error == TRUNCATED_ERROR
    assert validate_html("").error == "empty HTML"
    assert validate_html("<html><body>short</body>").error == TRUNCATED_ERROR
    missing_close = VALID_HTML.replace("</html>", "")
    assert validate_html(missing_close, finish_reason="stop").error == TRUNCATED_ERROR


def test_validate_html_rejects_remote_and_cdn_assets():
    remote_img = VALID_HTML.replace(
        "<h1>Q3 controls</h1>",
        '<h1>Q3 controls</h1><img src="https://cdn.example/chart.png">',
    )
    chartjs = VALID_HTML.replace(
        "<h1>Q3 controls</h1>",
        '<h1>Q3 controls</h1><script src="https://cdn.jsdelivr.net/npm/chart.js"></script>',
    )
    mermaid = VALID_HTML.replace(
        "<h1>Q3 controls</h1>",
        '<h1>Q3 controls</h1><script src="https://cdn.jsdelivr.net/npm/mermaid/dist/mermaid.min.js"></script>',
    )
    remote_font = VALID_HTML.replace(
        "body{font-family:sans-serif;width:1080px;max-width:100%}",
        "body{font-family:url('https://fonts.gstatic.com/s/inter.woff2');width:1080px;max-width:100%}",
    )
    for html in (remote_img, chartjs, mermaid, remote_font):
        check = validate_html(html, finish_reason="stop")
        assert not check.ok
        assert check.error == REMOTE_ERROR
        assert check.retryable


def test_validate_html_rejects_scripts_handlers_and_unquoted_remote():
    cases = (
        VALID_HTML.replace(
            "<h1>Q3 controls</h1>",
            "<h1>Q3 controls</h1><script>alert(1)</script>",
        ),
        VALID_HTML.replace(
            "<h1>Q3 controls</h1>",
            '<h1 onclick="alert(1)">Q3 controls</h1>',
        ),
        VALID_HTML.replace(
            "<h1>Q3 controls</h1>",
            '<a href="javascript:alert(1)">x</a><p>keep the poster long enough for the body check.</p>',
        ),
        VALID_HTML.replace(
            "<h1>Q3 controls</h1>",
            "<h1>Q3 controls</h1><img src=https://evil.example/x.png>",
        ),
        VALID_HTML.replace(
            "body{font-family:sans-serif;width:1080px;max-width:100%}",
            "@import 'https://evil.example/x.css';body{font-family:sans-serif;width:1080px;max-width:100%}",
        ),
    )
    for html in cases:
        check = validate_html(html, finish_reason="stop")
        assert not check.ok, html
        assert check.error == REMOTE_ERROR
        assert check.retryable
