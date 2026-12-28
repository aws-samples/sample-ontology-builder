"""How many of what a column holds are one of what is told: a rule that says so is of the column,
whichever word of its document it was placed on. A hotel's stays; the models are fakes."""

from typing import Any

import pytest
from figure_sql import held_to_words
from test_calculation_rules import definition
from test_open_classes import Reads
from test_query_semantics import run
from test_rule_numbers import AS_IT_STANDS, DIVIDED, HOTEL, ROWS, wrote

from core.documents.definition_rules import Rule
from core.knowledge.document_definitions import ReadCalculation
from core.query import document_calculation as dc
from core.query.held import HeldDefinition

# A note's figure; what a handbook says of its two own, which the figure's column is kept by; the
# letters there that are how many of the one the other is; and the handbook's two.
UNITS = {
    "en": (
        "Takings",
        "Takings are the prices of the stays added up.",
        "The desk keeps money in pence, while everything reported is in pounds.",
        "pence",
        "Net income, Surcharge",
    ),
    "ko": (
        "매출",
        "매출은 숙박 요금을 모두 더한 값이다.",
        "프런트는 돈을 전으로 적고, 보고는 모두 원으로 한다.",
        "전",
        "순수입, 할증료",
    ),
    "ja": (
        "売上",
        "売上は宿泊料金をすべて足した額である。",
        "フロントは金額を銭で記録し、報告はすべて円で行う。",
        "銭",
        "純収入、割増料",
    ),
}


def of_another(says: str, about: str = "Net income, Surcharge", defines: bool = True) -> Rule:
    """A rule of another word, which is its definition or (`defines`) was only placed on it."""
    return Rule(says, of="Handbook.pdf", about=about, defines=defines)


def told(rule: Rule, sql: str, use: str = "computed", **more: Any) -> dict[str, str]:
    """What a reading of the takings is told, by what each fault is called."""
    d = definition("Takings", "Takings are the prices of the stays added up.", kind="metric")
    found = held_to_words(HOTEL, d, [], wrote("Takings", sql, use, **more), [rule])
    if isinstance(found, ReadCalculation):
        assert found.held is not None, found
        return {}
    return {f.code: f.said for f in found}


@pytest.mark.parametrize("language", UNITS)
def test_the_unit_a_column_is_kept_in_is_of_every_word_that_reads_it(language):
    """A handbook defines two of a company's figures and says amounts are kept in pence; a note's
    figure of the same column, divided by 100, was told that the 100 was the other two's, and was
    held a hundred times what it is (2026-12-28). It is asked where the other's own definition
    says so, and taken where the rule was only placed on them."""
    word, says, rule, letters, about = UNITS[language]
    d = definition(word, says, kind="metric")
    unit = of_another(rule, about)
    said = {"numbers": [{"words": letters, "value": 100}]}
    parts = wrote(word, DIVIDED, "computed", **said)
    whole = wrote(word, AS_IT_STANDS, "unchanged")

    def read(*records: dict) -> tuple[float, list[int], int]:
        """What two readings of three hold comes to, the rules they carry out, and how often a
        reading was told anything."""
        model = Reads(*records)
        found = dc.read(model, "m", HOTEL, d, [d], "the catalog", [unit])
        assert not model.records and found.held is not None, found
        sent = [
            block["toolResult"]["content"][0]["text"]
            for messages in model.asked
            for block in messages[-1]["content"]
            if "toolResult" in block
        ]
        assert len(set(sent)) <= 1 and all(about in x and "100" in x for x in sent)
        [row] = run(HOTEL, dc.alone(HeldDefinition.model_validate(found.held)), ROWS)
        return row[-1], found.carried or [], len(sent)

    [fault] = held_to_words(HOTEL, d, [], parts, [unit])
    assert fault.code == "unit_of_another" and fault.asks
    # Asked of once, one that writes the same again is taken at its word.
    assert read(parts, parts, parts, parts) == (90.0, [1], 2)
    # One that takes it for how the others are computed takes it out.
    assert read(parts, whole, parts, whole) == (9000.0, [], 2)
    assert read(whole, whole) == (9000.0, [], 0)
    # Where the rule is of this word, or of none its document defines, there is nothing to ask,
    # nor where who read the document placed it on theirs.
    for other in (Rule(rule), unit._replace(defines=False)):
        assert isinstance(held_to_words(HOTEL, d, [], parts, [other]), ReadCalculation)


# What a rule of another word says, and a calculation that turns what it reads by it.
TURNED = {
    "by its digits": ("100 pence are a pound.", "SUM(stays.price) / 100", {}),
    "on each row": ("100 pence are a pound.", "SUM(stays.price / 100)", {}),
    "times": ("A crown is told as 12 marks.", "SUM(12 * stays.price)", {}),
    "as a part": (
        "Money is kept in pence.",
        "SUM(stays.price * 0.01)",
        {"numbers": [{"words": "pence", "value": 0.01}]},
    ),
    "of a figure of others": (
        "Complaints are told for every 1,000 stays.",
        "SUM(stays.price) / COUNT(*) * 1000",
        {},
    ),
    "in each of two places": (
        "100 pence are a pound.",
        "SUM(stays.price) / 100 - SUM(stays.rebate) / 100",
        {},
    ),
}


@pytest.mark.parametrize("way", TURNED)
def test_a_number_that_only_turns_what_is_read_is_asked_of_and_not_refused(way):
    says, sql, more = TURNED[way]
    assert list(told(of_another(says), sql, **more)) == ["unit_of_another"]
    assert told(of_another(says, defines=False), sql, **more) == {}


# What a rule that defines another word says that is no unit: of that word alone, as before.
NO_UNIT = {
    "a share": ("The surcharge is 5% of a price.", "SUM(stays.price) * 0.05", "0.05"),
    "a share put on": ("With the surcharge a price is 5% more.", "SUM(stays.price) * 1.05", "1.05"),
    "a limit": (
        "A price over 100 is looked at.",
        "SUM(stays.price) FILTER (WHERE stays.price > 100)",
        "100",
    ),
    "what is added": ("100 is added for a cot.", "SUM(stays.price) + 100", "100"),
    "what a row is given": (
        "A stay over 100 is 100.",
        "SUM(CASE WHEN stays.price > 100 THEN 100 ELSE stays.price END)",
        "100",
    ),
    "a divisor that is a limit too": (
        "A price over 100 is told by 100.",
        "SUM(stays.price / 100) FILTER (WHERE stays.price > 100)",
        "100",
    ),
    "what is divided": ("100 is shared by its guests.", "SUM(100 / stays.price)", "100"),
    "one of two numbers": ("For its 3 cots 100 each is added.", "SUM(stays.price) + 3 * 100", "3"),
    "a sign": ("A price given back is -2 times it.", "SUM(stays.price * -2)", "-2"),
}


@pytest.mark.parametrize("what", NO_UNIT)
def test_what_is_no_unit_is_the_other_word_s_as_it_was(what):
    says, sql, number = NO_UNIT[what]
    found = told(of_another(says), sql)
    assert list(found) == ["rule_of_another"]
    assert f"no part of this calculation: {number}" in found["rule_of_another"]
    # What was only placed on that word may say it of this one.
    assert told(of_another(says, defines=False), sql) == {}


def test_what_is_the_other_word_s_is_told_beside_its_unit():
    says = "100 pence are a pound, and the surcharge is 5% of a price."
    found = told(of_another(says), "SUM(stays.price * 0.05) / 100")
    assert list(found) == ["rule_of_another", "unit_of_another"]
    assert "no part of this calculation: 0.05. " in found["rule_of_another"]
    assert "it alone says 100, " in found["unit_of_another"]


def test_what_was_asked_of_something_else_does_not_answer_for_a_unit():
    d = definition("Takings", "Takings are the prices of the stays added up.", kind="metric")
    record, rule = wrote("Takings", DIVIDED, "computed"), of_another("100 pence are a pound.")
    [fault] = held_to_words(HOTEL, d, [], record, [rule], None, {"left 1: called off"})
    assert fault.code == "unit_of_another"
    found = held_to_words(HOTEL, d, [], record, [rule], None, fault.asks)
    assert isinstance(found, ReadCalculation) and found.held is not None


def test_a_number_of_the_calculation_s_own_words_is_asked_of_no_other():
    """Which of the two says it is no question where its own words do."""
    own = "Takings are the prices of the stays, 100 pence to the pound."
    d = definition("Takings", own, kind="metric")
    rule = of_another("100 pence are a pound.")
    found = held_to_words(HOTEL, d, [], wrote("Takings", DIVIDED, "computed"), [rule])
    assert isinstance(found, ReadCalculation) and found.held is not None
    # Said not to change it, the rule says none of its numbers.
    assert "number_invented" in told(rule, DIVIDED, "unchanged")
    # Nor is one that nobody says the other word's.
    for of in (rule, rule._replace(defines=False)):
        assert list(told(of, "SUM(stays.price) / 77")) == ["number_invented"]
