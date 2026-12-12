"""Render the model's LaTeX for Slack, which shows no math.

Slack renders neither ``$x$`` nor ``$$x$$`` anywhere, not even inside a Block
Kit ``markdown`` block (docs.slack.dev markdown block; math is not in the
supported list). So the bot extracts the math from the answer's Markdown and
rebuilds the message as blocks: display math becomes a small PNG (matplotlib's
built-in *mathtext* renderer — no system LaTeX install) uploaded as a private
Slack file and shown with an ``image`` block; inline math becomes Unicode text
(``10^{-3}`` → ``10⁻³``) so it stays readable inside a paragraph.

Everything fails safe: a formula that cannot be parsed, rendered or uploaded
degrades to Unicode text (or the raw TeX) and the answer still posts, exactly
as before this feature, instead of failing the thread.
"""

from __future__ import annotations

import asyncio
import io
import logging
import re
import unicodedata
from typing import Any

logger = logging.getLogger(__name__)

# Slack limits: cumulative markdown-block text per message, alt_text per block.
MARKDOWN_TEXT_BUDGET = 11900
ALT_TEXT_LIMIT = 2000
UPLOAD_ALT_LIMIT = 1000
# Formulas per answer, so one pathological reply cannot flood the files API.
MAX_EQUATION_IMAGES = 8

# Mathtext is drawn at this size: a few hundred CSS pixels at 2x density, so
# Slack shows it crisp without the client upscaling a tiny bitmap.
EQUATION_FONT_SIZE = 18.0
EQUATION_DPI = 200.0
# Mid gray reads on both Slack themes (transparent-background PNG).
EQUATION_TEXT_COLOR = "#8d8d8d"

# Capture group keeps the fence itself in _FENCE_RE.split() results.
_FENCE_RE = re.compile(r"(```.*?(?:```|\Z))", re.DOTALL)
_DISPLAY_RE = re.compile(
    r"\$\$(?P<tex>.+?)\$\$|\\\[(?P<tex2>.+?)\\\]", re.DOTALL
)
_INLINE_RE = re.compile(
    r"(?<![\\$])\$(?![\s$])(?P<tex>[^$\n]+?)(?<![\s\\])\$(?!\$)"
)
_CODE_SPAN_RE = re.compile(r"`[^`\n]+`")
# Math alphanumeric glyphs (U+1D400–U+1D7FF, e.g. unicodeitplus's italic 𝑥)
# render inconsistently across Slack client fonts; map them to plain letters.
_MATH_ALNUM = re.compile(r"[\U0001D400-\U0001D7FF]")


def _plain_math_glyphs(text: str) -> str:
    return _MATH_ALNUM.sub(lambda m: unicodedata.normalize("NFKC", m.group()), text)


def inline_to_unicode(tex: str) -> str:
    """Best-effort Unicode text for one math fragment; never raises."""
    try:
        import unicodeitplus

        converted = unicodeitplus.replace(tex)
    except Exception:  # noqa: BLE001 - malformed TeX must not lose the answer
        return tex
    if not converted or converted.strip() == "":
        return tex
    return _plain_math_glyphs(converted).strip()


def render_equation_png(tex: str) -> bytes:
    """PNG bytes for one display formula (matplotlib mathtext, Agg backend)."""
    import matplotlib

    matplotlib.use("Agg", force=True)
    from matplotlib import mathtext
    from matplotlib.font_manager import FontProperties

    prop = FontProperties(size=EQUATION_FONT_SIZE)
    buffer = io.BytesIO()
    mathtext.math_to_image(
        tex,
        buffer,
        prop=prop,
        format="png",
        dpi=EQUATION_DPI,
        color=EQUATION_TEXT_COLOR,
    )
    return buffer.getvalue()


def _split_code_spans(text: str) -> list[tuple[bool, str]]:
    """[(is_code, chunk), ...] so inline math is skipped inside `code`."""
    parts: list[tuple[bool, str]] = []
    pos = 0
    for match in _CODE_SPAN_RE.finditer(text):
        if match.start() > pos:
            parts.append((False, text[pos : match.start()]))
        parts.append((True, match.group()))
        pos = match.end()
    if pos < len(text):
        parts.append((False, text[pos:]))
    return parts


def _convert_inline(text: str) -> str:
    """Replace inline $...$ with Unicode text, outside code spans."""

    def replace_math(chunk: str) -> str:
        def sub(match: re.Match[str]) -> str:
            math = match.group("tex")
            # Currency ("$5 and $10") reads as an odd fragment: only convert
            # compact fragments or real TeX (a macro, a super/subscript).
            if " " in math.strip() and not re.search(r"[\\^_]", math):
                return match.group()
            return _unicode_or_raw(math)

        return _INLINE_RE.sub(sub, chunk)

    return "".join(chunk if is_code else replace_math(chunk)
                   for is_code, chunk in _split_code_spans(text))


def parse_math(markdown: str) -> list[dict[str, str]]:
    """Split Markdown into ordered {"kind": "text"|"math", "value": ...} parts.

    Fenced code blocks are opaque (no math inside). Display math ($$...$$ and
    \\[...\\]) becomes a "math" part; inline math is converted inside "text"
    parts right away.
    """
    parts: list[dict[str, str]] = []

    def add_text(text: str) -> None:
        if not text:
            return
        converted = _convert_inline(text)
        if parts and parts[-1]["kind"] == "text":
            parts[-1]["value"] += converted
        else:
            parts.append({"kind": "text", "value": converted})

    pos = 0
    for fence in _FENCE_RE.finditer(markdown):
        add_text(markdown[pos : fence.start()])
        parts.append({"kind": "text", "value": fence.group()})
        pos = fence.end()
    add_text(markdown[pos:])

    # Extract display math from the text parts (fences are separate parts, but
    # a fence could sit inside a merged text part only if unbalanced; protect
    # any fence still present by re-splitting on it).
    expanded: list[dict[str, str]] = []
    for part in parts:
        if part["kind"] != "text" or not _DISPLAY_RE.search(part["value"]):
            expanded.append(part)
            continue
        value = part["value"]
        text_chunks = _FENCE_RE.split(value) if "```" in value else [value]
        for index, chunk in enumerate(text_chunks):
            if index % 2 == 1:  # inside a fence (split artifact): keep verbatim
                expanded.append({"kind": "text", "value": chunk})
                continue
            cursor = 0
            for match in _DISPLAY_RE.finditer(chunk):
                before = chunk[cursor : match.start()]
                if before.strip():
                    expanded.append({"kind": "text", "value": before})
                tex = (match.group("tex") or match.group("tex2") or "").strip()
                if tex:
                    expanded.append({"kind": "math", "value": tex})
                cursor = match.end()
            after = chunk[cursor:]
            if after.strip():
                expanded.append({"kind": "text", "value": after})
    return expanded


async def upload_equation_image(
    slack: Any,
    http_client: Any,
    png: bytes,
    alt_text: str,
) -> dict[str, Any]:
    """Upload one PNG privately; return {"id": file_id} for a slack_file ref.

    The three-step external upload flow from docs.slack.dev
    (files.getUploadURLExternal → POST bytes → files.completeUploadExternal).
    Deliberately *not* shared to the channel: the image block attaches it to
    the answer message, so the thread is not spammed with stray file posts.
    """
    get_upload_url = getattr(slack, "files_getUploadURLExternal", None)
    complete_upload = getattr(slack, "files_completeUploadExternal", None)
    if get_upload_url is None or complete_upload is None:
        raise RuntimeError("the Slack client does not support file uploads")
    response = await get_upload_url(
        filename="equation.png",
        length=len(png),
        alt_txt=alt_text[:UPLOAD_ALT_LIMIT],
    )
    upload_url = (response or {}).get("upload_url")
    file_id = (response or {}).get("file_id")
    if not upload_url or not file_id:
        raise RuntimeError("files.getUploadURLExternal returned no upload URL")
    upload_response = await http_client.post(
        upload_url, files={"file": ("equation.png", png, "image/png")}
    )
    if upload_response.status_code != 200:
        raise RuntimeError(f"equation upload failed with HTTP {upload_response.status_code}")
    await complete_upload(
        files=[{"id": file_id, "title": "formula"}]
    )
    return {"id": file_id}


def _image_block(alt_text: str, slack_file: dict[str, Any]) -> dict[str, Any]:
    # Screen-reader text: the raw TeX, which is what the picture shows.
    return {
        "type": "image",
        "slack_file": slack_file,
        "alt_text": alt_text[:ALT_TEXT_LIMIT],
    }


async def build_answer_blocks(
    markdown: str,
    slack: Any,
    http_client: Any,
    *,
    images_enabled: bool = True,
) -> tuple[list[dict[str, Any]], str]:
    """Turn the engine's Markdown into (blocks, fallback_text).

    Display math becomes an uploaded image block when enabled and every
    rendering and upload step succeeds; otherwise it degrades to Unicode text
    in a markdown block. fallback_text is the plain message text (Slack uses
    it for notifications and search).
    """
    parts = parse_math(markdown)
    math_parts = [part for part in parts if part["kind"] == "math"]

    if (
        images_enabled
        and math_parts
        and http_client is not None
        and hasattr(slack, "files_getUploadURLExternal")
    ):
        rendered = await asyncio.to_thread(_render_all, math_parts)
        if rendered is not None:
            image_blocks, _overflow = await _blocks_with_images(
                parts, rendered, slack, http_client
            )
            if image_blocks is not None:
                return image_blocks, _fallback_text(parts)

    # Degrade fully to the pre-feature shape: markdown blocks with Unicode
    # text where the math was.
    blocks: list[dict[str, Any]] = []
    budget = MARKDOWN_TEXT_BUDGET
    for part in parts:
        if part["kind"] == "math":
            value = _math_as_text(part["value"])
        else:
            value = part["value"]
        if budget <= 0:
            break
        take = value[:budget]
        budget -= len(take)
        if blocks and blocks[-1]["type"] == "markdown":
            blocks[-1]["text"] += take
        else:
            blocks.append({"type": "markdown", "text": take})
    if not blocks:
        blocks = [{"type": "markdown", "text": markdown[:MARKDOWN_TEXT_BUDGET]}]
    return blocks, _fallback_text(parts)


def _math_as_text(tex: str) -> str:
    return _plain_math_glyphs(_unicode_or_raw(tex)) + "\n"


def _unicode_or_raw(tex: str) -> str:
    converted = inline_to_unicode(tex)
    # A partial conversion (a macro survived, e.g. \frac) reads worse than
    # the plain TeX, so keep the original in that case.
    if not converted.strip() or "\\" in converted:
        return tex.strip()
    return converted


def _render_all(math_parts: list[dict[str, str]]) -> dict[int, bytes] | None:
    """Render every display formula (one thread); None on any failure."""
    rendered: dict[int, bytes] = {}
    try:
        for index, part in enumerate(math_parts):
            if index >= MAX_EQUATION_IMAGES:
                return None  # too many formulas for one message: keep it simple
            rendered[index] = render_equation_png(part["value"])
    except Exception as exc:  # noqa: BLE001 - any render failure degrades all
        logger.info("Equation rendering unavailable (%s); using Unicode text", type(exc).__name__)
        return None
    return rendered


async def _blocks_with_images(
    parts: list[dict[str, str]],
    rendered: dict[int, bytes],
    slack: Any,
    http_client: Any,
) -> tuple[list[dict[str, Any]] | None, bool]:
    """Interleave markdown and image blocks; (None, _) if any upload fails."""
    blocks: list[dict[str, Any]] = []
    budget = MARKDOWN_TEXT_BUDGET
    math_index = 0
    overflow = False
    for part in parts:
        if part["kind"] == "math":
            png = rendered.get(math_index)
            math_index += 1
            if png is None:
                overflow = True
                value = _math_as_text(part["value"])
                take = value[:budget]
                budget -= len(take)
                blocks.append({"type": "markdown", "text": take})
                continue
            try:
                slack_file = await upload_equation_image(
                    slack, http_client, png, part["value"]
                )
            except Exception as exc:  # noqa: BLE001 - degrade, never fail
                logger.warning("Equation upload failed (%s); using Unicode text", type(exc).__name__)
                return None, False
            blocks.append(_image_block(part["value"], slack_file))
            continue
        if budget <= 0:
            break
        take = part["value"][:budget]
        budget -= len(take)
        if not take.strip():
            continue
        blocks.append({"type": "markdown", "text": take})
    if not blocks:
        return None, False
    return blocks, overflow


def _fallback_text(parts: list[dict[str, str]]) -> str:
    """Plain-text form of the answer (notifications/search): math as Unicode."""
    return "".join(
        _math_as_text(part["value"]) if part["kind"] == "math" else part["value"]
        for part in parts
    )[:39000]
