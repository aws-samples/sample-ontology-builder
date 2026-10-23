"""A table's row rules are worked out once per snapshot where many metrics' SQL is written
(the direct catalog, a publish's checks), over one entity graph; the SQL is the same as
when each metric works its table's rules out alone. Without it, writing every metric's
SQL walked every table and join once per metric: metrics x tables x joins."""

import sys
from pathlib import Path

import pytest

from core.analysis.athena import QueryResult
from core.knowledge import sql as rules
from core.knowledge.sql import metric_sql, row_rules, with_row_rules
from core.knowledge.verify import verify_metrics
from core.query import direct

sys.path.insert(0, str(Path(__file__).parent))
from oracle.generator import RandomChooser, world

SEEDS = range(200)


def written(snapshot, metric) -> str:
    try:
        return metric_sql(snapshot, metric)
    except Exception as error:  # a metric the SQL cannot be written for: the same refusal
        return f"{type(error).__name__}: {error}"


@pytest.mark.parametrize("seed", SEEDS)
def test_rules_worked_out_once_are_the_rules_each_table_works_out_alone(seed):
    snapshot = world(RandomChooser(seed)).snapshot
    ruled = with_row_rules(snapshot)

    for table in snapshot.tables:
        assert row_rules(ruled, table) == row_rules(snapshot, table)
    for metric in snapshot.metrics:
        assert written(ruled, metric) == written(snapshot, metric)


def ruled_worlds():
    """Generated worlds with rules to inherit: a rule of a table that others refer to."""
    for seed in SEEDS:
        snapshot = world(RandomChooser(seed)).snapshot
        if any(row_rules(snapshot, t).inherited for t in snapshot.tables):
            yield snapshot


def test_the_generated_worlds_include_rules_passed_down():
    # The equivalence above is only as good as what it covers.
    assert sum(1 for _ in ruled_worlds()) >= 20


class _Made(list):
    """The graphs worked out; cleared with what was kept, so the next is counted."""

    def clear(self) -> None:
        super().clear()
        rules._RULES_KEPT.clear()


@pytest.fixture
def graphs(monkeypatch):
    """How often the entity graph is worked out (none kept from an earlier test)."""
    rules._RULES_KEPT.clear()
    made = _Made()
    of = rules._EntityGraph.of

    def counted(snapshot):
        made.append(snapshot)
        return of(snapshot)

    monkeypatch.setattr(rules._EntityGraph, "of", staticmethod(counted))
    return made


def test_the_direct_catalog_works_the_rules_out_once_for_all_its_metrics(graphs):
    snapshot = next(ruled_worlds())
    assert len(snapshot.metrics) > 1
    graphs.clear()  # finding the world worked some out

    direct.catalog(snapshot)

    assert len(graphs) == 1


def test_a_publish_checks_its_metrics_on_rules_worked_out_once_and_returns_none_of_them(
    graphs,
):
    snapshot = next(ruled_worlds())
    graphs.clear()  # finding the world worked some out

    checked = verify_metrics(snapshot, lambda sql: QueryResult(["n"], [["1"]], 0))

    assert len(graphs) == 1
    # The rules are for writing SQL from: a snapshot whose tables change next (a key
    # verified) must work its own out.
    assert checked._row_rules is None


def test_a_persons_view_keeps_the_rules_worked_out_on_the_whole_knowledge():
    snapshot = next(ruled_worlds())
    view = snapshot.model_copy()
    view._row_rules = {}

    assert with_row_rules(view) is view
