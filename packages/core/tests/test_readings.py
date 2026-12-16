"""How each column of an answer reads (query/readings.py): a share of a whole as a
percentage, by what its figure is, never by its values; a ratio of other things (3
devices per upload) a number. Synthetic."""

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_name_collisions import known, metric
from test_query import FakeModel

from core.analysis.athena import QueryResult
from core.analysis.interpret import Filter
from core.query.answer import answer
from core.query.readings import percent_text, spec_readings, sql_readings
from core.query.spec import Derived, Dimension, InnerQuery, Measure, QuerySpec

ALL = metric("d.gadget", "all", "기기 수")
ON = metric(
    "d.gadget", "on", "켜진 기기 비율", filters=[Filter(column="state", op="=", value="on")]
).model_copy(update={"divide_by": "d.gadget.all"})
ROWS = metric("d.gadget", "rows", "행 수", aggregation="count").model_copy(
    update={"target_column": None}
)
PER = metric("d.gadget", "per", "기기당 행 수", aggregation="count").model_copy(
    update={"target_column": None, "divide_by": "d.gadget.all"}
)


def test_a_share_reads_as_a_percent_and_a_ratio_of_other_things_as_a_number():
    data = known(ALL, ON, ROWS, PER)
    share = QuerySpec(answerable=True, measures=[Measure(metric=ON.id, label="비율")])
    assert spec_readings(data, share, ["비율"]) == ["percent"]
    per = QuerySpec(answerable=True, measures=[Measure(metric=PER.id, label="기기당")])
    assert spec_readings(data, per, ["기기당"]) == ["number"]
    derived = QuerySpec(
        answerable=True,
        measures=[
            Measure(metric=ALL.id, label="전체"),
            Measure(label="비중", derive=Derived(op="share", of=0)),
        ],
    )
    assert spec_readings(data, derived, ["구분", "전체", "비중"]) == ["", "number", "percent"]


def test_a_place_read_as_a_fraction_of_the_rows_reads_as_a_percent_and_a_rank_as_a_number():
    # A percent rank and a cumulative share are fractions of the rows (0.998 is 99.8%, as
    # a percentile is read); a rank, a dense rank and a bucket count places.
    data = known(ALL, ON, ROWS, PER)
    places = ["rank", "dense_rank", "percent_rank", "cume_dist", "ntile"]
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(metric=ALL.id, label="기기"),
            *(
                Measure(
                    label=op,
                    derive=Derived(op=op, of=0, lowest=False, buckets=4 if op == "ntile" else None),
                )
                for op in places
            ),
        ],
    )
    assert spec_readings(data, spec, ["구분", "기기", *places]) == [
        "", "number", "number", "number", "percent", "percent", "number",
    ]  # fmt: skip


def test_a_statistic_among_an_inner_share_s_values_reads_as_a_share_and_their_sum_as_a_number():
    # Each state's share of the gadgets, then a figure of those shares over every state:
    # their average, least or most is a share (0.348 is 34.8%); their sum or count is not
    # (two states' shares sum to 1, never 100% of anything asked), nor an inner count's
    # average, nor an inner ratio of other things.
    data = known(ALL, ON, ROWS, PER)
    inner = InnerQuery(
        dimensions=[Dimension(table="d.gadget", column="state", label="상태")],
        measures=[
            Measure(metric=ALL.id, label="기기"),
            Measure(label="비중", derive=Derived(op="share", of=0)),
            Measure(metric=ON.id, label="켜진 비율"),
            Measure(metric=PER.id, label="기기당"),
        ],
    )

    def over(column: str, aggregation: str, label: str) -> Measure:
        return Measure(table="over", column=column, aggregation=aggregation, label=label)

    outer = [
        over("m1", "avg", "평균 비중"),
        over("m1", "max", "최대 비중"),
        over("m1", "median", "중앙 비중"),
        over("m2", "min", "최소 켜진 비율"),
        over("m1", "sum", "비중 합"),
        over("m1", "count", "비중 수"),
        over("m0", "avg", "평균 기기"),
        over("m3", "avg", "평균 기기당"),
    ]
    spec = QuerySpec(answerable=True, over=inner, measures=outer)
    assert spec_readings(data, spec, [m.label for m in outer]) == [
        "percent", "percent", "percent", "percent", "number", "number", "number", "number",
    ]  # fmt: skip
    # A share made of the outer figures reads as a share as before.
    shared = spec.model_copy(
        update={"measures": [outer[6], Measure(label="몫", derive=Derived(op="share", of=0))]}
    )
    assert spec_readings(data, shared, ["평균 기기", "몫"]) == ["number", "percent"]


def test_a_share_in_sql_another_path_wrote_reads_as_a_percent():
    shared = (
        'SELECT CAST(COUNT(DISTINCT CASE WHEN t0."state" = \'on\' THEN t0."gadget_id" END) '
        'AS DOUBLE) / COUNT(DISTINCT t0."gadget_id") AS rate FROM "d"."gadget" AS t0'
    )
    assert sql_readings(shared, 1) == ["percent"]
    # Already a percentage (100 *), or rows per gadget: not a fraction of a whole.
    scaled = shared.replace("SELECT CAST", "SELECT 100.0 * CAST")
    assert sql_readings(scaled, 1) == [""]
    per = 'SELECT COUNT(*) / COUNT(DISTINCT t0."gadget_id") AS per FROM "d"."gadget" AS t0'
    assert sql_readings(per, 1) == [""]
    assert percent_text("0.3949") == "39.49%" and percent_text("0.000123") == "0.0123%"
    assert percent_text("1") == "100%" and percent_text("x") == "x"


def test_an_answer_says_how_its_share_reads_and_keeps_its_value():
    data = known(ALL, ON)
    spec = QuerySpec(answerable=True, measures=[Measure(metric=ON.id, label="비율")])
    got = answer(
        "켜진 기기 비율", data, client=FakeModel(spec.model_dump(mode="json")), model_id="m",
        run_sql=lambda *a: QueryResult(["m0"], [["0.3949"]], 0), today=date(2026, 7, 30),
    )  # fmt: skip
    assert got.status == "answered"
    assert got.column_readings == ["percent"] and got.rows == [["0.3949"]]


def test_usd_rule_applies_to_the_projected_amount_across_sql_paths():
    from test_query_semantics import column, snapshot, table

    from core.knowledge.document_definitions import DocumentDefinition
    from core.query.answer import Answer, _read_as
    from core.query.money_display import usd_columns
    from core.query.readings import display_text

    revenue = metric("studio.checkout", "receipts", "Revenue", aggregation="sum").model_copy(
        update={"target_column": "amount"}
    )
    data = snapshot(
        [
            table(
                "studio.checkout",
                [
                    column("amount", "decimal(38,2)", "measure", label="Payment amount"),
                    column("units", "bigint", "measure"),
                    column("reserved", "decimal(12,2)", "measure", unit="EUR"),
                ],
            )
        ],
        metrics=[revenue],
    )
    sql = (
        "SELECT SUM(t.amount) AS revenue, COUNT(t.amount) AS payments, "
        "SUM(t.units) AS units, SUM(t.reserved) AS reserved, "
        "SUM(t.amount)/SUM(t.units) AS ratio FROM studio.checkout t"
    )
    cols = ["Revenue", "Payments", "Units", "Reserved", "Ratio"]
    assert not usd_columns(data, sql, cols)
    for rule in (
        "Amounts are displayed in US dollars to two decimal places.",
        "금액은 달러(USD) 기준이며 소수 둘째 자리까지 씁니다.",
        "Revenue is reported in USD to two decimal places.",
    ):
        data._document_rules = [{"kind": "rule", "says": rule, "about": "DVD"}]
        result = Answer(
            question="Revenue",
            knowledge_version=1,
            status="answered",
            engine="direct",
            columns=cols,
            rows=[["1220.85", "15", "9", "1", "2"]],
            sql=sql,
        )
        shown = _read_as(data, result)
        assert shown.column_readings == ["usd", "", "", "", ""]
        assert shown.rows == result.rows
    data._document_rules = []
    data._document_definitions = [
        DocumentDefinition(
            document_id="d", word="Revenue", meaning="US dollars to two decimal places"
        )
    ]
    assert usd_columns(data, sql, cols) == {0}
    data._document_definitions = []
    data._document_rules = [
        {"kind": "rule", "says": "Do not display amounts in USD to two decimal places."}
    ]
    assert not usd_columns(data, sql, cols)
    data.table("studio.checkout").columns[0].unit = "USD"
    assert usd_columns(data, sql, cols) == {0}
    for expression in (
        "COALESCE(SUM(amount), SUM(units))",
        "CAST(amount AS VARCHAR)",
        "COUNT(amount)",
        "NTILE(5) OVER (ORDER BY amount)",
    ):
        assert not usd_columns(data, f"SELECT {expression} FROM studio.checkout", ["figure"])
    assert usd_columns(
        data,
        "WITH r AS (SELECT SUM(amount) AS revenue FROM studio.checkout) SELECT * FROM r",
        ["Revenue"],
    ) == {0}
    assert display_text("1220.85", "usd") == "$1,220.85"
    assert display_text("0", "usd") == "$0.00"
    assert display_text("-1.235", "usd") == "-$1.24"
    assert display_text("9007199254740993.01", "usd") == "$9,007,199,254,740,993.01"


def test_filtered_row_count_share_requires_the_same_counted_rows_and_filters():
    from core.query.spec import Condition

    data = known(ALL)
    state = Condition(table="d.gadget", column="state", op="=", value="on")
    active = Measure(
        label="Active", table="d.gadget", aggregation="count", column="id", filters=[state]
    )
    total = Measure(label="All", table="d.gadget", aggregation="count", column="id")
    ratio = Measure(label="Share", derive=Derived(op="ratio", of=0, other=1))

    def reading(num, den):
        spec = QuerySpec(answerable=True, measures=[num, den, ratio])
        return spec_readings(data, spec, ["Active", "All", "Share"])[-1]

    assert reading(active, total) == "percent"
    assert (
        reading(
            active.model_copy(update={"column": None}), total.model_copy(update={"column": None})
        )
        == "percent"
    )
    assert reading(active, total.model_copy(update={"table": "d.log"})) == "number"
    assert reading(active, total.model_copy(update={"column": "other"})) == "number"
    assert reading(active, total.model_copy(update={"aggregation": "count_distinct"})) == "number"
    assert reading(active, total.model_copy(update={"filters": [state]})) == "number"
    vendor = state.model_copy(update={"via": ["vendor"]})
    buyer = state.model_copy(update={"via": ["buyer"]})
    assert (
        reading(
            active.model_copy(update={"filters": [vendor, state]}),
            total.model_copy(update={"filters": [buyer]}),
        )
        == "number"
    )
    assert reading(active, total.model_copy(update={"period_shift": "previous"})) == "number"
