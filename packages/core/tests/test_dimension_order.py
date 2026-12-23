"""Display group keys after selecting the requested population and before the row cap."""

import pytest
from test_plan_order_asked import SHOP, SHOP_ROWS, _asked, run
from test_previous_answer import TODAY, Model

from core.query.dimension_order import requested_dimension_order
from core.query.intent import to_spec, tool_spec
from core.query.plan import PlanRefusal, compile_plan
from core.query.requested_entity import entity_reply_words
from core.query.spec import DimensionOrder, QuerySpec, Sort, Top, TopPerGroup


def test_explicit_sort_comes_from_the_current_clarification_and_survives_storage():
    spec = _asked().model_copy(deep=True)
    spec.dimensions[0].label = "Country"
    model = Model(spec.model_dump(mode="json", exclude_none=True))
    question = "Show revenue by country."
    with entity_reply_words(
        ["Include all rows, and sort the results by country from lowest to highest."],
        question=question,
    ):
        got, _ = to_spec(question, SHOP, model, "fixture", TODAY)
    assert got.dimension_order == DimensionOrder(dimension=0, descending=False)
    saved = QuerySpec.model_validate_json(got.model_dump_json())
    assert [r[0] for r in run(SHOP, saved, SHOP_ROWS)] == ["JP", "KR", "US", None]
    assert "dimension_order" not in str(tool_spec())


def test_dimension_sort_preserves_top_measure_membership():
    given = _asked(top=Top(n=2, measure=2), dimension_order=DimensionOrder(dimension=0))
    assert [r[0] for r in run(SHOP, given, SHOP_ROWS)] == ["US", None]


@pytest.mark.parametrize(
    "words",
    [
        "Do not sort by country ascending.",
        "If useful, sort by country ascending.",
        "Sort by country ascending, then by amount descending.",
        'For example, "sort by country ascending".',
        "Sort by country ascending. Actually, leave the order unchanged.",
    ],
)
def test_ambiguous_or_retracted_order_is_not_applied(words):
    given = _asked().model_copy(deep=True)
    given.dimensions[0].label = "Country"
    assert requested_dimension_order(words, given) is None


def test_additive_edit_retains_only_the_same_dimension_and_new_measure_sort_wins():
    old = _asked(dimension_order=DimensionOrder(dimension=0, descending=True))
    assert requested_dimension_order("Also show payers.", _asked(), old) == old.dimension_order
    assert requested_dimension_order("Also show payers.", _asked(sort=Sort(measure=1)), old) is None
    assert requested_dimension_order("Show something else.", _asked()) is None


def test_dimension_order_refuses_out_of_range_and_conflicting_saved_fields():
    first = DimensionOrder(dimension=0)
    for spec in (
        _asked(dimension_order=DimensionOrder(dimension=4)),
        _asked(dimension_order=DimensionOrder(dimension=1)),
        _asked(dimension_order=first, sort=Sort(measure=1)),
        _asked(dimension_order=first, top_per_group=TopPerGroup(dimension=0, n=1)),
    ):
        with pytest.raises(PlanRefusal) as error:
            compile_plan(SHOP, spec)
        assert error.value.code == "plan.unplanned"
        assert error.value.params == {"field": "dimension_order"}


def test_explicit_direction_overrides_an_unrequested_measure_sort():
    spec = _asked(sort=Sort(measure=1)).model_copy(deep=True)
    spec.dimensions[0].label = "Country"
    model = Model(spec.model_dump(mode="json", exclude_none=True))
    got, _ = to_spec("Sort by country descending.", SHOP, model, "fixture", TODAY)
    assert got.sort is None
    assert [r[0] for r in run(SHOP, got, SHOP_ROWS)] == ["US", "KR", "JP", None]


def test_ambiguous_display_labels_leave_the_original_order_intact():
    given = _asked().model_copy(deep=True)
    given.dimensions[0].label = given.measures[0].label = "Amount"
    assert requested_dimension_order("Sort by amount ascending.", given) is None


@pytest.mark.parametrize(
    ("question", "label", "descending"),
    [
        ("위치 기준 오름차순으로 정렬해 주세요.", "위치", False),
        ("位置の降順で並べ替えてください。", "位置", True),
    ],
)
def test_group_order_in_the_requested_language(question, label, descending):
    spec = _asked().model_copy(deep=True)
    spec.dimensions[0].label = label
    assert requested_dimension_order(question, spec) == DimensionOrder(
        dimension=0, descending=descending
    )


def test_numeric_dimension_order_selects_the_displayed_page_before_truncation():
    from test_query_semantics import column, snapshot, table

    from core.query.spec import ROWS_SHOWN

    source = table("db.readings", [column("position", "bigint", "dimension")])
    known = snapshot([source])
    given = QuerySpec.model_validate(
        {
            "answerable": True,
            "dimensions": [{"table": source.id, "column": "position", "label": "Position"}],
            "measures": [{"table": source.id, "aggregation": "count", "label": "Readings"}],
            "dimension_order": {"dimension": 0, "descending": True},
        }
    )
    data = {source.id: [(n,) for n in range(ROWS_SHOWN + 4)]}
    values = [r[0] for r in run(known, given, data)]
    assert values[:ROWS_SHOWN] == list(range(ROWS_SHOWN + 3, 3, -1))


def test_dimension_sort_preserves_ordered_bins_and_resolves_ties_by_other_groups():
    from test_query_semantics import column, snapshot, table

    source = table(
        "db.readings",
        [column("score", "bigint", "dimension"), column("name", "string", "dimension")],
    )
    spec = QuerySpec.model_validate(
        {
            "answerable": True,
            "dimensions": [
                {"table": source.id, "column": "name", "label": "Name"},
                {"table": source.id, "column": "score", "label": "Band", "bins": [2, 10, 20]},
            ],
            "measures": [{"table": source.id, "aggregation": "count", "label": "Rows"}],
            "dimension_order": {"dimension": 1, "descending": True},
        }
    )
    values = {source.id: [(22, "B"), (22, "A"), (11, "C"), (3, "D"), (0, "E")]}
    assert [r[:2] for r in run(snapshot([source]), spec, values)] == [
        ("A", "≥ 20"),
        ("B", "≥ 20"),
        ("C", "10~20"),
        ("D", "2~10"),
        ("E", "< 2"),
    ]


def test_sort_rejects_a_dimension_absent_from_the_emitted_group_keys():
    from dataclasses import replace

    from core.query.plan.resolve import resolve
    from core.query.plan.single import ordered, part

    spec = _asked().model_copy(update={"measures": _asked().measures[:2]})
    bound = resolve(SHOP, spec, today=TODAY, question=None)
    projection, keys = part(bound)
    assert keys
    with pytest.raises(PlanRefusal) as error:
        ordered(replace(bound, dimension_order=DimensionOrder(dimension=0)), projection, [])
    assert error.value.code == "plan.unplanned"
    assert error.value.params == {"field": "dimension_order"}


@pytest.mark.parametrize(
    ("words", "descending"),
    [
        ("Return only country and revenue, sorted by country.", False),
        ("Show revenue, ordered by country descending.", True),
        ("Sort by country.", False),
    ],
)
def test_returned_dimension_sort_defaults_to_ascending(words, descending):
    given = _asked(sort=Sort(measure=1)).model_copy(deep=True)
    given.dimensions[0].label = "Country"
    model = Model(given.model_dump(mode="json", exclude_none=True))
    got, _ = to_spec(words, SHOP, model, "fixture", TODAY)
    assert got.dimension_order == DimensionOrder(dimension=0, descending=descending)
    assert got.sort is None
    expected = ["US", "KR", "JP", None] if descending else ["JP", "KR", "US", None]
    assert [row[0] for row in run(SHOP, got, SHOP_ROWS)] == expected
