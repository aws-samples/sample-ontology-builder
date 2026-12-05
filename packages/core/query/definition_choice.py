"""Which definition of a word a question means: a document's, or the data's metric
(knowledge/document_definitions.py).

While the project has not decided between a document's definition of a word and a
metric's it was found by structure to differ from (a confirmed conflict, the decision
card it holds), a question saying the word whose spec computes that metric's figure
(the metric, or its column) is asked back, as one word naming two metrics is
(metric_choice): never answered from the data's definition alone. Its options differ in
their answers: a metric equivalent to the document's definition (by structure, or
measured equal) is not an option of its own but said with the document's, and metrics
of one structure are one option. Not asked when the spec computes a figure equivalent to
the document's, when a person's term defines the word (an earlier answer to this very
question becomes one, query/terms.term_from_option), or when the definition's
comparison is pending: then the answer says a document defines the word too
(document_definition_notes).
"""

import json
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from core.knowledge.definition_structure import StructuredDefinition, described
from core.knowledge.document_definitions import DocumentDefinition, canonical, said_at
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge, TermKnowledge, TermRef
from core.knowledge.name_collisions import names_of
from core.knowledge.semantics import _norm
from core.query.asked_words import asked
from core.query.metric_choice import metric_option
from core.query.notes import Note, note
from core.query.spec import Clarification, Option, QuerySpec

# The options a question back offers at most (grounded_options keeps four).
_DOCUMENTS_SHOWN = 2


def _read(spec: QuerySpec) -> tuple[set[str], set[tuple[str, str]]]:
    """The metrics the spec reads, and the columns its measures read (table, column), its
    own and inner: what it computes. A condition's column is no figure computed: a
    question held to one customer (customerid = …) read as computing a count of
    customers, and a document's definition of 캠페인 was asked of a question computing
    an update rate (2026-11-30)."""
    queries = [spec, *([spec.over] if spec.over else [])]
    measures = [m for q in queries for m in q.measures]
    metrics = {m.metric for m in measures if m.metric}
    columns = {(m.table, m.column) for m in measures if m.table and m.column}
    return metrics, columns


def _computes(m: MetricKnowledge, metrics: set[str], columns: set[tuple[str, str]]) -> bool:
    return m.id in metrics or (
        m.target_column is not None and (m.table, m.target_column) in columns
    )


def _structure(m: MetricKnowledge) -> tuple[object, ...]:
    filters = sorted((f.column, f.op, str(f.value)) for f in m.filters)
    return (m.table, m.aggregation, m.target_column, tuple(filters), m.divide_by)


def _document_option(definition: DocumentDefinition, same: list[MetricKnowledge]) -> Option:
    name = definition.document_name or definition.document_id
    alike = ", ".join(m.label for m in same)
    return Option(
        label=asked("document_definition", options="", word=name)[:120],
        description=(
            definition.meaning + (asked("same_definition", options="", word=alike) if alike else "")
        )[:300],
        meaning=f"'{definition.word}'은(는) 문서 '{name}'의 정의: {definition.meaning}",
    )


def _held_by_word(
    snapshot: KnowledgeSnapshot, question: str
) -> list[tuple[str, list[DocumentDefinition]]]:
    """The documents' definitions of each word the question says (as the knowledge names
    it), none a person's term defines."""
    definitions: list[DocumentDefinition] = snapshot._document_definitions
    if not definitions or not question:
        return []
    canon = canonical(snapshot)
    # A person's word defines it, and a document's a person adopted; one read in as a term
    # of this question (document_terms) does not stand for one.
    defined = {
        canon(w)
        for t in snapshot.terms
        if not t.source.startswith("document:") or t.document_definition is not None
        for w in [t.term, *t.synonyms]
        if w.strip()
    }
    valid = {m.id: m for m in snapshot.metrics if m.status == "valid"}
    by_word: dict[str, list[DocumentDefinition]] = defaultdict(list)
    for d in definitions:
        by_word[canon(d.word)].append(d)
    spans = []
    for word, held in by_word.items():
        if word in defined:
            continue
        named = [valid[i] for d in held for i in [*d.metrics, *d.pending] if i in valid]
        # Said as a word of the question (said_at: at its edges, a particle after it), or
        # as a name of a metric it is held against.
        # By any form a text says it by ("Confirmation Confidence Score (CCS)": "CCS").
        own = next(
            (
                at
                for f in word_forms(held[0].word)
                if (at := said_at(snapshot, f, question)) is not None
            ),
            None,
        )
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


def definition_choice(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str | None = None
) -> Clarification | None:
    """The question to ask back when the question says a word whose document definition
    a figure the spec computes conflicts with, undecided (module docstring); else None."""
    valid = {m.id: m for m in snapshot.metrics if m.status == "valid"}
    metrics_read, columns_read = _read(spec)
    for _, held in _held_by_word(snapshot, question or ""):
        conflicting = [
            valid[i] for i in dict.fromkeys(i for d in held for i in d.metrics) if i in valid
        ]
        same = [
            valid[i] for i in dict.fromkeys(i for d in held for i in d.equivalent) if i in valid
        ]
        computed = [m for m in conflicting if _computes(m, metrics_read, columns_read)]
        if not computed or any(_computes(m, metrics_read, columns_read) for m in same):
            continue
        # The documents' definitions the conflict is with (one pending of its comparison
        # is no option: what it means is not known).
        confirmed = [d for d in held if d.metrics]
        written = confirmed[0].word.strip()
        # One option per definition: two read as one structure are one.
        distinct: dict[str, DocumentDefinition] = {}
        for d in confirmed:
            key = json.dumps(d.structure, sort_keys=True) if d.structure else _norm(d.meaning)
            distinct.setdefault(key, d)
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
            *(_document_option(d, same) for d in meanings),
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
    definition beside the metric's answer (figure.document_definition)."""
    valid = {m.id: m for m in snapshot.metrics if m.status == "valid"}
    metrics_read, columns_read = _read(spec)
    said = []
    for _, held in _held_by_word(snapshot, question):
        for d in held:
            open_ = [valid[i] for i in d.pending if i in valid]
            if any(_computes(m, metrics_read, columns_read) for m in open_):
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
    from core.knowledge.definition_structure import StructuredDefinition

    found = []
    for _, held in _held_by_word(snapshot, question):
        # One of codes alone (its code_labels, no rows counted) is shown as value labels
        # (with_document_labels), no term.
        usable = [d for d in held if d.usable and d.structure and not _no_reading(d.structure)]
        ways = {_way(snapshot, StructuredDefinition.model_validate(d.structure)) for d in usable}
        codes = [
            d.structure for d in held if d.usable and d.structure and _codes_alone(d.structure)
        ]
        if len(ways) == 1 and all(_codes_within(c, usable[0].structure) for c in codes):
            found.append(usable[0])
    return found


def _way(snapshot: KnowledgeSnapshot, structure: StructuredDefinition) -> str:
    """The structure as it reads, one per row counted written either way (a count of the
    rows, a distinct count of its one-column key: compare's same row count): 2026-12-01, a
    document's 주요 장르 written both ways was read as two definitions and dropped."""
    from core.knowledge.definition_structure import _counts_rows, structure_key

    if (
        structure.table
        and structure.aggregation
        and _counts_rows(snapshot, structure.table, structure.aggregation, structure.column)
    ):
        structure = structure.model_copy(update={"aggregation": "count", "column": None})
    return structure_key(structure)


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


def _listings(snapshot: KnowledgeSnapshot, question: str) -> list[DocumentDefinition]:
    """The documents' definitions of a list of figures (members) whose words the question
    says, one per word: a word two documents list otherwise is read with neither."""
    found = []
    for _, held in _held_by_word(snapshot, question):
        listing = [d for d in held if d.usable and d.members]
        if listing and all(d.members == listing[0].members for d in listing):
            found.append(listing[0])
    return found


def _listing_term(snapshot: KnowledgeSnapshot, d: DocumentDefinition) -> TermKnowledge:
    """A list of figures as a question's term: each figure the metric it names, or the
    document's own definition of it read onto the catalog."""
    metrics = {m.id: m for m in snapshot.metrics}
    own = {
        canonical(snapshot)(x.word): x
        for x in snapshot._document_definitions
        if x.usable and x.structure
    }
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
            refers += [
                TermRef(table=structure.table, column=c.column) for c in structure.conditions
            ]
            refers += [TermRef(table=structure.table)] if not structure.conditions else []
    name = d.document_name or d.document_id
    return TermKnowledge(
        term=d.word,
        meaning=(
            f"자료 기준(미승인), 문서 '{name}'의 정의: {d.meaning} "
            f"[이 말이 고르는 수치 {len(said)}개, 각각 하나의 측정으로: {'; '.join(said)}]"
        ),
        refers=list({(r.table, r.column): r for r in refers}.values()),
        source=f"document:{d.document_id}",
        added_by="document",
        added_at=datetime.now(UTC),
    )


# How deep a formula is read through the formulas its words name (CCS of SNQI of ...).
_FORMULA_DEPTH = 3


def _formulas(snapshot: KnowledgeSnapshot, question: str) -> list[DocumentDefinition]:
    """The documents' formulas (DocumentDefinition.named) of the words the question says,
    one per word (a word two documents write otherwise is read with neither), and those
    their own words name in turn, _FORMULA_DEPTH deep: a figure the document builds of
    another ("CCS = ... x SNQI weight") is read with that one's formula too."""
    held: list[DocumentDefinition] = snapshot._document_definitions
    every = [d for d in held if (d.named or d.read_as_words) and not d.usable and not d.structure]
    if not every:
        return []
    found: list[DocumentDefinition] = []
    words: set[str] = set()
    for word, defined in _held_by_word(snapshot, question):
        mine = [d for d in defined if d in every]
        if mine and all(prose_of(d) == prose_of(mine[0]) for d in mine):
            found.append(mine[0])
            words.add(word)
    canon = canonical(snapshot)
    for _ in range(_FORMULA_DEPTH):
        said = " ".join(d.meaning for d in found)
        more = [
            d
            for d in every
            if canon(d.word) not in words
            and any(said_at(snapshot, f, said) is not None for f in word_forms(d.word))
        ]
        if not more:
            break
        for d in more:
            if canon(d.word) not in words:
                words.add(canon(d.word))
                found.append(d)
    return found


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


def document_terms(snapshot: KnowledgeSnapshot, question: str) -> list[TermKnowledge]:
    """The documents' definitions a question saying their words is read with, as terms
    of that question only: source-based, not approved (자료 기준, 미승인), each its
    document's words and the structure it was read as (what the paths count by); a list
    of figures, each figure it names (_listing_term); a formula, its words and the columns
    it names (_formulas)."""
    terms = [_listing_term(snapshot, d) for d in _listings(snapshot, question)]
    for d in _usable(snapshot, question):
        terms.append(
            document_term(
                snapshot, d, added_by="document", at=datetime.now(UTC), said="자료 기준(미승인)"
            )
        )
    for d in _formulas(snapshot, question):
        name = d.document_name or d.document_id
        terms.append(
            TermKnowledge(
                term=d.word,
                synonyms=[f for f in word_forms(d.word) if f != d.word],
                meaning=f"자료 기준(미승인), 문서 '{name}'의 정의(식): {d.meaning}",
                refers=[TermRef(table=t, column=c) for t, c in d.named],
                source=f"document:{d.document_id}",
                added_by="document",
                added_at=datetime.now(UTC),
            )
        )
    return terms


def document_term(
    snapshot: KnowledgeSnapshot, d: DocumentDefinition, *, added_by: str, at: datetime, said: str
) -> TermKnowledge:
    """A document's definition as a term: its words and the structure it was read as (what
    the paths count by), its refers that structure's columns. `said`: how it stands (자료
    기준(미승인) while a candidate, 채택 once adopted). One of no rows counted (a code list,
    a route rule) refers to nothing: its labels and reads are applied from the definition."""
    name = d.document_name or d.document_id
    structure = StructuredDefinition.model_validate(d.structure) if d.structure else None
    if structure is None or structure.table is None:
        return TermKnowledge(
            term=d.word,
            meaning=f"{said}, 문서 '{name}'의 정의: {d.meaning}",
            source=f"document:{d.document_id}",
            added_by=added_by,
            added_at=at,
        )
    columns = {c.column for c in structure.conditions} | {
        x for c in structure.comparisons for x in (c.column, c.other)
    }
    return TermKnowledge(
        term=d.word,
        meaning=(
            f"{said}, 문서 '{name}'의 정의: {d.meaning} "
            f"[카탈로그로: {described(snapshot, structure)}]"
        ),
        refers=[TermRef(table=structure.table, column=c) for c in sorted(columns)]
        or [TermRef(table=structure.table)],
        source=f"document:{d.document_id}",
        added_by=added_by,
        added_at=at,
    )


def _expressions_read(spec: QuerySpec) -> set[tuple[str, str]]:
    """(table, column) of every column the spec's numbers computed on each row read (its
    measures' expressions, its own and an inner query's)."""
    queries = [spec, *([spec.over] if spec.over else [])]
    return {c for q in queries for m in q.measures if m.expression for c in m.expression.columns()}


def _computed(formulas: list[DocumentDefinition], spec: QuerySpec) -> bool:
    """Whether an answerable spec computes each formula on each row: an expression of its
    reads every column the formula names. Its compile then holds it (each column bound and
    a number, each mapped value one its column holds, exact arithmetic); a formula naming no
    column, or one these operators cannot say, is written by no expression of it."""
    read = _expressions_read(spec) if spec.answerable else set()
    return all(d.named and set(d.named) <= read for d in formulas)


def says_a_formula(
    snapshot: KnowledgeSnapshot, question: str, spec: QuerySpec | None = None
) -> bool:
    """Whether the question says a word a document defines as a formula over the
    catalog's columns (_formulas) that the spec does not compute (_computed): a figure of a
    row's columns at once a later path writes."""
    found = _formulas(snapshot, question)
    return bool(found) and not (spec is not None and _computed(found, spec))


def needs_another_path(
    snapshot: KnowledgeSnapshot, question: str, spec: QuerySpec | None = None
) -> bool:
    """Whether a document definition the question is read with compares a column with
    another of its row (a share of it), or is a formula the spec does not compute: no
    QuerySpec condition says the first, so the spec path does not answer with one of its
    own; a later path writing SQL does."""
    return says_a_formula(snapshot, question, spec) or any(
        StructuredDefinition.model_validate(d.structure).comparisons
        for d in _usable(snapshot, question)
    )


def used_definition_notes(snapshot: KnowledgeSnapshot, question: str) -> list[Note]:
    """What an answer read with a document's definition says: whose, and that it is the
    document's, not approved (figure.document_definition_used)."""
    return [
        note(
            "figure.document_definition_used",
            word=d.word,
            document=d.document_name or d.document_id,
            definition=d.meaning[:200],
        )
        for d in [
            *_usable(snapshot, question),
            *_listings(snapshot, question),
            *_formulas(snapshot, question),
        ]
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
    options = []
    for d in ranked[:_DOCUMENT_OPTIONS]:
        structure = StructuredDefinition.model_validate(d.structure)
        name = d.document_name or d.document_id
        columns = {c.column for c in structure.conditions} | {
            x for c in structure.comparisons for x in (c.column, c.other)
        }
        options.append(
            Option(
                label=asked("document_term_option", options="", word=d.word, document=name)[:120],
                description=d.meaning[:300],
                meaning=(
                    f"자료 기준(미승인), 문서 '{name}'의 '{d.word}' 정의: {d.meaning} "
                    f"[카탈로그로: {described(snapshot, structure)}]"
                ),
                refers=[TermRef(table=structure.table, column=c) for c in sorted(columns)]
                or [TermRef(table=structure.table)],
            )
        )
    return options
