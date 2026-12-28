"""A rule that tells a step of the computing (the unit amounts are kept in, a share, a limit) and
is said to be carried out leaves one of the numbers it writes in the calculation, or is asked of
once. A hotel's stays; the models are fakes."""

from typing import Any

import pytest
from figure_sql import held_to_words
from test_calculation_rules import BOOK, KNOWN, bears, definition, hotel, stay
from test_open_classes import Reads
from test_query_semantics import run

from core.documents.bearings import Bearing
from core.documents.definition_rules import Rule, of_steps
from core.knowledge.document_definitions import ReadCalculation
from core.query import document_calculation as dc
from core.query.held import HeldDefinition

HOTEL = hotel()
ROWS = {"hotel.stays": [stay("a", "D", price=7000.0), stay("b", "X", price=2000.0)]}
# A figure, and what its document says pages away of the unit its amounts are kept in.
UNITS = {
    "en": (
        "Takings",
        "Takings are the prices of the stays added up.",
        "Prices are kept in small units: 100 stand for one crown.",
    ),
    "ko": ("매출", "매출은 숙박 요금을 모두 더한 값이다.", "요금은 100이 1원인 단위로 적는다."),
    "ja": (
        "売上",
        "売上は宿泊料金をすべて足した額である。",
        "料金は、100が1円にあたる単位で記録する。",
    ),
}
AS_IT_STANDS, DIVIDED = "SUM(stays.price)", "SUM(stays.price) / 100"


def wrote(word: str, sql: str, *use: str, **more: Any) -> dict:
    rules = [{"n": n, "use": u} for n, u in enumerate(use, 1)]
    return {"kind": "measures", "measures": [{"label": word, "sql": sql}], "rules": rules, **more}


def told(says: str, *rules: Rule, sql: str = AS_IT_STANDS, use: str = "computed", **more: Any):
    """What a reading of the takings is told, by what each fault is called."""
    d = definition("Takings", says, kind="metric")
    record = wrote("Takings", sql, *[use] * len(rules), **more)
    found = held_to_words(HOTEL, d, [], record, rules)
    return [] if isinstance(found, ReadCalculation) and found.held else found


def step(says: str, quote: str = "") -> Rule:
    return Rule(says, quote, steps=True)


@pytest.mark.parametrize("language", UNITS)
def test_a_step_carried_out_without_its_number_is_asked_of_once(language):
    """ "100 stand for one crown" was said to be computed and the prices were added up as they
    stand, a hundred times what they are, by both readings (2026-12-28)."""
    word, says, rule = UNITS[language]
    d = definition(word, says, kind="metric")
    whole = wrote(word, AS_IT_STANDS, "computed")
    parts = wrote(word, DIVIDED, "computed")

    def read(*records: dict, of: Rule) -> list:
        """What two readings of three hold, by what it comes to; and all that was told."""
        model = Reads(*records)
        found = dc.read(model, "m", HOTEL, d, [d], "the catalog", [of])
        assert not model.records and found.held is not None, found
        sent = [
            block["toolResult"]["content"][0]["text"]
            for messages in model.asked
            for block in messages[-1]["content"]
            if "toolResult" in block
        ]
        assert len(set(sent)) <= 1  # in the same words each time
        [row] = run(HOTEL, dc.alone(HeldDefinition.model_validate(found.held)), ROWS)
        return [row[-1], len(sent)]

    [fault] = held_to_words(HOTEL, d, [], whole, [step(rule)])
    assert fault.code == "rule_number_unused" and fault.asks
    assert "1: 100 (in " in fault.said and rule[:40] in fault.said
    # Mended, it is a hundredth; one that writes the same again is taken at its word.
    assert read(whole, parts, whole, parts, of=step(rule)) == [90.0, 2]
    assert read(whole, whole, whole, whole, of=step(rule)) == [9000.0, 2]
    # One that divides has the number; and of what is no step of the computing none is asked.
    assert read(parts, parts, of=step(rule)) == [90.0, 0]
    assert read(whole, whole, of=Rule(rule)) == [9000.0, 0]


# What a rule may write besides that number, and how a calculation has it.
HAD = {
    "a share": ("A fee of 3% is taken off.", "SUM(stays.price * (1 - 0.03))", {}),
    "a share, as a part": ("Of a price, 85 per cent is kept.", "SUM(stays.price) * 0.85", {}),
    "a share, put on": ("On top of it come 7%.", "SUM(stays.price) * 1.07", {}),
    "a scale": ("A stay is paid up to 20 million.", "SUM(LEAST(stays.price, 20000000))", {}),
    "a limit": ("Of a price, 40 at most.", "SUM(LEAST(stays.price, 40))", {}),
    "a power": ("Prices are kept as 10^2 of one.", "SUM(stays.price) / 100", {}),
    "its unit against it": ("A crown is kept as 100ct.", "SUM(stays.price) / 100", {}),
    "another unit": (
        "Prices are told by the hecto, and none counts under 2 hectocrowns.",
        "SUM(stays.price) FILTER (WHERE stays.price >= 200)",
        {"numbers": [{"words": "hecto", "value": 100}]},
    ),
    "a code": (
        "A stay of sort 2 pays nothing.",
        "SUM(stays.price) FILTER (WHERE stays.sort <> '2')",
        {},
    ),
    "one of two": ("Of a price over 30, 40 at most.", "SUM(LEAST(stays.price, 40))", {}),
}


@pytest.mark.parametrize("said", HAD)
def test_a_number_of_a_step_is_had_however_it_is_written(said):
    rule, sql, more = HAD[said]
    assert told("Takings are the prices of the stays.", step(rule), sql=sql, **more) == []
    [fault] = told("Takings are the prices of the stays.", step(rule))
    assert fault.code == "rule_number_unused"


# A rule of a step in whose words no number is one the calculation has to have.
OF_NO_STEP = {
    "en": (
        "7-day takings",
        "Takings of the stays, each counted as 1.",
        "The 7-day takings are told of whole weeks.",
        "From 1 April 2031 prices are kept by the crown.",
        "Prices are kept by the crown (see part 4.2).",
        "(see part 4.2)",
    ),
    "ko": (
        "7일 매출",
        "숙박 요금은 1건씩 모두 더한다.",
        "7일 매출은 한 주를 모두 채워 말한다.",
        "2031년 4월 1일부터 요금은 원으로 적는다.",
        "요금은 원으로 적는다(4.2절 참고).",
        "(4.2절 참고)",
    ),
    "ja": (
        "7日売上",
        "宿泊料金は1件ずつすべて足す。",
        "7日売上は一週間をすべて含めていう。",
        "2031年4月1日から料金は円で記録する。",
        "料金は円で記録する(4.2節を参照)。",
        "(4.2節を参照)",
    ),
}


@pytest.mark.parametrize("language", OF_NO_STEP)
def test_a_number_of_a_name_of_a_day_or_of_a_clause_left_out_is_not_asked_of(language):
    word, once, named, dated, passing, clause = OF_NO_STEP[language]
    d = definition(word, UNITS[language][1], kind="metric")

    def codes(rule: Rule, use: str = "computed", **more: Any) -> list[str]:
        found = held_to_words(HOTEL, d, [], wrote(word, AS_IT_STANDS, use, **more), [rule])
        return [f.code for f in found] if isinstance(found, list) else []

    # A 1 is carried out by counting a row once; and the number of a name is the name's.
    assert codes(step(once)) == codes(step(named)) == []
    # A day is asked of as the day it is.
    assert codes(step(dated)) == ["rule_undated"]
    # One said in passing is asked of, but where its clause is quoted: of either way to say it.
    left_out = {"left_out": [{"quote": clause, "why": "note"}]}
    assert codes(step(passing)) == ["rule_number_unused"]
    assert codes(step(passing), **left_out) == []
    assert codes(step(f"{passing} ", f"— {passing}"), **left_out) == []
    # What the reading says it leaves to the question, or that changes nothing, is its answer.
    assert codes(step(passing), "asked") == codes(step(passing), "unchanged") == []


def test_a_number_that_one_way_to_say_a_rule_does_not_write_is_another_rule_s():
    says, whole = "Prices are kept by the crown.", "By the crown; those over 30 are told apart."
    assert told("Takings are the prices.", step(says, whole)) == []
    assert told("Takings are the prices.", step(whole, says)) == []
    unit, more = "Kept as 100 of one.", f"100 to one. {whole}"
    for rule in (step(unit, more), step(more, unit)):
        [fault] = told("Takings are the prices.", rule)
        assert "1: 100 (in " in fault.said and ": 30 (in" not in fault.said


def test_a_day_is_none_of_the_numbers_of_a_step():
    two = "Between 15 April 2031 and 28 May 2032 prices are kept by the crown."
    assert [f.code for f in told("Takings are the prices.", step(two))] == ["rule_undated"]
    # One of no year is no number either where a condition is on it.
    since = "SUM(stays.price) FILTER (WHERE DATE(stays.due_at) >= DATE '2031-04-15')"
    first, later = step("From 15 April 2031 prices count."), step("Before 15 April none count.")
    assert told("Takings are the prices.", first, later, sql=since) == []
    [fault] = told("Takings are the prices.", first, step("Before 28 May none count."), sql=since)
    assert "2: 28 (in " in fault.said


def test_the_number_of_a_name_is_the_name_s_whichever_definition_has_it():
    d = definition("Takings", "Takings are the prices of the stays.", kind="metric")
    fee = definition("30-day fee", "The 30-day fee is paid at once.", kind="metric")
    rule = step("Takings are told beside the 30-day fee.")
    record = wrote("Takings", AS_IT_STANDS, "computed")
    [fault] = held_to_words(HOTEL, d, [], record, [rule])
    assert "1: 30 (in " in fault.said
    assert isinstance(held_to_words(HOTEL, d, [fee], record, [rule]), ReadCalculation)


def test_what_was_asked_of_something_else_does_not_answer_for_a_number():
    d = definition("Takings", "Takings are the prices of the stays.", kind="metric")
    record, rule = wrote("Takings", AS_IT_STANDS, "computed"), step(UNITS["en"][2])
    [fault] = held_to_words(HOTEL, d, [], record, [rule], None, {"1 of `rules`: called off"})
    assert isinstance(
        held_to_words(HOTEL, d, [], record, [rule], None, fault.asks), ReadCalculation
    )


def test_every_step_without_its_number_is_asked_of_together_and_no_more():
    units = step("Prices are kept in small units: 100 stand for one crown.")
    tax, cap = step("A tax of 8% is no part of it."), step("Of a price, 40 at most.")
    d = definition("Takings", "Takings are the prices of the stays.", kind="metric")
    [fault] = told("Takings are the prices.", units, tax, cap)
    assert all(f"{n}: {x} (in " in fault.said for n, x in ((1, 100), (2, 8), (3, 40)))
    [fault] = told("Takings are the prices.", units, tax, cap, sql=DIVIDED)
    assert "1: " not in fault.said and "2: 8 (in " in fault.said

    def read(*uses: tuple[str, ...]) -> ReadCalculation:
        model = Reads(*(wrote("Takings", AS_IT_STANDS, *use) for use in uses))
        found = dc.read(model, "m", HOTEL, d, [d], "the catalog", [units, tax])
        assert not model.records
        return found

    # Asked of the one, it says the same of the other: it was told what is asked of each.
    one, both = ("computed", "asked"), ("computed", "computed")
    assert read(one, both, one, both).held is not None


@pytest.mark.parametrize("since", ["computed", "unchanged", "asked"])
@pytest.mark.parametrize("language", UNITS)
def test_a_step_asked_of_is_one_carried_out_whatever_it_is_called_since(language, since):
    """Told that the calculation has none of its numbers, a model writes the same SQL and calls the
    rule that chose its column one that changes nothing (57 of 76 conversations, 2026-12-28): what
    another document's rule computes was then of no document but the definition's own."""
    word, says, rule = UNITS[language]
    d = definition(word, says, kind="metric")
    rules = [step(says), step(rule), step("A cot is 15 more.")]

    def read(*records: dict) -> list[int] | None:
        model = Reads(*records, *records)
        found = dc.read(model, "m", HOTEL, d, [d], "the catalog", rules)
        assert not model.records and found.held is not None, found
        return found.carried

    def uses(second: str, sql: str = AS_IT_STANDS) -> dict:
        return wrote(word, sql, "unchanged", second, "unchanged")

    assert read(uses("computed"), uses(since)) == [2]
    # One that was never asked of is what it is said to be.
    assert read(uses("unchanged")) == []
    assert read(uses("computed", DIVIDED)) == [2]


@pytest.mark.parametrize("language", UNITS)
def test_a_step_said_not_to_be_written_is_not_where_none_of_its_numbers_is(language):
    """What says that the rule changes the number and is not in it, and has no number of it, says
    so of what it wrote: two readings that say it is done do not answer for it."""
    word, says, rule = UNITS[language]
    d = definition(word, says, kind="metric")

    def read(sql: str, *records: dict, of: Rule) -> ReadCalculation:
        model = Reads(wrote(word, sql, "unwritten"), *records)
        found = dc.read(model, "m", HOTEL, d, [d], "the catalog", [of])
        assert not model.records
        return found

    whole, parts = (wrote(word, sql, "computed") for sql in (AS_IT_STANDS, DIVIDED))
    found = read(AS_IT_STANDS, of=step(rule))
    assert (found.held, found.why, [x.name for x in found.lacks]) == (None, "open", [rule])
    # One that has the number all the same is what the two others say it is.
    assert read(DIVIDED, parts, parts, of=step(rule)).held is not None
    assert read(AS_IT_STANDS, whole, whole, of=Rule(rule)).held is not None


def test_the_steps_of_a_document_s_computing_are_those_its_analysis_says_are():
    late = BOOK[3].text
    assert of_steps(BOOK, KNOWN) == {late}
    hours, cot = BOOK[0].text, BOOK[6].text
    of = bears(
        Bearing(statement="s0", every=True, role="computes"),  # of everything it defines
        Bearing(statement="s6", on=["s5"], role="computes"),
        Bearing(statement="s2", on=["s1"], role="shown"),
        Bearing(statement="s3", on=["s1"]),
    )
    assert of_steps(BOOK, of) == {hours, cot}
