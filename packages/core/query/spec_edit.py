"""A follow-up's edit of the QuerySpec shown before it, typed (previous_answer.py): the
writer records what of the previous spec it removes or replaces (`SpecEdit.changed`), and
the code holds the new spec to the rest of it by structure (`unkept`), as the SQL writer's
edit is held to the SQL it edits (previous_answer.unkept).

Told "score = 0.6 x behaviour + 0.4 x relation" and asked for each customer's average
score, then "and in August?": the edit is the same spec with a period, its definition
still referred to by id (`{"definition": id}`, the payload's spec collapsed: plan/held.py),
its measures, grain, conditions, order and top as they were. A part the edit no longer
holds and `changed` does not list is sent back once with the reading's other repairs, and
said on the answer (`sent_back.unkept`); only adding is not listed.

What is compared, each by structure, never by words:

- `definition`: every held definition the previous spec refers to is still referred to;
- `period`: a period the previous spec counts by (its days, column and calendar; the words
  quoting it aside), its own or that of the rows it counts within, is still one;
- `subject`: every condition on a column every row of it holds (`required`) is still one;
- `grain`: every dimension it groups by (its column, time_grain, bins, labels) still is;
- `measures`: every measure (its metric or the figure that is, its aggregation, column, figure:
  canonical, a held definition by its id; one made of others by what those are, wherever they
  stand) is still one, the digits it is shown with aside;
- `order`: its sort and its top's direction rank by the same measure the same way, where the
  edit still has what they rank by (an order given to rows that had none is added); an edit that
  asks for no order is read by the one its rows stand in (`_moved`);
- `limit`: its top keeps the same number of rows.

An edit whose inner question is the one before, asked over again ("and on average over all of
them?"), holds what that one does.

`changed` lists a part by its kind, or by its name. A writer files what it changed under a kind
of its own choosing ("Account ID, Region -> one total count", under `subject`) and says what it
was in words, so a change that names a part the edit left out (what it is called, or the value a
condition holds the rows to) is one of that part's kind; a change of a definition is one of what
the rows are broken down by under the same label; and where the edit asks something of the rows
shown, all of them, a change of what they were, or of what they showed, says they are not shown
one by one.

(2026-12-27: of 390 turns, 32 were sent back for parts left out, 20 s each. Of 67 such readings,
run on the data, 27 were right before they were sent back and 27 after, one gained and one lost;
59 of the 67 held what they were told of in an inner question, or had said they changed it, under
another kind or by another name.)
"""

import json
import re
from collections.abc import Collection, Hashable, Iterable, Mapping, Sequence
from typing import Any

from pydantic import BaseModel, Field

from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
from core.knowledge.sql import is_time
from core.query.held import HeldDefinition, split_tag
from core.query.plan.held import canonical, collapsed, referenced, tagged
from core.query.spec import (
    Condition,
    ConditionTree,
    Dimension,
    InnerQuery,
    Measure,
    OrderKey,
    QuerySpec,
    of_measures_at,
    required,
)
from core.query.told_parts import spoken

PARTS = ("period", "subject", "grain", "measures", "definition", "order", "limit")
# The part a field of the spec holds: a writer files a change under either.
_FIELDS = {
    "filters": "subject",
    "dimensions": "grain",
    "used_terms": "definition",
    "sort": "order",
    "top": "limit",
}


class SpecChange(BaseModel):
    # Read as said (a part named otherwise lists nothing the check reads): an answer is
    # never refused for its record of what it changed.
    part: str = Field(
        description="previous_answer의 spec에서 빼거나 바꾼 부분의 종류",
        json_schema_extra={"enum": list(PARTS)},
    )
    previous: str = Field(
        default="",
        description="previous_answer의 spec에 쓰인 그대로의 그것 (정의는 그 id)",
    )
    now: str = Field(default="", description="이 spec에서 대신 쓴 것. 뺐으면 빈 문자열")


class SpecEdit(BaseModel):
    edits_previous: bool = Field(
        default=False,
        description=(
            "previous_answer가 있을 때만: 질문이 그 답을 고치면(컬럼·수치 추가, 행 좁히기, 그 "
            "행들에 대한 계산, 한 부분 바꾸기) true, 새로운 것을 물으면 false"
        ),
    )
    changed: list[SpecChange] = Field(
        default=[],
        description=(
            "edits_previous가 true일 때 previous_answer의 spec에서 빼거나 바꾼 것마다 하나씩. "
            "더하기만 한 것은 적지 않습니다"
        ),
    )


def edit_of(given: Any) -> SpecEdit | None:
    """The writer's record of its edit, read leniently: a change not in shape is no change
    listed (its part lists nothing), never a refusal. None: no record."""
    if not isinstance(given, dict) or not given:
        return None
    changed = given.get("changed")
    found = []
    for item in changed if isinstance(changed, list) else []:
        if isinstance(item, dict) and isinstance(item.get("part"), str):
            found.append(
                SpecChange(
                    part=item["part"],
                    previous=str(item.get("previous") or ""),
                    now=str(item.get("now") or ""),
                )
            )
    return SpecEdit(edits_previous=given.get("edits_previous") is True, changed=found)


def _key(value: BaseModel, *, leave: set[str]) -> str:
    return json.dumps(
        value.model_dump(mode="json", exclude_defaults=True, exclude=leave), sort_keys=True
    )


# Of a measure, what is not what it computes: its label and digits, its own conditions and what
# it says it reads.
_ASIDE = {"label", "decimals", "stated", "filters", "rows_in", "used_terms", "excluded_terms"}
# How far a measure made of others that are made of others is followed.
_STEPS = 8


def _measure(spec: QuerySpec | InnerQuery, m: Measure, steps: int = 0) -> Hashable:
    """What a measure of a spec computes: one made of others, of what those compute, wherever
    among the spec's they stand (a measure added before them moves their places)."""
    read: list[int] = []

    def at(place: int) -> int:
        if place not in read:
            read.append(place)
        return read.index(place)

    def computed(place: int) -> Hashable:
        if not 0 <= place < len(spec.measures) or steps == _STEPS:
            return place
        return _measure(spec, spec.measures[place], steps + 1)

    figure = canonical(m.expression) if m.expression is not None else None
    whole = [m.overall.within] if m.overall is not None else []
    groups = tuple(_dimension(spec, i) for within in whole for i in within)
    if m.derive is not None and m.derive.within is not None:
        groups = (_dimension(spec, m.derive.within),)
    placed = of_measures_at(m, at)
    # (Its groups are told as what they are, above.)
    leave = {name: True for name in (*_ASIDE, "expression")}
    leave |= {name: {"within"} for name in ("overall", "derive")}
    key = json.dumps(
        placed.model_dump(mode="json", exclude_defaults=True, exclude=leave), sort_keys=True
    )
    return (key, figure, groups, tuple(computed(place) for place in read))


def _as_measured[S: (QuerySpec, InnerQuery)](spec: S, metrics: Mapping[str, MetricKnowledge]) -> S:
    """A spec with each metric that is one figure of a table's rows, and no more, as that
    figure: a writer names the metric or writes what it computes."""

    def measured(m: Measure) -> Measure:
        metric = metrics.get(m.metric or "")
        if metric is None or metric.filters or metric.divide_by:
            return m
        own = {"table": metric.table, "aggregation": metric.aggregation}
        return m.model_copy(update={**own, "column": metric.target_column, "metric": None})

    return spec.model_copy(update={"measures": [measured(m) for m in spec.measures]})


def _said_measure(m: Measure) -> str:
    """A measure as its writer is told of it: a figure made of several columns by its label."""
    if m.expression is not None and m.expression.definition is not None:
        return f"{m.aggregation}({m.expression.definition})"
    if m.metric is None and m.column is None and (m.expression or m.derive or m.labels):
        return f"'{m.label}'"
    return m.metric or f"{m.aggregation}({m.column or '*'})"


def _measure_names(
    snapshot: KnowledgeSnapshot | None,
    m: Measure,
    metrics: Mapping[str, MetricKnowledge],
    terms: Mapping[str, str],
) -> list[str | None]:
    """What a measure is called: its label, its metric's name and label, its column, the
    definition it is computed by."""
    metric = metrics.get(m.metric or "")
    named = [m.metric, metric.name, metric.label] if metric is not None else [m.metric]
    held = m.definition or (m.expression.definition if m.expression is not None else None)
    column = _column_names(snapshot, m.table or "", m.column or "")
    return [m.label, *named, *column, held, terms.get(held or "")]


def _dimension_names(snapshot: KnowledgeSnapshot | None, d: Dimension) -> list[str | None]:
    return [d.label, *_column_names(snapshot, d.table, d.column)]


def _grain(d: Dimension) -> Hashable:
    return _key(d, leave={"label", "fill"})


def _periods(spec: QuerySpec) -> list[str]:
    """The periods a spec counts its rows by, each as it is told of: its own, in days or relative
    to now, and that of the rows it counts within."""
    within = spec.over.period if spec.over is not None else None
    held = (p for p in (spec.period, spec.period_relative, within) if p is not None)
    return [_key(p, leave={"quote", "year_said"}) for p in held]


def _order(spec: QuerySpec) -> Hashable:
    """What its rows are put in order by and which way: its sort's, else its top's measure."""
    if spec.dimension_order is not None:
        order = spec.dimension_order
        if order.dimension < len(spec.dimensions):
            return (_dimension(spec, order.dimension), order.descending)
    if spec.newest_period_first:
        return ("calendar", "newest_first")
    if spec.sort is not None:
        keys = [(_ordered(spec, k), k.turned) for k in spec.sort.by]
        return keys[0] if len(keys) == 1 else tuple(keys)
    if spec.top is not None:
        return (_ranked(spec, spec.top.measure), spec.top.lowest)
    return None


def _conditions(filters: Sequence[Condition | ConditionTree]) -> dict[Hashable, Condition]:
    # A condition the code placed (a defined concept's) is the code's to place again.
    return {canonical(c): c for c in required(filters) if c.defined is None}


def _ordered(spec: QuerySpec, key: OrderKey) -> Hashable:
    if key.measure is not None:
        return _ranked(spec, key.measure)
    return _dimension(spec, key.dimension or 0)


def _dimension(spec: QuerySpec | InnerQuery, index: int) -> Hashable:
    if index >= len(spec.dimensions):
        return ("dimension", index)
    return ("dimension", _key(spec.dimensions[index], leave={"label"}))


def _ranked(spec: QuerySpec, index: int) -> Hashable:
    return _measure(spec, spec.measures[index]) if 0 <= index < len(spec.measures) else index


# What rows in the order of their calendar periods are put in order by, whatever the periods are.
_CALENDAR = ("calendar",)


def _ranked_by(spec: QuerySpec) -> set[Hashable]:
    """The measures and the dimensions its rows are put in order by (_order)."""
    if spec.dimension_order is not None and spec.dimension_order.dimension < len(spec.dimensions):
        return {_dimension(spec, spec.dimension_order.dimension)}
    if spec.newest_period_first:
        return {_CALENDAR}
    if spec.sort is not None:
        return {_ordered(spec, key) for key in spec.sort.by}
    return set() if spec.top is None else {_ranked(spec, spec.top.measure)}


def _shown(spec: QuerySpec) -> set[Hashable]:
    """The measures and the dimensions of a spec's own rows, as _ranked_by has them."""
    grouped = {_dimension(spec, index) for index in range(len(spec.dimensions))}
    if _in_time(spec):
        grouped.add(_CALENDAR)
    return grouped | {_measure(spec, m) for m in spec.measures}


def _in_time(spec: QuerySpec) -> bool:
    return any(d.time_grain is not None for d in spec.dimensions)


def _moved(before: QuerySpec, after: QuerySpec) -> bool:
    """Whether the rows of an edit are in another order than the one asked before it. Ranked by
    what the edit no longer has, they are in none of its own to keep, and rows that were in none
    are given one, not another. An edit that asks for none is read by the one its rows stand in:
    "all of them, not the top 5" has them the highest first still, and rows newly broken down by
    month, or by ranges, are in the order of those (2026-12-27: each was sent back, written
    right)."""
    asked, now = _order(before), _order(after)
    if asked is None or now == asked or not _ranked_by(before) <= _shown(after):
        return False
    if now is not None:
        return True
    own = _own_order(after)
    if own is None:
        return _highest_first(after) != asked
    if own == asked or _own_order(before) is None:
        return False
    # The first n by a figure are shown in the order of their periods too.
    turned = before.sort or before.dimension_order or before.newest_period_first
    return own != _CALENDAR or bool(turned)


def _own_order(spec: QuerySpec) -> Hashable:
    """The order rows no order is asked of are in by what they are broken down by: that of their
    periods, of their ranges or of their labels (plan.single.ordered). None: by a figure."""
    if _in_time(spec):
        return _CALENDAR
    if spec.top_per_group is not None:
        return None
    ranges = next((i for i, d in enumerate(spec.dimensions) if d.bins or d.labels), None)
    if ranges is not None or not spec.measures:
        return (_dimension(spec, ranges or 0), False)
    return None


def _highest_first(spec: QuerySpec) -> Hashable:
    """The order of rows in none of their own, by a figure (plan.single.ordered): the one each
    group's first are found by, else the one made of the others, else the first."""
    if spec.top_per_group is not None:
        return (_ranked(spec, spec.top_per_group.measure), False)
    made = {
        i: m.derive.reads()
        for i, m in enumerate(spec.measures)
        if m.derive is not None and (m.derive.other is not None or m.derive.formula is not None)
    }
    inputs = {place for places in made.values() for place in places}
    return (_ranked(spec, next((i for i in made if i not in inputs), 0)), False)


# What a name says of itself beside it: "Rated power (W)".
_GLOSS = re.compile(r"\s*[(\uff08][^()\uff08\uff09]*[)\uff09]\s*$")


def _names(names: Iterable[str | None]) -> list[str]:
    """Each name as it is written, and without its gloss."""
    said = [name for name in names if name]
    return [*said, *(bare for name in said if (bare := _GLOSS.sub("", name)) != name and bare)]


def _column_names(snapshot: KnowledgeSnapshot | None, table: str, column: str) -> list[str | None]:
    """What a column is called: by its name, the end of it where it is a JSON field's path,
    and its label."""
    if not column:
        return []
    known = snapshot.tables if snapshot is not None else []
    found = (c.label for t in known if t.id == table for c in t.columns if c.name == column)
    return [column, column.rsplit(".", 1)[-1], next(found, None)]


def _condition_names(snapshot: KnowledgeSnapshot | None, c: Condition) -> list[str | None]:
    """What a condition is told by: its column, or the values it holds the rows to, as they are
    kept or as they are shown."""
    known = snapshot.tables if snapshot is not None else []
    found = [x for t in known if t.id == c.table for x in t.columns if x.name == c.column]
    values = [c.value] if isinstance(c.value, str) else c.value
    labels = [label for x in found for v in values if (label := x.value_labels.get(v))]
    called = [name for label in labels for name in (label.meaning, label.display)]
    return [*_column_names(snapshot, c.table, c.column), *values, *called]


def _dated(snapshot: KnowledgeSnapshot | None, c: Condition) -> bool:
    known = snapshot.tables if snapshot is not None else []
    return any(
        is_time(x) for t in known if t.id == c.table for x in t.columns if x.name == c.column
    )


def parts_on(spec: QuerySpec, columns: Collection[tuple[str, str]]) -> set[Hashable]:
    """What of a spec reads one of these columns (table, column), each part as what it
    computes: the conditions on them, its rows' or one figure's own, its breakdowns by them
    and its figures of them."""
    kept = [*spec.filters, *(c for m in spec.measures for c in m.filters)]
    broken = [i for i, d in enumerate(spec.dimensions) if _reads(d, columns)]
    computed = [m.model_copy(update={"filters": []}) for m in spec.measures]
    return {
        *(canonical(c) for c in kept if _reads(c, columns)),
        *(_dimension(spec, i) for i in broken),
        *(_measure(spec, m) for m in computed if _reads(m, columns)),
    }


def _reads(part: BaseModel, columns: Collection[tuple[str, str]]) -> bool:
    """Whether a part of a spec names one of these columns, itself or within it."""
    table, column = getattr(part, "table", None), getattr(part, "column", None)
    # (A formula's `column` is a reference of its own, read below.)
    if isinstance(table, str) and isinstance(column, str) and (table, column) in columns:
        return True
    held = (getattr(part, name) for name in type(part).model_fields)
    each = (x for value in held for x in (value if isinstance(value, list) else [value]))
    return any(_reads(x, columns) for x in each if isinstance(x, BaseModel))


def unkept(
    previous: QuerySpec,
    spec: QuerySpec,
    changed: Sequence[SpecChange],
    held: Mapping[str, HeldDefinition] | None = None,
    said: Sequence[Condition | ConditionTree] = (),
    snapshot: KnowledgeSnapshot | None = None,
) -> list[str]:
    """What of `previous` the edit `spec` no longer holds and `changed` does not list
    (module doc), each said: the definition by its word (`held`), a condition, a period, a
    dimension, a measure, the order, the top. Both are read with their held definitions
    collapsed to the references the writer reads and writes. `said`: the conditions the edit
    says of the whole question that the code read as a definition's own (restated_rows).
    `snapshot`: what the columns and the metrics a change may name are called."""
    filed = [(_FIELDS.get(c.part, c.part), c.previous) for c in changed]
    kinds = {kind for kind, _ in filed}
    # (What the rows were put in order by, or cut at, may still be shown.)
    words = [said for kind, said in filed if said and kind not in ("order", "limit")]
    terms = {i: d.term for i, d in (held or {}).items()}
    metrics = {m.id: m for m in snapshot.metrics} if snapshot is not None else {}
    was = collapsed(previous)
    before, after = _as_measured(was, metrics), _as_measured(collapsed(spec), metrics)
    inner = _as_measured(after.over, metrics) if after.over is not None else None
    # Asked something of the rows shown, all of them, it does not show them row by row.
    of_the_rows = inner is not None and bool(kinds & {"subject", "grain", "measures"})
    lost: list[str] = []

    def left_out(kind: str, parts: Sequence[tuple[str, Sequence[str | None]]]) -> None:
        """Those of one kind the edit no longer holds, each as it is said and what it is
        called: listed all, where the kind is, or a change names one of them."""
        called = _names(name for _, names in parts for name in names)
        if kind not in kinds and not any(spoken(name, words) for name in called):
            lost.extend(part for part, _ in parts)

    now = set(referenced(after))
    gone = [i for i in referenced(before) if i not in now]
    left_out("definition", [(f"definition '{terms.get(i, i)}'", (i, terms.get(i))) for i in gone])
    days = _periods(after)
    left_out("period", [(f"period {p}", ()) for p in _periods(before) if p not in days])
    kept = _conditions([*after.filters, *(inner.filters if inner else ()), *said])
    conditions = [c for key, c in _conditions(before.filters).items() if key not in kept]
    if "period" in kinds:
        # The day a table's rows are of, held by a condition: a change of the days asked.
        conditions = [c for c in conditions if not _dated(snapshot, c)]
    left_out(
        "subject",
        [
            (f"condition {c.column} {c.op} {c.value}", _condition_names(snapshot, c))
            for c in conditions
        ],
    )
    dimensions = [*after.dimensions, *(inner.dimensions if inner else ())]
    grain = {_grain(d) for d in dimensions}
    # A definition it says was changed: what is called so is by the new one.
    redefined = {d.label for d in dimensions} if "definition" in kinds else set()
    figures = {_measure(after, m) for m in after.measures}
    figures |= {_measure(inner, m) for m in inner.measures} if inner is not None else set()
    if not of_the_rows:
        left_out(
            "grain",
            [
                (f"dimension {d.column or d.label}", _dimension_names(snapshot, d))
                for d in before.dimensions
                if _grain(d) not in grain and d.label not in redefined
            ],
        )
        left_out(
            "measures",
            [
                (f"measure {_said_measure(m)}", _measure_names(snapshot, m, metrics, terms))
                for m, read in zip(was.measures, before.measures, strict=True)
                if _measure(before, read) not in figures
            ],
        )
    if _moved(before, after):
        left_out("order", [("order", ())])
    tops = {top.n for top in (after.top, inner.top if inner else None) if top is not None}
    if before.top is not None and before.top.n not in tops:
        left_out("limit", [(f"top {before.top.n}", ())])
    return lost


def redefined(
    previous: QuerySpec, spec: QuerySpec, held: Mapping[str, HeldDefinition]
) -> list[str]:
    """The words of the definitions `spec` refers to that the spec shown before it applied
    as another structure (its tag's digest is not the definition's now): the person
    redefined them since, and this answer applies the new one (`held.changed`)."""
    now = set(referenced(spec))
    found = []
    for tag in tagged(previous):
        id_, digest = split_tag(tag)
        d = held.get(id_)
        if d is not None and id_ in now and d.digest() != digest and d.term not in found:
            found.append(d.term)
    return found


def unkept_message(lost: Sequence[str]) -> str:
    """What the spec writer is told of what its edit dropped."""
    return (
        "[edit.unkept] 이 spec은 previous_answer의 spec을 고친다고 했지만 그 spec의 다음을 "
        "더는 담지 않고, changed에도 적지 않았습니다: "
        + "; ".join(lost)
        + '. 질문이 바꾸지 않은 것은 previous_answer의 spec 그대로 두고({"definition": id}도 '
        "그대로), 질문이 빼거나 바꾼 것만 changed에 적으세요."
    )
