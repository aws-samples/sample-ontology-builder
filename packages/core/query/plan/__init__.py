"""Compile a QuerySpec through resolution, planning, checks, lowering and rendering.

See docs/engineering/query-compiler.md for the pipeline. The original §2.3 referenced
by invariant comments is preserved in scripts/gold_inputs/compiler_semantics.ko.txt.
The single-table plan also supports derived measures, calendar windows and group ranks.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass, field, fields, replace
from datetime import date
from functools import partial
from typing import Any

from core.knowledge.labels import table_label
from core.knowledge.model import KnowledgeSnapshot
from core.query.alike_tables import alike_tables
from core.query.code_values import ValueUnchecked, unchecked_values
from core.query.column_schema import ColumnRole, ColumnSchema
from core.query.contradiction import SPEC_CODE, in_spec
from core.query.exact_numbers import as_short_decimal, column_types, shown_in_double
from core.query.key_days import CODE as KEY_CONDITION
from core.query.key_days import KeyConditionRefused, as_period
from core.query.notes import Note, compared_unknown, note
from core.query.over_columns import OverColumnMisnamed, misnamed_over_columns
from core.query.plan.bound import BoundDimension, BoundMeasure, BoundPredicate, BoundSpec
from core.query.plan.check import (
    check_i11,
    check_i12,
    check_i14,
    check_i17,
    check_membership_sql,
    check_plan,
    project_of,
)
from core.query.plan.chosen_dates import with_chosen_of
from core.query.plan.combined import Members, combined_notes, combined_view, with_members
from core.query.plan.date_parts import check_days_read, with_parts_of
from core.query.plan.decimals import shown_rounded
from core.query.plan.derived import made_after, plan_derived
from core.query.plan.errors import PartUnmet, PlanBug, PlanRefusal, ResolveError, Unsupported
from core.query.plan.funnel import plan_funnel
from core.query.plan.lower import lower, point_check
from core.query.plan.lower_relations import COMPARED_UNKNOWN, LOOKBACK_ONLY
from core.query.plan.nodes import (
    MEMBERSHIP_DISTINCT,
    MEMBERSHIP_PAIRS,
    MEMBERSHIP_UNCLASSIFIED,
    Filter,
    JoinN1,
    Part,
    Pick,
    Plan,
    Project,
    Sort,
    TimeSpine,
    own_scans,
    walk,
)
from core.query.plan.periods import LOCAL_ZONE, today
from core.query.plan.qualifying import qualifying_rows
from core.query.plan.render import derive_notes, describe, explain_text
from core.query.plan.repeats import counted_once
from core.query.plan.resolve import resolve
from core.query.plan.resolve_tables import DATA_UNMET
from core.query.plan.rewrite import share_scans
from core.query.plan.single import identity_of, plan_single
from core.query.snapshot_taken import Taken, said_of, taken_columns
from core.query.spec import QuerySpec
from core.query.sticky import readings_said
from core.query.stored_values import stored_said
from core.sqltree import render

log = logging.getLogger(__name__)

__all__ = [
    "LOCAL_ZONE",
    "PartUnmet",
    "PlanBug",
    "PlanCompiled",
    "PlanRefusal",
    "PointCheck",
    "ResolveError",
    "Unsupported",
    "answer_rows",
    "compile_plan",
]


@dataclass(frozen=True)
class PointCheck:
    """A date picked among another table's rows (a window's anchor, an end of a between):
    `sql` counts whether any row its conditions and rules keep holds it (0 or 1), run on
    `table`'s source; `said` is why the answer cannot be computed when none does
    (point.none). `checked_sql`: the same without the rules the person may not see."""

    table: str
    sql: str
    said: Note
    checked_sql: str = ""


@dataclass(frozen=True)
class PlanCompiled:
    sql: str
    # The same query without the rules the person may not see ("": there are none).
    checked_sql: str
    explain: str
    explain_json: dict[str, Any]
    # The head of the answer (the days counted, their coverage, the clock) and the notes:
    # the reader's. The basis: how it was computed, said in the answer's read (render.Said).
    head: tuple[Note, ...]
    notes: tuple[Note, ...]
    reads: frozenset[str]
    base_table: str
    labels: tuple[str, ...]
    column_schema: ColumnSchema | None = None
    code_columns: dict[str, str] = field(default_factory=dict)
    name_columns: dict[str, str] = field(default_factory=dict)
    # Definition table id.per_group: d{i} -> the other identifier its breakdown's rows may be by.
    kind_columns: dict[str, str] = field(default_factory=dict)
    # A time series longer than an answer kept its newest periods.
    newest_kept: bool = False
    # The columns after the answer's own (answer_rows takes them off), and the first day
    # read back when they name the groups only the buckets read back hold.
    carried: tuple[str, ...] = ()
    # The measures compares read, by label: how many groups were not compared is carried
    # last (lower.COMPARED_UNKNOWN), said by answer_rows.
    compared: tuple[str, ...] = ()
    lookback_only: str = ""
    basis: tuple[Note, ...] = ()
    # The snapshots read along their days over the calendar: how many buckets each was
    # taken in is carried after the answer's columns (snapshot_taken).
    taken: tuple[Taken, ...] = ()
    # The dates the answer picks among other rows, each checked when it says nothing.
    points: tuple[PointCheck, ...] = ()
    # The outputs computed in DOUBLE from exact numbers (exact_numbers.shown_in_double):
    # read back as the short decimals they stand for, 264.475 for 264.47499999999997.
    double_digits: frozenset[int] = frozenset()
    plan: Plan | None = field(default=None, compare=False, repr=False)
    bound: BoundSpec | None = field(default=None, compare=False, repr=False)


def _without_hidden(plan: Any) -> Any:
    """The plan with the rules the person may not see taken out, wherever they are (the
    rows a rows_in reads elsewhere too)."""
    if isinstance(plan, Filter) and plan.hidden:
        return _without_hidden(plan.input)
    if not isinstance(plan, Part):
        return plan
    changed: dict[str, Any] = {}
    if isinstance(plan, JoinN1) and any(r.hidden for r in plan.rules):
        changed["rules"] = tuple(r for r in plan.rules if not r.hidden)
    for f in fields(plan):
        value = getattr(plan, f.name)
        if isinstance(value, Part):
            changed[f.name] = _without_hidden(value)
        elif isinstance(value, tuple) and any(isinstance(v, Part) for v in value):
            changed[f.name] = tuple(_without_hidden(v) for v in value)
    return replace(plan, **changed) if changed else plan


def _newest_kept(plan: Plan) -> bool:
    """A series cut to its newest rows: the row read beyond them is first."""
    return isinstance(plan, Sort) and plan.beyond_first


def _read_with(bound: BoundSpec, read: frozenset[int]) -> BoundSpec:
    """The measures settle read time_sense for (settle.by_sense), each consuming it where
    its own node does: in the spec's measures and in the parts they are split into; of a
    question over an inner one, the inner query's (the outer figures have no time)."""
    if bound.inner is not None:
        return replace(bound, inner=_read_with(bound.inner, read))

    def told(m: BoundMeasure) -> BoundMeasure:
        return replace(m, read_with=(*m.read_with, "time_sense")) if m.index in read else m

    return replace(
        bound,
        measures=tuple(told(m) for m in bound.measures),
        parts=tuple(_read_with(p, read) for p in bound.parts),
    )


def _record_population(plan: Plan, spec: QuerySpec, members: Members) -> None:
    if spec.records_from is None:
        return
    anchor = spec.records_from.table
    expected = {table.id for table in members[anchor]} if anchor in members else {anchor}
    actual = {
        key
        for scan in own_scans(plan)
        for key in [
            *([scan.table.id] if scan.self_read else []),
            *(member.id for member in scan.members),
        ]
    }
    if actual != expected:
        raise Unsupported("plan.unplanned", field="records_from")


def compile_plan(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    *,
    today_is: date | None = None,
    question: str | None = None,
    rewrite: bool = True,
    sense_read: Sequence[int] = (),
) -> PlanCompiled:
    """`today_is`: the calendar's today (default: today in LOCAL_ZONE); `question`: the
    words a stated period's quote must be in; `rewrite`: off, the plan as it was made
    (every rewrite is checked with it on and off). What the SQL will scan is estimated
    on the answer path, of the SQL (query/scan_estimate). One counted with a default filter that
    its person may not read (query/withheld_defaults) runs with the default's condition, and is
    shown and said as without it."""
    from core.knowledge.identifiers import canonical_tables
    from core.query import withheld_defaults

    compiled = partial(
        _compiled,
        today_is=today_is,
        question=question,
        rewrite=rewrite,
        sense_read=sense_read,
    )
    if not withheld_defaults.names(spec):
        return compiled(snapshot, spec)
    shown = compiled(snapshot, withheld_defaults.without(spec))
    try:
        held = withheld_defaults.with_conditions(
            snapshot, canonical_tables(spec, snapshot.table_aliases)
        )
        return shown if held is None else withheld_defaults.as_run(shown, compiled(*held))
    except Exception as error:
        if isinstance(error, ResolveError) and error.code in DATA_UNMET:
            raise  # measured of joins they see: no other reading, nor another path, answers it
        # Why is of the condition that is not theirs to read: neither said nor kept.
        log.warning("default.withheld_unreached error=%s", type(error).__name__)
    raise ResolveError(withheld_defaults.UNREACHED)


def _compiled(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    *,
    today_is: date | None,
    question: str | None,
    rewrite: bool,
    sense_read: Sequence[int],
) -> PlanCompiled:
    """The spec as it stands, compiled (compile_plan)."""
    from core.knowledge.identifiers import canonical_tables

    written = spec  # its figures read as the answer reads them (readings.py)
    spec = canonical_tables(spec, snapshot.table_aliases)
    # Definition tables date.part and date.chosen: the parts of dates it names, and the dates
    # chosen among several, as columns of their tables.
    known, snapshot = snapshot, with_chosen_of(with_parts_of(snapshot, spec), spec)
    from core.query.plan.held import unplaced

    if left := unplaced(spec):
        # A held definition is placed before the spec is read (plan/held.placed), never
        # compiled as a reference.
        raise ResolveError("definition.unplaced", at=left[0])
    from core.query.plan.membership import bind as bind_membership
    from core.query.plan.membership import check_read_scope
    from core.query.plan.membership import plan as plan_membership
    from core.query.plan.membership import present as has_membership

    membership = has_membership(spec)
    if spec.records_from is not None and (
        spec.measures or spec.over is not None or spec.funnel is not None or not spec.dimensions
    ):
        raise Unsupported("plan.unplanned", field="records_from")
    try:
        ignored = misnamed_over_columns(spec)
        unnamed = unchecked_values(snapshot, spec, question)
    except (ValueUnchecked, OverColumnMisnamed) as error:
        raise ResolveError(error.code, **error.params) from error
    if spec.period_relative is not None:
        # Its days are found once, on the answer path (relative_days.resolved).
        raise Unsupported("period.relative_unresolved")
    try:
        # The days its conditions say as a period does are its period (key_days).
        spec = as_period(snapshot, spec)
    except KeyConditionRefused as error:
        raise Unsupported(KEY_CONDITION, said=str(error)) from error
    asked = in_spec(snapshot, spec)
    if asked is not None:
        raise Unsupported(SPEC_CODE, column=asked)
    # An average counting each subject once in a group, as the two aggregations it is.
    spec = counted_once(spec)
    # Definition table family.combined: a table read with its family's members, planned on their
    # rows' cover together (plan/combined.py).
    view, members = combined_view(snapshot, spec)
    try:
        bound = (
            bind_membership(view, spec, today=today_is or today(), question=question)
            if membership
            else resolve(view, spec, today=today_is or today(), question=question)
        )
    except ResolveError as error:
        if spec.records_from is not None and error.code == "path.none":
            # A missing parent-to-child projection is not permission to switch the
            # requested population to the child. The direct path may express it.
            raise Unsupported("plan.unplanned", field="records_from") from error
        raise
    if spec.dimension_order is not None:
        if (
            spec.dimension_order.dimension >= len(spec.dimensions)
            or spec.newest_period_first
            or spec.sort is not None
            or spec.top_per_group
            or spec.top_share
            or spec.funnel
        ):
            raise Unsupported("plan.unplanned", field="dimension_order")
        bound = replace(bound, dimension_order=spec.dimension_order)
    if spec.newest_period_first:
        if (
            len(bound.dimensions) != 1
            or not bound.dimensions[0].grain
            or not spec.measures
            or spec.sort
            or spec.top
            or spec.offset
            or spec.top_per_group
            or bound.inner
            or bound.parts
            or bound.steps
            or bound.during
            or bound.membership
        ):
            raise Unsupported("plan.unplanned", field="newest_period_first")
        bound = replace(bound, newest_period_first=True)
    if sense_read:
        bound = _read_with(bound, frozenset(sense_read))
    if bound.membership is not None:
        plan: Plan = plan_membership(bound)
    elif bound.steps:
        plan = plan_funnel(bound)
    else:
        if not members:
            bound = qualifying_rows(view, spec, bound)
        plan = plan_derived(bound) if made_after(bound) else plan_single(bound)
    if members:
        plan = with_members(plan, members, snapshot)
    # Definition table measure.decimals: the answer's own figures marked with the places
    # they are shown in, a share's as its percentage's.
    plan = shown_rounded(snapshot, written, plan)
    _record_population(plan, spec, members)
    check_plan(plan, bound)
    if snapshot is not known:
        check_days_read(plan)
    if rewrite:
        plan = share_scans(plan)
        check_plan(plan, bound, rewritten=True)
    _record_population(plan, spec, members)
    lowered = lower(plan)
    check_read_scope(snapshot, bound, lowered.reads)
    checked = stripped = None
    parents = (r for n in walk(plan) if isinstance(n, JoinN1) for r in n.rules)
    if any(f.hidden for f in (*_filters(plan), *parents)):
        checked = lower(plan, drop_hidden=True)
        stripped = lower(_without_hidden(plan))
    check_i11(snapshot, lowered, checked, stripped)
    check_membership_sql(plan, lowered)
    if checked is not None:
        check_membership_sql(plan, checked)
    check_i17(render(lowered.tree))
    shown = project_of(plan)
    check_i14(shown, lowered)
    said = derive_notes(plan, bound)
    combined_notes(plan, said, snapshot)
    check_i12(plan, said.noted)
    said.notes.extend(n for n in [*unnamed, *ignored] if n not in said.notes)
    said.notes.extend(n for n in alike_tables(snapshot, spec, question) if n not in said.notes)
    # A value stored with different padding, each counted (definition table cond.stored_value).
    said.notes.extend(n for n in stored_said(view, spec) if n not in said.notes)
    # Which reading of each value held on day after day was counted (query/sticky.py).
    said.notes.extend(n for n in readings_said(snapshot, spec) if n not in said.notes)
    tree = describe(plan)
    dims = {d.index: d for d in bound.dimensions}
    spine = next((n for n in walk(plan) if isinstance(n, TimeSpine)), None)
    sql = render(lowered.tree)
    taken = _taken(snapshot, bound, shown, spine)
    return PlanCompiled(
        sql=sql,
        checked_sql=render(checked.tree) if checked else "",
        explain=explain_text(tree),
        explain_json=tree,
        head=tuple(said.head),
        notes=tuple(said.notes),
        basis=tuple(said.basis),
        reads=lowered.reads,
        base_table=_base_table(snapshot, bound),
        labels=tuple(o.label for o in shown.outputs),
        column_schema=_column_schema(shown),
        code_columns={f"d{i}": d.code_domain for i, d in dims.items() if d.code_domain},
        name_columns={f"d{i}": _name_column(bound, d) for i, d in dims.items() if d.name},
        kind_columns={f"d{i}": r.instead for i, d in dims.items() if (r := identity_of(d))},
        newest_kept=_newest_kept(plan),
        carried=shown.carried,
        compared=tuple(
            spec.measures[i].label
            for i in sorted(
                {c.measure for c in spec.compare}
                | {c.other for c in spec.compare if c.other is not None}
            )
        ),
        # The groups only the lookback holds are carried when LOOKBACK_ONLY is, not when
        # anything is (a compare's count of groups not compared is too); so are the periods a
        # snapshot was taken in, which an inner question's calendar counts and leaves there.
        lookback_only=(
            str(spine.start)
            if spine and spine.read_back and set(LOOKBACK_ONLY) <= set(shown.carried)
            else ""
        ),
        taken=taken if set(taken_columns(len(taken))) <= set(shown.carried) else (),
        points=_points(plan),
        double_digits=shown_in_double(sql, column_types(snapshot)),
        plan=plan,
        bound=bound,
    )


def _column_schema(project: Project) -> ColumnSchema:
    """The final logical outputs' roles, before rendering adds display-only names."""
    positions = {output.name: index for index, output in enumerate(project.outputs)}
    return ColumnSchema(
        columns=tuple(
            ColumnRole(
                role=output.role,
                of=positions[output.of] if output.of is not None else None,
            )
            for output in project.outputs
        )
    )


def _points(plan: Plan) -> tuple[PointCheck, ...]:
    """Each date the plan picks among another table's rows, once (a pick shared by two
    figures is one check), with what is said when no row holds it: the conditions it was
    picked by, the person's words for them."""
    found: dict[str, PointCheck] = {}
    for p in walk(plan):
        if not isinstance(p, Pick):
            continue
        sql = render(point_check(p))
        hidden = any(f.hidden for f in _filters(p.other))
        conditions = ", ".join(
            f"{f.predicate.column.label or f.predicate.column.name} {f.predicate.op}"
            + (f" {', '.join(f.predicate.values)}" if f.predicate.values else "")
            for f in walk(p.other)
            if isinstance(f, Filter)
            and f.scope == "row"
            and isinstance(f.predicate, BoundPredicate)
        )
        where = {"table": p.table.label or p.table.name, "column": p.column.label or p.column.name}
        found.setdefault(
            sql,
            PointCheck(
                table=p.table.id,
                sql=sql,
                said=note("point.none", conditions=conditions, **where)
                if conditions
                else note("point.none_any", **where),
                checked_sql=render(point_check(p, drop_hidden=True)) if hidden else "",
            ),
        )
    return tuple(found.values())


def _taken(
    snapshot: KnowledgeSnapshot, bound: BoundSpec, shown: Project, spine: TimeSpine | None
) -> tuple[Taken, ...]:
    """Each snapshot the calendar reads along its days, and the moving averages of it: their
    column among the answer's own, label and periods (phase 1's post.py, the same)."""
    if spine is None:
        return ()
    at = {o.name: i for i, o in enumerate(shown.outputs)}
    measures = {m.index: m for m in bound.measures}
    found = []
    for table in spine.taken:
        averages = tuple(
            (at[f"m{d.index}"], d.label, d.periods or 1)
            for d in bound.derived
            if d.op == "moving_average"
            and f"m{d.index}" in at
            and any(measures[x].table.id == table.id for x in bound.comes_to(d.of))
        )
        asked = any(
            f.coverage.kept
            for f in spine.figures
            if f.coverage.taken is not None and f.coverage.taken.table.id == table.id
        )
        named = table_label(snapshot, table.id)
        found.append(Taken(table=named, grain=spine.grain, averages=averages, asked=asked))
    return tuple(found)


def _filters(plan: Part) -> list[Filter]:
    return [n for n in walk(plan) if isinstance(n, Filter)]


def _name_column(bound: BoundSpec, d: BoundDimension) -> str:
    """The knowledge's name column shown beside a breakdown's code; of an outer breakdown
    by an inner query's code (the inner result's d{i}_name), the inner breakdown's."""
    assert d.name is not None
    if bound.inner is not None and d.name.table.id == "over":
        inner = bound.inner
        return _name_column(
            inner, next(x for x in inner.dimensions if f"d{x.index}_name" == d.name.name)
        )
    return d.name.name


def _base_table(snapshot: KnowledgeSnapshot, bound: BoundSpec) -> str:
    """The table whose source the SQL runs in (the answer path's run_sql reads it from
    the knowledge): the counted table, and of a question over an inner one the inner
    query's, as phase 1's (compiler/over.py). "over" is no table of the knowledge: read as
    one, every over question failed (StopIteration)."""
    while bound.inner is not None:
        bound = bound.inner
    table = bound.tables[0].id
    if not any(t.id == table for t in snapshot.tables):
        raise PlanBug("bug.base_table", table=table)
    return table


def answer_rows(
    compiled: PlanCompiled, rows: list[list[Any]]
) -> tuple[list[list[Any]], list[Note]]:
    """The answer's own rows, each figure computed in DOUBLE from exact numbers read back as
    the short decimal it stands for, and what the columns carried after them say: the groups
    left out because only the buckets read back hold them, and from when they show."""
    if compiled.double_digits:
        rows = [
            [as_short_decimal(v) if i in compiled.double_digits else v for i, v in enumerate(row)]
            for row in rows
        ]
    width = len(compiled.carried)
    if not width:
        return rows, []
    own = [list(row[:-width]) for row in rows]
    said: list[Note] = []
    side = next((dict(zip(compiled.carried, row[-width:], strict=True)) for row in rows), None)
    if side is not None and compiled.lookback_only:
        *first, many = LOOKBACK_ONLY
        count = int(float(side[many] or 0))
        named = [str(side[c]) for c in first if side[c] is not None]
        if count and named:
            code = "groups.lookback_only" if count <= len(named) else "groups.lookback_only_more"
            said.append(note(code, names=", ".join(named), n=count, start=compiled.lookback_only))
    if side is not None:
        said += said_of(compiled.taken, own, side)
    if compiled.compared:
        unknown = side[COMPARED_UNKNOWN] if side is not None else None
        said += compared_unknown(list(compiled.compared), unknown)
    if MEMBERSHIP_UNCLASSIFIED in compiled.carried:
        count = _carried_count(side, MEMBERSHIP_UNCLASSIFIED)
        said.append(note("membership.unclassified", count=str(count)))
    if MEMBERSHIP_DISTINCT in compiled.carried:
        # No kept category's row at all: no fact is in any of them.
        each = _carried_count(side, MEMBERSHIP_DISTINCT)
        summed = _carried_count(side, MEMBERSHIP_PAIRS)
        said.append(note("membership.subset_totals", distinct=str(each), summed=str(summed)))
    return own, said


def _carried_count(side: dict[str, Any] | None, output: str) -> int:
    """A count a membership plan carried beside its rows: a non-negative integer (0 with
    no row), never another type read as one."""
    value = side[output] if side is not None else 0
    if isinstance(value, bool) or not isinstance(value, int | str):
        raise PlanBug(
            "bug.output_type", output=output, declared="BIGINT", lowered=type(value).__name__
        )
    try:
        count = int(value)
    except ValueError as error:
        raise PlanBug(
            "bug.output_type", output=output, declared="BIGINT", lowered="invalid integer"
        ) from error
    if count < 0:
        raise PlanBug("bug.output_type", output=output, declared="BIGINT", lowered="negative count")
    return count
