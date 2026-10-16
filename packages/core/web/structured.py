"""A web page of a structured tier read by code, no model (docs/web-sources/STRATEGY.md
§3): release notes, knowledge base articles and FAQs (tier C), references, code and API
specifications (tier D).

Such a page says its facts in its structure: a version or a question as a heading, its
items as list items, its codes as table rows, an API's operations as a specification's
paths. Each becomes a statement quoting its own line exactly (a heading's section by its
first line, a list item, a table row with its header's names, an operation's summary),
which core.documents.extract.validate then finds in the text as it does a model's. The
page's reading (its summary and key information) is its title and its first lines. A
statement's kind is said by its words: a definition ("X is a", "refers to", "means"), a
rule ("must", "cannot", "only"), else a fact.
"""

import re

from core.documents.extract import ExtractedStatement, Extraction, Quote
from core.documents.model import PageAnalysis, Segment

READER = "code:web-structured-1"
CODE_TIERS = {"C", "D"}
# Statements one segment says at most (a release note's hundred items are each one).
MOST_STATEMENTS = 300
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)(?:\s*\{#[^}]*\})?\s*$")
_ITEM = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+(.*\S)\s*$")
_ROW = re.compile(r"^\s*\|(.*)\|\s*$")
_RULE_LINE = re.compile(r"^\s*\|?\s*:?-{3,}")
_DEFINITION = re.compile(r"\b(?:is an?|refers to|means|is defined as|stands for)\b", re.I)
_RULE = re.compile(
    r"\b(?:must|must not|cannot|can't|only|required|requires|at least|at most|maximum|"
    r"minimum|not supported|is supported|limit)\b",
    re.I,
)
_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_OPERATION = re.compile(r'^\s*"(summary|description|operationId)": "(.+)",?\s*$')


def _plain(text: str) -> str:
    return " ".join(_LINK.sub(r"\1", text).replace("**", "").replace("`", "").split())


def _kind(text: str) -> str:
    if _DEFINITION.search(text):
        return "definition"
    if _RULE.search(text):
        return "rule"
    return "fact"


def _statement(segment: Segment, line: str, term: str, text: str) -> ExtractedStatement | None:
    quote = line.strip()
    if len(quote) < 5 or quote not in segment.text:
        return None
    kind = _kind(text)
    return ExtractedStatement(
        kind=kind,  # type: ignore[arg-type]
        term=term if kind == "definition" or term else "",
        text=text,
        quote=Quote(segment=segment.index, quote=quote[:2000]),
    )


def _cells(line: str) -> list[str]:
    inner = _ROW.match(line)
    if not inner:
        return []
    return [_plain(c) for c in re.split(r"(?<!\\)\|", inner.group(1))]


def read_structured(segment: Segment, title: str = "") -> tuple[PageAnalysis, Extraction]:
    """The segment's reading and its statements, by its structure alone."""
    lines = segment.text.split("\n")
    statements: list[ExtractedStatement] = []
    heading, header, fenced = title, [], False
    first_lines: list[str] = []
    pending_heading: str | None = None
    for line in lines:
        if line.strip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        found = _HEADING.match(line) if not fenced else None
        if found:
            heading, header, pending_heading = _plain(found.group(2)), [], line
            continue
        operation = _OPERATION.match(line)
        if operation:
            said = _statement(segment, line, heading, f"{heading}: {operation.group(2)}")
            if said:
                statements.append(said)
            continue
        if fenced or not line.strip():
            continue
        cells = _cells(line)
        if cells:
            if _RULE_LINE.match(line):
                continue
            if not header:
                header = cells
                continue
            pairs = [f"{h}: {c}" for h, c in zip(header, cells, strict=False) if c]
            said = _statement(segment, line, cells[0], f"{heading} — " + "; ".join(pairs))
        else:
            item = _ITEM.match(line)
            words = _plain(item.group(1) if item else line)
            if len(first_lines) < 3:
                first_lines.append(words)
            # A heading's section is said by its first line; a list, each item.
            if not item and pending_heading is None:
                continue
            said = _statement(segment, line, heading, f"{heading}: {words}" if heading else words)
        pending_heading = None
        if said:
            statements.append(said)
        if len(statements) >= MOST_STATEMENTS:
            break
    summary = " ".join(p for p in [title, *first_lines] if p)[:600]
    page = PageAnalysis(
        kind="content" if statements or first_lines else "decorative",
        summary=summary,
        key_information=list(dict.fromkeys(s.text for s in statements))[:30],
        model=READER,
        status="complete",
    )
    return page, Extraction(summary=summary, statements=statements)
