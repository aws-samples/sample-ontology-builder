"""Words several metrics of one subject, defined apart, are named by (NameCollision).

An analysis names each table's metrics on its own, and people add synonyms: one word
then names two figures ("registered gadgets": the gadgets of the registered status on
one table, every gadget of the registry on another). A question saying that word is
answered from whichever the model happens to pick. Found here at publish, on the
knowledge as published (people's labels and synonyms name most of them), so a question
saying the word is asked which figure it means (query/metric_choice.py).

A word collides when it is a name (semantics._heads: a label or its alias; or a synonym)
of two valid metrics that count one subject and are defined apart: other conditions, or
another aggregation or counted column on the same table. Two plain counts of one entity
on two tables (no condition either) are not this: they are two definitions of one
figure, measured and decided as such (definitions.py), and a period one does not cover
reads the other (query/settle.py).
"""

from collections import defaultdict
from itertools import combinations

from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge, NameCollision
from core.knowledge.semantics import _heads, _norm


def names_of(m: MetricKnowledge) -> set[str]:
    """Every word a metric is named by, normalised (semantics._norm)."""
    return _heads(m) | {_norm(s) for s in m.synonyms if s.strip()}


def _conditions(m: MetricKnowledge) -> frozenset[tuple[str, str, str]]:
    return frozenset(
        (f.column, f.op, ",".join(sorted(f.value)) if isinstance(f.value, list) else f.value)
        for f in m.filters
    )


def _one_subject(snapshot: KnowledgeSnapshot, a: MetricKnowledge, b: MetricKnowledge) -> bool:
    """Whether two metrics are figures of one subject: of one table, or counting one
    concept's entities (both its identifiers, or a join meeting one on the other)."""
    if a.table == b.table:
        return True
    if a.target_column is None or b.target_column is None:
        return False
    ends = {f"{a.table}.{a.target_column}", f"{b.table}.{b.target_column}"}
    if any(ends <= set(c.identifiers) for c in snapshot.concepts):
        return True
    return any(
        len(j.pairs) == 1
        and {f"{j.child_table}.{j.pairs[0][0]}", f"{j.parent_table}.{j.pairs[0][1]}"} == ends
        for j in snapshot.joins
    )


def defined_apart(a: MetricKnowledge, b: MetricKnowledge) -> bool:
    """Whether two metrics of one subject compute different figures by their definition:
    other conditions, or on one table another aggregation, column or ratio."""
    if _conditions(a) != _conditions(b):
        return True
    if a.table != b.table:
        return False  # two definitions of one figure (definitions.py), not a collision
    return (a.aggregation, a.target_column, a.divide_by) != (
        b.aggregation,
        b.target_column,
        b.divide_by,
    )


def name_collisions(snapshot: KnowledgeSnapshot) -> list[NameCollision]:
    """Each word naming two or more valid metrics of one subject defined apart, with
    every such metric it names, by word."""
    valid = sorted((m for m in snapshot.metrics if m.status == "valid"), key=lambda m: m.id)
    by_word: dict[str, list[MetricKnowledge]] = defaultdict(list)
    for m in valid:
        for word in names_of(m):
            by_word[word].append(m)
    found = []
    for word, named in sorted(by_word.items()):
        clash = {
            x.id
            for a, b in combinations(named, 2)
            if _one_subject(snapshot, a, b) and defined_apart(a, b)
            for x in (a, b)
        }
        if len(clash) > 1:
            found.append(NameCollision(word=word, metrics=sorted(clash)))
    return found


def with_name_collisions(snapshot: KnowledgeSnapshot) -> KnowledgeSnapshot:
    """The snapshot with its name collisions found again (any it held before replaced)."""
    return snapshot.model_copy(update={"name_collisions": name_collisions(snapshot)})
