"""Which of some columns each figure of a spec is worked out of.

A word its writer calls another name of what the data holds is one, or it is a formula: that
the spec shows. "Adjusted bounce ratio" read as the bounce rate times one less the
click-through rate puts two columns into one number, which neither of them is; "contact
details" read as a phone number and an address shows each. assumed_words asks the first of
the person, whatever the writer says of it.
"""

from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass

from pydantic import BaseModel

from core.knowledge.model import KnowledgeSnapshot
from core.query.spec import Measure, MeasureCompare, QuerySpec, condition_leaves

Column = tuple[str, str]

# Where a part of a spec says which rows it reads, no part of what it makes of them.
_ROWS = frozenset({"filters", "rows_in", "window"})


@dataclass(frozen=True)
class WorkedOut:
    """A figure of a question, by the name its answer shows it under, and which of the
    columns asked of it is worked out of."""

    label: str
    of: frozenset[Column]


def worked_out(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, columns: AbstractSet[Column]
) -> list[WorkedOut]:
    """Which of `columns` each figure of the question is worked out of: one made from other
    figures, or over those of the query inside it, out of all they are. The rows it reads
    are no part of it, nor is how the knowledge defines a metric, which is the one column it
    counts."""
    known = {c: frozenset({c}) for c in columns}
    if (inner := spec.over) is not None:
        inside = {f"m{i}": f.of for i, f in enumerate(_figures(snapshot, inner.measures, known))}
        inside |= {f"d{i}": _of(d, known) for i, d in enumerate(inner.dimensions)}
        known |= {("over", name): of for name, of in inside.items()}
    return _figures(snapshot, spec.measures, known)


def _figures(
    snapshot: KnowledgeSnapshot,
    measures: Sequence[Measure],
    known: Mapping[Column, frozenset[Column]],
) -> list[WorkedOut]:
    """The figures of one query, what each column it can name is worked out of being `known`."""
    metrics = {m.id: m for m in snapshot.metrics}
    own = []
    for m in measures:
        # A metric over another, as the question is read, is a number of both.
        counted = [metrics[i] for i in (m.metric, m.divide_by) if i in metrics]
        targets = ((c.table, c.target_column or "") for c in counted)
        own.append(_of(m, known).union(*(known[t] for t in targets if t in known)))
    return [
        WorkedOut(m.label, frozenset().union(*(own[i] for i in _made_from(measures, at))))
        for at, m in enumerate(measures)
    ]


def _made_from(measures: Sequence[Measure], at: int) -> set[int]:
    """The places of the figures one is made from, however many times over, its own with them:
    those it is derived from, and those its labels compare."""
    found, left = set[int](), [at]
    while left:
        place = left.pop()
        if place in found or not 0 <= place < len(measures):
            continue
        found.add(place)
        m = measures[place]
        left += m.derive.reads() if m.derive is not None else ()
        for branch in m.labels.branches if m.labels is not None else ():
            for leaf in condition_leaves(branch.when):
                if isinstance(leaf, MeasureCompare):
                    left += [i for i in (leaf.measure, leaf.other) if i is not None]
    return found


def _of(part: BaseModel, known: Mapping[Column, frozenset[Column]]) -> frozenset[Column]:
    return frozenset().union(*(known[c] for c in _named(part) if c in known))


def _named(part: BaseModel) -> set[Column]:
    """Every column a part of a spec names, itself or within it, but to say which rows it
    reads (_ROWS)."""
    table, column = getattr(part, "table", None), getattr(part, "column", None)
    found = {(table, column)} if isinstance(table, str) and isinstance(column, str) else set()
    for name in type(part).model_fields.keys() - _ROWS:
        value = getattr(part, name)
        for x in value if isinstance(value, list) else [value]:
            if isinstance(x, BaseModel):
                found |= _named(x)
    return found
