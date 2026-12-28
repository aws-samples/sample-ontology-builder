"""The parts of a date a question asks by (definition table date.part), run over rows: the day,
the day of the week, the month, the hour or the minute a row is of, each read from the date's own
column and asked of every day of its table.

The world is a greenhouse: its waterings (`poured_at` a time, `planned_on` a day), the beds they
are of, and the seeds it holds, counted each day it was counted on.
"""

import sys
from datetime import date, datetime, timedelta
from itertools import pairwise
from pathlib import Path

import pytest

from core.knowledge.date_parts import PARTS, part_of, split, with_parts
from core.knowledge.json_columns import own_columns
from core.query.asked_words import READER
from core.query.plan import PlanRefusal, answer_rows
from core.query.plan.date_parts import asks_a_day_of, days_kept_by, with_parts_of
from core.query.plan.errors import ResolveError
from core.query.plan.periods import EVERY_DAY
from core.query.plan.resolve import resolve
from core.query.refusals import KO, to_person
from core.query.spec import (
    Case,
    CaseBranch,
    ColumnRef,
    ColumnsCompared,
    Condition,
    ConditionTree,
    Derived,
    Dimension,
    Expression,
    Gap,
    InnerQuery,
    LabelBranch,
    Labels,
    Measure,
    Period,
    QuerySpec,
    RowsFigure,
    RowsHaving,
    RowsIn,
)

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import (
    TODAY,
    _ran,
    column,
    compiled,
    join,
    loaded,
    run,
    snapshot,
    table,
)

POURS, BEDS, SEEDS = "g.waterings", "g.beds", "g.seeds"

FORMS = {
    # How a time is stored: its type, one of its values, and a time as it writes one.
    "timestamp": ("timestamp", [], lambda t: t),
    "iso": ("string", ["2026-02-03 09:30:00"], lambda t: t.isoformat(sep=" ")),
    "iso_t": ("string", ["2026-02-03T09:30:00"], lambda t: t.isoformat()),
    "compact": ("string", ["20260203093000"], lambda t: t.strftime("%Y%m%d%H%M%S")),
}


def waterings(form: str = "timestamp", **extra):
    kind, seen, _ = FORMS[form]
    return table(
        POURS,
        [
            column("watering_id", "string", "identifier"),
            column("poured_at", kind, "time", label="물 준 때", values=seen),
            column("planned_on", "date", "time", label="예정일"),
            column("bed_id", "string", "identifier"),
            column("litres", "double", "measure"),
        ],
        key_columns=["watering_id"],
        key_verified=True,
        **extra,
    )


BED = table(
    BEDS,
    [
        column("bed_id", "string", "identifier"),
        column("sown_on", "date", "time", label="파종일"),
        column("house", "string", "code"),
    ],
    role="dimension",
    key_columns=["bed_id"],
    key_verified=True,
)
OF_A_BED = join(POURS, BEDS, ("bed_id", "bed_id"))


def seeds(**extra):
    """The seeds held, counted on each day of `base_dt`."""
    return table(
        SEEDS,
        [
            column("base_dt", "string", "time", partition_key=True, label="기준일"),
            column("seed_id", "string", "identifier"),
            column("shelf", "string", "code"),
            column("bags", "bigint", "measure"),
        ],
        role="snapshot",
        temporal_partition_keys=["base_dt"],
        latest_partition={"base_dt": "2026-03-31"},
        earliest_partition={"base_dt": "2026-01-31"},
        key_columns=["base_dt", "seed_id"],
        key_verified=True,
        **extra,
    )


def on(part: str, op: str, value, of: str = "poured_at", table: str = POURS) -> Condition:
    return Condition(table=table, column=f"{of}.{part}", op=op, value=value)


def count(label: str = "n", table: str = POURS, **extra) -> Measure:
    return Measure(table=table, aggregation="count", label=label, **extra)


def asked(*measures: Measure, **extra) -> QuerySpec:
    return QuerySpec(answerable=True, measures=list(measures), **extra)


def by(part: str, of: str = "poured_at", table: str = POURS) -> Dimension:
    return Dimension(table=table, column=f"{of}.{part}", label=part)


def pours(times, form: str = "timestamp", litres=1.0):
    """A watering of bed b1 at each time (None: no time; a text as it stands)."""
    write = FORMS[form][2]
    return {
        POURS: [
            (f"w{n}", write(t) if isinstance(t, datetime) else t, None, "b1", litres)
            for n, t in enumerate(times)
        ]
    }


def refused(known, spec) -> tuple[str, dict]:
    with pytest.raises(PlanRefusal) as told:
        compiled(known, spec)
    return told.value.code, told.value.params


# ======================================================================================
# What each part is
# ======================================================================================

# Three times and every part of each, by the calendar on the wall.
LEAP_NIGHT = datetime(2024, 2, 29, 23, 59, 59)  # a Thursday, the last of a leap February
NEW_YEARS_EVE = datetime(2026, 12, 31, 0, 0, 0)  # a Thursday, at midnight
A_SUNDAY = datetime(2026, 3, 1, 9, 5, 59)
WHAT_EACH_IS = {
    "date": ("2024-02-29", "2026-12-31", "2026-03-01"),
    "year_month": ("2024-02", "2026-12", "2026-03"),
    "year": (2024, 2026, 2026),
    "quarter_of_year": (1, 4, 1),
    "month_of_year": (2, 12, 3),
    "day_of_month": (29, 31, 1),
    "days_left_in_month": (0, 0, 30),
    "day_of_week": (4, 4, 7),
    "hour_of_day": (23, 0, 9),
    "time_of_day": ("23:59", "00:00", "09:05"),
}


@pytest.mark.parametrize("form", FORMS)
@pytest.mark.parametrize("part", WHAT_EACH_IS)
def test_each_part_of_a_time_is_the_calendars_and_the_clocks(part, form):
    known = snapshot([waterings(form)])
    for when, value in zip((LEAP_NIGHT, NEW_YEARS_EVE, A_SUNDAY), WHAT_EACH_IS[part], strict=True):
        rows = pours([when], form)
        assert run(known, asked(count(), dimensions=[by(part)]), rows) == [(value, 1)]
        kept = asked(count(), filters=[on(part, "=", str(value))])
        assert run(known, kept, rows) == [(1,)]
    assert set(WHAT_EACH_IS) == set(PARTS)


@pytest.mark.parametrize("part", [p for p, x in PARTS.items() if not x.of_time])
def test_a_day_has_the_parts_of_a_day_and_none_of_a_clock(part):
    known = snapshot([waterings()])
    rows = {POURS: [("w1", None, LEAP_NIGHT.date(), "b1", 1.0)]}
    spec = asked(count(), dimensions=[by(part, "planned_on")])
    assert run(known, spec, rows) == [(WHAT_EACH_IS[part][0], 1)]


def test_the_hour_of_a_day_is_no_column():
    known = snapshot([waterings()])
    for part in ("hour_of_day", "time_of_day"):
        code, said = refused(known, asked(count(), dimensions=[by(part, "planned_on")]))
        assert (code, said["column"]) == ("column.unknown", f"planned_on.{part}")


def test_a_column_that_is_no_date_and_a_part_there_is_not_are_no_columns():
    known = snapshot([waterings()])
    for name in ("litres.year", "poured_at.century", "poured_at.", ".year"):
        spec = asked(count(), dimensions=[Dimension(table=POURS, column=name, label="x")])
        assert refused(known, spec)[0] == "column.unknown", name


def test_a_column_named_like_a_part_is_its_tables_own():
    held = waterings().model_copy(
        update={"columns": [*waterings().columns, column("poured_at.year", "string", "code")]}
    )
    known = snapshot([held])
    rows = {POURS: [("w1", A_SUNDAY, None, "b1", 1.0, "the year of the frog")]}
    spec = asked(count(), dimensions=[by("year")])
    assert run(known, spec, rows) == [("the year of the frog", 1)]


def test_a_text_that_writes_a_day_alone_has_no_hour_and_never_midnight():
    known = snapshot([waterings("iso")])
    rows = pours(["2026-03-01", "2026-03-01 00:10:00", "not known", "", None], "iso")
    hours = run(known, asked(count(), dimensions=[by("hour_of_day")]), rows)
    assert sorted(hours, key=str) == [(0, 1), (None, 4)]
    days = run(known, asked(count(), dimensions=[by("date")]), rows)
    assert sorted(days, key=str) == [("2026-03-01", 2), (None, 3)]
    night = asked(count(), filters=[on("hour_of_day", "=", "0")])
    assert run(known, night, rows) == [(1,)]


# What is written in a column of times, by the form of its times, and the minute each is of.
# Trino reads a day with a blank, a Z or an offset after it as midnight, and drops the zone of the
# times written with one (asked of Trino 478 on 2026-12-28; the probes date_part.of_a_text_time and
# of_a_compact_time ask it of Athena).
WRITTEN = {
    "iso": {
        "2026-03-31 23:59:59.9996": "23:59",
        "2026-03-01T00:10": "00:10",
        "2026-03-01 00:00:00": "00:00",
        " 2026-03-01 09:05:59 ": "09:05",
        "2026-03-01": None,
        "2026-03-01 ": None,
        "2026-03-01T": None,
        "2026-03-01Z": None,
        "2026-03-01 +09:00": None,
        "2026-03-01 late": None,
        "2026-03-01 10": None,
        "2026-03-01T10:00:00Z": None,
        "2026-03-01T10:00:00+09:00": None,
        "2026-03-01 09:00-18:00": None,
        "2026-03-01 09:00 PM": None,
        "2026-03-01 9:05:00": None,
        "2026-03-01 24:00:00": None,
        "2026-03-01 20:60": None,
        "2026-03-01 20:00:60": None,
        "2026-03-01 20:00.5": None,
        "2026-02-30 10:00:00": None,
        "0000-00-00 00:00:00": None,
        "12026-03-01 10:00:00": None,
        "10:00:00": None,
        "": None,
        None: None,
    },
    "compact": {
        "20260331235959": "23:59",
        "20260301000000": "00:00",
        " 20260301090559 ": "09:05",
        "20260301": None,
        "2026030109": None,
        "2026030109055": None,
        "202603010905590": None,
        "20260301090559Z": None,
        "20260301T090559": None,
        "20260301240000": None,
        "20260301096000": None,
        "20260230100000": None,
        "00000000000000": None,
        "n/a": None,
        "": None,
        None: None,
    },
}


@pytest.mark.parametrize("form", WRITTEN)
def test_a_text_is_of_a_time_of_day_only_where_it_writes_one(form):
    from oracle.interpreter import interpret

    known, texts = snapshot([waterings(form)]), list(WRITTEN[form])
    each = Dimension(table=POURS, column="watering_id", label="watering")
    spec = asked(count(), dimensions=[each, by("hour_of_day"), by("time_of_day")])
    rows = pours(texts, form)
    of = {f"w{n}": minute for n, minute in enumerate(WRITTEN[form].values())}
    want = {(w, None if m is None else int(m[:2]), m, 1) for w, m in of.items()}
    assert set(run(known, spec, rows)) == want
    assert {r.values for r in interpret(known, spec, rows).rows} == want


def test_a_text_s_time_is_read_with_a_space_before_it():
    """What the engine reads as a time has none of the T a text may write between the two."""
    spec = asked(count(), filters=[on("hour_of_day", "=", "9")])
    assert "'T', ' '" in compiled(snapshot([waterings("iso_t")]), spec).sql


def test_a_fraction_of_a_second_never_turns_the_minute_or_the_day():
    known = snapshot([waterings("iso")])
    rows = pours(["2026-03-31 23:59:59.9996"], "iso")
    spec = asked(count(), dimensions=[by("time_of_day"), by("date")])
    assert run(known, spec, rows) == [("23:59", "2026-03-31", 1)]


def test_a_row_of_no_time_is_read_as_any_columns_row_of_no_value():
    known = snapshot([waterings()])
    rows = pours([A_SUNDAY, datetime(2026, 3, 2, 8, 0), None])
    for op, value, kept in (
        ("=", "7", 1),
        ("!=", "7", 2),  # "not a Sunday" keeps the row nobody knows the day of
        ("is null", "", 1),
        ("is not null", "", 2),
        ("in", ["1", "7"], 2),
        ("not in", ["1"], 2),
    ):
        spec = asked(count(), filters=[on("day_of_week", op, value)])
        assert run(known, spec, rows) == [(kept,)], op


# ======================================================================================
# What a part is compared with
# ======================================================================================


@pytest.mark.parametrize(
    "part, never",
    [
        ("year", ["0", "10000", "2026-01"]),
        ("quarter_of_year", ["0", "5", "Q1"]),
        ("month_of_year", ["0", "13", "March"]),
        ("day_of_month", ["0", "32", "1.5"]),
        ("days_left_in_month", ["-1", "31"]),
        ("day_of_week", ["0", "8", "Sunday"]),
        ("hour_of_day", ["-1", "24", "10pm"]),
        ("date", ["2026-02-30", "20260201", "2026-2-1"]),
        ("year_month", ["2026-3", "2026-13", "2026-00", "202603"]),
        ("time_of_day", ["24:00", "9:05", "22:00:00", "21:60"]),
    ],
)
def test_a_part_is_compared_with_what_it_can_be_and_nothing_else(part, never):
    known = snapshot([waterings()])
    for value in never:
        for op, written in (("=", value), ("in", [str(WHAT_EACH_IS[part][0]), value])):
            code, said = refused(known, asked(count(), filters=[on(part, op, written)]))
            assert (code, said["value"]) == ("filter.value_type", value)
            assert said["column"] == f"{POURS}.poured_at.{part}"
            assert said["type"] == PARTS[part].can_be


@pytest.mark.parametrize(
    "part, ends",
    [
        ("year", ("1", "9999")),
        ("quarter_of_year", ("1", "4")),
        ("month_of_year", ("1", "12")),
        ("day_of_month", ("1", "31")),
        ("days_left_in_month", ("0", "30")),
        ("day_of_week", ("1", "7")),
        ("hour_of_day", ("0", "23")),
        ("time_of_day", ("00:00", "23:59")),
        ("year_month", ("0001-01", "9999-12")),
        ("date", ("0001-01-01", "9999-12-31")),
    ],
)
def test_the_first_and_the_last_a_part_can_be_hold_every_row_of_a_date(part, ends):
    known = snapshot([waterings()])
    rows = pours([LEAP_NIGHT, NEW_YEARS_EVE, A_SUNDAY, None])
    spec = asked(count(), filters=[on(part, "between", list(ends))])
    assert run(known, spec, rows) == [(3,)]
    assert PARTS[part].number is ends[0].isdigit()


def test_a_range_over_midnight_is_two_and_never_one_turned_round():
    """Ten at night to six: either side of midnight, the six itself not among them."""
    known = snapshot([waterings()])
    rows = pours(
        [
            datetime(2026, 3, 1, 21, 59, 59),
            datetime(2026, 3, 1, 22, 0, 0),
            datetime(2026, 3, 1, 23, 59, 59),
            datetime(2026, 3, 2, 0, 0, 0),
            datetime(2026, 3, 2, 5, 59, 59),
            datetime(2026, 3, 2, 6, 0, 0),
            None,
        ]
    )
    for part, late, early in (("hour_of_day", "22", "6"), ("time_of_day", "22:00", "06:00")):
        turned = asked(count(), filters=[on(part, "between", [late, early])])
        code, said = refused(known, turned)
        assert (code, said["column"]) == ("filter.between_order", f"{POURS}.poured_at.{part}")
        assert (said["first"], said["second"]) == (late, early)
        ranges = [on(part, ">=", late), on(part, "<", early)]
        night = asked(count(), filters=[ConditionTree(any_of=ranges)])
        assert run(known, night, rows) == [(4,)]
        # Not at night: the two at its ends, and the one nobody knows the time of.
        day = asked(count(), filters=[ConditionTree(none_of=ranges)])
        assert run(known, day, rows) == [(3,)]


def turned_round(part: str, late: str, early: str, of: str = "poured_at") -> QuerySpec:
    return asked(count(), filters=[on(part, "between", [late, early], of)])


def parts_refused():
    """(spec, knowledge) each refused as the plan's (test_plan_check's every code)."""
    return [(turned_round("hour_of_day", "22", "6"), snapshot([waterings()]))]


@pytest.mark.parametrize(
    "part, late, early",
    [
        ("hour_of_day", "22", "6"),
        ("day_of_week", "5", "1"),
        ("month_of_year", "11", "2"),
        ("days_left_in_month", "10", "9"),  # numbers, though the text "10" is before "9"
        ("time_of_day", "22:00", "06:00"),
        ("date", "2026-03-02", "2026-03-01"),
        ("year_month", "2026-03", "2025-12"),
    ],
)
def test_the_definition_refuses_a_range_turned_round_by_the_same_code(part, late, early):
    from oracle.interpreter import Undefined, interpret

    known = snapshot([waterings()])
    assert refused(known, turned_round(part, late, early))[0] == "filter.between_order"
    with pytest.raises(Undefined) as undefined:
        interpret(known, turned_round(part, late, early), {POURS: []})
    assert (undefined.value.code, undefined.value.strict) == ("filter.between_order", True)
    # Its ends the right way round, or both the same, it is a range as any other.
    for low, high in ((early, late), (early, early)):
        compiled(known, turned_round(part, low, high))
        interpret(known, turned_round(part, low, high), {POURS: []})


def test_a_range_turned_round_is_said_to_the_person_without_the_spec_s_words():
    """The writer is told how such a range is written; the person which range was not counted,
    by the date's own name, in the language they read."""
    labels = {
        "ko": "물 준 때의 시(0~23)",
        "en": "물 준 때 (hour, 0 to 23)",
        "ja": "물 준 때の時(0~23)",
    }
    for language, label in labels.items():
        reader = READER.set(language)
        try:
            code, params = refused(snapshot([waterings()]), turned_round("hour_of_day", "22", "6"))
        finally:
            READER.reset(reader)
        said = to_person(code, params, language)
        assert said is not None and said.startswith(label)
        assert not any(x in said for x in ("between", "any_of", "hour_of_day", "{", ">=", "—"))
        told = KO[code].format(**params)
        assert all(x in told for x in (f"{POURS}.poured_at.hour_of_day", "any_of", ">= 22", "< 6"))


def test_a_range_turned_round_is_mended_when_it_is_told():
    """From the question to its answer: the writer is told once, writes the two conditions, and
    the night on either side of midnight is counted."""
    from core.analysis.athena import QueryResult
    from core.query.answer import answer

    known = snapshot([waterings()])
    night = [on("hour_of_day", ">=", "22"), on("hour_of_day", "<", "6")]
    written = [
        turned_round("hour_of_day", "22", "6"),
        asked(count(), filters=[ConditionTree(any_of=night)]),
    ]
    told, sent = [], []

    class Writer:
        def converse(self, **request):
            told.append(str(request["messages"]))
            spec = written[min(len(told), 2) - 1].model_dump(mode="json")
            return {
                "output": {"message": {"content": [{"toolUse": {"input": spec}}]}},
                "usage": {"inputTokens": 1, "outputTokens": 1},
            }

    def run_sql(source, sql, *_):
        sent.append(sql)
        return QueryResult(columns=["m0"], rows=[["2"]], scanned_bytes=0)

    found = answer(
        "How many waterings were poured from 22 to 6?",
        known,
        client=Writer(),
        model_id="m",
        run_sql=run_sql,
        today=date(2026, 4, 1),
    )
    assert (found.status, found.rows, len(told), len(sent)) == ("answered", [["2"]], 2, 1)
    assert "filter.between_order" not in told[0] and "[filter.between_order]" in told[1]


def test_two_values_of_a_list_are_in_any_order():
    """Only a range has a first and a last."""
    rows = pours([datetime(2026, 3, 1, h, 0) for h in (6, 9, 22)])
    spec = asked(count(), filters=[on("hour_of_day", "in", ["22", "6"])])
    assert run(snapshot([waterings()]), spec, rows) == [(2,)]


def test_knowledge_that_holds_the_part_already_is_asked_of_it_no_less():
    known = snapshot([waterings()])
    six = asked(count(), filters=[on("hour_of_day", "=", "6")])
    view = with_parts_of(known, six)
    assert with_parts_of(view, six) is view
    never = asked(count(), filters=[on("hour_of_day", "=", "24")])
    with pytest.raises(ResolveError) as told:
        with_parts_of(view, never)
    assert told.value.code == "filter.value_type"


def test_numbers_of_a_part_are_compared_as_numbers():
    """The ninth is before the tenth, as a text it would be after."""
    known = snapshot([waterings()])
    rows = pours([datetime(2026, 3, d) for d in (9, 10, 11)])
    spec = asked(count(), filters=[on("day_of_month", "between", ["9", "10"])])
    assert run(known, spec, rows) == [(2,)]


# ======================================================================================
# The days a table is read on
# ======================================================================================

# Each day's seeds: two seeds on 1/31 (a Saturday), 2/1, 2/14 (a Saturday), 3/1 and 3/31.
STOCK = {
    SEEDS: [
        ("2026-01-31", "basil", "a", 4),
        ("2026-01-31", "mint", "b", 1),
        ("2026-02-01", "basil", "a", 5),
        ("2026-02-14", "basil", "a", 2),
        ("2026-02-14", "mint", "b", 2),
        ("2026-03-01", "basil", "a", 7),
        ("2026-03-01", "mint", "b", 1),
        ("2026-03-01", "thyme", "b", 1),
        ("2026-03-31", "mint", "b", 9),
    ]
}
SPRING = Period(start=date(2026, 1, 1), end=date(2026, 3, 31))


def held(aggregation: str = "count", label: str = "n", **extra) -> Measure:
    of = {"sum": "bags", "avg": "bags", "count_distinct": "seed_id"}.get(aggregation)
    return Measure(table=SEEDS, aggregation=aggregation, column=of, label=label, **extra)


def on_day(part: str, op: str, value) -> Condition:
    return on(part, op, value, "base_dt", SEEDS)


def in_each(grain: str, **extra) -> Dimension:
    return Dimension(table=SEEDS, column="base_dt", time_grain=grain, label=grain, **extra)


def dated_pours(**extra):
    """The waterings kept in a partition of each day."""
    return table(
        POURS,
        [
            column("dt", "string", "time", partition_key=True, label="적재일"),
            column("poured_at", "timestamp", "time"),
            column("bed_id", "string", "identifier"),
            column("litres", "double", "measure"),
        ],
        temporal_partition_keys=["dt"],
        latest_partition={"dt": "2026-03-02"},
        earliest_partition={"dt": "2026-02-28"},
        **extra,
    )


WEEKEND = on("day_of_week", "in", ["6", "7"])
EARLY = on("hour_of_day", "<", "8")
IN_THE_WEEK = [("in the week", 1), ("weekend", 3)]
BEFORE_EIGHT = [("before eight", 1), ("later", 1)]  # an hour asks no day: the newest partition


def named_by(when: Condition, label: str, otherwise: str) -> Dimension:
    labels = Labels(branches=[LabelBranch(when=when, label=label)], otherwise=otherwise)
    return Dimension(table=POURS, label="kind", labels=labels)


def litres() -> Expression:
    return Expression(column=ColumnRef(table=POURS, column="litres"))


def of_a_weekend(then: Expression, otherwise: Expression) -> Expression:
    return Expression(
        case=Case(branches=[CaseBranch(when=WEEKEND, then=then)], otherwise=otherwise)
    )


def made(each: Expression) -> Measure:
    return Measure(table=POURS, aggregation="sum", expression=each, label="made")


DATED = {
    POURS: [
        ("2026-02-28", datetime(2026, 2, 28, 23, 0), "b1", 1.0),
        ("2026-03-01", datetime(2026, 3, 1, 7, 0), "b1", 2.0),
        ("2026-03-02", datetime(2026, 3, 2, 7, 0), "b2", 4.0),
        ("2026-03-02", datetime(2026, 3, 1, 23, 30), "b2", 8.0),
    ]
}


@pytest.mark.parametrize(
    "spec, counted",
    [
        # What is asked of the days is asked of every partition, by the partition's day or by
        # another date of the rows, of all the figures or of one.
        (asked(count(), filters=[on("day_of_week", ">=", "6", "dt")]), [(2,)]),
        (asked(count(), filters=[on("day_of_week", "=", "7")]), [(2,)]),
        (asked(count(filters=[on("day_of_week", "=", "7")])), [(2,)]),
        (asked(count(filters=[on("day_of_week", "=", "7")]), count("all")), [(2, 4)]),
        (
            asked(
                Measure(
                    table=POURS, aggregation="count_distinct", column="poured_at.date", label="days"
                )
            ),
            [(3,)],
        ),
        (asked(count(), dimensions=[by("month_of_year", "dt")]), [(2, 1), (3, 3)]),
        # An hour asks no day: the newest partition is read, as for any other condition.
        (asked(count(), filters=[on("hour_of_day", "<", "12")]), [(1,)]),
        (asked(count(), dimensions=[by("hour_of_day")]), [(7, 1), (23, 1)]),
        # Nor does a part that only says something of the row.
        (
            asked(
                count(),
                filters=[
                    ConditionTree(
                        columns=ColumnsCompared(
                            column=ColumnRef(table=POURS, column="poured_at.date"),
                            op="!=",
                            other=ColumnRef(table=POURS, column="dt.date"),
                        )
                    )
                ],
            ),
            [(1,)],
        ),
        (
            asked(
                count(),
                filters=[
                    ConditionTree(
                        columns=ColumnsCompared(
                            column=ColumnRef(table=POURS, column="poured_at.date"),
                            op="=",
                            other=ColumnRef(table=POURS, column="dt.date"),
                        )
                    )
                ],
            ),
            [(1,)],
        ),
        (
            asked(
                Measure(
                    table=POURS, aggregation="sum", column="poured_at.day_of_month", label="days"
                )
            ),
            [(3,)],
        ),
        # Groups named by the day, and a number made by it, alone or in another.
        (asked(count(), dimensions=[named_by(WEEKEND, "weekend", "in the week")]), IN_THE_WEEK),
        (asked(count(), dimensions=[named_by(EARLY, "before eight", "later")]), BEFORE_EIGHT),
        (asked(made(of_a_weekend(litres(), Expression(number=0)))), [(11.0,)]),
        (
            asked(
                made(
                    Expression(
                        op="*",
                        left=litres(),
                        right=of_a_weekend(Expression(number=2), Expression(number=1)),
                    )
                )
            ),
            [(26.0,)],
        ),
    ],
)
def test_what_is_asked_of_the_days_is_asked_of_every_partition(spec, counted):
    assert sorted(run(snapshot([dated_pours()]), spec, DATED)) == counted


def test_a_group_of_rows_elsewhere_asks_no_day():
    """Whether anything was picked of a watering's bed is no part of the watering's day."""
    picked = table(
        "g.pickings",
        [column("bed_id", "string", "identifier"), column("picked_on", "date", "time")],
    )
    of_a_bed = join("g.pickings", BEDS, ("bed_id", "bed_id"))
    known = snapshot([dated_pours(), BED, picked], [OF_A_BED, of_a_bed])
    on_a_first = [on("day_of_month", "=", "1", "picked_on", "g.pickings")]
    of = RowsIn(table="g.pickings", subject=BEDS, filters=on_a_first)
    kinds = Dimension(table=POURS, label="kind", rows_in=of)
    rows = DATED | {BEDS: BEDS_OF[BEDS], "g.pickings": [("b2", date(2026, 3, 1))]}
    [(_, counted)] = run(known, asked(count(), dimensions=[kinds]), rows)
    assert counted == 2, "the newest partition's"


def test_a_period_reads_its_days_whatever_part_is_asked():
    known = snapshot([dated_pours()])
    march = Period(start=date(2026, 3, 1), end=date(2026, 3, 31))
    spec = asked(count(), filters=[on("day_of_week", ">=", "6", "dt")], period=march)
    assert run(known, spec, DATED) == [(1,)]


@pytest.mark.parametrize("period", [None, SPRING])
def test_a_snapshots_count_is_of_the_newest_day_that_is_one_of_those_asked(period):
    known = snapshot([seeds()])
    for condition, kinds in (
        (on_day("day_of_month", "=", "1"), 3),  # the first of March, not of February
        (on_day("days_left_in_month", "=", "0"), 1),  # the end of March
        (on_day("day_of_week", "=", "6"), 2),  # the last Saturday it was counted on: 2/14
        (on_day("month_of_year", "=", "2"), 2),
    ):
        spec = asked(held(), filters=[condition], period=period)
        assert run(known, spec, STOCK) == [(kinds,)], condition
        # The figure's own condition says it as the question's does.
        spec = asked(held(filters=[condition]), period=period)
        assert run(known, spec, STOCK) == [(kinds,)], condition


def test_the_first_of_each_month_is_each_months_own_day():
    known = snapshot([seeds()])
    first = on_day("day_of_month", "=", "1")
    spec = asked(held(), held("sum", "bags"), filters=[first], dimensions=[in_each("month")])
    expected = [(date(2026, 2, 1), 1, 5.0), (date(2026, 3, 1), 3, 9.0)]
    # January's snapshots hold no first: no row of it, and nothing said to be 0.
    assert run(known, spec.model_copy(update={"period": SPRING}), STOCK) == expected
    assert run(known, spec, STOCK) == expected
    filled = asked(held(), filters=[first], dimensions=[in_each("month", fill=True)])
    filled = filled.model_copy(update={"period": SPRING})
    assert run(known, filled, STOCK) == [
        (date(2026, 1, 1), None),
        (date(2026, 2, 1), 1),
        (date(2026, 3, 1), 3),
    ]


@pytest.mark.parametrize("period", [None, SPRING])
@pytest.mark.parametrize("aggregation, february", [("count", 2), ("sum", 4), ("avg", 2)])
def test_a_figure_of_its_own_days_is_none_in_a_bucket_of_none_of_them(
    aggregation, february, period
):
    """March was counted, on no Saturday: how many there were on one is not known, and no 0."""
    known = snapshot([seeds()])
    by_month = {"dimensions": [in_each("month")], "period": period}
    saturdays = held(aggregation, filters=[on_day("day_of_week", "=", "6")])
    found = dict(run(known, asked(saturdays, **by_month), STOCK))
    assert (found[date(2026, 2, 1)], found[date(2026, 3, 1)]) == (february, None)
    # One of another column of the row keeps its 0: March was counted, none of it on shelf c.
    on_c = Condition(table=SEEDS, column="shelf", op="=", value="c")
    found = dict(run(known, asked(held(aggregation, filters=[on_c]), **by_month), STOCK))
    assert found[date(2026, 3, 1)] == (None if aggregation == "avg" else 0)


def test_a_snapshot_asked_of_its_days_in_part_is_left_to_another_path():
    known = snapshot([seeds()])
    saturday = on_day("day_of_week", "=", "6")
    on_a = Condition(table=SEEDS, column="shelf", op="=", value="a")
    mixed = ConditionTree(any_of=[saturday, on_a])
    for spec, field in (
        # The other figure would be added up over every day.
        (asked(held(filters=[saturday]), held(label="all")), f"{SEEDS}.base_dt"),
        (asked(held(), filters=[mixed]), f"{SEEDS}.base_dt"),
        # No one day is the newest of those a condition of two things holds on.
        (asked(held(), filters=[mixed], period=SPRING), "measures[0].filters"),
        (
            asked(held(), dimensions=[by("day_of_week", "base_dt", SEEDS)], period=SPRING),
            "dimensions[0]",
        ),
        (
            asked(
                held(filters=[saturday]),
                held(label="ends", filters=[on_day("days_left_in_month", "=", "0")]),
                dimensions=[in_each("month")],
            ),
            "measures",
        ),
    ):
        code, said = refused(known, spec)
        assert (code, said["field"]) == ("plan.unplanned", field)


def test_two_figures_of_the_same_days_are_of_one_day_wherever_each_says_them():
    """The first or the last of a month, said of each figure of its own."""
    known = snapshot([seeds()])
    ends = ConditionTree(
        any_of=[on_day("day_of_month", "=", "1"), on_day("days_left_in_month", "=", "0")]
    )
    on_b = Condition(table=SEEDS, column="shelf", op="=", value="b")
    both = [held(filters=[ends]), held(label="on b", filters=[on_b, ends])]
    found = run(known, asked(*both, dimensions=[in_each("month")], period=SPRING), STOCK)
    assert found == [(date(2026, 1, 1), 2, 1), (date(2026, 2, 1), 1, 0), (date(2026, 3, 1), 1, 1)]


def test_a_count_along_another_date_is_of_one_of_the_days_asked():
    """The seeds first held in the spring, on the newest day of those a condition asks."""
    first = column("first_on", "date", "time", label="들어온 날")
    known = snapshot([seeds().model_copy(update={"columns": [*seeds().columns, first]})])
    rows = {
        SEEDS: [
            (*row, date(2026, 1, 31) if row[1] == "basil" else date(2026, 3, 1))
            for row in STOCK[SEEDS]
        ]
    }
    on_first = ColumnRef(table=SEEDS, column="first_on")
    spring = SPRING.model_copy(update={"column": on_first})
    by_first = Dimension(table=SEEDS, column="first_on", time_grain="month", label="first")
    saturday = on_day("day_of_week", "=", "6")
    assert run(known, asked(held(), period=spring), rows) == [(1,)]
    assert run(known, asked(held(), filters=[saturday], period=spring), rows) == [(2,)]
    of_each = asked(held(), filters=[saturday], dimensions=[by_first], period=spring)
    assert run(known, of_each, rows) == [(date(2026, 1, 1), 1), (date(2026, 3, 1), 1)]
    # Of no one day is what asks the day or something else of the row, or stands by its weekday.
    on_a = Condition(table=SEEDS, column="shelf", op="=", value="a")
    for more, field in (
        ({"filters": [ConditionTree(any_of=[saturday, on_a])]}, "measures[0].filters"),
        ({"dimensions": [by("day_of_week", "base_dt", SEEDS)]}, "dimensions[0]"),
    ):
        code, said = refused(known, asked(held(), period=spring, **more))
        assert (code, said["field"]) == ("plan.unplanned", field)


def test_a_snapshots_total_of_the_days_asked_is_each_days_again():
    """Bags are added up over the days asked, as over the days of a period."""
    known = snapshot([seeds()])
    spec = asked(held("sum"), filters=[on_day("day_of_week", "=", "6")])
    assert run(known, spec, STOCK) == [(4 + 1 + 2 + 2,)]
    of_each = asked(held("sum"), dimensions=[by("day_of_week", "base_dt", SEEDS)])
    assert sorted(run(known, of_each, STOCK)) == [(2, 9.0), (6, 9.0), (7, 14.0)]


# ======================================================================================
# Two dates, and how many days
# ======================================================================================


def test_two_dates_of_a_row_are_of_one_month_or_one_day():
    known = snapshot([waterings()])
    rows = {
        POURS: [
            ("in its month", datetime(2026, 3, 30, 8, 0), date(2026, 3, 2), "b1", 1.0),
            ("a day late", datetime(2026, 4, 1, 8, 0), date(2026, 3, 31), "b1", 1.0),
            ("on its day", datetime(2026, 3, 5, 23, 59), date(2026, 3, 5), "b1", 1.0),
            ("a year on", datetime(2027, 3, 5, 8, 0), date(2026, 3, 5), "b1", 1.0),
            ("never", None, date(2026, 3, 5), "b1", 1.0),
            ("unplanned", datetime(2026, 3, 5, 8, 0), None, "b1", 1.0),
        ]
    }

    def alike(part: str, op: str = "=") -> QuerySpec:
        same = ColumnsCompared(
            column=ColumnRef(table=POURS, column=f"poured_at.{part}"),
            op=op,
            other=ColumnRef(table=POURS, column=f"planned_on.{part}"),
        )
        return asked(count(), filters=[ConditionTree(columns=same)])

    assert run(known, alike("year_month"), rows) == [(2,)]
    assert run(known, alike("month_of_year"), rows) == [(3,)]
    assert run(known, alike("date"), rows) == [(1,)]
    assert run(known, alike("date", ">"), rows) == [(3,)]


BEDS_OF = {
    POURS: [
        # b1: three waterings on two days; b2: three on three; b3: three in one night.
        ("w1", datetime(2026, 3, 1, 8, 0), None, "b1", 1.0),
        ("w2", datetime(2026, 3, 1, 20, 0), None, "b1", 1.0),
        ("w3", datetime(2026, 3, 2, 8, 0), None, "b1", 1.0),
        ("w4", datetime(2026, 3, 1, 8, 0), None, "b2", 1.0),
        ("w5", datetime(2026, 3, 2, 8, 0), None, "b2", 1.0),
        ("w6", datetime(2026, 3, 9, 8, 0), None, "b2", 1.0),
        ("w7", datetime(2026, 3, 1, 23, 0), None, "b3", 1.0),
        ("w8", datetime(2026, 3, 1, 23, 30), None, "b3", 1.0),
        ("w9", datetime(2026, 3, 2, 0, 30), None, "b3", 1.0),
        ("w10", None, None, "b3", 1.0),
    ],
    BEDS: [
        ("b1", date(2026, 2, 1), "north"),
        ("b2", date(2026, 2, 15), "north"),
        ("b3", date(2026, 1, 31), "south"),
        ("b4", None, "south"),
    ],
}


def test_different_days_of_each_thing_are_counted_once_a_day():
    known = snapshot([waterings(), BED], [OF_A_BED])
    days = Measure(table=POURS, aggregation="count_distinct", column="poured_at.date", label="days")
    beds = Dimension(table=POURS, column="bed_id", label="bed")
    found = run(known, asked(days, count("times"), dimensions=[beds]), BEDS_OF)
    assert sorted(found) == [("b1", 2, 3), ("b2", 3, 3), ("b3", 2, 4)]
    # The beds watered on three different days or more, however often on one.
    for op, value, kept in ((">=", 3, 1), (">=", 2, 3), ("=", 2, 2), ("<", 3, 2)):
        often = RowsHaving(
            aggregation="count_distinct", column="poured_at.date", op=op, value=value
        )
        elsewhere = RowsIn(table=POURS, subject=BEDS, having=often)
        spec = asked(count("beds", BEDS), rows_in=[elsewhere])
        assert run(known, spec, BEDS_OF) == [(kept,)], (op, value)


def come_to(value: int, **figure) -> RowsHaving:
    figures = [RowsFigure(aggregation="count", **figure)]
    return RowsHaving(aggregation="made", figures=figures, op=">=", value=value)


def test_rows_elsewhere_of_the_days_asked_are_of_every_partition():
    known = snapshot([dated_pours(), BED], [OF_A_BED])
    rows = DATED | {BEDS: BEDS_OF[BEDS]}
    for elsewhere, beds in (
        (RowsIn(table=POURS, subject=BEDS, filters=[on("day_of_week", "=", "6", "dt")]), 1),
        (RowsIn(table=POURS, subject=BEDS, filters=[on("day_of_week", "=", "7")]), 2),
        (
            RowsIn(
                table=POURS,
                subject=BEDS,
                having=RowsHaving(aggregation="count_distinct", column="dt.date", op=">=", value=2),
            ),
            1,
        ),
        # What they come to may be of the days asked, too.
        (RowsIn(table=POURS, subject=BEDS, having=come_to(1, filters=[WEEKEND])), 2),
        (RowsIn(table=POURS, subject=BEDS, having=come_to(2, filters=[WEEKEND])), 1),
        # Of the hours alone, the newest partition's; and so is what is read of a day as a number.
        (RowsIn(table=POURS, subject=BEDS, filters=[on("hour_of_day", "=", "7")]), 1),
        (RowsIn(table=POURS, subject=BEDS, having=come_to(1, filters=[EARLY])), 1),
        (
            RowsIn(
                table=POURS,
                subject=BEDS,
                having=RowsHaving(
                    aggregation="max", column="poured_at.day_of_month", op=">=", value=28
                ),
            ),
            0,
        ),
    ):
        spec = asked(count("beds", BEDS), rows_in=[elsewhere])
        assert run(known, spec, rows) == [(beds,)], elsewhere


# ======================================================================================
# Buckets of the days asked
# ======================================================================================


def measured(first: str = "2026-02-27", last: str = "2026-03-10"):
    return waterings(earliest_date=first, newest_date=last)


def each(grain: str, of: str = "poured_at", **extra) -> Dimension:
    return Dimension(table=POURS, column=of, time_grain=grain, label=grain, **extra)


EARLY_MARCH = Period(
    start=date(2026, 2, 27),
    end=date(2026, 3, 8),
    column=ColumnRef(table=POURS, column="poured_at"),
)


@pytest.mark.parametrize("period", [None, EARLY_MARCH])
def test_a_calendar_of_the_days_asked_lays_no_other_day(period):
    """Weekends by day: a Monday is no day of nothing, and each weekend day of none is one."""
    known = snapshot([measured(last="2026-03-08")])
    rows = pours([datetime(2026, 2, 27, 8), datetime(2026, 3, 1, 8), datetime(2026, 3, 2, 8)])
    spec = asked(count(), filters=[WEEKEND], dimensions=[each("day", fill=True)], period=period)
    assert run(known, spec, rows) == [
        (date(2026, 2, 28), 0),
        (date(2026, 3, 1), 1),
        (date(2026, 3, 7), 0),
        (date(2026, 3, 8), 0),
    ]
    before = Measure(label="before", derive=Derived(op="previous", of=0))
    spec = spec.model_copy(update={"measures": [count(), before], "period": EARLY_MARCH})
    # The day before a Saturday is a Friday, asked for nothing: what it held is not said.
    found = {row[0]: row[2] for row in run(known, spec, rows)}
    assert found[date(2026, 3, 1)] == 0


@pytest.mark.parametrize(
    "conditions",
    [
        [WEEKEND],
        [ConditionTree(any_of=[on("day_of_week", "=", "6"), on("day_of_week", "=", "7")])],
        [ConditionTree(all_of=[on("day_of_week", ">=", "6"), on("month_of_year", "<=", "12")])],
        [ConditionTree(none_of=[on("day_of_week", "<", "6")])],
        [WEEKEND, on("date", "!=", "2024-02-29")],
    ],
)
def test_the_days_of_a_calendar_are_asked_and_never_written_out(conditions):
    """Thirty years of weekends ask each day what it is; a run of days left out for each week
    would be deeper than what reads the SQL back goes."""
    known = snapshot([measured("1996-01-01", "2025-12-31")])
    spec = asked(count(), filters=conditions, dimensions=[each("day", fill=True)])
    assert len(compiled(known, spec).sql) < 3000
    rows = pours([datetime(2025, 12, 28, 8)])
    found = run(known, spec, rows)
    assert found[-2:] == [(date(2025, 12, 27), 0), (date(2025, 12, 28), 1)]
    assert {row[0].isoweekday() for row in found} == {6, 7}


def test_a_day_of_the_calendar_is_asked_a_condition_in_another():
    """The Fridays that end a month or open one, and one day besides: by day, of three months."""
    known = snapshot([measured("2026-01-26", "2026-05-03")])
    friday = on("day_of_week", "=", "5")
    ends = ConditionTree(all_of=[friday, on("days_left_in_month", "<=", "1")])
    opens = ConditionTree(all_of=[friday, on("day_of_month", "=", "1")])
    either = ConditionTree(any_of=[ends, opens, on("date", "=", "2026-03-04")])
    spec = asked(count(), filters=[either], dimensions=[each("day", fill=True)])
    rows = pours([datetime(2026, 5, 1, 8), datetime(2026, 5, 2, 8)])
    assert run(known, spec, rows) == [
        (date(2026, 1, 30), 0),
        (date(2026, 2, 27), 0),
        (date(2026, 3, 4), 0),
        (date(2026, 5, 1), 1),
    ]


# A leap year with the days about it, and what each part of a day is by the calendar on the wall.
A_YEAR = [date(2027, 12, 25) + timedelta(days=n) for n in range(380)]
OF_A_DAY = {
    "date": lambda d: f"{d:%Y-%m-%d}",
    "year_month": lambda d: f"{d:%Y-%m}",
    "year": lambda d: d.year,
    "quarter_of_year": lambda d: [1, 1, 1, 2, 2, 2, 3, 3, 3, 4, 4, 4][d.month - 1],
    "month_of_year": lambda d: d.month,
    "day_of_month": lambda d: d.day,
    "days_left_in_month": lambda d: sum(
        (d + timedelta(days=n)).month == d.month for n in range(1, 31)
    ),
    "day_of_week": lambda d: ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].index(f"{d:%a}") + 1,
}
# Three values of each there are days of, the least first.
OF_THREE = {
    "date": ("2028-02-28", "2028-02-29", "2028-12-31"),
    "year_month": ("2027-12", "2028-02", "2028-11"),
    "year": (2027, 2028, 2029),
    "quarter_of_year": (1, 2, 4),
    "month_of_year": (2, 3, 11),
    "day_of_month": (1, 9, 30),
    "days_left_in_month": (0, 9, 29),
    "day_of_week": (1, 4, 6),
}
KEEPS = {
    "=": lambda x, low, mid, high: x == mid,
    "!=": lambda x, low, mid, high: x != mid,
    "in": lambda x, low, mid, high: x in (low, mid, high),
    "not in": lambda x, low, mid, high: x not in (low, mid, high),
    "between": lambda x, low, mid, high: low <= x <= high,
    ">": lambda x, low, mid, high: x > mid,
    ">=": lambda x, low, mid, high: x >= mid,
    "<": lambda x, low, mid, high: x < mid,
    "<=": lambda x, low, mid, high: x <= mid,
    "is null": lambda x, *_: False,
    "is not null": lambda x, *_: True,
}


def read_of(known, *conditions: Condition):
    """What the plan reads of a question's conditions."""
    spec = asked(count(), filters=list(conditions))
    return [c for _, c in resolve(with_parts_of(known, spec), spec, today=TODAY).filters]


def days_in(runs) -> list[date]:
    return [d for first, last in runs for d in A_YEAR if first <= d <= last]


@pytest.mark.parametrize("op", KEEPS)
@pytest.mark.parametrize("part", OF_A_DAY)
def test_a_condition_on_a_part_keeps_the_days_the_calendar_says(part, op):
    three = OF_THREE[part]
    low, mid, high = map(str, three)
    written = {"in": [low, mid, high], "not in": [low, mid, high], "between": [low, high]}
    value = "" if "null" in op else written.get(op, mid)
    [condition] = read_of(snapshot([waterings()]), on(part, op, value))
    kept = days_kept_by(condition, {(POURS, "poured_at")}, A_YEAR[0], A_YEAR[-1])
    assert days_in(kept) == [d for d in A_YEAR if KEEPS[op](OF_A_DAY[part](d), *three)]
    # Each run is whole: between two of them is a day that is kept by neither.
    assert all(after[0] - before[1] > timedelta(days=1) for before, after in pairwise(kept))


def test_a_condition_that_says_no_days_may_keep_any():
    known, on_it = snapshot([waterings(), BED], [OF_A_BED]), {(POURS, "poured_at")}
    ends = (A_YEAR[0], A_YEAR[-1])
    for op in ("like", "not like"):
        [condition] = read_of(known, on("date", op, "2028-02-%"))
        assert days_in(days_kept_by(condition, on_it, *ends)) == A_YEAR
    [sunday] = read_of(known, on("day_of_week", "=", "7"))
    for between in ((None, None), (ends[0], None), (None, ends[1])):
        assert days_kept_by(sunday, on_it, *between) == EVERY_DAY
    # One on another date of the row, or on one of the row it belongs to, is on no such part.
    for condition in read_of(
        known,
        on("day_of_week", "=", "7", "planned_on"),
        on("day_of_week", "=", "7", "sown_on", BEDS),
    ):
        of = {(condition.column.table.id, condition.column.name.partition(".")[0])}
        assert days_kept_by(condition, on_it, *ends) is None
        assert asks_a_day_of([condition], of) is (condition.column.table.id == POURS)
        assert (days_kept_by(condition, of, *ends) is None) is bool(condition.column.via)
    assert asks_a_day_of([sunday], on_it)


def test_two_days_named_are_the_two_days_of_the_calendar():
    known = snapshot([measured()])
    rows = pours([datetime(2026, 3, 1, 8), datetime(2026, 3, 2, 8)])
    two = on("date", "in", ["2026-03-01", "2026-03-04"])
    spec = asked(count(), filters=[two], dimensions=[each("day", fill=True)])
    assert run(known, spec, rows) == [(date(2026, 3, 1), 1), (date(2026, 3, 4), 0)]


def test_a_bucket_of_none_of_the_days_asked_is_none():
    """The first of a month by week: the weeks of no first are no weeks of 0."""
    known = snapshot([measured("2026-01-26", "2026-04-05")])
    rows = pours([datetime(2026, 2, 1, 8), datetime(2026, 2, 2, 8), datetime(2026, 4, 1, 8)])
    spec = asked(
        count(), filters=[on("day_of_month", "=", "1")], dimensions=[each("week", fill=True)]
    )
    assert run(known, spec, rows) == [
        (date(2026, 1, 26), 1),
        (date(2026, 2, 23), 0),
        (date(2026, 3, 30), 1),
    ]


def test_more_runs_left_out_than_are_written_go_to_another_path():
    known = snapshot([measured("1990-01-01", "2025-12-31")])
    first = [on("day_of_month", "=", "1")]
    weekly = asked(count(), filters=first, dimensions=[each("week", fill=True)])
    assert refused(known, weekly) == ("plan.unplanned", {"field": "filters"})
    # By month every bucket has a first: nothing is left out, however many years.
    monthly = asked(count(), filters=first, dimensions=[each("month", fill=True)])
    assert compiled(known, monthly).sql


def test_with_no_day_measured_only_what_every_calendar_holds_is_read():
    """Nothing says where the days begin: each month has a first, a weekday's days before are the
    days between that no row tells."""
    known = snapshot([waterings()])
    before = Measure(label="before", derive=Derived(op="previous", of=0))
    first = [on("day_of_month", "=", "1")]
    rows = pours([datetime(2026, 2, 1, 8), datetime(2026, 4, 1, 8), datetime(2026, 4, 2, 8)])
    spec = asked(count(), before, filters=first, dimensions=[each("month")])
    assert run(known, spec, rows) == [(date(2026, 2, 1), 1, None), (date(2026, 4, 1), 1, 0)]
    for grain in ("week", "month"):
        spec = asked(
            count(), before, filters=[on("month_of_year", "=", "2")], dimensions=[each(grain)]
        )
        assert refused(known, spec) == ("plan.unplanned", {"field": "filters"})


def test_beside_a_part_of_the_same_date_no_empty_group_is_made():
    """By week and day of the week: a week has one Monday, and none is asked for the others."""
    known = snapshot([measured()])
    rows = pours([datetime(2026, 3, 1, 8), datetime(2026, 3, 2, 8), datetime(2026, 3, 9, 8)])
    spec = asked(count(), dimensions=[each("week"), by("day_of_week")])
    assert sorted(run(known, spec, rows)) == [
        (date(2026, 2, 23), 7, 1),
        (date(2026, 3, 2), 1, 1),
        (date(2026, 3, 9), 1, 1),
    ]
    filled = asked(count(), dimensions=[each("week", fill=True), by("day_of_week")])
    assert refused(known, filled) == ("plan.unplanned", {"field": "dimensions[0].fill"})
    before = Measure(label="before", derive=Derived(op="previous", of=0))
    along = asked(count(), before, dimensions=[each("week"), by("day_of_week")])
    assert refused(known, along) == ("plan.unplanned", {"field": "measures[1]"})


# ======================================================================================
# Where a part is read
# ======================================================================================


def test_a_parents_date_has_its_parts_for_the_rows_of_its_children():
    known = snapshot([waterings(), BED], [OF_A_BED])
    sown = Dimension(table=BEDS, column="sown_on.month_of_year", label="sown")
    assert sorted(run(known, asked(count(), dimensions=[sown]), BEDS_OF)) == [(1, 4), (2, 6)]
    spec = asked(count(), filters=[on("days_left_in_month", "=", "0", "sown_on", BEDS)])
    assert run(known, spec, BEDS_OF) == [(4,)]


def test_a_part_of_the_day_of_a_parent_met_on_its_newest_is_left_to_another_path():
    """Of that one day it says nothing of the rows it is read beside."""
    tray = seeds().model_copy(update={"key_columns": ["base_dt", "seed_id"]})
    sowings = table(
        "g.sowings",
        [column("sown_on", "date", "time"), column("seed_id", "string", "identifier")],
    )
    known = snapshot([sowings, tray], [join("g.sowings", SEEDS, ("seed_id", "seed_id"))])
    spec = asked(count(table="g.sowings"), dimensions=[by("day_of_week", "base_dt", SEEDS)])
    assert refused(known, spec) == ("plan.unplanned", {"field": f"{SEEDS}.base_dt.day_of_week"})
    shelved = Dimension(table=SEEDS, column="shelf", label="shelf")
    assert compiled(known, asked(count(table="g.sowings"), dimensions=[shelved])).sql


def test_a_group_is_named_by_its_days_or_hours():
    known = snapshot([waterings()])
    labels = Labels(
        branches=[
            LabelBranch(when=WEEKEND, label="weekend"),
            LabelBranch(when=on("hour_of_day", "<", "6"), label="before six"),
        ],
        otherwise="the rest",
    )
    kinds = Dimension(table=POURS, label="kind", labels=labels)
    rows = pours(
        [
            datetime(2026, 3, 1, 3, 0),
            datetime(2026, 3, 2, 3, 0),
            datetime(2026, 3, 2, 6, 0),
            datetime(2026, 3, 3, 0, 0),
        ]
    )
    found = run(known, asked(count(), dimensions=[kinds]), rows)
    assert sorted(found) == [("before six", 2), ("the rest", 1), ("weekend", 1)]


def test_a_number_is_made_by_the_hour_or_of_a_part():
    known = snapshot([waterings()])
    rows = pours([datetime(2026, 3, 1, 23, 0), datetime(2026, 3, 2, 12, 0)], litres=10.0)

    def of(name: str) -> Expression:
        return Expression(column=ColumnRef(table=POURS, column=name))

    # Half as much again from ten at night.
    late = Case(
        branches=[CaseBranch(when=on("hour_of_day", ">=", "22"), then=Expression(number=1.5))],
        otherwise=Expression(number=1.0),
    )
    fee = Expression(op="*", left=of("litres"), right=Expression(case=late))
    spec = asked(Measure(table=POURS, aggregation="sum", expression=fee, label="fee"))
    assert run(known, spec, rows) == [(25.0,)]
    # Each day of what is left of its month: 30 after the first, 29 after the second.
    left = Expression(op="*", left=of("litres"), right=of("poured_at.days_left_in_month"))
    spec = asked(Measure(table=POURS, aggregation="sum", expression=left, label="left"))
    assert run(known, spec, rows) == [(590.0,)]


def test_a_question_over_its_days_of_the_week():
    """The most a day of the week came to."""
    known = snapshot([waterings()])
    rows = pours([datetime(2026, 3, d, 8) for d in (1, 8, 15, 2, 3)])
    inner = InnerQuery(measures=[count("times")], dimensions=[by("day_of_week")])
    most = Measure(table="over", aggregation="max", column="m0", label="most")
    assert run(known, asked(most, over=inner), rows) == [(3,)]


def test_the_row_before_is_the_one_of_the_days_asked():
    known = snapshot([measured()])
    rows = pours([datetime(2026, 3, d, 8) for d in (1, 3, 8)])
    between = Measure(
        table=POURS,
        aggregation="max",
        label="days",
        gap=Gap(by="poured_at", per="bed_id", unit="day"),
    )
    march = Period(start=date(2026, 3, 1), end=date(2026, 3, 31))
    spec = asked(between, filters=[on("day_of_week", "=", "7")], period=march)
    spec.period.column = ColumnRef(table=POURS, column="poured_at")
    assert run(known, spec, rows) == [(7,)]


def test_the_rows_themselves_are_shown_with_their_days():
    """A row shown with a part of its day beside it asks no day: the newest partition's rows, as
    any list's; kept by one, it asks of every day."""
    known = snapshot([dated_pours()])
    litres = Dimension(table=POURS, column="litres", label="litres")
    shown = [litres, by("day_of_week", "dt")]
    spec = QuerySpec(answerable=True, dimensions=shown)
    assert sorted(run(known, spec, DATED)) == [(4.0, 1), (8.0, 1)]
    spec = QuerySpec(
        answerable=True, dimensions=shown, filters=[on("day_of_week", ">=", "6", "dt")]
    )
    assert sorted(run(known, spec, DATED)) == [(1.0, 6), (2.0, 7)]


# ======================================================================================
# The hour people there say, and who may see it
# ======================================================================================


@pytest.mark.parametrize(
    "kind, seen",
    [
        ("timestamp(3) with time zone", []),
        ("string", ["2026-02-03T09:30:00Z"]),
        ("string", ["2026-02-03 09:30:00+09:00"]),
        ("string", ["2026-02-03T09:30:00.125+0900"]),
        ("string", ["2026-02-03 09:30:00 UTC"]),
    ],
)
def test_the_hour_of_a_time_that_says_its_zone_is_left_to_another_path(kind, seen):
    poured = column("poured_at", kind, "time", values=seen)
    columns = [poured if c.name == "poured_at" else c for c in waterings().columns]
    known = snapshot([waterings().model_copy(update={"columns": columns})])
    for part in ("hour_of_day", "time_of_day"):
        spec = asked(count(), filters=[on(part, "is not null", "")])
        assert refused(known, spec) == ("plan.unplanned", {"field": f"{POURS}.poured_at.{part}"})


def test_who_may_not_see_a_date_has_no_part_of_it():
    known = snapshot([waterings()])
    kept_from = waterings().model_copy(
        update={"columns": [c for c in waterings().columns if c.name != "poured_at"]}
    )
    spec = asked(count(), filters=[on("day_of_week", "=", "7")])
    assert compiled(known, spec).sql
    code, said = refused(snapshot([kept_from]), spec)
    assert (code, said["column"]) == ("column.unknown", "poured_at.day_of_week")


def test_the_parts_are_in_no_knowledge_kept_or_shown():
    known = snapshot([waterings()])
    before = known.model_dump()
    assert compiled(known, asked(count(), dimensions=[by("year")])).sql
    assert known.model_dump() == before
    view = with_parts(known, {"poured_at.year", "planned_on.hour_of_day", "litres"})
    [added] = [c for c in view.tables[0].columns if c not in known.tables[0].columns]
    assert (added.name, added.type, added.role) == ("poured_at.year", "bigint", "dimension")
    assert "poured_at.year" not in own_columns(view.tables[0])
    assert with_parts(known, {"litres"}) is known
    assert split("poured_at.year") == ("poured_at", PARTS["year"])
    assert split("year") is split(".year") is split("poured_at.") is None
    assert part_of(known.tables[0], "litres.year") is None


# ======================================================================================
# What is said of them
# ======================================================================================

SAID = {
    "ko": {
        "night": "물 준 때의 시(0~23)",
        "weekday": "물 준 때의 요일(월요일 1~일요일 7)",
    },
    "en": {
        "night": "물 준 때 (hour, 0 to 23)",
        "weekday": "물 준 때 (day of the week, Monday 1 to Sunday 7)",
    },
    "ja": {"night": "물 준 때の時(0~23)", "weekday": "물 준 때の曜日(月曜日1~日曜日7)"},
}


@pytest.fixture(params=["ko", "en", "ja"])
def reader(request):
    token = READER.set(request.param)
    yield request.param
    READER.reset(token)


def codes(found) -> list[str]:
    return [n.code for n in (*found.head, *found.notes, *found.basis)]


def test_a_condition_on_a_part_and_a_group_by_one_are_said_in_words(reader):
    known = snapshot([waterings()])
    night = compiled(known, asked(count(), filters=[on("hour_of_day", ">=", "22")]))
    [said] = [n for n in (*night.notes, *night.basis) if n.code == "filter.tree"]
    assert SAID[reader]["night"] in said.text
    of_days = compiled(known, asked(count(), dimensions=[by("day_of_week")]))
    [said] = [n for n in (*of_days.notes, *of_days.basis) if n.code == "groups.date_part"]
    assert said.params["dimension"] == "day_of_week"
    assert SAID[reader]["weekday"] in said.text
    # A column's own condition and group are read back from the SQL and shown.
    plain = compiled(
        known,
        asked(
            count(),
            filters=[Condition(table=POURS, column="bed_id", op="=", value="b1")],
            dimensions=[Dimension(table=POURS, column="bed_id", label="bed")],
        ),
    )
    assert not {"filter.tree", "groups.date_part"} & set(codes(plain))


def test_a_snapshot_says_which_of_the_days_asked_its_count_is_of(reader):
    known = snapshot([seeds()])
    first = on_day("day_of_month", "=", "1")
    by_month = {"dimensions": [in_each("month", fill=True)], "period": SPRING}
    plan = compiled(known, asked(held(), filters=[first], **by_month))
    assert "period.snapshot_last_asked" in codes(plan)
    assert "period.snapshot_last" not in codes(plan)
    rows, said = answer_rows(plan, [list(r) for r in _ran(loaded(known, STOCK), plan.sql)])
    assert [r[1] for r in rows] == [None, 1, 3]
    [taken] = [n for n in said if n.code.startswith("empty.")]
    assert taken.code == "empty.snapshot_asked_days"
    plain = compiled(known, asked(held(), **by_month))
    assert "period.snapshot_last" in codes(plain)
    assert "period.snapshot_last_asked" not in codes(plain)
