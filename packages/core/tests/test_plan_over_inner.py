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

from core.query.firewall import DataScope, visible
from core.query.plan import PlanRefusal, answer_rows, compile_plan
from core.query.plan.check import check_i1
from core.query.plan.errors import PlanBug
from core.query.plan.nodes import Filter, InnerRows, Keep, Limit, consumed, walk
from core.query.plan.resolve import resolve
from core.query.spec import QuerySpec
from core.query.untold_values import spec_conditions

sys.path.insert(0, str(Path(__file__).parent))
from test_plan_decimals import _swapped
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


def test_outer_aggregates_read_conditional_minutes_once_per_member():
    condition = {"table": "club.visits", "column": "minutes", "op": ">=", "value": "30"}
    minutes = {"column": {"table": "club.visits", "column": "minutes"}}
    score = {
        "table": "club.visits",
        "aggregation": "sum",
        "label": "long-visit minutes",
        "expression": {
            "case": {"branches": [{"when": condition, "then": minutes}], "otherwise": {"number": 0}}
        },
    }
    shown = [outer("avg", "m0", "mean"), outer("max", "m0", "maximum")]
    from core.query.requested_entity import entity_reply_words
    from core.query.spec import Sort, Top

    query = over(score, outer=shown, dimensions=CITY_OUT).model_copy(
        update={"sort": Sort(measure=0)}
    )
    # A member with no qualifying visit has zero; multiple visits of one member
    # are summed before the city average. A member without visits adds no row.
    ordered = "Sort by mean, highest to lowest."
    planned = compile_plan(KNOWN, query, today_is=T, question=ordered)
    got, _ = answer_rows(planned, _ran(loaded(KNOWN, ROWS), planned.sql))
    assert [tuple(row) for row in got] == [("west", 60, 60), ("east", 40, 80)]
    for unsupported in (
        "Sort by city.",
        "Sort by maximum, highest to lowest.",
        "Sort by mean, lowest to highest.",
        "Sort by mean, highest to lowest. Order by city.",
        "Sort by mean, highest to lowest, then by city.",
        "Sort by mean, highest to lowest. Show only 5 rows.",
        "Do not sort by mean, highest to lowest.",
        "城市名降順。Sort by mean, highest to lowest.",
        "Show the top results.",
    ):
        with pytest.raises(PlanRefusal, match=r"over\.measures"):
            compile_plan(KNOWN, query, today_is=T, question=unsupported)
    mislabeled = query.model_copy(
        update={
            "measures": [
                query.measures[0].model_copy(update={"aggregation": "max"}),
                query.measures[1],
            ]
        }
    )
    with pytest.raises(PlanRefusal, match=r"over\.measures"):
        compile_plan(KNOWN, mislabeled, today_is=T, question=ordered)
    with entity_reply_words([ordered], question="Show the top results."):
        compile_plan(KNOWN, query, today_is=T, question="Show the top results.")
    with (
        entity_reply_words(["Order by city."], question=ordered),
        pytest.raises(PlanRefusal, match=r"over\.measures"),
    ):
        compile_plan(KNOWN, query, today_is=T, question=ordered)
    cut = query.model_copy(update={"top": Top(n=1)})
    with pytest.raises(PlanRefusal, match=r"over\.measures"):
        compile_plan(KNOWN, cut, today_is=T, question=ordered)
    scalar = over(score, outer=[outer("max", "m0", "maximum")])
    assert answered(scalar)[1] == [(80,)]
    restricted = DataScope(denied_columns=frozenset({"club.visits.minutes"}))
    with pytest.raises(PlanRefusal):
        compile_plan(visible(KNOWN, restricted), query, today_is=T, question=ordered)
    with pytest.raises(PlanRefusal) as approximate:
        answered(over(score, outer=[outer("median", "m0", "middle")], dimensions=CITY_OUT))
    assert approximate.value.code == "plan.unplanned"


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


def condition(column, op, value, table="over"):
    return {"table": table, "column": column, "op": op, "value": value}


def listing():
    return dict(
        answerable=True,
        over=dict(
            dimensions=[MEMBER, CITY],
            measures=[PAID],
            filters=[condition("amount", ">=", "90", "club.payments")],
        ),
        measures=[],
        filters=[{"any_of": [condition("d1", "=", "east"), condition("m0", ">", "250")]}],
        dimensions=[
            dict(table="over", column="d0", label="Member ID"),
            dict(table="over", column="m0", label="Total paid"),
            dict(
                table="over",
                label="Band",
                labels=dict(
                    branches=[
                        dict(
                            when={
                                "all_of": [
                                    condition("m0", ">=", "250"),
                                    condition("d1", "=", "west"),
                                ]
                            },
                            label="Featured",
                        )
                    ],
                    otherwise="Other",
                ),
            ),
        ],
        outputs=[dict(asked="Member ID", column="Member ID", identifier=True)],
    )


def test_rows_filters_and_labels_read_distinct_subject_and_aggregate_slots():
    spec = QuerySpec.model_validate(listing())
    assert QuerySpec.model_validate_json(spec.model_dump_json()) == spec
    cmp = compile_plan(KNOWN, spec, today_is=T)
    # A second payment changes member a's aggregate to 300. A NULL-city subject
    # above the threshold remains eligible, without qualifying for the west label.
    data = {
        **ROWS,
        "club.members": [*ROWS["club.members"], ("e", None)],
        "club.payments": [*ROWS["club.payments"], ("p5", "a", 200, T), ("p6", "e", 350, T)],
    }
    rows, _ = answer_rows(cmp, _ran(loaded(KNOWN, data), cmp.sql))
    assert sorted(tuple(r) for r in rows) == [
        ("a", 300, "Other"),
        ("b", 300, "Other"),
        ("d", 300, "Featured"),
        ("e", 350, "Other"),
    ]
    filters = spec_conditions(KNOWN, spec)
    assert {(t.id, c.name, k.texts, k.numbers) for k in filters for t, c in k.columns} == {
        ("club.members", "city", ("east",), ()),
        ("club.payments", "amount", (), ("90",)),
    }
    # Classifying by west is independent of restricting which members may appear.
    assert not any("west" in c.texts or "250" in c.numbers for c in filters)


def test_both_outer_and_inner_paths_must_be_present_even_when_their_indices_match():
    spec = QuerySpec.model_validate(listing())
    p = compile_plan(KNOWN, spec, today_is=T)
    bound = resolve(KNOWN, spec, today=T)
    used = consumed(p.plan)
    assert "over.filters[0]" in used and "filters[0].any_of[1]" in used
    inner = next(n for n in walk(p.plan) if isinstance(n, InnerRows))
    inner_keep = next(
        n for n in walk(inner.query) if isinstance(n, Filter) and "filters[0]" in n.source
    )
    with pytest.raises(PlanBug) as dropped_inner:
        check_i1(_swapped(p.plan, inner_keep, inner_keep.input), bound)
    assert "filters[0]" in dropped_inner.value.params["fields"]
    outer_keep = next(n for n in walk(p.plan) if isinstance(n, Filter) and n is not inner_keep)
    with pytest.raises(PlanBug) as dropped_outer:
        check_i1(_without(p.plan, outer_keep), bound)
    assert "filters[0]" in dropped_outer.value.params["fields"]
    predicate = outer_keep.predicate
    reduced = replace(predicate, items=predicate.items[:1])
    with pytest.raises(PlanBug) as branch:
        check_i1(_swapped(p.plan, outer_keep, replace(outer_keep, predicate=reduced)), bound)
    assert "filters[0].any_of[1]" in branch.value.params["fields"]


@pytest.mark.parametrize("bad", ["m4", "d7", "city", "d00"])
def test_unsafe_virtual_positions_do_not_fall_back_to_a_physical_column(bad):
    raw = listing()
    raw["filters"][0]["any_of"][0]["column"] = bad
    with pytest.raises(PlanRefusal):
        compile_plan(KNOWN, QuerySpec.model_validate(raw), today_is=T)


def test_hidden_keys_columns_foreign_branches_and_unverified_ids_are_refused():
    spec = QuerySpec.model_validate(listing())
    for denied in ("club.members.member_id", "club.members.city", "club.payments.amount"):
        scope = DataScope(denied_columns=frozenset({denied}))
        with pytest.raises(PlanRefusal):
            compile_plan(visible(KNOWN, scope), spec, today_is=T)
    raw = listing()
    raw["dimensions"][-1]["labels"]["branches"][0]["when"]["all_of"][0]["table"] = "club.payments"
    with pytest.raises(PlanRefusal):
        compile_plan(KNOWN, QuerySpec.model_validate(raw), today_is=T)
    raw = listing()
    raw["outputs"][0]["identifier"] = False
    with pytest.raises(PlanRefusal):
        compile_plan(KNOWN, QuerySpec.model_validate(raw), today_is=T)


def test_outer_conditional_gap_preserves_direction_ties_and_missing_values():
    from core.tests.oracle.engine import compare
    from core.tests.oracle.interpreter import interpret

    readings = table(
        "studio.readings",
        [
            column("device", "string", "identifier"),
            column("a", "bigint", "measure"),
            column("b", "bigint", "measure"),
        ],
    )
    view = snapshot([readings])
    rows = {"studio.readings": [("low", 2, 7), ("high", 7, 2), ("tie", 4, 4), ("missing", None, 2)]}
    first = {"table": "over", "column": "m0"}
    second = {"table": "over", "column": "m1"}
    signed = {"op": "-", "left": {"column": first}, "right": {"column": second}}
    reversed_gap = {"op": "-", "left": {"column": second}, "right": {"column": first}}
    conditional = {
        "case": {
            "branches": [
                {
                    "when": {"columns": {"column": first, "op": ">=", "other": second}},
                    "then": signed,
                }
            ],
            "otherwise": reversed_gap,
        }
    }
    spec = QuerySpec.model_validate(
        {
            "answerable": True,
            "over": {
                "dimensions": [{"table": "studio.readings", "column": "device", "label": "device"}],
                "measures": [
                    {"table": "studio.readings", "column": c, "aggregation": "max", "label": c}
                    for c in ("a", "b")
                ],
            },
            "dimensions": [{"table": "over", "column": "d0", "label": "device"}],
            "measures": [
                {"table": "over", "aggregation": "max", "expression": signed, "label": "signed"},
                {
                    "table": "over",
                    "aggregation": "max",
                    "expression": conditional,
                    "label": "distance",
                },
            ],
        }
    )
    planned = compile_plan(view, spec, today_is=T)
    actual, _ = answer_rows(planned, _ran(loaded(view, rows), planned.sql))
    assert {r[0]: list(r[1:]) for r in actual} == {
        "low": [-5, 5],
        "high": [5, 5],
        "tie": [0, 0],
        "missing": [None, None],
    }
    assert compare(interpret(view, spec, rows), [tuple(r) for r in actual]) is None


def test_outer_case_validates_the_compared_inner_columns():
    reference = {"table": "over", "column": "m0"}
    for other, code in (
        ({"table": "over", "column": "m8"}, "column.unknown"),
        ({"table": "club.members", "column": "city"}, "path.none"),
        ({"table": "over", "column": "d1"}, "compare.unlike"),
    ):
        case = {
            "case": {
                "branches": [
                    {
                        "when": {"columns": {"column": reference, "op": ">", "other": other}},
                        "then": {"number": 1},
                    }
                ],
                "otherwise": {"number": 0},
            }
        }
        spec = over(
            MINUTES,
            outer=[{"table": "over", "aggregation": "sum", "expression": case, "label": "above"}],
        )
        with pytest.raises(PlanRefusal) as err:
            compile_plan(KNOWN, spec, today_is=T)
        assert err.value.code == code
