"""The other keys of a row shown beside the id the question asks of it.

An answer listing rows by an id the person asked to see (an asked output recorded as an
identifier: asked_outputs.AskedOutput.identifier, or one shown by a column the knowledge holds
as an identifier, "the order ID" the writer did not record so) shows the id the writer bound
it to. An exact request for a verified key and its aligned entity names the
key to show. Otherwise a row often carries several: its own key, a unique code, and the key of each
table it is one-to-one with (its column joining one), and which the person meant is
seldom said ("the registry ID" of an area: its own, or its disaster's). Every one of them is
shown beside the one bound, as a breakdown of its own read from the same row: the groups do
not change (each group is one row of the table, its key among the breakdowns), and nothing
else of the answer does. The person ruled so (2026-12-07): when nothing told picks one of a
row's ids, all of them are shown.

Only a breakdown by the table's own column (no labels, bins, buckets or rows elsewhere), in
a query of breakdowns alone: none of a funnel's, a record listing's, a calendar filled, nor
beside a membership. The keys added are the table's single-column ones (its verified key,
its unique sets) and its columns joining one-to-one to another table's key, in the table's
column order, those the breakdowns show already left out. BIRD-Interact s2 (2026-12-07): of
92 QuerySpec answers of 8 runs whose asked id was a breakdown holding a key, the keys added
from the copies made 2 wrong answers right (an area's registry ID beside its disaster's; a
finance record's beside its operation's and disaster's) and none wrong.

A question over an inner query (spec.over) shows the inner rows' breakdowns its own
breakdowns take as they are (table "over", column "dN"): an id asked of those is the inner
query's breakdown, and its row's other keys are added to the inner query and taken as they
are by the outer one, where the breakdowns the outer one takes hold a key of that row (each
outer group one of its rows, as each inner group is). BIRD-Interact s2 (2026-12-07): an
account's external id shown for "each account's ID" over the accounts ranked within their
quartile, where the gold shows its primary key. Replayed on 12 runs' QuerySpec answers (both
rules, 2026-12-08): 29 turns shown with more keys, 5 wrong answers right (that account in 4
runs, a disaster area's id the writer did not record as one in 1), none right made wrong.
"""

import re
from collections.abc import Sequence

from core.knowledge.forms import question_language
from core.knowledge.model import ColumnKnowledge, Concept, KnowledgeSnapshot, TableKnowledge
from core.query.spec import Dimension, Measure, QuerySpec

# An outer breakdown taking an inner query's breakdown as it is (its n-th).
_INNER = re.compile(r"d(\d+)")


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


def _keys(
    snapshot: KnowledgeSnapshot,
    dimensions: list[Dimension],
    asked: list[Dimension],
    language: str,
    taken: set[str],
) -> list[Dimension]:
    """The other keys of each row an `asked` breakdown shows the id of, as breakdowns of the
    same row (its table and path): where the plain `dimensions` of that table and path hold
    a key of it (each group one of its rows), its other keys none of them shows."""
    tables = {t.id: t for t in snapshot.tables}
    grouped: dict[tuple[str, tuple[str, ...]], set[str]] = {}
    for d in dimensions:
        if _plain(d):
            grouped.setdefault((d.table, tuple(d.via)), set()).add(d.column)
    added: list[Dimension] = []
    for d in asked:
        table = tables.get(d.table)
        if table is None or not _plain(d):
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
    return added


def _taken(*labelled: Sequence[Dimension | Measure]) -> set[str]:
    """The labels the query's columns hold already."""
    return {x.label.strip().casefold() for xs in labelled for x in xs}


def _over_keys(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, asked: set[str], language: str
) -> QuerySpec | None:
    """The spec over an inner query with the other keys of each inner row whose id an
    outer breakdown shows as asked (module docstring): added to the inner query's
    breakdowns, and taken as they are by the outer query's, after its own."""
    inner = spec.over
    assert inner is not None
    if inner.rows_in or any(d.fill or d.membership or d.rows_in for d in inner.dimensions):
        return None  # its rows are not the table's own
    taken_at: list[int] = []  # the inner breakdowns the outer ones take as they are
    asked_at: list[int] = []
    for d in spec.dimensions:
        found = _INNER.fullmatch(d.column) if d.table == "over" and _plain(d) else None
        if found is None or int(found[1]) >= len(inner.dimensions):
            continue
        taken_at.append(int(found[1]))
        if d.label.strip().casefold() in asked:
            asked_at.append(int(found[1]))
    taken = _taken(spec.dimensions, spec.measures, inner.dimensions, inner.measures)
    added = _keys(
        snapshot,
        [inner.dimensions[n] for n in taken_at],
        [inner.dimensions[n] for n in asked_at],
        language,
        taken,
    )
    if not added:
        return None
    first = len(inner.dimensions)
    outer = [
        Dimension(table="over", column=f"d{first + n}", label=d.label) for n, d in enumerate(added)
    ]
    over = inner.model_copy(update={"dimensions": [*inner.dimensions, *added]})
    return spec.model_copy(update={"over": over, "dimensions": [*spec.dimensions, *outer]})


def _explicit_identity(
    snapshot: KnowledgeSnapshot, dimension: Dimension, asked: str, question: str
) -> bool:
    """The user named the entity and the key the ontology assigns to it."""
    from core.query.words import is_word_of

    text = asked.strip().casefold()
    if (
        not text
        or not is_word_of(text, question.casefold())
        or not _plain(dimension)
        or dimension.via
    ):
        return False
    table = next((t for t in snapshot.tables if t.id == dimension.table), None)
    if (
        not table
        or not table.key_verified
        or table.key_columns != [dimension.column]
        or [dimension.column] in table.counted_not_unique
    ):
        return False

    def labels(column: ColumnKnowledge | Concept) -> set[str]:
        return {
            s.strip().casefold()
            for s in (
                column.name,
                column.label,
                *column.synonyms,
                *(
                    s
                    for form in column.i18n.values()
                    if not form.needs_review
                    for s in [form.label, *form.synonyms]
                ),
            )
            if s.strip()
        }

    matches = [c for c in table.columns if text in labels(c)]
    if len(matches) != 1 or matches[0].name != dimension.column or matches[0].role != "identifier":
        return False
    # A different key mentioned by the user, even as a longer qualifier of
    # this one, can refer to another role. Keep normal disambiguation.
    _, available = _row_keys(snapshot, table)
    for column in table.columns:
        if column.name == dimension.column:
            continue
        for name in labels(column):
            if (column.name in available or is_word_of(text, name)) and is_word_of(
                name, question.casefold()
            ):
                return False
    scopes = [
        b
        for concept in snapshot.concepts
        if any(is_word_of(s, text) for s in labels(concept) if len(s) > 1)
        for b in concept.bindings
        if b.table == table.id
    ]
    if len(scopes) != 1:
        return False
    b = scopes[0]
    return bool(b.identity and b.aligned and b.identity_scope and b.columns == table.key_columns)


def _asked_ids(snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str) -> set[str]:
    """The labels of the breakdowns showing an asked output by an id: one the writer recorded
    as an identifier, or one bound to a breakdown of a column the knowledge holds as one (an
    inner query's, for a breakdown taking it as it is)."""
    from core.query.words import is_word_of

    # Trust the writer's list only if it accounts for the whole projection,
    # with all requests grounded in the current question. In particular,
    # a follow-up that retains outputs from earlier turns is not such a list.
    labels = [x.label.strip().casefold() for x in spec.dimensions]
    labels.extend(x.label.strip().casefold() for x in spec.measures)
    requested = [o.column.strip().casefold() for o in spec.outputs]
    whole = (
        len(set(labels)) == len(labels)
        and sorted(labels) == sorted(requested)
        and all(
            o.form == "value"
            and not o.needs
            and o.asked.strip()
            and is_word_of(o.asked.strip().casefold(), question.casefold())
            for o in spec.outputs
        )
    )
    roles = {(t.id, c.name): c.role for t in snapshot.tables for c in t.columns}
    by_label = {d.label.strip().casefold(): d for d in spec.dimensions}
    inner = spec.over.dimensions if spec.over is not None else []
    asked: set[str] = set()
    for o in spec.outputs:
        label = o.column.strip().casefold()
        d = by_label.get(label)
        if d is not None and d.table == "over" and (found := _INNER.fullmatch(d.column)):
            d = inner[int(found[1])] if int(found[1]) < len(inner) else None
        if label and (
            o.identifier or (d is not None and roles.get((d.table, d.column)) == "identifier")
        ):
            if whole and o.identifier and d and _explicit_identity(snapshot, d, o.asked, question):
                continue
            asked.add(label)
    return asked


def with_row_keys(snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str) -> QuerySpec | None:
    """The spec with the other keys of each row whose id it shows as asked (module
    docstring) added as breakdowns after its own; None when it shows none to add."""
    asked = _asked_ids(snapshot, spec, question)
    shaped = (spec.records_from, spec.funnel, spec.during, spec.top_share, spec.near)
    if not asked or any(shaped) or spec.rows_in or spec.combined:
        return None
    if any(d.fill or d.membership for d in spec.dimensions):
        return None  # a calendar filled, a membership: their rows are not the table's
    language = question_language(question, snapshot.base_language)
    if spec.over is not None:
        return _over_keys(snapshot, spec, asked, language)
    shown = [d for d in spec.dimensions if d.label.strip().casefold() in asked]
    added = _keys(
        snapshot, spec.dimensions, shown, language, _taken(spec.dimensions, spec.measures)
    )
    if not added:
        return None
    return spec.model_copy(update={"dimensions": [*spec.dimensions, *added]})
