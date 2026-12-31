"""A period the question states beside the one every figure is counted in ("received in March and
finished in May"). A spec has one period, so the other is a condition's, or a figure's moved to it
(Measure.period_shift), and is looked for there: such a question, written right, was told that it
states no such day, and refused (the review of 2026-12-27; query/period_coverage.py)."""

import re
import sys
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from core.query.answer import _DAYS_KEPT, _RELATIVE_DAYS, Answer, answer
from core.query.counted_days import asked_on
from core.query.period_coverage import Unheld, unheld
from core.query.previous_answer import PreviousAnswer, following
from core.query.relative_days import days_not_stated
from core.query.service_choice import asked_by_person
from core.query.spec import QuerySpec
from core.query.spec_edit import UNMOVED

sys.path.append(str(Path(__file__).parent))
from test_query import told
from test_query_semantics import column, join, on_duck, snapshot, table

REQUESTS, REMARKS = "desk.requests", "desk.remarks"
DESK = snapshot(
    [
        table(
            REQUESTS,
            [
                column("request_id", "string", "identifier"),
                column("team", "string", "code", values=["a", "b"]),
                column("received_on", "date", "time"),
                column("finished_on", "date", "time"),
            ],
            key_columns=["request_id"],
            key_verified=True,
        ),
        table(
            REMARKS,
            [
                column("remark_id", "string", "identifier"),
                column("request_id", "string", "identifier"),
                column("written_on", "date", "time"),
            ],
        ),
    ],
    [join(REMARKS, REQUESTS, ("request_id", "request_id"))],
)
# Received in March 2026: r1, r2, r3; finished in May: r1, r2, r4. Of those received in March, two
# were finished in May (one of each team), and r1 has a remark of May.
ROWS: dict[str, list[tuple]] = {
    REQUESTS: [
        ("r1", "a", date(2026, 3, 2), date(2026, 5, 4)),
        ("r2", "b", date(2026, 3, 15), date(2026, 5, 20)),
        ("r3", "a", date(2026, 3, 20), date(2026, 4, 10)),
        ("r4", "b", date(2026, 4, 5), date(2026, 5, 6)),
        ("r5", "a", date(2026, 2, 11), date(2026, 3, 1)),
        ("r6", "b", date(2025, 3, 9), date(2025, 5, 10)),
    ],
    REMARKS: [
        ("n1", "r1", date(2026, 5, 1)),
        ("n2", "r3", date(2026, 4, 2)),
        ("n3", "r5", date(2026, 5, 9)),
    ],
}
MARCH, APRIL, MAY = (
    (f"2026-{month}-01", f"2026-{month}-{last}")
    for month, last in (("03", 31), ("04", 30), ("05", 31))
)
IN_THREE = ["ko", "en", "ja"]
# Each asked in three languages, with its words for March and for May.
BOTH = [
    ("2026년 3월에 접수해 2026년 5월에 완료한 요청은 몇 건이야?", "2026년 3월", "2026년 5월"),
    (
        "How many requests received in March 2026 were finished in May 2026?",
        "March 2026",
        "May 2026",
    ),
    ("2026年3月に受け付けて2026年5月に完了した依頼は何件?", "2026年3月", "2026年5月"),
]


def _month_alone(words: str) -> str:
    """A month as it is said without its year: "3월" of "2026년 3월"."""
    return re.sub(r"\s*2026[년年]?\s*", "", words)


def _on(name: str, op: str, value: Any, of: str = REQUESTS) -> dict:
    return {"table": of, "column": name, "op": op, "value": value}


def _in(name: str, days: tuple[str, str], of: str = REQUESTS) -> dict:
    return _on(name, "between", list(days), of)


def _period(days: tuple[str, str], quote: str | None, on: str = "received_on") -> dict:
    return {
        "start": days[0],
        "end": days[1],
        "quote": quote,
        "column": {"table": REQUESTS, "column": on},
    }


def _from_now(relative: str, on: str = "received_on", **more: Any) -> dict:
    """A period said relative to the day asked, or without its year: code finds its days."""
    column = {"table": REQUESTS, "column": on}
    return {"period_relative": {"relative": relative, "column": column} | more}


def _count(label: str = "requests", **more: Any) -> dict:
    return {"aggregation": "count", "table": REQUESTS, "label": label} | more


def _spec(period: dict | None, *listed: str, **more: Any) -> dict:
    return {
        "answerable": True,
        "measures": [_count()],
        "period": period,
        "stated": [{"kind": "period", "quote": words} for words in listed],
    } | more


def _asked(
    question: str, *specs: dict, before: PreviousAnswer | None = None
) -> tuple[Answer, list[str]]:
    """The answer to `question` by a writer that writes each spec in turn (the last again after),
    and what it was told before each reading."""
    calls: list[dict] = []

    class Turns:
        def converse(self, **request):
            calls.append(request)
            written = specs[min(len(calls), len(specs)) - 1]
            return {
                "output": {"message": {"content": [{"toolUse": {"input": written}}]}},
                "usage": {"inputTokens": 10, "outputTokens": 5},
            }

    with following(before):
        found = answer(
            question,
            DESK,
            client=Turns(),
            model_id="m",
            run_sql=on_duck(DESK, ROWS),
            today=date(2026, 12, 6),
        )
    return found, [told(call) for call in calls]


def _refused(found: Answer) -> list[str]:
    return [f.kind for f in found.fallthrough]


@pytest.mark.parametrize(("question", "march", "may"), BOTH, ids=IN_THREE)
def test_two_periods_are_held_by_the_period_and_a_condition(question, march, may):
    """Whichever of the two is the period."""
    for period, condition in (
        (_period(MARCH, march), _in("finished_on", MAY)),
        (_period(MAY, may, "finished_on"), _in("received_on", MARCH)),
    ):
        found, given = _asked(question, _spec(period, march, may, filters=[condition]))
        assert (found.rows, len(given)) == ([["2"]], 1), found.message


@pytest.mark.parametrize(("question", "march", "may"), BOTH, ids=IN_THREE)
def test_a_second_period_no_date_is_of_is_asked_for_once_then_not_answered(question, march, may):
    """Left out, or of another month."""
    of_march = _period(MARCH, march)
    left_out = _spec(of_march, march, may)
    of_april = _spec(of_march, march, may, filters=[_in("finished_on", APRIL)])
    for wrong in (left_out, of_april):
        found, given = _asked(question, wrong)
        assert (found.rows, len(given)) == ([], 2)
        assert _refused(found) == ["period.unheld"]
        # Told of that one, and that the period written is another: not that it is no day stated.
        assert f"'{may}'" in given[1] and f"'{march}'" not in given[1]
        assert "period에는 다른 기간이 적혀 있습니다" in given[1]
        assert _RELATIVE_DAYS not in given[1] and _DAYS_KEPT not in given[1]
        found, given = _asked(
            question, wrong, _spec(of_march, march, may, filters=[_in("finished_on", MAY)])
        )
        assert (found.rows, len(given)) == ([["2"]], 2)
    # A spec with no period of its own is not told that it has another.
    given = _asked(question, _spec(None, march, may, filters=[_in("received_on", MARCH)]))[1]
    assert f"'{may}'" in given[1] and "period에는 다른 기간이" not in given[1]


@pytest.mark.parametrize(
    ("question", "march", "april"),
    [
        ("2026년 3월과 2026년 4월에 접수한 요청은 각각 몇 건이야?", "2026년 3월", "2026년 4월"),
        (
            "How many requests came in March 2026, and how many in April 2026?",
            "March 2026",
            "April 2026",
        ),
        ("2026年3月と2026年4月に受け付けた依頼はそれぞれ何件?", "2026年3月", "2026年4月"),
    ],
    ids=IN_THREE,
)
def test_a_period_of_another_figure_is_asked_to_be_its_own(question, march, april):
    """One period written of both: each figure is to be of its own, and none of them all."""
    each = [
        _count(march, filters=[_in("received_on", MARCH)]),
        _count(april, filters=[_in("received_on", APRIL)]),
    ]
    of_one = _spec(_period(MARCH, march), march, april)
    found, given = _asked(question, of_one, _spec(None, march, april, measures=each))
    assert (found.rows, len(given)) == ([["3", "1"]], 2), found.message
    assert f"'{april}'" in given[1] and "측정마다 제 filters에" in given[1]


@pytest.mark.parametrize(
    ("question", "march", "may"),
    [
        ("2026년 3월에 접수해 5월까지 완료한 요청은 몇 건이야?", "2026년 3월", "5월까지"),
        (
            "How many requests received in March 2026 were finished by May?",
            "March 2026",
            "by May",
        ),
        ("2026年3月に受け付けて5月までに完了した依頼は何件?", "2026年3月", "5月まで"),
    ],
    ids=IN_THREE,
)
def test_an_end_by_itself_beside_a_period_is_asked_of_once_as_any_is(question, march, may):
    def until(op: str, day: str) -> dict:
        return _spec(_period(MARCH, march), march, may, filters=[_on("finished_on", op, day)])

    found, given = _asked(question, until("<=", "2026-05-31"))
    assert (found.rows, len(given)) == ([["3"]], 1)
    found, given = _asked(question, until("<", "2026-06-01"))
    assert (found.rows, len(given)) == ([["3"]], 2)
    # The end of another month is not of it.
    found, given = _asked(question, until("<=", "2026-07-31"))
    assert (found.rows, _refused(found)) == ([], ["period.unheld"])


MOVED = [
    (
        "2026년 4월 접수는 몇 건이고 {}에는 몇 건이었어?",
        "2026년 4월",
        ("2026년 3월", "전월"),
        ("2025년 4월", "작년 같은 달"),
        "2026년 2월",
    ),
    (
        "How many requests came in April 2026, and in {}?",
        "April 2026",
        ("March 2026", "the month before"),
        ("April 2025", "the same month last year"),
        "February 2026",
    ),
    (
        "2026年4月の受付は何件で、{}は何件?",
        "2026年4月",
        ("2026年3月", "前月"),
        ("2025年4月", "前年同月"),
        "2026年2月",
    ),
]


@pytest.mark.parametrize(("asked", "april", "before", "year", "other"), MOVED, ids=IN_THREE)
def test_the_period_a_figure_is_moved_to_is_held_by_it(asked, april, before, year, other):
    """Against the month before, or the year: said by its number or by a word of none, which was
    told to be code's to find ("last week")."""

    def written(words: str, *shifts: str) -> dict:
        counted = [_count(), *(_count(f"before {i}", period_shift=s) for i, s in enumerate(shifts))]
        return _spec(_period(APRIL, april), april, words, measures=counted)

    for words_of, shift, count in ((before, "previous", "3"), (year, "year_ago", "0")):
        for words in words_of:
            found, given = _asked(asked.format(words), written(words, shift))
            assert (found.rows, len(given)) == ([["1", count]], 1), (words, found.message)
    # Another month than the one it is moved to is held by nothing.
    found, given = _asked(asked.format(other), written(other, "previous"))
    assert (found.rows, len(given), _refused(found)) == ([], 2, ["period.unheld"])
    # Of an inner question too, whose period is its own.
    inner = {"dimensions": [], "period": _period(APRIL, april)}
    for words, shifts in ((before[0], ["previous"]), (other, [])):
        within = inner | {"measures": written(words, *shifts, "year_ago")["measures"]}
        spec = _spec(None, april, words, over=within)
        assert unheld(DESK, asked.format(words), QuerySpec.model_validate(spec)).periods == (
            () if shifts else (other,)
        )
    # A word of no number is one of those moved to: with no figure moved, or one for two of them,
    # it is code's to find. Listed twice it is one.
    found, given = _asked(asked.format(before[1]), written(before[1]))
    assert _refused(found) == ["period.unstated"] and _RELATIVE_DAYS in given[1]
    twice = written(before[1], "previous")
    twice["stated"].append(twice["stated"][-1])
    assert _asked(asked.format(before[1]), twice)[0].rows == [["1", "3"]]
    two = f"{asked.format(before[1])} {year[1]}?"
    both = written(before[1], "previous")
    both["stated"].append({"kind": "period", "quote": year[1]})
    assert _refused(_asked(two, both)[0]) == ["period.unstated"]
    moved = written(before[1], "previous", "year_ago") | {"stated": both["stated"]}
    assert _asked(two, moved)[0].rows == [["1", "3", "0"]]


@pytest.mark.parametrize(
    ("question", "half", "june"),
    [
        ("2026년 상반기에 접수해 2026년 6월에 완료한 요청은?", "2026년 상반기", "2026년 6월"),
        (
            "How many requests of the first half of 2026 were finished in June 2026?",
            "the first half of 2026",
            "June 2026",
        ),
        ("2026年上半期に受け付けて2026年6月に完了した依頼は?", "2026年上半期", "2026年6月"),
    ],
    ids=IN_THREE,
)
def test_the_days_of_the_period_itself_are_none_of_the_other_s(question, half, june):
    """The half year ends with June, and holds no June of the day a request was finished: neither
    of the question, nor of one within it."""
    of_half = _period(("2026-01-01", "2026-06-30"), half)
    within = {"measures": [_count()], "dimensions": [], "period": of_half}
    for spec in (_spec(of_half, half, june), _spec(None, half, june, over=within)):
        assert unheld(DESK, question, QuerySpec.model_validate(spec)).periods == (june,)


FOLLOWED = [
    ("2026년 3월에 접수한 요청은?", "2026년 3월", "그중 5월에 완료된 것은?", "5월", "팀별로는?"),
    (
        "How many requests came in March 2026?",
        "March 2026",
        "How many of them were finished in May?",
        "May",
        "By team?",
    ),
    (
        "2026年3月に受け付けた依頼は何件?",
        "2026年3月",
        "そのうち5月に完了したのは?",
        "5月",
        "チーム別では?",
    ),
]


def _before(question: str, spec: dict) -> PreviousAnswer:
    return PreviousAnswer(
        question=question, engine="queryspec", sql="SELECT 1", spec=QuerySpec.model_validate(spec)
    )


def _edit(part: str, now: str) -> dict:
    return {"edits_previous": True, "changed": [{"part": part, "previous": "", "now": now}]}


@pytest.mark.parametrize(("first", "march", "asked", "may", "by_team"), FOLLOWED, ids=IN_THREE)
def test_a_condition_of_another_period_is_put_on_the_answer_before(
    first, march, asked, may, by_team
):
    """And kept by the question after it, which was answered of the one before both."""
    of_march = _before(first, _spec(_period(MARCH, march), march))
    in_may = {"filters": [_in("finished_on", MAY)]}
    for quote in (march, None):
        spec = _spec(_period(MARCH, quote), may, **in_may)
        found, given = _asked(asked, spec | _edit("filters", may), before=of_march)
        assert (found.rows, len(given)) == ([["2"]], 1), found.message
    team = {"dimensions": [{"table": REQUESTS, "column": "team", "label": "team"}]}
    split = _spec(_period(MARCH, march), **in_may, **team) | _edit("dimensions", "team")
    found, given = _asked(by_team, split, before=_before(asked, spec))
    assert (sorted(found.rows), len(given)) == ([["a", "1"], ["b", "1"]], 1)


@pytest.mark.parametrize(("first", "march", "asked", "may", "by_team"), FOLLOWED, ids=IN_THREE)
def test_the_days_before_kept_for_another_period_are_told_of_it_alone(
    first, march, asked, may, by_team
):
    """Asked of May and written of March again, with May among what its writer says it changed: it
    is told of the May that nothing holds, not of a period left as it was too."""
    of_march = _before(first, _spec(_period(MARCH, march), march))
    kept = _spec(_period(MARCH, march), may) | _edit("period", may)
    found, given = _asked(asked, kept, before=of_march)
    assert (found.rows, len(given), _refused(found)) == ([], 2, ["period.unheld"])
    assert f"'{may}'" in given[1] and UNMOVED not in given[1]
    # They may be the days its words are for all the same.
    assert _DAYS_KEPT in given[1]


@pytest.mark.parametrize(
    ("asked", "march", "again", "words"),
    [
        (
            "2026년 3월부터 5월까지 접수는?",
            "2026년 3월부터 5월까지",
            "같은 3개월을 팀별로?",
            "같은 3개월",
        ),
        (
            "How many requests came in from March to May 2026?",
            "from March to May 2026",
            "Those 3 months by team?",
            "Those 3 months",
        ),
        ("2026年3月から5月の受付は?", "2026年3月から5月", "同じ3か月をチーム別に?", "同じ3か月"),
    ],
    ids=IN_THREE,
)
def test_words_that_number_the_days_before_are_kept_as_theirs(asked, march, again, words):
    """ "Those 3 months" is no other period: its writer is told to keep the days and quote it."""
    days = (MARCH[0], MAY[1])
    before = _before(asked, _spec(_period(days, march), march))
    team = {"dimensions": [{"table": REQUESTS, "column": "team", "label": "team"}]}

    def reading(quote: str) -> dict:
        return _spec(_period(days, quote), words, **team) | _edit("dimensions", "team")

    found, given = _asked(again, reading(march), reading(words), before=before)
    assert (sorted(found.rows), len(given)) == ([["a", "2"], ["b", "2"]], 2), found.message
    assert _DAYS_KEPT in given[1]


@pytest.mark.parametrize(("question", "march", "may"), BOTH, ids=IN_THREE)
def test_the_days_of_the_period_itself_are_said_first(question, march, may):
    """Days quoted by no word of the question are the writer's own, whatever is said beside them:
    told so, and of nothing beside them."""
    in_may = [_in("finished_on", MAY)]
    for own in (None, _month_alone(march)):
        spec = _spec(_period(MARCH, own), march, may)
        assert days_not_stated(question, QuerySpec.model_validate(spec))
        assert unheld(DESK, question, QuerySpec.model_validate(spec)) == Unheld()
        found, given = _asked(
            question, spec, _spec(_period(MARCH, march), march, may, filters=in_may)
        )
        assert (found.rows, len(given)) == ([["2"]], 2)
        assert _RELATIVE_DAYS in given[1] and "period에는 다른 기간이" not in given[1]


@pytest.mark.parametrize(("question", "march", "may"), BOTH, ids=IN_THREE)
def test_a_second_period_is_looked_for_wherever_a_condition_keeps_its_days(question, march, may):
    """Of the rows a question averages over groups, of what a thing has in another table, and of
    one figure alone."""
    in_may, of_march = [_in("finished_on", MAY)], _period(MARCH, march)
    average = {"aggregation": "avg", "table": "over", "column": "m0", "label": "average"}
    by_team = [{"table": REQUESTS, "column": "team", "label": "team"}]
    within = {"measures": [_count()], "dimensions": by_team, "period": of_march}
    remarked = [{"table": REMARKS, "filters": [_in("written_on", MAY, REMARKS)], "within": "ever"}]
    one = [_count(), _count("finished", filters=in_may)]
    for with_may, without, rows in (
        (
            _spec(None, march, may, measures=[average], over=within | {"filters": in_may}),
            _spec(None, march, may, measures=[average], over=within),
            [["1.0"]],
        ),
        (_spec(of_march, march, may, rows_in=remarked), _spec(of_march, march, may), [["1"]]),
        (_spec(of_march, march, may, measures=one), _spec(of_march, march, may), [["3", "2"]]),
    ):
        assert unheld(DESK, question, QuerySpec.model_validate(without)).periods == (may,)
        found, given = _asked(question, with_may)
        assert (found.rows, len(given)) == (rows, 1), found.message


@pytest.mark.parametrize(("question", "march", "may"), BOTH, ids=IN_THREE)
def test_a_period_only_the_agent_s_words_state_is_not_looked_for(question, march, may):
    """An agent's calculation is held to what the person said, as its own days are."""
    alone = QuerySpec.model_validate(_spec(_period(MARCH, march), march, may))
    of_march = _spec(None, march, may) | _from_now("named", month=3)
    no_year = QuerySpec.model_validate(of_march)
    assert unheld(DESK, question, alone) == Unheld(periods=(may,), beside="period")
    assert unheld(DESK, question, no_year) == Unheld(periods=(may,), beside="period_relative")
    for spec in (alone, no_year):
        with asked_by_person(question.replace(may, "")):
            assert unheld(DESK, question, spec) == Unheld()
        with asked_by_person(f"{question} "):
            assert unheld(DESK, question, spec).periods == (may,)
        # Nor where a question is one of several.
        assert unheld(DESK, question, spec.model_copy(update={"parts": ["a", "b"]})) == Unheld()


@pytest.mark.parametrize(("question", "march", "may"), BOTH, ids=IN_THREE)
def test_the_days_are_said_where_the_agent_or_the_person_says_them(question, march, may):
    """The year of a month may be the agent's to add, or the person's that the agent left out: what
    is said beside the period is looked for in either."""
    spec = QuerySpec.model_validate(_spec(_period(MARCH, march), march, may))
    no_year = question.replace(march, _month_alone(march))
    for asked, person in ((question, no_year), (no_year, question)):
        with asked_by_person(person):
            assert not days_not_stated(asked, spec)
            assert unheld(DESK, asked, spec).periods == (may,)
    with asked_by_person(f"{no_year} "):
        assert days_not_stated(no_year, spec)
        assert unheld(DESK, no_year, spec) == Unheld()


# "Received in March and finished in May", the year of neither said.
NO_YEAR = [tuple(map(_month_alone, asked)) for asked in ((q, m, y) for q, m, y in BOTH)]


@pytest.mark.parametrize(("question", "march", "may"), NO_YEAR, ids=IN_THREE)
def test_a_period_said_without_its_year_leaves_the_other_to_a_condition(question, march, may):
    """Its days are code's to find, and nothing looked for the other: with May left out, or
    written of April, March's requests were counted and nothing was said."""
    assert "2026" not in question
    for own, condition in (
        (_from_now("named", month=3), _in("finished_on", MAY)),
        (_from_now("named", on="finished_on", month=5), _in("received_on", MARCH)),
    ):
        right = _spec(None, march, may, filters=[condition]) | own
        found, given = _asked(question, right)
        assert (found.rows, len(given)) == ([["2"]], 1), found.message
        for filters in ([], [_in("finished_on", APRIL)]):
            wrong = _spec(None, march, may, filters=filters) | own
            found, given = _asked(question, wrong)
            assert (found.rows, len(given), _refused(found)) == ([], 2, ["period.unheld"])
            found, given = _asked(question, wrong, right)
            assert (found.rows, len(given)) == ([["2"]], 2)


@pytest.mark.parametrize(("question", "march", "may"), NO_YEAR, ids=IN_THREE)
def test_the_other_is_asked_for_with_the_days_code_found(question, march, may):
    """Its year is the writer's to say in a condition: told what the first is, and where that one
    is written."""
    given = _asked(question, _spec(None, march, may) | _from_now("named", month=3))[1]
    assert f"'{may}'" in given[1] and f"'{march}'" not in given[1]
    assert "period_relative에는 다른 기간이 적혀 있습니다" in given[1]
    assert "period_relative의 날은 2026-03-01~2026-03-31입니다" in given[1]
    # A period of stated days has its year in it.
    days = _spec(_period(MARCH, "2026년 3월"), "2026년 3월", "5월")
    given = _asked("2026년 3월에 접수해 5월에 완료한 요청은?", days)[1]
    assert "period에는 다른 기간이" in given[1] and "의 날은" not in given[1]


@pytest.mark.parametrize(("question", "march", "may"), NO_YEAR, ids=IN_THREE)
def test_the_other_is_looked_for_whichever_year_the_first_is_of(question, march, may):
    """Of a year the person is to say (the data holds several, and not this one), the other is
    asked for before the year is; and no days are told that no one knows."""
    years = {"earliest_date": "2021-01-01", "newest_date": "2023-12-31"}
    dated = [t.model_copy(update=years) for t in DESK.tables]
    held = DESK.model_copy(update={"tables": dated})
    with asked_on(date(2026, 12, 6)):
        for relative, own in (
            (_from_now("named", month=3), march),
            (
                _from_now("named_range", month=4, day=1, to_month=6, to_day=30),
                {"3월": "2분기", "March": "Q2", "3月": "第2四半期"}[march],
            ),
        ):
            spec = QuerySpec.model_validate(_spec(None, own, may) | relative)
            lost = unheld(held, question.replace(march, own), spec)
            assert lost == Unheld(periods=(may,), beside="period_relative")


@pytest.mark.parametrize(
    ("own", "more", "words"),
    [
        ("last_n_months", {"n": 3, "length": 0}, ("3개월", "3 months", "3か月")),
        ("last_n_days", {"n": 14, "length": 0}, ("2주", "2 weeks", "2週間")),
        ("last_n_days", {"n": 14}, ("2주", "2 weeks", "2週間")),
        ("last_n_months", {"n": 12}, ("1년", "1 year", "1年")),
        ("last_n_months", {"n": 6, "length": 0}, ("2개 분기", "2 quarters", "2四半期")),
        (
            "named_range",
            {"month": 3, "day": 1, "to_month": 3, "to_day": 15},
            ("3월 1일~15일", "March 1 to 15", "3月1日から15日"),
        ),
        ("named", {"month": 3, "day": 7}, ("3월 7일", "March 7", "3月7日")),
        (
            "month_last_week",
            {"month": 9},
            ("9월 마지막 주", "the last week of September", "9月最終週"),
        ),
        ("today", {}, ("오늘(2026-12-06)", "today (2026-12-06)", "今日(2026-12-06)")),
        ("this_year", {}, ("올해(2026년)", "this year (2026)", "今年(2026年)")),
        ("last_month", {}, ("지난달(11월)", "last month (November)", "先月(11月)")),
        ("this_month", {}, ("이번 달(12월)", "this month (December)", "今月(12月)")),
        (
            "this_week",
            {},
            (
                "이번 주(11/30~12/6)",
                "this week (November 30 to December 6)",
                "今週(11/30~12/6)",
            ),
        ),
    ],
    ids=lambda x: x if isinstance(x, str) else "",
)
def test_the_words_of_a_period_code_finds_are_no_second_one(own, more, words):
    """Said by the numbers it writes, by those of its length's words, or by its days."""
    others = ("5월", "May", "5月")
    for said, other in zip(words, others, strict=True):
        given = more | ({"length": said} if "length" in more else {})
        spec = QuerySpec.model_validate(_spec(None, said, other) | _from_now(own, **given))
        with asked_on(date(2026, 12, 6)):
            assert unheld(DESK, f"{said} / {other}", spec).periods == (other,), said


@pytest.mark.parametrize(("asked", "april", "before", "year", "other"), MOVED, ids=IN_THREE)
def test_a_figure_moved_from_a_period_said_without_its_year_holds_the_one_it_is_moved_to(
    asked, april, before, year, other
):
    """By the days code finds for that one, as from days that are stated."""
    del year
    question = _month_alone(asked.format(before[0])).replace("  ", " ")
    april, march, february = map(_month_alone, (april, before[0], other))
    counted = [_count(), _count("before", period_shift="previous")]
    own = _from_now("named", month=4)
    found, given = _asked(question, _spec(None, april, march, measures=counted) | own)
    assert (found.rows, len(given)) == ([["1", "3"]], 1), found.message
    found, given = _asked(
        question.replace(march, february), _spec(None, april, february, measures=counted) | own
    )
    assert (found.rows, len(given), _refused(found)) == ([], 2, ["period.unheld"])


def test_the_day_a_period_opens_with_is_held_by_the_figure_of_it():
    """Written as what April opened with, the last day of March is in no date it writes."""
    april, day = "April 2026", "March 31, 2026"
    asked = f"How many requests came in {april}, and on {day}?"
    for first, lost in (({"opening": True}, ()), ({}, (day,)), ({"period_shift": "previous"}, ())):
        counted = [_count(), _count("at first", **first)]
        spec = _spec(_period(APRIL, april), april, day, measures=counted)
        assert unheld(DESK, asked, QuerySpec.model_validate(spec)).periods == lost, first


@pytest.mark.parametrize("march", ["2025년 3월", "March 2025", "2025年3月"], ids=IN_THREE)
def test_a_month_of_a_year_is_not_the_one_code_finds_in_another(march):
    """Written without the year it is said with, a period is of the latest March: its writer is
    told that the one asked is another, with its days."""
    question = f"{march}: requests"
    written = _spec(None, march) | _from_now("named", month=3)
    right = _spec(_period(("2025-03-01", "2025-03-31"), march), march)
    found, given = _asked(question, written, right)
    assert (found.rows, len(given)) == ([["1"]], 2), found.message
    assert f"'{march}'" in given[1] and "2026-03-01~2026-03-31" in given[1]
    this_year = march.replace("2025", "2026")
    written = _spec(None, this_year) | _from_now("named", month=3)
    found, given = _asked(f"{this_year}: requests", written)
    assert (found.rows, len(given)) == ([["3"]], 1), found.message


@pytest.mark.parametrize(("question", "march", "may"), NO_YEAR, ids=IN_THREE)
def test_what_is_no_period_of_a_number_is_not_looked_for_beside_one_code_finds(
    question, march, may
):
    """A word of no number names days code finds; a number of another kind is no period's."""
    week = {"ko": "지난주", "en": "last week", "ja": "先週"}
    for asked in (date(2026, 12, 6), None):
        for quote in week.values():
            written = _spec(None, march, quote) | _from_now("named", month=3)
            with asked_on(asked):
                assert unheld(DESK, f"{question} {quote}", QuerySpec.model_validate(written)) == (
                    Unheld()
                )
        other = {"stated": [{"kind": "number", "quote": may}]}
        written = _spec(None, march) | other | _from_now("named", month=3)
        with asked_on(asked):
            assert unheld(DESK, question, QuerySpec.model_validate(written)) == Unheld()


@pytest.mark.parametrize(
    ("said", "other"),
    [
        ("2026년 3월 5일 기준 최근 2주", "9월"),
        ("the 2 weeks before March 5, 2026", "September"),
        ("2026年3月5日までの2週間", "9月"),
    ],
    ids=IN_THREE,
)
def test_the_day_a_period_is_counted_from_holds_no_other(said, other):
    """It is none of the days a condition keeps: nine months from the day asked is no September."""
    day = {"start": "2026-03-05", "end": "2026-03-05", "quote": None}
    own = _from_now("last_n_days", n=14, from_day=day)
    spec = QuerySpec.model_validate(_spec(None, said, other) | own)
    with asked_on(date(2026, 12, 6)):
        assert unheld(DESK, f"{said} / {other}", spec).periods == (other,)


@pytest.mark.parametrize(
    ("said", "since"),
    [
        ("2026년 1월 1일 기준 지난 30일", "2026년 1월 1일"),
        ("the 30 days before January 1, 2026", "January 1, 2026"),
        ("2026年1月1日までの30日間", "2026年1月1日"),
    ],
    ids=IN_THREE,
)
def test_days_counted_from_a_new_year_s_day_are_said_by_its_year(said, since):
    """The days it is counted over are all of the year before."""
    day = {"start": "2026-01-01", "end": "2026-01-01", "quote": since}
    own = _from_now("last_n_days", n=30, from_day=day)
    with asked_on(date(2026, 12, 6)):
        assert unheld(DESK, said, QuerySpec.model_validate(_spec(None, said) | own)) == Unheld()
