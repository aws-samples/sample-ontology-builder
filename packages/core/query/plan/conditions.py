"""Conditions as a tree, and labels chosen by them (definition table cond.tree, dim.labels,
measure.labels), as resolve binds them.

A question's conditions, a figure's own and a case's branches are one model (spec.Condition
and spec.ConditionTree): a column's condition, a number computed on the row compared, and
groups of them (all_of, any_of, none_of). A written list of them is kept by every row that
holds each; a group of all_of at its top is the same list written once more, so it is read
as its conditions, each its own (`row_conditions`): what every kept row holds is then each
one of the list (required), the alternatives (any_of) and complements (none_of) whole conditions of
their own. Only the conditions every kept row holds are read by what reasons on the rows a
question keeps (a partition's range, the days a snapshot is read on, a contradiction).

A label is chosen by ordered branches, the first whose condition holds: of each row by
conditions on the row (a breakdown, Dimension.labels), or of each group by its figures
compared (MeasureCompare leaves: Measure.labels), each in its own grain. Its words are the
question's, carried as they are written.
"""

import re
from collections.abc import Iterable, Iterator
from dataclasses import replace
from typing import Literal

from core.knowledge.model import KnowledgeSnapshot
from core.query.plan.bound import (
    BoundCompare,
    BoundCompared,
    BoundCondition,
    BoundFigureCondition,
    BoundFigureTree,
    BoundGroupLabel,
    BoundLabels,
    BoundOneRow,
    BoundPredicate,
    BoundThingRows,
    BoundTree,
    SpecPath,
)
from core.query.plan.errors import ResolveError, Unsupported
from core.query.plan.expression import Things, bound_condition
from core.query.spec import (
    CONDITION_DEPTH,
    CONDITION_NODES,
    Condition,
    ConditionTree,
    Dimension,
    MeasureCompare,
    OneRow,
    QuerySpec,
    RowsIn,
    condition_leaves,
    tree_shape,
)

# The fields a measure of labels does not take: its value is the label its group's
# figures choose (measure.labels).
_NOT_LABELLED = (
    "metric",
    "aggregation",
    "table",
    "column",
    "by",
    "filters",
    "rows_in",
    "gap",
    "between",
    "expression",
    "window",
    "period_shift",
    "opening",
    "divide_by",
    "denominator_scope",
    "when_missing",
    "ranked_by",
    "derive",
    "overall",
    "reading",
    "given_in",
)
# The fields a breakdown by labels does not take: its value is the label each row's
# conditions choose (dim.labels).
_NOT_LABELLED_ROW = ("column", "via", "rows_in", "bins", "time_grain", "fill", "given_in")


def _placed(things: Things | None, field: str, at: SpecPath) -> Things | None:
    """`things`, told where the spec writes what it binds: a condition refused by the name `field`
    is written at `at`, and one in it, named with dots, at its place in that."""
    if things is None:
        return None

    def placed(rows: RowsIn, name: str) -> BoundThingRows:
        inside = re.sub(r"\.(\d+)(?=\.)", r"[\1]", name.removeprefix(field))
        return things(rows, f"{at}{inside}")

    return placed


def row_conditions(
    snapshot: KnowledgeSnapshot,
    counted: str,
    written: Condition | ConditionTree,
    measure: str,
    field: str,
    at: SpecPath,
    things: Things | None = None,
) -> list[tuple[Condition | ConditionTree, BoundCondition, SpecPath]]:
    """Each condition a written one (at `at`) keeps every row by (`flat`), bound on a row of
    `counted`, and where the spec writes it: a column's entries (sticky) read only where it
    is one of them, never in an alternative or a complement. A tree, or numbers compared,
    carries its place: the plan reads each of its branches by theirs (nodes.read_paths)."""
    found: list[tuple[Condition | ConditionTree, BoundCondition, SpecPath]] = []
    for c, path in _flat_at(written, at):
        # (Refused by the place of what is refused, as the spec's own fields are named.)
        within = path.removeprefix(at).replace("[", ".").replace("]", "")
        name = f"{field}{within}"
        bound = bound_condition(snapshot, counted, c, measure, name, _placed(things, name, path))
        if isinstance(c, ConditionTree):
            _no_entries(c)
            assert isinstance(bound, BoundTree | BoundCompared | BoundOneRow | BoundThingRows)
            bound = replace(bound, source=path)
        found.append((c, bound, path))
    return found


def _flat_at(
    c: Condition | ConditionTree, at: SpecPath
) -> Iterator[tuple[Condition | ConditionTree, SpecPath]]:
    """One written condition as the conditions every row it keeps holds, each with its
    place: a group of all_of each of its own (the same list, written once more)."""
    if isinstance(c, ConditionTree) and c.all_of:
        for k, inner in enumerate(c.all_of):
            yield from _flat_at(inner, f"{at}.all_of[{k}]")
    else:
        yield c, at


def _no_entries(c: ConditionTree) -> None:
    for x in condition_leaves(c):
        if isinstance(x, Condition) and x.reading == "entries":
            raise ResolveError("condition.entries_alternative", column=x.column)
        for inner in x.among if isinstance(x, OneRow) else ():
            if isinstance(inner, Condition) and inner.reading == "entries":
                raise ResolveError("condition.entries_alternative", column=inner.column)
            if isinstance(inner, ConditionTree):
                _no_entries(inner)


def required(conditions: Iterable[BoundCondition]) -> Iterator[BoundCondition]:
    """The conditions every row a bound list keeps holds: each of the list, and those of
    an all_of in it (never one under any_of or none_of)."""
    for c in conditions:
        if isinstance(c, BoundTree) and c.kind == "all_of":
            yield from required(c.items)
        else:
            yield c


def on_columns(conditions: Iterable[BoundCondition], field: str) -> tuple[BoundPredicate, ...]:
    """The conditions of a plan that reads a column's only (a funnel's steps, a share's
    ranks): a tree, or numbers compared, not planned there yet."""
    found = tuple(conditions)
    kept = tuple(c for c in found if isinstance(c, BoundPredicate))
    if len(kept) != len(found):
        raise Unsupported("plan.unplanned", field=field)
    return kept


def columns_written(items: Iterable[Condition | ConditionTree], field: str) -> list[Condition]:
    """The written conditions of a shape that reads a column's only (a funnel, an inner
    query's rows, parts met): a tree not planned there yet."""
    found = list(items)
    kept = [c for c in found if isinstance(c, Condition)]
    if len(kept) != len(found):
        raise Unsupported("plan.unplanned", field=field)
    return kept


def labels_checked(spec: QuerySpec) -> None:
    """A measure of labels (measure.labels) is the label its group's figures choose: none
    of a figure's own fields, and never a figure: nothing is compared, ranked, sorted,
    derived or labelled by it. A breakdown by labels (dim.labels) reads no column of its
    own: its labels are its value."""
    labelled = {i for i, m in enumerate(spec.measures) if m.labels is not None}
    for i in sorted(labelled):
        m = spec.measures[i]
        taken = [name for name in _NOT_LABELLED if getattr(m, name)]
        if m.decimals is not None:
            taken.append("decimals")  # a label has no places, 0 none either
        if taken:
            raise ResolveError("labels.fields", label=m.label, fields=", ".join(taken))
    for d in spec.dimensions:
        if d.labels is not None:
            taken = [name for name in _NOT_LABELLED_ROW if getattr(d, name)]
            if taken:
                raise ResolveError("labels.fields", label=d.label, fields=", ".join(taken))
    if not labelled:
        return
    used = [
        *([spec.top.measure] if spec.top else []),
        *([spec.top_per_group.measure] if spec.top_per_group else []),
        *(x for c in spec.compare for x in (c.measure, c.other) if x is not None),
        *(x for m in spec.measures if m.derive is not None for x in m.derive.reads()),
        *(
            x
            for m in spec.measures
            if m.labels is not None
            for b in m.labels.branches
            for f in _figures(b.when)
            for x in (f.measure, f.other)
            if x is not None
        ),
    ]
    for ref in used:
        if ref in labelled:
            raise ResolveError("labels.as_figure", measure=spec.measures[ref].label)


def _figures(c: Condition | ConditionTree) -> Iterator[MeasureCompare]:
    return (x for x in condition_leaves(c) if isinstance(x, MeasureCompare))


def _shape_checked(c: Condition | ConditionTree, field: str) -> None:
    nodes, depth = tree_shape(c)
    if depth > CONDITION_DEPTH:
        raise ResolveError("condition.too_deep", field=field, depth=CONDITION_DEPTH)
    if nodes > CONDITION_NODES:
        raise ResolveError("condition.too_many", field=field, nodes=CONDITION_NODES)


def row_labels(
    snapshot: KnowledgeSnapshot, counted: str, i: int, d: Dimension, things: Things | None = None
) -> BoundLabels:
    """A breakdown's labels (dim.labels): each branch's condition on a row of `counted`,
    never a group's figure (that is a measure's labels)."""
    assert d.labels is not None
    branches = []
    for j, b in enumerate(d.labels.branches):
        if any(True for _ in _figures(b.when)):
            raise ResolveError("labels.figure_on_row", dimension=d.label)
        field = f"dimensions.{i}.labels.{j}.when"
        placed = _placed(things, field, f"dimensions[{i}].labels.branches[{j}].when")
        when = bound_condition(snapshot, counted, b.when, d.label, field, placed)
        branches.append((when, b.label))
    return BoundLabels(tuple(branches), d.labels.otherwise, source=f"dimensions[{i}]")


def group_labels(spec: QuerySpec, kinds: dict[int, str]) -> tuple[BoundGroupLabel, ...]:
    """Each measure of labels (measure.labels): its branches' conditions of the group's
    figures, each one of the spec's other measures compared with a number or another of
    its kind (`kinds`: each figure's, a number's where it is not listed), never a row's
    condition (that is a breakdown's labels)."""
    found = []
    for i, m in enumerate(spec.measures):
        if m.labels is None:
            continue
        branches = []
        for j, b in enumerate(m.labels.branches):
            field = f"measures.{i}.labels.{j}.when"
            _shape_checked(b.when, field)
            source = f"measures[{i}].labels"
            branches.append((_group_condition(spec, kinds, b.when, m.label, source), b.label))
        found.append(
            BoundGroupLabel(
                index=i,
                label=m.label,
                branches=tuple(branches),
                otherwise=m.labels.otherwise,
                source=f"measures[{i}]",
            )
        )
    return tuple(found)


def _group_condition(
    spec: QuerySpec,
    kinds: dict[int, str],
    c: Condition | ConditionTree,
    label: str,
    source: str,
) -> BoundFigureCondition:
    if isinstance(c, Condition) or any(
        x is not None for x in (c.compared, c.columns, c.one_row, c.thing_rows)
    ):
        raise ResolveError("labels.row_on_group", measure=label)
    if c.figure is not None:
        return figure_compared(spec, kinds, c.figure, source)
    kind: Literal["all_of", "any_of", "none_of"] = (
        "all_of" if c.all_of else "any_of" if c.any_of else "none_of"
    )
    items = tuple(_group_condition(spec, kinds, x, label, source) for x in c.items)
    return BoundFigureTree(kind, items)


def figure_compared(
    spec: QuerySpec, kinds: dict[int, str], c: MeasureCompare, source: str
) -> BoundCompare:
    """A figure compared with a number or another figure of its kind (Trino compares no
    date, text or boolean with a number: TYPE_MISMATCH)."""
    for ref in (c.measure, c.other):
        if ref is not None and not 0 <= ref < len(spec.measures):
            raise ResolveError("compare.index", measure=ref)
    if (c.other is None) == (c.value is None):
        raise ResolveError("compare.value")
    mine = kinds.get(c.measure, "number")
    theirs = kinds.get(c.other, "number") if c.other is not None else "number"
    if mine != theirs:
        other = spec.measures[c.other].label if c.other is not None else f"{c.value:g}"
        raise ResolveError(
            "compare.unlike", measure=spec.measures[c.measure].label, kind=mine, other=other
        )
    return BoundCompare(measure=c.measure, op=c.op, other=c.other, value=c.value, source=source)
