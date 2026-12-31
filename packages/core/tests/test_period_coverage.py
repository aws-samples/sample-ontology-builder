"""A period the question states that no figure's dates hold is sent back once, told which, and not
answered with other rows' counts; where each figure's period is its own, the answer says which days
it counted and which figure is of every date (query/period_coverage.py)."""

import calendar
import json
import sys
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from core.analysis.interpret import Filter
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge, TermKnowledge
from core.query import condition_coverage
from core.query.answer import Answer, answer
from core.query.counted_days import asked_on
from core.query.engines import ReplayEngine
from core.query.held import HeldDefinition
from core.query.period_coverage import (
    OneSided,
    Unheld,
    one_sided,
    rate_repair,
    read_again,
    repair,
    said,
    still_unheld,
    unheld,
    with_its_periods,
)
from core.query.spec import QuerySpec
from core.query.untold_values import REST_KEPT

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
    question: str,
    *specs: QuerySpec | dict,
    known: KnowledgeSnapshot = SNAPSHOT,
    rows: dict[str, list[tuple]] = ROWS,
) -> tuple[Answer, list[str]]:
    """The answer to `question` by a writer that writes each spec in turn (one given as it is may
    be none), and the last of them from then on; and what it was given each time."""
    # Every field written, one that says nothing too: what is left out stays as it was.
    written = [s if isinstance(s, dict) else s.model_dump(mode="json") for s in specs]
    given: list[str] = []

    class Turns(FakeModel):
        def converse(self, **request):
            self.spec = written[min(len(given), len(written) - 1)] | {"answerable": True}
            given.append(json.dumps(request["messages"], ensure_ascii=False))
            return super().converse(**request)

    model = Turns(written[0])
    found = answer(
        question, known, client=model, model_id="m", run_sql=on_duck(known, rows), today=TODAY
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
    "a metric of every day": ("3월 매출은?", _spec(["3월"], SALES | {"label": "매출"}), ["3월"]),
    "another month of the year, en": (
        "How many members signed up in March 2026?",
        _spec(["March 2026"], _count("Members", APRIL), time_sense="period"),
        ["March 2026"],
    ),
    "another month, en": (
        "How many members signed up in March?",
        _spec(["March"], _count("Members", APRIL), time_sense="period"),
        ["March"],
    ),
    "rows of every day": ("3월 가입자 수는?", _spec(["3월"], _count("가입자")), ["3월"]),
    "rows of every day for each of two months": (
        "3월과 4월 가입자 수는?",
        _spec(["3월", "4월"], _count("3월"), _count("4월")),
        ["3월", "4월"],
    ),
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


# An end by itself that may be all a period asks, or the period with its other end left out: the
# question, the period's words, the end, the condition, and what its rows come to.
BEFORE_APRIL = _on("signup_on", "<", "2026-04-01")
END_OF_MARCH = (date(2026, 3, 31), "till")
ALONE: dict[str, tuple[str, str, Any, dict, str]] = {
    "a month, ko": ("3월까지 가입한 회원 수는?", "3월까지", END_OF_MARCH, BEFORE_APRIL, "3"),
    "a month, ja": ("3月までに登録した会員は何人?", "3月まで", END_OF_MARCH, BEFORE_APRIL, "3"),
    "a month, en": (
        "How many members had signed up by the end of March?",
        "by the end of March",
        END_OF_MARCH,
        BEFORE_APRIL,
        "3",
    ),
    "a quarter, en": (
        "How many members had signed up by the end of Q2?",
        "by the end of Q2",
        (date(2026, 6, 30), "till"),
        _on("signup_on", "<", "2026-07-01"),
        "5",
    ),
    "a quarter, ko": (
        "2분기까지 가입한 회원 수는?",
        "2분기까지",
        (date(2026, 6, 30), "till"),
        _on("signup_on", "<", "2026-07-01"),
        "5",
    ),
    "a year, en": (
        "How many members had signed up by the end of 2025?",
        "by the end of 2025",
        (date(2025, 12, 31), "till"),
        _on("signup_on", "<", "2026-01-01"),
        "1",
    ),
    "a year, ja": (
        "2025年までに登録した会員は何人?",
        "2025年まで",
        (date(2025, 12, 31), "till"),
        _on("signup_on", "<", "2026-01-01"),
        "1",
    ),
    # A year's last month and its first are said by the year alone, whichever way they are written.
    "the last month of a year, ko": (
        "12월까지 가입한 회원 수는?",
        "12월까지",
        (date(2025, 12, 31), "till"),
        _on("signup_on", "<", "2026-01-01"),
        "1",
    ),
    "the last month of a year by its last day, ja": (
        "12月までに登録した会員は何人?",
        "12月まで",
        (date(2025, 12, 31), "till"),
        _on("signup_on", "<=", "2025-12-31"),
        "1",
    ),
    "the first month of a year, ko": (
        "작년 1월부터 가입한 회원 수는?",
        "작년 1월부터",
        (date(2025, 1, 1), "from"),
        _on("signup_on", ">=", "2025-01-01"),
        "5",
    ),
    "the first quarter of a year, en": (
        "How many members have signed up since Q1 of last year?",
        "since Q1 of last year",
        (date(2025, 1, 1), "from"),
        _on("signup_on", ">=", "2025-01-01"),
        "5",
    ),
    "the first day of a year, ja": (
        "昨年1月1日から登録した会員は何人?",
        "昨年1月1日から",
        (date(2025, 1, 1), "from"),
        _on("signup_on", ">", "2024-12-31"),
        "5",
    ),
}
ALONE_ASKED = " 없이 적어 "


@pytest.mark.parametrize("shape", ALONE)
def test_an_end_by_itself_is_answered_when_written_so_again(shape):
    """ "Until March" is written right as before April 1, and so is March, its first day left out:
    its writer is asked which, once, and the same again is what was asked (the review of
    2026-12-27: each such question was refused, however often it was written right)."""
    question, words, end, condition, count = ALONE[shape]
    written = _spec([words], _count("가입자", condition), time_sense="period")
    assert unheld(SNAPSHOT, question, written) == Unheld(ends=((words, end),))
    found, given = _asked(question, written)
    assert (found.status, found.rows, found.fallthrough) == ("answered", [[count]], [])
    told = repair(Unheld(ends=((words, end),)))
    assert [told in g for g in given] == [False, True] and "계산에 없습니다" not in given[1]
    of = "까지" if end[1] == "till" else "부터"
    assert _said(found) == [f"가입자: signup_on이(가) {end[0]}{of}인 행으로 계산했습니다."]
    # The first reading left out nothing, and no condition of the question was missing from it.
    codes = {n.code for n in found.notes}
    assert not codes & {"sent_back.condition_dropped", "answer.retried_sent_back"}


def test_what_is_told_of_an_end_by_itself_says_its_rows_and_how_the_other_end_is_written():
    till, since = (
        repair(Unheld(ends=((words, (day, side)),)))
        for words, day, side in (
            ("3월까지", date(2026, 3, 31), "till"),
            ("1월부터", date(2026, 1, 1), "from"),
        )
    )
    assert till == (
        "이 스펙은 질문의 '3월까지'을(를) 시작 없이 적어 2026-03-31까지의 모든 행을 셉니다. "
        "질문이 그날까지의 모든 행을 물었으면 이 조건을 그대로 두고, 그 기간의 행만 물었으면 "
        "그 시작을 >=로 더 적으세요."
    )
    assert since == (
        "이 스펙은 질문의 '1월부터'을(를) 끝 없이 적어 2026-01-01부터의 모든 행을 셉니다. "
        "질문이 그날부터의 모든 행을 물었으면 이 조건을 그대로 두고, 그 기간의 행만 물었으면 "
        "그 끝을 <=로 더 적으세요."
    )


@pytest.mark.parametrize(
    ("question", "words", "left_out", "whole", "count", "days"),
    [
        ("3월 가입자 수는?", "3월", ("<", "2026-04-01"), MARCH, "2", "2026-03-01~2026-03-31"),
        ("3月の登録者数は?", "3月", ("<", "2026-04-01"), MARCH, "2", "2026-03-01~2026-03-31"),
        (
            "How many signed up in Q4 of last year?",
            "Q4 of last year",
            ("<=", "2025-12-31"),
            _on("signup_on", "between", ["2025-10-01", "2025-12-31"]),
            "1",
            "2025-10-01~2025-12-31",
        ),
        (
            "작년 12월 가입자 수는?",
            "작년 12월",
            ("<=", "2025-12-31"),
            _on("signup_on", "between", ["2025-12-01", "2025-12-31"]),
            "1",
            "2025-12-01~2025-12-31",
        ),
    ],
)
def test_the_other_end_of_a_period_is_written_when_asked_of_it(
    question, words, left_out, whole, count, days
):
    alone = _spec([words], _count("가입자", _on("signup_on", *left_out)), time_sense="period")
    found, given = _asked(question, alone, _spec([words], _count("가입자", whole)))
    assert found.rows == [[count]] and [ALONE_ASKED in g for g in given] == [False, True]
    assert _said(found) == [f"가입자: signup_on이(가) {days}인 행으로 계산했습니다."]
    assert "answer.retried_sent_back" in {n.code for n in found.notes}


def test_an_end_by_itself_is_not_answered_where_no_one_asked_of_it():
    """The reading told that no date holds the period writes one, and the one asked of an end
    writes another: which was meant is not known, and there is no reading left to ask."""
    question = "3월까지 가입한 회원 수는?"

    def read(*conditions: dict) -> QuerySpec:
        return _spec(["3월까지"], _count("가입자", *conditions))

    before, later = read(BEFORE_APRIL), read(_on("signup_on", "<", "2026-05-01"))
    for first, again in ((read(), before), (before, later), (before, read())):
        found, given = _asked(question, first, again)
        assert len(given) == 2 and not found.rows
        assert [f.kind for f in found.fallthrough] == ["period.unheld"]
        assert "(3월까지)" in found.message
    # Told on a later reading, as a period no date holds is, it has a reading more to say so.
    nowhere = read(MARCH, _on("no_such_column", "=", "1"))
    found, given = _asked(question, nowhere, before)
    assert found.rows == [["3"]] and [ALONE_ASKED in g for g in given] == [False, False, True]


def test_a_figure_of_every_date_beside_an_end_by_itself_is_answered_once_that_is_confirmed():
    """Neither has a time of its own, and one no date at all: read by the period the other holds,
    as beside a month of its own (settle)."""
    question = "3월까지 가입한 회원과 전체 회원 수는?"
    figures = _count("3월까지 가입", BEFORE_APRIL), _count("전체")
    found, given = _asked(question, _spec(["3월까지"], *figures, time_sense="period"))
    assert found.rows == [["3", "5"]] and [ALONE_ASKED in g for g in given] == [False, True]
    assert _said(found) == [
        "3월까지 가입: signup_on이(가) 2026-03-31까지인 행으로 계산했습니다.",
        "전체: 날짜 조건 없이 계산했습니다.",
    ]


def test_the_words_of_the_period_may_be_others_when_it_is_written_again():
    question = "올해 3월까지 가입한 회원 수는?"
    found, given = _asked(
        question,
        _spec(["3월까지"], _count("가입자", BEFORE_APRIL)),
        _spec(["올해 3월까지"], _count("3월까지 가입자", BEFORE_APRIL)),
    )
    assert found.rows == [["3"]] and len(given) == 2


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


def _made(op: str) -> dict:
    return RATE | {"derive": RATE["derive"] | {"op": op}}


# Two figures and what is made of them, one alone of the period: the periods listed, the three, the
# one of every date as its question means it, and the row each of the two readings gives.
OF_MARCH, EVERY = _count("3월", MARCH), _count("전체")
ONE_SIDE = {
    "grade G in a month": (
        "3월 가입자 중 G등급 비율은?",
        ["3월"],
        [_count("G등급", MARCH, G), EVERY, RATE],
        _count("3월", MARCH),
        [["1", "5", "0.2"], ["1", "2", "0.5"]],
    ),
    "another date in a month": (
        "3月の登録会員のうち1993年以降生まれの割合は?",
        ["3月"],
        [_count("以降", MARCH, _on("birth_on", ">=", "1993-01-01")), EVERY, RATE],
        _count("3月", MARCH),
        [["1", "5", "0.2"], ["1", "2", "0.5"]],
    ),
    "a month in this year": (
        "올해 가입자 중 3월 가입자의 비율은?",
        ["올해", "3월"],
        [OF_MARCH, EVERY, RATE],
        _count("올해", _on("signup_on", ">=", "2026-01-01")),
        [["2", "5", "0.4"], ["2", "4", "0.5"]],
    ),
    # Its writer lists the month alone: what it is a share of is asked all the same.
    "a month in a half": (
        "Of the sign-ups of the first half of 2026, what share came in March?",
        ["March"],
        [OF_MARCH, EVERY, RATE],
        _count("H1", _on("signup_on", "between", ["2026-01-01", "2026-06-30"])),
        [["2", "5", "0.4"], ["2", "4", "0.5"]],
    ),
    "the change on the month before": (
        "4월 가입자 수의 전월 대비 증가율은?",
        ["4월"],
        [_count("4월", APRIL), EVERY, _made("change_rate")],
        _count("3월", MARCH),
        [["1", "5", "-0.8"], ["1", "2", "-0.5"]],
    ),
    "how many more than the month before": (
        "How many more sign-ups were there in April than in the month before?",
        ["April"],
        [EVERY, _count("April", APRIL), _made("difference")],
        _count("March", MARCH),
        [["5", "1", "4"], ["2", "1", "1"]],
    ),
}
ASKED_ABOUT = "다음 측정은 두 수로 만드는데"


@pytest.mark.parametrize("shape", ONE_SIDE)
def test_a_figure_made_of_a_period_s_rows_and_of_every_date_s_is_asked_about_once(shape):
    """The share of grade G in March's sign-ups with the month left out below, and March's sign-ups
    of grade G in all members: one spec says both, so its writer says which it is. So of a share
    of a longer time, and of what a month is held against."""
    question, periods, figures, other, (first, right) = ONE_SIDE[shape]
    written = _spec(periods, *figures, time_sense="period")
    mended = _spec(periods, *(other if f is EVERY else f for f in figures))
    found, given = _asked(question, written, mended)
    assert found.rows == [right] and [ASKED_ABOUT in g for g in given] == [False, True]
    assert "answer.retried_sent_back" in {n.code for n in found.notes}
    # Written so again, that is what was asked: answered, and said of which days each is.
    found, given = _asked(question, written)
    assert found.rows == [first] and [ASKED_ABOUT in g for g in given] == [False, True]
    assert _said(found)[1:] and _said(found)[-1] == "전체: 날짜 조건 없이 계산했습니다."


def test_what_is_told_of_a_figure_made_of_two_names_it_and_the_one_of_no_date():
    told = rate_repair(
        [
            OneSided("비율", ("올해", "3월"), "전체", True, 0),
            OneSided("증가", ("4월",), "지난달", False, 4),
        ]
    )
    each = "'비율'('올해', '3월' 기간이 없는 수: '전체'), '증가'('4월' 기간이 없는 수: '지난달')"
    assert told.startswith(ASKED_ABOUT) and f"셉니다: {each}. " in told


# March of another year beside them, and the month of each as a number of its own.
MONTHLY_KNOWN = _known()
MONTHLY_KNOWN.tables[0].columns += [column("joined_month", "int", "code")]
MONTHLY_ROWS: dict[str, list[tuple]] = {
    MEMBERS: [
        *((*row, row[1].month) for row in ROWS[MEMBERS]),
        ("u6", date(2025, 3, 9), date(1985, 5, 5), "S", 3),
    ]
}
EVERY_MARCH = _count("3월", _on("joined_month", "=", "3"))


@pytest.mark.parametrize(
    ("question", "period"),
    [
        ("전체 회원 중 3월 가입자 비율은?", "3월"),
        ("What share of all members signed up in March?", "March"),
        ("全会員のうち3月に登録した会員の割合は?", "3月"),
    ],
)
def test_a_share_of_all_asked_about_is_answered_as_it_was_first_read(question, period):
    """Its writer leaves the other figure be and reads March again as every year's: the share is
    of the March it was first read as, for nothing but the other figure was asked. So it is where
    the figures come back with no table to count."""
    first = _spec([period], OF_MARCH, EVERY, RATE, time_sense="period")
    for again in (
        first,
        _spec([period], OF_MARCH | {"table": None}, EVERY | {"table": None}, RATE),
        _spec([period], EVERY_MARCH, EVERY, RATE),
        _spec([], EVERY_MARCH, EVERY, RATE | {"label": "3월 비율"}),
    ):
        found, given = _asked(question, first, again, known=MONTHLY_KNOWN, rows=MONTHLY_ROWS)
        assert found.rows == [["2", "6", "0.333333"]] and len(given) == 2
        assert found.columns == ["3월", "전체", "비율"] and _said(found) == [
            "3월: signup_on이(가) 2026-03-01~2026-03-31인 행으로 계산했습니다.",
            "전체: 날짜 조건 없이 계산했습니다.",
        ]
        # Nothing was left out of it: it is not said to have been read again for that.
        assert "answer.retried_sent_back" not in {n.code for n in found.notes}
    # First read as every year's, it is that.
    found, given = _asked(question, again, known=MONTHLY_KNOWN, rows=MONTHLY_ROWS)
    assert found.rows == [["3", "6", "0.5"]] and len(given) == 1


def test_the_days_of_a_share_asked_about_are_said_where_the_next_reading_lists_no_period():
    """Nothing in it is new, so the one asked about is answered: it lists the period."""
    question = "전체 회원 중 3월 가입자의 비율은?"
    first = _spec(["3월"], OF_MARCH, EVERY, RATE)
    told = _asked(question, first)[0]
    assert len(_said(told)) == 2
    for of_march in (OF_MARCH, OF_MARCH | {"table": None}, OF_MARCH | {"label": "가입자"}):
        found, given = _asked(question, first, _spec([], of_march, EVERY, RATE))
        assert (found.rows, len(given)) == (told.rows, 2), of_march
        assert _said(found) == _said(told), of_march


def test_a_share_asked_about_with_more_that_it_left_out_is_answered_as_it_is_read_again():
    """Told of a condition it dropped as well, its writer was to write more than the other figure:
    what comes back is its reading, the first no longer."""
    question = "2번 이상 산 회원 중 3월 가입자 비율은?"
    stated = [
        {"kind": "period", "quote": "3월"},
        {"kind": "number", "quote": "2번 이상", "value": 2},
    ]
    first = _spec([], OF_MARCH, EVERY, RATE, stated=stated)
    again = _spec([], EVERY_MARCH, EVERY, RATE, stated=stated)
    found, given = _asked(question, first, again, known=MONTHLY_KNOWN, rows=MONTHLY_ROWS)
    assert found.rows == [["3", "6", "0.5"]] and len(given) == 2
    assert ASKED_ABOUT in given[1] and condition_coverage.repair(["2번 이상"]) in given[1]
    assert REST_KEPT not in given[1]  # its condition is added to what it wrote, nothing taken out


def test_a_share_asked_about_alone_leaves_the_reading_that_mends_a_mistake():
    """A column there is not is told of once it is compiled, which a figure asked about is not yet:
    its writer mends what it is told of alone, and both are told."""
    question, nowhere = "G등급 회원 중 3월 가입자의 비율은?", _on("no_such_column", "=", "G")
    first = _spec(["3월"], _count("3월", MARCH, nowhere), _count("G등급", nowhere), RATE)
    right = _spec(["3월"], _count("3월", MARCH, G), _count("G등급", G), RATE)
    found, given = _asked(question, first, first, right)
    assert found.rows == [["1", "3", "0.333333"]] and len(given) == 3
    assert ASKED_ABOUT in given[1] and ASKED_ABOUT not in given[2] and "no_such_column" in given[2]
    # So is one that is no spec at all.
    unread = {"measures": [{"label": "3월", "aggregation": "count_all", "table": MEMBERS}]}
    asked = _spec(["3월"], OF_MARCH, _count("G등급", G), RATE)
    found, given = _asked(question, asked, unread, right)
    assert found.rows == [["1", "3", "0.333333"]] and len(given) == 3
    # That one more is one: a mistake made again is a later path's, as with nothing asked.
    for written, readings in (([asked, unread], 3), ([unread], 2)):
        found, given = _asked(question, *written)
        assert not found.rows and len(given) == readings
    # Once: written so yet again, a later path tries.
    found, given = _asked(question, first)
    assert not found.rows and len(given) == 3
    # Told of more than the other figure in that turn, it was the turn a mistake takes.
    lost = [{"kind": "number", "quote": "2번 이상", "value": 2}, {"kind": "period", "quote": "3월"}]
    both = first.model_dump(exclude_defaults=True) | {"stated": lost}
    told = QuerySpec.model_validate(both)
    found, given = _asked("2번 이상 산 G등급 회원 중 3월 가입자 비율은?", told, told, right)
    assert not found.rows and len(given) == 2
    assert ASKED_ABOUT in given[1] and condition_coverage.repair(["2번 이상"]) in given[1]
    # On the reading after one that could not be compiled, it is asked about all the same.
    broken = _spec(["3월"], _count("3월", MARCH, nowhere), _count("G등급", MARCH, nowhere), RATE)
    found, given = _asked(question, broken, _spec(["3월"], OF_MARCH, _count("G등급", G), RATE))
    assert found.rows == [["2", "3", "0.666667"]] and len(given) == 3
    assert "no_such_column" in given[1] and ASKED_ABOUT in given[2]


def test_more_of_the_question_read_when_asked_of_a_share_is_answered():
    """The first leaves out what else its question says of March's: the next says it, and is no
    first reading again."""
    question = "전체 회원 중 3월에 가입한 1995년 이후 출생 회원의 비율은?"
    first = _spec(["3월"], OF_MARCH, EVERY, RATE)
    born = _count("3월", MARCH, _on("birth_on", ">=", "1995-01-01"))
    found, given = _asked(question, first, _spec(["3월"], born, EVERY, RATE))
    assert found.rows == [["1", "5", "0.2"]] and len(given) == 2


# Who left in March: u4, who joined in December, and u6, in March of last year.
LEFT_KNOWN = _known()
LEFT_KNOWN.tables[0].columns += [
    column("joined_month", "int", "code"),
    column("left_on", "date", "time"),
    column("joined_year", "int", "code"),
]
LEFT_ROWS: dict[str, list[tuple]] = {
    MEMBERS: [
        (*row, date(2026, 3, 8) if row[0] in ("u4", "u6") else None, row[1].year)
        for row in MONTHLY_ROWS[MEMBERS]
    ]
}
IN_MARCH, IN_2026 = _on("joined_month", "=", "3"), _on("joined_year", "=", "2026")
LEFT_IN_MARCH = _on("left_on", "between", MARCH["value"])
UNTIL_MARCH = _on("signup_on", "<=", "2026-03-31")


@pytest.mark.parametrize(
    ("first", "again", "rows"),
    [
        # The next says the days the question asks: the first was of every March there was.
        ([IN_MARCH], [MARCH], [["2", "6", "0.333333"]]),
        # The first does, and the next has lost the year of them.
        ([IN_2026, IN_MARCH], [IN_MARCH], [["2", "6", "0.333333"]]),
        ([MARCH, IN_MARCH], [IN_MARCH], [["2", "6", "0.333333"]]),
        # The same days in another form.
        ([MARCH], [IN_2026, IN_MARCH], [["2", "6", "0.333333"]]),
        # The start read as the end, and the end as the start; until March, and in March.
        ([MARCH], [LEFT_IN_MARCH], []),
        ([LEFT_IN_MARCH], [MARCH], []),
        ([UNTIL_MARCH], [MARCH], []),
        ([MARCH], [UNTIL_MARCH], []),
    ],
)
def test_a_period_read_by_other_days_when_asked_of_the_other_figure_is_answered_by_neither(
    first, again, rows
):
    """Asked about the other figure alone, its writer reads the one of the period again too: the
    same days are answered, and days gone are the first's; of two that say other days, or another
    date, nothing tells which is a mistake mended, whichever of the two was right."""
    question = "전체 회원 중 3월에 가입한 회원의 비율은?"
    readings = (_spec(["3월"], _count("3월", *of), EVERY, RATE) for of in (first, again))
    found, given = _asked(question, *readings, known=LEFT_KNOWN, rows=LEFT_ROWS)
    assert found.rows == rows and len(given) == 2 and ASKED_ABOUT in given[1]
    if not rows:
        assert [f.kind for f in found.fallthrough] == ["period.unheld"]
        assert "(3월)" in found.message


def test_days_gone_in_a_reading_that_changed_more_are_answered_by_neither():
    """The two figures the other way round, or the share in another unit: the month of every year is
    not what was asked, and the first reading is not this one but for it."""
    question, first = "전체 회원 중 3월 가입자 비율은?", _spec(["3월"], OF_MARCH, EVERY, RATE)
    turned = _spec([], EVERY, EVERY_MARCH, _of(1, 0))
    rounded = _spec([], EVERY_MARCH, EVERY, RATE | {"decimals": 1})
    of_every_row = _spec([], _count("3월"), EVERY, RATE, filters=EVERY_MARCH["filters"])
    for again in (turned, rounded, of_every_row):
        found, given = _asked(question, first, again, known=MONTHLY_KNOWN, rows=MONTHLY_ROWS)
        assert not found.rows and len(given) == 2, again
        assert [f.kind for f in found.fallthrough] == ["period.unheld"], again


def test_the_year_of_the_period_said_of_every_row_is_that_of_the_days_it_was():
    """The other figure is this year's: its writer says the year of every row, by a number or by a
    date, and leaves the month to the one of March."""
    question = "올해 가입자 중 3월 가입자의 비율은?"
    first = _spec(["올해", "3월"], OF_MARCH, EVERY, RATE)
    this_year = _on("signup_on", ">=", "2026-01-01")
    for year, month in ((IN_2026, IN_MARCH), (this_year, IN_MARCH), (this_year, MARCH)):
        again = _spec(["올해", "3월"], _count("3월", month), EVERY, RATE, filters=[year])
        found, given = _asked(question, first, again, known=LEFT_KNOWN, rows=LEFT_ROWS)
        assert found.rows == [["2", "4", "0.5"]] and len(given) == 2, (year, month)
    # Since two years ago, its March is no longer the one asked; nor is April this year's March.
    since = _on("signup_on", ">=", "2024-01-01")
    for kept, month in ((since, IN_MARCH), (this_year, _on("joined_month", "=", "4"))):
        again = _spec(["올해", "3월"], _count("3월", month), EVERY, RATE, filters=[kept])
        found, _ = _asked(question, first, again, known=LEFT_KNOWN, rows=LEFT_ROWS)
        assert not found.rows and [f.kind for f in found.fallthrough] == ["period.unheld"]


def _taken(
    first: QuerySpec, again: QuerySpec, question: str, known: KnowledgeSnapshot = MONTHLY_KNOWN
) -> str:
    """What a reading asked about figures made of two is taken for: `same` as the one asked about,
    the `first` again, of `moved` days, or read as any other."""
    found = read_again(known, question, first, again)
    assert (found.same, found.first, bool(found.moved)).count(True) <= 1
    return "moved" if found.moved else "first" if found.first else "same" if found.same else "read"


def test_a_reading_is_the_first_again_where_the_one_period_alone_is_said_otherwise():
    first = _spec(["3월"], OF_MARCH, _count("G등급", G), RATE)
    question = "G등급 회원 중 2026년 3월과 4월 가입자 비율은? 등급별로도"

    def so(*figures: dict, of: QuerySpec = first, listed: Sequence[str] = (), **more: Any) -> str:
        return _taken(of, _spec(list(listed), *figures, **more), question)

    grade_g = _count("G등급", G)
    assert so(OF_MARCH, grade_g, RATE) == so(OF_MARCH, grade_g, RATE, listed=["3월"]) == "same"
    # Its days in other words; the month's number or a word of no number in their place; its
    # names, its table left out, what it says of itself.
    in_days = [_on("signup_on", ">=", "2026-03-01"), _on("signup_on", "<", "2026-04-01")]
    assert so(_count("3월 가입자", *in_days), grade_g, RATE) == "same"
    for kept in (EVERY_MARCH["filters"], [_on("grade", "=", "March")]):
        assert so(_count("3월 가입자", *kept), grade_g, RATE) == "first", kept
    assert so(OF_MARCH | {"label": "가입"}, grade_g, RATE | {"label": "비중"}) == "same"
    for bare in ((OF_MARCH | {"table": None}, grade_g), (OF_MARCH, grade_g | {"table": None})):
        assert so(*bare, RATE | {"label": "비중"}) == "same", bare
    told = {
        "reason": "3월로 읽었습니다.",
        "said": [{"kind": "not_filtered", "value": "S", "quote": "3월로 읽었습니다."}],
        "restricting": [{"words": "G등급", "by": [f"{MEMBERS}.grade"]}],
        "outputs": [{"asked": "비율"}],
        "time_sense": "period",
    }
    assert so(OF_MARCH, grade_g, RATE, **told) == "same"
    # The other figure of a date, of other rows, or of another thing: read as any reading is.
    for other in (
        _count("G등급", G, MARCH),
        _count("G등급", G, *EVERY_MARCH["filters"]),
        _count("전체"),
        _count("G등급", _on("grade", "=", "S")),
        grade_g | {"aggregation": "count_distinct", "column": "member_id"},
        SALES | {"label": "G등급", "filters": [G]},
        _count("G등급", G, of=ORDERS),
    ):
        assert so(OF_MARCH, other, RATE) == "read", other
    # More of the question read into the one of the period, or another thing counted, its days
    # as they were; or none of them said at all.
    born = _on("birth_on", ">=", "1990-01-01")
    for of_march in (
        _count("3월", MARCH, G),
        _count("3월", MARCH, born),
        _count("3월", MARCH, _on("grade", "=", "B")),
        OF_MARCH | {"aggregation": "count_distinct", "column": "member_id"},
        _count("3월"),
        _count("3월", G),
    ):
        assert so(of_march, grade_g, RATE) == "read", of_march
    # Another month, or the days gone with more read into it.
    for of_march in (
        _count("3월", APRIL),
        _count("3월", {"any_of": [MARCH, APRIL]}),
        _count("3월", *EVERY_MARCH["filters"], born),
        _count("3월", *EVERY_MARCH["filters"], _on("grade", "=", "B")),
    ):
        assert so(of_march, grade_g, RATE) == "moved", of_march
    both = _spec(["3월"], _count("3월", MARCH, G), _count("G등급", G), RATE)
    assert so(_count("3월", *EVERY_MARCH["filters"], G), grade_g, RATE, of=both) == "first"
    assert so(_count("3월", G), grade_g, RATE, of=both) == "read"
    # What is written again is of no period, or of a column there is not: not the first again.
    in_march, no_column = _on("signup_on", "=", "2026-03"), _on("signup", "=", "2026-03")
    for was, taken in (
        (in_march, "same"),
        (no_column, "read"),
        ({"any_of": [in_march, no_column]}, "read"),
        (_on("grade", "=", "B"), "read"),
        (_on("grad", "=", "S"), "read"),
    ):
        mistaken = _spec(["3월"], _count("3월", MARCH, was), grade_g, RATE)
        assert so(_count("3월", MARCH, was), grade_g, RATE, of=mistaken) == "same", was
        again = _count("3월", MARCH, *EVERY_MARCH["filters"])
        assert so(again, grade_g, RATE, of=mistaken) == taken, was
    # The first by a column there is not alone: none can be answered by it.
    nowhere = _spec(["3월"], _count("3월", no_column), grade_g, RATE)
    assert so(OF_MARCH, grade_g, RATE, of=nowhere) == "read"
    assert so(EVERY_MARCH, grade_g, RATE, of=nowhere) == "moved"
    # Made otherwise, of others, or beside one more.
    assert so(OF_MARCH, grade_g, _made("difference")) == so(grade_g, OF_MARCH, RATE) == "read"
    assert so(OF_MARCH, grade_g) == so(OF_MARCH, grade_g, RATE, EVERY) == "read"
    # More said of every row: a period, a condition, groups.
    period = {"start": "2026-03-01", "end": "2026-03-31", "quote": "3월"}
    for more in (
        {"period": period},
        {"period_relative": {"relative": "last_month", "quote": "3월"}},
        {"filters": [{"any_of": [_on("joined_month", "=", "4"), _on("joined_month", "=", "5")]}]},
        {"filters": [{"any_of": [G, _on("grade", "=", "S")]}]},
        {"filters": [born]},
        {"filters": [_on("grade", "=", "S")]},
        {"filters": [{"any_of": [MARCH, APRIL]}]},
        {"dimensions": [GRADE]},
        {"used_terms": ["우수 회원"]},
        {"top": {"measure": 0, "n": 3}},
        {"time_sense": "to_date"},
    ):
        assert so(OF_MARCH, grade_g, RATE, **more) == "read", more
    # Said of every row by the first too, the groups' names aside.
    by_grade = _spec(
        ["3월"], OF_MARCH, grade_g, RATE, dimensions=[GRADE], filters=[{"any_of": [G]}]
    )
    named = {"dimensions": [GRADE | {"label": "회원 등급"}], "filters": [{"any_of": [G]}]}
    assert so(OF_MARCH, grade_g, RATE, of=by_grade, **named) == "same"
    # Of two asked about, one mended.
    two = _spec(["3월"], OF_MARCH, grade_g, RATE, EVERY, _of(0, 3))
    assert so(OF_MARCH, grade_g, RATE, EVERY, _of(0, 3), of=two) == "same"
    assert so(OF_MARCH, grade_g, RATE, _count("전체", MARCH), _of(0, 3), of=two) == "read"
    # Of two periods, the days of both; of two figures so asked about, each of its own.
    of_year = _spec(["2026년", "3월"], OF_MARCH, grade_g, RATE)
    for day, taken in (("2026-03", "same"), ("2025-03", "moved")):
        assert so(_count("3월", _on("signup_on", "=", day)), grade_g, RATE, of=of_year) == taken
    rates = _of(0, 2), _of(1, 2)
    months = _spec(["3월", "4월"], OF_MARCH, _count("4월", APRIL), EVERY, *rates)
    fourth = _count("4월", _on("joined_month", "=", "4"))
    assert so(EVERY_MARCH, fourth, EVERY, *rates, of=months) == "first"
    assert so(EVERY_MARCH, _count("4월", APRIL), EVERY, *rates, of=months) == "first"
    assert so(EVERY_MARCH, _count("4월"), EVERY, *rates, of=months) == "moved"
    last_april = _count("4월", _on("signup_on", "=", "2025-04"))
    assert so(OF_MARCH, last_april, EVERY, *rates, of=months) == "moved"
    apart = read_again(
        MONTHLY_KNOWN, question, months, _spec(["3월"], OF_MARCH, last_april, EVERY, *rates)
    )
    assert apart.moved == ("4월",)
    # Any figure beside them is as it was too.
    sales = SALES | {"label": "매출"}
    beside = _spec(["3월"], OF_MARCH, grade_g, RATE, sales)
    assert so(OF_MARCH, grade_g, RATE, sales, of=beside) == "same"
    assert so(OF_MARCH, grade_g, RATE, sales | {"filters": [G]}, of=beside) == "read"
    assert so(EVERY_MARCH, grade_g, RATE, sales | {"filters": [G]}, of=beside) == "moved"
    # Counted within the groups of another question, as by themselves.
    rate = AVERAGE | {"column": "m2"}

    def within(*figures: dict) -> dict:
        return {"measures": list(figures), "dimensions": [GRADE]}

    grouped = _spec(["3월"], rate, over=within(OF_MARCH, EVERY, RATE))
    assert so(rate, of=grouped, over=within(EVERY_MARCH, EVERY, RATE)) == "first"
    mended = _count("전체", MARCH)
    assert so(rate, of=grouped, over=within(OF_MARCH, mended, RATE)) == "read"
    assert so(rate, of=grouped, over=within(EVERY_MARCH, mended, RATE)) == "moved"
    assert _taken(first, QuerySpec(answerable=False, reason="없음"), question) == "read"
    # Nothing was asked of the first: as it was, or not.
    unasked = _spec([], OF_MARCH, grade_g, RATE)
    assert so(OF_MARCH, grade_g, RATE, of=unasked) == "same"
    assert so(EVERY_MARCH, grade_g, RATE, of=unasked) == "read"


def test_the_days_of_two_readings_are_the_same_however_a_table_keeps_them():
    known, question = _kept_otherwise(), "전체 회원 중 2026년 3월 가입자 비율은?"
    known.tables[0].columns += [column("signup_at", "timestamp", "time")]
    known.tables[0].columns += [column("left_on", "date", "time")]
    year, month = IN_2026, IN_MARCH

    def taken(first: Sequence[dict], again: Sequence[dict], said: str = "3월", day=TODAY) -> str:
        readings = (_spec([said], _count("그때", *of), EVERY, RATE) for of in (first, again))
        with asked_on(day):
            return _taken(*readings, question, known)

    in_text = _on("joined_ym", "=", "202603")
    for one, other in (
        ([MARCH], [year, month]),
        ([MARCH], [in_text]),
        ([in_text], [year, month]),
        ([MARCH, year], [MARCH]),
        ([MARCH, month], [MARCH]),
        ([in_text, year, month], [in_text]),
    ):
        assert taken(one, other) in ("same", "read") and taken(other, one) in ("same", "read")
    # A year to its end is the year till now; one gone by is not.
    this_year = _on("signup_on", ">=", "2026-01-01")
    to_its_end = _on("signup_on", "between", ["2026-01-01", "2026-12-31"])
    assert taken([this_year], [to_its_end], "2026년") == "same"
    assert taken([this_year], [to_its_end], "2026년", date(2027, 2, 1)) == "moved"
    assert taken([this_year], [year], "2026년") == "same"
    # The hours of a day are of it too, and one column by itself says no other's days.
    morning = _on("signup_at", ">=", "2026-03-01 09:00")
    evening, noon = _on("signup_at", ">=", "2026-03-01 18:00"), _on("signup_at", ">", "2026-03-01")
    assert taken([morning], [morning]) == "same" and taken([morning], [evening]) == "moved"
    assert taken([morning], [noon]) == "moved"
    ends = [_on("signup_at", ">=", "2026-03-01 00:00"), _on("signup_at", "<", "2026-04-01 00:00")]
    whole = _on("signup_at", "between", ["2026-03-01 00:00:00", "2026-03-31 23:59:59"])
    assert taken(ends, [whole]) == "same"
    # Another date's column of the same days; two dates kept, and one of them.
    left = _on("left_on", "between", MARCH["value"])
    assert taken([MARCH], [left]) == "moved" and taken([MARCH, left], [MARCH]) == "moved"
    assert taken([MARCH], [MARCH, left]) == "read"
    # Kept by no day that is read: as it was, or not.
    since_joined = {
        "column": {"table": ORDERS, "column": "ordered_on"},
        "anchor": {"table": MEMBERS, "column": "signup_on"},
    }

    def soon(days: int, *more: dict, **since: Any) -> QuerySpec:
        window = {"window": since_joined | {"end_days": days} | since} if days else {}
        of_days = _count("30일", *more, of=ORDERS) | window
        return _spec(["30일"], of_days, _count("주문", of=ORDERS), RATE)

    large = _on("amount", ">=", "10", of=ORDERS)
    ordered = _on("ordered_on", "between", MARCH["value"], of=ORDERS)
    for again, what in (
        (soon(30), "same"),
        (soon(30, large), "read"),
        (soon(60), "moved"),
        (soon(30, anchor=since_joined["anchor"] | {"column": "birth_on"}), "moved"),
        (soon(0, ordered), "moved"),
        (soon(0), "read"),
    ):
        assert _taken(soon(30), again, "주문 중 30일 안의 비율은?", known) == what


def test_a_year_is_that_of_the_days_beside_it_or_of_those_it_was_said_with():
    """A year said of its own beside a time in it adds no day; the whole of it with its month by a
    number is the days it was, where it is their year and no other is kept."""
    known = _kept_otherwise()
    known.tables[0].columns += [
        column("left_on", "date", "time"),
        column("joined_quarter", "int", "code"),
    ]
    question = "전체 회원 중 2025년과 2026년 1월, 3월, 12월, 1분기, 3월 5일 가입자 비율은?"

    def taken(first: Sequence[dict], again: Sequence[dict], *said: str, **more: Any) -> str:
        listed = [*said] or ["3월"]
        with asked_on(TODAY):
            asked = _spec(listed, _count("그때", *first), EVERY, RATE)
            found = _spec(listed, _count("그때", *again), EVERY, RATE, **more)
            return _taken(asked, found, question, known)

    def by_number(name: str, *numbers: str) -> dict:
        return _on(f"joined_{name}", "in", [*numbers])

    of_2025, of_2026 = (_between(f"{y}-01-01", f"{y}-12-31") for y in (2025, 2026))
    in_2025, both = by_number("year", "2025"), by_number("year", "2025", "2026")
    last_march, january = (_between(f"{m}-01", f"{m}-31") for m in ("2025-03", "2026-01"))
    december = _between("2025-12-01", "2025-12-31")
    either = {"any_of": [last_march, MARCH]}
    left, left_in_march = (
        _on("left_on", *c) for c in (("between", of_2026["value"]), ("between", MARCH["value"]))
    )
    # The year of the days beside it, left out: from its first day to its last. Another year is
    # not theirs, nor is that of another date.
    for days, year, quote in (
        (MARCH, IN_2026, "3월"),
        (MARCH, both, "3월"),
        (january, IN_2026, "1월"),
        (december, in_2025, "12월"),
    ):
        assert taken([days, year], [days], quote) in ("same", "read"), (days, year)
    for days, year in ((either, IN_2026), (last_march, IN_2026), (MARCH, in_2025), (MARCH, left)):
        assert taken([days, year], [days]) == "moved", (days, year)
    # The whole year by a date, and its month by a number; by a number, and its quarter by one.
    for days, year, month, quote in (
        (MARCH, of_2026, "3", "3월"),
        (january, of_2026, "1", "1월"),
        (december, of_2025, "12", "12월"),
        (either, {"any_of": [of_2025, of_2026]}, "3", "3월"),
    ):
        assert taken([days], [year, by_number("month", month)], quote) == "read", (days, year)
    first_quarter = by_number("quarter", "1")
    assert taken([FIRST_QUARTER], [IN_2026, first_quarter], "1분기") == "read"
    # Another year, one more, the year alone or its days to the month's end; and one date's year
    # for the days of two.
    march = by_number("month", "3")
    for was, now in (
        ([MARCH], [of_2025, march]),
        ([last_march], [of_2026, march]),
        ([MARCH], [{"any_of": [of_2025, of_2026]}, march]),
        ([either], [of_2026, march]),
        ([MARCH], [of_2026]),
        ([MARCH], [_between("2026-01-01", "2026-03-31")]),
        ([MARCH, left_in_march], [of_2026, march]),
    ):
        assert taken(was, now, "2026년", "3월") == taken(was, now) == "moved", (was, now)
    assert taken([FIRST_QUARTER], [both, first_quarter], "1분기") == "moved"
    # The year said of every figure is none of these days: looked at as any reading is.
    period = {"start": "2026-01-01", "end": "2026-12-31", "quote": "2026년"}
    assert taken([MARCH], [march], period=period) == "read"
    # A day by itself is one, however it is written.
    on_the_day = [_on("signup_on", ">=", "2026-03-05"), _on("signup_on", "<", "2026-03-06")]
    fifth, sixth = ([_on("signup_on", "=", f"2026-03-0{day}")] for day in (5, 6))
    assert taken(fifth, on_the_day, "3월 5일") == "same"
    assert taken(fifth, sixth, "3월 5일") == "moved"


def _of(of: int, other: int) -> dict:
    return {"label": f"{of}/{other}", "derive": {"op": "ratio", "of": of, "other": other}}


def test_a_rate_is_asked_about_where_one_figure_alone_is_of_the_period():
    def apart(*figures: dict, **more: Any) -> list[tuple]:
        listed = more.pop("listed", ["3월"])
        found = one_sided(SNAPSHOT, "3월 가입자 비율은?", _spec(listed, *figures, **more))
        return [(one.label, one.periods, one.without, one.second, one.of) for one in found]

    of_march, every = _count("G등급", MARCH, G), _count("전체")
    assert apart(of_march, every, RATE) == [("비율", ("3월",), "전체", True, 0)]
    assert apart(every, of_march, RATE) == [("비율", ("3월",), "전체", False, 1)]
    # Another table's rows, another aggregation, the same rows but for their dates: the share of
    # March in all, and what is left of March's of a longer time, are the same two figures.
    assert apart(_count("3월", MARCH), _count("주문", of=ORDERS), RATE)
    grades = {"aggregation": "count_distinct", "table": MEMBERS, "column": "grade", "label": "수"}
    assert apart(_count("3월", MARCH), grades, RATE)
    assert apart(_count("3월", MARCH), every, RATE)
    assert apart(_count("3월", MARCH, G), _count("G등급", G), RATE)
    assert apart(_count("G등급", G), _count("3월", G, MARCH), RATE)
    assert apart(_count("3월", MARCH), _count("G등급", G), RATE)
    # Whatever is made of the two: a difference, a change, a sum.
    for op in ("difference", "change_rate", "sum"):
        assert apart(of_march, every, _made(op)), op
    # Both of a date, or neither, or every row of the question by one.
    assert not apart(of_march, _count("3월", MARCH), RATE)
    assert not apart(of_march, _count("4월", APRIL), RATE)
    assert not apart(_count("G등급", G), every, RATE)
    assert not apart(of_march, every, RATE, filters=[_on("birth_on", ">=", "1990-01-01")])
    assert not apart(of_march, every, RATE, dimensions=[MONTHLY])
    in_march = _spec(["3월"], of_march, EVERY_MARCH, RATE)
    assert not one_sided(MONTHLY_KNOWN, "3월 가입자 비율은?", in_march)
    # Of some other period than the one asked; what is made of one; and a rate of rates.
    assert not apart(_count("5월", _on("signup_on", "=", "2026-05-01"), G), every, RATE)
    assert not apart(of_march, every, {"label": "순위", "derive": {"op": "rank", "of": 0}})
    of_rates = {"label": "비율의 비율", "derive": {"op": "ratio", "of": 2, "other": 1}}
    assert [one[0] for one in apart(of_march, every, RATE, of_rates)] == ["비율"]
    # What two of the period are put together to, over every row or under it: of neither step
    # alone. Told by the first of them, and by the one no date keeps.
    of_grade_s = _count("S등급", MARCH, _on("grade", "=", "S"))
    both = {"label": "합", "derive": {"op": "sum", "of": 0, "other": 1}}
    share = {"label": "비율", "derive": {"op": "ratio", "of": 3, "other": 2}}
    under = {"label": "비율", "derive": {"op": "ratio", "of": 2, "other": 3}}
    parts = (of_march, of_grade_s)
    assert apart(*parts, every, both, share) == [("비율", ("3월",), "전체", True, 0)]
    assert apart(*parts, every, both, under) == [("비율", ("3월",), "전체", False, 0)]
    assert not apart(*parts, _count("3월", MARCH), both, share)
    assert not apart(_count("G등급", G), _count("S등급", G), every, both, share)
    # The months of two figures each held against every date's.
    months = _spec(["3월", "4월"], of_march, _count("4월", APRIL), every, _of(0, 2), _of(1, 2))
    each = one_sided(SNAPSHOT, "3월과 4월 가입자 비율은?", months)
    assert [(one.label, one.periods) for one in each] == [("0/2", ("3월",)), ("1/2", ("4월",))]
    # Where the period is every figure's, or none is said, nothing is looked at.
    period = {"start": "2026-03-01", "end": "2026-03-31", "quote": "2026년 3월"}
    assert not apart(of_march, every, RATE, period=period)
    assert not apart(of_march, every, RATE, listed=[])


FIRST_QUARTER = _on("signup_on", "between", ["2026-01-01", "2026-03-31"])
THIS_YEAR = _on("signup_on", "between", ["2026-01-01", "2026-12-31"])
SHARE_OF_FIRST = {"definition": "doc:d1d1d1d1", "label": "1분기 가입 비중"}
DEFINED_ASKED = "다음 측정은 정의를 id로 가리킨 계산인데"


def _defined(*measures: dict, synonyms: Sequence[str] = ()) -> KnowledgeSnapshot:
    """What is known with a document's definition of the share of the first quarter's in all: its
    figures in order, the share the last of them."""
    share = HeldDefinition(
        id=SHARE_OF_FIRST["definition"],
        term=SHARE_OF_FIRST["label"],
        kind="measures",
        table=MEMBERS,
        measures=[*measures[:-1], measures[-1] | {"label": SHARE_OF_FIRST["label"]}],
        words="전체 회원 가운데 1분기 가입자의 비중",
        whole=True,
    )
    term = TermKnowledge(
        term=share.term,
        meaning=share.words,
        synonyms=list(synonyms),
        source="document:guide",
        added_by="ed",
        added_at=datetime(2026, 12, 1, tzinfo=UTC),
        held=share.model_dump(mode="json"),
    )
    return _known(terms=[term])


def test_a_rate_a_document_defines_is_not_asked_of_the_period_its_name_says():
    """The share of the first quarter's in all, as a document has it: its figures are of the rows it
    says, the ones its rows are narrowed to as well."""
    known = _defined(_count("1분기", FIRST_QUARTER), _count("회원"), RATE)
    for more, rows in (({}, [["0.4", "2", "5"]]), ({"filters": [G]}, [["0.333333", "1", "3"]])):
        spec = _spec(["1분기"], SHARE_OF_FIRST | more)
        found, given = _asked("G등급의 1분기 가입 비중은?", spec, known=known)
        assert (found.rows, len(given)) == (rows, 1), more
    # Written by hand, the same is asked about.
    by_hand = _spec(["1분기"], _count("1분기", FIRST_QUARTER), _count("회원"), RATE)
    assert len(_asked("1분기 가입 비중은?", by_hand)[1]) == 2


def _sum_over(*tops: int, below: int) -> dict:
    """What a formula makes: the sum of some figures over another."""
    node: dict[str, Any] = {"measure": tops[0]}
    for top in tops[1:]:
        node = {"op": "+", "left": node, "right": {"measure": top}}
    formula = {"op": "/", "left": node, "right": {"measure": below}}
    return {"derive": {"op": "formula", "of": tops[0], "formula": formula}}


@pytest.mark.parametrize(
    "figures",
    [
        [_count("1분기", FIRST_QUARTER), _count("회원"), RATE],
        # A formula of three counts, two of them the quarter's.
        [
            _count("1분기 G등급", FIRST_QUARTER, G),
            _count("1분기 S등급", FIRST_QUARTER, _on("grade", "=", "S")),
            _count("회원"),
            _sum_over(0, 1, below=2),
        ],
    ],
)
def test_a_rate_a_document_defines_is_asked_once_of_a_period_its_name_does_not_say(figures):
    """The days of its first quarter begin the year, and January: none of what is asked of the rows
    it is counted on, which the reference to it says."""
    known = _defined(*figures)
    question = "올해 가입자의 1분기 가입 비중은?"
    first = _spec(["올해", "1분기"], SHARE_OF_FIRST)
    mended = _spec(["올해", "1분기"], SHARE_OF_FIRST | {"filters": [THIS_YEAR]})
    found, given = _asked(question, first, mended, known=known)
    assert len(given) == 2 and found.rows[0][0] == "0.5"
    each = "참조에 적혀 있지 않습니다: '1분기 가입 비중'('올해'). "
    assert given[1].count(DEFINED_ASKED) == 1 and each in given[1] and ASKED_ABOUT not in given[1]
    # Said to be right as it is: answered so, and not said to have been read again for a part of
    # the question left out.
    found, given = _asked(question, first, known=known)
    assert len(given) == 2 and found.rows[0][0] == "0.4"
    assert "answer.retried_sent_back" not in {n.code for n in found.notes}
    # The first day of the quarter is January's, the last one March's; of every row's date, or by
    # another name of it that says the period, nothing is asked.
    for quote, calls in (("1월", 2), ("3월", 2), ("1분기", 1)):
        spec = _spec([quote], SHARE_OF_FIRST)
        assert len(_asked(f"{quote}에 가입한 회원의 가입 비중은?", spec, known=known)[1]) == calls
    of_every_row = _spec(["올해", "1분기"], SHARE_OF_FIRST, filters=[THIS_YEAR])
    assert len(_asked(question, of_every_row, known=known)[1]) == 1
    known = _defined(*figures, synonyms=["올해 첫 분기 비중"])
    assert len(_asked(question, first, known=known)[1]) == 1
    # What another definition is called says nothing of this one.
    known, called = _defined(*figures), "올해 가입 비중"
    (this,) = known.terms
    other = this.held | {"id": "doc:e2e2e2e2", "term": called}
    known.terms.append(this.model_copy(update={"term": called, "held": other}))
    assert len(_asked(question, first, known=known)[1]) == 2


def test_a_rate_asked_about_is_of_the_question_s_period_where_the_next_reading_lists_none():
    """Its writer says that the rate is right as it is, or whose rows it is of, and lists no period:
    the question has one still. A table of no time of its own is counted by the dates the rate
    says, not refused as one that has none."""
    known = _defined(_count("1분기", FIRST_QUARTER), _count("회원"), RATE)
    question, sense = "올해 1분기 가입 비중은?", {"time_sense": "period"}
    first = _spec(["올해 1분기"], SHARE_OF_FIRST, **sense)
    named = {"used_terms": ["1분기 가입 비중"]}
    of_this_year = SHARE_OF_FIRST | {"filters": [THIS_YEAR]}
    for again, rows in (
        (_spec([], SHARE_OF_FIRST, **sense, **named), ["0.4", "2", "5"]),
        (_spec([], of_this_year, **sense, **named), ["0.5", "2", "4"]),
    ):
        found, given = _asked(question, first, again, known=known)
        assert (found.rows, len(given)) == ([rows], 2)
        assert _said(found)[0].startswith("1분기")


def test_a_period_dropped_with_its_list_is_looked_for_in_every_reading_after():
    """3 of grade G of 5, for the one of March: told of the period, its writer lists none again."""
    question = "전체 회원 중 3월에 가입한 G등급의 비율은?"
    first = _spec(["3월"], _count("3월 G등급", MARCH, G), _count("전체"), RATE)
    dropped = _spec([], _count("G등급", G), _count("전체"), RATE)
    assert _asked(question, dropped)[0].rows == [["3", "5", "0.6"]]
    found, given = _asked(question, first, dropped)
    assert not found.rows and len(given) == 3
    # Mended then, it is answered.
    found, given = _asked(question, first, dropped, first)
    assert (found.rows, len(given)) == ([["1", "5", "0.2"]], 3)


def test_numbers_no_one_gave_are_told_of_once_and_a_period_no_date_holds_beside_them_after():
    """Told of the grades it reads as numbers, the writer reads them so again and lists the
    month: it is told of the month alone, and a figure on such numbers is never run."""
    numbers = [{"value": "G", "number": 3}, {"value": "S", "number": 2}]
    mapped = {"table": MEMBERS, "column": "grade", "numbers": numbers, "otherwise": None}
    scored = {
        "aggregation": "avg",
        "table": MEMBERS,
        "label": "등급 점수",
        "expression": {"mapped": mapped},
    }
    found, given = _asked("3월 회원의 등급 점수는?", _spec([], scored), _spec(["3월"], scored))
    # Three writings, and a reading of the texts for the numbers after each of the first two:
    # the second, just before the figure is refused for them.
    assert ["'G' → 3" in turn for turn in given] == [False, False, True, False, False]
    assert not found.rows
    assert [f.kind for f in found.fallthrough] == ["told.mapping_unsourced"]


def test_a_period_that_names_none_is_looked_for_no_more_once_it_is_listed_no_more():
    """A plan or a coupon called by a month: told that no date holds it, or read again for a number
    it left out, the writer lists it no more. Only of a rate asked about, whose figure of the
    period holds it, or of rows (test_restated_rows), is the period the question's whatever the
    next reading lists."""
    fifty = {"kind": "number", "quote": "50 이상", "value": 50, "op": ">="}
    coupon = {"kind": "period", "quote": "3월"}
    in_march = _on("ordered_on", "between", ["2026-03-01", "2026-03-31"], ORDERS)
    of_fifty = _on("amount", ">=", "50", ORDERS)
    april = _count("4월 가입", APRIL), _count("전체"), RATE
    for question, first, again, rows in (
        # Told of it alone.
        (
            "3월 개편안 기준으로 G등급 회원 수는?",
            _spec(["3월"], _count("회원 수", G)),
            _spec([], _count("회원 수", G)),
            ["3"],
        ),
        # Beside a rate asked about.
        (
            "3월 개편안 기준으로 전체 회원 중 4월 가입자의 비율은?",
            _spec(["3월", "4월"], *april),
            _spec([], *april),
            ["1", "5", "0.2"],
        ),
        # Told of the number alone, the first having taken the coupon's name for a month.
        (
            "3월 쿠폰으로 50 이상 산 주문 수는?",
            _spec([], _count("주문 수", in_march, of=ORDERS), stated=[coupon, fifty]),
            _spec([], _count("주문 수", of_fifty, of=ORDERS), stated=[fifty]),
            ["2"],
        ),
    ):
        found, given = _asked(question, first, again)
        assert (found.rows, len(given)) == ([rows], 2), question


def test_a_mistake_after_a_period_no_date_held_has_no_reading_left():
    """One that asks which of two numbers was meant leaves the reading a mistake takes; one that
    tells of a mistake is that reading."""
    no_grade = _on("no_such", "=", "G")
    of_march = _spec(["3월"], _count("가입자 수", MARCH))
    wrong = _spec(["3월"], _count("가입자 수", MARCH, no_grade))
    found, given = _asked("3월 가입자 수는?", _spec(["3월"], _count("가입자 수")), wrong, of_march)
    assert not found.rows and len(given) == 2
    question = "전체 회원 중 3월에 가입한 G등급의 비율은?"
    share, wrong = (
        _spec(["3월"], _count("3월 G등급", MARCH, of), _count("전체"), RATE) for of in (G, no_grade)
    )
    found, given = _asked(question, share, wrong, share)
    assert (found.rows, len(given)) == ([["1", "5", "0.2"]], 3)


def test_the_periods_a_reading_lists_are_added_to_what_the_one_after_it_states():
    """Its periods alone, beside what the later one states; nothing where that one lists any."""
    month, year = {"quote": "3월", "kind": "period"}, {"quote": "올해", "kind": "period"}
    number, age = {"quote": "5번 이상", "kind": "number"}, {"quote": "65세 이상", "kind": "age"}
    question = "올해 3월에 가입한 65세 이상 가운데 5번 이상 산 비율은?"

    def of(*stated: dict) -> QuerySpec:
        return QuerySpec.model_validate({"answerable": True, "stated": list(stated)})

    first = of(month, number)
    assert with_its_periods(question, first, of(age)) == of(age, month)
    assert with_its_periods(question, first, of(age, year)) == of(age, year)


def test_a_rate_is_asked_of_its_rows_and_then_of_its_period_once_each():
    """The share a document defines of the first quarter's members of grade G, beside a pattern of
    that grade: whether it is of those rows alone, then of which year the others are, is asked on
    a reading of its own. What was told of its rows holds after the other is asked, and a mistake
    in the reading after both is still sent back."""
    known = _defined(_count("1분기 G등급", FIRST_QUARTER, G), _count("회원"), RATE)
    like, no_date = _on("grade", "like", "G%"), _on("signup_on", "between", ["2026-01-01", "x"])

    def of(*filters: dict) -> QuerySpec:
        named = {"used_terms": [SHARE_OF_FIRST["label"]], "time_sense": "period"}
        return _spec(["올해"], SHARE_OF_FIRST | {"filters": [*filters]}, **named)

    for readings, rows in (
        ((of(like), of(like), of(like)), ["0.333333", "1", "3"]),
        ((of(like), of(), of()), ["0.2", "1", "5"]),
        ((of(like), of(), of(THIS_YEAR)), ["0.25", "1", "4"]),
        ((of(like), of(like), of(no_date), of(like)), ["0.333333", "1", "3"]),
    ):
        found, given = _asked("올해 G등급 회원의 1분기 가입 비중은?", *readings, known=known)
        assert (found.rows, len(given)) == ([rows], len(readings))


def test_what_is_told_of_a_definition_s_figure_is_told_apart_from_one_made_of_two():
    of_all = OneSided("비율", ("3월",), "전체", True, 0)
    defined = OneSided("해지율", ("올해", "1월"), "구독", True, 0, "defined")
    told = rate_repair([defined, of_all]).split("\n")
    assert len(told) == 2 and told[0].startswith(ASKED_ABOUT) and "해지율" not in told[0]
    assert told[1].startswith(DEFINED_ASKED) and ": '해지율'('올해', '1월'). " in told[1]
    assert "filters" in told[1] and "비율'('3월'" not in told[1]
    assert rate_repair([defined]) == told[1] and rate_repair([of_all]) == told[0]


def test_a_formula_is_asked_about_as_a_figure_made_of_two_is():
    """Made of three, one alone of March: asked once, though two are of every date."""
    figures = _count("3월", MARCH), _count("G등급", G), _count("전체")
    index = {"label": "지수"} | _sum_over(0, 1, below=2)

    def apart(*of: dict, made: dict = index) -> list[tuple]:
        found = one_sided(SNAPSHOT, "3월 가입자 지수는?", _spec(["3월"], *of, made))
        return [(one.label, one.periods, one.without, one.of, one.kind) for one in found]

    # Of two, each of a month of its own by its number, each is told of; of three, the first is.
    third, fourth = (_count(month, _on("grade", "=", month)) for month in ("3", "4"))
    of_two = one_sided(SNAPSHOT, "3월과 4월", _spec(["3월", "4월"], third, fourth, RATE))
    assert [(one.periods, one.second) for one in of_two] == [(("3월",), True), (("4월",), False)]
    of_three = one_sided(SNAPSHOT, "3월과 4월", _spec(["3월", "4월"], third, fourth, EVERY, index))
    assert [(one.periods, one.without) for one in of_three] == [(("3월",), "4")]
    assert apart(*figures) == [("지수", ("3월",), "G등급", 0, "made")]
    assert apart(figures[1], figures[2], figures[0]) == [("지수", ("3월",), "G등급", 2, "made")]
    assert not apart(*(_count(str(n), MARCH) for n in range(3)))
    assert not apart(_count("4월", APRIL), *(_count(str(n), MARCH) for n in range(2)))


def _metric(name: str, label: str, of: str, **computes: Any) -> MetricKnowledge:
    day = "ordered_on" if of == ORDERS else "signup_on"
    counted = {"aggregation": "count", "target_column": None, "time_column": day, "filters": []}
    known = {"id": f"{of}.{name}", "name": name, "label": label, "table": of, "description": ""}
    return MetricKnowledge.model_validate(known | counted | computes)


# Sales over orders, as the catalog divides them and as a question may: 65 in March and 50 in
# April, 32.5 and 12.5 over every order. And grade G in all members, a rate of the catalog's.
AMOUNTS: dict[str, Any] = {"aggregation": "sum", "target_column": "amount"}
ORDER_COUNT, PEOPLE = _metric("count", "주문 수", ORDERS), _metric("people", "회원 수", MEMBERS)
PER_ORDER = _metric("per_order", "객단가", ORDERS, **AMOUNTS, divide_by=ORDER_COUNT.id)
GRADE_G = [{"column": "grade", "op": "=", "value": "G"}]
RATE_OF_G = _metric("rate_g", "G등급 비율", MEMBERS, filters=GRADE_G, divide_by=PEOPLE.id)
OVER_KNOWN = _known(metrics=[*SNAPSHOT.metrics, ORDER_COUNT, PEOPLE, PER_ORDER, RATE_OF_G])
IN_ORDERS = {
    month: _on("ordered_on", "between", [f"2026-0{month}-01", f"2026-0{month}-{days}"], of=ORDERS)
    for month, days in ((3, 31), (4, 30))
}
SUM_OF = {"table": ORDERS, "aggregation": "sum", "column": "amount"}
SHARE_OF_ALL = {"metric": PEOPLE.id, "divide_by": PEOPLE.id, "label": "비율"}
OVER_ASKED = "다음 측정은 지표를 지표로 나눈 값인데"


def _apart(name: str, above: Sequence[dict], below: Sequence[dict], at: int = 0) -> list[dict]:
    """Sales and orders, each of its own conditions, and the one over the other."""
    return [
        SUM_OF | {"label": f"{name} 매출", "filters": list(above)},
        _count(f"{name} 주문", *below, of=ORDERS),
        _of(at, at + 1) | {"label": name},
    ]


@pytest.mark.parametrize(
    "per_order",
    [
        {"metric": PER_ORDER.id},
        SALES | {"divide_by": ORDER_COUNT.id},
        SUM_OF | {"divide_by": ORDER_COUNT.id},
    ],
)
def test_a_metric_over_another_is_not_answered_with_the_first_alone_of_the_period(per_order):
    """What a figure says of its rows is said of the one divided: March's sales over all orders."""
    question = "3월과 4월의 객단가를 비교해줘"
    march, april = (
        per_order | {"label": f"{month}월 객단가", "filters": [IN_ORDERS[month]]}
        for month in (3, 4)
    )
    first = _spec(["3월", "4월"], march, april, time_sense="period")
    found, given = _asked(question, first, known=OVER_KNOWN)
    assert not found.rows and len(given) == 2
    assert [f.kind for f in found.fallthrough] == ["period.unheld"] and "(3월)" in found.message
    each = ", ".join(f"'{m}월 객단가'('{m}월' 기간이 없는 분모: '주문 수')" for m in (3, 4))
    assert given[1].count(OVER_ASKED) == 1 and f"셉니다: {each}. " in given[1]
    assert ASKED_ABOUT not in given[1]
    # So is what is made of the two of them.
    than = _of(0, 1) | {"label": "차이", "derive": {"op": "difference", "of": 0, "other": 1}}
    found, given = _asked(
        "3월 객단가는 4월보다 얼마나 높아?",
        _spec(["3월", "4월"], march, april, than),
        known=OVER_KNOWN,
    )
    assert not found.rows and given[1].count(OVER_ASKED) == 1
    # Each of the two written apart, of its month; and of one month, that of every figure.
    months = [[IN_ORDERS[month]] for month in (3, 4)]
    apart = [
        *_apart("3월 객단가", months[0], months[0]),
        *_apart("4월 객단가", months[1], months[1], at=3),
    ]
    found, given = _asked(question, first, _spec(["3월", "4월"], *apart), known=OVER_KNOWN)
    assert found.rows == [["130.0", "2", "65.0", "50.0", "1", "50.0"]] and len(given) == 2
    this_march = {"relative": "named", "month": 3}
    for said_so in ({"filters": months[0]}, {"period_relative": this_march}):
        mended = _spec(["3월"], march | {"filters": []}, **said_so)
        found, given = _asked("3월 객단가는?", _spec(["3월"], march), mended, known=OVER_KNOWN)
        assert (found.rows, len(given)) == ([["65.0"]], 2), said_so
        # Said so at first, nothing is asked.
        found, given = _asked("3월 객단가는?", mended, known=OVER_KNOWN)
        assert (found.rows, len(given)) == ([["65.0"]], 1), said_so


def test_a_thing_over_all_of_it_is_the_share_of_the_period_said_so_again():
    """March's sign-ups in all members, by one metric over itself: asked about, for a grade's share
    of March's sign-ups comes to be written so too; and the two said apart."""
    question = "전체 회원 중 3월 가입자의 비율은?"
    in_march = "signup_on이(가) 2026-03-01~2026-03-31인 행으로 계산했습니다."
    found, given = _asked(
        question, _spec(["3월"], SHARE_OF_ALL | {"filters": [MARCH]}), known=OVER_KNOWN
    )
    assert (found.rows, len(given)) == ([["0.4"]], 2)
    assert OVER_ASKED in given[1] and "이 스펙을 그대로 다시 쓰세요" in given[1]
    assert _said(found) == [f"비율의 분자: {in_march}", "비율의 분모: 날짜 조건 없이 계산했습니다."]
    assert "answer.retried_sent_back" not in {n.code for n in found.notes}
    # Of what is kept by a day of another table's rows, as well.
    ordered = {"rows_in": [{"table": ORDERS, "by": "member_id", "filters": [IN_ORDERS[3]]}]}
    found, given = _asked(
        "전체 회원 중 3월에 주문한 회원의 비율은?",
        _spec(["3월"], SHARE_OF_ALL | ordered),
        known=OVER_KNOWN,
    )
    assert (found.rows, len(given)) == ([["0.4"]], 2)
    assert _said(found) == ["비율의 분모: 날짜 조건 없이 계산했습니다."]
    # Within the days kept of every row, it is a share of those: answered as it is.
    found, given = _asked(
        "올해 가입자 중 3월 가입자의 비율은?",
        _spec(["올해", "3월"], SHARE_OF_ALL | {"filters": [MARCH]}, filters=[THIS_YEAR]),
        known=OVER_KNOWN,
    )
    assert (found.rows, len(given)) == ([["0.5"]], 1)
    this_year = in_march.replace("2026-03-01~2026-03-31", "2026-01-01~2026-12-31")
    assert _said(found) == [f"비율의 분자: {in_march}", f"비율의 분모: {this_year}"]
    # A rate beside it is asked about yet.
    of_g = {"metric": RATE_OF_G.id, "label": "G등급 비율", "filters": [MARCH]}
    share = SHARE_OF_ALL | {"filters": [MARCH]}
    question = "올해 3월 가입자의 비율과 G등급 비율은?"
    beside = _spec(["올해", "3월"], _count("회원"), share, of_g, filters=[THIS_YEAR])
    (one,) = one_sided(OVER_KNOWN, question, beside)
    assert (one.label, one.periods, one.of, one.kind) == ("G등급 비율", ("3월",), 2, "rate")
    # Of both, what is told is how the rate is written: the share is right so too.
    _, given = _asked(question, _spec(["3월"], share, of_g), known=OVER_KNOWN)
    assert "전체 하나당 그 기간의 값" in given[1] and "고칠 것이 없으니" not in given[1]
    # One with no period of its own is said to have none once, as any figure is.
    plain = {"metric": RATE_OF_G.id, "label": "G등급 비율"}
    found, _ = _asked(
        "3월 가입자 수와 G등급 비율은?", _spec(["3월"], OF_MARCH, plain), known=OVER_KNOWN
    )
    assert [s for s in _said(found) if "G등급 비율" in s] == [
        "G등급 비율: 날짜 조건 없이 계산했습니다."
    ]


def test_a_metric_over_another_thing_is_not_what_was_asked_said_again():
    """Two counts of members in the catalog's rate, and two of orders within this year: the period
    is not said of the other, however often it is written so. Sales of March over all members are
    asked too: the two written apart say it."""
    of_g = {"metric": RATE_OF_G.id, "label": "G등급 비율", "filters": [MARCH]}
    within = _on("ordered_on", ">=", "2026-01-01", of=ORDERS)
    per_order = {"metric": PER_ORDER.id, "label": "객단가", "filters": [IN_ORDERS[3]]}
    per_member = SALES | {"divide_by": PEOPLE.id, "label": "1인당", "filters": [IN_ORDERS[3]]}
    for question, spec in (
        ("3월 가입자의 G등급 비율은?", _spec(["3월"], of_g)),
        ("올해 3월의 객단가는?", _spec(["올해", "3월"], per_order, filters=[within])),
        ("회원 1인당 3월 매출은?", _spec(["3월"], per_member)),
    ):
        found, given = _asked(question, spec, known=OVER_KNOWN)
        assert not found.rows and len(given) == 2, question
        assert [f.kind for f in found.fallthrough] == ["period.unheld"], question
        assert "분자의 filters에만 그 기간을 적은 뒤" in given[1], question
    # The year said of every row and the month of the figure, each by a number.
    known = LEFT_KNOWN.model_copy(update={"metrics": OVER_KNOWN.metrics})
    by_number = _spec(["2026년 3월"], of_g | {"filters": [IN_MARCH]}, filters=[IN_2026])
    found, given = _asked(
        "2026년 3월 가입자의 G등급 비율은?", by_number, known=known, rows=LEFT_ROWS
    )
    assert not found.rows and OVER_ASKED in given[1]
    two = [SUM_OF | {"label": "매출", "filters": [IN_ORDERS[3]]}, _count("회원"), _of(0, 1)]
    found, given = _asked(question, spec, _spec(["3월"], *two), known=OVER_KNOWN)
    assert found.rows == [["130.0", "5", "26.0"]] and len(given) == 2
    assert _said(found)[-1] == "회원: 날짜 조건 없이 계산했습니다."


def test_what_the_catalog_says_of_a_metric_is_not_said_of_one_side_by_the_question():
    """A metric of March's sales over all members, as it is published; and one over the orders of
    this year, whose days are said of what it divides by."""
    of_march = [IN_ORDERS[3] | {"value": ["2026-03-01", "2026-03-31"]}]
    march = _metric("march", "3월 매출", ORDERS, **AMOUNTS, divide_by=PEOPLE.id, filters=of_march)
    since = [{"column": "ordered_on", "op": ">=", "value": "2026-03-02"}]
    lately = _metric("lately", "최근 주문 수", ORDERS, filters=since)
    known = _known(metrics=[*OVER_KNOWN.metrics, march, lately])
    found, given = _asked(
        "3월 매출은?", _spec(["3월"], {"metric": march.id, "label": "매출"}), known=known
    )
    assert (found.rows, len(given)) == ([["26.0"]], 1)
    per = SALES | {"label": "매출", "divide_by": lately.id, "filters": [IN_ORDERS[3]]}
    over = _spec(["3월"], per)
    assert [n.text for n in said(known, over)] == [
        "매출의 분자: ordered_on이(가) 2026-03-01~2026-03-31인 행으로 계산했습니다.",
        "매출의 분모: ordered_on이(가) 2026-03-02부터인 행으로 계산했습니다.",
    ]
    # Counted for each group first, it is asked about as well.
    per |= {"divide_by": ORDER_COUNT.id}
    of_groups = _spec(["3월"], AVERAGE, over={"dimensions": [GRADE], "measures": [per]})
    (one,) = one_sided(known, "등급별 3월 매출의 평균은?", of_groups)
    assert (one.periods, one.without, one.of, one.kind) == (("3월",), "주문 수", 0, "rate")


def test_a_metric_over_another_is_read_again_as_a_figure_made_of_two_is():
    """What was divided is of the days it was of: in the two written apart, said of every row, or
    of another metric. Of other days, no reading of it is answered."""
    question, joined = "전체 회원 중 3월 가입자의 비율은?", _on("joined_month", "=", "3")
    known = MONTHLY_KNOWN.model_copy(update={"metrics": OVER_KNOWN.metrics})
    first = _spec(["3월"], SHARE_OF_ALL | {"filters": [MARCH]})

    def so(*figures: dict, **more: Any) -> str:
        return _taken(first, _spec(["3월"], *figures, **more), question, known=known)

    assert so(SHARE_OF_ALL | {"filters": [MARCH]}) == "same"
    assert so(SHARE_OF_ALL | {"filters": [joined]}) == "first"
    assert so(SHARE_OF_ALL | {"filters": [APRIL]}) == "moved"
    assert so(SHARE_OF_ALL, filters=[MARCH]) == "read"
    for above, taken in ((MARCH, "read"), (APRIL, "moved")):
        assert so(_count("3월", above), EVERY, RATE) == taken
        assert so(EVERY, _count("3월", above), _of(1, 0)) == taken


def test_what_is_told_of_a_period_no_date_holds_says_how_a_metric_over_another_is_written():
    """Told to write the period in the figure's filters, its writer would say it of one side."""
    per_order = {"metric": PER_ORDER.id, "label": "객단가"}
    lost = _spec(["3월"], per_order, _count("주문", of=ORDERS))
    found = unheld(OVER_KNOWN, "3월 객단가와 주문 수는?", lost)
    assert found == Unheld(("3월",), (), ("객단가",))
    told, without = repair(found), repair(Unheld(("3월",)))
    assert told.startswith(without) and "('객단가')의 filters는 나뉘는 수(분자)에만" in told
    assert not Unheld((), (), ("객단가",)) and "분자" not in without


def test_a_period_and_a_figure_made_of_two_are_each_told_of_once():
    """Neither takes the other's turn: told of the month, its writer gives it to one of the two; or
    asked of the other of the two, it gives the month to neither."""
    question, told = "3월 가입자 중 G등급 비율은?", repair(Unheld(("3월",)))
    nowhere = _spec(["3월"], _count("G등급", G), _count("가입자"), RATE)
    above = _spec(["3월"], _count("G등급", MARCH, G), _count("가입자"), RATE)
    right = _spec(["3월"], _count("G등급", MARCH, G), _count("가입자", MARCH), RATE)
    for first, then in ((nowhere, above), (above, nowhere)):
        found, given = _asked(question, first, then, right)
        assert found.rows == [["1", "2", "0.5"]] and len(given) == 3
        words = (told, ASKED_ABOUT) if first is nowhere else (ASKED_ABOUT, told)
        assert words[0] in given[1] and words[1] in given[2]
    # Told of both, and the month held by no date again: not told of it a second time.
    for read in ((above, nowhere), (nowhere, above, nowhere)):
        found, given = _asked(question, *read)
        assert not found.rows and len(given) == 3
        assert [f.kind for f in found.fallthrough] == ["period.unheld"]


def test_a_period_moved_to_the_other_of_the_two_is_not_answered_here():
    """Asked about March's grade G sign-ups in all, its writer says all of grade G in March's: no
    reading of the question says that, so it is not what was asked."""
    question = "3월 가입자 중 G등급 비율은?"
    above = _spec(["3월"], _count("G등급", MARCH, G), _count("가입자"), RATE)
    below = _spec(["3월"], _count("G등급", G), _count("가입자", MARCH), RATE)
    found, given = _asked(question, above, below)
    assert not found.rows and len(given) == 2
    assert [f.kind for f in found.fallthrough] == ["period.unheld"] and "(3월)" in found.message
    # The same side, by more of its words or fewer, was asked about; another period was not.
    whole = "2026년 3월과 4월 가입자 중 G등급 비율은?"

    def left(listed: str, *told: tuple[tuple[str, ...], bool], spec: QuerySpec = above) -> bool:
        so = [OneSided("비율", words, "가입자", second, 0) for words, second in told]
        of = _spec([listed], *(m.model_dump(exclude_defaults=True) for m in spec.measures))
        return bool(still_unheld(SNAPSHOT, whole, of, so))

    assert not left("3월", (("2026년 3월",), True)) and not left("2026년 3월", (("3월",), True))
    assert left("3월", (("4월",), True)) and left("3월", (("3월",), False))
    assert left("3월", (("3월",), True), spec=below)
    assert not left("3월", (("4월",), True), (("3월",), True))
    # Nothing was asked: left to be asked, not closed.
    assert not left("3월")
    # Of two periods, each is.
    both = OneSided("비율", ("올해", "3월"), "전체", True, 0)
    of_march, this_year = (OneSided("비율", (q,), "전체", True, 0) for q in ("3월", "올해"))
    assert both.asked_in([of_march, this_year]) and not both.asked_in([of_march])


def test_a_reading_given_again_as_it_was_is_not_asked_about():
    """A saved one, with no writer to tell: it is answered as it was read, the first time."""
    asked: list[Any] = []

    class Again(ReplayEngine):
        def author(self, request):
            asked.append(request.failed)
            return super().author(request)

    for figures, rows in (
        ((_count("G등급", MARCH, G), EVERY, RATE), [["1", "5", "0.2"]]),
        ((_count("G등급", G),), [["3"]]),
    ):
        asked.clear()
        found = answer(
            "3월 가입자 중 G등급은?",
            SNAPSHOT,
            client=None,
            model_id="m",
            engine=Again(_spec(["3월"], *figures)),
            run_sql=on_duck(SNAPSHOT, ROWS),
            today=TODAY,
        )
        assert found.rows == rows and asked == [None]


def test_a_reading_of_a_relationship_chosen_is_asked_about_as_any_other():
    """The first reading fails, and the next, choosing the buyer or who sent them, says March of one
    figure alone, or of none: its writer is told, and the relationship is kept."""
    known = _known()
    known.tables[1].columns += [column("referrer_id", "string", "identifier")]
    known.joins.append(
        join(ORDERS, MEMBERS, ("referrer_id", "member_id")).model_copy(update={"id": "referrer"})
    )
    sent = zip(ROWS[ORDERS], ("u2", "u1", "u1", "u3"), strict=True)
    rows = ROWS | {ORDERS: [(*order, by) for order, by in sent]}
    march = _on("ordered_on", "between", ["2026-03-01", "2026-03-31"], of=ORDERS)

    def read(*of: dict, below: Sequence[dict] = (), by: str = "referrer") -> QuerySpec:
        sender = _on("grade", "=", "G", via=[by])
        above = _count("G등급 추천", *of, sender, of=ORDERS)
        return _spec(["3월"], above, _count("주문", *below, of=ORDERS), RATE)

    question = "3월 주문 중 추천인이 G등급인 주문의 비율은?"
    failed = _count("주문", _on("no_such", "=", "1", of=ORDERS), of=ORDERS)
    nowhere, right = _spec(["3월"], failed, filters=[march]), read(march, below=[march])
    for wrong, told in ((read(march), ASKED_ABOUT), (read(), repair(Unheld(("3월",))))):
        found, given = _asked(question, nowhere, wrong, right, known=known, rows=rows)
        assert found.rows == [["1", "2", "0.5"]] and len(given) == 3
        assert told in given[2] and told not in given[1]
    # Its writer mends it by the buyer: another relationship than the one it was read by.
    bought = read(march, below=[march], by=f"{ORDERS}->{MEMBERS}")
    found, given = _asked(question, nowhere, read(march), bought, known=known, rows=rows)
    assert not found.rows and len(given) == 3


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


def _between(first: str, last: str) -> dict:
    return _on("signup_on", "between", [first, last])


# As a question says a period and its spec keeps it, no number of the one plainly in the other:
# what is held, in three languages, and what is not.
SAID_OTHERWISE = {
    "a month typed as it is kept": (
        ["202603 가입자 수", "sign-ups of 202603", "202603の登録者数", "20260331까지"],
        [_between("2026-03-01", "2026-03-31")],
        ["202604 가입자 수", "202503 가입자 수", "20260412까지"],
    ),
    "the same by its text": (
        ["202603 가입자 수", "sign-ups of 202603", "202603の登録者数"],
        [_on("joined_in", "=", "202603")],
        ["202602 가입자 수", "202403 가입자 수"],
    ),
    "a quarter by its months, beside a region's number": (
        ["2분기", "Q2 2026", "2026年第2四半期"],
        [
            _on("joined_year", "=", "2026"),
            _on("joined_month", "in", ["4", "5", "6"]),
            _on("left_month", "=", "7"),
        ],
        ["8월", "Q2 2025"],
    ),
    "a quarter of two years": (
        ["2025년과 2026년 3분기", "Q3 of 2025 and 2026", "2025年と2026年の第3四半期"],
        [_on("joined_year", "in", ["2025", "2026"]), _on("joined_month", "in", ["7", "8", "9"])],
        ["2025년과 2026년 11월", "Q3 of 2023"],
    ),
    "a time the calendar has no number for": (
        ["2026년 1학기", "the 3rd round of 2026", "2026年度第1期の募集"],
        [_between("2026-03-02", "2026-06-19")],
        ["2025년 1학기", "the 3rd round of 2027"],
    ),
    "a week from its Sunday": (
        ["2026년 28주차", "week 28 of 2026", "2026年第28週"],
        [_between("2026-07-05", "2026-07-11")],
        ["28주차 2025년", "week 28 of 2025"],
    ),
    "years by their last two digits": (
        ["1980~90년대생", "born in the 1980s and 90s", "1980~90年代生まれ", "1980~98년생"],
        [_on("birth_on", "between", ["1980-01-01", "1998-12-31"])],
        ["1970~90년대생", "born in 1985 and 86", "1980~99년생"],
    ),
    # Not so a week or a day of one of them: the 24th week of 2023 is not 2024.
    "years, and no week of theirs": (
        ["2023년~2025년", "from 2023 to 2025", "2023年から2025年まで"],
        [_between("2023-01-01", "2025-12-31")],
        ["2023년 24주차", "week 24 of 2023", "2023年第24週"],
    ),
    "a day typed as it is kept": (
        ["20260630 기준", "as of 20260630", "20260630時点", "2026-06-30 기준"],
        [_on("signup_on", "=", "2026-06-30")],
        ["20250629 기준", "2025-06-29 기준"],
    ),
    "a year among letters": (
        ["FY25 가입자 수", "sign-ups in FY25", "FY25の登録者数", "'25 회계연도"],
        [_on("joined_in", "=", "FY2025")],
        ["FY24 가입자 수", "sign-ups in FY20"],
    ),
}


@pytest.mark.parametrize("shape", SAID_OTHERWISE)
def test_a_period_is_held_however_it_is_said_and_kept(shape):
    held, kept, not_held = SAID_OTHERWISE[shape]
    known = _kept_otherwise()
    assert [q for q in (*held, *not_held) if _held(q, *kept, known=known)] == held


def test_a_week_is_said_by_the_monday_it_has():
    """A week of seven days, from its Monday or from its Sunday, by itself; of no other length."""
    for first, last, week in (
        ("2026-07-06", "2026-07-12", 28),
        ("2026-07-05", "2026-07-11", 28),
        ("2026-12-28", "2027-01-03", 53),
        ("2027-01-03", "2027-01-09", 1),
    ):
        assert _held(f"{week}주차", _between(first, last)), first
        assert not _held(f"{week + 20}주차", _between(first, last)), first
    assert not _held("28주차", _between("2026-07-06", "2026-07-13"))


def test_a_time_the_calendar_numbers_is_held_by_its_number():
    """No month, quarter, half or day of a year is another of it, whatever a term or a round is."""
    for first, last, held, not_held in (
        ("2026-05-01", "2026-05-31", "2026년 5월", "2026년 3월"),
        ("2026-04-01", "2026-06-30", "2026년 2분기", "2026년 8월"),
        ("2026-05-01", "2026-07-31", "2026년 5월~7월", "2026년 2분기"),
        ("2026-07-01", "2026-12-31", "2026년 하반기 (7월~)", "2026년 5월"),
        ("2025-12-01", "2026-02-28", "2026년 2월", "2026년 7월"),
        ("2026-05-20", "2026-05-20", "2026년 5월 20일", "2026년 3월 21일"),
        # Four months, and days that begin with no month, have no number of their own.
        ("2026-03-01", "2026-06-30", "2026년 1학기", "2025년 1학기"),
        ("2026-05-04", "2026-05-31", "2026년 3차 모집", "2025년 3차 모집"),
    ):
        assert _held(held, _between(first, last)), held
        assert not _held(not_held, _between(first, last)), not_held
    # Days that run on have no end to be a term's.
    assert not _held("2026년 1학기", _on("signup_on", ">=", "2026-04-10"))


def test_a_day_typed_as_it_is_kept_is_the_day_typed_apart():
    for day in ("2026-06-30", "2026-05-30", "2026-06-01", "2026-05-31", "2025-06-30"):
        kept = _on("signup_on", "=", day)
        assert _held("20260630 기준", kept) == _held("2026-06-30 기준", kept), day
    assert _held("20260630 기준", _on("signup_on", "<=", "2026-06-30"))


def test_a_figure_named_by_months_one_after_another_is_of_each():
    """Its name lists the others beside each, as the question does."""

    def lost(name: str, listed: list[str], *kept: dict) -> tuple[str, ...]:
        spec = _spec(listed, _count(name, *kept))
        return unheld(SNAPSHOT, f"{name} 수는?", spec).figures

    quarter = _between("2026-01-01", "2026-03-31")
    for name, listed in (
        ("1월, 2월, 3월 가입자", ["1월", "2월", "3월"]),
        ("1月、2月、3月の登録者", ["1月", "2月", "3月"]),
    ):
        assert not lost(name, listed, quarter), name
        assert lost(name, listed, _between("2026-01-01", "2026-04-30")) == (name,)
    quarters = "Sign-ups in Q1, Q2 and Q3"
    assert not lost(quarters, ["Q1", "Q2", "Q3"], _between("2026-01-01", "2026-09-30"))
    # So is a rate of two such.
    rate = _spec(
        ["1월", "2월", "3월"],
        _count("G등급", quarter, G),
        _count("가입자", quarter),
        RATE | {"label": "1월, 2월, 3월 G등급 비율"},
    )
    assert not unheld(SNAPSHOT, "1월, 2월, 3월 G등급 비율은?", rate)
    # The month of one alone is not in the range of another.
    assert lost("2월 가입자", ["1월", "2월", "3월"], quarter) == ("2월 가입자",)


def test_a_value_the_question_names_beside_its_period_is_none_of_it():
    """ "The 2025 edition" is no year of last month's sales, nor "the second sale" February's."""
    known = _kept_otherwise()

    def lost(question: str, period: str, *kept: dict) -> tuple[str, ...]:
        return unheld(known, question, _spec([period], _count("판매", *kept))).periods

    second = _on("left_month", "=", "2")
    for question, period, value in (
        ("지난달 2025 에디션 판매액은?", "지난달", _on("joined_in", "=", "2025 에디션")),
        (
            "Sales of the 2025 edition last month?",
            "last month",
            _on("joined_in", "=", "2025 Edition"),
        ),
        ("先月の2025年版の売上は?", "先月", _on("joined_in", "=", "2025年版")),
        ("2월 2차 행사 판매액은?", "2월", _on("joined_in", "=", "2차")),
        ("February sales of the 2nd event?", "February", _on("joined_in", "=", "2nd")),
        ("2月の第2回イベントの売上は?", "2月", _on("joined_in", "=", "第2回")),
    ):
        assert lost(question, period, value) == (period,), question
        assert not lost(question, period, value, _between("2026-02-01", "2026-02-28")), question
    # A number a period says too, or that the question does not name, may be the period's.
    fiscal = _on("joined_in", "=", "FY2025")
    assert not lost("2월 2차 행사 판매액은?", "2월", second)
    assert not lost("작년(FY2025) 판매액은?", "작년(FY2025)", fiscal)
    assert not lost("작년 판매액은?", "작년", fiscal)
    # So may one that the period's own words are a part of, whatever else is asked.
    assert not lost("FY2025 판매액은?", "2025", fiscal)
    compared = _spec(["작년(FY2025)", "3월"], _count("작년", fiscal), _count("3월", MARCH))
    assert not unheld(known, "작년(FY2025)과 3월 판매액은?", compared)
    # Of the values of one condition, each by itself.
    either = _on("joined_in", "in", ["2nd", "February"])
    assert not lost("February sales of the 2nd event?", "February", either)
    # The regions it names are no months of the year.
    year, spring = _on("joined_year", "=", "2026"), ["4", "5", "6"]
    regions, months = _on("left_month", "in", spring), _on("joined_month", "in", spring)
    assert lost("2분기 4, 5, 6구역 목표는?", "2분기", year, regions) == ("2분기",)
    assert not lost("2분기 4구역 목표는?", "2분기", year, _on("left_month", "=", "4"), months)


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
    # Of each of two years, and of one of two columns of small numbers, whichever is the month's.
    for years in (["2025", "2026"], ["2026", "2024"]):
        assert held("3분기", _on("joined_year", "in", years), third), years
        assert not held("5월", _on("joined_year", "in", years), third), years
    for other in (month("in", ["7", "8", "9"], "left_month"), month("=", "2", "left_month")):
        assert held("3분기", year, third, other) and held("3분기", year, other, third), other
        assert not held("5월", year, third, other), other
    apart = month("in", ["2", "9"], "left_month")
    assert held("3분기", year, third, apart) and held("3분기", year, apart, third)
    for apart in (
        # Of a year and all after it.
        [_on("joined_year", ">=", "2026"), third],
        # Months apart, of another table, and what is no month at all.
        [year, month("in", ["7", "9"])],
        [year, month("in", ["7", "8", "9"], "sold_month", ORDERS)],
        [year, month("in", ["7", "8", "9"], "points")],
        [year, month("in", ["7", "8", "9", "19"])],
        [year, month("like", "7%")],
        [year, month(">=", "9"), month("<=", "2")],
    ):
        assert not held("3분기", *apart), apart


def test_a_value_that_writes_a_year_among_letters_is_a_date():
    known = _kept_otherwise()

    def held(quote: str, value: str, name: str = "joined_in") -> bool:
        return _held(quote, _on(name, "=", value), known=known)

    assert held("지난 회계연도", "FY2025") and held("2025 회계연도", "FY2025")
    fiscal = _on("joined_in", "=", "FY2025")
    assert _held("지난 회계연도", fiscal, G, known=known) and not _held("지난 회계연도", G)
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

    assert (
        held("상반기", "상반기")
        and held("올해 상반기에", "상반기")
        and not held("하반기", "상반기")
    )
    # A letter in a longer word is no word of it.
    assert not held("지난주", "주")
    # The rest of a period of a year may be the word.
    assert held("2026년 3월", "märz", year=True) and not held("2025년 3월", "märz", year=True)
    assert not _held("2026년 3월", _on("joined_year", "=", "2026"), known=known)


def test_a_month_by_its_english_name_is_its_number():
    """ "March 2026" was held by any day of 2026, and "in March" by any day there is."""
    for quote in ("March 2026", "in March", "Mar 2026", "2026년 3월", "3월", "2026年3月"):
        assert _held(quote, MARCH) and not _held(quote, APRIL), quote
        assert _held(quote, APRIL | {"value": ["2026-01-01", "2026-03-31"]}), quote
    assert _held("March to May 2026", _on("signup_on", "between", ["2026-03-01", "2026-05-31"]))
    # A word that only begins as one does is none, nor one that is a part of another's.
    assert _held("the marathon in 2026", APRIL) and _held("the mayor's year 2026", APRIL)
    # Beside a day it is that day's, and no day of any month by the number of the month.
    assert not _held("by March 31", _on("signup_on", "between", ["2026-03-01", "2026-03-15"]))
    # Nor is the month a day of its number: two years begin on the 1st of a January.
    years = _on("signup_on", "between", ["2026-01-01", "2027-12-31"])
    for quote in ("January 2026", "2026년 1월", "2026年1月"):
        assert not _held(quote, years), quote


@pytest.mark.parametrize("month", range(1, 13))
def test_every_month_is_read_by_its_english_name(month):
    """As its number is, over each month there is and each half of the year."""
    held = []
    for first, last in [*((m, m) for m in range(1, 13)), (1, 6), (7, 12)]:
        end = calendar.monthrange(2026, last)[1]
        kept = _on("signup_on", "between", [f"2026-{first:02}-01", f"2026-{last:02}-{end}"])
        held.append(_held(f"2026년 {month}월", kept))
        for form in ("%B", "%b"):
            name = f"{date(2026, month, 1):{form}}"
            assert _held(f"in {name} 2026", kept) is held[-1], (name, first, last)
    assert any(held) and not all(held)


def test_a_month_kept_by_its_english_name_is_its_number_too():
    known = _kept_otherwise()

    def held(quote: str, *values: str, year: bool = False, of: str = "가입자") -> bool:
        kept = [_on("joined_in", "in", list(values))]
        figure = _count(of, *kept, *[_on("joined_year", "=", "2026")] * year)
        return not unheld(known, quote, _spec([quote], figure))

    for quote in ("in March", "in march", "Mar", "3월", "3月"):
        assert held(quote, "March") and held(quote, "MAR") and held(quote, "May", "Mar-2026")
        assert not held(quote, "May") and not held(quote, "märz")
    for quote in ("March 2026", "2026년 3월"):
        assert held(quote, "March", year=True) and held(quote, "March 2026")
        assert not held(quote, "May", year=True) and not held(quote, "May 2026")
        assert not held(quote, "March")
    # So is one that names what a figure reads, or that a word of the project's means.
    [sales, *others] = known.metrics
    march = sales.model_copy(update={"label": "March revenue"})
    known = known.model_copy(update={"metrics": [march, *others]})
    named = _spec(["in March"], SALES | {"label": "revenue"})
    assert not unheld(known, "revenue in March", named)
    assert unheld(known, "revenue in May", _spec(["in May"], SALES | {"label": "revenue"}))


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
        ((at("between", ["2026-12-24 00:00", "2026-12-24 23:59:59"]),), "2026-12-24"),
        ((nine, at("<=", "2026-12-24")), "2026-12-24 09:00~2026-12-24 24:00"),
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


def test_a_figure_of_every_date_is_said_beside_one_kept_by_a_month_s_text_or_number():
    """No date column keeps the one: the other is of every date all the same."""
    known = _kept_otherwise()
    every = _count("가입자")
    of_all = ["가입자: 날짜 조건 없이 계산했습니다."]
    for kept in (
        [_on("joined_in", "=", "202603")],
        [_on("joined_in", "=", "2026/03")],
        [_on("joined_year", "=", "2026"), _on("joined_month", "=", "3")],
        [_on("joined_month", "=", "3")],
    ):
        of_march = _count("G등급", G, *kept)
        for figures in ((of_march, every), (of_march, every, RATE)):
            spec = _spec(["3월"], *figures)
            assert [n.text for n in said(known, spec, "3월 가입자 중 G등급은?")] == of_all, kept
        # Both of it, or neither: nothing is said.
        assert not said(known, _spec(["3월"], of_march, _count("가입자", *kept)))
    assert not said(known, _spec(["3월"], _count("G등급", G), every))
    # Of two periods each figure is of its own; those of none are named together.
    months = [_count(f"{n}월", _on("joined_month", "=", str(n))) for n in (3, 4)]
    listed = _spec(["3월", "4월"], *months, every, _count("G등급", G))
    assert [n.text for n in said(known, listed)] == ["가입자, G등급: 날짜 조건 없이 계산했습니다."]
    # A word of the month too, and none that says another thing.
    assert said(known, _spec(["March"], _count("G", _on("joined_in", "=", "March")), every))
    assert not said(known, _spec(["March"], _count("G", _on("joined_in", "=", "web")), every))
    # A value the question names beside its period keeps no figure by it.
    region = _count("2구역", _on("left_month", "=", "2"))
    listed = _spec(["2월"], _count("2월", _between("2026-02-01", "2026-02-28")), region)
    assert [n.code for n in said(known, listed, "2월 가입자와 2구역 회원은?")] == ["sense.dated_by"]


def test_a_figure_of_a_year_named_beside_the_period_is_not_of_every_date():
    """The share of March in the sign-ups of FY2025, that year no period its writer lists: the
    figure of it is of the year's rows, so nothing is asked of it and nothing untrue said."""
    known = _kept_otherwise()
    march = _count("3월", _between("2025-03-01", "2025-03-31"))
    for question, period, value, undated in (
        ("FY2025 가입자 중 3월 가입자의 비율은?", "3월", "FY2025", False),
        ("What share of the FY2025 sign-ups came in March?", "March", "FY2025", False),
        ("2025年度の登録者のうち3月の割合は?", "3月", "2025年度", False),
        # A name with no year in it says no date.
        ("2차 행사 가입자 중 3월 가입자의 비율은?", "3월", "2차", True),
    ):
        spec = _spec([period], march, _count("전체", _on("joined_in", "=", value)), RATE)
        codes = [n.code for n in said(known, spec, question)]
        assert codes == ["sense.dated_by", *["sense.undated"] * undated], question
        assert bool(one_sided(known, question, spec)) == undated, question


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
    assert named(grade_g, every, RATE, made("rank", 3, None)) == ("3월 rank",)
    assert not named(grade_g, march, RATE, made("rank", 2, None))
    # A number a formula makes of three, the last of them it reads March's.
    a, b, c = ({"measure": i} for i in range(3))
    formula = {"op": "+", "left": a, "right": {"op": "/", "left": b, "right": c}}
    index = {"label": "3월 지수", "derive": {"op": "formula", "of": 0, "formula": formula}}
    assert not named(grade_g, every, march, index)
    assert named(grade_g, every, every, index) == ("3월 지수",)


# Orders through March, since April and since June, each kept of rows of its own.
TO_MARCH = _on("ordered_on", "<=", "2026-03-31", of=ORDERS)
SINCE_APRIL = _on("ordered_on", ">=", "2026-04-01", of=ORDERS)
SINCE_JUNE = _on("ordered_on", ">=", "2026-06-01", of=ORDERS)


def _ordering(present: bool, when: dict) -> dict:
    return {"table": ORDERS, "present": present, "filters": [when]}


def _split(*branches: tuple[str, dict]) -> dict:
    labels = {"branches": [{"when": when, "label": label} for label, when in branches]}
    return {"dimensions": [{"table": ORDERS, "label": "period", "labels": labels}]}


SHARE = [
    _count("both", rows_in=[_ordering(True, TO_MARCH), _ordering(True, SINCE_JUNE)]),
    _count("of", rows_in=[_ordering(True, TO_MARCH)]),
    {"label": "share", "derive": {"op": "ratio", "of": 0, "other": 1}},
]
# What keeps the rows of each apart; the periods as each language says them; what is counted.
APART: dict[str, tuple[list[dict], dict, dict[str, tuple[str, list[str]]], list[list]]] = {
    "ordered then, and no longer": (
        [_count("n")],
        {"rows_in": [_ordering(True, TO_MARCH), _ordering(False, SINCE_APRIL)]},
        {
            "ko": ("3월까지 주문했고 4월 이후로는 주문이 없는 회원 수는?", ["3월까지", "4월 이후"]),
            "en": (
                "How many members ordered by March 31, 2026 and not since April 1, 2026?",
                ["by March 31, 2026", "since April 1, 2026"],
            ),
            "ja": (
                "3月までに注文し、4月以降は注文がない会員は何人?",
                ["3月まで", "4月以降"],
            ),
        },
        [["2"]],
    ),
    "never till then, and since": (
        [_count("n")],
        {"rows_in": [_ordering(False, TO_MARCH), _ordering(True, SINCE_JUNE)]},
        {
            "ko": ("3월까지 주문이 없다가 6월 이후 주문한 회원 수는?", ["3월까지", "6월 이후"]),
            "en": (
                "How many members had no order by March 31, 2026 and one since June 1, 2026?",
                ["by March 31, 2026", "since June 1, 2026"],
            ),
            "ja": (
                "3月まで注文がなく、6月以降に注文した会員は何人?",
                ["3月まで", "6月以降"],
            ),
        },
        [["1"]],
    ),
    "the share of the first who are of the second": (
        SHARE,
        {},
        {
            "ko": ("3월까지 주문한 회원 중 6월 이후 주문한 비율은?", ["3월까지", "6월 이후"]),
            "en": (
                "What share of those who ordered by March 31, 2026 ordered since June 1, 2026?",
                ["by March 31, 2026", "since June 1, 2026"],
            ),
            "ja": (
                "3月までに注文した会員のうち6月以降も注文した割合は?",
                ["3月まで", "6月以降"],
            ),
        },
        [["0", "2", "0.0"]],
    ),
    "either of two": (
        [_count("n", of=ORDERS)],
        {"filters": [{"any_of": [TO_MARCH, SINCE_JUNE]}]},
        {
            "ko": ("3월까지이거나 6월 이후인 주문은 몇 건?", ["3월까지", "6월 이후"]),
            "en": (
                "How many orders are by March 31, 2026 or since June 1, 2026?",
                ["by March 31, 2026", "since June 1, 2026"],
            ),
            "ja": ("3月までか6月以降の注文は何件?", ["3月まで", "6月以降"]),
        },
        [["3"]],
    ),
    "neither of two": (
        [_count("n", of=ORDERS)],
        {"filters": [{"none_of": [TO_MARCH, SINCE_JUNE]}]},
        {
            "ko": ("3월까지와 6월 이후를 뺀 주문은 몇 건?", ["3월까지", "6월 이후"]),
            "en": (
                "How many orders are left without those by March 31, 2026 and since June 1, 2026?",
                ["by March 31, 2026", "since June 1, 2026"],
            ),
            "ja": ("3月までと6月以降を除いた注文は何件?", ["3月まで", "6月以降"]),
        },
        [["1"]],
    ),
    "a label for each": (
        [_count("n", of=ORDERS)],
        _split(("A", TO_MARCH), ("B", SINCE_APRIL)),
        {
            "ko": ("3월까지와 4월 이후로 나눈 주문 수는?", ["3월까지", "4월 이후"]),
            "en": (
                "Orders split into by March 31, 2026 and since April 1, 2026?",
                ["by March 31, 2026", "since April 1, 2026"],
            ),
            "ja": ("3月までと4月以降に分けた注文数は?", ["3月まで", "4月以降"]),
        },
        [["A", "2"], ["B", "2"]],
    ),
}


@pytest.mark.parametrize("language", ["ko", "en", "ja"])
@pytest.mark.parametrize("form", list(APART))
def test_two_periods_open_at_an_end_are_held_by_rows_kept_apart(form, language):
    """Who left, who is new, who came back: the end of one's rows closes no other's."""
    measures, more, said_so, rows = APART[form]
    question, quotes = said_so[language]
    found, given = _asked(question, _spec(quotes, *measures, **more))
    assert (found.status, found.rows, len(given)) == ("answered", rows, 1)


BEFORE_APRIL_ORDERED = _on("ordered_on", "<", "2026-04-01", of=ORDERS)


@pytest.mark.parametrize(
    "written",
    [
        # Of every row, of the rows a thing has in a table, within the groups counted again, and
        # of rows kept apart.
        {"measures": [_count("가입자")], "filters": [BEFORE_APRIL]},
        {"measures": [_count("회원", rows_in=[_ordering(True, BEFORE_APRIL_ORDERED)])]},
        {
            "measures": [{"aggregation": "avg", "table": "over", "column": "m0", "label": "평균"}],
            "over": {
                "measures": [_count("가입자", BEFORE_APRIL)],
                "dimensions": [{"table": MEMBERS, "column": "grade", "label": "등급"}],
            },
        },
        {"measures": [_count("회원")], "filters": [{"any_of": [BEFORE_APRIL, SINCE_JUNE]}]},
        # By the hour a day begins with, a month kept as text, and a year.
        {"measures": [_count("전화", _on("called_at", "<", "2026-04-01 00:00:00"))]},
        {"measures": [_count("가입자", _on("joined_ym", "<", "202604"))]},
    ],
)
def test_an_end_by_itself_is_asked_of_however_its_rows_are_kept(written):
    known = _kept_otherwise()
    known.tables[0].columns += [column("joined_ym", "string", "code")]
    spec = _spec(["3월까지"], *written.pop("measures"), **written)
    asked = unheld(known, None, spec)
    assert asked == Unheld(ends=(("3월까지", END_OF_MARCH),))
    assert not unheld(known, None, spec, {END_OF_MARCH})
    # Of that end alone.
    others = {(date(2025, 3, 31), "till"), (END_OF_MARCH[0], "from")}
    assert unheld(known, None, spec, others) == asked


def test_no_one_is_asked_of_an_end_that_says_no_period_or_has_another():
    since = _on("signup_on", ">=", "2026-03-01")
    until = _on("signup_on", "<=", "2026-03-31")
    for held in ([since, BEFORE_APRIL], [until], [MARCH]):
        assert not unheld(SNAPSHOT, None, _spec(["3월까지"], _count("가입자", *held)))
    # Said by the day they end before; and by neither of the two, which no date holds.
    assert not unheld(SNAPSHOT, None, _spec(["4월 전"], _count("가입자", BEFORE_APRIL)))
    for other in ("5월까지", "8月まで", "through 2024", "2025년 3월까지"):
        lost = unheld(SNAPSHOT, None, _spec([other], _count("가입자", BEFORE_APRIL)))
        assert lost == Unheld((other,)), other
    # Held by the figure beside it, whose name says no period.
    both = _count("3월", MARCH), _count("누적", BEFORE_APRIL)
    assert not unheld(SNAPSHOT, None, _spec(["3월"], *both))


def test_an_end_by_itself_is_said_by_its_day_the_one_beside_it_and_what_each_is_of():
    def ends(quotes: Sequence[str], *conditions: dict, **more: Any) -> tuple:
        return unheld(SNAPSHOT, None, _spec([*quotes], _count("가입자", *conditions, **more))).ends

    before, since = _on("signup_on", "<", "2026-01-01"), _on("signup_on", ">=", "2026-01-01")
    last, first = (date(2025, 12, 31), "till"), (date(2026, 1, 1), "from")
    for quote in ("2025년까지", "2025년 12월까지", "12月まで", "until Q4", "12월 31일까지"):
        assert ends([quote], before) == ((quote, last),), quote
    # The day beside it says it too: "before January", and "after December".
    assert ends(["1월 이전"], before) == (("1월 이전", last),)
    for quote in ("1월부터", "1月1日から", "since Q1", "12월 이후", "after Q4"):
        assert ends([quote], since) == ((quote, first),), quote
    # With the year said, or by a day of its own, the end is the period's as any is.
    until = _on("signup_on", "<=", "2025-12-31")
    for quote, end in (
        ("2025년까지", until),
        ("2025년 12월까지", until),
        ("2026년 1월부터", since),
    ):
        assert not unheld(SNAPSHOT, None, _spec([quote], _count("가입자", end))), quote
    for quote in ("2025년 11월까지", "11月まで", "until Q3"):
        assert not ends([quote], before) and not ends([quote], until), quote
    assert not ends(["7월부터"], since) and not ends(["2월부터"], since)
    # Of two ends, each is that of the period it is said by.
    ordered = {"rows_in": [_ordering(True, BEFORE_APRIL_ORDERED)]}
    assert ends(["12월까지", "3월까지"], before, **ordered) == (
        ("12월까지", last),
        ("3월까지", END_OF_MARCH),
    )


def test_a_figure_named_by_its_period_is_asked_of_an_end_of_its_own():
    """Beside one of the month itself: each period it is named by is one of its words, asked of
    once; and another it is named by that no date of it holds is told as before."""
    question = "3월 가입자와 3월까지의 가입자 수는?"
    march, till = _count("3월 가입자", MARCH), _count("3월까지의 가입자", BEFORE_APRIL)
    written = _spec(["3월", "3월까지"], march, till)
    assert unheld(SNAPSHOT, question, written) == Unheld(ends=(("3월까지", END_OF_MARCH),))
    found, given = _asked(question, written)
    assert found.rows == [["2", "3"]] and [g.count(ALONE_ASKED) for g in given] == [0, 1]
    assert _said(found) == [
        "3월 가입자: signup_on이(가) 2026-03-01~2026-03-31인 행으로 계산했습니다.",
        "3월까지의 가입자: signup_on이(가) 2026-03-31까지인 행으로 계산했습니다.",
    ]
    # One of a month no date of it holds is told beside it; written so again, it is not answered.
    may = _count("5월 가입자", BEFORE_APRIL)
    question = "3월까지의 가입자와 5월 가입자 수는?"
    lost = unheld(SNAPSHOT, question, _spec(["3월까지", "5월"], till, may))
    assert lost == Unheld(("5월",), ("5월 가입자",), ends=(("3월까지", END_OF_MARCH),))
    absent, asked = repair(lost).split("\n")
    assert absent == repair(Unheld(("5월",))) and asked.count("'3월까지'") == 1
    found, _ = _asked(question, _spec(["3월까지", "5월"], till, may))
    assert not found.rows and "(5월)" in found.message
    # Named by both, it is told of the one and asked of the other, held by the figure beside it.
    both = _count("5월과 3월까지의 가입자", BEFORE_APRIL)
    lost = unheld(SNAPSHOT, None, _spec(["5월", "3월까지"], march, both))
    assert lost == Unheld(("5월",), ("5월과 3월까지의 가입자",), ends=(("3월까지", END_OF_MARCH),))
    # Two that end so in two years are each asked of, by what names each.
    before = _on("signup_on", "<", "2025-04-01")
    question = "3월까지와 작년 3월까지의 가입자 수는?"
    years = [_count("3월까지", BEFORE_APRIL), _count("작년 3월까지", before)]
    written = _spec(["3월까지", "작년 3월까지"], *years)
    assert unheld(SNAPSHOT, question, written).ends == (
        ("3월까지", END_OF_MARCH),
        ("작년 3월까지", (date(2025, 3, 31), "till")),
    )
    found, given = _asked(question, written)
    assert found.rows == [["3", "0"]] and [g.count(ALONE_ASKED) for g in given] == [0, 2]


@pytest.mark.parametrize(
    ("question", "words"),
    [
        ("전체 회원 중 3월까지 가입한 회원의 비율은?", "3월까지"),
        ("What share of all members had signed up by the end of Q1?", "by the end of Q1"),
        ("全会員のうち3月までに登録した会員の割合は?", "3月まで"),
    ],
)
def test_a_share_of_an_end_by_itself_is_asked_of_both_at_once(question, words):
    """Whether that is the period, and whether the other figure is of every date."""
    written = _spec([words], _count("그때까지", BEFORE_APRIL), EVERY, RATE)
    found, given = _asked(question, written)
    assert found.rows == [["3", "5", "0.6"]]
    assert [(ALONE_ASKED in g, ASKED_ABOUT in g) for g in given] == [(False, False), (True, True)]
    assert _said(found) == [
        "그때까지: signup_on이(가) 2026-03-31까지인 행으로 계산했습니다.",
        "전체: 날짜 조건 없이 계산했습니다.",
    ]


def test_a_metric_over_another_of_an_end_by_itself_is_asked_of_both_at_once():
    """Its own conditions are of the first alone: written so again, it is the sales until then
    over every order. Of every row, it is answered."""
    question = "3월까지의 객단가는?"
    per_order = {"metric": PER_ORDER.id, "label": "객단가"}
    alone = _spec(["3월까지"], per_order | {"filters": [BEFORE_APRIL_ORDERED]})
    found, given = _asked(question, alone, known=OVER_KNOWN)
    assert not found.rows and [f.kind for f in found.fallthrough] == ["period.unheld"]
    assert [(ALONE_ASKED in g, OVER_ASKED in g) for g in given] == [(False, False), (True, True)]
    of_all = _spec(["3월까지"], per_order, filters=[BEFORE_APRIL_ORDERED])
    for first in (alone, of_all):
        found, given = _asked(question, first, of_all, known=OVER_KNOWN)
        assert (found.rows, len(given)) == ([["65.0"]], 2)


def test_a_day_written_with_its_month_by_name_is_that_day():
    def held(quote: str, op: str, day: str) -> bool:
        return not _lost([quote], _on("signup_on", op, day))

    # The last day of a month, or its first, before it or on it.
    assert held("by March 31", "<=", "2026-03-31") and held("by Mar 31", "<", "2026-04-01")
    assert held("since August 1", ">=", "2026-08-01") and held("after July 31", ">", "2026-07-31")
    assert held("until June 30, 2026", "<=", "2026-06-30") and held(
        "by 30 June", "<=", "2026-06-30"
    )
    assert held("by March 31, 2026", "<", "2026-04-01")
    # Another day of it, another month's, another year's; and a month is no day of another.
    assert not held("by March 31", "<=", "2026-03-15")
    assert not held("by March 31", "<=", "2026-05-31")
    assert not held("by March 31, 2025", "<=", "2026-03-31")
    assert not held("1월", ">=", "2026-08-01") and not held("1月", ">=", "2026-08-01")
    assert not held("the last 31 days", "<=", "2026-05-31")
    assert not held("the mayor's 31", "<=", "2026-05-31")
    # A month and its year are no day of it: all the rows before the next year are asked of.
    before = _on("signup_on", "<", "2026-01-01")
    lost = unheld(SNAPSHOT, None, _spec(["December 2025"], _count("n", before)))
    assert lost.ends == (("December 2025", (date(2025, 12, 31), "till")),)


def test_two_days_written_with_their_months_by_name_are_a_time_s_first_and_last():
    """In English the numbers left of "May 1 to June 30" are its days' alone."""

    def held(quote: str, *days: str) -> bool:
        ends = zip((">=", "<="), days, strict=False)
        return not _lost([quote], *(_on("signup_on", op, day) for op, day in ends))

    may_and_june = ("2026-05-01", "2026-06-30")
    for quote in (
        "between May 1 and June 30",
        "1 May to 30 June",
        "from May 1st through June 30th",
        "from May 1 to June 30, 2026",
    ):
        assert held(quote, *may_and_june), quote
    assert held("from Sept 1 to Oct 31", "2026-09-01", "2026-10-31")
    assert held("from May 1, 2025 to June 30, 2026", "2025-05-01", "2026-06-30")
    # One of the two alone, another day, another month's, another year's.
    assert not held("from May 1 to June 30", "2026-05-01")
    assert not held("from May 1 to June 15", *may_and_june)
    assert not held("from May 1 to June 30", "2026-07-01", "2026-08-31")
    assert not held("from May 1 to June 30, 2025", *may_and_june)
    # A letter is no name of a month.
    assert not held("from M 1 to J 30", *may_and_june)


@pytest.mark.parametrize(
    ("question", "spring", "summer"),
    [
        (
            "3월 1일부터 4월 30일까지와 5월 1일부터 6월 30일까지의 가입자 수를 비교하면?",
            "3월 1일부터 4월 30일까지",
            "5월 1일부터 6월 30일까지",
        ),
        (
            "How many signed up from March 1 to April 30, and how many from May 1 to June 30?",
            "from March 1 to April 30",
            "from May 1 to June 30",
        ),
        (
            "3月1日から4月30日までと5月1日から6月30日までの登録者数を比べると?",
            "3月1日から4月30日まで",
            "5月1日から6月30日まで",
        ),
    ],
)
def test_two_times_said_by_their_days_are_answered_by_the_first_reading(question, spring, summer):
    of_spring = _on("signup_on", "between", ["2026-03-01", "2026-04-30"])
    of_summer = _on("signup_on", "between", ["2026-05-01", "2026-06-30"])
    written = _spec([spring, summer], _count("앞", of_spring), _count("뒤", of_summer))
    found, given = _asked(question, written)
    assert (found.rows, len(given)) == ([["3", "1"]], 1)


def test_a_period_of_rows_kept_apart_that_no_condition_holds_is_still_sent_back():
    def lost(*measures: dict, **more: Any) -> list[str]:
        asked = ["3월까지", "6월 이후"]
        return list(unheld(SNAPSHOT, ", ".join(asked), _spec(asked, *measures, **more)).periods)

    who, orders = _count("n"), _count("n", of=ORDERS)
    # One left out, or another month in its place.
    assert lost(who, rows_in=[_ordering(True, TO_MARCH)]) == ["6월 이후"]
    assert lost(who, rows_in=[_ordering(False, SINCE_JUNE)]) == ["3월까지"]
    other = [_ordering(True, TO_MARCH), _ordering(False, SINCE_APRIL)]
    assert lost(who, rows_in=other) == ["6월 이후"]
    # Both of the same rows, which no row is of: written so where either was asked.
    assert lost(orders, filters=[TO_MARCH, SINCE_JUNE]) == ["3월까지", "6월 이후"]
    assert lost(orders, filters=[{"all_of": [TO_MARCH, SINCE_JUNE]}]) == ["3월까지", "6월 이후"]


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
    named = _spec([], _count("월별 가입자")).measures
    each = in_time.model_copy(update={"stated": listed, "measures": [*in_time.measures, *named]})
    assert not unheld(SNAPSHOT, "월별 가입자", each)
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
    # The year of every row and a month of a figure's own are one period.
    third, year = _on("joined_month", "=", "3"), _on("joined_year", "=", "2026")
    for asked, held in (("2026년 3월", True), ("2025년 3월", False), ("2026년 5월", False)):
        spec = _spec([asked], _count("가입자", third), filters=[year])
        assert bool(unheld(_kept_otherwise(), f"{asked} 가입자 수는?", spec)) != held, asked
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
        _spec(["5월"], AVERAGE, over={"measures": [figure], "dimensions": [], "period": period}),
        # One of several questions, read apart.
        _spec(["5월"], figure, parts=["5월 가입자 수", "6월 가입자 수"]),
    )
    for spec in of_all:
        assert not unheld(SNAPSHOT, asked, spec) and not said(SNAPSHOT, spec)
    assert unheld(SNAPSHOT, asked, _spec(["5월"], figure)) == Unheld(("5월",), ())
    # One said relative to now has no words of the question to check: its days are read here.
    last = _spec(["5월"], figure, period_relative={"relative": "last_month"})
    for month, lost in ((6, ()), (7, ("5월",))):
        with asked_on(date(2026, month, 10)):
            assert unheld(SNAPSHOT, asked, last).periods == lost and not said(SNAPSHOT, last)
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
    # A day alone is said by itself, and a date nothing bounds is not said.
    others = (_on("signup_on", "!=", "2026-03-09"), _on("signup_on", "not in", ["2026-03-10"]))
    assert not said(SNAPSHOT, _spec(["3월"], _count("가입자", *others)))
    assert [n.text for n in said(SNAPSHOT, _spec(["3월"], _count("가입자", one, *others)))] == [
        "가입자: signup_on이(가) 2026-03-01인 행으로 계산했습니다."
    ]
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
