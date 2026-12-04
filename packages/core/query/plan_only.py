"""What only the plan compiler answers: a construct phase 1 would read the way ruled wrong, or not
read at all, and a path after it would read the same way.

A spec carrying one goes to no later path, whatever stopped the plan's answer (answer.
_held): a refusal of the plan, or its own mistake, is the answer, never a later path's.

Each construct registers its key, the spec fields it is made of (none: a combination of
fields read elsewhere, ruled to mean another thing), how a spec is found to carry it, and,
when only some of what it finds would be read otherwise by a later path, which (apart).
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass

from pydantic import BaseModel

from core.knowledge.model import KnowledgeSnapshot
from core.query.membership_intent import protected as membership_present
from core.query.spec import ColumnRef, Condition, Dimension, QuerySpec


@dataclass(frozen=True)
class PlanOnly:
    key: str
    # "Model.field" of the spec fields it is made of.
    fields: tuple[str, ...]
    found: Callable[[QuerySpec], bool]
    # Whether what it found would be read otherwise by a later path, over the knowledge;
    # None: always (the construct is read so whatever the knowledge holds).
    apart: Callable[[QuerySpec, KnowledgeSnapshot], bool] | None = None


CONSTRUCTS: dict[str, PlanOnly] = {}


def register(construct: PlanOnly) -> PlanOnly:
    if construct.key in CONSTRUCTS:
        raise ValueError(f"plan-only construct {construct.key} is registered twice")
    CONSTRUCTS[construct.key] = construct
    return construct


def plan_only(spec: QuerySpec, snapshot: KnowledgeSnapshot | None = None) -> str | None:
    """The key of the first plan-only construct the spec carries, or None. Over
    `snapshot`, only one a later path would read otherwise (PlanOnly.apart)."""
    return next(
        (
            c.key
            for c in CONSTRUCTS.values()
            if c.found(spec) and (snapshot is None or c.apart is None or c.apart(spec, snapshot))
        ),
        None,
    )


def _selected_vias(value: object) -> Iterator[list[str]]:
    """Every relationship path an executable reference of `value` names."""
    if isinstance(value, Condition | Dimension | ColumnRef) and value.via:
        yield value.via
    if isinstance(value, BaseModel):
        for name in type(value).model_fields:
            yield from _selected_vias(getattr(value, name))
    elif isinstance(value, list | tuple):
        for item in value:
            yield from _selected_vias(item)


def selected_join_paths(spec: QuerySpec) -> bool:
    """Whether an executable reference names a relationship path explicitly."""
    return next(_selected_vias(spec), None) is not None


def chooses_a_role(spec: QuerySpec, snapshot: KnowledgeSnapshot) -> bool:
    """Whether a relationship path the spec names is a choice: its ends are related by
    another shortest path too, or it is not the shortest. A path that is the one shortest
    relationship between its ends is the join every path takes unasked (resolve_tables.
    join_path without `via`): no later path reads it otherwise (BIRD-Interact s2b: a
    follow-up naming its only join was held from every later path, none answering it).
    A path naming a join the knowledge does not hold is a choice (never read otherwise)."""
    from core.query.plan.resolve_tables import candidate_paths

    joins = {j.id: j for j in snapshot.joins}
    for via in _selected_vias(spec):
        chain = [joins[ident] for ident in via if ident in joins]
        if len(chain) != len(via):
            return True
        shortest = candidate_paths(snapshot, chain[0].child_table, chain[-1].parent_table)
        if shortest != (tuple(via),):
            return True
    return False


# Direct SQL and Ontop receive the question's words, not these selected relationships: a
# relationship one of several between its tables, or another than the shortest, is held.
register(PlanOnly("membership", ("Dimension.membership",), membership_present))
register(
    PlanOnly(
        "join.via",
        ("Dimension.via", "Condition.via", "ColumnRef.via"),
        selected_join_paths,
        apart=chooses_a_role,
    )
)


def _inner_calendar(spec: QuerySpec) -> bool:
    return spec.over is not None and any(d.time_grain for d in spec.over.dimensions)


# Q1 (D9 by over.inner): an inner query's time bucket walks the calendar of each of its
# groups, its empty buckets counted by the question over it; phase 1 counts the buckets
# with rows alone.
register(PlanOnly("over.inner_calendar", (), _inner_calendar))


def _windows(spec: QuerySpec):
    yield from spec.windows
    yield from (m.window for m in spec.measures if m.window is not None)
    if spec.over is not None:
        yield from spec.over.windows


def _anchor_joined(spec: QuerySpec) -> bool:
    return any(c.table != w.anchor.table for w in _windows(spec) for c in w.anchor_filters)


# A window's anchor picked by a condition on a table its anchor's table reaches ("the
# patch of game X", by the game's name): phase 1 reads anchor conditions on the anchor's
# own table only (customer eval patch_before_after, 6.1: refused 3 of 3, then answered
# wrong by Direct); the plan reads it through the join.
register(PlanOnly("window.anchor_joined", (), _anchor_joined))


def _names_a_code_set(spec: QuerySpec) -> bool:
    return any(c.code_set is not None for c in _conditions(spec))


def _conditions(spec: QuerySpec) -> list[Condition]:
    """Every condition of the spec, wherever it is written."""
    found: list[Condition] = []

    def walk(value: object) -> None:
        if isinstance(value, Condition):
            found.append(value)
        elif isinstance(value, BaseModel):
            for name in type(value).model_fields:
                walk(getattr(value, name))
        elif isinstance(value, list | tuple):
            for item in value:
                walk(item)

    walk(spec)
    return found


# cond.code_set: a code's membership of a set a dictionary lists, on the row's own day;
# phase 1 reads no code set, and a path after it would read the codes as of today.
register(PlanOnly("code_set", ("Condition.code_set",), _names_a_code_set))


def _entered(spec: QuerySpec) -> bool:
    from core.query.sticky import conditions

    measures = [*spec.measures, *(spec.over.measures if spec.over else [])]
    return any(c.reading == "entries" for c in conditions(spec)) or any(
        m.reading == "entries" for m in measures
    )


# C1: those who entered a value held on day after day that day, its holders on the day before left
# out (query/sticky.py); phase 1 has no reading of the day before.
register(PlanOnly("entered", ("Condition.reading", "Measure.reading"), _entered))
