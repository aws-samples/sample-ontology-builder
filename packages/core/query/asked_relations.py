"""A question of which relation a definition means, where the data leaves nothing to choose.

Two tables are often joined by several relations, and a document that says one number of both
seldom says by which. The model that reads it then asks (document_calculation, which_join), and
that is right wherever they lead to different rows. Where every one of them takes each row to the
same row, whatever its owner would answer computes the same: the question holds back a
calculation that is already told (2026-12-26: of 403 definitions of 18 databases, four written
whole were let go for it alone).

So the reader writes the relations it asks between by their joins (CalculationLack.ways), and
code looks whether they are one, the relation the calculation itself is read by among them. That
is told by what was read of every row, never by how many rows meet or by how short a way is: by
the analysis (KnowledgeSnapshot.same_rows), or for this question, of ways the analysis did not
compare (knowledge.same_rows.read_ways, given as `read`). The question stands where one row parts
them, where they were not read, and where what it is between is no relation the calculation could
be read by:

- a way that is not the catalog's, or goes from a row to many of another table: which of those is
  meant is another question;
- ways of two ends each, or between tables the calculation reads both of and relates by others;
- one way alone: what it is asked against is not said.

Two tables of one row each for each other are joined both ways round, by the same columns, and a
reader names either for a step of a way, or for the whole of it: it is the relation of those
columns, read the way the others go on (`_onward`). Two ways that are one so leave nothing to
choose, whatever the rows say.

A calculation of one of the two tables alone ("the last detection of an account" is the latest day
of the detections) relates it to the other by none of them: the question is by which its rows are
met with the thing it is told of, and what leaves nothing to choose of that is the same.

What was settled so is kept with the calculation (SettledRelation), what was read for it too, and
asked again of each knowledge it is given on (`stand`): rows that come later may part them. What
was read for it says no more than an analysis would: it holds until the next one, which reads
them again and keeps what it finds in the knowledge (same_rows.measure_same_rows's `asked`), and
for no one who may see a part of the rows alone.
"""

from collections.abc import Callable, Iterable, Mapping, Sequence, Set

from core.knowledge.document_definitions import (
    CalculationLack,
    DocumentDefinition,
    SettledRelation,
)
from core.knowledge.model import JoinKnowledge, KnowledgeSnapshot, SameRows
from core.query.plan.errors import PlanRefusal
from core.query.plan.resolve_tables import join_path
from core.query.plan.same_rows import Chain, as_read, together

# The relations a calculation reads another table by, each the ids of its joins, by the table
# whose rows are read and the other.
type ReadBy = Mapping[tuple[str, str], Set[tuple[str, ...]]]
# Follows every row of a table along several ways to another: the one fact of them all where
# they take each to one row, else None.
type ReadRows = Callable[[Sequence[Chain]], SameRows | None]


def settled(
    snapshot: KnowledgeSnapshot,
    lack: CalculationLack,
    read_by: ReadBy,
    read: ReadRows | None = None,
    tables: Set[str] = frozenset(),
) -> SettledRelation | None:
    """What a question of which relation is meant comes to where each it is between takes every
    row to one row; None where it stands. `read`: reads the rows of those the knowledge says
    nothing of; none given, they are not read. `tables`: those the calculation reads."""
    if lack.why != "which_join":
        return None
    if (chains := _between(snapshot, lack.ways, read_by, tables)) is None:
        return None
    known = one_row(snapshot, chains)
    fact = None if known or read is None else read(chains)
    if not known and fact is None:
        return None
    return SettledRelation(
        name=lack.name,
        asks=lack.asks,
        ways=[[join.id for join in chain] for chain in chains],
        fact=fact,
        analysis=_analysis(snapshot) if fact is not None else "",
    )


def ways_asked(definitions: Iterable[DocumentDefinition]) -> list[list[list[str]]]:
    """The ways each question is between that these definitions are held beside: those the next
    analysis is to read, whatever it finds of the joins between the nearest tables."""
    return [q.ways for d in definitions if d.calculation for q in d.calculation.settled]


def read_for(
    snapshot: KnowledgeSnapshot, definitions: Iterable[DocumentDefinition]
) -> list[SameRows]:
    """What was read for the questions of these definitions since the analysis `snapshot` holds:
    known already, so not read again for another's."""
    questions = [q for d in definitions if d.calculation for q in d.calculation.settled]
    return [fact for question in questions for fact in _since(snapshot, question)]


def one_of(
    snapshot: KnowledgeSnapshot, facts: Iterable[SameRows], chains: Sequence[Chain]
) -> SameRows | None:
    """The fact that holds each of the ways, their joins as they were when it was read."""
    ways = {tuple(join.id for join in chain) for chain in chains}
    return next(
        (
            fact
            for fact in facts
            if ways <= {tuple(join.id for join in chain) for chain in as_read(snapshot, fact)}
        ),
        None,
    )


def stand(
    snapshot: KnowledgeSnapshot, questions: Sequence[SettledRelation], read_by: ReadBy
) -> bool:
    """Whether what settled each question does on `snapshot` too, of its relations as they are
    now. One the catalog no longer has is none to choose; one that goes to many rows now is, and
    so is one the calculation is read by now that was not asked about."""
    return all(_stands(snapshot, question, read_by) for question in questions)


def _stands(snapshot: KnowledgeSnapshot, question: SettledRelation, read_by: ReadBy) -> bool:
    joins = {join.id: join for join in snapshot.joins}
    chains: dict[tuple[str, ...], Chain] = {}
    for way in question.ways:
        if joins.keys() >= set(way):
            if (chain := _chain(snapshot, joins, way)) is None:
                return False
            chains[tuple(way)] = chain
    # What the calculation relates the two by: of one that reads the one table alone, nothing.
    ends = {_ends(chain) for chain in chains.values()}
    met = [by for two, by in read_by.items() if two in ends]
    now = {way for by in met for way in by}
    if not chains or not now <= chains.keys() or (met and not now):
        return False
    return one_row(snapshot, [*chains.values()], _since(snapshot, question))


def _since(snapshot: KnowledgeSnapshot, question: SettledRelation) -> list[SameRows]:
    """What was read for a question itself, while the knowledge is of the analysis it was read
    beside. None of it on a view of a part of the rows (`_scoped`): a row kept from someone may
    be the one that one of the ways goes through."""
    fact = question.fact
    return (
        [fact]
        if fact is not None and not snapshot._scoped and question.analysis == _analysis(snapshot)
        else []
    )


def _analysis(snapshot: KnowledgeSnapshot) -> str:
    """The latest analysis of the knowledge: what is said of its rows was read by then."""
    return snapshot.analysis_runs[-1] if snapshot.analysis_runs else ""


def _between(
    snapshot: KnowledgeSnapshot,
    ways: Sequence[Sequence[str]],
    read_by: ReadBy,
    tables: Set[str],
) -> list[Chain] | None:
    """The relations a question is between, those the calculation reads the same two tables by
    first; None where they are not the catalog's between those two, or one alone. Asked from
    the other table's side, they are the same ones the other way round, where the catalog has
    them so. One that was written from its two ends is one, and all there is to choose."""
    joins = {join.id: join for join in snapshot.joins}
    asked = [_chain(snapshot, joins, _onward(snapshot, joins, way)) for way in ways]
    chains = [chain for chain in asked if chain is not None]
    if not chains or len(chains) < len(asked):
        return None
    start, goal = ends = _ends(chains[0])
    if ends not in read_by and (goal, start) in read_by:
        ends = goal, start
    # Of tables it relates by none of them, one it reads and one it does not.
    if ends not in read_by and len({start, goal} & tables) != 1:
        return None
    turned = [
        chain if _ends(chain) == ends else _turned(snapshot, joins, chain) for chain in chains
    ]
    chains = [chain for chain in turned if chain is not None and _ends(chain) == ends]
    own = [_chain(snapshot, joins, way) for way in sorted(read_by.get(ends, ()))]
    if len(chains) < len(turned) or None in own or (ends in read_by and not own):
        return None
    each = {tuple(join.id for join in chain): chain for chain in (*own, *chains) if chain}
    return list(each.values()) if len({*map(tuple, ways)}) > 1 or len(each) > 1 else None


def _ends(chain: Chain) -> tuple[str, str]:
    """The table a way goes from and the one it comes to."""
    return chain[0].child_table, chain[-1].parent_table


def _chain(
    snapshot: KnowledgeSnapshot, joins: Mapping[str, JoinKnowledge], way: Sequence[str]
) -> Chain | None:
    """The joins of a way, where a calculation could be read by them (resolve_tables.join_path):
    each from a row to one row of the next table, through no table twice."""
    if not way or not joins.keys() >= set(way):
        return None
    chain = tuple(joins[ident] for ident in way)
    through = [chain[0].child_table, *(join.parent_table for join in chain)]
    if len(set(through)) < len(through):
        return None
    try:
        join_path(snapshot, through[0], through[-1], via=list(way))
    except PlanRefusal:
        return None
    return chain


def _onward(
    snapshot: KnowledgeSnapshot, joins: Mapping[str, JoinKnowledge], way: Sequence[str]
) -> list[str]:
    """A way as it goes on from one table to the next: a join the reader names from its other
    end is the relation it is, by the catalog's own join that way round. As it was written where
    there is none."""
    steps = [joins[ident] for ident in way if ident in joins]
    if len(steps) < len(way) or len(steps) < 2:
        return list(way)
    first, second = steps[:2]
    met = {second.child_table, second.parent_table}
    here = first.child_table if first.parent_table in met else first.parent_table
    onward = []
    for join in steps:
        ident = join.id if join.child_table == here else _other_way(snapshot, join)
        if ident is None:
            return list(way)
        onward.append(ident)
        here = joins[ident].parent_table
    return onward


def _other_way(snapshot: KnowledgeSnapshot, join: JoinKnowledge) -> str | None:
    """The catalog's own join of the same columns the other way round: of a row to many of
    another table there is none, nor of one to those of a condition alone, which the other rows
    are not met by."""
    same = [
        other.id
        for other in snapshot.joins
        if (other.child_table, other.parent_table) == (join.parent_table, join.child_table)
        and sorted((p, c) for c, p in other.pairs) == sorted(join.pairs)
        and not join.parent_conditions
    ]
    return min(same, default=None)


def _turned(
    snapshot: KnowledgeSnapshot, joins: Mapping[str, JoinKnowledge], chain: Chain
) -> Chain | None:
    """A way from its other end, where each of its joins has another way round (_other_way)."""
    back = [_other_way(snapshot, join) for join in reversed(chain)]
    return _chain(snapshot, joins, [ident for ident in back if ident]) if all(back) else None


def one_row(
    snapshot: KnowledgeSnapshot, chains: Sequence[Chain], since: Sequence[SameRows] = ()
) -> bool:
    """Whether each of the ways, all between the same two tables, was read to take every row to
    the same row: together, in one fact of the knowledge or of those read `since`, or, of as
    many joins each, by what was read of them and of their stretches."""
    if len(chains) == 1:
        return True
    if len({len(chain) for chain in chains}) == 1 and len(together(snapshot, chains)) == 1:
        return True
    return one_of(snapshot, [*snapshot.same_rows, *since], chains) is not None
