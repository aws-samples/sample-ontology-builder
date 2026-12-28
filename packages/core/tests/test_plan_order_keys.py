"""Rows in order by several things (definition table order.asked): by the first; those alike in
it by the next; those alike in every one by the breakdown's keys. A figure is highest first, a
breakdown by its values (one of ranges or labels by their places), the groups by the labels their
figures give them in the order those are written, each turned the other way as asked, no value
last. The first n by a figure are the ones of its values, those tied on it taken as the question
orders them next. Each answer is the interpreter's too (oracle/engine.differ). Synthetic data."""

import sys
from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError
from test_plan_elapsed import KNOWN as SHOPS_OF_JOBS
from test_plan_elapsed import ROWS as JOBS
from test_plan_elapsed import between, when
from test_plan_ranks import KNOWN, REP, ROWS, TEAM, T, place, spec, total
from test_plan_row_pick import NUMBER, VENUE, answered, latest_snapshot, said
from test_previous_answer import Model
from test_query_semantics import BY_MONTH, MONTHLY, PAYING, TODAY, _ran, loaded, run

from core.knowledge.model import MetricKnowledge
from core.query.intent import to_spec
from core.query.plan import PlanRefusal, answer_rows, compile_plan
from core.query.plan.nodes import Rank, walk
from core.query.plan.render import describe
from core.query.review import _shown
from core.query.spec import Dimension, DimensionOrder, Measure, OrderKey, QuerySpec, Sort
from core.query.spec_edit import _order

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import differ

BY_TOTAL = {"measure": 0}
BY_REP = {"dimension": 0}
BY_TEAM = {"dimension": 1}
UP, DOWN = {"lowest": True}, {"descending": True}


def shown(asked: QuerySpec, rows=ROWS) -> list[tuple]:
    planned = compile_plan(KNOWN, asked, today_is=T)
    got, _ = answer_rows(planned, _ran(loaded(KNOWN, rows), planned.sql))
    outcome = differ(KNOWN, asked, rows)
    assert outcome.kind == "match", outcome
    return [tuple(r) for r in got]


def reps(asked: QuerySpec, rows=ROWS) -> list[str]:
    return [r[0] for r in shown(asked, rows)]


def in_order(first: dict, *then: dict, **extra) -> QuerySpec:
    return spec(total(), dimensions=[REP, TEAM], sort={**first, "then": list(then)}, **extra)


def deals(*amounts: tuple[str, str, float | None]) -> dict:
    return {
        "crm.deals": [
            (f"d{i}", rep, team, "won", amount, date(2026, 7, 1))
            for i, (rep, team, amount) in enumerate(amounts)
        ]
    }


@pytest.mark.parametrize(
    ("asked", "expected"),
    [
        # Each team together, its highest first; the one with no total last within its own.
        (in_order(BY_TEAM, BY_TOTAL), ["R1", "R2", "R4", "R6", "R3", "R5", "R7", "R8"]),
        (in_order({**BY_TEAM, **DOWN}, BY_TOTAL), ["R3", "R5", "R7", "R8", "R1", "R2", "R4", "R6"]),
        (
            in_order(BY_TEAM, {**BY_TOTAL, **UP}),
            ["R6", "R4", "R2", "R1", "R7", "R5", "R3", "R8"],
        ),
        # The two of 70 as asked next, not by the breakdown's key.
        (in_order(BY_TOTAL, {**BY_REP, **DOWN}), ["R1", "R2", "R3", "R4", "R6", "R5", "R7", "R8"]),
        (in_order(BY_TOTAL, BY_REP), ["R1", "R2", "R3", "R4", "R5", "R6", "R7", "R8"]),
        (in_order({**BY_REP, **DOWN}), ["R8", "R7", "R6", "R5", "R4", "R3", "R2", "R1"]),
        # Named twice, its first place stands.
        (
            in_order(BY_TEAM, BY_REP, {**BY_TEAM, **DOWN}),
            ["R1", "R2", "R4", "R6", "R3", "R5", "R7", "R8"],
        ),
    ],
    ids=["group", "group_down", "group_low", "tie_down", "tie", "breakdown", "twice"],
)  # fmt: skip
def test_rows_are_in_order_by_each_thing_asked_in_turn(asked, expected):
    assert reps(asked) == expected


def test_rows_of_no_figure_are_ordered_by_what_they_are_of():
    listed = QuerySpec.model_validate(
        {"answerable": True, "measures": [], "dimensions": [REP, TEAM]}
        | {"sort": {**BY_TEAM, **DOWN, "then": [{**BY_REP, **DOWN}]}}
    )
    planned = compile_plan(KNOWN, listed, today_is=T)
    got, _ = answer_rows(planned, _ran(loaded(KNOWN, ROWS), planned.sql))
    assert [r[0] for r in got] == ["R8", "R7", "R5", "R3", "R6", "R4", "R2", "R1"]


# A and B at 90 in one team, C and D at 80 in two.
TIED = deals(("A", "t2", 90), ("B", "t1", 90), ("C", "t1", 80), ("D", "t2", 80), ("E", "t1", 10))


def test_those_tied_for_the_last_place_are_taken_as_the_question_orders_them():
    first = {"n": 3, "measure": 0}
    assert reps(in_order(BY_TOTAL, {**BY_REP, **DOWN}, top=first), TIED) == ["B", "A", "D"]
    assert reps(in_order(BY_TOTAL, {**BY_TEAM, **DOWN}, top=first), TIED) == ["A", "B", "D"]
    # Ordered by another thing first, or by the figure the other way: ties as before, by the key.
    assert reps(in_order(BY_TEAM, BY_TOTAL, top=first), TIED) == ["B", "C", "A"]
    turned = in_order({**BY_TOTAL, **UP}, {**BY_REP, **DOWN}, top=first)
    assert reps(turned, TIED) == ["C", "B", "A"]
    lowest = in_order(
        {**BY_TOTAL, **UP}, {**BY_REP, **DOWN}, top={"n": 2, "measure": 0, "lowest": True}
    )
    assert reps(lowest, TIED) == ["E", "D"]


def test_each_group_s_first_are_taken_as_the_question_orders_those_tied():
    rows = deals(("A", "t1", 90), ("B", "t1", 90), ("C", "t2", 80), ("D", "t2", 80))
    asked = in_order(BY_TOTAL, {**BY_REP, **DOWN}, top_per_group={"dimension": 1, "n": 1})
    assert reps(asked, rows) == ["B", "D"]
    rank = next(n for n in walk(compile_plan(KNOWN, asked, today_is=T).plan) if isinstance(n, Rank))
    assert describe(rank)["ties"] == ["d0 desc nulls last"]
    plain = in_order(BY_TEAM, top_per_group={"dimension": 1, "n": 1})
    assert reps(plain, rows) == ["A", "C"]
    rank = next(n for n in walk(compile_plan(KNOWN, plain, today_is=T).plan) if isinstance(n, Rank))
    assert "ties" not in describe(rank)


def test_a_figure_another_follows_is_compared_as_it_is_shown():
    rows = deals(("A", "t1", 1.4), ("B", "t1", 1.1), ("C", "t1", 1.6), ("D", "t1", 0.9))
    whole = {**total(), "decimals": 0}
    by = {"measure": 0, "then": [{**BY_REP, **DOWN}]}
    # Shown 1, 1, 2, 1: C, then the three showing 1 as asked next.
    assert shown(spec(whole, sort=by), rows) == [("C", 2.0), ("D", 1.0), ("B", 1.0), ("A", 1.0)]
    # The last thing asked is compared by its value: nothing decides after it but the key.
    assert reps(spec(whole, sort=BY_TOTAL), rows) == ["C", "A", "B", "D"]
    asked = spec(whole, dimensions=[REP, TEAM], sort={**BY_TEAM, "then": [BY_TOTAL]})
    assert reps(asked, rows) == ["C", "A", "B", "D"]
    # The first n are the ones of the values, whatever they show.
    top = spec(whole, sort=by, top={"n": 2, "measure": 0})
    assert reps(top, rows) == ["C", "A"]


def test_places_within_a_breakdown_are_read_in_the_order_asked_of_it():
    def by(*keys: dict) -> QuerySpec:
        first, *then = keys
        return spec(
            total(),
            place("rank", within=1),
            dimensions=[REP, TEAM],
            sort={**first, "then": then},
        )

    at = {"measure": 1, "lowest": True}
    grouped = ["R1", "R2", "R4", "R6", "R3", "R5", "R7", "R8"]
    assert reps(by(at)) == reps(by(at, BY_REP)) == reps(by(BY_TEAM, at)) == grouped
    # The breakdown asked after the place: every group's first, then every group's second.
    assert reps(by(at, BY_TEAM)) == ["R1", "R3", "R2", "R5", "R4", "R7", "R6", "R8"]
    assert reps(by({**BY_TEAM, **DOWN}, at)) == ["R3", "R5", "R7", "R8", "R1", "R2", "R4", "R6"]


HALVES = {
    "table": "crm.deals",
    "label": "half",
    "labels": {
        "branches": [
            {
                "when": {"table": "crm.deals", "column": "team", "op": "=", "value": "B"},
                "label": "second half",
            }
        ],
        "otherwise": "first half",
    },
}


@pytest.mark.parametrize("turned", [False, True])
def test_ranges_and_labels_are_in_their_own_order(turned):
    ranges = {
        "table": "crm.deals",
        "column": "amount",
        "label": "size",
        "bins": [70, 90],
    }
    count = {"table": "crm.deals", "aggregation": "count", "label": "n"}
    asked = {"dimension": 0, "descending": turned, "then": [BY_TOTAL]}
    sizes = [r[0] for r in shown(spec(count, dimensions=[ranges], sort=asked))]
    # Nine deals of 40 to 95 and one of no amount, which is in no range: last either way.
    assert sizes[-1] is None
    low_first = sorted(sizes[:-1], key=lambda s: {"<": 0}.get(s[0], 1 if s.startswith("70") else 2))
    assert sizes[:-1] == (list(reversed(low_first)) if turned else low_first)
    halves = [r[0] for r in shown(spec(count, dimensions=[HALVES], sort=asked))]
    written_so = ["second half", "first half"]
    assert halves == (list(reversed(written_so)) if turned else written_so)


def grade(*branches: tuple[str, float], otherwise: str | None = None) -> dict:
    """Each group's grade by its total: the first of `branches` it is over."""
    over = [
        {"when": {"figure": {"measure": 0, "op": ">", "value": least}}, "label": label}
        for label, least in branches
    ]
    return {"label": "grade", "labels": {"branches": over, "otherwise": otherwise}}


GRADES = (("urgent", 90), ("high", 60))
BY_GRADE = {"measure": 1}


@pytest.mark.parametrize(
    ("asked", "wanted"),
    [
        # As they are written, whatever their letters; no label is last either way.
        (BY_GRADE, ["urgent"] * 2 + ["high"] * 4 + [None] * 2),
        ({**BY_GRADE, **UP}, ["high"] * 4 + ["urgent"] * 2 + [None] * 2),
    ],
)
def test_groups_are_in_the_order_their_labels_are_written_in(asked, wanted):
    """A grade the groups' own figures give them is ordered by as one of a breakdown is: the
    urgent first, then the high, and in each the largest first where the question says so."""
    of = spec(total(), grade(*GRADES), dimensions=[REP], sort={**asked, "then": [BY_TOTAL]})
    rows = shown(of)
    assert [r[2] for r in rows] == wanted
    for label in {*wanted}:
        within = [r[1] for r in rows if r[2] == label and r[1] is not None]
        assert within == sorted(within, reverse=True)


def test_the_label_of_every_other_group_is_the_last_written():
    of = spec(total(), grade(*GRADES, otherwise="low"), dimensions=[REP], sort=BY_GRADE)
    assert [r[2] for r in shown(of)] == ["urgent"] * 2 + ["high"] * 4 + ["low"] * 2
    turned = of.model_copy(update={"sort": Sort(measure=1, lowest=True)})
    assert [r[2] for r in shown(turned)] == ["low"] * 2 + ["high"] * 4 + ["urgent"] * 2


def test_the_first_n_are_of_the_figure_ranked_and_shown_by_their_labels():
    """The rows are picked by a figure, those tied on it as the question orders them next, and
    shown by their labels; the rows skipped are the first of the order asked."""
    of = lambda **extra: spec(  # noqa: E731
        total(), grade(("high", 70), ("low", 0)), dimensions=[REP], **extra
    )
    top = of(top={"n": 4, "measure": 0}, sort={**BY_GRADE, **UP, "then": [BY_TOTAL]})
    best = sorted((r for r in shown(of()) if r[1] is not None), key=lambda r: -r[1])[:4]
    assert {r[0] for r in shown(top)} == {r[0] for r in best}
    whole = shown(of(sort={**BY_GRADE, "then": [BY_TOTAL]}))
    assert shown(of(sort={**BY_GRADE, "then": [BY_TOTAL]}, offset=3)) == whole[3:]


def test_rows_after_the_first_n_are_after_the_first_n_of_the_order_shown():
    down = in_order({**BY_REP, **DOWN}, offset=5)
    assert reps(down) == ["R3", "R2", "R1"]
    assert reps(in_order(BY_TEAM, BY_TOTAL, offset=6)) == ["R7", "R8"]
    # With no order asked, of the one the answer shows without it: by the figure made of others.
    count = {"table": "crm.deals", "aggregation": "count", "label": "n"}
    each = {"label": "each", "derive": {"op": "ratio", "of": 0, "other": 1}}
    whole = reps(spec(total(), count, each))
    assert reps(spec(total(), count, each, offset=3)) == whole[3:]
    assert whole[:4] == ["R2", "R3", "R4", "R5"]


AMOUNT = {"column": {"table": "crm.deals", "column": "amount"}}
LEFT = {"op": "-", "left": {"number": 100}, "right": AMOUNT}
TEAM_S = {
    "mapped": {
        "table": "crm.deals",
        "column": "team",
        "numbers": [{"value": "A", "number": 1}, {"value": "B", "number": 2}],
    }
}
UNDER_50 = {"table": "crm.deals", "column": "amount", "op": "<", "value": "50"}
OF_TEAM_A = {"table": "crm.deals", "column": "team", "op": "=", "value": "A"}
NOT_OF_TEAM_C = {"table": "crm.deals", "column": "team", "op": "!=", "value": "C"}


def each(way="max", **made) -> dict:
    """A figure of one deal: of its amount, or of a number worked out of it."""
    made = made or {"column": "amount"}
    return {"table": "crm.deals", "aggregation": way, "label": f"{way} {sorted(made)}", **made}


DEALS = deals(("R1", "A", 40), ("R2", "A", 90), ("R3", "B", 60), ("R4", "B", None))
BY_AMOUNT, BY_LEFT = ["R2", "R3", "R1", "R4"], ["R1", "R3", "R2", "R4"]


@pytest.mark.parametrize("way", ["max", "min"])
@pytest.mark.parametrize(
    "worked_out",
    [
        LEFT,
        {"sqrt": LEFT},
        {"applied": {"name": "ln", "of": LEFT}},
        {"applied": {"name": "abs", "of": LEFT}},
        {"rounded": {"of": LEFT, "way": "nearest"}},
        {"case": {"branches": [{"when": UNDER_50, "then": {"number": 90}}], "otherwise": LEFT}},
    ],
)  # fmt: skip
def test_a_list_is_in_the_order_of_the_number_worked_out_on_its_rows(way, worked_out):
    beside = each(way, expression=worked_out)
    assert reps(spec(each(way), beside), DEALS) == BY_LEFT
    # Whichever of the two is shown first, and not by a second number worked out.
    assert reps(spec(beside, each(way)), DEALS) == BY_LEFT
    twice = each(way, expression={"op": "*", "left": AMOUNT, "right": {"number": 2}})
    assert reps(spec(each(way), beside, twice), DEALS) == BY_LEFT


@pytest.mark.parametrize(
    "measures",
    [
        [each()],
        # A column read by itself, or as a number of its value: nothing is worked out.
        [each(), each("max", expression=AMOUNT)],
        [each(), each("max", expression=TEAM_S)],
        # A figure over the rows of each, not the value of one row.
        [each(), each("sum", expression=LEFT)],
        [each(), each("min", expression=LEFT)],
        [each("sum"), each("sum", expression=LEFT)],
        # Of some of the rows only.
        [each(), {**each("max", expression=LEFT), "filters": [OF_TEAM_A]}],
        [{**each(), "filters": [NOT_OF_TEAM_C]}, each("max", expression=LEFT)],
    ],
)
def test_nor_is_any_other_figure_beside_the_first_one_s_order(measures):
    assert reps(spec(*measures), DEALS) == BY_AMOUNT


# Jobs, each with its fee and how late it was: by the fee, and by the minutes.
BY_FEE, BY_LATE = ["j4", "j3", "j2", "j1"], ["j4", "j1", "j2", "j3"]
JOB = {"table": "fix.jobs", "column": "job_id", "label": "job"}
FEE = {"table": "fix.jobs", "column": "fee", "aggregation": "max", "label": "fee"}
MINUTES = between(when("promised_at"), when("finished_at"))
LATE = {"table": "fix.jobs", "expression": MINUTES, "aggregation": "max", "label": "minutes late"}
OPENED = {"column": {"table": "fix.jobs", "column": "opened_at"}}
SOON = {
    **OPENED,
    "anchor": {"table": "fix.shops", "column": "since"},
    "start_days": 0,
    "end_days": 60,
}
JOB_1 = {"table": "fix.jobs", "column": "job_id", "op": "=", "value": "j1"}
OF_THE_FIRST_SHOP = {"rows_in": [{"table": "fix.jobs", "subject": "fix.shops", "filters": [JOB_1]}]}
OF_ALL = MetricKnowledge(
    id="fix.jobs.n",
    name="n",
    label="jobs",
    table="fix.jobs",
    aggregation="count",
    target_column=None,
    time_column="opened_at",
)


def jobs(*measures: dict, first=BY_FEE) -> None:
    known = SHOPS_OF_JOBS.model_copy(update={"metrics": [OF_ALL]})
    asked = QuerySpec.model_validate(
        {"answerable": True, "dimensions": [JOB], "measures": list(measures)}
    )
    planned = compile_plan(known, asked, today_is=T)
    got, _ = answer_rows(planned, _ran(loaded(known, JOBS), planned.sql))
    assert [r[0] for r in got] == first, planned.sql
    outcome = differ(known, asked, JOBS)
    assert outcome.kind == "match", outcome


def test_a_list_with_a_length_of_time_worked_out_is_in_its_order():
    jobs(FEE, LATE, first=BY_LATE)


@pytest.mark.parametrize(
    "narrowed",
    [
        {"window": SOON},
        OF_THE_FIRST_SHOP,
        {"overall": {}},
    ],
)
def test_nor_is_a_number_worked_out_of_some_of_the_rows_or_of_all(narrowed):
    jobs(FEE, {**LATE, **narrowed})


@pytest.mark.parametrize(
    ("narrowed", "first"),
    [
        ({"window": SOON}, ["j4", "j2", "j1", "j3"]),
        (OF_THE_FIRST_SHOP, ["j2", "j1", "j3", "j4"]),
        ({"divide_by": OF_ALL.id}, BY_FEE),
    ],
)
def test_a_first_figure_that_is_no_value_of_each_row_keeps_its_own_order(narrowed, first):
    jobs({**FEE, **narrowed}, LATE, first=first)
    # Whatever is a value of each row after it.
    jobs({**FEE, **narrowed}, {**FEE, "label": "whole fee"}, LATE, first=first)


def test_the_longest_time_since_the_row_before_is_no_value_of_a_row():
    since = {"by": "opened_at", "per": "shop_id", "unit": "minute"}
    longest = {"table": "fix.jobs", "aggregation": "max", "gap": since, "label": "since the last"}
    jobs(longest, LATE, first=["j4", "j2", "j1", "j3"])


def test_an_order_asked_the_first_n_and_a_figure_of_two_come_before_it():
    beside = each("max", expression=LEFT)
    assert reps(spec(each(), beside, sort=BY_TOTAL), DEALS) == BY_AMOUNT
    assert reps(spec(each(), beside, top={"n": 2, "measure": 0}), DEALS) == BY_AMOUNT[:2]
    half = {"label": "half", "derive": {"op": "ratio", "of": 0, "other": 3}}
    fixed = {"table": "crm.deals", "aggregation": "count", "label": "n"}
    assert reps(spec(each(), beside, half, fixed), DEALS) == BY_AMOUNT
    # The rows after the first n are after the first n of the order shown.
    assert reps(spec(each(), beside, offset=1), DEALS) == BY_LEFT[1:]


@pytest.mark.parametrize(
    ("sort", "code", "params"),
    [
        ({"dimension": 2}, "order.dimension", {"dimension": 2}),
        ({"measure": 0, "then": [{"dimension": 7}]}, "order.dimension", {"dimension": 7}),
        ({"dimension": 0, "then": [{"measure": 1}]}, "order.index", {"measure": 1}),
    ],
)
def test_an_order_by_what_the_question_does_not_have_is_refused(sort, code, params):
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(KNOWN, spec(total(), dimensions=[REP, TEAM], sort=sort), today_is=T)
    assert (refused.value.code, refused.value.params) == (code, params)


@pytest.mark.parametrize(
    ("sort", "code"),
    [
        ({}, "order_key"),
        ({"measure": 0, "dimension": 0}, "order_key"),
        ({"dimension": 0, "lowest": True, "descending": True}, "order_direction"),
        ({"measure": 0, "then": [{}]}, "order_key"),
        ({"measure": 0, "then": [{"dimension": 0}] * 8}, "too_long"),
    ],
)
def test_each_key_is_one_thing_and_one_way(sort, code):
    with pytest.raises(ValidationError) as refused:
        Sort.model_validate(sort)
    assert [e["type"] for e in refused.value.errors()] == [code]


def test_an_order_by_one_figure_is_stored_as_it_was():
    assert Sort(measure=2).model_dump(mode="json") == {"measure": 2, "lowest": False}
    kept = Sort(dimension=0, descending=True, then=[OrderKey(measure=1, lowest=True)])
    assert Sort.model_validate_json(kept.model_dump_json()) == kept
    asked = spec(total(), sort=kept.model_dump())
    assert QuerySpec.model_validate_json(asked.model_dump_json()).sort == kept


def test_an_edit_that_loses_a_later_key_loses_the_order():
    both = in_order(BY_TEAM, BY_TOTAL)
    assert _order(both) != _order(in_order(BY_TEAM))
    assert _order(both) != _order(in_order({**BY_TEAM, **DOWN}, BY_TOTAL))
    # A breakdown's order said by the host and by the writer are one.
    said = spec(total(), dimensions=[REP, TEAM]).model_copy(
        update={"dimension_order": DimensionOrder(dimension=1, descending=True)}
    )
    assert _order(said) == _order(in_order({**BY_TEAM, **DOWN}))
    assert _order(in_order(BY_TOTAL)) == _order(spec(total(), sort=BY_TOTAL))


def test_the_reviewer_reads_every_key():
    said = _shown(in_order({**BY_TEAM, **DOWN}, {**BY_TOTAL, **UP}), {})
    assert "보이는 순서: team 내림차순, total 낮은 순" in said
    assert "보이는 순서" not in _shown(in_order(BY_TOTAL), {})
    # Labels are high or low of nothing: said by the places they are written in.
    graded = lambda sort: _shown(spec(total(), grade(*GRADES), dimensions=[REP], sort=sort), {})  # noqa: E731
    assert "보이는 순서: grade 이름표를 적은 차례대로" in graded(BY_GRADE)
    turned = graded({**BY_GRADE, **UP, "then": [BY_TOTAL]})
    assert "보이는 순서: grade 이름표를 적은 차례의 거꾸로, total 높은 순" in turned
    halves = _shown(spec(total(), dimensions=[HALVES], sort={"dimension": 0}), {})
    assert "보이는 순서: half 이름표를 적은 차례대로" in halves


def test_the_writer_s_own_order_by_the_breakdown_asked_keeps_what_follows_it():
    question = "Show the total by rep and team. Sort by team."
    both = {**BY_TEAM, "then": [BY_TOTAL]}

    def read(sort: dict) -> QuerySpec:
        asked = spec(total(), dimensions=[REP, TEAM], sort=sort)
        model = Model(asked.model_dump(mode="json", exclude_none=True))
        return to_spec(question, KNOWN, model, "fixture", T)[0]

    kept = read(both)
    assert kept.sort == Sort.model_validate(both) and kept.dimension_order is None
    # Its order by anything else first gives way to the one the person wrote, as before.
    other = read({**BY_TOTAL, "then": [BY_TEAM]})
    assert other.sort is None and other.dimension_order == DimensionOrder(dimension=1)


@pytest.mark.parametrize("descending", [True, False], ids=["same", "other_way"])
def test_the_newest_first_asked_is_said_once(descending):
    """The writer may say it by its own field and as the order too: one stands, newest first."""
    asked = QuerySpec(
        answerable=True,
        dimensions=[BY_MONTH],
        measures=[Measure(metric="dw.pay.revenue", label="Total")],
        newest_period_first=True,
        sort=Sort(dimension=0, descending=descending, then=[OrderKey(measure=0)]),
    )
    model = Model(asked.model_dump(mode="json", exclude_none=True))
    question = "Show the total by month, most recent month first."
    read = to_spec(question, PAYING, model, "fixture", TODAY)[0]
    assert (read.sort is not None, read.newest_period_first) == (descending, not descending)
    months = [r[0] for r in run(PAYING, read, MONTHLY)]
    assert len(months) > 1 and months == sorted(months, reverse=True)


def test_the_note_of_a_picked_row_names_what_told_it_from_those_tied():
    """Three rows share the latest time (3 and 4 of V1, 5 of V2): the order asked after the time
    tells them apart before the table's key does, and is named with it (top.ties_*, D41)."""
    by_venue = {"measure": 1, "then": [{"dimension": 0}]}
    planned, got = answered(latest_snapshot().model_copy(update={"sort": Sort(**by_venue)}))
    assert [(r[0], r[2]) for r in got] == [("V1", 5.0)]
    assert said(planned)["top.ties_key"] == {
        "table": "snapshots",
        "measure": "taken, venue",
        "key": "snapshot number",
    }
    # The key itself asked, the lowest first: the note says that way.
    by_number = Sort.model_validate({"measure": 1, "then": [{"dimension": 1}]})
    asked = latest_snapshot().model_copy(
        update={
            "dimensions": [Dimension.model_validate(d) for d in (VENUE, NUMBER)],
            "sort": by_number,
        }
    )
    planned, got = answered(asked)
    assert [(r[0], r[1], r[2]) for r in got] == [("V1", 3, 3.0)]
    assert "top.ties_key" not in said(planned)
    assert said(planned)["top.ties_key_low"] == {
        "table": "snapshots",
        "measure": "taken",
        "key": "number",
    }
