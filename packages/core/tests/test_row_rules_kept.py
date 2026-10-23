"""A knowledge's row rules are walked once, whatever copy of it a question reads them on
(its prompt, its compile, its probes and its guard each read a copy: a document's labels
added, a person's pick). Kept by what decides them, bound to the copy's own tables and
joins; walked again when any of that changes. A knowledge that excludes nothing walks
nothing (2026-10-23 eval S review: 0.15-0.45 s a walk on a 233-table project, several a
question)."""

import sys
from pathlib import Path

import pytest

from core.knowledge import sql as rules
from core.knowledge.sql import row_rules, with_row_rules

sys.path.insert(0, str(Path(__file__).parent))
from oracle.generator import RandomChooser, world

SEEDS = range(200)


class _Made(list):
    """The graphs worked out; cleared with what was kept, so the next is counted."""

    def clear(self) -> None:
        super().clear()
        rules._RULES_KEPT.clear()


@pytest.fixture
def graphs(monkeypatch):
    made = _Made()
    of = rules._EntityGraph.of

    def counted(snapshot):
        made.append(snapshot)
        return of(snapshot)

    monkeypatch.setattr(rules._EntityGraph, "of", staticmethod(counted))
    return made


def ruled_world():
    for seed in SEEDS:
        snapshot = world(RandomChooser(seed)).snapshot
        if any(row_rules(snapshot, t).inherited for t in snapshot.tables):
            return snapshot
    raise AssertionError("no generated world passes a rule down")


@pytest.mark.parametrize("seed", SEEDS)
def test_kept_rules_are_the_rules_a_fresh_walk_finds(seed):
    rules._RULES_KEPT.clear()
    snapshot = world(RandomChooser(seed)).snapshot
    graph = rules._EntityGraph.of(snapshot)
    for _ in range(2):  # walked, then kept
        ruled = with_row_rules(snapshot)
        for table in snapshot.tables:
            assert row_rules(ruled, table).inherited == rules._inherited(graph, table)


def test_a_copy_of_the_same_knowledge_walks_none_and_reads_its_own_tables(graphs):
    snapshot = ruled_world()
    graphs.clear()
    with_row_rules(snapshot)
    # A copy with a column labelled otherwise: the rules are the same, its objects its own.
    tables = [
        t.model_copy(update={"label": (t.label or t.name) + " (doc)"}) for t in snapshot.tables
    ]
    copy = snapshot.model_copy(update={"tables": tables})

    ruled = with_row_rules(copy)

    assert len(graphs) == 1
    own = {id(t) for t in copy.tables}
    inherited = [i for t in copy.tables for i in row_rules(ruled, t).inherited]
    assert inherited
    assert all(id(i.parent) in own and all(id(r) in own for r in i.read) for i in inherited)


def test_a_join_a_rule_is_walked_along_changed_walks_again(graphs):
    snapshot = ruled_world()
    graphs.clear()
    ruled = with_row_rules(snapshot)
    walked = next(i.join for t in snapshot.tables for i in row_rules(ruled, t).inherited)
    changed = snapshot.model_copy(update={"joins": [j for j in snapshot.joins if j is not walked]})

    ruled = with_row_rules(changed)

    assert len(graphs) == 2
    graph = rules._EntityGraph.of(changed)
    for table in changed.tables:
        assert row_rules(ruled, table).inherited == rules._inherited(graph, table)


def test_a_knowledge_that_excludes_nothing_walks_nothing(graphs):
    snapshot = ruled_world()
    tables = [
        t.model_copy(
            update={
                "columns": [c.model_copy(update={"excludes_rows_when": None}) for c in t.columns]
            }
        )
        for t in snapshot.tables
    ]
    plain = snapshot.model_copy(update={"tables": tables})
    graphs.clear()

    ruled = with_row_rules(plain)

    assert graphs == []
    assert all(row_rules(ruled, t).inherited == () for t in plain.tables)
