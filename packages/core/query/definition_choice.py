"""Which definition of a word a question means: a document's, or the data's metric
(knowledge/document_definitions.py).

While the project has not decided between a document's definition of a word and a
metric's it was found to differ from (a confirmed conflict: by structure, the decision
card it holds, or by the calculation it is read into, metrics_told), a question saying the
word whose spec computes that metric's figure (the metric, or its column) is asked back, and
so is one whose spec keeps the metric's rows for another figure where the document's word
names other rows (metrics_told.names_other_rows), as one word naming two metrics is
(metric_choice): never answered from the data's definition alone. Its options differ in
their answers: a metric equivalent to the document's definition (by structure, or
measured equal) is not an option of its own but said with the document's, and metrics
of one structure are one option. Not asked when the spec computes a figure equivalent to
the document's, when a person's term defines the word (an earlier answer to this very
question becomes one, query/terms.term_from_option), or when the definition's
comparison is pending: then the answer says a document defines the word too
(document_definition_notes).
"""

import re
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel

from core.analysis.interpret import condition_key
from core.knowledge.definition_structure import StructuredDefinition, described, places_of
from core.knowledge.document_definitions import (
    FORMULA_NAME,
    Canon,
    DocumentDefinition,
    _compact,
    _variants,
    called,
    canonical,
    concept_names,
    figured,
    named,
    of_document,
    one_passage,
    said_at,
    together,
)
from core.knowledge.json_columns import field_columns, field_of
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge, TermKnowledge, TermRef
from core.knowledge.name_collisions import names_of
from core.knowledge.semantics import _norm
from core.knowledge.written_formula import formula_said
from core.query.asked_words import asked
from core.query.held import HeldDefinition, class_name
from core.query.metric_choice import metric_option
from core.query.notes import Note, note
from core.query.over_columns import INNER_NAME
from core.query.spec import (
    Clarification,
    Condition,
    ConditionTree,
    Dimension,
    Expression,
    InnerQuery,
    Measure,
    MeasureCompare,
    Moment,
    OneRow,
    Option,
    QuerySpec,
    RowsIn,
    made_from,
)

# The options a question back offers at most (grounded_options keeps four).
_DOCUMENTS_SHOWN = 2


def _read(spec: QuerySpec) -> tuple[set[str], set[tuple[str, str]]]:
    """The metrics the spec reads, and the columns its measures read (table, column), its
    own and inner: what it computes. A condition's column is no figure computed: a
    question held to one customer (customerid = …) read as computing a count of
    customers, and a document's definition of 캠페인 was asked of a question computing
    an update rate (2026-11-30)."""
    queries: list[QuerySpec | InnerQuery] = [spec, *([spec.over] if spec.over else [])]
    measures = [m for q in queries for m in q.measures]
    metrics = {m.metric for m in measures if m.metric}
    columns = {(m.table, m.column) for m in measures if m.table and m.column}
    return metrics, columns


def _computes(m: MetricKnowledge, metrics: set[str], columns: set[tuple[str, str]]) -> bool:
    return m.id in metrics or (
        m.target_column is not None and (m.table, m.target_column) in columns
    )


def _keeps(m: MetricKnowledge, spec: QuerySpec) -> bool:
    """Whether a figure or a list of the spec is of the rows the metric's own conditions keep:
    the word read as the metric has it, whatever is asked of them ("the average weight of the
    damaged crates", kept by the metric's mark)."""

    def every(conditions: Iterable[Condition | ConditionTree]) -> Iterator[Condition]:
        for c in conditions:
            if isinstance(c, Condition):
                yield c
            else:
                yield from every(c.all_of)

    own = {condition_key(f) for f in m.filters}
    queries: list[QuerySpec | InnerQuery] = [spec, *([spec.over] if spec.over else [])]
    # Those of each figure, or of the rows listed where there is none.
    kept = [[*q.filters, *x] for q in queries for x in [y.filters for y in q.measures] or [[]]]
    return bool(own) and any(
        own <= {condition_key(c) for c in every(each) if c.table == m.table} for each in kept
    )


def _structure(m: MetricKnowledge) -> tuple[object, ...]:
    filters = sorted((f.column, f.op, str(f.value)) for f in m.filters)
    return (m.table, m.aggregation, m.target_column, tuple(filters), m.divide_by)


def _document_option(
    snapshot: KnowledgeSnapshot, definition: DocumentDefinition, same: list[MetricKnowledge]
) -> Option:
    """A document's definition of a word a metric defines otherwise. One read into a calculation
    carries it, the person's once picked (terms.term_from_option)."""
    name = definition.document_name or definition.document_id
    alike = ", ".join(m.label for m in same)
    read = definition.calculation and definition.calculation.held
    held = _executable(snapshot, definition) if read else None
    return Option(
        label=asked("document_definition", options="", word=name)[:120],
        description=(
            definition.meaning + (asked("same_definition", options="", word=alike) if alike else "")
        )[:300],
        meaning=f"'{definition.word}'은(는) {of_document(definition)} 정의: {definition.meaning}",
        held=held.model_dump(mode="json") if held is not None else None,
        documents=[definition.document_id],
    )


def defined_words(snapshot: KnowledgeSnapshot) -> set[str]:
    """The words (canonical) a person's term defines, and a document's a person adopted;
    one read in as a term of this question (document_terms) does not stand for one."""
    canon = canonical(snapshot)
    return {
        canon(w)
        for t in snapshot.terms
        if not t.source.startswith("document:") or t.document_definition is not None
        for w in [t.term, *t.synonyms]
        if w.strip()
    }


def _listed_classification(question: str, subject: str) -> bool:
    """A category report that lists the short subject as a separate output."""
    if re.search(
        r"\b(?:don't|do not|never|without|instead of)\s+"
        r"(?:categorizing|classifying|categorize|classify)\b",
        question,
        re.I,
    ):
        return False
    for sentence in re.split(r"[.!?;\n]", question):
        if re.search(r"\b(?:omit|exclude|skip|remove|not|without|ignore)\b", sentence, re.I):
            continue
        if re.search(
            rf"(?:,\s*(?:and\s+)?|\b(?:show|include|display|return)\s+(?:the\s+)?)"
            rf"{re.escape(subject)}\s*(?=,|$)",
            sentence.strip(),
            re.I,
        ):
            return True
    return False


def _held_by_word(
    snapshot: KnowledgeSnapshot, question: str
) -> list[tuple[str, list[DocumentDefinition]]]:
    """The documents' definitions of each word the question says (as the knowledge names
    it), none a person's term defines (defined_words), nor what a rule says of a word another
    document defines (DocumentDefinition.of_another)."""
    definitions: list[DocumentDefinition] = snapshot._document_definitions
    if not definitions or not question:
        return []
    canon = canonical(snapshot)
    defined = defined_words(snapshot)
    valid = {m.id: m for m in snapshot.metrics if m.status == "valid"}
    by_word: dict[str, list[DocumentDefinition]] = defaultdict(list)
    for d in definitions:
        if not d.of_another:
            by_word[canon(d.word)].append(d)
    classify = re.search(r"\b(?:categorizing|classifying|categorize|classify)\b", question, re.I)
    names = concept_names(snapshot)  # once for every word, not once for each
    spans = []
    for word, held in by_word.items():
        if word in defined:
            continue
        named = [valid[i] for d in held for i in [*d.metrics, *d.pending] if i in valid]
        # Said as a word of the question (said_at: at its edges, a particle after it), or
        # as a name of a metric it is held against.
        # By any form a text says it by ("Confirmation Confidence Score (CCS)": "CCS"), and
        # by its name in the question's language.
        places = [said_by_name(snapshot, d, question, names=names) for d in held]
        own = max((at for at in places if at), key=lambda at: at[1] - at[0], default=None)
        if own is None and classify and held[0].read_as_words:
            base = held[0].word.removesuffix(" Classification")
            if base != held[0].word and len(base.split()) >= 2:
                key = canon(base)
                competing = key in defined or any(
                    other != word and other.startswith(key) for other in by_word
                )
                if (
                    not competing
                    and not any(canon(n) == key for m in valid.values() for n in names_of(m))
                    and _listed_classification(question, base)
                ):
                    own = said_at(snapshot, base, question, exact=True)
        by_name = [
            at
            for n in (n for m in named for n in names_of(m))
            if (at := said_at(snapshot, n, question, exact=True)) is not None
        ]
        if own is not None:
            spans.append((own, True, word, held))
        elif by_name:
            spans.append((max(by_name, key=lambda a: a[1] - a[0]), False, word, held))

    def beaten(at: tuple[int, int], mine: bool) -> bool:
        """Said inside another word's span (품질 이슈 in 품질 이슈 건), or on the same one
        that another says as its own word."""
        return any(
            o[0] <= at[0] and at[1] <= o[1] and (o != at or (theirs and not mine))
            for o, theirs, _, _ in spans
        )

    return [(word, held) for at, mine, word, held in spans if not beaten(at, mine)]


def _against_metrics(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str
) -> Iterator[tuple[list[DocumentDefinition], list[MetricKnowledge], list[MetricKnowledge]]]:
    """Each word the question says whose documents' definitions, undecided, conflict with a
    figure the spec computes: those definitions, the metrics of them it computes, and those
    they are equivalent to (computing none of which)."""
    from core.query.metrics_told import as_documented, names_other_rows

    valid = {m.id: m for m in snapshot.metrics if m.status == "valid"}
    metrics_read, columns_read = _read(spec)
    for _, held in _held_by_word(snapshot, question):
        conflicting = [
            valid[i] for i in dict.fromkeys(i for d in held for i in d.metrics) if i in valid
        ]
        same = [
            valid[i] for i in dict.fromkeys(i for d in held for i in d.equivalent) if i in valid
        ]
        computed = [
            m
            for m in conflicting
            if _computes(m, metrics_read, columns_read)
            or (_keeps(m, spec) and any(names_other_rows(snapshot, d, m) for d in held))
        ]
        if (
            computed
            and not any(_computes(m, metrics_read, columns_read) or _keeps(m, spec) for m in same)
            and not any(as_documented(snapshot, spec, d, computed) for d in held)
        ):
            yield held, computed, same


def asked_about(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str
) -> Callable[[str], bool]:
    """Whether a word is one whose meaning is asked back of `spec` (definition_choice): a spec
    computing its metric is not refused for passing over what its document says."""
    canon, found = canonical(snapshot), _against_metrics(snapshot, spec, question)
    words = {canon(d.word) for held, _, _ in found for d in held}
    return lambda word: canon(word) in words


def definition_choice(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str | None = None
) -> Clarification | None:
    """The question to ask back when the question says a word whose document definition
    a figure the spec computes conflicts with, undecided (module docstring); else None."""
    for held, computed, same in _against_metrics(snapshot, spec, question or ""):
        # The documents' definitions the conflict is with (one pending of its comparison
        # is no option: what it means is not known).
        confirmed = [d for d in held if d.metrics]
        written = confirmed[0].word.strip()
        # One option per definition: two read as one structure are one.
        distinct: dict[str, DocumentDefinition] = {}
        for d in confirmed:
            read = StructuredDefinition.model_validate(d.structure) if d.structure else None
            distinct.setdefault(_way(snapshot, read) if read else _norm(d.meaning), d)
        meanings = list(distinct.values())[:_DOCUMENTS_SHOWN]
        # One option per answer: metrics of one structure are one.
        by_structure: dict[tuple[object, ...], MetricKnowledge] = {}
        for m in computed:
            by_structure.setdefault(_structure(m), m)
        shown = list(by_structure.values())
        if spec.period is not None or spec.period_relative is not None:
            # A question of a period: the figures that can read it are the options; one
            # of no time is no answer to it.
            shown = [m for m in shown if m.time_column] or shown
        options = [
            *(_document_option(snapshot, d, same) for d in meanings),
            *(metric_option(snapshot, written, m) for m in shown),
        ]
        return Clarification(
            kind="choice",
            term=written,
            question=asked("definition", word=written, options=", ".join(o.label for o in options)),
            options=options,
        )
    return None


def document_definition_notes(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str
) -> list[Note]:
    """What an answer says of a document defining a word it says, when the figure it
    computes is one the definition's comparison is pending of: the document and its
    definition beside the metric's answer (figure.document_definition), never of one that
    computes what the document says."""
    from core.query.metrics_told import as_documented

    valid = {m.id: m for m in snapshot.metrics if m.status == "valid"}
    metrics_read, columns_read = _read(spec)
    said = []
    for _, held in _held_by_word(snapshot, question):
        for d in held:
            open_ = [valid[i] for i in d.pending if i in valid]
            if any(_computes(m, metrics_read, columns_read) for m in open_) and not as_documented(
                snapshot, spec, d, open_
            ):
                found = note(
                    "figure.document_definition",
                    word=d.word,
                    document=d.document_name or d.document_id,
                    definition=d.meaning[:200],
                )
                if found not in said:
                    said.append(found)
    return said


def _usable(snapshot: KnowledgeSnapshot, question: str) -> list[DocumentDefinition]:
    """The documents' usable definitions (of no metric's word, read whole onto the
    catalog) of the words the question says, one per word. A word the documents define
    as two different structures (Failed: a snapshot not made, in one service's pages; a
    profile not pushed, in another's) is read with neither: which is meant is the
    question's to say, never the first listed (2026-12-01: the first was taken, and a
    question set to be asked which service was answered with one of them). A code list
    of the word is a meaning too: one naming another column's code (Failed as a diagnostic
    log's state, beside Failed as a device's) is a second one, and the word is read with
    neither (2026-12-01: the code list was not counted, and the device's was taken)."""
    found = (_as_structured(snapshot, held) for _, held in _held_by_word(snapshot, question))
    return [d for d in found if d is not None]


def _as_structured(
    snapshot: KnowledgeSnapshot, held: Sequence[DocumentDefinition]
) -> DocumentDefinition | None:
    """The one structure the definitions of a word are read as (_usable), or None: none where
    another document's words are computed, which the two are then held together by (_in_words)."""
    from core.knowledge.definition_structure import StructuredDefinition

    # One of codes alone (its code_labels, no rows counted) is shown as value labels
    # (with_document_labels), no term; but where they name none, the word is its column.
    usable = _counted(held) or [
        d for d in held if d.usable and d.structure and _names_no_code(d.structure)
    ]
    if _computed_elsewhere(snapshot, usable, held):
        return None
    ways = {_way(snapshot, StructuredDefinition.model_validate(d.structure)) for d in usable}
    codes = [d.structure for d in held if d.usable and d.structure and _codes_alone(d.structure)]
    if len(ways) == 1 and all(_codes_within(c, usable[0].structure) for c in codes):
        return usable[0]
    return None


def _computed_elsewhere(
    snapshot: KnowledgeSnapshot,
    whole: Sequence[DocumentDefinition],
    held: Sequence[DocumentDefinition],
) -> bool:
    """Whether what another document than one that says a word whole by its sentence says of it in
    words is computed (_executable): given beside, that would stand under the first one's name."""
    computed = _computed_by(snapshot, held) if whole else set()
    return bool(computed) and len(computed | {d.document_id for d in whole}) > 1


def _computed_by(snapshot: KnowledgeSnapshot, held: Sequence[DocumentDefinition]) -> set[str]:
    """The documents whose words of a word are computed, where more than one says it."""
    if len({d.document_id for d in held}) < 2:
        return set()
    return {d.document_id for d in held if _read_in_words(d) and _executable(snapshot, d)}


def _counted(held: Sequence[DocumentDefinition]) -> list[DocumentDefinition]:
    """Of a word's definitions, those whose structure says what the word is on the catalog."""
    return [d for d in held if d.usable and d.structure and not _no_reading(d.structure)]


def _way(snapshot: KnowledgeSnapshot, structure: StructuredDefinition) -> str:
    """The structure as it reads, one per row counted written either way (a count of the
    rows, a distinct count of its one-column key: compare's same row count): 2026-12-01, a
    document's 주요 장르 written both ways was read as two definitions and dropped. What it
    names beside what it counts tells no two apart: the class a rule puts its rows in is the
    word, and a code's name is its column's (with_document_labels). 2026-12-24: a class said
    once as a definition and once as a rule was read with neither."""
    from core.knowledge.definition_structure import _counts_rows, structure_key

    is_column = "" if structure.aggregation else str(places_of(structure))
    structure = structure.model_copy(update={"assigns": "", "code_labels": []})
    if (
        structure.table
        and structure.aggregation
        and _counts_rows(snapshot, structure.table, structure.aggregation, structure.column)
    ):
        structure = structure.model_copy(update={"aggregation": "count", "column": None})
    return structure_key(structure) + is_column


def _codes_within(codes: dict[str, Any], reading: dict[str, Any] | None) -> bool:
    """Whether each code a code list labels is one the reading counts by or labels (the
    same table, column and value): the same meaning, said as a code."""

    def at(items: list[dict[str, Any]]) -> set[tuple[str, str, str]]:
        # A condition's list (in) holds each of its values.
        return {
            (i["table"], i["column"], str(v).casefold())
            for i in items
            for v in (i["value"] if isinstance(i["value"], list) else [i["value"]])
        }

    reading = reading or {}
    held = at(reading.get("conditions") or []) | at(reading.get("code_labels") or [])
    return at(codes.get("code_labels") or []) <= held


def _no_reading(structure: dict[str, Any]) -> bool:
    """A structure no question is read with as a word's definition: a code list
    (_codes_alone), or a rule of the relation an attribute is read through, counting
    nothing (its reads: route_rules applies them)."""
    return _codes_alone(structure) or (bool(structure.get("reads")) and not structure.get("table"))


def _codes_alone(structure: dict[str, Any]) -> bool:
    """A structure that lists a column's codes and counts nothing (no table, or no
    aggregation): a code list, not a rule a question is read with."""
    return bool(structure.get("code_labels")) and not (
        structure.get("table") and structure.get("aggregation")
    )


def _names_no_code(structure: dict[str, Any]) -> bool:
    """A code list that calls each code by itself ("a view is one of Sea, Garden"): beside
    its column it says nothing (shown_values.column_labels), nor which column the word is."""
    return _codes_alone(structure) and all(
        str(c["value"]).strip().casefold() == str(c.get("label", "")).strip().casefold()
        for c in structure["code_labels"]
    )


def _listings(snapshot: KnowledgeSnapshot, question: str) -> list[DocumentDefinition]:
    """The documents' definitions of a list of figures (members) whose words the question
    says, one per word: a word two documents list otherwise, or that one lists and another
    computes, is read with neither."""
    found = []
    for _, held in _held_by_word(snapshot, question):
        listing = [d for d in held if d.usable and d.members]
        if _computed_elsewhere(snapshot, listing, held):
            continue
        if listing and all(d.members == listing[0].members for d in listing):
            found.append(listing[0])
    return found


def _listing_term(snapshot: KnowledgeSnapshot, d: DocumentDefinition) -> TermKnowledge:
    """A list of figures as a question's term: each figure the metric it names, or the
    document's own definition of it read onto the catalog (_listing_read)."""
    read, refers = _listing_read(snapshot, d)
    return TermKnowledge(
        term=d.word,
        synonyms=[*d._names],
        meaning=f"자료 기준(미승인), {of_document(d)} 정의: {d.meaning} {read}",
        refers=refers,
        source=f"document:{d.document_id}",
        added_by="document",
        added_at=datetime.now(UTC),
    )


def _figures_defined(snapshot: KnowledgeSnapshot) -> dict[str, DocumentDefinition]:
    """The documents' definitions a list of figures may name, by their word (canonical)."""
    return {
        canonical(snapshot)(x.word): x
        for x in snapshot._document_definitions
        if x.usable and x.structure
    }


def _listed(snapshot: KnowledgeSnapshot, d: DocumentDefinition) -> list[DocumentDefinition]:
    """The definitions whose words a list of figures is read with (_listing_read)."""
    metrics, own = {m.id for m in snapshot.metrics}, _figures_defined(snapshot)
    of = (
        own.get(canonical(snapshot)(member.get("definition", "")))
        for member in d.members
        if member.get("metric", "") not in metrics
    )
    return [x for x in of if x is not None]


def _listing_read(snapshot: KnowledgeSnapshot, d: DocumentDefinition) -> tuple[str, list[TermRef]]:
    """What a list of figures reads (each figure the metric it names, or the document's own
    definition of it read onto the catalog), and the tables and columns it refers to."""
    metrics = {m.id: m for m in snapshot.metrics}
    own = _figures_defined(snapshot)
    said, refers = [], []
    for member in d.members:
        if (m := metrics.get(member.get("metric", ""))) is not None:
            said.append(f"{member['word']} = 지표 {m.id}({m.label or m.name})")
            refers.append(TermRef(table=m.table))
        elif (x := own.get(canonical(snapshot)(member.get("definition", "")))) is not None:
            structure = StructuredDefinition.model_validate(x.structure)
            said.append(
                f"{member['word']} = 문서 정의: {x.meaning} "
                f"[카탈로그로: {described(snapshot, structure)}]"
            )
            refers += _refers(structure)
    return (
        f"[이 말이 고르는 수치 {len(said)}개, 각각 하나의 측정으로: {'; '.join(said)}]",
        list({(r.table, r.column): r for r in refers}.values()),
    )


# How deep a formula's reader is given the formulas its words name (CCS of SNQI of ...):
# what an answer is read with to this depth (core.query.definitions_read), its composition
# by code to any (core.query.document_held).
FORMULA_DEPTH = 3


def formulas_of(snapshot: KnowledgeSnapshot, question: str) -> list[DocumentDefinition]:
    """The documents' formulas (DocumentDefinition.named) of the words the question says,
    one per word (a word two documents write otherwise is read with neither), and those
    their own words name in turn, FORMULA_DEPTH deep: a figure the document builds of
    another ("CCS = ... x SNQI weight") is read with that one's formula too."""
    said, built_on = _formula_reading(snapshot, question)
    return [*said, *built_on]


def _formula_reading(
    snapshot: KnowledgeSnapshot, question: str
) -> tuple[list[DocumentDefinition], list[DocumentDefinition]]:
    """_formulas apart: those of the words the question says, and those found in their
    words after."""
    held: list[DocumentDefinition] = snapshot._document_definitions
    found: list[DocumentDefinition] = []
    words: set[str] = set()
    for word, defined in _held_by_word(snapshot, question):
        if (stated := _in_words(snapshot, defined)) is not None:
            found.append(stated)
            words.add(word)
    said = len(found)
    every = [d for d in held if _read_in_words(d) and not d.of_another] if found else []
    if not every:
        return found, []
    canon, names = canonical(snapshot), concept_names(snapshot)
    for _ in range(FORMULA_DEPTH):
        meanings = " ".join(d.meaning for d in found)
        more = [
            d
            for d in every
            if canon(d.word) not in words
            and definition_said_at(snapshot, d.word, meanings, names=names) is not None
        ]
        if not more:
            break
        for d in more:
            if canon(d.word) not in words:
                words.add(canon(d.word))
                same = [o for o in more if canon(o.word) == canon(d.word)]
                found.append(as_stated(same, held) or d)
    return found[:said], found[said:]


def _read_in_words(d: DocumentDefinition) -> bool:
    """A definition a question is given as its document's words (formulas_of)."""
    return bool(d.named or d.read_as_words) and not d.usable and not d.structure


def _in_words(
    snapshot: KnowledgeSnapshot, defined: Sequence[DocumentDefinition]
) -> DocumentDefinition | None:
    """What the definitions of a word say together, given as its document's words: of those
    read so (_read_in_words), and of those read as structures where they are more than one and
    one document says them as one (as_stated). Each hid the other, and a question saying the
    word was given nothing its document says of it (2026-12-24: one sentence says what a late
    stay is, the next that the rooms of one booking count once). Two documents' are not one,
    however alike their words, but where each was read to one thing (definition_meaning.
    one_of_documents): each means its own columns (_usable), and one sentence in both is
    counted otherwise by the rules of each. One that says it whole by its
    sentence is held against what another's words are computed by as well, and is given with it
    or not at all: the calculation of the one stood under the name of the other (2026-12-27)."""
    from core.query.definition_meaning import one_of_documents

    held: list[DocumentDefinition] = snapshot._document_definitions
    said = [d for d in defined if _read_in_words(d)]
    whole = [*_counted(defined), *(d for d in defined if d.usable and d.members)]
    # A code list of the word is one more thing said of it, a route rule is not.
    every = [
        d for d in defined if read_as_term(d) or (d.usable and _codes_alone(d.structure or {}))
    ]
    if _computed_elsewhere(snapshot, whole, defined):
        one = one_of_documents(snapshot, every, held)
        return one and one.model_copy(update={"usable": False, "structure": None})
    if _counted(defined) and _as_structured(snapshot, defined) is None:
        single = len({d.document_id for d in every}) == 1
        if single and (stated := as_stated(every, held)) is not None:
            return stated.model_copy(update={"usable": False, "structure": None})
    if len(_computed_by(snapshot, said)) > 1:
        return one_of_documents(snapshot, said, held)
    return as_stated(said, held)


def as_stated(
    defined: Sequence[DocumentDefinition], every: Sequence[DocumentDefinition] = ()
) -> DocumentDefinition | None:
    """The definitions of one word as the one they state, or None where they are not one:
    two documents, or two passages of one, write it otherwise, and which is meant is the
    question's to say, never the first listed. What one passage states of a word in several
    sentences (a formula, and the numbers a factor of it takes) is one definition said in
    all of them: held as two, each hid the other, and a question naming a figure its glossary
    writes whole was answered that no document defines it (2026-12-23). So is what several
    passages of it say, where its calculation was read of all of them as one (_read_as_one),
    those of `every` definition that say the word by a structure among them; and a rule that
    puts more rows in the word's class ("one of no channel is a walk-in"), wherever it is said."""
    if not defined:
        return None
    first = defined[0]
    if all(prose_of(d) == prose_of(first) for d in defined):
        return first
    if len({d.document_id for d in defined}) > 1:
        return None
    own = [d for d in defined if not d.by_rule]
    as_one = not own or one_passage(own) or _read_as_one(defined, every)
    return together(defined) if as_one else None


def _read_as_one(
    defined: Sequence[DocumentDefinition], every: Sequence[DocumentDefinition]
) -> bool:
    """Whether a calculation is held with each of a word's definitions that was read of these
    and no others: two readings of it did what every one of them says, none against another
    (core.query.document_calculation)."""
    from core.query.document_calculation import one_word, said_by
    from core.query.document_held import document_id

    said = said_by([*defined, *(o for o in every if one_word(o, defined[0]))])
    return all(
        d.calculation is not None
        and d.calculation.held is not None
        and d.calculation.written_with.get(document_id(d.document_id, d.word)) == said
        for d in defined
    )


def words_to_find_by(snapshot: KnowledgeSnapshot, question: str) -> str:
    """What the tables of a question are found by: its own words, and the rules of a document
    it names (DocumentDefinition.rules), which say what its words do not (the readings "Plan
    B" is scored by). The question alone where it names none."""
    rules = [d.meaning for d in formulas_of(snapshot, question) if d.rules]
    return "\n\n".join([question, *rules])


def prose_of(d: DocumentDefinition) -> str:
    return " ".join(d.meaning.casefold().split())


def word_forms(word: str) -> list[str]:
    """A word and the forms a text says it by: "Confirmation Confidence Score (CCS)" by
    itself, "Confirmation Confidence Score" and "CCS"."""
    found = [word]
    head, _, rest = word.partition("(")
    inner = rest.split(")", 1)[0].strip() if rest else ""
    if head.strip() and inner:
        found += [head.strip(), inner]
    return [f for f in dict.fromkeys(found) if len(f) >= 2]


_SLOPE = re.compile(r"([A-Z][A-Z0-9]{1,8})[-\u2013]([A-Z][A-Z0-9]{1,8}) Regression Slope")


def definitions_said(
    snapshot: KnowledgeSnapshot, words: Iterable[str], *, as_written: bool = False
) -> Callable[[str], list[str]]:
    """Which of `words` a text says (definition_said_at), in their order: of many words, or
    in many texts. How each may be written is worked out once, and a text is read only for
    those whose letters it holds. `as_written`: by the word alone, and by no other name a
    concept has for it."""
    names = {} if as_written else concept_names(snapshot)
    written: dict[str, set[str]] = {}
    for word in dict.fromkeys(words):
        if word.strip():
            forms = {v for form in word_forms(word) for v in _variants(snapshot, form, names)}
            # A slope is said in another order than its letters'.
            written[word] = set() if _SLOPE.fullmatch(word) else {_compact(v) for v in forms}

    def said(text: str) -> list[str]:
        letters = _compact(text)
        return [
            word
            for word, forms in written.items()
            if (not forms or any(form in letters for form in forms))
            and definition_said_at(snapshot, word, text, names=names) is not None
        ]

    return said


def definition_said_at(
    snapshot: KnowledgeSnapshot,
    word: str,
    text: str,
    *,
    names: dict[str, set[str]] | None = None,
) -> tuple[int, int] | None:
    """Where any spelling of a document definition appears in text.

    Keep the final S of a confirmed initialism: the alias ORS of Output Range
    Score is distinct from OR. Other names keep their normal singular forms.
    """
    head, _, rest = word.partition("(")
    alias = rest.partition(")")[0].strip()
    initials = "".join(w[0].upper() for w in re.findall(r"[a-zA-Z]+", head))
    for form in word_forms(word):
        exact = form == alias and alias.endswith("S") and alias == initials
        at = said_at(snapshot, form, text, exact=exact, names=names)
        if at is not None:
            return at
    # In a named Y-X slope the order matters: the slope of X on Y is different.
    metric = _SLOPE.fullmatch(word)
    if metric and metric[1] != metric[2]:
        y, x = map(re.escape, metric.groups())
        mention = re.search(
            rf"\bregression slope (?:of|for) {y} (?:versus|vs\.?|on|against) {x}\b",
            _norm(text),
            re.I,
        )
        if mention:
            return mention.span()
    return None


def said_by_name(
    snapshot: KnowledgeSnapshot,
    d: DocumentDefinition,
    text: str,
    *,
    names: dict[str, set[str]] | None = None,
) -> tuple[int, int] | None:
    """Where a question says a definition by any of its names (called): its document's word,
    or the same word in another of the project's languages; the longest such place."""
    found = [definition_said_at(snapshot, name, text, names=names) for name in called(d)]
    return max((at for at in found if at), key=lambda at: at[1] - at[0], default=None)


def referred(snapshot: KnowledgeSnapshot, spec: BaseModel | None) -> list[DocumentDefinition]:
    """The documents' definitions a spec already written refers to by id: what a question
    changing that answer is read with, whether or not it says their words. The spec it
    changes holds their ids alone, and a turn without them was refused for a definition
    the conversation did not hold, or asked the person for what the document says
    (2026-12-23: "add a percentile column" to an answer by a glossary's score). Of a word
    stated twice, the one its question was read with (as_stated, _as_structured). One of a
    word the person has since defined is theirs now."""
    from core.query.document_held import document_id, document_ids

    ids = document_ids(spec)
    if not ids:
        return []
    canon, defined = canonical(snapshot), defined_words(snapshot)
    stated: dict[str, list[DocumentDefinition]] = defaultdict(list)
    for d in snapshot._document_definitions:
        if (by := document_id(d.document_id, d.word)) in ids and canon(d.word) not in defined:
            stated[by].append(d)
    found = []
    for held in stated.values():
        structured = _as_structured(snapshot, held)
        # One of a structure is computed by id only where its calculation is held too.
        by_id = structured is not None and structured.calculation and structured.calculation.held
        words = None if by_id else _in_words(snapshot, held)
        if (d := words or structured) is not None:
            found.append(d)
    return found


def said_in_replies(
    snapshot: KnowledgeSnapshot, replies: Iterable[str]
) -> list[DocumentDefinition]:
    """The documents' definitions the person's replies to a question back say by name, each
    read as one the question says is: "by Realised Rate" answers what is meant with a word
    the documents define, and the question it answers says none of it. Of a word the person
    defined themselves, theirs is the reading (defined_words)."""
    found: dict[tuple[str, str], DocumentDefinition] = {}
    for said in dict.fromkeys(replies):
        for d in [
            *_listings(snapshot, said),
            *_usable(snapshot, said),
            *formulas_of(snapshot, said),
        ]:
            found.setdefault((d.document_id, d.word), d)
    return list(found.values())


def document_terms(
    snapshot: KnowledgeSnapshot, question: str, also: Sequence[DocumentDefinition] = ()
) -> list[TermKnowledge]:
    """The documents' definitions a question saying their words is read with, as terms
    of that question only: source-based, not approved (자료 기준, 미승인), each its
    document's words and the structure it was read as (what the paths count by); a list
    of figures, each figure it names (_listing_term); a formula, its words and the columns
    it names (_formulas). `also`: those the answer it changes was read with (referred), and
    those the person's replies say (said_in_replies). One of each name (_one_a_name)."""
    terms = [_listing_term(snapshot, d) for d in _listings(snapshot, question)]
    terms += [_structured_term(snapshot, d) for d in _usable(snapshot, question)]
    terms += [_formula_term(d) for d in formulas_of(snapshot, question)]
    said = {t.term for t in terms}
    for d in also:
        if d.word not in said:
            said.add(d.word)
            if d.usable and d.members:
                terms.append(_listing_term(snapshot, d))
            elif d.usable and d.structure is not None:
                terms.append(_structured_term(snapshot, d))
            else:
                terms.append(_formula_term(d))
    return _one_a_name(terms)


def _one_a_name(terms: Sequence[TermKnowledge]) -> list[TermKnowledge]:
    """`terms`, those of one name as one: the structure a word is counted by, then what is
    said of it in words. A question keeps the last term of a name (edit.TermAdd), and a
    sentence beside the structure took its place."""
    found: dict[str, TermKnowledge] = {}
    for t in terms:
        first = found.get(t.term.casefold())
        if first is not None:
            refers = {(r.table, r.column): r for r in [*first.refers, *t.refers]}
            t = first.model_copy(
                update={
                    "meaning": f"{first.meaning} 그리고 {t.meaning}",
                    "synonyms": list(dict.fromkeys([*first.synonyms, *t.synonyms])),
                    "refers": list(refers.values()),
                }
            )
        found[t.term.casefold()] = t
    return list(found.values())


def _structured_term(snapshot: KnowledgeSnapshot, d: DocumentDefinition) -> TermKnowledge:
    return document_term(
        snapshot, d, added_by="document", at=datetime.now(UTC), said="자료 기준(미승인)"
    )


def _formula_term(d: DocumentDefinition) -> TermKnowledge:
    said = "문서가 정한 규칙 전체(원문)" if d.rules else "정의(식)"
    return TermKnowledge(
        term=d.word,
        synonyms=[*(f for f in word_forms(d.word) if f != d.word), *d._names],
        meaning=f"자료 기준(미승인), {of_document(d)} {said}: {formula_words(d)}",
        refers=[TermRef(table=t, column=c) for t, c in d.named],
        source=f"document:{d.document_id}",
        added_by="document",
        added_at=datetime.now(UTC),
        documents=d.stated_in,
    )


# A formula as its document writes it, beside the reading's words of it: what a reading of
# the question is given (written_formula.formula_said).
_AS_WRITTEN = "{meaning} 원문 식: {formula}"


def formula_words(d: DocumentDefinition, most: int | None = None) -> str:
    """A formula's words for a reading (document_terms, formula_repair): its document's
    meaning, and where its segment writes the formula (DocumentDefinition.formula) that
    line as written and the order of its computation (formula_said). `most`: the meaning
    cut to that many characters, the formula never."""
    meaning = d.meaning if most is None else d.meaning[:most]
    if not d.formula:
        return meaning
    return _AS_WRITTEN.format(meaning=meaning, formula=formula_said(d.formula))


def definitions_given(
    snapshot: KnowledgeSnapshot,
    question: str,
    also: Sequence[DocumentDefinition] = (),
    *,
    prior: BaseModel | None = None,
    replies: Sequence[str] = (),
) -> list[tuple[DocumentDefinition, bool]]:
    """The documents' definitions a question is given (document_terms, `also` among them), and
    those of the terms adopted from one that it says (_adopted_said), each with whether its own
    word is said: a list's figures and the parts of a formula are found in what another says."""
    from core.query.document_held import document_ids

    listed = [*_listings(snapshot, question), *(d for d in also if d.members)]
    formulas, built_on = _formula_reading(snapshot, question)
    prior_ids, texts = {*document_ids(prior)}, (question, *replies)
    adopted = {
        (d.document_id, d.word)
        for t in snapshot.terms
        if t.document_definition is not None
        and (d := _adopted_said(snapshot, t, texts, prior_ids)) is not None
    }
    theirs = [
        d for d in snapshot._document_definitions if (d.document_id, d.word) in adopted and d.usable
    ]
    said = [*also, *listed, *_usable(snapshot, question), *formulas, *theirs]
    found = [x for d in listed for x in _listed(snapshot, d)]
    return [*((d, True) for d in said), *((d, False) for d in [*found, *built_on])]


def _adopted_calculation(
    snapshot: KnowledgeSnapshot, term: TermKnowledge, texts: Sequence[str], prior_ids: set[str]
) -> DocumentDefinition | None:
    """Only the adopted copy may supply the calculation, never a namesake candidate."""
    stored = term.document_definition or {}
    if not (stored.get("formula") or (stored.get("calculation") or {}).get("held")):
        return None
    return _adopted_said(snapshot, term, texts, prior_ids)


def _adopted_said(
    snapshot: KnowledgeSnapshot, term: TermKnowledge, texts: Sequence[str], prior_ids: set[str]
) -> DocumentDefinition | None:
    """The document's definition a term was adopted from, where one of `texts` says it or the
    answer before was computed by it, and while the term is what that definition says still."""
    from core.query.document_held import document_id

    try:
        d = DocumentDefinition.model_validate(term.document_definition)
    except ValueError:
        return None
    # The names its document gives it stand among the term's (document_definitions.with_names).
    d._names = [*term.synonyms]
    if (
        term.term != d.word
        or term.source != f"document:{d.document_id}"
        or not any(
            other.document_id == d.document_id and other.word == d.word
            for other in snapshot._document_definitions
        )
        or (
            document_id(d.document_id, d.word) not in prior_ids
            and all(said_by_name(snapshot, d, text) is None for text in texts)
        )
    ):
        return None
    if d.structure and d.structure.get("mapped"):
        said = [
            document_term(
                snapshot, d, added_by=term.added_by, at=term.added_at, said="채택", earlier=earlier
            )
            for earlier in (False, True)
        ]
        if all((term.meaning, term.refers) != (each.meaning, each.refers) for each in said):
            return None
    elif term.meaning != d.meaning or term.refers:
        return None
    return d


def with_document_held(
    snapshot: KnowledgeSnapshot,
    question: str,
    also: Sequence[DocumentDefinition] = (),
    *,
    prior: BaseModel | None = None,
    replies: Sequence[str] = (),
) -> KnowledgeSnapshot:
    """The snapshot with each formula term of this question (document_terms, applied) given
    the executable definition its formula is minted into (core.query.document_held), where
    it is: the writer refers to it by id and the code computes it as written. One the
    formula is not minted for is given the calculation its analysis read its words into
    (DocumentDefinition.calculation), and one of neither is its words as before. An adopted
    one is given its own where the question, the person's `replies` or the answer it
    changes says it."""
    by_word = {d.word: d for d in also}
    by_word |= {d.word: d for d in formulas_of(snapshot, question)}
    by_word |= {
        d.word: d for d in _usable(snapshot, question) if d.calculation and d.calculation.held
    }
    from core.query.document_held import document_ids

    if not by_word and not any(t.document_definition for t in snapshot.terms):
        return snapshot
    prior_ids = set(document_ids(prior))
    if also:
        from core.query.document_held import document_id

        prior_ids.update(document_id(d.document_id, d.word) for d in also if d._weight)
    terms = []
    changed = False
    for t in snapshot.terms:
        d = (
            _adopted_calculation(snapshot, t, (question, *replies), prior_ids)
            if t.document_definition is not None
            else by_word.get(t.term)
        )
        held = None
        if d is not None and t.source.startswith("document:"):
            held = _executable(snapshot, d)
        if held is not None and t.held is None:
            t = t.model_copy(update={"held": held.model_dump(mode="json")})
            changed = True
        terms.append(t)
    if not changed:
        return snapshot
    kept = snapshot.model_copy(update={"terms": terms})
    kept._document_definitions = snapshot._document_definitions
    return kept


def _executable(snapshot: KnowledgeSnapshot, d: DocumentDefinition) -> HeldDefinition | None:
    """A document's definition as a spec computes it by id: its formula minted by code
    (document_held), else the calculation its words were read into (document_calculation).
    Of one said in several passages, that calculation alone: it was read of all of them, and
    a formula one of them writes says nothing of what the others leave out."""
    from core.query.document_calculation import as_read
    from core.query.document_held import minted

    # A name of a formula may be another definition's word (document_held: composed).
    others = getattr(snapshot, "_document_definitions", None) or []
    by_code = minted(snapshot, d, others).held if one_passage(d.parts) else None
    held = by_code or as_read(snapshot, d, others)
    if by_code or held is None or d.calculation is None:
        return held
    leans_on = d.calculation.leans_on
    if not d.calculation.not_in_it and not leans_on:
        return held
    # Who reads the whole data is given what the documents say of a day among their other rules
    # (KnowledgeSnapshot._document_rules), and no one else is.
    left = [r.says for r in d.calculation.not_in_it if snapshot._scoped or not r.of_day]
    return held.model_copy(update={"not_in_it": left, "leans_on": list(leans_on)})


def _refers(structure: StructuredDefinition, *, earlier: bool = False) -> list[TermRef]:
    """The columns a structure's rows are told by, each of its own table (`earlier`: as the
    counted table's, and none of the rows of another it requires: described); the table it
    counts where it is told by none."""
    each = {(c.table, c.column) for c in structure.conditions}
    each |= {(c.table, x) for c in structure.comparisons for x in (c.column, c.other)}
    if earlier:
        each = {(structure.table or "", column) for _, column in each}
    else:
        each |= {(c.table, c.column) for r in structure.related_rows for c in r.conditions}
    if not each and structure.aggregation is None and not earlier:
        each = set(places_of(structure))
    if not each and structure.table:
        return [TermRef(table=structure.table)]
    return [TermRef(table=table, column=column) for table, column in sorted(each)]


def document_term(
    snapshot: KnowledgeSnapshot,
    d: DocumentDefinition,
    *,
    added_by: str,
    at: datetime,
    said: str,
    earlier: bool = False,
) -> TermKnowledge:
    """A document's definition as a term: its words and the structure it was read as (what
    the paths count by), its refers that structure's columns. `said`: how it stands (자료
    기준(미승인) while a candidate, 채택 once adopted). One of no rows counted (a code list,
    a route rule) refers to nothing: its labels and reads are applied from the definition.
    `earlier`: as it was written before (described), to tell a term adopted then."""
    structure = StructuredDefinition.model_validate(d.structure) if d.structure else None
    if structure is None or structure.table is None:
        return TermKnowledge(
            term=d.word,
            synonyms=[*d._names],
            meaning=f"{said}, {of_document(d)} 정의: {d.meaning}",
            source=f"document:{d.document_id}",
            added_by=added_by,
            added_at=at,
        )
    return TermKnowledge(
        term=d.word,
        synonyms=[*d._names],
        meaning=(
            f"{said}, {of_document(d)} 정의: {d.meaning} "
            f"[카탈로그로: {described(snapshot, structure, earlier=earlier)}]"
        ),
        refers=_refers(structure, earlier=earlier),
        source=f"document:{d.document_id}",
        added_by=added_by,
        added_at=at,
    )


# The formula gate (answer._what_it_asks): a word the question says that a document
# defines as a formula is answered on the spec path only by a spec computing it; a reading
# that does not is sent back once, told which and what of it (formula_repair), then a later
# path, writing SQL with the formula, answers.


@dataclass(frozen=True)
class Uncomputed:
    """A formula the question says (_formulas) that the spec does not compute, and what of
    it: the columns it is built on that no part of the spec computing a number or a class
    reads (`unread`, one place of each name); none when it binds no column of the catalog
    and the spec does not say it read it (used_terms); or `asked`, a question back about
    its word, which the document defines. One the spec does not say it read that is no figure
    is asked of `once`: it says what a thing or a class is, and nothing of the spec can show
    that it is not followed ("the east hall", where a guide says what a hall is). What its
    writer, given its words, writes again stands; and so does what it wrote first, where the
    question does not say the word `itself` (_said_itself)."""

    definition: DocumentDefinition
    unread: tuple[str, ...] = ()
    asked: bool = False
    once: bool = False
    itself: bool = True
    # Of a document's rules (DocumentDefinition.rules), the numbers they state that no part
    # of the spec holds: a spec reading their columns may still leave a rule out.
    lacking: tuple[str, ...] = ()

    @property
    def id(self) -> str:
        """The definition's, by which its writer is known to have been told of it."""
        from core.query.document_held import document_id

        return document_id(self.definition.document_id, self.definition.word)


def formula_question(snapshot: KnowledgeSnapshot, question: str, spec: QuerySpec | None) -> str:
    """Which named formulas the written answer is for after an explicit change of report."""
    if not snapshot._document_definitions:
        return question
    from core.query.replaced_report import replacement

    revised = replacement(snapshot, question, spec)
    if revised:
        original, _ = _formula_reading(snapshot, question)
        if (
            original
            and not _usable(snapshot, question)
            and not _listings(snapshot, question)
            and not any(said_by_name(snapshot, d, revised) for d in original)
        ):
            return revised
    return question


def uncomputed_formulas(
    snapshot: KnowledgeSnapshot, question: str, spec: QuerySpec
) -> list[Uncomputed]:
    """The formulas the question says that `spec` does not compute: of an answerable spec,
    or of one asking back the word a document defines (by any form; that one, never
    asked). None of any other spec of no answer (a refusal, its parts, a question back
    about a word no document defines): its writer's, honoured as written (2026-12-06:
    a question back about a ratio no document defined, and refusals for want of data,
    were refused as formulas a later path writes).

    A formula is computed when each column it is built on is read by a part of the spec
    computing a number or a class (_computing_reads): the columns its own words name
    (_names), and those of the formulas its words name in turn (_built_on), so one naming
    no column itself ("High-Risk Data Flow: RES above 0.7") is computed of RES's. A
    name of two or three tables' columns is read in any one of them, a JSON column by any
    of its fields. One built on no column of the catalog (a formula in words: "the fault
    prediction score of the record with the fewest upkeep due days") binds nothing the code
    can hold the spec to: computed when the spec says it read it, one of its names among the
    used_terms a reading given the document's words as a term (document_terms) lists
    (_says_it_read), or when it reads each JSON field its words name by its key ("engauth <
    0.3 and tempinteractpat = 'Automated'": _fields_named), never refused for one it does
    not (a key is a word prose says too). One of those that says nothing the code can hold a
    spec to (_computed) is asked of once (Uncomputed.once). One whose word is the catalog's own
    name of a column, a JSON field or a group of fields (_describes) is the document's words on
    that column: held to nothing. A document's rules, asked by its name
    (DocumentDefinition.rules), are computed whole or not at all: by every column and every
    number they name, the spec saying it read them. One the spec refers to by id
    (with_document_held) is computed by the code as it is held, whatever else its words name
    (the column its rows are grouped by, a table), and so is the figure it is computed as by a
    metric that is the same, or written out by hand (metrics_told.as_documented). One whose
    word a metric defines otherwise, undecided, is no more the word than the metric is: a spec
    that computes the metric, or asks which is meant, is not refused for it
    (definition_choice)."""
    from core.query.document_held import document_id, document_ids
    from core.query.metrics_told import as_documented
    from core.query.told_parts import spec_lacks

    asked_for = formula_question(snapshot, question, spec)
    said, built_on = _formula_reading(snapshot, asked_for)
    if not said:
        return []
    every = [*said, *built_on]
    canon = canonical(snapshot)
    if not spec.answerable:
        term = spec.clarify.term if spec.clarify is not None else ""
        return [
            Uncomputed(d, asked=True)
            for d in every
            if term.strip()
            and not d.metrics
            and any(named(term, f, canon) for f in word_forms(d.word))
        ][:1]
    names = _catalog_names(snapshot)
    read = _computing_reads(snapshot, spec)
    used = _used_terms(spec)
    placed, asked = document_ids(spec), asked_about(snapshot, spec, question)
    found = []
    for d in said:
        if _describes(d, names) or document_id(d.document_id, d.word) in placed:
            continue
        if asked(d.word) or as_documented(snapshot, spec, d):
            continue
        on = _built_on(snapshot, d, every, names)
        built = list(dict.fromkeys(n for e in on for n in _names(e)))
        if d.rules:
            # Every rule of it, or none: each column and number they name, and said so.
            unread = tuple(".".join(min(n)) for n in built if not n & read)
            lacking = tuple(f"{n:g}" for n in spec_lacks(snapshot, spec, d.meaning))
            if unread or lacking or not _says_it_read(used, d, canon):
                found.append(Uncomputed(d, unread, lacking=lacking))
            continue
        if built:
            unread = tuple(".".join(min(n)) for n in built if not n & read)
            if unread:
                found.append(Uncomputed(d, unread))
            continue
        fields = list(dict.fromkeys(n for e in on for n in _fields_named(snapshot, e)))
        if fields and all(n & read for n in fields):
            continue
        if not _says_it_read(used, d, canon):
            itself = _said_itself(snapshot, d, asked_for)
            found.append(Uncomputed(d, once=not _computed(on, itself), itself=itself))
    return found


def _computed(on: Sequence[DocumentDefinition], itself: bool) -> bool:
    """Whether what a definition is built on (`on`, itself among them) says what the code can
    hold a spec to: how a number is computed, by its words or by the calculation read of them; a
    limit its words write; and, where the question says its word `itself`, the rows of a class
    (ReadCalculation.held)."""
    words = [p for d in on for p in d.parts]
    read = {
        (d.calculation.held or {}).get("kind") for d in [*on, *words] if d.calculation is not None
    }
    if any(map(figured, words)) or read & {"figure", "measures"}:
        return True
    return any(c.isnumeric() for p in words for c in p.meaning) or (
        itself and bool(read & {"condition", "classes"})
    )


def _said_itself(snapshot: KnowledgeSnapshot, d: DocumentDefinition, question: str) -> bool:
    """Whether a question says a definition's own word, by any of its names: not another name of
    the concept it is of ("the east gallery", where a guide says what a hall is), nor a longer
    word it is a part of (飼育員, the one who keeps them, where it says what 飼育 is)."""
    return any(
        said_at(snapshot, form, question, names={}, alone=True) is not None
        for name in called(d)
        for form in word_forms(name)
    )


def _says_it_read(used: Sequence[str], d: DocumentDefinition, canon: Canon) -> bool:
    """Whether a spec says it read a definition: a term it lists (used_terms) is one of its names
    by any form of either, or one of a statement it is made of (parts). A writer lists the word of
    the question, in another language than the document's (called), or the document's beside its
    short form ("Mean Wait Time (MWT)" for MWT)."""
    names = [f for p in d.parts for name in called(p) for f in word_forms(name)]
    said = [f for term in used for f in (term, *word_forms(term))]
    return any(named(u, name, canon) for u in said for name in names)


# What a reading sent back for a formula it does not compute is told (formula_repair): each
# formula, its document's words, and what of it the reading left out.
_FORMULA_REPAIR = (
    "질문이 말한 다음 값은 문서가 정의합니다. 이 해석은 그 정의대로 계산하지 않았습니다:\n"
    "{said}\n"
    "각 값을 그 정의대로 계산해 다시 답하세요: 정의가 읽는 컬럼을 행마다의 식(measures의 "
    "expression, filters의 compared, case)이나 조건(filters, labels)으로 읽고, 그렇게 계산한 "
    "값의 용어를 used_terms에 적습니다. 정의가 정하지 않은 것만 되묻고, 이 필드로 그 계산을 "
    "말할 수 없으면 answerable=false, refused_for=shape로 답하세요."
)
_FORMULA_SAID = "- '{word}' (문서 '{document}'): {meaning}\n  {why}"
_FORMULA_UNREAD = "계산에 읽지 않은 컬럼: {columns}"
_RULES_LACKING = "이 해석에 없는 규칙의 수: {numbers}"
_FORMULA_UNSAID = (
    "카탈로그의 컬럼 이름을 쓰지 않은 정의이고, 이 해석은 그 정의로 셌다고 하지 않았습니다"
    "(used_terms)."
)
_FORMULA_ASKED = "문서가 정의한 말이니 그 뜻을 되묻지 않습니다."
# What it is told of a word that is no figure (Uncomputed.once): what the thing or the class is.
_MEANT = (
    "질문의 말 가운데 다음은 문서가 뜻을 정한 것입니다:\n"
    "{said}\n"
    "이 해석이 그 뜻대로 세는지 보세요. 그 뜻에 드는 것만 세야 하는데 다르게 셌으면 고치고 그 말을 "
    "used_terms에 적습니다. 질문이 그 말로 어느 하나를 이름으로 가리킨 것처럼 이 해석이 이미 "
    "맞으면 그대로 다시 쓰세요. 이 뜻은 되묻지 않습니다."
)
_MEANT_SAID = "- '{word}' (문서 '{document}'): {meaning}"


def formula_repair(found: Sequence[Uncomputed]) -> str:
    """What a reading sent back for the formulas it does not compute (uncomputed_formulas)
    is told (answer._spec_path): each one with its document's words and what of it the
    reading left out (the columns, its use unsaid, a question back about it); to compute
    it as written, or say the shape it cannot. And of a word that is no figure, what it is, for
    its writer to say whether that was counted."""

    def said(line: str, of: Iterable[Uncomputed]) -> str:
        return "\n".join(
            line.format(
                word=u.definition.word,
                document=u.definition.document_name or u.definition.document_id,
                meaning=formula_words(u.definition, None if u.definition.rules else 400),
                why=_why_uncomputed(u),
            )
            for u in of
        )

    figures, things = ([u for u in found if u.once is once] for once in (False, True))
    return "\n".join(
        told.format(said=said(line, of))
        for told, line, of in (
            (_FORMULA_REPAIR, _FORMULA_SAID, figures),
            (_MEANT, _MEANT_SAID, things),
        )
        if of
    )


def _why_uncomputed(u: Uncomputed) -> str:
    if u.asked:
        return _FORMULA_ASKED
    said = [
        *([_FORMULA_UNREAD.format(columns=", ".join(u.unread))] if u.unread else []),
        *([_RULES_LACKING.format(numbers=", ".join(u.lacking))] if u.lacking else []),
    ]
    return ". ".join(said) or _FORMULA_UNSAID


def _names(d: DocumentDefinition) -> list[frozenset[tuple[str, str]]]:
    """The catalog's columns `d`'s words name (DocumentDefinition.named), one set of places
    per name: a name of two or three tables' columns is read in any one of them. A word of
    its words matching a JSON field's key binds none here: prose says such keys too
    (status, value, percentage, 2026-12-06); _fields_named reads those apart."""
    by_name: dict[str, set[tuple[str, str]]] = {}
    for table, column in d.named:
        by_name.setdefault(column.casefold(), set()).add((table, column))
    return [frozenset(p) for p in by_name.values()]


def _fields_named(
    snapshot: KnowledgeSnapshot, d: DocumentDefinition
) -> list[frozenset[tuple[str, str]]]:
    """The JSON fields of the catalog `d`'s words name by their own key (engauth of
    network_engagement_metrics.engagement_metrics.engauth), one set of places per key, a
    key of more than three fields naming none, as formulas binds a column's name: what a
    definition naming no column is computed of when the spec reads each (never what it is
    refused for: prose says such keys too, status, value, percentage, 2026-12-06)."""
    by_key: dict[str, set[tuple[str, str]]] = {}
    for table in snapshot.tables:
        for name, (_, field) in field_columns(table).items():
            keys = [step for step in field.path if isinstance(step, str)]
            by_key.setdefault(keys[-1].casefold(), set()).add((table.id, name))
    said = dict.fromkeys(m.casefold() for m in FORMULA_NAME.findall(d.meaning))
    return [frozenset(by_key[k]) for k in said if 0 < len(by_key.get(k, ())) <= 3]


def _catalog_names(snapshot: KnowledgeSnapshot) -> set[str]:
    """The names the catalog gives its own data, casefolded: each column's, and each key on
    a JSON field's path, its own and its groups' (posmagn and position of
    position.posmagn)."""
    names: set[str] = set()
    for table in snapshot.tables:
        names.update(c.name.casefold() for c in table.columns)
        for _, field in field_columns(table).values():
            names.update(s.casefold() for s in field.path if isinstance(s, str))
    return names


def _describes(d: DocumentDefinition, names: set[str]) -> bool:
    """Whether `d`'s word, by any form, is the catalog's own name of a column, a JSON field
    or a group of fields (_catalog_names: posmagn, position): the document's words on what
    that column holds (its values, its unit), no figure computed of it."""
    return any(f.casefold() in names for f in word_forms(d.word))


def _built_on(
    snapshot: KnowledgeSnapshot,
    d: DocumentDefinition,
    every: Sequence[DocumentDefinition],
    names: set[str],
) -> list[DocumentDefinition]:
    """`d` and the formulas of `every` its words name, and theirs in turn ("a High-Risk
    Data Flow is one whose RES is above 0.7": RES): what it is computed of. One that is
    the document's words on a column of the catalog (_describes) is that column, computed
    of nothing."""
    found = [d]
    at = 0
    while at < len(found):
        meaning = found[at].meaning
        found += [
            e
            for e in every
            if e not in found
            and not _describes(e, names)
            and definition_said_at(snapshot, e.word, meaning) is not None
        ]
        at += 1
    return found


def _used_terms(spec: QuerySpec) -> list[str]:
    """The terms the spec says it read (used_terms): the question's, and each figure's,
    its own and its inner query's."""
    measures = [*spec.measures, *(spec.over.measures if spec.over is not None else [])]
    return [*spec.used_terms, *(t for m in measures for t in m.used_terms)]


def _said_used(snapshot: KnowledgeSnapshot, spec: QuerySpec | None) -> list[DocumentDefinition]:
    """The documents' definitions read in as terms of this question (document_terms) that the
    spec says it read: a reply may name one in passing."""
    from core.query.prompt_knowledge import read_for_question

    canon = canonical(snapshot)
    used = _used_terms(spec) if spec is not None else []
    given = {
        (t.source.removeprefix("document:"), t.term)
        for t in snapshot.terms
        if read_for_question(t)
        and any(named(u, f, canon) for u in used for f in word_forms(t.term))
    }
    return [d for d in snapshot._document_definitions if (d.document_id, d.word) in given]


def _computing_reads(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> set[tuple[str, str]]:
    """(table, column) of each column a part of the spec computing a number or a class of
    its rows or groups reads, its own and its inner query's (_query_reads): an inner
    query's column an outer part reads (over d0, m1) the columns it holds, a JSON column
    read by any of its fields."""
    found = _query_reads(snapshot, spec)
    if spec.over is not None:
        inner = spec.over
        found = {c for x in found for c in _inner_read(snapshot, inner, x)}
        found |= _query_reads(snapshot, inner)
    tables = {t.id: t for t in snapshot.tables}
    return found | {
        (t, held[0].name)
        for t, c in found
        if t in tables and (held := field_of(tables[t], c)) is not None
    }


def _query_reads(
    snapshot: KnowledgeSnapshot, query: QuerySpec | InnerQuery
) -> set[tuple[str, str]]:
    """(table, column) of each column a part of `query` computing a number or a class
    reads, by a walk of its models (its inner query's left to it): an expression's (a
    measure's, a compared one's, a case's, a mapped column), a condition's (a filter's, a
    measure's, a label's or a case's, rows_in's), what rows_in's having aggregates, a row
    picked by an order (first or last: its value and its order), a breakdown by bins, and
    the value of each figure compared (compare, a label's figure: _figure_reads). A figure
    aggregating a column, a breakdown by it, an order of the rows by a figure compute no
    formula of it: an average of DecodeConf is no CCS."""
    found: set[tuple[str, str]] = set()
    compared: set[int] = set()

    def walk(node: object) -> None:
        if isinstance(node, list):
            for item in node:
                walk(item)
            return
        if not isinstance(node, BaseModel) or (isinstance(node, InnerQuery) and node is not query):
            return
        if isinstance(node, Expression):
            if node.column is not None:
                found.add((node.column.table, node.column.column))
            if node.mapped is not None:
                found.add((node.mapped.table, node.mapped.column))
        elif isinstance(node, Condition):
            found.add((node.table, node.column))
        elif isinstance(node, Moment) and node.column is not None:
            found.add((node.column.table, node.column.column))
        elif isinstance(node, OneRow):
            found.update((node.table, name) for name in node.columns())
        elif isinstance(node, RowsIn) and node.having is not None:
            read = [node.having.column, *(f.column for f in node.having.figures)]
            found.update((node.table, name) for name in read if name)
        elif isinstance(node, MeasureCompare):
            compared.update(i for i in (node.measure, node.other) if i is not None)
        elif isinstance(node, Measure) and node.by and node.table:
            found.add((node.table, node.by))
            if node.column:
                found.add((node.table, node.column))
        elif isinstance(node, Dimension) and node.bins and node.column:
            found.add((node.table, node.column))
        for name in type(node).model_fields:
            walk(getattr(node, name))

    walk(query)
    for at in compared:
        found |= _figure_reads(snapshot, query.measures, at)
    return found


def _figure_reads(
    snapshot: KnowledgeSnapshot, measures: Sequence[Measure], at: int
) -> set[tuple[str, str]]:
    """The columns the value of the figure `at` of `measures` is of: its expression's, its
    column and its order, its metric's target, and those of the figures it is derived
    from."""
    found: set[tuple[str, str]] = set()
    for m in (measures[i] for i in made_from(measures, at)):
        found |= {*m.expression.columns()} if m.expression is not None else {*()}
        if m.table and m.column:
            found.add((m.table, m.column))
        if m.table and m.by:
            found.add((m.table, m.by))
        metric = next((x for x in snapshot.metrics if x.id == m.metric), None) if m.metric else None
        if metric is not None and metric.target_column:
            found.add((metric.table, metric.target_column))
    return found


def _inner_read(
    snapshot: KnowledgeSnapshot, inner: InnerQuery, read: tuple[str, str]
) -> set[tuple[str, str]]:
    """A column an outer part of an over query reads, as the columns it holds: an inner
    position (d0, m1: over_columns.INNER_NAME, the only names the outer query reads) its
    dimension's column or its figure's (_figure_reads); any other, itself."""
    position = INNER_NAME.match(read[1])
    if position is None:
        return {read}
    at = int(position[2])
    if position[1] == "m":
        return _figure_reads(snapshot, inner.measures, at)
    if at < len(inner.dimensions) and inner.dimensions[at].column:
        return {(inner.dimensions[at].table, inner.dimensions[at].column)}
    return set()


def compares_columns(snapshot: KnowledgeSnapshot, question: str) -> bool:
    """Whether a document definition the question is read with compares a column with
    another of its row (a share of it): no QuerySpec condition says it, so the spec path
    does not answer with one of its own; a later path writing SQL does."""
    return any(
        StructuredDefinition.model_validate(d.structure).comparisons
        for d in _usable(snapshot, question)
    )


def _left_unread(snapshot: KnowledgeSnapshot, question: str, spec: QuerySpec | None) -> set[str]:
    """The ids of what the documents say a thing or a class is that the question says and an
    answer's spec stands without reading (Uncomputed.once), and of those only their words name:
    the answer was not counted by them."""
    from core.query.document_held import document_id

    found = uncomputed_formulas(snapshot, question, spec) if spec is not None else []
    unread = {u.id for u in found if u.once}
    if not unread:
        return set()
    said, built_on = _formula_reading(snapshot, formula_question(snapshot, question, spec))
    every, names = [*said, *built_on], _catalog_names(snapshot)
    read = {
        document_id(e.document_id, e.word)
        for d in said
        if document_id(d.document_id, d.word) not in unread
        for e in _built_on(snapshot, d, every, names)
    }
    return {document_id(d.document_id, d.word) for d in every} - read


def used_definition_notes(
    snapshot: KnowledgeSnapshot, question: str, spec: QuerySpec | None = None
) -> list[Note]:
    """What an answer read with a document's definition says: whose, and that it is the
    document's, not approved (figure.document_definition_used): of each word the question
    says but those the spec leaves unread (_left_unread), of each the spec refers to by id
    (referred: the answer it changes said it), and of each the person's reply said that the spec
    says it read (_said_used). One counted by a limit of the person's own (own_limits), or that
    the answer before was counted by ("and with 500 or more?"), is said to be that
    (held.otherwise), not the document's. Of a word whose document rules of it one way and works
    it out in numbers another, what either comes to (definition_notes.apart_notes), whether or not
    the question was given what it says: passages that are not one are given by none of them. Of
    one computed while its owner is asked something of it, what that is (definition_notes.
    open_notes). And where one asks for a value no row holds (definition_notes.unseen_notes)."""
    asked_for = formula_question(snapshot, question, spec)
    said = [
        *_usable(snapshot, question),
        *_listings(snapshot, question),
        *formulas_of(snapshot, asked_for),
    ]
    for d in [*referred(snapshot, spec), *_said_used(snapshot, spec)]:
        if (d.document_id, d.word) not in {(o.document_id, o.word) for o in said}:
            said.append(d)
    from core.query.definition_notes import apart_notes, open_notes, unseen_notes
    from core.query.document_held import document_id
    from core.query.document_pairs import repeat_notes
    from core.query.own_limits import of_documents
    from core.query.previous_answer import previous_answer

    earlier = previous_answer()
    counted = referred(snapshot, earlier.spec) if earlier is not None else []
    own = of_documents(snapshot, question, spec, [*said, *counted]) if spec is not None else {}
    held = {*own, *_left_unread(snapshot, question, spec)}
    documented = [d for d in said if document_id(d.document_id, d.word) not in held]
    of_words = [d for _, stated in _held_by_word(snapshot, asked_for) for d in stated]
    asked_of = {document_id(d.document_id, d.word) for d in [*said, *of_words]} - held
    return [
        *(note("held.otherwise", term=d.term) for d in own.values()),
        *(
            note(
                "figure.document_definition_used",
                word=d.word,
                document=d.document_name or d.document_id,
                definition=d.meaning[:200],
            )
            for d in documented
        ),
        *apart_notes(snapshot, asked_of),
        *open_notes(snapshot, asked_of),
        *repeat_notes(snapshot, spec),
        *unseen_notes(snapshot, spec),
    ]


# The most a question back offers of the documents' definitions its term is about.
_DOCUMENT_OPTIONS = 2
# Words shared with the term (its tokens) a definition needs to be offered for it.
_SHARED_WORDS = 2


def document_options(snapshot: KnowledgeSnapshot, term: str) -> list[Option]:
    """The documents' usable definitions a question back about `term` offers, beside its
    own options: those whose word and meaning share the most of the term's words (BM25),
    at least _SHARED_WORDS of them, the best first. "재무 사전 검토" is no document's word,
    but the document's "재무팀 거래 위험 검토" is about it: offered, never applied, so the
    person says whether it is what they meant. Picked, its meaning is the document's
    definition as the catalog reads it (term_from_option)."""
    from core.query.linking import Bm25, tokens

    held: list[DocumentDefinition] = getattr(snapshot, "_document_definitions", None) or []
    usable = {
        str(i): d
        for i, d in enumerate(held)
        if d.usable and d.structure and not _no_reading(d.structure) and d.word.strip()
    }
    asked_words = set(tokens(term))
    if not usable or not asked_words:
        return []
    said = {i: tokens(f"{d.word} {d.meaning}") for i, d in usable.items()}
    ranked = [
        usable[i]
        for i, score in Bm25(said).rank(term)
        if score > 0 and len(asked_words & set(said[i])) >= _SHARED_WORDS
    ]
    return [definition_option(snapshot, d) for d in ranked[:_DOCUMENT_OPTIONS]]


def read_as_term(d: DocumentDefinition) -> bool:
    """Whether a question saying the definition's word is read with it as a term
    (document_terms): a list of figures, one read whole onto the catalog (a code list or a
    route rule aside, _no_reading), a formula or a definition in its words. One held
    against a metric of the data (a conflict, a comparison pending) is no term: a question
    saying its word is asked which definition it means (definition_choice)."""
    if d.usable:
        structure = d.structure or {}
        said = not _no_reading(structure) or _names_no_code(structure)
        return bool(d.members) or (bool(structure) and said)
    return bool(d.named or d.read_as_words) and not d.structure


def class_named(
    snapshot: KnowledgeSnapshot, d: DocumentDefinition, word: str
) -> HeldDefinition | None:
    """The rows of the class a document's definition calls by `word` (class_rows.each_class):
    the one of its very name, else the only one whose name the word says ("Watch" of "Watch
    sites"). None where it names no class so, or two."""
    read = d.calculation.held if d.calculation else None
    if not word.strip() or read is None or read.get("kind") != "classes":
        return None
    held = _executable(snapshot, d)
    if held is None or held.labels is None:
        return None
    from core.query.class_rows import each_class, number_places
    from core.query.document_statements import said

    canon = canonical(snapshot)
    named = [(class_name(one, held), one) for one in each_class(held, number_places(snapshot))]
    found = [one for name, one in named if canon(name) == canon(word)]
    found = found or [one for name, one in named if said(name, (word,))]
    return found[0] if len(found) == 1 else None


def definition_option(
    snapshot: KnowledgeSnapshot, d: DocumentDefinition, rows: HeldDefinition | None = None
) -> Option:
    """A document's definition (read_as_term) offered for another word of a question back:
    its label its document and word, its description its meaning, its meaning what a
    question saying its word is read with (document_terms), that word named. A formula's
    carries the executable definition it is minted into (core.query.document_held, as
    with_document_held mints it), the person's once picked (terms.term_from_option): never
    applied before. `rows`: those of the one class of it that is meant (class_named), what
    the person's word is then, not the whole of its classes."""
    name = d.document_name or d.document_id
    word = d.word if rows is None else rows.term
    label = asked("document_term_option", options="", word=word, document=name)[:120]
    description = d.meaning[:300]
    said = f"자료 기준(미승인), {of_document(d)} '{word}' 정의"
    if d.usable and d.structure and not _no_reading(d.structure):
        structure = StructuredDefinition.model_validate(d.structure)
        read_as = _executable(snapshot, d) if d.calculation and d.calculation.held else None
        return Option(
            label=label,
            description=description,
            meaning=f"{said}: {d.meaning} [카탈로그로: {described(snapshot, structure)}]",
            refers=_refers(structure),
            held=read_as.model_dump(mode="json") if read_as is not None else None,
            documents=[d.document_id],
        )
    if d.usable:
        read, refers = _listing_read(snapshot, d)
        return Option(
            label=label,
            description=description,
            meaning=f"{said}: {d.meaning} {read}",
            refers=refers,
            documents=list(
                dict.fromkeys([d.document_id, *(x.document_id for x in _listed(snapshot, d))])
            ),
        )
    held = rows or _executable(snapshot, d)
    return Option(
        label=label,
        description=description,
        meaning=f"{said}(식): {formula_words(d)}",
        refers=[TermRef(table=t, column=c) for t, c in d.named],
        held=held.model_dump(mode="json") if held is not None else None,
        documents=[d.document_id],
    )
