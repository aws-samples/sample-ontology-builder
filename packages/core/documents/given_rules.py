"""What the documents say of a question's tables, as the question's writers are given it
(KnowledgeSnapshot._document_rules).

A rule of a business document rarely names what it is of as the knowledge does: "A missing
due day stays in the denominator", "Show every registered branch". Its analysis keeps it,
about no entity and of no word, so it was linked to no table and registered as no
definition: it reached no question, and the question was answered without it or asked the
person what the document says (2026-12-23: of 30 questions over five businesses, each with
its own documents, 15 were right, and 23 once every statement was given; what an expert's
glossary had over ours was these rules, gathered under the figure they govern).

What such a rule is of was read with the document (core.documents.bearings). What the
question is about is given first (`About.found`: what defines a word the question says, what
its words come nearest to, what is linked to these tables), each with all it is computed with
(`computed_with`), whichever document says it: a handbook says what a cost is and leaves to a
finance note which money is in it (2026-12-24: of 36 questions over six businesses, 6 were
asked back for the part another document states, the handbook having taken all the room). The
rules of everything a document defines come with the first thing taken from it. A rule whose
bearing was not read is given where it stands beside one of those. Then the rest, but what is
known to be about other tables alone. First comes the document most of which is known to be of
the question, to its point or about its tables, as much of it as fits, its rules before its
facts: beside the questions of six businesses the documents they needed were 42% to 100% so,
those of other matters (staff leave, safety on site) at most 15%. One nothing of which is known
to be is given whole or not at all, those about the question's tables before those nothing ties
to any table: what such a one is about is not known, never known to be something else.

What an owner declined (a definition rejected, or kept apart from the figure it names) is no
statement of the project's any more: neither it nor a rule that bears on nothing else is given.
Two documents that define one word each say so of the other (`also_defined_in`): which holds is
a person's to say. And what the code carries out by itself (a currency to show amounts in, the
day a month is counted back from) is carried out of the statements known to be of the question's
tables alone (GivenRule.of_tables): the travel expenses' "in US dollars" is none of the sales'.
"""

import json
from collections import defaultdict
from collections.abc import Collection, Iterable, Iterator, Sequence
from functools import partial
from typing import Any, NamedTuple

from core.documents.evidence import DocumentEvidence, GivenRule
from core.documents.kept_evidence import Said, Sheet
from core.knowledge.document_definitions import (
    DocumentDefinition,
    _compact,
    _variants,
    concept_names,
    said_at,
)
from core.knowledge.model import KnowledgeSnapshot

# The most a question is given of its documents' statements (some six pages of rules), and of
# all that is written to give them (each one's document, what it is of): a page of short
# definitions is written in several times its words.
MOST_CHARACTERS = 12_000
MOST_WRITTEN = 40_000
# How far from a statement found a rule is beside it, in its page's text.
BESIDE = 1_500
# The statements a figure is computed by; a fact is given with its whole document alone, or
# where it was read to bear on what the question is about.
RULE_KINDS = frozenset({"rule", "definition", "metric"})
# Those that say what a word is.
DEFINES = frozenset({"definition", "metric"})
# The most statements one thing found is given with.
MOST_WITH_ONE = 60
# How a rule of everything its document defines is marked.
EVERYTHING_DEFINED = "everything this document defines"
# A document's own reading of a word, as a term of one question (definition_choice).
_OF_DOCUMENT = "document:"


# What owners declined of the documents: (the document's id, the word or the words of the
# definition, as `plain` writes them).
Declined = Collection[tuple[str, str]]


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
        plain(t.term)
        for t in snapshot.terms
        if _is_document(t) and t.source == _OF_DOCUMENT + sheet.document_id
    }
    return tuple(i for i, s in enumerate(sheet.said) if s.term and plain(s.term) in said)


# A statement among those of the documents read together: its document's place, its own in it.
Place = tuple[int, int]


class _Room:
    """What is left of what a question is given: of the statements' own words, and of all that
    is written to give them."""

    def __init__(self) -> None:
        self.words, self.written = MOST_CHARACTERS, MOST_WRITTEN

    def fits(self, sizes: Sequence[tuple[int, int]]) -> bool:
        """Whether statements of these sizes (their words, written) all fit; taken if so."""
        words, written = sum(w for w, _ in sizes), sum(w for _, w in sizes)
        if words > self.words or written > self.written:
            return False
        self.words -= words
        self.written -= written
        return True


def given_rules(
    snapshot: KnowledgeSnapshot,
    tables: Sequence[str],
    about: Sequence[About],
    unplaced: Sequence[Sheet] = (),
    declined: Declined = (),
) -> list[dict[str, str]]:
    """What a question reading `tables` is given: of the documents about them, the first the
    most to the point, and of those nothing places (module docstring)."""
    asked, room = set(tables), _Room()
    sheets = [*(sheet for sheet, _ in about), *unplaced]
    here: list[set[int]] = []
    of_them: list[set[int]] = []
    outs = [_left_out(sheet, declined) for sheet in sheets]
    for n, (sheet, out) in enumerate(zip(sheets, outs, strict=True)):
        # Of a document nothing places, nothing is known to be about other tables.
        places = _places(snapshot, sheet) if n < len(about) else {}
        here.append(
            {i for i, s in enumerate(sheet.said) if i not in out and _here(s, places, asked)}
        )
        of_them.append({i for i in here[n] if _tables_of(sheet.said[i], places) & asked})
    entries = [
        _as_given(sheet, sorted(at), out) for sheet, at, out in zip(sheets, here, outs, strict=True)
    ]

    def size(n: int, i: int) -> tuple[int, int]:
        return len(sheets[n].said[i].text), len(json.dumps(entries[n][i], ensure_ascii=False))

    library = _Library(snapshot, sheets)
    chosen: list[set[int]] = [set() for _ in sheets]
    for n, i in _to_the_point(library, here, [found for _, found in about]):
        if i in here[n] and i not in chosen[n] and room.fits([size(n, i)]):
            chosen[n].add(i)
    # Then the rest, first of the document most of which is known to be of the question: the
    # rules of staff leave take no room a handbook's own are left out for.
    share = [len(chosen[n] | of_them[n]) / max(1, len(here[n])) for n in range(len(sheets))]
    more = [_length(sheets[n], here[n] - chosen[n]) for n in range(len(sheets))]
    for n in sorted(range(len(sheets)), key=lambda n: (-share[n], n >= len(about), more[n])):
        rest = sorted(here[n] - chosen[n], key=partial(_rest_first, sheets[n]))
        if room.fits([size(n, i) for i in rest]):
            chosen[n] = here[n]
        elif share[n]:
            for i in rest:
                if not room.fits([size(n, i)]):
                    break
                chosen[n].add(i)
    again = _defined_again(library, chosen)
    given: list[dict[str, str]] = []
    for n, sheet in enumerate(sheets):
        tied = _of_tables(snapshot, sheet, of_them[n], asked)
        for i in sorted(chosen[n]):
            says = entries[n][i].pop("says")
            if others := again.get((n, i)):
                entries[n][i]["also_defined_in"] = "; ".join(others)
            entries[n][i]["says"] = says
            entries[n][i].of_tables = i in tied
            given.append(entries[n][i])
    return given


def _left_out(sheet: Sheet, declined: Declined) -> set[int]:
    """The places of what an owner declined of this document, by its word or its words, and of
    the rules that bear on nothing else."""
    of = {word for document, word in declined if document == sheet.document_id}
    if not of:
        return set()
    out = {i for i, s in enumerate(sheet.said) if {plain(s.term) or "\n", plain(s.text)} & of}
    things: dict[int, set[int]] = defaultdict(set)
    for thing, rule in sheet.bears:
        things[rule].add(thing)
    return out | {rule for rule, on in things.items() if on <= out and rule not in sheet.every}


def _of_tables(
    snapshot: KnowledgeSnapshot, sheet: Sheet, linked: set[int], asked: set[str]
) -> set[int]:
    """The places of the statements known to be of the tables `asked` (GivenRule.of_tables):
    those `linked` to them, those defining a word whose definition reads one, the rules bearing
    on one of these, and of a document with one, the rules of everything it defines."""
    held: list[DocumentDefinition] = snapshot._document_definitions
    words = {
        plain(d.word)
        for d in held
        if d.document_id == sheet.document_id and d.word.strip() and tables_read(d) & asked
    }
    of = linked | {i for i, s in enumerate(sheet.said) if s.term and plain(s.term) in words}
    of |= {rule for thing, rule in sheet.bears if thing in of}
    return of | set(sheet.every) if of else of


def _defined_again(library: _Library, chosen: Sequence[set[int]]) -> dict[Place, list[str]]:
    """Of the statements given, each saying what a word is that another document given says
    too, in other words: those documents' names."""
    by: dict[str, list[Place]] = defaultdict(list)
    for at, forms in library.forms.items():
        n, i = at
        if i in chosen[n] and library.said(at).kind in DEFINES:
            for form in forms:
                by[form].append(at)
    found: dict[Place, list[str]] = defaultdict(list)
    for at in [at for places in by.values() if len(places) > 1 for at in places]:
        for form in library.forms[at]:
            for other in by[form]:
                name = library.sheets[other[0]].name
                same = _compact(library.said(other).text) == _compact(library.said(at).text)
                if other[0] != at[0] and not same and name not in found[at]:
                    found[at].append(name)
    return found


def computed_with(
    snapshot: KnowledgeSnapshot,
    sheets: Sequence[Sheet],
    places: Iterable[Place],
    names: dict[str, set[str]] | None = None,
) -> list[Place]:
    """`places` and each statement one of them is computed with, the nearest first: what bears
    on it, what defines a word its own words say (its own document's, then the others'), then
    what those are computed with in turn. What bears on everything a document defines
    (Sheet.every) is not among them."""
    return _Library(snapshot, sheets, names).computed_with(places)


class _Library:
    """The documents a question is read with, as one: what each statement is computed with."""

    def __init__(
        self,
        snapshot: KnowledgeSnapshot,
        sheets: Sequence[Sheet],
        names: dict[str, set[str]] | None = None,
    ) -> None:
        self.snapshot, self.sheets = snapshot, sheets
        self.names = concept_names(snapshot) if names is None else names
        self.bears: dict[Place, list[Place]] = defaultdict(list)
        self.forms: dict[Place, set[str]] = {}
        for n, sheet in enumerate(sheets):
            for of, rule in sheet.bears:
                self.bears[n, of].append((n, rule))
            for i, s in enumerate(sheet.said):
                if s.term.strip() and s.kind in RULE_KINDS:
                    written = _variants(snapshot, s.term, self.names)
                    self.forms[n, i] = {_compact(form) for form in written}
        self._named: dict[Place, list[Place]] = {}

    def said(self, at: Place) -> Said:
        return self.sheets[at[0]].said[at[1]]

    def named_by(self, at: Place) -> list[Place]:
        """The statements defining a word the one at `at` says, its own document's first."""
        if at not in self._named:
            n, _ = at
            words = f"{self.said(at).text}\n{self.said(at).quote}"
            squeezed = _compact(words)
            found = [
                other
                for other, written in self.forms.items()
                if other != at
                and any(form in squeezed for form in written)
                and said_at(self.snapshot, self.said(other).term, words, names=self.names)
                is not None
            ]
            self._named[at] = sorted(found, key=lambda other: other[0] != n)
        return self._named[at]

    def computed_with(self, places: Iterable[Place]) -> list[Place]:
        found = list(dict.fromkeys(places))
        held = set(found)
        for at in found:  # what it finds is read in its turn
            if len(found) >= MOST_WITH_ONE:
                break
            for one in dict.fromkeys([*self.bears[at], *self.named_by(at)]):
                if one not in held:
                    held.add(one)
                    found.append(one)
        return found


def _to_the_point(
    library: _Library, here: Sequence[set[int]], found: Sequence[Sequence[int]]
) -> Iterator[Place]:
    """What is given before the rest of any document, the most to the point first: each thing
    found (every document's first, then their second) with what it is computed with, and the
    rules of everything of each document as it is first read from; then the rules of no word
    beside one of those found whose bearing was not read, the nearest first."""
    if not any(found):
        return
    sheets = library.sheets
    of = [
        [i for i in at if i in here[n] and sheets[n].said[i].kind in RULE_KINDS]
        for n, at in enumerate(found)
    ]
    first = [
        (n, at[turn])
        for turn in range(max(map(len, of)))
        for n, at in enumerate(of)
        if turn < len(at)
    ]
    begun: set[int] = set()
    for seed in first:
        with_it = library.computed_with([seed])
        yield from with_it
        for n in dict.fromkeys(n for n, _ in with_it):
            if n not in begun:
                begun.add(n)
                yield from ((n, i) for i in sheets[n].every)
    near = {
        (n, i): min(gaps)
        for n in {n for n, _ in first}
        for i in here[n]
        if sheets[n].said[i].kind == "rule"
        and not sheets[n].said[i].term
        and i not in sheets[n].read
        and i not in of[n]
        and (
            gaps := [
                gap
                for f in of[n]
                if (gap := _gap(sheets[n].said[i], sheets[n].said[f])) is not None
            ]
        )
    }
    yield from sorted(near, key=lambda at: (near[at], at))


def _rest_first(sheet: Sheet, at: int) -> tuple[int, int]:
    """The order a document is given in where not all of it fits: what defines and rules,
    then the rules read to bear on nothing it defines, then its facts, each as it says them."""
    said = sheet.said[at]
    if said.kind not in RULE_KINDS:
        return 2, at
    idle = at in sheet.read and at not in sheet.every and not any(r == at for _, r in sheet.bears)
    return int(idle and not said.term), at


def _gap(one: Said, other: Said) -> int | None:
    """How far apart two statements stand in their page's text; None for two that are not
    beside each other."""
    apart = abs(one.start - other.start)
    return apart if one.segment == other.segment and apart <= BESIDE else None


def _tables_of(said: Said, places: dict[str, set[str]]) -> set[str]:
    return set().union(*(places.get(node, set()) for node in said.about))


def _here(said: Said, places: dict[str, set[str]], asked: set[str]) -> bool:
    """A statement but for one of other tables alone."""
    of = _tables_of(said, places)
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


def _as_given(sheet: Sheet, places: Sequence[int], out: set[int]) -> dict[int, GivenRule]:
    """The statements at `places` as the writers read them, each by its place, a rule with
    what it bears on: the document's own names for them, or everything it defines. One whose
    figure is left out for want of room is still that figure's (with nothing said of it, it
    was one that "may be of any"); what an owner declined (`out`) is named by none."""
    kept, every = set(places), set(sheet.every)
    bears: dict[int, list[str]] = defaultdict(list)
    for of, rule in sheet.bears:
        if rule in kept and of not in out and sheet.said[of].term not in bears[rule]:
            bears[rule].append(sheet.said[of].term)
    given = {}
    for i in places:
        said = sheet.said[i]
        of_it = said.term or " / ".join(
            n for node in said.about for n in sheet.names.get(node, ())[:1]
        )
        on = EVERYTHING_DEFINED if i in every else "; ".join(bears[i])
        given[i] = GivenRule(
            {
                "document": sheet.name,
                "kind": said.kind,
                **({"about": of_it} if of_it else {}),
                **({"bears_on": on} if on else {}),
                "says": said.text,
            }
        )
    return given


def _is_document(term: Any) -> bool:
    return term.source.startswith(_OF_DOCUMENT) and term.document_definition is None


def plain(word: str) -> str:
    """Words as one is told from another here: however they are spaced, in any case."""
    return " ".join(word.split()).casefold()
