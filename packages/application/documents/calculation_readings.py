"""Optional document-time calculations. Only a complete reading enters the definition.

Each is read with the rules of its document that bear on it (application/documents/
statement_bearings.py, read first: document_pipeline), with those of another document that bear
on a definition its words name, or on that document's own definition of its word, or that say
its word themselves, and with the names the documents give the catalog's codes. A document whose
rules were not read is read by its definitions' own words. One that needs the rules of another
document still to be read waits for them: it is read once they are (document_pipeline._calculate).
Where another document defines the word and was read to nothing held, or to another figure, that
is kept with the calculation, which is not used while the other says the word. One that takes of
one row the number a word of its makes of many is open: an average compared, or classed, is no
condition of a row (document_calculation.taken_of_one).

What a document says of one word in several statements is read as one definition, each of them
answered for (core.knowledge.document_definitions.together), and every one of them keeps what was
read: it has one id, and stands while the document says of the word what it said then.

Where all that a reading asks is which of several relations is meant, and the knowledge does not
say whether they take each row to one row, the rows are read by them (_Relations), as the
analysis reads those it compares: with the source's own access, stopped at what one measuring
query of a document may scan, the columns the tables are joined by alone. What is found is kept
with the calculation, and serves the next one that asks between the same."""

import logging
import math
import time
from collections import defaultdict
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import cache, partial
from threading import Lock
from typing import Any

from application.artifacts import ArtifactNotFound
from application.documents.document_store import (
    DocumentRepository,
    JsonFiles,
    document_prefix,
)
from application.documents.in_time import in_time
from application.documents.passages import Passages
from application.documents.source_knowledge import Blocked, blocked_keys
from application.documents.statement_bearings import load_bearings, sections_of
from application.knowledge.document_definitions import (
    MEASURE_SCAN_BYTES,
    computed,
    counted,
    figured,
    listed,
    pending,
    set_aside,
)
from application.knowledge.expansion_store import ExpansionRepository
from core.analysis.athena import QueryResult
from core.documents.bearings import DocumentBearings, parts_of
from core.documents.definition_rules import Rule, rules_on, rules_saying, rulings
from core.documents.model import DocumentAnalysis
from core.knowledge.document_definitions import (
    QUOTED,
    CalculationLack,
    DocumentDefinition,
    ReadCalculation,
    one_passage,
    together,
    with_document_labels,
)
from core.knowledge.figures_named import built_on
from core.knowledge.model import STORED, KnowledgeSnapshot, SameRows
from core.knowledge.proposal_identity import fingerprint
from core.knowledge.same_rows import SETTLED, read_ways
from core.prompts import text
from core.query import asked_relations
from core.query import document_calculation as dc
from core.query.definition_choice import definitions_said
from core.query.document_held import minted
from core.query.plan.same_rows import Chain
from core.query.read_again import standing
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
# for: more of either is not read right, and the definition keeps its words.
MOST_TOLD = 12
MOST_RULES = 120
# Why a word is not held whose own statements say one thing two ways (document_calculation).
APART = "statements_apart"


def _together(
    stated: list[DocumentDefinition], analysis: DocumentAnalysis | None
) -> DocumentDefinition:
    """The statements of one word as one definition, those of one passage as they stand in it."""
    at = {
        s.evidence.quote[:QUOTED]: s.evidence.start
        for s in (analysis.statements if analysis is not None else [])
    }
    return together(sorted(stated, key=lambda d: min((at.get(q, 0) for q in d.quotes), default=0)))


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
class CalculationReader:
    files: JsonFiles
    documents: DocumentRepository
    model: str
    client: Callable[[], Any]
    # The seconds left of the invocation.
    remaining_s: Callable[[], float] = lambda: math.inf
    # Reads the tables' source, as the document's definitions are measured on it (document_
    # definitions.Comparer). None: a question of which relation is meant is asked as it stands.
    measure: Measure | None = None
    # Of the last document read, how many the time was too short for.
    left: int = field(default=0, init=False)

    def __call__(
        self,
        snapshot: KnowledgeSnapshot,
        definitions: list[DocumentDefinition],
        records: ExpansionRepository,
    ) -> list[DocumentDefinition]:
        """Keep original order and candidate identity. No question-time model calls."""
        self.left = 0
        if not definitions or not snapshot.tables:
            return definitions
        project = snapshot.project_id
        # What a definition says is computed may be told in its passage alone.
        passages = Passages(self.files, self.documents, project)
        passages.place(definitions)
        if not any(computed(d) or d.structure for d in definitions):
            return definitions
        document = definitions[0].document_id
        blocked = Blocked(blocked_keys(records, project))
        own = f"document:{document}"

        @cache
        def usable(project_id: str, document_id: str) -> bool:
            doc = self.documents.get(project_id, document_id)
            return doc is not None and doc.status == "analyzed" and not blocked.blocked(doc)

        if not usable(project, document):
            return definitions

        undecided = pending(records, project, usable=usable)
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
                and usable(project, d.document_id)
            ):
                others.append(d)
        others.extend(stands)
        # Read as rows by the name of a figure another definition makes: a question is given
        # its words alone (still_held), and what those compute is read as of any other's.
        known_of = [*(d for d in undecided if d.document_id != document), *stands]
        aside = {id(known_of[i]) for i in built_on(snapshot, known_of)}

        def is_read(d: DocumentDefinition) -> bool:
            return computed(d) or id(d) in aside

        if not any(map(is_read, stands)):
            return definitions
        # What the other documents say, whatever was decided of it: one whose definition of a
        # word was turned down rules of that word what it did.
        beside = [
            d
            for d in listed(records, project)
            if d.document_id != document and usable(project, d.document_id)
        ]
        # Which of all their words a text says: read once for every definition.
        words_said = definitions_said(snapshot, [o.word for o in others])
        # The catalog's codes by the names the documents give them, this one's now among them.
        labelled = snapshot.model_copy()
        labelled._document_definitions = others
        known = with_document_labels(labelled)

        analysed = passages.analysis

        def named_by(
            d: DocumentDefinition, related: list[DocumentDefinition]
        ) -> list[DocumentDefinition]:
            """The definitions its passage names, and those theirs name in turn."""
            while passages.place(found := dc.named_in(snapshot, d, related, words_said)):
                pass
            return found

        @cache
        def stated(document_id: str) -> tuple[DocumentAnalysis, DocumentBearings | None] | None:
            """What a document states and what its rules bear on (nothing, of one with no rule
            to ask of, or read by code); None while that is still to be read."""
            if (analysis := analysed(document_id)) is None:
                return None
            bearings = load_bearings(self.files, project, document_id, analysis.version)
            if bearings is None and parts_of(analysis.statements):
                its = self.documents.get(project, document_id)
                if its is None or its.source is None or its.source.reading not in CODE_TIERS:
                    return None
            return analysis, bearings

        @cache
        def ruling() -> dict[str, list[str]]:
            """What the rules of each other document say."""
            beside = [d.id for d in self.documents.list(project) if d.id != document]
            found = {at: analysed(at) for at in beside if usable(project, at)}
            return {at: rulings(a.statements) for at, a in found.items() if a is not None}

        @cache
        def defines(document_id: str) -> Callable[[str], list[str]]:
            """Which of the words a document's statements are of a text says."""
            analysis = analysed(document_id)
            of = [s.term for s in analysis.statements] if analysis is not None else []
            return definitions_said(snapshot, of)

        def ruled(
            d: DocumentDefinition,
            named: list[DocumentDefinition],
            related: list[DocumentDefinition],
        ) -> tuple[list[Rule], dict[str, Any]] | ReadCalculation | None:
            """The rules a definition is read with, its own document's first, and what they
            were looked for by (ReadCalculation: the analysis of each document, the words its
            own word holds); none while its own document's are not read. None: another
            document's, which may change it, are still to be read. A reading of none: more
            documents may change it, or more rules bear on it, than are read right for one
            definition."""
            if stated(document) is None:
                return [], {}
            built_on = [o.word for o in named]
            # "Fleet load" is a load: what is ruled of Load is ruled of it, its words naming
            # it or not ("worked out the same way").
            itself = {p.word for p in d.parts}
            of_words = [w for w in words_said(d.word) if w not in itself and w not in built_on]
            built_on += of_words
            of = [document, *(p.document_id for o in named for p in o.parts)]
            of += [o.document_id for o in dc.told_by(snapshot, d, built_on, [*related, *beside])]
            if (many := len(set(of))) > MOST_TOLD:
                return ReadCalculation(why="rules_many", detail=[f"{many} documents"])
            says = definitions_said(snapshot, [d.word, *built_on])
            # One that defines none of them may rule of them all the same: a memo that says
            # from which day a handbook's figure is counted otherwise. What a thing is called
            # is said in passing everywhere: of those, of the words that count alone.
            counting = [d.word, *of_words, *(o.word for o in named if counted(o))]
            says_these = definitions_said(snapshot, counting)
            beyond = [at for at, each in ruling().items() if any(map(says_these, each))]
            of = [*dict.fromkeys(of)]
            beyond = [at for at in beyond if at not in of]
            said = [dc.own_words(o) for o in [d, *named]]
            # What the analysis says of one read in its passage is no rule beside it.
            said += [p.meaning for o in [d, *named] for p in o.parts if p._passage]
            rules: list[Rule] = []
            read_in: dict[str, int] = {}
            files: dict[str, str] = {}
            for at in [*of, *beyond]:
                if (held := stated(at)) is None:
                    return None
                analysis, bearings = held
                words = [p.word for o in [d, *named] for p in o.parts if p.document_id == at]
                words += of_words
                # What another document rules of its own definition of a word is ruled of that
                # word here: such a rule hangs on that definition, and seldom says it again.
                also = () if at == document else (*itself, *built_on)
                found = (
                    []
                    if bearings is None
                    else rules_on(analysis.statements, bearings, words, said, also)
                )
                # Of one that defines more than its rules are asked of, those of its words.
                if at != document or bearings is None:
                    mine = [*itself, *built_on, *defines(at)("\n".join(said))]
                    placed = {r.says for r in found}
                    these = says_these if at in beyond else says
                    more = rules_saying(analysis.statements, these, said, bearings, mine)
                    found += [r for r in more if r.says not in placed]
                its = self.documents.get(project, at)
                if at != document:
                    found = [r._replace(of=its.name if its else at) for r in found]
                rules += [r for r in dict.fromkeys(found) if r not in rules]
                read_in[at] = analysis.version
                files[at] = its.sha256 if its else ""
            if len(rules) > MOST_RULES:
                return ReadCalculation(why="rules_many", detail=[f"{len(rules)} rules"])
            return rules, {"rules_of": read_in, "rules_in": files, "of_words": of_words}

        @cache
        def headings() -> dict[str, str]:
            """What each segment of this document stands under, by its citation."""
            if (analysis := analysed(document)) is None:
                return {}
            at = f"{own}#analysis-{analysis.version}/segment-"
            return {f"{at}{n}": title for n, title in sections_of(self.files, analysis).items()}

        asked_before = asked_relations.read_for(snapshot, [*others, *beside])
        relations = (
            None
            if self.measure is None
            else _Relations(known, self.measure, self.remaining_s, asked_before)
        )
        prefix = document_prefix(project, document)
        shown = None
        basis = ""
        with_rules: dict[int, tuple[list[Rule], dict[str, Any]]] = {}
        readings: dict[int, ReadCalculation] = {}
        to_read: list[tuple[DocumentDefinition, list[DocumentDefinition], str]] = []
        # What each is held among, for what was read of it before to stand (read_again).
        among: dict[int, list[DocumentDefinition]] = {}
        hits = by_code = failed = waiting = 0

        def keep(d: DocumentDefinition, result: ReadCalculation) -> None:
            """Every statement of a word keeps what was read of it: one calculation, of the
            one id they have. What is still open its owner is asked once, by the first."""
            for part in d.parts:
                once = part is d.parts[0] or result.held is not None
                readings[id(part)] = result if once else ReadCalculation(why="read_together")

        def stands_still(d: DocumentDefinition, result: ReadCalculation) -> ReadCalculation:
            """What was read of it now, or what was before where that stands."""
            _, looked_for = with_rules[id(d)]
            now = result.model_copy(update=looked_for)
            stood = standing(snapshot, d, now, among[id(d)])
            return result if stood is now else stood

        def over_many(held: ReadCalculation, o: DocumentDefinition) -> bool:
            """Whether what was read takes of one row the number `o`, which its words name,
            makes of many: another reading would say no more of it."""
            return any(
                dc.taken_of_one(held, readings.get(id(part), part.calculation)) for part in o.parts
            )

        by_word: dict[str, list[DocumentDefinition]] = defaultdict(list)
        for d in stands:
            if d.word.strip():
                by_word[d.word.strip().casefold()].append(d)
        figures = [
            _together(those, analysed(document))
            for those in by_word.values()
            if any(map(is_read, those))
        ]
        asked: list[tuple[DocumentDefinition, list[DocumentDefinition]]] = []
        for d in figures:
            try:
                its_own = {id(part) for part in d.parts}
                related = [o for o in others if id(o) not in its_own]
                # One said in several passages is read all the same: a formula one of them
                # writes says nothing of the others (definition_choice.as_stated).
                if one_passage(d.parts) and minted(snapshot, d, related).held is not None:
                    by_code += 1
                    continue
                if shown is None:
                    shown = dc.catalog_text(known)
                    basis = fingerprint(
                        [1, self.model, shown, text("knowledge/calculation/system"), dc.tool_spec()]
                    )
                # A reading can only pin one meaning per word. Two documents' own will
                # never bind at query time, so do not pay for either interpretation.
                named, apart = dc.each_as_one(named_by(d, related))
                if apart:
                    keep(d, ReadCalculation(why="ambiguous_dependency", detail=apart))
                    continue
                asked.append((d, named))
                if (found := ruled(d, named, related)) is None:
                    waiting += 1
                    continue
                if isinstance(found, ReadCalculation):
                    keep(d, found)
                    continue
                rules, looked_for = with_rules[id(d)] = found
                among[id(d)] = related
                words = [
                    (o.document_id, o.word, o.meaning, o.formula, dc.own_words(o))
                    for o in [d, *named]
                ]
                under = [headings()] if len(d.parts) > 1 else []
                looked_for["given"] = fingerprint([words, rules, *under])
                digest = fingerprint([basis, words, rules, *under])
                key = f"{prefix}/calculations/{digest}.json"
                try:
                    result = ReadCalculation.model_validate_json(
                        self.files.get_json(key), context=STORED
                    )
                except ArtifactNotFound, ValueError:
                    result = None
                if result is not None and result.held is not None:
                    # Of the same rules, in another analysis of the document they are of.
                    result = result.model_copy(update=looked_for)
                    kept = d.model_copy(update={"calculation": result})
                    stands_ = dc.as_read(snapshot, kept, related) is not None
                    if not stands_ and not any(over_many(result, o) for o in named):
                        result = None
                if result is None:
                    to_read.append((d, named, key))
                else:
                    hits += 1
                    keep(d, stands_still(d, result))
            except Exception as error:
                failed += 1
                log.warning("document.calculation_failed error=%s", type(error).__name__)

        # A figure first: what rows a word means is often its structure's already.
        to_read.sort(key=lambda one: not any(figured(part) for part in one[0].parts))

        def spare() -> float:
            return self.remaining_s() - REGISTER_RESERVE_S

        until = time.monotonic() + min(READ_FOR_S, spare() - READING_S)

        def read(
            one: tuple[DocumentDefinition, list[DocumentDefinition], str],
        ) -> ReadCalculation | None:
            d, named, key = one
            if shown is None or time.monotonic() >= until:
                return None
            rules, looked_for = with_rules[id(d)]
            more: dict[str, Any] = {"headings": headings()} if len(d.parts) > 1 else {}
            unread: list[str] = []
            if relations is not None:
                more["read_rows"] = partial(relations, unread)
            result = dc.read(self.client(), self.model, known, d, named, shown, rules, **more)
            if result.held is not None:
                result = result.model_copy(update=looked_for)
            # One asked for want of a read alone is read again, as one no model answered is.
            if result.why != "unwritten" and (result.held is not None or not unread):
                self.files.put_json(key, result.model_dump_json())
            return result

        left = 0
        pool = ThreadPoolExecutor(READ_AT_ONCE)
        try:
            calls = [pool.submit(read, one) for one in to_read]
            for (d, _, _), call in zip(to_read, in_time(calls, spare), strict=True):
                try:
                    result = call.result() if call else None
                except Exception as error:
                    # The document is already published. Preserve its words and retry
                    # transient failures on registration instead of caching an outage.
                    failed += 1
                    log.warning("document.calculation_failed error=%s", type(error).__name__)
                    continue
                if result is None:
                    left += 1
                else:
                    keep(d, stands_still(d, result))
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        self.left = left
        # What is made of a word whose own statements were found against each other took one.
        against = {
            d.word for d, _ in asked if (r := readings.get(id(d.parts[0]))) and r.why == APART
        }
        for d, named in asked:
            held = readings.get(id(d.parts[0]))
            if not held or not held.held:
                continue
            if on := [o.word for o in named if o.word in against]:
                keep(d, ReadCalculation(why="ambiguous_dependency", detail=on))
            elif of := [o.word for o in named if over_many(held, o)]:
                lacks = [CalculationLack(name=word, why="operation") for word in of]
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
