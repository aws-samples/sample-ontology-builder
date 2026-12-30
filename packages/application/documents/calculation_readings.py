"""Optional document-time calculations. Only a complete reading enters the definition.

Each is read with the rules of its document that bear on it (application/documents/
statement_bearings.py, read first: document_pipeline), with those of another document that bear
on a definition its words name, or on that document's own definition of its word, or that say
its word themselves, and with the names the documents give the catalog's codes. A word its document
has another name for is meant by either (core/documents/other_names.py). A document whose
rules were not read is read by its definitions' own words. One that needs the rules of another
document still to be read waits for them: it is read once they are (document_pipeline._calculate).
Where another document defines the word and was read to nothing held, or to another figure, that
is kept with the calculation, which is not used while the other says the word. One made of such a
word waits for what each of them was read to: read to one thing they are one definition of it,
and else nobody knows which is meant (definition_meaning.one_of_documents). One that takes a
word of its for something else than that was read to is open (document_calculation.
takes_otherwise): an average compared, or classed, is no condition of a row, and what counts by
the last of a thing's rows is not counted of them all.

A definition whose sentence says its rows whole is read too where a rule of its document said
elsewhere changes what is counted of them (definition_rules.words_changed): "a long call: over 12
hours" was counted with the calls called off, which a page on count for nothing (2026-12-27: of
78 such in eight businesses, 76 had a rule on them). What is read of all of it decides then, and
not what its sentence says alone (definition_meaning.short_of_rules).

What a document says of one word in several statements is read as one definition, each of them
answered for (core.knowledge.document_definitions.together), and every one of them keeps what was
read: it has one id, and stands while the document says of the word what it said then.

Where all that a reading asks is which of several relations is meant, and the knowledge does not
say whether they take each row to one row, the rows are read by them (_Relations), as the
analysis reads those it compares: with the source's own access, stopped at what one measuring
query of a document may scan, the columns the tables are joined by alone. What is found is kept
with the calculation, and serves the next one that asks between the same.

A rule that leaves rows out of every figure ("the two machines of the workshop are in none") and
does not say by what they are told holds back every definition it rules. It is read by itself for
which rows those are (application/documents/statement_uncounted.py), once these are; and where the
data has such rows, each definition left open that it rules is read once more with them
(`tell_rows`), on the next round.

What a reading leaves open is looked for once in what else the documents say (application/
documents/open_questions.py), after all of this document's are read. Where every question of a
definition is answered it is read once more with the statements that do, and is held as any
other is. A statement that defines the word asked about is given as that definition, and only
where that was read to something itself: what is made of it here has to be just that
(document_calculation.takes_as_held), not the same words computed over again. So is what defines
a word that a question is named by, where nothing answers that.

What was held is not read again while it would be read from just what it was (CalculatedFrom): its
words, its rules and what the catalog says, but for the columns it does not read. A further
document says something of one of those, and every definition of a project was read again for it,
one turn of seven, each a chance to lose what was held (18 databases, 2026-12-29). Read again with
more rules, by a reading that holds nothing and finds nothing in them, what was held stands
(query/read_again.nothing_in): those a further document brings, and those the first reading of it
was found to need itself.

Another release holds them to other checks, and tells whether those hold what is held by what the
readings of it wrote, which is kept with what they were read from (application/documents/
kept_answers): no model is asked again, and what they do not hold is read as if it never was
(`by_now`).

What the documents say of rows written twice is read before (application/documents/
statement_repeats.py). Where the rows are alike in all they say, code counts each such thing once
wherever a question counts them, and a definition is read without it (query/repeated_rows.
left_to_code): which of two is taken its words seldom tell by a column, and it asked its owner so
for ever. It is kept with the calculation that it counts on that (ReadCalculation.leans_on)."""

import json
import logging
import math
import time
from collections import defaultdict
from collections.abc import Callable, Collection, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import cache, cached_property, partial
from threading import Lock
from typing import Any, Literal, NamedTuple, TypeGuard

from application.artifacts import ArtifactNotFound
from application.documents.document_store import (
    DocumentRepository,
    JsonFiles,
    document_prefix,
)
from application.documents.in_time import in_time
from application.documents.kept_answers import WrittenBy, keep_answers, still_holds
from application.documents.open_questions import Answer, Found, OpenQuestions, asked_on
from application.documents.passages import Passages
from application.documents.source_knowledge import Blocked, blocked_keys
from application.documents.statement_bearings import load_bearings, sections_of
from application.documents.statement_repeats import load_repeats
from application.documents.statement_uncounted import load_uncounted
from application.knowledge.document_definitions import (
    MEASURE_SCAN_BYTES,
    as_written,
    computed,
    counted,
    figured,
    listed,
    pending,
    set_aside,
)
from application.knowledge.expansion_store import ExpansionRepository
from core.analysis.athena import QueryResult
from core.documents.asked_before import RuleTold
from core.documents.bearings import BEARING, DocumentBearings, parts_of
from core.documents.definition_rules import (
    LimitSaid,
    Rule,
    always_so,
    changing,
    in_their_paragraphs,
    of_days,
    of_its_rows,
    of_steps,
    rule_of,
    rules_limiting,
    rules_of_rows,
    rules_on,
    rules_saying,
    rulings,
    scales,
    under_headings,
    words_changed,
)
from core.documents.given_rules import plain
from core.documents.model import Document, DocumentAnalysis
from core.documents.open_answers import Pool, Question, Said
from core.documents.other_names import other_names
from core.knowledge.codes_told import (
    Place,
    named_by_others,
    names_told,
    places_read,
    places_told,
)
from core.knowledge.columns_told import ColumnSaid, as_told, columns_named, columns_told
from core.knowledge.date_parts import own_places
from core.knowledge.document_definitions import (
    OF_ANOTHER,
    QUOTED,
    CalculatedFrom,
    CalculationLack,
    DocumentDefinition,
    ReadCalculation,
    RuleLeft,
    one_passage,
    read_by,
    together,
)
from core.knowledge.figures_named import built_on
from core.knowledge.model import STORED, KnowledgeSnapshot, SameRows
from core.knowledge.proposal_identity import fingerprint
from core.knowledge.same_rows import SETTLED, read_ways
from core.prompts import text
from core.query import asked_relations
from core.query import document_calculation as dc
from core.query.definition_choice import definitions_said
from core.query.definition_meaning import one_of_documents, tells_rows
from core.query.document_held import minted
from core.query.document_names import letters
from core.query.names_said import said_alone
from core.query.plan.same_rows import Chain
from core.query.read_again import held_before, may_say_more, nothing_in, standing
from core.query.repeated_rows import Upheld, leans_on, left_to_code
from core.web.structured import CODE_TIERS

log = logging.getLogger(__name__)

# The calculations of one document read at once, each its own two model calls: one after
# another, a document of 85 took longer than the fifteen minutes its publish has.
READ_AT_ONCE = 4
# How long a document's are read for, less where the invocation has less left. One not begun
# by then keeps its words and is read at the document's next registration, those read kept: a
# throttled model never costs the publish.
READ_FOR_S = 420.0
# What is kept of the invocation for the registration, which writes the definitions once they
# are read, and what follows it: a reading not back by then is let go.
REGISTER_RESERVE_S = 120.0
# What a reading mostly takes: with less than this before it would be let go, none is begun.
READING_S = 60.0
# The documents whose own definitions one is read with the rules of, and the rules it answers
# for: more of either is not read right, and the definition keeps its words. Of more rules, those
# another document has of another word alone are left aside first (Rule.about).
MOST_TOLD = 12
MOST_RULES = 120
# How often one is read, each time with the rules of the codes the last reading was found to
# read: the first is given those of what its words were read to.
MOST_ROUNDS = 3
# Why a word is not held whose own statements say one thing two ways (document_calculation).
APART = "statements_apart"


def _together(
    stated: list[DocumentDefinition], analysis: DocumentAnalysis | None
) -> DocumentDefinition:
    """The statements of one word as one definition, those of one passage as they stand in it,
    and those of one place in it in one order, however they come."""
    at = {
        s.evidence.quote[:QUOTED]: s.evidence.start
        for s in (analysis.statements if analysis is not None else [])
    }

    def stands(d: DocumentDefinition) -> tuple[Any, ...]:
        return min((at.get(q, 0) for q in d.quotes), default=0), *as_written(d)

    return together(sorted(stated, key=stands))


def _questions(read: ReadCalculation) -> list[CalculationLack]:
    """Of what a reading leaves open, what its owner is asked: not what no calculation can hold as
    it was written, which is nobody's to answer."""
    return [lack for lack in read.lacks if lack.asks.strip()]


def _answered(found: Sequence[Answer], document: str) -> list[str]:
    """What answered each question of a definition of `document`, as it is kept for whoever
    reviews the calculation."""
    return [
        f"{question.name}: {quote}" + (f" ({said.of})" if said.document_id != document else "")
        for question, picked in found
        for said, quote in picked
    ]


def _as_told(
    snapshot: KnowledgeSnapshot, others: list[DocumentDefinition]
) -> tuple[KnowledgeSnapshot, dict[tuple[str, str], list[ColumnSaid]]]:
    """The knowledge with the names that definitions give its codes, and what they say of each
    column by its name."""
    of_columns = columns_told(snapshot, others)
    return as_told(snapshot, others, of_columns), of_columns


# (the source's id, the SQL, the most it may scan): its result.
type Measure = Callable[[str, str, int], QueryResult]


@dataclass
class _Relations:
    """Whether the relations a question is between take every row to one row, each question
    read once: as another definition's was, or by a query of its own."""

    snapshot: KnowledgeSnapshot
    measure: Measure
    remaining_s: Callable[[], float]
    # What was read for the questions of the project's definitions.
    known: list[SameRows]
    # Of each question read here, by its ways: the fact, and whether another day's read would
    # say no more.
    _read: dict[tuple[tuple[str, ...], ...], tuple[SameRows | None, bool]] = field(
        default_factory=dict, init=False
    )
    _one_at_once: Lock = field(default_factory=Lock, init=False)

    def __call__(self, unread: list[str], chains: Sequence[Chain]) -> SameRows | None:
        """The fact of them all, None where the question stands. Into `unread`, the table whose
        rows were not read for want of time or of an answer: another day's read may tell."""
        if (fact := asked_relations.one_of(self.snapshot, self.known, chains)) is not None:
            return fact
        ways = tuple(sorted(tuple(join.id for join in chain) for chain in chains))
        with self._one_at_once:
            if ways not in self._read:
                self._read[ways] = self._by_rows(chains)
            fact, answered = self._read[ways]
        if not answered:
            unread.append(chains[0][0].child_table)
        return fact

    def _by_rows(self, chains: Sequence[Chain]) -> tuple[SameRows | None, bool]:
        source = self.snapshot.table(chains[0][0].child_table).source_id

        def within(cap: int) -> Callable[[str], QueryResult]:
            return lambda sql: self.measure(source, sql, cap)

        try:
            fact, read = read_ways(
                self.snapshot,
                chains,
                within,
                MEASURE_SCAN_BYTES,
                time_left=lambda: self.remaining_s() - REGISTER_RESERVE_S,
            )
        except Exception as error:
            # The source gone, or its engine: the definition is read all the same, and asks.
            log.warning("document.relations_unread error=%s", type(error).__name__)
            return None, False
        log.info("document.relations_read %s", read.model_dump_json())
        return fact, read.outcome in SETTLED


@dataclass
class _Asked:
    """A definition to be read, with those its words name, those it is held among, those that
    say what its codes are (the document and the word of each), the tables whose rows it was
    read to be of, the limits a reading of it took from its rules, what answers what a reading
    of it left open (the statements given as rules, and by what each statement is given by, the
    question), and where what is read of it is kept."""

    d: DocumentDefinition
    named: list[DocumentDefinition]
    related: list[DocumentDefinition]
    coded: frozenset[tuple[str, str]]
    rows: frozenset[str] = frozenset()
    limits: frozenset[LimitSaid] = frozenset()
    picked: tuple[Said, ...] = ()
    answers: dict[str, str] = field(default_factory=dict)
    # Whether it is read with which rows its rules leave out, where those were read to that; and
    # what it had asked before that and asks on, though that reading of it does not.
    told: bool = False
    still: list[CalculationLack] = field(default_factory=list)
    key: str = ""
    # What it was held to with fewer rules, and with which: of the codes, rows and limits of that
    # reading more are ruled.
    stood: tuple[ReadCalculation, _Ruled] | None = None


def _rows_of(*read: Any) -> frozenset[str]:
    """The tables whose rows readings, as stored, are of."""
    return frozenset(at[0] for at in places_read([*read]) if len(at) == 1)


def _digest(rule: Rule) -> str:
    """A rule as it is given, for telling whether it was given before."""
    return fingerprint([*rule])[:16]


class _Ruled(NamedTuple):
    """The rules a definition is read with, the other documents that say each of them, what they
    were looked for by (ReadCalculation), and those on rows written twice that code holds, with
    what of these rules and of its words says them."""

    rules: list[Rule]
    said_by: list[list[str]]
    looked_for: dict[str, Any]
    once: Sequence[Upheld] = ()
    kept: dc.KeptByCode = dc.NONE_KEPT

    @property
    def given(self) -> list[Any]:
        """What the model is given besides where code holds some of them, or their rows are told."""
        rows = [self.kept.rows] if self.kept.rows else []
        return [*([self.kept[:2]] if self.once else []), *rows, *dc.kept_told(self.kept)]


@dataclass
class _There:
    """The project's documents one of them (`own`) may be read with: those its people are shown
    (CalculationReader.documents), analyzed, their claims not withheld. Listed once, for all the
    definitions of that one, and only where some are to be read; itself is looked up alone."""

    documents: DocumentRepository
    records: ExpansionRepository
    project: str
    own: str

    @cached_property
    def all(self) -> dict[str, Document]:
        blocked = Blocked(blocked_keys(self.records, self.project))
        analyzed = [d for d in self.documents.list(self.project) if d.status == "analyzed"]
        return {d.id: d for d in analyzed if not blocked.blocked(d)}

    def get(self, project_id: str, document_id: str) -> Document | None:
        """As the store of them gives one (application/documents/passages)."""
        if document_id == self.own:
            return self.documents.get(project_id, document_id)
        return self.all.get(document_id)


@dataclass
class CalculationReader:
    files: JsonFiles
    # As the project's people see them (collection_store.VisibleDocuments): a page that an import
    # replaced or left out is stored still, and rules of nothing any more.
    documents: DocumentRepository
    model: str
    client: Callable[[], Any]
    # The seconds left of the invocation.
    remaining_s: Callable[[], float] = lambda: math.inf
    # Reads the tables' source, as the document's definitions are measured on it (document_
    # definitions.Comparer). None: a question of which relation is meant is asked as it stands.
    measure: Measure | None = None
    # Of the last document read, how many the time was too short for, and whether one is made of
    # a word another document defines too, not known to be one thing.
    left: int = field(default=0, init=False)
    apart: bool = field(default=False, init=False)

    def _among(
        self,
        snapshot: KnowledgeSnapshot,
        definitions: list[DocumentDefinition],
        records: ExpansionRepository,
        there: _There,
    ) -> tuple[list[DocumentDefinition], list[DocumentDefinition], list[DocumentDefinition]]:
        """The project's definitions as a question is given them; those of `definitions`, of one
        document, that it is given; and all that one of these is read among."""
        project, document = snapshot.project_id, definitions[0].document_id
        own = f"document:{document}"
        undecided = pending(records, project, usable=lambda _project, _asked: there.all)
        others = [
            d for d in undecided if d.document_id != document and not d.metrics and not d.terms
        ]
        # What a question reads of this document's words: a statement someone decided
        # against is none of them, one adopted is.
        decided = set_aside(records, project, document, undecided)
        adopted = {
            (term.term, d.get("meaning"))
            for term in snapshot.terms
            if (d := term.document_definition) and term.source == own
        }
        stands = [d for d in definitions if (d.word, d.meaning) not in decided - adopted]
        # An earlier version of this document cannot support its replacement.
        for term in snapshot.terms:
            if not term.document_definition:
                continue
            try:
                d = DocumentDefinition.model_validate(term.document_definition)
            except ValueError:
                continue
            if (
                d.document_id != document
                and term.source == f"document:{d.document_id}"
                and d.word == term.term
                and d.meaning == term.meaning
                and d.document_id in there.all
            ):
                others.append(d)
        others.extend(stands)
        # In the order a question is given them, whichever document is read and however its
        # definitions are handed over: the catalog names its codes in that order, and by that
        # text what was read of each is found. Named in another, every calculation of a project
        # was read again at each step of a registration, and a later reading could lose what
        # an earlier one held (2026-12-27).
        others.sort(key=as_written)
        return undecided, stands, others

    def _by(self) -> str:
        """What a calculation is read by: the checks, the model, and what that is told to do."""
        told = text("knowledge/calculation/system"), dc.tool_spec()
        return fingerprint([dc.CHECKS, self.model, *told])

    def _written_by(self) -> WrittenBy:
        told = [fingerprint(x) for x in (text("knowledge/calculation/system"), dc.tool_spec())]
        return WrittenBy(model=self.model, prompt=told[0], form=told[1], checks=dc.CHECKS)

    def by_now(
        self,
        snapshot: KnowledgeSnapshot,
        definitions: list[DocumentDefinition],
        records: ExpansionRepository,
    ) -> list[DocumentDefinition]:
        """`definitions`, all of one document, each calculation that another release read as one
        that this one holds, where the checks of now hold what its readings wrote (kept_answers):
        no model is asked. One they do not hold stays as it was, which is held to nothing now."""
        by = self._by()

        def of_another(read: ReadCalculation | None) -> TypeGuard[ReadCalculation]:
            if read is None or read.held is None or not read.readings:
                return False
            return read.checks != dc.CHECKS or (
                read.made_from is not None and read.made_from.by != by
            )

        if not any(of_another(d.calculation) for d in definitions):
            return definitions
        document = definitions[0].document_id
        there = _There(self.documents, records, snapshot.project_id, document)
        _, _, others = self._among(snapshot, definitions, records, there)
        known, _ = _as_told(snapshot, others)
        facts = asked_relations.read_for(snapshot, [*others, *definitions])
        read_rows = partial(asked_relations.one_of, snapshot, facts)
        holds: dict[str, bool] = {}

        def held(read: ReadCalculation) -> bool:
            if read.readings not in holds:
                holds[read.readings] = False
                if self.remaining_s() > REGISTER_RESERVE_S:
                    try:
                        found = still_holds(self.files, known, document, read, read_rows)
                        holds[read.readings] = found
                    except Exception as error:  # what was kept is gone, or of no known form
                        log.warning("document.answers_unread error=%s", type(error).__name__)
            return holds[read.readings]

        def of_now(d: DocumentDefinition) -> DocumentDefinition:
            read = d.calculation
            if not of_another(read) or not held(read):
                return d
            made = read.made_from and read.made_from.model_copy(update={"by": by})
            now = read.model_copy(update={"checks": dc.CHECKS, "made_from": made})
            return d.model_copy(update={"calculation": now})

        found = [of_now(d) for d in definitions]
        log.info("document.answers_held of=%d held=%d", len(holds), sum(holds.values()))
        return found

    def __call__(
        self,
        snapshot: KnowledgeSnapshot,
        definitions: list[DocumentDefinition],
        records: ExpansionRepository,
    ) -> list[DocumentDefinition]:
        """Keep original order and candidate identity. No question-time model calls."""
        self.left, self.apart = 0, False
        if not definitions or not snapshot.tables:
            return definitions
        definitions = self.by_now(snapshot, definitions, records)
        project = snapshot.project_id
        document = definitions[0].document_id
        own = f"document:{document}"
        there = _There(self.documents, records, project, document)
        # What a definition says is computed may be told in its passage alone.
        passages = Passages(self.files, there, project)
        passages.place(definitions)
        if not any(computed(d) or d.structure for d in definitions):
            return definitions
        if document not in there.all:
            return definitions

        undecided, stands, others = self._among(snapshot, definitions, records, there)
        # Read as rows by the name of a figure another definition makes: a question is given
        # its words alone (still_held), and what those compute is read as of any other's.
        known_of = [*(d for d in undecided if d.document_id != document), *stands]
        aside = {id(known_of[i]) for i in built_on(snapshot, known_of)}
        analysed = passages.analysis

        @cache
        def stated(document_id: str) -> tuple[DocumentAnalysis, DocumentBearings | None] | None:
            """What a document states and what its rules bear on (nothing, of one with no rule
            to ask of, or read by code); None while that is still to be read."""
            if (analysis := analysed(document_id)) is None:
                return None
            bearings = load_bearings(self.files, project, document_id, analysis.version)
            if bearings is None and parts_of(analysis.statements):
                its = there.get(project, document_id)
                if its is None or its.source is None or its.source.reading not in CODE_TIERS:
                    return None
            return analysis, bearings

        ours = stated(document)
        changed = words_changed(ours[0].statements, ours[1]) if ours and ours[1] else set()
        called = other_names(ours[0].statements if ours else [])
        turned_down = {plain(d.word) for d in definitions} - {plain(d.word) for d in stands}

        def also_called(word: str) -> list[str]:
            """What this document calls a word by besides. A name whose every definition here
            someone turned down says nothing of it."""
            return [name for name in called(word) if plain(name) not in turned_down]

        def says_less(d: DocumentDefinition) -> bool:
            """Whether a sentence says its rows whole, but for a rule said elsewhere that
            changes what is counted of them."""
            by_any_name = {plain(word) for word in (d.word, *also_called(d.word))}
            return not changed.isdisjoint(by_any_name) and tells_rows(snapshot, d)

        def is_read(d: DocumentDefinition) -> bool:
            return computed(d) or id(d) in aside or says_less(d)

        if not any(map(is_read, stands)):
            return definitions
        # What the other documents say, whatever was decided of it: one whose definition of a
        # word was turned down rules of that word what it did.
        beside = [
            d
            for d in listed(records, project)
            if d.document_id != document and d.document_id in there.all
        ]
        beside.sort(key=as_written)  # their rows are kept by ids, which are drawn
        # Which of all their words a text says: read once for every definition.
        words_said = definitions_said(snapshot, [o.word for o in others])
        # The catalog's codes by the names the documents give them, this one's now among them,
        # and its columns each with what they say of it by its name.
        (known, of_columns), of_column = _as_told(snapshot, others), columns_named(snapshot)
        every_line = sorted(of_columns.items())

        def named_by(
            d: DocumentDefinition, related: list[DocumentDefinition], also: Sequence[str] = ()
        ) -> list[DocumentDefinition]:
            """The definitions its passage names (and `also`), and those theirs name in turn."""
            while passages.place(found := dc.named_in(snapshot, d, related, words_said, also)):
                pass
            return found

        @cache
        def sections(document_id: str) -> Mapping[int, str]:
            """What each segment of a document stands under."""
            analysis = analysed(document_id)
            return sections_of(self.files, analysis) if analysis is not None else {}

        @cache
        def ruling() -> dict[str, list[str]]:
            """What the rules of each other document say."""
            found = {at: analysed(at) for at in there.all if at != document}
            return {at: rulings(a.statements) for at, a in found.items() if a is not None}

        @cache
        def defines(document_id: str) -> Callable[[str], list[str]]:
            """Which of the words a document's statements are of a text says."""
            analysis = analysed(document_id)
            of = [s.term for s in analysis.statements] if analysis is not None else []
            return definitions_said(snapshot, of)

        @cache
        def telling() -> dict[Place, set[tuple[str, str]]]:
            """By each code, or table of rows, the definitions that say what it is: the
            document and the word of each, whatever was decided of it."""
            found: dict[Place, set[tuple[str, str]]] = defaultdict(set)
            for o in [*definitions, *others, *beside]:
                for place in places_told(o):
                    found[place].add((o.document_id, o.word))
            return found

        @cache
        def listing() -> set[str]:
            """The words that say what a code is, not a table's rows alone: a thing's name is
            said in passing everywhere."""
            return {word for at, those in telling().items() if len(at) > 1 for _, word in those}

        @cache
        def tables_read(document_id: str) -> dict[str, set[str]]:
            """By each word a document defines, the tables whose rows it was first read of."""
            found: dict[str, set[str]] = defaultdict(set)
            for o in [*definitions, *others, *beside]:
                if o.document_id == document_id:
                    found[plain(o.word)] |= _rows_of(o.structure, o.partial)
            return found

        def telling_of(*read: Any) -> frozenset[tuple[str, str]]:
            """The definitions that say what a reading, as stored, tells its rows apart by."""
            return frozenset(of for at in {*places_read([*read])} for of in telling().get(at, ()))

        @cache
        def rows_once() -> dict[str, list[tuple[Upheld, set[str]]]]:
            """What each document says of rows written twice that code holds, with what its
            statements that say it are as rules."""
            said, statements = [], {}
            for at, its in there.all.items():
                if (analysis := analysed(at)) is None:
                    continue
                read = load_repeats(self.files, project, at, analysis.version)
                for x in read.kept if read is not None else ():
                    said.append(Upheld(document_id=at, document=its.name, repeats=x))
                    those = [s for s in analysis.statements if s.id in x.statements]
                    statements[said[-1].id] = {rule_of(s).says for s in those}
            found: dict[str, list[tuple[Upheld, set[str]]]] = defaultdict(list)
            for x in left_to_code(snapshot, said):
                found[x.document_id].append((x, statements[x.id]))
            return found

        def ruled(
            d: DocumentDefinition,
            named: list[DocumentDefinition],
            related: list[DocumentDefinition],
            coded: frozenset[tuple[str, str]],
            rows: frozenset[str],
            limits: frozenset[LimitSaid],
        ) -> _Ruled | ReadCalculation | None:
            """The rules a definition is read with, its own document's first, and what they
            were looked for by (ReadCalculation: the analysis of each document, the words its
            own word holds, those that say its codes: `coded`); none while its own document's
            are not read. With them those of these documents that say how rows of its tables
            (`rows`) that repeat are counted, and that write one of `limits`. None: another
            document's, which may change it, are still to be read. A reading of none: more
            documents may change it, or more rules bear on it, than are read right for one
            definition."""
            if stated(document) is None:
                return _Ruled([], [], {})
            built_on = [o.word for o in named]
            itself = {p.word for p in d.parts}
            # "Fleet load" is a load: what is ruled of Load is ruled of it, its words naming
            # it or not ("worked out the same way"). What is said of a word by its other name is
            # said of it (other_names), that definition read beside this one or not.
            names = also_called(d.word)
            in_it = dict.fromkeys([*words_said(d.word), *names])
            of_words = [w for w in in_it if w not in itself and w not in built_on]
            itself.update(names)
            built_on += of_words
            of = [document, *(p.document_id for o in named for p in o.parts)]
            of += [o.document_id for o in dc.told_by(snapshot, d, built_on, [*related, *beside])]
            of += [at for at, _ in sorted(coded)]
            if (many := len(set(of))) > MOST_TOLD:
                return ReadCalculation(why="rules_many", detail=[f"{many} documents"])
            # Nor do its words say what lists its codes: that is looked for by its name as well.
            lines = sorted({word for _, word in coded} & listing())
            says = definitions_said(snapshot, [d.word, *built_on, *lines])
            # One that defines none of them may rule of them all the same: a memo that says
            # from which day a handbook's figure is counted otherwise. What a thing is called
            # is said in passing everywhere: of those, of the words that count alone.
            counting = [d.word, *of_words, *(o.word for o in named if counted(o)), *lines]
            says_these = definitions_said(snapshot, counting)
            beyond = [at for at, each in ruling().items() if any(map(says_these, each))]
            of = [*dict.fromkeys(of)]
            beyond = [at for at in beyond if at not in of]
            said = [dc.own_words(o) for o in [d, *named]]
            # What the analysis says of one read in its passage is no rule beside it.
            said += [p.meaning for o in [d, *named] for p in o.parts if p._passage]
            rules: list[Rule] = []
            said_by: list[list[str]] = []
            its_own: set[str] = set()
            read_in: dict[str, int] = {}
            files: dict[str, str] = {}
            of_codes: set[str] = set()
            for at in [*of, *beyond]:
                if (held := stated(at)) is None:
                    return None
                analysis, bearings = held
                words = [p.word for o in [d, *named] for p in o.parts if p.document_id == at]
                words += of_words
                d_is_of = {p.word for p in d.parts if p.document_id == at}
                # What another document rules of its own definition of a word is ruled of that
                # word here: such a rule hangs on that definition, and seldom says it again.
                also = () if at == document else (*itself, *built_on)
                under = sections(at)
                found = (
                    []
                    if bearings is None
                    else rules_on(analysis.statements, bearings, words, said, also, under, d_is_of)
                )
                # What is ruled of the rows its codes are of, no word of its own saying so.
                its_codes = [word for by, word in sorted(coded) if by == at]
                if bearings is not None and its_codes:
                    coded_too = (*also, *its_codes)
                    more = rules_on(
                        analysis.statements, bearings, words, said, coded_too, under, d_is_of
                    )
                    if more != found:
                        found = more
                        of_codes.update(its_codes)
                # Of one that defines more than its rules are asked of, those of its words.
                if at != document or bearings is None:
                    mine = [*itself, *built_on, *defines(at)("\n".join(said))]
                    placed = {r.says for r in found}
                    these = says_these if at in beyond else says
                    more = rules_saying(
                        analysis.statements, these, said, bearings, mine, defines(at)
                    )
                    found += [r for r in more if r.says not in placed]
                also_these = rules_limiting(analysis.statements, limits, said) if limits else []
                if rows and bearings is not None:
                    read_of = tables_read(at)
                    of_rows = rules_of_rows(
                        analysis.statements, bearings, read_of, rows, defines(at), said
                    )
                    # One said to be of other words alone is of these rows as of theirs.
                    theirs = {r.says for r in of_rows}
                    found = [r for r in found if not (r.about and r.says in theirs)]
                    also_these += of_rows
                placed = {r.says for r in found}
                found += [r for r in dict.fromkeys(also_these) if r.says not in placed]
                if bearings is not None:
                    of_it = of_its_rows(analysis.statements, bearings, itself)
                    steps = of_steps(analysis.statements, bearings)
                    always = always_so(analysis.statements, bearings, itself)
                    found = [
                        r._replace(
                            counts=r.says in of_it, steps=r.says in steps, always=r.says in always
                        )
                        for r in found
                    ]
                its = there.get(project, at)
                if at == document:
                    found = under_headings(found, analysis.statements, under)
                    found = in_their_paragraphs(
                        found, analysis.statements, partial(passages.before, at)
                    )
                    its_own = {r.words() for r in found}
                else:
                    found = [r._replace(of=its.name if its else at) for r in found]
                for rule in dict.fromkeys(found):
                    if rule not in rules:
                        rules.append(rule)
                        said_by.append([])
                    # One its own document says too, in the same words, is taken from no other.
                    if rule.words() not in its_own:
                        said_by[rules.index(rule)].append(at)
                read_in[at] = analysis.version
                files[at] = its.sha256 if its else ""
            if len(rules) > MOST_RULES:
                # What another document rules of another word alone computes nothing of this one: it
                # may only tell which column holds what both name. It is the first to be left aside.
                its_word = [n for n, rule in enumerate(rules) if not rule.about]
                rules, said_by = [rules[n] for n in its_word], [said_by[n] for n in its_word]
            if len(rules) > MOST_RULES:
                return ReadCalculation(why="rules_many", detail=[f"{len(rules)} rules"])
            by = {"of_words": of_words, "of_codes": sorted(of_codes)}
            return _Ruled(rules, said_by, {"rules_of": read_in, "rules_in": files, **by})

        def carried_from(its: _Ruled, read: ReadCalculation) -> dict[str, None]:
            """The other documents whose rules a calculation carries out; each that rules of it,
            where it was read before that was kept."""
            of = its.said_by
            each = of if read.carried is None else [of[n - 1] for n in read.carried]
            return dict.fromkeys(at for those in each for at in those)

        def columns_elsewhere(held: Any) -> set[str]:
            """The other documents that say of a column a calculation reads, by its name
            (columns_told), what this one does not say itself: that a value of it means
            nobody measured, where this one says only what the column is."""
            found: set[str] = set()
            read = ((table, column) for table, column, _ in read_by(held) if column)
            for at in own_places(snapshot, read):
                lines = of_columns.get(at, ())
                own_words = {said.says for said in lines if said.document_id == document}
                found |= {said.document_id for said in lines if said.says not in own_words}
            return found

        def with_those(looked_for: dict[str, Any], documents: Collection[str]) -> dict[str, Any]:
            """What a definition was read with, `documents` among them as they are now."""
            if "rules_of" not in looked_for:
                return looked_for
            read_in, files = dict(looked_for["rules_of"]), dict(looked_for["rules_in"])
            for at in sorted(documents):
                if at not in read_in and (analysis := analysed(at)) is not None:
                    its = there.get(project, at)
                    read_in[at], files[at] = analysis.version, its.sha256 if its else ""
            return {**looked_for, "rules_of": read_in, "rules_in": files}

        def with_tellers(looked_for: dict[str, Any], *held: Any) -> dict[str, Any]:
            """Those that say what the columns of a calculation are among them: one that says
            another thing of a column now is as one that rules otherwise now."""
            return with_those(looked_for, {at for each in held for at in columns_elsewhere(each)})

        @cache
        def naming() -> tuple[dict[Place, dict[str, set[str]]], set[str]]:
            """What each document calls each code, and all of those names."""
            told = names_told(snapshot, [*definitions, *others, *beside])
            return told, set().union(*(those for by in told.values() for those in by.values()))

        def made_of(one: _Asked, read: ReadCalculation) -> str:
            """The words a calculation is made of: the definition's, those of each it names, and
            the rules it carries out."""
            words = [w for o in (one.d, *one.named) for w in (o.word, dc.own_words(o))]
            rules = enumerate(with_rules[id(one.d)].rules, 1)
            words += [r.words() for n, r in rules if read.carried is None or n in read.carried]
            return "\n".join(words)

        def named_elsewhere(one: _Asked, read: ReadCalculation) -> set[str]:
            """The other documents that say what a code of a calculation is, where this one does not
            (named_by_others) nor the catalog of its column's (with_document_labels); and those that
            say of a column of it what this one does not."""
            found = columns_elsewhere(read.held)
            told, every = naming()
            codes = {at for at in places_read(read.held) if at in told}
            if codes := {at for at in codes if at[:2] not in labelled_itself()}:
                words = made_of(one, read)
                said = said_alone(every, words)
                for at in codes:
                    found |= named_by_others(told[at], document, at[-1], words, said)
            return found

        def defined_elsewhere(named: list[DocumentDefinition]) -> set[str]:
            """The other documents that say what a word it is made of means, where this one does
            not: of a word several of them say alike (each_as_one), each."""
            each = ({p.document_id for p in o.parts} for o in named)
            return {at for of in each if document not in of for at in of}

        @cache
        def left_in(document_id: str) -> tuple[set[str], set[str]]:
            """What the rules of a document say that make a number another whatever is asked, and
            what those do that say which day a row is of."""
            if (held := stated(document_id)) is None or held[1] is None:
                return set(), set()
            page, bearings = held[0].statements, held[1]
            return changing(page, bearings), of_days(page, bearings)

        def rules_told(its: _Ruled, read: ReadCalculation) -> dict[str, list[RuleLeft]]:
            """The rules told beside what was read of a definition, each with the other documents
            that say it where this one does not. Of one held: those it carries out, and those that
            make it another number, or say which day a row is of or what its word is, and that it
            leaves to what is asked. Of one that is not: those that make the number another
            whatever is asked are part of what its word counts all the same, and which day a row
            is of is left so. What code holds of rows written twice (_Ruled.kept) is part of it,
            whatever a reading says: who is given its sentence alone has nothing else to hold that
            by."""
            each_says = [left_in(at) for at in its.looked_for.get("rules_of", ())]
            changes = {says for changing_it, _ in each_says for says in changing_it}
            days = {says for _, its_days in each_says for says in its_days} - changes
            numbers: dict[str, list[int]] = defaultdict(list)  # two documents may say one rule
            of_it: dict[str, list[int]] = defaultdict(list)
            for n, rule in enumerate(its.rules, 1):
                numbers[rule.says].append(n)
                if not rule.about:
                    of_it[rule.says].append(n)
            asked = {says for says, those in of_it.items() if {*those} <= {*read.asked}}
            every = {*range(1, len(its.rules) + 1)}
            if read.held is None:
                inside, left = of_it.keys() & changes, of_it.keys() & days
            else:
                carried = every if read.carried is None else {*read.carried}
                inside = {its.rules[n - 1].says for n in carried - {*read.asked}} | {
                    *its.kept.rules
                }
                again = {its.rules[n - 1].says for n in read.left_again}
                left = (asked & (changes | days | again)) - {*its.kept.rules}

            def told(those: Collection[str]) -> list[RuleLeft]:
                found = []
                for says in (says for says in numbers if says in those):
                    by = [its.said_by[n - 1] for n in numbers[says]]
                    of = [] if [] in by else [*dict.fromkeys(at for each in by for at in each)]
                    found.append(RuleLeft(says=says, of=of, of_day=says in days))
                return found

            beside: dict[str, Any] = {"in_it": told(inside), "not_in_it": told(left)}
            if read.held is not None:
                # It bears out the rules whose rows it was not told, and says which it was.
                known = rows_of(its)
                beside["rows_told"] = told({says for says, _ in its.kept.rows}) if known else None
            return beside

        @cache
        def labelled_itself() -> set[Place]:
            """The columns whose codes the catalog names."""
            return {(t.id, c.name) for t in snapshot.tables for c in t.columns if c.value_labels}

        @cache
        def headings() -> dict[str, str]:
            """What each segment of this document stands under, by its citation."""
            if (analysis := analysed(document)) is None:
                return {}
            at = f"{own}#analysis-{analysis.version}/segment-"
            return {f"{at}{n}": title for n, title in sections(document).items()}

        @cache
        def scale_words() -> dict[str, str]:
            """By each word this document defines as a class of a scale, under the scale's own
            heading (definition_rules.scales), the scale's word."""
            analysis = analysed(document)
            of = scales(analysis.statements, sections(document)) if analysis is not None else []
            return {plain(s.term): plain(x.word) for x in of for s in x.classes}

        def scale_of(d: DocumentDefinition, related: list[DocumentDefinition]) -> list[str]:
            """The word of the scale a definition is a class of: what its limits are of is said
            of that one."""
            of = {scale_words().get(plain(part.word)) for part in d.parts}
            here = (o for o in related if o.document_id == document)
            return [*dict.fromkeys(o.word for o in here if plain(o.word) in of)]

        asked_before = asked_relations.read_for(snapshot, [*others, *beside])
        relations = (
            None
            if self.measure is None
            else _Relations(known, self.measure, self.remaining_s, asked_before)
        )
        prefix = document_prefix(project, document)
        shown = None
        basis = by = ""
        with_rules: dict[int, _Ruled] = {}
        readings: dict[int, ReadCalculation] = {}
        to_read: list[_Asked] = []
        hits = by_code = failed = waiting = 0

        def keep(d: DocumentDefinition, result: ReadCalculation) -> None:
            """Every statement of a word keeps what was read of it: one calculation, of the
            one id they have. What is still open its owner is asked once, by the first."""
            also = ReadCalculation(
                why="read_together", in_it=result.in_it, not_in_it=result.not_in_it
            )
            if result.held is not None:
                also = result.model_copy(update={"still_asks": []}) if result.still_asks else result
            for part in d.parts:
                readings[id(part)] = result if part is d.parts[0] else also

        @cache
        def catalog_told() -> tuple[str, dict[tuple[str, str], tuple[str, frozenset[str]]]]:
            """The catalog as a reading is shown it (dc.catalog_text), by digests: all but its
            columns, and but for how far the data goes, which no definition is made of; and each
            column, with the defined words that are said of it."""
            whole = json.loads((shown or "{}").removeprefix("CATALOG "))
            columns = {}
            for table in whole.get("tables", ()):
                table.pop("newest_data", None)
                for c in table.pop("columns", ()):
                    said = words_said(json.dumps(c, ensure_ascii=False))
                    columns[table["id"], c["name"]] = fingerprint(c), frozenset(said)
            return fingerprint(whole), columns

        def made_from(one: _Asked, held: Any) -> CalculatedFrom:
            """What a calculation of a definition is read from, as all of it is now."""
            its, of = with_rules[id(one.d)], [one.d, *one.named]
            words = [(o.document_id, o.word, o.formula, dc.own_words(o)) for o in of]
            under = [dc.headings_of(one.d, headings()), *its.given]
            read = {(table, column) for table, column, _ in read_by(held)}
            its_words = {o.word for o in of}
            whole, columns = catalog_told()
            told = [
                [*at, says]
                for at, (says, said) in columns.items()
                if at in read or said & its_words
            ]
            return CalculatedFrom(
                by=by,
                words=fingerprint([words, *under]),
                catalog=fingerprint([whole, *told]),
                rules=sorted({*map(_digest, its.rules)}),
            )

        def words_given(one: _Asked, rules: Collection[Rule]) -> list[str]:
            return [*(dc.own_words(o) for o in [one.d, *one.named]), *(r.words() for r in rules)]

        def nothing_new(one: _Asked, after: ReadCalculation) -> bool:
            """Whether a later reading that holds nothing finds nothing in the rules that what was
            held before was not read with, all else it was read from being as it was."""
            before = held_before(one.d)
            if after.held is not None or before is None or (was := before.made_from) is None:
                return False
            now = made_from(one, before.held)
            if (was.words, was.catalog) != (now.words, now.catalog):
                return False
            given = [(n, r, _digest(r)) for n, r in enumerate(with_rules[id(one.d)].rules, 1)]
            if not {*was.rules} <= {at for _, _, at in given}:
                return False
            new = [(n, rule) for n, rule, at in given if at not in was.rules]
            had = words_given(one, [rule for _, rule, at in given if at in was.rules])
            return nothing_in(new, had, before, after, words_said)

        def as_stood(one: _Asked, after: ReadCalculation) -> ReadCalculation | None:
            """What it was held to with fewer of its rules, where the reading given them all holds
            nothing and finds nothing in the rest."""
            if one.stood is None:
                return None
            before, its = one.stood
            now = with_rules[id(one.d)]
            numbers = {rule: n for n, rule in enumerate(now.rules, 1)}
            if before.carried is None or not numbers.keys() >= {*its.rules}:
                return None
            new = [(n, rule) for rule, n in numbers.items() if rule not in its.rules]
            if not nothing_in(new, words_given(one, its.rules), before, after, words_said):
                return None
            each = {
                "carried": before.carried,
                "asked": before.asked,
                "left_again": before.left_again,
            }
            by_now = {
                what: sorted(numbers[its.rules[n - 1]] for n in those)
                for what, those in each.items()
            }
            return before.model_copy(update={**now.looked_for, **by_now})

        def stands_still(one: _Asked, result: ReadCalculation) -> ReadCalculation:
            """What was read of it now, or what was before where that stands."""
            looked_for = with_rules[id(one.d)].looked_for
            before = [p.calculation.held for p in one.d.parts if p.calculation is not None]
            now = result.model_copy(update=with_tellers(looked_for, result.held, *before))
            alone = nothing_new(one, result)
            stood = standing(snapshot, one.d, now, one.related, alone=alone)
            if stood is now:
                return result
            if alone:  # and is read from just that from now on
                stood = stood.model_copy(update={"made_from": made_from(one, stood.held)})
            if not stood.in_it:  # kept before those were: by what the rules say of the number
                left = {rule.says for rule in stood.not_in_it}
                told = rules_told(with_rules[id(one.d)], ReadCalculation())["in_it"]
                inside = [rule for rule in told if rule.says not in left]
                stood = stood.model_copy(update={"in_it": inside})
            return stood

        def otherwise(held: ReadCalculation, o: DocumentDefinition) -> bool:
            """Whether what was read takes `o`, which its words name, for something else than
            that was read to: another reading would say no more of it."""
            return any(
                dc.takes_otherwise(snapshot, held, readings.get(id(part), part.calculation))
                for part in o.parts
            )

        def answered_by(one: _Asked) -> dict[str, None]:
            """The other documents whose statements answer what a definition left open. Without
            them it would ask still: it stands on each, whatever a reading made of what it says."""
            return dict.fromkeys(s.document_id for s in one.picked if s.document_id != document)

        def with_picked(one: _Asked, its: _Ruled) -> _Ruled:
            """The rules of a definition with the statements picked as answers beside them, and
            the documents those are of among those it is read with."""
            if not one.picked:
                return its
            rules, said_by = [*its.rules], [*its.said_by]
            for of, name, statement in one.picked:
                rule = rule_of(statement)
                rules.append(rule if of == document else rule._replace(of=name))
                said_by.append([] if of == document else [of])
            return _Ruled(rules, said_by, with_those(its.looked_for, answered_by(one)))

        def with_once(one: _Asked, its: _Ruled) -> _Ruled:
            """Those of its rules, or of its own words and those they name, that say of rows
            written twice what code holds."""
            words = [letters(dc.own_words(o)) for o in [one.d, *one.named]]
            once: list[Upheld] = []
            kept: dict[str, None] = {}
            clauses: dict[str, None] = {}
            for at in its.looked_for.get("rules_of", ()):
                for x, says_it in rows_once().get(at, ()):
                    quote = x.repeats.quote
                    those = [r.says for r in its.rules if r.says in says_it]
                    own = [quote] if any(letters(quote) in said for said in words) else []
                    if those or own:
                        once.append(x)
                        kept |= dict.fromkeys(those)
                        clauses |= dict.fromkeys(own)
            return its._replace(once=once, kept=dc.KeptByCode([*kept], [*clauses]))

        @cache
        def rows_out() -> dict[str, dict[str, str]]:
            """By each document, the rows that a rule of it leaves out of every figure, by what the
            rule says, where they are told to whom it holds back (Uncounted.told)."""
            found: dict[str, dict[str, str]] = {}
            for at in there.all:
                analysis = analysed(at)
                read = analysis and load_uncounted(self.files, project, at, analysis.version)
                if analysis is None or read is None:
                    continue
                says = {s.id: rule_of(s).says for s in analysis.statements}
                told = {says[x.statement]: x.said for x in read.kept if x.told}
                if told:
                    found[at] = told
            return found

        def rows_of(its: _Ruled) -> dict[str, str]:
            """The rows that each of the rules a definition is read with leaves out, by what the
            rule says, where those were read."""
            return {
                rule.says: said
                for rule, by in zip(its.rules, its.said_by, strict=True)
                for at in by or [document]
                if (said := rows_out().get(at, {}).get(rule.says)) is not None
            }

        def with_rows(one: _Asked, its: _Ruled) -> _Ruled:
            """The rules of one that is read with them (`told`) with the rows each leaves out."""
            if not one.told:
                return its
            return its._replace(kept=its.kept._replace(rows=sorted(rows_of(its).items())))

        def prepared(one: _Asked) -> ReadCalculation | None:
            """Finds the rules a definition is read with, and where what is read of all that is
            kept. Why it is read with none, where it is not to be read; its key empty, where
            another document's are to be read first."""
            found = ruled(one.d, one.named, one.related, one.coded, one.rows, one.limits)
            if found is None or isinstance(found, ReadCalculation):
                one.key = ""
                return found
            its = with_rules[id(one.d)] = with_rows(one, with_once(one, with_picked(one, found)))
            rules, looked_for = its.rules, its.looked_for
            words = [
                (o.document_id, o.word, o.meaning, o.formula, dc.own_words(o))
                for o in [one.d, *one.named]
            ]
            under = [dc.headings_of(one.d, headings()), *its.given]
            by = [rule.kept_by() for rule in rules]
            looked_for["given"] = fingerprint([words, by, *under, *every_line])
            one.key = f"{prefix}/calculations/{fingerprint([basis, words, by, *under])}.json"
            return None

        def kept_of(one: _Asked) -> ReadCalculation | None:
            """What was read before of the same words and rules; None where nothing was, or it
            stands no longer."""
            try:
                result = ReadCalculation.model_validate_json(
                    self.files.get_json(one.key), context=STORED
                )
            except ArtifactNotFound, ValueError:
                return None
            if result.held is None:
                return result
            # Kept before a reading was asked of what it leaves that is so whatever is asked.
            left = {n for n, r in enumerate(with_rules[id(one.d)].rules, 1) if r.always}
            if left & {*result.asked} - {*result.left_again}:
                return None
            # Of the same rules, in another analysis of the document they are of.
            result = result.model_copy(update=with_rules[id(one.d)].looked_for)
            # What says its codes is looked for next (settled).
            was = result.model_copy(update={"of_codes": None})
            kept = one.d.model_copy(update={"calculation": was})
            if dc.as_read(snapshot, kept, one.related) is None and not any(
                otherwise(result, o) for o in one.named
            ):
                return None
            return result

        def as_it_was(one: _Asked) -> ReadCalculation | None:
            """What it was held to before, where it would be read from just what it was then: two
            readings answered those words alike, and a third is asked nothing new. None where
            anything of it is other now, and it is to be read as it was begun."""
            before = held_before(one.d)
            if before is None or before.made_from is None or may_say_more(before):
                return None
            begun = one.coded, one.rows, one.limits
            one.coded |= telling_of(before.held)
            one.rows |= _rows_of(before.held)
            while prepared(one) is None and one.key:
                its = with_rules[id(one.d)]
                of = [one.d, *one.named]
                if not (taken := dc.limits_of_rules(before.held, of, its.rules)) <= one.limits:
                    one.limits |= taken
                    continue
                if made_from(one, before.held) != before.made_from:
                    break
                now = with_tellers(its.looked_for, before.held)
                stood = before.model_copy(update=now)
                d = one.d.model_copy(update={"calculation": stood})
                if dc.as_read(snapshot, d, one.related) is None:
                    break
                return stood
            one.coded, one.rows, one.limits = begun
            prepared(one)
            return None

        def unruled(one: _Asked) -> bool:
            """Whether it is one sentence that no document says more of: its own was asked, and
            each that may, and none has a rule that bears on it."""
            its = with_rules[id(one.d)]
            return not its.rules and "rules_of" in its.looked_for and len(one.d.parts) == 1

        def settled(one: _Asked, result: ReadCalculation | None) -> bool | None:
            """Keeps what was read of a definition, once it was read with the rules of all that
            says what its codes are, with those of the rows it is of, and with all that is
            ruled by a limit it took from one of them: what is held may read a code, or rows,
            that nothing it was given is of, or one limit of two rules, and is read again with
            those. Whether it was; None: another document's rules are to be read first."""
            while result is not None and result.held is not None:
                rules = with_rules[id(one.d)].rules
                coded = one.coded | telling_of(result.held)
                rows = one.rows | _rows_of(result.held)
                taken = dc.limits_of_rules(result.held, [one.d, *one.named], rules)
                limits = one.limits | taken
                if (coded, rows, limits) == (one.coded, one.rows, one.limits):
                    break
                one.coded, one.rows, one.limits, before = coded, rows, limits, one.key
                stood = result, with_rules[id(one.d)]
                if (refused := prepared(one)) is not None:
                    keep(one.d, refused)
                    return True
                if not one.key:
                    return None
                if one.key == before:  # nothing more is ruled of them, or by it
                    result = result.model_copy(update=with_rules[id(one.d)].looked_for)
                    break
                one.stood = stood
                result = kept_of(one)
            if result is None:
                return False
            if result.held is None:
                result = as_stood(one, result) or result
            if result.held is not None:
                its = with_rules[id(one.d)]
                told = sorted(named_elsewhere(one, result))
                leaning = leans_on(snapshot, its.once, {at for at, *_ in read_by(result.held)})
                told += [x.document_id for x in its.once if x.id in leaning]
                of = [*(carried_from(its, result) | answered_by(one) | dict.fromkeys(told))]
                of = [at for at in of if at != document]
                words = sorted(defined_elsewhere(one.named) - {*of})
                now = {**with_tellers(its.looked_for, result.held), "carried": None, "asked": []}
                now |= {"taken_from": [*of, *words], "words_from": words, "left_again": []}
                now |= {**rules_told(its, result), "leans_on": leaning}
                now |= {"made_from": made_from(one, result.held)}
                if of:
                    now["written_with"] = {**result.written_with, OF_ANOTHER: ""}
                result = result.model_copy(update=now)
            else:
                now = {**rules_told(with_rules[id(one.d)], result), "unruled": unruled(one)}
                result = result.model_copy(update=now)
            stands = stands_still(one, result)
            keep(one.d, stands if stands.held else stands.model_copy(update={"carried": None}))
            return True

        by_word: dict[str, list[DocumentDefinition]] = defaultdict(list)
        for d in stands:
            if d.word.strip():
                by_word[d.word.strip().casefold()].append(d)
        figures = [
            _together(those, analysed(document))
            for those in by_word.values()
            if any(map(is_read, those))
        ]
        asked: list[_Asked] = []
        # Those made of a word that two documents define, each with these words.
        waits_on: dict[int, list[str]] = {}

        def one_thing(of: list[DocumentDefinition]) -> bool:
            """Whether each document that defines a word was read to one thing of it: this one
            now, the others before."""

            def as_now(o: DocumentDefinition) -> DocumentDefinition:
                read = readings.get(id(o), o.calculation)
                return o if read is o.calculation else o.model_copy(update={"calculation": read})

            now = {id(o): as_now(o) for o in others}
            return one_of_documents(snapshot, [now[id(o)] for o in of], [*now.values()]) is not None

        def begin(d: DocumentDefinition, read_as_one: Callable[..., bool]) -> None:
            nonlocal shown, basis, by, by_code, hits, waiting, failed
            try:
                if d.example_apart is not None:
                    # Its document rules one thing of it and works out another: which is meant
                    # is its owner's to say.
                    lack = CalculationLack(name=d.word, why="other")
                    keep(d, ReadCalculation(why=APART, lacks=[lack]))
                    return
                its_own = {id(part) for part in d.parts}
                related = [o for o in others if id(o) not in its_own]
                # One said in several passages is read all the same: a formula one of them
                # writes says nothing of the others (definition_choice.as_stated).
                if one_passage(d.parts) and minted(snapshot, d, related).held is not None:
                    by_code += 1
                    return
                if shown is None:
                    shown = dc.catalog_text(known)
                    system, tool = text("knowledge/calculation/system"), dc.tool_spec()
                    basis = fingerprint([dc.CHECKS, self.model, shown, system, tool])
                    by = self._by()
                # A reading can only pin one meaning per word. Two documents' own will
                # never bind at query time, so do not pay for either interpretation.
                scale = scale_of(d, related)
                of = named_by(d, related, scale)
                named, apart = dc.each_as_one(of, read_as_one, of_column)
                if apart and scale:  # read without it, as one that says nothing of any scale
                    named, apart = dc.each_as_one(named_by(d, related), read_as_one, of_column)
                if apart:
                    waits_on[id(d)] = apart
                    return
                parts = [p for o in [d, *named] for p in o.parts]
                first = [read for p in parts for read in (p.structure, p.partial)]
                one = _Asked(d, named, related, telling_of(*first), _rows_of(*first))
                asked.append(one)
                if (refused := prepared(one)) is not None:
                    keep(d, refused)
                    return
                done = settled(one, kept_of(one)) if one.key else None
                if done is False and (was := as_it_was(one)) is not None:
                    keep(d, was)
                    done = True
                if done is None:
                    waiting += 1
                elif done:
                    hits += 1
                else:
                    to_read.append(one)
            except Exception as error:
                failed += 1
                log.warning("document.calculation_failed error=%s", type(error).__name__)

        def waits(one: _Asked) -> int:
            """A figure first: what rows a word means is often its structure's already, and
            last those said whole."""
            if any(figured(part) for part in one.d.parts):
                return 0
            return 2 if all(map(says_less, one.d.parts)) else 1

        def spare() -> float:
            return self.remaining_s() - REGISTER_RESERVE_S

        until = time.monotonic() + min(READ_FOR_S, spare() - READING_S)

        def answers_of(one: _Asked, result: ReadCalculation, given: dict[str, Any]) -> str:
            """The number that what the readings of a calculation wrote is kept by; none where it
            could not be: that is no reason to lose what was read."""
            its = with_rules[id(one.d)]
            if not result._wrote:
                return ""
            try:
                return keep_answers(
                    self.files,
                    project,
                    one.d,
                    one.named,
                    its.rules,
                    its.said_by,
                    given.get("headings", {}),
                    one.answers,
                    given.get("kept", dc.NONE_KEPT),
                    result,
                    self._written_by(),
                )
            except Exception as error:
                log.warning("document.answers_not_kept error=%s", type(error).__name__)
                return ""

        def read(one: _Asked) -> ReadCalculation | None:
            d = one.d
            if shown is None or time.monotonic() >= until:
                return None
            its = with_rules[id(d)]
            rules, looked_for = its.rules, its.looked_for
            more: dict[str, Any] = {"headings": at} if (at := headings()) else {}
            if its.once or its.kept.rows:
                more["kept"] = its.kept
            unread: list[str] = []
            if relations is not None:
                more["read_rows"] = partial(relations, unread)
            if one.answers:
                more["answers"] = one.answers
            result = dc.read(self.client(), self.model, known, d, one.named, shown, rules, **more)
            if result.held is not None:
                result = result.model_copy(
                    update={**looked_for, "readings": answers_of(one, result, more)}
                )
            result._wrote = []  # kept by now: it is as it will be when it is read back
            # One asked for want of a read alone is read again, as one no model answered is.
            if result.why != "unwritten" and (result.held is not None or not unread):
                self.files.put_json(one.key, result.model_dump_json())
            return result

        left = 0

        def read_all() -> None:
            """Reads what was begun, each once more with the rules its last reading was found to
            need."""
            nonlocal to_read, left, failed, waiting
            to_read.sort(key=waits)
            pool = ThreadPoolExecutor(READ_AT_ONCE)
            try:
                for _ in range(MOST_ROUNDS):
                    calls = [pool.submit(read, one) for one in to_read]
                    further: list[_Asked] = []
                    for one, call in zip(to_read, in_time(calls, spare), strict=True):
                        try:
                            result = call.result() if call else None
                            done = settled(one, result) if result is not None else False
                        except Exception as error:
                            # The document is already published. Preserve its words and retry
                            # transient failures on registration instead of caching an outage.
                            failed += 1
                            log.warning(
                                "document.calculation_failed error=%s", type(error).__name__
                            )
                            continue
                        if result is None:
                            left += 1
                        elif done is None:
                            waiting += 1
                        elif not done:
                            further.append(one)
                    to_read = further
            finally:
                pool.shutdown(wait=False, cancel_futures=True)
            for one in to_read:  # each reading reads another code, or limit, that is ruled of
                words = sorted({word for _, word in one.coded})
                keep(one.d, ReadCalculation(why="rules_unread", detail=words))
            to_read = []

        # First those that wait on no word of two documents; then, what this one says of such a
        # word read, those that do, while that lets one more be read.
        these, read_as_one = figures, lambda _: False
        while these:
            waits_on.clear()
            for d in these:
                begin(d, read_as_one)
            read_all()
            still = [d for d in these if id(d) in waits_on]
            if read_as_one is one_thing and len(still) == len(these):
                break
            these, read_as_one = still, one_thing
        for d in these:
            keep(d, ReadCalculation(why="ambiguous_dependency", detail=waits_on[id(d)]))

        def by_rows(one: _Asked, read: ReadCalculation) -> list[str]:
            """The rows it was told of each rule that it carries out, for whoever reviews it."""
            inside = {rule.says for rule in read.in_it}
            rows = with_rules[id(one.d)].kept.rows
            return [f"{says}: {said}" for says, said in rows if says in inside]

        def left_open(
            one: _Asked, was: ReadCalculation, now: ReadCalculation
        ) -> list[CalculationLack] | None:
            """What a definition asked before it was told the rows of its rules, and is open still
            (open_questions.asked_on); None where there was no time to ask."""
            if not (before := _questions(was)):
                return []
            if time.monotonic() >= until:
                return None
            its = with_rules[id(one.d)]
            rows = dict(its.kept.rows)
            rules = {
                r.says: RuleTold(r.says, r.shown(), rows[r.says])
                for r in its.rules
                if r.says in rows
            }
            return asked_on(
                self.files,
                self.client,
                self.model,
                prefix,
                one.d,
                [*rules.values()],
                before,
                now.lacks,
            )

        def each_left_open(
            told: Sequence[tuple[_Asked, ReadCalculation, ReadCalculation]],
        ) -> list[list[CalculationLack]]:
            """`left_open` of each: all that one asked where that could not be told."""
            nonlocal failed, left
            found = [_questions(was) for _, was, _ in told]
            pool = ThreadPoolExecutor(READ_AT_ONCE)
            try:
                calls = [pool.submit(left_open, *each) for each in told]
                for n, call in enumerate(in_time(calls, spare)):
                    try:
                        still = call.result() if call else None
                    except Exception as error:
                        failed += 1
                        log.warning("document.asked_before_failed error=%s", type(error).__name__)
                        continue
                    if still is None:
                        left += 1
                    else:
                        found[n] = still
            finally:
                pool.shutdown(wait=False, cancel_futures=True)
            return found

        def tell_rows() -> None:
            """Reads once more each definition left open that a rule leaves rows out of, with which
            rows those are where the rule was read to them by itself.

            What it asked before is not answered by its asking it no more: a guide left the trial
            moves out, and a figure that had asked of those and of the moves called off was held
            once it was told the first, the other in it or not as it happened (2026-12-30 review).
            So what neither the rules nor their rows answer (`left_open`) is asked on: with what it
            asks then, unless that asks the same, or, where it is held to something, beside that
            (ReadCalculation.still_asks). One held to nothing that asks nothing asks what it asked
            before."""
            nonlocal failed
            again: list[tuple[_Asked, ReadCalculation]] = []
            for one in asked:
                was = readings.get(id(one.d.parts[0]))
                if was is None or was.why != "open" or not one.key or not rows_out():
                    continue
                try:
                    one.told, one.stood = True, None
                    if prepared(one) is None and one.key and with_rules[id(one.d)].kept.rows:
                        again.append((one, was))
                except Exception as error:
                    failed += 1
                    log.warning("document.rows_failed error=%s", type(error).__name__)
            to_read.extend(one for one, _ in again if settled(one, kept_of(one)) is False)
            read_all()
            told = []
            for one, was in again:
                now = readings[id(one.d.parts[0])]
                asks = now.why == "open" and _questions(now)
                if now.held is None and not asks:
                    keep(one.d, was)
                elif now is not was:
                    told.append((one, was, now))
            held = asks_on = 0
            for (one, _, now), still in zip(told, each_left_open(told), strict=True):
                if now.held is None:
                    one.still = still
                    keep(one.d, now.model_copy(update={"lacks": [*now.lacks, *still]}))
                    asks_on += len(still)
                    continue
                held += 1
                asks_on += len(still)
                grounds = [*dict.fromkeys([*now.grounds, *by_rows(one, now)])]
                keep(one.d, now.model_copy(update={"grounds": grounds, "still_asks": still}))
            if again:
                log.info(
                    "document.rows_told asked=%d held=%d asks_on=%d", len(again), held, asks_on
                )

        tell_rows()

        def said_elsewhere() -> Pool:
            """What the documents say, this one's own and those of the others that are used."""
            of = [(d, analysed(at)) for at, d in sorted(there.all.items())]
            said = (Said(d.id, d.name, s) for d, a in of if a is not None for s in a.statements)
            return Pool([*said], document)

        def read_of(o: DocumentDefinition) -> list[ReadCalculation]:
            """What a definition was read to, of all its statements: now, or before."""
            read = (readings.get(id(part), part.calculation) for part in o.parts)
            return [r for r in read if r is not None and r.why != "read_together"]

        def with_answers(one: _Asked, found: list[Answer]) -> bool:
            """Sets a definition to be read with what answers what it left open. Not where that
            is a definition nobody uses, one that documents part on, or one that was read to
            nothing held itself."""
            also: list[str] = []
            picked: dict[tuple[str, str], Said] = {}
            answers: dict[str, list[str]] = defaultdict(list)
            for question, those in found:
                asks_of = {plain(word) for word in words_said(question.said())}
                for said, _ in those:
                    s, by = said.statement, said.document_id
                    word = plain(s.term)
                    of = [o for o in one.related if o.document_id == by and plain(o.word) == word]
                    if s.kind not in BEARING and not of:
                        return False
                    if of and word in asks_of:
                        also.append(of[0].word)
                        answers[of[0].word].append(question.said())
                    else:
                        picked[by, s.id] = said
                        answers[rule_of(s).says].append(question.said())
            of = named_by(one.d, one.related, [*also, *scale_of(one.d, one.related)])
            named, apart = dc.each_as_one(of, one_thing, of_column)
            if apart or any(r.held is None for o in named if o.word in also for r in read_of(o)):
                return False
            one.named, one.picked = named, (*picked.values(),)
            one.stood = None  # what answers it is what it is to be held by
            one.answers = {what: "\n".join(dict.fromkeys(qs)) for what, qs in answers.items()}
            return prepared(one) is None and bool(one.key)

        def as_held(one: _Asked, read: ReadCalculation) -> bool:
            """Whether what was read takes each definition that answered it as that is held."""
            answering = [o for o in one.named if o.word in one.answers]
            of = [r for o in answering for r in read_of(o) if r.held is not None]
            return all(dc.takes_as_held(known, read, r) for r in of)

        def answer_open() -> None:
            """Looks for what the definitions read here leave open in what else the documents
            say, and reads once more those with nothing left open. One that is held to nothing
            then asks what it asked.

            So of one that is held and asks something still (ReadCalculation.still_asks): with
            what is found for any of that it is read once more, and what nothing answers it asks
            on. Held to nothing then, it is what it was."""
            nonlocal failed, left
            if stated(document) is None:  # read with none of its rules, and again with them
                return
            # What each was read to, what it asks, and from which of that on nothing has to answer.
            opened: dict[int, tuple[ReadCalculation, list[CalculationLack], int]] = {}
            for one in asked:
                was = readings.get(id(one.d.parts[0]))
                if was is None or not one.key:
                    continue
                lacks = was.lacks if was.why == "open" else was.still_asks
                must = len(lacks) - len(one.still) if was.held is None else 0
                if lacks and all(lack.why != "operation" for lack in lacks[:must]):
                    opened[id(one)] = was, lacks, must
            if not opened:
                return
            began, of = time.monotonic(), [one for one in asked if id(one) in opened]

            def read_as(text: str) -> set[tuple[str, str]]:
                """The definitions a text says the words of that were read to something."""
                words = {plain(word) for word in words_said(text)}
                each = ((o.document_id, plain(o.word), o) for o in others)
                return {(by, word) for by, word, o in each if word in words and read_of(o)}

            questions = OpenQuestions(
                self.files, self.client, self.model, prefix, said_elsewhere(), read_as
            )

            def late() -> bool:
                return time.monotonic() >= until

            def look(one: _Asked) -> Found | Literal[False] | None:
                """What is found for what one leaves open; False where there was no time to ask."""
                rules, (_, lacks, _) = with_rules[id(one.d)].rules, opened[id(one)]
                return not late() and questions.look(one.d, one.named, rules, lacks)

            looked: list[tuple[_Asked, Found]] = []
            again: list[tuple[_Asked, list[Answer]]] = []
            pool = ThreadPoolExecutor(READ_AT_ONCE)
            try:
                # The first alone: the others read what the document says from what it wrote.
                for some in (of[:1], of[1:]):
                    calls = [pool.submit(look, one) for one in some]
                    for one, call in zip(some, in_time(calls, spare), strict=True):
                        try:
                            found = call.result() if call else False
                            if found is False:
                                left += 1
                            elif found:
                                looked.append((one, found))
                        except Exception as error:
                            failed += 1
                            log.warning("document.answers_failed error=%s", type(error).__name__)
                # What one of them was answered answers those that ask the same.
                try:
                    [call] = in_time(
                        [pool.submit(questions.share, [found for _, found in looked], late)], spare
                    )
                    left += not (call and call.result())
                except Exception as error:
                    failed += 1
                    log.warning("document.answers_failed error=%s", type(error).__name__)
            finally:
                pool.shutdown(wait=False, cancel_futures=True)
            named_before = {id(one): one.named for one, _ in looked}
            for one, found in looked:
                _, lacks, must = opened[id(one)]
                try:
                    answers = found.answers(range(must, len(lacks)))
                    if answers and with_answers(one, answers):
                        again.append((one, answers))
                except Exception as error:
                    failed += 1
                    log.warning("document.answers_failed error=%s", type(error).__name__)
            to_read.extend(one for one, _ in again if settled(one, kept_of(one)) is False)
            read_all()
            held = 0
            read_with_answers = set()
            for one, answers in again:
                now, (was, lacks, _) = readings[id(one.d.parts[0])], opened[id(one)]
                if now.held is None or not as_held(one, now):
                    keep(one.d, was)
                    continue
                held += 1
                read_with_answers.add(id(one))
                answered = {answer.question for answer in answers}
                more = [*by_rows(one, now), *_answered(answers, document)]
                grounds = [*dict.fromkeys([*now.grounds, *more])]
                still = [x for x in lacks if Question(x.name, x.asks) not in answered]
                keep(one.d, now.model_copy(update={"grounds": grounds, "still_asks": still}))
            for one, _ in looked:  # what it was, it was with the words it named then
                if id(one) not in read_with_answers:
                    one.named = named_before[id(one)]
            log.info(
                "document.answers asked=%d called=%d shared=%d answered=%d held=%d unshown=%d "
                "seconds=%.1f",
                len(of),
                questions.called,
                questions.shared,
                len(again),
                held,
                questions.left,
                time.monotonic() - began,
            )

        answer_open()
        self.apart = bool(these)
        self.left = left
        # What is made of a word whose own statements were found against each other took one.
        against = {
            one.d.word
            for one in asked
            if (r := readings.get(id(one.d.parts[0]))) and r.why == APART
        }
        for one in asked:
            d, named = one.d, one.named
            held = readings.get(id(d.parts[0]))
            if not held or not held.held:
                continue
            if on := [o.word for o in named if o.word in against or o.example_apart]:
                keep(d, ReadCalculation(why="ambiguous_dependency", detail=on))
            elif of := [o.word for o in named if otherwise(held, o)]:
                lacks = [CalculationLack(name=word, why="operation") for word in of]
                lacks += held.still_asks
                keep(
                    d,
                    ReadCalculation(why="open", lacks=lacks, written_with=held.written_with),
                )
            elif of := dc.read_otherwise(snapshot, d, held, beside):
                keep(d, held.model_copy(update={"otherwise": of}))
        log.info(
            "document.calculations targets=%d code=%d held=%d reused=%d failed=%d left=%d "
            "waiting=%d",
            len(figures),
            by_code,
            sum(r.held is not None for r in readings.values()),
            hits,
            failed,
            left,
            waiting,
        )
        return [
            d.model_copy(update={"calculation": readings[id(d)]}) if id(d) in readings else d
            for d in definitions
        ]
