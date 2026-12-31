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

What is compared, each by structure, never by words, and by what it is, however its writer wrote
it (spec_forms):

- `definition`: every held definition the previous spec refers to is still referred to, or what it
  says is written out; and every concept people defined that it counts within, or outside of,
  still is one (defined_concepts: the code places what it says by the word alone);
- `period`: a period the previous spec counts by (its days, column and calendar; the words
  quoting it aside), its own or that of the rows it counts within, is still one, or its days are
  what conditions keep;
- `subject`: every condition on a column every row of it holds (`required`) is still one, and so
  is all else that keeps its rows (`_kept`, `_compared`): conditions held to as one (one of
  several, none of several, numbers compared), rows a thing has elsewhere or has none of, days
  from another date or while a row elsewhere lasts, and what a group's figure is held to. Of the
  question, of the inner one whose rows it counts, and of one figure alone while that is asked;
- `grain`: every dimension it groups by (its column, time_grain, bins, labels) still is, and what
  makes a row of its inner question, where the edit has one;
- `measures`: every measure (its metric or the figure that is, its aggregation, column, figure:
  canonical, a held definition by its id; one made of others by what those are, wherever they
  stand) is still one, the digits it is shown with aside;
- `order`: its sort and its top's direction rank by the same measure the same way, where the
  edit still has what they rank by (an order given to rows that had none is added); an edit that
  asks for no order is read by the one its rows stand in (`_moved`);
- `limit`: its top keeps the same number of rows, that of each group and that of the inner
  question, and those before the first shown are still left out.

An edit whose inner question is the one before, asked over again ("and on average over all of
them?"), holds what that one does.

`changed` lists a part by its kind, or by its name. A writer files what it changed under a kind
of its own choosing ("Account ID, Region -> one total count", under `subject`) and says what it
was in words, so a change that names a part the edit left out (what it is called, or the value a
condition holds the rows to) is one of that part's kind. Conditions are nothing to one another, so
a change that says one by name and no more lists that one alone ("Seoul -> Daegu", the paid orders
left out beside it), and a change of the days asked is one of the days of what is counted, not of
another table's ("joined in 2026"). A condition still there by other values is changed, which its
writer may say in words that name no column of it. A change of a definition is one of what
the rows are broken down by under the same label; and where the edit asks something of the rows
shown, all of them, a change of what they were, or of what they showed, says they are not shown
one by one.

A condition on a column that the edit holds by another value is changed too, whatever part its
writer files that under, and what a figure was broken down by goes with it where the edit lists
things and no figure (2026-12-31: 5 of 17 told of a part, none of which it had lost).

A period it lists as changed and left as it was is told as well (`unmoved`): "and July?" of an
answer of August, written of August again. (2026-12-28: 33 of the 626 edits stored from three full
runs and six business ones list a period, and none of them left it as it was.)

(2026-12-27: of 390 turns, 32 were sent back for parts left out, 20 s each. Of 67 such readings,
run on the data, 27 were right before they were sent back and 27 after, one gained and one lost;
59 of the 67 held what they were told of in an inner question, or had said they changed it, under
another kind or by another name. 2026-12-28: of the 437 edits written in three full runs, 62 were
told of a part, 36 of those for the way it was written alone: 26 are now. What is compared since,
one figure's own conditions and all that an inner question holds, was left out unsaid by none.)
"""

import json
import re
from collections.abc import Collection, Hashable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import cached_property
from typing import Any, NamedTuple, cast

from pydantic import BaseModel, Field

from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
from core.knowledge.sql import is_time
from core.query.defined_concepts import uses
from core.query.held import HeldDefinition, split_tag
from core.query.over_columns import INNER_NAME
from core.query.plan.held import canonical, referenced, tagged
from core.query.plan.periods import Days
from core.query.plan_only import by_choice
from core.query.spec import (
    Condition,
    ConditionTree,
    Dimension,
    During,
    InnerQuery,
    Measure,
    Moment,
    NumbersCompared,
    OrderKey,
    Period,
    QuerySpec,
    RelativePeriod,
    RowsIn,
    Window,
)
from core.query.spec_forms import (
    INNER,
    Filter,
    Form,
    Forms,
    Place,
    Question,
    as_there,
    compared,
    days_of,
    days_on,
    definitions_in,
    dimension_of,
    each_of,
    key_of,
    measure_of,
    place_of,
    ranked_of,
    read_on,
    said_by,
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


# What a part is told of by, and what it is called.


def _said_measure(m: Measure) -> str:
    """A measure as its writer is told of it: a figure made of several columns, or a held
    definition's over many rows, by its label."""
    if m.expression is not None and m.expression.definition is not None:
        return f"{m.aggregation}({m.expression.definition})"
    made = m.expression or m.derive or m.labels or m.definition
    if m.metric is None and m.column is None and made:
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


def _periods(spec: QuerySpec | InnerQuery) -> list[Period | RelativePeriod]:
    """The periods a question counts its rows by: in days, or relative to now."""
    relative = spec.period_relative if isinstance(spec, QuerySpec) else None
    return [p for p in (spec.period, relative) if p is not None]


# The order its rows are in.


def _order(spec: QuerySpec) -> Hashable:
    """What its rows are put in order by and which way: its sort's, else its top's measure."""
    if spec.dimension_order is not None:
        order = spec.dimension_order
        if order.dimension < len(spec.dimensions):
            return (dimension_of(spec, order.dimension), order.descending)
    if spec.newest_period_first:
        return ("calendar", "newest_first")
    if spec.sort is not None:
        keys = [(_ordered(spec, k), k.turned) for k in spec.sort.by]
        return keys[0] if len(keys) == 1 else tuple(keys)
    if spec.top is not None:
        return (ranked_of(spec, spec.top.measure), spec.top.lowest)
    return None


def _ordered(spec: QuerySpec, key: OrderKey) -> Hashable:
    if key.measure is not None:
        return ranked_of(spec, key.measure)
    return dimension_of(spec, key.dimension or 0)


# What rows in the order of their calendar periods are put in order by, whatever the periods are.
_CALENDAR = ("calendar",)


def _ranked_by(spec: QuerySpec) -> set[Hashable]:
    """The measures and the dimensions its rows are put in order by (_order)."""
    if spec.dimension_order is not None and spec.dimension_order.dimension < len(spec.dimensions):
        return {dimension_of(spec, spec.dimension_order.dimension)}
    if spec.newest_period_first:
        return {_CALENDAR}
    if spec.sort is not None:
        return {_ordered(spec, key) for key in spec.sort.by}
    return set() if spec.top is None else {ranked_of(spec, spec.top.measure)}


def _shown(spec: QuerySpec) -> set[Hashable]:
    """The measures and the dimensions of a spec's own rows, as _ranked_by has them."""
    grouped = {dimension_of(spec, index) for index in range(len(spec.dimensions))}
    if _in_time(spec):
        grouped.add(_CALENDAR)
    return grouped | {measure_of(spec, m) for m in spec.measures}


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
        return (dimension_of(spec, ranges or 0), False)
    return None


def _highest_first(spec: QuerySpec) -> Hashable:
    """The order of rows in none of their own, by a figure (plan.single.ordered): the one each
    group's first are found by, else the one made of the others, else the first."""
    if spec.top_per_group is not None:
        return (ranked_of(spec, spec.top_per_group.measure), False)
    made = {
        i: m.derive.reads()
        for i, m in enumerate(spec.measures)
        if m.derive is not None and (m.derive.other is not None or m.derive.formula is not None)
    }
    inputs = {place for places in made.values() for place in places}
    return (ranked_of(spec, next((i for i in made if i not in inputs), 0)), False)


_WORDS = re.compile(r"\w+")
# What a name says of itself beside it: "Rated power (W)".
_GLOSS = re.compile(r"\s*[(\uff08][^()\uff08\uff09]*[)\uff09]\s*$")


def _names(names: Iterable[str | None]) -> list[str]:
    """Each name as it is written, and without its gloss."""
    said = [name for name in names if name]
    return [*said, *(bare for name in said if (bare := _GLOSS.sub("", name)) != name and bare)]


def _says_only(text: str, names: Sequence[str]) -> bool:
    """Whether a text has a word, and none but those of these names."""
    own = [word for name in names for word in _WORDS.findall(name)]
    said = _WORDS.findall(text)
    return bool(said) and all(any(spoken(word, [w]) for word in own) for w in said)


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


def _parts(part: BaseModel) -> Iterator[BaseModel]:
    """A part of a spec and every part within it."""
    yield part
    held = (getattr(part, name) for name in type(part).model_fields)
    for value in held:
        for x in value if isinstance(value, list) else [value]:
            if isinstance(x, BaseModel):
                yield from _parts(x)


def _names_within(snapshot: KnowledgeSnapshot | None, part: BaseModel) -> list[str | None]:
    """What a part made of others is told by: the table whose rows it is of, each column it reads
    and each value it holds rows to."""
    known = snapshot.tables if snapshot is not None else []
    named: list[str | None] = []
    for p in _parts(part):
        table, column = getattr(p, "table", None), getattr(p, "column", None)
        if isinstance(p, Condition):
            named += _condition_names(snapshot, p)
        elif isinstance(table, str) and isinstance(column, str):
            named += _column_names(snapshot, table, column)
        elif isinstance(p, RowsIn | During):
            called = next(((t.name, t.label) for t in known if t.id == p.table), ())
            named += [p.table.rsplit(".", 1)[-1], *called]
    return named


def _said_condition(c: Condition | ConditionTree, terms: Mapping[str, str] | None = None) -> str:
    """A condition as its writer is told of it: one made of several by each of them, a held
    definition's by its word (`terms`)."""
    if isinstance(c, Condition):
        return f"{c.column} {c.op} {c.value}"
    if c.definition is not None:
        return f"definition '{(terms or {}).get(c.definition, c.definition)}'"
    for kind in ("all_of", "any_of", "none_of"):
        if branches := getattr(c, kind):
            return f"{kind}({', '.join(_said_condition(b, terms) for b in branches)})"
    read = [p for p in _parts(c) if isinstance(getattr(p, "column", None), str)]
    return f"compared({', '.join(dict.fromkeys(str(getattr(p, 'column', '')) for p in read))})"


def _said_rows(rows: RowsIn) -> str:
    where = f" ({', '.join(_said_condition(c) for c in rows.filters)})" if rows.filters else ""
    return f"condition {'rows' if rows.present else 'no rows'} in {rows.table}{where}"


def _said_within(w: Window | During) -> str:
    if isinstance(w, During):
        return f"condition {w.column.column} from {w.start} to {w.end} of {w.table}"
    return f"condition {w.column.column} {w.start_days}..{w.end_days} days from {w.anchor.column}"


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
        *(dimension_of(spec, i) for i in broken),
        *(measure_of(spec, m) for m in computed if _reads(m, columns)),
    }


def _reads(part: BaseModel, columns: Collection[tuple[str, str]]) -> bool:
    """Whether a part of a spec names one of these columns, itself or within it."""
    return any(
        isinstance(table := getattr(p, "table", None), str)
        and isinstance(column := getattr(p, "column", None), str)
        and (table, column) in columns
        for p in _parts(part)
    )


# What holds the rows a part of a spec is of.


class Keeps(NamedTuple):
    """What keeps rows: as who asked may be told of it, itself or by its word, and each part of
    the spec it is."""

    said: Filter | RowsIn | Window | During | Period | RelativePeriod | str
    parts: Sequence[BaseModel]


@dataclass(frozen=True)
class _Rows:
    """The rows of a question, or of one figure of it alone, by what holds them."""

    filters: Sequence[Forms[Filter]] = ()
    rows_in: Sequence[RowsIn] = ()
    within: Sequence[Window | During] = ()
    # The periods, each with a column it is read on.
    periods: Sequence[tuple[Place, Period]] = ()
    # The numbers computed on each row, and what the figure that shows one is called.
    figures: Sequence[tuple[Hashable, str]] = ()


def _days(rows: Sequence[_Rows]) -> dict[Place, Days]:
    """The days each column of these rows is held to."""
    conditions = [c for r in rows for _, _, c in r.filters if isinstance(c, Condition)]
    return days_on([p for r in rows for p in r.periods], conditions)


@dataclass(frozen=True)
class _Kept:
    """What a spec keeps its rows by that is no condition each of them holds by itself: what it
    is in each form (`whole`), or its kind and the conditions it is made of (`own`, `parts`); what
    it reads (`of`); as its writer is told of it, and what it is called; and it itself."""

    whole: frozenset[Hashable]
    own: Hashable
    parts: frozenset[Hashable]
    of: Hashable
    said: str
    called: Sequence[str | None]
    what: Keeps

    def held_by(self, now: _Kept) -> bool:
        """Whether another is it, or is made of all it was and of more: what an edit only adds to
        is not listed ("customers of no order", then "web orders only")."""
        return bool(self.whole & now.whole) or (self.own == now.own and self.parts <= now.parts)


def _read(part: BaseModel) -> Hashable:
    """The columns a part reads and the table whose rows it looks for: what it is about, whatever
    it holds them to."""
    places = {
        (table, column)
        for p in _parts(part)
        if isinstance(table := getattr(p, "table", None), str)
        and isinstance(column := getattr(p, "column", None), str)
    }
    return ("rows", part.table) if isinstance(part, RowsIn | During) else frozenset(places)


def _kept(
    rows: _Rows,
    snapshot: KnowledgeSnapshot | None,
    terms: Mapping[str, str],
    *,
    dates: bool,
) -> list[_Kept]:
    """The conditions rows are held to as one (one of several, none of several, two numbers or
    columns of a row compared), the rows elsewhere and the days from another date they are kept
    by; without `dates`, whatever days those are of. What the code placed for a concept is the
    code's to place again."""
    found: list[_Kept] = []
    for forms in rows.filters:
        told, c = forms.said, forms.meant
        if isinstance(c, Condition) or any(
            isinstance(p, Condition) and p.defined for p in _parts(c)
        ):
            continue
        computed = {canonical(p.expression) for p in _parts(c) if isinstance(p, NumbersCompared)}
        # A definition within it, by its id and its word.
        held = [p.definition for p in _parts(told) if isinstance(p, Form) and p.definition]
        called = _names_within(snapshot, told)
        # A number compared is called what the figure computed so is.
        called += [name for figure, name in rows.figures if figure in computed]
        called += [name for i in held for name in (i, terms.get(i))]
        whole = frozenset(canonical(form) for form in forms)
        kind: Hashable = "any_of" if c.any_of else "none_of" if c.none_of else canonical(c)
        made_of = frozenset(canonical(b) for b in (*c.any_of, *c.none_of))
        said = f"condition {_said_condition(told, terms)}"
        what = Keeps(told, (c,))
        found.append(_Kept(whole, kind, made_of, _read(c), said, called, what))
    leave: dict[str, Any] = {"filters": True, "period": {"quote", "year_said"} if dates else True}
    for r in rows.rows_in:
        if r.defined is None:
            written = r.model_dump(mode="json", exclude_defaults=True, exclude=leave)
            own = json.dumps(written, sort_keys=True)
            held_to = frozenset(canonical(c) for c in r.filters)
            whole = frozenset([(own, held_to)])
            called, what = _names_within(snapshot, r), Keeps(r, (r,))
            found.append(_Kept(whole, own, held_to, _read(r), _said_rows(r), called, what))
    for w in rows.within if dates else ():
        days = key_of(w, leave=set())
        called, what = _names_within(snapshot, w), Keeps(w, (w,))
        whole, said = frozenset([days]), _said_within(w)
        found.append(_Kept(whole, days, frozenset(), _read(w), said, called, what))
    return found


@dataclass(frozen=True)
class _Compared:
    """What a question holds its groups to: a figure of theirs compared, by what it computes in
    any form or by what it is called, with a number or with another (`other`)."""

    figure: frozenset[Hashable]
    op: str
    value: Hashable
    other: frozenset[Hashable] | None
    # The figure and the other as their writer is told of them, and whether its groups are the
    # rows another question counts.
    of: Measure
    beside: Measure | None
    inner: bool

    def held_by(self, now: _Compared) -> bool:
        if (self.op, self.value) != (now.op, now.value) or not self.figure & now.figure:
            return False
        return self.other == now.other or bool(self.other and now.other and self.other & now.other)


def _compared(questions: Sequence[Question]) -> list[_Compared]:
    """What a spec holds its groups to (`compare`), and those of its inner question by a condition
    on a figure of theirs, of the question asked of them."""
    found: list[_Compared] = []
    figures: list[frozenset[Hashable]] = []
    for at, q in enumerate(questions):
        called = [{("called", name) for name in _names([m.label])} for m in q.said.measures]
        figures = [keys | names for keys, names in zip(q.figures, called, strict=True)]
        for c in q.meant.compare:
            if all(0 <= place < len(figures) for place in (c.measure, c.other or 0)):
                other = None if c.other is None else figures[c.other]
                beside = None if c.other is None else q.said.measures[c.other]
                key, of = figures[c.measure], q.said.measures[c.measure]
                found.append(_Compared(key, c.op, c.value, other, of, beside, at > 0))
    asked = questions[0].as_is.filters if len(questions) > 1 else []
    for one in each_of(Forms(asked, asked, asked)):
        held = _of_figure(one.written)
        if held is not None and held[0] < len(figures):
            place, op, value = held
            of = questions[-1].said.measures[place]
            found.append(_Compared(figures[place], op, value, None, of, None, True))
    return found


def _of_figure(c: Filter) -> tuple[int, str, Hashable] | None:
    """The place of the inner question's figure a condition is on, and what it holds that to."""
    if isinstance(c, Condition):
        table, column, op, value = c.table, c.column, c.op, _number(c.value)
    elif c.compared is not None and (read := c.compared.expression.column) is not None:
        table, column, op, value = read.table, read.column, c.compared.op, c.compared.value
    else:
        return None
    named = INNER_NAME.match(column) if table == INNER else None
    figure = named is not None and named[1] == "m" and value is not None
    return (int(named[2]), op, value) if named is not None and figure else None


def _number(value: str | list[str]) -> Hashable:
    """A value a condition holds a figure to: as the number it writes."""
    if isinstance(value, list):
        return tuple(_number(v) for v in value)
    try:
        return float(value)
    except ValueError:
        return value


# What an edit left out.


@dataclass(frozen=True)
class _Lost:
    """A part of the spec before that its edit no longer holds: as its writer is told of it, what
    it is called, and the kinds a change of it may be filed under, its own the first; and what it
    kept rows by (left_out)."""

    said: str
    called: Sequence[str | None]
    kinds: Sequence[str]
    what: Keeps | None = None
    # A condition whose column the edit holds by another value.
    by_another: bool = False


@dataclass(frozen=True)
class _Listed:
    """What an edit's record says it removed or replaced: the kind of each change, and what its
    writer says that was."""

    filed: Sequence[tuple[str, str]]

    @cached_property
    def kinds(self) -> frozenset[str]:
        return frozenset(kind for kind, _ in self.filed)

    @cached_property
    def words(self) -> list[str]:
        # (What the rows were put in order by, or cut at, may still be shown.)
        return [said for kind, said in self.filed if said and kind not in ("order", "limit")]

    @cached_property
    def of_its_parts(self) -> bool:
        """Whether a change is one of its rows, of what they are broken down by or of its figures:
        what one of its days, its order or its number of rows says is none of these."""
        return any(kind not in ("period", "order", "limit") for kind in self.kinds)

    def left_out(self, parts: Iterable[_Lost], *, each: bool = False) -> list[str]:
        """Those of one kind that are lost and not listed: all are, where the kind is, or where a
        change names one of them. Of parts that are nothing to one another (`each`), one a change
        names and says no more than is all that it lists; with other words beside the name it may
        tell of more, in its writer's own."""
        lost = list(parts)
        called = [_names(p.called) for p in lost]
        # (One the edit holds by another value is changed, whatever figure its writer says it of.)
        named = [
            (p.by_another and self.of_its_parts) or any(spoken(name, self.words) for name in own)
            for p, own in zip(lost, called, strict=True)
        ]
        if not any(named):
            return [p.said for p in lost if self.kinds.isdisjoint(p.kinds)]
        if not each:
            return []
        of = [name for own, told in zip(called, named, strict=True) if told for name in own]
        listing = [
            said
            for kind, said in self.filed
            if kind == lost[0].kinds[0]
            or (said in self.words and any(spoken(name, [said]) for name in of))
        ]
        if not all(_says_only(said, of) for said in listing):
            return []
        return [p.said for p, told in zip(lost, named, strict=True) if not told]


@dataclass(frozen=True)
class _Edit:
    """A spec and its edit, each by its questions, the one asked first (spec_forms)."""

    before: Sequence[Question]
    after: Sequence[Question]
    # What each held definition of one row is, by its id.
    forms: Mapping[str, Form]
    # The conditions the edit says of the whole question that the code read as a definition's own.
    beside: Sequence[Filter]
    listed: _Listed
    snapshot: KnowledgeSnapshot | None
    metrics: Mapping[str, MetricKnowledge]
    terms: Mapping[str, str]

    def _of(self, q: Question) -> _Rows:
        """What holds the rows of a question."""
        written, _, spec = q.forms
        during = [spec.during] if isinstance(spec, QuerySpec) and spec.during else []
        measures = zip(q.said.measures, spec.measures, strict=True)
        return _Rows(
            filters=list(each_of(Forms(*(form.filters for form in q.forms)))),
            rows_in=spec.rows_in,
            within=[*spec.windows, *during],
            periods=[
                (at, p)
                for p in _periods(spec)
                if isinstance(p, Period)
                for at in read_on(p, written.measures, self.snapshot)
            ],
            figures=[(canonical(m.expression), told.label) for told, m in measures if m.expression],
        )

    @cached_property
    def was(self) -> list[_Rows]:
        return [self._of(q) for q in self.before]

    @cached_property
    def now(self) -> list[_Rows]:
        """What the edit holds all its rows to, whichever of its questions says it: each condition
        of a definition it refers to, too."""
        alone = [*(q.meant.filters for q in self.after), list(self.beside)]
        own = [_Rows(list(each_of(Forms(c, c, c)))) for c in alone]
        return [*map(self._of, self.after), *own]

    @cached_property
    def figures(self) -> frozenset[Hashable]:
        return frozenset().union(*(keys for q in self.after for keys in q.figures))

    @cached_property
    def grain(self) -> frozenset[Hashable]:
        return frozenset().union(*(keys for q in self.after for keys in q.grain))

    def definitions(self) -> Iterator[_Lost]:
        """The held definitions it refers to no more, nor says itself what they do."""
        now = set(referenced(self.after[0].forms.written))
        nodes = _parts(self.after[0].meant)
        written = {canonical(p) for p in nodes if isinstance(p, Filter | Form)}
        for i in referenced(self.before[0].forms.written):
            says = said_by(self.forms[i]) if i in self.forms else [None]
            if i not in now and not written.issuperset(says):
                term = self.terms.get(i)
                what = Keeps(term or i, [self.forms[i]] if i in self.forms else [])
                yield _Lost(f"definition '{term or i}'", (i, term), ("definition",), what)

    def concepts(self) -> Iterator[_Lost]:
        """The concepts people defined that it counts within, or outside of, no more. The code
        holds its rows to one by the word it lists alone (defined_concepts)."""
        if self.snapshot is None:
            return
        was, now = (cast(QuerySpec, qs[0].forms.written) for qs in (self.before, self.after))
        listed = {(u.term.term, u.out) for u in uses(self.snapshot, now)}
        written = {
            canonical(p) for q in self.after for p in _parts(q.meant) if isinstance(p, Condition)
        }
        for u in uses(self.snapshot, was):
            term = u.term.term
            by = [p for p in _parts(was) if getattr(p, "defined", None) == term]
            placed = {canonical(p) for p in by if isinstance(p, Condition)}
            if (term, u.out) not in listed and not (placed and placed <= written):
                listed.add((term, u.out))
                called = [term, *u.term.synonyms, *(form.label for form in u.term.i18n.values())]
                what = Keeps(f"≠ {term}" if u.out else term, by)
                yield _Lost(f"definition '{term}'", called, ("definition",), what)

    def periods(self) -> Iterator[_Lost]:
        """The periods its rows are counted by no more, nor held to the days of by conditions."""
        aside = {"quote", "year_said"}
        now = {key_of(p, leave=aside) for q in self.after for p in _periods(q.meant)}
        were, are = _days(self.was), _days(self.now)
        for q, rows in zip(self.before, self.was, strict=True):
            for p in _periods(q.meant):
                on = [at for at, read in rows.periods if read is p]
                as_days = on and all(were[at] == are.get(at) for at in on)
                if not as_days and (key := key_of(p, leave=aside)) not in now:
                    yield _Lost(f"period {key}", (), ("period",), Keeps(p, (p,)))

    def conditions(self) -> Iterator[_Lost]:
        """What holds all its rows, its groups or the rows of one figure to less than before."""
        yield from self.rows()
        yield from self._groups_lost()
        yield from self._own_lost()

    def rows(self) -> Iterator[_Lost]:
        """What holds all its rows, or all those it counts within, to less than before."""
        for rows in self.was:
            # (A condition on a figure of the inner question is what its groups are held to.)
            own = [c for c in rows.filters if _of_figure(c.written) is None]
            yield from self.rows_lost(replace(rows, filters=own), self.was, self.now)

    def rows_lost(self, rows: _Rows, was: Sequence[_Rows], now: Sequence[_Rows]) -> Iterator[_Lost]:
        """What holds `rows`, of `was`, and none of `now` holds its own to."""
        dated = "period" in self.listed.kinds
        singles = [c for r in now for forms in r.filters for c in forms if isinstance(c, Condition)]
        kept, held_by = {canonical(c) for c in singles}, {(c.table, c.column) for c in singles}
        held = {canonical(c) for r in was for forms in r.filters for c in forms}
        others = {(c.table, c.column) for c in singles if canonical(c) not in held}
        were, are = _days(was), _days(now)
        for forms in rows.filters:
            told, c = forms.said, forms.meant
            if not isinstance(c, Condition) or c.defined is not None:
                continue
            if any(canonical(form) in kept for form in forms):
                continue
            if days_of(c) is not None and were[place_of(c)] == are.get(place_of(c)):
                continue
            # The day a table's rows are of, held by a condition: a change of the days asked. One of
            # another table's (who joined in 2026) is no day of what is counted, and is kept unless
            # the edit holds that column to other days.
            of_these = c.table in self._counted or (c.table, c.column) in held_by
            if dated and of_these and _dated(self.snapshot, c):
                continue
            called, what = _names_within(self.snapshot, told), Keeps(told, (c,))
            by_another = (c.table, c.column) in others
            said = f"condition {_said_condition(told)}"
            yield _Lost(said, called, ("subject",), what, by_another=by_another)
        again = [k for r in now for k in _kept(r, self.snapshot, self.terms, dates=not dated)]
        # One that still is, of the same columns or rows by other values, is changed, which its
        # writer says in words of its own ("load greater than 50"), and is not left out.
        of = {k.of for k in again} if self.listed.of_its_parts else set()
        for k in _kept(rows, self.snapshot, self.terms, dates=not dated):
            if k.of not in of and not any(k.held_by(other) for other in again):
                yield _Lost(k.said, k.called, ("subject",), k.what)

    @cached_property
    def _counted(self) -> set[str | None]:
        """The tables whose rows the spec before counts."""
        return self.counted(self.before)

    def counted(self, questions: Sequence[Question]) -> set[str | None]:
        """The tables whose rows the figures of these questions count."""
        counted = [m for q in questions for m in q.forms.written.measures]
        named = [self.metrics.get(m.metric or "") for m in counted]
        return {
            m.table if metric is None else metric.table
            for m, metric in zip(counted, named, strict=True)
        }

    def _groups_lost(self) -> Iterator[_Lost]:
        """What it holds no group's figure to any more."""
        now = _compared(self.after)
        changed = [c.figure for c in now] if self.listed.of_its_parts else []
        for c in _compared(self.before):
            # (Of a figure no longer asked for, it is told of as the figure is.)
            if not c.inner and not c.figure & self.figures:
                continue
            if not any(c.held_by(x) for x in now) and not any(c.figure & x for x in changed):
                beside = " beside another" if c.other is not None else ""
                held_to = f"{beside} {c.op} {'' if c.value is None else c.value}".rstrip()
                said = f"condition {_said_measure(c.of)}{held_to}"
                yield _Lost(said, self._names_of(c.of), ("subject",))

    def _own_lost(self) -> Iterator[_Lost]:
        """What holds the rows of one figure alone, where the edit has that figure still and holds
        its rows, and all, to less."""
        again = [x for q in self.after for x in zip(q.figures, self.own(q), strict=True)]
        for q in self.before:
            for told, keys, own in zip(q.said.measures, q.figures, self.own(q), strict=True):
                left = [self.less(own, rows) for figure, rows in again if figure & keys]
                for part in min(left, key=len, default=()):
                    called = [*part.called, *self._names_of(told)]
                    yield _Lost(f"{part.said} of '{told.label}'", called, ("subject", "measures"))

    def less(self, own: _Rows, rows: _Rows) -> list[_Lost]:
        """What holds the rows of a figure alone, `own`, and holds neither all those of the edit
        nor those of a figure of it alone, `rows`."""
        return list(self.rows_lost(own, [*self.was, own], [*self.now, rows]))

    def own(self, q: Question) -> list[_Rows]:
        """What holds the rows of each figure of a question alone."""
        each = map(Forms[Measure]._make, zip(*(f.measures for f in q.forms), strict=True))
        return [
            _Rows(list(each_of(Forms(*(m.filters for m in forms)))), forms.meant.rows_in)
            for forms in each
        ]

    def _names_of(self, m: Measure) -> list[str | None]:
        return _measure_names(self.snapshot, m, self.metrics, self.terms)

    @cached_property
    def _asks_of_the_rows(self) -> bool:
        """Asked something of the rows shown, all of them, it does not show them row by row."""
        listed = not self.listed.kinds.isdisjoint(("subject", "grain", "measures"))
        return len(self.after) > 1 and listed

    def breakdowns(self) -> Iterator[_Lost]:
        """What its rows, and those they are of, are broken down by no more."""
        if "measures" in self.listed.kinds and not self.after[0].forms.written.measures:
            return  # its figures left out for a list of things: what they were by went with them
        # A definition it says was changed: what is called so is by the new one.
        changed = "definition" in self.listed.kinds
        redefined = {d.label for q in self.after for d in q.meant.dimensions} if changed else set()
        one_each = len(self.before) == len(self.after)
        for at, q in enumerate(() if self._asks_of_the_rows else self.before[: len(self.after)]):
            # (Of the question asked, by the one asked now; one asked over again is the inner one.)
            again = self.grain if at or not one_each else frozenset().union(*self.after[at].grain)
            for told, keys in zip(q.said.dimensions, q.grain, strict=True):
                if not keys & again and told.label not in redefined:
                    called = _dimension_names(self.snapshot, told)
                    yield _Lost(f"dimension {told.column or told.label}", called, ("grain",))

    def measures(self) -> Iterator[_Lost]:
        """The figures it computes no more."""
        asked = self.before[0]
        for told, keys in zip(asked.said.measures, asked.figures, strict=True):
            if not keys & self.figures and not self._asks_of_the_rows:
                yield _Lost(f"measure {_said_measure(told)}", self._names_of(told), ("measures",))

    def order(self) -> Iterator[_Lost]:
        """The order its rows are in no more."""
        each = zip(self.before[0].forms, self.after[0].forms, strict=True)
        if all(_moved(cast(QuerySpec, was), cast(QuerySpec, now)) for was, now in each):
            yield _Lost("order", (), ("order",))

    def limits(self) -> Iterator[_Lost]:
        """The number of rows it is cut at no more, or of rows of each group."""
        before, after = cast(QuerySpec, self.before[0].said), cast(QuerySpec, self.after[0].said)
        tops = {top.n for q in self.after if (top := q.meant.top) is not None}
        for q in self.before:
            if (top := q.meant.top) is not None and top.n not in tops:
                yield _Lost(f"top {top.n}", (), ("limit",))
        # (Others asked for next, "and the ten after those?", are not those left out.)
        if before.offset and not after.offset:
            yield _Lost(f"rows after the first {before.offset}", (), ("limit",))
        each = before.top_per_group
        if each is not None and each.dimension < len(before.dimensions):
            # (Of groups no longer asked for, it is told of as they are; of one, it is its top.)
            by = before.dimensions[each.dimension]
            tops |= {after.top_per_group.n} if after.top_per_group is not None else set()
            if each.n not in tops and self.before[0].grain[each.dimension] & self.grain:
                yield _Lost(f"top {each.n} of each {by.column or by.label}", (), ("limit",))


def between(
    previous: QuerySpec,
    spec: QuerySpec,
    listed: _Listed,
    held: Mapping[str, HeldDefinition],
    said: Sequence[Filter],
    snapshot: KnowledgeSnapshot | None,
) -> _Edit:
    """A spec and its edit beside each other (`unkept` has what each argument is)."""
    if snapshot is not None:
        # A relationship named from other rows than it was before is the same one.
        previous, spec = by_choice(previous, snapshot), by_choice(spec, snapshot)
        said = [by_choice(c, snapshot) for c in said]
    metrics = {m.id: m for m in snapshot.metrics} if snapshot is not None else {}
    forms = definitions_in(spec, previous)
    before, after = compared(previous, spec, forms, metrics)
    return _Edit(
        before=before,
        after=after,
        forms={i: as_there(form, spec) for i, form in forms.items()},
        beside=said,
        listed=listed,
        snapshot=snapshot,
        metrics=metrics,
        terms={i: d.term for i, d in held.items()},
    )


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
    dimension, a measure, the order, the top. `said`: the conditions the edit says of the whole
    question that the code read as a definition's own (restated_rows). `snapshot`: what the
    columns and the metrics a change may name are called."""
    listed = _Listed([(_FIELDS.get(c.part, c.part), c.previous) for c in changed])
    edit = between(previous, spec, listed, held or {}, said, snapshot)
    return [
        *listed.left_out(edit.definitions()),
        *listed.left_out(edit.concepts()),
        *listed.left_out(edit.periods()),
        *listed.left_out(edit.conditions(), each=True),
        *listed.left_out(edit.breakdowns()),
        *listed.left_out(edit.measures()),
        *listed.left_out(edit.order()),
        *listed.left_out(edit.limits()),
    ]


# What of a spec says which days are counted, beside a condition that writes one.
_TIMES = (Period, RelativePeriod, Window, During, RowsIn, Moment)


def _times(questions: Sequence[Question]) -> set[Hashable]:
    """What of each question says which days its figures are of, the words quoting them aside."""
    found: set[Hashable] = set()
    for at, q in enumerate(questions):
        for p in _parts(q.meant):
            if isinstance(p, _TIMES):
                found.add((at, key_of(p, leave={"quote", "year_said"})))
            elif isinstance(p, Condition) and days_of(p) is not None:
                found.add((at, canonical(p)))
            elif isinstance(p, Measure) and p.moved is not None:
                found.add((at, p.moved))
    return found


def unmoved(
    previous: QuerySpec,
    spec: QuerySpec,
    changed: Sequence[SpecChange],
    snapshot: KnowledgeSnapshot | None = None,
) -> bool:
    """Whether an edit whose writer says it changed the period (`changed`) is of the days
    `previous` was: "and July?" after an answer of August, written of August again. The question's
    days and its inner one's are each its own: a period moved to the rows counted within is a
    change. So is any day another part of it says, a condition's or a figure's."""
    if all(c.part != "period" for c in changed):
        return False
    edit = between(previous, spec, _Listed([]), {}, (), snapshot)
    return _times(edit.before) == _times(edit.after)


def dated_as_before(
    previous: QuerySpec,
    spec: QuerySpec,
    in_days: QuerySpec,
    changed: Sequence[SpecChange],
    snapshot: KnowledgeSnapshot,
) -> QuerySpec:
    """`spec`, an edit of `previous` that counts its rows over the same days (`in_days`: `spec`,
    its period as days) and names no date for them, by the date `previous` counted them by:
    "and in May?", asked again of May, is May by the date it was. Told that it no longer held the
    period, its writer wrote all of it again to name that date (2026-12-31: 5 of 17 follow-ups told
    of a part). As it is where it names one, says other days, lists the period as `changed`, or
    counts rows of another table."""
    before, now = previous.period, in_days.period
    if before is None or before.column is None or now is None or now.column is not None:
        return spec
    if any(c.part == "period" for c in changed):
        return spec
    if (before.start, before.end, before.calendar) != (now.start, now.end, now.calendar):
        return spec
    edit = between(previous, spec, _Listed([]), {}, (), snapshot)
    if not edit.counted(edit.after) <= edit.counted(edit.before):
        return spec
    said = "period" if spec.period is not None else "period_relative"
    period = getattr(spec, said).model_copy(update={"column": before.column})
    return spec.model_copy(update={said: period})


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
        + '. 질문이 바꾸지 않은 것은 previous_answer의 spec에 있는 그대로({"definition": id}도 '
        "그대로) 이번 호출에 적고, 질문이 빼거나 바꾼 것만 changed에 적으세요."
    )


# What it is told where it lists a period as changed that is as it was (unmoved).
UNMOVED = (
    "[edit.unmoved] changed에 period를 바꿨다고 적었는데, 이 spec이 세는 날짜는 "
    "previous_answer의 spec과 같습니다. 질문이 다른 기간을 물었으면 그 기간을 period나 "
    "period_relative에 적으세요(모든 날짜를 물었으면 둘 다 비웁니다). 질문이 기간을 바꾸지 "
    "않았으면 이 spec을 그대로 두고 changed에서 period만 빼세요."
)
