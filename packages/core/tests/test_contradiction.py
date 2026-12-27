"""A contradictory inner query is rejected before it becomes a silent outer zero."""

from datetime import date

import pytest
from test_route_rules import BY_COPY, COUNT, TO_STORE, by_store, rented

from core.query.contradiction import contradiction, in_spec, unnamed
from core.query.plan import PlanRefusal, compile_plan
from core.query.plan.resolve_tables import candidate_paths
from core.query.spec import (
    Condition,
    ConditionTree,
    Dimension,
    InnerQuery,
    Measure,
    QuerySpec,
    RecordSource,
)
from core.tests.test_query_semantics import column, join, run, snapshot, table


def inner_case(second="2026-07-05 09:00:00"):
    events = table(
        "d.events",
        [
            column("id", "string", "identifier"),
            column("seen_at", "timestamp", "time"),
        ],
    )
    known = snapshot([events])
    spec = QuerySpec(
        answerable=True,
        over=InnerQuery(
            measures=[Measure(table=events.id, aggregation="count", label="n")],
            dimensions=[Dimension(table=events.id, column="id", label="id")],
            filters=[
                Condition(table=events.id, column="seen_at", op="in", value=[value])
                for value in ("2026-07-01 00:00:00", second)
            ],
        ),
        measures=[Measure(table="over", aggregation="count", label="groups")],
    )
    return known, spec


def test_distinct_single_value_in_conditions_in_inner_query_are_refused():
    known, spec = inner_case()
    assert in_spec(known, spec) == "d.events.seen_at"
    with pytest.raises(PlanRefusal) as error:
        compile_plan(known, spec, today_is=date(2026, 9, 27))
    assert error.value.code == "spec.contradiction"


def test_in_of_one_value_written_alone_is_that_value_beside_another():
    # A figure's own conditions, `in` of one value not in a list and `=` of another (or two
    # such): refused before SQL, never left to I17 to find in the plan's.
    events = table(
        "d.events",
        [column("id", "string", "identifier"), column("kind", "string", "code", values=["a", "b"])],
    )
    known = snapshot([events])
    for second in ("=", "in"):
        own = [
            Condition(table=events.id, column="kind", op="in", value="a"),
            Condition(table=events.id, column="kind", op=second, value="b"),
        ]
        spec = QuerySpec(
            answerable=True,
            measures=[Measure(table=events.id, aggregation="count", label="n", filters=own)],
        )
        assert in_spec(known, spec) == "d.events.kind"
        with pytest.raises(PlanRefusal) as error:
            compile_plan(known, spec, today_is=date(2026, 9, 27))
        assert error.value.code == "spec.contradiction"


STAFFS_STORE = {"table": "dw.staff", "column": "store_id"}
A_CITY = {"table": "dw.store", "column": "city"}
A_RENTAL = Dimension(table="dw.rental", column="rental_id", label="대여")
GROUPS = Measure(table="over", aggregation="count", label="groups")


def of_two(at, ways):
    """One column asked to equal 1, and 2: each by the relation given, or by none named."""
    return [Condition(**at, op="=", value=v, via=[*way]) for v, way in zip("12", ways, strict=True)]


@pytest.mark.parametrize("asked", ["the question", "a figure", "each"])
@pytest.mark.parametrize("at", [STAFFS_STORE, A_CITY], ids=["one way there", "ways read as one"])
def test_a_column_is_one_whether_its_relation_is_named_or_left_to_the_plan(at, asked):
    """2026-12-26: a store of the staff by the only relation to them, and another that named none:
    the SQL required two values of one column, an internal error."""
    known, _, _ = rented()
    [followed] = candidate_paths(known, "dw.rental", at["table"])
    for ways in (((), followed), (followed, ())):
        one, other = of_two(at, ways)
        held = {"the question": ([one, other], []), "a figure": ([], [one, other])}
        of_all, own = held.get(asked, ([one], [other]))
        spec = by_store(filters=of_all, measures=[COUNT.model_copy(update={"filters": own})])
        assert in_spec(known, spec) == f"{at['table']}.{at['column']}"
        with pytest.raises(PlanRefusal) as error:
            compile_plan(known, spec)
        assert error.value.code == "spec.contradiction"


def test_a_column_by_two_relations_is_two_and_by_one_the_plan_asks_about_is_of_neither():
    told, parted, _ = rented()
    [followed] = candidate_paths(told, "dw.rental", "dw.store")
    [other] = {tuple(TO_STORE), tuple(BY_COPY)} - {followed}
    for known in (told, parted):
        assert in_spec(known, by_store(filters=of_two(A_CITY, (TO_STORE, BY_COPY)))) is None
        assert in_spec(known, by_store(filters=of_two(A_CITY, ((), other)))) is None
    spec = by_store(filters=of_two(A_CITY, ((), followed)))
    assert in_spec(parted, spec) is None
    with pytest.raises(PlanRefusal) as error:
        compile_plan(parted, spec)
    assert error.value.code == "path.ambiguous"


def test_a_relation_named_is_left_out_where_the_plan_follows_that_one_and_no_other():
    told, parted, _ = rented()
    [followed] = candidate_paths(told, "dw.rental", "dw.store")
    [other] = {tuple(TO_STORE), tuple(BY_COPY)} - {followed}
    plain, by_it, by_other = (of_two(A_CITY, (way, way))[0] for way in ((), followed, other))
    each = InnerQuery(measures=[COUNT], dimensions=[A_RENTAL])
    for spec in (by_store(), QuerySpec(answerable=True, over=each, measures=[GROUPS])):
        assert unnamed(told, spec, by_it) == plain == unnamed(told, spec, plain)
        assert unnamed(told, spec, by_other) == by_other
        # The plan would ask which of the two is meant: neither is left out.
        assert (unnamed(parted, spec, by_it), unnamed(parted, spec, by_other)) == (by_it, by_other)


def test_what_a_parent_s_row_is_kept_among_is_of_the_relation_it_is_read_by():
    """One of the stores of each region, kept in no order among those of a city."""
    told, _, _ = rented()
    in_one, in_another = of_two(A_CITY, (TO_STORE, TO_STORE))
    among = in_one.model_copy(update={"via": []})
    kept = {"table": "dw.store", "each": ["region"], "among": [among]}
    for way, at in ((TO_STORE, "dw.store.city"), (BY_COPY, None)):
        one = ConditionTree.model_validate({"one_row": {**kept, "via": way}})
        assert in_spec(told, by_store(filters=[one, in_another])) == at
        assert in_spec(told, by_store(filters=[one, in_one])) is None


def test_a_relation_goes_from_the_rows_counted_or_listed_or_counted_within():
    known, _, _ = rented()
    both, one = of_two(STAFFS_STORE, ((), TO_STORE[:1])), "dw.staff.store_id"
    within = InnerQuery(measures=[COUNT], dimensions=[A_RENTAL], filters=both)
    listed = {"records_from": RecordSource(table="dw.rental"), "dimensions": [A_RENTAL]}
    for spec in (
        by_store(filters=both),
        QuerySpec(answerable=True, filters=both, **listed),
        QuerySpec(answerable=True, over=within, measures=[GROUPS]),
    ):
        assert in_spec(known, spec) == one
    # From the staff themselves none does: beside the rentals, those are held to both.
    staff = COUNT.model_copy(update={"table": "dw.staff"})
    assert in_spec(known, by_store(filters=both, measures=[staff])) is None
    assert in_spec(known, by_store(filters=both, measures=[staff, COUNT])) == one


def _counted(filters, own):
    """The sales of a question's conditions, and those of one figure's own among them."""
    sales = table(
        "d.sales",
        [
            column("id", "string", "identifier"),
            column("amount", "double", "measure"),
            column("asked", "double", "measure"),
            column("kind", "string", "code", values=["a", "b"]),
        ],
    )
    count = {"table": sales.id, "aggregation": "count", "label": "n"}
    asked = {
        "answerable": True,
        "measures": [count, {**count, "label": "own", "filters": own}],
        "filters": filters,
    }
    return snapshot([sales]), QuerySpec.model_validate(asked)


def _is(name, value, op="="):
    return {"table": "d.sales", "column": name, "op": op, "value": value}


def _number(value, op="=", written="value"):
    """The amount compared with a number, written each way there is: its value, or a number
    computed of nothing, on the one side or the other."""
    amount = {"column": {"table": "d.sales", "column": "amount"}}
    said = {
        "value": {"expression": amount, "value": value},
        "right": {"expression": amount, "other": {"number": value}},
        "left": {"expression": {"number": value}, "other": amount},
    }
    return {"compared": {**said[written], "op": op}}


def _as_asked():
    """The amount compared with what was asked for it, a number of the same row."""
    amount, asked = ({"column": {"table": "d.sales", "column": c}} for c in ("amount", "asked"))
    return {"compared": {"expression": amount, "op": "=", "other": asked}}


@pytest.mark.parametrize(
    ("filters", "own", "at"),
    [
        # An alternative of one is that condition.
        ([_is("kind", "a")], [{"any_of": [_is("kind", "b", "in")]}], "d.sales.kind"),
        ([{"any_of": [_is("kind", "a")]}], [_is("kind", "b")], "d.sales.kind"),
        # A column compared with a number is the condition on it, on either side.
        ([_is("amount", "2")], [_number(3)], "d.sales.amount"),
        ([_number(2)], [_number(3, written="left")], "d.sales.amount"),
        ([_number(2)], [_number(3, written="right")], "d.sales.amount"),
        ([_is("amount", "2")], [{"all_of": [_is("kind", "a"), _number(3)]}], "d.sales.amount"),
        ([_is("amount", "2")], [{"any_of": [_number(3)]}], "d.sales.amount"),
        # The same number, another comparison, one of several, or none of them.
        ([_is("amount", "2")], [_number(2.0)], None),
        ([_is("amount", "2")], [_is("amount", "2.0")], None),
        ([_is("amount", "2")], [_number(3, "<")], None),
        ([_is("amount", "2")], [_as_asked()], None),
        ([_is("amount", "2")], [{"any_of": [_number(3), _is("kind", "a")]}], None),
        ([_is("amount", "2")], [{"none_of": [_number(3)]}], None),
        ([_is("kind", "a")], [{"any_of": [_is("kind", "b"), _is("kind", "a")]}], None),
    ],
)
def test_what_a_tree_requires_of_a_column_is_asked_as_the_condition_it_is(filters, own, at):
    known, spec = _counted(filters, own)
    assert in_spec(known, spec) == at
    if at is None:
        assert compile_plan(known, spec, today_is=date(2026, 9, 27)).sql
        return
    with pytest.raises(PlanRefusal) as error:
        compile_plan(known, spec, today_is=date(2026, 9, 27))
    assert error.value.code == "spec.contradiction"


PEOPLE = table(
    "d.people",
    [column("id", "string", "identifier"), column("city", "string", "code")],
    role="dimension",
    key_columns=["id"],
    key_verified=True,
)
VISITS = table(
    "d.visits",
    [
        column("id", "string", "identifier"),
        column("person_id", "string", "identifier"),
        column("kind", "string", "code", values=["a", "b"]),
        column("amount", "double", "measure"),
    ],
    key_columns=["id"],
    key_verified=True,
)
VISITED = snapshot([PEOPLE, VISITS], [join("d.visits", "d.people", ("person_id", "id"))])
PEOPLE_COUNT = {"table": "d.people", "aggregation": "count", "label": "n"}


def _visit(name, value, op="="):
    return {"table": "d.visits", "column": name, "op": op, "value": value}


def _visits(filters, figures=()):
    """The visits some conditions keep, and what figures of them, each of its own, come to."""
    there = {"table": "d.visits", "subject": "d.people", "within": "ever", "filters": filters}
    if figures:
        made = [{"aggregation": "sum", "column": "amount", "filters": own} for own in figures]
        there["having"] = {"aggregation": "made", "op": ">=", "value": 1, "figures": made}
    if len(figures) > 1:
        both = {"op": "+", "left": {"measure": 0}, "right": {"measure": 1}}
        there["having"]["formula"] = both
    return there


def _by_visits(there, asked_of="question"):
    """People by the visits they have, asked of the people counted, of one figure of them, of
    what they are broken down by, or of the people of a question within."""
    by_city = {"table": "d.people", "column": "city", "label": "city"}
    asked = {
        "question": {"measures": [PEOPLE_COUNT], "rows_in": [there]},
        "figure": {
            "measures": [PEOPLE_COUNT, {**PEOPLE_COUNT, "label": "own", "rows_in": [there]}]
        },
        "breakdown": {
            "measures": [PEOPLE_COUNT],
            "dimensions": [by_city, {"table": "d.people", "rows_in": there, "label": "visited"}],
        },
        "within": {
            "measures": [{"table": "over", "aggregation": "count", "label": "cities"}],
            "over": {"measures": [PEOPLE_COUNT], "dimensions": [by_city], "rows_in": [there]},
        },
    }
    return QuerySpec.model_validate({"answerable": True, **asked[asked_of]})


@pytest.mark.parametrize(
    ("filters", "figures", "at"),
    [
        # By two of theirs, by one of theirs and one of a figure's, by two of a figure's.
        ([_visit("kind", "a"), _visit("kind", "b")], [], "d.visits.kind"),
        ([_visit("kind", "a")], [[_visit("kind", "b", "in")]], "d.visits.kind"),
        ([_visit("kind", "a")], [[{"any_of": [_visit("kind", "b")]}]], "d.visits.kind"),
        ([], [[_visit("kind", "a"), _visit("kind", "b")]], "d.visits.kind"),
        ([_visit("amount", "2")], [[], [_visit("amount", "3")]], "d.visits.amount"),
        # Each figure is of its own rows, and a value asked twice is one.
        ([], [[_visit("kind", "a")], [_visit("kind", "b")]], None),
        ([_visit("amount", "2")], [[_visit("amount", "2.0")], [_visit("kind", "b")]], None),
        # One of several values, or of several conditions, is what a row may be, not what it is.
        ([_visit("kind", ["a", "b"], "in"), _visit("kind", "a")], [], None),
        ([_visit("kind", ["a", "b"], "in")], [[_visit("kind", "a")], [_visit("kind", "b")]], None),
        ([_visit("kind", "a")], [[_visit("kind", ["a", "b"], "in")]], None),
        ([_visit("kind", "a")], [[{"any_of": [_visit("kind", "b"), _visit("amount", "3")]}]], None),
        ([], [[{"any_of": [_visit("kind", "a"), _visit("kind", "b")]}]], None),
    ],
)
def test_rows_elsewhere_asked_two_values_of_one_column_are_refused(filters, figures, at):
    spec = _by_visits(_visits(filters, figures))
    assert in_spec(VISITED, spec) == at
    if at is None:
        assert compile_plan(VISITED, spec, today_is=date(2026, 9, 27)).sql
        return
    with pytest.raises(PlanRefusal) as error:
        compile_plan(VISITED, spec, today_is=date(2026, 9, 27))
    assert error.value.code == "spec.contradiction"


def _one_among(value, **order):
    """One of each person's visits, kept among those of a kind: in no order, or in one."""
    of = {"table": "d.visits", "each": ["person_id"], "among": [_visit("kind", value)]}
    return {"one_row": {**of, **order}}


@pytest.mark.parametrize(
    ("kept", "filters", "figures", "at"),
    [
        # Any of the rows is as good as another, so that all of them are asked what it is.
        ([_one_among("a")], [_visit("kind", "b")], [], "d.visits.kind"),
        ([_one_among("a"), _one_among("b")], [], [], "d.visits.kind"),
        ([{"all_of": [_one_among("a")]}], [_visit("kind", "b")], [], "d.visits.kind"),
        ([_one_among("a")], [], [[_visit("kind", "b")]], "d.visits.kind"),
        ([], [_visit("kind", "a")], [[_one_among("b")]], "d.visits.kind"),
        ([{"all_of": [_visit("kind", "a")]}], [_visit("kind", "b")], [], "d.visits.kind"),
        ([_one_among("a")], [_visit("kind", "a")], [[_visit("kind", "a")]], None),
        ([_one_among("a")], [_visit("kind", ["a", "b"], "in")], [], None),
        ([{"none_of": [_one_among("a")]}], [_visit("kind", "b")], [], None),
        # The last of them is one before it is asked anything: a row, and not of that kind.
        ([_one_among("a", by="amount")], [_visit("kind", "b")], [], None),
    ],
)
def test_rows_kept_among_those_of_one_value_are_asked_no_other(kept, filters, figures, at):
    there = _visits(filters, figures)
    spec = _by_visits(there)
    trees = [ConditionTree.model_validate(x) for x in kept]
    spec = spec.model_copy(
        update={"rows_in": [r.model_copy(update={"kept": trees}) for r in spec.rows_in]}
    )
    assert in_spec(VISITED, spec) == at
    if at is not None:
        with pytest.raises(PlanRefusal) as error:
            compile_plan(VISITED, spec, today_is=date(2026, 9, 27))
        assert error.value.code == "spec.contradiction"


@pytest.mark.parametrize("asked_of", ["question", "figure", "breakdown", "within"])
def test_rows_elsewhere_are_read_wherever_a_question_asks_about_them(asked_of):
    once, twice = (_visits([_visit("kind", kind) for kind in kinds]) for kinds in ("a", "ab"))
    assert in_spec(VISITED, _by_visits(twice, asked_of)) == "d.visits.kind"
    assert in_spec(VISITED, _by_visits(once, asked_of)) is None
    assert compile_plan(VISITED, _by_visits(once, asked_of), today_is=date(2026, 9, 27)).sql


def test_the_rows_counted_and_rows_elsewhere_are_other_rows():
    # The visits of kind a of the people that have one of kind b: 'a' and 'b' of one column of
    # one table, of two rows.
    spec = QuerySpec.model_validate(
        {
            "answerable": True,
            "measures": [{"table": "d.visits", "aggregation": "count", "label": "n"}],
            "filters": [_visit("kind", "a")],
            "rows_in": [_visits([_visit("kind", "b")])],
        }
    )
    assert in_spec(VISITED, spec) is None
    rows = {
        "d.people": [("p1", "x"), ("p2", "x"), ("p3", "y")],
        "d.visits": [
            ("v1", "p1", "a", 1), ("v2", "p1", "a", 2), ("v3", "p1", "b", 3),
            ("v4", "p2", "a", 4), ("v5", "p3", "b", 5),
        ],
    }  # fmt: skip
    assert [tuple(row) for row in run(VISITED, spec, rows)] == [(2,)]


def test_repeating_the_same_inner_condition_is_not_a_contradiction():
    known, spec = inner_case("2026-07-01 00:00:00")
    assert in_spec(known, spec) is None
    assert compile_plan(known, spec, today_is=date(2026, 9, 27)).sql


def test_outer_and_inner_conditions_are_separate_scopes():
    known, spec = inner_case("2026-07-01 00:00:00")
    spec.filters = [Condition(table="over", column="d0", op="=", value="another-group")]
    assert in_spec(known, spec) is None


@pytest.mark.parametrize(
    "condition",
    [
        "t.k IN ('a') AND t.k IN ('b')",
        "t.k = 'a' AND t.k IN ('b')",
        "t.k IN (CAST('2026-07-01' AS DATE)) AND t.k IN (CAST('2026-07-05' AS DATE))",
        "t.k = 2 AND t.k = 2.5",
        "t.k = '2' AND t.k = '2.0'",  # texts, each as it is written
    ],
)
def test_sql_invariant_recognizes_a_single_value_in_as_equality(condition):
    assert contradiction(f"SELECT COUNT(*) FROM d AS t WHERE {condition}") == "t.k"


@pytest.mark.parametrize(
    "condition",
    [
        "t.k IN ('a', 'b') AND t.k = 'b'",
        "t.k IN ('a') OR t.k IN ('b')",
        "t.k NOT IN ('a') AND t.k = 'b'",
        "t.k IN ('2026-07-01') AND t.k = '20260701'",
        "t.k = 2 AND t.k IN (2.0)",
        "t.k = 2.5 AND t.k = DECIMAL '2.50'",
        "t.k = 2.5 AND t.k = CAST(('2.50') AS DECIMAL(4, 2))",
    ],
)
def test_alternatives_and_equivalent_days_remain_valid(condition):
    assert contradiction(f"SELECT COUNT(*) FROM d AS t WHERE {condition}") is None


def test_nested_selects_reusing_an_alias_do_not_share_conditions():
    sql = (
        "SELECT (SELECT COUNT(CASE WHEN t.k IN ('b') THEN 1 END) "
        "FROM inner_rows AS t) AS n FROM outer_rows AS t WHERE t.k = 'a'"
    )
    assert contradiction(sql) is None
