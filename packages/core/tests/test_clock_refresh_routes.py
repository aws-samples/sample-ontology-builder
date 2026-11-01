"""Executed retargets and lookup fallbacks consume their own refreshed partitions."""

import sys
from datetime import UTC, date, datetime
from pathlib import Path

from core.analysis.athena import QueryResult
from core.knowledge.model import TermKnowledge, TermRef
from core.query.answer import answer
from core.query.engines import ReplayEngine
from core.query.spec import Condition, Dimension, Measure, QuerySpec

sys.path.insert(0, str(Path(__file__).parents[2] / "application" / "tests"))
from test_family_partitions import JP, KR, amount, knowing
from test_outside_parts import named_known
from test_query_semantics import column

TODAY = date(2026, 11, 1)


def refreshed(known, dates, key):
    return known.model_copy(
        update={
            "tables": [
                table.model_copy(update={"latest_partition": {key: dates[table.id]}})
                if table.id in dates
                else table
                for table in known.tables
            ]
        }
    )


def test_a_saved_region_choice_executes_with_its_refreshed_partition():
    default = TermKnowledge(
        term="기본 지역",
        meaning="기본 조회 지역",
        refers=[TermRef(table=KR)],
        default_scope=True,
        source="test",
        added_by="tester",
        added_at=datetime(2026, 11, 1, tzinfo=UTC),
    )
    known = knowing(partitioned=(), terms=[default])
    spec = QuerySpec(answerable=True, measures=[amount()])
    dates = {KR: "20261030", JP: "20261031"}
    demands = []

    def fresh(selected):
        demands.append({table.id for table in selected.tables})
        return refreshed(selected, dates, "base_dt")

    def execute(snapshot, refresh=None):
        statements = []

        def run(table, sql, *_checked, **_limits):
            statements.append((table, str(sql)))
            return QueryResult(["amount"], [["22.0"]], 0)

        result = answer(
            "Order amount",
            snapshot,
            engine=ReplayEngine(spec),
            client=None,
            model_id="replay",
            run_sql=run,
            today=TODAY,
            chosen=(JP,),
            fresh=refresh,
            check=False,
        )
        return result, statements

    baseline, baseline_sql = execute(refreshed(known, dates, "base_dt"))
    result, statements = execute(known, fresh)

    assert result.status == baseline.status == "answered"
    assert result.rows == baseline.rows == [["22.0"]]
    assert result.sql == baseline.sql
    assert statements == baseline_sql and statements
    assert all(table == JP and "'20261031'" in sql for table, sql in statements)
    assert all("'20260729'" not in sql for _, sql in statements)
    assert JP in set().union(*demands)
    assert spec.measures[0].table == KR
    assert known.table(JP).latest_partition == {"base_dt": "20260729"}


def test_an_outside_default_copy_is_refreshed_before_counting_and_returning_it():
    known = named_known()
    known = known.model_copy(
        update={
            "tables": [
                table.model_copy(
                    update={
                        "columns": [
                            *table.columns,
                            column("load_day", "string", "time", partition_key=True),
                        ],
                        "temporal_partition_keys": ["load_day"],
                        "latest_partition": {"load_day": "2026-07-29"},
                    }
                )
                for table in known.tables
            ]
        }
    )
    eu, us = "dw.named_eu", "dw.named_us"
    spec = QuerySpec(
        answerable=True,
        dimensions=[
            Dimension(table=us, column="doc_id", label="문서 ID"),
            Dimension(table=us, column="end_date", label="만료일"),
        ],
        measures=[Measure(table=us, aggregation="sum", column="remaining", label="잔여 수량")],
        filters=[Condition(table=us, column="name", op="=", value="license-name-0002")],
    )
    dates = {us: "2026-10-30", eu: "2026-10-31"}
    demands = []

    def fresh(selected):
        demands.append({table.id for table in selected.tables})
        return refreshed(selected, dates, "load_day")

    def execute(snapshot, refresh=None):
        statements = []

        def run(table, sql, *_checked, **_limits):
            statements.append((table, str(sql)))
            if table == us:
                return QueryResult(["doc_id", "end_date", "remaining"], [], 0)
            assert table == eu
            if "COUNT(" in sql:
                return QueryResult(["count"], [["1"]], 0)
            return QueryResult(
                ["doc_id", "end_date", "remaining"], [["doc-1", "2027-09-21", "236"]], 0
            )

        result = answer(
            "라이선스 US(named_us)의 license-name-0002 잔여 수량과 만료일",
            snapshot,
            engine=ReplayEngine(spec),
            client=None,
            model_id="replay",
            run_sql=run,
            today=TODAY,
            fresh=refresh,
            check=False,
        )
        return result, statements

    baseline, baseline_sql = execute(refreshed(known, dates, "load_day"))
    result, statements = execute(known, fresh)

    assert result.status == baseline.status == "answered"
    assert result.rows == baseline.rows == [["doc-1", "2027-09-21", "236"]]
    assert result.sql == baseline.sql
    assert statements == baseline_sql
    assert [table for table, _ in statements] == [us, eu, eu]
    assert all(f"'{dates[table]}'" in sql for table, sql in statements)
    assert all("'2026-07-29'" not in sql and "customer-a" in sql for _, sql in statements)
    assert any(note.code == "scope.lookup_in_copy" for note in result.notes)
    assert {eu, us} <= set().union(*demands)
    assert known.table(eu).latest_partition == {"load_day": "2026-07-29"}
