"""The phase 1 semantic tests, their single-table cases answered by the plan compiler.

Each test of test_query_semantics and test_query_combinations_* is run again with its
`run` (compile, then execute on DuckDB) answering through query/plan wherever the plan
compiler plans the spec, and through the phase 1 compiler where it does not yet (another
shape: `plan.unplanned`). A case is in scope when every spec it runs is planned. For an
in-scope case the test's own hand-computed assertions then hold against the plan
compiler's answer, and each answer is also compared with the phase 1 compiler's on the
same rows: equal, or an expected difference named in DIFFERENT with why.
"""

import inspect
import itertools
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import pytest
from _pytest.mark.structures import ParameterSet

from knoria_core.query.compiler import CompileError
from knoria_core.query.plan import PlanRefusal, compile_plan

sys.path.insert(0, str(Path(__file__).parent))
import test_query_combinations_period
import test_query_combinations_rows
import test_query_combinations_time
import test_query_semantics

MODULES = [
    test_query_semantics,
    test_query_combinations_period,
    test_query_combinations_rows,
    test_query_combinations_time,
]
TODAY = date(2026, 9, 27)

# In-scope cases whose plan answer differs from phase 1's on purpose, and why: the
# phase 1 value (and its hand-computed assertion) is one the design's definition
# superseded, and the spec interpreter counts as the plan does.
DIFFERENT: dict[str, str] = {
    "semantics::test_equals_a_list_keeps_every_value_listed[0]": (
        "§2.3 empty values: a sum over no rows of a period the data covers is 0, not NULL "
        "(release 1.1 item; the interpreter's D6 gives 0)"
    ),
}


# The cases every spec of which the plan compiler plans (M1: one table and its parents).
# A case leaving this list, or joining it, is a change of scope to be seen.
IN_SCOPE = frozenset(
    {
        "semantics::test_a_breakdown_through_a_parent_counts_each_row_once[0]",
        "semantics::test_a_count_on_a_table_of_several_dates_is_asked_which_date_unless_it_is_said[0]",
        "semantics::test_a_name_through_a_composite_key_never_splits_one_code_into_groups[0]",
        "semantics::test_a_period_reads_the_partitions_it_names[0]",
        "semantics::test_a_snapshot_counts_its_rows_once_not_once_a_day[0]",
        "semantics::test_a_time_bucket_is_a_day_whatever_the_column_is_written_as[0]",
        "semantics::test_days_written_without_dashes_are_read_as_days_in_a_period_and_a_trend[0]",
        "semantics::test_distinct_subjects_of_a_snapshot_over_days_are_the_subjects_of_any_day[0]",
        "semantics::test_equals_a_list_keeps_every_value_listed[0]",
        "semantics::test_the_lowest_days_are_the_lowest_ones_and_offset_skips_by_rank[0]",
        "semantics::test_the_top_days_are_the_highest_ones_shown_in_time_order[0]",
        "semantics::test_two_figures_of_one_table_are_each_counted_by_their_own_date[0]",
        "semantics::test_without_top_a_breakdown_reads_by_rank_and_a_series_by_time[0]",
        "combinations_period::test_a_count_whose_period_is_named_on_one_date_keeps_the_breakdown_s_own_date[0]",
        "combinations_period::test_a_metric_divided_by_one_of_another_date_by_country_divides_each_by_its_own_date[0]",
        "combinations_period::test_a_period_named_on_a_column_that_is_not_a_date_is_refused[0]",
        "combinations_period::test_a_period_named_on_a_date_a_metric_does_not_count_by_is_refused[0]",
        "combinations_period::test_a_period_named_on_a_date_a_metric_does_not_count_by_is_refused[1]",
        "combinations_period::test_a_period_named_on_a_parent_s_date_is_refused_for_a_condition_on_it[0]",
        "combinations_period::test_a_period_named_on_the_date_a_metric_counts_by_is_its_own[0]",
        "combinations_period::test_one_figure_by_another_date_of_its_table_is_bucketed_by_its_own[0]",
        "combinations_rows::test_a_condition_and_its_opposite_together_count_every_row[0]",
        "combinations_rows::test_a_condition_and_its_opposite_together_count_every_row[1]",
        "combinations_rows::test_a_condition_and_its_opposite_together_count_every_row[2]",
        "combinations_rows::test_a_condition_and_its_opposite_together_count_every_row[3]",
        "combinations_rows::test_a_condition_and_its_opposite_together_count_every_row[4]",
        "combinations_rows::test_a_condition_and_its_opposite_together_count_every_row[5]",
        "combinations_rows::test_a_condition_and_its_opposite_together_count_every_row[6]",
        "combinations_rows::test_a_condition_on_no_values_is_refused_not_run[0]",
        "combinations_rows::test_a_condition_on_no_values_is_refused_not_run[1]",
        "combinations_rows::test_a_condition_on_no_values_is_refused_not_run[2]",
        "combinations_rows::test_a_condition_on_no_values_is_refused_not_run[3]",
        "combinations_rows::test_a_condition_on_no_values_is_refused_not_run[4]",
        "combinations_rows::test_a_condition_on_no_values_is_refused_not_run[5]",
        "combinations_rows::test_not_a_value_of_a_rule_column_keeps_the_rows_without_one_as_the_rule_does[0]",
        "combinations_time::test_a_series_reads_its_rows_of_no_date_last[0]",
    }
)


@dataclass
class Calls:
    planned: int = 0
    unplanned: list[str] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)  # planned, but refused by one side only
    differ: list[str] = field(default_factory=list)
    # Refusals phase 1 gives through compile_spec that the plan compiler gives too.
    refused_alike: int = 0


def _plan_rows(snapshot, spec, rows):
    compiled = compile_plan(snapshot, spec, today_is=TODAY)
    db = test_query_semantics.loaded(snapshot, rows)
    return [
        tuple(test_query_semantics._plain(v) for v in r)
        for r in test_query_semantics._ran(db, compiled.sql)
    ]


def _patched(original, calls: Calls):
    def run(snapshot, spec, rows):
        try:
            old = original(snapshot, spec, rows)
            old_error = None
        except CompileError as error:
            old, old_error = None, error
        try:
            new = _plan_rows(snapshot, spec, rows)
        except PlanRefusal as error:
            if error.code == "plan.unplanned":
                calls.unplanned.append(error.params["field"])
            else:
                calls.planned += 1
                if old_error is None:
                    calls.refused.append(f"plan refused {error.code}")
            if old_error is not None:
                raise old_error from None
            if error.code == "plan.unplanned":
                return old
            raise CompileError(error.text) from error
        calls.planned += 1
        if old_error is not None:
            calls.refused.append(f"phase 1 refused: {old_error}"[:120])
            return new
        if new != old:
            calls.differ.append(f"plan {new!r} / phase 1 {old!r}"[:300])
        return new

    return run


def _refusing(original, calls: Calls):
    """compile_spec as it was; where it refuses, the plan compiler must refuse too."""

    def compile_spec(snapshot, spec):
        try:
            return original(snapshot, spec)
        except CompileError:
            try:
                compile_plan(snapshot, spec, today_is=TODAY)
            except PlanRefusal as error:
                if error.code == "plan.unplanned":
                    calls.unplanned.append(error.params["field"])
                else:
                    calls.planned += 1
                    calls.refused_alike += 1
            else:
                calls.planned += 1
                calls.refused.append("the plan compiled what phase 1 refused")
            raise

    return compile_spec


def _grids(fn):
    marks = [m for m in getattr(fn, "pytestmark", []) if m.name == "parametrize"]
    grids = []
    for mark in marks:
        names = mark.args[0]
        names = [n.strip() for n in names.split(",")] if isinstance(names, str) else list(names)
        rows = []
        for value in mark.args[1]:
            values = value.values if isinstance(value, ParameterSet) else value
            if len(names) == 1 and not isinstance(value, ParameterSet):
                values = (value,)
            rows.append(dict(zip(names, values, strict=True)))
        grids.append(rows)
    for combo in itertools.product(*grids):
        merged: dict = {}
        for part in combo:
            merged.update(part)
        yield merged


def _cases():
    for module in MODULES:
        for name, fn in inspect.getmembers(module, inspect.isfunction):
            if not name.startswith("test_") or fn.__module__ != module.__name__:
                continue
            params = set(inspect.signature(fn).parameters)
            for i, kwargs in enumerate(_grids(fn)):
                if params - set(kwargs):
                    continue  # a fixture this runner does not give
                short = module.__name__.removeprefix("test_query_")
                yield f"{short}::{name}[{i}]", (module, fn, kwargs)


CASES = dict(_cases())


_RAN: dict[str, tuple[Calls, BaseException | None]] = {}


def ran(case: str) -> tuple[Calls, BaseException | None]:
    """A case run once however many tests read it."""
    if case not in _RAN:
        _RAN[case] = run_case(*CASES[case])
    return _RAN[case]


def run_case(module, fn, kwargs) -> tuple[Calls, BaseException | None]:
    calls = Calls()
    runs = {m: m.run for m in MODULES if hasattr(m, "run")}
    compiles = {m: m.compile_spec for m in MODULES if hasattr(m, "compile_spec")}
    patched = _patched(test_query_semantics.run, calls)
    try:
        for m in runs:
            m.run = patched
        for m, original in compiles.items():
            m.compile_spec = _refusing(original, calls)
        try:
            fn(**kwargs)
            failure = None
        except (AssertionError, CompileError, PlanRefusal) as error:
            failure = error
    finally:
        for m, original in runs.items():
            m.run = original
        for m, original in compiles.items():
            m.compile_spec = original
    return calls, failure


@pytest.mark.parametrize("case", list(CASES))
def test_a_single_table_case_answers_through_the_plan_as_it_was_computed_by_hand(case):
    calls, failure = ran(case)
    if calls.unplanned or not calls.planned:
        pytest.skip(f"not single-table: {', '.join(sorted(set(calls.unplanned))) or 'no run'}")
    if case in DIFFERENT:
        assert calls.differ or calls.refused, f"{case} is listed as different but is not"
        return
    assert failure is None, f"the test's own assertion fails through the plan: {failure}"
    assert not calls.refused, calls.refused
    assert not calls.differ, calls.differ


def test_the_cases_in_scope_are_the_single_table_ones_listed():
    found = set()
    for case in CASES:
        calls, _ = ran(case)
        if calls.planned and not calls.unplanned:
            found.add(case)
    assert found == IN_SCOPE, (sorted(found - IN_SCOPE), sorted(IN_SCOPE - found))
