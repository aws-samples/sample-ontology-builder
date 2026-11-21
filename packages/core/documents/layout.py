"""Where a segment's words sit on its page, so evidence can be shown on the page.

A PDF's text layer says where every line is. A scan or an image has none: its text
is read by a vision model (exact words, no reliable positions) and its lines are
found by OCR detection (exact positions, recognition too weak to trust for Korean).
`align` pairs the two in reading order by similarity, so each line of the read
text gets the box OCR found for it.
"""

import unicodedata
from difflib import SequenceMatcher

from core.documents.model import Block, Box, Segment

# Pairing two lines in order is worth this much beyond their likeness: when OCR
# garbles a line, its place between well-read lines still pairs it.
PAIR_BONUS = 0.3


# Two of the text layer's rectangles are one line when they overlap this much of the
# shorter's height and the gap between them is under this many line heights: a PDF that
# places each glyph on its own (printed from a browser, letter-spaced) gives a rectangle a
# character, while a column beside it stands further off than a word's space.
SAME_LINE = 0.5
WORD_GAP = 1.5


def _lines(
    rects: list[tuple[float, float, float, float]],
) -> list[tuple[float, float, float, float]]:
    """The rectangles (left, bottom, right, top) joined into lines, in the layer's order."""
    lines: list[list[float]] = []
    for left, bottom, right, top in rects:
        if lines:
            x0, b, r, t = lines[-1]
            overlap = min(top, t) - max(bottom, b)
            height = min(top - bottom, t - b)
            gap = left - r
            if (
                height > 0
                and overlap >= SAME_LINE * height
                and -height < gap < WORD_GAP * max(top - bottom, t - b)
            ):
                lines[-1] = [min(x0, left), min(b, bottom), max(r, right), max(t, top)]
                continue
        lines.append([left, bottom, right, top])
    return [(x0, b, r, t) for x0, b, r, t in lines]


def pdf_blocks(textpage, width: float, height: float) -> list[Block]:
    """The text layer's lines, top-down, each with its box (PDF origin is bottom left)."""
    rects = [textpage.get_rect(i) for i in range(textpage.count_rects())]
    blocks = []
    for left, bottom, right, top in _lines(rects):
        text = textpage.get_text_bounded(left, bottom, right, top).strip()
        if not text:
            continue
        blocks.append(
            Block(
                text=text,
                box=Box(
                    left=left / width,
                    top=(height - top) / height,
                    width=(right - left) / width,
                    height=(top - bottom) / height,
                ),
            )
        )
    return blocks


def _plain(line: str) -> str:
    """A markdown line as the characters printed on the page."""
    return "".join(ch for ch in line if ch not in "#|*-` \t")


def _union(boxes: list[Box]) -> Box:
    left = min(b.left for b in boxes)
    top = min(b.top for b in boxes)
    right = max(b.left + b.width for b in boxes)
    bottom = max(b.top + b.height for b in boxes)
    return Box(left=left, top=top, width=right - left, height=bottom - top)


def align(text: str, detected: list[tuple[Box, str]]) -> list[Block]:
    """Each non-empty line of `text`, with the box of the OCR line(s) it is.

    `detected`: OCR lines in reading order, (box, recognized text).
    """
    lines = [line for line in text.split("\n") if _plain(line)]
    n, m = len(lines), len(detected)
    likeness = [
        [SequenceMatcher(None, _plain(a), _plain(b)).ratio() for _, b in detected] for a in lines
    ]
    # best[i][j]: the best total pairing lines[i:] with detected[j:], in order.
    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            best[i][j] = max(
                best[i + 1][j],
                best[i][j + 1],
                best[i + 1][j + 1] + likeness[i][j] + PAIR_BONUS,
            )
    paired: dict[int, list[Box]] = {}
    used: set[int] = set()
    i = j = 0
    while i < n and j < m:
        if best[i][j] == best[i + 1][j + 1] + likeness[i][j] + PAIR_BONUS:
            paired[i] = [detected[j][0]]
            used.add(j)
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            i += 1
        else:
            j += 1
    # An OCR line left over (one cell of a table row read as one line) joins the line
    # whose box shares its row.
    for k, (box, _) in enumerate(detected):
        if k in used:
            continue
        row = max(
            paired,
            key=lambda p: _overlap(paired[p][0], box),
            default=None,
        )
        if row is not None and _overlap(paired[row][0], box) > 0.5:
            paired[row].append(box)
    return [
        Block(text=line, box=_union(paired[i]) if i in paired else None)
        for i, line in enumerate(lines)
    ]


def _overlap(a: Box, b: Box) -> float:
    """How much two boxes share a row, as a share of the shorter one's height."""
    shared = min(a.top + a.height, b.top + b.height) - max(a.top, b.top)
    return max(shared, 0.0) / max(min(a.height, b.height), 1e-9)


def _width(ch: str) -> float:
    """A character's typical width, a full-width one (Hangul, CJK) being 1."""
    if ch.isspace():
        return 0.3
    if ord(ch) >= 0x1100 and unicodedata.east_asian_width(ch) in {"W", "F"}:
        return 1.0
    if ch.isalnum():
        return 0.55
    return 0.35


def box_of(segment: Segment, start: int, end: int) -> Box | None:
    """The page region of `segment.text[start:end]`: the lines it runs through."""
    boxes = []
    cursor = 0
    for block in segment.blocks:
        at = segment.text.find(block.text, cursor)
        if at < 0:
            continue
        cursor = at + len(block.text)
        if block.box is not None and at < end and cursor > start:
            boxes.append((block, at))
    if not boxes:
        return None
    if len(boxes) > 1:
        return _union([b.box for b, _ in boxes])
    # Within one line, the part of the line the quote is, by its share of the characters.
    [(block, at)] = boxes
    # Spaces take room on the page too; markdown's own marks do not.
    printed = [i for i, ch in enumerate(block.text.rstrip()) if ch not in "#|*`"]
    while printed and block.text[printed[0]] == " ":
        printed.pop(0)
    if not printed:
        return block.box
    inside = [i for i in printed if start <= at + i < end]
    if not inside:
        return block.box
    box = block.box
    widths = [_width(block.text[i]) for i in printed]
    total = sum(widths)
    first = sum(widths[: printed.index(inside[0])]) / total
    last = sum(widths[: printed.index(inside[-1]) + 1]) / total
    return Box(
        left=box.left + box.width * first,
        top=box.top,
        width=box.width * (last - first),
        height=box.height,
    )
