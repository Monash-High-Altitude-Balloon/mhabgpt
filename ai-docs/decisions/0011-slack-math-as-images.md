# ADR-0011: Render Slack answer math as uploaded images

Date: 2026-12-12
Status: Accepted
Deciders: @alper-a1
PR: slack math images (see the pull request into `dev`)

## Context

Grounded answers about motor sizing and mechanisms routinely contain
formulas, and the model writes them as LaTeX (`$…$`, `$$…$$`, `\frac`,
`\text`, `\boxed`). The bot posts answers into a Block Kit `markdown`
block, but Slack's supported markdown list has no math at all, and Slack
does not render LaTeX in any surface a message can use. The result was
screens full of `$$\frac{6^{\circ}}{1\text{ s}} = 6^{\circ}/\text{s}$$`.

## Decision

Convert math in the Slack bot (the presentation adapter), leaving the
engine and the JSON contract untouched:

- **Display math** (`$$…$$`, `\[…\]`) is rendered to a PNG with
  matplotlib's built-in *mathtext* engine (pure-Python wheel plus
  `numpy`/`Pillow`; no system TeX), uploaded with the documented
  `files.getUploadURLExternal` → upload → `files.completeUploadExternal`
  flow (bot scope `files:write`), and embedded as an `image` block with
  `slack_file.id` between the answer's `markdown` blocks. The answer's
  plain `text` fallback keeps the Unicode form for notifications/search.
- **Inline math** (`$…$` outside code spans and fences) converts to
  Unicode text with `unicodeitplus` (`10^{-3}` → `10⁻³`), because Slack
  cannot place an image inside a text block. Odd math-italic glyphs are
  normalised back to plain letters before posting.
- Currency-like fragments (`$5 and $10`) and anything inside code spans
  or fenced blocks are left alone.
- **Fail safe:** a parse, render or upload failure degrades the answer to
  the previous single-markdown-block shape (with Unicode math), never to
  a failed thread. `SLACK_MATH_IMAGES=false` disables images entirely.

## Alternatives considered

- **Unicode-only conversion (no images)** — cheapest, and it remains as
  the fallback, but a fraction chain flattens to one unreadable line; the
  whole point of the formulas is their structure.
- **`unicodeitplus` as the only converter** — prettier sub/superscripts,
  but its parser raises on malformed TeX (needs a guard everywhere) and
  it renders whole words in math-italic glyphs Slack fonts show
  inconsistently.
- **Pre-rendering services or a LaTeX install** — real LaTeX quality, but
  an external dependency or a ~1 GB image for answers whose formulas
  mathtext already draws correctly (`\frac`, `\text`, `\sqrt`,
  super/subscripts).
- **Prompt the model to avoid LaTeX** — cheapest of all, but the model
  leaks `$…$` anyway; kept available as a knob on the engine side, not a
  substitute.

## Consequences

- The bot image gains `matplotlib`, `numpy` and `unicodeitplus`
  (locked in `slack-bot/uv.lock` / `requirements.lock`).
- One answer with N display formulas costs N small file uploads (tier-4
  rate limit; the bot caps one answer at 8 formula images before
  degrading to text).
- The Slack app must be reinstalled with `files:write`; unshared private
  files stay attached to the bot and visible in the thread via the image
  block.
