"""Offer and apply explicit relationship choices without guessing from coverage.

A question of the orders of gold customers by country says one customer. Where the orders name
two, the person is asked which once, of every column of that table the question reads from its
rows and names no relationship for: asked of each column by itself, one who had chosen for the
country was asked again for the grade (2026-12-27). The question names them all, and what is
chosen is each one's. Only where one customer cannot be what is said of them (`_of_two`) is it
asked of one column at a time. What the code places anew each time a spec is read is of the one
chosen too (`placed_as_chosen`).
"""

import hashlib
import json
from collections.abc import Hashable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from core.knowledge.identifiers import canonical_tables
from core.knowledge.labels import table_label
from core.knowledge.model import JoinKnowledge, KnowledgeSnapshot, TermRef
from core.query.asked_words import asked
from core.query.default_filter import placed_refs
from core.query.notes import Note, note
from core.query.plan.errors import PlanRefusal
from core.query.plan.resolve_tables import candidate_paths, join_path, nearest
from core.query.plan.same_rows import as_read
from core.query.plan_only import Reads, as_they_went
from core.query.spec import (
    Between,
    Clarification,
    ColumnRef,
    ColumnsCompared,
    Condition,
    ConditionTree,
    Dimension,
    InnerQuery,
    JoinPathChoice,
    Mapped,
    OneRow,
    Option,
    QuerySpec,
    RowsIn,
    Window,
    condition_leaves,
    required,
)

MAX_OPTIONS = 8
Reference = Dimension | Condition | ColumnRef

# A part of a figure, a breakdown or a condition that reads rows of a table of its own: what it
# names starts from those rows.
_OF_ITS_OWN = (RowsIn, Window, Between, OneRow)


@dataclass(frozen=True)
class Read:
    """A column a question reads: where it is said (as `references` has it), and the definition
    placed there that reads it (plan/held.placed), by its tag; none, "", where its writer does."""

    path: str
    ref: Reads
    placed: str


def signature(snapshot: KnowledgeSnapshot, via: Sequence[str]) -> str:
    """A choice survives data refreshes, but never a change in relationship meaning."""
    joins = {join.id: join for join in snapshot.joins}
    value = []
    for name in via:
        join = joins[name]
        value.append(
            {
                "id": join.id,
                "child": join.child_table,
                "parent": join.parent_table,
                "pairs": sorted(join.pairs),
                "conditions": sorted(join.parent_conditions),
                "cardinality": join.cardinality,
                "aligned_on": join.aligned_on,
            }
        )
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()
    ).hexdigest()


def nothing_to_choose(snapshot: KnowledgeSnapshot) -> dict[str, list[str]]:
    """Of each table, those every nearest relationship to which reaches one row from every row
    of it (plan/same_rows.py): a reader of the joins has nothing to choose between there."""
    if not snapshot.same_rows:
        return {}
    away = nearest(snapshot)
    joins = {join.id: join for join in snapshot.joins}
    found: dict[str, set[str]] = {}
    for fact in snapshot.same_rows:
        # What a document's question was read by may be longer than the nearest (knowledge/
        # same_rows.py): it says of those only where each of them is in it.
        lengths = [len(chain) for chain in as_read(snapshot, fact, joins)]
        hops, ways = away.get(fact.table, {}).get(fact.other_table, (0, 0))
        if ways > 1 and lengths.count(hops) == ways:
            found.setdefault(fact.table, set()).add(fact.other_table)
    return {table: sorted(found[table]) for table in sorted(found)}


def references(value: BaseModel, path: str = "") -> Iterator[tuple[str, Reference]]:
    if isinstance(value, Dimension | Condition | ColumnRef):
        yield path, value
    for name in type(value).model_fields:
        child = getattr(value, name)
        at = f"{path}.{name}" if path else name
        if isinstance(child, BaseModel):
            yield from references(child, at)
        elif isinstance(child, list):
            for index, item in enumerate(child):
                if isinstance(item, BaseModel):
                    yield from references(item, f"{at}.{index}")


def levels(spec: QuerySpec) -> Iterator[QuerySpec | InnerQuery]:
    """What counts or lists rows of its own in a spec: the question, and its inner query."""
    yield spec
    if spec.over is not None:
        yield spec.over


def read_from(snapshot: KnowledgeSnapshot, level: QuerySpec | InnerQuery) -> dict[str, list[Read]]:
    """Of each table whose rows a level (the question's, or its inner query's) counts or lists,
    what is read from them: what each of its figures reads of its own, and what is said of all of
    them."""
    on = {metric.id: metric.table for metric in snapshot.metrics}
    tag = _tag(level)  # of an inner query a definition is
    said = {"dimensions": level.dimensions, "filters": level.filters, "period": level.period}
    shared = [read for name, part in said.items() for read in _read(part, name, tag)]
    found: dict[str, list[Read]] = {}
    for i, measure in enumerate(level.measures):
        if table := on.get(measure.metric) if measure.metric else measure.table:
            found.setdefault(table, [*shared]).extend(_read(measure, f"measures.{i}", tag))
    if isinstance(level, QuerySpec) and level.records_from is not None:
        found.setdefault(level.records_from.table, [*shared])
    return found


def _read(value: object, path: str, tag: str = "", *, own: bool = False) -> Iterator[Read]:
    """Every column `value` reads from the rows it is said of; with `own`, those its parts read
    from rows of their own too."""
    if isinstance(value, list | tuple):
        for index, item in enumerate(value):
            yield from _read(item, f"{path}.{index}", tag, own=own)
    if not isinstance(value, BaseModel) or (isinstance(value, _OF_ITS_OWN) and not own):
        return
    tag = _tag(value) or tag
    if isinstance(value, Condition | Dimension | ColumnRef | Mapped) and value.column:
        # One of a membership is reached by its bridge.
        if not (isinstance(value, Dimension) and value.membership is not None):
            yield Read(path, value, tag)
        return
    for name in type(value).model_fields:
        at = f"{path}.{name}" if path else name
        yield from _read(getattr(value, name), at, tag, own=own)


def starts_at(joins: Mapping[str, JoinKnowledge], via: Sequence[str], start: str) -> bool:
    """Whether a column read by `via` is read from the rows of `start`: by a path that starts at
    them, or by none."""
    first = joins.get(via[0]) if via else None
    return not via or (first is not None and first.child_table == start)


def _tag(part: BaseModel) -> str:
    """The definition the code placed `part` for, where it did."""
    narrowed = getattr(part, "narrowed", None)
    return getattr(part, "held", None) or (narrowed.tag if narrowed is not None else "")


def route_description(
    snapshot: KnowledgeSnapshot, via: Sequence[str], *, parents: bool = False
) -> tuple[str, list[TermRef]]:
    """One human-readable relationship label, shared by choices and answer notes.
    `parents`: each hop also says the parent's columns it meets, for routes that differ
    only there."""
    joins = {join.id: join for join in snapshot.joins}
    labels: list[str] = []
    refs: list[TermRef] = []
    for name in via:
        join = joins[name]
        child = snapshot.table(join.child_table)
        columns = {column.name: column.label or column.name for column in child.columns}
        labels.append(
            f"{table_label(snapshot, child.id)} · "
            + ", ".join(columns.get(column, column) for column, _ in join.pairs)
        )
        refs.extend(TermRef(table=child.id, column=column) for column, _ in join.pairs)
    if parents:
        hops = []
        for name in via:
            join = joins[name]
            parent = snapshot.table(join.parent_table)
            named = {column.name: column.label or column.name for column in parent.columns}
            hops.append(
                f"{table_label(snapshot, parent.id)} · "
                + ", ".join(named.get(column, column) for _, column in join.pairs)
            )
        return " → ".join([labels[0], *hops]), refs
    target = joins[via[-1]].parent_table
    return " → ".join([*labels, table_label(snapshot, target)]), refs


def selected_notes(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[Note]:
    """Say every explicitly used relationship, whether authored or selected by a person."""
    used: dict[tuple[str, ...], list[str]] = {}
    for _path, ref in references(spec):
        via = tuple(getattr(ref, "via", ()))
        if not via:
            continue
        label = _named(snapshot, ref)
        labels = used.setdefault(via, [])
        if label not in labels:
            labels.append(label)
    return [
        note(
            "join.selected",
            reference=", ".join(labels),
            relationship=route_description(snapshot, via)[0],
        )
        for via, labels in used.items()
    ]


def _named(snapshot: KnowledgeSnapshot, ref: Reads) -> str:
    """A reference as a person reads it: by its label, else by its table and its column."""
    table = snapshot.table(ref.table)
    columns = {column.name: column.label or column.name for column in table.columns}
    said = f"{table_label(snapshot, table.id)} · {columns.get(ref.column, ref.column)}"
    return getattr(ref, "label", "") or said


def _asked_with(snapshot: KnowledgeSnapshot, spec: QuerySpec, start: str, field: str) -> list[Read]:
    """What else the relationship asked for `field` is of: each column of its table that is read
    from the same rows and names none, or the one `field` does. None where `field` is read from
    rows of its own, or where one relationship for them all cannot be meant (`_of_two`)."""
    read = read_from(snapshot, spec)
    of = next((r.ref for r in read.get(start, []) if r.path == field), None)
    if of is None:
        return []
    beside = [
        r
        for r in read[start]
        if r.path != field
        and r.ref.table == of.table
        and r.ref.via in ([], of.via)
        # The days of a table whose own rows are counted too are its own.
        and not (r.path == "period.column" and of.table in read)
    ]
    fields = [field, *(r.path for r in beside)]
    ways = candidate_paths(snapshot, start, of.table) if beside else []
    if any(_of_two(snapshot, start, of.table, _by(spec, fields, way)) for way in ways):
        return []
    return beside


def _of_two(snapshot: KnowledgeSnapshot, start: str, table: str, spec: QuerySpec) -> bool:
    """Whether `spec`, which reads `table` by one relationship, says of one row of it what can
    only be said of two: a breakdown or a figure twice, a column beside itself, a breakdown by
    what all its rows are held to one value of, or conditions that no one row meets."""
    from core.query.restated_rows import none_left  # it reads the plan, which reads the rules

    conditions: list[Condition | ConditionTree] = [*spec.filters]
    conditions += [c for m in spec.measures for c in m.filters]
    leaves = [leaf for c in conditions for leaf in condition_leaves(c)]
    compared = [(x.column, x.other) for x in leaves if isinstance(x, ColumnsCompared)]
    beside: list[Sequence[BaseModel]] = [spec.dimensions, spec.measures, *compared]
    if any(len({p.model_dump_json(exclude={"label"}) for p in x}) < len(x) for x in beside):
        return True
    by = {(d.table, d.column, *d.via) for d in spec.dimensions if d.table == table}
    for own in [m.filters for m in spec.measures] or [[]]:
        held = [*spec.filters, *own]
        if by & {(c.table, c.column, *c.via) for c in required(held) if _to_one(c)}:
            return True
        if none_left(snapshot, start, held):
            return True
    return False


def _to_one(c: Condition) -> bool:
    """Whether a condition holds its column to one value."""
    return c.op == "=" or (c.op == "in" and isinstance(c.value, list) and len(c.value) == 1)


def _by(spec: QuerySpec, fields: Sequence[str], via: Sequence[str]) -> QuerySpec:
    """`spec` with these of its references read by `via`."""
    body = spec.model_dump()
    for field in fields:
        parent: Any = body
        for part in field.split("."):
            parent = parent[int(part)] if isinstance(parent, list) else parent[part]
        parent["via"] = list(via)
    return QuerySpec.model_validate(body)


def offer(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    params: Mapping[str, Any],
    *,
    replace_invalid: bool = False,
) -> Clarification | None:
    start, target = params.get("start"), params.get("goal")
    if not isinstance(start, str) or not isinstance(target, str):
        return None
    eligible = []
    for path, ref in references(spec):
        if getattr(ref, "table", None) != target:
            continue
        via = getattr(ref, "via", ())
        if replace_invalid:
            if not via:
                continue
            try:
                join_path(snapshot, start, target, via=via)
            except PlanRefusal as error:
                if error.code != "path.invalid":
                    continue
            else:
                continue
        elif via:
            continue
        eligible.append((path, ref))
    selected_field = params.get("field")
    matching = [(path, ref) for path, ref in eligible if path == selected_field]
    if len(matching) == 1:
        field, reference = matching[0]
    elif selected_field is None and len(eligible) == 1:
        field, reference = eligible[0]
    else:
        # A choice must name the exact reference it was asked for, never any use of a table.
        return None
    paths = candidate_paths(snapshot, start, target)
    if not 2 <= len(paths) <= MAX_OPTIONS:
        return None
    safe = []
    for via in paths:
        try:
            join_path(snapshot, start, target, via=via)
        except PlanRefusal:
            continue
        safe.append(via)
    if len(safe) < 2:
        return None
    options = []
    plain = [route_description(snapshot, via)[0] for via in safe]
    # Routes that read alike say the parent columns they meet, so no two look the same.
    parents = len(set(plain)) < len(plain)
    for via in safe:
        label, refs = route_description(snapshot, via, parents=parents)
        options.append(
            Option(
                label=label,
                description=label,
                meaning=label,
                refers=refs,
                join_path=JoinPathChoice(
                    start=start,
                    table=target,
                    field=field,
                    via=list(via),
                    signature=signature(snapshot, via),
                ),
            )
        )
    word = getattr(reference, "label", "") or table_label(snapshot, target)
    if beside := _asked_with(snapshot, spec, start, field):
        said = [_named(snapshot, ref) for ref in (reference, *(read.ref for read in beside))]
        word = ", ".join(dict.fromkeys(said))
    return Clarification(
        kind="choice",
        term=word,
        question=asked("join", word=word, options=""),
        options=options,
    )


def apply(snapshot: KnowledgeSnapshot, spec: QuerySpec, choice: JoinPathChoice) -> QuerySpec:
    """The relationship chosen, for the offered field and what it was asked of with it
    (`_asked_with`), and valid in today's knowledge."""
    if not choice.via or signature(snapshot, choice.via) != choice.signature:
        raise ValueError("relationship choice changed")
    join_path(snapshot, choice.start, choice.table, via=choice.via)
    found = dict(references(spec)).get(choice.field)
    if found is None or getattr(found, "table", None) != choice.table:
        raise ValueError("relationship choice no longer identifies the same reference")
    beside = _asked_with(snapshot, spec, choice.start, choice.field)
    return _by(spec, [choice.field, *(read.path for read in beside)], choice.via)


def placed_as_chosen(snapshot: KnowledgeSnapshot, before: QuerySpec, again: QuerySpec) -> QuerySpec:
    """`again`, with what the code places in it read by the relationship chosen for it in `before`.
    A definition (plan/held.placed) and the asker's scope (default_filter.with_default_filters)
    are placed as they were told each time a spec is read, and what a person had chosen for them
    was lost there: it was asked again when that spec was read, and of each question after it
    (2026-12-27). A column one of them reads by no path is read by the one it was read by in
    `before` from the same rows, when that was one throughout: the clients counted themselves are
    reached by none. One told otherwise since is another, by its tag."""
    went = canonical_tables(before, snapshot.table_aliases)
    kept = canonical_tables(again, snapshot.table_aliases).model_copy(deep=True)
    return kept if as_they_went(_placed(snapshot, went), _placed(snapshot, kept)) else again


def _placed(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> Iterator[tuple[Hashable, Reads]]:
    """The columns read by what the code placed in `spec`: each by what it was placed for (a
    definition, by its tag, or a default filter, by its term) and by the rows it is read from,
    those a level counts, or the definition's own."""
    joins = {join.id: join for join in snapshot.joins}
    scope = {(ref.table, ref.column): term.term for term, ref in placed_refs(snapshot, spec)}
    of_level = set()
    for level in levels(spec):
        for start, read in read_from(snapshot, level).items():
            for one in read:
                of_level.add(id(one.ref))
                at = (one.ref.table, one.ref.column)
                placed = one.placed or (isinstance(one.ref, Condition) and scope.get(at))
                if placed and starts_at(joins, one.ref.via, start):
                    yield (placed, start, *at), one.ref
    for one in _read(spec, "", own=True):
        if one.placed and id(one.ref) not in of_level:
            yield (one.placed, "", one.ref.table, one.ref.column), one.ref
