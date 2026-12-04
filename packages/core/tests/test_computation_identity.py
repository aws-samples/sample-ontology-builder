"""Proposal equality must remove spelling noise without hiding a changed calculation."""

import pytest

from core.analysis.interpret import Filter, condition_key
from core.knowledge.computation import definition_key
from core.knowledge.model import ColumnKnowledge, MetricKnowledge, TableKnowledge
from core.knowledge.namesakes import one_per_definition


def table(**changes):
    return TableKnowledge(
        id="db.items",
        source_id="s",
        database="db",
        name="items",
        columns=[
            ColumnKnowledge(name="id", type="string"),
            ColumnKnowledge(name="other_id", type="string"),
            ColumnKnowledge(name="state", type="string"),
            ColumnKnowledge(name="amount", type="double", role="measure"),
            ColumnKnowledge(name="created_at", type="timestamp"),
        ],
        **({"key_columns": ["id"], "key_verified": True} | changes),
    )


def metric(name="count", **changes):
    return MetricKnowledge(
        **(
            {
                "id": f"db.items.{name}",
                "name": name,
                "label": name,
                "table": "db.items",
                "aggregation": "count",
                "target_column": None,
                "time_column": None,
            }
            | changes
        )
    )


def key(value, *others, counted=None):
    counted = table() if counted is None else counted
    return definition_key(
        value,
        table=value.table,
        metrics={m.id: m for m in (value, *others)},
        tables={counted.id: counted},
    )


@pytest.mark.parametrize("op", ["is null", "is not null"])
def test_unary_conditions_ignore_the_unused_operand(op):
    conditions = [Filter(column="state", op=op, value=value) for value in ("", [], ["unused"])]
    assert len({condition_key(f) for f in conditions}) == 1
    before = metric(filters=[conditions[0]])
    after = metric("alias", filters=[conditions[1], conditions[2]])
    assert key(before) == key(after)
    assert len(one_per_definition([before, after], [table()])) == 1


def test_membership_spelling_is_a_set_but_text_and_ordered_operands_stay_exact():
    def condition(op, value):
        return condition_key(Filter(column="state", op=op, value=value))

    assert condition("=", "On") == condition("in", ["On", "On"])
    assert condition("!=", "On") == condition("not in", ["On"])
    assert condition("in", ["On", "Off"]) == condition("in", ["Off", "On", "On"])
    for left, right in [
        (condition("=", "On"), condition("=", "on")),
        (condition("=", "4.0"), condition("=", "4")),
        (condition("=", "1000001"), condition("=", "1000002")),
        (condition("=", "On"), condition("!=", "On")),
        (condition("between", ["1", "9"]), condition("between", ["9", "1"])),
        (condition("is null", ""), condition("is not null", "")),
    ]:
        assert left != right


@pytest.mark.parametrize(
    "changes",
    [
        {"key_verified": False},
        {"key_columns": ["id", "other_id"]},
        {"counted_not_unique": [["id"]]},
        {"temporal_partition_keys": ["created_at"]},
        {"latest_partition": {"created_at": "2026-10-01"}},
    ],
)
def test_a_distinct_count_needs_current_proof_of_one_nonnull_value_per_row(changes):
    rows = metric()
    distinct = metric(aggregation="count_distinct", target_column="id")
    assert key(rows) == key(distinct)
    counted = table(**changes)
    assert key(rows, counted=counted) != key(distinct, counted=counted)
    assert definition_key(rows, table=rows.table) != definition_key(distinct, table=rows.table)


def test_proven_second_identifier_is_one_row_count_but_dates_and_filters_stay_distinct():
    first = metric(aggregation="count_distinct", target_column="id")
    other = metric(aggregation="count_distinct", target_column="other_id")
    counted = table(unique_sets=[["other_id"]])
    assert key(first, counted=counted) == key(other, counted=counted)
    assert key(first) != key(other)
    assert key(first) != key(first.model_copy(update={"time_column": "created_at"}))
    assert key(first) != key(
        first.model_copy(update={"filters": [Filter(column="state", op="=", value="On")]})
    )
    moved = first.model_copy(update={"table": "db.other"})
    assert definition_key(first, table=first.table) != definition_key(moved, table=first.table)


def test_denominator_aliases_share_their_computation_but_preserve_sql_population():
    first = metric("base", filters=[Filter(column="state", op="=", value="On")])
    alias = metric(
        "base_alias",
        aggregation="count_distinct",
        target_column="id",
        filters=[Filter(column="state", op="in", value=["On", "On"])],
    )
    numerator = metric("ratio", aggregation="sum", target_column="amount", divide_by=first.id)
    renamed = numerator.model_copy(update={"divide_by": alias.id})
    assert key(numerator, first, alias) == key(renamed, first, alias)
    for changed in [
        alias.model_copy(update={"time_column": "created_at"}),
        alias.model_copy(update={"filters": []}),
        # Its definition read as every row's (2026-12-03, hardcoding audit A37: not the
        # words of its label).
        alias.model_copy(update={"denominator_scope": "all_rows"}),
    ]:
        assert key(numerator, first, changed) != key(renamed, first, changed)


@pytest.mark.parametrize(
    "changes",
    [
        {"table": "db.other"},
        {"status": "invalid"},
        {"divide_by": "db.items.base"},
        {"divide_by": "db.items.ratio"},
    ],
)
def test_an_unusable_denominator_cannot_borrow_another_denominators_equivalence(changes):
    first = metric("base")
    alias = metric("base_alias", **changes)
    numerator = metric("ratio", divide_by=first.id)
    renamed = numerator.model_copy(update={"divide_by": alias.id})
    assert key(numerator, first, alias) != key(renamed, first, alias)
    assert key(numerator, first) != key(renamed, first)
    self_reference = metric("ratio", divide_by=numerator.id)
    assert key(numerator, first) != key(self_reference, first)
