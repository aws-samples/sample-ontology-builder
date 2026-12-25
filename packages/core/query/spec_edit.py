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
- `period`: a period the previous spec holds (its days, column and calendar; the words
  quoting it aside) is the same;
- `subject`: every condition on a column every row of it holds (`required`) is still one;
- `grain`: every dimension it groups by (its column, time_grain, bins, labels) still is;
- `measures`: every measure (its metric, aggregation, column, figure: canonical, a held
  definition by its id) is still one;
- `order`: its sort and its top's direction rank by the same measure the same way;
- `limit`: its top keeps the same number of rows.
"""

import json
from collections.abc import Collection, Hashable, Mapping, Sequence
from typing import Any

from pydantic import BaseModel, Field

from core.query.held import HeldDefinition, split_tag
from core.query.plan.held import canonical, collapsed, referenced, tagged
from core.query.spec import Condition, ConditionTree, Measure, OrderKey, QuerySpec, required

PARTS = ("period", "subject", "grain", "measures", "definition", "order", "limit")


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


def _measure(m: Measure) -> Hashable:
    # Its label, its own conditions and what it says it reads are not what it computes.
    leave = {"label", "stated", "filters", "rows_in", "used_terms", "excluded_terms"}
    figure = canonical(m.expression) if m.expression is not None else None
    return (_key(m, leave=leave | {"expression"}), figure)


def _said_measure(m: Measure) -> str:
    if m.expression is not None and m.expression.definition is not None:
        return f"{m.aggregation}({m.expression.definition})"
    return m.metric or f"{m.aggregation}({m.column or '*'})"


def _period(spec: QuerySpec) -> Hashable:
    leave = {"quote", "year_said"}
    return (
        None if spec.period is None else _key(spec.period, leave=leave),
        None if spec.period_relative is None else _key(spec.period_relative, leave=leave),
    )


def _said_period(spec: QuerySpec) -> str:
    said = spec.period or spec.period_relative
    return "" if said is None else _key(said, leave={"quote", "year_said"})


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


def _top(spec: QuerySpec) -> int | None:
    return None if spec.top is None else spec.top.n


def _conditions(filters: Sequence[Condition | ConditionTree]) -> dict[Hashable, Condition]:
    # A condition the code placed (a defined concept's) is the code's to place again.
    return {canonical(c): c for c in required(filters) if c.defined is None}


def _ordered(spec: QuerySpec, key: OrderKey) -> Hashable:
    if key.measure is not None:
        return _ranked(spec, key.measure)
    return _dimension(spec, key.dimension or 0)


def _dimension(spec: QuerySpec, index: int) -> Hashable:
    if index >= len(spec.dimensions):
        return ("dimension", index)
    return ("dimension", _key(spec.dimensions[index], leave={"label"}))


def _ranked(spec: QuerySpec, index: int) -> Hashable:
    return _measure(spec.measures[index]) if 0 <= index < len(spec.measures) else index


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
        *(_measure(m) for m in computed if _reads(m, columns)),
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
) -> list[str]:
    """What of `previous` the edit `spec` no longer holds and `changed` does not list
    (module doc), each said: the definition by its word (`held`), a condition, a period, a
    dimension, a measure, the order, the top. Both are read with their held definitions
    collapsed to the references the writer reads and writes. `said`: the conditions the edit
    says of the whole question that the code read as a definition's own (restated_rows)."""
    listed = {c.part for c in changed}
    before, after = collapsed(previous), collapsed(spec)
    terms = {i: d.term for i, d in (held or {}).items()}
    lost: list[str] = []
    if "definition" not in listed:
        now = set(referenced(after))
        lost += [f"definition '{terms.get(i, i)}'" for i in referenced(before) if i not in now]
    if "period" not in listed and _period(before) not in ((None, None), _period(after)):
        lost.append(f"period {_said_period(before)}")
    if "subject" not in listed:
        now_conditions = _conditions([*after.filters, *said])
        lost += [
            f"condition {c.column} {c.op} {c.value}"
            for key, c in _conditions(before.filters).items()
            if key not in now_conditions
        ]
    if "grain" not in listed:
        now_grain = {_key(d, leave={"label", "fill"}) for d in after.dimensions}
        lost += [
            f"dimension {d.column or d.label}"
            for d in before.dimensions
            if _key(d, leave={"label", "fill"}) not in now_grain
        ]
    if "measures" not in listed:
        now_measures = {_measure(m) for m in after.measures}
        lost += [
            f"measure {_said_measure(m)}"
            for m in before.measures
            if _measure(m) not in now_measures
        ]
    if "order" not in listed and _order(before) is not None and _order(after) != _order(before):
        lost.append("order")
    if "limit" not in listed and before.top is not None and _top(after) != before.top.n:
        lost.append(f"top {before.top.n}")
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
