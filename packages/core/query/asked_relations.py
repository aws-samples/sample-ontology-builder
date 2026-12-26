"""A question of which relation a definition means, where the data leaves nothing to choose.

Two tables are often joined by several relations, and a document that says one number of both
seldom says by which. The model that reads it then asks (document_calculation, which_join), and
that is right wherever they lead to different rows. Where every one of them takes each row to the
same row, whatever its owner would answer computes the same: the question holds back a
calculation that is already told (2026-12-26: of 403 definitions of 18 databases, four written
whole were let go for it alone).

So the reader writes the relations it asks between by their joins (CalculationLack.ways), and
code looks whether they are one, the relation the calculation itself is read by among them. That
is told by what the analysis read of every row (KnowledgeSnapshot.same_rows), never by how many
rows meet or by how short a way is. The question stands where one row parts them, where nothing
was read of them, and where what it is between is no relation the calculation could be read by:

- a way that is not the catalog's, or goes from a row to many of another table: which of those is
  meant is another question;
- ways between other tables than the calculation relates, or of two ends each;
- one way alone: what it is asked against is not said.

What was settled so is kept with the calculation (SettledRelation) and asked again of each
knowledge it is given on (`stand`): rows that come later may part them.
"""

from collections.abc import Mapping, Sequence, Set

from core.knowledge.document_definitions import CalculationLack, SettledRelation
from core.knowledge.model import JoinKnowledge, KnowledgeSnapshot
from core.query.plan.errors import PlanRefusal
from core.query.plan.resolve_tables import join_path
from core.query.plan.same_rows import Chain, reads, together

# The relations a calculation reads another table by, each the ids of its joins, by the table
# whose rows are read and the other.
type ReadBy = Mapping[tuple[str, str], Set[tuple[str, ...]]]


def settled(
    snapshot: KnowledgeSnapshot, lack: CalculationLack, read_by: ReadBy
) -> SettledRelation | None:
    """What a question of which relation is meant comes to where each it is between takes every
    row to one row; None where it stands."""
    if lack.why != "which_join" or (chains := _between(snapshot, lack.ways, read_by)) is None:
        return None
    if not _one_row(snapshot, chains):
        return None
    return SettledRelation(
        name=lack.name,
        asks=lack.asks,
        ways=[[join.id for join in chain] for chain in chains],
        read=[reads(chain) for chain in chains],
    )


def stand(
    snapshot: KnowledgeSnapshot, questions: Sequence[SettledRelation], read_by: ReadBy
) -> bool:
    """Whether what settled each question does on `snapshot` too. A relation it no longer has
    is none to choose; one whose joins read otherwise now is not the one that was asked about,
    nor is one the calculation is read by now and was not then."""
    return all(_stands(snapshot, question, read_by) for question in questions)


def _stands(snapshot: KnowledgeSnapshot, question: SettledRelation, read_by: ReadBy) -> bool:
    joins = {join.id: join for join in snapshot.joins}
    chains: dict[tuple[str, ...], Chain] = {}
    for way, read in zip(question.ways, question.read, strict=False):
        if joins.keys() >= set(way):
            if (chain := _chain(snapshot, joins, way)) is None or reads(chain) != read:
                return False
            chains[tuple(way)] = chain
    now = {
        way
        for (start, goal), by in read_by.items()
        for way in by
        if any((c[0].child_table, c[-1].parent_table) == (start, goal) for c in chains.values())
    }
    return bool(now) and now <= chains.keys() and _one_row(snapshot, list(chains.values()))


def _between(
    snapshot: KnowledgeSnapshot, ways: Sequence[Sequence[str]], read_by: ReadBy
) -> list[Chain] | None:
    """The relations a question is between, those the calculation reads the same two tables by
    first; None where they are not the catalog's between those two, or one alone. Asked from
    the other table's side, they are the same ones the other way round, where the catalog has
    them so."""
    joins = {join.id: join for join in snapshot.joins}
    asked = [_chain(snapshot, joins, way) for way in ways]
    chains = [chain for chain in asked if chain is not None]
    ends = {(chain[0].child_table, chain[-1].parent_table) for chain in chains}
    if len(chains) < len(asked) or len(ends) != 1:
        return None
    [(start, goal)] = ends
    if (start, goal) not in read_by and (goal, start) in read_by:
        turned = [_turned(snapshot, joins, chain) for chain in chains]
        chains = [chain for chain in turned if chain is not None]
        if len(chains) < len(turned):
            return None
        start, goal = goal, start
    own = [_chain(snapshot, joins, way) for way in sorted(read_by.get((start, goal), ()))]
    if not own or None in own:
        return None
    each = {tuple(join.id for join in chain): chain for chain in (*own, *chains) if chain}
    return list(each.values()) if len(each) > 1 else None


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


def _turned(
    snapshot: KnowledgeSnapshot, joins: Mapping[str, JoinKnowledge], chain: Chain
) -> Chain | None:
    """A way from its other end, each of its joins the catalog's own of the same columns the
    other way round: of a row to many of another table there is none."""
    back = []
    for join in reversed(chain):
        same = [
            other.id
            for other in snapshot.joins
            if (other.child_table, other.parent_table) == (join.parent_table, join.child_table)
            and sorted((p, c) for c, p in other.pairs) == sorted(join.pairs)
            and not (join.parent_conditions or other.parent_conditions)
        ]
        if not same:
            return None
        back.append(min(same))
    return _chain(snapshot, joins, back)


def _one_row(snapshot: KnowledgeSnapshot, chains: Sequence[Chain]) -> bool:
    """Whether the analysis read each of the ways, all between the same two tables, to take
    every row to the same row. Two of more joins than another are not told by what it read of
    the nearest."""
    if len(chains) == 1:
        return True
    return len({len(chain) for chain in chains}) == 1 and len(together(snapshot, chains)) == 1
