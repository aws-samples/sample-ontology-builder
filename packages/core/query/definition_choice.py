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

from core.knowledge.document_definitions import DocumentDefinition, canonical
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
from core.knowledge.name_collisions import names_of
from core.knowledge.semantics import _norm
from core.query.metric_choice import metric_option
from core.query.notes import Note, note
from core.query.spec import Clarification, Option, QuerySpec

# The options a question back offers at most (grounded_options keeps four).
_DOCUMENTS_SHOWN = 2


def _read(spec: QuerySpec) -> tuple[set[str], set[tuple[str, str]]]:
    """The metrics the spec reads, and the columns its measures and conditions read
    (table, column), its own and inner."""
    queries = [spec, *([spec.over] if spec.over else [])]
    measures = [m for q in queries for m in q.measures]
    metrics = {m.metric for m in measures if m.metric}
    columns = {(m.table, m.column) for m in measures if m.table and m.column}
    columns |= {(c.table, c.column) for q in queries for c in q.filters}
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
        label=f"문서의 정의 ({name})"[:120],
        description=(definition.meaning + (f" (데이터의 '{alike}'와 같음)" if alike else ""))[:300],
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
    asked = canon(question)
    defined = {canon(w) for t in snapshot.terms for w in [t.term, *t.synonyms] if w.strip()}
    valid = {m.id: m for m in snapshot.metrics if m.status == "valid"}
    by_word: dict[str, list[DocumentDefinition]] = defaultdict(list)
    for d in definitions:
        by_word[canon(d.word)].append(d)
    found = []
    for word, held in by_word.items():
        named = [valid[i] for d in held for i in [*d.metrics, *d.pending] if i in valid]
        said_as = [word, *(canon(n) for m in named for n in names_of(m))]
        if word not in defined and any(w and w in asked for w in said_as):
            found.append((word, held))
    return found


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
        options = [
            *(_document_option(d, same) for d in meanings),
            *(metric_option(snapshot, written, m) for m in shown),
        ]
        return Clarification(
            kind="choice",
            term=written,
            question=(
                f"'{written}'은(는) 문서의 정의와 데이터의 지표가 다릅니다. 어느 정의로 볼까요? "
                + ", ".join(o.label for o in options)
            ),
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
