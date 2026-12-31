"""A grouped key shown with its entity's name, whichever path wrote the answer's SQL.

The QuerySpec path names a code it groups by itself (plan.resolve_fields._name_beside): the
name of the table of names its column joins, else its own row's name. SQL another path
wrote (Ontop's, a model's) groups by what it chose: on Pagila the same question grouped
rentals by film_category.category_id, and one run's SPARQL named the category, the next
did not, so "1위" was 13 rather than New.

After such an answer, each of its columns read plainly from a table's column (through the
subqueries and CTEs selecting it as it is: sql_reads._origin) that the knowledge names the
same way the plan does gets the name beside it, unless the answer shows that name already:
the names of the keys the answer holds are read from the table of names in one bounded
query, through the row rules any answer's SQL reads through. A key no name was found for
is shown with none. Nothing is computed again: the figures are the path's own.

When the path's writer recorded what the question asked to be shown (asked_outputs), a
name goes only beside a column showing an asked thing by its key: never beside an id or
code the person asked for as such (the audio's id asked, its maker's name asked beside
it), nor beside a column nothing asked for. That an id was asked as such is taken from the
record only where the person's words say the key, by a name the knowledge has for it and not
for the thing: "by store" recorded as its code, because a code is what the query shows, was
answered by codes alone (2026-12-31). The plan names what it groups by whatever is recorded.
"""

import re
from collections.abc import Callable, Iterable, Sequence
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.scope import build_scope

from core.analysis.profile import ident, literal
from core.knowledge.definition_structure import catalog_names
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.asked_outputs import AskedOutput, labelled, recorded_at, requests_entity
from core.query.column_schema import ColumnRole, ColumnSchema, read_schema
from core.query.notes import note
from core.query.requested_entity import document_name_permitted
from core.query.sql_reads import _origin
from core.query.words import is_word_of

# The keys an answer's names are read for, at most: an answer shows no more rows.
KEYS_NAMED = 1000
# The bytes the read of names may scan, at most (value_probe's bound for its probes).
NAMES_BYTES = 1 << 30


def name_of(snapshot: KnowledgeSnapshot, table_id: str, column: str) -> tuple[str, str, str] | None:
    """(the table of names, its key column, its name column) for a column grouped on: a
    dictionary's or dimension's names its plain join reaches (one pair, no condition, a
    unique parent), else the table's own row name of its key; None when it has none."""
    table = next((t for t in snapshot.tables if t.id == table_id), None)
    if table is None:
        return None
    for join in snapshot.joins:
        if join.child_table != table_id or join.parent_conditions or len(join.pairs) != 1:
            continue
        [(child, key)] = join.pairs
        if child != column or join.parent_unique is False:
            continue
        parent = next((t for t in snapshot.tables if t.id == join.parent_table), None)
        if parent is None or parent.role not in ("dictionary", "dimension"):
            continue
        if name := parent.names.get(key):
            return parent.id, key, name
    keyed = column in table.key_columns or any(
        j.parent_table == table_id
        and not j.parent_conditions
        and j.parent_unique is not False
        and column in dict(j.pairs).values()
        for j in snapshot.joins
    )
    own = table.names.get(column) if keyed else None
    return (table.id, column, own) if own else None


def _origins(snapshot: KnowledgeSnapshot, sql: str) -> list[tuple[str, str] | None]:
    """Each output column's (table id, column) where it is read as it is; None else."""
    try:
        root = sqlglot.parse_one(sql, read="trino")
        scope = build_scope(root)
    except Exception:
        return []
    if scope is None or not isinstance(scope.expression, exp.Select):
        return []
    known = {f"{t.database}.{t.name}".lower(): t.id for t in snapshot.tables}
    columns = {t.id: {c.name.lower(): c.name for c in t.columns} for t in snapshot.tables}
    found: list[tuple[str, str] | None] = []
    for projection in scope.expression.expressions:
        inner = projection.this if isinstance(projection, exp.Alias) else projection
        origin = _origin(scope, inner, known) if isinstance(inner, exp.Column) else None
        if origin is None:
            found.append(None)
            continue
        table, _, name = origin.rpartition(".")
        found.append((table, columns.get(table, {}).get(name, name)))
    return found


def named_keys(snapshot: KnowledgeSnapshot, answer: Any, run_sql: Callable[..., Any] | None) -> Any:
    """`answer` with each grouped key's name beside it (module docstring); as it was when
    no column is such a key, the names are shown already, or they cannot be read."""
    if (
        run_sql is None
        or answer.status != "answered"
        or answer.engine == "queryspec"
        or not answer.sql
        or not answer.rows
    ):
        return answer
    origins = _origins(snapshot, answer.sql)
    if len(origins) != len(answer.columns):
        return answer
    shown = {o for o in origins if o is not None}
    # The columns a name may go beside: an asked thing's (None: nothing was recorded).
    outputs = getattr(answer, "_outputs", ())
    beside = labelled(outputs, answer.columns)
    columns, types = list(answer.columns), list(answer.column_types)
    schema = read_schema(answer.columns, answer.column_schema)
    rows = [list(r) for r in answer.rows]
    said = []
    # From the last column back, so each name goes beside its own key.
    for index in reversed(range(len(origins))):
        origin = origins[index]
        named = name_of(snapshot, *origin) if origin is not None else None
        if origin is None or named is None or (named[0], named[2]) in shown:
            continue
        if beside is not None and index not in beside:
            recorded = recorded_at(outputs, answer.columns, index)
            if not _by_the_thing(snapshot, recorded, origin, named):
                continue
        owner = next(t for t in snapshot.tables if t.id == named[0])
        if named[2] in owner._name_declarations and (
            not requests_entity(outputs, answer.columns, index)
            or not document_name_permitted(owner, named[2], answer.question, answer.columns)
        ):
            continue
        keys = sorted({str(r[index]) for r in rows if index < len(r) and r[index] is not None})
        if not keys or len(keys) > KEYS_NAMED:
            continue
        names = _names(snapshot, *named, keys, run_sql)
        if names is None:
            continue
        table = snapshot.table(named[0])
        column = next(c for c in table.columns if c.name == named[2])
        columns.insert(index + 1, column.label or column.name)
        if schema is not None:
            shifted = [
                ColumnRole(
                    role=role.role,
                    of=role.of + 1 if role.of is not None and role.of > index else role.of,
                )
                for role in schema.columns
            ]
            shifted.insert(
                index + 1,
                ColumnRole(role="dimension_label", of=index)
                if schema.columns[index].role == "dimension"
                else ColumnRole(role="unknown"),
            )
            schema = ColumnSchema(columns=tuple(shifted))
        if types:
            types.insert(index + 1, "varchar")
        for r in rows:
            r.insert(index + 1, names.get(str(r[index])) if index < len(r) else None)
        said.append(
            note(
                "group.named",
                column=answer.columns[index],
                name=column.label or column.name,
                table=table.label or table.name,
            )
        )
    if not said:
        return answer
    return answer.model_copy(
        update={
            "columns": columns,
            "column_types": types,
            "column_schema": schema,
            "rows": rows,
            "notes": [*answer.notes, *reversed(said)],
        }
    )


def _called(items: Iterable[ColumnKnowledge | TableKnowledge]) -> set[str]:
    """What the knowledge calls some columns or tables: every name, and their own as words."""
    return {
        name
        for item in items
        for name in (*catalog_names(item), " ".join(re.findall(r"[^\W_]+", item.name)))
        if name.strip()
    }


def _by_the_thing(
    snapshot: KnowledgeSnapshot,
    recorded: Sequence[AskedOutput],
    origin: tuple[str, str],
    named: tuple[str, str, str],
) -> bool:
    """Whether a key recorded as an id or code asked for itself is asked by the thing it is of:
    the person's words for it hold no name the knowledge has for the key and not for the thing
    ("store code"), nor are they a part of one ("code")."""
    table, key, name = named
    of, read = snapshot.table(table), snapshot.table(origin[0])
    keys = [c for t, k in ((read, origin[1]), (of, key)) for c in t.columns if c.name == k]
    thing = _called([of, *(c for c in of.columns if c.name == name)])

    def within(words: str, names: Iterable[str]) -> bool:
        return any(is_word_of(words, n) for n in names)

    own = {n for n in _called(keys) if not within(n, thing)}
    said = [o.asked.strip() for o in recorded]
    return bool(said) and not any(
        not words
        or any(is_word_of(n, words) for n in own)
        or (within(words, own) and not within(words, thing))
        for words in said
    )


def every_name(
    snapshot: KnowledgeSnapshot, table_id: str, key: str, name: str, keys: Sequence[str] = ()
) -> str | None:
    """The SQL reading each key and its name from the table of names, of those `keys` or of all
    of them (an answer read whole: core.query.whole_result); None when it would scan too much."""
    from core.query.row_policy import protect_row_policies
    from core.query.scan_estimate import upper_bound

    table = snapshot.table(table_id)
    # Names quoted as identifiers (a catalog name holding a quote stays a name).
    sql = (
        f'SELECT CAST({ident(key)} AS VARCHAR) AS "key", CAST({ident(name)} AS VARCHAR) AS "name" '
        f"FROM {ident(table.database)}.{ident(table.name)}"
    )
    if keys:
        listed = ", ".join(literal(k) for k in keys)
        sql += f" WHERE CAST({ident(key)} AS VARCHAR) IN ({listed})"
    # Through the approved row rules, as any answer's SQL reads: the runner checks them again.
    sql = protect_row_policies(snapshot, sql)
    # A table of names of unmeasured size is read under the runner's own cap.
    bound = upper_bound(snapshot, sql)
    return None if bound is not None and bound > NAMES_BYTES else sql


def _names(
    snapshot: KnowledgeSnapshot,
    table_id: str,
    key: str,
    name: str,
    keys: list[str],
    run_sql: Callable[..., Any],
) -> dict[str, str] | None:
    """Each key's name, read from the table of names; None when it cannot be read."""
    try:
        sql = every_name(snapshot, table_id, key, name, keys)
        if sql is None:
            return None
        found = run_sql(table_id, sql)
    except Exception:
        return None
    names: dict[str, str] = {}
    for row in found.rows:
        if row and row[0] is not None and row[1] is not None:
            names.setdefault(str(row[0]), str(row[1]))
    return names
