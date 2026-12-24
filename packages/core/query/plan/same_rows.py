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
from collections.abc import Mapping, Sequence
from itertools import combinations

from core.knowledge.labels import name_words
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


def as_read(
    snapshot: KnowledgeSnapshot,
    fact: SameRows,
    joins: Mapping[str, JoinKnowledge] | None = None,
) -> list[Chain]:
    """The chains of `fact` whose joins are as they were when it was read. `joins`: the
    snapshot's by their ids, given where many facts are asked about."""
    joins = {join.id: join for join in snapshot.joins} if joins is None else joins
    return [
        chain
        for path, read in zip(fact.paths, fact.read, strict=False)
        if joins.keys() >= set(path)
        and reads(chain := tuple(joins[i] for i in path)) == read
        and not in_part(snapshot, chain)
    ]


def _told(snapshot: KnowledgeSnapshot, one: Chain, other: Chain) -> SameRows | None:
    """What the analysis read these two in, between the same two tables, as reaching one row."""
    ends = (one[0].child_table, one[-1].parent_table)
    for fact in snapshot.same_rows:
        if (fact.table, fact.other_table) == ends:
            read = dict(zip(map(tuple, fact.paths), fact.read, strict=False))
            if all(read.get(tuple(j.id for j in c)) == reads(c) for c in (one, other)):
                return fact
    return None


def alike(snapshot: KnowledgeSnapshot, one: Chain, other: Chain) -> tuple[SameRows, int] | None:
    """What tells two chains of as many joins between the same two tables to reach one row:
    what was read of them, or of a stretch of them outside which they are one, and how many
    joins on they have met by then. None where nothing does."""
    if in_part(snapshot, (*one, *other)):
        return None
    apart = [i for i, (a, b) in enumerate(zip(one, other, strict=True)) if a is not b]
    return next(
        (
            (fact, after)
            for after in range(apart[-1] + 1, len(one) + 1)
            for first in range(apart[0] + 1)
            if (fact := _told(snapshot, one[first:after], other[first:after])) is not None
        ),
        None,
    )


def _grouped(
    snapshot: KnowledgeSnapshot, chains: Sequence[Chain]
) -> tuple[list[int], list[tuple[SameRows, int]]]:
    """The group of each of the chains between two tables, and what tells those of one to be
    (alike), as far as it takes to join them."""
    of = list(range(len(chains)))
    told = []
    if snapshot.same_rows:
        for i, k in combinations(range(len(chains)), 2):
            if of[i] != of[k] and (found := alike(snapshot, chains[i], chains[k])) is not None:
                of = [of[i] if group == of[k] else group for group in of]
                told.append(found)
    return of, told


def told_of(snapshot: KnowledgeSnapshot, group: Sequence[Chain]) -> tuple[list[SameRows], int]:
    """What tells the chains of a group (together) to be one relationship, and how many joins
    on they have all met: at a table before the last where they go on from it alike."""
    _, told = _grouped(snapshot, group)
    facts = [fact for i, (fact, _) in enumerate(told) if fact not in [f for f, _ in told[:i]]]
    return facts, max(met for _, met in told)


def together(snapshot: KnowledgeSnapshot, chains: Sequence[Chain]) -> list[tuple[Chain, ...]]:
    """The chains between two tables in groups that reach one row, in the order they came:
    each alone where nothing was read of it."""
    of, _ = _grouped(snapshot, chains)
    return [
        tuple(c for c, group in zip(chains, of, strict=True) if group == one)
        for one in dict.fromkeys(of)
    ]


def standing_for(snapshot: KnowledgeSnapshot, group: Sequence[Chain]) -> Chain:
    """The chain of a group that is followed for all of it, and named in the answer: one that
    goes as the documents say before one that goes otherwise (_otherwise), since rows that come
    after the analysis may part the two; then one through each parent's own key before one
    through another column of it; then one whose columns are named as the parent is
    (_named_after); then by the joins' ids, so that it is the same one every time. They are of
    as many joins: none goes there more directly."""
    if len(group) == 1:
        return group[0]
    from core.query.route_rules import settled  # it reads the relationships this one groups

    said = settled(snapshot)

    def order(chain: Chain) -> tuple[int, int, int, list[str]]:
        by_other = sum(not _by_key(snapshot, j) for j in chain)
        named = sum(_named_after(snapshot, j) for j in chain)
        return _otherwise(said, chain), by_other, -named, [j.id for j in chain]

    return min(group, key=order)


def _otherwise(said: Mapping[tuple[str, str], tuple[str, ...]], chain: Chain) -> int:
    """How many stretches of the chain go from some rows to what a document says of them by
    another relation than it says (route_rules.settled): to a store, a rental's by the copy
    rented where it says by the staff who handled it, and on from there to the store's city."""
    stretches = [chain[i:k] for i, k in combinations(range(len(chain) + 1), 2)]
    paths = {(s[0].child_table, s[-1].parent_table): tuple(j.id for j in s) for s in stretches}
    return sum(said.get(ends, path) != path for ends, path in paths.items())


def _by_key(snapshot: KnowledgeSnapshot, join: JoinKnowledge) -> bool:
    parent = snapshot.table(join.parent_table)
    return {p for _, p in join.pairs} == set(parent.key_columns)


def _named_after(snapshot: KnowledgeSnapshot, join: JoinKnowledge) -> int:
    """How many words the join's child columns share with the parent's name and its key's: a
    `customer_id` names a customer in more of them than a `payer_id` does."""
    parent = snapshot.table(join.parent_table)
    said = {w for name in (parent.name, *parent.key_columns) for w in name_words(name)}
    return len(said & {w for child, _ in join.pairs for w in name_words(child)})
