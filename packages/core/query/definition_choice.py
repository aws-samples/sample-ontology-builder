"""Which definition of a word a question means: a document's, or the data's metric
(knowledge/document_definitions.py).

While the project has not decided between a document's definition of a word and a
metric's that defines it otherwise (the decision card it holds), a question saying the
word over that metric is asked back with each as an option, as one word naming two
metrics is (metric_choice): never answered from the data's definition alone. Not asked
when a person's term defines the word (an earlier answer to this very question becomes
one, query/terms.term_from_option), or when the spec reads none of those metrics or
their tables (the word did not decide the figure).
"""

from collections import defaultdict

from core.knowledge.document_definitions import DocumentDefinition, canonical
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.name_collisions import names_of
from core.knowledge.semantics import _norm
from core.query.metric_choice import metric_option
from core.query.spec import Clarification, Option, QuerySpec

# The options a question back offers at most (grounded_options keeps four).
_DOCUMENTS_SHOWN = 2


def _read(spec: QuerySpec) -> tuple[set[str], set[str]]:
    """The metrics and tables the spec reads (its measures, its own and inner)."""
    queries = [spec, *([spec.over] if spec.over else [])]
    measures = [m for q in queries for m in q.measures]
    metrics = {m.metric for m in measures if m.metric}
    tables = {m.table for m in measures if m.table}
    tables |= {c.table for q in queries for c in q.filters}
    return metrics, tables


def _document_option(definition: DocumentDefinition) -> Option:
    name = definition.document_name or definition.document_id
    return Option(
        label=f"문서의 정의 ({name})"[:120],
        description=definition.meaning[:300],
        meaning=f"'{definition.word}'은(는) 문서 '{name}'의 정의: {definition.meaning}",
    )


def definition_choice(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str | None = None
) -> Clarification | None:
    """The question to ask back when the question says a word a document defines apart
    from a metric the spec reads, undecided (module docstring); else None."""
    definitions: list[DocumentDefinition] = snapshot._document_definitions
    if not definitions or not question:
        return None
    canon = canonical(snapshot)
    asked = canon(question)
    defined = {canon(w) for t in snapshot.terms for w in [t.term, *t.synonyms] if w.strip()}
    valid = {m.id: m for m in snapshot.metrics if m.status == "valid"}
    metrics_read, tables_read = _read(spec)
    by_word: dict[str, list[DocumentDefinition]] = defaultdict(list)
    for d in definitions:
        by_word[canon(d.word)].append(d)
    for word, held in by_word.items():
        ids = list(dict.fromkeys(i for d in held for i in d.metrics if i in valid))
        members = [valid[i] for i in ids]
        # The word as the question says it, or a name of a metric it is held against
        # (the knowledge's synonyms of the subject either way: canonical).
        said_as = [word, *(canon(n) for m in members for n in names_of(m))]
        if word in defined or not any(w and w in asked for w in said_as):
            continue
        if not any(m.id in metrics_read or m.table in tables_read for m in members):
            continue
        written = held[0].word.strip()
        meanings = list({_norm(d.meaning): d for d in held}.values())[:_DOCUMENTS_SHOWN]
        options = [
            *(_document_option(d) for d in meanings),
            *(metric_option(snapshot, written, m) for m in members),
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
