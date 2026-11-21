"""Which code value a family member's rows are of, measured from the data (scope values).

A family (labels.table_families: one table per game of a template) tells its members
apart by nothing a question says when it names the game by a word of its own (its name in
the users' language) while the member's name and label carry another. What ties them
is in the data: a table across the family (the payments of every game) carries a code
column (game_id) and the same entity (guid), and each code's entities are held by one
member, its game's. Measured, that member gets the code as its scope value; a term or a
condition naming the code then picks it (query/alike_tables._picked), never through words.

Measured per table across the family, in one query that reads its days once: for each
candidate code column (2 to CODE_VALUES known values, not a partition key, whatever role
the analysis gave it: what tells the members apart is measured, never read from a role),
the distinct entities of each value over the table's newest DAYS partitions, and how many
of them each member's newest partition holds. A value is the member's when the evidence says
so at 95%: the Wilson lower bound of its containment is at least CONTAINED, and above the
upper bound of the next member's by MARGIN; a value every member holds (a platform's
code) has no margin and is no one's. No count is set by hand: the fewest entities that
pass follow from the bound (about 35 held whole; 2 of 2 bounds at 0.34 and is none), and
a member holding a few of another game's entities keeps its own value. A code the table
is partitioned by is no candidate: its values are listed from its partitions, not read
from rows as containment is counted, and a family whose only code it is stays unmeasured.

More columns than the family's code pass that for some member: a game's own servers,
a payment method one game alone used. The family's code column is the one that gives the
most members exactly one value each, at least two of them (a code across the family
tells games apart; a member's own table holds every value of its columns, telling none);
each of those members gets its value, and a member holding several values of it (its
servers) is told by none. Two columns giving as many members one value are no one code
column: none, and the question is asked back as if unmeasured.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel
from sqlglot import exp

from core.analysis.athena import QueryFailed, QueryResult
from core.knowledge.labels import table_families
from core.knowledge.model import KnowledgeSnapshot, ScopeValue, TableKnowledge
from core.knowledge.read_budget import ReadBudget
from core.query.scan_estimate import ReadEstimate, read_estimate, upper_bound
from core.stats import wilson

# The Wilson lower bound a value's containment in a member must reach, and its margin over
# the next member's upper bound: 2 of 2 entities gives a lower bound of 0.34 (no scope
# value); 51,067 of 51,067 gives 1.0. A perfect containment passes from about 35 entities.
CONTAINED = 0.90
MARGIN = 0.50
CODE_VALUES = 100
DAYS = 30


def _entity(table: TableKnowledge) -> str | None:
    """A member's entity: its key without its dated partition (guid of guid and day)."""
    dated = set(table.temporal_partition_keys)
    kept = [k for k in table.key_columns if k not in dated]
    return kept[0] if len(kept) == 1 else None


@dataclass(frozen=True)
class Coded:
    """A table across a family: its entity column and its candidate code columns."""

    table: TableKnowledge
    entity: str
    codes: tuple[str, ...]


def coded_tables(snapshot: KnowledgeSnapshot, family: list[TableKnowledge]) -> list[Coded]:
    """The dated tables outside `family` that carry its members' entity column and code
    columns of few known values: what a member's scope value is read from."""
    entities = {_entity(t) for t in family}
    if len(entities) != 1 or None in entities:
        return []
    [entity] = entities
    assert entity is not None
    ids = {t.id for t in family}
    found = []
    for table in snapshot.tables:
        names = {c.name for c in table.columns}
        if table.id in ids or entity not in names or not table.temporal_partition_keys:
            continue
        codes = tuple(
            c.name
            for c in table.columns
            if not c.partition_key and c.name != entity and 2 <= len(c.values) <= CODE_VALUES
        )
        if codes:
            found.append(Coded(table, entity, codes))
    return found


def _id(name: str) -> str:
    return exp.to_identifier(name, quoted=True).sql("trino")


def _text(value: str) -> str:
    """A string literal, its quotes doubled (a code column's or partition's name as text)."""
    return exp.Literal.string(value).sql("trino")


def _days(table: TableKnowledge) -> tuple[str, str] | None:
    """The first and the newest of the table's newest DAYS dated partitions, as written."""
    key = table.temporal_partition_keys[0]
    newest = table.latest_partition.get(key)
    if not newest:
        return None
    digits = newest.replace("-", "")
    try:
        day = date(int(digits[:4]), int(digits[4:6]), int(digits[6:8]))
    except ValueError:
        return None
    first = day - timedelta(days=DAYS - 1)
    return (first.isoformat() if "-" in newest else first.strftime("%Y%m%d")), newest


def containment_query(family: list[TableKnowledge], coded: Coded) -> str | None:
    """Per code column and value of `coded`, its distinct entities over its newest DAYS
    partitions and how many each member's newest partition holds (found_0, found_1, ...
    in the family's order). The days are read once, whatever the members: a query per
    member read them again for each. None when a member has no newest partition (a margin
    needs every member)."""
    days = _days(coded.table)
    held = []
    for i, member in enumerate(family):
        member_key = member.temporal_partition_keys[0] if member.temporal_partition_keys else None
        newest = member.latest_partition.get(member_key) if member_key else None
        if days is None or member_key is None or newest is None:
            return None
        held.append(
            f"SELECT DISTINCT {i} AS {_id('member')}, {_id(coded.entity)} AS {_id('entity')} "
            f"FROM {_id(member.database)}.{_id(member.name)} "
            f"WHERE {_id(member_key)} = {_text(str(newest))}"
        )
    assert days is not None
    key = coded.table.temporal_partition_keys[0]
    source = f"{_id(coded.table.database)}.{_id(coded.table.name)}"
    # One scan of the days, grouping sets: a select per code column read them again for
    # each. Each row is of the one code column its set groups by (grouping() 0).
    entity = _id(coded.entity)
    named = " ".join(f"WHEN grouping({_id(c)}) = 0 THEN {_text(c)}" for c in coded.codes)
    value = " ".join(
        f"WHEN grouping({_id(c)}) = 0 THEN CAST({_id(c)} AS VARCHAR)" for c in coded.codes
    )
    sets = ", ".join(f"({_id(c)}, {entity})" for c in coded.codes)
    grouped = (
        f"SELECT CASE {named} END AS {_id('code_column')}, CASE {value} END AS {_id('code')}, "
        f"{entity} AS {_id('entity')} FROM {source} "
        f"WHERE {_id(key)} BETWEEN {_text(days[0])} AND {_text(days[1])} "
        f"GROUP BY GROUPING SETS ({sets})"
    )
    # g is named once below: a CTE named twice is read twice (Athena inlines it). An entity
    # several members hold joins once to each; it is counted once among the entities. A row
    # of no entity is no one's: not counted (a query per member counted it as one).
    found = ", ".join(
        f"count_if(m.{_id('member')} = {i}) AS {_id(f'found_{i}')}" for i in range(len(family))
    )
    return (
        f"WITH g AS (SELECT * FROM ({grouped}) "
        f"WHERE {_id('code')} IS NOT NULL AND {_id('entity')} IS NOT NULL), "
        f"m AS ({' UNION ALL '.join(held)}) "
        f"SELECT g.{_id('code_column')}, g.{_id('code')}, "
        f"count(DISTINCT g.{_id('entity')}) AS {_id('entities')}, {found} FROM g LEFT JOIN m "
        f"ON g.{_id('entity')} = m.{_id('entity')} GROUP BY 1, 2"
    )


Matrix = dict[str, dict[tuple[str, str], tuple[int, int]]]  # member -> (column, value) -> n


def read_containment(result: QueryResult, family: list[TableKnowledge]) -> Matrix:
    """Member -> (code column, value) -> (its entities, of them the member's)."""
    matrix: Matrix = {m.id: {} for m in family}
    for row in result.rows:
        pair, entities = (str(row[0]), str(row[1])), int(row[2] or 0)
        for i, member in enumerate(family):
            matrix[member.id][pair] = (entities, int(row[3 + i] or 0))
    return matrix


def scope_values(matrix: Matrix, coded: Coded) -> dict[str, ScopeValue]:
    """Member -> the value of the family's code column of `coded` its rows are of, where
    the evidence says so (the rules above); none where no one column is the family's."""
    held: dict[str, dict[str, list[ScopeValue]]] = {}  # column -> member -> its values
    pairs = {pair for counts in matrix.values() for pair in counts}
    for pair in sorted(pairs):
        bounds = {
            m: wilson(found, entities)
            for m, counts in matrix.items()
            for entities, found in [counts.get(pair, (0, 0))]
        }
        ranked = sorted(bounds, key=lambda m: bounds[m][0], reverse=True)
        best = ranked[0]
        low = bounds[best][0]
        upper_next = max((bounds[m][1] for m in ranked[1:]), default=0.0)
        if low >= CONTAINED and low - upper_next >= MARGIN:
            entities = matrix[best].get(pair, (0, 0))[0]
            held.setdefault(pair[0], {}).setdefault(best, []).append(
                ScopeValue(
                    table=coded.table.id,
                    column=pair[0],
                    value=pair[1],
                    containment=round(low, 4),
                    margin=round(low - upper_next, 4),
                    entities=entities,
                )
            )
    told = sorted(
        ({m: vs[0] for m, vs in members.items() if len(vs) == 1} for members in held.values()),
        key=len,
        reverse=True,
    )
    if not told or len(told[0]) < 2 or (len(told) > 1 and len(told[1]) == len(told[0])):
        return {}
    return told[0]


class ScopeRead(BaseModel):
    """One containment query of an analysis: the family's members, the table across it,
    what it scanned, and how it ended (`measured`, or why the family stays unmeasured)."""

    members: list[str] = []
    coded: str
    # What it reads at most (scan_estimate.upper_bound): the table's DAYS partitions and
    # each member's newest, whole. None: a partition size not known.
    bound_bytes: int | None = None
    scanned_bytes: int | None = None
    # What a question's estimate says the query scans (scan_estimate.read_estimate).
    estimate: ReadEstimate | None = None
    # How the bound stood against what was left when it started (read_budget.py): past
    # it, or not known. Recorded only: the read ran as any other.
    bound_note: Literal["", "scope.over_bound", "scope.unbounded"] = ""
    outcome: Literal["measured", "scope.over_budget", "scope.failed"]
    reason: str = ""


def measure_scope_values(
    snapshot: KnowledgeSnapshot,
    query_within: Callable[[int], Callable[[str], QueryResult]],
    budget_bytes: int,
) -> tuple[KnowledgeSnapshot, list[ScopeRead]]:
    """Each family member's scope values, measured: one query per table across its family,
    each stopped past what `budget_bytes` has left (`query_within(left)`), its upper bound
    recorded beside it and noted when past what was left or not known (read_budget.py); a
    table whose query was not run (nothing left) or failed gives the family none, said.

    A member told by two tables across its family (the payments and the refunds, both of
    every game) holds the value once, as the table with the strongest evidence says it."""
    reads: list[ScopeRead] = []
    measured: dict[str, dict[tuple[str, str], ScopeValue]] = {}
    budget = ReadBudget(budget_bytes, query_within)
    for family in table_families(snapshot.tables):
        members = [m.id for m in family]
        for coded in coded_tables(snapshot, family):
            sql = containment_query(family, coded)
            if sql is None:
                continue
            bound = upper_bound(snapshot, sql)
            read = ScopeRead(
                members=members,
                coded=coded.table.id,
                bound_bytes=bound,
                estimate=read_estimate(snapshot, sql),
                outcome="measured",
            )
            if budget.spent:
                reads.append(read.model_copy(update={"outcome": "scope.over_budget"}))
                continue
            if (note := budget.note(bound)) is not None:
                read = read.model_copy(update={"bound_note": f"scope.{note}"})
            try:
                result = budget.run(sql)
            except QueryFailed as error:
                reads.append(
                    read.model_copy(
                        update={
                            "scanned_bytes": error.scanned_bytes or None,
                            "outcome": "scope.failed",
                            "reason": str(error)[:300],
                        }
                    )
                )
                continue
            reads.append(read.model_copy(update={"scanned_bytes": result.scanned_bytes}))
            matrix = read_containment(result, family)
            for member_id, value in scope_values(matrix, coded).items():
                kept = measured.setdefault(member_id, {})
                pair = (value.column, value.value)
                if pair not in kept or _stronger(value, kept[pair]):
                    kept[pair] = value
    tables = [
        t.model_copy(update={"scope_values": list(measured[t.id].values())})
        if t.id in measured
        else t
        for t in snapshot.tables
    ]
    return snapshot.model_copy(update={"tables": tables}), reads


def _stronger(one: ScopeValue, other: ScopeValue) -> bool:
    return (one.containment, one.margin, one.entities) > (
        other.containment,
        other.margin,
        other.entities,
    )
