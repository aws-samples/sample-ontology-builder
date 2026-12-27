"""What kept the rows of the answer before a follow-up, and keeps those of its own no more, with
nothing in its place: said on the answer (`scope.previous_left_out`).

Told how many of June's paid orders Seoul had, then asked "and of every branch?": the edit holds
its rows to June and to paid, to Seoul no more, and records that as changed (spec_edit). Who asked
for it sees it confirmed. Where nobody did ("and their average amount?", the writer having left
June out too), the number is of other rows than its reader takes it to be of, and the answer says
which. A part lost unrecorded is sent back once (spec_edit.unkept); what is lost again is said
here too.

What the answer itself shows in the place of what is gone is not said (`_Instead`):

- another value of the same column, other days, another number the same figure is held to;
- a breakdown of the rows shown by the column: each of its values is there;
- the same condition on one figure alone ("what share of all orders is that?").

What one figure of several was held to alone goes with that figure: asked for it no more, nobody
counts on it. What every figure was held to alike is what the question was held to.

(2026-12-28, stored follow-ups edited from one answer by a spec into another: 5 of 233 of three
full runs say something here, each what the person had asked to leave out, and 1 of 68 of four
others.)
"""

from collections.abc import Collection, Hashable, Iterator, Mapping, Sequence
from typing import Literal

from pydantic import BaseModel

from core.knowledge.labels import labelled
from core.knowledge.model import KnowledgeSnapshot
from core.query.held import HeldDefinition
from core.query.notes import Note, note
from core.query.plan.held import _rewritten, canonical
from core.query.plan.render import _group_said
from core.query.restated_rows import in_words, number_said
from core.query.shown_values import column_labels
from core.query.spec import (
    ColumnRef,
    Condition,
    ConditionTree,
    During,
    Period,
    QuerySpec,
    RelativePeriod,
    RowsIn,
    Window,
)
from core.query.spec_edit import (
    Keeps,
    _compared,
    _Edit,
    _Listed,
    _Lost,
    _parts,
    _read,
    _Rows,
    between,
)
from core.query.spec_forms import Filter, Question, days_of, key_of

# What a condition on the day of a counted row is on beside its column: a period is in the place
# of one, and one in that of a period.
_DAYS = "days"


def left_out_notes(
    previous: QuerySpec,
    spec: QuerySpec,
    held: Mapping[str, HeldDefinition],
    said: Sequence[Filter],
    snapshot: KnowledgeSnapshot,
) -> list[Note]:
    """The answer's note of what kept the rows of `previous` that its edit `spec` left out, none
    where it left out nothing (`said`: spec_edit.unkept's)."""
    edit = between(previous, spec, _Listed(()), held, said, snapshot)
    words = _Words(edit, held, snapshot)
    found = [x for kept in _left_out(edit) if (x := words.of(kept))]
    if not found:
        return []
    *before, conditions = [x for i, x in enumerate(found) if x not in found[:i]]
    for one in reversed(before):
        conditions = note("condition.next", first=one, rest=conditions)
    return [note("scope.previous_left_out", conditions=conditions)]


def _left_out(edit: _Edit) -> Iterator[Keeps]:
    """What kept the rows of the answer before, all of them or those of a figure still asked for,
    and has nothing in its place."""
    instead = _Instead(edit)
    named = {i for q in edit.before for i in _definitions(q)}
    lost = [
        *(x for x in edit.definitions() if not named.isdisjoint(x.called)),
        *edit.concepts(),
        *edit.rows(),
        *_of_every_figure_lost(edit),
        *_of_one_figure_lost(edit),
        *edit.periods(),
    ]
    for x in lost:
        if x.what is not None and not instead.has(x.what):
            yield x.what
    now = _compared(edit.after)
    for c in _compared(edit.before):
        if not any(c.figure & x.figure for x in now):
            each = c.value if isinstance(c.value, tuple) else (c.value,)
            values = [number_said(v) if isinstance(v, float) else str(v) for v in each]
            to = _listed(c.op, values) if c.beside is None else c.beside.label
            yield Keeps(f"{c.of.label} {_sign(c.op)} {to}", ())


# In the place of what is gone.


def _holds(
    part: BaseModel, counted: Collection[str | None]
) -> Iterator[tuple[Hashable, frozenset[Hashable]]]:
    """Each thing within a part of a spec that keeps rows: what it is, and what it keeps them by,
    their columns, the table another row is looked for in, the days of what is counted."""
    for p in _parts(part):
        if isinstance(p, Condition):
            days = [_DAYS] if p.table in counted and days_of(p) is not None else []
            yield canonical(p), frozenset([(p.table, p.column), *days])
        elif isinstance(p, Period):
            yield (_DAYS, p.start, p.end), frozenset([_DAYS])
        elif isinstance(p, RelativePeriod):
            yield key_of(p, leave=set()), frozenset([_DAYS])
        elif isinstance(p, RowsIn | During):
            yield key_of(p, leave=set()), frozenset([_read(p)])
        elif isinstance(p, Window) or (isinstance(p, ConditionTree) and not p.items):
            columns = _read(p)
            assert isinstance(columns, frozenset)
            yield key_of(p, leave=set()), columns


class _Instead:
    """What an edit holds its rows by, of all of them or of one figure, and shows them by."""

    def __init__(self, edit: _Edit) -> None:
        self._were, are = (edit.counted(questions) for questions in (edit.before, edit.after))
        was = {key for q in edit.before for key, _ in _holds(q.meant, self._were)}
        now = [
            held
            for part in (*(q.meant for q in edit.after), *edit.beside)
            for held in _holds(part, are)
        ]
        self._there = {key for key, _ in now}
        # By what it does anew: what stood beside the part gone stands there still, for itself.
        self._by = {on for key, keeps in now if key not in was for on in keeps}
        self._by |= {(d.table, d.column) for d in edit.after[0].meant.dimensions}
        self._by |= {("rows", table) for table in are - self._were}

    def has(self, kept: Keeps) -> bool:
        """Whether a part of what kept rows is there still, or something is in its place."""
        return any(
            key in self._there or bool(by & self._by)
            for part in kept.parts
            for key, by in _holds(part, self._were)
        )


# What the figures of a question are held to alone.


def _counting(edit: _Edit, q: Question) -> list[_Rows]:
    """What holds the rows of each figure of a question that counts rows itself."""
    own = zip(q.said.measures, edit.own(q), strict=True)
    return [rows for m, rows in own if m.derive is None and m.labels is None]


def _forms(rows: _Rows) -> set[Hashable]:
    return {canonical(form) for forms in rows.filters for form in forms} | {
        key_of(r, leave=set()) for r in rows.rows_in
    }


def _of_every_figure_lost(edit: _Edit) -> Iterator[_Lost]:
    """What every figure of a question was held to alone, and all the rows of the edit are not."""
    for q in edit.before:
        first, *others = _counting(edit, q) or [_Rows()]
        each = [_forms(rows) for rows in others]
        alike = _Rows(
            [forms for forms in first.filters if all({*map(canonical, forms)} & x for x in each)],
            [r for r in first.rows_in if all(key_of(r, leave=set()) in x for x in each)],
        )
        yield from edit.rows_lost(alike, [*edit.was, alike], edit.now)


def _of_one_figure_lost(edit: _Edit) -> Iterator[_Lost]:
    """What a figure was held to alone that the edit still has, held to less. Of figures that differ
    in that alone, where fewer are left than there were, nothing says which of them those are."""
    were, are = (
        [x for q in questions for x in zip(q.figures, edit.own(q), strict=True)]
        for questions in (edit.before, edit.after)
    )
    for keys, own in were:
        again = [rows for figure, rows in are if figure & keys]
        if len(again) >= sum(not figure.isdisjoint(keys) for figure, _ in were):
            for rows in again:
                yield from edit.less(own, rows)


def _definitions(q: Question) -> Iterator[str]:
    """The held definitions a question keeps all its rows by."""
    for c in q.forms.written.filters:
        for p in _parts(c):
            if isinstance(p, ConditionTree) and p.definition is not None:
                yield p.definition


# In words.

_SIGNS = {"!=": "≠", ">=": "≥", "<=": "≤"}
# A list of values and a range, by the sign that says as much.
_READ_AS = {"in": "=", "not in": "!=", "between": "="}


def _sign(op: str) -> str:
    said = _READ_AS.get(op, op)
    return _SIGNS.get(said, said)


def _listed(op: str, values: Sequence[str]) -> str:
    return ("~" if op == "between" else ", ").join(values)


class _Words:
    """What kept rows as its reader is told of it: a column by its label, a sign, its values by
    what they stand for; a number computed on each row by what the answer before called it."""

    def __init__(
        self, edit: _Edit, held: Mapping[str, HeldDefinition], snapshot: KnowledgeSnapshot
    ) -> None:
        self._held, self._snapshot = held, snapshot
        self._tables = {t.id for t in snapshot.tables}
        self._called = {
            canonical(m.expression): told.label
            for q in edit.before
            for form in q.forms
            for m, told in zip(form.measures, q.said.measures, strict=True)
            if m.expression is not None
        }

    def of(self, kept: Keeps) -> Note | str:
        said = kept.said
        if isinstance(said, str):
            return said
        if isinstance(said, RelativePeriod):
            return ""  # an answer's is the days it was read as
        if isinstance(said, Period):
            days = str(said.start) if said.start == said.end else f"{said.start}~{said.end}"
            return days if said.column is None else f"{self._column(said.column)} {days}"
        if isinstance(said, Window):
            apart = f"{self._column(said.column)} - {self._column(said.anchor)}"
            return f"{said.start_days}d ≤ {apart} < {said.end_days}d"
        if isinstance(said, During):
            start, end = (self._label(said.table, name) for name in (said.start, said.end))
            return f"{start} ≤ {self._column(said.column)} ≤ {end}"
        if isinstance(said, RowsIn):
            return self._alone(said)
        return self._condition(said, top=True)

    def _condition(self, c: Filter, *, top: bool = False) -> Note | str:
        if isinstance(c, ConditionTree):
            match c.none_of:
                case [Condition(op="=" | "in") as only]:
                    return self._alone(only.model_copy(update={"op": "!="}))
            kind: Literal["all_of", "any_of", "none_of"] = "any_of" if c.any_of else "none_of"
            if c.items:
                each = [self._condition(x) for x in c.items]
                return _group_said("all_of" if c.all_of else kind, each, top)
            n = c.compared
            called = self._called.get(canonical(n.expression)) if n is not None else None
            if n is not None and n.value is not None and called:
                return f"{called} {_sign(n.op)} {number_said(n.value)}"
        return self._alone(c)

    def _alone(self, part: Filter | RowsIn) -> str:
        """In the words any language reads (restated_rows), each code as what it stands for, and a
        list or a range of values by a sign."""

        def read(at: str, node: BaseModel, tree: bool) -> Condition | None:
            if not isinstance(node, Condition) or node.code_set is not None:
                return None
            values = node.value if isinstance(node.value, list) else [node.value]
            names = column_labels(self._snapshot, node.table, node.column)
            said = _listed(node.op, [names.get(v, v) for v in values])
            return node.model_copy(update={"op": _READ_AS.get(node.op, node.op), "value": said})

        return in_words(self._snapshot, self._held, _rewritten(part, read))

    def _column(self, column: ColumnRef) -> str:
        return self._label(column.table, column.column)

    def _label(self, table: str, column: str) -> str:
        return labelled(self._snapshot, table, column) if table in self._tables else column
