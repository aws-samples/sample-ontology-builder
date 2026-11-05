"""A benchmark must not hide missing gold dependencies or CTE shadowing."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
from linking_bench import gold_tables, mapped_gold_tables, spec_tables

from core.query.spec import QuerySpec
from core.tests.test_linking import KNOWLEDGE


def test_missing_gold_tables_are_not_silently_removed_from_the_denominator():
    with pytest.raises(ValueError, match="unresolved"):
        mapped_gold_tables("SELECT * FROM dw.sales JOIN ghost.extra ON true", KNOWLEDGE)


def test_qualified_physical_table_survives_a_same_named_cte():
    assert gold_tables(
        "WITH sales AS (SELECT * FROM dw.events) SELECT * FROM sales JOIN dw.sales ON true"
    ) == {"dw.events", "dw.sales"}


def test_scoped_ids_map_from_physical_sql_and_unqualified_ambiguity_is_rejected():
    snapshot = KNOWLEDGE.model_copy(deep=True)
    snapshot.tables[0].id = "logical_sales"
    assert mapped_gold_tables("SELECT * FROM dw.sales", snapshot) == {"logical_sales"}
    snapshot.tables.append(snapshot.tables[0].model_copy(update={"id": "other_sales"}))
    with pytest.raises(ValueError, match="ambiguous"):
        mapped_gold_tables("SELECT * FROM dw.sales", snapshot)


def test_unknown_metric_in_saved_spec_is_not_scored_as_no_dependency():
    spec = QuerySpec.model_validate(
        {"answerable": True, "measures": [{"metric": "unknown", "label": "count"}]}
    )
    with pytest.raises(ValueError, match="unavailable metric"):
        spec_tables(spec, {})


def test_nested_subject_and_implicit_denominator_tables_are_required():
    spec = QuerySpec.model_validate(
        {
            "answerable": True,
            "measures": [{"metric": "ratio", "label": "rate"}],
            "rows_in": [{"table": "dw.events", "subject": "dw.users"}],
        }
    )
    assert spec_tables(
        spec, {"ratio": "dw.sales", "denominator": "dw.daily"}, {"ratio": "denominator"}
    ) == {"dw.sales", "dw.daily", "dw.events", "dw.users"}
