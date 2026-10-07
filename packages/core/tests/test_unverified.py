"""A check the engine turned away (QueryFailed.transient, after retrying) is no verdict:
the metric or table says it as `unverified`, and carry_unverified holds the previous
version's finding for it (a metric's verdict for the same SQL, a key, unique sets, date
lags, an applied exclusion) until the next analysis counts it. With none to hold, the
metric is invalid saying why; a failure of the query itself is its verdict, as before."""

import sys
from pathlib import Path

from knoria_core.analysis.athena import QueryFailed, QueryResult
from knoria_core.analysis.lag import measure_lags
from knoria_core.analysis.profile import PartitionPin, TableProfile
from knoria_core.knowledge.model import Filter, MetricKnowledge, PartitionLag
from knoria_core.knowledge.verify import (
    UNVERIFIED,
    carry_unverified,
    unverified_counts,
    verify_exclusions,
    verify_keys,
    verify_metrics,
)

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, snapshot, table

BUSY = QueryFailed("TOO_MANY_REQUESTS: Rate exceeded")
BROKEN = QueryFailed("COLUMN_NOT_FOUND: line 1:8")


def sales(**extra):
    return table(
        "dw.sales",
        [
            column("base_dt", "string", "time", partition_key=True),
            column("paid_on", "date", "time"),
            column("line_id", "string", "identifier"),
            column("amt", "double", "measure"),
            column("is_test", "string", "attribute", excludes_rows_when="Y"),
        ],
        temporal_partition_keys=["base_dt"],
        latest_partition={"base_dt": "2026-08-03"},
        grain_columns=["line_id"],
        rows=1000,
        **extra,
    )


def revenue(**extra):
    return MetricKnowledge(
        id="dw.sales.revenue",
        name="revenue",
        label="매출",
        table="dw.sales",
        aggregation="sum",
        target_column="amt",
        time_column="paid_on",
        **extra,
    )


def failing(error, when=lambda sql: True):
    def query(sql):
        if when(sql):
            raise error
        return QueryResult(["n", "d"], [["10", "10"]], 0)

    return query


def test_a_plan_the_engine_turned_away_is_no_verdict_and_says_why():
    [metric] = verify_metrics(snapshot([sales()], metrics=[revenue()]), failing(BUSY)).metrics

    assert metric.status == "invalid" and metric.unverified == str(BUSY)
    # A code with the engine's reason, said in the reader's language by the web.
    assert metric.problems == [f"verify.unverified: {BUSY}"] and UNVERIFIED == "verify.unverified"


def test_a_plan_that_failed_for_itself_is_its_verdict_as_before():
    [metric] = verify_metrics(snapshot([sales()], metrics=[revenue()]), failing(BROKEN)).metrics

    assert metric.status == "invalid" and metric.unverified is None
    assert metric.problems[0].startswith("SQL 계획 실패")


def test_a_metric_turned_away_holds_the_previous_verdict_for_the_same_sql():
    previous = snapshot([sales()], metrics=[revenue()])
    fresh = verify_metrics(snapshot([sales()], metrics=[revenue()]), failing(BUSY))

    [held] = carry_unverified(fresh, previous).metrics

    assert held.status == "valid" and held.problems == [] and held.unverified


def test_a_metric_whose_sql_changed_holds_nothing_and_stays_invalid():
    previous = snapshot([sales()], metrics=[revenue()])
    changed = revenue(filters=[Filter(column="is_test", op="=", value="N")])
    fresh = verify_metrics(snapshot([sales()], metrics=[changed]), failing(BUSY))

    [held] = carry_unverified(fresh, previous).metrics

    assert held.status == "invalid" and held.problems[0].startswith(UNVERIFIED)


def test_a_key_the_engine_turned_away_holds_the_previous_key():
    previous = snapshot([sales(key_columns=["base_dt", "line_id"], key_verified=True)])
    fresh = verify_keys(snapshot([sales()]), failing(BUSY))
    assert fresh.table("dw.sales").key_verified is False
    assert "key" in fresh.table("dw.sales").unverified

    held = carry_unverified(fresh, previous).table("dw.sales")

    assert held.key_columns == ["base_dt", "line_id"] and held.key_verified


def test_a_key_counted_not_unique_is_its_verdict_and_holds_nothing():
    previous = snapshot([sales(key_columns=["base_dt", "line_id"], key_verified=True)])

    def repeating(sql):
        return QueryResult(["n", "d"], [["10", "3"]], 0)

    fresh = verify_keys(snapshot([sales()]), repeating)
    held = carry_unverified(fresh, previous).table("dw.sales")

    assert held.key_verified is False and held.unverified == {}


def test_an_exclusion_the_engine_turned_away_is_applied_as_the_previous_version_applied_it():
    applied = sales()
    applied.columns[-1] = applied.columns[-1].model_copy(update={"excluded_rows": 3})
    fresh = verify_exclusions(snapshot([sales()]), failing(BUSY))
    flag = fresh.table("dw.sales").columns[-1]
    # Not counted: a proposal, as with no version before it.
    assert flag.excludes_rows_when is None and flag.proposed_exclusion == "Y"
    assert "exclusion:is_test" in fresh.table("dw.sales").unverified

    held = carry_unverified(fresh, snapshot([applied])).table("dw.sales").columns[-1]

    assert held.excludes_rows_when == "Y" and held.excluded_rows == 3
    assert held.proposed_exclusion is None


def test_date_lags_the_engine_turned_away_hold_the_previous_ones():
    lag = PartitionLag(min_days=0, max_days=3, first="2026-07-21", last="2026-08-03", rows=280)
    previous = snapshot([sales(partition_lag={"paid_on": lag})])
    profile = TableProfile(
        database="dw",
        table="sales",
        status="profiled",
        partition=PartitionPin(
            values={"base_dt": "2026-08-03"},
            partition_count=2,
            first={"base_dt": "2026-08-02"},
            last={"base_dt": "2026-08-03"},
            temporal_keys=["base_dt"],
            recent=["2026-08-02", "2026-08-03"],
        ),
    )
    fresh = measure_lags(snapshot([sales()]), {"dw.sales": profile}, failing(BUSY))
    assert fresh.table("dw.sales").partition_lag == {}
    assert "partition_lag" in fresh.table("dw.sales").unverified

    held = carry_unverified(fresh, previous).table("dw.sales")

    assert held.partition_lag == {"paid_on": lag}


def test_a_first_analysis_holds_nothing_and_the_run_counts_what_was_turned_away():
    fresh = verify_keys(
        verify_metrics(snapshot([sales()], metrics=[revenue()]), failing(BUSY)), failing(BUSY)
    )

    assert carry_unverified(fresh, None) == fresh
    assert unverified_counts(fresh, {"dw.sales"}) == {"metrics": 1, "key": 1}
    assert unverified_counts(fresh, {"dw.other"}) == {}


# Joins: a relationship whose measuring the engine turned away is no verdict either.


def users():
    return table("dw.users", [column("user_id", "string", "identifier")], rows=10)


def orders(*names):
    return table(
        "dw.orders",
        [column(n, "string", "identifier") for n in names] or [column("user_id", "string")],
        rows=100,
    )


def joined():
    from test_query_semantics import join

    found = join("dw.orders", "dw.users", ("user_id", "user_id"))
    return found.model_copy(update={"id": "dw.orders->dw.users:user_id"})


def test_a_relationship_turned_away_is_said_on_its_child_table_not_failed():
    from datetime import UTC, datetime

    from knoria_core.analysis.link_relationships import Pair, Relationship
    from knoria_core.knowledge.assemble import assemble
    from knoria_core.sources.catalog import Catalog, Column, Table

    tables = [
        Table(database="dw", name=n, columns=[Column(name="user_id", type="string")])
        for n in ("orders", "users")
    ]
    turned_away = Relationship(
        child_table="dw.orders",
        parent_table="dw.users",
        pairs=[Pair(child="user_id", parent="user_id")],
        evidence=[],
        status="failed",
        turned_away=True,
        error=str(BUSY),
    )
    fresh = assemble(
        project_id="p",
        version=1,
        source_id="s",
        run_id="r",
        catalog=Catalog(captured_at=datetime.now(UTC), databases=["dw"], tables=tables),
        profiles={},
        relationships=[turned_away],
        interpretations={},
    )

    child = next(t for t in fresh.tables if t.id == "dw.orders")
    assert child.unverified == {"join:dw.orders->dw.users:user_id": str(BUSY)}
    assert fresh.joins == []


def test_a_join_turned_away_holds_the_previous_version_s_join():
    previous = snapshot([orders("user_id"), users()], joins=[joined()])
    fresh = snapshot(
        [
            orders("user_id").model_copy(update={"unverified": {f"join:{joined().id}": "busy"}}),
            users(),
        ]
    )

    held = carry_unverified(fresh, previous)

    assert [j.id for j in held.joins] == [joined().id]
    assert unverified_counts(held, {"dw.orders"}) == {"joins": 1}


def test_a_join_whose_columns_are_gone_holds_nothing():
    previous = snapshot([orders("user_id"), users()], joins=[joined()])
    fresh = snapshot(
        [
            orders("buyer_id").model_copy(update={"unverified": {f"join:{joined().id}": "busy"}}),
            users(),
        ]
    )

    assert carry_unverified(fresh, previous).joins == []
