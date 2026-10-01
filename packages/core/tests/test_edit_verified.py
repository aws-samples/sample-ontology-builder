"""A metric a person adds or redefines is held to an analysis's bar (verify.verify_edited):
a value its conditions name that the column is not seen to hold is flagged by the one
rule the analysis flags it by (analysis/unseen.py) and counted again; its SQL is planned;
one not done within the budget is unfinished. A plan (EXPLAIN) passes the firewall only
as the query it plans would."""

import time
from datetime import UTC, datetime

import pytest

from knoria_core.analysis.athena import QueryFailed, QueryResult
from knoria_core.analysis.interpret import Filter, profiled_values
from knoria_core.analysis.profile import ColumnProfile, ValueCount
from knoria_core.analysis.unseen import unseen_values
from knoria_core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)
from knoria_core.knowledge.verify import edited_metrics, verify_edited
from knoria_core.query.firewall import Refused, _planned, guard_sql, source_columns

PAY = TableKnowledge(
    id="g.pay", source_id="s", database="g", name="pay", role="event",
    columns=[
        ColumnKnowledge(name="uid", type="string", role="identifier"),
        ColumnKnowledge(name="channel", type="string", role="code", values=["web", "app"]),
    ],
)  # fmt: skip


def metric(*filters: Filter, name: str = "paid") -> MetricKnowledge:
    return MetricKnowledge(
        id=f"g.pay.{name}", name=name, label=name, table="g.pay", aggregation="count",
        target_column=None, filters=list(filters), time_column=None,
    )  # fmt: skip


def knowing(*metrics: MetricKnowledge) -> KnowledgeSnapshot:
    return KnowledgeSnapshot(
        project_id="p", version=1, created_at=datetime.now(UTC), analysis_runs=[],
        tables=[PAY], joins=[], code_domains=[], concepts=[], metrics=list(metrics),
    )  # fmt: skip


SHOP = Filter(column="channel", op="in", value=["web", "shop"])


def test_the_analysis_and_an_edit_flag_an_unseen_value_by_one_rule_alike():
    # The same values, as the profile lists them and as the knowledge holds them.
    profiled = {
        "channel": ColumnProfile(
            name="channel", type="string", non_null=2, distinct=2, values_complete=True,
            values=[ValueCount(value="web", count=1), ValueCount(value="app", count=1)],
        )
    }  # fmt: skip
    held = {c.name: set(c.values) for c in PAY.columns if c.values}
    by_profile = unseen_values([SHOP], lambda c: profiled_values(profiled, c))
    by_knowledge = unseen_values([SHOP], held.get)
    assert by_profile == by_knowledge == ["channel에 없는 값 'shop'"]
    # A range names no value, and a column not known whole flags none.
    assert unseen_values([Filter(column="channel", op=">", value="a")], held.get) == []
    assert unseen_values([Filter(column="uid", op="=", value="u9")], held.get) == []


def answering(rows: int, asked: list[str] | None = None):
    def query(sql: str) -> QueryResult:
        if asked is not None:
            asked.append(sql)
        return QueryResult(["n"], [[str(rows)]], 0)

    return lambda _metric: query


def test_an_edit_s_unseen_value_is_counted_again_and_its_sql_planned():
    before, after = knowing(), knowing(metric(SHOP))
    asked: list[str] = []
    none = verify_edited(before, after, answering(0, asked), budget_s=5)
    assert list(none.invalid) == ["g.pay.paid"]
    assert "최신 파티션에 없음" in none.invalid["g.pay.paid"][0]
    assert any(s.startswith("EXPLAIN ") for s in asked)
    assert any("'shop'" in s and "count(*)" in s.lower() for s in asked)
    # Rows hold it after all: the metric computes, and is verified.
    some = verify_edited(before, after, answering(3), budget_s=5)
    assert some.verified
    assert some.snapshot.metrics[0].status == "valid"


def test_only_what_the_edit_adds_or_redefines_is_verified():
    kept = metric()
    renamed = kept.model_copy(update={"label": "결제 건수"})
    assert edited_metrics(knowing(kept), knowing(renamed)) == []
    redefined = kept.model_copy(update={"aggregation": "count_distinct", "target_column": "uid"})
    assert [m.id for m in edited_metrics(knowing(kept), knowing(redefined))] == ["g.pay.paid"]


def test_a_check_turned_away_for_now_is_unverified_never_a_wrong_definition():
    def busy(_metric):
        def query(sql):
            raise QueryFailed("ThrottlingException: Rate exceeded", transient=True)

        return query

    verdict = verify_edited(knowing(), knowing(metric()), busy, budget_s=5)
    assert verdict.invalid == {} and list(verdict.unverified) == ["g.pay.paid"]


def test_a_verification_not_done_within_its_budget_is_unfinished_and_not_waited_for():
    def slow(_metric):
        def query(sql):
            time.sleep(2)
            return QueryResult(["n"], [["1"]], 0)

        return query

    started = time.monotonic()
    verdict = verify_edited(knowing(), knowing(metric()), slow, budget_s=0.2)
    assert verdict.unfinished == ["g.pay.paid"] and not verdict.verified
    assert time.monotonic() - started < 1.0


COLUMNS = source_columns(knowing(), "s")
COUNTED = 'SELECT count(*) FROM "g"."pay"'


@pytest.mark.parametrize(
    "sql, passes",
    [
        (f"EXPLAIN {COUNTED}", True),
        (f"explain {COUNTED}", True),
        (f"ExPlAiN\t{COUNTED}", True),
        (f"EXPLAIN\n{COUNTED}", True),
        (f"EXPLAIN /* plan */ {COUNTED}", True),
        (f"EXPLAIN WITH n AS ({COUNTED}) SELECT * FROM n", True),
        (f"EXPLAIN ANALYZE {COUNTED}", False),  # runs the query
        (f"EXPLAIN ANALYZE VERBOSE {COUNTED}", False),
        (f"EXPLAIN /* x */ ANALYZE {COUNTED}", False),  # a comment hides nothing
        (f"EXPLAIN -- x\nANALYZE {COUNTED}", False),
        (f"EXPLAIN (TYPE IO) {COUNTED}", False),  # options
        (f"EXPLAIN (FORMAT JSON) {COUNTED}", False),
        ("EXPLAIN DROP TABLE g.pay", False),
        (f"EXPLAIN EXPLAIN {COUNTED}", False),
        (f"EXPLAIN {COUNTED}; DROP TABLE g.pay", False),
        ('EXPLAIN SELECT \';\' FROM "g"."pay"; DROP TABLE g.pay', False),
        ("EXPLAIN", False),
        ('EXPLAIN SELECT * FROM "g"."elsewhere"', False),  # a table the source lacks
    ],
)
def test_a_plan_passes_the_firewall_only_as_the_query_it_plans_would(sql, passes):
    if passes:
        assert guard_sql(sql, COLUMNS, plan=True) == {"g.pay"}
    else:
        with pytest.raises(Refused):
            guard_sql(sql, COLUMNS, plan=True)
    # Only a verification asks for a plan: SQL anything else wrote is a query or refused.
    with pytest.raises(Refused):
        guard_sql(sql, COLUMNS)


@pytest.mark.parametrize(
    "sql",
    [
        f"EXPLAIN ANALYZE {COUNTED}",
        f"EXPLAIN ANALYZE VERBOSE {COUNTED}",
        f"EXPLAIN /* x */ ANALYZE {COUNTED}",
        f"EXPLAIN -- x\nANALYZE {COUNTED}",
        f"EXPLAIN (FORMAT JSON) {COUNTED}",
        f"EXPLAIN EXPLAIN {COUNTED}",
        f"EXPLAIN {COUNTED}; DROP TABLE g.pay",
    ],
)
def test_a_plan_that_runs_its_query_or_is_more_than_a_plan_is_none_by_its_own_reading(sql):
    # Refused by the plan's reading itself, not left to the query check refusing its rest.
    assert _planned(sql) is None
