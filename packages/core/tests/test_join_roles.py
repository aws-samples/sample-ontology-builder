"""A role is an explicit path; a dictionary group is part of its logical parent."""

import json

import pytest
from test_query_semantics import _ran, column, loaded, snapshot, table

from core.knowledge.model import Concept, ConceptBinding, JoinKnowledge
from core.query.plan import PlanRefusal, compile_plan
from core.query.plan.resolve import _identity_path, _read_as
from core.query.plan.resolve_tables import candidate_paths, join_path
from core.query.spec import ColumnRef, Condition, Dimension, Measure, QuerySpec, Window


def joined(ident, child, parent, child_column, *, parent_column="id", conditions=(), coverage=1.0):
    return JoinKnowledge(
        id=ident,
        child_table=child,
        parent_table=parent,
        pairs=[(child_column, parent_column)],
        parent_conditions=list(conditions),
        cardinality="N:1",
        inner_safe=True,
        coverage=coverage,
    )


def flights():
    source = table(
        "d.flights",
        [
            column("id", "string", "identifier"),
            column("origin", "string", "identifier"),
            column("destination", "string", "identifier"),
        ],
    )
    airports = table(
        "d.airports",
        [
            column("id", "string", "identifier"),
            column("state", "string", "attribute"),
            column("day", "date", "time"),
        ],
        role="dimension",
        key_columns=["id"],
        key_verified=True,
    )
    known = snapshot(
        [source, airports],
        [
            joined("origin", source.id, airports.id, "origin", coverage=0.9991),
            joined("destination", source.id, airports.id, "destination", coverage=0.9993),
        ],
    )
    rows = {
        source.id: [("f1", "A", "B"), ("f2", "A", "C"), ("f3", "B", "C")],
        airports.id: [
            ("A", "CA", "2026-01-01"),
            ("B", "NY", "2026-01-03"),
            ("C", "WA", "2026-01-05"),
        ],
    }
    return known, rows


def counted(**fields):
    return QuerySpec(
        answerable=True,
        measures=[Measure(table="d.flights", aggregation="count", label="flights")],
        **fields,
    )


def test_a_missing_role_names_the_reference_and_all_candidate_paths():
    known, _ = flights()
    spec = counted(dimensions=[Dimension(table="d.airports", column="state", label="state")])
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(known, spec)
    assert refused.value.code == "path.ambiguous"
    assert refused.value.params["field"] == "dimensions.0"
    assert set(map(tuple, json.loads(refused.value.params["via_options"]))) == {
        ("origin",),
        ("destination",),
    }
    assert set(candidate_paths(known, "d.flights", "d.airports")) == {("origin",), ("destination",)}


def test_two_roles_to_the_same_table_have_separate_aliases_and_correct_counts():
    known, rows = flights()
    spec = counted(
        dimensions=[
            Dimension(table="d.airports", column="state", label=role, via=[role])
            for role in ("origin", "destination")
        ]
    )
    planned = compile_plan(known, spec)
    assert sorted(_ran(loaded(known, rows), planned.sql)) == [
        ("CA", "NY", 1),
        ("CA", "WA", 1),
        ("NY", "WA", 1),
    ]


def test_filters_on_two_roles_are_not_a_contradiction_on_one_column():
    known, rows = flights()
    spec = counted(
        filters=[
            Condition(table="d.airports", column="state", op="=", value="CA", via=["origin"]),
            Condition(table="d.airports", column="state", op="=", value="WA", via=["destination"]),
        ]
    )
    planned = compile_plan(known, spec)
    assert _ran(loaded(known, rows), planned.sql) == [(1,)]


def test_a_window_between_two_roles_of_one_date_is_not_a_self_anchor():
    known, rows = flights()
    spec = counted(
        windows=[
            Window(
                column=ColumnRef(table="d.airports", column="day", via=["origin"]),
                anchor=ColumnRef(table="d.airports", column="day", via=["destination"]),
                start_days=-3,
                end_days=1,
            )
        ]
    )
    planned = compile_plan(known, spec)
    assert _ran(loaded(known, rows), planned.sql) == [(2,)]


@pytest.mark.parametrize("via", [["missing"], ["origin", "destination"]])
def test_a_selected_path_must_be_a_connected_confirmed_relationship(via):
    known, _ = flights()
    with pytest.raises(PlanRefusal) as refused:
        join_path(known, "d.flights", "d.airports", via=via)
    assert refused.value.code == "path.invalid"


def dictionaries(*, status_join=True):
    sales = table(
        "d.sales",
        [column("status", "string", "attribute"), column("amount", "double", "measure")],
    )
    visits = table(
        "d.visits",
        [
            column("status", "string", "attribute"),
            column("kind", "string", "attribute"),
            column("amount", "double", "measure"),
        ],
    )
    codes = table(
        "d.codes",
        [column("code", "string", "identifier"), column("domain", "string", "attribute")],
        role="dictionary",
        key_columns=["domain", "code"],
        key_verified=True,
    )
    joins = [
        joined(
            "sales-status",
            sales.id,
            codes.id,
            "status",
            parent_column="code",
            conditions=[("domain", "status")],
        ),
        joined(
            "visit-kind",
            visits.id,
            codes.id,
            "kind",
            parent_column="code",
            conditions=[("domain", "kind")],
            coverage=0.9,
        ),
    ]
    if status_join:
        joins.append(
            joined(
                "visit-status",
                visits.id,
                codes.id,
                "status",
                parent_column="code",
                conditions=[("domain", "status")],
            )
        )
    return snapshot([sales, visits, codes], joins)


def test_cross_fact_keys_match_the_logical_dictionary_parent_not_just_its_table():
    known = dictionaries()
    # The code the visits name the same status by, as they hold it: never their kind, a code of
    # another group of the same table.
    found = _read_as(known, "d.visits", "d.sales", "status")
    assert (found.table, found.column, found.via) == ("d.visits", "status", ())
    assert (found.axis, found.one_of) == (None, None)
    rows = {
        "d.sales": [("A", 10.0), ("B", 100.0)],
        "d.visits": [("A", "B", 3.0), ("A", "A", 4.0), ("B", "A", 9.0)],
        "d.codes": [("A", "status"), ("B", "status"), ("A", "kind"), ("B", "kind")],
    }
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table=table_id, aggregation="sum", column="amount", label=table_id)
            for table_id in ("d.sales", "d.visits")
        ],
        filters=[Condition(table="d.sales", column="status", op="=", value="A")],
    )
    planned = compile_plan(known, spec)
    assert _ran(loaded(known, rows), planned.sql) == [(10.0, 7.0)]
    assert _read_as(dictionaries(status_join=False), "d.visits", "d.sales", "status") is None


def test_two_roles_bound_to_the_same_concept_still_need_a_choice():
    known, _ = flights()
    known.concepts = [
        Concept(
            name="airport",
            label="airport",
            bindings=[
                ConceptBinding(table="d.airports", columns=["id"], identity=True),
                ConceptBinding(table="d.flights", columns=["origin"]),
                ConceptBinding(table="d.flights", columns=["destination"]),
            ],
        )
    ]
    assert _identity_path(known, "d.flights", "d.airports") is None
    with pytest.raises(PlanRefusal) as refused:
        _read_as(known, "d.flights", "d.airports", "state")
    assert refused.value.code == "path.ambiguous"


def test_cross_fact_identity_mapping_preserves_each_identifier_along_the_path():
    known = snapshot(
        [
            table(
                "d.events",
                [
                    column("account", "string", "identifier"),
                    column("person", "string", "identifier"),
                ],
            ),
            table(
                "d.people",
                [column("id", "string", "identifier"), column("account", "string", "identifier")],
            ),
            table(
                "d.accounts",
                [column("id", "string", "identifier"), column("region", "string", "attribute")],
            ),
        ],
        [
            joined(
                "by-account",
                "d.events",
                "d.people",
                "account",
                parent_column="account",
                coverage=0.9,
            ),
            joined("by-person", "d.events", "d.people", "person", coverage=1.0),
            joined("person-account", "d.people", "d.accounts", "account"),
        ],
    )
    known.concepts = [
        Concept(
            name="account",
            label="account",
            bindings=[
                ConceptBinding(table="d.accounts", columns=["id"], identity=True),
                ConceptBinding(table="d.events", columns=["account"]),
            ],
        )
    ]
    found = _read_as(known, "d.events", "d.accounts", "region")
    assert (found.table, found.column) == ("d.accounts", "region")
    assert found.via == ("by-account", "person-account") and found.one_of is None
    known.concepts = []
    with pytest.raises(PlanRefusal):
        _read_as(known, "d.events", "d.accounts", "region")


def test_a_truncated_candidate_list_cannot_prove_an_identity_path_unique():
    source = table(
        "d.events",
        [column("account", "string", "identifier"), column("other", "string", "identifier")],
    )
    target = table(
        "d.accounts",
        [column("id", "string", "identifier"), column("region", "string", "attribute")],
    )
    bridges = [table(f"d.bridge{i:02}", [column("id", "string", "identifier")]) for i in range(65)]
    joins = []
    for i, bridge in enumerate(bridges):
        joins.extend(
            [
                joined(
                    f"j{i:02}-in",
                    source.id,
                    bridge.id,
                    "account" if i in (0, 64) else "other",
                ),
                joined(f"j{i:02}-out", bridge.id, target.id, "id"),
            ]
        )
    known = snapshot([source, *bridges, target], joins)
    known.concepts = [
        Concept(
            name="account",
            label="account",
            bindings=[
                ConceptBinding(table=target.id, columns=["id"], identity=True),
                ConceptBinding(table=source.id, columns=["account"]),
            ],
        )
    ]
    assert len(candidate_paths(known, source.id, target.id)) == 64
    assert _identity_path(known, source.id, target.id) is None
    with pytest.raises(PlanRefusal) as refused:
        _read_as(known, source.id, target.id, "region")
    assert refused.value.code == "path.ambiguous"
    # The omitted path is valid and preserves the same identity too.
    assert [
        join.id for join in join_path(known, source.id, target.id, via=["j64-in", "j64-out"])
    ] == ["j64-in", "j64-out"]
