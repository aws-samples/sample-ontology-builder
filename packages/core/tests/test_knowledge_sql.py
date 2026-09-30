import pytest
import sqlglot

from knoria_core.analysis.interpret import Filter
from knoria_core.knowledge.model import ColumnKnowledge, TableKnowledge
from knoria_core.knowledge.sql import LiteralError, condition, typed
from knoria_core.sqltree import render

TABLE = TableKnowledge(
    id="dw.user",
    source_id="s",
    database="dw",
    name="user",
    columns=[
        ColumnKnowledge(name="active_flag", type="bigint"),
        ColumnKnowledge(name="yn", type="string"),
        ColumnKnowledge(name="dt", type="date"),
    ],
)


def test_literals_follow_the_column_type():
    assert render(condition(TABLE, "active_flag", "=", "1")) == '"active_flag" = 1'
    assert render(condition(TABLE, "yn", "in", ["Y", "N"])) == "\"yn\" IN ('Y', 'N')"
    assert render(condition(TABLE, "dt", ">=", "2026-09-01")) == (
        "\"dt\" >= CAST('2026-09-01' AS DATE)"
    )
    # A value is a literal whatever it holds: a quote cannot end it.
    assert render(condition(TABLE, "yn", "=", "Y' OR 1=1 --")) == "\"yn\" = 'Y'' OR 1=1 --'"
    sqlglot.parse_one(
        f"SELECT 1 FROM t WHERE {render(condition(TABLE, 'active_flag', 'in', ['1', '2']))}",
        dialect="trino",
    )


def test_values_that_do_not_fit_are_refused_not_coerced():
    with pytest.raises(LiteralError):
        typed("bigint", "Y")
    with pytest.raises(LiteralError):
        typed("boolean", "1")
    assert Filter(column="active_flag", op="=", value="1")  # a filter is still representable


def test_metric_sql_types_filters_and_pins_the_newest_partition():
    from datetime import UTC, datetime

    from knoria_core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
    from knoria_core.knowledge.sql import metric_sql

    table = TABLE.model_copy(update={"latest_partition": {"dt": "2026-07-29"}})
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[table],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )
    metric = MetricKnowledge(
        id="dw.user.au",
        name="au",
        label="AU",
        table="dw.user",
        aggregation="count",
        target_column=None,
        time_column="dt",
        filters=[Filter(column="active_flag", op="=", value="1")],
    )

    rows = [(1, "Y", "2026-07-29"), (0, "Y", "2026-07-29"), (1, "N", "2026-07-28")]
    # Its filter, at its column's type, and the newest partition only.
    assert run(metric_sql(snapshot, metric), rows) == 1


def test_row_keys_are_counted_and_only_counted_keys_reach_ontop():
    from datetime import UTC, datetime

    from knoria_core.analysis.athena import QueryResult
    from knoria_core.knowledge.model import KnowledgeSnapshot
    from knoria_core.knowledge.ontop import db_metadata
    from knoria_core.knowledge.verify import verify_keys

    events = TABLE.model_copy(
        update={
            "id": "dw.events",
            "name": "events",
            "grain_columns": ["active_flag"],
            "temporal_partition_keys": ["dt"],
            "latest_partition": {"dt": "2026-07-29"},
        }
    )
    users = TABLE.model_copy(update={"grain_columns": ["yn"]})
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[events, users],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )
    asked: list[str] = []

    def query(sql):
        asked.append(sql)
        # events: unique within the day; user: yn repeats.
        return QueryResult(["n", "d"], [["10", "10" if "events" in sql else "2"]], 0)

    verified = verify_keys(snapshot, query)
    events_k, users_k = verified.tables
    assert (events_k.key_columns, events_k.key_verified) == (["dt", "active_flag"], True)
    assert (users_k.key_columns, users_k.key_verified) == (["yn"], False)
    assert any("2026-07-29" in sql and '"dt"' in sql for sql in asked)
    # The counted key reaches Ontop, on the rows view's own columns for its parts; a
    # table whose key did not count is not in the mapping at all.
    from knoria_core.knowledge.ontop_rows import key_columns

    [relation] = db_metadata(verified)["relations"]
    assert relation["name"][1] == '"dw__events"'
    parts = key_columns(events_k)
    assert [k for _, k in parts] == ["dt", "active_flag"]
    assert relation["uniqueConstraints"][0]["determinants"] == [f'"{n}"' for n, _ in parts]


def test_a_repeating_grain_is_completed_with_another_identifier():
    from datetime import UTC, datetime

    from knoria_core.analysis.athena import QueryResult
    from knoria_core.knowledge.model import KnowledgeSnapshot
    from knoria_core.knowledge.verify import verify_keys

    lines = TABLE.model_copy(
        update={
            "columns": [
                ColumnKnowledge(name="line_id", type="string", role="identifier"),
                ColumnKnowledge(name="payment_id", type="string", role="identifier"),
            ],
            "grain_columns": ["line_id"],
        }
    )
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[lines],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )

    def query(sql):
        return QueryResult(["n", "d"], [["10", "10" if "payment_id" in sql else "7"]], 0)

    [table] = verify_keys(snapshot, query).tables
    assert (table.key_columns, table.key_verified) == (["line_id", "payment_id"], True)


def test_a_ratio_metric_divides_two_metrics_each_with_its_own_filters():
    from datetime import UTC, datetime

    from knoria_core.analysis.interpret import Filter
    from knoria_core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
    from knoria_core.knowledge.sql import metric_sql

    revenue = MetricKnowledge(
        id="dw.users.revenue",
        name="revenue",
        label="매출",
        table=TABLE.id,
        aggregation="count",
        target_column=None,
        filters=[Filter(column="yn", op="=", value="Y")],
        time_column=None,
    )
    payers = revenue.model_copy(update={"id": "dw.users.payers", "name": "payers", "filters": []})
    arppu = revenue.model_copy(
        update={"id": "dw.users.arppu", "name": "arppu", "divide_by": "dw.users.payers"}
    )
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[TABLE],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[revenue, payers, arppu],
    )
    rows = [(1, "Y", "2026-07-29"), (0, "Y", "2026-07-29"), (1, "N", "2026-07-29")]
    # Rows with yn = Y over every row: each side keeps its own filter.
    assert run(metric_sql(snapshot, arppu), rows) == pytest.approx(2 / 3)


def run(sql: str, rows: list[tuple]) -> float:
    """The metric's SQL on TABLE's rows, in DuckDB."""
    import duckdb

    db = duckdb.connect()
    db.execute('CREATE SCHEMA "dw"')
    db.execute('CREATE TABLE "dw"."user" ("active_flag" BIGINT, "yn" VARCHAR, "dt" DATE)')
    db.executemany('INSERT INTO "dw"."user" VALUES (?, ?, ?)', rows)
    [duck] = sqlglot.transpile(sql, read="trino", write="duckdb")
    return db.sql(duck).fetchone()[0]


def test_ontop_is_told_a_join_key_is_unique_only_when_measured_on_the_whole_parent():
    from datetime import UTC, datetime

    from knoria_core.knowledge.model import JoinKnowledge, KnowledgeSnapshot
    from knoria_core.knowledge.ontop import db_metadata

    counted = {"key_columns": ["active_flag"], "key_verified": True}
    orders = TABLE.model_copy(update={"id": "dw.orders", "name": "orders", **counted})
    products = TABLE.model_copy(update={"id": "dw.products", "name": "products", **counted})

    def join(**measured):
        return JoinKnowledge(
            id="dw.orders->dw.products:code",
            child_table="dw.orders",
            parent_table="dw.products",
            pairs=[("yn", "yn")],
            cardinality="N:1",
            inner_safe=True,
            **measured,
        )

    def told(j):
        snapshot = KnowledgeSnapshot(
            project_id="p",
            version=1,
            created_at=datetime.now(UTC),
            analysis_runs=[],
            tables=[orders, products],
            joins=[j],
            code_domains=[],
            concepts=[],
            metrics=[],
        )
        relations = {r["name"][1]: r for r in db_metadata(snapshot)["relations"]}
        # The join's key, beside the row key every mapped table is told.
        unique = relations['"dw__products"']["uniqueConstraints"]
        joined = [u for u in unique if not u["isPrimaryKey"]]
        return joined, relations['"dw__orders"']["foreignKeys"]

    # Measured before whole-parent uniqueness was: nothing is declared on its word.
    assert told(join(coverage=1.0)) == ([], [])
    # Unique on the whole parent, every child row found: a key and a foreign key.
    unique, foreign = told(join(coverage=1.0, parent_unique=True))
    assert unique and foreign
    # A child row in twenty without a parent: a key, but no foreign key.
    unique, foreign = told(join(coverage=0.95, parent_unique=True))
    assert unique and not foreign


def test_a_calendar_spans_the_period_where_the_data_covers_it_both_compilers_alike():
    from datetime import date

    from knoria_core.knowledge.model import ColumnKnowledge, TableKnowledge
    from knoria_core.knowledge.sql import spine_range

    def made(**update):
        return TableKnowledge(
            id="d.t",
            source_id="s",
            database="d",
            name="t",
            columns=[ColumnKnowledge(name="day", type="date", role="time")],
            **update,
        )

    july = (date(2026, 7, 1), date(2026, 7, 31))
    dated = made(
        temporal_partition_keys=["base_dt"],
        earliest_partition={"base_dt": "2026-07-15"},
        latest_partition={"base_dt": "20260729"},
    )
    assert spine_range([dated], july) == spine_range([dated], july)  # one answer
    # A period is its calendar as asked: what the data does not cover is a row of no
    # value with its note (the ruling of 2026-09-30), not taken off.
    got = spine_range([dated], july)
    assert (got.start, got.end, got.measured) == (date(2026, 7, 1), date(2026, 7, 31), True)
    # No period: the whole cover.
    whole = spine_range([dated], None)
    assert (whole.start, whole.end) == (date(2026, 7, 15), date(2026, 7, 29))
    # A table with no dated partition: its time column's oldest and newest days.
    measured = made(earliest_date="2026-06-02", newest_date="2026-07-20")
    both = spine_range([measured], None)
    assert (both.start, both.end, both.measured) == (date(2026, 6, 2), date(2026, 7, 20), True)
    # Its first day never measured: the period's start, said (period.spine_from_rows).
    unmeasured = made(newest_date="2026-07-20")
    open_start = spine_range([unmeasured], july)
    assert (open_start.start, open_start.measured) == (date(2026, 7, 1), False)
    assert spine_range([unmeasured], None).start is None  # the rows' own
    # Two tables: the cover of either.
    many = spine_range([dated, measured], None)
    assert (many.start, many.end) == (date(2026, 6, 2), date(2026, 7, 29))
