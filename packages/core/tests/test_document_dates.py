"""A definition told by hours, days and months, read onto the catalog as a calculation
(core.query.document_dates): what the words write of a part of a date is found as what it is, by
either clock and by its name, what no words say is told back, and one that may stand for another
than they mean is shown once as what it is. In three languages, over the firings of a pottery
(test_written_parts); the model's records are written here."""

from collections.abc import Set
from datetime import UTC, datetime

import pytest
from figure_sql import held_to_words
from test_calculation_reading import left_out
from test_calculation_things import Writes
from test_open_classes import Reads
from test_plan_elapsed import answered
from test_query_semantics import TODAY, on_duck
from test_value_gaps import NoModel, Scripted
from test_written_parts import DUE, LIT, POTTERY, ROWS, raw

from core.documents.definition_rules import Rule
from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation
from core.knowledge.model import TermKnowledge
from core.query import document_calculation as dc
from core.query.answer import answer
from core.query.document_dates import OfDate, quoted_for
from core.query.held import HeldDefinition

OF, KILNS = "FROM pottery.firings", "FROM pottery.kilns"


def definition(word: str, *said: str) -> DocumentDefinition:
    return DocumentDefinition(word=word, meaning=said[0], document_id="d1", quotes=list(said))


def read_as(
    d: DocumentDefinition, wrote: dict, *rules: Rule, asked: Set[str] = frozenset()
) -> ReadCalculation | list[dc.Fault]:
    return held_to_words(POTTERY, d, (), wrote, rules, None, asked)


def held(d: DocumentDefinition, wrote: dict, *rules: Rule) -> HeldDefinition:
    """What is held of it, all that is only asked of it answered by the same again."""
    found = read_as(d, wrote, *rules)
    if isinstance(found, list):
        found = read_as(d, wrote, *rules, asked=frozenset().union(*(f.asks for f in found)))
    assert isinstance(found, ReadCalculation) and found.held, found
    return HeldDefinition.model_validate(found.held)


def codes_of(found) -> list[str]:
    return [] if isinstance(found, ReadCalculation) and found.held else [f.code for f in found]


def where(condition: str, **extra) -> dict:
    return {"kind": "condition", "condition": condition} | extra


def means(value: int | str, words: str, of: str = "lit_at") -> dict:
    """The words quoted for a value of a part of a date."""
    return {"table": "pottery.firings", "column": of, "value": str(value), "words": words}


def counted(d: HeldDefinition) -> float | None:
    """What a question that says the word alone is answered."""
    [row] = answered(dc.alone(d), known=POTTERY, rows=ROWS, today=TODAY)[1]
    return row[-1]


# ---- what is held ------------------------------------------------------------------------

NIGHT = f"HOUR({LIT}) >= 22 OR HOUR({LIT}) < 6"
EARLY = f"DATE_FORMAT({LIT}, '%H:%i') >= '05:30' AND DATE_FORMAT({LIT}, '%H:%i') < '09:00'"
TENS = f"DAY({LIT}) IN (1, 11, 21)"
WEEKEND = f"DAY_OF_WEEK({LIT}) IN (6, 7)"
CLOSING = f"DATE({LIT}) = LAST_DAY_OF_MONTH({LIT})"
SLIPPED = f"DATE_TRUNC('month', {LIT}) > DATE_TRUNC('month', {DUE})"
SUMMER = f"MONTH({LIT}) BETWEEN 5 AND 8"
ROWS_KEPT = {
    # A night runs over midnight, and its hours are told by half a day's clock.
    (NIGHT, "night"): {
        "en": "A night firing is one lit from 10 p.m. until before 6 a.m.",
        "ko": "밤 소성은 밤 10시부터 다음 날 아침 6시 전까지 불을 붙인 소성입니다.",
        "ja": "夜の焼成とは、午後10時から翌朝6時前までに火を入れた焼成をいいます。",
    },
    (NIGHT, "of a day's clock"): {
        "en": "A night firing is one lit between 22:00 and 05:59.",
        "ko": "밤 소성은 22:00~05:59에 불을 붙인 소성입니다.",
        "ja": "夜の焼成とは、22:00〜翌5:59に火を入れた焼成をいいます。",
    },
    (EARLY, "to the minute"): {
        "en": "An early firing is one lit from 5:30 until before 9:00.",
        "ko": "이른 소성은 5시 30분부터 9시 전까지 불을 붙인 소성입니다.",
        "ja": "早い焼成とは、5時30分から9時前までに火を入れた焼成をいいます。",
    },
    (TENS, "days of the month"): {
        "en": "A firing of the tens is one lit on the 1st, the 11th or the 21st of a month.",
        "ko": "열흘 소성은 매달 1일, 11일, 21일에 불을 붙인 소성입니다.",
        "ja": "十日ごとの焼成とは、毎月1日・11日・21日に火を入れた焼成をいいます。",
    },
    (SLIPPED, "months of two dates"): {
        "en": "A slipped firing is one lit in a later month than the one it was due in.",
        "ko": "밀린 소성은 예정된 달을 넘겨 불을 붙인 소성입니다.",
        "ja": "ずれた焼成とは、予定の月より後の月に火を入れた焼成をいいます。",
    },
}


@pytest.mark.parametrize("language", ["en", "ko", "ja"])
@pytest.mark.parametrize("what", ROWS_KEPT, ids=lambda x: x[1])
def test_rows_told_by_hours_days_and_months_are_held_as_the_words_tell_them(what, language):
    said = definition("Firings", ROWS_KEPT[what][language])
    d = held(said, where(what[0]))
    [(expected,)] = raw(f"SELECT COUNT(*) {OF} WHERE {what[0]}")
    assert expected and counted(d) == expected
    # Of times that both halves of a day have it is asked once whether they are the morning's.
    asked = ["date_part_meant"] if what[0] == EARLY else []
    assert codes_of(read_as(said, where(what[0]))) == asked


BY_NAME = {
    # The number a day of the week has is SQL's own, and a month's last day has none.
    (WEEKEND, "a day of the week"): {
        "en": ("A weekend firing is lit on a Saturday or a Sunday.", ("Saturday", "Sunday")),
        "ko": ("주말 소성은 토요일이나 일요일에 불을 붙인 소성입니다.", ("토요일", "일요일")),
        "ja": ("週末の焼成とは土曜日か日曜日に火を入れた焼成です。", ("土曜日", "日曜日")),
    },
    (CLOSING, "the last day of a month"): {
        "en": ("A closing firing is lit on the last day of a month.", ("the last day of a month",)),
        "ko": ("마감 소성은 그 달의 마지막 날에 불을 붙인 소성입니다.", ("그 달의 마지막 날",)),
        "ja": ("締めの焼成とは月の最後の日に火を入れた焼成です。", ("月の最後の日",)),
    },
    (SUMMER, "a month by its name"): {
        "en": ("A summer firing is one lit from May to August.", ("May", "August")),
        "ko": ("여름 소성은 오월부터 팔월까지 불을 붙인 소성입니다.", ("오월", "팔월")),
        "ja": ("夏の焼成とは五月から八月までに火を入れた焼成です。", ("五月", "八月")),
    },
}
VALUES = {WEEKEND: (6, 7), CLOSING: (0,), SUMMER: (5, 8)}


@pytest.mark.parametrize("language", ["en", "ko", "ja"])
@pytest.mark.parametrize("what", BY_NAME, ids=lambda x: x[1])
def test_what_the_words_say_by_a_name_is_held_with_the_words_quoted_for_it(what, language):
    said, names = BY_NAME[what][language]
    d = definition("Firings", said)
    found = read_as(d, where(what[0]))
    assert codes_of(found) == ["date_part_unsaid"]
    assert f"{LIT} (" in found[0].said and str(VALUES[what[0]][0]) in found[0].said
    quotes = [means(value, words) for value, words in zip(VALUES[what[0]], names, strict=True)]
    result = read_as(d, where(what[0], codes=quotes), asked=found[0].asks)
    assert isinstance(result, ReadCalculation) and result.held, result
    # Which day of the week each number is, it is told as the words are asked for; else once then.
    of_a_week = what[0] == WEEKEND
    assert ("(6 is Saturday, 7 is Sunday)" in found[0].said) is of_a_week
    alone = codes_of(read_as(d, where(what[0], codes=quotes)))
    assert alone == (["date_part_meant"] if of_a_week else [])
    [(expected,)] = raw(f"SELECT COUNT(*) {OF} WHERE {what[0]}")
    assert expected and counted(HeldDefinition.model_validate(result.held)) == expected
    # Whoever reviews it reads which words were taken for which day.
    assert result.grounds == [
        f"{LIT} = {value}: {words}" for value, words in zip(VALUES[what[0]], names, strict=True)
    ]
    # Words that are not theirs say nothing, nor do those quoted for another value or date.
    for other in (
        [means(value, "on any day at all") for value in VALUES[what[0]]],
        [means(3, words) for words in names],
        [
            means(value, words, of="due_at")
            for value, words in zip(VALUES[what[0]], names, strict=True)
        ],
    ):
        assert codes_of(read_as(d, where(what[0], codes=other))) == ["date_part_unsaid"]


TWO_PLACES = {
    "en": (
        "Rest-day firings are paid twice.",
        "A rest-day firing is one lit on a Sunday, whatever day it was due.",
        ("on a Sunday", "are paid twice"),
    ),
    "ko": (
        "쉬는 날 소성에는 품삯을 두 배로 준다.",
        "쉬는 날 소성은 예정일과 관계없이 일요일에 불을 붙인 소성이다.",
        ("일요일에", "품삯을 두 배로 준다"),
    ),
    "ja": (
        "休日の焼成には手当を倍払う。",
        "休日の焼成とは、予定日にかかわらず日曜日に火を入れた焼成である。",
        ("日曜日に", "手当を倍払う"),
    ),
}


@pytest.mark.parametrize("language", TWO_PLACES)
def test_a_reading_that_wrote_a_weekday_quotes_the_words_for_it_when_it_is_told(language):
    """Said in two places, one of them of what is paid: the day is told by its name, and which
    day of SQL's that is the reading says once it is asked. One that says it of itself is asked
    whether that is the day."""
    *said, (day, paid) = TWO_PLACES[language]
    d = definition("Rest-day firing", *said)
    alone = where(f"DAY_OF_WEEK({LIT}) = 7", left_out=[left_out(paid)])
    quoted = alone | {"codes": [means(7, day)]}
    model = Writes(alone, quoted, quoted, quoted)
    found = dc.read(model, "m", POTTERY, d, [d], "the catalog")
    assert found.held is not None, found
    [(expected,)] = raw(f"SELECT COUNT(*) {OF} WHERE DAY_OF_WEEK({LIT}) = 7")
    assert expected and counted(HeldDefinition.model_validate(found.held)) == expected
    # Told once in each conversation: the second wrote it so from the start.
    assert model.records == []


THREE_DAYS = f"EACH(kilns.kiln_id, COUNT(DISTINCT DATE({LIT}))) >= 3"


@pytest.mark.parametrize(
    "said",
    [
        "A busy kiln is one lit on 3 different days or more: two firings of one day are one day.",
        "바쁜 가마는 서로 다른 날 3일 이상 불을 붙인 가마입니다. 하루에 여러 번은 하루로 셉니다.",
        "よく使う窯とは、異なる3日以上に火を入れた窯です。同じ日に何度入れても一日と数えます。",
    ],
)
def test_the_different_days_of_each_things_rows_are_counted(said):
    """Two on one day are one: k1 was lit four times on two days."""
    d = held(definition("Busy kiln", said), where(THREE_DAYS))
    counts = dict(raw(f"SELECT kiln_id, COUNT(DISTINCT DATE({LIT})) {OF} GROUP BY kiln_id"))
    assert counts == {"k1": 2, "k2": 3, "k3": 3}
    assert counted(d) == 2


def test_a_share_of_the_rows_of_a_night_is_a_measure_of_them():
    said = "The night share is the firings lit from 22:00 until before 6:00 out of all firings lit."
    night = f"COUNT(firings.*) FILTER (WHERE {NIGHT})"
    lit = f"COUNT(firings.*) FILTER (WHERE {LIT} IS NOT NULL)"
    made = [
        {"label": "night firings", "sql": night},
        {"label": "firings lit", "sql": lit},
        {"label": "The night share", "sql": 'CAST("night firings" AS DOUBLE) / "firings lit"'},
    ]
    d = held(definition("Night share", said), {"kind": "measures", "measures": made})
    [(n, of)] = raw(f"SELECT COUNT_IF({NIGHT}), COUNT({LIT}) {OF}")
    assert counted(d) == pytest.approx(n / of)


@pytest.mark.parametrize(
    "said",
    [
        "The kindling hour of a firing is the hour of the day it was lit in.",
        "소성의 점화 시는 불을 붙인 시각의 시입니다.",
        "焼成の点火時とは、火を入れた時刻の時です。",
    ],
)
def test_a_part_of_a_date_is_made_of_it_and_is_no_column_as_it_stands(said):
    """Words that say of a column what it is are no calculation of it; the hour of a time is."""
    d = definition("Kindling hour", said)
    kept = held(d, {"kind": "figure", "figure": f"HOUR({LIT})"})
    assert kept.figure is not None and kept.figure.column is not None
    assert kept.figure.column.column == "lit_at.hour_of_day"
    assert codes_of(read_as(d, {"kind": "figure", "figure": "firings.jars"})) == ["column"]


def test_classes_are_told_by_hours_as_rows_are():
    said = "Shift: a firing from 6 to before 14 is morning, from 14 to before 22 late, else night."
    each = [
        {"name": "morning", "condition": f"HOUR({LIT}) >= 6 AND HOUR({LIT}) < 14"},
        {"name": "late", "condition": f"HOUR({LIT}) >= 14 AND HOUR({LIT}) < 22"},
        {"name": "night", "rest": "else night"},
    ]
    d = held(definition("Shift", said), {"kind": "classes", "classes": each})
    assert d.labels is not None and [b.label for b in d.labels.branches] == ["morning", "late"]


# ---- what the words say of it ------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "condition", "so"),
    [
        # By either clock, on the hour, and until the minute before.
        ("lit from 10 at night until before 6", NIGHT, True),
        ("lit between 10pm and 6am", NIGHT, True),
        ("lit between 22:00 and 06:00", NIGHT, True),
        ("lit between 22:00:00 and 05:59:59", NIGHT, True),
        ("lit from 9:00 to 18:00", f"HOUR({LIT}) BETWEEN 9 AND 17", True),
        ("lit from 9 to 6 in the evening", f"HOUR({LIT}) >= 9 AND HOUR({LIT}) < 18", True),
        ("lit from 9:00 to 17:59", f"HOUR({LIT}) >= 9 AND HOUR({LIT}) <= 17", True),
        ("lit from 12 at night until 4", f"HOUR({LIT}) >= 0 AND HOUR({LIT}) < 4", True),
        ("lit from 0:00 on, until 4", f"HOUR({LIT}) BETWEEN 0 AND 3", True),
        ("lit from 0:00 to 4:00", f"HOUR({LIT}) < 4", True),
        ("lit from 22:00 to 24:00", f"HOUR({LIT}) >= 22 AND HOUR({LIT}) < 24", True),
        ("lit within the hour from 12 at night", f"HOUR({LIT}) = 0", True),
        ("lit within the hour from 24:00", f"HOUR({LIT}) = 0", True),
        ("lit from 9:30 on", f"DATE_FORMAT({LIT}, '%H:%i') >= '09:30'", True),
        ("lit from 9:30 p.m. on", f"DATE_FORMAT({LIT}, '%H:%i') >= '21:30'", True),
        ("lit from 9 p.m. on", f"DATE_FORMAT({LIT}, '%H:%i') >= '21:00'", True),
        ("lit until 5:59", f"DATE_FORMAT({LIT}, '%H:%i') < '06:00'", True),
        ("lit before 6:00", f"DATE_FORMAT({LIT}, '%H:%i') <= '05:59'", True),
        ("lit before 6:00", f"CAST({LIT} AS TIME) < TIME '06:00'", True),
        # Another hour, one of another minute, and a minute that is no hour.
        ("lit from 10 at night until before 6", f"HOUR({LIT}) >= 21 OR HOUR({LIT}) < 6", False),
        ("lit within the hour from 11", f"HOUR({LIT}) = 10", False),
        ("lit from 22:30 on", f"HOUR({LIT}) >= 22", False),
        ("lit from 9:10 on", f"HOUR({LIT}) >= 10", False),
        ("lit from 9:30 on", f"DATE_FORMAT({LIT}, '%H:%i') >= '09:00'", False),
        ("lit from 9:30 on", f"DATE_FORMAT({LIT}, '%H:%i') >= '10:30'", False),
        ("lit from 9 on", f"DATE_FORMAT({LIT}, '%H:%i') >= '09:30'", False),
        # A day of a month, a month and a year in digits; a weekday never by a digit.
        ("lit on the 5th of a month", f"DAY({LIT}) = 5", True),
        ("lit on the 5th of a month", f"DAY({LIT}) = 6", False),
        ("lit on the last 3 days of a month", "{left} < 3", True),
        ("lit on the last 3 days of a month", "{left} <= 2", False),
        ("lit on the last day of a month with 0 jars", CLOSING, False),
        ("lit at 10:01 on the 5th", f"DAY({LIT}) = 1", False),
        ("lit in 2026", f"YEAR({LIT}) = 2026", True),
        ("lit in 2026", f"YEAR({LIT}) = 2025", False),
        ("lit 3 times on day 6 of a week", f"DAY_OF_WEEK({LIT}) = 6", False),
        # A month with its year, by its own days.
        ("lit from April 1, 2026", f"DATE_TRUNC('month', {LIT}) >= DATE '2026-04-01'", True),
        ("lit from April 2026", f"DATE_FORMAT({LIT}, '%Y-%m') >= '2026-04'", True),
        ("lit after March 31, 2026", f"DATE_FORMAT({LIT}, '%Y-%m') > '2026-03'", True),
        ("lit until March 31, 2026", f"DATE_FORMAT({LIT}, '%Y-%m') <= '2026-03'", True),
        ("lit until March 31, 2026", f"DATE_TRUNC('month', {LIT}) < DATE '2026-04-01'", True),
        ("lit in April 2026", f"DATE_FORMAT({LIT}, '%Y-%m') = '2026-04'", True),
        ("lit in April 2026", f"DATE_FORMAT({LIT}, '%Y-%m') = '2026-05'", False),
        ("lit from April 15, 2026", f"DATE_FORMAT({LIT}, '%Y-%m') >= '2026-04'", False),
        ("lit on 2026-05-31", f"DATE_FORMAT({LIT}, '%Y-%m-%d') = '2026-05-31'", True),
        ("lit on 2026-05-31", f"DATE_FORMAT({LIT}, '%Y-%m-%d') = '2026-05-30'", False),
        ("lit on 2026-05-30", f"DATE_FORMAT({LIT}, '%Y-%m-%d') = '2026-05-31'", False),
    ],
)
def test_a_value_is_said_by_what_the_words_write_of_it(said, condition, so):
    left = f"DATE_DIFF('day', DATE({LIT}), LAST_DAY_OF_MONTH({LIT}))"
    d = definition("Such firings", f"Such a firing is one {said}.")
    found = codes_of(read_as(d, where(condition.replace("{left}", left))))
    assert ("date_part_unsaid" in found) is not so
    if so:
        assert set(found) <= {"date_part_meant"}, "every number of the words is answered for"


def test_midnight_and_noon_are_said_in_letters():
    d = definition("Such firings", "Such a firing is one lit from noon until midnight.")
    wrote = where(f"HOUR({LIT}) >= 12 AND HOUR({LIT}) < 24")
    assert codes_of(read_as(d, wrote)) == ["date_part_unsaid"]
    noon = {"numbers": [{"words": "noon", "value": 12}]}
    found = read_as(d, wrote | noon)
    assert isinstance(found, ReadCalculation) and found.in_letters == {"noon": 12}
    # Or quoted for the hour they mean, as for any other part.
    assert codes_of(read_as(d, wrote | {"codes": [means(12, "noon")]})) == []


@pytest.mark.parametrize(
    ("said", "thirteenth"),
    [
        ("A blessed firing is one lit on the thirteenth of a month.", "the thirteenth"),
        ("고사 소성은 매달 열사흘에 불을 붙인 소성입니다.", "열사흘"),
        ("祈願の焼成とは、毎月十三日に火を入れた焼成をいいます。", "十三日"),
    ],
)
def test_a_day_of_the_month_is_said_in_letters(said, thirteenth):
    d = definition("Such firings", said)
    wrote = where(f"DAY({LIT}) = 13")
    assert codes_of(read_as(d, wrote)) == ["date_part_unsaid"]
    told = {"numbers": [{"words": thirteenth, "value": 13}]}
    assert codes_of(read_as(d, wrote | told)) == []


def test_words_are_quoted_for_the_date_of_their_own_table():
    dates = {("shop.a", "at.day_of_week"): OfDate("shop.a", "at", "day_of_week", "a.at")}
    assert quoted_for([("shop.a", "a.at", "06")], dates) == {("shop.a", "at", "6")}
    assert not quoted_for([("shop.b", "b.at", "6"), ("shop.a", "a.due", "6")], dates)


def test_a_number_the_words_write_beside_the_hours_is_still_asked_for():
    """The 10 and the 6 are the hours kept by; the 20 is what no part of the reading says."""
    said = "A night firing is one lit from 10 p.m. until 6 a.m. that held at least 20 jars."
    [fault] = read_as(definition("Night firing", said), where(NIGHT))
    assert fault.code == "number_unused"
    assert "20 (in" in fault.said and "10 (in" not in fault.said and "6 (in" not in fault.said
    whole = f"({NIGHT}) AND firings.jars >= 20"
    assert codes_of(read_as(definition("Night firing", said), where(whole))) == []


# ---- what a value the words say is -------------------------------------------------------

MEANT = {
    # An hour alone is kept to its last minute: "until 6" ends where it begins.
    "until an hour": (
        f"HOUR({LIT}) < 6",
        f"HOUR({LIT}) <= 6",
        "<= 6 is until 06:59, not until 06:00",
        {
            "en": ("An early firing is one lit until 6 in the morning.",),
            "ko": ("이른 소성은 아침 6시까지 불을 붙인 소성입니다.",),
            "ja": ("早い焼成とは朝6時までに火を入れた焼成です。",),
        },
    ),
    "after an hour": (
        f"HOUR({LIT}) >= 22",
        f"HOUR({LIT}) > 22",
        "> 22 is from 23:00 on, not from 22:00",
        {
            "en": ("A late firing is one lit after 10 at night.",),
            "ko": ("늦은 소성은 밤 10시 이후에 불을 붙인 소성입니다.",),
            "ja": ("遅い焼成とは夜10時以降に火を入れた焼成です。",),
        },
    ),
    # "10 at night" is the hour 22, by whatever word a language says so.
    "of a half of the day": (
        NIGHT,
        f"HOUR({LIT}) >= 10 OR HOUR({LIT}) < 6",
        "10 is in the morning, and in the evening it is 22",
        {language: (said,) for language, said in ROWS_KEPT[NIGHT, "night"].items()},
    ),
    # Sunday is SQL's day 7, whatever number a reading gives it.
    "a day of the week": (
        WEEKEND,
        f"DAY_OF_WEEK({LIT}) IN (7, 1)",
        "{0!r}), 1 is Monday ({1!r})",
        {
            language: (said, *names)
            for language, (said, names) in BY_NAME[WEEKEND, "a day of the week"].items()
        },
    ),
}


def as_read(sql: str, names: tuple[str, ...]) -> dict:
    """The rows a condition keeps, the words quoted for the days of the week it names."""
    days = {WEEKEND: (6, 7)}.get(sql, (7, 1))
    quotes = [means(n, words) for n, words in zip(days, names, strict=True)] if names else []
    return where(sql, codes=quotes)


@pytest.mark.parametrize("language", ["en", "ko", "ja"])
@pytest.mark.parametrize("what", MEANT)
def test_a_reading_is_shown_once_what_its_hours_and_its_days_are(what, language):
    """`HOUR(x) <= 6` for "until 6", 10 for "10 at night" and 7 for Saturday were each held, for
    the words write the number, or were quoted for it (2026-12-28)."""
    right, wrong, shown, said = MEANT[what]
    words, *names = said[language]
    d = definition("Firings", words)
    good, bad = as_read(right, tuple(names)), as_read(wrong, tuple(names))
    [fault] = read_as(d, bad)
    assert fault.code == "date_part_meant" and len(fault.asks) == 1
    assert shown.format(*names) in fault.said

    def read(*records: dict) -> list:
        """What two readings hold, by the rows it counts; and how often one was told."""
        model = Reads(*records)
        found = dc.read(model, "m", POTTERY, d, [d], "the catalog")
        assert not model.records and found.held is not None, found
        told = sum(len(messages) == 3 for messages in model.asked)
        return [counted(HeldDefinition.model_validate(found.held)), told]

    counts = {sql: raw(f"SELECT COUNT(*) {OF} WHERE {sql}")[0][0] for sql in (right, wrong)}
    assert counts[right] and counts[right] != counts[wrong]
    # Mended, it is what the words mean; one that writes the same again is taken at its word.
    assert read(bad, good, bad, good) == [counts[right], 2]
    assert read(bad, bad, bad, bad) == [counts[wrong], 2]


CLOCK = "DATE_FORMAT(firings.lit_at, '%H:%i')"


@pytest.mark.parametrize(
    ("said", "condition"),
    [
        # No minute after the hour the words end or begin at is kept.
        ("lit from 21:00 until 05:59", f"HOUR({LIT}) >= 21 OR HOUR({LIT}) <= 5"),
        ("lit from 21:00, 5시 59분까지", f"HOUR({LIT}) >= 21 OR HOUR({LIT}) <= 5"),
        ("lit from 21:00, 5時59分まで", f"HOUR({LIT}) >= 21 OR HOUR({LIT}) <= 5"),
        ("lit from 21:00 until before 6", f"HOUR({LIT}) >= 21 OR HOUR({LIT}) <= 5"),
        ("lit from 9:00 to 18:00", f"HOUR({LIT}) BETWEEN 9 AND 17"),
        ("lit from 23:00 on", f"HOUR({LIT}) > 22"),
        ("lit after 22:59", f"HOUR({LIT}) > 22"),
        ("lit from 18:00 until midnight", f"HOUR({LIT}) BETWEEN 18 AND 23"),
        ("lit from 21:00 until 06:00", f"{CLOCK} >= '21:00' OR {CLOCK} <= '06:00'"),
        ("lit in the hour from 22:00", f"HOUR({LIT}) = 22"),
        # An hour that the whole day's clock alone has tells how the others are told.
        ("lit from 9 to 18", f"HOUR({LIT}) >= 9 AND HOUR({LIT}) < 18"),
        ("lit from 9 in the morning to 6 in the evening", f"HOUR({LIT}) >= 9 AND HOUR({LIT}) < 18"),
        ("lit from 0:00 on, until 4", f"HOUR({LIT}) >= 0 AND HOUR({LIT}) < 4"),
        ("lit from 12:30 to 1:30 p.m.", f"{CLOCK} >= '12:30' AND {CLOCK} < '13:30'"),
    ],
)
def test_an_hour_that_shows_what_the_words_mean_is_not_asked_of(said, condition):
    d = definition("Such firings", f"Such a firing is one {said}.")
    assert codes_of(read_as(d, where(condition))) == []


@pytest.mark.parametrize(
    ("said", "condition", "shown"),
    [
        ("from 9 to 5 in the evening", "HOUR(x) BETWEEN 9 AND 17", ["<= 17", "17:59", "17:00"]),
        ("from 22:00 until 06:00", "HOUR(x) >= 22 OR HOUR(x) <= 6", ["<= 6", "06:59", "06:00"]),
        ("from 18:00 until 11 p.m.", "HOUR(x) BETWEEN 18 AND 23", ["<= 23", "23:59", "23:00"]),
        # So of an hour whose next one the words write as well, of another half of the day.
        ("from 7 p.m. until 6", "HOUR(x) >= 19 OR HOUR(x) <= 6", ["<= 6", "06:59", "06:00"]),
        # What begins after the last hour is no row at all.
        ("after 11 at night", "HOUR(x) > 23", ["> 23", "24:00", "23:00"]),
        # Told of what is left out as of what is kept.
        ("but from 13 to 14", "HOUR(x) NOT BETWEEN 13 AND 14", ["<= 14", "14:59", "14:00"]),
    ],
)
def test_where_an_hour_alone_ends_is_shown_by_either_clock(said, condition, shown):
    d = definition("Such firings", f"Such a firing is one lit {said}.")
    told = {f.code: f.said for f in read_as(d, where(condition.replace("x", LIT)))}
    end, at, meant = shown
    so = f"until {at}, not until" if "<=" in end else f"from {at} on, not from"
    said_so = "the hours and the days it keeps rows by, as SQL counts them: "
    assert told["date_part_meant"].startswith(
        f"{said_so}{LIT} (hour, 0 to 23): {end} is {so} {meant}. Where the words mean another"
    )


@pytest.mark.parametrize(
    ("said", "extra"),
    [
        ("An early firing is one lit until six.", {"numbers": [{"words": "six", "value": 6}]}),
        ("이른 소성은 여섯 시까지 불을 붙인 소성입니다.", {"codes": [means(6, "여섯 시까지")]}),
        ("早い焼成とは六時までに火を入れた焼成です。", {"codes": [means(6, "六時まで")]}),
    ],
)
def test_where_an_hour_told_of_its_letters_ends_is_shown_too(said, extra):
    [fault] = read_as(definition("Early firing", said), where(f"HOUR({LIT}) <= 6", **extra))
    assert "<= 6 is until 06:59, not until 06:00" in fault.said


def test_what_is_only_shown_is_said_together_and_once():
    """By each date, the end of an hour, the half of a day and the days of a week at one time."""
    said = "Such a firing is lit until 11 on a Saturday or a Sunday, or was due before 12."
    d = definition("Such firings", said)
    sql = f"(HOUR({LIT}) <= 11 AND {WEEKEND}) OR {CLOCK.replace('lit', 'due')} < '12:00'"
    wrote = where(sql, codes=[means(6, "a  Saturday"), means(7, "a Sunday")])
    [fault] = read_as(d, wrote)
    assert (
        f"{LIT} (hour, 0 to 23): <= 11 is until 11:59, not until 11:00, "
        "11 is in the morning, and in the evening it is 23; "
        f"{LIT} (day of the week, Monday 1 to Sunday 7): 6 is Saturday ('a Saturday'), "
        f"7 is Sunday ('a Sunday'); {DUE} (time of day): "
        "12:00 is at noon, and at midnight it is 00:00. Where the words mean another"
    ) in fault.said
    # Answered for all of them by what is written next, and not by what else was asked.
    assert codes_of(read_as(d, wrote, asked=fault.asks)) == []
    assert codes_of(read_as(d, wrote, asked={"classes: in turn"})) == ["date_part_meant"]
    # A time to its minute keeps it in the other half of the day.
    half_past = definition("Such firings", "Such a firing is one due before 10:30.")
    [fault] = read_as(half_past, where(f"{CLOCK.replace('lit', 'due')} < '10:30'"))
    assert "10:30 is in the morning, and in the evening it is 22:30." in fault.said
    noon = definition("Such firings", "Such a firing is one lit before 12.")
    [fault] = read_as(noon, where(f"HOUR({LIT}) < 12"))
    assert "12 is at noon, and at midnight it is 0." in fault.said


def test_no_more_is_shown_of_a_day_whose_words_were_asked_for_with_it():
    d = definition("Such firings", "Such a firing is lit until 11 on a Sunday.")
    sql = f"HOUR({LIT}) <= 11 AND DAY_OF_WEEK({LIT}) = 7"
    told = read_as(d, where(sql))
    assert [f.code for f in told] == ["date_part_unsaid", "date_part_meant"]
    # Its number is said with what no words say yet, and not among what they do.
    assert "(7 is Sunday). For each of these" in told[0].said and "Sunday" not in told[1].said[90:]
    assert told[0].asks == told[1].asks
    quoted = where(sql, codes=[means(7, "on a Sunday")])
    assert codes_of(read_as(d, quoted, asked=told[0].asks)) == []
    # So where the words of an hour are asked for beside those of a day.
    late = definition("Such firings", "Such a firing is lit late on a Sunday.")
    of_both = f"HOUR({LIT}) >= 22 AND DAY_OF_WEEK({LIT}) = 7"
    [unsaid] = read_as(late, where(of_both))
    quoted = where(of_both, codes=[means(22, "late"), means(7, "on a Sunday")])
    assert codes_of(read_as(late, quoted)) == ["date_part_meant"]
    assert codes_of(read_as(late, quoted, asked=unsaid.asks)) == []
    # What no words write of an hour is not answered by what is written next.
    late = definition("Such firings", "Such a firing is lit late.")
    [unsaid] = read_as(late, where(f"HOUR({LIT}) >= 22"))
    assert unsaid.code == "date_part_unsaid" and not unsaid.asks


def test_a_reading_that_says_a_rule_is_not_written_is_none_for_what_is_only_shown():
    """It was asked nothing yet: two that say the rule is carried out answer for it."""
    d = definition("Such firings", "Such a firing is lit on a Sunday.")
    rule = Rule("Such a firing is told of by the kiln it is in.")
    wrote = where(f"DAY_OF_WEEK({LIT}) = 7", codes=[means(7, "on a Sunday")])

    def saying(use: str) -> dict:
        return wrote | {"rules": [{"n": 1, "use": use}]}

    model = Reads(saying("unwritten"), *[saying("computed")] * 4)
    found = dc.read(model, "m", POTTERY, d, [d], "the catalog", [rule])
    assert found.held is not None and not model.records, found


# ---- days written with their year --------------------------------------------------------


@pytest.mark.parametrize(
    ("condition", "carried"),
    [
        (f"DATE_TRUNC('month', {LIT}) >= DATE '2026-04-01'", True),
        (f"DATE_FORMAT({LIT}, '%Y-%m') > '2026-03'", True),
        (f"DATE_FORMAT({LIT}, '%Y-%m-%d') >= '2026-04-01'", True),
        (f"YEAR({LIT}) >= 2026", False),
        (f"MONTH({LIT}) >= 4", False),
    ],
)
def test_a_rule_that_holds_from_a_day_is_carried_out_by_its_month(condition, carried):
    d = definition("Tall firing", "A tall firing held more than 9 jars.")
    rule = Rule("From April 1, 2026 on, it held more than 12 jars.", "From April 1, 2026 on")
    both = f"({condition} AND firings.jars > 12) OR (NOT ({condition}) AND firings.jars > 9)"
    wrote = where(both, rules=[{"n": 1, "use": "computed"}])
    assert ("rule_undated" in codes_of(read_as(d, wrote, rule))) is not carried


# ---- two dates by a part alone -----------------------------------------------------------


def test_two_dates_held_against_each_other_by_their_month_alone_are_asked_of_once():
    """The first of May and the first of May a year on are of one month, by its number."""
    said = "A kept firing is one lit in the month it was due in."
    alone = where(f"MONTH({LIT}) = MONTH({DUE})")
    d = definition("Kept firing", said)
    [fault] = read_as(d, alone)
    assert fault.code == "date_part_alone" and "DATE_TRUNC('month', x)" in fault.said
    again = dc.held_to_words(POTTERY, d, (), alone | {"says_how": said}, answered=fault.asks)
    assert isinstance(again, ReadCalculation) and again.held, "what it means all the same"
    for both in (
        f"YEAR({LIT}) = YEAR({DUE}) AND MONTH({LIT}) = MONTH({DUE})",
        f"DATE_TRUNC('month', {LIT}) = DATE_TRUNC('month', {DUE})",
    ):
        assert codes_of(read_as(d, where(both))) == []
    # The hour of two times is the hour of each, whatever day.
    prompt = definition("Prompt firing", "A prompt firing is lit in the very hour it was due.")
    assert codes_of(read_as(prompt, where(f"HOUR({LIT}) = HOUR({DUE})"))) == []


# ---- a rule of another word --------------------------------------------------------------


def test_an_hour_only_a_rule_of_another_word_says_is_that_words():
    d = definition("Long firing", "A long firing held more than 9 jars.")
    rule = Rule("A quiet firing is lit from 22:00 on.", "lit from 22:00 on", about="quiet firing")
    wrote = where(f"firings.jars > 9 AND HOUR({LIT}) >= 22", rules=[{"n": 1, "use": "computed"}])
    [fault] = read_as(d, wrote, rule._replace(defines=True))
    assert fault.code == "rule_of_another"
    assert f"{LIT} (hour, 0 to 23) 22" in fault.said
    # Only placed on that word, it may say the hour of this one.
    assert codes_of(read_as(d, wrote, rule)) == []


# ---- a question answered by it -----------------------------------------------------------


def answered_by(d: HeldDefinition, when: str = "", **asked) -> dict[str, int]:
    """The firings of each kiln a question that says the word is answered with."""
    term = TermKnowledge(
        term=d.term, meaning=d.words, source="document:d1", added_by="u",
        added_at=datetime(2026, 9, 1, tzinfo=UTC), held=d.model_dump(mode="json"),
    )  # fmt: skip
    spec = {
        "answerable": True,
        "measures": [
            {
                "aggregation": "count",
                "table": "pottery.firings",
                "label": "n",
                "time_column": "lit_at",
            }
        ],
        "filters": [{"definition": d.id}],
        "dimensions": [{"table": "pottery.firings", "column": "kiln_id", "label": "kiln"}],
    }
    found = answer(
        f"Such firings of each kiln{when}", POTTERY.model_copy(update={"terms": [term]}),
        client=NoModel(), model_id="m", engine=Scripted(spec | asked),
        run_sql=on_duck(POTTERY, ROWS), today=TODAY, answered=[], check=False, later=(),
    )  # fmt: skip
    assert found.status == "answered", (found.status, found.message, found.fallthrough)
    # What its rows are told by is said beside the figure.
    assert "filter.tree" in {n.code for n in found.notes}
    return {kiln: int(n) for kiln, n in found.rows}


@pytest.mark.parametrize("language", ["en", "ko", "ja"])
@pytest.mark.parametrize("what", ROWS_KEPT, ids=lambda x: x[1])
def test_a_question_that_says_the_word_is_answered_by_what_its_document_says(what, language):
    d = held(definition("Firings", ROWS_KEPT[what][language]), where(what[0]))
    of_each = f"SELECT kiln_id, COUNT(*) {OF} WHERE ({what[0]})"
    assert answered_by(d) == dict(raw(f"{of_each} GROUP BY kiln_id"))
    # Beside a period of the question's own.
    on = {"table": "pottery.firings", "column": "lit_at"}
    may = {"start": "2026-05-01", "end": "2026-05-31", "quote": "May 2026", "column": on}
    in_may = f"{LIT} >= TIMESTAMP '2026-05-01' AND {LIT} < TIMESTAMP '2026-06-01'"
    assert answered_by(d, " lit in May 2026", period=may, time_sense="period") == dict(
        raw(f"{of_each} AND {in_may} GROUP BY kiln_id")
    )
