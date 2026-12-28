"""A condition by how long it is from one moment of a row to another, as a question about a
document's definition quotes it (core.query.restated_rows): read in any language, from which
time to which, in the longest unit that is whole. Synthetic data (the jobs of
test_plan_elapsed)."""

import sys
from pathlib import Path
from typing import get_args

import pytest

from core.query.restated_rows import _Reader
from core.query.spec import ConditionTree, ElapsedUnit
from core.query.written_sql import Reader

sys.path.insert(0, str(Path(__file__).parent))
from test_plan_elapsed import JOBS, SHOPS
from test_query_semantics import snapshot

LABELS = {"opened_at": "Opened", "promised_at": "Promised", "finished_at": "Finished"}
NAMED = snapshot(
    [
        JOBS.model_copy(
            update={
                "columns": [
                    c.model_copy(update={"label": LABELS.get(c.name, "")}) for c in JOBS.columns
                ]
            }
        ),
        SHOPS,
    ]
)


@pytest.mark.parametrize(
    ("sql", "said"),
    [
        ("jobs.promised_at <= jobs.opened_at + INTERVAL '24' HOUR", "Promised - Opened ≤ 24 h"),
        (
            "jobs.finished_at > jobs.promised_at + INTERVAL '10' MINUTE",
            "Finished - Promised > 10 min",
        ),
        (
            "jobs.finished_at > jobs.promised_at + INTERVAL '90' SECOND",
            "Finished - Promised > 90 s",
        ),
        (
            "DATE_DIFF('second', jobs.promised_at, jobs.finished_at) > 0",
            "Finished - Promised > 0 s",
        ),
        (
            "DATE_DIFF('second', jobs.opened_at, jobs.finished_at) <= 86400",
            "Finished - Opened ≤ 24 h",
        ),
        (
            "DATE_DIFF('second', jobs.opened_at, jobs.finished_at) <= 5400",
            "Finished - Opened ≤ 90 min",
        ),
        (
            "DATE_DIFF('minute', jobs.opened_at, jobs.finished_at) <= 120",
            "Finished - Opened ≤ 120 min",
        ),
        ("DATE_DIFF('day', DATE(jobs.opened_at), jobs.due_on) >= 2", "due_on - Opened ≥ 2 d"),
        (
            "jobs.finished_at <= COALESCE(jobs.redone_at, jobs.promised_at) + INTERVAL '1' HOUR",
            "Finished - redone_at / Promised ≤ 1 h",
        ),
        (
            "DATE_DIFF('minute', jobs.opened_at, GREATEST(jobs.promised_at, jobs.finished_at)) < 5",
            "max(Promised, Finished) - Opened < 5 min",
        ),
        (
            "DATE_DIFF('minute', LEAST(jobs.promised_at, jobs.finished_at), jobs.redone_at) < 5",
            "redone_at - min(Promised, Finished) < 5 min",
        ),
        (
            "DATE_DIFF('day', DATE '2026-07-01', DATE(jobs.opened_at)) < 5",
            "Opened - 2026-07-01 < 5 d",
        ),
        # The day a question is asked of is said in no language of its own.
        ("DATE_DIFF('day', DATE(jobs.opened_at), CURRENT_DATE) > 30", "Opened > 30 d"),
        (
            "DATE_DIFF('day', DATE(jobs.opened_at), LEAST(DATE(jobs.finished_at), CURRENT_DATE))"
            " > 30",
            "min(Finished) - Opened > 30 d",
        ),
        (
            "DATE_DIFF('minute', jobs.opened_at, jobs.finished_at) / 60.0 > 24",
            "(Finished - Opened, min) / 60 > 24",
        ),
        (
            "DATE_DIFF('hour', jobs.opened_at, jobs.finished_at) > jobs.fee",
            "Finished - Opened > fee",
        ),
    ],
)
def test_a_time_between_is_read_in_any_language(sql, said):
    assert _Reader(NAMED, {})._condition_words(Reader(NAMED).rows(sql)) == said


SIGNS = {"year": "y", "month": "mo", "day": "d", "hour": "h", "minute": "min", "second": "s"}


@pytest.mark.parametrize("unit", get_args(ElapsedUnit))
def test_a_time_in_every_unit_it_is_counted_in_is_read(unit):
    """A limit in months or years, which no document's SQL is read as yet, is of a definition
    read from the words: said beside it, it is worded as the others are."""
    start, end = (
        {"column": {"table": "fix.jobs", "column": name}} for name in ("opened_at", "finished_at")
    )
    lasted = {"elapsed": {"start": start, "end": end, "unit": unit}}
    limit = {"compared": {"expression": lasted, "op": ">=", "value": 7}}
    assert _words(limit) == f"Finished - Opened ≥ 7 {SIGNS[unit]}"
    half = {"op": "/", "left": lasted, "right": {"number": 2}}
    limit = {"compared": {"expression": half, "op": ">=", "value": 7}}
    assert _words(limit) == f"(Finished - Opened, {SIGNS[unit]}) / 2 ≥ 7"


def _words(limit: dict) -> str:
    return _Reader(NAMED, {})._condition_words(ConditionTree.model_validate(limit))
