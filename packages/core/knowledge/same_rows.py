"""Relationships between two tables that reach one row (KnowledgeSnapshot.same_rows).

Where several joins, or chains of as many joins, go from one table to another, they are
several readings of a question: an order's buyer is not its payer. The plan asks which is
meant, and never takes the one more rows meet (query/plan/resolve_tables.py). Yet between
many tables there is nothing to choose: a shipment's line names its order, and names its
shipment, whose row names the same order. The names cannot say so and the data can: at
publish every row of the table is followed along each of them, by the comparisons the plan
joins by, and those that reach the same row from every row, or none from it, are kept as one
relationship (SameRows). The plan then follows one of them for all, and the answer says so
(query/plan/same_rows.py).

This finds that there is nothing to choose; it never chooses. One row they take to two
different rows, a key two rows hold, a row only one of them finds: they are two
relationships, asked about as before. So are those not read:

- a parent whose key repeats, is met on the child's own day, or holds a version a day: which
  row is met then hangs on more than the join's columns;
- a parent whose key is one row's only under a condition, wherever it is on the way: what two
  chains both leave out is no row they share (query/plan/same_rows.in_part);
- key columns of two types, whose equal values are not one key (query/join_contract.py);
- those that meet the other table's rows by different groups of its codes;
- from a table of dated partitions, unless what is left to read covers all of them;
- those that reach too few rows of the other table (LOW_CARDINALITY): two columns that name
  one of five regions may agree by chance, or hold one value throughout;
- more of them than a question offers to choose between (MOST).

What a document asks may be between relationships of more joins than another: a loan's branch by
its copy, or by the floor of the desk it was made at. Those are compared by the same query and
under the same conditions, only where they are asked about (read_ways): from most tables there
are many longer ways round, which no question is between. A publish reads those the definitions
ask between after the rest, and what it finds is knowledge as they are.

Tables further apart are read only where what was read of closer ones does not say it already:
two chains that part and meet between two tables read as one are one. So the closest are read
first, which are also those most questions join by. Those published before, of joins and files
that have not changed since, are not read again: a source of more of them than one publish has
time for is read in full over the next ones.
"""

import hashlib
import json
import math
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from datetime import date
from itertools import combinations

from pydantic import BaseModel
from sqlglot import exp

from core.analysis.athena import QueryFailed, QueryResult
from core.analysis.link_relationships import LOW_CARDINALITY
from core.knowledge.model import JoinKnowledge, KnowledgeSnapshot, SameRows
from core.knowledge.read_budget import ReadBudget
from core.query.asked_relations import one_of, one_row
from core.query.join_contract import comparison_supported, equalities
from core.query.plan.bound import BoundJoin
from core.query.plan.errors import PlanRefusal
from core.query.plan.lower_values import typed
from core.query.plan.periods import today
from core.query.plan.resolve_tables import join_path, nearest, relationships
from core.query.plan.same_rows import Chain, as_read, in_part, reads, standing_for
from core.query.scan_estimate import upper_bound
from core.sqltree import aliased, all_of, any_of, column, fragment, render, select, subquery
from core.sqltree import table as table_ref

# How relationships are read: of a read's counts kept across a publish's rounds (`done`), of a
# fact kept from the version before (`held`), and of a source read (KnowledgeSnapshot.
# same_rows_read). Raised, all are read again.
VERSION = "same-rows-v1"
# The most relationships compared at once: as many as a question offers to choose between.
MOST = 8
# Why relationships were not compared when the publish's time for its measurements was spent
# (application/analysis/publish_measures.py).
TIME_SPENT = "same_rows.over_time"
# What a pair not read this publish says when what was published before is kept.
CARRIED = "carried: as published before, the joins and the tables' files unchanged"
# How a pair's read ends where its rows were counted.
COUNTED = frozenset({"same", "apart", "same_rows.few"})
# How it ends where another read would say no more: the rest were not read for want of time or
# of what may be scanned, or because the query failed.
SETTLED = COUNTED | {"same_rows.many", "same_rows.over_bound", "same_rows.refused"}

# What one read counts: the table's rows; of each relationship, the rows that reach a row and
# how many rows they reach; of each two of them, the rows they part at.
Counts = list[int]


class SameRowsRead(BaseModel):
    """The relationships from one table to another compared once: how many, over how many
    rows, what it scanned and how it ended."""

    table: str
    other_table: str
    paths: int
    rows: int = 0
    scanned_bytes: int | None = None
    # same | apart (one at least reaches other rows than the rest) | same_rows.few | .many |
    # .over_bound | .refused | .over_budget | .over_time | .failed
    outcome: str = "same"
    reason: str = ""


def measure_same_rows(
    snapshot: KnowledgeSnapshot,
    query_within: Callable[[int], Callable[[str], QueryResult]],
    budget_bytes: int,
    *,
    source_id: str,
    done: dict[str, tuple[Counts, SameRowsRead]] | None = None,
    time_left: Callable[[], float] = lambda: math.inf,
    previous: KnowledgeSnapshot | None = None,
    again: bool = False,
    read_on: date | None = None,
    asked: Sequence[Sequence[Sequence[str]]] = (),
    since: Sequence[SameRows] = (),
) -> tuple[KnowledgeSnapshot, list[SameRowsRead]]:
    """The relationships between `source_id`'s tables that reach one row from every row
    (module docstring), a query for each two tables; another source's stand as they were.
    `done`: what an earlier try or round of this publish counted, by its query, not asked
    again. `time_left`: what the measurements may still take; at none, a pair not yet read is
    not (TIME_SPENT). `previous`: the knowledge published before; what it holds of a pair
    stands where nothing it was read from has changed (_carried), and is read again only
    beside a relationship it does not hold, or `again`: every pair is, and one that cannot be
    read stands as it did. `read_on`: the day it is read, today unless given. `asked`: the
    ways each question of a document's definition is between, by their joins' ids, read after
    the pairs where those do not tell them. `since`: what was read of such questions after
    `previous` was, which stands as what `previous` holds does."""
    done = {} if done is None else done
    day = read_on or today()
    joins = {join.id: join for join in snapshot.joins}
    budget = ReadBudget(
        budget_bytes - sum(r.scanned_bytes or 0 for _, r in done.values()), query_within
    )
    own = {t.id for t in snapshot.tables if t.source_id == source_id}
    published = [*(previous.same_rows if previous is not None else []), *since]
    facts = [f for f in snapshot.same_rows if f.table not in own]
    # Another source's, read since: as far as its relationships are still the catalog's.
    for fact in since:
        kept = fact.of_paths(lambda path: joins.keys() >= set(path))
        if fact.table not in own and kept is not None and kept not in facts:
            facts.append(kept)
    made: list[SameRowsRead] = []
    for start, goal in _several(snapshot, own):
        if not (apart := _compared(snapshot, facts, start, goal)):
            continue
        before = _carried(published, snapshot, joins, start, goal)
        if before and not again and not _compared(snapshot, facts + before, start, goal):
            facts += before
            made.append(
                SameRowsRead(
                    table=start,
                    other_table=goal,
                    paths=sum(len(f.paths) for f in before),
                    rows=before[0].rows,
                    reason=CARRIED,
                )
            )
            continue
        for compared in apart:
            counts, read = _read(snapshot, compared, budget, done, time_left)
            if counts:
                found = [
                    fact.model_copy(update={"read_on": day})
                    for fact in _facts(snapshot, compared, counts)
                ]
                read = read.model_copy(update={"outcome": _outcome(compared, counts, found)})
            elif found := [f for f in before if f not in facts]:
                read = read.model_copy(update={"reason": CARRIED})
            facts += found
            made.append(read)
    known = {s: v for s, v in snapshot.same_rows_read.items() if s != source_id}
    if made and all(r.reason == CARRIED or r.outcome in SETTLED for r in made):
        known[source_id] = VERSION
    for chains in _asked_between(snapshot, joins, asked, own):
        if one_row(snapshot.model_copy(update={"same_rows": facts}), chains):
            continue
        start, goal = chains[0][0].child_table, chains[0][-1].parent_table
        stood = one_of(snapshot, _carried(published, snapshot, joins, start, goal), chains)
        found_so, read = stood, SameRowsRead(table=start, other_table=goal, paths=len(chains))
        if stood is None or again:
            found_so, read = _of_all(snapshot, chains, budget, done, time_left, day)
        if stood is not None and (not again or read.outcome not in COUNTED):
            found_so = stood
            read = read.model_copy(update={"rows": stood.rows, "reason": CARRIED})
        if found_so is not None:
            facts.append(found_so)
        made.append(read)
    return snapshot.model_copy(update={"same_rows": facts, "same_rows_read": known}), made


def _asked_between(
    snapshot: KnowledgeSnapshot,
    joins: Mapping[str, JoinKnowledge],
    asked: Sequence[Sequence[Sequence[str]]],
    own: set[str],
) -> list[list[Chain]]:
    """The ways of each question between two of the source's tables, once each: of the catalog's
    joins as they are now, and not the nearest alone, which are compared without being asked
    about (_several)."""
    away = nearest(snapshot) if asked else {}
    found: dict[frozenset[tuple[str, ...]], list[Chain]] = {}
    for ways in asked:
        if len(ways) < 2 or not all(way and joins.keys() >= set(way) for way in ways):
            continue
        chains = [tuple(joins[i] for i in way) for way in ways]
        ends = {(chain[0].child_table, chain[-1].parent_table) for chain in chains}
        start, goal = min(ends)
        hops, _ = away.get(start, {}).get(goal, (0, 0))
        if len(ends) == 1 and {start, goal} <= own and any(len(c) != hops for c in chains):
            found.setdefault(frozenset(map(tuple, ways)), chains)
    return list(found.values())


def read_ways(
    snapshot: KnowledgeSnapshot,
    chains: Sequence[Chain],
    query_within: Callable[[int], Callable[[str], QueryResult]],
    budget_bytes: int,
    *,
    time_left: Callable[[], float] = lambda: math.inf,
    read_on: date | None = None,
) -> tuple[SameRows | None, SameRowsRead]:
    """Whether the relationships a question is between, of as many joins each or not, take every
    row to one row, and how the read ended: one fact of them all, or none, since one that goes
    elsewhere leaves the question. Read as a publish reads those of two tables (module doc)."""
    budget = ReadBudget(budget_bytes, query_within)
    return _of_all(snapshot, chains, budget, {}, time_left, read_on or today())


def _of_all(
    snapshot: KnowledgeSnapshot,
    chains: Sequence[Chain],
    budget: ReadBudget,
    done: dict[str, tuple[Counts, SameRowsRead]],
    time_left: Callable[[], float],
    day: date,
) -> tuple[SameRows | None, SameRowsRead]:
    compared = [(chain,) for chain in chains]
    read = SameRowsRead(
        table=chains[0][0].child_table, other_table=chains[0][-1].parent_table, paths=len(chains)
    )
    named = Counter(join.id for join in snapshot.joins)
    if (
        not all(_read_alone(snapshot, named, chain) for chain in chains)
        or len({_codes_met(chain) for chain in chains}) > 1
    ):
        return None, read.model_copy(update={"outcome": "same_rows.refused"})
    counts, read = _read(snapshot, compared, budget, done, time_left)
    if not counts:
        return None, read
    found = _facts(snapshot, compared, counts)
    read = read.model_copy(update={"outcome": _outcome(compared, counts, found)})
    of_all = next((fact for fact in found if len(fact.paths) == len(chains)), None)
    if of_all is None:
        return None, read
    return of_all.model_copy(update={"read_on": day}), read


def never_read(snapshot: KnowledgeSnapshot) -> dict[str, int]:
    """By source, how many pairs of its tables several relationships go between that no read
    has compared: knowledge from before they were read (application/knowledge/readiness.py),
    or a source one publish had no time to read whole."""
    source = {t.id: t.source_id for t in snapshot.tables}
    return dict(
        Counter(
            source[start]
            for start, goal in _several(snapshot, set(source))
            if snapshot.same_rows_read.get(source[start]) != VERSION
            and _compared(snapshot, snapshot.same_rows, start, goal)
        )
    )


def _several(snapshot: KnowledgeSnapshot, own: set[str]) -> list[tuple[str, str]]:
    """The two tables of each pair that several shortest chains of joins go between, the
    closest first."""
    found = [
        (hops, start, goal)
        for start, away in nearest(snapshot).items()
        for goal, (hops, ways) in away.items()
        if ways > 1 and {start, goal} <= own
    ]
    return [(start, goal) for _, start, goal in sorted(found)]


def _compared(
    snapshot: KnowledgeSnapshot, facts: list[SameRows], start: str, goal: str
) -> list[list[tuple[Chain, ...]]]:
    """The relationships between two tables that `facts` do not say are one and that can be
    compared, two or more together: whose joins' columns alone settle the row met, and which
    meet the other table's rows by one group of its codes."""
    named = Counter(join.id for join in snapshot.joins)
    under: dict[tuple[tuple[str, str], ...], list[tuple[Chain, ...]]] = {}
    for group in relationships(snapshot.model_copy(update={"same_rows": facts}), start, goal):
        chain = standing_for(snapshot, group)
        if _read_alone(snapshot, named, chain):
            under.setdefault(_codes_met(chain), []).append(group)
    return [compared for compared in under.values() if len(compared) > 1]


def _read_alone(snapshot: KnowledgeSnapshot, named: Mapping[str, int], chain: Chain) -> bool:
    """Whether the columns of a chain's joins alone tell the row each row meets by it."""
    # Two joins under one id are not told apart by a path, which names its joins by it.
    return not in_part(snapshot, chain) and all(
        named[join.id] == 1 and _settled(snapshot, join) for join in chain
    )


def _codes_met(chain: Chain) -> tuple[tuple[str, str], ...]:
    """The group of the other table's codes a chain meets its rows by: two meet one by one."""
    return tuple(sorted(chain[-1].parent_conditions))


def _settled(snapshot: KnowledgeSnapshot, join: JoinKnowledge) -> bool:
    """Whether the join's columns alone settle which parent row a row meets, by values that
    are one key where they are equal."""
    child, parent = snapshot.table(join.child_table), snapshot.table(join.parent_table)
    mine, theirs = ({c.name: c.type for c in t.columns} for t in (child, parent))
    return (
        child.source_id == parent.source_id
        and not join.aligned_on
        and not join.parent_repeats
        and not parent.temporal_partition_keys
        and not parent.latest_partition
        and all(comparison_supported(mine.get(c, ""), theirs.get(p, "")) for c, p in join.pairs)
    )


def _read(
    snapshot: KnowledgeSnapshot,
    compared: Sequence[tuple[Chain, ...]],
    budget: ReadBudget,
    done: dict[str, tuple[Counts, SameRowsRead]],
    time_left: Callable[[], float],
) -> tuple[Counts, SameRowsRead]:
    """What following every row along each of the relationships counted; [] and why where
    they were not read."""
    chains = [standing_for(snapshot, group) for group in compared]
    start, goal = chains[0][0].child_table, chains[0][-1].parent_table
    read = SameRowsRead(table=start, other_table=goal, paths=len(chains))
    if len(chains) > MOST:
        return [], read.model_copy(update={"outcome": "same_rows.many"})
    try:
        bound = [join_path(snapshot, start, goal, via=[j.id for j in c]) for c in chains]
    except PlanRefusal as refused:
        # One of them the plan itself would not follow (measured under an earlier contract).
        return [], read.model_copy(update={"outcome": "same_rows.refused", "reason": refused.code})
    sql = counts_query(snapshot, bound)
    key = hashlib.sha256(f"{VERSION}|{sql}".encode()).hexdigest()
    if key in done:
        return done[key]
    if time_left() <= 0:
        return [], read.model_copy(update={"outcome": TIME_SPENT})
    done[key] = _counted(snapshot, sql, read, budget)
    return done[key]


def _counted(
    snapshot: KnowledgeSnapshot, sql: str, read: SameRowsRead, budget: ReadBudget
) -> tuple[Counts, SameRowsRead]:
    if budget.spent:
        return [], read.model_copy(update={"outcome": "same_rows.over_budget"})
    if snapshot.table(read.table).temporal_partition_keys and budget.note(
        upper_bound(snapshot, sql)
    ):
        return [], read.model_copy(update={"outcome": "same_rows.over_bound"})
    try:
        result = budget.run(sql)
    except QueryFailed as error:
        return [], read.model_copy(
            update={
                "scanned_bytes": error.scanned_bytes or None,
                "outcome": "same_rows.failed",
                "reason": str(error)[:300],
            }
        )
    counts = [int(v or 0) for v in result.rows[0]]
    return counts, read.model_copy(
        update={"rows": counts[0], "scanned_bytes": result.scanned_bytes}
    )


def counts_query(snapshot: KnowledgeSnapshot, chains: Sequence[Sequence[BoundJoin]]) -> str:
    """Every row of the table followed along each chain, counted (Counts).

    The table is read once, its rows of one key together, and each chain's parents once each,
    a parent's rows of one key together with how many they are. They are joined by the
    comparisons the plan joins by (plan/lower_rows._join_on): typed values, never text."""
    first = snapshot.table(chains[0][0].child)
    # What tells a row of the other table: the columns each chain meets it by.
    ends = sorted({theirs for chain in chains for _, theirs in chain[-1].pairs})
    keys = [column(None, c) for c in sorted({c for chain in chains for c, _ in chain[0].pairs})]
    grouped = select(*(aliased(k, f"v_{k.name}") for k in keys), aliased(fragment("count(*)"), "n"))
    grouped = grouped.from_(table_ref(first.database, first.name)).group_by(*keys)
    query = exp.Select().from_(subquery(grouped, "s"))
    missing: list[exp.Expr] = []
    repeats: list[exp.Expr] = []
    told: list[list[exp.Expr]] = []
    for at, chain in enumerate(chains):
        child, held = "s", []
        for step, join in enumerate(chain):
            parent = f"p{at}_{step}"
            onward = ends if join is chain[-1] else [c for c, _ in chain[step + 1].pairs]
            on = equalities([(f"v_{c}", f"k_{p}") for c, p in join.pairs], child, parent)
            query = query.join(
                subquery(_parent_rows(join, onward), parent), on=all_of(on), join_type="left"
            )
            held.append(column(parent, "n"))
            child = parent
        missing.append(exp.Is(this=held[-1], expression=exp.Null()))
        repeats.append(any_of([fragment("coalesce(:n, 1) > 1", n=n) for n in held]))
        told.append([column(child, f"v_{c}") for c in ends])
    counts = [fragment("sum(s.n)")]
    for at, chain in enumerate(chains):
        none = missing[at]
        key = [told[at][ends.index(p)] for _, p in chain[-1].pairs]
        row = key[0] if len(key) == 1 else exp.func("ROW", *(k.copy() for k in key))
        counts += [
            fragment("sum(CASE WHEN :none THEN 0 ELSE s.n END)", none=none),
            fragment("count(DISTINCT CASE WHEN NOT :none THEN :row END)", none=none, row=row),
        ]
    for one, other in combinations(range(len(chains)), 2):
        # The row the first meets by its key, and that key of the row the other meets.
        met = [ends.index(p) for _, p in chains[one][-1].pairs]
        equal = all_of([exp.EQ(this=told[one][i], expression=told[other][i]) for i in met])
        counts.append(
            fragment(
                "sum(CASE WHEN NOT (:twice OR :again) AND ((:none AND :neither) OR"
                " (NOT :none AND NOT :neither AND :equal)) THEN 0 ELSE 1 END)",
                twice=repeats[one],
                again=repeats[other],
                none=missing[one],
                neither=missing[other],
                equal=equal,
            )
        )
    return render(query.select(*(aliased(c, f"c{i}") for i, c in enumerate(counts))))


def _parent_rows(join: BoundJoin, onward: Sequence[str]) -> exp.Select:
    """A parent's rows under the join's conditions, those of one key together: the key, how
    many rows hold it, and the columns read on from there (one row's, where one holds it)."""
    keys = [column(None, p) for p in dict.fromkeys(p for _, p in join.pairs)]
    rows = select(
        *(aliased(k, f"k_{k.name}") for k in keys),
        aliased(fragment("count(*)"), "n"),
        *(aliased(fragment("min(:c)", c=column(None, c)), f"v_{c}") for c in dict.fromkeys(onward)),
    ).from_(table_ref(join.parent.database, join.parent.name))
    under = [
        exp.EQ(this=column(None, c), expression=typed(kind, value))
        for c, value, kind in join.parent_conditions
    ]
    return (rows.where(all_of(under)) if under else rows).group_by(*keys)


def _facts(
    snapshot: KnowledgeSnapshot, compared: Sequence[tuple[Chain, ...]], counts: Counts
) -> list[SameRows]:
    """The relationships that reach one row from every row, those of one row together."""
    pairs = combinations(range(len(compared)), 2)
    apart = dict(zip(pairs, counts[1 + 2 * len(compared) :], strict=True))
    found, left = [], list(range(len(compared)))
    while left:
        one = [i for i in left if i == left[0] or not apart[left[0], i]]
        met, reached = counts[1 + 2 * one[0] : 3 + 2 * one[0]]
        if len(one) > 1 and reached >= LOW_CARDINALITY:
            chains = [chain for i in one for chain in compared[i]]
            found.append(
                SameRows(
                    table=chains[0][0].child_table,
                    other_table=chains[0][-1].parent_table,
                    paths=[[join.id for join in chain] for chain in chains],
                    read=[reads(chain) for chain in chains],
                    rows=counts[0],
                    met=met,
                    held=held(snapshot, chains),
                )
            )
        left = [i for i in left if i not in one]
    return found


def _outcome(compared: Sequence[tuple[Chain, ...]], counts: Counts, found: list[SameRows]) -> str:
    if any(counts[1 + 2 * len(compared) :]):
        return "apart"
    return "same" if found else "same_rows.few"


def held(snapshot: KnowledgeSnapshot, chains: Sequence[Chain]) -> str:
    """What the tables on the chains hold: their files (TableKnowledge.files_digest), read as
    the types their columns are given now, by this way of reading them; "" where one's files
    are not known."""
    ids = sorted({t for c in chains for j in c for t in (j.child_table, j.parent_table)})
    tables = [snapshot.table(t) for t in ids]
    if not all(t.files_digest for t in tables):
        return ""
    said = [[t.files_digest, sorted((c.name, c.type) for c in t.columns)] for t in tables]
    return hashlib.sha256(json.dumps([VERSION, said]).encode()).hexdigest()[:16]


def _carried(
    published: Sequence[SameRows],
    snapshot: KnowledgeSnapshot,
    joins: Mapping[str, JoinKnowledge],
    start: str,
    goal: str,
) -> list[SameRows]:
    """What was `published` before of two tables and still stands: every join of its paths as it
    was (`joins`: the snapshot's by their ids), and every table on them holding the files it
    held."""
    found = []
    for fact in published:
        if (fact.table, fact.other_table) == (start, goal) and fact.held:
            chains = as_read(snapshot, fact, joins)
            if len(chains) == len(fact.paths) and held(snapshot, chains) == fact.held:
                found.append(fact)
    return found
