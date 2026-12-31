"""A figure with no value in any row of a result (core.query.blank_figures): found of a spec's
measures and of what written SQL computes, never of what is stored empty, said to be unknown by
its document, or of a result that shows nothing at all."""

import sys
from pathlib import Path as FilePath

import pytest

from core.analysis.athena import QueryResult
from core.query.blank_figures import (
    BLANK_SAID,
    none_sent_back,
    of_spec,
    of_sql,
    rates_of_none,
    said,
    sent_back,
)
from core.query.spec import Derived, Measure, QuerySpec

sys.path.insert(0, str(FilePath(__file__).parent))
from test_empty_items import KNOWN, ran

HOURS = Measure(table="yard.jobs", aggregation="sum", column="labour", label="labour")
RIGGING = Measure(table="yard.jobs", aggregation="avg", column="rig", label="rigging")
PAINT = Measure(
    table="yard.jobs", aggregation="sum", column="paint", label="paint", when_missing="unknown"
)


def share(of: int, other: int, label: str) -> Measure:
    return Measure(derive=Derived(op="ratio", of=of, other=other), label=label)


def spec(*measures: Measure) -> QuerySpec:
    return QuerySpec(answerable=True, measures=[*measures])


@pytest.mark.parametrize(
    "rows, measures, blank",
    [
        # One of two; beside a name, whatever the name is; two of three.
        ([["hull", "5", None], ["sail", "6", None]], [HOURS, RIGGING], ["rigging"]),
        ([[None, "5", None]], [HOURS, RIGGING], ["rigging"]),
        ([["5", None, None]], [HOURS, RIGGING, share(1, 0, "part")], ["rigging", "part"]),
        # A row that has it; a 0, which is a value.
        ([["hull", "5", None], ["sail", "6", "1"]], [HOURS, RIGGING], []),
        ([["hull", "5", "0"], ["sail", "6", "0.0"]], [HOURS, RIGGING], []),
        # Nothing at all, no row, no measure, rows of another shape: told of elsewhere.
        ([["hull", None, None]], [HOURS, RIGGING], []),
        ([["hull", None]], [RIGGING], []),
        ([], [HOURS, RIGGING], []),
        ([["hull", "sail"]], [], []),
        ([["5"]], [HOURS, RIGGING], []),
        # Not known where a row of it is not, as its document says, nor is what is made of it.
        ([["5", None]], [HOURS, PAINT], []),
        ([["5", None, None]], [HOURS, PAINT, share(1, 0, "part")], []),
        ([["5", None, None]], [HOURS, PAINT, share(0, 1, "part")], []),
        ([["5", None, "2"]], [HOURS, RIGGING, PAINT], ["rigging"]),
    ],
)
def test_the_measures_of_a_spec_with_no_value_in_any_row(rows, measures, blank):
    assert of_spec(rows, spec(*measures)) == blank


PER_JOB = Measure(table="yard.jobs", aggregation="sum", column="paint", divide_by="m1", label="per")
LEFT = Measure(derive=Derived(op="difference", of=0, other=0), label="left")


@pytest.mark.parametrize(
    "rows, measures, of_none",
    [
        # One of two rates, made of figures beside it or by a metric; in each row it has a value in.
        ([["8", "0", "0.5", "0.0"]], [HOURS, RIGGING, share(0, 1, "a"), share(1, 0, "b")], ["b"]),
        ([["hull", "0", "0.5"], ["sail", None, "1"]], [PER_JOB, share(0, 0, "a")], ["per"]),
        ([["0", "0.5", "0"]], [PER_JOB, share(0, 0, "a"), share(0, 0, "b")], ["per", "b"]),
        # A row in which it is some number; both of them 0; a rate with no value, told of as that.
        ([["0", "0.5"], ["0.1", "0.5"]], [PER_JOB, share(0, 0, "a")], []),
        ([["0", "0.0"]], [PER_JOB, share(0, 0, "a")], []),
        ([[None, "0.5"]], [PER_JOB, share(0, 0, "a")], []),
        # A rate alone, and a figure that is none: 0 is what is asked.
        ([["8", "0"]], [HOURS, PER_JOB], []),
        ([["0", "0.5"]], [HOURS, PER_JOB], []),
        ([["5", "0", "0.5"]], [HOURS, LEFT, share(0, 1, "a")], []),
        # No row, no figure, rows of another shape.
        ([], [PER_JOB, share(0, 0, "a")], []),
        ([["hull"]], [], []),
        ([["0"]], [PER_JOB, share(0, 0, "a")], []),
        ([["0", "0.5"], ["0"]], [PER_JOB, share(0, 0, "a")], []),
    ],
)
def test_a_rate_that_is_0_in_every_row_beside_one_that_is_not(rows, measures, of_none):
    assert rates_of_none(rows, spec(*measures)) == of_none


NOWHERE = "FILTER (WHERE paint > 1000)"


@pytest.mark.parametrize(
    "sql, blank",
    [
        # Computed of no row, of a field no object has, of a quotient by 0; in a query below.
        (f"SELECT kind, AVG(rig) {NOWHERE} AS rigging FROM yard.jobs GROUP BY kind", ["rigging"]),
        ("SELECT kind, SUM(TRY_CAST(json_extract_scalar(note, '$.tows') AS DOUBLE)) AS tow "
         "FROM yard.jobs GROUP BY kind", ["tow"]),
        ("SELECT kind, labour / NULLIF(labour - labour, 0) AS per FROM yard.jobs", ["per"]),
        (f"WITH a AS (SELECT kind, AVG(rig) {NOWHERE} AS r, SUM(labour) AS l FROM yard.jobs "
         "GROUP BY kind) SELECT kind, l, ROUND(r, 1) AS rigging, 2 * r AS twice FROM a",
         ["rigging", "twice"]),
        # One row of them has it.
        ("SELECT kind, AVG(rig) FILTER (WHERE kind = 'hull') AS rigging FROM yard.jobs "
         "GROUP BY kind", []),
        # A stored number, empty in each row shown, however it is shown and passed up.
        ("SELECT kind, rig FROM yard.jobs WHERE rig IS NULL", []),
        ("SELECT kind, ROUND(CAST((rig) AS DOUBLE), 1) AS r FROM yard.jobs WHERE rig IS NULL", []),
        ("WITH a AS (SELECT kind, rig AS r FROM yard.jobs WHERE rig IS NULL) "
         "SELECT kind, r FROM a", []),
        # No number, written so; words; nothing shown at all, or no row.
        ("SELECT kind, CAST(NULL AS DOUBLE) AS r FROM yard.jobs", []),
        ("SELECT labour, CASE WHEN labour < 0 THEN 'none' END AS said FROM yard.jobs", []),
        (f"SELECT AVG(rig) {NOWHERE} AS rigging FROM yard.jobs", []),
        (f"SELECT kind, AVG(rig) {NOWHERE} AS r FROM yard.jobs WHERE labour < 0 GROUP BY kind", []),
        # Two queries' rows, one under the other: no one of them computes the column.
        (f"SELECT kind, AVG(rig) {NOWHERE} AS r FROM yard.jobs GROUP BY kind "
         "UNION ALL SELECT berth, AVG(mooring) FILTER (WHERE mooring < 0) FROM yard.boats "
         "GROUP BY berth", []),
    ],
)  # fmt: skip
def test_the_numbers_written_sql_computes_with_no_value_in_any_row(sql, blank):
    assert of_sql(KNOWN, sql, ran()("yard.jobs", sql)) == blank


def test_nothing_is_said_of_a_result_whose_columns_cannot_be_told():
    sql = f"SELECT kind, AVG(rig) {NOWHERE} AS rigging FROM yard.jobs GROUP BY kind"
    rows = [["hull", None]]
    told = QueryResult(["kind", "rigging"], rows, 0, types=["varchar", "double"])
    assert of_sql(KNOWN, sql, told) == ["rigging"]
    # An engine that names no types, or other columns than the text shows; no query.
    assert of_sql(KNOWN, sql, QueryResult(["kind", "rigging"], rows, 0)) == []
    more = QueryResult(["a", "b", "c"], [["x", "y", None]], 0, types=["varchar"] * 2 + ["double"])
    assert of_sql(KNOWN, sql, more) == []
    assert of_sql(KNOWN, "not a query (", told) == []


def test_what_is_said_of_them():
    assert sent_back([]) == "" and said([]) == []
    told = sent_back(["rigging", "tow"])
    assert told.startswith(f"{BLANK_SAID} rigging, tow\n") and "같은 스펙을" in told
    assert "같은 SQL을" in sent_back(["rigging"], sql=True)
    assert none_sent_back([]) == "" and "0입니다: per, b\n" in none_sent_back(["per", "b"])
    [note] = said(["rigging", "tow"])
    assert (note.code, note.params) == ("answer.blank_figure_kept", {"measures": "rigging, tow"})
