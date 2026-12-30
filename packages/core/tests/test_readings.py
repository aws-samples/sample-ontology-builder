"""How each column of an answer reads (query/readings.py): a share of a whole as a
percentage, by what its figure is, never by its values; a ratio of other things (3
devices per upload) a number. Synthetic."""

import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_name_collisions import known, metric
from test_query import FakeModel

from core.analysis.athena import QueryResult
from core.analysis.interpret import Filter
from core.documents.evidence import GivenRule
from core.query.answer import answer
from core.query.exact_numbers import exact_numbers_of
from core.query.readings import as_shown, percent_text, spec_readings, sql_readings
from core.query.spec import Derived, Dimension, Expression, InnerQuery, Measure, QuerySpec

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
GADGETS = {"d.gadget": {"gadget_id": "varchar", "state": "varchar"}}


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


def test_a_ratio_its_writer_names_a_percentage_reads_as_one_unless_made_a_hundredfold():
    """Nights sold over nights a room could be: two things to the knowledge, one percentage
    to the document that defines it (2026-12-24: 0.76 shown under a name in "(%)")."""
    data = known(ALL, ON, ROWS, PER)
    of = Measure(metric=ROWS.id, label="nights sold")
    over = Measure(metric=ALL.id, label="nights on offer")

    def read(label, first=of, second=over, op="ratio"):
        made = Measure(label=label, derive=Derived(op=op, of=0, other=1))
        spec = QuerySpec(answerable=True, measures=[first, second, made])
        return spec_readings(data, spec, [m.label for m in spec.measures])[2]

    assert read("occupancy") == "number"
    for named in (
        "occupancy (%)",
        "객실 점유율(%)",
        "稼働率\uff08\uff05\uff09",
        "occupancy, %",
        "rate [%]",
    ):
        assert read(named) == "percent", named
    # A sign inside the name is no unit of it, and a difference is no part of anything.
    assert read("% of plan reached, times") == "number"
    assert read("gap (%)", op="difference") == "number"
    # Multiplied on its rows already, the value is the percentage itself: 76 is never 7600%.
    column = {"column": {"table": "d.gadget", "column": "n"}}
    hundred = Measure(
        table="d.gadget",
        aggregation="sum",
        label="nights sold",
        expression={"op": "*", "left": column, "right": {"number": 100}},
    )
    assert read("occupancy (%)", first=hundred) == "number"
    plain = hundred.model_copy(update={"expression": Expression.model_validate(column)})
    other = Measure(table="d.signup", aggregation="count", label="nights on offer")
    assert read("occupancy (%)", first=other, second=plain) == "percent"
    # Over the rows it is a number of, a mean of what those hold: in their unit, not known here
    # (test_named_percentages).
    assert read("occupancy (%)", first=plain) == "number"
    # A metric that is a ratio by its definition, and an inner one's average, alike.
    per = QuerySpec(answerable=True, measures=[Measure(metric=PER.id, label="기기당 (%)")])
    assert spec_readings(data, per, ["기기당 (%)"]) == ["percent"]
    inner = InnerQuery(
        dimensions=[Dimension(table="d.gadget", column="state", label="상태")],
        measures=[Measure(metric=PER.id, label="기기당")],
    )
    for named, reading in (("평균 (%)", "percent"), ("평균", "number")):
        average = Measure(table="over", column="m0", aggregation="avg", label=named)
        spec = QuerySpec(answerable=True, over=inner, measures=[average])
        assert spec_readings(data, spec, [named]) == [reading]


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


def test_what_a_figure_was_before_and_its_average_read_as_it_does():
    """A rate of 36.5% beside the one of the month before, never beside 0.3481."""
    data = known(ALL, ON, ROWS, PER)

    def along(of: Measure, *steps: tuple[str, int]) -> list[str]:
        made = [
            Measure(label=f"{op} {at}", derive=Derived(op=op, of=at, periods=3 if n else None))
            for op, at in steps
            for n in (op == "moving_average",)
        ]
        spec = QuerySpec(answerable=True, measures=[of, *made])
        return spec_readings(data, spec, [m.label for m in spec.measures])[1:]

    both = (("previous", 0), ("moving_average", 0))
    assert along(Measure(metric=ON.id, label="비율"), *both) == ["percent", "percent"]
    for of in (ALL, PER):
        assert along(Measure(metric=of.id, label="수"), *both) == ["number", "number"]
    # Of a share made of another figure, one step on; what adds up is a number of its own.
    parts = Measure(metric=ALL.id, label="전체")
    assert along(parts, ("share", 0), ("previous", 1)) == ["percent", "percent"]
    assert along(Measure(metric=ON.id, label="비율"), ("running_total", 0)) == ["number"]
    # One of no figure there is, or of itself, is refused, and read as nothing more.
    assert along(parts, ("previous", 7), ("previous", 2)) == ["number", "number"]


def test_a_share_in_sql_another_path_wrote_reads_as_a_percent():
    shared = (
        'SELECT CAST(COUNT(DISTINCT CASE WHEN t0."state" = \'on\' THEN t0."gadget_id" END) '
        'AS DOUBLE) / COUNT(DISTINCT t0."gadget_id") AS rate FROM "d"."gadget" AS t0'
    )
    assert sql_readings(shared, 1) == ["percent"]
    # Already a percentage (100 *), or rows per gadget: not a fraction of a whole.
    scaled = shared.replace("SELECT CAST", "SELECT 100.0 * CAST")
    assert sql_readings(scaled, 1) == [""]
    # The same as the SQL runs, each at a double's 15 significant digits (exact_numbers).
    exact = [exact_numbers_of(sql, GADGETS) for sql in (shared, scaled)]
    assert all("FORMAT(" in sql for sql in exact)
    assert [sql_readings(sql, 1) for sql in exact] == [["percent"], [""]]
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
        "税は別に記します。金額は米ドルで小数第2位まで表示します。例外はありません。",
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
        # A statement not known to be of the question's tables is the writer's to weigh.
        [apart] = data._document_rules = [GivenRule(data._document_rules[0])]
        assert usd_columns(data, sql, cols) == {0}
        apart.of_tables = False
        assert not usd_columns(data, sql, cols)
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


def _gated(paid_for: bool = True) -> tuple:
    """Tickets, and the scans a gate made of them: what is scanned is some of what is
    sold; both held to the paid ones, or only the sold."""
    from test_query_semantics import column, join, snapshot, table

    from core.knowledge.model import Concept, ConceptBinding
    from core.query.spec import Condition

    data = snapshot(
        [
            table(
                "d.ticket",
                [column("ticket_id", "string", "identifier"), column("paid", "string", "code")],
                role="dimension",
                grain_columns=["ticket_id"],
            ),
            table("d.scan", [column("ticket_id", "string", "identifier")]),
        ],
        joins=[join("d.scan", "d.ticket", ("ticket_id", "ticket_id"))],
    )
    data.concepts.append(
        Concept(
            name="Ticket",
            label="Ticket",
            bindings=[
                ConceptBinding(table="d.ticket", columns=["ticket_id"], identity=True),
                ConceptBinding(table="d.scan", columns=["ticket_id"]),
            ],
        )
    )
    paid = Condition(table="d.ticket", column="paid", op="=", value="yes")

    def counted(table_id: str, filters: list) -> Measure:
        return Measure(
            label=table_id,
            table=table_id,
            column="ticket_id",
            aggregation="count_distinct",
            filters=filters,
        )

    return data, counted("d.scan", [paid] if paid_for else []), counted("d.ticket", [paid])


def _ratio_of(data, part: Measure, whole: Measure) -> str:
    ratio = Measure(label="Ratio", derive=Derived(op="ratio", of=0, other=1))
    spec = QuerySpec(answerable=True, measures=[part, whole, ratio])
    return spec_readings(data, spec, [part.label, whole.label, "Ratio"])[-1]


def test_what_another_table_holds_of_the_subjects_counted_is_a_share_under_every_condition():
    # The scans of paid tickets over the paid tickets: a share, though of two tables. The
    # scans of every ticket over the paid ones may pass one: a number. So may the tickets
    # over the scans: no table of a mention holds them all.
    data, scanned, sold = _gated()
    assert _ratio_of(data, scanned, sold) == "percent"
    assert _ratio_of(data, sold, scanned) == "number"
    data, unheld, sold = _gated(paid_for=False)
    assert _ratio_of(data, unheld, sold) == "number"


def test_a_column_added_up_under_more_conditions_is_a_share_of_its_whole():
    from core.query.spec import Condition

    data = known(ALL)
    on = Condition(table="d.gadget", column="state", op="=", value="on")
    linked = on.model_copy(update={"table": "d.signup", "via": ["d.signup->d.gadget"]})

    def added(column: str = "cost", *filters, **extra) -> Measure:
        return Measure(
            label=f"{column}{len(filters)}{len(extra)}",
            table="d.gadget",
            column=column,
            aggregation="sum",
            filters=list(filters),
            **extra,
        )

    assert _ratio_of(data, added("cost", on), added("cost")) == "percent"
    # Another column, the same rows, fewer rows below, another path to the condition, an
    # average, or a figure of another period: no part of this whole.
    assert _ratio_of(data, added("price", on), added("cost")) == "number"
    assert _ratio_of(data, added("cost", on), added("cost", on, linked)) == "number"
    other = linked.model_copy(update={"via": ["another"]})
    assert _ratio_of(data, added("cost", on, linked), added("cost", other)) == "number"
    assert _ratio_of(data, added("cost", on, linked), added("cost", linked)) == "percent"
    averaged = added("cost", on).model_copy(update={"aggregation": "avg"})
    assert _ratio_of(data, averaged, added("cost")) == "number"
    earlier = added("cost", on, period_shift="previous")
    assert _ratio_of(data, earlier, added("cost")) == "number"


def test_a_condition_the_whole_question_holds_is_one_of_both_figures():
    # Asked of the paid tickets only, the sold ones by a figure of the paid: the scans are
    # of paid ones too, though only the question says so. Read as a number, 0.75 stood
    # under "attendance percentage" and the review passed the answer on.
    from core.query.spec import Condition, RowsIn

    data, scanned, sold = _gated(paid_for=False)
    [paid] = sold.filters
    ratio = Measure(label="Ratio", derive=Derived(op="ratio", of=0, other=1))

    def reads(part: Measure, whole: Measure, **asked) -> str:
        spec = QuerySpec(answerable=True, measures=[part, whole, ratio], **asked)
        return spec_readings(data, spec, [part.label, whole.label, "Ratio"])[-1]

    assert reads(scanned, sold) == "number"
    assert reads(scanned, sold, filters=[paid]) == "percent"
    unpaid = paid.model_copy(update={"value": "no"})
    assert reads(scanned, sold, filters=[unpaid]) == "number"
    # So over an inner query, whose own conditions its figures hold.
    inner = InnerQuery(
        dimensions=[Dimension(table="d.scan", column="ticket_id", label="Ticket")],
        measures=[scanned, sold, ratio],
        filters=[paid],
    )
    averaged = Measure(table="over", column="m2", aggregation="avg", label="Average")
    spec = QuerySpec(answerable=True, over=inner, measures=[averaged])
    assert spec_readings(data, spec, ["Average"]) == ["percent"]
    bare = spec.model_copy(update={"over": inner.model_copy(update={"filters": []})})
    assert spec_readings(data, bare, ["Average"]) == ["number"]

    # Rows counted, of one table: the part has a condition of its own beside the shared one,
    # written as a count's own are. With none of its own it is the whole again, no part.
    def rows(*filters, **more) -> Measure:
        return Measure(
            label="+".join([*(f.column for f in filters), *more, "rows"]),
            table="d.gadget",
            aggregation="count",
            filters=list(filters),
            **more,
        )

    data = known(ALL)
    on = Condition(table="d.gadget", column="state", op="=", value="on")
    kept = on.model_copy(update={"column": "country", "value": "KR"})
    assert reads(rows(on), rows(kept)) == "number"
    assert reads(rows(on), rows(kept), filters=[kept]) == "percent"
    assert reads(rows(), rows(kept), filters=[kept]) == "number"
    paying = RowsIn(table="d.signup")
    held = rows(rows_in=[paying])
    assert reads(rows(on), held) == "number"
    assert reads(rows(on), held, rows_in=[paying]) == "percent"


def test_a_metric_adding_a_column_up_is_a_share_s_part_as_the_column_is():
    whole = metric("d.gadget", "spent", "비용", aggregation="sum").model_copy(
        update={"target_column": "cost"}
    )
    part = whole.model_copy(
        update={
            "id": "d.gadget.on_share",
            "name": "on_share",
            "filters": [Filter(column="state", op="=", value="on")],
            "divide_by": whole.id,
        }
    )
    data = known(whole, part)
    spec = QuerySpec(answerable=True, measures=[Measure(metric=part.id, label="비중")])
    assert spec_readings(data, spec, ["비중"]) == ["percent"]
    data = known(whole.model_copy(update={"aggregation": "avg"}), part)
    assert spec_readings(data, spec, ["비중"]) == ["number"]


def test_rows_are_shown_with_a_share_as_its_percentage_and_the_rest_as_they_are():
    rows = [["A", "2", "0.6667"], ["B", None, None]]
    assert as_shown(rows, ["", "number", "percent"]) == [["A", "2", "66.67%"], ["B", None, None]]
    assert rows[0][2] == "0.6667"


def test_the_review_reads_a_share_as_its_reader_sees_it():
    # Kept as 0.3949 and shown as 39.49%: a review told the fraction alone doubts it for no
    # percentage. A request with no share in it is written as it always was.
    from core.query.review import review

    class Client:
        def converse(self, **request):
            self.sent = json.loads(request["messages"][0]["content"][0]["text"])
            block = {"toolUse": {"name": "record_review", "input": {"answers": True}}}
            return {"stopReason": "tool_use", "output": {"message": {"content": [block]}}}

    def sent(**extra):
        client = Client()
        review(
            "What percentage of gadgets are on?",
            {},
            "SELECT 1",
            [],
            ["State", "Share"],
            [["on", "0.3949"]],
            client=client,
            model_id="m",
            **extra,
        )
        return client.sent

    plain = sent()
    assert plain["first_rows"] == [["on", "0.3949"]] and "shown_as_percentages" not in plain
    assert sent(readings=["", "number"]) == plain == sent(readings=[])
    points = sent(readings=["", "percentage_points"])
    assert points["first_rows"] == [["on", "39.49 pp"]]
    assert points["shown_as_percentage_points"]["columns"] == ["Share"]
    assert "shown_as_percentages" not in points
    shown = sent(readings=["", "percent"])
    assert shown["first_rows"] == [["on", "39.49%"]]
    assert shown["shown_as_percentages"]["columns"] == ["Share"]
    assert {k: v for k, v in shown.items() if k != "shown_as_percentages"} == {
        **plain,
        "first_rows": [["on", "39.49%"]],
    }


class _Reviewing(FakeModel):
    """A writer of one spec whose answers a review reads: each request of it kept."""

    def __init__(self, spec: dict):
        super().__init__(spec)
        self.reviewed: list[dict] = []

    def converse(self, **request):
        if request["toolConfig"]["tools"][0]["toolSpec"]["name"] != "record_review":
            return super().converse(**request)
        self.reviewed.append(json.loads(request["messages"][0]["content"][0]["text"]))
        block = {"toolUse": {"name": "record_review", "input": {"answers": True}}}
        return {"output": {"message": {"content": [block]}}}


def test_a_checked_answer_s_share_reaches_its_review_as_a_percentage_whatever_path_wrote_it():
    from core.query.path import Path as Way
    from core.query.path import PathAnswer

    data = known(ALL, ON)
    spec = QuerySpec(answerable=True, measures=[Measure(metric=ON.id, label="비율")])

    def asked(writes: dict, later=()) -> list[dict]:
        model = _Reviewing(writes)
        got = answer(
            "켜진 기기 비율", data, client=model, model_id="m", check=True, later=list(later),
            run_sql=lambda *a: QueryResult(["m0"], [["0.3949"]], 0), today=date(2026, 7, 30),
        )  # fmt: skip
        assert got.status == "answered" and got.rows == [["0.3949"]]
        assert got.column_readings == ["percent"]
        return model.reviewed

    [own] = asked(spec.model_dump(mode="json"))
    assert own["first_rows"] == [["39.49%"]]
    assert own["shown_as_percentages"]["columns"] == ["비율"]
    # Of SQL another path wrote: the share it divides, read off that SQL.
    shared = (
        'SELECT CAST(COUNT(DISTINCT CASE WHEN t0."state" = \'on\' THEN t0."gadget_id" END) '
        'AS DOUBLE) / COUNT(DISTINCT t0."gadget_id") AS rate FROM "d"."gadget" AS t0'
    )
    direct = PathAnswer(status="answered", sql=shared, columns=["rate"], rows=[["0.3949"]])
    cannot = {"answerable": False, "unsupported": "x", "reason": "x"}
    [other] = asked(cannot, [Way("direct", lambda *_: direct)])
    assert other["first_rows"] == [["39.49%"]]
    assert other["shown_as_percentages"]["columns"] == ["rate"]


def test_points_in_an_answer_projected_alone_and_mixed_with_dollars():
    from core.query.answer import Answer, _read_as
    from core.query.money_display import with_usd
    from core.query.readings import display_text

    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(metric=ON.id, label="now"),
            Measure(metric=ON.id, label="then"),
            Measure(label="gap", derive=Derived(op="difference", of=0, other=1)),
        ],
    )
    found = Answer(
        question="Compare",
        status="answered",
        knowledge_version=1,
        columns=["gap"],
        spec=spec,
        rows=[["-0.12345"]],
    )
    data = known(ALL, ON)
    shown = _read_as(data, found)
    assert shown.column_readings == ["percentage_points"]
    assert shown.rows == found.rows
    assert with_usd(["percentage_points", "number"], 2, {0, 1}) == ["percentage_points", "usd"]
    assert spec_readings(data, spec, ["gap", "gap"]) == ["number", "number"]
    assert _read_as(data, found.model_copy(update={"engine": "direct"})).column_readings == []
    for raw, expected in [
        ("0", "0 pp"),
        ("-0.00", "0 pp"),
        ("0.000000001", "0.0000001 pp"),
        # Shown as a share is, to two places; asked in up to six, its rounding left them.
        ("-0.23333333333333328", "-23.33 pp"),
        ("-0.234567845", "-23.46 pp"),
        ("-0.23333333", "-23.333333 pp"),
        ("-0.233", "-23.3 pp"),
        ("0.5", "50 pp"),
        ("1E-400", "1E-400"),
        ("NaN", "NaN"),
        ("unknown", "unknown"),
    ]:
        assert display_text(raw, "percentage_points") == expected
