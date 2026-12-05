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

import contextvars
import json
import re
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from typing import Any

from core.analysis.profile import SAMPLE_ROWS, ident, literal
from core.knowledge.json_columns import read_expr
from core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from core.query.spec import QuerySpec, column_leaves
from core.sqltree import render

# What one probe may read at most, by its bound before it runs.
PROBE_BYTES = 1024**3
# A literal a question quotes or writes as an identifier (letters with digits, dashes).
_MARKS = "'\"“”\u2018\u2019「」『』"
_QUOTED = re.compile(rf"[{_MARKS}]([^{_MARKS}\n]{{2,80}})[{_MARKS}]")
# A particle written right after it ("up-0001로") ends it: only Latin letters, digits and
# joints continue one.
_ID_LIKE = re.compile(
    r"(?<![A-Za-z0-9_-])([A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)+|[0-9a-f]{8,})(?![A-Za-z0-9_-])"
)

# (table, column, value) -> held (True / False), or None: not known (not measured).
Probe = Callable[[str, str, str], bool | None]
# Probes run at once for one decision, at most.
PROBES_AT_ONCE = 4
# How long a measured answer (held or not) stands for later questions on the same
# knowledge: rows arrive, so not for ever.
PROBE_TTL_SECONDS = 600
_measured: dict[tuple[Any, ...], tuple[float, bool]] = {}
_measured_lock = threading.Lock()


def literals(question: str) -> list[str]:
    """The values a question writes as such: quoted, or shaped as an identifier."""
    found = [m.group(1).strip() for m in _QUOTED.finditer(question)]
    found += [
        m.group(1) for m in _ID_LIKE.finditer(question) if any(c.isdigit() for c in m.group(1))
    ]
    return list(dict.fromkeys(v for v in found if v))


def quoted(question: str) -> list[str]:
    """The values a question writes in quotes ("'Kiosk-Plan' 프로파일")."""
    return list(dict.fromkeys(v for m in _QUOTED.finditer(question) if (v := m.group(1).strip())))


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
    measured (`probe`); None when neither tells, or the table has no such column (not
    measured, never "not held")."""
    table = snapshot.table(table_id)
    if _column(table, column) is None:
        return None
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


def _identity(snapshot: KnowledgeSnapshot) -> str:
    """A digest of what the knowledge holds that a probe's answer depends on: each table's
    columns with their row markings, its data as read, its rules (another candidate of
    the same version, another view, is another digest)."""
    import hashlib

    from core.knowledge.sql import with_row_rules

    ruled = with_row_rules(snapshot)
    body = [
        (
            t.id,
            t.database,
            t.name,
            t.source_id,
            str(t.newest_date),
            json.dumps(t.latest_partition, sort_keys=True, default=str),
            [(c.name, c.type, c.excludes_rows_when, c.exclusion_scope) for c in t.columns],
        )
        for t in snapshot.tables
    ]
    rules = repr(getattr(ruled, "_row_rules", None))
    return hashlib.sha256(json.dumps([body, rules], default=str).encode()).hexdigest()


def forget_measured() -> None:
    """Every measured answer kept across questions forgotten (a test's knowledge is
    built anew with the same project and version)."""
    with _measured_lock:
        _measured.clear()


def probing(snapshot: KnowledgeSnapshot, run_sql: Callable[..., Any] | None) -> Probe | None:
    """A probe running one bounded query a table, each asked once (`run_sql(table, sql)`,
    the answer's own runner): None without one."""
    if run_sql is None:
        return None
    from core.query.row_policy import protect_row_policies
    from core.query.scan_estimate import upper_bound

    seen: dict[tuple[str, str, str], bool | None] = {}
    # Kept across questions only for the whole data (a person's narrowed view keeps
    # nothing for anyone), keyed by all that can change the answer: this knowledge as it
    # is (its project, version and a digest of what it holds: a candidate of the same
    # version with other row rules is another), the SQL sent (the row rules it carries),
    # the table's data as read (a pin) and the value.
    shared_ok = not snapshot._scoped
    known_as: list[tuple[Any, ...]] = []  # made on the first probe, once

    def identity() -> tuple[Any, ...]:
        if not known_as:
            known_as.append((snapshot.project_id, snapshot.version, _identity(snapshot)))
        return known_as[0]

    def probe(table_id: str, column: str, value: str) -> bool | None:
        key = (table_id, column, value)
        if key in seen:
            return seen[key]
        table = snapshot.table(table_id)
        # A JSON column's field is read from that column (knowledge/json_columns.py).
        read = render(read_expr(table, column, None))
        sql = (
            f'SELECT 1 AS "held" FROM {ident(table.database)}.{ident(table.name)} '
            f"WHERE CAST({read} AS VARCHAR) = {literal(value)} LIMIT 1"
        )
        try:
            # Read through the approved row rules as any answer's SQL is (an excluded row
            # never decides a pick): the runner checks them again, no proof given.
            sql = protect_row_policies(snapshot, sql)
        except Exception:
            seen[key] = None
            return None
        shared = (
            *(identity() if shared_ok else ()),
            str(table.newest_date),
            json.dumps(table.latest_partition, sort_keys=True, default=str),
            sql,
            *key,
        )
        if shared_ok:
            with _measured_lock:
                kept = _measured.get(shared)
            if kept is not None and time.monotonic() - kept[0] < PROBE_TTL_SECONDS:
                seen[key] = kept[1]
                return kept[1]
        bound = upper_bound(snapshot, sql)
        if bound is None or bound > PROBE_BYTES:
            seen[key] = None
            return None
        try:
            found = run_sql(table_id, sql)
            seen[key] = bool(found.rows)
            if shared_ok:
                with _measured_lock:
                    _measured[shared] = (time.monotonic(), seen[key])
        except Exception:
            seen[key] = None
        return seen[key]

    return probe


def options_holding(
    snapshot: KnowledgeSnapshot,
    options: dict[str, list[str]],
    source: str,
    column: str,
    value: str,
    probe: Probe | None,
    *,
    enough: int = 2,
    strict: bool = True,
    where: dict[str, tuple[str, str]] | None = None,
) -> dict[str, bool | None] | None:
    """Which options (label -> its tables) hold `value` on their own column for
    `source`'s `column` (counterpart), any member of a table's family holding it for the
    table: True, False, or None (not told). Lazily: what the knowledge holds whole first,
    then the probes the rest needs, PROBES_AT_ONCE at a time; stopped (None returned)
    as soon as the value cannot decide (an option not told, or `enough` options hold
    it). Not `strict`: every option's answer, an option not told among them (None), and
    nothing stops it before each is known. `where`, when given, gets each holding
    option's (table, column) that holds it."""
    from core.query.alike_tables import table_families
    from core.query.service_choice import counterpart

    members = {t.id: [m.id for m in f] for f in table_families(snapshot.tables) for t in f}
    # Each option's (member, its column), mapped; a member with none: the option not told
    # unless another of its members holds it.
    pending: dict[str, list[tuple[str, str]]] = {}
    held: dict[str, bool | None] = {}
    unmapped: set[str] = set()
    for label, tables in options.items():
        pairs = []
        # A table's family members are its own, but for those another option names (the
        # options are the regions themselves then).
        others = {t for o, ts in options.items() if o != label for t in ts}
        for t in tables:
            for m in [x for x in members.get(t, [t]) if x == t or x not in others]:
                mapped = counterpart(snapshot, source, column, m)
                if mapped is None:
                    unmapped.add(label)
                else:
                    pairs.append((m, mapped))
        known = [holds(snapshot, m, c, value, None) for m, c in pairs]
        if True in known:
            held[label] = True
            if where is not None:
                where[label] = pairs[known.index(True)]
            continue
        pending[label] = [(m, c) for (m, c), k in zip(pairs, known, strict=True) if k is None]
        if not pending[label]:
            held[label] = None if label in unmapped else False
        elif label in unmapped and strict:
            held[label] = None

    def settled() -> bool:
        return strict and (None in held.values() or sum(h is True for h in held.values()) >= enough)

    if settled():
        return None
    todo = [
        (label, m, c) for label, pairs in pending.items() if label not in held for m, c in pairs
    ]
    if todo and probe is None:
        if strict:
            return None
        held |= {label: None for label, _, _ in todo}
        return held
    waiting = {label for label, _, _ in todo}
    left = {label: sum(1 for x in todo if x[0] == label) for label in waiting}
    told = {label: label not in unmapped for label in waiting}
    # Not a `with` block: leaving one waits for every probe still running, and once the
    # value cannot decide none of them is needed (review S, C). Those running finish on
    # their own threads; none queued starts.
    pool = ThreadPoolExecutor(max_workers=PROBES_AT_ONCE)
    running: dict = {}
    try:
        # Each probe in the asking thread's context (its execution policy, its person).
        running = {
            pool.submit(contextvars.copy_context().run, probe, m, c, value): (label, m, c)  # type: ignore[misc]
            for label, m, c in todo
        }
        while running:
            done, _ = wait(running, return_when=FIRST_COMPLETED)
            for future in done:
                label, m, c = running.pop(future)
                if label in held:
                    continue
                answer = future.result()
                left[label] -= 1
                if answer is True:
                    held[label] = True
                    if where is not None:
                        where[label] = (m, c)
                elif answer is None:
                    told[label] = False
                    if strict:
                        held[label] = None
                if label not in held and left[label] == 0:
                    held[label] = False if told[label] else None
            if settled():
                return None
    finally:
        pool.shutdown(wait=not running, cancel_futures=True)
    return held


def resolved_by_value(
    snapshot: KnowledgeSnapshot,
    question: str,
    spec: QuerySpec,
    probe: Probe | None,
) -> str | None:
    """For a model's own question back choosing among tables (its options refer to
    tables only: regions, services), what a value the question names settles: the
    options holding it, every other one measured not to (known whole or `probe`), said
    to the model as the scope to answer in; None when no value tells them apart so.

    A value is one the question quotes or writes as an id, or the value of a default
    filter the question keeps; looked for on the column the spec's condition compares it
    with, else on the default's own, each table on its own column for it (counterpart).
    An option holds it when any of its tables or their family's members does."""
    from core.query.alike_tables import table_families
    from core.query.default_filter import kept_defaults

    asking = spec.clarify
    if asking is None or asking.kind != "choice" or len(asking.options) < 2:
        return None
    refs = [ref for option in asking.options for ref in option.refers]
    # Each option's tables (a column or values it names besides are the model's reading
    # of it: its values more literals, its table the one measured).
    if not refs or any(not ref.table for ref in refs):
        return None
    tables = {t.id for t in snapshot.tables}
    if any(ref.table not in tables for ref in refs):
        return None
    said = set(literals(question)) | {v for ref in refs for v in ref.values if v.strip()}
    wanted = [
        (c.table, c.column, v)
        for c in column_leaves([*spec.filters, *(f for m in spec.measures for f in m.filters)])
        if c.op in ("=", "in")
        for v in (c.value if isinstance(c.value, list) else [c.value])
        if v in said and c.table in tables
    ]
    members = {t.id: [m.id for m in f] for f in table_families(snapshot.tables) for t in f}
    # A literal with no condition: the column of an option's table whose values the
    # knowledge lists it among (the sample's), measured on each table's own then.
    folded = {v.casefold(): v for v in said}
    wanted += [
        (m, c.name, folded[v.casefold()])
        for ref in refs
        for m in members.get(ref.table or "", [ref.table or ""])
        for c in snapshot.table(m).columns
        for v in c.values
        if v.casefold() in folded
    ]
    # A default filter's value (the asker's customer) tells apart a family's members (a
    # region's copy holds it, the other not), never services: every service holds it.
    family = {m for ref in refs for m in members.get(ref.table or "", [])}
    if (
        family
        and all(ref.table in family for ref in refs)
        and len({frozenset(members[ref.table or ""]) for ref in refs}) == 1
    ):
        wanted += [
            (r.table, r.column, v)
            for _, r in kept_defaults(snapshot, question)
            if r.table and r.column
            for v in r.values
        ]
    options = {o.label: [r.table for r in o.refers if r.table] for o in asking.options}
    # Two options holding it decide nothing among two; among more, the ones holding it.
    enough = 2 if len(options) == 2 else len(options)

    for source, column, value in dict.fromkeys(wanted):
        held = options_holding(snapshot, options, source, column, value, probe, enough=enough)
        if held is None:
            continue
        yes = [label for label, h in held.items() if h]
        if not yes or len(yes) == len(held):
            continue
        scope = {
            "value": value,
            "held_by": [
                {"option": o.label, "tables": [r.table for r in o.refers]}
                for o in asking.options
                if o.label in yes
            ],
            "not_held_by": [label for label in held if label not in yes],
        }
        how = (
            "Answer from those tables."
            if len(yes) == 1
            else "Answer each of them apart, labelled, never summed."
        )
        return (
            "The server measured which of your options hold the value the question names; "
            "do not ask this choice again. Keep the original filters. "
            + how
            + " Measured: "
            + json.dumps(scope, ensure_ascii=False)
        )
    return None
