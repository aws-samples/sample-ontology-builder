"""The values a document lists, each defined after the list, read on the list's column.

One definition is read onto the catalog at a time (definition_structure.read_definition), its
reader seeing no other. A value defined after a list naming it ("Stay rhythm is Nightly, Weekly
or Monthly. Weekly: every seventh night ...") is one of that list, so of the column the list was
read to. Read alone, it was put to another column holding a value of the same letters. Held
here by code, never by a model.
"""

from collections import defaultdict
from collections.abc import Mapping, Sequence

from core.documents.model import DocumentAnalysis
from core.knowledge.definition_structure import (
    CodeLabel,
    DefinedCondition,
    LeftOut,
    StructuredDefinition,
)
from core.knowledge.document_definitions import DocumentDefinition, metrics_named
from core.knowledge.figures_named import ASIDE
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.proposal_identity import prose, word


def of_their_lists(
    snapshot: KnowledgeSnapshot,
    analysis: DocumentAnalysis,
    found: Sequence[DocumentDefinition],
) -> dict[int, StructuredDefinition]:
    """What each definition of a listed value is read as by its list, by its place in `found`:
    the rows whose column, the one the nearest list before it in its passage was read to,
    holds it. None for one read so already, nor for one the document counts by a limit of its
    own: what the value means is the document's to say."""
    at = {(word(d.word), prose(d.meaning)): i for i, d in enumerate(found) if d.word}
    # What the documents call each code of a column: two columns' may be called alike.
    called: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    for d in found:
        for c in (d.structure or {}).get("code_labels", []):
            called[c["table"], c["column"], word(c["value"])].add(word(c["label"]))
    lists: dict[int, list[DocumentDefinition]] = defaultdict(list)
    read: dict[int, StructuredDefinition] = {}
    # As the text has them: a model may record a list after the values it introduces.
    placed = sorted(analysis.statements, key=lambda s: (s.evidence.segment, s.evidence.start))
    for s in placed:
        i = at.get((word(" ".join(s.term.split())), prose(s.text)))
        if i is None:
            continue
        d, before = found[i], lists[s.evidence.segment]
        naming = (o for o in reversed(before) if word(d.word) in {word(x) for x in o.items})
        code = _code(next(naming, None), d.word)
        if code is None or i in read or metrics_named(snapshot, d.word):
            pass
        elif (now := _as_code(d, code, called)) is not None:
            read[i] = now
        if len(d.items) > 1:
            before.append(d)
    return read


def _code(listed: DocumentDefinition | None, written: str) -> CodeLabel | None:
    """The one code of a column a list was read to that it calls by `written`."""
    if listed is None or listed.structure is None:
        return None
    read = StructuredDefinition.model_validate(listed.structure)
    codes = {
        (c.table, c.column, c.value): c
        for c in (read.code_labels if read.mapped else [])
        if word(written) in (word(c.value), word(c.label))
    }
    return next(iter(codes.values())) if len(codes) == 1 else None


def _as_code(
    d: DocumentDefinition, code: CodeLabel, called: Mapping[tuple[str, str, str], set[str]]
) -> StructuredDefinition | None:
    """The definition of a value read as the rows of its code; None where it is (of_their_lists),
    where it is read by more than a value called so (`called`: by the documents), or where its
    own reading had that column and still lacked a condition: the list says nothing of it."""
    if d.terms or d.formula:
        return None
    if d.structure is None:
        own = StructuredDefinition.model_validate(d.partial or {"mapped": False})
        had = {(c.table, c.column) for c in own.conditions if c.op in ("=", "in")}
        parts = own.left_out
        if (code.table, code.column) in had and any(p.what == "condition" for p in parts):
            return None
        return StructuredDefinition(
            mapped=True,
            table=code.table,
            aggregation="count",
            conditions=[
                DefinedCondition(table=code.table, column=code.column, op="=", value=code.value)
            ],
            # What else its words say is what the rows of the value are like.
            left_out=[
                p if p.what in ASIDE else LeftOut(words=p.words, what="usual") for p in parts
            ],
        )
    read = StructuredDefinition.model_validate(d.structure)
    named = [(c.table, c.column, _one(c.value)) for c in read.conditions]
    named += [(c.table, c.column, _one(c.value)) for c in read.code_labels]
    if (
        read.comparisons
        or read.related_rows
        or read.reads
        or len({(table, column) for table, column, _ in named}) != 1
        or named[0][:2] == (code.table, code.column)
        or any(
            {value, *called.get((table, column, value), ())}.isdisjoint(
                {word(code.value), word(code.label)}
            )
            for table, column, value in named
        )
    ):
        return None
    place = {"table": code.table, "column": code.column, "value": code.value}
    counted = {"table": code.table, "aggregation": "count", "column": None}
    return read.model_copy(
        update={
            "conditions": [c.model_copy(update=place) for c in read.conditions],
            "code_labels": [c.model_copy(update=place) for c in read.code_labels],
            **(counted if read.conditions else {}),
        }
    )


def _one(value: str | list[str]) -> str:
    values = [value] if isinstance(value, str) else value
    return word(values[0]) if len(values) == 1 else ""
