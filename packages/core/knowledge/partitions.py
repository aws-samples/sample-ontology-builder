"""Whether a family's members are disjoint parts of one population, measured from the data,
and a person's confirmation of it.

A family (labels.table_families: tables alike in structure) is of two kinds the structure
cannot tell apart. Its members may be different scopes that share people (a user table
per game of one template: a player of two games is in both), and then a question naming
none is asked which (query/alike_tables.family_choice). Or they may be one population cut
in parts (region copies holding different customers, a table a year, one a tenant), and
then a question naming none means all of them: their rows together (definition table
family.combined). What tells them apart is in the data: the members' identity keys
overlap, or they do not.

Measured per family in one query that reads each member once (its newest dated partition
whole, or the table): the distinct identity keys each member holds and how many of them
two or more members hold (COUNT of the intersection). The identity key is the members'
key without its dated partition, one column the same in every member, read as who each
row is (row_identity.person_key) where a member knows another identifier for it. A read
starts only when its upper bound (scan_estimate.upper_bound) fits what the budget has
left; unknown or past it, the family stays unmeasured, said.

No overlap among enough keys is a proposal for a person, never a rule: nothing combines
the members until a person confirms it (edit.FamilyPartitioned), and any overlap
proposes nothing. Enough is ENOUGH keys in every member: none of n shared bounds the
share of keys two members would share below 3/n at 95% (the rule of three), so 30 keys
each hold it under 10%; fewer say too little either way.
"""

import os
from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel
from sqlglot import exp

from core.analysis.athena import QueryFailed, QueryResult
from core.knowledge.labels import table_families
from core.knowledge.model import FamilyPartition, KnowledgeSnapshot, TableKnowledge
from core.knowledge.read_budget import ReadBudget
from core.knowledge.row_identity import person_key, row_identity_of
from core.query.scan_estimate import upper_bound
from core.sources.json_files import SYSTEM

ENOUGH = 30

# Reader first: a change set holding a family.partitioned change is read only by a release
# that knows the kind (the one before reads none of the project's change sets with one
# among them: scripts/rollback_check.py). Such a change set is written only once the
# release a rollback goes to reads it, said by this setting; the snapshot's own field is
# read by any release (kept as it was).
WRITES = "KNORIA_FAMILY_PARTITIONS"


def writes_enabled() -> bool:
    return os.environ.get(WRITES) == "1"


def _id(name: str) -> str:
    return exp.to_identifier(name, quoted=True).sql(dialect="trino")


def _text(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def shape(table: TableKnowledge) -> tuple[object, ...]:
    """What a member's rows are, as read combined with the others': its role, its dated
    partitions, its columns (name, type) and how each is read (a partition key, the rows
    its value leaves out, its no-value marker), and who its rows are (row identities).
    Members of one shape are one table's rows in parts; any difference is a guess."""
    columns = sorted(
        (
            c.name.lower(),
            c.type.lower(),
            c.partition_key,
            c.excludes_rows_when,
            c.exclusion_scope,
            c.no_value_marker,
        )
        for c in table.columns
    )
    identities = sorted((i.column, i.marker, i.instead) for i in table.row_identities)
    return (table.role, tuple(table.temporal_partition_keys), tuple(columns), tuple(identities))


def identity_key(family: list[TableKnowledge]) -> str | None:
    """The column the members are measured by: a member's verified single key without its
    dated partition (guid of guid and day) that every member has. One the most members are
    keyed by first (members of one shape hold the same columns; an export may key one copy
    by another of them). None when a member is keyed by none or by several columns, or the
    only key is a column the import wrote (a flattened row's own record id is unique by
    making: no two members can share one, so it says nothing of who their rows are)."""
    chosen: list[str] = []
    for table in family:
        dated = set(table.temporal_partition_keys)
        kept = [k for k in table.key_columns if k not in dated]
        if len(kept) != 1 or not table.key_verified or kept[0].lower() in SYSTEM:
            return None
        chosen.append(kept[0])
    held = [{c.name for c in t.columns} for t in family]
    common = [k for k in dict.fromkeys(chosen) if all(k in names for names in held)]
    if not common:
        return None
    return max(common, key=chosen.count)


def _member_keys(i: int, table: TableKnowledge, key: str) -> str:
    """The distinct identity keys of one member: who each row is, on its newest partition."""
    column = exp.column(key, quoted=True)
    identity = row_identity_of(table, key)
    who = column
    if identity is not None:
        typed = next((c.type.lower() for c in table.columns if c.name == key), "varchar")
        text = typed.startswith(("varchar", "string", "char"))
        who = person_key(identity, column, exp.column(identity.instead, quoted=True), text=text)
    kept = [f"{_id(key)} IS NOT NULL"]
    kept += [f"{_id(k)} = {_text(v)}" for k, v in sorted(table.latest_partition.items())]
    return (
        f"SELECT DISTINCT {i} AS {_id('member')}, "
        f"CAST({who.sql(dialect='trino')} AS VARCHAR) AS {_id('entity')} "
        f"FROM {_id(table.database)}.{_id(table.name)} WHERE {' AND '.join(kept)}"
    )


def overlap_query(family: list[TableKnowledge]) -> str | None:
    """One query, each member read once: the distinct identity keys of all members together
    (entities), those two or more members hold (shared: the count of the intersection),
    and each member's (held_0, held_1 ... in the family's order). None: no identity key,
    the members in two sources (no one query reads both), or a dated member with no newest
    partition known (it would be read whole)."""
    key = identity_key(family)
    if key is None or len({t.source_id for t in family}) != 1:
        return None
    if any(t.temporal_partition_keys and not t.latest_partition for t in family):
        return None
    keys = " UNION ALL ".join(_member_keys(i, t, key) for i, t in enumerate(family))
    within = ", ".join(
        f"max(IF({_id('member')} = {i}, 1, 0)) AS {_id(f'in_{i}')}" for i in range(len(family))
    )
    held = ", ".join(f"sum({_id(f'in_{i}')}) AS {_id(f'held_{i}')}" for i in range(len(family)))
    return (
        f"WITH k AS ({keys}) "
        f"SELECT count(*) AS {_id('entities')}, count_if({_id('n')} > 1) AS {_id('shared')}, "
        f"{held} FROM (SELECT {_id('entity')}, count(*) AS {_id('n')}, {within} "
        f"FROM k GROUP BY {_id('entity')})"
    )


def read_overlap(result: QueryResult, family: list[TableKnowledge], run: str) -> FamilyPartition:
    """The measurement a result says: each member's keys and how many are shared."""
    at = {name: i for i, name in enumerate(result.columns)}
    [row] = result.rows
    key = identity_key(family)
    assert key is not None
    return FamilyPartition(
        members=[t.id for t in family],
        key=key,
        held={t.id: int(row[at[f"held_{i}"]] or 0) for i, t in enumerate(family)},
        shared=int(row[at["shared"]] or 0),
        run=run,
    )


def disjoint(measured: FamilyPartition) -> bool:
    """No key shared, among enough keys in every member to say so."""
    return (
        measured.shared == 0
        and len(measured.held) == len(measured.members) >= 2
        and (
            _whole_disjoint(measured)
            if measured.whole
            else all(measured.held.get(m, 0) >= ENOUGH for m in measured.members)
        )
    )


def _whole_disjoint(measured: FamilyPartition) -> bool:
    proof = measured.whole
    return bool(
        proof.get("scope") == "whole"
        and proof.get("schema")
        and proof.get("source_revisions")
        and sum(measured.held.values()) > 0
        and set(proof.get("rows", {})) == set(measured.members)
        and set(proof.get("nulls", {})) == set(measured.members)
        and all(
            proof["rows"][id] == measured.held.get(id)
            and proof["rows"][id] == proof.get("expected_rows", {}).get(id)
            and 0 <= measured.held.get(id, -1) <= 1000
            and proof["nulls"][id] == 0
            for id in measured.members
        )
    )


def family_of(snapshot: KnowledgeSnapshot, members: list[str]) -> list[TableKnowledge] | None:
    """The family of the snapshot whose members are exactly `members`, in its order."""
    wanted = sorted(members)
    for family in table_families(snapshot.tables):
        if sorted(t.id for t in family) == wanted:
            return family
    return None


def confirmed(snapshot: KnowledgeSnapshot) -> dict[str, tuple[str, ...]]:
    """Member -> its family's members, for each family a person confirmed partitioned that
    is still that family: one a re-analysis grew or shrank (a member added, one gone, or
    one the person may not see), is not the one confirmed, and is asked about as before."""
    found: dict[str, tuple[str, ...]] = {}
    for kept in snapshot.partitioned_families:
        family = family_of(snapshot, kept.members)
        if family is not None:
            ids = tuple(t.id for t in family)
            found.update({i: ids for i in ids})
    return found


def partition_problems(
    snapshot: KnowledgeSnapshot, members: list[str], measured: FamilyPartition | None
) -> list[str]:
    """Why `members` cannot be confirmed partitioned: not one family, members of different
    shapes (their rows are not one table's in parts) or sources, no measurement of them
    saying they are disjoint, or a default scope the family already has (a question naming
    none means one member then: the two cannot both hold)."""
    family = family_of(snapshot, members)
    if family is None:
        return [
            "[family.partition_not_family] 같은 구조의 테이블 묶음 하나를 빠짐없이 적어야 "
            f"합니다: {', '.join(sorted(members))}"
        ]
    problems = []
    if len({shape(t) for t in family}) != 1:
        problems.append(
            "[family.partition_columns_differ] 묶음의 테이블들은 컬럼과 그 읽는 법이 모두 "
            "같아야 합쳐 읽을 수 있습니다."
        )
    if len({t.source_id for t in family}) != 1:
        problems.append("[family.partition_sources] 묶음의 테이블들이 한 소스에 있어야 합니다.")
    if (
        measured is None
        or sorted(measured.members) != sorted(t.id for t in family)
        or not disjoint(measured)
    ):
        problems.append(
            "[family.partition_unmeasured] 테이블마다 식별 키가 충분하고(각 "
            f"{ENOUGH}개 이상) 서로 겹치지 않는다는 측정이 있어야 합니다."
        )
    if measured is not None and measured.whole:
        from core.knowledge.small_partitions import current

        if not current(snapshot, family, measured.whole.get("schema")) or any(
            t.temporal_partition_keys
            or t.latest_partition
            or measured.whole.get("rows", {}).get(t.id) != t.rows
            for t in family
        ):
            problems.append(
                "[family.partition_unmeasured] 전체 집합 측정의 자료·스키마 기준이 바뀌었습니다."
            )
    ids = {t.id for t in family}
    if any(t.default_scope and any(r.table in ids for r in t.refers) for t in snapshot.terms):
        problems.append(
            "[family.partition_default_scope] 이 묶음에는 기본 범위 용어가 있습니다. 합쳐 읽으려면 "
            "그 용어의 기본 범위를 먼저 풀어 주세요."
        )
    return problems


class PartitionRead(BaseModel):
    """One family's overlap query: its members, what it scanned, and how it ended
    (`measured`, or why the family stays unmeasured)."""

    members: list[str]
    bound_bytes: int | None = None
    scanned_bytes: int | None = None
    outcome: Literal[
        "measured",
        "partition.no_query",
        "partition.unbounded",
        "partition.over_bound",
        "partition.failed",
    ]
    reason: str = ""
    measured: FamilyPartition | None = None


def measure_partitions(
    snapshot: KnowledgeSnapshot,
    query_within: Callable[[int], Callable[[str], QueryResult]],
    budget_bytes: int,
    run: str,
) -> list[PartitionRead]:
    """Each family's overlap, one query a family, started only when its upper bound fits
    what `budget_bytes` has left (bound before read: Athena's stop is polled and a wide
    scan overshoots it), each billed off it. Proposals are the disjoint ones (disjoint);
    nothing here writes the knowledge."""
    budget = ReadBudget(budget_bytes, query_within)
    reads = []
    for family in table_families(snapshot.tables):
        members = [t.id for t in family]
        sql = overlap_query(family)
        from core.knowledge import small_partitions

        proof = small_partitions.contract(snapshot, family)
        if proof is not None and (key := identity_key(family)) is not None:
            sql = small_partitions.query(family, key)
        if sql is None:
            reads.append(PartitionRead(members=members, outcome="partition.no_query"))
            continue
        bound = upper_bound(snapshot, sql)
        read = PartitionRead(members=members, bound_bytes=bound, outcome="measured")
        if bound is None:
            reads.append(read.model_copy(update={"outcome": "partition.unbounded"}))
            continue
        if bound > budget.left:
            reads.append(read.model_copy(update={"outcome": "partition.over_bound"}))
            continue
        try:
            result = budget.run(sql)
        except QueryFailed as error:
            failed = {
                "scanned_bytes": error.scanned_bytes or None,
                "outcome": "partition.failed",
                "reason": str(error)[:300],
            }
            reads.append(read.model_copy(update=failed))
            continue
        measured = read_overlap(result, family, run)
        if proof is not None:
            at = {name: i for i, name in enumerate(result.columns)}
            row = result.rows[0]
            measured.whole = small_partitions.complete(
                proof,
                {t.id: int(row[at[f"rows_{i}"]] or 0) for i, t in enumerate(family)},
                {t.id: int(row[at[f"nulls_{i}"]] or 0) for i, t in enumerate(family)},
            )
        reads.append(
            read.model_copy(update={"scanned_bytes": result.scanned_bytes, "measured": measured})
        )
    return reads
