"""The first and the last of a thing's dates held against a day, for the calculations
core.query.written_sql reads.

A document says "a helper is new who came first in the last forty days", or "nobody was there
since May", and SQL says it by the least or the greatest of a thing's dates:
`EACH(chores.helper_id, MIN(chores.done_on)) >= CURRENT_DATE - INTERVAL '40' DAY`. A spec holds
what a thing's rows come to against a number and never against a day. What the words say of them it
has all the same, for it is about which rows there are:

- the first is so late where one is and none is earlier, and so early where one is;
- the last is so early where one is and none is later, and so late where one is.

What stands round the first or the last (`DATE_DIFF('day', EACH(...), CURRENT_DATE) < 40`) stands
round the date of a row in its place, and is later or more, or earlier or less, the later that date
is. Held against what is no one day for every thing, a date or a number of its own, it is left as it
is written.
"""

from typing import NamedTuple

from sqlglot import exp

from core.query.spec import CompareOp
from core.query.written_sql import (
    _COMPARISONS,
    _FLIPPED,
    _OPPOSITE,
    Limit,
    Reader,
    _given,
    _is_each,
    _open,
    _said_or_not,
    _to_day,
)


class _Picked(NamedTuple):
    """The first of some dates, or the last: as it is written, whether the first, a row's own date
    in its place, and what is said of the rows it is among."""

    at: exp.Expr
    first: bool
    date: exp.Expr
    kept: list[exp.Expr]


def by_its_rows(reader: Reader, e: exp.Expr) -> list[Limit] | None:
    """What a comparison of the first or the last of a thing's dates says of how many rows it has;
    None: it is no such comparison."""
    said, so = _said_or_not(e)
    if isinstance(said, exp.Between) and so:
        of, low, high = (said.args[name].copy() for name in ("this", "low", "high"))
        above = by_its_rows(reader, exp.GTE(this=of, expression=low))
        below = by_its_rows(reader, exp.LTE(this=of.copy(), expression=high))
        return None if above is None or below is None else [*above, *below]
    op, every = _COMPARISONS.get(type(said)), [x for x in said.walk() if _is_each(x)]
    if op in (None, "=", "!=") or len(every) != 1 or len(every[0].expressions) < 2:
        return None
    [each] = every
    key, made, *more = _given(each)
    if (picked := _picked(reader, made)) is None or _of_a_row(said):
        return None
    rises, turned = _rises(said.this, each), _rises(said.expression, each)
    if rises is None and turned is None:
        return None
    if rises is None:
        op, rises = _FLIPPED[op], turned
    if not so:
        op = _OPPOSITE[op]
    of_a_row = said.transform(lambda x: _in_place(made, picked) if _is_each(x) else x)
    held, not_held = (of_a_row, exp.Not(this=of_a_row.copy()))[:: 1 if so else -1]

    def limit(rows: exp.Expr, how_many: CompareOp) -> Limit:
        kept = exp.Where(this=exp.and_(*(x.copy() for x in (*picked.kept, rows))))
        count = exp.Filter(this=exp.Count(this=picked.date.copy()), expression=kept)
        of = exp.Anonymous(this="EACH", expressions=[key.copy(), count, *more])
        found = reader._limit(reader._of_a_thing(of, e), how_many, 0.0, e)
        as_written = {"sql": reader._written(each)}
        return found.model_copy(update={"of": found.of.model_copy(update=as_written)})

    # (Of a later date too, once it is so of one.)
    of_later = (op in (">", ">=")) == rises
    one_is, none_is_not = limit(held, ">"), limit(not_held, "=")
    return [one_is, none_is_not] if of_later == picked.first else [one_is]


def _picked(reader: Reader, made: exp.Expr) -> _Picked | None:
    """The first or the last of the dates `made` is made of alone; None: it is of something else."""
    at = _open(made)
    while (inside := _to_day(at) or (at.this if isinstance(at, exp.Cast) else None)) is not None:
        at = _open(inside)
    kept, most = [], at
    if isinstance(at, exp.Filter):
        kept, most = [at.expression.this], _open(at.this)
    if not isinstance(most, exp.Min | exp.Max) or most.expressions:
        return None
    date = _open(most.this)
    while (chosen := _of_some(date)) is not None:
        date, when = chosen
        kept.append(when)
    if reader._times.when(date) is None:
        return None
    return _Picked(at, isinstance(most, exp.Min), date, kept)


def _of_some(e: exp.Expr) -> tuple[exp.Expr, exp.Expr] | None:
    """What a CASE of one branch and no ELSE gives, and of which rows."""
    if not isinstance(e, exp.Case) or e.this is not None or e.args.get("default") is not None:
        return None
    [one, *more] = e.args["ifs"]
    return None if more else (_open(one.args["true"]), one.this)


def _in_place(made: exp.Expr, picked: _Picked) -> exp.Expr:
    """`made` with the date of a row where the first or the last of them stands."""
    whole = made.copy()
    [at] = [x for x in whole.walk() if x == picked.at][:1]
    put = exp.Paren(this=picked.date.copy())
    return put if at is whole else (at.replace(put), whole)[1]


def _of_a_row(said: exp.Expr) -> bool:
    """Whether what a number of a thing is held against, or stands beside, is a row's own."""
    beside = said.transform(lambda x: exp.Literal.number(1) if _is_each(x) else x)
    return any(isinstance(x, exp.Column) for x in beside.walk())


def _rises(e: exp.Expr, each: exp.Expr) -> bool | None:
    """Whether `e` is later, or more, the later the date `each` is that stands in it (True), or
    earlier or less (False); None: it does not stand there, or beside something else."""
    e, so = _open(e), True
    while e is not each:
        if isinstance(e, exp.DateDiff | exp.Sub):  # from the second to the first
            later = any(x is each for x in e.this.walk())
            so, e = so == later, e.this if later else e.expression
        elif isinstance(e, exp.Add):
            e = e.this if any(x is each for x in e.this.walk()) else e.expression
        elif isinstance(e, exp.DateAdd | exp.Cast):
            e = e.this
        elif (of := _to_day(e)) is not None:
            e = of
        else:
            return None
        e = _open(e)
    return so
