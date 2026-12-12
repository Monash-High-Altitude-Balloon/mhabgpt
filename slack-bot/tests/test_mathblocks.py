from __future__ import annotations

from typing import Any

import pytest

from mhab_slack_bot.mathblocks import (
    build_answer_blocks,
    inline_to_unicode,
    parse_math,
)


class FakeFilesSlack:
    """Slack double implementing the external file-upload flow."""

    def __init__(self, *, fail_get_url: bool = False) -> None:
        self.fail_get_url = fail_get_url
        self.uploads: list[dict[str, Any]] = []
        self.completed: list[list[dict[str, str]]] = []

    async def files_getUploadURLExternal(self, **kwargs: Any) -> dict[str, Any]:
        if self.fail_get_url:
            raise RuntimeError("missing_scope")
        self.uploads.append(kwargs)
        index = len(self.uploads)
        return {
            "ok": True,
            "upload_url": f"https://files.slack.test/upload/{index}",
            "file_id": f"F{index:04d}",
        }

    async def files_completeUploadExternal(self, **kwargs: Any) -> dict[str, Any]:
        self.completed.append(kwargs["files"])
        return {"ok": True}


class FakeUploads:
    """httpx-double for the multipart POST to the signed upload URL."""

    def __init__(self, *, status_code: int = 200) -> None:
        self.status_code = status_code
        self.calls: list[dict[str, Any]] = []

    async def post(self, url: str, **kwargs: Any) -> "FakeResponse":
        self.calls.append({"url": url, **kwargs})
        return FakeResponse(self.status_code)


class FakeResponse:
    def __init__(self, status_code: int) -> None:
        self.status_code = status_code


SCREENSHOT_MARKDOWN = """**Step 1 — Output (post-gearing) speed required:**

$$\\frac{6^{\\circ}}{1\\text{ s}} = 6^{\\circ}/\\text{s}$$

**Step 3 — Convert to RPS:**

$$\\frac{108^{\\circ}/\\text{s}}{360^{\\circ}/\\text{rev}} = \\boxed{0.3\\ \\text{RPS}}$$

This is well within NEMA 11 capability."""


def test_parse_math_extracts_display_math_and_keeps_text():
    parts = parse_math(SCREENSHOT_MARKDOWN)
    kinds = [part["kind"] for part in parts]
    assert kinds.count("math") == 2
    assert kinds[0] == "text"
    math_values = [part["value"] for part in parts if part["kind"] == "math"]
    assert math_values[0] == r"\frac{6^{\circ}}{1\text{ s}} = 6^{\circ}/\text{s}"
    assert math_values[1].startswith(r"\frac{108")
    # Surrounding prose survives as text parts.
    assert any("NEMA 11" in part["value"] for part in parts if part["kind"] == "text")


def test_parse_math_protects_code_and_converts_inline_math():
    markdown = (
        "Use `\\frac{a}{b}` inline like $10^{-3}$ here.\n\n"
        "```\n$$\\frac{1}{2}$$\n```\n\n"
        "It costs $5 and $10 total, so $\\alpha \\leq \\beta$ holds."
    )
    parts = parse_math(markdown)
    text = "".join(part["value"] for part in parts if part["kind"] == "text")
    # Code span and fenced block keep the literal dollars/backslashes.
    assert "`\\frac{a}{b}`" in text
    assert "$$\\frac{1}{2}$$" in text
    # Inline math became Unicode; currency stayed untouched.
    assert "10⁻³" in text
    assert "$5 and $10" in text
    assert "\\alpha" not in text
    assert "α" in text and "β" in text


def test_inline_to_unicode_never_raises():
    assert "10⁻³" in inline_to_unicode(r"10^{-3}")
    # Broken TeX (unicodeitplus raises) falls back to the raw fragment.
    assert inline_to_unicode(r"\frac{1}{") == r"\frac{1}{"


@pytest.mark.anyio
async def test_display_math_becomes_uploaded_image_blocks():
    slack = FakeFilesSlack()
    uploads = FakeUploads()
    blocks, fallback = await build_answer_blocks(SCREENSHOT_MARKDOWN, slack, uploads)

    kinds = [block["type"] for block in blocks]
    assert kinds == ["markdown", "image", "markdown", "image", "markdown"]
    assert blocks[1]["slack_file"] == {"id": "F0001"}
    assert blocks[1]["alt_text"].startswith(r"\frac{6^{\circ}")
    # Two uploads: get URL (with alt_txt), multipart POST, complete.
    assert slack.uploads[0]["filename"] == "equation.png"
    assert uploads.calls[0]["url"] == "https://files.slack.test/upload/1"
    assert len(slack.completed) == 2
    # Fallback text carries Unicode math, not dollar signs.
    assert "$$" not in fallback
    assert "NEMA 11" in fallback


@pytest.mark.anyio
async def test_image_blocks_degrade_when_upload_fails():
    slack = FakeFilesSlack(fail_get_url=True)
    uploads = FakeUploads()
    blocks, fallback = await build_answer_blocks(SCREENSHOT_MARKDOWN, slack, uploads)

    assert all(block["type"] == "markdown" for block in blocks)
    text = "".join(block["text"] for block in blocks)
    assert "$$" not in text
    assert "NEMA 11" in text
    assert fallback


@pytest.mark.anyio
async def test_image_blocks_degrade_on_bad_upload_status():
    slack = FakeFilesSlack()
    uploads = FakeUploads(status_code=500)
    blocks, _ = await build_answer_blocks(SCREENSHOT_MARKDOWN, slack, uploads)
    assert all(block["type"] == "markdown" for block in blocks)


@pytest.mark.anyio
async def test_no_math_stays_one_markdown_block():
    markdown = "**HASPP** stands for the High Altitude Student Platform."
    slack = FakeFilesSlack()
    blocks, fallback = await build_answer_blocks(markdown, slack, FakeUploads())
    assert blocks == [{"type": "markdown", "text": markdown}]
    assert fallback == markdown
    assert slack.uploads == []


@pytest.mark.anyio
async def test_images_disabled_uses_unicode_text_only():
    slack = FakeFilesSlack()
    blocks, _ = await build_answer_blocks(
        SCREENSHOT_MARKDOWN, slack, FakeUploads(), images_enabled=False
    )
    assert all(block["type"] == "markdown" for block in blocks)
    assert slack.uploads == []


@pytest.mark.anyio
async def test_slack_without_upload_support_degrades():
    class PlainSlack:
        pass

    blocks, _ = await build_answer_blocks(
        SCREENSHOT_MARKDOWN, PlainSlack(), FakeUploads()
    )
    assert all(block["type"] == "markdown" for block in blocks)


@pytest.mark.anyio
async def test_unrenderable_formula_degrades_the_answer():
    markdown = "Broken: $$\\frac{1}{$$ plus text."
    slack = FakeFilesSlack()
    blocks, fallback = await build_answer_blocks(markdown, slack, FakeUploads())
    # Parsing gives one math part whose rendering may fail; either way the
    # answer must still come through with the prose intact.
    text = "".join(block.get("text", "") + block.get("alt_text", "") for block in blocks)
    assert "plus text" in text
    assert fallback
