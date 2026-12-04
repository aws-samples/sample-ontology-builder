"""A spec workbook's code table: what each value of a field means, row by row.

A code table lists, per row, a collection (or table), one of its fields, a code the
field holds, and what that code means, sometimes with a category or the label a screen
shows for it. Its header row names those roles; its rows are read as typed entries, never
as one description per row (which would make every code of a column another, competing
description of it).

The entries of one field are kept on the field's declaration (source_context.model.Claim)
as a block of its description: one ``code`` = meaning line per value, under a marker line
(render / split). The source-context models refuse unknown fields (ContextModel), so a
typed field there would make every earlier release fail to read a material or revision
holding one; a description is read by every release, which shows it as the column's
description, as before. This module is the only writer and the only reader of the block.
"""

import re
import unicodedata
from dataclasses import dataclass

MARKER = "문서 코드표:"
# Codes a block carries per field; a longer list is a list of ids, not codes.
MAX_CODES = 400


def _display(marker: str) -> re.Pattern[str] | None:
    """A screen label written into a meaning, introduced by `marker` (the words the
    header's reading found in the column: core.documents.header_roles), in brackets:
    "(화면 표시 완료)", "[display: Error]". Read on NFKC text, so full-width brackets and
    colons are the ASCII ones; the marker's spaces may be written or not."""
    words = _clean(marker).split()
    if not words:
        return None
    said = r"\s*".join(re.escape(w) for w in words)
    return re.compile(rf"\s*[(\[]\s*{said}\s*[:=]?\s*(?P<label>[^()\[\]]+?)\s*[)\]]", re.IGNORECASE)


_LINE = re.compile(
    r"^`(?P<code>[^`\n]+)` = (?P<meaning>.*?)"
    r"(?: \(화면 표시 «(?P<display>[^«»\n]*)»\))?"
    r"(?: \[분류 «(?P<category>[^«»\n]*)»\])?$"
)


@dataclass(frozen=True)
class CodeEntry:
    code: str
    meaning: str
    display: str = ""
    category: str = ""


def _clean(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).replace("«", "").replace("»", "").split())


def entry(
    code: str, meaning: str, category: str = "", display: str = "", *, marker: str = ""
) -> CodeEntry | None:
    """One row's entry; the screen label read from the meaning ("성공 (화면 표시 완료)",
    "Failed (display: Error)") where no column of its own gives it, by the words that
    introduce it there (`marker`, as the header's reading found them). None: a code that
    cannot be carried literally (empty, or holding a backtick or a line break)."""
    code = code.strip()
    if not code or "`" in code or "\n" in code or len(code) > 200:
        return None
    meaning, category, display = _clean(meaning), _clean(category), _clean(display)
    pattern = _display(marker)
    if pattern is not None:
        if not display:
            for text in (meaning, category):
                found = pattern.search(text)
                if found:
                    display = _clean(found["label"]).strip("'\"")
                    break
        meaning = _clean(pattern.sub("", meaning))
        category = _clean(pattern.sub("", category))
    if not meaning and not category and not display:
        return None
    return CodeEntry(
        code=code, meaning=meaning[:500], display=display[:200], category=category[:200]
    )


def render(entries: list[CodeEntry]) -> str:
    lines = [MARKER]
    for item in entries[:MAX_CODES]:
        line = f"`{item.code}` = {item.meaning}"
        if item.display:
            line += f" (화면 표시 «{item.display}»)"
        if item.category:
            line += f" [분류 «{item.category}»]"
        lines.append(line)
    return "\n".join(lines)


def split(description: str) -> tuple[str, list[CodeEntry]]:
    """A declaration's own words, and the code entries its block carries."""
    at = description.find(MARKER + "\n")
    if at < 0 or (at > 0 and description[at - 1] != "\n"):
        return description, []
    entries, rest = [], []
    for line in description[at + len(MARKER) :].split("\n"):
        found = _LINE.match(line)
        if found is None:
            rest.append(line)
            continue
        entries.append(
            CodeEntry(
                code=found["code"],
                meaning=found["meaning"],
                display=found["display"] or "",
                category=found["category"] or "",
            )
        )
    if not entries:
        return description, []
    own = "\n".join(part for part in [description[:at].strip(), *rest] if part.strip())
    return own.strip(), entries


def merged(groups: list[list[CodeEntry]]) -> tuple[list[CodeEntry], set[str]]:
    """The entries of several declarations of one field, first spelling kept, and the
    codes they give different meanings."""
    found: dict[str, CodeEntry] = {}
    conflicts = set()
    for entries in groups:
        for item in entries:
            before = found.get(item.code)
            if before is None:
                found[item.code] = item
            elif (before.meaning, before.display) != (item.meaning, item.display) and not (
                not item.meaning or not before.meaning
            ):
                conflicts.add(item.code)
            elif not before.display and item.display:
                found[item.code] = item
    return list(found.values()), conflicts


def codes_only(description: str, key_note: str = "") -> bool:
    """A declaration that says nothing of its field but what its codes mean."""
    own, entries = split(description)
    return bool(entries) and not own and not key_note
