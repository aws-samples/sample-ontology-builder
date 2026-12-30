"""Always-on bounded ratio draws; the nightly repeats the same grammar at larger scale."""

import ast
import json
from itertools import product
from pathlib import Path

import pytest

from oracle.engine import differ
from oracle.generator import (
    RATIO,
    RandomChooser,
    ratio_draws,
    ratio_of_a_sum_draws,
    unsupported_ratio_example,
)


def _case(ex):
    measure = ex.spec.measures[0]
    metrics = {m.id: m for m in ex.world.snapshot.metrics}
    above = metrics[measure.metric]
    below = metrics[measure.divide_by or above.divide_by]
    condition = next(iter([*measure.filters, *above.filters]), None)
    numerator = "sum" if above.aggregation == "sum" else condition.op
    denominator = "rows" if below.aggregation == "count" else below.target_column
    return (
        measure.denominator_scope,
        numerator,
        denominator,
        bool(ex.world.snapshot.tables[0].row_identities),
        below.label.startswith("all "),
    )


@pytest.mark.parametrize("seed", [0, 17])
def test_balanced_generated_ratios_cover_every_population_and_match_sql(seed):
    # This set is deliberately independent of the generator's case list. Removing a
    # branch from the grammar must leave a visible coverage hole.
    expected = set(
        product(
            (None, "all_rows", "defined_rows"),
            ("sum", ">", "=", "in"),
            ("rows", "account_ref", "row_id"),
            (False, True),
            (False, True),
        )
    )
    observed, contents, declarations, filters, groupings, types = (
        set(),
        set(),
        set(),
        set(),
        set(),
        set(),
    )
    for at, ex in ratio_draws(len(expected), seed):
        case = _case(ex)
        observed.add(case)
        measure = ex.spec.measures[0]
        table = ex.world.snapshot.tables[0]
        rows = ex.world.rows[RATIO]
        assert any(row[3] is None for row in rows)
        assert any(row[3] is not None for row in rows)
        assert len({row[0] for row in rows}) == len(rows)  # The declared row key is true.
        assert sum(row[1] == "repeat" for row in rows) >= 2  # Entity != row.
        if table.row_identities:
            identity = table.row_identities[0]
            assert any(row[1] == identity.marker and row[2] is None for row in rows)
            assert any(row[1] == identity.marker and row[2] == "repeat" for row in rows)
        contents.add(json.dumps(rows))
        declarations.add(bool(measure.divide_by))
        if case[1] != "sum":
            filters.add(bool(measure.filters))
        groupings.add(bool(ex.spec.dimensions))
        types.add(next(c.type for c in table.columns if c.name == "amount"))
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        assert out.kind == "match", (at, case, out.kind, out.detail, out.sql)
        if case[0] is None:
            # Compatibility is specified independently of both implementations:
            # implicit equality/membership and ARPU keep their old denominator;
            # a registered whole population also stays whole.
            _, numerator, denominator, _, whole = case
            narrowed = not whole and (
                numerator == ">" or (numerator == "sum" and denominator != "account_ref")
            )
            explicit = measure.model_copy(
                update={"denominator_scope": "defined_rows" if narrowed else "all_rows"}
            )
            comparison = differ(
                ex.world.snapshot,
                ex.spec.model_copy(update={"measures": [explicit]}),
                ex.world.rows,
            )
            assert comparison.kind == "match", (at, comparison.kind, comparison.detail)
            assert comparison.actual == out.actual, (at, case, out.actual, comparison.actual)
    assert observed == expected
    assert len(contents) > len(expected) // 2  # These are different generated data sets.
    assert declarations == filters == groupings == {False, True}
    assert types == {"bigint", "double"}


@pytest.mark.parametrize("seed", [0, 17])
def test_generated_ratios_of_a_sum_divide_by_the_rows_they_say(seed):
    """Of all rows, or of none said, what every row carried; of defined rows, what those did that
    hold a value of the numerator's."""
    seen, apart = set(), 0
    for at, ex in ratio_of_a_sum_draws(96, seed):
        measure = ex.spec.measures[0]
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        assert out.kind == "match", (at, out.kind, out.detail, out.sql)
        numerator = next(f for f in ex.features if f.startswith("ratio.numerator."))
        seen.add((measure.denominator_scope, numerator))
        said = "ratio.defined_rows" in out.notes
        assert said == (measure.denominator_scope == "defined_rows"), (at, out.notes)
        others = [
            differ(
                ex.world.snapshot,
                ex.spec.model_copy(
                    update={"measures": [measure.model_copy(update={"denominator_scope": scope})]}
                ),
                ex.world.rows,
            ).actual
            for scope in (None, "all_rows", "defined_rows")
        ]
        assert others[0] == others[1]
        apart += others[1] != others[2]
    assert len(seen) == 12 and apart >= 24, (seen, apart)


@pytest.mark.parametrize(
    "kind",
    [
        "no_measured_value",
        "no_denominator",
        "non_count_denominator",
        "different_table",
        "different_time",
    ],
)
@pytest.mark.parametrize("seed", [0, 11, 31])
def test_unsupported_generated_populations_are_rejected_by_both(kind, seed):
    ex = unsupported_ratio_example(RandomChooser(seed), kind)
    out = differ(ex.world.snapshot, ex.spec, ex.world.rows)
    assert out.kind == "unplanned", (seed, kind, out.kind, out.detail)
    assert out.undefined == "denominator_scope.unsupported", (seed, kind, out.undefined)


def test_ratio_interpretation_remains_independent_of_the_compiler():
    tree = ast.parse(Path(__file__).with_name("interpreter.py").read_text())
    modules = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.append(node.module)
    assert {m for m in modules if m.startswith("core.")} == {
        "core.query.spec",
        "core.analysis.interpret",
        "core.knowledge.model",
        # Existing text containment rules; no SQL/planner code or numeric helper.
        "core.query.words",
    }
