"""How much of a default filter's scope each join out of its table meets (JoinKnowledge.
scope_coverage).

A join's coverage is measured over all the child's rows: 81 of 104 profiles finding
their tenant reads as a sound join, though the one customer a project's people ask as
(its default filter, query/default_filter.py) may own none of the 81. Every question of
theirs then counts nothing along it while another path would have counted their rows.
Measured at publish on the knowledge as published (a default filter is a person's term,
which only the published knowledge holds): for each default filter's table, column and
values, each join from that table, the share of the table's rows of those values (its
newest partition, when it is partitioned) whose key finds a parent row (under the
join's parent conditions). One query per join, within what the publish's budget has
left (read_budget.py); a join not measured keeps no figure for the scope, and is planned
as before. The plan skips a chain through a join of 0 for the question's applied
default when another chain reaches the table, and refuses the question as the data's
(data.join_unmet_scope) when none does (query/plan/resolve_tables.join_path).
"""

import hashlib
import math
from collections.abc import Callable

from pydantic import BaseModel
from sqlglot import exp

from core.analysis.athena import QueryFailed, QueryResult
from core.knowledge.model import JoinKnowledge, KnowledgeSnapshot, TableKnowledge, TermRef
from core.knowledge.read_budget import ReadBudget
from core.knowledge.sql import newest_partition

# Why a join's coverage was not measured when the publish's time for its measurements was
# spent (application/analysis/publish_measures.py).
TIME_SPENT = "scope_coverage.over_time"


def scope_key(ref: TermRef) -> str:
    """A default filter's scope as joins key its coverage: table.column=values."""
    return f"{ref.table}.{ref.column}=" + ",".join(sorted(ref.values))


def _id(name: str) -> str:
    return exp.to_identifier(name, quoted=True).sql("trino")


def _text(value: str) -> str:
    return exp.Literal.string(value).sql("trino")


def _source(table: TableKnowledge) -> str:
    return f"{_id(table.database)}.{_id(table.name)}"


def coverage_query(snapshot: KnowledgeSnapshot, join: JoinKnowledge, ref: TermRef) -> str:
    """The scope's child rows and, of them, those whose key finds a parent row."""
    child, parent = snapshot.table(join.child_table), snapshot.table(join.parent_table)
    values = ", ".join(_text(v) for v in sorted(ref.values))
    where = [f"CAST({_id(ref.column or '')} AS VARCHAR) IN ({values})"]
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


def coverage_key(snapshot: KnowledgeSnapshot, join: JoinKnowledge, scope: str) -> str:
    """A join's coverage under a scope as what is measured of it is kept (`done`): the
    join, the scope, and what the join and its tables are."""
    digest = hashlib.sha256()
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
) -> tuple[KnowledgeSnapshot, list[ScopeCoverageRead]]:
    """Each join out of a default filter's table with its coverage under that scope
    (module docstring); `done` holds what an earlier try or round of this publish
    measured, by coverage_key, so a retried or resumed publish asks nothing again.
    `time_left`: what the measurements may still take; at none, a join not yet measured
    is not (TIME_SPENT), planned as before."""
    done = {} if done is None else done
    budget = ReadBudget(budget_bytes, query_within)
    tables = {t.id: t for t in snapshot.tables}
    reads: list[ScopeCoverageRead] = []
    measured: dict[str, dict[str, float]] = {}
    for ref in defaults:
        table = tables.get(ref.table or "")
        if table is None or not ref.values or not any(c.name == ref.column for c in table.columns):
            continue
        key = scope_key(ref)
        for join in snapshot.joins:
            if join.child_table != table.id or join.parent_table not in tables:
                continue
            kept = coverage_key(snapshot, join, key)
            if kept in done:
                share, read = done[kept]
            elif time_left() <= 0:
                share, read = None, ScopeCoverageRead(join=join.id, scope=key, outcome=TIME_SPENT)
            else:
                share, read = done[kept] = _measured(snapshot, join, ref, key, budget)
            reads.append(read)
            if share is not None:
                measured.setdefault(join.id, {})[key] = share
    joins = [
        j.model_copy(update={"scope_coverage": measured[j.id]}) if j.id in measured else j
        for j in snapshot.joins
    ]
    return snapshot.model_copy(update={"joins": joins}), reads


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
        return None, read.model_copy(update={"outcome": "scope_coverage.empty"})
    return round(found / rows, 4), read
