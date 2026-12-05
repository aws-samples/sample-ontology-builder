"""Side-by-side figures one of whose parts the data does not link (plan PartUnmet).

A question asking several independent figures (one per service, region or family, each
aggregated on its own table, a drill-across) is not refused as a whole because one
part's rows are measured to meet nothing along a join it needs (DATA_UNMET): no reading
and no later path counts that part, but the other parts are still counted, each on its
own, and the part left out is named in the answer (across.figures_unmet), never dropped
in silence.

Only plain side-by-side figures are answered so: a spec in which another field reads a
figure by its position (a derived figure, a comparison, a top, ranks within groups, a
window, an inner query, a funnel) is refused as before, its figures no longer each its
own.
"""

from core.knowledge.model import KnowledgeSnapshot
from core.query.default_filter import defaulted_by
from core.query.notes import Note, note
from core.query.plan.resolve_tables import _reaches
from core.query.spec import Condition, ConditionTree, Measure, QuerySpec, condition_columns


def _counted_on(snapshot: KnowledgeSnapshot, measure: Measure) -> str | None:
    """The table a figure is aggregated on: its metric's, else its own."""
    if measure.metric:
        metric = next((m for m in snapshot.metrics if m.id == measure.metric), None)
        return metric.table if metric else None
    return measure.table


def _borrowed(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    still: set[str | None],
    term: str,
    table: str,
) -> bool:
    """Whether a part left, holding no share of `term` on its own table, reaches `table`'s
    share through its joins: it holds the asker's scope through it (resolve), which is
    then kept, never dropped with the figures left out (that part would be answered
    unscoped)."""
    own = {
        c.table
        for c in spec.filters
        if isinstance(c, Condition) and defaulted_by(snapshot, spec, c) == term
    }
    return any(
        left is not None and left not in own and _reaches(snapshot, left, table) for left in still
    )


def without_figures(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, figures: tuple[int, ...]
) -> QuerySpec | None:
    """The spec with its measures at `figures` left out, and the default filter's shares
    on the tables only they counted (those parts' own share of the asker's scope); None
    when none would be left, when its figures are not each its own, or when a condition
    of another kind is on such a table (the question asked it: not left out unsaid)."""
    left = [m for i, m in enumerate(spec.measures) if i not in figures]
    if not figures or not left or len(left) == len(spec.measures):
        return None
    if (
        spec.compare
        or spec.top is not None
        or spec.sort is not None
        or spec.top_per_group is not None
        or spec.top_share is not None
        or spec.windows
        or spec.over is not None
        or spec.funnel is not None
        or spec.during is not None
    ):
        return None
    if any(
        m.derive is not None or m.labels is not None or m.divide_by or m.ranked_by
        for m in spec.measures
    ):
        return None
    still = {_counted_on(snapshot, m) for m in left}
    gone = {_counted_on(snapshot, spec.measures[i]) for i in figures} - still
    if None in gone or None in still:
        return None
    filters: list[Condition | ConditionTree] = []
    for c in spec.filters:
        if not isinstance(c, Condition):
            # A tree (cond.tree) is the question's own, never a default's share: kept
            # when it reads no table left out, else not left out unsaid.
            if any(table in gone for table, _ in condition_columns(c)):
                return None
            filters.append(c)
            continue
        term = defaulted_by(snapshot, spec, c)
        if c.table not in gone or (
            term is not None and _borrowed(snapshot, spec, still, term, c.table)
        ):
            filters.append(c)
        elif term is None:
            return None
    combined = [t for t in spec.combined if t not in gone]
    return spec.model_copy(update={"measures": left, "filters": filters, "combined": combined})


def unmet_note(spec: QuerySpec, figures: tuple[int, ...], params: dict[str, object]) -> Note:
    """What the answer says of the figures it left out: each by its label, and the two
    tables the data does not link for them (the refusal's own labels)."""
    return note(
        "across.figures_unmet",
        figures=", ".join(spec.measures[i].label for i in figures if i < len(spec.measures)),
        start=str(params.get("start_label") or params.get("start") or ""),
        goal=str(params.get("goal_label") or params.get("goal") or ""),
    )
