"""A definition that is a time between two moments of a row, or rows kept by one, read onto the
catalog as a calculation (core.query.document_calculation): the number of an INTERVAL is held
to the document's words, and written in the unit it is told in; a day counted from is one the
document writes, and two readings are one where they keep the same rows. Synthetic data (the
jobs of test_plan_elapsed); the model's records are written here."""

import sys
from pathlib import Path

import pytest

from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation
from core.query import document_calculation as dc
from core.query.held import HeldDefinition

sys.path.insert(0, str(Path(__file__).parent))
from figure_sql import held_to_words
from test_plan_elapsed import KNOWN, ROWS, T, answered

from core.query.spec import QuerySpec

RUSH = "A rush job is one we promised no more than 24 hours after it was opened."
IN_TIME = "A job is in time when it was finished at or before the time promised."


def definition(word: str, said: str) -> DocumentDefinition:
    return DocumentDefinition(word=word, meaning=said, document_id="d1", quotes=[said])


def read_as(said: str, word: str = "Rush job", **record) -> ReadCalculation | list[dc.Fault]:
    return held_to_words(KNOWN, definition(word, said), (), record)


def held(said: str, **record) -> HeldDefinition:
    found = read_as(said, **record)
    assert isinstance(found, ReadCalculation) and found.held, found
    return HeldDefinition.model_validate(found.held)


def faults(said: str, **record) -> list[str]:
    found = read_as(said, **record)
    assert isinstance(found, list), found
    return [f.code for f in found]


def jobs(condition: str, said: str = RUSH) -> HeldDefinition:
    return held(said, kind="condition", condition=condition)


def number_of(asked: QuerySpec) -> list[tuple]:
    return answered(asked, known=KNOWN, rows=ROWS, today=T)[1]


# ---- its numbers -----------------------------------------------------------------------


def test_a_limit_is_the_number_and_the_unit_the_words_write():
    rush = jobs("jobs.promised_at <= jobs.opened_at + INTERVAL '24' HOUR")
    assert rush.condition.model_dump(exclude_defaults=True) == {
        "compared": {
            "expression": {
                "elapsed": {
                    "start": {"column": {"table": "fix.jobs", "column": "opened_at"}},
                    "end": {"column": {"table": "fix.jobs", "column": "promised_at"}},
                    "unit": "hour",
                }
            },
            "op": "<=",
            "value": 24.0,
        }
    }
    # Promised 10 hours and 10 minutes, 1 day 11 hours 50, 24 hours, 24 hours after.
    assert number_of(dc.alone(rush)) == [(3,)]
    # Another length is one no words write.
    for said in ("INTERVAL '48' HOUR", "INTERVAL '1440' MINUTE", "INTERVAL '2' DAY"):
        condition = f"jobs.promised_at <= jobs.opened_at + {said}"
        found = faults(RUSH, kind="condition", condition=condition)
        if "DAY" in said:  # a day of two times is by their dates or by the clock: say which
            assert found == ["sql"]
        elif "1440" in said:  # as long, and told in a number the words do not write
            assert found == ["number_invented"]
        else:
            assert found == ["number_invented", "number_unused"]


def test_a_day_of_the_words_and_which_of_two_times_is_first_need_no_number():
    within = "A quick job is one finished within a day of the time it was opened."
    by_date = "DATE_DIFF('day', DATE(jobs.opened_at), DATE(jobs.finished_at))"
    assert jobs(f"{by_date} <= 1", within).condition.compared.value == 1
    assert jobs("jobs.finished_at <= jobs.opened_at + INTERVAL '1' HOUR", within)
    late = "DATE_DIFF('minute', jobs.promised_at, jobs.finished_at)"
    in_time = jobs(f"{late} <= 0", IN_TIME)
    assert number_of(dc.alone(in_time)) == [(1,)]
    # Two of a unit are a number the words write or nobody does.
    assert faults(within, kind="condition", condition=f"{by_date} <= 2") == ["number_invented"]
    assert faults(IN_TIME, kind="condition", condition=f"{late} <= 5") == ["number_invented"]
    # So is a 1 a number of the row that is no time is held against.
    dear = "A dear job is one whose fee, times itself, is high."
    of_fee = "jobs.fee * jobs.fee > 1"
    assert faults(dear, kind="condition", condition=of_fee) == ["number_invented"]


def test_hours_told_from_minutes_need_no_sixty_and_a_number_of_them_does():
    wait = "The wait is how many hours late a job was finished, against the time promised."
    late = "DATE_DIFF('minute', jobs.promised_at, jobs.finished_at)"
    assert held(wait, kind="figure", figure=f"{late} / 60.0").figure is not None
    assert faults(wait, kind="figure", figure=f"{late} / 61.0") == ["number_invented"]


def test_a_day_counted_from_is_one_the_words_write():
    since = "The age of a job is the days from {} to the day it was opened."
    age = "DATE_DIFF('day', DATE '2026-06-01', DATE(jobs.opened_at))"
    assert held(since.format("2026-06-01"), kind="figure", figure=age).figure is not None
    assert held(since.format("June 1, 2026"), kind="figure", figure=age).figure is not None
    assert faults(since.format("the first day"), kind="figure", figure=age) == ["value_unsaid"]
    # The day the words write, counted from by nothing, is not said to be done.
    plain = since.format("2026-06-01")
    assert "number_unused" in faults(plain, kind="figure", figure="jobs.fee")


OLD = {
    "en": "An old job is one opened before July 3, 2026.",
    "ko": "옛 작업은 2026년 7월 3일 전에 연 작업이다.",
    "ja": "旧案件とは2026年7月3日より前に受けた案件をいう。",
}


@pytest.mark.parametrize("lang", OLD)
def test_the_first_instant_of_a_day_is_the_day_where_it_tells_the_rows_apart_so(lang):
    """Two readings of one sentence, one by the date and one by the clock at midnight, were
    taken for two conditions (2026-12-27)."""
    midnight = "TIMESTAMP '2026-07-03 00:00:00'"
    for sign, turned, count in (("<", ">", 2), (">=", "<=", 2)):
        by_date = jobs(f"DATE(jobs.opened_at) {sign} DATE '2026-07-03'", OLD[lang])
        assert number_of(dc.alone(by_date)) == [(count,)]
        for written in (
            f"jobs.opened_at {sign} {midnight}",
            f"{midnight} {turned} jobs.opened_at",
            f"jobs.opened_at {sign} TIMESTAMP '2026-07-03 00:00'",
            f"jobs.opened_at {sign} CAST('2026-07-03T00:00:00.000' AS TIMESTAMP)",
        ):
            assert jobs(written, OLD[lang]) == by_date
    # A time is after midnight of the day, or at it, on the day itself; another hour is no day's.
    for apart in (f"> {midnight}", f"<= {midnight}", "< TIMESTAMP '2026-07-03 01:00:00'"):
        assert jobs(f"jobs.opened_at {apart}", OLD[lang]).condition.value.startswith("2026-07-03 0")
    # Of a column that holds days it is the day, however it is held against it.
    for sign in ("<", "<=", ">", ">=", "=", "!="):
        by_date = jobs(f"jobs.due_on {sign} DATE '2026-07-03'", OLD[lang])
        assert jobs(f"jobs.due_on {sign} {midnight}", OLD[lang]) == by_date


def test_an_hour_and_a_half_is_written_in_minutes_and_held_to_its_own_words():
    said = "A slow job is one finished more than 1.5 hours after the time promised."
    slow = jobs("jobs.finished_at > jobs.promised_at + INTERVAL '1.5' HOUR", said)
    told = slow.condition.compared
    assert (told.expression.elapsed.unit, told.op, told.value) == ("minute", ">", 90)
    assert number_of(dc.alone(slow)) == [(1,)]
    # Ninety minutes are as long, and a number the words do not write.
    condition = "jobs.finished_at > jobs.promised_at + INTERVAL '90' MINUTE"
    found = faults(said, kind="condition", condition=condition)
    assert found == ["number_invented", "number_unused"]


def test_the_day_asked_of_moves_with_the_question():
    open_still = "An old job is one opened more than 20 days ago."
    old = jobs("DATE_DIFF('day', DATE(jobs.opened_at), CURRENT_DATE) > 20", open_still)
    assert old.condition.compared.expression.elapsed.end.today
    assert number_of(dc.alone(old)) == [(3,)]


def test_a_class_by_how_long_it_took():
    said = "Speed: a job finished within 3 hours of the time promised is near, any other is far."
    limit = "jobs.finished_at <= jobs.promised_at + INTERVAL '3' HOUR"
    each = [{"name": "near", "condition": limit}, {"name": "far", "rest": "any other"}]
    speed = held(said, word="Speed", kind="classes", classes=each)
    assert [b.label for b in speed.labels.branches] == ["near"] and speed.labels.otherwise == "far"


# ---- two readings of one definition ----------------------------------------------------


@pytest.mark.parametrize(
    ("one", "other", "alike"),
    [
        (
            "jobs.promised_at <= jobs.opened_at + INTERVAL '24' HOUR",
            "DATE_DIFF('second', jobs.opened_at, jobs.promised_at) <= 86400",
            True,
        ),
        (
            "jobs.promised_at <= jobs.opened_at + INTERVAL '24' HOUR",
            "jobs.promised_at - INTERVAL '24' HOUR <= jobs.opened_at",
            True,
        ),
        (
            "jobs.promised_at <= jobs.opened_at + INTERVAL '24' HOUR",
            "DATE_DIFF('second', jobs.opened_at, jobs.promised_at) / 3600.0 <= 24",
            True,
        ),
        # Hours counted whole are 24 up to the 25th; the day it falls on is another thing.
        (
            "jobs.promised_at <= jobs.opened_at + INTERVAL '24' HOUR",
            "DATE_DIFF('hour', jobs.opened_at, jobs.promised_at) <= 24",
            False,
        ),
        (
            "jobs.promised_at <= jobs.opened_at + INTERVAL '24' HOUR",
            "DATE_DIFF('day', DATE(jobs.opened_at), DATE(jobs.promised_at)) <= 1",
            False,
        ),
        # Two days, one a text, compared or counted between; and each the other way round.
        ("jobs.paid_on <= jobs.due_on", "DATE_DIFF('day', jobs.due_on, jobs.paid_on) <= 0", True),
        ("jobs.paid_on <= jobs.due_on", "DATE_DIFF('day', jobs.paid_on, jobs.due_on) >= 0", True),
        ("jobs.paid_on <= jobs.due_on", "DATE_DIFF('day', jobs.due_on, jobs.paid_on) < 0", False),
        # A time of day has its day, and a day held against it is by that.
        (
            "DATE(jobs.finished_at) <= jobs.due_on",
            "DATE_DIFF('day', jobs.due_on, DATE(jobs.finished_at)) <= 0",
            True,
        ),
        (
            "jobs.finished_at <= jobs.promised_at",
            "DATE(jobs.finished_at) <= DATE(jobs.promised_at)",
            False,
        ),
    ],
)
def test_two_readings_are_one_where_they_keep_the_same_rows(one, other, alike):
    a, b = (_rows(x) for x in (one, other))
    assert dc.alike(KNOWN, a, b) is alike and dc.alike(KNOWN, b, a) is alike
    if alike:  # as the engine counts them
        assert number_of(dc.alone(a)) == number_of(dc.alone(b))


def _rows(sql: str) -> HeldDefinition:
    """Rows kept by the SQL, with no words to hold it to."""
    read = dc.structured(KNOWN, dc.Record(kind="condition", condition=sql))
    assert read is not None and read.condition is not None
    return HeldDefinition(
        id="doc:d1:x",
        term="x",
        kind="condition",
        table="fix.jobs",
        condition=read.condition,
        words=sql,
        whole=True,
    )
