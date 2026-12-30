"""An average that counts each subject once in a group, as the two aggregations it is.

The rows of its table repeat a subject (a link table naming one record several times in a
group) and the number it averages is the subject's own, the same on each of those rows. What
the subject weighs was decided (spec Repeats, `once`): an inner query is one row for each
subject in each group of the answer, holding its number, and the outer one averages them.

The question's conditions, its period and its rows elsewhere keep the inner rows; its order,
its first n, its comparisons and what it makes of its figures stay the outer question's, each
naming a figure or a breakdown by the place it had. Beside the average, the number of rows
(added up again) and of subjects are the figures two aggregations still tell. Anything else
is not planned (plan.unplanned, on the measure's `repeats`), never counted another way.
"""

from core.analysis.interpret import Aggregation
from core.query.plan.errors import Unsupported
from core.query.spec import (
    Condition,
    Dimension,
    InnerQuery,
    Measure,
    QuerySpec,
    Repeats,
)

# What a figure says of how it is shown or was read, never of what it counts.
_SHOWN = frozenset(
    {"label", "decimals", "held", "narrowed", "stated", "used_terms", "excluded_terms"}
)
# The rows or the shape of another kind of question.
_OTHER_QUESTIONS = ("over", "funnel", "during", "near", "top_share", "records_from")


def _once(m: Measure) -> bool:
    return m.repeats is not None and m.repeats.count == "once"


def _says(m: Measure) -> set[str]:
    """The fields a figure sets, but those of how it is shown."""
    return set(m.model_dump(exclude_defaults=True)) - _SHOWN


def _over(m: Measure, column: str, aggregation: Aggregation) -> Measure:
    """The outer question's figure of an inner column, shown as `m` is."""
    return Measure(
        table="over", column=column, aggregation=aggregation, label=m.label, decimals=m.decimals
    )


def _plain(d: Dimension) -> bool:
    """A breakdown an inner row holds and the outer question reads back as it is."""
    made = d.bins or d.labels or d.rows_in or d.membership or d.fill or d.given_in
    return bool(d.column) and not made


def counted_once(spec: QuerySpec) -> QuerySpec:
    """`spec` with an average of subjects counted once (module doc) written as an inner
    query and the question over it; `spec` itself without one."""
    at = next((i for i, m in enumerate(spec.measures) if _once(m)), None)
    if at is None:
        return spec
    refused = Unsupported("plan.unplanned", field=f"measures[{at}].repeats")
    first = spec.measures[at]
    assert first.repeats is not None
    table, subject = first.table, first.repeats.subject
    if (
        table is None
        or any(getattr(spec, name) for name in _OTHER_QUESTIONS)
        or not all(isinstance(c, Condition) for c in spec.filters)
        or not all(_plain(d) for d in spec.dimensions)
    ):
        raise refused
    inner: list[Measure] = []
    outer: list[Measure] = []
    dimensions = list(spec.dimensions)
    named = Dimension(table=table, column=subject, label=subject)
    if not any(d.model_copy(update={"label": subject}) == named for d in dimensions):
        dimensions.append(named)
    held = next(
        i for i, d in enumerate(dimensions) if d.model_copy(update={"label": subject}) == named
    )
    for m in spec.measures:
        said = _says(m)
        if m.derive is not None:
            outer.append(m)
        elif _once(m) and (m.table, m.repeats) == (table, first.repeats):
            of_each = {"table", "aggregation", "expression", "repeats", "given_in"}
            if m.aggregation != "avg" or said - of_each:
                raise refused
            outer.append(_over(m, f"m{len(inner)}", "avg"))
            each = Repeats(subject=subject, count="each")
            bare = {"decimals": None, "held": None, "narrowed": None}
            inner.append(m.model_copy(update={**bare, "repeats": each}))
        elif m.table == table and said == {"table", "aggregation"} and m.aggregation == "count":
            outer.append(_over(m, f"m{len(inner)}", "sum"))
            inner.append(m.model_copy(update={"decimals": None}))
        elif (
            m.table == table
            and said == {"table", "aggregation", "column"}
            and (m.aggregation, m.column) == ("count_distinct", subject)
        ):
            outer.append(_over(m, f"d{held}", "count_distinct"))
        else:
            raise refused
    return spec.model_copy(
        update={
            "over": InnerQuery(
                measures=inner,
                dimensions=dimensions,
                filters=[c for c in spec.filters if isinstance(c, Condition)],
                windows=spec.windows,
                rows_in=spec.rows_in,
            ),
            "measures": outer,
            "dimensions": [
                Dimension(table="over", column=f"d{i}", label=d.label, time_grain=d.time_grain)
                for i, d in enumerate(spec.dimensions)
            ],
            "filters": [],
            "windows": [],
            "rows_in": [],
        }
    )
