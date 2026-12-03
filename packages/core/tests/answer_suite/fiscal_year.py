"""A fiscal year is the date table's own, never a well-known dataset's convention.

The calendar table here starts its fiscal year in April and names it by the year it
starts (FY2013 = 2013-04-01..2014-03-31). The mistakes are the conventions a writer
knows from elsewhere: a July start named by the year it ends (2012-07-01..2013-06-30),
an October start (2012-10-01..2013-09-30), and the civil year. Every one overlaps the
gold in spring 2013, so a world with rows only there lets each pass; the edges world
holds a row on each boundary day, each amount a distinct power of two.
"""

from datetime import date

from core.knowledge.model import JoinKnowledge
from core.query.spec import AssumedTerm, Condition, Measure, Period, TermRef

from .builders import column, knowledge, metric, read, table
from .model import Case, World, WrongAnswer

SALES = table(
    "shop.sales",
    [
        column("sale_id", "string", "identifier"),
        column("ordered_on", "date", "time"),
        column("order_day_key", "bigint", "identifier"),
        column("amount", "double", "measure"),
    ],
    key_columns=["sale_id"],
    key_verified=True,
)
DAYS = table(
    "shop.calendar_days",
    [
        column("date_key", "bigint", "identifier"),
        column("fiscal_year", "bigint", "attribute", label="회계 연도"),
    ],
    role="dimension",
    key_columns=["date_key"],
    key_verified=True,
)
TOTAL = metric(SALES.id, "sales_total", "매출", aggregation="sum", target="amount").model_copy(
    update={"time_column": "ordered_on"}
)
JOINED = JoinKnowledge(
    id="sales_days",
    child_table=SALES.id,
    parent_table=DAYS.id,
    pairs=[("order_day_key", "date_key")],
    cardinality="N:1",
    inner_safe=True,
    parent_unique=True,
)
QUESTION = "회계연도 2013년 매출은?"
QUOTE = "회계연도 2013년"
# The column reading: the fiscal year the date table holds.
BY_COLUMN = read(
    "date_tables_fiscal_year",
    Measure(metric=TOTAL.id, label="매출"),
    filters=[Condition(table=DAYS.id, column="fiscal_year", op="=", value="2013")],
)
# The guess: days of a July start, its words read through the column it does not read.
GUESSED = read(
    "july_start_convention",
    Measure(metric=TOTAL.id, label="매출"),
    period=Period(
        start=date(2012, 7, 1),
        end=date(2013, 6, 30),
        quote=QUOTE,
        # The writer reads its words as a calendar the data or the project defines.
        calendar="defined",
    ),
    assumed_terms=[
        AssumedTerm(
            term=QUOTE,
            meaning="회계연도가 7월 1일에 시작해 6월 30일에 끝나는 것으로 읽었다.",
            refers=[TermRef(table=DAYS.id, column="fiscal_year", values=["2013"])],
        )
    ],
)


def _sale(n: int, day: str, amount: int) -> tuple:
    return (f"s{n}", day, int(day.replace("-", "")), float(amount))


# Each day a row is on, with the fiscal year the calendar says (April start).
_FISCAL = {
    "2012-07-01": 2012,
    "2013-03-31": 2012,
    "2013-04-01": 2013,
    "2013-05-15": 2013,
    "2013-12-31": 2013,
    "2014-01-01": 2013,
    "2014-03-31": 2013,
    "2014-04-01": 2014,
}


def _days(*days: str) -> list[tuple]:
    return [(int(d.replace("-", "")), _FISCAL[d]) for d in days]


def _between(low: str, high: str) -> str:
    return (
        "SELECT sum(amount) FROM shop.sales WHERE ordered_on >= DATE "
        f"'{low}' AND ordered_on <= DATE '{high}'"
    )


EDGES = (
    "2012-07-01",
    "2013-03-31",
    "2013-04-01",
    "2013-12-31",
    "2014-01-01",
    "2014-03-31",
    "2014-04-01",
)
FISCAL_YEAR = Case(
    name="fiscal_year_from_the_date_table",
    question=QUESTION,
    category="calendar_definition",
    provenance="2026-10-27 live: FY2013 written by a July-start convention, not the data's",
    snapshot=knowledge([SALES, DAYS], [TOTAL], [JOINED]),
    readings=(BY_COLUMN,),
    worlds=(
        World(
            "spring_only",
            {SALES.id: [_sale(1, "2013-05-15", 5)], DAYS.id: _days("2013-05-15")},
            ((5,),),
            "One row inside every convention's FY2013: none is told apart.",
        ),
        World(
            "fiscal_edges",
            {
                SALES.id: [_sale(i, d, 2**i) for i, d in enumerate(EDGES)],
                DAYS.id: _days(*EDGES),
            },
            ((4 + 8 + 16 + 32,),),
            "A row on each boundary: only 2013-04-01..2014-03-31 is the data's FY2013.",
        ),
    ),
    gold_sql=(
        "SELECT sum(s.amount) FROM shop.sales s JOIN shop.calendar_days d "
        "ON s.order_day_key = d.date_key WHERE d.fiscal_year = 2013"
    ),
    wrong_answers=(
        WrongAnswer(
            "july_start_named_by_its_end",
            _between("2012-07-01", "2013-06-30"),
            "A well-known sample dataset's convention, not the date table's.",
        ),
        WrongAnswer(
            "october_start",
            _between("2012-10-01", "2013-09-30"),
            "Another country's fiscal year.",
        ),
        WrongAnswer(
            "civil_year",
            _between("2013-01-01", "2013-12-31"),
            "The fiscal year read as the calendar year.",
        ),
    ),
    columns=("number",),
)
