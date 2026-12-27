"""A figure over another that two readings of a document tell a hundred apart
(core.query.document_ratios): of a share of its whole the hundred is how it is shown, and of any
other it is a part of the number. A made-up bakery and its ovens, in the three languages; what is
held is computed on rows and compared with numbers counted by hand."""

import pytest
from test_calculation_reading import definition, left_out, writes_sql
from test_query_semantics import column, join, run, snapshot, table

from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation
from core.query import document_calculation as dc
from core.query.document_ratios import (
    hundredfold,
    in_hundreds,
    last_a_hundredfold,
    made_of,
    over_another,
    share_of_its_whole,
)
from core.query.held import HeldDefinition
from core.query.spec import EXPRESSION_NODES, ColumnRef, Expression

HOURS, BAKES = "bakery.hours", "bakery.bakes"
OVENS = "bakery.ovens"
BAKERY = snapshot(
    [
        table(
            OVENS,
            [column("oven_id", "string", "identifier"), column("floor", "string", "code")],
            role="dimension",
            key_columns=["oven_id"],
            key_verified=True,
        ),
        table(
            HOURS,
            [
                column("hour_id", "string", "identifier"),
                column("oven_id", "string", "identifier"),
                column("state", "string", "code", values=["HOT", "IDLE", "CLEAN"]),
                column("gas", "double", "measure"),
            ],
            key_columns=["hour_id"],
        ),
        table(
            BAKES,
            [
                column("bake_id", "string", "identifier"),
                column("gas", "double", "measure"),
                column("flour", "double", "measure"),
                column("loaves", "bigint", "measure"),
            ],
            key_columns=["bake_id"],
        ),
    ],
    [join(HOURS, OVENS, ("oven_id", "oven_id"))],
)
ROWS = {
    OVENS: [("o1", "ground"), ("o2", "upper")],
    HOURS: [
        ("1", "o1", "HOT", 3.0),
        ("2", "o1", "HOT", 5.0),
        ("3", "o1", "IDLE", 1.0),
        ("4", "o2", "HOT", 4.0),
        ("5", "o2", "IDLE", 2.0),
        ("6", "o2", "CLEAN", 0.0),
    ],
    BAKES: [("1", 6.0, 20.0, 40), ("2", 9.0, 30.0, 60)],
}

HOT_SHARE = {
    "en": definition(
        "Hot share",
        "Hot share is the hours of HOT over the hours not of CLEAN.",
        "It is times 100.",
    ),
    "ko": definition(
        "가열 비율", "가열 비율은 HOT인 시간을 CLEAN이 아닌 시간으로 나눈다.", "100을 곱해 적는다."
    ),
    "ja": definition(
        "加熱の割合", "加熱の割合は、HOTの時間をCLEANでない時間で割る。", "100を掛けて示す。"
    ),
}
HOT = "COUNT(*) FILTER (WHERE hours.state = 'HOT')"
READY = "COUNT(*) FILTER (WHERE hours.state <> 'CLEAN')"

GAS_RATE = {
    "en": definition("Gas rate", "Gas rate is the gas over the loaves.", "It is by every 100."),
    "ko": definition("가스 사용률", "가스 사용률은 gas를 loaves로 나눈다.", "100개마다로 적는다."),
    "ja": definition("ガス使用率", "ガス使用率はgasをloavesで割る。", "100個当たりで表す。"),
}
GAS, LOAVES, FLOUR = "SUM(bakes.gas)", "SUM(bakes.loaves)", "SUM(bakes.flour)"


def over(part: str, whole: str, made: str = '"part" / "whole"') -> dict:
    """One figure over another, as a reading writes it: `made` of the two."""
    each = [("part", part), ("whole", whole), ("rate", made)]
    return {"kind": "measures", "measures": [{"label": k, "sql": v} for k, v in each]}


def of_a_row(sql: str) -> dict:
    return {"kind": "figure", "figure": sql}


def by_hundred(part: str, whole: str) -> dict:
    return over(part, whole, '100 * "part" / "whole"')


def read(d: DocumentDefinition, *records: dict) -> tuple[ReadCalculation, int]:
    """What some readings of a definition come to, and how many of them were asked for. Each says
    of its second sentence, whether it computes with it or not, that it tells how a result is
    read."""
    model = writes_sql(*(r | {"left_out": [left_out(d.quotes[1])]} for r in records))
    found = dc.read(model, "m", BAKERY, d, [d], "the catalog")
    return found, len(model.asked)


def comes_to(found: ReadCalculation) -> float:
    """The last figure of a held reading, over the bakery's rows."""
    assert found.held is not None, found
    [row] = run(BAKERY, dc.alone(HeldDefinition.model_validate(found.held)), ROWS)
    return pytest.approx(row[-1])


@pytest.mark.parametrize("lang", ["en", "ko", "ja"])
def test_a_share_one_of_two_tells_in_hundreds_is_held_as_the_part_it_is(lang):
    """2026-12-27: of a share "as a percentage" one reading of two wrote the part, 0.6, and the
    other 60, and a third the part of other rows: held by none."""
    part, hundreds = over(HOT, READY), by_hundred(HOT, READY)
    for records in ((part, hundreds), (hundreds, part)):
        found, asked = read(HOT_SHARE[lang], *records)
        assert asked == 2 and comes_to(found) == 3 / 5
    # Two that tell it in hundreds say so: it is held as they do.
    found, asked = read(HOT_SHARE[lang], hundreds, hundreds)
    assert asked == 2 and comes_to(found) == 60


@pytest.mark.parametrize(
    ("part", "whole", "value"),
    [
        # What a number of theirs adds up to, and how many things they are of.
        (HOT.replace("COUNT(*)", "SUM(hours.gas)"), "SUM(hours.gas)", 12 / 15),
        (HOT.replace("*", "DISTINCT hours.oven_id"), "COUNT(DISTINCT hours.oven_id)", 1),
        # Every hour, by its key, or those of either state.
        (HOT, "COUNT(DISTINCT hours.hour_id)", 3 / 6),
        (HOT, "COUNT(*) FILTER (WHERE hours.state IN ('HOT', 'IDLE'))", 3 / 5),
    ],
)
def test_a_share_is_the_same_figure_of_some_of_the_rows_of_its_whole(part, whole, value):
    words = "Hot share is what is HOT over all of it, or over HOT and IDLE."
    d = definition("Hot share", words, "It is times 100.")
    found, asked = read(d, by_hundred(part, whole), over(part, whole))
    assert asked == 2 and comes_to(found) == value


def test_the_average_of_one_and_none_is_a_share():
    def average(made: str) -> dict:
        of = "AVG(CASE WHEN hours.state = 'HOT' THEN 1 ELSE 0 END)"
        return {"kind": "measures", "measures": [{"label": "rate", "sql": made.format(of)}]}

    d = definition("Hot share", "Hot share is the hours of HOT over all.", "It is times 100.")
    all_hours = "COUNT(hours.*)"
    for one in (average("{}"), over(HOT, all_hours)):
        for hundreds in (average("100 * {}"), by_hundred(HOT, all_hours)):
            found, asked = read(d, hundreds, one)
            assert asked == 2 and comes_to(found) == 3 / 6


NOT_A_SHARE = [
    # Of other rows than those it is over, of more of them, of another table's, of another number.
    (HOT, "COUNT(*) FILTER (WHERE hours.state = 'IDLE')"),
    (READY, HOT),
    ("COUNT(hours.*)", HOT),
    (HOT, LOAVES),
    (GAS, FLOUR),
    # An average of some of them is no part of the average of all.
    (HOT.replace("COUNT(*)", "AVG(hours.gas)"), "AVG(hours.gas)"),
]


@pytest.mark.parametrize(("part", "whole"), NOT_A_SHARE)
def test_another_figure_over_another_is_not_the_same_a_hundred_times(part, whole):
    words = "Rate is HOT over IDLE or CLEAN, of gas, flour and loaves."
    d = definition("Rate", words, "It is for every 100.")
    one, hundreds, third = over(part, whole), by_hundred(part, whole), over(FLOUR, LOAVES)
    for records in ((one, hundreds), (hundreds, one)):
        found, asked = read(d, *records, third)
        assert (asked, found.held, found.why) == (3, None, "readings_apart")


@pytest.mark.parametrize("lang", ["en", "ko", "ja"])
def test_two_of_three_that_tell_a_figure_over_another_in_hundreds_say_it_is(lang):
    one, hundreds = over(GAS, LOAVES), by_hundred(GAS, LOAVES)
    third = by_hundred(FLOUR, LOAVES)
    for records in (
        (one, hundreds, third),
        (hundreds, one, third),
        (one, third, hundreds),
        (third, hundreds, one),
    ):
        found, asked = read(GAS_RATE[lang], *records)
        assert asked == 3 and comes_to(found) == 15.0
    # The number of each bake as well, however the hundred is written.
    each, by_each = of_a_row("bakes.gas / bakes.loaves"), of_a_row("bakes.gas * 100 / bakes.loaves")
    of_flour = of_a_row("bakes.flour / (bakes.loaves / 100)")
    found, asked = read(GAS_RATE[lang], each, by_each, of_flour)
    assert asked == 3 and found.held is not None
    kept = HeldDefinition.model_validate(found.held)
    assert kept.figure is not None and in_hundreds(kept.figure)


@pytest.mark.parametrize(
    "third",
    [
        over(FLOUR, LOAVES),  # it tells its own as the number it is
        {"kind": "measures", "measures": [{"label": "rate", "sql": f"{FLOUR} * 100"}]},
        of_a_row("bakes.flour * 100"),  # a hundred times a number that is over none
        over(FLOUR, LOAVES, '"part" * 1000 / "whole"'),
        over(FLOUR, LOAVES, '"part" / ("whole" * 100)'),
    ],
)
def test_one_of_three_alone_does_not_say_that_a_figure_is_in_hundreds(third):
    d = definition("Gas rate", "It is gas or flour over the loaves.", "It is by 100 or by 1000.")
    found, _ = read(d, over(GAS, LOAVES), by_hundred(GAS, LOAVES), third)
    assert (found.held, found.why) == (None, "readings_apart")


@pytest.mark.parametrize(
    "other",
    [
        over(HOT, READY, '"part" * 1000 / "whole"'),
        over(HOT, READY, '"part" / ("whole" * 100)'),
        over(HOT, READY, '"part" * 100 * 100 / "whole"'),
        over(HOT, READY, '100 - 100 * "part" / "whole"'),
        by_hundred(HOT, "COUNT(hours.*)"),
    ],
)
def test_a_share_is_the_same_by_a_hundred_and_by_nothing_else(other):
    d = definition("Hot share", "It is HOT, or IDLE, over not CLEAN.", "It is by 100 or by 1000.")
    third = over("COUNT(*) FILTER (WHERE hours.state = 'IDLE')", READY)
    found, asked = read(d, over(HOT, READY), other, third)
    assert (asked, found.held, found.why) == (3, None, "readings_apart")


def test_a_share_times_another_number_is_no_share():
    """What a share weighs in a score is a number of the score's, and no part of a whole."""
    d = definition("Hot weight", "It is 0.3 of HOT, or of IDLE, over not CLEAN.", "It is by 100.")
    one, hundreds = (over(HOT, READY, f'{by} * "part" / "whole"') for by in ("0.3", "0.3 * 100"))
    third = over("COUNT(*) FILTER (WHERE hours.state = 'IDLE')", READY, '0.3 * "part" / "whole"')
    found, asked = read(d, one, hundreds, third)
    assert (asked, found.held, found.why) == (3, None, "readings_apart")


def test_of_two_in_hundreds_a_hundred_times_the_other_is_none():
    d = definition("Gas rate", "It is gas or flour over the loaves.", "It is by 100.")
    twice = over(GAS, LOAVES, '100 * 100 * "part" / "whole"')
    found, asked = read(d, by_hundred(GAS, LOAVES), twice, by_hundred(FLOUR, LOAVES))
    assert (asked, found.held, found.why) == (3, None, "readings_apart")


def test_letters_two_read_as_other_numbers_make_two_readings():
    """ "Half" is a half to the one, and to the other fifty of a hundred."""
    d = definition("Gas rate", "It is half the gas over the loaves.", "It is by 100.")

    def said(half: float, part: str, by: str) -> dict:
        wrote = over(part, LOAVES, f'{by} * "part" / "whole"')
        return wrote | {"numbers": [{"words": "half", "value": half}]}

    for half, value in ((0.5, 7.5), (50, None)):
        third = said(0.5, FLOUR, "0.5 * 100")
        found, asked = read(d, said(0.5, GAS, "0.5"), said(half, GAS, "0.5 * 100"), third)
        assert asked == 3 and (value is None) == (found.why == "readings_apart")
        assert value is None or comes_to(found) == value


def test_a_sum_and_the_same_sum_in_a_smaller_unit_are_two():
    """Nothing is over anything in them: a hundred times a sum is another sum."""
    d = definition("Used up", "It is the gas and the flour of the bakes.", "1 is 100 of a less.")
    both = f"({GAS} + {FLOUR})"
    one, hundred, third = (
        {"kind": "measures", "measures": [{"label": "used", "sql": sql}]}
        for sql in (both, f"{both} * 100", f"({FLOUR} + {FLOUR}) * 100")
    )
    found, asked = read(d, one, hundred, third)
    assert (asked, found.held, found.why) == (3, None, "readings_apart")


def test_the_hundred_of_a_figure_is_the_one_above_its_line():
    def last(made: str) -> tuple[bool, bool]:
        d = definition("Rate", "Rate is the gas over the loaves.", "It is by 100 or 1000, less 1.")
        said = {"says_how": d.quotes[0], "left_out": [left_out(d.quotes[1])]}
        found = dc.held_to_words(BAKERY, d, [], over(GAS, LOAVES, made) | said)
        assert isinstance(found, ReadCalculation) and found.held, found
        of = made_of(HeldDefinition.model_validate(found.held).measures)
        return in_hundreds(of), over_another(of)

    above = ('100 * "part" / "whole"', '"part" / "whole" * 100', '"part" / ("whole" / 100)')
    assert [last(x) for x in above] == [(True, True)] * 3
    others = ('"part" / "whole"', '"part" / ("whole" * 100)', '"part" * 1000 / "whole"')
    assert [last(x) for x in others] == [(False, True)] * 3
    assert last('"part" * 100') == (True, False)
    assert last('"part" / "whole" - 1') == (False, False)


def test_a_formula_as_long_as_one_may_be_is_told_in_no_hundreds():
    long = '"part" / "whole"' + ' + "part"' * 30
    d = definition("Rate", "Rate is the gas over the loaves, and the gas again.")
    wrote = over(GAS, LOAVES, long) | {"says_how": d.quotes[0]}
    found = dc.held_to_words(BAKERY, d, [], wrote)
    assert isinstance(found, ReadCalculation) and found.held, found
    measures = HeldDefinition.model_validate(found.held).measures
    assert last_a_hundredfold(measures) is None and not share_of_its_whole(measures)
    long = Expression(column=ColumnRef(table=BAKES, column="gas"))
    while long.size() + 2 <= EXPRESSION_NODES:
        assert hundredfold(long) is not None
        long = Expression(op="+", left=long, right=Expression(number=1))
    assert hundredfold(long) is None
