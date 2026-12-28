"""A figure over another that two readings of a document tell a hundred apart
(core.query.document_ratios): of a share of its whole the hundred is how it is shown, and of any
other it is a part of the number. And a figure over itself, which is none. A made-up bakery and
its ovens, in the three languages; what is held is computed on rows and compared with numbers
counted by hand."""

import pytest
from figure_sql import OF_NO_MONTH
from test_calculation_reading import (
    TO_LEFT,
    TO_MET,
    definition,
    left_out,
    met_so_far,
    writes_sql,
)
from test_calculation_things import concept
from test_query_semantics import column, join, run, snapshot, table

from core.documents.definition_rules import Rule
from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation
from core.query import document_calculation as dc
from core.query.document_ratios import (
    hundredfold,
    in_hundreds,
    last_a_hundredfold,
    made_of,
    number_over_itself,
    over_another,
    over_itself,
    share_of_its_whole,
)
from core.query.held import HeldDefinition
from core.query.spec import (
    EXPRESSION_NODES,
    Case,
    CaseBranch,
    ColumnRef,
    Condition,
    ConditionTree,
    Derived,
    Expression,
    Measure,
)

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


def read(
    d: DocumentDefinition, *records: dict, rules: tuple[Rule, ...] = ()
) -> tuple[ReadCalculation, int]:
    """What some readings of a definition come to, and how many of them were asked for. Each says
    of its second sentence, whether it computes with it or not, that it tells how a result is
    read."""
    model = writes_sql(*(r | {"left_out": [left_out(d.quotes[1])]} for r in records))
    found = dc.read(model, "m", BAKERY, d, [d], "the catalog", rules)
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


@pytest.mark.parametrize("lang", ["en", "ko", "ja"])
def test_what_the_third_of_them_is_computed_by_is_what_all_three_are_held_by(lang):
    """That the figure is in hundreds is held by its reading too: who may not read what says so is
    not given the figure. Nor is a rule left to the question where one of the three does not say
    so."""
    notice = Rule("What is burnt is told by every 100.", of="Notice.pdf")
    safe = Rule("What was burnt in a week is shown in the hall.", of="Hall.pdf")

    def says(made: dict, *each: str) -> dict:
        return made | {"rules": [{"n": n, "use": use} for n, use in enumerate(each, 1)]}

    of_flour = by_hundred(FLOUR, LOAVES)
    records = (
        says(over(GAS, LOAVES), "unchanged", "asked"),
        says(by_hundred(GAS, LOAVES), "unchanged", "asked"),
    )
    for third, held_by in (
        (says(of_flour, "computed", "asked"), ([1], [2])),
        (says(of_flour, "unchanged", "unchanged"), ([], [])),
    ):
        found, asked = read(GAS_RATE[lang], *records, third, rules=(notice, safe))
        assert asked == 3 and comes_to(found) == 15.0
        assert (found.carried, found.asked) == held_by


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


FLOOR_SHARE = {
    "en": definition(
        "Floor share", "Floor share is the hours of a floor over all hours.", "It is times 100."
    ),
    "ko": definition("층별 몫", "층별 몫은 한 층의 시간을 모든 시간으로 나눈다.", "100을 곱한다."),
    "ja": definition("階の割合", "階の割合は、ある階の時間を全ての時間で割る。", "100を掛ける。"),
}
ALL_HOURS = "COUNT(hours.*)"


def told_over_itself(d: DocumentDefinition, wrote: dict, view=BAKERY) -> bool:
    """Whether a reading is told that a number of it is one over itself, and nothing else."""
    said = {"says_how": d.quotes[0], "left_out": [left_out(q) for q in d.quotes[1:]]}
    found = dc.held_to_words(view, d, [], wrote | said, answered=OF_NO_MONTH)
    told = [f.code for f in found] if isinstance(found, list) else []
    assert told in ([], ["over_itself"]), found
    return bool(told)


@pytest.mark.parametrize("lang", ["en", "ko", "ja"])
def test_a_number_over_itself_is_told_back_and_not_held(lang):
    """2026-12-27: the members of a group over all members was written twice as the members over
    the members, each side by a name of its own: held, and a hundred for every group."""
    d, itself = FLOOR_SHARE[lang], by_hundred("COUNT(DISTINCT hours.hour_id)", ALL_HOURS)
    # Each of two readings is told so once, and writes the same again.
    found, asked = read(d, *[itself] * 4)
    assert (asked, found.held, found.why) == (4, None, "over_itself")
    assert found.detail[0].startswith("rate is a number over itself")
    # Told so, a reading says what the words leave to a question.
    floor = {"name": "floor", "why": "other", "asks": "Which floor?"}
    found, asked = read(d, itself, itself | {"missing": [floor]})
    assert (asked, found.held, found.why) == (2, None, "open")
    assert [x.name for x in found.lacks] == ["floor"]


@pytest.mark.parametrize(
    "wrote",
    [
        over(ALL_HOURS, ALL_HOURS),
        over(HOT, "COUNT(*) FILTER (WHERE hours.state IN ('HOT') AND hours.state <> 'CLEAN')"),
        over("SUM(hours.gas)", "SUM(CASE WHEN hours.gas >= 0 THEN hours.gas ELSE hours.gas END)"),
        # What is multiplied and divided by the same, or stands within a longer formula.
        over(HOT, READY, '("part" * "whole") / ("whole" * "part")'),
        over(HOT, READY, '"part" * ("whole" / "whole")'),
        over(HOT, READY, '"part" / ("part" / "whole") / "whole"'),
        of_a_row("hours.gas / hours.gas"),
        of_a_row("hours.gas + 100 * hours.gas / (hours.gas * 2)"),
    ],
)
def test_one_number_stands_over_itself_however_it_is_written(wrote):
    d = definition("Rate", "Rate is HOT over HOT, not CLEAN: gas over gas.", "By 2, 0 or 100.")
    assert told_over_itself(d, wrote)


@pytest.mark.parametrize(
    "wrote",
    [
        over(HOT, READY),
        over(READY, HOT),
        # Of the rows of two tables, how many there are to one another.
        over(ALL_HOURS, "COUNT(ovens.*)"),
        over("COUNT(ovens.*)", "COUNT(bakes.*)"),
        # Of the hours, those with a number of the gas they took.
        over("COUNT(hours.gas)", ALL_HOURS),
        over(ALL_HOURS, "COUNT(DISTINCT hours.oven_id)"),
        over("SUM(hours.gas)", "SUM(CASE WHEN hours.gas > 0 THEN hours.gas ELSE 0 END)"),
        over(HOT, READY, '"part" / ("part" + "whole")'),
        over(HOT, READY, '2 * "part" / 100'),
        of_a_row("hours.gas / 100"),
        of_a_row("bakes.gas / bakes.flour"),
    ],
)
def test_a_figure_of_other_rows_or_of_another_number_is_none_over_itself(wrote):
    d = definition(
        "Rate",
        "Rate is HOT over not CLEAN: gas over gas or flour, of the hours, ovens or bakes.",
        "By 2, 0 or 100.",
    )
    assert not told_over_itself(d, wrote)


def test_the_same_column_read_by_two_relations_is_two_numbers():
    """The moves that left a machine of a line over those that met one of it: the same moves, as
    long as each met the machine it left."""
    so_far, *_ = met_so_far()
    d = definition("Give and take", "What left a machine of L1 over what met a machine of L1.")
    ways = [("left", TO_LEFT), ("met", TO_MET)]
    each = [{"name": n, "table": "machines", "via": [v], "said": f"{n} a machine"} for n, v in ways]
    left, met = (f"COUNT(moves.*) FILTER (WHERE {n}.line = 'L1')" for n, _ in ways)
    work = "moves.metres * {}.rated / ({}.rated * moves.metres)"
    of_two = (over(left, met), of_a_row(work.format("left", "met")))
    of_one = (over(left, left), of_a_row(work.format("met", "met")))
    for wrote in of_two:
        assert not told_over_itself(d, wrote | {"through": each}, so_far)
    for wrote in of_one:
        assert told_over_itself(d, wrote | {"through": each}, so_far)


@pytest.mark.parametrize(
    ("made", "words"),
    [
        ("{part} / {whole} > 0.5", "A hot oven has HOT hours over its hours of more than 0.5."),
        ("AVG({part} / {whole})", "Its HOT hours over its hours are averaged over the ovens."),
        ("SUM({part}) / SUM({whole})", "The HOT hours of each oven over the hours of each."),
    ],
)
def test_a_number_of_each_thing_over_itself_is_told(made, words):
    """An oven told by the share of its hours, the average of that share, and what each has."""
    d = definition("Hot oven", words)
    named = [concept("Oven", "오븐", "窯", f"{OVENS}.oven_id", f"{HOURS}.oven_id")]
    ovens = BAKERY.model_copy(update={"concepts": named})

    def of_each(part: str) -> dict:
        if "/ SUM" in made:
            return over(*(f"SUM(EACH(hours.oven_id, {x}))" for x in (part, ALL_HOURS)))
        each = f"EACH(hours.oven_id, {part} / {ALL_HOURS})"
        if "AVG" in made:
            return {"kind": "measures", "measures": [{"label": "rate", "sql": f"AVG({each})"}]}
        return {"kind": "condition", "condition": f"{each} > 0.5"}

    assert not told_over_itself(d, of_each(HOT.replace("*", "hours.*", 1)), ovens)
    assert told_over_itself(d, of_each(ALL_HOURS), ovens)


def test_two_that_come_to_nothing_on_the_rows_made_up_are_not_one_number():
    """Few rows are made up, and none may be of a day past, delivered and paid for: that both of
    two come to 0 on them tells nothing of the two."""

    def none(low: str, high: str) -> list[Condition]:
        one = Condition(table=HOURS, column="gas", op=">", value=low)
        return [one, Condition(table=HOURS, column="gas", op="<", value=high)]

    kept = [none("5", "2"), none("7", "1")]
    measures = [
        Measure(aggregation="count", table=HOURS, label=f"{n}", filters=x)
        for n, x in enumerate(kept)
    ]
    rate = Measure(label="rate", derive=Derived(op="ratio", of=0, other=1))
    assert over_itself([*measures, rate]) == ""

    def of_a_row_of(kept: list[Condition]) -> Expression:
        gas = Expression(column=ColumnRef(table=HOURS, column="gas"))
        branch = CaseBranch(when=ConditionTree(all_of=[*kept]), then=gas)
        return Expression(case=Case(branches=[branch], otherwise=Expression(number=0)))

    above, below = map(of_a_row_of, kept)
    assert not number_over_itself(Expression(op="/", left=above, right=below))
