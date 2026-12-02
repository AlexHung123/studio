import httpx
import pytest

from tests.conftest import make_dir, make_file
from studio.dochub import DochubClient
from studio.pack import PackError, pack_sources

USER = "1"


@pytest.fixture
def dochub(fake_dochub):
    return DochubClient(
        transport=httpx.ASGITransport(app=fake_dochub.app),
        base_url="http://dochub",
    )


def _pin(library: str, path: str) -> dict:
    return {"library": library, "path": path}


def _private_root(*children: dict) -> dict:
    return make_dir("", "", list(children))


async def test_skips_file_with_only_inbox_relpath(fake_dochub, dochub):
    fake_dochub.trees[(USER, "private")] = _private_root(
        make_dir(
            "notes",
            "notes",
            [
                make_file("scan.pdf", "notes/scan.pdf", inbox_relpath="notes/scan.pdf"),
                make_file(
                    "q3.md",
                    "notes/q3.md",
                    markdown_relpath="notes/q3.md",
                ),
            ],
        )
    )
    fake_dochub.documents[(USER, "private", "notes/q3.md")] = "# Q3\nThresholds."
    result = await pack_sources(USER, [_pin("private", "notes")], dochub)
    assert result.files_packed == 1
    assert result.files_total == 1
    assert result.files[0]["label"] == "private:notes/q3.md"
    assert result.files[0]["text"] == "# Q3\nThresholds."
    assert "scan.pdf" not in result.files[0]["text"]


async def test_caps_at_eight_markdown_files(fake_dochub, dochub):
    children = []
    for i in range(1, 10):
        rel = f"notes/f{i}.md"
        children.append(make_file(f"f{i}.md", rel, markdown_relpath=rel))
        fake_dochub.documents[(USER, "private", rel)] = f"# File {i}"
    fake_dochub.trees[(USER, "private")] = _private_root(
        make_dir("notes", "notes", children)
    )
    result = await pack_sources(USER, [_pin("private", "notes")], dochub)
    assert result.files_total == 8
    assert result.files_packed == 8
    labels = [item["label"] for item in result.files]
    assert labels == [f"private:notes/f{i}.md" for i in range(1, 9)]
    assert "private:notes/f9.md" not in labels


async def test_drops_nested_studio_segment(fake_dochub, dochub):
    fake_dochub.trees[(USER, "private")] = _private_root(
        make_dir(
            "notes",
            "notes",
            [
                make_file("ok.md", "notes/ok.md", markdown_relpath="notes/ok.md"),
                make_dir(
                    "studio",
                    "notes/studio",
                    [
                        make_file(
                            "x.md",
                            "notes/studio/x.md",
                            markdown_relpath="notes/studio/x.md",
                        )
                    ],
                ),
            ],
        )
    )
    fake_dochub.documents[(USER, "private", "notes/ok.md")] = "# OK"
    fake_dochub.documents[(USER, "private", "notes/studio/x.md")] = "# Secret"
    result = await pack_sources(USER, [_pin("private", "notes")], dochub)
    assert [item["label"] for item in result.files] == ["private:notes/ok.md"]
    assert all("studio" not in item["text"] for item in result.files)


async def test_drops_public_sfc_keeps_private_sfc(fake_dochub, dochub):
    fake_dochub.trees[(USER, "public")] = _private_root(
        make_dir(
            "sfc",
            "sfc",
            [make_file("pub.md", "sfc/pub.md", markdown_relpath="sfc/pub.md")],
        )
    )
    fake_dochub.trees[(USER, "private")] = _private_root(
        make_dir(
            "sfc",
            "sfc",
            [make_file("a.md", "sfc/a.md", markdown_relpath="sfc/a.md")],
        )
    )
    fake_dochub.documents[(USER, "public", "sfc/pub.md")] = "# Public sfc"
    fake_dochub.documents[(USER, "private", "sfc/a.md")] = "# Private sfc"
    result = await pack_sources(
        USER,
        [_pin("public", "sfc"), _pin("private", "sfc/a.md")],
        dochub,
    )
    labels = [item["label"] for item in result.files]
    assert "public:sfc/pub.md" not in labels
    assert labels == ["private:sfc/a.md"]
    assert result.files[0]["text"] == "# Private sfc"


async def test_skips_failed_get_not_as_error_text(fake_dochub, dochub):
    fake_dochub.trees[(USER, "private")] = _private_root(
        make_dir(
            "notes",
            "notes",
            [
                make_file("good.md", "notes/good.md", markdown_relpath="notes/good.md"),
                make_file("bad.md", "notes/bad.md", markdown_relpath="notes/bad.md"),
                make_file(
                    "empty.md", "notes/empty.md", markdown_relpath="notes/empty.md"
                ),
            ],
        )
    )
    fake_dochub.documents[(USER, "private", "notes/good.md")] = "# Good"
    fake_dochub.document_errors[(USER, "private", "notes/bad.md")] = 404
    fake_dochub.documents[(USER, "private", "notes/empty.md")] = "   "
    result = await pack_sources(USER, [_pin("private", "notes")], dochub)
    assert result.files_total == 3
    assert result.files_packed == 1
    assert result.files[0]["label"] == "private:notes/good.md"
    assert result.files[0]["text"] == "# Good"
    joined = "\n".join(item["text"] for item in result.files)
    assert "not_found" not in joined
    assert "404" not in joined
    assert "error" not in joined.lower()


async def test_zero_readable_sources_raises_exact_message(fake_dochub, dochub):
    fake_dochub.trees[(USER, "private")] = _private_root(
        make_dir(
            "notes",
            "notes",
            [
                make_file(
                    "scan.pdf", "notes/scan.pdf", inbox_relpath="notes/scan.pdf"
                )
            ],
        )
    )
    with pytest.raises(PackError, match="No readable sources under the pinned folders.$") as ei:
        await pack_sources(USER, [_pin("private", "notes")], dochub)
    assert str(ei.value) == "No readable sources under the pinned folders."


async def test_structured_wiki_dfs_only_wiki(fake_dochub, dochub):
    fake_dochub.trees[(USER, "private")] = _private_root(
        make_dir(
            "spr",
            "spr",
            [
                make_file(
                    "inbox.md", "spr/inbox.md", markdown_relpath="spr/inbox.md"
                ),
                make_dir(
                    "wiki",
                    "spr/wiki",
                    [
                        make_file(
                            "index.md",
                            "spr/wiki/index.md",
                            markdown_relpath="spr/wiki/index.md",
                        )
                    ],
                ),
            ],
            wiki=True,
        )
    )
    fake_dochub.documents[(USER, "private", "spr/inbox.md")] = "# Inbox should be skipped"
    fake_dochub.documents[(USER, "private", "spr/wiki/index.md")] = "# Overview"
    result = await pack_sources(USER, [_pin("private", "spr")], dochub)
    assert [item["label"] for item in result.files] == ["private:spr/wiki/index.md"]
    assert "Inbox" not in result.prompt_text()
    assert result.prompt_text().startswith("[Source 1] private:spr/wiki/index.md\n# Overview")



async def test_file_pin_reads_markdown_via_parent_folder(fake_dochub, dochub):
    """Real Dochub /v1/tree 404s file paths; pack must use the parent folder."""
    fake_dochub.trees[(USER, "private")] = _private_root(
        make_dir(
            "writing",
            "writing",
            [
                make_file(
                    "cloud-native-architecture-transformation.pptx",
                    "writing/cloud-native-architecture-transformation.pptx",
                    markdown_relpath="writing/cloud-native-architecture-transformation.md",
                    inbox_relpath="writing/cloud-native-architecture-transformation.pptx",
                ),
                make_file(
                    "other.pptx",
                    "writing/other.pptx",
                    markdown_relpath="writing/other.md",
                    inbox_relpath="writing/other.pptx",
                ),
            ],
        )
    )
    fake_dochub.documents[
        (USER, "private", "writing/cloud-native-architecture-transformation.md")
    ] = "# Cloud native"
    fake_dochub.documents[(USER, "private", "writing/other.md")] = "# Other"
    result = await pack_sources(
        USER,
        [_pin("private", "writing/cloud-native-architecture-transformation.pptx")],
        dochub,
    )
    assert result.files_packed == 1
    assert [item["label"] for item in result.files] == [
        "private:writing/cloud-native-architecture-transformation.md"
    ]
    assert result.files[0]["text"] == "# Cloud native"


async def test_file_pin_with_spaces_reads_markdown_sibling(fake_dochub, dochub):
    pptx = "fortesting/College ID Matching on LMP V1.8.pptx"
    md = "fortesting/College ID Matching on LMP V1.8.md"
    fake_dochub.trees[(USER, "private")] = _private_root(
        make_dir(
            "fortesting",
            "fortesting",
            [
                make_file(
                    "College ID Matching on LMP V1.8.pptx",
                    pptx,
                    markdown_relpath=md,
                    inbox_relpath=pptx,
                ),
                make_file(
                    "2026-12-02-based-on-the-doc.md",
                    "fortesting/2026-12-02-based-on-the-doc.md",
                    markdown_relpath="fortesting/2026-12-02-based-on-the-doc.md",
                    inbox_relpath="fortesting/2026-12-02-based-on-the-doc.md",
                ),
            ],
        )
    )
    fake_dochub.documents[(USER, "private", md)] = "# College IDs on LMP"
    fake_dochub.documents[
        (USER, "private", "fortesting/2026-12-02-based-on-the-doc.md")
    ] = "# Other note"
    result = await pack_sources(USER, [_pin("private", pptx)], dochub)
    assert result.files_packed == 1
    assert [item["label"] for item in result.files] == [f"private:{md}"]
    assert result.files[0]["text"] == "# College IDs on LMP"


async def test_file_pin_falls_back_to_markdown_alias_without_tree_meta(
    fake_dochub, dochub
):
    """Even if the parent tree omits markdown_relpath, pack the conventional .md sibling."""
    pptx = "fortesting/College ID Matching on LMP V1.8.pptx"
    md = "fortesting/College ID Matching on LMP V1.8.md"
    fake_dochub.trees[(USER, "private")] = _private_root(
        make_dir(
            "fortesting",
            "fortesting",
            [
                make_file(
                    "College ID Matching on LMP V1.8.pptx",
                    pptx,
                    inbox_relpath=pptx,
                ),
                make_file(
                    "2026-12-02-based-on-the-doc.md",
                    "fortesting/2026-12-02-based-on-the-doc.md",
                    markdown_relpath="fortesting/2026-12-02-based-on-the-doc.md",
                ),
            ],
        )
    )
    fake_dochub.documents[(USER, "private", md)] = "# College IDs from alias"
    fake_dochub.documents[
        (USER, "private", "fortesting/2026-12-02-based-on-the-doc.md")
    ] = "# Other note"
    result = await pack_sources(USER, [_pin("private", pptx)], dochub)
    assert result.files_packed == 1
    assert [item["label"] for item in result.files] == [f"private:{md}"]
    assert result.files[0]["text"] == "# College IDs from alias"
