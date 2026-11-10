"""Canonical keys and qualified predicates survive membership SQL lowering."""

from test_plan_membership import (
    ITEMS,
    J_BC,
    J_BE,
    J_FI,
    J_IE,
    TODAY,
    B,
    C,
    E,
    asked,
    changed_table,
    column,
    counts,
    rows,
    verified,
    world,
)
from test_query_semantics import loaded
from trino_duckdb import to_duckdb

from core.query.plan import answer_rows, compile_plan
from core.query.spec import Condition


def classification_counts(known, data, spec=None):
    planned = compile_plan(known, spec if spec is not None else asked(), today_is=TODAY)
    with loaded(known, data) as db:
        raw = db.execute(to_duckdb(planned.sql)).fetchall()
    actual, _ = answer_rows(planned, [list(row) for row in raw])
    return counts(actual)


def test_fact_path_and_bridge_both_resolve_alternate_entity_keys_to_canonical_keys():
    known, data = world(), rows()
    replacements = {
        J_IE: verified(known.table(ITEMS), known.table(E), [("entity_ref", "alias")], J_IE),
        J_BE: verified(known.table(B), known.table(E), [("entity_ref", "alias")], J_BE),
    }
    known = known.model_copy(
        update={"joins": [replacements.get(join.id, join) for join in known.joins]}
    )
    data[ITEMS] = [("i1", "alias-one", "N"), ("i2", "alias-two", "N")]
    aliases = {"e1": "alias-one", "e2": "alias-two"}
    data[B] = [(aliases[entity], category, flag) for entity, category, flag in data[B]]

    assert classification_counts(known, data) == {"a": 3, "b": 2}


def test_alternate_category_reference_groups_by_the_canonical_category_key():
    known, data = world(), rows()
    known = changed_table(
        known,
        C,
        columns=[*known.table(C).columns, column("alias", "string", "identifier")],
        unique_sets=[*known.table(C).unique_sets, ["alias"]],
    )
    category = verified(known.table(B), known.table(C), [("category_ref", "alias")], J_BC)
    known = known.model_copy(
        update={"joins": [category if join.id == J_BC else join for join in known.joins]}
    )
    data[C] = [(*row, "alias-" + row[0]) for row in data[C]]
    data[B] = [(entity, "alias-" + category, flag) for entity, category, flag in data[B]]

    assert classification_counts(known, data) == {"a": 3, "b": 2}


def test_forward_parent_filter_is_applied_before_membership_with_shared_key_names():
    known, data = world(), rows()
    # Both the fact and its parent have item_id. Parent conditions must keep their
    # join while the projected fact keys still refer to the fact's own columns.
    data[ITEMS][1] = ("i2", "e2", "Y")
    spec = asked(filters=[Condition(table=ITEMS, column="excluded", op="=", value="N")])

    assert classification_counts(known, data, spec) == {"a": 2, "b": 2}


def test_bridge_and_entity_can_share_the_entity_key_column_name():
    known, data = world(), rows()
    known = changed_table(
        known,
        B,
        columns=[
            col.model_copy(update={"name": "entity_id"}) if col.name == "entity_ref" else col
            for col in known.table(B).columns
        ],
    )
    entity = verified(known.table(B), known.table(E), [("entity_id", "entity_id")], J_BE)
    known = known.model_copy(
        update={"joins": [entity if join.id == J_BE else join for join in known.joins]}
    )

    assert classification_counts(known, data) == {"a": 3, "b": 2}


def test_fact_and_intermediate_parent_can_share_their_canonical_key_column_name():
    known, data = world(), rows()
    known = changed_table(
        known,
        ITEMS,
        columns=[
            col.model_copy(update={"name": "fact_id"}) if col.name == "item_id" else col
            for col in known.table(ITEMS).columns
        ],
        key_columns=["fact_id"],
    )
    previous = next(join for join in known.joins if join.id == J_FI)
    item = verified(
        known.table(previous.child_table), known.table(ITEMS), [("item_id", "fact_id")], J_FI
    )
    known = known.model_copy(
        update={"joins": [item if join.id == J_FI else join for join in known.joins]}
    )

    assert classification_counts(known, data) == {"a": 3, "b": 2}
