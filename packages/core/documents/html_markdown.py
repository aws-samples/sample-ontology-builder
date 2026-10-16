"""HTML as Markdown to read and cite: headings (with their anchors), paragraphs, nested
lists, tables, code, links, image references, quotes and disclosures. One converter for
an uploaded HTML file (core.documents.prepare) and a web page's content
(core.web.page), so a page reads the same whichever way it came.

Nothing is cut and nothing hidden is dropped: a collapsed block, a closed `<details>`
and a hidden tab panel are text in the HTML, and they are kept as text. Scripts, styles
and the document head are not content.

Links and pictures keep their targets, made absolute against `base_url` when one is
given (a page's own anchors, `#id`, stay as written). A heading's id is kept after its
text, `## Setup {#setup}`, as docs-site Markdown writes it, so a citation can point there.
"""

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import ClassVar
from urllib.parse import urljoin

_HEADING = re.compile(r"h[1-6]")
_LANGUAGE = re.compile(r"(?:^|\s)(?:language|lang|highlight)-([\w+#.-]+)")
_FENCE = re.compile(r"^\s*(```|~~~)")


def _count(value: str | None) -> int:
    """A rowspan's or colspan's number, bounded (a page cannot ask for a million)."""
    return max(1, min(int(value), 1000)) if value and value.strip().isdigit() else 1


def markdown_table(rows: list[list[str]]) -> str:
    """Rows as a GitHub table, the first row its header; a cell's `|` escaped and its line
    breaks made spaces; empty rows dropped, short rows padded."""
    rows = [
        [(cell or "").replace("|", "\\|").replace("\n", " ").strip() for cell in r] for r in rows
    ]
    rows = [r for r in rows if any(r)]
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    lines = ["| " + " | ".join(rows[0]) + " |", "|" + " --- |" * width]
    lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return "\n".join(lines)


@dataclass
class _Frame:
    """Text written apart from the flow (a cell, a link's words, a quote, a summary), and
    the flow's state, restored when it closes."""

    parts: list[str] = field(default_factory=list)
    pending: int = 0
    marker: str = ""
    fresh: bool = True
    lists: list[list[object]] = field(default_factory=list)


@dataclass
class _Table:
    """A table's rows as a grid: a cell spanning rows is said again in each row it
    spans (a merged "Module" cell names every row's module), one spanning columns is
    followed by empty cells."""

    rows: list[list[str]] = field(default_factory=list)
    # By column: the rows a cell above still spans, and its words.
    spans: dict[int, tuple[int, str]] = field(default_factory=dict)
    span: tuple[int, int] = (1, 1)

    def _carry(self) -> None:
        row = self.rows[-1]
        while len(row) in self.spans:
            left, words = self.spans[len(row)]
            row.append(words)
            if left <= 1:
                del self.spans[len(row) - 1]
            else:
                self.spans[len(row) - 1] = (left - 1, words)

    def start_row(self) -> None:
        self.rows.append([])
        self._carry()

    def add(self, cell: str) -> None:
        if not self.rows:
            self.start_row()
        row = self.rows[-1]
        rows, columns = self.span
        at = len(row)
        row.append(cell)
        if rows > 1:
            self.spans[at] = (rows - 1, cell)
        row.extend([""] * (columns - 1))
        self._carry()


class HtmlMarkdown(HTMLParser):
    """The converter: feed it HTML, then `text()`."""

    _BLOCKS: ClassVar = {
        "p",
        "div",
        "section",
        "article",
        "main",
        "header",
        "footer",
        "aside",
        "nav",
        "figure",
        "figcaption",
        "dl",
        "dt",
        "dd",
        "form",
        "fieldset",
        "address",
        "details",
        "center",
    }
    _SKIP: ClassVar = {"script", "style", "noscript", "head", "template", "svg", "math"}
    _VOID: ClassVar = {"br", "img", "hr", "input", "meta", "link", "source", "wbr", "col"}

    def __init__(self, *, base_url: str | None = None, max_heading: int = 6) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.max_heading = max_heading
        self._frames = [_Frame()]
        self._skip = 0
        self._pre = 0
        # A code block's fence, written with the language its <code> names (Hugo's
        # `<pre><code class="language-json">`) when its first text comes.
        self._fence: str | None = None
        self._links: list[str | None] = []
        self._tables: list[_Table] = []
        self._headings: list[str | None] = []
        self._last_heading = 1

    # The flow: text, and the breaks and list markers it waits on.

    @property
    def _frame(self) -> _Frame:
        return self._frames[-1]

    def _break(self, lines: int = 2) -> None:
        self._frame.pending = max(self._frame.pending, lines)

    def _indent(self) -> str:
        return "  " * len(self._frame.lists)

    def _flush(self) -> None:
        frame = self._frame
        if frame.parts and frame.pending:
            frame.parts.append("\n" * frame.pending)
        if frame.pending or frame.marker or not frame.parts:
            depth = len(frame.lists)
            if frame.marker:
                frame.parts.append("  " * (depth - 1) + frame.marker)
            elif frame.parts and frame.pending:
                frame.parts.append(self._indent())
        frame.pending, frame.marker = 0, ""

    def _write(self, text: str) -> None:
        """Text in the flow: at a line's start without its leading spaces."""
        if self._frame.fresh or self._frame.pending or self._frame.marker:
            text = text.lstrip()
        if not text:
            return
        self._flush()
        self._frame.parts.append(text)
        self._frame.fresh = False

    def _raw(self, text: str) -> None:
        self._frame.parts.append(text)
        self._frame.fresh = False

    def _open(self) -> None:
        self._frames.append(_Frame())

    def _close(self) -> str:
        return "".join(self._frames.pop().parts).strip()

    def _url(self, value: str | None) -> str | None:
        value = (value or "").strip()
        if not value or value.lower().startswith(("javascript:", "data:", "vbscript:")):
            return None
        if value.startswith("#") or not self.base_url:
            return value
        return urljoin(self.base_url, value)

    # The parser's events.

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._skip:
            if tag in self._SKIP:
                self._skip += 1
            return
        if tag in self._SKIP:
            self._skip += 1
            return
        said = {k: v or "" for k, v in attrs}
        if self._pre:
            if tag == "br":
                self._raw("\n")
            elif tag == "code" and self._fence == "":
                language = _LANGUAGE.search(said.get("class", ""))
                self._fence = language.group(1) if language else ""
            return
        if _HEADING.fullmatch(tag):
            level = min(int(tag[1]), self.max_heading)
            self._last_heading = level
            self._break()
            self._frame.marker = ""
            self._write("#" * level + " ")
            self._frame.fresh = True
            self._headings.append(said.get("id") or None)
        elif tag in {"ul", "ol"}:
            self._break(2 if not self._frame.lists else 1)
            self._frame.lists.append([tag, int(said.get("start") or 1) if tag == "ol" else 0])
        elif tag == "li":
            if self._frame.lists:
                kind = self._frame.lists[-1]
                self._break(1)
                if kind[0] == "ol":
                    number = int(str(kind[1]))
                    self._frame.marker = f"{number}. "
                    kind[1] = number + 1
                else:
                    self._frame.marker = "- "
                self._frame.fresh = True
            else:
                self._break(1)
                self._frame.marker = "- "
        elif tag == "table":
            self._break()
            self._tables.append(_Table())
        elif tag == "tr":
            if self._tables:
                self._tables[-1].start_row()
        elif tag in {"td", "th"}:
            if self._tables:
                self._tables[-1].span = (_count(said.get("rowspan")), _count(said.get("colspan")))
            self._open()
        elif tag == "pre":
            self._break()
            self._flush()
            self._pre += 1
            language = _LANGUAGE.search(said.get("class", ""))
            self._fence = language.group(1) if language else ""
        elif tag == "code":
            self._write("`")
            self._frame.fresh = False
        elif tag == "a":
            href = self._url(said.get("href"))
            self._links.append(href)
            if href is not None:
                self._open()
        elif tag == "img":
            source = self._url(said.get("src") or said.get("data-src"))
            if source:
                alt = " ".join(said.get("alt", "").split()).replace("]", "\\]")
                self._write(f"![{alt}]({source})")
        elif tag in {"strong", "b"}:
            self._write("**")
            self._frame.fresh = False
        elif tag == "blockquote":
            self._break()
            self._flush()
            self._open()
        elif tag == "summary":
            self._break()
            self._open()
        elif tag == "br":
            if len(self._frames) > 1 and not self._frame.lists:
                self._raw("\n")
            else:
                self._break(1)
        elif tag == "hr":
            self._break()
            self._write("---")
            self._break()
        elif tag in self._BLOCKS and not self._headings:
            self._break()

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in self._VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if self._skip:
            if tag in self._SKIP:
                self._skip -= 1
            return
        if self._pre and tag not in {"pre"}:
            return
        if _HEADING.fullmatch(tag):
            anchor = self._headings.pop() if self._headings else None
            parts = self._frame.parts
            if parts and re.fullmatch(r"#+ ", parts[-1]):
                parts.pop()  # a heading of no words (an icon's): none
                anchor = None
            elif anchor:
                self._raw(" {#" + anchor + "}")
            self._break()
        elif tag in {"ul", "ol"}:
            if self._frame.lists:
                self._frame.lists.pop()
            self._break(2 if not self._frame.lists else 1)
        elif tag in {"td", "th"}:
            if len(self._frames) > 1:
                cell = re.sub(r"\s*\n\s*", "<br>", self._close())
                if self._tables:
                    self._tables[-1].add(cell)
        elif tag == "table":
            if self._tables:
                table = markdown_table(self._tables.pop().rows)
                if table:
                    self._break()
                    self._flush()
                    indent = self._indent()
                    self._raw(table.replace("\n", "\n" + indent))
                self._break()
        elif tag == "pre":
            if self._pre:
                self._pre -= 1
                if self._fence is not None:
                    self._raw("```" + self._fence + "\n")
                    self._fence = None
                if self._frame.parts and not self._frame.parts[-1].endswith("\n"):
                    self._raw("\n")
                self._raw("```")
                self._break()
        elif tag == "code":
            self._raw("`")
        elif tag == "a":
            href = self._links.pop() if self._links else None
            if href is not None and len(self._frames) > 1:
                inner = self._close()
                if "\n" in inner:
                    # A link around blocks (a card: its heading and lines): the blocks as
                    # they are, the target after them.
                    self._break()
                    self._flush()
                    self._raw(inner)
                    self._write(f" <{href}>")
                    self._break()
                elif words := " ".join(inner.split()):
                    self._write(f"[{words}]({href})")
        elif tag in {"strong", "b"}:
            parts = self._frame.parts
            if parts and parts[-1] == "**":
                parts.pop()
            else:
                self._raw("**")
        elif tag == "blockquote":
            if len(self._frames) > 1:
                quoted = self._close()
                if quoted:
                    self._break()
                    self._flush()
                    self._raw(
                        "\n".join("> " + line if line else ">" for line in quoted.split("\n"))
                    )
                self._break()
        elif tag == "summary":
            if len(self._frames) > 1:
                label = " ".join(self._close().split())
                if label:
                    self._label(label)
        elif (tag in self._BLOCKS and not self._headings) or tag == "li":
            self._break(1 if tag == "li" else 2)

    def _label(self, label: str) -> None:
        """A disclosure's title above its content: a heading one below the last one, or
        bold where a heading cannot be (a list item, a cell)."""
        self._break()
        if self._frame.lists or len(self._frames) > 1:
            self._write(f"**{label}**")
        else:
            level = min(self._last_heading + 1, self.max_heading, 6)
            self._write("#" * level + " " + label)
        self._break()

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        if self._pre:
            if self._fence is not None:
                self._raw("```" + self._fence + "\n")
                self._fence = None
                data = data.removeprefix("\n")
            self._raw(data)
            return
        self._write(re.sub(r"\s+", " ", data))

    def text(self) -> str:
        self.close()
        while len(self._frames) > 1:
            inner = self._close()
            self._raw(inner)
        return _tidy("".join(self._frames[0].parts))


def _tidy(text: str) -> str:
    """Trailing spaces and runs of blank lines gone, inside code fences nothing."""
    out: list[str] = []
    fenced = False
    for line in text.replace("\r\n", "\n").split("\n"):
        if _FENCE.match(line):
            fenced = not fenced
            out.append(line.rstrip())
            continue
        if fenced:
            out.append(line)
            continue
        line = line.rstrip()
        indent = len(line) - len(line.lstrip(" "))
        line = " " * indent + re.sub(r" {2,}", " ", line.lstrip(" "))
        if not line and out and not out[-1]:
            continue
        out.append(line)
    return "\n".join(out).strip("\n")


def markdown_of(html: str, *, base_url: str | None = None, max_heading: int = 6) -> str:
    """HTML as Markdown (the module's docstring says what is kept)."""
    converter = HtmlMarkdown(base_url=base_url, max_heading=max_heading)
    converter.feed(html)
    return converter.text()
