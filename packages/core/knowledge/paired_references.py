"""A column that a join of two keys sets beside one whose reference is known.

A shelf is told by its number and its store: a delivery names one by both, and a shelf's store is
a row of the stores. The delivery's store is then one too, for the join sets the two side by side.
The link stage keeps that column as a pair to confirm where its name says nothing of the stores
(link_relationships.CODES_ALONE, LOW_CARDINALITY_PARENT: lists are lettered and numbered alike, so
the values alone cannot tell), and no reading asked it, since a join leaves from it already
(reference_readings.unsaid). The deliveries then reached a store's name through its shelf alone: one
of no shelf listed had no store, and a question of every store found no table registering them
(query/plan/roster.py), though each value of the column is a store's (2026-12-27: so in two of the
nine newest businesses, four columns of the seven left to confirm).

The structure says which table, and the values decide, as the link stage measured them over the
data (reference_readings.borne_out). Asked after the readings, so that a reference read of the one
column is the other's too. Where the column beside it refers to two tables, neither is taken.
"""

from collections import defaultdict
from collections.abc import Iterable

from core.analysis.link_relationships import Relationship
from core.knowledge.described_joins import one_key
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.reference_readings import UNSAID, joined_where_borne_out


def paired_references(snapshot: KnowledgeSnapshot) -> list[tuple[str, str, str]]:
    """(table, column, the table it refers to): each column kept with that table to confirm for
    what its name leaves unsaid, that a join of several keys sets beside one joined to it."""
    keys = {t.id: k.name for t in snapshot.tables if (k := one_key(t)) is not None}
    refers: dict[tuple[str, str], set[str]] = defaultdict(set)
    for j in snapshot.joins:
        if len(j.pairs) == 1 and not j.parent_conditions:
            [(child, parent)] = j.pairs
            if keys.get(j.parent_table) == parent:
                refers[j.child_table, child].add(j.parent_table)
    beside: dict[tuple[str, str], set[str]] = defaultdict(set)
    for j in snapshot.joins:
        if len(j.pairs) > 1 and not j.parent_conditions:
            for child, parent in j.pairs:
                beside[j.child_table, child] |= refers.get((j.parent_table, parent), set())
    return [
        (p.table, p.column, p.other_table)
        for p in snapshot.unconfirmed_pairs
        if p.reason in UNSAID
        and keys.get(p.other_table) == p.other_column
        and beside.get((p.table, p.column)) == {p.other_table}
        and (p.table, p.column) not in refers
    ]


def joined_as_paired(
    snapshot: KnowledgeSnapshot, relationships: Iterable[Relationship], source_id: str
) -> KnowledgeSnapshot:
    """The snapshot with each such column joined to the table it refers to, and no longer a pair
    to confirm (paired_references)."""
    return joined_where_borne_out(snapshot, relationships, paired_references(snapshot), source_id)
