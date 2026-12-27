"""Who a row is where its identifier column is empty by group (RowIdentity), measured.

A table of several kinds of rows (one per group) may leave an identifier empty on some of
them, writing its no-value marker there (analysis/profile.no_value_marker: a value made of
no letter or digit), and say who the row is in another identifier of the same thing: a
row of a group keyed by a second reference holds the marker in the first and the second
beside it. Counted by the first alone, that group's subjects are one.

Measured on the table's newest partition, one query a table that reads it once (grouping
sets: a select per grouping column would read it again for each): for each column holding
a marker whose meaning was confirmed and each grouping column (2..GROUPS_MAX profiled
values, whatever its role), the share of each group's rows that hold the marker, and among those,
the share where each other identifier of the same concept (the interpretation's concept
identifiers) holds a value. The marker holds a group when the Wilson lower bound of its
share is at least HELD (ColumnKnowledge.no_value_groups); an RowIdentity is the marker's
column with another identifier, not one of few values, filled on those rows at HELD as
well, by a grouping whose held groups hold HELD of the marker's rows, in a column the
marker leaves filled elsewhere (read_row_identities). It reads the marker,
never a group's value. Results are proposed substitutions; only a separate user decision
may make them executable.

What a marker is stays decided by what it is made of (the profile's rule): measured on one
warehouse, 148 codes a grouping correlates with (a store within a platform) were dominant
in their groups and rare elsewhere as a placeholder is, and none was one. A marker made of
digits ('0', '-1') is not found so: a person says it (edit.RowIdentityAdd).
"""

from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel
from sqlglot import exp

from core.analysis.athena import QueryFailed, QueryResult
from core.analysis.profile import TableProfile
from core.knowledge.identifiers import column_parts
from core.knowledge.model import KnowledgeSnapshot, RowIdentity, TableKnowledge
from core.knowledge.read_budget import ReadBudget
from core.query.scan_estimate import ReadEstimate, read_estimate, upper_bound
from core.sources.value_definitions import defined_code
from core.stats import wilson

HELD = 0.9
GROUPS_MAX = 30


def _id(name: str) -> str:
    return exp.to_identifier(name, quoted=True).sql(dialect="trino")


def _text(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def marked(table: TableKnowledge) -> dict[str, str]:
    """Only approved meanings may be used to investigate a substitute identifier."""
    found = {}
    from core.knowledge.value_semantics import column_basis

    for c in table.columns:
        marker = c.no_value_marker
        if (
            marker is not None
            and not c.partition_key
            and not defined_code(c.source_description, marker, c.source_value_meanings)
            and marker not in c.declined_no_value_markers
            and not any(
                d.value == marker and d.basis != column_basis(table, c) for d in c.value_decisions
            )
        ):
            found[c.name] = marker
    return found


def groupings(table: TableKnowledge, profile: TableProfile | None) -> list[str]:
    """The table's columns of few values (2..GROUPS_MAX in the profile), whatever their role."""
    if profile is None:
        return []
    names = {c.name for c in table.columns if not c.partition_key}
    return [
        c.name
        for c in profile.columns
        if c.name in names and c.values_complete and 2 <= c.distinct <= GROUPS_MAX
    ]


def same_concept(snapshot: KnowledgeSnapshot, table: TableKnowledge, column: str) -> list[str]:
    """The table's other identifiers of a concept `column` identifies."""
    mine = f"{table.id}.{column}"
    found: list[str] = []
    for concept in snapshot.concepts:
        if mine in concept.identifiers:
            found += [
                column_parts(i)[1]
                for i in concept.identifiers
                if i != mine and column_parts(i)[0] == table.id
            ]
    return sorted(set(found))


def row_identity_query(
    snapshot: KnowledgeSnapshot, table: TableKnowledge, profile: TableProfile | None
) -> str | None:
    """One query, one scan: per grouping column and group, its rows, those holding each
    marker, and among them those where each same-concept identifier holds a value."""
    markers = marked(table)
    groups = [g for g in groupings(table, profile) if g not in markers]
    if not markers or not groups or not table.latest_partition:
        return None
    # An identifier of few values (a group code) names a group of rows, not who a row is.
    few = set(groupings(table, profile))
    where = " AND ".join(f"{_id(k)} = {_text(v)}" for k, v in table.latest_partition.items())
    counts = []
    for column, marker in sorted(markers.items()):
        held = f"{_id(column)} = {_text(marker)}"
        counts.append(f"count_if({held}) AS {_id(f'm:{column}')}")
        for other in same_concept(snapshot, table, column):
            if other in few:
                continue
            filled = f"{_id(other)} IS NOT NULL"
            if other in markers:
                filled += f" AND {_id(other)} <> {_text(markers[other])}"
            counts.append(f"count_if({held} AND {filled}) AS {_id(f'f:{column}:{other}')}")
    source = f"{_id(table.database)}.{_id(table.name)}"
    # Each row of a grouping set is of the one grouping column it groups by (grouping() 0).
    named = " ".join(f"WHEN grouping({_id(g)}) = 0 THEN {_text(g)}" for g in groups)
    value = " ".join(f"WHEN grouping({_id(g)}) = 0 THEN CAST({_id(g)} AS VARCHAR)" for g in groups)
    sets = ", ".join(f"({_id(g)})" for g in groups)
    return (
        f"SELECT CASE {named} END AS {_id('grouping')}, CASE {value} END AS {_id('grp')}, "
        f"count(*) AS {_id('rows')}, {', '.join(counts)} FROM {source} WHERE {where} "
        f"GROUP BY GROUPING SETS ({sets})"
    )


def read_row_identities(
    result: QueryResult,
) -> tuple[dict[str, dict[str, list[str]]], list[RowIdentity]]:
    """Column -> grouping -> the groups its marker holds; and each RowIdentity found.

    An identity is read by a grouping only where the marker is a group's, as the rows
    say: its held groups hold at least HELD of the column's marker rows (a group of a
    few of them does not say who the rest are: a market of 1,138 rows of a marker on
    15,075, the game the rows were of holding them all), and the column names
    someone elsewhere (its marker on less than HELD of the rows: a column holding the
    marker on every row is not filled in this table, and another column is no one's
    instead of it)."""
    at = {name: i for i, name in enumerate(result.columns)}
    held: dict[str, dict[str, list[str]]] = {}
    filled: dict[tuple[str, str, str], list[bool]] = {}
    # Per grouping: its rows; per (column, grouping): the marker's rows, and those of the
    # groups it holds. A NULL group's rows are counted, never held.
    rows_of: dict[str, int] = {}
    marked_in: dict[tuple[str, str], int] = {}
    held_in: dict[tuple[str, str], int] = {}
    for row in result.rows:
        grouping, group, rows = row[at["grouping"]] or "", row[at["grp"]], int(row[at["rows"]] or 0)
        rows_of[grouping] = rows_of.get(grouping, 0) + rows
        for name, i in at.items():
            if name.startswith("m:"):
                key = (name[2:], grouping)
                marked_in[key] = marked_in.get(key, 0) + int(row[i] or 0)
        if group is None or not rows:
            continue
        for name, i in at.items():
            if not name.startswith("m:"):
                continue
            column = name[2:]
            count = int(row[i] or 0)
            if wilson(count, rows)[0] < HELD:
                continue
            held.setdefault(column, {}).setdefault(grouping, []).append(group)
            held_in[(column, grouping)] = held_in.get((column, grouping), 0) + count
            for other_name, j in at.items():
                if other_name.startswith(f"f:{column}:"):
                    other = other_name.rsplit(":", 1)[1]
                    ok = wilson(int(row[j] or 0), count)[0] >= HELD
                    filled.setdefault((column, other, grouping), []).append(ok)

    def a_group_s(column: str, grouping: str) -> bool:
        marked = marked_in.get((column, grouping), 0)
        return (
            marked > 0
            and held_in.get((column, grouping), 0) >= HELD * marked
            and marked < HELD * rows_of.get(grouping, 0)
        )

    found = []
    for (column, other, grouping), oks in sorted(filled.items()):
        if not (oks and all(oks)) or any(i.column == column for i in found):
            continue
        if a_group_s(column, grouping):
            groups = {grouping: sorted(held[column][grouping])}
            found.append(RowIdentity(column=column, marker="", instead=other, groups=groups))
    return {c: {g: sorted(v) for g, v in by.items()} for c, by in held.items()}, found


class RowIdentityRead(BaseModel):
    """One identity query of an analysis: its table, what it scanned, how it ended."""

    table: str
    # What it reads at most (scan_estimate.upper_bound): the newest partition whole. None:
    # a partition size not known.
    bound_bytes: int | None = None
    scanned_bytes: int | None = None
    # What a question's estimate says the query scans (scan_estimate.read_estimate).
    estimate: ReadEstimate | None = None
    # How the bound stood against what was left when it started (read_budget.py): past
    # it, or not known. Recorded only: the read ran as any other.
    bound_note: Literal["", "row_identity.over_bound", "row_identity.unbounded"] = ""
    outcome: Literal["measured", "row_identity.over_budget", "row_identity.failed"]
    reason: str = ""


def measure_row_identities(
    snapshot: KnowledgeSnapshot,
    profiles: dict[str, TableProfile],
    query_within: Callable[[int], Callable[[str], QueryResult]],
    budget_bytes: int,
    done: dict[str, tuple[RowIdentityRead, QueryResult | None]] | None = None,
) -> tuple[KnowledgeSnapshot, list[RowIdentityRead]]:
    """Each table's markers' groups and identities, one query a table, each stopped past
    what `budget_bytes` has left, its upper bound recorded and noted (read_budget.py); a
    table not measured keeps none, said. Read on the
    knowledge as published (the publish loop, after the merge): which identifiers are of
    one thing is the concepts as merged, not one run's grouping of them (a run that put a
    table's two payment ids in two concepts, the merge in one, read no identity). `done`
    holds what a query read by its SQL: a publish tried again reads none of them twice,
    and what they were billed is taken off the budget."""
    reads: list[RowIdentityRead] = []
    tables = []
    spent = sum(r.scanned_bytes or 0 for r, _ in (done or {}).values())
    budget = ReadBudget(budget_bytes - spent, query_within)
    for table in snapshot.tables:
        sql = row_identity_query(snapshot, table, profiles.get(table.id))
        if sql is None:
            tables.append(table)
            continue
        if done is not None and sql in done:
            read, result = done[sql]
        else:
            read, result = _read(snapshot, table.id, sql, budget)
            if done is not None:
                done[sql] = (read, result)
        reads.append(read)
        if result is None:
            tables.append(table)
            continue
        groups, found = read_row_identities(result)
        markers = marked(table)
        columns = [
            c.model_copy(update={"no_value_groups": groups.get(c.name, {})}) for c in table.columns
        ]
        approved = {(i.column, i.marker, i.instead) for i in table.row_identities}
        identities = [
            i.model_copy(update={"marker": markers[i.column]})
            for i in found
            if (i.column, markers[i.column], i.instead) not in approved
        ]
        tables.append(
            table.model_copy(update={"columns": columns, "proposed_row_identities": identities})
        )
    return snapshot.model_copy(update={"tables": tables}), reads


def _read(
    snapshot: KnowledgeSnapshot, table: str, sql: str, budget: ReadBudget
) -> tuple[RowIdentityRead, QueryResult | None]:
    """One table's query, run within what is left, and how it ended."""
    bound = upper_bound(snapshot, sql)
    read = RowIdentityRead(
        table=table, bound_bytes=bound, estimate=read_estimate(snapshot, sql), outcome="measured"
    )
    if budget.spent:
        return read.model_copy(update={"outcome": "row_identity.over_budget"}), None
    if (note := budget.note(bound)) is not None:
        read = read.model_copy(update={"bound_note": f"row_identity.{note}"})
    try:
        result = budget.run(sql)
    except QueryFailed as error:
        return read.model_copy(
            update={
                "scanned_bytes": error.scanned_bytes or None,
                "outcome": "row_identity.failed",
                "reason": str(error)[:300],
            }
        ), None
    return read.model_copy(update={"scanned_bytes": result.scanned_bytes}), result


def row_identity_of(table: TableKnowledge, column: str) -> RowIdentity | None:
    """The identity a count or a breakdown of `column` reads, if the table has one."""
    return next((i for i in table.row_identities if i.column == column), None)


def withheld(table: TableKnowledge, column: str) -> bool:
    """Whether who some rows of `column` are is said by an identifier the person asking may not
    see, so left out of their view by name (firewall.visible). Counted, broken down or tied by the
    column alone, all those rows would be one subject: nothing of theirs is."""
    found = row_identity_of(table, column)
    return found is not None and not found.instead


class IdentityWithheld(ValueError):
    """SQL asked for of who the rows of a column are, where that is `withheld`."""

    def __init__(self, table: str, column: str) -> None:
        self.table, self.column = table, column
        super().__init__(f"{table}.{column}: who some rows are is not this person's to read.")


def marker_literal(identity: RowIdentity, text: bool) -> exp.Expr:
    """The marker as the column compares it: text, or a number in a numeric column (a
    marker of digits a person said, '-1')."""
    return exp.Literal.string(identity.marker) if text else exp.Literal.number(identity.marker)


def person_key(
    identity: RowIdentity, column: exp.Expr, instead: exp.Expr, *, text: bool = True
) -> exp.Expr:
    """Who the row is: `instead` where `column` holds its marker, prefixed with its name
    (another identifier's values never meet this one's: one reference is not the other),
    else `column` as it is, so a tie to the same column of a table that knows no other
    identifier still meets it. `text`: the column is text (else it is cast to meet the
    prefixed values)."""
    own = column.copy() if text else exp.cast(column.copy(), "VARCHAR")
    return exp.Case(
        ifs=[
            exp.If(
                this=exp.EQ(this=column.copy(), expression=marker_literal(identity, text)),
                true=exp.DPipe(
                    this=exp.Literal.string(f"{identity.instead}|"),
                    expression=exp.cast(instead.copy(), "VARCHAR"),
                ),
            )
        ],
        default=own,
    )


def who(table: TableKnowledge, column: str, ref_of: Callable[[str], exp.Expr]) -> exp.Expr:
    """`column` of `table` as a count, a breakdown or a tie of its subjects reads it: who
    each row is (person_key) where the table knows another identifier, else the column.
    `ref_of`: how the query names a column of the table."""
    ref = ref_of(column)
    found = row_identity_of(table, column)
    if found is None:
        return ref
    if withheld(table, column):
        raise IdentityWithheld(table.id, column)
    return person_key(found, ref, ref_of(found.instead), text=is_text(table, column))


def is_text(table: TableKnowledge, column: str) -> bool:
    kind = next((c.type for c in table.columns if c.name == column), "string").lower()
    return kind.startswith(("string", "varchar", "char"))


def met_on_who(snapshot: KnowledgeSnapshot, dimensions: list) -> str | None:
    """The first breakdown (a spec's Dimension) by an identifier its table knows another
    for, as figures apart would be met on it: None when there is none. Met on its value
    alone, one reference's value of one part would meet another reference's (definition table
    id.per_group): such a question is refused, never met so."""
    for d in dimensions:
        if d.column and not d.time_grain and not d.bins and d.rows_in is None:
            table = next((t for t in snapshot.tables if t.id == d.table), None)
            if table is not None and row_identity_of(table, d.column) is not None:
                return f"{d.table}.{d.column}"
    return None
