"""The rules a document says of a word that its calculation does not carry out, for every reading
of it left them to what is asked ("only the stays whose booking stands on the day asked of"). A
question that said nothing of them was answered by the calculation alone, and nothing told that
there was a rule. They are kept beside it (ReadCalculation.not_in_it) and told to whoever writes
the question's query, in the words of the documents that the person may read. A hotel's stays;
no model is asked."""

import json
from typing import NamedTuple

import pytest
from test_calculation_reading import Writes
from test_calculation_rules import (
    HOTEL,
    OFF,
    OFF_SAID,
    PAID,
    TAKINGS,
    bears,
    measures,
    over,
    said,
    uses,
)
from test_documents_of_a_word import SAID, asked, guide, shown
from test_row_values import FIRST, _definition, _departments

from core.documents.bearings import Bearing
from core.documents.definition_rules import Rule, changing, of_days
from core.knowledge.document_definitions import (
    CalculationLack,
    DocumentDefinition,
    ReadCalculation,
    RuleLeft,
    scoped,
)
from core.knowledge.edit import TermAdd, apply_changes
from core.knowledge.model import STORED, TermKnowledge
from core.prompts import text
from core.query import document_calculation as dc
from core.query import intent
from core.query.firewall import DataScope, visible
from core.query.held import HeldDefinition, held_in, leaves_rules, reference


class Rules(NamedTuple):
    # What the handbook leaves to the question, and what a memo does.
    guide: str
    memo: str
    # Which day a stay is of, and the same by a column's own name.
    day: str
    by_name: str
    # Two departments, and what the second does otherwise.
    departments: tuple[str, str]
    another: str


RULES = {
    "en": Rules(
        "Only the stays whose booking stands on the day asked of are priced.",
        "The annex is priced apart from the main house.",
        "A stay is of the day it was paid for, not of the day it was booked.",
        "A stay is of the day its rebate was settled.",
        ("Harbour", "Hillside"),
        "Hillside goes by the day the bed was made.",
    ),
    "ko": Rules(
        "묻는 날에 예약이 살아 있는 숙박만 단가에 넣는다.",
        "별관은 본관과 따로 단가를 낸다.",
        "숙박은 예약한 날이 아니라 요금을 낸 날의 것으로 본다.",
        "숙박은 rebate를 정산한 날의 것으로 본다.",
        ("항구점", "언덕점"),
        "언덕점은 침대를 정리한 날로 본다.",
    ),
    "ja": Rules(
        "尋ねた日に予約が生きている宿泊だけを単価に入れる。",
        "別館は本館と分けて単価を出す。",
        "宿泊は、予約した日ではなく料金を払った日のものとする。",
        "宿泊は、rebateを精算した日のものとする。",
        ("港店", "丘店"),
        "丘店は寝台を整えた日によるものとする。",
    ),
}
LANGUAGES = pytest.mark.parametrize("lang", RULES)
PART = text("query/intent/held-rules")


# ---- which rules are kept so ------------------------------------------------------------


@pytest.mark.parametrize(
    ("role", "changes", "is_of_a_day"),
    [
        ("counts", True, False),
        ("once", True, False),
        ("missing", True, False),
        ("computes", True, False),
        ("date", False, True),
        ("belongs", False, False),
        ("empty", False, False),
        ("shown", False, False),
        ("holds", False, False),
    ],
)
def test_a_rule_that_makes_the_number_another_is_told_from_what_a_question_has(
    role, changes, is_of_a_day
):
    page = [said(0, "metric", "What the stays paid.", "Takings"), said(1, "rule", " A cot pays. ")]
    read = bears(Bearing(statement="s1", on=["s0"], role=role))
    # As it is given beside the definition (Rule.says).
    assert changing(page, read) == ({"A cot pays."} if changes else set())
    assert of_days(page, read) == ({"A cot pays."} if is_of_a_day else set())
    # Of one no reading placed it is not known.
    assert changing(page, bears(unread=("s1",))) == of_days(page, bears(unread=("s1",))) == set()


@LANGUAGES
def test_what_every_reading_it_is_held_by_leaves_to_the_question_is_left_to_it(lang):
    rules = [OFF, Rule(RULES[lang].guide)]
    all_paid = over("sum", "Takings", column="price")

    def left(*each: str) -> list[int]:
        """`each`: what a reading says of the rule; one of "other" computes another number."""
        records = []
        for use in each:
            made, first = (all_paid, "asked") if use == "other" else (PAID, "computed")
            second = "asked" if use == "other" else use
            records.append(measures(made, rules=uses(first, second), codes=OFF_SAID))
        model = Writes(*records)
        found = dc.read(model, "m", HOTEL, TAKINGS, [TAKINGS], "the catalog", rules)
        assert found.held is not None and not model.records
        return found.asked

    assert left("asked", "asked") == [2]
    for other in ("unchanged", "computed"):
        assert left("asked", other) == left(other, "asked") == [], other
    # Those of the readings that are not what is held say nothing of it.
    assert left("asked", "other", "asked") == [2]
    assert left("unchanged", "other", "asked") == []


# ---- what a question is given -----------------------------------------------------------


def with_left(
    lang: str, *rules: tuple[str, str], days: tuple[tuple[str, str], ...] = (), **kept
) -> DocumentDefinition:
    """The handbook's definition with these rules kept beside its calculation, each with the
    other document that says it, if any; `days`: those that say which day a row is of."""
    left = [{"says": says, **({"of": [of]} if of else {})} for says, of in (*rules, *days)]
    for rule in left[len(rules) :]:
        rule["of_day"] = True
    d = guide(SAID[lang], taken_from=[], rules_of={"guide": 1, "memo": 1}, **kept)
    stored = d.model_dump(mode="json")
    stored["calculation"]["not_in_it"] = left
    return DocumentDefinition.model_validate_json(json.dumps(stored), context=STORED)


def request(view) -> tuple[str, str, str]:
    """What the writer of a question's query is sent: its instructions, its tool, the catalog."""
    catalog = json.dumps(intent.catalog(view), ensure_ascii=False)
    return intent.system_for(view), json.dumps(intent.tool_spec(view)), catalog


@LANGUAGES
def test_the_writer_is_told_of_the_rules_beside_the_calculation_and_only_then(lang):
    rules = RULES[lang]
    ask = SAID[lang].ask
    plain, told = (
        asked(ask, with_left(lang, *left))
        for left in ((), ((rules.guide, ""), (rules.memo, "memo")))
    )
    [before], [held] = held_in(plain).values(), held_in(told).values()
    assert held.not_in_it == [rules.guide, rules.memo]
    assert reference(held) == reference(before) | {"rules_not_in_it": [rules.guide, rules.memo]}
    assert leaves_rules([before, held]) and not leaves_rules([before])
    # What it computes is what it was: the same figure, by the same mark.
    assert held.structure() == before.structure() and held.digest() == before.digest()

    (system, tool, catalog), (system_told, tool_told, catalog_told) = request(plain), request(told)
    assert PART not in system and "rules_not_in_it" not in system + tool + catalog
    # But for the rules and the lines on them the request is as without any, to the letter.
    assert system_told.replace(PART, "") == system and system_told.count(PART) == 1
    assert tool_told == tool and rules.memo in catalog_told
    left = json.dumps({"rules_not_in_it": [*held.not_in_it]}, ensure_ascii=False)[1:-1]
    assert catalog_told.replace(f", {left}", "") == catalog
    # On lines of their own, whatever part stands before them.
    before_part, after_part = system_told.split(PART)
    assert before_part.strip() and after_part.startswith("- ") and PART.startswith("\n- ")
    assert PART not in intent.system() and PART in intent.system_all()


@LANGUAGES
@pytest.mark.parametrize("is_adopted", [False, True])
def test_a_rule_left_out_is_told_in_the_words_of_the_documents_a_person_may_read(lang, is_adopted):
    """The calculation holds nothing of the memo: it is theirs, and that the memo says more of
    the word is not to be seen by who may not read it."""
    word, rules = SAID[lang], RULES[lang]
    d = with_left(lang, (rules.guide, ""), (rules.memo, "memo"))
    view = None
    if is_adopted:
        term = TermKnowledge(
            term=word.word, meaning=d.meaning, source="document:guide", added_by="u",
            added_at="2026-12-28T00:00:00Z", document_definition=d.model_dump(mode="json"),
        )  # fmt: skip
        view = apply_changes(HOTEL, [TermAdd(term=term)])
    for reads in ("", "guide memo"):
        [held] = held_in(asked(word.ask, d, view=view, reads=reads)).values()
        assert held.not_in_it == [rules.guide, rules.memo]
    theirs = asked(word.ask, d, view=view, reads="guide")
    [held] = held_in(theirs).values()
    assert held.not_in_it == [rules.guide]
    given = shown(theirs, word.ask) + json.dumps(intent.catalog(theirs), ensure_ascii=False)
    given += "".join(x.model_dump_json() for x in theirs._document_definitions)
    given += "".join(json.dumps(t.document_definition, ensure_ascii=False) for t in theirs.terms)
    assert rules.memo not in given and "not_in_it" in given
    # Where the memo's is the only one, nothing says that there is a rule.
    alone = asked(word.ask, with_left(lang, (rules.memo, "memo")), reads="guide")
    [held] = held_in(alone).values()
    assert held.not_in_it == [] and PART not in intent.system_for(alone)
    assert intent.catalog(alone) == intent.catalog(asked(word.ask, with_left(lang), reads="guide"))
    # What everyone else is given is as it was.
    assert [r.says for r in d.calculation.not_in_it] == [rules.guide, rules.memo]


@LANGUAGES
def test_who_may_not_read_all_it_was_read_with_is_told_the_rules_they_may_and_no_more(lang):
    """What a reading noted beside a calculation may be in the words of any of those documents;
    what the rules left to the question are in is kept with each of them."""
    word, rules = SAID[lang], RULES[lang]
    asks = [CalculationLack(name="annex", why="other", asks=rules.memo)]
    told = [RuleLeft(says=rules.memo, of=["memo"])]
    for noted in (
        {"left_out": [rules.memo], "grounds": [rules.memo]},
        {"still_asks": asks, "rows_told": told},
        {"left_out": [rules.memo], "rows_told": []},
    ):
        d = with_left(lang, (rules.guide, ""), **noted)
        [mine] = asked(word.ask, d, reads="guide")._document_definitions
        assert mine.calculation.not_in_it == d.calculation.not_in_it
        assert (mine.calculation.left_out, mine.calculation.grounds) == ([], [])
        assert rules.memo not in mine.model_dump_json()
        [whole] = asked(word.ask, d, reads="guide memo")._document_definitions
        # Which rows it was told is for who judges the rule, and no question.
        was = d.calculation.model_copy(update={"rows_told": None})
        assert whole.calculation == was and d.calculation.told_by == ["guide", "memo"]
        [everyone] = asked(word.ask, d)._document_definitions
        assert everyone.calculation == d.calculation
    # An answer it was read for is kept with the memo where that alone says one of them.
    assert with_left(lang, (rules.guide, "")).calculation.told_by == []
    assert with_left(lang, (rules.guide, ""), (rules.memo, "memo")).calculation.told_by == ["memo"]


def of_some(lang: str, d: DocumentDefinition, *documents: str, **scope):
    """The question of a person of some of the data, who may read these documents."""
    theirs = DataScope(documents=frozenset(f"document:{x}" for x in documents), **scope)
    view = visible(HOTEL, theirs)
    return asked(SAID[lang].ask, d, view=view, reads=" ".join(documents))


@LANGUAGES
def test_the_day_a_row_is_of_is_told_to_who_is_given_none_of_the_documents_rules(lang):
    """Whoever reads the whole data is given what the documents rule of its tables with every
    question, the day a row is of among it. One of some of it is given none of that, and a month's
    figure was made by the day booked, with nothing said (2026-12-28)."""
    ask, rules = SAID[lang].ask, RULES[lang]
    counts, day = (rules.guide, ""), (rules.day, "")
    for others in ((), (counts,)):
        d, was = with_left(lang, *others, days=(day,)), with_left(lang, *others)
        # What the first is sent is what it was, to the letter.
        assert request(asked(ask, d, view=HOTEL)) == request(asked(ask, was, view=HOTEL))
        theirs = of_some(lang, d, "guide")
        [held] = held_in(theirs).values()
        assert held.not_in_it == [*(says for says, _ in others), rules.day]
        system, _, catalog = request(theirs)
        assert PART in system and rules.day in catalog


@LANGUAGES
def test_which_day_is_told_in_no_words_that_a_person_may_not_read(lang):
    """Of a document kept from them, or naming a column that is: neither the rule nor that there
    is one. What is computed is theirs all the same."""
    rules = RULES[lang]
    column = {"denied_columns": frozenset({"hotel.stays.rebate"})}
    for day, scope in (((rules.day, "memo"), {}), ((rules.by_name, ""), column)):
        d = with_left(lang, days=(day,))
        theirs, without = (of_some(lang, x, "guide", **scope) for x in (d, with_left(lang)))
        assert held_in(theirs) == held_in(without) != {}
        assert request(theirs) == request(without)
        given = shown(theirs, SAID[lang].ask)
        given += "".join(x.model_dump_json() for x in theirs._document_definitions)
        assert day[0] not in given and "not_in_it" not in given and "of_day" not in given
        # Another person of some of the data may.
        [held] = held_in(of_some(lang, d, "guide", "memo")).values()
        assert held.not_in_it == [day[0]]


@LANGUAGES
@pytest.mark.parametrize("of_day", [False, True])
def test_a_rule_that_names_what_a_person_may_not_see_is_not_told_them(lang, of_day):
    """A column kept from them, or another's rows. What is computed is theirs all the same."""
    said_of, named = RULES[lang], (RULES[lang].by_name, "")
    rules = {"days": (named, (said_of.day, ""))} if of_day else {}
    d = with_left(lang, *(() if of_day else (named, (said_of.day, ""))), **rules)
    held = held_over(visible(HOTEL, DataScope(denied_columns=frozenset({"hotel.stays.rebate"}))), d)
    assert held == [said_of.day]
    assert held_over(HOTEL, d) == [said_of.by_name, said_of.day]
    # A rule of the first department, and one that says the name of the other.
    whole = _departments(*said_of.departments)
    counted = {"table": "d.sale", "aggregation": "count", "label": "sold"}
    sold = _definition("Sold", "All that was sold", kind="metric")
    calculation = {
        "id": dc.document_id("plan", "Sold"), "term": "Sold", "words": "All that was sold",
        "kind": "measures", "table": "d.sale", "measures": [counted], "whole": True,
    }  # fmt: skip
    both = [said_of.another, said_of.day]
    left = [{"says": says, "of_day": of_day} for says in both]
    sold.calculation = ReadCalculation(held=calculation, not_in_it=left)
    assert held_over(visible(whole, FIRST), sold) == [said_of.day]
    assert held_over(whole, sold) == both


@LANGUAGES
def test_nor_is_what_is_asked_of_it_by_a_name_they_may_not_see(lang):
    rules = RULES[lang]
    asks = [
        CalculationLack(name=name, why="other", asks=says)
        for name, says in (("day", rules.by_name), ("rebate", rules.day), ("day", rules.day))
    ]
    d = with_left(lang, still_asks=asks)
    kept = visible(HOTEL, DataScope(denied_columns=frozenset({"hotel.stays.rebate"})))
    for view, theirs in ((kept, asks[2:]), (HOTEL, asks)):
        _, [given] = scoped(view, [d], lambda _: True)
        assert given.calculation.still_asks == theirs
        assert given.calculation.held == d.calculation.held


def held_over(view, d: DocumentDefinition) -> list[str]:
    """What is told beside the calculation of a definition to whoever is given the view."""
    _, [given] = scoped(view, [d], lambda _: True)
    assert given.calculation is not None and given.calculation.held == d.calculation.held
    return [r.says for r in given.calculation.not_in_it]


# ---- what was stored before -------------------------------------------------------------


def test_a_calculation_stored_before_leaves_nothing_and_is_written_as_it_was():
    [held] = held_in(asked(SAID["en"].ask, guide(SAID["en"]))).values()
    stored = guide(SAID["en"]).calculation.model_dump(mode="json")
    assert not {"not_in_it", "asked", "rows_told", "still_asks"} & stored.keys()
    read = ReadCalculation.model_validate_json(json.dumps(stored), context=STORED)
    assert (read.not_in_it, read.asked) == ([], []) and read.model_dump(mode="json") == stored
    assert (read.rows_told, read.still_asks) == (None, [])
    # A rule kept before it was told which of them are of a day is one of the number.
    stored["not_in_it"] = [{"says": RULES["en"].guide}]
    read = ReadCalculation.model_validate_json(json.dumps(stored), context=STORED)
    assert not read.not_in_it[0].of_day and read.model_dump(mode="json") == stored
    shown_as = held.model_dump(mode="json")
    assert "not_in_it" not in shown_as and HeldDefinition.model_validate(shown_as).not_in_it == []


def test_nothing_is_said_to_be_left_out_of_a_formula_that_code_reads_by_itself():
    """It is read with no rule, whatever a reading of the same words left to the question."""
    rule = RULES["en"].guide
    formula = {"formula": "Stay price = price - rebate"}
    d = with_left("en", (rule, "")).model_copy(update=formula)
    [held] = held_in(asked(SAID["en"].ask, d)).values()
    assert held.figure is not None and held.figure.op == "-" and held.not_in_it == []
