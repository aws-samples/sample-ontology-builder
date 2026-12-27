"""How much of a default filter's scope each join out of or into its table meets
(JoinKnowledge.scope_coverage).

A join's coverage is measured over all the child's rows: 81 of 104 profiles finding
their tenant reads as a sound join, though the one customer a project's people ask as
(its default filter, query/default_filter.py) may own none of the 81. Every question of
theirs then counts nothing along it while another path would have counted their rows.
Measured at publish on the knowledge as published (a default filter is a person's term,
which only the published knowledge holds): for each default filter's table, column and
values, each join from that table, the share of the table's rows of those values (its
newest partition, when it is partitioned) whose key finds a parent row (under the join's
parent conditions). A default filter's table may be a join's parent too (profiles ->
tenants, the customer held on tenants): then, for each join into it, the share of the
scope's parent rows (under the join's parent conditions) whose key some child row holds
(the child's newest partition). Either way 0 means a question counted along the join
under that scope counts nothing. One query per join and side, within what the publish's
budget has left (read_budget.py); a join not measured keeps no figure for the scope, and
is planned as before. The plan skips a chain through a join of 0 for the question's
applied default when another chain reaches the table, and refuses the question as the
data's (data.join_unmet_scope) when none does (query/plan/resolve_tables.join_path).
"""

import hashlib
import math
from collections.abc import Callable

from pydantic import BaseModel
from sqlglot import exp

from core.analysis.athena import QueryFailed, QueryResult
from core.knowledge.identifiers import column_parts
from core.knowledge.model import JoinKnowledge, KnowledgeSnapshot, TableKnowledge, TermRef
from core.knowledge.read_budget import ReadBudget
from core.knowledge.sql import newest_partition
from core.query.join_contract import measured_coverage

# Why a join's coverage was not measured when the publish's time for its measurements was
# spent (application/analysis/publish_measures.py).
TIME_SPENT = "scope_coverage.over_time"
# The scope held no row of the table's newest data: measured, no figure.
EMPTY = "scope_coverage.empty"
# What a read not measured this publish says when the figure published before is kept.
CARRIED = "carried: the figure published before, the join and its data unchanged"


def scope_key(ref: TermRef) -> str:
    """A default filter's scope as joins key its coverage: table.column=values."""
    return f"{ref.table}.{ref.column}=" + ",".join(sorted(ref.values))


def scoped_by(key: str) -> tuple[str, str]:
    """The table and the column a scope_key is of."""
    return column_parts(key.partition("=")[0])


def _id(name: str) -> str:
    return exp.to_identifier(name, quoted=True).sql("trino")


def _text(value: str) -> str:
    return exp.Literal.string(value).sql("trino")


def _source(table: TableKnowledge) -> str:
    return f"{_id(table.database)}.{_id(table.name)}"


def coverage_query(snapshot: KnowledgeSnapshot, join: JoinKnowledge, ref: TermRef) -> str:
    """The scope's rows and, of them, those the join meets: of a scope on the child, its
    rows whose key finds a parent row; of a scope on the parent, its rows (under the
    join's parent conditions) whose key some child row holds."""
    if ref.table == join.parent_table and ref.table != join.child_table:
        return _parent_query(snapshot, join, ref)
    child, parent = snapshot.table(join.child_table), snapshot.table(join.parent_table)
    where = [_held(ref)]
    where += [c.sql("trino") for c in newest_partition(child)]
    # Compared as text, whatever each side's type: a key the scope's rows hold is found or
    # not, the plan's typed comparison aside.
    keys = ", ".join(
        f"CAST({_id(c)} AS VARCHAR) AS {_id(f'k{i}')}" for i, (c, _) in enumerate(join.pairs)
    )
    parent_keys = ", ".join(
        f"CAST({_id(p)} AS VARCHAR) AS {_id(f'k{i}')}" for i, (_, p) in enumerate(join.pairs)
    )
    parent_where = [f"CAST({_id(c)} AS VARCHAR) = {_text(v)}" for c, v in join.parent_conditions]
    parent_where += [c.sql("trino") for c in newest_partition(parent)]
    on = " AND ".join(f"c.{_id(f'k{i}')} = p.{_id(f'k{i}')}" for i in range(len(join.pairs)))
    found = f"p.{_id('k0')} IS NOT NULL"
    return (
        f"WITH c AS (SELECT {keys} FROM {_source(child)} WHERE {' AND '.join(where)}), "
        f"p AS (SELECT DISTINCT {parent_keys} FROM {_source(parent)}"
        + (f" WHERE {' AND '.join(parent_where)}" if parent_where else "")
        + f") SELECT count(*), count_if({found}) FROM c LEFT JOIN p ON {on}"
    )


def _held(ref: TermRef) -> str:
    values = ", ".join(_text(v) for v in sorted(ref.values))
    return f"CAST({_id(ref.column or '')} AS VARCHAR) IN ({values})"


def _parent_query(snapshot: KnowledgeSnapshot, join: JoinKnowledge, ref: TermRef) -> str:
    """The scope's parent rows and, of them, those whose key a child row holds."""
    child, parent = snapshot.table(join.child_table), snapshot.table(join.parent_table)
    parent_keys = ", ".join(
        f"CAST({_id(p)} AS VARCHAR) AS {_id(f'k{i}')}" for i, (_, p) in enumerate(join.pairs)
    )
    child_keys = ", ".join(
        f"CAST({_id(c)} AS VARCHAR) AS {_id(f'k{i}')}" for i, (c, _) in enumerate(join.pairs)
    )
    where = [_held(ref)]
    where += [f"CAST({_id(c)} AS VARCHAR) = {_text(v)}" for c, v in join.parent_conditions]
    where += [c.sql("trino") for c in newest_partition(parent)]
    child_where = [c.sql("trino") for c in newest_partition(child)]
    on = " AND ".join(f"p.{_id(f'k{i}')} = c.{_id(f'k{i}')}" for i in range(len(join.pairs)))
    return (
        f"WITH p AS (SELECT {parent_keys} FROM {_source(parent)} WHERE {' AND '.join(where)}), "
        f"c AS (SELECT DISTINCT {child_keys} FROM {_source(child)}"
        + (f" WHERE {' AND '.join(child_where)}" if child_where else "")
        + f") SELECT count(*), count_if(c.{_id('k0')} IS NOT NULL) FROM p LEFT JOIN c ON {on}"
    )


def coverage_key(snapshot: KnowledgeSnapshot, join: JoinKnowledge, scope: str) -> str:
    """A join's coverage under a scope as what is measured of it is kept (`done`): the
    join, the scope, and what the join and its tables are."""
    # An older in-progress publish cached shares rounded to zero or one.
    digest = hashlib.sha256(b"scope-coverage-exact-endpoints-v2")
    for part in (join, snapshot.table(join.child_table), snapshot.table(join.parent_table)):
        digest.update(part.model_dump_json().encode())
    return f"{join.id}|{scope}|{digest.hexdigest()[:16]}"


class ScopeCoverageRead(BaseModel):
    """One join's coverage under one scope: what it scanned and how it ended."""

    join: str
    scope: str
    scanned_bytes: int | None = None
    # measured | scope_coverage.over_budget | .over_time | .failed | .empty
    outcome: str = "measured"
    reason: str = ""


def measure_scope_coverage(
    snapshot: KnowledgeSnapshot,
    defaults: list[TermRef],
    query_within: Callable[[int], Callable[[str], QueryResult]],
    budget_bytes: int,
    done: dict[str, tuple[float | None, ScopeCoverageRead]] | None = None,
    time_left: Callable[[], float] = lambda: math.inf,
    previous: KnowledgeSnapshot | None = None,
) -> tuple[KnowledgeSnapshot, list[ScopeCoverageRead]]:
    """Each join out of a default filter's table, then each join into it, with its coverage
    under that scope (module docstring): the joins out first, so a publish short of
    time keeps those it measured before; `done` holds what an earlier try or round
    of this publish measured, by coverage_key, so a retried or resumed publish asks
    nothing again. `time_left`: what the measurements may still take; at none, a
    join not yet measured is not (TIME_SPENT), planned as before. `previous`: the
    knowledge published before; a join not measured this time (past the budget or the
    time, or failed) that is the join it was keeps the figure it had (CARRIED)."""
    done = {} if done is None else done
    # One budget for every round of the publish: what the rounds before billed is spent.
    budget = ReadBudget(
        budget_bytes - sum(r.scanned_bytes or 0 for _, r in done.values()), query_within
    )
    before = {j.id: j for j in previous.joins} if previous is not None else {}
    tables = {t.id: t for t in snapshot.tables}
    reads: list[ScopeCoverageRead] = []
    measured: dict[str, dict[str, float]] = {}
    held = [
        ref
        for ref in defaults
        if (table := tables.get(ref.table or "")) is not None
        and ref.values
        and any(c.name == ref.column for c in table.columns)
    ]
    sides = [(ref, j) for ref in held for j in snapshot.joins if j.child_table == ref.table]
    sides += [
        (ref, j)
        for ref in held
        for j in snapshot.joins
        if j.parent_table == ref.table and j.child_table != ref.table
    ]
    for ref, join in sides:
        if join.child_table not in tables or join.parent_table not in tables:
            continue
        key = scope_key(ref)
        kept = coverage_key(snapshot, join, key)
        if kept in done:
            share, read = done[kept]
        elif time_left() <= 0:
            share, read = None, ScopeCoverageRead(join=join.id, scope=key, outcome=TIME_SPENT)
        else:
            share, read = done[kept] = _measured(snapshot, join, ref, key, budget)
        old = before.get(join.id)
        if (
            share is None
            and read.outcome != EMPTY
            and old is not None
            and key in old.scope_coverage
            and previous is not None
            and _same_basis(previous, old, snapshot, join, ref)
        ):
            share, read = old.scope_coverage[key], read.model_copy(update={"reason": CARRIED})
        reads.append(read)
        if share is not None:
            measured.setdefault(join.id, {})[key] = share
    joins = [
        j.model_copy(update={"scope_coverage": measured[j.id]}) if j.id in measured else j
        for j in snapshot.joins
    ]
    return snapshot.model_copy(update={"joins": joins}), reads


def _same_basis(
    previous: KnowledgeSnapshot,
    old: JoinKnowledge,
    snapshot: KnowledgeSnapshot,
    join: JoinKnowledge,
    ref: TermRef,
) -> bool:
    """Whether the figure published before is of the data this publish would measure: the
    same join, its tables of the same source, and the same read of them (coverage_query:
    their names, the newest partitions it counts, the scope's values). A figure of an
    older partition, or of another source's table, says nothing of the data now: a 0 kept
    so would refuse questions the current rows answer (data.join_unmet_scope)."""
    if not _same_join(old, join):
        return False
    try:
        tables = [
            (previous.table(t), snapshot.table(t)) for t in (join.child_table, join.parent_table)
        ]
        if any(was.source_id != now.source_id for was, now in tables):
            return False
        return coverage_query(previous, old, ref) == coverage_query(snapshot, join, ref)
    except StopIteration:  # a table the knowledge before did not hold
        return False


def _same_join(old: JoinKnowledge, new: JoinKnowledge) -> bool:
    """Whether two joins are one: the tables and the columns they join on, and the
    parent's conditions (what is measured of a join each analysis, its coverage, is not
    what it is)."""
    fields = {"id", "child_table", "parent_table", "pairs", "parent_conditions"}
    return old.model_dump(include=fields) == new.model_dump(include=fields)


def _measured(
    snapshot: KnowledgeSnapshot, join: JoinKnowledge, ref: TermRef, key: str, budget: ReadBudget
) -> tuple[float | None, ScopeCoverageRead]:
    read = ScopeCoverageRead(join=join.id, scope=key)
    if budget.spent:
        return None, read.model_copy(update={"outcome": "scope_coverage.over_budget"})
    try:
        result = budget.run(coverage_query(snapshot, join, ref))
    except QueryFailed as error:
        return None, read.model_copy(
            update={
                "scanned_bytes": error.scanned_bytes or None,
                "outcome": "scope_coverage.failed",
                "reason": str(error)[:300],
            }
        )
    read = read.model_copy(update={"scanned_bytes": result.scanned_bytes})
    rows, found = (int(v or 0) for v in result.rows[0]) if result.rows else (0, 0)
    if rows == 0:
        # The scope holds no row of the table's newest data: nothing measured of the join.
        return None, read.model_copy(update={"outcome": EMPTY})
    return measured_coverage(found, rows), read
