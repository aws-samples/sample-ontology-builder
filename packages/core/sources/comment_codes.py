"""Code lists in a catalog's column comments, read into each value's label.

A Glue (or any catalog's) column comment often lists what a code column's values mean:
"1 = Pending; 2 = Approved; 3 = Rejected", "'A': Active, 'I': Inactive",
"1=保留、2=承認" (full-width separators too), "1 - 대기 / 2 - 승인". Read here into
the same labels a source context's code table gives (Column.value_labels,
ColumnKnowledge.value_labels), so the linker, the prompts and the value checks read them
alike. A source context's code table wins over these, code by code
(source_context.project).

Conservative: a comment is a code list only where at least two entries of one separator
read, each a code (a number, a short ASCII token, or a quoted literal) then its label.
A label that is only a number (a time "10:30", a range "2020 - 2021", a "size: 2") is
no entry; a code given two labels is none.
"""

import re
import unicodedata
from collections.abc import Collection, Mapping
from typing import TYPE_CHECKING

from core.sources.catalog import Catalog, Column, SourceValueLabel

if TYPE_CHECKING:
    from core.analysis.profile import TableProfile

# Entries per comment; a longer list is a list of ids, not codes (code_table.MAX_CODES).
MAX_CODES = 400
# Read on NFKC text: full-width separators are the ASCII ones.
_ENTRIES = re.compile(r"[;\n|]")
_ITEMS = re.compile(r"[,、]|\s/\s")
_CODE = r"'[^'\n]{1,32}'|\"[^\"\n]{1,32}\"|`[^`\n]{1,32}`|[A-Za-z0-9_.+-]{1,32}"
# Each separator a list may use, in the order a tie is settled. A dash needs spaces on
# both sides: "-1" is a code, "e-mail" a word.
_SEPARATORS = (r"\s*=\s*", r"\s*:\s*", r"\s*(?:->|→|=>)\s*", r"\s+[-\u2013]\s+")
_PATTERNS = tuple(
    re.compile(rf"^(?P<head>.*?)(?<![^\s(\[:])(?P<code>{_CODE}){sep}(?P<label>.+?)$")
    for sep in _SEPARATORS
)


def _label(text: str) -> str:
    """The label, without a closing bracket of the group the list sat in."""
    label = text.strip().rstrip(".").strip()
    while (
        label
        and label[-1] in ")]"
        and label.count(label[-1]) > label.count("(" if label[-1] == ")" else "[")
    ):
        label = label[:-1].rstrip()
    return label.strip("'\"`").strip()[:200]


def _entries(text: str, pattern: re.Pattern[str]) -> dict[str, str]:
    found: dict[str, str] = {}
    contradicted: set[str] = set()
    for piece in _ENTRIES.split(text):
        # "1 = A, 2 = B" is two entries; "1 = Pending, awaiting review" one.
        parts = _ITEMS.split(piece)
        clauses = parts if sum(1 for p in parts if pattern.match(p.strip())) > 1 else [piece]
        for clause in clauses:
            match = pattern.match(clause.strip())
            if match is None:
                continue
            code = match["code"].strip("'\"`").strip()
            label = _label(match["label"])
            if not code or not label or re.fullmatch(r"[\d.:\s-]+", label):
                continue
            if code in found and found[code] != label:
                contradicted.add(code)
            found.setdefault(code, label)
    return {code: label for code, label in found.items() if code not in contradicted}


def comment_labels(
    comment: str, observed: Collection[str] | None = None, complete: bool = False
) -> dict[str, SourceValueLabel]:
    """Each code the comment lists, with its label; empty where it lists none.

    `observed`: the column's profiled values, where a profile is at hand. A comment's
    "Key: value" lines read alike to a code list ("Format: YYYY-MM-DD; Source: CRM",
    "Unit: KRW; Scale: 1000"): only codes the column holds are kept. `complete`: the
    values are all it holds, and a listed code it does not hold is dropped; a sample
    of them keeps the list whole where it holds one of its codes, and none where it
    holds none (2026-10-22 review F33)."""
    text = unicodedata.normalize("NFKC", comment or "")
    if not text.strip():
        return {}
    best: dict[str, str] = {}
    for pattern in _PATTERNS:
        found = _entries(text, pattern)
        if len(found) > len(best):
            best = found
    if len(best) < 2:
        return {}
    if observed is not None:
        held = set(observed)
        if not held & set(best):
            return {}
        if complete:
            best = {code: label for code, label in best.items() if code in held}
    return {code: SourceValueLabel(meaning=label) for code, label in list(best.items())[:MAX_CODES]}


def profiled(profile: TableProfile | None, column: str) -> tuple[set[str] | None, bool]:
    """The values a column's profile holds and whether they are all of them (comment_labels'
    `observed` and `complete`); (None, False) without a profile of it."""
    found = next((c for c in profile.columns if c.name == column), None) if profile else None
    if found is None:
        return None, False
    return {v.value for v in found.listed()}, found.values_complete


def _labelled(column: Column, profile: TableProfile | None = None) -> Column:
    labels = comment_labels(column.description, *profiled(profile, column.name))
    if not labels:
        return column
    return column.model_copy(update={"value_labels": {**labels, **column.value_labels}})


def with_comment_labels(
    catalog: Catalog, profiles: Mapping[str, TableProfile] | None = None
) -> Catalog:
    """A copy for interpreting, its columns carrying the labels their comments list
    (beneath any a code table gave), never a rewrite of the captured catalog.
    `profiles`, by table id: each column's list kept to the codes it holds."""
    by_id = profiles or {}
    return catalog.model_copy(
        update={
            "tables": [
                table.model_copy(
                    update={
                        "columns": [
                            _labelled(c, by_id.get(table.qualified_name)) for c in table.columns
                        ],
                        "partition_keys": [
                            _labelled(c, by_id.get(table.qualified_name))
                            for c in table.partition_keys
                        ],
                    }
                )
                for table in catalog.tables
            ]
        }
    )
