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
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import pytest
from _pytest.mark.structures import ParameterSet

from knoria_core.query.compiler import CompileError
from knoria_core.query.plan import PlanRefusal, answer_rows, compile_plan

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
# (Release 1.1 brought phase 1 to §2.3's empty values: none differ now.)
DIFFERENT: dict[str, str] = {}

# In-scope cases whose rows tie on what phase 1 orders them by: phase 1 leaves them in no
# order (the same rows, in any order, run to run), the plan orders them by the whole grain
# (§2.4 I4). Their answers are compared as the same rows in any order.
TIES = frozenset(
    {
        "semantics::test_distinct_subjects_and_shares_add_up[0]",
        "combinations_rows::test_a_breakdown_by_rows_elsewhere_leaves_out_the_rows_of_no_subject_and_says_so[0]",
    }
)


# In-scope cases whose answers differ from phase 1's only by a time bucket phase 1 gives
# as text where figures of two parts meet, the plan as the DATE it declares (§2.4 I14:
# "drill-across의 시간이 TIMESTAMP 문자열로 나옴"); their hand assertions run on the plan's
# values in phase 1's form.
RETYPED = frozenset(
    {
        "semantics::test_figures_of_two_tables_are_ranked_and_read_along_time_like_one[0]",
        "semantics::test_figures_of_two_tables_meet_on_the_same_month_whatever_their_times_are_written_as[0]",
        "combinations_period::test_a_metric_divided_by_one_of_another_date_divides_each_by_its_own_date[0]",
        "combinations_period::test_a_ratio_of_two_figures_by_month_divides_the_figures_of_their_own_dates[0]",
        "combinations_period::test_a_ratio_of_two_tables_by_month_divides_the_figures_of_their_own_dates[0]",
        "combinations_period::test_two_figures_by_month_over_two_months_count_a_month_without_shipments_as_zero[0]",
        "combinations_period::test_two_figures_of_one_table_by_month_are_each_bucketed_by_their_own_date[0]",
        "combinations_period::test_two_figures_of_one_table_by_month_are_each_bucketed_by_their_own_date[1]",
        "combinations_period::test_two_tables_by_month_read_each_along_the_date_its_period_is_named_on[0]",
        "combinations_period::test_two_tables_by_month_read_each_along_the_date_its_period_is_named_on[1]",
        "combinations_time::test_a_month_of_no_rows_the_data_covers_is_0_with_a_lookback_or_without[0]",
        "combinations_time::test_each_table_s_months_after_its_own_newest_day_are_empty_beside_another_s[0]",
    }
)


# The cases every spec of which the plan compiler plans (M1: one table and its parents).
# A case leaving this list, or joining it, is a change of scope to be seen.
M1_SCOPE = frozenset(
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
# M2: the figures made from one table's aggregated ones (derived values, a calendar,
# figures read along it, the first n of each group, comparisons).
M2_SCOPE = frozenset(
    {
        "semantics::test_a_figure_that_does_not_add_up_is_not_added_up_again[0]",
        "semantics::test_a_figure_that_does_not_add_up_is_not_added_up_again[1]",
        "semantics::test_a_figure_that_does_not_add_up_is_not_added_up_again[2]",
        "semantics::test_a_figure_that_does_not_add_up_is_not_added_up_again[3]",
        "semantics::test_a_measure_whose_fields_would_be_left_out_is_refused[2]",
        "semantics::test_a_moving_average_over_days_written_without_dashes_reads_the_day_before[0]",
        "semantics::test_a_moving_average_reads_the_months_before_the_period_and_the_empty_ones[0]",
        "semantics::test_days_without_rows_are_zero_when_filled[0]",
        "semantics::test_distinct_subjects_and_shares_add_up[0]",
        "semantics::test_distinct_subjects_each_on_one_row_add_up_and_are_shared[0]",
        "semantics::test_figures_that_add_up_are_shared_and_run_and_an_empty_day_is_zero_only_for_counts[0]",
        "semantics::test_the_first_n_of_each_group_are_ranked_within_it[0]",
        "semantics::test_the_month_before_is_found_within_each_group_of_another_breakdown[0]",
        "semantics::test_the_month_before_is_the_calendar_month_before_even_when_it_is_empty_or_outside[0]",
        "semantics::test_the_top_days_are_the_highest_ones_shown_in_time_order[1]",
        "semantics::test_what_is_read_back_for_one_figure_changes_no_other[0]",
        "combinations_time::test_a_day_a_snapshot_was_not_taken_is_empty_and_so_is_what_reads_it[0]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[0]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[10]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[11]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[12]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[13]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[14]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[15]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[16]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[17]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[18]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[19]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[1]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[20]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[21]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[22]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[23]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[24]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[25]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[26]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[27]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[28]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[29]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[2]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[30]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[31]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[32]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[33]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[34]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[35]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[36]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[37]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[38]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[39]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[3]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[40]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[41]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[42]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[43]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[44]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[45]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[46]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[47]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[48]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[49]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[4]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[50]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[51]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[52]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[53]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[54]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[55]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[56]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[57]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[58]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[59]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[5]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[6]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[7]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[8]",
        "combinations_time::test_a_figure_read_back_in_time_leaves_every_other_figure_as_it_was[9]",
        "combinations_time::test_a_lookback_adds_no_row_to_the_months_of_rows_unless_they_are_filled[0]",
        "combinations_time::test_a_month_after_the_newest_day_the_data_holds_is_empty_not_0[0]",
        "combinations_time::test_a_moving_average_is_of_as_many_periods_as_it_says_or_none[0]",
        "combinations_time::test_a_share_beside_the_period_before_is_of_the_question_s_total[0]",
        "combinations_time::test_a_share_within_a_group_beside_a_moving_average_is_of_the_question_s_months[0]",
        "combinations_time::test_a_snapshot_s_share_refused_across_days_says_the_two_ways_to_ask_it[0]",
        "combinations_time::test_a_snapshot_s_users_are_not_added_up_across_its_days[0]",
        "combinations_time::test_a_snapshot_s_users_are_not_added_up_across_its_days[1]",
        "combinations_time::test_a_snapshot_s_users_are_not_added_up_across_its_days[2]",
        "combinations_time::test_a_snapshot_s_users_are_not_added_up_across_its_days[3]",
        "combinations_time::test_a_snapshot_s_users_are_not_added_up_across_its_days[4]",
        "combinations_time::test_a_snapshot_s_users_are_not_added_up_across_its_days[5]",
        "combinations_time::test_a_snapshot_s_users_of_one_day_add_up_across_its_groups[0]",
        "combinations_time::test_each_group_s_first_beside_the_period_before_is_of_the_question_s_periods[0]",
    }
)
# M3: figures of several tables, or of several dates of one along a trend, met on the
# breakdown (drill-across), and what is made from them.
M3_SCOPE = frozenset(
    {
        "semantics::test_figures_of_two_tables_are_ranked_and_read_along_time_like_one[0]",
        "semantics::test_figures_of_two_tables_meet_on_the_same_month_whatever_their_times_are_written_as[0]",
        "combinations_period::test_a_metric_divided_by_one_of_another_date_divides_each_by_its_own_date[0]",
        "combinations_period::test_a_period_named_on_a_date_a_metric_does_not_count_by_is_refused[2]",
        "combinations_period::test_a_ratio_of_two_figures_by_month_divides_the_figures_of_their_own_dates[0]",
        "combinations_period::test_a_ratio_of_two_tables_by_month_divides_the_figures_of_their_own_dates[0]",
        "combinations_period::test_the_month_before_of_a_figure_of_its_own_date_is_its_own_month_before[0]",
        "combinations_period::test_two_figures_by_month_over_two_months_count_a_month_without_shipments_as_zero[0]",
        "combinations_period::test_two_figures_of_one_table_by_month_are_each_bucketed_by_their_own_date[0]",
        "combinations_period::test_two_figures_of_one_table_by_month_are_each_bucketed_by_their_own_date[1]",
        "combinations_period::test_two_tables_by_month_ask_which_date_a_table_of_several_is_read_along[0]",
        "combinations_period::test_two_tables_by_month_read_each_along_the_date_its_period_is_named_on[0]",
        "combinations_period::test_two_tables_by_month_read_each_along_the_date_its_period_is_named_on[1]",
        "combinations_time::test_a_month_of_no_rows_the_data_covers_is_0_with_a_lookback_or_without[0]",
        "combinations_time::test_a_month_of_no_rows_the_data_covers_is_0_with_a_lookback_or_without[1]",
        "combinations_time::test_each_table_s_months_after_its_own_newest_day_are_empty_beside_another_s[0]",
        "combinations_time::test_each_table_s_months_after_its_own_newest_day_are_empty_beside_another_s[1]",
    }
)
# M3 part 4: rows elsewhere (rows_in) as a SemiJoin, on the question, a measure or a
# breakdown; a question over an inner one.
M3_ROWS_IN = frozenset(
    {
        "semantics::test_a_question_over_an_inner_one_keeps_its_period[0]",
        "semantics::test_a_breakdown_by_rows_elsewhere_does_not_hang_on_the_master_row_either[0]",
        "semantics::test_rows_elsewhere_are_counted_by_that_table_s_rules_and_the_question_s_period[0]",
        "semantics::test_rows_elsewhere_are_counted_by_that_table_s_rules_and_the_question_s_period[1]",
        "semantics::test_whether_a_subject_has_rows_elsewhere_does_not_hang_on_its_master_row[0]",
        "semantics::test_whether_a_subject_has_rows_elsewhere_does_not_hang_on_its_master_row[1]",
        "combinations_rows::test_a_breakdown_by_rows_elsewhere_leaves_out_the_rows_of_no_subject_and_says_so[0]",
        "combinations_rows::test_a_row_without_a_subject_is_neither_with_nor_without_rows_elsewhere[0]",
        "combinations_rows::test_a_row_without_a_subject_is_neither_with_nor_without_rows_elsewhere[1]",
        "combinations_rows::test_a_snapshot_elsewhere_is_read_on_every_day_when_ever_is_asked[0]",
        "combinations_rows::test_a_snapshot_elsewhere_is_read_on_every_day_when_ever_is_asked[1]",
        "combinations_rows::test_a_snapshot_elsewhere_is_read_on_every_day_when_ever_is_asked[2]",
        "combinations_rows::test_a_snapshot_elsewhere_is_read_on_every_day_when_ever_is_asked[3]",
        "combinations_rows::test_players_back_a_month_later_leave_out_only_the_test_players[0]",
        "combinations_rows::test_players_back_a_month_later_leave_out_only_the_test_players[1]",
        "combinations_rows::test_rows_elsewhere_lose_only_the_rows_their_parent_excludes[0]",
        "combinations_rows::test_rows_elsewhere_lose_only_the_rows_their_parent_excludes[1]",
        "combinations_rows::test_rows_elsewhere_without_a_date_are_not_said_to_be_the_question_s_period[0]",
    }
)
# M3 part 5: the figures of other shapes (the time since the row before, …).
M3_SHAPES = frozenset(
    {
        "combinations_rows::test_a_date_picked_among_a_subject_s_rows_is_picked_among_the_rows_its_rules_keep[0]",
        "combinations_rows::test_a_day_step_after_a_day_step_is_reached_on_the_day_of_the_one_before[0]",
        "combinations_rows::test_a_day_step_again_is_a_later_day[0]",
        "combinations_rows::test_a_funnel_step_repeating_an_earlier_one_is_never_the_row_that_step_was[0]",
        "combinations_rows::test_a_funnel_step_repeating_an_earlier_one_is_never_the_row_that_step_was[1]",
        "combinations_rows::test_a_row_one_step_took_is_no_later_step_s_however_its_conditions_are_written[0]",
        "combinations_rows::test_a_row_one_step_took_is_no_later_step_s_however_its_conditions_are_written[1]",
        "combinations_rows::test_a_row_one_step_took_is_no_later_step_s_however_its_conditions_are_written[2]",
        "combinations_rows::test_a_row_one_step_took_is_no_later_step_s_however_its_conditions_are_written[3]",
        "combinations_rows::test_a_row_one_step_took_is_no_later_step_s_however_its_conditions_are_written[4]",
        "combinations_rows::test_a_step_again_after_another_step_is_after_the_first_time_too[0]",
        "combinations_rows::test_a_step_again_is_a_row_strictly_after_it_not_another_row_of_its_moment[0]",
        "combinations_rows::test_a_step_again_is_a_row_strictly_after_it_not_another_row_of_its_moment[1]",
        "combinations_rows::test_a_step_again_is_a_row_strictly_after_it_not_another_row_of_its_moment[2]",
        "combinations_rows::test_a_step_again_is_a_row_strictly_after_it_not_another_row_of_its_moment[3]",
        "combinations_rows::test_a_step_again_is_a_row_strictly_after_it_not_another_row_of_its_moment[4]",
        "combinations_rows::test_a_step_again_is_a_row_strictly_after_it_not_another_row_of_its_moment[5]",
        "combinations_rows::test_a_step_of_any_row_and_a_later_one_of_some_rows_take_two_rows[0]",
        "combinations_rows::test_a_step_written_as_a_day_is_reached_on_the_day_of_the_step_before_and_says_so[0]",
        "combinations_rows::test_two_purchases_of_one_moment_are_not_a_purchase_and_one_again[0]",
        "combinations_rows::test_two_rows_of_one_moment_are_two_rows_whether_or_not_a_key_tells_them_apart[0]",
        "combinations_rows::test_two_rows_of_one_moment_are_two_rows_whether_or_not_a_key_tells_them_apart[1]",
        "semantics::test_a_breakdown_both_binned_and_timed_is_refused[0]",
        "semantics::test_a_funnel_counts_a_step_only_after_the_one_before_it[0]",
        "semantics::test_a_funnel_over_days_written_without_dashes_counts_its_steps[0]",
        "semantics::test_a_funnel_refuses_what_it_would_leave_out[0]",
        "semantics::test_a_funnel_step_is_reached_by_its_first_row_after_the_step_before[0]",
        "semantics::test_a_step_repeating_the_one_before_is_another_row_after_it[0]",
        "semantics::test_a_measure_whose_fields_would_be_left_out_is_refused[0]",
        "semantics::test_a_measure_whose_fields_would_be_left_out_is_refused[1]",
        "combinations_rows::test_the_time_since_the_row_before_is_over_the_rows_the_rules_and_conditions_keep[0]",
        "combinations_rows::test_the_time_since_the_row_before_is_over_the_rows_the_rules_and_conditions_keep[1]",
        "combinations_rows::test_the_time_since_the_row_before_is_over_the_rows_the_rules_and_conditions_keep[2]",
    }
)
IN_SCOPE = M1_SCOPE | M2_SCOPE | M3_SCOPE | M3_ROWS_IN | M3_SHAPES


@dataclass
class Calls:
    planned: int = 0
    unplanned: list[str] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)  # planned, but refused by one side only
    differ: list[str] = field(default_factory=list)
    # Refusals phase 1 gives through compile_spec that the plan compiler gives too.
    refused_alike: int = 0
    # Answers equal but for a time bucket phase 1 gives as text and the plan as the DATE
    # its Project declares (§2.4 I14): the test reads the plan's values in phase 1's form.
    retyped: list[str] = field(default_factory=list)
    # Answers equal but for the order of rows phase 1 leaves tied (TIES).
    reordered: list[str] = field(default_factory=list)


def _as_day(value):
    """A time bucket phase 1 gives as text, as the day it is."""
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}( 00:00:00(\.0+)?)?", value):
        return date.fromisoformat(value[:10])
    return value


def _retyped(new: list[tuple], old: list[tuple]) -> list[tuple] | None:
    """`new` in `old`'s form when the two differ only by days written as text."""
    if len(new) != len(old):
        return None
    shaped = []
    for n, o in zip(new, old, strict=True):
        if len(n) != len(o) or tuple(map(_as_day, o)) != n:
            return None
        shaped.append(o)
    return shaped


def _plan_rows(snapshot, spec, rows):
    compiled = compile_plan(snapshot, spec, today_is=TODAY)
    db = test_query_semantics.loaded(snapshot, rows)
    ran = [list(r) for r in test_query_semantics._ran(db, compiled.sql)]
    own, _ = answer_rows(compiled, ran)
    return [tuple(test_query_semantics._plain(v) for v in r) for r in own]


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
            if sorted(map(repr, new)) == sorted(map(repr, old)):
                calls.reordered.append(f"plan {new!r} / phase 1 {old!r}"[:300])
                return new
            shaped = _retyped(new, old)
            if shaped is not None:
                calls.retyped.append(f"plan {new!r} / phase 1 {old!r}"[:300])
                return shaped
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


_RAN: dict[tuple[int, str], tuple[Calls, BaseException | None]] = {}


def ran(case: str) -> tuple[Calls, BaseException | None]:
    """A case run once however many tests read it, in this process: a process forked
    from one that ran it (the mutation gate's, each mutant's) runs it again on its own
    code."""
    key = (os.getpid(), case)
    if key not in _RAN:
        _RAN[key] = run_case(*CASES[case])
    return _RAN[key]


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
    assert bool(calls.retyped) == (case in RETYPED), calls.retyped
    assert not calls.reordered or case in TIES, calls.reordered


def test_the_cases_in_scope_are_the_single_table_ones_listed():
    found = set()
    for case in CASES:
        calls, _ = ran(case)
        if calls.planned and not calls.unplanned:
            found.add(case)
    assert found == IN_SCOPE, (sorted(found - IN_SCOPE), sorted(IN_SCOPE - found))
