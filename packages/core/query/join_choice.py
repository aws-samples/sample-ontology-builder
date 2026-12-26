"""Offer and apply explicit relationship choices without guessing from coverage."""

import hashlib
import json
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from pydantic import BaseModel

from core.knowledge.labels import table_label
from core.knowledge.model import KnowledgeSnapshot, TermRef
from core.query.asked_words import asked
from core.query.notes import Note, note
from core.query.plan.errors import PlanRefusal
from core.query.plan.resolve_tables import candidate_paths, join_path, nearest
from core.query.plan.same_rows import as_read
from core.query.spec import (
    Clarification,
    ColumnRef,
    Condition,
    Dimension,
    JoinPathChoice,
    Option,
    QuerySpec,
)

MAX_OPTIONS = 8
Reference = Dimension | Condition | ColumnRef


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


def _route_description(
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
        table = snapshot.table(ref.table)
        columns = {column.name: column.label or column.name for column in table.columns}
        label = getattr(ref, "label", "") or (
            f"{table_label(snapshot, table.id)} · {columns.get(ref.column, ref.column)}"
        )
        labels = used.setdefault(via, [])
        if label not in labels:
            labels.append(label)
    return [
        note(
            "join.selected",
            reference=", ".join(labels),
            relationship=_route_description(snapshot, via)[0],
        )
        for via, labels in used.items()
    ]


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
        # A choice must name the exact reference it changes, never every use of a table.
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
    plain = [_route_description(snapshot, via)[0] for via in safe]
    # Routes that read alike say the parent columns they meet, so no two look the same.
    parents = len(set(plain)) < len(plain)
    for via in safe:
        label, refs = _route_description(snapshot, via, parents=parents)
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
    return Clarification(
        kind="choice",
        term=word,
        question=asked("join", word=word, options=""),
        options=options,
    )


def apply(snapshot: KnowledgeSnapshot, spec: QuerySpec, choice: JoinPathChoice) -> QuerySpec:
    """Apply only the offered field and revalidate the relationship in today's knowledge."""
    if not choice.via or signature(snapshot, choice.via) != choice.signature:
        raise ValueError("relationship choice changed")
    join_path(snapshot, choice.start, choice.table, via=choice.via)
    found = dict(references(spec)).get(choice.field)
    if found is None or getattr(found, "table", None) != choice.table:
        raise ValueError("relationship choice no longer identifies the same reference")
    body = spec.model_dump()
    parent: Any = body
    for part in choice.field.split("."):
        parent = parent[int(part)] if isinstance(parent, list) else parent[part]
    parent["via"] = list(choice.via)
    return QuerySpec.model_validate(body)
