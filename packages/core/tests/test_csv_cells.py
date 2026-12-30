"""A whole result's file has the cells the screen's own CSV has: both are held to one list of
cases (csv_cells.json, which apps/web src/lib/csv-cells.test.ts reads too)."""

import csv
import io
import json
from pathlib import Path

import pytest

from core.query.csv_cells import BOM, cell, holds_numbers, line

CASES = json.loads((Path(__file__).parent / "csv_cells.json").read_text("utf-8"))


@pytest.mark.parametrize("case", CASES, ids=[f"{c['value']!r}-{c['type']}" for c in CASES])
def test_a_cell_is_written_as_the_screen_writes_it(case):
    assert cell(case["value"], holds_numbers(case["type"])) == case["cell"]


def test_the_cells_read_back_are_the_values_given():
    values = ["a, b", 'say "hi"', "one\ntwo", "", "plain", "三"]
    written = line(values, [False] * len(values))
    assert next(csv.reader(io.StringIO(written, newline=""))) == values


def test_the_mark_that_tells_a_spreadsheet_the_file_is_unicode():
    assert BOM.encode("utf-8") == b"\xef\xbb\xbf"
