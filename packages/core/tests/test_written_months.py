"""Lengths of time in months and years, and the first or the last day of a month, a quarter or a
year, as a calculation written in SQL says them (core.query.written_sql). What is read keeps the
rows the SQL keeps where DuckDB runs it by itself, for days asked on at the ends of months and in a
leap year; what no spec has is told so, and never read as something near it. Synthetic data."""

import calendar
from datetime import date, datetime, timedelta
from functools import cache
from itertools import product

import pytest
from figure_sql import held_to_words
from test_query_semantics import _ran, column, join, loaded, snapshot, table

from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation
from core.query import document_calculation as dc
from core.query.held import HeldDefinition
from core.query.plan import compile_plan
from core.query.plan.held import canonical
from core.query.spec import (
    CompareOp,
    Condition,
    ConditionTree,
    Dimension,
    Measure,
    Moment,
    QuerySpec,
    on_day,
)
from core.query.written_sql import NotComputed, NotRead, Reader

CHORES = table(
    "home.chores",
    [
        column("chore_id", "string", "identifier"),
        column("helper_id", "string", "identifier"),
        column("begun_on", "date", "time"),
        column("done_at", "timestamp", "time"),
        column("due_on", "date", "time"),
        column("kind", "string", "dimension", values=["dusting", "darning"]),
    ],
    key_columns=["chore_id"],
    key_verified=True,
)
HELPERS = table(
    "home.helpers",
    [column("helper_id", "string", "identifier"), column("since", "date", "time")],
    role="dimension",
    key_columns=["helper_id"],
    key_verified=True,
)
KNOWN = snapshot(
    [CHORES, HELPERS],
    [
        join("home.chores", "home.helpers", ("helper_id", "helper_id")).model_copy(
            update={"parent_unique": True, "coverage": 1.0}
        )
    ],
)
# The last day of a month that the months about it do not all have, the first of one, a day only a
# leap year has, and one in the middle of a month and of a quarter.
ASKED_ON = ("2026-05-31", "2026-10-01", "2028-02-29", "2027-03-17")
SIGNS: tuple[CompareOp, ...] = ("=", "!=", ">", ">=", "<", "<=")


def moved(day: date, months: int) -> date:
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


@cache
def rows_about(asked_on: str) -> dict[str, list[tuple]]:
    """Chores begun on the days months and years are told apart by, and those beside them: one of
    each, done that day at some hour, and due so many months on or a day off that; of a helper who
    was there all along, one who left, one who came later, one with no chore of a day and one with
    none at all."""
    asked = date.fromisoformat(asked_on)
    days = {moved(asked, n) for n in range(-26, 4)}
    days |= {moved(asked.replace(day=1), n) for n in range(-26, 4)}
    days |= {asked - timedelta(days=n) for n in (7, 14, 21, 28, 40, 70)}
    days = sorted({day + timedelta(days=n) for day in days for n in (-1, 0, 1)})
    chores = [
        (
            f"c{n:03d}",
            None if n % 11 == 0 else "h0" if n % 3 == 0 else "h1" if n < len(days) / 2 else "h2",
            day,
            datetime(day.year, day.month, day.day, n % 24, n % 60),
            moved(day, (n * 5) % 14 - 1) + timedelta(days=n % 3 - 1),
            "dusting" if n % 4 else "darning",
        )
        for n, day in enumerate(days)
    ]
    chores += [("none", "h3", None, None, None, "dusting")]
    old = [(x, date(2025, 1, 31)) for x in ("h0", "h1", "h2", "h3", "h4")]
    return {"home.chores": chores, "home.helpers": old}


@cache
def database(asked_on: str):
    return loaded(KNOWN, rows_about(asked_on))


# What Trino has as a length of time and DuckDB as a number of days, as DuckDB has it.
BETWEEN_TWO = {
    "chores.due_on - chores.begun_on >= INTERVAL '2' MONTH": "chores.due_on >= chores.begun_on "
    "+ INTERVAL '2' MONTH",
    "CURRENT_DATE - {} >= INTERVAL '780' DAY": "CURRENT_DATE - INTERVAL '780' DAY >= {}",
}


def on(asked_on: str, sql: str) -> str:
    """The SQL as it is read on a day: the day a question is asked of is that one."""
    return BETWEEN_TWO.get(sql, sql).replace("CURRENT_DATE", f"DATE '{asked_on}'")


def by_hand(asked_on: str, conditions: list[str]) -> list[set[str]]:
    """The chores each condition keeps, as DuckDB runs what is written."""
    said = ", ".join(on(asked_on, x) for x in conditions)
    of = "home.chores AS chores LEFT JOIN home.helpers AS helpers USING (helper_id)"
    found = _ran(database(asked_on), f"SELECT chores.chore_id, {said} FROM {of}")
    return [{row[0] for row in found if row[n]} for n in range(1, len(conditions) + 1)]


def as_read(asked_on: str, conditions: list[str]) -> list[set[str]]:
    """The chores each keeps as it is read, compiled and run: one count for all that are read
    alike."""
    asked = date.fromisoformat(asked_on)
    read_ = [Reader(KNOWN).rows(sql) for sql in conditions]
    each = {canonical(on_day(rows, asked)): rows for rows in read_}
    counted = [
        Measure(table="home.chores", aggregation="count", label=f"m{n}", filters=[rows])
        for n, rows in enumerate(each.values())
    ]
    spec = QuerySpec(
        answerable=True,
        measures=counted,
        dimensions=[Dimension(table="home.chores", column="chore_id", label="chore")],
    )
    found = _ran(database(asked_on), compile_plan(KNOWN, spec, today_is=asked).sql)
    kept = {said: {row[0] for row in found if row[n]} for n, said in enumerate(each, 1)}
    return [kept[canonical(on_day(rows, asked))] for rows in read_]


# Days counted from the one a question is asked of.
FIRST = "DATE_TRUNC('{}', CURRENT_DATE)".format
DAYS = [
    "CURRENT_DATE - INTERVAL '3' MONTH",
    "CURRENT_DATE - INTERVAL '12' MONTH",
    "CURRENT_DATE - INTERVAL '1' YEAR",
    "CURRENT_DATE - INTERVAL '1' QUARTER",
    "DATE_ADD('month', -6, CURRENT_DATE)",
    "CURRENT_DATE - INTERVAL '1' MONTH - INTERVAL '10' DAY",
    "CURRENT_DATE + INTERVAL '-2' MONTH",
    "CURRENT_DATE + (-INTERVAL '2' MONTH)",
    *map(FIRST, ("week", "month", "quarter", "year")),
    f"{FIRST('month')} - INTERVAL '3' MONTH",
    f"DATE_ADD('month', -1, {FIRST('month')})",
    f"{FIRST('month')} - INTERVAL '1' MONTH - INTERVAL '1' MONTH",
    f"{FIRST('quarter')} - INTERVAL '1' QUARTER",
    f"{FIRST('year')} - INTERVAL '1' YEAR",
    f"{FIRST('week')} - INTERVAL '2' WEEK",
    f"DATE_TRUNC('week', {FIRST('week')})",
    f"CAST({FIRST('month')} AS DATE)",
    f"DATE({FIRST('month')} - INTERVAL '1' DAY)",
    "DATE_TRUNC('month', CURRENT_DATE - INTERVAL '2' MONTH)",
    "DATE_TRUNC('quarter', CURRENT_DATE - INTERVAL '6' MONTH)",
    "DATE_TRUNC('quarter', DATE_TRUNC('year', CURRENT_DATE) + INTERVAL '4' MONTH)",
    "DATE_TRUNC('year', DATE_TRUNC('month', CURRENT_DATE))",
    "LAST_DAY_OF_MONTH(CURRENT_DATE)",
    "LAST_DAY_OF_MONTH(CURRENT_DATE - INTERVAL '1' MONTH)",
]
# So long from one date of the row to another, or to the day asked on.
LONG = [
    "chores.due_on >= DATE_ADD('month', 3, chores.begun_on)",
    "chores.due_on < chores.begun_on + INTERVAL '3' MONTH",
    "chores.begun_on + INTERVAL '1' QUARTER <= chores.due_on",
    "chores.begun_on + INTERVAL '1' YEAR > chores.due_on",
    "NOT (chores.due_on < chores.begun_on + INTERVAL '6' MONTH)",
    "CURRENT_DATE >= DATE_ADD('year', 1, chores.begun_on)",
    "CURRENT_DATE < DATE_ADD('year', 1, DATE(chores.done_at))",
    "chores.done_at >= chores.begun_on + INTERVAL '1' MONTH",
    "chores.due_on - chores.begun_on >= INTERVAL '2' MONTH",
    "chores.due_on >= DATE '2026-01-31' + INTERVAL '1' MONTH",
    "helpers.since + INTERVAL '18' MONTH <= chores.begun_on",
    *(
        f"DATE_DIFF('{unit}', {start}, {end}) {sign} {n}"
        for unit, n in (("month", 0), ("month", 3), ("year", 1))
        for start, end in (
            ("chores.begun_on", "CURRENT_DATE"),
            ("DATE(chores.done_at)", "chores.due_on"),
        )
        for sign in SIGNS
    ),
]


def held_against_days() -> list[str]:
    dates = ("chores.begun_on", "DATE(chores.done_at)")
    by_its_day = [f"{x} {sign} {day}" for x, sign, day in product(dates, SIGNS, DAYS)]
    # A time is at a day or after it, or before it, as its own date is; the rest is told back.
    timely = [f"chores.done_at {sign} {day}" for sign, day in product((">=", "<"), DAYS)]
    turned = [f"{day} {sign} chores.begun_on" for sign, day in product(SIGNS, DAYS[::5])]
    return [*by_its_day, *timely, *turned]


def of_its_period() -> list[str]:
    """The first day of the period a row's date is in, against one counted to."""
    cut = "DATE_TRUNC('{0}', chores.{1}) {2} {3}".format
    these = {
        "month": [FIRST("month"), f"{FIRST('month')} - INTERVAL '2' MONTH", FIRST("quarter")],
        "quarter": [FIRST("quarter"), f"{FIRST('quarter')} - INTERVAL '1' QUARTER", FIRST("year")],
        "year": [FIRST("year"), f"{FIRST('year')} - INTERVAL '1' YEAR"],
    }
    return [
        cut(unit, date_, sign, day)
        for unit, days in these.items()
        for date_, sign, day in product(("begun_on", "done_at"), SIGNS, days)
    ]


@pytest.mark.parametrize("asked_on", ASKED_ON)
@pytest.mark.parametrize(
    "conditions", [held_against_days, of_its_period, lambda: LONG], ids=["days", "periods", "long"]
)
def test_what_is_read_keeps_the_rows_the_sql_keeps(asked_on, conditions):
    every, kept = conditions(), set()
    for n in range(0, len(every), 40):
        written = every[n : n + 40]
        read, sql = as_read(asked_on, written), by_hand(asked_on, written)
        for condition, one, other in zip(written, read, sql, strict=True):
            assert one == other, (condition, sorted(one ^ other)[:5])
            kept.add(frozenset(one))
    assert len(kept) > len(every) / 12  # they tell the rows apart in many ways


@pytest.mark.parametrize(
    "written",
    [
        # So many months before a row's own date, or after a day and no later than it, are no
        # number of whole months.
        "chores.due_on >= chores.begun_on - INTERVAL '3' MONTH",
        "chores.due_on <= chores.begun_on + INTERVAL '3' MONTH",
        "chores.due_on > chores.begun_on + INTERVAL '3' MONTH",
        "chores.due_on = chores.begun_on + INTERVAL '3' MONTH",
        # Months put on after days, or one after another, are not as many put on at once.
        "chores.begun_on >= CURRENT_DATE - INTERVAL '1' DAY - INTERVAL '1' MONTH",
        "chores.begun_on >= CURRENT_DATE - INTERVAL '1' MONTH - INTERVAL '1' MONTH",
        "chores.due_on >= chores.begun_on + INTERVAL '1' MONTH + INTERVAL '1' MONTH",
        "chores.due_on >= chores.begun_on + INTERVAL '1' MONTH + INTERVAL '1' DAY",
        # Which quarter the month before is in depends on the month.
        "chores.begun_on >= DATE_TRUNC('quarter', CURRENT_DATE - INTERVAL '1' MONTH)",
        "chores.begun_on >= DATE_TRUNC('year', DATE_TRUNC('quarter', CURRENT_DATE) "
        "- INTERVAL '3' MONTH)",
        "chores.begun_on >= DATE_TRUNC('month', DATE_TRUNC('week', CURRENT_DATE))",
        "chores.begun_on >= DATE_TRUNC('week', CURRENT_DATE - INTERVAL '1' MONTH)",
        "chores.begun_on >= DATE_TRUNC('week', DATE_TRUNC('week', CURRENT_DATE) "
        "- INTERVAL '1' MONTH)",
        "chores.begun_on >= DATE_TRUNC('month', CURRENT_DATE - INTERVAL '40' DAY)",
        # The first of the month of a row's date is no first of a quarter's.
        "DATE_TRUNC('quarter', chores.begun_on) = DATE_TRUNC('month', CURRENT_DATE)",
        "DATE_TRUNC('month', chores.begun_on) = CURRENT_DATE",
        "chores.due_on >= DATE_TRUNC('week', chores.begun_on)",
        "DATE_DIFF('quarter', chores.begun_on, chores.due_on) >= 1",
        "DATE_DIFF('week', chores.begun_on, chores.due_on) >= 1",
        "chores.begun_on >= DATE_TRUNC('decade', CURRENT_DATE)",
    ],
)
def test_what_no_spec_has_is_not_read_as_something_near_it(written):
    with pytest.raises(NotComputed):
        Reader(KNOWN).rows(written)


@pytest.mark.parametrize(
    ("written", "told"),
    [
        ("chores.done_at >= chores.done_at + INTERVAL '1' YEAR", "write DATE\\(start\\)"),
        ("CURRENT_DATE >= chores.done_at + INTERVAL '1' YEAR", "write DATE\\(start\\)"),
        ("DATE_DIFF('month', chores.done_at, CURRENT_DATE) >= 3", "write DATE\\(start\\)"),
        ("chores.done_at <= CURRENT_DATE - INTERVAL '3' MONTH", "Write DATE\\(x\\)"),
        ("chores.begun_on >= CURRENT_DATE - INTERVAL '1.5' MONTH", "no length of time"),
        ("chores.begun_on >= CURRENT_TIMESTAMP - INTERVAL '3' MONTH", "CURRENT_DATE"),
        ("chores.begun_on <= LAST_DAY_OF_MONTH(chores.due_on)", "the end of its own month"),
        (
            "DATE_DIFF('day', chores.begun_on, chores.due_on + INTERVAL '1' MONTH) > 3",
            "beside what is counted",
        ),
    ],
)
def test_what_its_writer_can_mend_is_told_back(written, told):
    with pytest.raises(NotRead, match=told):
        Reader(KNOWN).rows(written)


def test_the_months_of_a_length_are_a_number_its_words_have_to_write():
    reader = Reader(KNOWN)
    reader.rows("chores.begun_on >= CURRENT_DATE - INTERVAL '3' MONTH")
    assert ({*map(int, reader.numbers)}, {*map(int, reader.lengths)}) == ({3}, {3})
    # One of a unit is said by the unit alone, and the days of its structure by nobody.
    reader = Reader(KNOWN)
    reader.rows(f"chores.begun_on >= {FIRST('month')} - INTERVAL '1' YEAR")
    assert ({*map(int, reader.numbers)}, reader.lengths) == ({1}, set())
    # A year is told as one, not as twelve months of it.
    read = Reader(KNOWN).rows("CURRENT_DATE >= chores.begun_on + INTERVAL '2' YEAR")
    assert isinstance(read, ConditionTree) and read.compared is not None
    [lasted] = [read.compared.expression.elapsed]
    assert lasted is not None and (lasted.unit, read.compared.value) == ("year", 2.0)


@pytest.mark.parametrize("unit", ["month", "year"])
@pytest.mark.parametrize("aggregate", ["AVG", "MAX"])
def test_the_months_from_one_date_of_a_row_to_another_are_measured(unit, aggregate):
    end = {"month": "chores.due_on", "year": "CURRENT_DATE"}[unit]
    lasted = f"{aggregate}(DATE_DIFF('{unit}', chores.begun_on, {end}))"
    spec = QuerySpec(answerable=True, measures=Reader(KNOWN).figures([("how long", lasted)]))
    planned = compile_plan(KNOWN, spec, today_is=date(2026, 5, 31))
    [found] = _ran(database("2026-05-31"), planned.sql)
    said = f"SELECT {on('2026-05-31', lasted)} FROM home.chores AS chores"
    assert [found] == _ran(database("2026-05-31"), said) and found[0] > 0


# ---- held to a document's words ----------------------------------------------------------------

STEADY = {
    "en": (
        "Steady helper",
        "A steady helper began a chore in every one of the three months before this one.",
    ),
    "ko": ("꾸준한 도우미", "이번 달 앞의 세 달 어느 달에나 집안일을 시작한 도우미."),
    "ja": ("着実な世話人", "今月より前の三つの月、どの月にも家事を始めた世話人。"),
}
THREE = {"en": "three", "ko": "세", "ja": "三"}
CALLED = {
    "home.helpers": {"en": "helper", "ko": "도우미", "ja": "世話人"},
    "home.chores": {"en": "chore", "ko": "집안일", "ja": "家事"},
}


def named(language: str):
    """The catalog with its tables called as people call them in a language."""
    tables = [t.model_copy(update={"label": CALLED[t.id][language]}) for t in KNOWN.tables]
    return KNOWN.model_copy(update={"tables": tables})


def read(word: str, said: str, view, **record) -> HeldDefinition:
    d = DocumentDefinition(word=word, meaning=said, document_id="d1", quotes=[said])
    found = held_to_words(view, d, (), record)
    assert isinstance(found, ReadCalculation) and found.held, found
    return HeldDefinition.model_validate(found.held)


def counted(d: HeldDefinition, view, asked_on: str) -> int:
    planned = compile_plan(view, dc.alone(d), today_is=date.fromisoformat(asked_on))
    [(number, *_)] = _ran(database(asked_on), planned.sql)
    return number


@pytest.mark.parametrize("language", STEADY)
def test_a_thing_of_each_of_the_last_months_is_held(language):
    view, (word, said) = named(language), STEADY[language]
    window = (
        f"chores.begun_on >= {FIRST('month')} - INTERVAL '3' MONTH "
        f"AND chores.begun_on < {FIRST('month')}"
    )
    months = "COUNT(DISTINCT DATE_TRUNC('month', chores.begun_on))"
    written = f"EACH(chores.helper_id, {months} FILTER (WHERE {window})) = 3"
    three = [{"words": THREE[language], "value": 3}]
    d = read(word, said, view, kind="condition", condition=written, numbers=three)
    # In May: a chore begun in February, in March and in April.
    asked = "2026-05-31"
    held: dict[str, set[int]] = {}
    for _, helper, day, *_ in rows_about(asked)["home.chores"]:
        if helper is not None and day is not None and day.year == 2026 and day.month in (2, 3, 4):
            held.setdefault(helper, set()).add(day.month)
    assert counted(d, view, asked) == sum(len(x) == 3 for x in held.values()) > 0
    # The three months up to today are others.
    until = window.replace(f"< {FIRST('month')}", "<= CURRENT_DATE").replace(
        FIRST("month"), "CURRENT_DATE"
    )
    other = f"EACH(chores.helper_id, {months} FILTER (WHERE {until})) = 3"
    assert not dc.alike(
        view, d, read(word, said, view, kind="condition", condition=other, numbers=three)
    )


def test_a_day_counted_from_today_is_one_for_every_row_and_a_row_s_own_is_none():
    [months] = [
        m
        for m in (Moment(today=True, first_of_its="month", months=-3),)
        if m.day_on(date(2026, 5, 31)) == date(2026, 2, 1)
    ]
    read_ = Reader(KNOWN).rows(f"chores.begun_on >= {FIRST('month')} - INTERVAL '3' MONTH")
    assert isinstance(read_, ConditionTree) and read_.compared is not None
    lasted = read_.compared.expression.elapsed
    assert lasted is not None and lasted.start == months
    # A date's own month is a part of it, a column by itself.
    own = Reader(KNOWN).rows("DATE_TRUNC('month', chores.begun_on) = DATE '2026-05-01'")
    assert isinstance(own, Condition) and own.column == "begun_on.year_month"
