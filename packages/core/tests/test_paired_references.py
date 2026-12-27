"""A column kept to confirm for what its name leaves unsaid, that a join of two keys sets beside
one whose reference is known, refers to that table too (knowledge/paired_references.py): a
delivery names a shelf by its number and its store, and a shelf's store is a row of the stores.
Synthetic."""

import pytest
from test_query_semantics import TODAY, _ran, column, join, loaded, snapshot, table

from core.analysis.link_relationships import (
    CODES_ALONE,
    DENSE_KEYS,
    LOW_CARDINALITY_PARENT,
    Measurement,
    Pair,
    Relationship,
    judge,
)
from core.knowledge.model import UnconfirmedPair
from core.knowledge.paired_references import joined_as_paired, paired_references
from core.query.plan import PlanRefusal, compile_plan
from core.query.spec import Dimension, Measure, QuerySpec

STORES = [f"K{n}" for n in range(1, 8)]
ON_SHELF = join("d.delivery", "d.shelf", ("put_no", "shelf_no"), ("put_at", "store"))
OF_STORE = join("d.shelf", "d.store", ("store", "store_cd"))


def known(joins=(ON_SHELF, OF_STORE), pairs=None, key_verified=True, of=(), **fields):
    store = table(
        "d.store",
        [
            column("store_cd", "string", "identifier", values=STORES),
            column("store_nm", "string", "attribute"),
        ],
        role="dimension", key_columns=["store_cd"], key_verified=key_verified,
    )  # fmt: skip
    shelf = table(
        "d.shelf",
        [
            column("shelf_no", "bigint", "identifier"),
            column("store", "string", "code", values=STORES),
        ],
        role="dimension", key_columns=["shelf_no", "store"], key_verified=True,
    )  # fmt: skip
    delivery = table(
        "d.delivery",
        [
            column("delivery_id", "bigint", "identifier"),
            column("put_no", "bigint", "identifier"),
            column("put_at", "string", "code", values=STORES),
        ],
        key_columns=["delivery_id"], key_verified=True,
    )  # fmt: skip
    found = snapshot([store, shelf, delivery, *of], list(joins), **fields)
    found.unconfirmed_pairs = [pair()] if pairs is None else pairs
    return found


def pair(name="put_at", parent="d.store", key="store_cd", reason=CODES_ALONE):
    return UnconfirmedPair(
        id=f"{name}~{parent}.{key}", table="d.delivery", column=name, other_table=parent,
        other_column=key, shared=7, overlap=1.0, reason=reason,
    )  # fmt: skip


def measured(name="put_at", parent="d.store", key="store_cd", **found):
    m = Measurement(
        **{
            "child_rows": 100, "parent_rows": 7, "child_matched_rows": 100,
            "parent_matched_rows": 7, "joined_rows": 100, "max_parent_rows_per_child_key": 1,
            "max_child_rows_per_parent_key": 20, "child_null_key_rows": 0,
            "max_rows_per_parent_key": 1, "parent_duplicate_keys": 0,
        } | found
    )  # fmt: skip
    rel = Relationship(
        child_table="d.delivery", parent_table=parent, pairs=[Pair(child=name, parent=key)],
        evidence=[],
    )  # fmt: skip
    judge(rel, m)
    rel.status, rel.why = "shared_domain", CODES_ALONE
    return rel


@pytest.mark.parametrize("reason", [CODES_ALONE, LOW_CARDINALITY_PARENT])
def test_the_column_beside_one_that_names_a_row_names_one_too(reason):
    before = known(pairs=[pair(reason=reason)])
    assert paired_references(before) == [("d.delivery", "put_at", "d.store")]
    found = joined_as_paired(before, [measured()], "source")
    assert found.joins[:2] == before.joins and found.unconfirmed_pairs == []
    made = found.joins[2]
    assert (made.child_table, made.pairs, made.parent_table) == (
        "d.delivery", [("put_at", "store_cd")], "d.store",
    )  # fmt: skip
    assert (made.cardinality, made.coverage, made.parent_unique) == ("N:1", 1.0, True)
    # The structure says it: no model read it.
    assert "by_reading" not in made.model_dump()
    # Said once: a second pass finds nothing left to join.
    assert joined_as_paired(found, [measured()], "source").joins == found.joins


@pytest.mark.parametrize(
    "before",
    [
        known(joins=[ON_SHELF]),  # nothing says what a shelf's store is
        known(joins=[OF_STORE]),  # nor is a delivery's store any shelf's
        known(joins=[ON_SHELF.model_copy(update={"parent_conditions": [("k", "1")]}), OF_STORE]),
        known(joins=[ON_SHELF, OF_STORE.model_copy(update={"parent_conditions": [("k", "1")]})]),
        # A key named by one column of two is no row's name alone.
        known(joins=[ON_SHELF, join("d.shelf", "d.store", ("store", "store_nm"))]),
        known(key_verified=False),
        # Set aside for what the values say, not for what the name leaves unsaid.
        known(pairs=[pair(reason=DENSE_KEYS)]),
        known(pairs=[]),
        known(pairs=[pair(name="put_no")]),
        known(pairs=[pair(key="store_nm")]),
        # Joined already, to this table or to another.
        known(joins=[ON_SHELF, OF_STORE, join("d.delivery", "d.store", ("put_at", "store_cd"))]),
    ],
)  # fmt: skip
def test_what_the_structure_does_not_say_stays_to_be_confirmed(before):
    assert paired_references(before) == []
    assert joined_as_paired(before, [measured()], "source") == before


def test_a_column_beside_one_of_two_tables_is_left_to_a_person():
    """A shelf's store is a row of the stores and one of the tills: which the delivery's names is
    not said."""
    tills = table(
        "d.till", [column("store_cd", "string", "identifier")],
        role="dimension", key_columns=["store_cd"], key_verified=True,
    )  # fmt: skip
    both = known(
        joins=[ON_SHELF, OF_STORE, join("d.shelf", "d.till", ("store", "store_cd"))],
        pairs=[pair(), pair(parent="d.till")], of=[tills],
    )  # fmt: skip
    assert paired_references(both) == []


@pytest.mark.parametrize(
    "rel",
    [
        measured(child_matched_rows=89),
        measured(max_rows_per_parent_key=2),
        measured(max_parent_rows_per_child_key=2),
        measured().model_copy(update={"measurement": None}),
        measured(name="put_no"),
        measured(key="store_nm"),
    ],
)
def test_where_the_rows_do_not_bear_it_out_it_stays_to_be_confirmed(rel):
    before = known()
    assert joined_as_paired(before, [rel], "source") == before
    assert len(joined_as_paired(before, [measured(child_matched_rows=90)], "source").joins) == 3


def test_every_store_is_listed_once_the_deliveries_are_joined_to_them():
    """What the join is for: a delivery put on no listed shelf still has a store, and a store of
    no delivery is a row where every one is asked for."""
    rows = {
        "d.store": [("K1", "Alder"), ("K2", "Birch"), ("K3", "Cedar")],
        "d.shelf": [(1, "K1"), (1, "K2")],
        "d.delivery": [(1, 1, "K1"), (2, 9, "K1"), (3, 1, "K2")],
    }
    asked = QuerySpec(
        answerable=True,
        measures=[Measure(table="d.delivery", aggregation="count", label="deliveries")],
        dimensions=[Dimension(table="d.delivery", column="put_at", label="store", fill=True)],
    )
    with pytest.raises(PlanRefusal) as error:
        compile_plan(known(), asked, today_is=TODAY)
    assert error.value.code == "fill.unlisted"
    after = joined_as_paired(known(), [measured()], "source")
    sql = compile_plan(after, asked, today_is=TODAY).sql
    assert sorted((r[0], r[-1]) for r in _ran(loaded(after, rows), sql)) == [
        ("K1", 2),
        ("K2", 1),
        ("K3", 0),
    ]
