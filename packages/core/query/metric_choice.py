"""Which of the metrics one word names a question means (knowledge/name_collisions.py).

A word naming several metrics of one subject defined apart ("registered gadgets": those
of one status, or every gadget of the registry) leaves the figure open: the spec engine
picks one of them, and another run picks the other. When the spec's figure is one of
them and its question says the word, it is asked back with each as an option, as a
family's member (alike_tables.family_choice) or a code set (code_set_choice) is: never
one picked silently. Not asked when the question tells them apart (it says a name only
one of them has), asks several of them, or a person's term defines the word (an earlier
answer to this very question becomes one, query/terms.term_from_option).
"""

from core.knowledge.labels import labelled, table_label
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge, NameCollision, TermRef
from core.knowledge.name_collisions import names_of
from core.knowledge.semantics import _norm
from core.query.spec import Clarification, Option, QuerySpec


def metric_choice(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str | None = None
) -> tuple[QuerySpec, Clarification | None]:
    """The spec as it is, and the question to ask back when its figure is one of the
    metrics a word of the question names apart (module docstring)."""
    if not snapshot.name_collisions or not question:
        return spec, None
    said = _norm(question)
    defined = {_norm(w) for t in snapshot.terms for w in [t.term, *t.synonyms] if w.strip()}
    valid = {m.id: m for m in snapshot.metrics if m.status == "valid"}
    measured = {m.metric for m in spec.measures if m.metric}
    for collision in snapshot.name_collisions:
        if collision.word not in said or collision.word in defined:
            continue
        members = [valid[i] for i in collision.metrics if i in valid]
        read = [m for m in members if m.id in measured]
        if len(members) < 2 or len(read) != 1:
            continue
        [chosen] = read
        others = set().union(*(names_of(m) for m in members if m.id != chosen.id))
        if any(n in said for n in names_of(chosen) - others if len(n) > len(collision.word)):
            continue  # the question says the name only it has
        return spec, _ask(snapshot, collision, members)
    return spec, None


def _word(collision: NameCollision, members: list[MetricKnowledge]) -> str:
    """The word as a metric writes it (its label or a synonym), not normalised."""
    for m in members:
        for written in [m.label, *m.synonyms]:
            if _norm(written) == collision.word:
                return written.strip()
    return collision.word


def _conditions(snapshot: KnowledgeSnapshot, m: MetricKnowledge) -> str:
    def value(v: str | list[str]) -> str:
        return ", ".join(v) if isinstance(v, list) else v

    return ", ".join(
        f"{labelled(snapshot, m.table, f.column)} {f.op} {value(f.value)}" for f in m.filters
    )


def _option(snapshot: KnowledgeSnapshot, word: str, m: MetricKnowledge) -> Option:
    where = table_label(snapshot, m.table)
    conditions = _conditions(snapshot, m)
    label = f"{m.label} ({where})"
    refers = [
        TermRef(
            table=m.table,
            column=f.column,
            values=f.value if isinstance(f.value, list) else [f.value],
        )
        for f in m.filters
        if f.op in ("=", "in")
    ] or [TermRef(table=m.table, column=m.target_column)]
    return Option(
        label=label,
        description=m.description or (f"{where}: {conditions}" if conditions else where),
        meaning=f"'{word}'은(는) {where}의 {m.label}({m.id})"
        + (f", 조건 {conditions}" if conditions else ", 조건 없음"),
        refers=refers,
    )


def _ask(
    snapshot: KnowledgeSnapshot, collision: NameCollision, members: list[MetricKnowledge]
) -> Clarification:
    word = _word(collision, members)
    options = [_option(snapshot, word, m) for m in members]
    return Clarification(
        kind="choice",
        term=word,
        question=f"'{word}'은(는) 어느 지표로 볼까요? " + ", ".join(o.label for o in options),
        options=options,
    )
