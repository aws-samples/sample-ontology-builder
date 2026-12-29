"""A document's words told by what each thing's rows come to where not every thing has to pass each
limit, and where a thing is told anew each month (core.query.document_things): either of two numbers
that are enough, classes told by such numbers, and words of a thing's one month (Record.anew). And
what was so of a thing on a day, which a table of what is so now says nothing of (Record.on_a_day).
In the three languages; every number counted by hand (test_plan_thing_rows). Synthetic data."""

import json

import pytest
from figure_sql import OF_NO_MONTH, held_to_words
from test_calculation_things import Writes, concept, defined, kept
from test_plan_thing_rows import APRIL, HUTS, KNOWN, MARCH, STAYS, day
from test_plan_thing_rows import ROWS as OF_HUTS
from test_query_semantics import column, join, run, table

from core.documents.definition_rules import Rule
from core.documents.given_rules import tables_read
from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation, within_view
from core.knowledge.model import ValueLabel
from core.query import document_calculation as dc
from core.query.definition_meaning import compared, forms_of
from core.query.held import HeldDefinition
from core.query.written_sql import Reader

SWEEPS, CANDLES, NIGHTS = "alp.sweeps", "alp.candles", "alp.hut_nights"
MEANS = {
    "paid": {"y": ValueLabel(meaning="paid"), "n": ValueLabel(meaning="not paid")},
    "boarded": {"y": ValueLabel(meaning="boarded up"), "n": ValueLabel(meaning="not boarded up")},
}


def of_huts(id_: str, *more, **extra):
    """A table of what each hut has, a row each."""
    own = [column("id", "bigint", "identifier"), column("hut_id", "bigint", "identifier")]
    return table(id_, [*own, *more], **{"key_columns": ["id"], "key_verified": True} | extra)


def yes_or_no(name: str):
    return column(name, "string", "code", value_labels=MEANS[name])


LODGE = KNOWN.model_copy(
    update={
        "tables": [
            t.model_copy(
                update={
                    "label": t.name.capitalize(),
                    "columns": [
                        *(yes_or_no(c.name) if c.name in MEANS else c for c in t.columns),
                        *([yes_or_no("boarded")] if t.id == HUTS else []),
                    ],
                }
            )
            for t in KNOWN.tables
        ]
        + [
            of_huts(
                SWEEPS,
                column("asked_on", "date", "time", label="Asked on"),
                column("swept_on", "date", "time", label="Swept on"),
                label="Sweeps",
            ),
            of_huts(CANDLES, column("length", "bigint", "measure"), label="Candles"),
            of_huts(
                NIGHTS,
                column("night", "date", "time", label="Night"),
                yes_or_no("boarded"),
                label="Hut nights",
                role="snapshot",
                time_character="periodic",
                grain_columns=["night", "hut_id"],
            ),
        ],
        "joins": [
            j.model_copy(update={"parent_unique": True, "coverage": 1.0})
            for j in (
                *KNOWN.joins,
                *(join(t, HUTS, ("hut_id", "id")) for t in (SWEEPS, CANDLES, NIGHTS)),
            )
        ],
        "concepts": [
            concept(
                "Hut",
                "산장",
                "山小屋",
                f"{HUTS}.id",
                *(f"{t}.hut_id" for t in (STAYS, SWEEPS, CANDLES, NIGHTS)),
            )
        ],
    }
)
ROWS = OF_HUTS | {
    HUTS: [(*row, "y" if row[0] in (2, 3) else "n") for row in OF_HUTS[HUTS]],
    # Hut 1 was swept twice in March, hut 2 once in March and once in April.
    SWEEPS: [
        (1, 1, day(MARCH, 1), day(MARCH, 4)),
        (2, 1, day(MARCH, 9), day(MARCH, 30)),
        (3, 2, day(MARCH, 2), day(MARCH, 6)),
        (4, 2, day(MARCH, 28), day(APRIL, 2)),
    ],
    CANDLES: [(1, 1, 9), (2, 1, 7)],
    NIGHTS: [(1, 1, day(MARCH, 1), "n")],
}
# The same with the day each hut was opened.
OPENED = LODGE.model_copy(
    update={
        "tables": [
            t.model_copy(update={"columns": [*t.columns, column("opened", "date", "time")]})
            if t.id == HUTS
            else t
            for t in LODGE.tables
        ]
    }
)
LANGUAGES = pytest.mark.parametrize("language", ["en", "ko", "ja"])
# What a reading that writes the same again has answered: this, and that classes a row may be two
# of are looked at in the order the words name them.
SAID_AGAIN = OF_NO_MONTH | {"classes: in turn"}


def read_as(d: DocumentDefinition, wrote: dict, *rules: Rule, answered=SAID_AGAIN, view=LODGE):
    return held_to_words(view, d, [], wrote, rules, None, answered)


def held(d: DocumentDefinition, wrote: dict, *rules: Rule, **more) -> HeldDefinition:
    found = read_as(d, wrote, *rules, **more)
    assert isinstance(found, ReadCalculation) and found.held, found
    return HeldDefinition.model_validate(found.held)


def not_held(d: DocumentDefinition, wrote: dict, *rules: Rule, **more) -> tuple:
    """Why a definition is not held, and what it lacks."""
    found = read_as(d, wrote, *rules, **more)
    assert isinstance(found, ReadCalculation) and found.held is None, found
    return found.why, [(x.name, x.why) for x in found.lacks]


def faults(d: DocumentDefinition, wrote: dict, *rules: Rule, **more) -> list[str]:
    found = read_as(d, wrote, *rules, **more)
    assert isinstance(found, list), found
    return [f.code for f in found]


def numbers(d: HeldDefinition, view=LODGE) -> list[tuple]:
    """What it computes of the rows, by itself."""
    return sorted(run(view, dc.alone(d), ROWS), key=str)


def nights(aggregate: str) -> str:
    return f"EACH(stays.hut_id, {aggregate})"


# ---- one of two limits that are enough ----------------------------------------------------

LIVELY = {
    "en": defined(
        "Lively hut", "A hut is lively with 4 stays or more, or with 10 beds or more in all."
    ),
    "ko": defined(
        "활기찬 산장",
        "묵은 것이 4번 이상이거나 이불이 모두 10채 이상인 산장을 활기찬 산장이라고 한다.",
    ),
    "ja": defined(
        "陽気な山小屋",
        "泊まりが4回以上、または布団が合わせて10組以上の山小屋を陽気な山小屋とする。",
    ),
}
FOUR, TEN = f"{nights('COUNT(*)')} >= 4", f"{nights('SUM(stays.beds)')} >= 10"
EITHER = f"{FOUR} OR {TEN}"
TWICE = f"{nights('COUNT(stays.beds)')} >= 2"


@LANGUAGES
def test_a_word_of_either_of_two_numbers_is_held_as_one_of_two(language):
    """Four stays: hut 1. Ten beds: huts 1 and 3."""
    found = held(LIVELY[language], kept(EITHER))
    assert (found.table, found.rows_in, found.anew) == (HUTS, [], None)
    assert found.condition is not None and len(found.condition.any_of) == 2
    first, second = (x.thing_rows for x in found.condition.any_of)
    assert {(r.table, r.subject, r.within) for r in (first, second)} == {(STAYS, HUTS, "question")}
    assert (first.having.aggregation, second.having.column) == ("count", "beds")
    assert numbers(found) == [(2,)]


def test_a_number_every_thing_has_to_pass_is_beside_the_one_of_two():
    d = defined(
        "Lively hut",
        "A hut of 2 stays or more, that has 4 or more of them or stands on the side called south.",
    )
    either = "huts.side = 'south'"
    found = held(d, kept(f"{nights('COUNT(*)')} >= 2 AND ({FOUR} OR {either})"))
    [every] = found.rows_in
    assert every.having is not None and every.having.value == 2
    column_, leaf = (found.condition.any_of[n] for n in (1, 0))
    assert column_.column == "side" and leaf.thing_rows.having.value == 4
    assert numbers(found) == [(2,)]  # huts 1 and 2: hut 5, in the south too, has none
    # Not one of the two: a hut of no stays is one, whose beds come to nothing.
    quiet = defined("Quiet hut", "A hut that has neither 4 stays or more nor stands in the south.")
    found = held(quiet, kept(f"NOT ({FOUR} OR {either})"))
    assert found.rows_in == [] and numbers(found) == [(2,)]  # huts 3 and 4


@pytest.mark.parametrize(
    ("one", "other", "same"),
    [
        (EITHER, f"{TEN} OR {FOUR}", True),
        (EITHER, f"{EITHER.replace('>= 4', '> 3')}", True),
        (
            EITHER,
            EITHER.replace("stays.hut_id", "huts.id").replace("COUNT(*)", "COUNT(stays.*)"),
            True,
        ),
        (
            f"{nights('COUNT(*)')} BETWEEN 3 AND 4 OR {TEN}",
            f"({nights('COUNT(*)')} > 2 AND {nights('COUNT(*)')} < 5) OR {TEN}",
            True,
        ),
        (EITHER, EITHER.replace(">= 4", ">= 3"), False),
        (EITHER, EITHER.replace(">= 10", "> 10"), False),
        (EITHER, EITHER.replace("SUM", "MAX"), False),
        (EITHER, f"{FOUR} AND {TEN}", False),
        (EITHER, FOUR, False),
        (f"{FOUR} AND {TWICE}", f"NOT (NOT ({FOUR}) OR NOT ({TWICE}))", True),
        # Of stays that say no beds there is no number of them, neither ten nor fewer.
        (f"{FOUR} AND {TEN}", f"NOT (NOT ({FOUR}) OR NOT ({TEN}))", False),
        (EITHER, f"{FOUR} OR huts.side = 'south'", False),
    ],
)
def test_two_readings_of_such_a_word_are_one_where_they_keep_the_same_things(one, other, same):
    said = "It takes 2, 3, 4, 5 or 10 of them."
    d = defined("Tried hut", "A hut in the south by its stays and by the beds of these.", said)
    whole = {"left_out": [{"quote": said, "why": "note"}]}
    a, b = (held(d, kept(sql, **whole)) for sql in (one, other))
    assert dc.alike(LODGE, a, b) is dc.alike(LODGE, b, a) is same


def test_of_two_alike_the_one_that_says_less_of_the_days_is_held():
    """That every stay counts, whenever it is of, one of the two readings says for the words."""
    said = "A hut that so far has 4 stays or more, or 10 beds or more."
    d = defined("Lively hut", said)
    ever = EITHER.replace("COUNT(*)", "COUNT(*), 'so far'").replace("beds)", "beds), 'so far'")
    first = ever.replace("beds), 'so far'", "beds)")
    second = ever.replace("COUNT(*), 'so far'", "COUNT(*)")
    a, b, c, e = (held(d, kept(sql)) for sql in (EITHER, ever, first, second))
    assert all(dc.alike(LODGE, x, y) for x, y in ((a, b), (b, a), (a, c), (e, b)))
    # Each says it of another number: which of them it is told of is not known.
    assert not dc.alike(LODGE, c, e) and not dc.alike(LODGE, e, c)
    for records in ((ever, ever, EITHER), (EITHER, EITHER, ever)):
        found = dc.read(Writes(*map(kept, records)), "m", LODGE, d, [d], "the catalog")
        assert found.held == a.model_dump(mode="json", exclude_defaults=False) or found.held


def test_the_words_two_documents_say_it_in_mean_one_thing_where_they_keep_the_same_things():
    def meant(sql: str):
        d = LIVELY["en"]
        d = d.model_copy(update={"calculation": read_as(d, kept(sql))})
        return forms_of(LODGE, [d], [d])

    one, other = meant(EITHER), meant(f"{TEN} OR {FOUR}")
    assert [f.kind for f in one] == ["held"] and compared(LODGE, one, other) == "same"
    assert compared(LODGE, one, meant(f"{FOUR} AND {TEN}")) == "apart"


# ---- classes ------------------------------------------------------------------------------

MOOD = {
    "en": defined(
        "Mood",
        "A hut of fewer than 2 stays is few; one of which 50% or more of the stays are paid "
        "is good; every other hut is poor.",
    ),
    "ko": defined(
        "분위기",
        "묵은 것이 2번 미만인 산장은 한산, 묵은 것 가운데 50% 이상이 paid인 산장은 좋음, "
        "나머지 산장은 모두 나쁨으로 한다.",
    ),
    "ja": defined(
        "雰囲気",
        "泊まりが2回未満の山小屋は静か、泊まりの50%以上がpaidの山小屋は良い、"
        "残りの山小屋はすべて悪いとする。",
    ),
}
NAMES = {
    "en": ("few", "good", "poor", "every other hut is poor"),
    "ko": ("한산", "좋음", "나쁨", "나머지 산장은 모두 나쁨으로 한다"),
    "ja": ("静か", "良い", "悪い", "残りの山小屋はすべて悪いとする"),
}
IS_PAID = [{"table": "stays", "column": "paid", "value": "y", "words": "paid"}]
SHARE = nights("COUNT(*) FILTER (WHERE stays.paid = 'y') / COUNT(*)")


def moods(language: str, **more) -> dict:
    few, good, poor, rest = NAMES[language]
    each = [
        {"name": few, "condition": f"{nights('COUNT(*)')} < 2"},
        {"name": good, "condition": f"{SHARE} >= 0.5"},
        {"name": poor, "rest": rest},
    ]
    return {"kind": "classes", "classes": each, "codes": IS_PAID, **more}


@LANGUAGES
def test_classes_are_told_by_what_the_rows_of_each_thing_come_to(language):
    """Huts 3 (one stay), 4 and 5 (none) are of few; of hut 1's stays half are paid, of hut 2's a
    third."""
    found = held(MOOD[language], moods(language))
    few, good, poor, _ = NAMES[language]
    assert (found.kind, found.table, found.anew) == ("classes", HUTS, None)
    assert sorted(numbers(found)) == sorted([(few, 3), (good, 1), (poor, 1)])
    # One of them by a column of the thing itself: the others are still told of each hut.
    beside = moods(language)
    beside["classes"][0] = {"name": few, "condition": "huts.side = 'south'"}
    [unused] = {*faults(MOOD[language], beside)} - {"value_invented", "value_unsaid"}
    assert unused == "number_unused"


def test_what_the_rows_of_classes_are_gathered_by_the_words_name():
    d = defined("Mood", "Those of fewer than 2 stays are few; every other one is poor.")
    each = moods("en")["classes"]
    wrote = {"kind": "classes", "classes": [each[0], each[2] | {"rest": "every other one is poor"}]}
    # A stay is of a hut and of nothing else: of what they are told needs no name.
    assert held(d, wrote).table == HUTS
    other = json.loads(json.dumps(wrote).replace("stays.hut_id", "stays.paid"))
    assert faults(d, other) == ["thing_unsaid"]


# ---- told anew each month -----------------------------------------------------------------

EACH_MONTH = {
    "en": "The mood of a hut is told anew each month by the stays of that month.",
    "ko": "산장의 분위기는 달마다 그달에 묵은 것으로 새로 정한다.",
    "ja": "山小屋の雰囲気は月ごとに、その月の泊まりで新しく決める。",
}
BY_MONTH = {"each": "month", "dates": ["stays.slept_on"]}


def monthly(language: str) -> DocumentDefinition:
    d = MOOD[language]
    return defined(d.word, *d.quotes, EACH_MONTH[language])


@LANGUAGES
def test_a_word_told_anew_each_month_is_of_the_rows_of_that_month(language):
    """In March hut 1 had three stays, two of them paid, and hut 2 one; in April one and two,
    neither paid. Of no month are the two of no day, and in no class one of no hut."""
    wrote = moods(language, anew={"quote": EACH_MONTH[language], **BY_MONTH})
    found = held(monthly(language), wrote)
    few, good, poor, _ = NAMES[language]
    assert (found.table, found.anew) == (HUTS, "month")
    each = [(r.table, r.date, r.grain, r.after, r.within) for r in found.of_things()]
    assert each == [(STAYS, "slept_on", "month", 0, "question")] * 2
    march, april = day(MARCH, 1), day(APRIL, 1)
    assert numbers(found) == sorted(
        [
            (march, few, 1),
            (march, good, 3),
            (march, None, 1),
            (april, few, 1),
            (april, poor, 2),
            (None, None, 2),
        ],
        key=str,
    )
    # A rule that says so says it as well, whatever else becomes of it.
    rule = Rule(EACH_MONTH[language], EACH_MONTH[language])
    for use in ("computed", "asked"):
        by_rule = wrote | {"rules": [{"n": 1, "use": use}]}
        assert held(MOOD[language], by_rule, rule).anew == "month"
    # Not of a month, it is another definition.
    other = held(monthly(language), moods(language))
    assert not dc.alike(LODGE, found, other) and not dc.alike(LODGE, other, found)


def test_every_limit_of_one_told_anew_is_a_condition_of_the_row():
    d = defined(
        "Full hut", "A hut of the south is full in a month of 2 stays or more, and of over 5 beds."
    )
    said = {"quote": "in a month of 2 stays or more", **BY_MONTH}
    two, five = f"{nights('COUNT(*)')} >= 2", f"{nights('SUM(stays.beds)')} > 5"
    found = held(d, kept(f"huts.side = 'south' AND {two} AND {five}", anew=said))
    assert found.rows_in == [] and found.anew == "month" and found.table == HUTS
    own, *each = found.condition.all_of
    assert own.column == "side" and [x.thing_rows.grain for x in each] == ["month", "month"]
    # Hut 2 in April, of its two stays: six beds.
    assert [n for *_, n in numbers(found) if n] == [2]
    alone = defined("Full hut", "A hut is full in a month of 2 stays or more.")
    found = held(alone, kept(two, anew=said))
    # (Of no month a stay of no day is, whichever its hut's others are.)
    assert found.rows_in == [] and [n for *_, n in numbers(found)] == [None, 3, 2]


def test_whether_it_is_told_anew_each_month_is_asked_once():
    """The words are one definition of every day's stays, and another of each month's."""
    d, wrote = LIVELY["en"], kept(EITHER)
    [asked] = read_as(d, wrote, answered=frozenset())
    assert asked.code == "anew_unsaid" and asked.asks == OF_NO_MONTH
    assert FOUR.removesuffix(" >= 4") in asked.said and "`anew`" in asked.said
    # Each of the two readings is asked it, and writes the same again.
    model = Writes(*[wrote] * 4)
    found = dc.read(model, "m", LODGE, d, [d], "the catalog")
    assert found.held is not None and not model.records
    # That there is one, or none, is no number; and one that says every row counts has said it.
    for sql, said in (
        ("COUNT(*)) > 0", "A hut that has a stay."),
        ("COUNT(*)) = 0", "A hut that has no stay."),
        ("COUNT(*), 'since it was built') >= 4", "A hut of 4 stays or more since it was built."),
    ):
        one = kept(f"EACH(stays.hut_id, {sql}")
        assert isinstance(read_as(defined("Hut", said), one, answered=frozenset()), ReadCalculation)


RECENT = {
    "en": defined("Lively hut", "A hut is lively with 2 stays or more in the last 5 months."),
    "ko": defined("활기찬 산장", "지난 5달 동안 2번 이상 묵은 산장을 활기찬 산장이라고 한다."),
    "ja": defined("陽気な山小屋", "この5か月に泊まりが2回以上あった山小屋を陽気な山小屋という。"),
}
SINCE = "stays.slept_on >= CURRENT_DATE - INTERVAL '5' MONTH"


def stays_of(rows: str) -> str:
    """The huts with two stays or more among some of their rows."""
    return f"{nights(f'COUNT(stays.*) FILTER (WHERE {rows})')} >= 2"


@LANGUAGES
def test_a_number_that_says_its_days_is_not_asked_of_which_rows_it_is(language):
    """The words have said it. A reading asked of it all the same left its days out."""
    d, wrote = RECENT[language], kept(stays_of(SINCE))
    assert isinstance(read_as(d, wrote, answered=frozenset()), ReadCalculation)
    model = Writes(wrote, wrote)
    found = dc.read(model, "m", LODGE, d, [d], "the catalog")
    assert found.held is not None and not model.records


@pytest.mark.parametrize(
    ("rows", "says"),
    [
        ("stays.slept_on >= DATE_TRUNC('month', CURRENT_DATE) - INTERVAL '5' MONTH", True),
        ("DATE_DIFF('month', stays.slept_on, CURRENT_DATE) < 5", True),
        ("DATE_DIFF('day', stays.slept_on, CURRENT_DATE) <= 5", True),
        ("stays.slept_on = CURRENT_DATE", True),
        ("DATE_TRUNC('month', stays.slept_on) = DATE_TRUNC('month', CURRENT_DATE)", True),
        ("stays.slept_on >= DATE '2031-05-02'", True),
        ("stays.slept_on BETWEEN DATE '2031-05-02' AND DATE '2031-05-05'", True),
        ("YEAR(stays.slept_on) = 2031", True),
        # How far back they go is open: until today, of a month of every year, and of the hut's
        # own day, no stay's.
        ("stays.slept_on < CURRENT_DATE", False),
        ("stays.slept_on <= DATE '2031-05-02'", False),
        ("MONTH(stays.slept_on) = 5", False),
        ("stays.beds >= 5", False),
        ("huts.opened >= CURRENT_DATE - INTERVAL '5' MONTH", False),
        (f"{SINCE} OR stays.paid = 'y'", False),
    ],
)
def test_which_days_a_number_says_its_rows_are_of(rows, says):
    [limit] = Reader(OPENED).things(stays_of(rows))[1]
    assert dc._says_its_days(limit) is says


def test_every_part_of_a_number_says_its_days():
    """A share of the recent stays among all of a hut's is of which stays it had in all."""
    recent, all_ = f"COUNT(stays.*) FILTER (WHERE {SINCE})", "COUNT(stays.*)"
    for sql, says in ((f"{recent} / {all_}", False), (f"{recent} / {recent}", True)):
        [limit] = Reader(OPENED).things(f"{nights(sql)} >= 0.5")[1]
        assert dc._says_its_days(limit) is says


def full(quote: str, **said) -> dict:
    return kept(f"{nights('COUNT(*)')} >= 2", anew={"quote": quote, **BY_MONTH | said})


FULL = defined("Full hut", "A hut is full in a month of 2 stays or more.")


def test_what_is_said_of_a_month_is_held_to_the_words():
    said = "in a month of 2 stays or more"
    assert held(FULL, full(said)).anew == "month"
    assert faults(FULL, full("each month anew")) == ["misquoted"]
    assert faults(FULL, full("")) == ["misquoted"]
    both = full(said)
    both["condition"] = both["condition"].replace("COUNT(*)", "COUNT(*), 'in a month'")
    assert faults(FULL, both) == ["anew_ever"]
    # What no EACH tells is a month's by the question's own days.
    south = defined("South hut", "A hut of the south, in a month.")
    alone = kept("huts.side = 'south'", anew={"quote": "in a month", **BY_MONTH})
    assert faults(south, alone) == ["anew_of_none"]
    total = {"kind": "measures", "measures": [{"label": "n", "sql": "COUNT(stays.*)"}]}
    stays = defined("Stays", "The stays in a month.")
    assert faults(stays, total | {"anew": {"quote": "in a month", **BY_MONTH}}) == ["anew_of_none"]


def test_a_key_of_no_form_is_told_only_where_it_says_something():
    """A reading wrote beside the date the clause that names it, "" where the words name none, and
    two of its turns went on that (2026-12-29)."""
    said, two = "in a month of 2 stays or more", {"n": 1, "use": "asked", "quote": ""}
    whole = held(FULL, full(said))
    for nothing in ("", None, [], {}):
        assert held(FULL, full(said, dates_note=nothing)) == whole
        assert held(FULL, full(said) | {"note": nothing}) == whole
        beside = {"rules": [two | {"why": nothing}]}
        assert held(FULL, full(said) | beside, Rule("Two at a time are two.")) == whole
    for more in ({"note": "x"}, {"note": 0}, {"note": False}, {"note": "", "of": "x"}):
        assert faults(FULL, full(said) | more) == ["form"], more


@pytest.mark.parametrize("each", ["quarter", "year"])
def test_a_quarter_of_a_things_rows_is_no_calculation_yet(each):
    d = defined("Full hut", f"A hut is full in a {each} of 2 stays or more.")
    said = f"in a {each} of 2 stays or more"
    assert not_held(d, full(said, each=each)) == ("open", [(said, "operation")])


def test_the_month_a_row_is_of_is_told_by_a_date_of_its_own():
    said = "in a month of 2 candles or more"
    bright = defined("Bright hut", f"A hut is bright {said}.")
    wrote = kept("EACH(candles.hut_id, COUNT(*)) >= 2", anew={"quote": said, "each": "month"})
    for dates in ([], ["candles.length"]):
        wrote["anew"] = {**wrote["anew"], "dates": dates}
        if dates:
            assert faults(bright, wrote) == ["anew_undated"]
        else:
            assert not_held(bright, wrote) == ("open", [(said, "operation")])
    # The one date the rows have is theirs, named or not; another table's is none of theirs.
    said = "in a month of 2 stays or more"
    assert held(FULL, full(said, dates=[])) == held(FULL, full(said))
    for name in ("huts.built_on", "stays.beds", "stays.no_such"):
        assert faults(FULL, full(said, dates=[name])) == ["anew_undated"]


def swept(d: DocumentDefinition, *dates: str) -> dict:
    said = {"quote": "in a month", "each": "month", "dates": [f"sweeps.{x}" for x in dates]}
    return kept("EACH(sweeps.hut_id, COUNT(*)) >= 2", anew=said)


def test_of_several_dates_the_words_name_the_one_that_says_the_month():
    """Swept twice in March, hut 1; by the day it was asked for hut 2 is one too."""
    tidy = defined("Tidy hut", "A hut is tidy in a month of 2 sweeps or more.")
    [several] = read_as(tidy, swept(tidy))
    assert several.code == "anew_undated" and "asked_on, swept_on" in several.said
    [untold] = read_as(tidy, swept(tidy, "swept_on"))
    assert untold.code == "anew_date" and "asked_on" in untold.said and untold.asks
    again = held(tidy, swept(tidy, "swept_on"), answered=SAID_AGAIN | untold.asks)
    # By its name in the words it is told at once, and the other one is not.
    named = defined(
        "Tidy hut", "A hut is tidy in a month of 2 sweeps or more, by the day Swept on."
    )
    assert held(named, swept(named, "swept_on")).of_things() == again.of_things()
    assert faults(named, swept(named, "asked_on")) == ["anew_date"]
    assert numbers(again) == [(day(MARCH, 1), 2), (day(APRIL, 1), 0)]


def test_a_date_kept_from_a_person_keeps_the_definition_from_them():
    d = monthly("en")
    wrote = moods("en", anew={"quote": EACH_MONTH["en"], **BY_MONTH})
    read = d.model_copy(update={"calculation": read_as(d, wrote)})
    assert tables_read(read) == {HUTS, STAYS} and within_view(LODGE, read)
    for hidden in ("slept_on", "hut_id", "paid"):
        tables = [
            t.model_copy(update={"columns": [c for c in t.columns if c.name != hidden]})
            for t in LODGE.tables
        ]
        seen = within_view(LODGE.model_copy(update={"tables": tables}), read)
        assert seen is (hidden == "hut_id"), hidden
    without = [t for t in LODGE.tables if t.id != STAYS]
    assert not within_view(LODGE.model_copy(update={"tables": without}), read)


# ---- what was so on a day -----------------------------------------------------------------

SHUT = {
    "en": ("Winter hut", "A hut that is boarded on the first night of winter."),
    "ko": ("겨울 산장", "겨울의 첫 밤에 boarded인 산장이다."),
    "ja": ("冬の山小屋", "冬の最初の夜にboardedの山小屋である。"),
}
THAT_NIGHT = {"en": "on the first night of winter", "ko": "겨울의 첫 밤에", "ja": "冬の最初の夜に"}


def boarded(language: str, of: str = "huts", **more) -> dict:
    code = {"table": of, "column": "boarded", "value": "y", "words": "boarded"}
    said = {"on_a_day": THAT_NIGHT[language], **more}
    return kept(f"{of}.boarded = 'y'", codes=[code], **said)


@LANGUAGES
def test_what_was_so_on_a_day_is_not_what_is_so_now(language):
    d = defined(*SHUT[language])
    lacks = [(THAT_NIGHT[language], "operation")]
    assert not_held(d, boarded(language)) == ("on_a_day", lacks)
    assert faults(d, boarded(language, on_a_day="last winter")) == ["misquoted"]
    # One reading that finds it is enough: another held today's.
    model = Writes(boarded(language), boarded(language, on_a_day=None))
    found = dc.read(model, "m", LODGE, d, [d], "the catalog")
    assert (found.held, found.why, len(model.records)) == (None, "on_a_day", 1)


def test_a_table_of_every_day_says_what_was_so_on_one():
    d = defined(*SHUT["en"])
    [asked] = read_as(d, boarded("en", "hut_nights"))
    assert asked.code == "day_by_day" and "hut_nights.night" in asked.said and asked.asks
    again = read_as(d, boarded("en", "hut_nights"), answered=SAID_AGAIN | asked.asks)
    assert isinstance(again, ReadCalculation) and again.why == "on_a_day"
    # Which day is the question's to say.
    assert held(d, boarded("en", "hut_nights", on_a_day=None)).table == NIGHTS
