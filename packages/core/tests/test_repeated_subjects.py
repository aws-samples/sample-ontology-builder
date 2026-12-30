"""A question asking a document's average for groups whose rows repeat its subjects: counted
as the owner decided, whatever else it asks of the groups (query/document_pairs.py,
query/plan/repeats.py)."""

import json
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError
from test_document_pairs import decision, review_example
from test_query_semantics import column, join, run, table

from core.knowledge.document_definitions import DocumentDefinition, for_questions
from core.knowledge.model import TermKnowledge, TermRef
from core.query.calculation_review import questions, wordings
from core.query.default_filter import with_default_filters
from core.query.document_held import document_id
from core.query.document_pairs import (
    how_counted,
    linked_average,
    paired_request,
    repeat_notes,
)
from core.query.held import HeldDefinition
from core.query.plan import PlanRefusal, compile_plan
from core.query.plan.errors import Unsupported
from core.query.plan.held import placed
from core.query.plan.repeats import counted_once
from core.query.spec import (
    ColumnRef,
    Condition,
    ConditionTree,
    Derived,
    Dimension,
    Expression,
    GivenColumn,
    GivenIn,
    InnerQuery,
    LabelBranch,
    Labels,
    Measure,
    MeasureCompare,
    Narrowed,
    Period,
    QuerySpec,
    RelativePeriod,
    Repeats,
    RowsIn,
    Sort,
    Top,
    TopPerGroup,
    Window,
)

# Item b is in warehouse x twice: once a warehouse, x is (2 + 8) / 2; at each link, (2 + 8 + 8) / 3.
ROWS = {
    "shop.items": [("a", 2, "tools"), ("b", 8, "toys"), ("c", None, "toys"), ("e", 4, "tools")],
    "shop.stock": [
        ("a", "x", 0, "1"),
        ("b", "x", 1, "2"),
        ("b", "x", 2, "3"),
        ("c", "z", 1, "4"),
        ("e", "y", 1, "5"),
    ],
    "shop.registry": [("a",), ("b",), ("c",), ("e",)],
    "shop.warehouses": [("x", "Xi", "n"), ("y", "Yin", "n"), ("z", "Zed", "s")],
}
LINK = Dimension(table="shop.stock", column="location", label="Warehouse")
KEY = Dimension(table="shop.warehouses", column="id", label="Warehouse")
NAME = Dimension(table="shop.warehouses", column="title", label="Warehouse")
KIND = Dimension(table="shop.items", column="kind", label="Kind")
LINKS = Measure(table="shop.stock", aggregation="count", label="Links")
ITEMS = Measure(table="shop.items", aggregation="count", label="Items")
AT_X = Condition(table="shop.warehouses", column="title", op="=", value="Xi")
UNITS_IN_ANOTHER = Dimension(
    table="shop.stock",
    column="units",
    label="U",
    given_in=GivenIn(columns=[GivenColumn(table="shop.stock", column="units")], op="/", by=100),
)


def decided(policy="once"):
    view, d = review_example()
    view.tables[0].columns.append(column("kind", "string", "dimension"))
    warehouses = view.tables[-1]
    warehouses.columns += [
        column("title", "string", "dimension"),
        column("region", "string", "dimension"),
    ]
    warehouses.names = {"id": "title"}
    d._weight = decision(view, d, policy)
    view._document_definitions = [d]
    held = HeldDefinition.model_validate(d.calculation.held)
    return view, d, {held.id: held}


def value(held):
    return Measure(definition=next(iter(held)), label="Value")


def asked(held, **fields):
    return QuerySpec(answerable=True, **{"measures": [value(held)], **fields})


def expanded(view, spec, held):
    return placed(*paired_request(view, spec, held)).spec


@pytest.mark.parametrize(
    "fields, once, each",
    [
        pytest.param(
            {"dimensions": [LINK]},
            [("x", 5), ("y", 4), ("z", None)],
            [("x", 6), ("y", 4), ("z", None)],
            id="each_group",
        ),
        pytest.param(
            {"dimensions": [KEY]},
            [("x", "Xi", 5), ("y", "Yin", 4), ("z", "Zed", None)],
            [("x", "Xi", 6), ("y", "Yin", 4), ("z", "Zed", None)],
            id="by_the_groups_own_key",
        ),
        pytest.param(
            {"dimensions": [NAME]},
            [("Xi", 5), ("Yin", 4), ("Zed", None)],
            [("Xi", 6), ("Yin", 4), ("Zed", None)],
            id="by_its_name",
        ),
        pytest.param(
            {"dimensions": [LINK], "sort": Sort(measure=0, lowest=True)},
            [("y", 4), ("x", 5), ("z", None)],
            [("y", 4), ("x", 6), ("z", None)],
            id="in_order",
        ),
        pytest.param(
            {"dimensions": [LINK], "top": Top(n=1)}, [("x", 5)], [("x", 6)], id="the_highest"
        ),
        pytest.param(
            {"dimensions": [LINK], "top": Top(n=1), "offset": 1},
            [("y", 4)],
            [("y", 4)],
            id="the_second",
        ),
        pytest.param(
            {"dimensions": [LINK], "compare": [MeasureCompare(measure=0, op=">=", value=5)]},
            [("x", 5)],
            [("x", 6)],
            id="over_a_number",
        ),
        pytest.param({"filters": [AT_X]}, [(5,)], [(6,)], id="one_group"),
        pytest.param(
            {
                "dimensions": [LINK],
                "filters": [Condition(table="shop.items", column="value", op=">", value="3")],
            },
            [("x", 8), ("y", 4)],
            [("x", 8), ("y", 4)],
            id="of_some_subjects",
        ),
        pytest.param(
            {
                "dimensions": [NAME],
                "filters": [Condition(table="shop.warehouses", column="region", op="=", value="n")],
            },
            [("Xi", 5), ("Yin", 4)],
            [("Xi", 6), ("Yin", 4)],
            id="of_some_groups",
        ),
        pytest.param(
            {"dimensions": [LINK, KIND]},
            [("x", "toys", 8), ("y", "tools", 4), ("x", "tools", 2), ("z", "toys", None)],
            [("x", "toys", 8), ("y", "tools", 4), ("x", "tools", 2), ("z", "toys", None)],
            id="by_a_kind_of_subject_too",
        ),
    ],
)
def test_the_groups_are_counted_as_decided_whatever_the_question_asks_of_them(fields, once, each):
    for policy, expected in (("once", once), ("each", each)):
        view, _, held = decided(policy)
        spec = expanded(view, asked(held, **fields), held)
        assert run(view, spec, ROWS) == expected
        # Kept, it is read again as it was.
        assert expanded(view, spec, held) == spec


def test_how_many_links_and_subjects_a_group_has_stand_beside_its_average():
    ratio = Measure(label="Per link", derive=Derived(op="ratio", of=0, other=1))
    place = Measure(label="Place", derive=Derived(op="rank", of=0, lowest=False))
    for policy, average in (("once", 5), ("each", 6)):
        view, _, held = decided(policy)
        measures = [value(held), LINKS, ITEMS, ratio, place]
        spec = asked(held, measures=measures, dimensions=[LINK], sort=Sort(measure=1))
        rows = run(view, expanded(view, spec, held), ROWS)
        assert rows[0][:4] == ("x", average, 3, 2) and rows[0][5] == 1
        assert float(rows[0][4]) == pytest.approx(average / 3)
        # A figure named by its place stays that figure.
        first = asked(
            held, measures=[LINKS, value(held)], dimensions=[LINK], top=Top(n=1, measure=1)
        )
        assert run(view, expanded(view, first, held), ROWS) == [("x", 3, average)]


def test_the_first_groups_of_each_region():
    region = Dimension(table="shop.warehouses", column="region", label="Region")
    view, _, held = decided()
    spec = asked(held, dimensions=[region, NAME], top_per_group=TopPerGroup(dimension=0, n=1))
    assert run(view, expanded(view, spec, held), ROWS) == [("n", "Xi", 5), ("s", "Zed", None)]


@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"dimensions": [KIND]},
        {"dimensions": [Dimension(table="shop.warehouses", column="region", label="Region")]},
        {"filters": [Condition(table="shop.warehouses", column="title", op="!=", value="Xi")]},
        {
            "filters": [
                Condition(table="shop.warehouses", column="title", op="in", value=["Xi", "Yin"])
            ]
        },
    ],
)
def test_a_breakdown_nobody_decided_is_the_documents_own_average(fields):
    view, _, held = decided()
    spec = asked(held, **fields)
    assert paired_request(view, spec, held) == (spec, held)


def test_a_group_reached_by_another_relationship_is_not_the_one_decided():
    view, d, held = decided()
    chosen = LINK.model_copy(update={"table": "shop.warehouses", "column": "id"})
    chosen.via = [d._weight.route.relation]
    spec = asked(held, dimensions=[chosen])
    assert paired_request(view, spec, held)[1] is held


@pytest.mark.parametrize(
    "fields",
    [
        # Which date the period is of was not said, and the item has one of its own.
        {"period": Period(start="2026-07-01", end="2026-07-31")},
        {"period_relative": RelativePeriod(relative="last_month")},
        {"rows_in": [RowsIn(table="shop.registry")]},
        # A figure of the items' own rows, repeated by the links as nobody said.
        {
            "measures": [
                "value",
                Measure(table="shop.items", aggregation="max", column="value", label="M"),
            ]
        },
    ],
)
def test_what_nobody_settled_beside_the_groups_goes_to_a_later_path(fields):
    view, _, held = decided()
    view.tables[0].columns.append(column("made", "date", "time"))
    if "measures" in fields:
        fields = {"measures": [value(held), fields["measures"][1]]}
    with pytest.raises(Unsupported) as refused:
        paired_request(view, asked(held, dimensions=[LINK], **fields), held)
    assert refused.value.code == "plan.unplanned"
    assert refused.value.params["field"] == "measures[0].repeats"


def _marked(view, *marks: str) -> dict:
    """ROWS with one more column of the items: the mark of b, and of the rest."""
    return ROWS | {"shop.items": [(*r, marks[r[0] != "b"]) for r in ROWS["shop.items"]]}


@pytest.mark.parametrize("policy", ["once", "each"])
def test_an_asker_s_own_items_are_the_ones_averaged_at_each_warehouse(policy):
    """The default filter holds the item each stock row reads its value of, as it holds the
    items of the document's own average: another customer's was averaged in, saying nothing."""
    ours = TermKnowledge(
        term="our company",
        meaning="our own items",
        refers=[TermRef(table="shop.items", column="owner", values=["c1"])],
        default_filter=True,
        source="t",
        added_by="u",
        added_at=datetime.now(UTC),
    )
    view, _, held = decided(policy)
    view.tables[0].columns.append(column("owner", "string", "identifier"))
    view.terms.append(ours)
    rows = _marked(view, "c2", "c1")
    spec = with_default_filters(view, expanded(view, asked(held, dimensions=[LINK]), held), "")
    assert spec.defaulted == ["our company"]
    assert run(view, spec, rows) == [("y", 4), ("x", 2), ("z", None)]
    # So of any number a counted row reads of another table's.
    worth = Expression(column=ColumnRef(table="shop.items", column="value"))
    total = Measure(table="shop.stock", aggregation="sum", expression=worth, label="Worth")
    spec = with_default_filters(view, asked(held, measures=[total]), "")
    assert run(view, spec, rows) == [(6,)]


@pytest.mark.parametrize("policy", ["once", "each"])
def test_a_rule_about_the_subjects_rows_alone_is_left_to_a_path_applying_it(policy):
    """An item's cancelled entry is in no average of the items; the stock naming the item is
    not left out by it (rule_scope), so its value was averaged at each warehouse."""
    view, _, held = decided(policy)
    items = view.tables[0]
    items.columns.append(column("gone", "string", "code", excludes_rows_when="Y"))
    rows = _marked(view, "Y", "N")
    grouped = asked(held, dimensions=[LINK])
    items.role = "event"
    with pytest.raises(Unsupported) as refused:
        paired_request(view, grouped, held)
    assert (refused.value.code, refused.value.params) == (
        "plan.unplanned",
        {"field": "measures[0].repeats"},
    )
    assert run(view, expanded(view, asked(held), held), rows) == [(3,)]
    # A rule about the item itself leaves its stock out too.
    items.role = "dimension"
    without = [("y", 4), ("x", 2), ("z", None)]
    assert run(view, expanded(view, grouped, held), rows) == without
    # Beside it, one more about its rows alone.
    items.columns.append(
        column("void", "string", "code", excludes_rows_when="Y", exclusion_scope="row")
    )
    with pytest.raises(Unsupported):
        paired_request(view, grouped, held)


def test_a_rule_of_what_the_subject_refers_to_is_the_links_too():
    view, _, held = decided()
    items = view.tables[0]
    items.columns.append(column("maker", "string", "identifier"))
    makers = table(
        "shop.makers",
        [
            column("maker", "string", "identifier"),
            column("closed", "string", "code", excludes_rows_when="Y"),
        ],
        role="dimension",
        key_columns=["maker"],
        key_verified=True,
    )
    view.tables.append(makers)
    view.joins.append(join("shop.items", "shop.makers", ("maker", "maker")))
    rows = _marked(view, "m2", "m1") | {"shop.makers": [("m1", "N"), ("m2", "Y")]}
    spec = expanded(view, asked(held, dimensions=[LINK]), held)
    assert run(view, spec, rows) == [("y", 4), ("x", 2), ("z", None)]


@pytest.mark.parametrize("policy", ["once", "each"])
def test_rows_picked_one_by_one_are_the_subjects_never_its_links(policy):
    view, _, held = decided(policy)
    with pytest.raises(Unsupported):
        paired_request(view, asked(held, dimensions=[LINK], top=Top(n=1, rows=True)), held)


TOOLS = Condition(table="shop.items", column="kind", op="=", value="tools")


def beside(held, **said):
    """The average with what the question says of its rows alone."""
    return value(held).model_copy(update=said)


def test_a_condition_said_beside_the_average_alone_keeps_its_subjects():
    rows = ROWS | {
        "shop.items": [("a", 2, "tools"), ("b", 8, "tools"), ("d", 100, "toys")],
        "shop.stock": [
            ("a", "x", 0, "1"),
            ("b", "x", 1, "2"),
            ("b", "x", 2, "3"),
            ("d", "x", 1, "4"),
        ],
    }
    view, _, held = decided("each")
    spec = asked(held, measures=[LINKS, beside(held, filters=[TOOLS])], dimensions=[LINK])
    found = expanded(view, spec, held)
    assert run(view, found, rows) == [("x", 4, 6)]
    # Reached as the question's own conditions are, and read again as it was.
    assert found.measures[1].filters[0].via == found.measures[1].expression.column.via
    assert expanded(view, found, held) == found
    # Once a group, two aggregations do not tell some of the rows: never every item's average.
    view, _, held = decided("once")
    with pytest.raises(Unsupported) as refused:
        compile_plan(view, expanded(view, spec, held))
    assert refused.value.params == {"field": "measures[1].repeats"}


def test_a_label_of_the_subjects_is_read_on_the_rows_the_average_counts():
    view, _, held = decided("each")
    sort = Dimension(
        table="shop.items",
        labels=Labels(branches=[LabelBranch(when=TOOLS, label="Tool")], otherwise="Other"),
        label="Sort",
    )
    found = expanded(view, asked(held, dimensions=[LINK, sort]), held)
    assert [d.table for d in found.dimensions] == ["shop.stock", "shop.stock"]
    assert sorted(run(view, found, ROWS)) == [
        ("x", "Other", 8),
        ("x", "Tool", 2),
        ("y", "Tool", 4),
        ("z", "Other", None),
    ]


def test_the_average_of_one_group_said_beside_it_is_counted_as_decided():
    view, _, held = decided("each")
    spec = asked(held, measures=[beside(held, filters=[AT_X])])
    assert run(view, expanded(view, spec, held), ROWS) == [(6,)]
    for policy in ("once", "each"):
        # Beside the average of every item, the definition would be counted two ways.
        view, _, held = decided(policy)
        assert paired_request(view, spec, held)[1] != held
        two = asked(held, measures=[value(held), beside(held, filters=[AT_X])])
        with pytest.raises(Unsupported) as refused:
            paired_request(view, two, held)
        assert refused.value.params == {"field": "measures[0].repeats"}


@pytest.mark.parametrize(
    "said",
    [
        {"rows_in": [RowsIn(table="shop.registry")]},
        {
            "window": Window(
                column=ColumnRef(table="shop.stock", column="moved"),
                anchor=ColumnRef(table="shop.items", column="made"),
                start_days=0,
                end_days=7,
            )
        },
    ],
)
def test_rows_picked_by_the_subject_beside_the_average_are_not_its_links(said):
    for policy in ("once", "each"):
        view, _, held = decided(policy)
        spec = asked(held, measures=[beside(held, **said)], dimensions=[LINK])
        with pytest.raises(Unsupported) as refused:
            paired_request(view, spec, held)
        assert refused.value.params == {"field": "measures[0].repeats"}


def test_a_condition_said_beside_the_average_is_the_subjects_again_with_no_group_asked():
    view, d, held = decided()
    through = TOOLS.model_copy(update={"via": [d._weight.route.relation]})
    spec = asked(held, measures=[beside(held, filters=[through]), LINKS], dimensions=[KIND])
    found, same = paired_request(view, spec, held)
    assert same is held and found.measures == [beside(held, filters=[TOOLS]), LINKS]
    # Another figure's conditions are of its own rows, as written.
    links = LINKS.model_copy(update={"filters": [through]})
    spec = asked(held, measures=[value(held), links], dimensions=[KIND])
    assert paired_request(view, spec, held)[0] == spec
    # An inner query's too, the question over it as it is.
    most = Measure(table="over", aggregation="max", column="m0", label="Most")
    inner = InnerQuery(measures=[beside(held, filters=[through])], dimensions=[KIND])
    spec = QuerySpec(answerable=True, over=inner, measures=[most])
    found, _ = paired_request(view, spec, held)
    assert found.measures == [most]
    assert found.over == inner.model_copy(update={"measures": [beside(held, filters=[TOOLS])]})


def test_what_a_repeated_subject_weighs_is_never_the_models_to_write():
    measure = {"table": "shop.stock", "aggregation": "avg", "column": "units", "label": "Units"}
    written = {
        "answerable": True,
        "measures": [measure | {"repeats": {"subject": "item", "count": "once"}}],
    }
    assert QuerySpec.model_validate(written).measures[0].repeats
    with pytest.raises(ValidationError, match="server-issued"):
        QuerySpec.model_validate(written, context={"model": True})
    assert "epeats" not in json.dumps(QuerySpec.model_json_schema())


def test_a_period_is_of_the_date_the_question_names_or_the_only_one_there_is():
    view, _, held = decided()
    view.tables[1].columns.append(column("moved", "date", "time"))
    rows = ROWS | {
        "shop.stock": [(*r, f"2026-0{7 if i else 6}-15") for i, r in enumerate(ROWS["shop.stock"])]
    }
    july = {"start": "2026-07-01", "end": "2026-07-31"}
    named = Period(**july, column=ColumnRef(table="shop.stock", column="moved"))
    for period in (Period(**july), named):
        spec = asked(held, dimensions=[LINK], period=period)
        assert dict(run(view, expanded(view, spec, held), rows)) == {"x": 8, "y": 4, "z": None}


@pytest.mark.parametrize(
    "fields",
    [
        {"filters": [ConditionTree(any_of=[AT_X, AT_X.model_copy(update={"value": "Yin"})])]},
        {
            "measures": [
                "value",
                Measure(table="shop.stock", aggregation="sum", column="units", label="U"),
            ]
        },
        {"dimensions": [LINK, Dimension(table="shop.stock", column="units", label="U", bins=[1])]},
        {"dimensions": [LINK, UNITS_IN_ANOTHER]},
    ],
)
def test_a_shape_two_aggregations_do_not_tell_is_not_planned(fields):
    """At each link they are a plain average's; once a group, never counted another way."""
    for policy in ("once", "each"):
        view, _, held = decided(policy)
        spec = {"dimensions": [LINK], **fields}
        if "measures" in fields:
            spec["measures"] = [value(held), fields["measures"][1]]
        placed_spec = expanded(view, asked(held, **spec), held)
        if policy == "each":
            assert compile_plan(view, placed_spec).sql
            continue
        with pytest.raises(PlanRefusal) as refused:
            compile_plan(view, placed_spec)
        assert refused.value.code == "plan.unplanned"
        assert refused.value.params["field"].endswith(".repeats")


def test_the_mean_of_the_groups_averages():
    view, _, held = decided("each")
    mean = Measure(table="over", column="m0", aggregation="avg", label="Mean")
    spec = QuerySpec(
        answerable=True,
        over=InnerQuery(measures=[value(held)], dimensions=[LINK]),
        measures=[mean],
    )
    assert run(view, expanded(view, spec, held), ROWS) == [(5,)]
    view, _, held = decided("once")
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(view, expanded(view, spec, held))
    assert refused.value.code == "plan.unplanned"


def test_a_table_both_the_subject_and_the_group_reach_is_not_chosen_between():
    from test_query_semantics import join, table

    view, _, held = decided()
    countries = table(
        "shop.countries",
        [column("code", "string", "identifier"), column("name", "string", "dimension")],
        key_columns=["code"],
        key_verified=True,
    )
    view.tables.append(countries)
    view.tables[0].columns.append(column("made_in", "string", "identifier"))
    view.joins.append(join("shop.items", countries.id, ("made_in", "code")))
    country = Dimension(table=countries.id, column="name", label="Country")
    spec = asked(held, dimensions=[LINK, country])
    found, _ = paired_request(view, spec, held)
    assert found.dimensions[1].via == ["shop.stock->shop.items", "shop.items->shop.countries"]
    # The subject's, where the question says which.
    said = country.model_copy(update={"via": ["shop.items->shop.countries"]})
    again, _ = paired_request(view, asked(held, dimensions=[LINK, said]), held)
    assert again.dimensions == found.dimensions
    view.tables[3].columns.append(column("country", "string", "identifier"))
    view.joins.append(join("shop.warehouses", countries.id, ("country", "code")))
    with pytest.raises(Unsupported):
        paired_request(view, spec, held)


def test_a_follow_up_by_something_else_reads_the_subject_again():
    view, _, held = decided()
    kind = Condition(table="shop.items", column="kind", op="=", value="toys")
    by_group = expanded(view, asked(held, dimensions=[LINK], filters=[kind]), held)
    assert by_group.filters[0].via == ["shop.stock->shop.items"]
    changed = by_group.model_copy(update={"dimensions": [KIND]})
    assert run(view, expanded(view, changed, held), ROWS) == [("toys", 8)]


def test_a_decision_changed_is_said_and_counted_as_it_is_now():
    view, d, held = decided("once")
    spec = asked(held, dimensions=[LINK], top=Top(n=1))
    kept = expanded(view, spec, held)
    d._weight = decision(view, d, "each")
    again = placed(*paired_request(view, kept, held))
    assert [n.code for n in again.notes] == ["held.changed"]
    assert run(view, again.spec, ROWS) == [("x", 6)]


def test_an_answer_says_how_a_repeated_subject_was_counted_and_who_decided():
    for policy, times in (("once", "한 번만"), ("each", "있는 횟수만큼")):
        view, _, held = decided(policy)
        (said,) = repeat_notes(view, expanded(view, asked(held, dimensions=[LINK]), held))
        assert said.code == f"figure.repeated_{policy}"
        assert times in said.text and said.text.endswith("담당자가 정한 기준입니다.")
        assert "Warehouse" in said.text and "item" in said.text
        assert not repeat_notes(view, expanded(view, asked(held), held))
    assert repeat_notes(view, None) == []


def test_a_later_path_is_told_what_was_decided():
    from core.query.definition_choice import document_term

    view, d, _ = decided("once")
    term = document_term(view, d, added_by="user", at=view.created_at, said="Approved")
    said = how_counted(view, term, lambda table, name: f"{table}.{name}")
    assert "shop.stock.location" in said and "shop.stock.item" in said and "once" in said
    d._weight = decision(view, d, "each")
    assert "every row" in how_counted(view, term, lambda table, name: name)
    d._weight = None
    assert how_counted(view, term, lambda table, name: name) == ""


# What a decision holds of (query/calculation_review.py).


def listed(view, d, choice):
    """The registry's list: the definition, and the decision beside it."""
    carrier = DocumentDefinition(word=d.word, meaning="", document_id=d.document_id)
    carrier._decided = choice
    return for_questions(view, [d, carrier])


def test_a_decision_holds_through_versions_and_analyses_not_through_other_words():
    view, d, _ = decided()
    choice = d._weight
    d._weight = None
    assert [x._weight for x in listed(view, d, choice)] == [choice]
    # Other knowledge published, or the document analysed again.
    later = view.model_copy(update={"version": 7})
    read_again = d.model_copy(update={"candidate_id": "other", "citations": ["document:guide:2"]})
    assert [x._weight for x in listed(later, read_again, choice)] == [choice]
    # Told in other words, the sentences it quotes the same; or the other way about.
    for told in ({"meaning": "Another telling."}, {"quotes": ["Another warehouse product."]}):
        assert listed(view, d.model_copy(update=told), choice)[0]._weight == choice
    # Neither: the definition stays, undecided.
    both = {"meaning": "Another telling.", "quotes": ["Another warehouse product."]}
    (undecided,) = listed(view, d.model_copy(update=both), choice)
    assert undecided._weight is None and undecided.word == d.word


@pytest.mark.parametrize("hidden", ["shop.warehouses", "shop.stock"])
def test_a_reader_not_shown_the_groups_has_the_definition_undecided(hidden):
    view, d, _ = decided()
    choice, d._weight = d._weight, None
    narrowed = view.model_copy(
        update={
            "tables": [t for t in view.tables if t.id != hidden],
            "joins": [j for j in view.joins if hidden not in (j.child_table, j.parent_table)],
        }
    )
    (found,) = listed(narrowed, d, choice)
    assert found._weight is None and found.calculation == d.calculation


@pytest.mark.parametrize("change", ["type", "key", "proof", "column"])
def test_a_decision_is_about_the_tables_as_they_were(change):
    view, d, _ = decided()
    choice, d._weight = d._weight, None
    if change == "type":
        view.tables[0].columns[1].type = "decimal(10,2)"
    elif change == "key":
        view.tables[1].key_columns = ["units"]
    elif change == "proof":
        view.joins[-1].verification.child_sampled = True
    else:
        d.calculation.held["measures"][0]["column"] = "kind"
    assert listed(view, d, choice)[0]._weight is None


@pytest.mark.parametrize(
    "warehouse, word, quote, unnamed",
    [
        ("창고", "창고별 평균 상품 가치", "창고에 있는 상품 가치의 평균이다.", "상품의 평균이다."),
        ("倉庫", "倉庫別の平均商品価値", "倉庫にある商品の価値を平均する。", "商品を平均する。"),
    ],
)
def test_a_group_named_with_a_particle_right_after_it_is_asked_about(
    warehouse, word, quote, unnamed
):
    view, d = review_example()
    next(c for c in view.concepts if c.name == "warehouse").label = warehouse
    d.word, d.meaning, d.quotes = word, quote, [quote]
    d.calculation.held.update(id=document_id(d.document_id, word), term=word, words=quote)
    asks = [{"kind": "repeat_weight", "subject": "item", "group": "Warehouse"}]
    assert questions(view, d) == asks
    d._weight = decision(view, d, "once")
    view._document_definitions = [d]
    assert linked_average(view, d, [d]) is not None
    d.quotes = [unnamed]
    assert not questions(view, d)


def test_wordings_are_the_meaning_and_the_quotes_each_apart():
    _, d, _ = decided()
    same = d.model_copy(update={"meaning": f"  {d.meaning.upper()} "})
    assert wordings(same) == wordings(d) and len(wordings(d)) == 2
    assert not set(wordings(d.model_copy(update={"meaning": "x", "quotes": []}))) & set(wordings(d))


ONCE = Repeats(subject="item", count="once")
AVERAGE = Measure(
    table="shop.stock",
    aggregation="avg",
    expression=Expression(column=ColumnRef(table="shop.items", column="value")),
    label="Value",
    decimals=2,
    held="doc:1",
    repeats=ONCE,
)
HOW_MANY = LINKS.model_copy(update={"decimals": 0})
SUBJECTS = Measure(
    table="shop.stock", aggregation="count_distinct", column="item", label="Items", decimals=1
)


def twice(*measures, dimensions=(LINK,), **fields):
    return QuerySpec(
        answerable=True, measures=list(measures), dimensions=list(dimensions), **fields
    )


def test_every_part_of_the_question_has_its_place_in_the_two_aggregations():
    """What keeps rows is the inner question's; how a figure is shown, its order and its first n
    the outer one's, and no inner figure says it is a document's or how it is rounded."""
    moved = Dimension(table="shop.stock", column="moved", label="Month", time_grain="month")
    days = Window(
        column=ColumnRef(table="shop.stock", column="moved"),
        anchor=ColumnRef(table="shop.items", column="made"),
        end_days=90,
    )
    kept = {"windows": [days], "rows_in": [RowsIn(table="shop.registry")]}
    spec = twice(
        AVERAGE, HOW_MANY, SUBJECTS, dimensions=[LINK, moved], filters=[AT_X], top=Top(n=1), **kept
    )
    bare = {"decimals": None, "held": None}
    each = Repeats(subject="item", count="each")
    inner = InnerQuery(
        measures=[
            AVERAGE.model_copy(update=bare | {"repeats": each}),
            HOW_MANY.model_copy(update=bare),
        ],
        dimensions=[LINK, moved, Dimension(table="shop.stock", column="item", label="item")],
        filters=[AT_X],
        **kept,
    )
    outer = [
        ("m0", "avg", "Value", 2),
        ("m1", "sum", "Links", 0),
        ("d2", "count_distinct", "Items", 1),
    ]
    assert counted_once(spec) == QuerySpec(
        answerable=True,
        over=inner,
        measures=[
            Measure(table="over", column=c, aggregation=a, label=label, decimals=decimals)
            for c, a, label, decimals in outer
        ],
        dimensions=[
            Dimension(table="over", column="d0", label="Warehouse"),
            Dimension(table="over", column="d1", label="Month", time_grain="month"),
        ],
        top=Top(n=1),
    )
    plain = twice(HOW_MANY)
    assert counted_once(plain) is plain
    # Nor one its reference said more beside.
    said = {"held": None, "narrowed": Narrowed(tag="doc:1", said={"used_terms": ["new"]})}
    spoken = counted_once(twice(AVERAGE.model_copy(update=said)))
    assert spoken == counted_once(twice(AVERAGE))


def test_a_question_broken_down_by_the_subject_itself_names_it_once():
    by = Dimension(table="shop.stock", column="item", label="Item no")
    got = counted_once(twice(AVERAGE, SUBJECTS, dimensions=[LINK, by]))
    assert got.over.dimensions == [LINK, by]
    assert [m.column for m in got.measures] == ["m0", "d1"]
    assert [(d.column, d.label) for d in got.dimensions] == [("d0", "Warehouse"), ("d1", "Item no")]


@pytest.mark.parametrize(
    "second",
    [
        # Of another subject, of no average, of some of the rows, of another table's rows.
        AVERAGE.model_copy(update={"repeats": Repeats(subject="units", count="once")}),
        AVERAGE.model_copy(update={"aggregation": "sum"}),
        AVERAGE.model_copy(update={"filters": [AT_X]}),
        HOW_MANY.model_copy(update={"filters": [AT_X]}),
        HOW_MANY.model_copy(update={"table": "shop.items"}),
        SUBJECTS.model_copy(update={"column": "location"}),
        SUBJECTS.model_copy(update={"table": "shop.items"}),
    ],
)
def test_a_figure_two_aggregations_do_not_tell_is_never_told_another_way(second):
    with pytest.raises(Unsupported) as refused:
        counted_once(twice(HOW_MANY, AVERAGE, second))
    assert refused.value.params == {"field": "measures[1].repeats"}


@pytest.mark.parametrize("field", ["over", "funnel", "during", "near", "top_share", "records_from"])
def test_another_kind_of_question_is_not_the_two_aggregations(field):
    with pytest.raises(Unsupported):
        counted_once(twice(AVERAGE).model_copy(update={field: True}))


def test_a_repeated_subject_of_an_inner_query_is_left_to_a_later_path_as_it_is_to_be_counted():
    """The refusal names how it counts: told only that something is not planned, the writer
    could leave just that out (answer._kept_whole)."""
    inner = AVERAGE.model_copy(update={"decimals": None, "held": None})
    asked_over = QuerySpec(
        answerable=True,
        over=InnerQuery(measures=[inner], dimensions=[LINK]),
        measures=[Measure(table="over", aggregation="max", column="m0", label="Most")],
    )
    view, _, _ = decided()
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(view, asked_over)
    assert refused.value.code == "plan.unplanned"
    assert refused.value.params["field"].endswith(".repeats")


@pytest.mark.parametrize("field", ["bins", "labels", "rows_in", "membership", "fill"])
def test_a_breakdown_the_outer_question_cannot_read_back_is_not_planned(field):
    made = LINK.model_copy(update={field: True})
    with pytest.raises(Unsupported):
        counted_once(twice(AVERAGE).model_copy(update={"dimensions": [made]}))
