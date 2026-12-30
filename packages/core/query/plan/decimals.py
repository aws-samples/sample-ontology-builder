"""Definition table measure.decimals: a figure the question (or the person's answer) asks
shown in so many decimal places is rounded where the answer shows it, on the answer's own
outputs (the Project under its order and cut) and nowhere below them: what orders the
rows, cuts them to the first n, ranks, compares or derives another figure reads the value
before (lower_nodes.ordered_query rounds the rows under the outermost order, which orders
them by their values; a series's, in the rows cut_first cuts by its buckets). A figure read
as a share is shown as a percentage (readings.py, as the answer reads its columns): its
places are the percentage's, two more of the fraction the rows hold. So are those of a figure
named a percentage that is one over another nothing says the unit of: it is shown as it stands,
and rounded to the one place asked 0.473 would be 0.5 of what was to be read.

A figure is rounded half away from zero as the decimal it stands for
(lower_nodes._decimal_rounding): a DOUBLE as the decimal its 15 significant digits write
(exact_numbers.decimal_round, as a model's SQL is rounded), so 0.285, held as
0.28499999999999998, is 0.29 and 17.475 computed as 17.474999999999998 is 17.48, where
the engine's ROUND of the double itself takes both down (tests/conformance/trino.json
round.double_binary, round.double_as_decimal.*); one of more digits than a double holds at
those places as the engine rounds it; a DECIMAL exactly; a whole number as it is. Refused
before the plan, never left unread: an inner query's figure (decimals.unshown), a figure
of text, a day or a time (decimals.not_number), a label (labels.fields).
"""

from dataclasses import replace

from core.knowledge.model import KnowledgeSnapshot
from core.query.plan.errors import Unsupported
from core.query.plan.nodes import Limit, Plan, Project, Sort
from core.query.readings import percentages_unsaid, spec_readings
from core.query.spec import QuerySpec


def shown_rounded(snapshot: KnowledgeSnapshot, spec: QuerySpec, plan: Plan) -> Plan:
    """The plan with each output of a measure asked in so many decimal places marked with
    the places it is shown in; the plan as it was when none is asked. A plan whose rows
    shown hold no output of its own for a measure asked so (none is planned yet) is
    unplanned: the places are never left unread."""
    asked = {i: m.decimals for i, m in enumerate(spec.measures) if m.decimals is not None}
    if not asked:
        return plan
    shown = _shown(plan)
    figures = {o.name for o in shown.outputs if o.role == "measure"} if shown else set()
    for i in asked:
        if f"m{i}" not in figures:
            raise Unsupported("plan.unplanned", field=f"measures[{i}].decimals")
    assert shown is not None
    readings = spec_readings(snapshot, spec, [m.label for m in spec.measures])
    finer = {i for i, r in enumerate(readings) if r in ("percent", "percentage_points")}
    finer |= percentages_unsaid(snapshot, spec)
    places = {f"m{i}": d + 2 if i in finer else d for i, d in asked.items()}
    outputs = tuple(
        replace(o, decimals=places[o.name]) if o.name in places and o.role == "measure" else o
        for o in shown.outputs
    )
    return _with_shown(plan, replace(shown, outputs=outputs))


def _shown(plan: Plan) -> Project | None:
    """The Project under the answer's order and cut: the rows the answer shows (None: no
    projection of its own)."""
    while isinstance(plan, Sort | Limit):
        plan = plan.input
    return plan if isinstance(plan, Project) else None


def _with_shown(plan: Plan, shown: Project) -> Plan:
    """The plan with the Project under its order and cut replaced, the layers kept."""
    if isinstance(plan, Sort):
        return replace(plan, input=_with_shown(plan.input, shown))
    if isinstance(plan, Limit):
        below = _with_shown(plan.input, shown)
        assert isinstance(below, Sort)
        return replace(plan, input=below)
    return shown
