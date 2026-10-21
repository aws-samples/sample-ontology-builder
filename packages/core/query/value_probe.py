"""Which table holds a value the question names, read from the knowledge or measured.

A family of tables alike (a licence table per region) or two services' twins is asked
back when the question names none of them; but a value it names (a customer id, its
default filter's customer, a quoted profile name) may be held by one of them only:
`customerId-0001` is in the EU licence table and not the US one. That one is the table
then, said so (table.picked_by_value). Read from what the knowledge holds when it is
the whole table's (a column's listed values of a table the profile read whole: rows at
most profile.SAMPLE_ROWS), else measured: one bounded query a table (`SELECT 1 … WHERE
column = value LIMIT 1`, its bound within PROBE_BYTES before it runs, scan_estimate),
never a guess from a sample.
"""

import re
from collections.abc import Callable, Iterable, Sequence
from typing import Any

from core.analysis.profile import SAMPLE_ROWS
from core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from core.query.spec import QuerySpec

# What one probe may read at most, by its bound before it runs.
PROBE_BYTES = 1024**3
# A literal a question quotes or writes as an identifier (letters with digits, dashes).
_MARKS = "'\"“”\u2018\u2019「」『』"
_QUOTED = re.compile(rf"[{_MARKS}]([^{_MARKS}\n]{{2,80}})[{_MARKS}]")
_ID_LIKE = re.compile(r"(?<![\w-])([A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)+|[0-9a-f]{8,})(?![\w-])")

# (table, column, value) -> held (True / False), or None: not known (not measured).
Probe = Callable[[str, str, str], bool | None]


def literals(question: str) -> list[str]:
    """The values a question writes as such: quoted, or shaped as an identifier."""
    found = [m.group(1).strip() for m in _QUOTED.finditer(question)]
    found += [
        m.group(1) for m in _ID_LIKE.finditer(question) if any(c.isdigit() for c in m.group(1))
    ]
    return list(dict.fromkeys(v for v in found if v))


def _column(table: TableKnowledge, name: str) -> Any:
    return next((c for c in table.columns if c.name == name), None)


def listed_whole(table: TableKnowledge, column: str) -> bool:
    """Whether the knowledge's listed values of the column are every value the table
    holds: listed, of a table the profile read whole."""
    found = _column(table, column)
    return bool(
        found is not None and found.values and table.rows is not None and table.rows <= SAMPLE_ROWS
    )


def holds(
    snapshot: KnowledgeSnapshot, table_id: str, column: str, value: str, probe: Probe | None
) -> bool | None:
    """Whether the table's column holds `value`: from its whole listed values, else
    measured (`probe`); None when neither tells."""
    table = snapshot.table(table_id)
    if _column(table, column) is None:
        return False
    if listed_whole(table, column):
        wanted = value.strip().casefold()
        return any(v.strip().casefold() == wanted for v in _column(table, column).values)
    return probe(table_id, column, value) if probe is not None else None


def candidates(
    snapshot: KnowledgeSnapshot,
    ids: Sequence[str],
    refs: Iterable[tuple[str, str, str]],
    question: str,
    spec: QuerySpec | None = None,
) -> list[tuple[str, str]]:
    """(column, value) pairs the question names that the members' columns may hold: a
    named value of a column the members have (a term's refers, a condition, the project's
    default filters the question is still read with: one it lifts, "전체 고객", decides
    nothing), and a literal of the question one member's listed values hold."""
    from core.query.default_filter import kept_defaults

    tables = [snapshot.table(i) for i in ids]
    shared = set.intersection(*({c.name for c in t.columns} for t in tables))
    found = [(column, value) for _, column, value in refs if column in shared and value.strip()]
    found += [
        (r.column, v)
        for _, r in kept_defaults(snapshot, question, spec)
        if r.column in shared
        for v in r.values
    ]
    asked = question.casefold()
    for t in tables:
        for c in t.columns:
            if c.name in shared:
                found += [(c.name, v) for v in c.values if len(v) >= 4 and v.casefold() in asked]
    return list(dict.fromkeys(found))


def one_holder(
    snapshot: KnowledgeSnapshot,
    ids: Sequence[str],
    refs: Iterable[tuple[str, str, str]],
    question: str,
    probe: Probe | None,
    spec: QuerySpec | None = None,
) -> tuple[str, str, str] | None:
    """The one member holding a value the question names, every other member known not
    to: (member, column, value); None when no named value tells them apart so."""
    for column, value in candidates(snapshot, ids, refs, question, spec):
        held = {i: holds(snapshot, i, column, value, probe) for i in ids}
        if None in held.values():
            continue
        yes = [i for i, h in held.items() if h]
        if len(yes) == 1:
            return yes[0], column, value
    return None


def probing(snapshot: KnowledgeSnapshot, run_sql: Callable[..., Any] | None) -> Probe | None:
    """A probe running one bounded query a table, each asked once (`run_sql(table, sql)`,
    the answer's own runner): None without one."""
    if run_sql is None:
        return None
    from core.query.row_policy import certified_sql
    from core.query.scan_estimate import upper_bound

    seen: dict[tuple[str, str, str], bool | None] = {}

    def probe(table_id: str, column: str, value: str) -> bool | None:
        key = (table_id, column, value)
        if key in seen:
            return seen[key]
        table = snapshot.table(table_id)
        quoted = value.replace("'", "''")
        sql = (
            f'SELECT 1 AS "held" FROM "{table.database}"."{table.name}" '
            f"WHERE CAST(\"{column}\" AS VARCHAR) = '{quoted}' LIMIT 1"
        )
        bound = upper_bound(snapshot, sql)
        if bound is None or bound > PROBE_BYTES:
            seen[key] = None
            return None
        try:
            found = run_sql(table_id, certified_sql(snapshot, sql, table_id))
            seen[key] = bool(found.rows)
        except Exception:
            seen[key] = None
        return seen[key]

    return probe
