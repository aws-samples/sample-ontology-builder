"""A name the answer filtered by that several rows of its table hold (Chinook, 2026-10-25:
two playlists named "Music", ids 1 and 8): counted together, as the SQL reads them, and
said, so the reader knows the name was not one thing.
"""

from collections.abc import Callable
from typing import Any

from core.knowledge.labels import labelled, table_label
from core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from core.query.notes import Note, note
from core.query.spec import Condition, QuerySpec

# How many rows holding a name are read (more said as "N+").
SHARED_READ = 6
# A table this large is not read for it (its rows, as the analysis counted them).
SHARED_MAX_ROWS = 100_000

_NAMED = ("name", "title", "이름", "명칭", "제목", "名")


def _key(table: TableKnowledge) -> str | None:
    keys = table.key_columns or table.grain_columns
    return keys[0] if len(keys) == 1 else None


def _is_name(table: TableKnowledge, column: str) -> bool:
    """Whether a column names its table's rows: a code's name column (TableKnowledge.names),
    else one called by a name's word that is no identifier, code or measure."""
    if column in table.names.values():
        return True
    found = next((c for c in table.columns if c.name == column), None)
    if found is None or found.role in ("identifier", "code", "measure", "time"):
        return False
    words = f"{found.name} {found.label}".lower()
    return any(w in words for w in _NAMED)


def _candidates(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[Condition]:
    conditions = list(spec.filters)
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


def _sql_value(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _rendered(c: Condition) -> str | None:
    """A condition as the probe's SQL holds it (the column read as text, as the probe's
    name); None for one it does not say (a code set, a reading of a sticky value)."""
    if c.code_set or c.reading:
        return None
    column = f'CAST("{c.column}" AS VARCHAR)'
    values = c.value if isinstance(c.value, list) else [c.value]
    if c.op in ("=", "!=", ">", ">=", "<", "<=", "like", "not like") and len(values) == 1:
        op = {"like": "LIKE", "not like": "NOT LIKE"}.get(c.op, c.op)
        return f"{column} {op} {_sql_value(values[0])}"
    if c.op in ("in", "not in") and values:
        return f"{column} {c.op.upper()} ({', '.join(_sql_value(v) for v in values)})"
    if c.op == "between" and len(values) == 2:
        return f"{column} BETWEEN {_sql_value(values[0])} AND {_sql_value(values[1])}"
    if c.op in ("is null", "is not null"):
        return f'"{c.column}" {c.op.upper()}'
    return None


def shared_name_notes(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    run_sql: Callable[[str, str], Any] | None,
) -> list[Note]:
    """The notes saying a name the spec filters by is held by several rows of its table
    (filter.shared_name): their keys, all counted. Read with one bounded query a name,
    through the table's row rules; none when it cannot be read."""
    if run_sql is None:
        return []
    from core.query.row_policy import protect_row_policies

    said = []
    for c in _candidates(snapshot, spec):
        table = snapshot.table(c.table)
        key = _key(table)
        # Read with every condition the spec holds the table to (its rows the answer
        # kept, "playlist_id 1" beside the name: d035bb96e review 5), never the name
        # alone; a measure's own condition on it, or one not said, says nothing.
        if any(f.table == c.table for m in spec.measures for f in m.filters):
            continue
        held = [_rendered(f) for f in spec.filters if f.table == c.table]
        if any(h is None for h in held):
            continue
        sql = (
            f'SELECT CAST("{key}" AS VARCHAR) AS "key" FROM "{table.database}"."{table.name}" '
            f"WHERE {' AND '.join(h for h in held if h)} LIMIT {SHARED_READ}"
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
