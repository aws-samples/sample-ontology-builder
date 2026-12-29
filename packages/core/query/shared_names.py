"""A name the answer filtered by that several rows of its table hold (two playlists named "Music",
ids 1 and 8): counted together, as the SQL reads them, and said, so the reader knows the name was
not one thing.
"""

from collections.abc import Callable
from typing import Any

from sqlglot import exp

from core.analysis.profile import ident
from core.knowledge.labels import labelled, table_label
from core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from core.query.notes import Note, note
from core.query.spec import Condition, QuerySpec, condition_columns, required

# How many rows holding a name are read (more said as "N+").
SHARED_READ = 6
# A table this large is not read for it (its rows, as the analysis counted them).
SHARED_MAX_ROWS = 100_000


def _key(table: TableKnowledge) -> str | None:
    keys = table.key_columns or table.grain_columns
    return keys[0] if len(keys) == 1 else None


def _is_name(table: TableKnowledge, column: str) -> bool:
    """Whether a column names its table's rows: the name column the analysis measured for a
    key (TableKnowledge.names: text about as varied as the key, assemble.name_column), never
    one called by a name's word. A column of another value (a country, a state) held by
    many rows is no name several of them happen to share."""
    return column in table.names.values()


def _candidates(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[Condition]:
    conditions = required(spec.filters)  # a name every kept row holds, never an alternative
    tables = {t.id: t for t in snapshot.tables}
    found = []
    for c in conditions:
        table = tables.get(c.table)
        if table is None or c.op != "=" or not isinstance(c.value, str) or not c.value.strip():
            continue
        key = _key(table)
        if key is None or key == c.column or not _is_name(table, c.column):
            continue
        if table.rows is not None and table.rows > SHARED_MAX_ROWS:
            continue
        found.append(c)
    return found


_NUMERIC = ("tinyint", "smallint", "int", "integer", "bigint", "float", "real", "double", "decimal")


def _rendered(table: TableKnowledge, c: Condition) -> str | None:
    """A condition as the probe's SQL holds it, its values literals of the column's type as the plan
    writes them (plan.lower_values.typed: `score >= 10` a number, never the text '10'); None for one
    it does not say (a code set, a reading of a sticky value, a value not of the column's type, a
    column the table lacks)."""
    from core.query.plan.lower_values import typed

    if c.code_set or c.reading:
        return None
    found = next((col for col in table.columns if col.name == c.column), None)
    if found is None:
        return None
    column = exp.column(c.column, quoted=True)
    values = c.value if isinstance(c.value, list) else [c.value]
    numeric = found.type.lower().startswith(_NUMERIC)
    try:
        for v in values if numeric else ():
            float(v)  # a value not a number says nothing
        literals = [typed(found.type, v) for v in values]
    except TypeError, ValueError:
        return None
    ops: dict[str, type[exp.Expression]] = {
        "=": exp.EQ, "!=": exp.NEQ, ">": exp.GT, ">=": exp.GTE, "<": exp.LT, "<=": exp.LTE,
        "like": exp.Like,
    }  # fmt: skip
    condition: exp.Expression
    if c.op in ops and len(literals) == 1:
        condition = ops[c.op](this=column, expression=literals[0])
    elif c.op == "not like" and len(literals) == 1:
        condition = exp.Not(this=exp.Like(this=column, expression=literals[0]))
    elif c.op in ("in", "not in") and literals:
        condition = exp.In(this=column, expressions=literals)
        condition = exp.Not(this=condition) if c.op == "not in" else condition
    elif c.op == "between" and len(literals) == 2:
        condition = exp.Between(this=column, low=literals[0], high=literals[1])
    elif c.op == "is null":
        condition = exp.Is(this=column, expression=exp.Null())
    elif c.op == "is not null":
        condition = exp.Not(this=exp.Is(this=column, expression=exp.Null()))
    else:
        return None
    return condition.sql(dialect="trino")


def shared_name_notes(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    run_sql: Callable[[str, str], Any] | None,
    held: QuerySpec | None = None,
) -> list[Note]:
    """The notes saying a name the spec filters by is held by several rows of its table
    (filter.shared_name): their keys, all counted. Read with one bounded query a name,
    through the table's row rules; none when it cannot be read. `held`: the spec with every
    condition its rows were counted with, where the person is not told one
    (query/withheld_defaults)."""
    if run_sql is None:
        return []
    from core.query.row_policy import protect_row_policies

    said = []
    for c in _candidates(snapshot, spec):
        table = snapshot.table(c.table)
        key = _key(table)
        # Read with every condition the spec holds the table to (its rows the answer kept,
        # "playlist_id 1" beside the name), never the name alone; a measure's own condition on it,
        # or one not said, says nothing.
        if any(
            t == c.table for m in spec.measures for f in m.filters for t, _ in condition_columns(f)
        ):
            continue
        # A tree on the table (an alternative, a complement, numbers compared) is not said.
        if any(
            not isinstance(f, Condition) and c.table in {t for t, _ in condition_columns(f)}
            for f in spec.filters
        ):
            continue
        kept = [
            _rendered(table, f)
            for f in (held or spec).filters
            if isinstance(f, Condition) and f.table == c.table
        ]
        if any(h is None for h in kept):
            continue
        sql = (
            f'SELECT CAST({ident(key)} AS VARCHAR) AS "key" '
            f"FROM {ident(table.database)}.{ident(table.name)} "
            f"WHERE {' AND '.join(h for h in kept if h)} LIMIT {SHARED_READ}"
        )
        try:
            rows = run_sql(c.table, protect_row_policies(snapshot, sql)).rows
        except Exception:
            continue
        if len(rows) < 2:
            continue
        keys = ", ".join(str(r[0]) for r in rows[: SHARED_READ - 1])
        more = len(rows) >= SHARED_READ
        said.append(
            note(
                "filter.shared_name",
                table=table_label(snapshot, c.table),
                column=labelled(snapshot, c.table, c.column),
                value=str(c.value),
                n=f"{len(rows) - 1}+" if more else str(len(rows)),
                keys=keys + (", …" if more else ""),
            )
        )
    return said
