"""A period the question states that no figure's dates hold is sent back once, told which, and not
answered with other rows' counts; where each figure's period is its own, the answer says which days
it counted and which figure is of every date (query/period_coverage.py)."""

import sys
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from core.analysis.interpret import Filter
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge, TermKnowledge
from core.query.answer import Answer, answer
from core.query.counted_days import asked_on
from core.query.held import HeldDefinition
from core.query.period_coverage import (
    Unheld,
    rate_repair,
    rates_apart,
    repair,
    said,
    unheld,
)
from core.query.spec import QuerySpec

sys.path.append(str(Path(__file__).parent))
from test_query import FakeModel
from test_query_semantics import column, join, on_duck, snapshot, table

TODAY = date(2026, 12, 24)
MEMBERS, ORDERS = "crm.members", "crm.orders"
# Joined in March: u1 and u2; in April: u3; before: u4; in June: u5. The orders of March come to
# 130 of 187.
ROWS: dict[str, list[tuple]] = {
    MEMBERS: [
        ("u1", date(2026, 3, 5), date(1990, 1, 1), "G"),
        ("u2", date(2026, 3, 20), date(1995, 5, 5), "S"),
        ("u3", date(2026, 4, 2), date(1991, 7, 7), "G"),
        ("u4", date(2025, 12, 1), date(1980, 2, 2), "S"),
        ("u5", date(2026, 6, 9), date(1999, 9, 9), "G"),
    ],
    ORDERS: [
        ("o1", "u1", 100.0, date(2026, 3, 6)),
        ("o2", "u2", 50.0, date(2026, 4, 1)),
        ("o3", "u4", 30.0, date(2026, 3, 1)),
        ("o4", "u5", 7.0, date(2026, 6, 10)),
    ],
}


def _known(**more: Any) -> KnowledgeSnapshot:
    members = table(
        MEMBERS,
        [
            column("member_id", "string", "identifier"),
            column("signup_on", "date", "time"),
            column("birth_on", "date", "time"),
            column("grade", "string", "code", values=["G", "S"]),
        ],
        role="dimension",
        key_columns=["member_id"],
        key_verified=True,
    )
    orders = table(
        ORDERS,
        [
            column("order_id", "string", "identifier"),
            column("member_id", "string", "identifier"),
            column("amount", "double", "measure"),
            column("ordered_on", "date", "time"),
        ],
        key_columns=["order_id"],
        key_verified=True,
    )
    sales = MetricKnowledge(
        id="crm.orders.sales",
        name="sales",
        label="매출",
        table=ORDERS,
        aggregation="sum",
        target_column="amount",
        time_column="ordered_on",
        description="",
        filters=[],
    )
    known = snapshot([members, orders], [join(ORDERS, MEMBERS, ("member_id", "member_id"))])
    return known.model_copy(update={"metrics": [sales]} | more)


SNAPSHOT = _known()
SALES = {"metric": "crm.orders.sales"}


def _count(label: str, *filters: dict, of: str = MEMBERS, **more: Any) -> dict:
    return {
        "aggregation": "count",
        "table": of,
        "label": label,
        "filters": list(filters),
    } | more


def _on(name: str, op: str, value: Any, of: str = MEMBERS, **more: Any) -> dict:
    return {"table": of, "column": name, "op": op, "value": value} | more


MARCH = _on("signup_on", "between", ["2026-03-01", "2026-03-31"])
APRIL = _on("signup_on", "between", ["2026-04-01", "2026-04-30"])
G = _on("grade", "=", "G")
RATE = {"label": "비율", "derive": {"op": "ratio", "of": 0, "other": 1}}


def _spec(periods: list[str], *measures: dict, **more: Any) -> QuerySpec:
    listed = [{"kind": "period", "quote": q} for q in periods]
    return QuerySpec.model_validate(
        {"answerable": True, "measures": list(measures), "stated": listed} | more
    )


def _asked(
    question: str, *specs: QuerySpec, known: KnowledgeSnapshot = SNAPSHOT
) -> tuple[Answer, list[str]]:
    """The answer to `question` by a writer that writes each spec in turn, and the last of them
    from then on; and what it was given each time."""
    written = [s.model_dump(mode="json", exclude_defaults=True) for s in specs]
    given: list[str] = []

    class Turns(FakeModel):
        def converse(self, **request):
            self.spec = written[min(len(given), len(written) - 1)] | {"answerable": True}
            given.append(str(request["messages"]))
            return super().converse(**request)

    model = Turns(written[0])
    found = answer(
        question, known, client=model, model_id="m", run_sql=on_duck(known, ROWS), today=TODAY
    )
    return found, given


def _said(found: Answer) -> list[str]:
    return [n.text for n in found.notes if n.code in ("sense.dated_by", "sense.undated")]


# Each figure's own period, held by its dates: answered by the first reading, its days said.
HELD = {
    "two months side by side": (
        "3월과 4월 가입자 수는?",
        _spec(["3월", "4월"], _count("3월", MARCH), _count("4월", APRIL), time_sense="period"),
        [["2", "1"]],
        [
            "3월: signup_on이(가) 2026-03-01~2026-03-31인 행으로 계산했습니다.",
            "4월: signup_on이(가) 2026-04-01~2026-04-30인 행으로 계산했습니다.",
        ],
    ),
    "all members beside those of March": (
        "3월 가입자와 전체 회원 수는?",
        _spec(["3월"], _count("3월", MARCH), _count("전체"), time_sense="period"),
        [["2", "5"]],
        [
            "3월: signup_on이(가) 2026-03-01~2026-03-31인 행으로 계산했습니다.",
            "전체: 날짜 조건 없이 계산했습니다.",
        ],
    ),
    "the share of March in all": (
        "전체 회원 중 3월 가입자 비율은?",
        _spec(
            ["3월"],
            _count("3월", MARCH),
            _count("전체"),
            RATE,
            time_sense="period",
        ),
        [["2", "5", "0.4"]],
        [
            "3월: signup_on이(가) 2026-03-01~2026-03-31인 행으로 계산했습니다.",
            "전체: 날짜 조건 없이 계산했습니다.",
        ],
    ),
    "a month, and all before the next": (
        "3월 가입자와 4월 이전 가입자 수는?",
        _spec(
            ["3월", "4월 이전"],
            _count("3월", MARCH),
            _count("4월 이전", _on("signup_on", "<", "2026-04-01")),
            time_sense="period",
        ),
        [["2", "3"]],
        [
            "3월: signup_on이(가) 2026-03-01~2026-03-31인 행으로 계산했습니다.",
            "4월 이전: signup_on이(가) 2026-03-31까지인 행으로 계산했습니다.",
        ],
    ),
    "since a month": (
        "3월 이후 가입자 수는?",
        _spec(
            ["3월 이후"],
            _count("가입자", _on("signup_on", ">=", "2026-03-01")),
            time_sense="period",
        ),
        [["4"]],
        ["가입자: signup_on이(가) 2026-03-01부터인 행으로 계산했습니다."],
    ),
    "one condition for two figures": (
        "1990년 이후 출생 회원의 3월 가입자 수와 등급 수는?",
        _spec(
            ["3월", "1990년 이후"],
            _count("가입자", MARCH),
            {
                "aggregation": "count_distinct",
                "table": MEMBERS,
                "column": "grade",
                "label": "등급 수",
                "filters": [MARCH],
            },
            filters=[_on("birth_on", ">=", "1990-01-01")],
            time_sense="period",
        ),
        [["2", "2"]],
        [
            "가입자, 등급 수: birth_on이(가) 1990-01-01부터인 행으로 계산했습니다.",
            "가입자, 등급 수: signup_on이(가) 2026-03-01~2026-03-31인 행으로 계산했습니다.",
        ],
    ),
    "the average of a month's over groups": (
        "등급별 3월 가입자 수의 평균은?",
        _spec(
            ["3월"],
            {"aggregation": "avg", "table": "over", "column": "m0", "label": "평균"},
            over={
                "measures": [_count("가입자", MARCH)],
                "dimensions": [{"table": MEMBERS, "column": "grade", "label": "등급"}],
            },
            time_sense="period",
        ),
        [["1.0"]],
        ["가입자: signup_on이(가) 2026-03-01~2026-03-31인 행으로 계산했습니다."],
    ),
    # One's number is a part of the other's: a figure is named by its own month alone.
    "a month beside one its number ends": (
        "2025년 12월과 2026년 2월 가입자 수는?",
        _spec(
            ["12월", "2월"],
            _count("12월 가입자", _on("signup_on", "between", ["2025-12-01", "2025-12-31"])),
            _count("2월 가입자", _on("signup_on", "between", ["2026-02-01", "2026-02-28"])),
            time_sense="period",
        ),
        [["1", "0"]],
        [
            "12월 가입자: signup_on이(가) 2025-12-01~2025-12-31인 행으로 계산했습니다.",
            "2월 가입자: signup_on이(가) 2026-02-01~2026-02-28인 행으로 계산했습니다.",
        ],
    ),
    # One range over the four months, each with sign-ups a row of its own.
    "months one after another": (
        "3월, 4월, 5월, 6월 가입자 수를 월별로 보여줘",
        _spec(
            ["3월", "4월", "5월", "6월"],
            _count("가입자"),
            filters=[_on("signup_on", "between", ["2026-03-01", "2026-06-30"])],
            dimensions=[
                {"table": MEMBERS, "column": "signup_on", "time_grain": "month", "label": "월"}
            ],
        ),
        [["2026-03-01", "2"], ["2026-04-01", "1"], ["2026-06-01", "1"]],
        ["가입자: signup_on이(가) 2026-03-01~2026-06-30인 행으로 계산했습니다."],
    ),
    # Its name does not say the period, so nothing says it was asked of it: said, not refused.
    "a figure of another table left undated": (
        "3월 주문 수와 가입자 수는?",
        _spec(["3월"], _count("주문 수", of=ORDERS), _count("가입자 수", MARCH)),
        [["4", "2"]],
        [
            "가입자 수: signup_on이(가) 2026-03-01~2026-03-31인 행으로 계산했습니다.",
            "주문 수: 날짜 조건 없이 계산했습니다.",
        ],
    ),
}


@pytest.mark.parametrize("shape", HELD)
def test_a_figure_of_a_period_of_its_own_is_answered_with_the_days_it_counted(shape):
    question, spec, rows, notes = HELD[shape]
    found, given = _asked(question, spec)
    assert (found.status, found.rows, len(given)) == ("answered", rows, 1)
    assert _said(found) == notes


# The period no date holds: other rows would be counted as the month's.
BORN = _on("birth_on", "<=", "1993-12-31")
UNHELD = {
    "another date than the one asked": (
        "3월에 가입한 1993년 이전 출생 회원 수는?",
        _spec(["3월", "1993년 이전"], _count("회원", BORN), time_sense="period"),
        ["3월"],
    ),
    "another date for the whole question": (
        "1990년 이후 출생 회원의 3월 가입자 수는?",
        _spec(
            ["3월"],
            _count("회원"),
            filters=[_on("birth_on", ">=", "1990-01-01")],
            time_sense="period",
        ),
        ["3월"],
    ),
    "all that came before the next month": (
        "3월 가입자 수는?",
        _spec(["3월"], _count("가입자", _on("signup_on", "<", "2026-04-01")), time_sense="period"),
        ["3월"],
    ),
    "a metric of every day": ("3월 매출은?", _spec(["3월"], SALES | {"label": "매출"}), ["3월"]),
    "rows of every day": ("3월 가입자 수는?", _spec(["3월"], _count("가입자")), ["3월"]),
    "within the groups averaged": (
        "등급별 3월 가입자 수의 평균은?",
        _spec(
            ["3월"],
            {"aggregation": "avg", "table": "over", "column": "m0", "label": "평균"},
            over={
                "measures": [_count("가입자", _on("birth_on", ">=", "1900-01-01"))],
                "dimensions": [{"table": MEMBERS, "column": "grade", "label": "등급"}],
            },
            time_sense="period",
        ),
        ["3월"],
    ),
    # Held by the figure beside it, and the figure is named by the month all the same.
    "a metric named by the month": (
        "3월 매출과 3월 가입자 수는?",
        _spec(["3월"], SALES | {"label": "3월 매출"}, _count("3월 가입자", MARCH)),
        [],
    ),
    "a count named by the month": (
        "3월 주문 수와 3월 가입자 수는?",
        _spec(["3월"], _count("3월  주문 수", of=ORDERS), _count("3월 가입자", MARCH)),
        [],
    ),
    # Named by the month, and neither of the figures it is made of holds it.
    "a rate named by the month": (
        "3월 가입자 수와 3월 G등급 비율은?",
        _spec(
            ["3월"],
            _count("G등급", G),
            _count("회원"),
            RATE | {"label": "3월 G등급 비율"},
            _count("3월 가입자", MARCH),
        ),
        [],
    ),
}


@pytest.mark.parametrize("shape", UNHELD)
def test_a_period_no_date_holds_is_sent_back_once_and_not_answered_here(shape):
    question, spec, words = UNHELD[shape]
    found, given = _asked(question, spec)
    assert len(given) == 2 and not found.rows
    assert [f.kind for f in found.fallthrough] == ["period.unheld"]
    sent = [n.params["words"] for n in found.notes if n.code == "sent_back.condition_dropped"]
    assert sent == words
    # What the person reads in its place names the period, or the figures named by one.
    named = unheld(SNAPSHOT, question, spec)
    assert f"({', '.join(named.periods or named.figures)})" in found.message


def test_a_reading_that_writes_the_period_when_told_of_it_is_answered():
    dropped = _spec(["3월"], _count("가입자"), time_sense="period")
    right = _spec(["3월"], _count("가입자", MARCH), time_sense="period")
    found, given = _asked("3월 가입자 수는?", dropped, right)
    assert found.rows == [["2"]] and len(given) == 2
    told = repair(Unheld(("3월",)))
    assert told in given[1] and told not in given[0]


def test_a_period_lost_by_a_later_reading_is_told_as_the_first_s_is():
    """The first reading fails for something else, and the next says every day's rows: it is told
    of the period, once, and has a reading more to write it."""
    question, told = "3월 가입자 수는?", repair(Unheld(("3월",)))
    nowhere = _spec(["3월"], _count("가입자", MARCH, _on("no_such_column", "=", "1")))
    dropped = _spec(["3월"], _count("가입자"))
    right = _spec(["3월"], _count("가입자", MARCH))
    found, given = _asked(question, nowhere, dropped, right)
    assert found.rows == [["2"]] and [told in g for g in given] == [False, False, True]
    # Held by that reading, it is answered by it, and dropped again it is not answered here.
    found, given = _asked(question, nowhere, right)
    assert found.rows == [["2"]] and [told in g for g in given] == [False, False]
    found, given = _asked(question, nowhere, dropped)
    assert not found.rows and [f.kind for f in found.fallthrough] == ["period.unheld"]
    assert len(given) == 3 and told in given[2]


def test_a_period_is_not_looked_for_while_a_definition_of_it_is_written_again():
    """A question of a document's calculation, with a condition beside it that leaves it one number
    whatever the data hold, is sent back before the calculation is written out: the days are in it,
    not yet in the spec, so nothing is said of them."""
    first = _on("signup_on", "between", ["2026-01-01", "2026-03-31"])
    share = HeldDefinition(
        id="doc:c1c1c1c1",
        term="1분기 G등급 비율",
        kind="measures",
        table=MEMBERS,
        measures=[
            _count("G등급", first, G),
            _count("가입자", first),
            RATE | {"label": "1분기 G등급 비율"},
        ],
        words="1분기 가입자 가운데 G등급의 비율",
        whole=True,
    )
    known = _known(
        terms=[
            TermKnowledge(
                term=share.term,
                meaning=share.words,
                source="document:guide",
                added_by="ed",
                added_at=datetime(2026, 12, 1, tzinfo=UTC),
                held=share.model_dump(mode="json"),
            )
        ]
    )
    named = {"definition": share.id, "label": share.term}
    alone = _spec(["1분기"], named)
    found, given = _asked("1분기 G등급 비율은?", alone, known=known)
    assert (found.status, len(given)) == ("answered", 1) and "0.5" in found.rows[0]
    beside = _spec(["1분기"], named, filters=[_on("grade", "=", "S")])
    found, given = _asked("S등급 회원의 1분기 G등급 비율은?", beside, known=known)
    assert len(given) == 2 and "계산에 없습니다" not in given[1]


def test_what_is_told_names_the_periods_or_the_figures_named_by_one():
    periods, figures = (
        repair(Unheld(("3월", "4월"), ("3월 매출",))),
        repair(Unheld((), ("3월 매출",))),
    )
    assert periods.startswith("질문이 말한 기간이 계산에 없습니다: '3월', '4월'.")
    assert "3월 매출" not in periods
    assert figures.startswith(
        "이름에 기간이 있는 다음 측정에 그 기간이 계산에 없습니다: '3월 매출'."
    )


def test_a_rate_of_a_period_s_rows_and_of_every_date_s_is_asked_about_once():
    """The share of grade G in March's sign-ups with the month left out below, and March's sign-ups
    of grade G in all members: one spec says both, so its writer says which it is."""
    question = "3월 가입자 중 G등급 비율은?"
    in_all = _spec(["3월"], _count("G등급", MARCH, G), _count("전체"), RATE)
    of_march = _spec(["3월"], _count("G등급", MARCH, G), _count("3월", MARCH), RATE)
    told = rate_repair({"비율": "3월"})
    assert "'비율'(3월)" in told
    found, given = _asked(question, in_all, of_march)
    assert found.rows == [["1", "2", "0.5"]] and [told in g for g in given] == [False, True]
    # Written so again, that is what was asked: answered, and said of which days each is.
    found, given = _asked(question, in_all)
    assert found.rows == [["1", "5", "0.2"]] and [told in g for g in given] == [False, True]
    assert _said(found) == [
        "G등급: signup_on이(가) 2026-03-01~2026-03-31인 행으로 계산했습니다.",
        "전체: 날짜 조건 없이 계산했습니다.",
    ]


def test_a_rate_is_asked_about_where_one_figure_alone_is_of_the_period():
    def apart(*figures: dict, **more: Any) -> dict[str, str]:
        listed = more.pop("listed", ["3월"])
        return rates_apart(SNAPSHOT, "3월 가입자 비율은?", _spec(listed, *figures, **more))

    of_march, every = _count("G등급", MARCH, G), _count("전체")
    assert apart(of_march, every, RATE) == {"비율": "3월"}
    assert apart(every, of_march, RATE) == {"비율": "3월"}
    # Another table's rows, and another aggregation: no share of the same rows.
    assert apart(_count("3월", MARCH), _count("주문", of=ORDERS), RATE)
    grades = {"aggregation": "count_distinct", "table": MEMBERS, "column": "grade", "label": "수"}
    assert apart(_count("3월", MARCH), grades, RATE)
    # The share of a period in all of a figure: the same rows but for their dates.
    assert not apart(_count("3월", MARCH), every, RATE)
    assert not apart(_count("3월", MARCH, G), _count("G등급", G), RATE)
    assert not apart(_count("G등급", G), _count("3월", G, MARCH), RATE)
    # Kept more narrowly beside it than the part is: no share of the part's either.
    assert apart(_count("3월", MARCH), _count("G등급", G), RATE) == {"비율": "3월"}
    # Both of a date, or neither, or every row of the question by one.
    assert not apart(of_march, _count("3월", MARCH), RATE)
    assert not apart(of_march, _count("4월", APRIL), RATE)
    assert not apart(_count("G등급", G), every, RATE)
    assert not apart(of_march, every, RATE, filters=[_on("birth_on", ">=", "1990-01-01")])
    # Of some other period than the one asked; a difference; and a rate of rates.
    assert not apart(_count("5월", _on("signup_on", "=", "2026-05-01"), G), every, RATE)
    assert not apart(of_march, every, RATE | {"derive": RATE["derive"] | {"op": "difference"}})
    of_rates = {"label": "비율의 비율", "derive": {"op": "ratio", "of": 2, "other": 1}}
    assert set(apart(of_march, every, RATE, of_rates)) == {"비율"}
    # Where the period is every figure's, or none is said, nothing is looked at.
    period = {"start": "2026-03-01", "end": "2026-03-31", "quote": "2026년 3월"}
    assert not apart(of_march, every, RATE, period=period)
    assert not apart(of_march, every, RATE, listed=[])


def _held(quote: str, *filters: dict, **more: Any) -> bool:
    known = more.pop("known", SNAPSHOT)
    return not unheld(known, quote, _spec([quote], _count("가입자", *filters), **more))


@pytest.mark.parametrize(
    ("first", "last", "held", "not_held"),
    [
        # Whole years are said by the years, whatever months and days they begin and end on.
        ("2025-01-01", "2025-12-31", ["2025년", "'25", "12개월"], ["11월", "31일"]),
        ("2024-01-01", "2025-12-31", ["2024~2025", "2 years"], ["12월", "2023년"]),
        # A half and a quarter by which of the year's it is, and by their months: no other time
        # of whole months is one, nor is any said by its days (a first is no January).
        ("2026-07-01", "2026-12-31", ["2026년 하반기", "H2", "7월~12월"], ["1월", "H1", "31일"]),
        ("2026-01-01", "2026-06-30", ["2026년 상반기", "H1", "1월~6월"], ["3월", "30일"]),
        ("2026-04-01", "2026-06-30", ["2분기", "Q2 2026", "4월~6월", "3개월"], ["5월", "30일"]),
        ("2026-03-01", "2026-06-30", ["3월~6월", "4개월"], ["2분기", "1월", "30일"]),
        ("2026-04-01", "2026-07-31", ["4월~7월", "4개월"], ["2분기", "1월", "31일"]),
        ("2026-04-03", "2026-06-30", ["4월 3일부터 6월 30일"], ["2분기"]),
        ("2026-04-01", "2026-06-29", ["4월 1일부터 6월 29일"], ["2분기"]),
        ("2026-03-01", "2026-03-31", ["3월", "2026-03", "March 2026 (3)"], ["2월", "2025년"]),
        ("2026-03-15", "2026-03-20", ["15일부터", "20일까지", "3월"], ["8월", "1분기"]),
        # Seven days are a week of the year by its number.
        ("2026-03-02", "2026-03-08", ["10주차", "3월 2일"], ["11주차"]),
        ("2026-03-02", "2026-03-09", ["3월 9일"], ["10주차"]),
        # As long a time, whichever unit says it: thirty days, four weeks, three months.
        ("2026-05-11", "2026-06-09", ["30일"], ["60일"]),
        ("2026-02-09", "2026-03-09", ["4 weeks"], ["5 weeks"]),
        ("2026-02-15", "2026-05-15", ["3개월", "1개 분기"], ["8개월"]),
        ("2023-02-15", "2026-02-15", ["36개월", "12개 분기", "3년"], ["13개 분기"]),
    ],
)
def test_the_numbers_of_a_period_are_those_its_days_are_said_by(first, last, held, not_held):
    kept = _on("signup_on", "between", [first, last])
    apart = (_on("signup_on", ">=", first), _on("signup_on", "<=", last))
    for quote in held:
        assert _held(quote, kept) and _held(quote, *apart), quote
    for quote in not_held:
        assert not _held(quote, kept) and not _held(quote, *apart), quote


def _lost(quotes: list[str], *filters: dict, known: KnowledgeSnapshot = SNAPSHOT) -> list[str]:
    """Those of the periods a question lists that a figure of these conditions does not hold."""
    return list(unheld(known, ", ".join(quotes), _spec(quotes, _count("수", *filters))).periods)


@pytest.mark.parametrize(
    ("quotes", "first", "last", "lost"),
    [
        (["2023년", "2024년", "2025년"], "2023-01-01", "2025-12-31", []),
        (["'23", "'24", "'25"], "2023-01-01", "2025-12-31", []),
        (["1분기", "2분기", "3분기", "4분기"], "2026-01-01", "2026-12-31", []),
        (["4월", "5월", "6월"], "2026-04-01", "2026-06-30", []),
        (["12월", "1월", "2월"], "2025-12-01", "2026-02-28", []),
        (["1일", "2일", "3일"], "2026-03-01", "2026-03-03", []),
        # One outside the range, and a range over more than what is listed.
        (["2022년", "2023년", "2025년"], "2023-01-01", "2025-12-31", ["2022년"]),
        (["2023년", "2024년"], "2023-01-01", "2025-12-31", ["2024년"]),
        (["2024년", "2025년"], "2023-01-01", "2025-12-31", ["2024년"]),
        (["4월", "5월"], "2026-04-01", "2026-06-30", ["5월"]),
        # So long a range that a number is in it twice names none of what is within.
        (["1월", "2월", "3월"], "2025-01-01", "2026-03-31", ["2월"]),
        (["1월", "3월", "12월"], "2025-01-01", "2026-12-31", ["1월", "3월", "12월"]),
        (["2분기", "3분기", "4분기"], "2025-04-01", "2026-12-31", ["3분기"]),
    ],
)
def test_a_range_over_all_that_is_listed_holds_each_of_it(quotes, first, last, lost):
    assert _lost(quotes, _on("signup_on", "between", [first, last])) == lost


def test_years_listed_till_now_are_held_from_the_first_of_them():
    since = _on("signup_on", ">=", "2024-01-01")
    assert _lost(["2024년", "2025년", "2026년"], since) == ["2025년", "2026년"]
    with asked_on(TODAY):
        assert not _lost(["2024년", "2025년", "2026년"], since)
        # Not of rows that end before now.
        until = _on("signup_on", "between", ["2024-01-01", "2026-10-31"])
        assert _lost(["2024년", "2025년", "최근 3년"], until) == ["2025년", "최근 3년"]


@pytest.mark.parametrize(
    ("first", "last", "held", "not_held"),
    [
        ("2026-04-01", "2026-04-30", ["2026년 4월", "2026-04", "4월 (2026)"], ["2026년 3월"]),
        ("2026-04-01", "2026-04-30", ["2026년 4월 1일부터 30일"], ["2025년 4월", "2027년 4월"]),
        ("2026-04-01", "2026-06-30", ["2026년 2분기", "Q2 2026"], ["2026년 5월", "Q2 2025"]),
        # A whole year is its first day to its last, and no month or quarter of it.
        ("2026-01-01", "2026-12-31", ["2026년 1월 1일부터 12월 31일까지"], ["2026년 3월"]),
        ("2026-01-01", "2026-12-31", ["2026년 1월~12월", "2026년 1~4분기"], ["2026년 2분기"]),
        ("2024-01-01", "2026-12-31", ["2024년부터 3년"], ["2024년부터 5년", "2026년 11월"]),
    ],
)
def test_the_year_of_a_period_and_the_rest_of_it_are_each_held(first, last, held, not_held):
    kept = _on("signup_on", "between", [first, last])
    assert [q for q in (*held, *not_held) if _held(q, kept)] == held


def test_an_open_end_holds_the_year_and_the_rest_of_its_day():
    since = _on("signup_on", ">=", "2026-01-01")
    assert _held("2026년 1월부터", since) and _held("2025년 12월 이후", since)
    assert not _held("2026년 3월부터", since) and not _held("2024년 1월부터", since)
    before = _on("signup_on", "<", "2026-01-01")
    assert _held("2026년 1월 전", before) and not _held("2025년 12월", before)
    until = _on("signup_on", "<=", "2025-12-31")
    assert _held("2025년 12월까지", until) and not _held("2025년 11월까지", until)


def test_the_first_or_the_last_day_of_a_quarter_is_said_by_it():
    for op, value in (("=", "2026-06-30"), ("between", ["2026-06-30", "2026-06-30"])):
        kept = _on("signup_on", op, value)
        assert _held("2분기 말", kept) and _held("2026년 2분기 말", kept) and _held("6월 말", kept)
        assert not _held("3분기", kept) and not _held("2025년 2분기 말", kept)
    assert _held("2분기 초", _on("signup_on", "=", "2026-04-01"))
    assert not _held("2분기 말", _on("signup_on", "=", "2026-05-31"))
    ends = _on("signup_on", "in", ["2025-12-31", "2026-06-30"])
    assert _held("2분기 말", ends) and _held("4분기 말", ends) and not _held("3분기 말", ends)


def test_the_day_after_the_last_ends_a_period_as_the_last_does():
    whole = (_on("signup_on", ">=", "2026-04-01"), _on("signup_on", "<", "2026-07-01"))
    assert _held("2분기", *whole) and _held("6월", *whole) and not _held("7월", *whole)
    after = (_on("signup_on", ">", "2026-03-31"), _on("signup_on", "<=", "2026-06-30"))
    assert _held("2분기", *after) and not _held("5월", *after)


def test_an_end_by_itself_is_said_by_its_day_or_the_one_beside_it():
    since = _on("signup_on", ">=", "1993-01-01")
    assert _held("1993년부터", since) and _held("after 1992", since) and not _held("1991년", since)
    past = _on("signup_on", ">", "1992-12-31")
    assert _held("1993년부터", past) and _held("after 1992", past)
    # Rows that end before a day are of every day till then: April's first is no end of March.
    before = _on("signup_on", "<", "2026-04-01")
    assert _held("4월 이전", before) and not _held("3월", before)
    until = _on("signup_on", "<=", "2026-03-31")
    assert _held("3월까지", until) and _held("4월 전", until) and not _held("5월", until)


def test_a_length_of_time_is_counted_back_from_the_day_asked():
    since = _on("signup_on", ">=", "2026-11-24")
    assert not _held("최근 30일", since)
    with asked_on(TODAY):
        assert (
            _held("최근 30일", since)
            and _held("지난 1개월", since)
            and not _held("최근 7일", since)
        )
        quarter = _on("signup_on", ">=", "2026-09-24")
        assert _held("지난 1개 분기", quarter) and _held("3 months", quarter)


def test_a_length_of_time_may_begin_with_the_first_of_its_months_or_years():
    def since(first: str) -> dict:
        return _on("signup_on", ">=", first)

    assert not _held("최근 5년", since("2022-01-01"))
    with asked_on(TODAY):
        for first, held, not_held in (
            ("2022-01-01", ["최근 5년", "last 60 months"], ["최근 4년", "최근 6년", "49개월"]),
            ("2026-11-01", ["최근 2개월"], ["최근 3개월", "최근 5개월"]),
            ("2026-10-01", ["최근 3개월", "최근 1개 분기"], ["최근 5개월", "5개 분기"]),
            # From no first of a month, and of years, from no January.
            ("2022-01-15", [], ["최근 5년", "최근 60개월"]),
            ("2022-03-01", ["최근 58개월"], ["최근 5년", "최근 4년"]),
        ):
            assert [q for q in (*held, *not_held) if _held(q, since(first))] == held, first
            # An end of today or yesterday is now; one before is a period of its own.
            for last in ("2026-12-24", "2026-12-23"):
                till = _on("signup_on", "between", [first, last])
                assert [q for q in (*held, *not_held) if _held(q, till)] == held, first
        assert not _held("최근 5년", _on("signup_on", "between", ["2022-01-01", "2026-12-22"]))


def test_a_period_of_no_number_is_held_by_any_date():
    assert _held("지난달", BORN) and not _held("지난달")
    assert not _held("지난달", _on("grade", "=", "G"))
    # One a date leaves out keeps the rows of no days in particular.
    assert not _held("지난달", _on("signup_on", "!=", "2026-03-01"))


def test_days_are_read_as_they_are_written():
    known = _known()
    known.tables[0].columns += [
        column("joined_ym", "string", "code"),
        column("joined_year", "int", "code"),
        column("joined_month", "int", "code"),
        column("points", "int", "measure"),
        column("left_on", "string", "time"),
        column("called_at", "timestamp", "code"),
    ]

    def held(quote: str, *filters: dict) -> bool:
        return _held(quote, *filters, known=known)

    for value in ("202603", "2026-03"):
        assert held("3월", _on("joined_ym", "=", value))
        assert not held("4월", _on("joined_ym", "=", value))
    assert held("3월", _on("joined_ym", "like", "2026-03%"))
    assert held("3월과 5월", _on("joined_ym", "in", ["202603", "202605"]))
    assert not held("4월", _on("joined_ym", "in", ["202603", "202608"]))
    assert held("2026년", _on("joined_year", "=", "2026"))
    assert held("'26", _on("joined_year", "=", "2026"))
    assert not held("11월", _on("joined_year", "=", "2026"))
    # A month in a column of its own.
    assert held("3월", _on("joined_month", "=", "3")) and not held(
        "4월", _on("joined_month", "=", "3")
    )
    # So many days in a column of numbers; an amount is no month it writes like one.
    assert held("90일 이상", _on("points", ">=", "90")) and not held(
        "3월", _on("points", "=", "202603")
    )
    for number in ("3", "202603", "2026-03"):
        assert not held("3월", _on("member_id", "=", number))
    assert held("3월 5일", _on("signup_on", "=", "20260305"))
    assert held("3월", _on("signup_on", ">=", "2026-03-01 00:00:00"))


def _kept_otherwise() -> KnowledgeSnapshot:
    """Members whose dates are kept by the hour, by a number for the year and one for the month,
    and by words; and orders with a month of their own."""
    known = _known()
    known.tables[0].columns += [
        column("called_at", "timestamp", "time"),
        column("joined_year", "int", "code"),
        column("joined_month", "int", "code"),
        column("left_month", "int", "code"),
        column("joined_in", "string", "dimension"),
        column("points", "int", "measure"),
    ]
    known.tables[1].columns += [column("sold_month", "int", "code")]
    return known


def test_the_months_of_a_year_in_columns_of_their_own_are_the_days_of_them():
    known = _kept_otherwise()
    year = _on("joined_year", "=", "2026")

    def held(quote: str, *filters: dict) -> bool:
        return _held(quote, *filters, known=known)

    def month(op: str, value: Any, name: str = "joined_month", of: str = MEMBERS) -> dict:
        return _on(name, op, value, of=of)

    for months in (
        [month("in", ["4", "5", "6"])],
        [month("in", ["6", "04", "05"])],
        [month("between", ["4", "6"])],
        [month(">=", "4"), month("<=", "6")],
        [month(">", "3"), month("<", "7")],
    ):
        for quote in ("2분기", "2026년 2분기", "4월부터 6월", "3개월", "Q2 2026"):
            assert held(quote, year, *months), (quote, months)
        for quote in ("8월", "2025년 2분기", "9개월"):
            assert not held(quote, year, *months), (quote, months)
        # Of no year: each month by its number, and no quarter.
        assert not held("2분기", *months), months
    assert held("2분기", _on("joined_year", "in", ["2026"]), month("between", ["4", "6"]))
    third = month("in", ["7", "8", "9"])
    assert held("3분기", year, third)
    for apart in (
        # Of two years, or of a year and all after it.
        [_on("joined_year", "in", ["2025", "2026"]), third],
        [_on("joined_year", ">=", "2026"), third],
        # Months apart, of another table, of two columns, and what is no month at all.
        [year, month("in", ["7", "9"])],
        [year, month("in", ["7", "8", "9"], "sold_month", ORDERS)],
        [year, third, month("in", ["7", "8", "9"], "left_month")],
        [year, month("in", ["7", "8", "9"], "points")],
        [year, month("in", ["7", "8", "19"])],
        [year, month("like", "7")],
        [year, month(">=", "9"), month("<=", "2")],
    ):
        assert not held("3분기", *apart), apart


def test_a_value_that_writes_a_year_among_letters_is_a_date():
    known = _kept_otherwise()

    def held(quote: str, value: str, name: str = "joined_in") -> bool:
        return _held(quote, _on(name, "=", value), known=known)

    assert held("지난 회계연도", "FY2025") and held("2025 회계연도", "FY2025")
    assert not held("2024 회계연도", "FY2025")
    assert held("이번 분기", "2026Q3") and held("3분기", "2026Q3") and not held("2분기", "2026Q3")
    assert held("3월", "2026/03") and not held("4월", "2026/03")
    # No year among other digits, nor in an amount.
    assert not held("지난 회계연도", "A120250") and not held("지난 회계연도", "2025", "points")


def test_a_value_of_no_number_is_a_period_that_says_it():
    known = _kept_otherwise()

    def held(quote: str, *values: str, year: bool = False) -> bool:
        kept = [_on("joined_in", "in", list(values))]
        return _held(quote, *kept, *[_on("joined_year", "=", "2026")] * year, known=known)

    assert held("in March", "March") and held("in march", "MARCH") and held("March", "May", "March")
    assert not held("in March", "Mar") and not held("in May", "March")
    assert (
        held("상반기", "상반기")
        and held("올해 상반기에", "상반기")
        and not held("하반기", "상반기")
    )
    # A letter in a longer word is no word of it.
    assert not held("지난주", "주")
    # The rest of a period of a year may be the word.
    assert held("2026년 3월", "March", year=True) and not held("2025년 3월", "March", year=True)
    assert not _held("2026년 3월", _on("joined_year", "=", "2026"), known=known)


def test_the_hours_a_condition_writes_are_held_and_said():
    known = _kept_otherwise()

    def at(op: str, value: str) -> dict:
        return _on("called_at", op, value)

    def days(*filters: dict) -> list[str]:
        spec = _spec(["오늘"], _count("전화", *filters))
        return [n.text for n in said(known, spec)]

    nine, noon = at(">=", "2026-12-24 09:00:00"), at("<", "2026-12-24T12:30")
    for quote in ("오늘 9시부터", "12시 30분까지", "12월 24일 9시"):
        assert _held(quote, nine, noon, known=known), quote
    assert not _held("10시", nine, noon, known=known)
    late = at(">", "2026-12-24 21:00:00")
    assert _held("오후 9시 이후", late, known=known) and _held("21시", late, known=known)
    midnight = at("<", "2026-12-24 00:30:00")
    assert not _held("0시", midnight, known=known)
    said_as = "전화: called_at이(가) {}인 행으로 계산했습니다.".format
    for kept, shown in (
        ((nine, noon), "2026-12-24 09:00~2026-12-24 12:30"),
        ((nine,), "2026-12-24 09:00부터"),
        ((late,), "2026-12-24 21:00부터"),
        ((noon,), "2026-12-24 12:30까지"),
        # A day written with no hour, or by its first or last minute, is all of it.
        ((nine, at("<=", "2026-12-25")), "2026-12-24 09:00~2026-12-25 24:00"),
        ((at(">=", "2026-12-23"), noon), "2026-12-23 00:00~2026-12-24 12:30"),
        ((at("between", ["2026-12-24 00:00", "2026-12-24 23:59:59"]),), "2026-12-24~2026-12-24"),
        # The narrowest of the hours of a day, and none of a day that bounds nothing.
        ((nine, at(">=", "2026-12-24 10:00:00")), "2026-12-24 10:00부터"),
        ((noon, at("<=", "2026-12-24 11:00:00")), "2026-12-24 11:00까지"),
        ((nine, at(">=", "2026-12-25")), "2026-12-25부터"),
    ):
        assert days(*(kept if isinstance(kept, tuple) else (kept,))) == [said_as(shown)], kept


def test_a_figure_kept_by_the_month_s_number_is_not_said_to_have_no_date():
    known = _kept_otherwise()
    third = _count("주문", _on("sold_month", "=", "3", of=ORDERS), of=ORDERS)
    fifth = _count("주문", _on("sold_month", "=", "5", of=ORDERS), of=ORDERS)
    march = _count("가입자", MARCH)
    of_march = ["가입자: signup_on이(가) 2026-03-01~2026-03-31인 행으로 계산했습니다."]
    assert [n.text for n in said(known, _spec(["3월"], march, third))] == of_march
    assert [n.text for n in said(known, _spec(["3월"], march, fifth))] == [
        *of_march,
        "주문: 날짜 조건 없이 계산했습니다.",
    ]


def test_a_figure_made_of_others_holds_a_period_one_of_them_does():
    """Named by the month: a change from February, a rate of a rate, and one of itself."""
    february = _count("2월", _on("signup_on", "between", ["2026-02-01", "2026-02-28"]))
    march, every, grade_g = _count("가입자", MARCH), _count("전체"), _count("G등급", G)

    def named(*figures: dict) -> tuple[str, ...]:
        spec = _spec(["3월"], *figures, _count("3월 가입자", MARCH))
        return unheld(SNAPSHOT, "3월 가입자 비율은?", spec).figures

    def made(op: str, of: int, other: int | None) -> dict:
        return {"label": f"3월 {op}", "derive": {"op": op, "of": of, "other": other}}

    assert not named(march, february, made("change_rate", 0, 1))
    assert not named(february, march, made("change_rate", 0, 1))
    assert named(grade_g, every, made("ratio", 0, 1)) == ("3월 ratio",)
    assert named(grade_g, every, RATE, made("rank", 2, None)) == ("3월 rank",)
    assert not named(grade_g, march, RATE, made("rank", 2, None))


def test_a_period_held_some_other_way_than_by_dates_compared_is_held():
    def held(quote: str, **more: Any) -> bool:
        return not unheld(SNAPSHOT, quote, _spec([quote], _count("수", of=ORDERS, **more)))

    # Rows within some days of another date, before it or after.
    signed = {"table": MEMBERS, "column": "signup_on"}
    window = {"column": {"table": ORDERS, "column": "ordered_on"}, "anchor": signed}
    assert held("30일 이내", window=window | {"end_days": 30})
    assert held("이전 7일", window=window | {"start_days": -7, "end_days": 0})
    assert not held("60일 이내", window=window | {"end_days": 30})
    assert held("가입 직후", window=window | {"end_days": 1})
    # The subjects with rows elsewhere: in a period of their own, some months or days later, and
    # with no time said of them.
    rows = {"table": ORDERS, "subject": MEMBERS}
    march = {"start": "2026-03-01", "end": "2026-03-31", "quote": "2026년 3월"}
    later = rows | {"date": "ordered_on", "of": signed}
    assert held("2026년 3월", rows_in=[rows | {"period": march}])
    assert held("3개월 뒤", rows_in=[later | {"after": 3}]) and held("다음 달", rows_in=[later])
    assert held("30일 이내", rows_in=[later | {"start_days": 0, "end_days": 30}])
    assert not held("60일 이내", rows_in=[later | {"start_days": 0, "end_days": 30}])
    assert not held("다음 달", rows_in=[rows]) and not held("1월", rows_in=[rows])
    # Groups of so many days.
    aged = {"table": MEMBERS, "column": "grade", "label": "휴면", "bins": [30, 60]}
    assert not unheld(SNAPSHOT, "60일", _spec(["60일"], _count("수"), dimensions=[aged]))
    assert unheld(SNAPSHOT, "90일", _spec(["90일"], _count("수"), dimensions=[aged]))
    # As things are now, and till now: the sense of time says it.
    for sense, read in (("day_state", True), ("to_date", True), ("period", False)):
        found = unheld(SNAPSHOT, "현재", _spec(["현재"], _count("수"), time_sense=sense))
        assert bool(found) != read


MONTHLY = {"table": MEMBERS, "column": "signup_on", "time_grain": "month", "label": "월"}
GRADE = {"table": MEMBERS, "column": "grade", "label": "등급"}
AVERAGE = {"aggregation": "avg", "table": "over", "column": "m0", "label": "평균"}
SIGNED = {"table": MEMBERS, "column": "signup_on"}


@pytest.mark.parametrize(
    "in_time",
    [
        _spec([], _count("수"), dimensions=[MONTHLY]),
        _spec([], AVERAGE, over={"measures": [_count("수")], "dimensions": [MONTHLY]}),
        _spec(
            [],
            _count("수"),
            dimensions=[{"table": "over", "column": "d0", "time_grain": "year", "label": "해"}],
            over={"measures": [_count("수")], "dimensions": [GRADE]},
        ),
        _spec([], _count("수", aggregation="last", column="grade", by="signup_on")),
        _spec([], _count("수", gap={"by": "signup_on", "per": "member_id"})),
        _spec([], _count("수", between={"start": SIGNED, "end": SIGNED})),
        _spec([], _count("수", period_shift="previous")),
        _spec(
            [],
            AVERAGE,
            over={"measures": [_count("수", period_shift="previous")], "dimensions": [GRADE]},
        ),
        _spec([], _count("수"), newest_period_first=True),
        _spec(
            [],
            funnel={
                "table": ORDERS,
                "subject": "member_id",
                "time": "ordered_on",
                "steps": [{"label": "처음"}, {"label": "다음"}],
            },
        ),
    ],
    ids=lambda spec: "-".join(sorted(spec.model_dump(exclude_defaults=True))),
)
def test_a_reading_of_rows_in_time_holds_a_period_of_no_number(in_time):
    listed = _spec(["월별"], _count("수")).stated
    assert not unheld(SNAPSHOT, "월별", in_time.model_copy(update={"stated": listed}))
    # Nor is any of its figures said to be of every date beside one of a period.
    beside = in_time.model_copy(
        update={
            "stated": listed,
            "measures": [*in_time.measures, *_spec([], _count("3월", MARCH)).measures],
        }
    )
    assert "sense.undated" not in {n.code for n in said(SNAPSHOT, beside)}


def test_what_keeps_every_row_keeps_each_figure_s():
    # A condition of the whole question is each figure's, one named by the month too.
    shared = _spec(["3월"], _count("3월 가입자"), filters=[MARCH])
    assert not unheld(SNAPSHOT, "3월 가입자", shared)
    # So is one on the rows counted within, and one of the outer question on their month.
    within = {"measures": [_count("3월 가입자")], "dimensions": [GRADE], "filters": [MARCH]}
    assert not unheld(SNAPSHOT, "3월", _spec(["3월"], AVERAGE, over=within))
    monthly = {"measures": [_count("가입자")], "dimensions": [MONTHLY]}
    of_march = _on("d0", "=", "2026-03-01", of="over")
    assert unheld(SNAPSHOT, "3월", _spec(["3월"], AVERAGE, over=monthly))
    assert not unheld(SNAPSHOT, "3월", _spec(["3월"], AVERAGE, over=monthly, filters=[of_march]))
    kept = _spec(["3월"], AVERAGE | {"filters": [of_march]}, over=monthly)
    assert not unheld(SNAPSHOT, "3월", kept)
    # The figures of an outer question are of those within: their days are said, not its own.
    assert [n.text for n in said(SNAPSHOT, _spec(["3월"], AVERAGE, over=within))] == [
        "3월 가입자: signup_on이(가) 2026-03-01~2026-03-31인 행으로 계산했습니다."
    ]


def test_a_name_or_a_word_of_the_project_s_may_hold_the_period():
    def term(name: str, meaning: str, **structure: Any) -> TermKnowledge:
        return TermKnowledge.model_validate(
            {
                "term": name,
                "meaning": meaning,
                "source": "user",
                "added_by": "ed",
                "added_at": datetime(2026, 12, 1, tzinfo=UTC),
                "structure": {"table": MEMBERS} | structure,
            }
        )

    joined = {"table": MEMBERS, "column": "signup_on", "op": ">=", "value": "2026-12-01"}
    bought = {"table": ORDERS, "within_days": 90, "time_column": "ordered_on"}
    known = _known(
        terms=[
            term("신규 회원", "얼마 전 가입", conditions=[joined]),
            term("구매 회원", "주문이 있는 회원", related_rows=[bought]),
            term("등급 회원", "30일마다 등급을 매긴 회원"),
        ]
    )
    for quote, name in (("최근", "신규 회원"), ("최근", "구매 회원"), ("90일", "구매 회원")):
        assert _held(quote, used_terms=[name], known=known)
        assert not _held(quote, known=known)
    assert _held("30일", used_terms=["등급 회원"], known=known)
    assert not _held("최근", used_terms=["등급 회원"], known=known)
    # A metric's own condition, its label, and its table's.
    march = Filter(column="ordered_on", op="like", value="2026-03%")
    sales = SNAPSHOT.metrics[0]
    for metric in (
        sales.model_copy(update={"filters": [march]}),
        sales.model_copy(update={"label": "3월 매출"}),
    ):
        held = _spec(["3월"], SALES | {"label": "매출"})
        assert not unheld(_known(metrics=[metric]), "3월", held)
    # A table for each year, and a column for each, by their labels or their names.
    yearly = _known()
    yearly.tables[1].label = "2025년 주문"
    yearly.tables[1].columns += [column("amount_2024", "double", "measure")]
    yearly.tables[1].columns[2].label = "2023년 금액"

    def summed(name: str) -> dict:
        return {"aggregation": "sum", "table": ORDERS, "column": name, "label": "금액"}

    read = {"left": {"column": {"table": ORDERS, "column": "amount_2024"}}, "op": "/"}
    share = {"aggregation": "avg", "table": ORDERS, "label": "비율"}
    share["expression"] = read | {"right": {"number": 2}}
    for year, figure, held in (
        ("2025년", _count("주문", of=ORDERS), True),
        ("2024년", _count("주문", of=ORDERS), False),
        ("2024년", summed("amount_2024"), True),
        ("2023년", summed("amount"), True),
        ("2023년", summed("amount_2024"), False),
        ("2024년", share, True),
    ):
        assert bool(unheld(yearly, year, _spec([year], figure))) != held, (year, figure)


def test_a_spec_whose_period_is_every_figure_s_is_not_read_here():
    """Its days are checked against the question's words where they are read (relative_days), so
    even other days than those are left to it."""
    period = {"start": "2026-03-01", "end": "2026-03-31", "quote": "2026년 3월"}
    figure = _count("가입자", MARCH)
    asked = "5월 가입자 수는?"
    of_all = (
        _spec(["5월"], figure, period=period),
        _spec(["5월"], figure, period_relative={"relative": "last_month"}),
        _spec(["5월"], AVERAGE, over={"measures": [figure], "dimensions": [], "period": period}),
        # One of several questions, read apart.
        _spec(["5월"], figure, parts=["5월 가입자 수", "6월 가입자 수"]),
    )
    for spec in of_all:
        assert not unheld(SNAPSHOT, asked, spec) and not said(SNAPSHOT, spec)
    assert unheld(SNAPSHOT, asked, _spec(["5월"], figure)) == Unheld(("5월",), ())
    # None of a spec that answers nothing, nor words listed that the question does not say.
    nothing = QuerySpec(answerable=False, reason="없음", stated=_spec(["5월"], figure).stated)
    assert not unheld(SNAPSHOT, asked, nothing)
    assert not unheld(SNAPSHOT, "가입자 수는?", _spec(["5월"], figure))
    # Nor of one that lists none: its days are its writer's own.
    assert not unheld(SNAPSHOT, asked, _spec([], figure)) and not said(SNAPSHOT, _spec([], figure))
    number = [{"kind": "number", "quote": "5월", "value": 5}]
    assert not unheld(SNAPSHOT, asked, _spec([], figure, stated=number))


def test_the_days_said_are_those_every_condition_of_the_figure_leaves():
    both = (_on("signup_on", ">=", "2026-03-01"), _on("signup_on", ">", "2026-03-09"))
    ends = (_on("signup_on", "<", "2026-03-31"), _on("signup_on", "<=", "2026-04-30"))
    spec = _spec(["3월"], _count("가입자", *both, *ends))
    assert [n.text for n in said(SNAPSHOT, spec)] == [
        "가입자: signup_on이(가) 2026-03-10~2026-03-30인 행으로 계산했습니다."
    ]
    # One of some days apart says no first and last; one of the days of another row, neither.
    apart = _on("signup_on", "in", ["2026-03-01", "2026-05-01"])
    one = _on("signup_on", "in", ["2026-03-01"])
    tree = {"any_of": [MARCH, APRIL]}
    path = _on("signup_on", "between", MARCH["value"], via=[f"{ORDERS}->{MEMBERS}"])
    for elsewhere in (tree, path, _on("grade", "=", "2026-03-01")):
        assert not said(SNAPSHOT, _spec(["3월"], _count("가입자", elsewhere)))
    assert not said(SNAPSHOT, _spec(["3월"], _count("가입자", apart)))
    assert "2026-03-01~2026-03-01" in said(SNAPSHOT, _spec(["3월"], _count("가입자", one)))[0].text
    # A date by its column's role or its type, by the column's label.
    known = _known()
    known.tables[0].columns += [
        column("left_on", "string", "time"),
        column("called_at", "timestamp", "code"),
    ]
    known.tables[0].columns[-2].label = "탈퇴일"
    for name, shown in (("left_on", "탈퇴일"), ("called_at", "called_at")):
        since = _spec(["3월"], _count("회원", _on(name, ">=", "2026-03-01")))
        assert [n.text for n in said(known, since)] == [
            f"회원: {shown}이(가) 2026-03-01부터인 행으로 계산했습니다."
        ]
        # A day written as no day is read is a date's all the same.
        odd = _spec(["지난달"], _count("회원", _on(name, ">=", "Mar 1")))
        assert not unheld(known, "지난달", odd) and not said(known, odd)
    # No figure beside it is of a period: every one is, which is sent back, not said.
    assert not said(SNAPSHOT, _spec(["3월"], _count("가입자"), _count("전체")))
