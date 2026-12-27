"""A figure unknown where one of its values is missing (compiler_semantics.ko.txt,
measure.when_missing): a load weighed on every delivery but one is not the load of those
weighed; its SQL run on DuckDB as Trino runs it and counted alike by the interpreter
(tests/oracle)."""

import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from core.knowledge.model import MetricKnowledge
from core.query.plan import PlanRefusal, answer_rows, compile_plan
from core.query.spec import QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import differ
from test_query_semantics import _ran, column, join, loaded, snapshot, table

T = date(2026, 7, 31)
D = date.fromisoformat
LOADS = table(
    "yard.loads",
    [
        column("load_id", "string", "identifier"),
        column("farm_id", "string", "identifier"),
        column("came_on", "date", "time"),
        column("grams", "bigint", "measure"),
        column("price", "decimal(10,2)", "measure"),
        column("state", "string", "code", values=["taken", "sent back"]),
    ],
    key_columns=["load_id"],
    key_verified=True,
)
FARMS = table(
    "yard.farms",
    [column("farm_id", "string", "identifier"), column("region", "string", "code")],
    role="dimension",
    key_columns=["farm_id"],
    key_verified=True,
)
KNOWN = snapshot([LOADS, FARMS], [join("yard.loads", "yard.farms", ("farm_id", "farm_id"))])
P = Decimal
ROWS = {
    "yard.loads": [
        ("l1", "north", D("2026-07-01"), 2500, P("10.00"), "taken"),
        ("l2", "north", D("2026-07-02"), 1500, P("6.00"), "taken"),
        # Weighed on no scale: of the south, one weight is not known.
        ("l3", "south", D("2026-07-02"), None, P("4.00"), "taken"),
        ("l4", "south", D("2026-07-03"), 3000, P("9.00"), "taken"),
        # Not weighed either, but sent back: no load the question counts.
        ("l5", "north", D("2026-07-03"), None, P("5.00"), "sent back"),
        ("l6", "hill", D("2026-08-02"), 700, P("2.00"), "taken"),
    ],
    "yard.farms": [("north", "N"), ("south", "S"), ("hill", "H")],
}
TAKEN = {"table": "yard.loads", "column": "state", "op": "=", "value": "taken"}
JULY = {"start": "2026-07-01", "end": "2026-07-31"}
FARM = {"table": "yard.loads", "column": "farm_id", "label": "farm"}


def weight(aggregation: str = "sum", **extra: object) -> dict:
    fields = {"table": "yard.loads", "column": "grams", "label": aggregation, **extra}
    return {"aggregation": aggregation, "when_missing": "unknown", **fields}


def spec(*measures: dict, **extra: object) -> QuerySpec:
    fields = {"answerable": True, "measures": list(measures), "filters": [TAKEN], "period": JULY}
    return QuerySpec.model_validate({**fields, **extra})


def answered(s: QuerySpec):
    """The answer, and that the interpreter counts it alike from the spec."""
    planned = compile_plan(KNOWN, s, today_is=T)
    got, _ = answer_rows(planned, _ran(loaded(KNOWN, ROWS), planned.sql))
    counted = differ(KNOWN, s, ROWS)
    assert counted.kind == "match", (counted.kind, counted.detail)
    return planned, sorted(tuple(r) for r in got)


def plain(value: object) -> object:
    return float(value) if isinstance(value, (int, Decimal)) else value  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("aggregation", "north"),
    [("sum", 4000.0), ("avg", 2000.0), ("min", 1500.0), ("max", 2500.0), ("median", 2000.0)],
)
def test_a_group_with_a_value_missing_has_no_figure_and_the_others_theirs(aggregation, north):
    planned, rows = answered(spec(weight(aggregation), dimensions=[FARM]))
    assert [(k, plain(v)) for k, v in rows] == [("north", north), ("south", None)]
    said = [n.params for n in planned.notes if n.code == "measure.when_missing"]
    assert said == [{"measure": aggregation}]
    # As every aggregate reads it where nothing is said: of the values there are.
    usual = weight(aggregation, when_missing=None)
    planned, rows = answered(spec(usual, dimensions=[FARM]))
    assert dict(rows)["south"] == 3000
    assert not [n for n in planned.notes if n.code == "measure.when_missing"]


def test_the_plan_explained_says_which_figure_is_unknown_where_a_value_is_missing():
    usual = weight("avg", when_missing=None)
    node = compile_plan(KNOWN, spec(weight(), usual, dimensions=[FARM]), today_is=T).explain_json
    while node["node"] != "Aggregate":
        node = node["input"]
    assert [m.get("when_missing") for m in node["measures"]] == ["unknown", None]
    # And where it was asked: the field is read by its own figure alone.
    assert [m["source"] for m in node["measures"]] == [
        ["measures[0]", "measures[0].when_missing"],
        ["measures[1]"],
    ]


def test_a_row_the_figure_does_not_count_leaves_it_known():
    # The load sent back was not weighed; it is no load of the question's, nor of the
    # figure's own condition.
    _, rows = answered(spec(weight(), dimensions=[FARM], filters=[TAKEN]))
    assert dict(rows)["north"] == 4000
    own = weight(filters=[TAKEN])
    _, rows = answered(spec(own, dimensions=[FARM], filters=[]))
    assert rows == [("north", 4000), ("south", None)]
    _, rows = answered(spec(weight(), dimensions=[FARM], filters=[]))
    assert rows == [("north", None), ("south", None)]
    # No row at all is not a value missing: the south sent nothing back, a sum of none.
    back = {**TAKEN, "value": "sent back"}
    _, rows = answered(spec(weight(filters=[back]), dimensions=[FARM], filters=[]))
    assert rows == [("north", None), ("south", 0)]


def test_a_middle_is_unknown_where_a_weight_is_missing_whatever_stands_beside_it():
    """A median is counted in a query of its own (agg.median); how many of its rows have no value
    is counted with the other figures, of the rows the median counts."""
    middle = weight("median")
    _, rows = answered(spec(middle))
    assert rows == [(None,)]  # l3 is not weighed
    of_north = {**TAKEN, "column": "farm_id", "value": "north"}
    of_back = {**TAKEN, "value": "sent back"}
    _, rows = answered(spec(weight("median", filters=[of_north]), middle, weight("sum")))
    assert rows == [(2000, None, None)]
    # Beside others by a farm: of all its loads, of those taken, of those sent back (none of the
    # south's, no value missing and none there), and of what is known of it.
    known = weight("median", label="known", when_missing=None)
    taken = weight("median", label="taken", filters=[TAKEN])
    back = weight("median", label="back", filters=[of_back])
    count = {"table": "yard.loads", "aggregation": "count", "label": "loads"}
    by_farm = {"dimensions": [FARM], "filters": []}
    _, rows = answered(spec(count, middle, known, taken, back, **by_farm))
    assert [(k, n, *(plain(v) for v in more)) for k, n, *more in rows] == [
        ("north", 3, None, 2000.0, 2000.0, None),
        ("south", 2, None, 3000.0, None, None),
    ]
    half = {"label": "over", "derive": {"op": "ratio", "of": 1, "other": 0}}
    _, rows = answered(spec(count, middle, half, dimensions=[FARM]))
    assert [(k, r) for k, _, _, r in rows] == [("north", 1000.0), ("south", None)]


def test_a_ratio_and_a_difference_of_it_are_empty_where_it_is():
    price = {"table": "yard.loads", "column": "price", "aggregation": "sum", "label": "price"}
    ratio = {"label": "a gram", "derive": {"op": "ratio", "of": 1, "other": 0}}
    left = {"label": "less", "derive": {"op": "difference", "of": 1, "other": 0}}
    _, rows = answered(spec(weight(), price, ratio, left, dimensions=[FARM]))
    assert [(k, plain(w), plain(p), r and round(r, 6), plain(d)) for k, w, p, r, d in rows] == [
        ("north", 4000.0, 16.0, 0.004, -3984.0),
        ("south", None, 13.0, None, None),
    ]
    _, rows = answered(spec(weight(), price, ratio))
    assert [(w, plain(p), r) for w, p, r in rows] == [(None, 29.0, None)]


def test_a_number_computed_on_the_row_is_missing_where_what_it_reads_is():
    kilos = {
        "op": "/",
        "left": {"column": {"table": "yard.loads", "column": "grams"}},
        "right": {"number": 1000},
    }
    figure = weight(column=None, expression=kilos)
    _, rows = answered(spec(figure, dimensions=[FARM]))
    assert [(k, plain(v)) for k, v in rows] == [("north", 4.0), ("south", None)]
    # Of an inner result: each farm's load first, then the region's from them.
    inner = {
        "measures": [weight()],
        "dimensions": [FARM, {"table": "yard.farms", "column": "region", "label": "region"}],
        "filters": [TAKEN],
    }
    total = {"table": "over", "column": "m0", "aggregation": "sum", "label": "all"}
    asked = {"over": inner, "filters": [], "period": JULY}
    _, rows = answered(spec({**total, "when_missing": "unknown"}, **asked))
    assert rows == [(None,)]
    _, rows = answered(spec(total, **asked))
    assert rows == [(4000,)]


def test_the_group_is_placed_nowhere_and_kept_by_no_comparison():
    place = {"label": "place", "derive": {"op": "rank", "of": 0, "lowest": False}}
    _, rows = answered(spec(weight(), place, dimensions=[FARM]))
    assert rows == [("north", 4000, 1), ("south", None, None)]
    kept = [{"measure": 0, "op": "<", "value": 100000}]
    _, rows = answered(spec(weight(), dimensions=[FARM], compare=kept))
    assert rows == [("north", 4000)]


@pytest.mark.parametrize("op", ["share", "running_total"])
def test_what_is_unknown_adds_up_to_nothing(op):
    figure = {"label": "of all", "derive": {"op": op, "of": 0}}
    by = [FARM] if op == "share" else [{**FARM, "column": "came_on", "time_grain": "day"}]
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(KNOWN, spec(weight(), figure, dimensions=by), today_is=T)
    assert refused.value.code == "derive.not_additive"
    assert differ(KNOWN, spec(weight(), figure, dimensions=by), ROWS).kind == "refused_both"


@pytest.mark.parametrize(
    "fields",
    [
        {"aggregation": "count", "column": "grams"},
        {"aggregation": "count_distinct", "column": "farm_id"},
        {"aggregation": "first", "by": "came_on"},
        {
            "aggregation": "avg",
            "column": None,
            "expression": {"column": {"table": "yard.loads", "column": "grams"}},
            "denominator_scope": "all_rows",
        },
    ],
)
def test_a_figure_of_another_kind_goes_to_another_path(fields):
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(KNOWN, spec(weight(**fields)), today_is=T)
    assert refused.value.code == "plan.unplanned"
    assert refused.value.params == {"field": "measures[0].when_missing"}


def test_a_count_of_rows_has_no_value_to_be_missing():
    """A farm's loads are as many, weighed or not. Said of the count beside the weight too, the
    question was left to another path for a rule that asks nothing of it."""
    loads = weight("count", column=None, label="loads")
    planned, rows = answered(spec(weight("avg"), loads, dimensions=[FARM]))
    assert [(k, plain(v), n) for k, v, n in rows] == [("north", 2000.0, 2), ("south", None, 2)]
    said = [n.params for n in planned.notes if n.code == "measure.when_missing"]
    assert said == [{"measure": "avg"}]
    # It is known in every group, so what adds the groups up is too.
    share = {"label": "share", "derive": {"op": "share", "of": 0}}
    _, rows = answered(spec(loads, share, dimensions=[FARM]))
    assert [(k, n, plain(v)) for k, n, v in rows] == [("north", 2, 0.5), ("south", 2, 0.5)]
    # A registered count is no other: of its own conditions, or over another figure as before.
    came = MetricKnowledge(
        id="yard.loads.loads",
        name="loads",
        label="loads",
        table="yard.loads",
        aggregation="count",
        target_column=None,
        time_column="came_on",
    )
    known = snapshot(KNOWN.tables, KNOWN.joins, [came])
    asked = {"metric": came.id, "label": "loads", "when_missing": "unknown"}
    planned = compile_plan(known, spec(asked), today_is=T)
    assert answer_rows(planned, _ran(loaded(known, ROWS), planned.sql))[0] == [(4,)]
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(known, spec({**asked, "divide_by": came.id}), today_is=T)
    assert refused.value.params == {"field": "measures[0].when_missing"}


def test_a_ratio_to_another_table_s_figure_goes_to_another_path():
    """What is weighed over how many farms there are: only the loads' rows would be asked
    for their weights, as of a ratio within one table."""
    grams = MetricKnowledge(
        id="yard.loads.grams",
        name="grams",
        label="grams",
        table="yard.loads",
        aggregation="sum",
        target_column="grams",
        time_column="came_on",
    )
    farms = MetricKnowledge(
        id="yard.farms.farms",
        name="farms",
        label="farms",
        table="yard.farms",
        aggregation="count_distinct",
        target_column="farm_id",
        time_column=None,
    )
    known = snapshot(KNOWN.tables, KNOWN.joins, [grams, farms])
    region = {"table": "yard.farms", "column": "region", "label": "region"}
    each = {"metric": grams.id, "divide_by": farms.id, "label": "grams a farm"}
    asked = {"dimensions": [region], "filters": [], "period": None}
    compile_plan(known, spec(each, **asked), today_is=T)
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(known, spec({**each, "when_missing": "unknown"}, **asked), today_is=T)
    assert refused.value.code == "plan.unplanned"
    assert refused.value.params == {"field": "measures[0].when_missing"}


def test_what_the_writer_could_only_leave_out_is_answered_by_a_later_path():
    from core.query.answer import _compiled

    def handed_on(measure: dict) -> bool:
        made = _compiled(KNOWN, spec(measure), "", T)
        assert made.ready is None and made.refusal is not None
        return made.ended

    assert handed_on(weight("count"))
    # A refusal that says what to write is read again (a sum of a text).
    assert not handed_on(weight(column="state", when_missing=None))


def test_two_figures_of_a_group_added_are_empty_with_it():
    price = {"table": "yard.loads", "column": "price", "aggregation": "sum", "label": "price"}
    both = {"label": "both", "derive": {"op": "sum", "of": 0, "other": 1}}
    _, rows = answered(spec(weight(), price, both, dimensions=[FARM]))
    assert [(k, plain(v)) for k, _, _, v in rows] == [("north", 4016.0), ("south", None)]


def test_what_adds_the_groups_up_is_refused_whichever_of_its_figures_does_not_add():
    """A sum of two figures reads both; a ratio and a difference read them of one group."""
    loads = {"table": "yard.loads", "aggregation": "count", "label": "loads"}
    mean = weight("avg", when_missing=None)

    def made(op: str, **fields: object) -> dict:
        return {"label": op, "derive": {"op": op, **fields}}

    def told(*made_of: dict) -> tuple[str, object]:
        with pytest.raises(PlanRefusal) as refused:
            compile_plan(KNOWN, spec(loads, mean, *made_of, dimensions=[FARM]), today_is=T)
        return refused.value.code, refused.value.params["of"]

    assert told(made("sum", of=0, other=1)) == ("derive.not_additive", "avg")
    assert told(made("sum", of=1, other=0)) == ("derive.not_additive", "avg")
    # Whatever stands before it.
    ratio, share = made("ratio", of=0, other=1), made("share", of=1)
    assert told(ratio, share) == ("derive.not_additive", "avg")
    assert told(made("share", of=0), share) == ("derive.not_additive", "avg")
    _, rows = answered(spec(loads, mean, ratio, dimensions=[FARM]))
    assert [(k, plain(n), round(plain(v), 6)) for k, n, _, v in rows] == [
        ("north", 2.0, 0.001),
        ("south", 2.0, round(2 / 3000, 6)),
    ]


def test_a_figure_made_of_others_takes_no_such_rule_of_its_own():
    price = {"table": "yard.loads", "column": "price", "aggregation": "sum", "label": "price"}
    made = {"label": "left", "derive": {"op": "difference", "of": 0, "other": 1}}
    with pytest.raises(PlanRefusal) as refused:
        usual = weight(when_missing=None)
        compile_plan(KNOWN, spec(usual, price, {**made, "when_missing": "unknown"}), today_is=T)
    assert "when_missing" in str(refused.value.params)
