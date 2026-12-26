"""A figure rounded to decimal places as the last step of its measure: how it is shown.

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
"""

import math

from core.query.spec import Expression, Measure, QuerySpec

# The aggregations that keep one row's value of a group: of a rounded value, that value rounded.
_ONE_VALUE = frozenset({"max", "min", "first", "last"})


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


def places_shown(spec: QuerySpec) -> QuerySpec:
    """`spec` with each figure it shows that ends in a rounding to decimal places shown to
    them (`decimals`, the fewer of the two where both were written), its value the number as
    calculated."""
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
