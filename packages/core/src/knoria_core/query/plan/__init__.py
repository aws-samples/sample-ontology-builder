"""The phase 2 compiler: QuerySpec -> resolve -> plan -> check -> lower -> render
(COMPILER-DESIGN.md §2). M1: the single-table shape.

Not on the answer path yet: the phase 1 compiler (query/compiler) answers, and this one
is compiled beside it in tests and the oracle until the shadow run (M4).
"""

from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any

from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query.notes import Note
from knoria_core.query.plan.bound import BoundSpec
from knoria_core.query.plan.check import (
    check_i11,
    check_i12,
    check_i14,
    check_plan,
    project_of,
)
from knoria_core.query.plan.errors import PlanBug, PlanRefusal, ResolveError, Unsupported
from knoria_core.query.plan.lower import lower
from knoria_core.query.plan.nodes import Filter, Limit, Plan, Sort
from knoria_core.query.plan.periods import LOCAL_ZONE, AsOf, today
from knoria_core.query.plan.render import derive_notes, describe, explain_text
from knoria_core.query.plan.resolve import resolve
from knoria_core.query.plan.single import plan_single
from knoria_core.query.spec import QuerySpec
from knoria_core.sqltree import render

__all__ = [
    "LOCAL_ZONE",
    "PlanBug",
    "PlanCompiled",
    "PlanRefusal",
    "ResolveError",
    "Unsupported",
    "compile_plan",
]


@dataclass(frozen=True)
class PlanCompiled:
    sql: str
    # The same query without the rules the person may not see ("": there are none).
    checked_sql: str
    explain: str
    explain_json: dict[str, Any]
    # The head of the answer (the days counted, their coverage, the clock) and the notes.
    head: tuple[Note, ...]
    notes: tuple[Note, ...]
    reads: frozenset[str]
    base_table: str
    labels: tuple[str, ...]
    code_columns: dict[str, str] = field(default_factory=dict)
    name_columns: dict[str, str] = field(default_factory=dict)
    # A time series longer than an answer kept its newest periods.
    newest_kept: bool = False
    plan: Plan | None = field(default=None, compare=False, repr=False)
    bound: BoundSpec | None = field(default=None, compare=False, repr=False)


def _without_hidden(plan: Any) -> Any:
    """The plan with the rules the person may not see taken out."""
    if isinstance(plan, Filter) and plan.hidden:
        return _without_hidden(plan.input)
    inner = getattr(plan, "input", None)
    if inner is None:
        return plan
    return replace(plan, input=_without_hidden(inner))


def _newest_kept(plan: Plan) -> bool:
    """A series cut to its newest rows: read newest first, cut, then shown in time order."""
    if not (isinstance(plan, Sort) and isinstance(plan.input, Limit)):
        return False
    inner = plan.input.input.keys.keys
    return bool(inner) and inner[0].desc and inner[0].output == plan.keys.keys[0].output


def compile_plan(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    *,
    today_is: date | None = None,
    as_of: AsOf = "calendar",
    question: str | None = None,
) -> PlanCompiled:
    """`today_is`: the calendar's today (default: today in LOCAL_ZONE); `as_of`: the
    project's clock for relative periods; `question`: the words a stated period's quote
    must be in."""
    bound = resolve(snapshot, spec, today=today_is or today(), as_of=as_of, question=question)
    plan = plan_single(bound)
    check_plan(plan, bound)
    lowered = lower(plan)
    hidden = any(f.hidden for f in _filters(plan))
    checked = lower(plan, drop_hidden=True) if hidden else None
    stripped = lower(_without_hidden(plan)) if hidden else None
    check_i11(snapshot, lowered, checked, stripped)
    shown = project_of(plan)
    check_i14(shown, lowered)
    said = derive_notes(plan, bound, spec.period)
    check_i12(plan, said.noted)
    tree = describe(plan)
    dims = {d.index: d for d in bound.dimensions}
    return PlanCompiled(
        sql=render(lowered.tree),
        checked_sql=render(checked.tree) if checked else "",
        explain=explain_text(tree),
        explain_json=tree,
        head=tuple(said.head),
        notes=tuple(said.notes),
        reads=lowered.reads,
        base_table=bound.tables[0].id,
        labels=tuple(o.label for o in shown.outputs),
        code_columns={f"d{i}": d.code_domain for i, d in dims.items() if d.code_domain},
        name_columns={f"d{i}": d.name.name for i, d in dims.items() if d.name},
        newest_kept=_newest_kept(plan),
        plan=plan,
        bound=bound,
    )


def _filters(plan: Any) -> list[Filter]:
    found = []
    node = plan
    while node is not None:
        if isinstance(node, Filter):
            found.append(node)
        node = getattr(node, "input", None)
    return found
