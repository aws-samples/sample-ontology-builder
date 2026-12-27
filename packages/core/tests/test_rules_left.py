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
from core.documents.definition_rules import Rule, changing
from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation, scoped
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


RULES = {
    "en": Rules(
        "Only the stays whose booking stands on the day asked of are priced.",
        "The annex is priced apart from the main house.",
    ),
    "ko": Rules(
        "묻는 날에 예약이 살아 있는 숙박만 단가에 넣는다.",
        "별관은 본관과 따로 단가를 낸다.",
    ),
    "ja": Rules(
        "尋ねた日に予約が生きている宿泊だけを単価に入れる。",
        "別館は本館と分けて単価を出す。",
    ),
}
LANGUAGES = pytest.mark.parametrize("lang", RULES)
PART = text("query/intent/held-rules")


# ---- which rules are kept so ------------------------------------------------------------


@pytest.mark.parametrize(
    ("role", "changes"),
    [
        ("counts", True),
        ("once", True),
        ("missing", True),
        ("computes", True),
        ("date", False),
        ("belongs", False),
        ("empty", False),
        ("shown", False),
        ("holds", False),
    ],
)
def test_a_rule_that_makes_the_number_another_is_told_from_what_a_question_has(role, changes):
    page = [said(0, "metric", "What the stays paid.", "Takings"), said(1, "rule", " A cot pays. ")]
    read = bears(Bearing(statement="s1", on=["s0"], role=role))
    # As it is given beside the definition (Rule.says).
    assert changing(page, read) == ({"A cot pays."} if changes else set())
    # Of one no reading placed it is not known.
    assert changing(page, bears(unread=("s1",))) == set()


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


def with_left(lang: str, *rules: tuple[str, str], **kept) -> DocumentDefinition:
    """The handbook's definition with these rules kept beside its calculation, each with the
    other document that says it, if any."""
    left = [{"says": says, **({"of": [of]} if of else {})} for says, of in rules]
    d = guide(SAID[lang], taken_from=[], rules_of={"guide": 1, "memo": 1}, **kept)
    stored = d.model_dump(mode="json")
    stored["calculation"]["not_in_it"] = left
    return DocumentDefinition.model_validate_json(json.dumps(stored), context=STORED)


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

    def request(view) -> tuple[str, str, str]:
        catalog = json.dumps(intent.catalog(view), ensure_ascii=False)
        return intent.system_for(view), json.dumps(intent.tool_spec(view)), catalog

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
    noted = {"left_out": [rules.memo], "grounds": [rules.memo]}
    d = with_left(lang, (rules.guide, ""), **noted)
    [mine] = asked(word.ask, d, reads="guide")._document_definitions
    assert mine.calculation.not_in_it == d.calculation.not_in_it
    assert (mine.calculation.left_out, mine.calculation.grounds) == ([], [])
    [whole] = asked(word.ask, d, reads="guide memo")._document_definitions
    assert whole.calculation == d.calculation and d.calculation.told_by == ["guide", "memo"]
    # An answer it was read for is kept with the memo where that alone says one of them.
    assert with_left(lang, (rules.guide, "")).calculation.told_by == []
    assert with_left(lang, (rules.guide, ""), (rules.memo, "memo")).calculation.told_by == ["memo"]


def test_a_rule_that_names_what_a_person_may_not_see_is_not_told_them():
    """A column kept from them, or another's rows. What is computed is theirs all the same."""
    d = with_left("en", ("A rebate of the annex is none.", ""), ("A cot is priced too.", ""))
    held = held_over(visible(HOTEL, DataScope(denied_columns=frozenset({"hotel.stays.rebate"}))), d)
    assert held == ["A cot is priced too."]
    assert held_over(HOTEL, d) == ["A rebate of the annex is none.", "A cot is priced too."]
    # A rule of the first department, and one that says the name of the other.
    whole = _departments("Harbour", "Hillside")
    counted = {"table": "d.sale", "aggregation": "count", "label": "sold"}
    sold = _definition("Sold", "All that was sold", kind="metric")
    calculation = {
        "id": dc.document_id("plan", "Sold"), "term": "Sold", "words": "All that was sold",
        "kind": "measures", "table": "d.sale", "measures": [counted], "whole": True,
    }  # fmt: skip
    rules = ["Hillside counts its own by hand.", "What is on hold that day is not sold."]
    sold.calculation = ReadCalculation(held=calculation, not_in_it=[{"says": r} for r in rules])
    assert held_over(visible(whole, FIRST), sold) == rules[1:]
    assert held_over(whole, sold) == rules


def held_over(view, d: DocumentDefinition) -> list[str]:
    """What is told beside the calculation of a definition to whoever is given the view."""
    _, [given] = scoped(view, [d], lambda _: True)
    assert given.calculation is not None and given.calculation.held == d.calculation.held
    return [r.says for r in given.calculation.not_in_it]


# ---- what was stored before -------------------------------------------------------------


def test_a_calculation_stored_before_leaves_nothing_and_is_written_as_it_was():
    [held] = held_in(asked(SAID["en"].ask, guide(SAID["en"]))).values()
    stored = guide(SAID["en"]).calculation.model_dump(mode="json")
    assert not {"not_in_it", "asked"} & stored.keys()
    read = ReadCalculation.model_validate_json(json.dumps(stored), context=STORED)
    assert (read.not_in_it, read.asked) == ([], []) and read.model_dump(mode="json") == stored
    shown_as = held.model_dump(mode="json")
    assert "not_in_it" not in shown_as and HeldDefinition.model_validate(shown_as).not_in_it == []


def test_nothing_is_said_to_be_left_out_of_a_formula_that_code_reads_by_itself():
    """It is read with no rule, whatever a reading of the same words left to the question."""
    rule = RULES["en"].guide
    formula = {"formula": "Stay price = price - rebate"}
    d = with_left("en", (rule, "")).model_copy(update=formula)
    [held] = held_in(asked(SAID["en"].ask, d)).values()
    assert held.figure is not None and held.figure.op == "-" and held.not_in_it == []
