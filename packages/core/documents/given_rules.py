"""What the documents say of a question's tables, as the question's writers are given it
(KnowledgeSnapshot._document_rules).

A rule of a business document rarely names what it is of as the knowledge does: "A missing
due day stays in the denominator", "Show every registered branch". Its analysis keeps it,
about no entity and of no word, so it was linked to no table and registered as no
definition: it reached no question, and the question was answered without it or asked the
person what the document says (2026-12-23: of 30 questions over five businesses, each with
its own documents, 15 were right, and 23 once every statement was given; what an expert's
glossary had over ours was these rules, gathered under the figure they govern).

What such a rule is of was read with the document (core.documents.bearings). A document
about the question's tables is given whole where that is short enough: every statement as
its analysis read it, in the document's order, but one known to be about other tables
alone. Of a longer one, what the question is about is given (`About.found`: what is linked to
these tables, what defines a word the question says, what its words come nearest to), each
with all it is computed with (`computed_with`), and the rules of everything the document
defines. A rule whose bearing was not read is given where it stands beside one of those. A
document nothing ties to any table is given too, after those, where all such fit: what it is
about is not known, never known to be something else.
"""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from typing import Any, NamedTuple

from core.documents.evidence import DocumentEvidence
from core.documents.kept_evidence import Said, Sheet
from core.knowledge.document_definitions import (
    DocumentDefinition,
    _compact,
    _variants,
    concept_names,
    said_at,
)
from core.knowledge.model import KnowledgeSnapshot

# The most a question is given of its documents' statements (some six pages of rules).
MOST_CHARACTERS = 12_000
# How far from a statement found a rule is beside it, in its page's text.
BESIDE = 1_500
# The statements a figure is computed by; a fact is given with its whole document alone, or
# where it was read to bear on what the question is about.
RULE_KINDS = frozenset({"rule", "definition", "metric"})
# The most statements one thing found is given with.
MOST_WITH_ONE = 60
# How a rule of everything its document defines is marked.
EVERYTHING_DEFINED = "everything this document defines"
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
    here = []
    for sheet, _ in about:
        places = _places(snapshot, sheet)
        here.append([i for i, s in enumerate(sheet.said) if _here(s, places, asked)])
    # What the question is about of each, before the rest of any; then the rest of each that
    # fits, the shortest first: a page of exceptions is not crowded out by its handbook.
    names = concept_names(snapshot) if any(found for _, found in about) else {}
    chosen: list[list[int]] = []
    for (sheet, found), kept in zip(about, here, strict=True):
        chosen.append(_part(snapshot, sheet, found, kept, left, names))
        left -= _length(sheet, chosen[-1])
    more = [
        _length(sheet, kept) - _length(sheet, part)
        for (sheet, _), kept, part in zip(about, here, chosen, strict=True)
    ]
    for n in sorted(range(len(about)), key=lambda n: more[n]):
        if more[n] <= left:
            chosen[n] = here[n]
            left -= more[n]
    given = [(sheet, part) for (sheet, _), part in zip(about, chosen, strict=True)]
    rest = [(sheet, list(range(len(sheet.said)))) for sheet in unplaced]
    if sum(_length(*one) for one in rest) <= left:
        given += rest
    return [entry for sheet, kept in given for entry in _as_given(sheet, sorted(kept))]


def computed_with(
    snapshot: KnowledgeSnapshot,
    sheet: Sheet,
    places: Iterable[int],
    names: dict[str, set[str]] | None = None,
) -> list[int]:
    """`places` and each statement one of them is computed with, the nearest first: what bears
    on it, what defines a word its own words say, then what those are computed with in turn.
    What bears on everything the document defines (Sheet.every) is not among them."""
    names = concept_names(snapshot) if names is None else names
    bears: dict[int, list[int]] = defaultdict(list)
    for of, rule in sheet.bears:
        bears[of].append(rule)
    forms = {
        i: {_compact(form) for form in _variants(snapshot, s.term, names)}
        for i, s in enumerate(sheet.said)
        if s.term.strip() and s.kind in RULE_KINDS
    }
    found = list(dict.fromkeys(places))
    held = set(found)
    for at in found:  # what it finds is read in its turn
        if len(found) >= MOST_WITH_ONE:
            break
        words = f"{sheet.said[at].text}\n{sheet.said[at].quote}"
        squeezed = _compact(words)
        named = [
            i
            for i, written in forms.items()
            if i not in held
            and any(form in squeezed for form in written)
            and said_at(snapshot, sheet.said[i].term, words, names=names) is not None
        ]
        for i in dict.fromkeys([*bears[at], *named]):
            if i not in held:
                held.add(i)
                found.append(i)
    return found


def _part(
    snapshot: KnowledgeSnapshot,
    sheet: Sheet,
    found: Sequence[int],
    here: Sequence[int],
    left: int,
    names: dict[str, set[str]],
) -> list[int]:
    """Of a document too long to give whole, as many as `left` characters hold: the first
    thing found with what it is computed with, the rules of everything, each other thing
    found with its own; then the rules of no word beside one of those found whose bearing
    was not read, the nearest first."""
    kept = set(here)
    first = [i for i in found if i in kept and sheet.said[i].kind in RULE_KINDS]
    order: list[int] = []
    for n, i in enumerate(first):
        order += computed_with(snapshot, sheet, [i], names)
        if n == 0:
            order += sheet.every
    near = {
        i: min(gaps)
        for i in here
        if sheet.said[i].kind == "rule"
        and not sheet.said[i].term
        and i not in sheet.read
        and i not in first
        and (gaps := [g for f in first if (g := _gap(sheet.said[i], sheet.said[f])) is not None])
    }
    order += sorted(near, key=lambda i: (near[i], i))
    chosen: dict[int, None] = {}
    spent = 0
    for i in order:
        size = len(sheet.said[i].text)
        if i in kept and i not in chosen and spent + size <= left:
            chosen[i] = None
            spent += size
    return list(chosen)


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


def _as_given(sheet: Sheet, places: Sequence[int]) -> list[dict[str, str]]:
    """The statements at `places` as the writers read them, a rule with what it bears on of
    those given: the document's own names for them, or everything it defines."""
    kept, every = set(places), set(sheet.every)
    bears: dict[int, list[str]] = defaultdict(list)
    for of, rule in sheet.bears:
        if of in kept and rule in kept and sheet.said[of].term not in bears[rule]:
            bears[rule].append(sheet.said[of].term)
    given = []
    for i in places:
        said = sheet.said[i]
        of = said.term or " / ".join(
            n for node in said.about for n in sheet.names.get(node, ())[:1]
        )
        on = EVERYTHING_DEFINED if i in every else "; ".join(bears[i])
        given.append(
            {
                "document": sheet.name,
                "kind": said.kind,
                **({"about": of} if of else {}),
                **({"bears_on": on} if on else {}),
                "says": said.text,
            }
        )
    return given


def _is_document(term: Any) -> bool:
    return term.source.startswith(_OF_DOCUMENT) and term.document_definition is None


def _plain(word: str) -> str:
    return " ".join(word.split()).casefold()
