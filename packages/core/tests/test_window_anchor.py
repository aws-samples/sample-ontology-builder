"""A window anchored on its own column with nothing picked compares each row's date with
itself: a window before it holds no row, one around it every row ("before" 0 in every
group, "after" the whole period). Refused, coded,
with words the reading sent back can act on; so is a window of no days. The days around
one date are a measure's conditions on its date (filters, between)."""

import sys
from datetime import date
from pathlib import Path

import pytest

from core.query.plan import PlanRefusal, compile_plan
from core.query.spec import (
    ColumnRef,
    Condition,
    Derived,
    Dimension,
    Measure,
    Period,
    QuerySpec,
    Window,
)

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _plain, _ran, column, compiled, join, loaded, run, snapshot, table

T = date(2026, 9, 27)
JOINED = table(
    "w.joined",
    [
        column("join_dt", "date", "time"),
        column("guid", "string", "identifier"),
        column("country_cd", "string", "code"),
    ],
)
PLAYERS = table(
    "w.players",
    [column("guid", "string", "identifier")],
    role="dimension",
    key_columns=["guid"],
    key_verified=True,
)

KNOWN = snapshot([JOINED, PLAYERS], [join("w.joined", "w.players", ("guid", "guid"))])
ROWS = {
    "w.joined": [
        (date(2026, 5, 21), "u1", "KR"),
        (date(2026, 5, 23), "u2", "KR"),
        (date(2026, 5, 24), "u3", "KR"),
        (date(2026, 5, 25), "u4", "JP"),
        (date(2026, 5, 26), "u5", "KR"),
    ],
    "w.players": [("u1",), ("u2",), ("u3",), ("u4",), ("u5",)],
}
DAY = ColumnRef(table="w.joined", column="join_dt")
SIX_DAYS = Period(start=date(2026, 5, 21), end=date(2026, 5, 26))
BY_COUNTRY = [Dimension(table="w.joined", column="country_cd", label="국가")]


def new_users(label: str, **fields) -> Measure:
    return Measure(
        table="w.joined", aggregation="count_distinct", column="guid", label=label, **fields
    )


def around_itself(start: int, end: int, label: str) -> Measure:
    return new_users(label, window=Window(column=DAY, anchor=DAY, start_days=start, end_days=end))


# The live spec's shape: before and after, each a window on its own date, their difference.
SELF = QuerySpec(
    answerable=True,
    measures=[
        around_itself(-3, 0, "전 3일"),
        around_itself(0, 3, "후 3일"),
        Measure(label="차이", derive=Derived(op="difference", of=1, other=0)),
    ],
    dimensions=BY_COUNTRY,
    period=SIX_DAYS,
)


def test_a_window_anchored_on_its_own_column_with_nothing_picked_is_refused_by_both():
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(KNOWN, SELF, today_is=T)
    assert refused.value.code == "window.anchor_self"
    with pytest.raises(PlanRefusal) as said:
        compiled(KNOWN, SELF)
    # Words the reading sent back can act on: the days as a measure's conditions.
    assert "filters" in str(said.value) and "between" in str(said.value)
    assert "filters" in refused.value.text and "between" in refused.value.text


def test_a_window_of_no_days_is_refused_by_both():
    spec = QuerySpec(
        answerable=True,
        measures=[
            new_users(
                "x",
                window=Window(
                    column=DAY,
                    anchor=ColumnRef(table="w.joined", column="join_dt"),
                    anchor_pick="latest",
                    per="w.players",
                    start_days=2,
                    end_days=2,
                ),
            )
        ],
    )
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(KNOWN, spec, today_is=T)
    assert refused.value.code == "window.empty"
    with pytest.raises(PlanRefusal):
        compiled(KNOWN, spec)


def test_the_days_around_one_date_are_a_measure_s_conditions_and_answer_on_both():
    """What the question meant: before is the 21st to the 23rd, after the 24th to the 26th."""
    spec = QuerySpec(
        answerable=True,
        measures=[
            new_users(
                "전 3일",
                filters=[
                    Condition(
                        table="w.joined",
                        column="join_dt",
                        op="between",
                        value=["2026-05-21", "2026-05-23"],
                    )
                ],
            ),
            new_users(
                "후 3일",
                filters=[
                    Condition(
                        table="w.joined",
                        column="join_dt",
                        op="between",
                        value=["2026-05-24", "2026-05-26"],
                    )
                ],
            ),
        ],
        dimensions=BY_COUNTRY,
        period=SIX_DAYS,
    )
    planned = compile_plan(KNOWN, spec, today_is=T)
    got = sorted(tuple(_plain(v) for v in r) for r in _ran(loaded(KNOWN, ROWS), planned.sql))
    assert got == sorted(run(KNOWN, spec, ROWS)) == [("JP", 0, 1), ("KR", 2, 2)]


def test_a_window_anchored_on_its_own_column_with_a_pick_is_a_question():
    """Each player's rows within 3 days before their latest: the pick makes the anchor a
    day of the subject, not of the row."""
    picked = Window(
        column=DAY, anchor=DAY, anchor_pick="latest", per="w.players", start_days=-3, end_days=1
    )
    spec = QuerySpec(answerable=True, measures=[new_users("최근", window=picked)], period=SIX_DAYS)
    assert compile_plan(KNOWN, spec, today_is=T).sql
    assert compiled(KNOWN, spec).sql


def test_the_reading_sent_back_after_the_refusal_is_told_how_to_write_the_days():
    """The live path: the first reading's spec is refused; the model is asked again with
    the refusal's words, and its second reading (the days as conditions) is answered."""
    from test_query import FakeModel, ask, result_rows

    from core.query.spec import QuerySpec as Spec

    ASKED = "2026년 7월 21일~26일"

    first = SELF.model_copy(
        update={
            "measures": [
                Measure(
                    table="dw.sales",
                    aggregation="count_distinct",
                    column="guid",
                    label=label,
                    window=Window(
                        column=ColumnRef(table="dw.sales", column="base_dt"),
                        anchor=ColumnRef(table="dw.sales", column="base_dt"),
                        start_days=start,
                        end_days=end,
                    ),
                )
                for label, start, end in (("전", -3, 0), ("후", 0, 3))
            ],
            "dimensions": [Dimension(table="dw.sales", column="country_cd", label="국가")],
            "period": Period(start=date(2026, 7, 21), end=date(2026, 7, 26), quote=ASKED),
        }
    )
    second = Spec(
        answerable=True,
        measures=[
            Measure(
                table="dw.sales",
                aggregation="count_distinct",
                column="guid",
                label="전",
                filters=[
                    Condition(
                        table="dw.sales",
                        column="base_dt",
                        op="between",
                        value=["2026-07-21", "2026-07-23"],
                    )
                ],
            )
        ],
        dimensions=[Dimension(table="dw.sales", column="country_cd", label="국가")],
        period=Period(start=date(2026, 7, 21), end=date(2026, 7, 26), quote=ASKED),
    )
    answers = [first.model_dump(mode="json"), second.model_dump(mode="json")]

    class Twice(FakeModel):
        def converse(self, **request):
            self.spec = answers.pop(0)
            return super().converse(**request)

    model = Twice(answers[0])
    result = ask(model, lambda *_: result_rows(), question=f"{ASKED} 국가별 전후 이용자")
    assert result.status == "answered"
    assert "answer.retried_compile" in [n.code for n in result.notes]
    asked_again = str(model.calls[1]["messages"])
    assert "between" in asked_again and "filters" in asked_again


def test_the_plan_holds_no_window_of_a_row_against_itself():
    """The invariant beside the refusal: a plan node of such a window cannot be made,
    whatever resolve lets through (bug.node)."""
    from dataclasses import replace

    from core.query.plan.errors import PlanBug
    from core.query.plan.nodes import InWindow, walk

    picked = Window(
        column=DAY, anchor=DAY, anchor_pick="latest", per="w.players", start_days=-3, end_days=1
    )
    spec = QuerySpec(answerable=True, measures=[new_users("최근", window=picked)], period=SIX_DAYS)
    plan = compile_plan(KNOWN, spec, today_is=T).plan
    node = next(n for n in walk(plan) if isinstance(n, InWindow))
    with pytest.raises(PlanBug, match="row's own date"):
        replace(node, anchor=replace(node.anchor, picked=None, column=node.column))
    with pytest.raises(PlanBug, match="some days"):
        replace(node, end_days=node.start_days)


@pytest.mark.parametrize("named", ["column", "anchor"])
def test_the_same_date_by_the_name_of_the_one_relationship_to_it_is_refused_too(named):
    """Reached by a relationship that one of the two names and the other does not: one join,
    one date, whatever it is called."""
    players = PLAYERS.model_copy(
        update={"columns": [*PLAYERS.columns, column("joined_on", "date", "time")]}
    )
    known = snapshot([JOINED, players], KNOWN.joins)
    day = ColumnRef(table="w.players", column="joined_on")
    by_name = day.model_copy(update={"via": [KNOWN.joins[0].id]})
    ends = {"column": day, "anchor": day} | {named: by_name}
    spec = QuerySpec(
        answerable=True,
        measures=[new_users("x", window=Window(**ends, start_days=0, end_days=3))],
    )
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(known, spec, today_is=T)
    assert refused.value.code == "window.anchor_self"


def reached(*joins, **ends):
    """A window over the days of the players each row reaches by `joins`."""
    players = PLAYERS.model_copy(
        update={
            "columns": [
                *PLAYERS.columns,
                column("joined_on", "date", "time"),
                column("left_on", "date", "time"),
            ]
        }
    )
    known = snapshot([JOINED, players], [*KNOWN.joins, *joins])
    window = Window(**{"start_days": 0, "end_days": 3, **ends})
    return known, QuerySpec(answerable=True, measures=[new_users("x", window=window)])


JOINED_ON = ColumnRef(table="w.players", column="joined_on")
NAMED = JOINED_ON.model_copy(update={"via": [KNOWN.joins[0].id]})


def test_another_date_or_a_picked_one_by_that_name_is_a_window():
    """The name of the relationship makes no date another's: only the row's own, nothing
    picked, is compared with itself."""
    left = ColumnRef(table="w.players", column="left_on")
    known, spec = reached(column=NAMED, anchor=left)
    assert compile_plan(known, spec, today_is=T).sql
    known, spec = reached(column=NAMED, anchor=JOINED_ON, anchor_pick="latest", per="w.players")
    assert compile_plan(known, spec, today_is=T).sql


def test_a_date_two_relationships_reach_is_not_said_to_be_its_own():
    """Which of the two the one not named is by is not known: that is what is asked."""
    known, spec = reached(
        join("w.joined", "w.players", ("country_cd", "guid")), column=NAMED, anchor=JOINED_ON
    )
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(known, spec, today_is=T)
    assert refused.value.code == "path.ambiguous"
