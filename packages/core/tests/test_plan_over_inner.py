"""A statistic over per-subject figures whose inner query is a question of its own
(definition table over.inner_cut): figures of several tables met on the subjects, a figure
made of two of a subject's or its share among its group, the subjects a comparison keeps
and of those the first n by a figure (ties by the subjects, so the n are always the same);
the outer question counts what is left. Compiled and run on DuckDB as Trino runs it.
Synthetic data."""

import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from core.query.plan import PlanRefusal, answer_rows, compile_plan
from core.query.plan.check import check_i1
from core.query.plan.errors import PlanBug
from core.query.plan.nodes import InnerRows, Keep, Limit, walk
from core.query.plan.resolve import resolve
from core.query.spec import QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _ran, column, join, loaded, snapshot, table

T = date(2026, 7, 31)
MEMBERS = table(
    "club.members",
    [
        column("member_id", "string", "identifier"),
        column("city", "string", "code", values=["east", "west"]),
    ],
    role="dimension",
    key_columns=["member_id"],
    key_verified=True,
)
VISITS = table(
    "club.visits",
    [
        column("visit_id", "string", "identifier"),
        column("member_id", "string", "identifier"),
        column("minutes", "bigint", "measure"),
        column("visited_on", "date", "time"),
    ],
    key_columns=["visit_id"],
    key_verified=True,
)
PAYMENTS = table(
    "club.payments",
    [
        column("payment_id", "string", "identifier"),
        column("member_id", "string", "identifier"),
        column("amount", "bigint", "measure"),
        column("paid_on", "date", "time"),
    ],
    key_columns=["payment_id"],
    key_verified=True,
)
KNOWN = snapshot(
    [MEMBERS, VISITS, PAYMENTS],
    [
        join("club.visits", "club.members", ("member_id", "member_id")),
        join("club.payments", "club.members", ("member_id", "member_id")),
    ],
)
ROWS = {
    "club.members": [("a", "east"), ("b", "east"), ("c", "west"), ("d", "west")],
    "club.visits": [
        ("v1", "a", 30, date(2026, 7, 1)),
        ("v2", "a", 50, date(2026, 7, 2)),
        ("v3", "b", 20, date(2026, 7, 3)),
        ("v4", "c", 60, date(2026, 7, 4)),
        ("v5", "c", 10, date(2026, 7, 5)),
        ("v6", "c", 20, date(2026, 7, 6)),
    ],
    "club.payments": [
        ("p1", "a", 100, date(2026, 7, 1)),
        ("p2", "b", 300, date(2026, 7, 2)),
        ("p3", "c", 90, date(2026, 7, 3)),
        ("p4", "d", 300, date(2026, 7, 4)),
    ],
}
MEMBER = {"table": "club.members", "column": "member_id", "label": "member"}
CITY = {"table": "club.members", "column": "city", "label": "city"}
PAID = {"table": "club.payments", "column": "amount", "aggregation": "sum", "label": "paid"}
VISITED = {"table": "club.visits", "aggregation": "count", "label": "visits"}
MINUTES = {"table": "club.visits", "column": "minutes", "aggregation": "sum", "label": "minutes"}


def over(*measures: dict, outer: list[dict], dimensions=None, **inner) -> QuerySpec:
    return QuerySpec.model_validate(
        {
            "answerable": True,
            "measures": outer,
            "dimensions": dimensions or [],
            "over": {"measures": list(measures), "dimensions": [MEMBER, CITY], **inner},
        }
    )


def outer(aggregation: str, column: str, label: str = "figure") -> dict:
    return {"table": "over", "column": column, "aggregation": aggregation, "label": label}


def answered(s: QuerySpec):
    planned = compile_plan(KNOWN, s, today_is=T)
    got, _ = answer_rows(planned, _ran(loaded(KNOWN, ROWS), planned.sql))
    return planned, sorted((tuple(r) for r in got), key=repr)


CITY_OUT = [{"table": "over", "column": "d1", "label": "city"}]


def test_the_average_per_city_of_each_member_s_payment_per_visit_across_two_tables():
    planned, got = answered(
        over(
            PAID,
            VISITED,
            {"label": "per visit", "derive": {"op": "ratio", "of": 0, "other": 1}},
            outer=[outer("avg", "m2", "paid per visit")],
            dimensions=CITY_OUT,
        )
    )
    # a 100/2 = 50, b 300/1 = 300 (east 175); c 90/3 = 30, d has no visit: no ratio (west 30).
    assert got == [("east", 175.0), ("west", 30.0)]
    assert "across.met" in [n.code for n in planned.notes]


def test_the_members_an_inner_comparison_keeps_are_the_ones_counted():
    planned, got = answered(
        over(
            PAID,
            MINUTES,
            outer=[outer("count", "d0", "members")],
            dimensions=CITY_OUT,
            compare=[{"measure": 0, "op": ">", "other": 1}],
        )
    )
    # Paid more than their minutes: a (100 > 80), b (300 > 20); c 90 > 90 no; d, of no
    # visit, 0 minutes (a figure of no row that adds up, D6): 300 > 0.
    assert got == [("east", 2), ("west", 1)]
    said = [n for n in planned.notes if n.code == "compare.kept"]
    assert said and said[0].params["measure"] == "paid"


def test_the_first_n_members_by_an_inner_figure_ties_broken_by_the_members():
    planned, got = answered(over(PAID, outer=[outer("sum", "m0", "top paid")], top={"n": 2}))
    # b and d paid 300 each: the first two, whatever the order; then a.
    assert got == [(600,)]
    planned, got = answered(
        over(PAID, outer=[outer("sum", "m0", "least paid")], top={"n": 3, "lowest": True})
    )
    # c 90, a 100, then b and d tie at 300: b, the first member of the two.
    assert got == [(490,)]
    inner = next(n for n in walk(planned.plan) if isinstance(n, InnerRows))
    assert isinstance(inner.query, Limit) and inner.query.n == 3
    said = next(n for n in planned.notes if n.code == "over.inner_bottom")
    assert said.params["by"] == "member, city" and said.params["n"] == 3


def test_a_member_s_share_within_its_city_is_counted_again():
    _, got = answered(
        over(
            PAID,
            {"label": "share", "derive": {"op": "share", "of": 0, "within": 1}},
            outer=[outer("max", "m1", "largest share")],
            dimensions=CITY_OUT,
        )
    )
    # east: a 100, b 300 of 400: 0.75; west: c 90, d 300 of 390.
    assert got == [("east", 0.75), ("west", 300 / 390)]


def test_an_inner_figure_made_of_two_is_typed_as_the_plan_makes_it():
    payments = {"table": "club.payments", "aggregation": "count", "label": "payments"}
    s = over(
        VISITED,
        payments,
        {"label": "gap", "derive": {"op": "difference", "of": 0, "other": 1}},
        {"label": "ratio", "derive": {"op": "ratio", "of": 0, "other": 1}},
        outer=[outer("max", "m2", "largest gap"), outer("max", "m3", "largest ratio")],
    )
    bound = resolve(KNOWN, s, today=T)
    types = {m.target.name: m.target.type for m in bound.measures if m.target is not None}
    assert types == {"m2": "bigint", "m3": "double"}
    planned = compile_plan(KNOWN, s, today_is=T)
    inner = next(n for n in walk(planned.plan) if isinstance(n, InnerRows))
    shown = {o.name: o.sql_type for o in inner.shown.outputs}  # type: ignore[union-attr]
    assert shown["m2"] == "BIGINT" and shown["m3"] == "DOUBLE"


def test_i1_holds_of_the_inner_query_on_its_own_plan():
    s = over(
        PAID, MINUTES, outer=[outer("count", "d0")], compare=[{"measure": 0, "op": ">", "other": 1}]
    )
    planned = compile_plan(KNOWN, s, today_is=T)
    bound = resolve(KNOWN, s, today=T)
    inner = next(n for n in walk(planned.plan) if isinstance(n, InnerRows))
    keep = next(n for n in walk(inner.query) if isinstance(n, Keep))
    dropped = replace(inner, query=_without(inner.query, keep))
    with pytest.raises(PlanBug) as error:
        check_i1(dropped, bound)
    assert "compare" in error.value.params["fields"]


def _without(node, gone):
    if getattr(node, "input", None) is gone:
        return replace(node, input=gone.input)
    return replace(node, input=_without(node.input, gone))


def inner_refused() -> list[tuple[QuerySpec, object]]:
    """(spec, knowledge) each refused as the plan's (test_plan_check's every code)."""
    return [
        (
            over(
                PAID,
                {"label": "so far", "derive": {"op": "running_total", "of": 0}},
                outer=[outer("max", "m1")],
            ),
            KNOWN,
        )
    ]


def test_each_inner_refusal_is_said_by_its_code():
    codes = []
    for s, known in inner_refused():
        with pytest.raises(PlanRefusal) as refused:
            compile_plan(known, s, today_is=T)
        codes.append(refused.value.code)
    assert codes == ["over.inner_along"]


def test_the_inner_cut_is_said_by_the_figure_it_ranks_its_count_and_its_subjects():
    """over.inner_top / over.inner_bottom name the figure ranked (by its own label, the
    second when `measure` names it), how many are kept and the subjects ties break by."""
    planned, _ = answered(
        over(PAID, MINUTES, outer=[outer("sum", "m0", "top paid")], top={"n": 2, "measure": 1})
    )
    [said] = [n for n in planned.notes if n.code.startswith("over.inner_")]
    assert (said.code, said.params) == (
        "over.inner_top",
        {"measure": "minutes", "n": 2, "by": "member, city"},
    )
    planned, _ = answered(
        over(PAID, outer=[outer("sum", "m0", "least paid")], top={"n": 1, "lowest": True})
    )
    [said] = [n for n in planned.notes if n.code.startswith("over.inner_")]
    assert (said.code, said.params) == (
        "over.inner_bottom",
        {"measure": "paid", "n": 1, "by": "member, city"},
    )
    # No inner top: no cut said.
    planned, _ = answered(over(PAID, outer=[outer("sum", "m0", "all paid")]))
    assert not [n for n in planned.notes if n.code.startswith("over.inner_")]


def test_an_inner_comparison_is_said_by_the_inner_figures_own_labels():
    planned, _ = answered(
        over(
            PAID,
            MINUTES,
            outer=[outer("count", "d0", "members")],
            compare=[{"measure": 0, "op": ">", "other": 1}],
        )
    )
    [said] = [n for n in planned.notes if n.code == "compare.kept"]
    assert said.params["measure"] == "paid" and said.params["other"] == "minutes"
