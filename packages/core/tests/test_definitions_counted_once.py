"""A definition its document computes, of rows that are written twice now and then: it is read as
if none were where code holds that of whatever counts them, says that it counts on it, and is
computed for no question that is not given the rule (core.query.repeated_rows,
core.query.document_calculation). The survey of test_repeated_rows, in the three languages."""

import json
from datetime import UTC, datetime
from typing import Any

import pytest
from test_documents_of_a_word import SAID as ASKED
from test_documents_of_a_word import asked as given_to
from test_repeated_rows import (
    AGAIN_ROWS,
    COPIES,
    DATA,
    DESKS,
    MARKS,
    NOTES,
    ONCE,
    PAGES,
    QUERIES,
    SHEETS,
    SURVEY,
    answered,
    asked,
    count,
    held,
    known,
    rule,
)
from test_rules_left import RULES, request, with_left

from core.documents.definition_rules import Rule
from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation
from core.knowledge.model import KnowledgeSnapshot, TermKnowledge
from core.prompts import text
from core.query import document_calculation as dc
from core.query.document_calculation import KeptByCode
from core.query.held import HeldDefinition, class_id, held_in
from core.query.plan.held import placed as definitions_placed
from core.query.repeated_rows import (
    Once,
    Unheld,
    computed_whole,
    leans_on,
    left_to_code,
    with_once,
)
from core.query.spec import ConditionTree, LabelBranch, Labels, OneRow, QuerySpec

BUSY, LONG = "doc:aaaaaaaa", "doc:bbbbbbbb"


def term(word: str, d: str, **parts: Any) -> TermKnowledge:
    computed = {"id": d, "term": word, "words": word, "whole": True, "table": SHEETS, **parts}
    return TermKnowledge(
        term=word,
        meaning=f"what {word} is",
        source="document:other",
        added_by="a",
        added_at=datetime(2031, 6, 1, tzinfo=UTC),
        held=HeldDefinition.model_validate(computed).model_dump(mode="json"),
    )


def defining(*leaning: str) -> KnowledgeSnapshot:
    """The survey with a sheet of many pages defined, which counts on `leaning`, and what one
    is called that does not."""
    long = {"kind": "condition", "condition": held("pages", "5", op=">=").model_dump(mode="json")}
    terms = [
        term("long", LONG, **long, leans_on=[*leaning]),
        term("busy", BUSY, **long),
        TermKnowledge(
            term="survey",
            meaning="what is asked",
            source="person",
            added_by="a",
            added_at=datetime(2031, 6, 1, tzinfo=UTC),
        ),
    ]
    return SURVEY.model_copy(update={"terms": terms})


LONG_SHEETS = asked(count(filters=[ConditionTree(definition=LONG)]))


# ---- which rules a definition is read without -------------------------------------------------


def test_a_definition_is_read_without_what_was_measured_to_be_alike_throughout():
    apart = rule(DATA.model_copy(update={"apart": {"pages": 1}}))
    ordered = rule(row=OneRow(table=SHEETS, each=["form_ref"], by="day", earliest=True))
    assert left_to_code(SURVEY, [rule()]) == [rule()]
    # Of rows that differ in what a figure may read, those that say themselves that they repeat,
    # rows in an order, and rows nothing was read of, its words alone may tell.
    for other in (apart, COPIES, ordered, rule(None)):
        assert left_to_code(SURVEY, [other]) == []
    # What else a document says of the table's rows may leave the one out that is taken.
    assert left_to_code(SURVEY, [rule(), COPIES]) == []


def test_a_calculation_counts_on_the_rules_of_the_rows_it_reads_or_that_its_rows_belong_to():
    of = {name: leans_on(SURVEY, [rule()], [name]) for name in (SHEETS, MARKS, NOTES, DESKS)}
    assert of == {SHEETS: [rule().id], MARKS: [rule().id], NOTES: [rule().id], DESKS: []}
    assert leans_on(SURVEY, [rule()], [DESKS, QUERIES]) == [rule().id]
    assert leans_on(SURVEY, [], [SHEETS]) == leans_on(SURVEY, [rule()], []) == []


# ---- where the rule is not given --------------------------------------------------------------


def test_a_definition_that_counts_on_a_rule_is_its_words_alone_without_it():
    leaning = defining(rule().id)
    whole = known(view=leaning)
    assert computed_whole(whole) is whole
    for view in (
        leaning,  # not this person's to read, or not read in time
        known(rule(None), view=leaning),  # read again, and not alike
        known(rule(document="other"), view=leaning),  # said by another document now
        known(view=defining(rule().id, "once_gone")),
    ):
        shown = computed_whole(view)
        assert [t.held is None for t in shown.terms] == [True, False, True]
        assert [t.model_copy(update={"held": None}) for t in shown.terms] == [
            t.model_copy(update={"held": None}) for t in view.terms
        ]
        assert shown._document_rules == view._document_rules
        assert [t.held is None for t in view.terms] == [False, False, True]
    # Where none counts on any, the knowledge is the one it was.
    for view in (SURVEY, defining(), known(view=defining())):
        assert computed_whole(view) is view


def test_what_a_question_computes_by_a_definition_is_computed_only_with_the_rule():
    leaning = defining(rule().id)
    spec = definitions_placed(LONG_SHEETS, held_in(leaning), snapshot=leaning).spec
    once = with_once(known(view=leaning), spec)
    assert once.placed == (rule(),)
    assert answered(once.spec, AGAIN_ROWS) == answered(spec, ONCE) != answered(spec, AGAIN_ROWS)
    # A question asked before is read again by what it was written to, its document gone.
    for view in (leaning, known(rule(None), view=leaning)):
        for written in (spec, LONG_SHEETS, once.spec):
            with pytest.raises(Unheld, match="counts on") as raised:
                with_once(view, written)
            assert raised.value.rule is None and raised.value.said == "long"
        # What it does not compute is computed as ever, and one that is refused stays so.
        other = asked(count(filters=[ConditionTree(definition=BUSY)]), PAGES)
        assert with_once(view, other) == Once(other)
        refused = QuerySpec(answerable=False, measures=LONG_SHEETS.measures)
        assert with_once(view, refused) == Once(refused)


def test_the_rows_of_a_class_are_of_a_definition_that_counts_on_it():
    long = LabelBranch(when=ConditionTree(all_of=[held("pages", "5", op=">=")]), label="long")
    labels = Labels(branches=[long], otherwise="short").model_dump(mode="json")
    size = term("size", LONG, kind="classes", labels=labels, leans_on=[rule().id])
    view = SURVEY.model_copy(update={"terms": [size]})
    spec = asked(count(filters=[ConditionTree(definition=class_id(LONG, "long"))]))
    with pytest.raises(Unheld, match="counts on") as raised:
        with_once(view, spec)
    assert raised.value.said == "size"
    assert with_once(known(view=view), spec).placed == (rule(),)


@pytest.mark.parametrize("lang", list(ASKED))
def test_a_question_is_given_a_definition_with_what_it_counts_on_and_told_none_of_it(lang: str):
    ask, rules = ASKED[lang].ask, RULES[lang]
    for left in ((), ((rules.guide, ""),)):
        plain = given_to(ask, with_left(lang, *left))
        told = given_to(ask, with_left(lang, *left, leans_on=["once_a"]))
        [before], [leaning] = held_in(plain).values(), held_in(told).values()
        assert (before.leans_on, leaning.leans_on) == ([], ["once_a"])
        assert before.not_in_it == leaning.not_in_it == [says for says, _ in left]
        # What it computes goes by the mark it went by, and its writer reads what it read.
        assert leaning.digest() == before.digest() and request(told) == request(plain)
        assert not held_in(computed_whole(told)) and held_in(computed_whole(plain))


def test_a_definition_that_says_itself_which_row_counts_is_counted_so_once():
    """As it was read before the rule was: each number once, by its own words."""
    own = ConditionTree(one_row=OneRow(table=SHEETS, each=["form_ref"]))
    view = SURVEY.model_copy(
        update={
            "terms": [
                term("answer", LONG, kind="condition", condition=own.model_dump(mode="json")),
            ]
        }
    )
    told = known(view=view)
    spec = definitions_placed(LONG_SHEETS, held_in(view), snapshot=view).spec
    assert with_once(told, spec) == Once(spec)
    assert with_once(told, LONG_SHEETS) == Once(LONG_SHEETS)


# ---- how it is read ---------------------------------------------------------------------------

SAID = {
    "en": ("Sheets", "The sheets of a day, two of one number being one answer.",
           "Two sheets of one number are one answer.", "two of one number being one answer"),
    "ko": ("설문지 수", "하루에 받은 설문지의 수. 번호가 같은 두 장은 한 번의 응답이다.",
           "번호가 같은 설문지 두 장은 한 번으로 본다.", "번호가 같은 두 장은 한 번의 응답이다"),
    "ja": ("調査票数", "一日に受けた調査票の数。同じ番号の二枚は一回の回答である。",
           "同じ番号の調査票が二枚あれば一回とみなす。", "同じ番号の二枚は一回の回答である"),
}  # fmt: skip


def definition(word: str, says: str) -> DocumentDefinition:
    return DocumentDefinition(
        document_id="guide",
        document_name="Guide.pdf",
        word=word,
        meaning=says,
        kind="metric",
        citations=[],
        quotes=[says],
    )


class Readers:
    """Two readings of a definition: what each was asked, and one record for both."""

    def __init__(self, record: dict[str, Any]) -> None:
        self.record, self.asked = record, list[Any]()

    def converse(self, **request: Any) -> Any:
        self.asked.append(json.loads(json.dumps(request["messages"])))
        call = {"toolUseId": "t", "name": dc.TOOL, "input": self.record}
        return {"output": {"message": {"content": [{"toolUse": call}]}}, "usage": {}}


def counting(quote: str, *uses: str) -> dict[str, Any]:
    """The rows of the sheets' table, counted as `quote` says."""
    return {
        "kind": "measures",
        "says_how": quote,
        "measures": [{"label": "sheets", "sql": "COUNT(sheets.*)"}],
        "rules": [{"n": n, "use": use} for n, use in enumerate(uses, 1)],
    }


def read(readers: Readers, d: DocumentDefinition, rules: list[Rule], **more: Any) -> Any:
    return dc.read(readers, "m", SURVEY, d, [d], "the catalog", rules, **more)


@pytest.mark.parametrize("language", list(SAID))
def test_what_code_holds_is_marked_where_it_is_said_and_told_once(language: str):
    word, says, ruled, clause = SAID[language]
    d = definition(word, says)
    rules = [Rule(ruled), Rule("Blank sheets count too.")]
    readers = Readers(counting(says, "unchanged", "unchanged"))
    kept = KeptByCode([ruled], [clause])
    found = read(readers, d, rules, kept=kept)
    # Two readings, each told of it beside the words and never of a row to pick.
    piece = text("knowledge/calculation/kept-rules")
    assert len(readers.asked) == 2
    for [message] in readers.asked:
        given, told = message["content"]
        assert told == {"text": piece}
        given = json.loads(given["text"])
        assert given["kept_by_code"] == [clause]
        assert [r.get("kept_by_code") for r in given["rules"]] == [True, None]
        assert [r["says"] for r in given["rules"]] == [r.says for r in rules]
    assert found.held is not None and "one_row" not in json.dumps(found.held)
    assert found.held["measures"][0]["aggregation"] == "count" and found.lacks == []


def test_a_definition_nothing_of_which_code_holds_is_asked_as_it_was():
    word, says, ruled, _ = SAID["en"]
    d, rules = definition(word, says), [Rule(ruled)]
    record = counting(says, "unchanged")
    before, now, clause_alone = (Readers(record) for _ in range(3))
    read(before, d, rules)
    read(now, d, rules, kept=KeptByCode())
    assert before.asked == now.asked and "kept_by_code" not in json.dumps(before.asked)
    assert all(len(message["content"]) == 1 for [message] in before.asked)
    # Said by a rule alone, or in its own words alone, the other says nothing.
    rule_alone = Readers(record)
    read(rule_alone, d, rules, kept=KeptByCode([ruled], []))
    [message] = rule_alone.asked[0]
    given = json.loads(message["content"][0]["text"])
    assert given["rules"][0].pop("kept_by_code") is True and len(message["content"]) == 2
    [plain] = before.asked[0]
    assert given == json.loads(plain["content"][0]["text"])
    read(clause_alone, d, rules, kept=KeptByCode([], ["two of one number"]))
    [message] = clause_alone.asked[0]
    given = json.loads(message["content"][0]["text"])
    assert given.pop("kept_by_code") == ["two of one number"]
    assert given == json.loads(plain["content"][0]["text"]) and len(message["content"]) == 2


# A rule of rows in no figure, and those it was read to by itself.
RULED = {
    "en": ("Sheets", "The sheets of a desk are its answers.", "A trial sheet is in no figure."),
    "ko": ("답안지", "책상의 답안지는 그 책상의 답이다.",
           "시험 삼아 쓴 답안지는 집계에 넣지 않는다."),
    "ja": ("用紙", "机の用紙はその机の答えである。",
           "試し書きの用紙はどの集計にも入れない。"),
}  # fmt: skip
TRIAL = "sheets.copy_of IS NOT NULL"


@pytest.mark.parametrize("language", list(RULED))
def test_the_rows_a_rule_was_read_to_are_told_beside_it_and_how_they_are_settled(language: str):
    word, says, ruled = RULED[language]
    rules = [Rule(ruled), Rule("Blank sheets count too.")]
    readers = Readers(counting(says, "unchanged", "unchanged"))
    read(readers, definition(word, says), rules, kept=KeptByCode(rows=[(ruled, TRIAL)]))
    assert readers.asked
    for [message] in readers.asked:
        given, told = message["content"]
        assert told == {"text": text("knowledge/calculation/ruled-rows")}
        given = json.loads(given["text"])
        assert [r.get("rows") for r in given["rules"]] == [TRIAL, None]
        assert "kept_by_code" not in json.dumps(given)
    # Told alone, nothing else of what is asked changes; beside what code holds, each is told.
    before = Readers(counting(says, "unchanged", "unchanged"))
    read(before, definition(word, says), rules)
    [[plain]], [[message], *_] = before.asked[:1], readers.asked
    given = json.loads(message["content"][0]["text"])
    del given["rules"][0]["rows"]
    assert given == json.loads(plain["content"][0]["text"])
    both = Readers(counting(says, "unchanged", "unchanged"))
    kept = KeptByCode([rules[1].says], [], [(ruled, TRIAL)])
    read(both, definition(word, says), rules, kept=kept)
    pieces = [text(f"knowledge/calculation/{name}") for name in ("kept-rules", "ruled-rows")]
    assert [b["text"] for b in both.asked[0][0]["content"][1:]] == pieces == dc.kept_told(kept)
    assert dc.kept_told(KeptByCode()) == []


def test_what_it_counts_on_is_stored_only_where_there_is_some():
    read_so = ReadCalculation(held={"x": 1})
    assert "leans_on" not in read_so.model_dump_json()
    assert "leans_on" not in json.dumps([t.held for t in defining().terms])
    assert "leans_on" in json.dumps([t.held for t in defining("once_a").terms])
    leaning = read_so.model_copy(update={"leans_on": ["once_a"]})
    assert ReadCalculation.model_validate_json(leaning.model_dump_json()).leans_on == ["once_a"]
