"""An answer compared with the gold by each column's type, not by six significant digits
of every value: a count exactly, a decimal at its scale, a double within the tolerance of
a sum's order, a day as a day, NULL apart from 0; order only for a top N, and a top N's
tied last places with any of the tied rows."""

from decimal import Decimal

import duckdb
import pytest
import sqlglot
from trino_duckdb import to_duckdb

from core.analysis.athena import QueryResult
from core.query.evaluate import (
    compare_results,
    fixed_days,
    range_edges,
    same_result,
    tie_query,
)


def result(rows, types=(), columns=None):
    width = len(rows[0]) if rows else len(types)
    return QueryResult(columns or [f"c{i}" for i in range(width)], rows, 0, types=tuple(types))


def test_a_count_differing_in_its_seventh_digit_is_another_count():
    """Six significant digits read 36,799,692 and 36,799,686 as one number."""
    gold, answer = result([["36799692"]], ["bigint"]), result([["36799686"]], ["bigint"])
    assert same_result(gold, answer)  # the old reading, kept for the pins
    assert not compare_results(gold, answer).match


def test_a_decimal_compares_at_its_scale_and_a_double_within_a_sums_order():
    decimal = ["decimal(38,2)"]
    assert compare_results(result([["10.50"]], decimal), result([["10.5"]], decimal)).match
    assert not compare_results(result([["10.50"]], decimal), result([["10.51"]], decimal)).match
    double = ["double"]
    near = result([["34056085811.000001"]], double)
    assert compare_results(result([["34056085811"]], double), near).match
    assert not compare_results(
        result([["34056085811"]], double), result([["34056080000"]], double)
    ).match


def test_a_double_against_a_decimal_is_read_by_the_gold_with_a_doubles_tolerance():
    verdict = compare_results(
        result([["10.50"]], ["decimal(38,2)"]), result([["10.5000000001"]], ["double"])
    )
    assert verdict.match and verdict.mixed == ("decimal~float",)


def test_null_is_not_zero():
    assert not compare_results(
        result([["a", None]], ["varchar", "bigint"]), result([["a", "0"]], ["varchar", "bigint"])
    ).match


def test_days_compare_as_days_and_times_as_instants():
    assert compare_results(
        result([["2026-07-01"]], ["date"]), result([["2026-07-01 00:00:00"]], ["date"])
    ).match
    assert compare_results(
        result([["2026-07-01 13:00:00.000"]], ["timestamp"]),
        result([["2026-07-01 13:00:00"]], ["timestamp"]),
    ).match
    assert not compare_results(
        result([["2026-07-01 13:00:00"]], ["timestamp"]),
        result([["2026-07-01 13:00:01"]], ["timestamp"]),
    ).match


def test_rows_are_a_multiset_unless_order_is_asked_and_extra_columns_are_allowed():
    gold = result([["KR", "10"], ["JP", "5"]], ["varchar", "bigint"])
    swapped = result([["5", "JP", "일본"], ["10", "KR", "한국"]], ["bigint", "varchar", "varchar"])
    verdict = compare_results(gold, swapped)
    assert verdict.match and verdict.mapping == (1, 0)
    assert not compare_results(gold, swapped, ordered=True).match


def test_types_not_told_are_inferred_and_said_so():
    verdict = compare_results(result([["3"]]), result([["3"]]))
    assert verdict.match and verdict.inferred == (0,)


GOODS = [("g1", 30), ("g2", 20), ("g3", 20), ("g4", 20), ("g5", 5)]
TOP3 = "SELECT goods_cd, sum(n) AS n FROM t GROUP BY 1 ORDER BY n DESC LIMIT 3"


def _run(sql: str) -> QueryResult:
    db = duckdb.connect()
    db.execute("CREATE TABLE t (goods_cd VARCHAR, n BIGINT)")
    db.executemany("INSERT INTO t VALUES (?, ?)", GOODS)
    [duck] = sqlglot.transpile(sql, read="trino", write="duckdb")
    found = db.sql(duck)
    return QueryResult(
        [c[0] for c in found.description],
        [[None if v is None else str(v) for v in row] for row in found.fetchall()],
        0,
    )


@pytest.mark.parametrize(
    ("answer", "match"),
    [
        ([["g1", "30"], ["g2", "20"], ["g3", "20"]], True),
        ([["g1", "30"], ["g4", "20"], ["g2", "20"]], True),  # another two of the tied three
        ([["g2", "20"], ["g1", "30"], ["g3", "20"]], False),  # out of rank order
        ([["g2", "20"], ["g3", "20"], ["g4", "20"]], False),  # the first place left out
        ([["g1", "30"], ["g2", "20"], ["g5", "5"]], False),  # a row below the last place
    ],
)
def test_a_top_n_whose_last_places_tie_passes_with_any_of_the_tied_rows_in_order(answer, match):
    gold, ties = _run(TOP3), _run(tie_query(TOP3))
    verdict = compare_results(gold, result(answer, ["varchar", "bigint"]), ordered=True, ties=ties)
    assert verdict.match is match


def test_a_gold_that_is_no_top_n_has_no_tie_query():
    assert tie_query("SELECT goods_cd FROM t") is None
    assert tie_query("SELECT goods_cd, n FROM t ORDER BY n DESC") is None


def test_a_share_is_said_with_its_wilson_interval():
    from core.stats import wilson

    low, high = wilson(27, 30)
    assert 0.73 < low < 0.75 and 0.96 < high < 0.97
    assert wilson(0, 0) == (0.0, 1.0)
    assert wilson(30, 30)[1] == 1.0


RANKED = [("g1", 60), ("g2", 50), ("g3", 40), ("g4", 30), ("g5", 20), ("g6", 10)]
PLACES_3_TO_5 = "SELECT goods_cd, sum(n) AS n FROM t GROUP BY 1 ORDER BY n DESC OFFSET 2 LIMIT 3"


def _run_on(rows, sql):
    db = duckdb.connect()
    db.execute("CREATE TABLE t (goods_cd VARCHAR, n BIGINT)")
    db.executemany("INSERT INTO t VALUES (?, ?)", rows)
    [duck] = sqlglot.transpile(sql, read="trino", write="duckdb")
    found = db.sql(duck)
    return QueryResult(
        [c[0] for c in found.description],
        [[None if v is None else str(v) for v in row] for row in found.fetchall()],
        0,
    )


def test_places_after_an_offset_are_compared_to_those_places_not_the_top():
    """OFFSET 2 LIMIT 3 is the 3rd to 5th places: read against the top 3, a right answer
    held two rows the tied set did not."""
    gold, ties = _run_on(RANKED, PLACES_3_TO_5), _run_on(RANKED, tie_query(PLACES_3_TO_5))
    right = result([["g3", "40"], ["g4", "30"], ["g5", "20"]], ["varchar", "bigint"])
    assert compare_results(gold, right, ordered=True, ties=ties).match
    shifted = result([["g2", "50"], ["g3", "40"], ["g4", "30"]], ["varchar", "bigint"])
    assert not compare_results(gold, shifted, ordered=True, ties=ties).match


@pytest.mark.parametrize(
    ("answer", "match"),
    [
        ([["g2", "20"], ["g3", "20"]], True),
        ([["g4", "20"], ["g2", "20"]], True),  # any two of the three tied at 20
        ([["g1", "30"], ["g2", "20"]], False),  # the first place is before the offset
        ([["g2", "20"], ["g5", "5"]], False),  # a row below the window
    ],
)
def test_an_offset_window_whose_places_tie_passes_with_any_of_the_tied_rows(answer, match):
    window = "SELECT goods_cd, sum(n) AS n FROM t GROUP BY 1 ORDER BY n DESC OFFSET 1 LIMIT 2"
    gold, ties = _run(window), _run(tie_query(window))
    verdict = compare_results(gold, result(answer, ["varchar", "bigint"]), ordered=True, ties=ties)
    assert verdict.match is match


def test_a_month_written_as_text_is_the_first_day_of_that_month_as_a_date():
    """A monthly figure keyed by '2026-07' in the gold and by the DATE 2026-07-01 in the
    answer is the same month; a day inside the month is not."""
    gold = result([["2026-07", "10"], ["2026-08", "20"]], ["varchar", "bigint"])
    by_date = result([["2026-07-01", "10"], ["2026-08-01", "20"]], ["date", "bigint"])
    assert compare_results(gold, by_date).match
    mid = result([["2026-07-15", "10"], ["2026-08-01", "20"]], ["date", "bigint"])
    assert not compare_results(gold, mid).match
    # Text against text is compared as written: nothing says either is a day.
    as_text = result([["2026-07-01", "10"], ["2026-08-01", "20"]], ["varchar", "bigint"])
    assert not compare_results(gold, as_text).match


def test_a_day_as_a_date_is_that_day_at_midnight_as_a_timestamp():
    """DATE_TRUNC('month', <timestamp>) keys a month by a TIMESTAMP at midnight, the same
    over a DATE by a DATE: the same months. A time after midnight is not that day."""
    gold = result([["2026-07-01 00:00:00.000", "10"]], ["timestamp(3)", "bigint"])
    by_date = result([["2026-07-01", "10"]], ["date", "bigint"])
    assert compare_results(gold, by_date).match
    assert compare_results(by_date, gold).match
    later = result([["2026-07-01 09:30:00.000", "10"]], ["timestamp(3)", "bigint"])
    assert not compare_results(later, by_date).match


@pytest.mark.parametrize(
    "gold_form, answer_form",
    [
        (g, a)
        for g in ("timestamp(3)", "date", "varchar")
        for a in ("timestamp(3)", "date", "varchar")
    ],
)
def test_a_day_keys_alike_as_a_midnight_timestamp_a_date_or_its_text(gold_form, answer_form):
    """A gold's day in any of its forms ('2026-06-01 00:00:00.000', DATE '2026-06-01',
    '2026-06-01') is one key with a right answer's in any other: a day spine shown with
    its midnight never fails an answer by its calendar day."""
    written = {"timestamp(3)": "{} 00:00:00.000", "date": "{}", "varchar": "{}"}

    def by(form):
        rows = [[written[form].format(d), n] for d, n in (("2026-06-01", "5"), ("2026-06-02", "7"))]
        return result(rows, [form, "bigint"])

    assert compare_results(by(gold_form), by(answer_form)).match


def test_a_time_after_midnight_is_not_its_calendar_day_in_any_form():
    noon = result([["2026-06-01 12:00:00.000", "5"]], ["timestamp(3)", "bigint"])
    for form in ("date", "varchar"):
        day = result([["2026-06-01", "5"]], [form, "bigint"])
        assert not compare_results(noon, day).match
        assert not compare_results(day, noon).match


GAME_KEY = [[0, 1]]  # game_id, and its name as an alternative key


def test_an_answer_by_the_name_matches_a_gold_keyed_by_the_code_when_they_are_one_to_one():
    gold = result([["1", "Alpha", "10"], ["2", "Beta", "20"]], ["bigint", "varchar", "bigint"])
    by_name = result([["Beta", "20"], ["Alpha", "10"]], ["varchar", "bigint"])
    by_code = result([["2", "20"], ["1", "10"]], ["bigint", "bigint"])
    assert compare_results(gold, by_name, alternatives=GAME_KEY).match
    assert compare_results(gold, by_code, alternatives=GAME_KEY).match
    # Without alternatives every gold column is wanted.
    assert not compare_results(gold, by_name).match


def test_a_name_two_codes_share_is_no_key_an_answer_by_it_merges_them():
    gold = result([["1", "Alpha", "10"], ["2", "Alpha", "20"]], ["bigint", "varchar", "bigint"])
    merged = result([["Alpha", "30"]], ["varchar", "bigint"])
    split = result([["Alpha", "10"], ["Alpha", "20"]], ["varchar", "bigint"])
    assert not compare_results(gold, merged, alternatives=GAME_KEY).match
    assert not compare_results(gold, split, alternatives=GAME_KEY).match
    by_code = result([["1", "10"], ["2", "20"]], ["bigint", "bigint"])
    assert compare_results(gold, by_code, alternatives=GAME_KEY).match


def test_a_month_written_as_text_is_a_timestamp_at_its_first_midnight_too():
    """A month keyed by DATE_TRUNC over a timestamp in the gold, by SUBSTR(…, 1, 7) in the
    answer: the same months."""
    gold = result([["2026-07-01 00:00:00.000", "10"]], ["timestamp(3)", "double"])
    as_text = result([["2026-07", "10"]], ["varchar", "double"])
    assert compare_results(gold, as_text).match
    mid = result([["2026-07-15 00:00:00.000", "10"]], ["timestamp(3)", "double"])
    assert not compare_results(mid, as_text).match


# A gold that also selects the day its own condition fixes it to (the question's one day):
# the answer may leave that column out, and may hold it (an answer's extra columns are its
# own); any other column, or a day column of more than one value, is still wanted.
DAY = frozenset({"2026-07-28"})


def test_a_gold_column_of_the_one_day_its_condition_fixes_may_be_left_out():
    gold = result([["2026-07-28", "417932", "280562"]], ["varchar", "bigint", "bigint"])
    answer = result([["417932", "280562"]], ["bigint", "bigint"])
    assert not compare_results(gold, answer).match
    verdict = compare_results(gold, answer, days=DAY)
    assert verdict.match and "2026-07-28" in verdict.reason
    # Held, it is read as any other column.
    held = result([["2026-07-28", "417932", "280562"]], ["date", "bigint", "bigint"])
    assert compare_results(gold, held, days=DAY).match


def test_the_days_column_is_optional_on_every_row_of_a_grouped_gold():
    types = ["date", "varchar", "bigint"]
    gold = result([["2026-07-28", "kr", "10"], ["2026-07-28", "jp", "4"]], types)
    answer = result([["kr", "10"], ["jp", "4"]], ["varchar", "bigint"])
    assert compare_results(gold, answer, days=DAY).match
    assert not compare_results(gold, result([["kr", "10"], ["jp", "5"]]), days=DAY).match


def test_a_day_other_than_the_fixed_one_or_two_days_are_still_wanted():
    answer = result([["417932"]], ["bigint"])
    other = result([["2026-07-27", "417932"]], ["date", "bigint"])
    assert not compare_results(other, answer, days=DAY).match
    two = result([["2026-07-27", "1"], ["2026-07-28", "1"]], ["date", "bigint"])
    assert not compare_results(two, result([["1"], ["1"]], ["bigint"]), days=DAY).match


def test_a_constant_column_that_is_no_day_is_still_wanted():
    gold = result([["game_a", "417932"]], ["varchar", "bigint"])
    assert not compare_results(gold, result([["417932"]], ["bigint"]), days=DAY).match


def test_an_answer_stating_another_day_does_not_pass_by_the_left_out_column():
    gold = result([["2026-07-28", "417932"]], ["date", "bigint"])
    wrong = result([["2026-07-27", "417932"]], ["date", "bigint"])
    verdict = compare_results(gold, wrong, days=DAY)
    assert not verdict.match


def test_the_days_a_golds_conditions_fix_are_its_one_day_conditions():
    one = """SELECT '2026-07-28' AS base_dt,
             (SELECT COUNT(*) FROM t WHERE t."base_dt" = '2026-07-28'
              AND NOT EXISTS (SELECT 1 FROM u WHERE u.base_dt = t.base_dt)) AS n"""
    assert fixed_days(one) == {"2026-07-28"}
    assert fixed_days("SELECT 1 FROM t WHERE d = DATE '2026-07-28'") == {"2026-07-28"}
    same = "SELECT 1 FROM t WHERE d BETWEEN '2026-07-28' AND '2026-07-28'"
    assert fixed_days(same) == {"2026-07-28"}
    week = "SELECT 1 FROM t WHERE d BETWEEN '2026-07-20' AND '2026-07-26'"
    assert fixed_days(week) == set()
    assert fixed_days("SELECT 1 FROM t WHERE d >= '2026-07-28'") == set()
    assert fixed_days("not sql at all (") == set()


# A gold bucketing a number by its start (FLOOR(level / 10) * 10) against the compiler's
# labels of the same ranges (compiler/single.bins): '< 10', '10~20', '≥ 60'.
BUCKETS = [["2026-06-10", "0", "34"], ["2026-06-10", "10", "529"], ["2026-06-10", "60", "6"]]
LABELS = [["2026-06-10", "< 10", "34"], ["2026-06-10", "10~20", "529"], ["2026-06-10", "≥ 60", "6"]]


def test_a_bucket_start_is_the_range_its_label_names_either_way_round():
    gold = result(BUCKETS, ["varchar", "bigint", "bigint"])
    verdict = compare_results(gold, result(LABELS, ["date", "varchar", "bigint"]))
    assert verdict.match and "int~range" in verdict.mixed
    assert compare_results(
        result(LABELS, ["varchar", "varchar", "bigint"]),
        result(BUCKETS, ["date", "bigint", "bigint"]),
    ).match
    other = [[*row[:2], str(int(row[2]) + 1)] if row[1] == "≥ 60" else row for row in LABELS]
    assert not compare_results(gold, result(other, ["date", "varchar", "bigint"])).match


def test_ranges_of_another_width_or_a_number_inside_a_range_are_not_its_range():
    wide = [["< 20", "34"], ["20~40", "529"], ["≥ 40", "6"]]
    starts = result([["0", "34"], ["20", "529"], ["40", "6"]], ["bigint"] * 2)
    assert compare_results(starts, result(wide)).match
    # Buckets of 10 against ranges of 20: 0 and 10 both below 20, one range for two rows.
    assert not compare_results(
        result([["0", "34"], ["10", "529"], ["40", "6"]], ["bigint"] * 2), result(wide)
    ).match
    inside = result([["15", "34"]], ["bigint"] * 2)
    assert not compare_results(inside, result([["10~20", "34"]])).match


def test_labels_that_are_no_one_set_of_ranges_are_text():
    assert range_edges(["< 10", "10~20", "≥ 20", None]) == (Decimal(10), Decimal(20))
    assert range_edges(["10~30", "20~30"]) is None  # a span over an edge
    assert range_edges(["< 20", "10~20"]) is None  # '< a' above the lowest edge
    assert range_edges(["10~20", "≥ 10"]) is None  # '≥ b' below the highest
    assert range_edges(["10~20", "기타"]) is None
    assert range_edges([None]) is None


def test_the_first_n_by_a_total_at_its_digits_have_their_ties():
    """A plan orders a total of doubles by the digits one holds (definition table
    compare.digits): 0.1 and 0.2 added up are tied with 0.3 for the second place."""
    total = "TRY_CAST(FORMAT('%.14e', sum(n)) AS DOUBLE)"
    first = f"SELECT goods_cd, sum(n) AS n FROM t GROUP BY 1 ORDER BY {total} DESC LIMIT 2"
    db = duckdb.connect()
    db.execute("CREATE TABLE t (goods_cd VARCHAR, n DOUBLE)")
    sold = [("g1", 0.5), ("g2", 0.3), ("g3", 0.1), ("g3", 0.2), ("g4", 0.2)]
    db.executemany("INSERT INTO t VALUES (?, ?)", sold)
    ties = tie_query(first)
    assert ties is not None
    assert {r[0] for r in db.sql(to_duckdb(ties)).fetchall()} == {"g1", "g2", "g3"}
