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
    conditions = [*spec.filters, *(c for m in spec.measures for c in m.filters)]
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
        quoted = c.value.replace("'", "''")  # type: ignore[union-attr]
        sql = (
            f'SELECT CAST("{key}" AS VARCHAR) AS "key" FROM "{table.database}"."{table.name}" '
            f"WHERE CAST(\"{c.column}\" AS VARCHAR) = '{quoted}' LIMIT {SHARED_READ}"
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
