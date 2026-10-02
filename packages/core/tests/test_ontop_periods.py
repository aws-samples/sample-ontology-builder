"""A question's period through Ontop is read by the one rule the compiler reads it by
(ontop_rows.partition_pin): no period, the newest partition (period.latest), or with a
time grain every one (period.whole); a period on another date than the partition, the
partition range widened by the measured lag, so two halves add up to the whole."""

from datetime import date

import sqlglot
from test_ontop_joins import DAILY, ROWS, SNAPSHOT, _p
from test_query_semantics import column, loaded, run, table
from test_query_semantics import snapshot as snapshot_of

from knoria_core.knowledge.model import MetricKnowledge, PartitionLag
from knoria_core.knowledge.ontop_rows import expand, relation_schema
from knoria_core.query.notes import note
from knoria_core.query.sparql import asked_periods
from knoria_core.query.spec import ColumnRef, Dimension, Measure, Period, QuerySpec

AMT, DT = _p("dw.sales", "amt"), _p("dw.sales", "base_dt")
REL = f'"{relation_schema(SNAPSHOT)}"'
AMOUNT = MetricKnowledge(
    id="dw.sales.amt",
    name="amt",
    label="매출",
    table="dw.sales",
    aggregation="sum",
    target_column="amt",
    time_column="base_dt",
)
KNOWN = SNAPSHOT.model_copy(update={"metrics": [AMOUNT]})


def _ontop(snapshot, sparql: str, sql: str, rows) -> tuple[list, list]:
    """Ontop's SQL (its shape for the SPARQL) expanded with what the SPARQL asks."""
    expanded = expand(sql, snapshot, asked_periods(snapshot, sparql))
    [duck] = sqlglot.transpile(expanded.sql, read="trino", write="duckdb")
    return sorted(loaded(snapshot, rows).sql(duck).fetchall()), [c for c, _ in expanded.notes]


def _compiled(snapshot, spec, rows) -> list:
    return sorted(run(snapshot, spec, rows), key=str)


def test_a_total_with_no_period_reads_the_newest_day_on_both_paths():
    sparql = f"SELECT (SUM(?a) AS ?s) WHERE {{ ?r {AMT} ?a }}"
    sql = f'SELECT SUM(r1."amt") AS "s" FROM {REL}."dw__sales" r1'
    found, said = _ontop(KNOWN, sparql, sql, ROWS)
    assert found == [(1100.0,)] and said == ["period.latest"]
    spec = QuerySpec(answerable=True, measures=[Measure(metric=AMOUNT.id, label="m")])
    assert _compiled(KNOWN, spec, ROWS) == [(1100.0,)]


def test_a_trend_with_no_period_reads_every_day_on_both_paths():
    sparql = f"SELECT ?d (SUM(?a) AS ?s) WHERE {{ ?r {AMT} ?a . ?r {DT} ?d }} GROUP BY ?d"
    sql = (
        f'SELECT r1."base_dt" AS "d", SUM(r1."amt") AS "s" FROM {REL}."dw__sales" r1 '
        'GROUP BY r1."base_dt"'
    )
    found, said = _ontop(KNOWN, sparql, sql, ROWS)
    assert found == [("2026-07-27", 1.0), ("2026-07-28", 10.0), ("2026-07-29", 1100.0)]
    assert said == ["period.whole"]
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric=AMOUNT.id, label="m")],
        dimensions=[Dimension(table="dw.sales", column="base_dt", label="일", time_grain="day")],
    )
    assert [v for _, v in _compiled(KNOWN, spec, ROWS)] == [1.0, 10.0, 1100.0]


def test_a_snapshot_with_no_period_reads_its_newest_day():
    sparql = f"SELECT (COUNT(?u) AS ?n) WHERE {{ ?u a <{_class('dw.daily_users')}> }}"
    sql = f'SELECT COUNT(*) AS "n" FROM {REL}."dw__daily_users" r1'
    found, said = _ontop(KNOWN, sparql, sql, ROWS)
    assert found == [(2,)] and said == ["period.latest"]
    spec = QuerySpec(
        answerable=True, measures=[Measure(table=DAILY.id, aggregation="count", label="m")]
    )
    assert _compiled(KNOWN, spec, ROWS) == [(2,)]


def _class(table_id: str) -> str:
    from knoria_core.knowledge.rdf import table_class

    return str(table_class(SNAPSHOT, table_id))


# A day shipped 0 to 20 days after the partition's (paid) day, as measured.
PAY = table(
    "o.pay",
    [
        column("paid_on", "string", "time", partition_key=True),
        column("pay_id", "string", "identifier"),
        column("shipped_on", "date", "time"),
    ],
    temporal_partition_keys=["paid_on"],
    latest_partition={"paid_on": "2026-08-01"},
    grain_columns=["pay_id"],
    key_columns=["paid_on", "pay_id"],
    key_verified=True,
    partition_lag={
        "shipped_on": PartitionLag(
            min_days=0, max_days=20, first="2026-05-20", last="2026-08-01", rows=4
        )
    },
)
LAGGED = snapshot_of([PAY])
PAYS = {
    "o.pay": [
        ("2026-06-28", "a", date(2026, 6, 28)),
        ("2026-07-05", "b", date(2026, 7, 25)),  # paid in the first half, shipped in the second
        ("2026-07-15", "c", date(2026, 7, 16)),
        ("2026-08-01", "d", date(2026, 8, 21)),
    ]
}


def _shipped(start: str, end: str) -> int:
    shipped = f"<{_lag_property()}>"
    sparql = (
        f"SELECT (COUNT(?r) AS ?n) WHERE {{ ?r {shipped} ?s "
        f'FILTER(?s >= "{start}"^^xsd:date && ?s <= "{end}"^^xsd:date) }}'
    )
    sql = (
        f'SELECT COUNT(*) AS "n" FROM "{relation_schema(LAGGED)}"."o__pay" r1 '
        f"WHERE r1.\"shipped_on\" >= DATE '{start}' AND r1.\"shipped_on\" <= DATE '{end}'"
    )
    [(n,)], said = _ontop(LAGGED, sparql, sql, PAYS)
    # Past the newest partition, how far the data holds it is said too, as the compiler
    # says it of the same period.
    newest = date.fromisoformat(PAY.latest_partition["paid_on"])
    past = date.fromisoformat(end) > newest
    assert said == ["period.partition_lag", *(["period.covered_until"] if past else [])]
    return n


def _compiled_shipped(start: str, end: str) -> int:
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="o.pay", aggregation="count", label="건수")],
        period=Period(
            start=date.fromisoformat(start),
            end=date.fromisoformat(end),
            column=ColumnRef(table="o.pay", column="shipped_on"),
        ),
    )
    [(n,)] = run(LAGGED, spec, PAYS)
    return n


def _lag_property() -> str:
    from knoria_core.knowledge.rdf import column_property

    return str(column_property(LAGGED, "o.pay", "shipped_on"))


def test_a_period_on_a_lagged_date_reads_the_partitions_it_can_be_in():
    """The row paid 07-05 and shipped 07-25 is in the second half: its partition, before
    the half begins, is read because the pin is widened by the measured lag."""
    whole, first, second = (
        _shipped("2026-06-01", "2026-08-31"),
        _shipped("2026-06-01", "2026-07-05"),
        _shipped("2026-07-06", "2026-08-31"),
    )
    assert (whole, first, second) == (4, 1, 3)
    assert first + second == whole
    # The compiler reads the same partitions (knowledge/sql.py partition_pin, one rule).
    halves = [
        ("2026-06-01", "2026-08-31"),
        ("2026-06-01", "2026-07-05"),
        ("2026-07-06", "2026-08-31"),
    ]
    assert [_compiled_shipped(*h) for h in halves] == [4, 1, 3]


def test_the_notes_are_the_compilers_words():
    assert note("period.latest", latest="base_dt=2026-07-29").text.startswith("기간을 지정하지")


def test_a_month_the_data_holds_in_part_is_said_on_both_paths_in_the_same_words():
    """July asked of data to the 29th: the Ontop answer says how far the data holds it,
    by the one rule (knowledge/sql.py coverage) and in the words the compiler says it."""
    from knoria_core.query.notes import texts
    from knoria_core.query.plan.bound import BoundPeriod
    from knoria_core.query.plan.render import head_of

    sparql = (
        f"SELECT (SUM(?a) AS ?s) WHERE {{ ?r {AMT} ?a . ?r {DT} ?d . "
        'FILTER(?d >= "2026-07-01" && ?d < "2026-08-01") }'
    )
    sql = f'SELECT SUM(r1."amt") AS "s" FROM {REL}."dw__sales" r1'
    expanded = expand(sql, KNOWN, asked_periods(KNOWN, sparql))
    said = texts([note(code, **dict(values)) for code, values in expanded.notes])
    july = BoundPeriod(
        start=date(2026, 7, 1),
        end=date(2026, 7, 31),
        asked=None,
        clock=date(2026, 7, 30),
        covered_until=date(2026, 7, 29),
    )
    compiler = texts([n for n, _ in head_of(july)])
    assert "데이터가 2026-07-29까지만 있어 2026-07-01~2026-07-29의 값입니다." in said
    assert set(said) & set(compiler) == {
        "데이터가 2026-07-29까지만 있어 2026-07-01~2026-07-29의 값입니다."
    }


def test_a_period_the_data_holds_whole_says_nothing_of_its_coverage():
    sparql = (
        f"SELECT (SUM(?a) AS ?s) WHERE {{ ?r {AMT} ?a . ?r {DT} ?d . "
        'FILTER(?d >= "2026-07-27" && ?d <= "2026-07-29") }'
    )
    sql = f'SELECT SUM(r1."amt") AS "s" FROM {REL}."dw__sales" r1'
    codes = [c for c, _ in expand(sql, KNOWN, asked_periods(KNOWN, sparql)).notes]
    assert "period.covered_until" not in codes and "period.no_data" not in codes
