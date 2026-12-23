"""What the documents say of a question's tables, as the question's writers are given it
(KnowledgeSnapshot._document_rules).

A rule of a business document rarely names what it is of as the knowledge does: "A missing
due day stays in the denominator", "Show every registered branch". Its analysis keeps it,
about no entity and of no word, so it was linked to no table and registered as no
definition: it reached no question, and the question was answered without it or asked the
person what the document says (2026-12-23: of 30 questions over five businesses, each with
its own documents, 15 were right, and 23 once every statement was given; what an expert's
glossary had over ours was these rules, gathered under the figure they govern).

What such a rule is of is its document's to say, and the statements around it. A document
about the question's tables is given whole where that is short enough: every statement as
its analysis read it, in the document's order, but one known to be about other tables
alone. Of a longer one, the statements found to be about these tables or to define a word
the question says, and the rules beside them. A document nothing ties to any table is given
too, after those, where all such fit: what it is about is not known, never known to be
something else.
"""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from typing import Any, NamedTuple

from core.documents.evidence import DocumentEvidence
from core.documents.kept_evidence import Said, Sheet
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import KnowledgeSnapshot

# The most a question is given of its documents' statements (about three pages of rules:
# what one document named is given, core.documents.rule_sets).
MOST_CHARACTERS = 6_000
# How far from a statement found a rule is beside it, in its page's text.
BESIDE = 1_500
# The statements a figure is computed by; a fact is given with its whole document alone.
RULE_KINDS = frozenset({"rule", "definition", "metric"})
# A document's own reading of a word, as a term of one question (definition_choice).
_OF_DOCUMENT = "document:"


class About(NamedTuple):
    """A document about a question's tables, and the places in its sheet of the statements
    found for the question, the first the most to the point."""

    sheet: Sheet
    found: tuple[int, ...] = ()


def found_sheets(found: Iterable[DocumentEvidence]) -> list[Sheet]:
    """The statements found of each document as its sheet, for one that is not opened: its
    order the documents' of what was found."""
    of: dict[str, list[DocumentEvidence]] = defaultdict(list)
    for e in found:
        of[e.document_id].append(e)
    return [
        Sheet(
            document_id=i,
            name=held[0].document,
            said=tuple(Said(e.kind, e.text, e.about, (), e.quote, e.segment, "") for e in held),
            names={},
            links=(),
        )
        for i, held in of.items()
    ]


def tables_read(definition: DocumentDefinition) -> set[str]:
    """The tables a definition's reading reads: its structure's, each column its words name,
    its calculation's."""
    read = {table for table, _ in definition.named}
    structure: dict[str, Any] = definition.structure or {}
    read.add(structure.get("table") or "")
    for part in ("conditions", "comparisons", "related_rows", "code_labels", "reads"):
        for one in structure.get(part) or []:
            read |= {one.get("table") or "", one.get("rows") or ""}
    if definition.calculation is not None and definition.calculation.held:
        read.add(definition.calculation.held.get("table") or "")
    return read - {""}


def documents_defining(snapshot: KnowledgeSnapshot, tables: Iterable[str]) -> list[str]:
    """The documents whose definitions the question is read with, then those defining
    something of `tables`: each id once, in that order."""
    asked = set(tables)
    said = [t.source.removeprefix(_OF_DOCUMENT) for t in snapshot.terms if _is_document(t)]
    held: list[DocumentDefinition] = snapshot._document_definitions
    return list(dict.fromkeys([*said, *(d.document_id for d in held if tables_read(d) & asked)]))


def placed_elsewhere(snapshot: KnowledgeSnapshot, sheet: Sheet) -> bool:
    """Whether what a document says is known to be of some table: of a document that is not
    about the question's, of others."""
    held: list[DocumentDefinition] = snapshot._document_definitions
    return any(_places(snapshot, sheet).values()) or any(
        d.document_id == sheet.document_id and tables_read(d) for d in held
    )


def words_said(snapshot: KnowledgeSnapshot, sheet: Sheet) -> tuple[int, ...]:
    """The places in `sheet` of the statements defining a word the question is read with as
    this document's."""
    said = {
        _plain(t.term)
        for t in snapshot.terms
        if _is_document(t) and t.source == _OF_DOCUMENT + sheet.document_id
    }
    return tuple(i for i, s in enumerate(sheet.said) if s.term and _plain(s.term) in said)


def given_rules(
    snapshot: KnowledgeSnapshot,
    tables: Sequence[str],
    about: Sequence[About],
    unplaced: Sequence[Sheet] = (),
) -> list[dict[str, str]]:
    """What a question reading `tables` is given: of each document about them, the first the
    most to the point, then of those nothing places, where they all fit (module docstring)."""
    asked, left = set(tables), MOST_CHARACTERS
    given: list[tuple[Sheet, list[int]]] = []
    for sheet, found in about:
        places = _places(snapshot, sheet)
        here = [i for i, s in enumerate(sheet.said) if _here(s, places, asked)]
        chosen = here if _length(sheet, here) <= left else _part(sheet, found, here, left)
        left -= _length(sheet, chosen)
        given.append((sheet, chosen))
    rest = [(sheet, list(range(len(sheet.said)))) for sheet in unplaced]
    if sum(_length(*one) for one in rest) <= left:
        given += rest
    return [_as_given(sheet, sheet.said[i]) for sheet, chosen in given for i in sorted(chosen)]


def _part(sheet: Sheet, found: Sequence[int], here: Sequence[int], left: int) -> list[int]:
    """Of a document too long to give whole: the statements found, then the rules of no word
    beside one of them, the nearest first, as many as `left` characters hold."""
    kept = set(here)
    first = [i for i in found if i in kept and sheet.said[i].kind in RULE_KINDS]
    near = {
        i: min(gaps)
        for i in here
        if sheet.said[i].kind == "rule"
        and not sheet.said[i].term
        and i not in first
        and (gaps := [g for f in first if (g := _gap(sheet.said[i], sheet.said[f])) is not None])
    }
    chosen: list[int] = []
    for i in [*first, *sorted(near, key=lambda i: (near[i], i))]:
        if _length(sheet, [*chosen, i]) <= left:
            chosen.append(i)
    return chosen


def _gap(one: Said, other: Said) -> int | None:
    """How far apart two statements stand in their page's text; None for two that are not
    beside each other."""
    apart = abs(one.start - other.start)
    return apart if one.segment == other.segment and apart <= BESIDE else None


def _here(said: Said, places: dict[str, set[str]], asked: set[str]) -> bool:
    """A statement but for one of other tables alone."""
    of = set().union(*(places.get(node, set()) for node in said.about))
    return not of or bool(of & asked)


def _places(snapshot: KnowledgeSnapshot, sheet: Sheet) -> dict[str, set[str]]:
    """The tables each entity of the document is linked to, by its node: the item's own,
    or those a metric, a term or a concept is read from."""
    found: dict[str, set[str]] = defaultdict(set)
    if not sheet.links:
        return found
    known = {t.id for t in snapshot.tables}
    metrics = {m.id: m.table for m in snapshot.metrics}
    terms = {t.term: {r.table for r in t.refers if r.table} for t in snapshot.terms}
    concepts = {c.name: {b.table for b in c.bindings} for c in snapshot.concepts}
    for node, kind, item in sheet.links:
        if kind == "table":
            of = {item}
        elif kind == "column":
            of = {item.rpartition(".")[0]}
        elif kind == "metric":
            of = {metrics.get(item, "")}
        else:
            of = (terms if kind == "term" else concepts).get(item, set())
        found[node] |= of & known
    return found


def _length(sheet: Sheet, at: Iterable[int]) -> int:
    return sum(len(sheet.said[i].text) for i in at)


def _as_given(sheet: Sheet, said: Said) -> dict[str, str]:
    of = said.term or " / ".join(n for node in said.about for n in sheet.names.get(node, ())[:1])
    return {
        "document": sheet.name,
        "kind": said.kind,
        **({"about": of} if of else {}),
        "says": said.text,
    }


def _is_document(term: Any) -> bool:
    return term.source.startswith(_OF_DOCUMENT) and term.document_definition is None


def _plain(word: str) -> str:
    return " ".join(word.split()).casefold()
