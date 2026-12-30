"""Joins a column's meaning names, measured before they are kept.

The link stage finds a reference from its values and names: a column holding a parent
key's values, its name pointing at the key. A reference to a small key counted from 1
(an employee's 1 to 8) under a role's name (a customer's support_rep_id, an employee's
reports_to) has neither: every column of 1 to n holds its values, and its name names no
table. What names the parent is the analysis's reading of the column (interpret): "the
support employee in charge", "the employee_id of the manager this employee reports to".

So a column no join leaves from named as another table's verified key of one column
(staff_id, the staff table's), whatever it was read as, proposes a join onto it; else an
identifier column whose description names exactly one table
(its label or its name, as words) holding a verified key of one column, proposes a join
onto that key; one naming its own table's key column by name proposes the join onto its
own table (a manager's row in the same employee table). So does an identifier the link stage
measured to name other rows of its table (analysis/own_rows.py), whatever its description
calls them ("the earlier ticket this one replaces"): its rows bear that out by more than the
values, and by that alone it is known which of them another one names.

A column the link stage kept unconfirmed for want of a name (link_relationships.CODES_ALONE,
SHORT_NAME: a route's end_a and end_b, holding the ports' codes; a vsl that is a vessel or a
count of them) proposes the join where its label is the parent's own, word for word ("Vessel
ID", as the vessels' key is labelled). One that says more is left for a person: what stands
before the parent's label may be a role ("Arrival port") or make another list of it (a
"Quality grade", beside the members' grades; an "Insurance company code", beside the group's
companies). Its description proposes none: one says what a column is near as readily as what
it is ("the process, within the plant, that found it").

Each is measured as the link stage measures any candidate (fan-out over the whole tables,
link_relationships.judge), and kept only as a join of one parent row a child row with
DESCRIBED_FOUND of the child rows naming a key finding it: the words propose, the values
decide.
"""

import re
from collections import defaultdict
from collections.abc import Callable, Collection, Mapping

from core.analysis.athena import QueryFailed, QueryResult
from core.analysis.link_keys import same_word
from core.analysis.link_relationships import (
    CODES_ALONE,
    CODES_FOUND,
    CODES_SHARED,
    LOW_CARDINALITY_PARENT,
    SHORT_NAME,
    Measurement,
    Pair,
    Relationship,
    fanout_sql,
    judge,
)
from core.analysis.link_short_names import ShortNames
from core.knowledge.model import ColumnKnowledge, JoinKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.join_contract import comparison_supported, measured_coverage
from core.sources.json_files import SYSTEM

# The share of the child rows naming a key that must find it: the evidence beside the
# values is a reading of words, so the values must say nearly all (link_relationships'
# NEAR_UNIQUE_FOUND, two_own_keys' MUTUAL).
DESCRIBED_FOUND = 0.9
# A label shorter than this names nothing in a sentence.
MIN_LABEL = 2
# What a column named after another table's key may be read as and still refer to it.
NAMED_ROLES = frozenset({"identifier", "code", "dimension"})
# A key's name naming its own table's row in a sentence: one of a table's own (an
# employee_id), not a word every description holds (id, no, seq).
MIN_KEY_NAME = 4
_INTEGERS = ("bigint", "int", "smallint", "tinyint")


def _says(text: str, word: str) -> bool:
    """Whether `word` stands in `text` as itself: a Latin word between non-letters, a
    Korean or other word as written."""
    if not word or len(word) < MIN_LABEL:
        return False
    if re.fullmatch(r"[A-Za-z0-9_]+", word):
        return (
            re.search(rf"(?<![A-Za-z0-9_]){re.escape(word)}(?![A-Za-z0-9_])", text, re.I)
            is not None
        )
    return word in text


def one_key(table: TableKnowledge) -> ColumnKnowledge | None:
    """The table's verified key of one column, not one the importer wrote."""
    key = [c for c in table.key_columns if c not in table.temporal_partition_keys]
    if not table.key_verified or len(key) != 1 or key[0] in SYSTEM:
        return None
    return next((c for c in table.columns if c.name == key[0]), None)


def _numbers(column: ColumnKnowledge) -> bool:
    """Whether the column holds numbers, as integers or as text (01, 02): counted alike in
    every list, whoever's it is."""
    return column.type.lower().startswith(_INTEGERS) or (
        bool(column.values) and all(v.strip().isdigit() for v in column.values)
    )


_WORDS = re.compile(r"[^\W_]+")


def _words(label: str) -> list[str]:
    return _WORDS.findall(label.casefold())


def _labelled_as(
    column: ColumnKnowledge, parent: TableKnowledge, key: ColumnKnowledge, names: ShortNames
) -> bool:
    """Whether the column's label is the parent's own, word for word: its table's or its key's.
    - The key's counts where it tells which table, its first word the first of the table's
      label ("Grade code" of the members' grades is any grade's), the table's name holding no
      word the key leaves unsaid ("Status code" of order_status is any status's).
    - A number may be how many of the parent's rows there are ("Clients"): its label is the
      key's."""
    own, of = _words(parent.label), _words(key.label)
    mine, table, whole = "".join(_words(column.label)), "".join(own), "".join(of)
    if len(mine) < MIN_LABEL:
        return False
    tells = (len(of) > 1 and bool(own) and same_word(of[0], own[0])) or (
        # Written together, by its first letters (献立番号, of 献立マスタ).
        not whole.isascii()
        and whole not in table
        and any(table.startswith(whole[:n]) for n in range(MIN_LABEL, len(whole)))
    )
    return (mine == whole and tells and not names.before(parent.name, key.name)) or (
        mine == table and not _numbers(column)
    )


def _wanting_a_name(
    snapshot: KnowledgeSnapshot, keys: dict[str, ColumnKnowledge]
) -> dict[tuple[str, str], set[str]]:
    """(table, column) -> the tables whose key's values it holds, kept unconfirmed for want of
    a name, the column read as what such a one is: a list's codes (CODES_ALONE, or of a few
    keys, LOW_CARDINALITY_PARENT, five of two letters or more: A, B and C are in every
    list, as 01, 02 and 03 are), or a number (SHORT_NAME). Never of a table keyed anew each
    day: the key's rows of every day would be read."""
    tables = {t.id: t for t in snapshot.tables}
    columns = {(t.id, c.name): c for t in snapshot.tables for c in t.columns}
    held: dict[tuple[str, str], set[str]] = defaultdict(set)
    for pair in snapshot.unconfirmed_pairs:
        key, column = keys.get(pair.other_table), columns.get((pair.table, pair.column))
        if key is None or key.name != pair.other_column or column is None:
            continue
        if tables[pair.other_table].temporal_partition_keys or column.role not in NAMED_ROLES:
            continue
        shared = {v.strip() for v in column.values} & {v.strip() for v in key.values}
        codes = sum(len(v) > 1 and not v.isdigit() for v in shared)
        few = codes >= CODES_SHARED and codes >= CODES_FOUND * len(column.values)
        if (
            pair.reason == CODES_ALONE
            or (pair.reason == LOW_CARDINALITY_PARENT and few)
            or (pair.reason == SHORT_NAME and column.role != "dimension")
        ):
            held[(pair.table, pair.column)].add(pair.other_table)
    return held


def described_candidates(
    snapshot: KnowledgeSnapshot, own_rows: Mapping[str, Collection[str]] | None = None
) -> list[Relationship]:
    """The joins the identifier columns' descriptions propose, and those of the columns measured
    to name other rows of their table (`own_rows`, by the table's id) (module docstring)."""
    leaving = {(j.child_table, child) for j in snapshot.joins for child, _ in j.pairs}
    keys = {t.id: k for t in snapshot.tables if (k := one_key(t)) is not None}
    wanting = _wanting_a_name(snapshot, keys)
    names = ShortNames(
        (t.name, c.name, t.id in keys and keys[t.id].name == c.name)
        for t in snapshot.tables
        for c in t.columns
    )
    found: list[Relationship] = []
    for table in snapshot.tables:
        if table.temporal_partition_keys:
            continue
        own = keys.get(table.id)
        for column in table.columns:
            text = column.description
            if (
                column.name in SYSTEM
                or (table.id, column.name) in leaving
                or (own is not None and column.name == own.name)
            ):
                continue
            # Its name another table's key (staff_id: the staff table's): a reference to
            # a small key read as a code or a breakdown (a rental's staff_id, of two
            # values) has values the link stage cannot tell from a code's, and a name
            # that says whose they are; whatever it was read as.
            named = [
                t.id
                for t in snapshot.tables
                if t.id != table.id
                and not t.temporal_partition_keys
                and (key := keys.get(t.id)) is not None
                and key.name == column.name
                and column.role in NAMED_ROLES
                # A code dictionary's codes are read through its code domain, not a join.
                and t.role != "dictionary"
            ]
            itself = own is not None and column.name in (own_rows or {}).get(table.id, ())
            if not named and column.role == "identifier" and itself:
                named = [table.id]
            if not named and column.role == "identifier" and text:
                named = [
                    t.id
                    for t in snapshot.tables
                    if t.id != table.id
                    and t.id in keys
                    and not t.temporal_partition_keys
                    and (_says(text, t.label) or _says(text, t.name))
                ]
                if own is not None and len(own.name) >= MIN_KEY_NAME and _says(text, own.name):
                    named.append(table.id)
            if not named and (parents := wanting.get((table.id, column.name))):
                # Of every table, not of those alone whose keys it holds: a label two tables
                # share names neither.
                said = {
                    t.id
                    for t in snapshot.tables
                    if t.id != table.id
                    and t.id in keys
                    and _labelled_as(column, t, keys[t.id], names)
                }
                named = [*said] if said <= parents else []
            if len(set(named)) != 1:
                continue
            [parent_id] = set(named)
            key = keys[parent_id]
            if not (
                comparison_supported(column.type, key.type)
                and comparison_supported(key.type, column.type)
            ):
                continue
            found.append(
                Relationship(
                    child_table=table.id,
                    parent_table=parent_id,
                    pairs=[Pair(child=column.name, parent=key.name)],
                    evidence=[],
                )
            )
    return found


def _place(snapshot: KnowledgeSnapshot, rel: Relationship) -> Relationship:
    """The relationship named by database.table, as the link stage's SQL names tables."""
    child, parent = snapshot.table(rel.child_table), snapshot.table(rel.parent_table)
    return rel.model_copy(
        update={
            "child_table": f"{child.database}.{child.name}",
            "parent_table": f"{parent.database}.{parent.name}",
        }
    )


def measure_described_joins(
    snapshot: KnowledgeSnapshot,
    query: Callable[[str], QueryResult],
    own_rows: Mapping[str, Collection[str]] | None = None,
) -> KnowledgeSnapshot:
    """The snapshot with each candidate (described_candidates) measured to be a join kept as one
    (and no longer as a pair to confirm)."""
    joins = list(snapshot.joins)
    for rel in described_candidates(snapshot, own_rows):
        try:
            row = query(fanout_sql(_place(snapshot, rel), "", "")).rows[0]
        except QueryFailed:
            continue  # not measured: no join
        values = [int(v or 0) for v in row]
        m = Measurement(
            child_rows=values[0],
            parent_rows=values[1],
            child_matched_rows=values[2],
            parent_matched_rows=values[3],
            joined_rows=values[4],
            max_parent_rows_per_child_key=values[5],
            max_child_rows_per_parent_key=values[6],
            child_null_key_rows=values[7],
            max_rows_per_parent_key=values[8],
            parent_duplicate_keys=values[9],
        )
        judge(rel, m)
        if (
            rel.status != "join"
            or m.named_containment < DESCRIBED_FOUND
            or (m.max_rows_per_parent_key or 0) > 1
        ):
            continue
        [pair] = rel.pairs
        joins.append(
            JoinKnowledge(
                id=f"{rel.child_table}->{rel.parent_table}:{pair.child}",
                child_table=rel.child_table,
                parent_table=rel.parent_table,
                pairs=[(pair.child, pair.parent)],
                cardinality="1:1" if rel.cardinality == "1:1" else "N:1",
                inner_safe=bool(rel.inner_safe),
                coverage=measured_coverage(m.child_matched_rows, m.child_rows),
                parent_unique=True,
            )
        )
    added = {(j.child_table, j.parent_table, *j.pairs) for j in joins[len(snapshot.joins) :]}
    pairs = [
        p
        for p in snapshot.unconfirmed_pairs
        if (p.table, p.other_table, (p.column, p.other_column)) not in added
    ]
    return snapshot.model_copy(update={"joins": joins, "unconfirmed_pairs": pairs})
