"""Relationships between two tables that reach one row (KnowledgeSnapshot.same_rows).

Two chains of joins from one table to another are two readings of a question, and which one
is meant is the person's to say (resolve_tables). Except where there is nothing to say: the
analysis read every row of the table, and both chains took each to the same row, or both to
none (knowledge/same_rows.py). Whichever is followed then counts the same.

This tells which of the chains between two tables were read so, and which one is followed for
them. It never chooses between two that differ, that were not read, that meet a table in part
(in_part), or of which a join is not as it was when they were read: those stay as many readings
as before.

What was read of a stretch of a chain holds wherever that stretch is part of one: what comes
before it and after it is the same (a line's order, then the order's customer by either of two
columns that hold one customer).
"""

import hashlib
import json
from collections.abc import Sequence
from itertools import combinations

from core.knowledge.model import JoinKnowledge, KnowledgeSnapshot, SameRows
from core.query.join_contract import signature

type Chain = tuple[JoinKnowledge, ...]


def reads(chain: Sequence[JoinKnowledge]) -> str:
    """What a chain reads: each of its joins' columns, its parent's conditions, and the days
    it is met by. The tables are said beside it (SameRows), never here: their ids may change
    while what is read does not."""
    said = [[signature(j.pairs, j.parent_conditions), j.aligned_on] for j in chain]
    return hashlib.sha256(json.dumps(said).encode()).hexdigest()[:16]


def in_part(snapshot: KnowledgeSnapshot, chain: Sequence[JoinKnowledge]) -> bool:
    """Whether a chain meets only some rows of a table on it: those of a condition, under
    which alone its key is one row's. A row of any other is met by no chain through it, which
    says nothing of whether two of them lead to one row. A code dictionary's group is not such
    a condition: it says whose codes the column holds."""
    return any(
        j.parent_conditions and snapshot.table(j.parent_table).role != "dictionary" for j in chain
    )


def as_read(snapshot: KnowledgeSnapshot, fact: SameRows) -> list[Chain]:
    """The chains of `fact` whose joins are as they were when it was read."""
    joins = {join.id: join for join in snapshot.joins}
    return [
        chain
        for path, read in zip(fact.paths, fact.read, strict=False)
        if joins.keys() >= set(path)
        and reads(chain := tuple(joins[i] for i in path)) == read
        and not in_part(snapshot, chain)
    ]


def _told(snapshot: KnowledgeSnapshot, one: Chain, other: Chain) -> bool:
    """Whether the analysis read these two, between the same two tables, as reaching one row."""
    ends = (one[0].child_table, one[-1].parent_table)
    for fact in snapshot.same_rows:
        if (fact.table, fact.other_table) == ends:
            read = dict(zip(map(tuple, fact.paths), fact.read, strict=False))
            if all(read.get(tuple(j.id for j in c)) == reads(c) for c in (one, other)):
                return True
    return False


def alike(snapshot: KnowledgeSnapshot, one: Chain, other: Chain) -> bool:
    """Whether two chains of as many joins between the same two tables reach one row: they
    were read so, or a stretch of them was, outside which they are one."""
    if in_part(snapshot, (*one, *other)):
        return False
    apart = [i for i, (a, b) in enumerate(zip(one, other, strict=True)) if a is not b]
    return any(
        _told(snapshot, one[first:after], other[first:after])
        for first in range(apart[0] + 1)
        for after in range(apart[-1] + 1, len(one) + 1)
    )


def together(snapshot: KnowledgeSnapshot, chains: Sequence[Chain]) -> list[tuple[Chain, ...]]:
    """The chains between two tables in groups that reach one row, in the order they came:
    each alone where nothing was read of it."""
    of = list(range(len(chains)))
    if snapshot.same_rows:
        for i, k in combinations(range(len(chains)), 2):
            if of[i] != of[k] and alike(snapshot, chains[i], chains[k]):
                of = [of[i] if group == of[k] else group for group in of]
    return [
        tuple(c for c, group in zip(chains, of, strict=True) if group == one)
        for one in dict.fromkeys(of)
    ]


def standing_for(snapshot: KnowledgeSnapshot, group: Sequence[Chain]) -> Chain:
    """The chain of a group that is followed for all of it: one through each parent's own key
    before one through another column of it, then by the joins' ids, so that it is the same
    one every time."""

    def order(chain: Chain) -> tuple[int, list[str]]:
        return sum(not _by_key(snapshot, j) for j in chain), [j.id for j in chain]

    return group[0] if len(group) == 1 else min(group, key=order)


def _by_key(snapshot: KnowledgeSnapshot, join: JoinKnowledge) -> bool:
    parent = snapshot.table(join.parent_table)
    return {p for _, p in join.pairs} == set(parent.key_columns)
