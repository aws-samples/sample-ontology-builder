"""What only the plan compiler answers: a construct phase 1 would read the way ruled wrong, or not
read at all, and a path after it would read the same way.

A spec carrying one goes to no later path, whatever stopped the plan's answer (answer.
_held): a refusal of the plan, or its own mistake, is the answer, never a later path's.

Each construct registers its key, the spec fields it is made of (none: a combination of
fields read elsewhere, ruled to mean another thing), how a spec is found to carry it, and,
when only some of what it finds would be read otherwise by a later path, which (apart).
"""

import json
from collections.abc import Callable, Collection, Hashable, Iterable, Iterator, Sequence
from dataclasses import dataclass

from pydantic import BaseModel

from core.knowledge.model import JoinKnowledge, KnowledgeSnapshot
from core.query.membership_intent import protected as membership_present
from core.query.spec import (
    ColumnRef,
    Condition,
    Dimension,
    Mapped,
    Measure,
    Membership,
    QuerySpec,
)


@dataclass(frozen=True)
class PlanOnly:
    key: str
    # "Model.field" of the spec fields it is made of.
    fields: tuple[str, ...]
    found: Callable[[QuerySpec], bool]
    # Whether what it found would be read otherwise by a later path, over the knowledge,
    # and whether a person picked the spec (plan_only); None: always (the construct is read
    # so whatever the knowledge holds).
    apart: Callable[[QuerySpec, KnowledgeSnapshot, bool], bool] | None = None


CONSTRUCTS: dict[str, PlanOnly] = {}


def register(construct: PlanOnly) -> PlanOnly:
    if construct.key in CONSTRUCTS:
        raise ValueError(f"plan-only construct {construct.key} is registered twice")
    CONSTRUCTS[construct.key] = construct
    return construct


def plan_only(
    spec: QuerySpec, snapshot: KnowledgeSnapshot | None = None, *, picked: bool = False
) -> str | None:
    """The key of the first plan-only construct the spec carries, or None. Over
    `snapshot`, only one a later path would read otherwise (PlanOnly.apart). `picked`: the
    spec is a person's answer to which relationship is meant (join_selection), read again."""
    return next(
        (
            c.key
            for c in CONSTRUCTS.values()
            if c.found(spec)
            and (snapshot is None or c.apart is None or c.apart(spec, snapshot, picked))
        ),
        None,
    )


def _models(value: object) -> Iterator[BaseModel]:
    """Every model within `value` (itself among them), wherever it is written."""
    if isinstance(value, BaseModel):
        yield value
        for name in type(value).model_fields:
            yield from _models(getattr(value, name))
    elif isinstance(value, list | tuple):
        for item in value:
            yield from _models(item)


Reference = Condition | Dimension | ColumnRef
type Reads = Reference | Mapped


def _selected(value: object, defined: bool = False) -> Iterator[tuple[Reference, bool]]:
    """Every executable reference of `value` that names a relationship path (a dimension, a
    condition, a column read), and whether a definition held in the conversation names it:
    the code expanded it (its `held`), as a person gave or took it, or as a document says."""
    if isinstance(value, BaseModel):
        defined = defined or isinstance(getattr(value, "held", None), str)
        if isinstance(value, Condition | Dimension | ColumnRef) and value.via:
            yield value, defined
        for name in type(value).model_fields:
            yield from _selected(getattr(value, name), defined)
    elif isinstance(value, list | tuple):
        for item in value:
            yield from _selected(item, defined)


def _choices(spec: QuerySpec, snapshot: KnowledgeSnapshot, picked: bool) -> Iterator[Reference]:
    """The references of `spec` whose relationship path is a choice (_chosen). Its owner's
    where the spec is one a person picked, where a definition held in the conversation names
    it, or where it is the one a document's rule reads the column by (route_rules)."""
    from core.query.route_rules import routes

    joins = {j.id: j for j in snapshot.joins}
    ruled = {(r.table, r.column, r.via) for r in routes(snapshot)}
    for ref, defined in _selected(spec):
        owned = picked or defined or (ref.table, ref.column, tuple(ref.via)) in ruled
        if _chosen(ref.via, joins, snapshot, owned):
            yield ref


def relationship(spec: QuerySpec, snapshot: KnowledgeSnapshot) -> str:
    """The relationships `spec` selects, as one value: each relationship path it names
    that is a choice (_chosen), with the table its reference reads (so the path's start,
    end and role); each membership it groups by; and what its figures and its record list
    count (each figure's metric or table, the column a distinct count counts; the table
    a list lists). A figure said of the figures beside it (a class of one, a ratio of two)
    counts nothing of its own, and a metric that is one figure of a table's rows and no more
    counts those. A reading read again to mend another part of it holds them as
    they were (answer._spec_path): a number told, a label, an output mended leave them so,
    and so does a class it adds or leaves out (BIRD-Interact m1 disaster_1: a column no one
    asked for, taken out again); a path, a membership or a population counted changed do
    not, nor one dropped or added. A path is its choice (choice_of), from whichever rows it is
    named; and what else of the spec says one is told with them: a path that is no choice from
    where it is named, and the key a relationship meets by, read of its own rows ("washed at
    the plant P1" is the slip's own plant code, or the plant's by that relationship)."""
    from core.knowledge.identifiers import canonical_tables
    from core.query.spec_forms import as_measured

    read = canonical_tables(spec, snapshot.table_aliases)
    paths = sorted(
        {(r.table, *choice_of(snapshot, r.via)) for r in _choices(read, snapshot, picked=False)}
    )
    metrics = {m.id: m for m in snapshot.metrics}
    read = as_measured(read, metrics)
    if read.over is not None:
        read = read.model_copy(update={"over": as_measured(read.over, metrics)})
    memberships = sorted({m.model_dump_json() for m in _models(read) if isinstance(m, Membership)})
    measures = [*read.measures, *(read.over.measures if read.over is not None else [])]
    counted = {
        figure
        for m in measures
        if any(figure := (m.metric or "", m.table or "", _distinct(m))) or m.definition
    }
    if read.records_from is not None:
        counted.add(("", read.records_from.table, ""))
    said = sorted(_said(read, snapshot))
    return json.dumps([paths, memberships, sorted(counted), said], ensure_ascii=False)


def choice_of(snapshot: KnowledgeSnapshot, via: Sequence[str]) -> tuple[str, ...]:
    """A relationship path without the joins it begins with that are the one relationship there
    is to where the rest of it starts, where nothing is chosen. A line has one order, whose
    customer is one of two: named from the lines, or from the order it reads that of (definition
    table path.from_elsewhere), it is one choice."""
    from core.query.plan.resolve_tables import relationships

    joins = {join.id: join for join in snapshot.joins}
    chain = [joins[ident] for ident in via if ident in joins]
    if len(chain) == len(via):
        for on in range(len(chain) - 1, 0, -1):
            ways = relationships(snapshot, chain[0].child_table, chain[on].child_table)
            if len(ways) == 1 and tuple(chain[:on]) in ways[0]:
                return tuple(via[on:])
    return tuple(via)


def by_choice[T: BaseModel](part: T, snapshot: KnowledgeSnapshot) -> T:
    """A spec, or a part of one, with each relationship path it names as its choice (choice_of):
    two that name one of them from other rows are alike."""
    part = part.model_copy(deep=True)
    for _, read in _columns_read(part):
        if len(read.via) > 1:
            read.via = list(choice_of(snapshot, read.via))
    return part


def to_its_table[T: BaseModel](part: T, snapshot: KnowledgeSnapshot) -> T:
    """A spec, or a part of one, with each path it names to a column ending at that column's
    table. The key a relationship leads on by is a column of the rows it leads from: "the branch
    of a loan", read as the loan's own branch code by the relationship to the branches, names a
    path past the loan. It chooses nothing, for the code is the same whichever way the loan leads
    on, and read as a choice it was one the reading before had not made: the figures asked for were
    refused (2026-12-31). One that ends at the column's table is as it was, a relationship of a
    table's rows to others of its own among them; so is one that never comes by the column."""
    joins = {join.id: join for join in snapshot.joins}

    def ends(read: Reads) -> list[str]:
        table = snapshot.table_aliases.get(read.table, read.table)
        chain = [joins[ident] for ident in read.via if ident in joins]
        if len(chain) != len(read.via) or not chain or chain[-1].parent_table == table:
            return list(read.via)
        for at, join in enumerate(chain):
            if join.child_table == table and read.column in {child for child, _ in join.pairs}:
                return list(read.via[:at])
        return list(read.via)

    if all(ends(read) == list(read.via) for _, read in _columns_read(part)):
        return part
    part = part.model_copy(deep=True)
    for _, read in _columns_read(part):
        read.via = ends(read)
    return part


def _said(spec: QuerySpec, snapshot: KnowledgeSnapshot) -> set[tuple[str, ...]]:
    """Every relationship a spec says, as `relationship` tells one: by the path it names, with
    each stretch of it to a table on the way, or by the one column a join meets another table
    by, read of its own rows."""
    joins = {join.id: join for join in snapshot.joins}
    keys: dict[tuple[str, str], list[str]] = {}
    for join in snapshot.joins:
        if len(join.pairs) == 1:
            keys.setdefault((join.child_table, join.pairs[0][0]), []).append(join.id)
    found = set()
    for _, read in _columns_read(spec):
        ways = [read.via[:end] for end in range(1, len(read.via) + 1)]
        ways += [[*read.via, on] for on in keys.get((read.table, read.column or ""), [])]
        for way in ways:
            if (last := joins.get(way[-1])) is not None:
                found.add((last.parent_table, *choice_of(snapshot, way)))
    return found


def all_kept(again: str, kept: str, unsaid: Collection[str] = ()) -> bool:
    """Whether a reading read again selects what the one before it did (`relationship` of each):
    the same paths and memberships, no other, and each of its figures still counted. One it
    counts besides is over the paths it keeps, in the place of none of them (2026-12-27: a
    follow-up mended as it was told, with a count the answer before showed brought back, was
    refused for the count). `unsaid`: the tables it was told it named no path to for some column:
    the one it names now is what it was asked."""
    _, memberships, counted, _ = json.loads(again)
    before, as_before, figures, _ = json.loads(kept)
    return (
        _as_named(again, kept, before, unsaid)
        and memberships == as_before
        and all(figure in counted for figure in figures)
    )


def left_out_alone(again: str, kept: str, least: str, unsaid: Collection[str] = ()) -> bool:
    """Whether a reading told it may leave out what it said of a definition's rows, or write
    another number in that definition's place (query/restated_rows.py), selects else what the
    one before it did (`relationship` of each; `least`: of that one with all of it left out):
    no path that one did not name (but to `unsaid`: all_kept), and each it named elsewhere; its
    memberships, and what each of its figures counts but the definition's, which names no table."""
    _, memberships, counted, _ = json.loads(again)
    _, as_before, figures, _ = json.loads(kept)
    return (
        _as_named(again, kept, json.loads(least)[0], unsaid)
        and memberships == as_before
        and all(figure in counted for figure in figures if any(figure))
    )


def _as_named(again: str, kept: str, held: list[list[str]], unsaid: Collection[str]) -> bool:
    """Whether a reading names the paths another did (`relationship` of each; `held`: those it may
    not leave out), or says one of them by its key where it names none to that table, or names one
    the other said so. One path to a table in place of another, or beside it, is a change, though
    the key of each is read too; only to a table of `unsaid` is one more named."""
    paths, *_, said = json.loads(again)
    before, *_, was_said = json.loads(kept)
    named, was_named = {path[0] for path in paths}, {path[0] for path in before}
    new = [path for path in paths if path not in before and path[0] not in unsaid]
    gone = [path for path in held if path not in paths]
    return all(path in was_said and path[0] not in was_named for path in new) and all(
        path in said and path[0] not in named for path in gone
    )


def with_paths_of(before: QuerySpec, again: QuerySpec, snapshot: KnowledgeSnapshot) -> QuerySpec:
    """`again`, a reading read again to mend another part of `before`, each column it names no
    relationship path for read by the path `before` read that column by, when it was one path
    throughout. What it was told to mend was not the path, so one left out is no other choice
    (BIRD-Interact m1 gaming_5: the numbers mended, the paths not written again). A path it
    wrote is its own; a column `before` read by several, or by none in one place, or did not
    read stays as it wrote it."""
    from core.knowledge.identifiers import canonical_tables

    went = canonical_tables(before, snapshot.table_aliases)
    kept = canonical_tables(again, snapshot.table_aliases).model_copy(deep=True)
    return kept if as_they_went(_columns_read(went), _columns_read(kept)) else again


def as_they_went(
    before: Iterable[tuple[Hashable, Reads]],
    again: Iterable[tuple[Hashable, Reads]],
    *,
    onward: bool = False,
) -> bool:
    """Each column of `again` that names no path read by the one its like went by in `before`,
    where that was one throughout; whether any was. `onward`: so is one that names only the end of
    that path, from rows on the way (definition table path.from_elsewhere)."""
    went: dict[Hashable, set[tuple[str, ...]]] = {}
    for like, read in before:
        went.setdefault(like, set()).add(tuple(read.via))
    left_out = False
    for like, read in again:
        paths = went.get(like, set())
        if len(paths) != 1 or (read.via and not onward):
            continue
        path = next(iter(paths))
        if len(path) > len(read.via) and path[len(path) - len(read.via) :] == tuple(read.via):
            read.via, left_out = list(path), True
    return left_out


def _columns_read(value: object) -> Iterator[tuple[Hashable, Reads]]:
    """Every column `value` reads where a path to its table may be named, by its name."""
    read = (m for m in _models(value) if isinstance(m, Condition | Dimension | ColumnRef | Mapped))
    return (((m.table, m.column), m) for m in read if m.column)


def _distinct(measure: Measure) -> str:
    """The column whose distinct values a figure counts: what it counts, its population."""
    return (measure.column or "") if measure.aggregation == "count_distinct" else ""


def selected_join_paths(spec: QuerySpec) -> bool:
    """Whether an executable reference names a relationship path explicitly."""
    return next(_selected(spec), None) is not None


def chooses_a_role(spec: QuerySpec, snapshot: KnowledgeSnapshot, picked: bool = False) -> bool:
    """Whether a relationship path the spec names is a choice (_chosen). `picked`: the spec
    is a person's answer to which relationship is meant (plan_only)."""
    return next(_choices(spec, snapshot, picked), None) is not None


def _chosen(
    via: list[str], joins: dict[str, JoinKnowledge], snapshot: KnowledgeSnapshot, owned: bool
) -> bool:
    """Whether a relationship path named is a choice: its ends are related by another
    shortest path too, or it is not the shortest. A path that is the one shortest
    relationship between its ends is the join every path takes unasked (resolve_tables.
    join_path without `via`): no later path reads it otherwise (BIRD-Interact s2b: a
    follow-up naming its only join was held from every later path, none answering it).
    So is one of several that reach one row from every row (plan/same_rows.py), where the
    writer named it: another path reads the same rows by whichever it takes. Not where it is
    `owned`, a person's word or a document's: they said which, and what they said holds the
    day the rows part.
    A path naming a join the knowledge does not hold is a choice (never read otherwise)."""
    from core.query.plan.resolve_tables import relationships

    chain = [joins[ident] for ident in via if ident in joins]
    if len(chain) != len(via):
        return True
    shortest = relationships(snapshot, chain[0].child_table, chain[-1].parent_table)
    if owned:
        shortest = [(one,) for group in shortest for one in group]
    return len(shortest) != 1 or tuple(chain) not in shortest[0]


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
