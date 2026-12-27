"""The decimal places a figure is shown in, read where the answer shows it.

"Round the score to 2 decimals" closes a formula a person wrote out, and the writer writes
it where it was said: `max(round(score, 2))`. Of the one value a group keeps of its rows
that is the number shown, and no other: rounding keeps the order of what it rounds, so the
highest rounded is the highest, rounded. But whatever read the figure next (a rank, an
order, a cut, another figure) then read the rounded number, two scores of 3.114 and 3.106
one place. The definition table has those over the number as calculated (measure.decimals),
so the rounding is read as the measure's `decimals`, whoever wrote it where.

What is added up or averaged of rounded rows is another number (each line's tax cut to the
cent, then summed): left as it is, as is a rounding to a whole number or a larger unit (an
hour begun, a hundred), one down or up, and an inner query's, whose figure is read again.

Nor does an inner query's figure show: asked in so many places, they are the places of the
outer figure that is one of its values and asks none itself, and the outer question computes
with it as calculated. "And on average over all of them?" makes the figure just shown the
inner one, and the writer carries its places in with it (of 97 stored questions of two steps
10 did, each refused and answered by another path: 2026-12-27). They are left out where they
are the last answer's own, or the outer question says itself which of its figures is shown in
how many. Any other stays as written, and is refused (decimals.unshown): asked by this
question of a figure it does not show, or of one the outer question tells apart by its value
(a breakdown by each, an equality, how many differ, a list), which would be another one
rounded.
"""

import math
from collections.abc import Iterator

from pydantic import BaseModel

from core.query.spec import (
    ColumnsCompared,
    Condition,
    Dimension,
    Expression,
    Mapped,
    Measure,
    NumbersCompared,
    QuerySpec,
)

# The aggregations that keep one row's value of a group: of a rounded value, that value rounded.
_ONE_VALUE = frozenset({"max", "min", "first", "last"})
# The aggregations that tell its values one from another, or show every one.
_EVERY_VALUE = frozenset({"count_distinct", "list"})
# The conditions that read a number by where it lies, or by whether it is there.
_BY_PLACE = frozenset({"<", "<=", ">", ">=", "between", "is null", "is not null"})


def places_of(figure: Expression | None) -> int | None:
    """The decimal places a number is rounded to as its last step, or None."""
    rounded = figure.rounded if figure is not None else None
    if rounded is None or rounded.way != "nearest":
        return None
    places = -math.log10(rounded.unit)
    return round(places) if places >= 1 and math.isclose(places, round(places)) else None


def _places(measure: Measure) -> int | None:
    """The decimal places a measure's value is rounded to as its last step, or None."""
    return places_of(measure.expression) if measure.aggregation in _ONE_VALUE else None


def places_shown(spec: QuerySpec, edited: QuerySpec | None = None) -> QuerySpec:
    """`spec` with each figure it shows that ends in a rounding to decimal places shown to
    them (`decimals`, the fewer of the two where both were written), its value the number as
    calculated; and its inner figures' places those of the figures shown. `edited` is the
    last answer's spec, where this one edits it."""
    spec = _of_the_shown(spec, edited)
    measures = []
    for measure in spec.measures:
        places = _places(measure)
        if places is None or measure.expression is None or measure.expression.rounded is None:
            measures.append(measure)
            continue
        if measure.decimals is not None:
            places = min(places, measure.decimals)
        update = {"expression": measure.expression.rounded.of, "decimals": places}
        measures.append(measure.model_copy(update=update))
    return spec if measures == spec.measures else spec.model_copy(update={"measures": measures})


def _of_the_shown(spec: QuerySpec, edited: QuerySpec | None) -> QuerySpec:
    """`spec` with the places of its inner figures given to the outer figures that show them,
    and left out where nothing shows them (module docstring)."""
    over = spec.over
    if over is None or all(m.decimals is None for m in over.measures):
        return spec
    told_apart = set(_by_value(spec.model_copy(update={"over": None})))
    asked = {f"m{i}": m.decimals for i, m in enumerate(over.measures) if f"m{i}" not in told_apart}

    def shown(m: Measure) -> Measure:
        if m.decimals is not None or m.aggregation not in _ONE_VALUE:
            return m
        return m.model_copy(update={"decimals": asked.get(m.column or "")})

    measures = [shown(m) for m in spec.measures]
    # Said of what is shown, here or in the answer this one edits.
    said = any(m.decimals is not None for m in measures)
    before = {m.decimals for m in edited.measures} if edited is not None else set()
    inner = [
        m.model_copy(update={"decimals": None})
        if f"m{i}" in asked and (said or m.decimals in before)
        else m
        for i, m in enumerate(over.measures)
    ]
    kept = over.model_copy(update={"measures": inner})
    return spec.model_copy(update={"measures": measures, "over": kept})


def _by_value(part: BaseModel) -> Iterator[str]:
    """The columns a part of an outer question reads by their very values: a breakdown by each
    of them, an equality, the numbers they stand for, how many differ, a list of them."""
    if isinstance(part, Dimension) and part.bins is None and part.labels is None:
        yield part.column
    if isinstance(part, Condition) and part.op not in _BY_PLACE:
        yield part.column
    if isinstance(part, Mapped):
        yield part.column
    if isinstance(part, Measure) and part.aggregation in _EVERY_VALUE:
        yield from [part.column] if part.column else []
        yield from _columns(part.expression)
    if isinstance(part, NumbersCompared) and part.op in ("=", "!="):
        yield from _columns(part.expression)
        yield from _columns(part.other)
    if isinstance(part, ColumnsCompared) and part.op in ("=", "!="):
        yield from (part.column.column, part.other.column)
    for name in type(part).model_fields:
        held = getattr(part, name)
        for x in held if isinstance(held, list) else [held]:
            if isinstance(x, BaseModel):
                yield from _by_value(x)


def _columns(figure: Expression | None) -> Iterator[str]:
    yield from (column for _, column in (figure.columns() if figure is not None else []))
