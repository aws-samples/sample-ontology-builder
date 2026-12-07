"""The other keys of a row shown beside the id the question asks of it.

An answer listing rows by an id the person asked to see (an asked output recorded as an
identifier: asked_outputs.AskedOutput.identifier) shows the id the writer bound it to. A row
often carries several: its table's own key, a code unique to each row, and the key of each
table it is one-to-one with (its column joining one), and which the person meant is
seldom said ("the registry ID" of an area: its own, or its disaster's). Every one of them is
shown beside the one bound, as a breakdown of its own read from the same row: the groups do
not change (each group is one row of the table, its key among the breakdowns), and nothing
else of the answer does. The person ruled so (2026-12-07): when nothing told picks one of a
row's ids, all of them are shown.

Only a breakdown by the table's own column (no labels, bins, buckets or rows elsewhere), in
a query of breakdowns alone: none of an inner query's, a funnel's, a record listing's, a
calendar filled, nor beside a membership. The keys added are the table's single-column ones
(its verified key, its unique sets) and its columns joining one-to-one to another table's
key, in the table's column order, those the breakdowns show already left out. BIRD-Interact
s2 (2026-12-07): of 92 QuerySpec answers of 8 runs whose asked id was a breakdown holding a
key, the keys added from the copies made 2 wrong answers right (an area's registry ID beside
its disaster's; a finance record's beside its operation's and disaster's) and none wrong.
"""

from core.knowledge.forms import question_language
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.spec import Dimension, QuerySpec


def _plain(d: Dimension) -> bool:
    """A breakdown by the column itself."""
    return bool(d.column) and not (
        d.rows_in or d.labels or d.bins is not None or d.time_grain or d.fill or d.membership
    )


def _row_keys(
    snapshot: KnowledgeSnapshot, table: TableKnowledge
) -> tuple[list[frozenset[str]], set[str]]:
    """The column sets that are one row of the table, and its columns each alone one row:
    its single-column keys and its columns joining one-to-one to another table's key."""
    sets = [frozenset(s) for s in table.unique_sets if s]
    if table.key_verified and table.key_columns:
        sets.append(frozenset(table.key_columns))
    alone = {next(iter(s)) for s in sets if len(s) == 1}
    alone |= {
        j.pairs[0][0]
        for j in snapshot.joins
        if j.child_table == table.id
        and len(j.pairs) == 1
        and j.cardinality == "1:1"
        and not j.parent_conditions
    }
    return sets, alone


def _label(column: ColumnKnowledge, language: str, base: str, taken: set[str]) -> str:
    """The column's label in the question's language (its base one where it has none),
    its name beside it where another breakdown holds that label."""
    form = column.i18n.get(language) if language != base else None
    label = (form.label if form is not None else "") or column.label or column.name
    if label.casefold() in taken:
        label = f"{label} ({column.name})"
    return label


def with_row_keys(snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str) -> QuerySpec | None:
    """The spec with the other keys of each row whose id it shows as asked (module
    docstring) added as breakdowns after its own; None when it shows none to add."""
    asked = {o.column.strip().casefold() for o in spec.outputs if o.identifier and o.column.strip()}
    shaped = (spec.over, spec.records_from, spec.funnel, spec.during, spec.top_share, spec.near)
    if not asked or any(shaped) or spec.rows_in or spec.combined:
        return None
    if any(d.fill or d.membership for d in spec.dimensions):
        return None  # a calendar filled, a membership: their rows are not the table's
    tables = {t.id: t for t in snapshot.tables}
    language = question_language(question, snapshot.base_language)
    grouped: dict[tuple[str, tuple[str, ...]], set[str]] = {}
    for d in spec.dimensions:
        if _plain(d):
            grouped.setdefault((d.table, tuple(d.via)), set()).add(d.column)
    taken = {d.label.strip().casefold() for d in spec.dimensions}
    taken |= {m.label.strip().casefold() for m in spec.measures}
    added: list[Dimension] = []
    for d in spec.dimensions:
        table = tables.get(d.table)
        if table is None or not _plain(d) or d.label.strip().casefold() not in asked:
            continue
        at = (d.table, tuple(d.via))
        sets, alone = _row_keys(snapshot, table)
        if not any(s <= grouped[at] for s in sets):
            continue  # a group is not one row of the table: its other columns are not one
        for column in table.columns:
            if column.name not in alone or column.name in grouped[at]:
                continue
            label = _label(column, language, snapshot.base_language, taken)
            taken.add(label.casefold())
            grouped[at].add(column.name)
            added.append(Dimension(table=d.table, column=column.name, via=d.via, label=label))
    if not added:
        return None
    return spec.model_copy(update={"dimensions": [*spec.dimensions, *added]})
