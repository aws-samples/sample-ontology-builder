"""The rules of a definition's word that are kept beside what was read of its calculation, for
who is given its sentence and not what is computed (core.query.rules_beside). A guide defines
the repair sales, and rules a page on that a repair called off is none of them; a list of the
columns says of the fee what the guide does not say. Who may read the guide alone is not given
the calculation, for it reads that column, and counted the repairs called off by the guide's
own definition (2026-12-28). A repair shop's; no model is asked."""

import sys
from collections.abc import Collection
from pathlib import Path
from typing import Any, NamedTuple

import pytest

from application.documents import calculation_readings as module
from application.documents.document_store import load_analysis, save_analysis
from application.knowledge.document_definitions import pending
from application.questions.conversation_state import with_documents
from core.knowledge.document_definitions import (
    DocumentDefinition,
    ReadCalculation,
    RuleLeft,
    held_in_view,
)
from core.query.firewall import EVERYTHING, DataScope, visible
from core.query.rules_beside import unfound_notes
from core.query.spec import QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_calculation_readings import published, reader, registered, ruled, said
from test_query_semantics import column, snapshot, table

__all__ = ["reader"]
SHOP = snapshot(
    [
        table(
            "dw.repairs",
            [
                column("fee", "double", "measure"),
                column("status", "string", "code", values=["R", "D", "C"]),
                column("received_on", "date", "time"),
            ],
        )
    ]
)


class Says(NamedTuple):
    word: str
    sentence: str
    # A rule of the guide's, one of the memo's and one both say.
    ours: str
    theirs: str
    both: str
    # A rule of another word, which it defines, that says this one.
    other: tuple[str, str]
    # What a list of the columns says of the fee.
    column: str
    ask: str


SAYS = {
    "en": Says(
        "Repair sales",
        "Repair sales are the fees the customers paid, added up.",
        "A repair called off (status C) is left out of the repair sales.",
        "A repair of a sister shop is none of the repair sales.",
        "A repair paid twice counts once.",
        ("Rental sales", "From the rental sales, the repair sales are left out."),
        "`fee`: what the customer paid, in won.",
        "How much are the repair sales?",
    ),
    "ko": Says(
        "수리매출",
        "수리매출은 고객이 낸 수리비를 모두 더한 값이다.",
        "수리매출에서 취소된 수리(status C)는 뺀다.",
        "자매점의 수리는 수리매출에 넣지 않는다.",
        "두 번 결제한 수리는 한 번만 센다.",
        ("대여매출", "대여매출에서 수리매출은 뺀다."),
        "`fee`: 고객이 낸 수리 요금(원).",
        "수리매출은 얼마야?",
    ),
    "ja": Says(
        "修理売上",
        "修理売上は、お客様が支払った修理料金の合計である。",
        "修理売上から、取り消された修理(status C)は除く。",
        "姉妹店の修理は修理売上に入れない。",
        "二度支払われた修理は一度だけ数える。",
        ("貸出売上", "貸出売上から修理売上は除く。"),
        "`fee`: お客様が支払った修理の料金(ウォン)。",
        "修理売上はいくら?",
    ),
}
LANGUAGES = pytest.mark.parametrize("lang", SAYS)
FEES = {"mapped": True, "table": "dw.repairs", "column": "fee", "aggregation": "sum"}


def sales(lang: str, **more: Any) -> DocumentDefinition:
    s = SAYS[lang]
    read = {"candidate_id": "c0", "kind": "metric", "document_name": "Guide.pdf", **more}
    return said(s.word, s.sentence, **read)


def summed(d: DocumentDefinition, *without: str, **more: Any) -> ReadCalculation:
    """What the sales were read as: the fees of the repairs, but those of these states."""
    left = [{"table": "dw.repairs", "column": "status", "op": "!=", "value": c} for c in without]
    made = {"table": "dw.repairs", "aggregation": "sum", "column": "fee", "label": d.word}
    held = {"id": module.dc.document_id(d.document_id, d.word), "term": d.word, "words": "-"}
    held |= {"kind": "measures", "table": "dw.repairs", "whole": True}
    held |= {"measures": [{**made, "filters": left}]}
    return ReadCalculation(held=held, checks=module.dc.CHECKS, **more)


def kept(rules: Collection[RuleLeft]) -> list[tuple[str, list[str], bool]]:
    return [(r.says, r.of, r.of_day) for r in rules]


def ruling(reader, lang: str, roles: tuple[str, str]) -> dict[str, list[str]]:
    """The guide and a memo rule of the sales, as each of `roles` says of the computing: each
    rule by its words, with the other document that says it where the guide does not."""
    s = SAYS[lang]
    reader.documents.put_new(published("memo"))
    ruled(reader, "guide", {s.ours: s.word, s.both: s.word}, s.sentence, role=roles[0])
    ruled(reader, "memo", {s.theirs: s.word, s.both: s.word}, "-", role=roles[1])
    return {s.ours: [], s.both: [], s.theirs: ["memo"]}


# ---- what a reading keeps ---------------------------------------------------------------


# The rules are given as ours, both, theirs, both. What a reading says of each by its number,
# which of ours, both and theirs are part of the number, and which are left to the question.
@pytest.mark.parametrize(
    ("carried", "asked", "inside", "left"),
    [
        ([1, 3], [2, 4], (True, False, True), (False, True, False)),
        ([], [], (False, False, False), (False, False, False)),
        # One that both say, carried out as either's.
        ([4], [1], (False, True, False), (True, False, False)),
        # Read before it was kept which it carries out: all but those left to the question.
        (None, [3], (True, True, False), (False, False, True)),
        (None, [2], (True, True, True), (False, False, False)),
    ],
)
@LANGUAGES
def test_the_rules_a_calculation_carries_out_are_kept_with_whose_they_are(
    reader, monkeypatch, lang, carried, asked, inside, left
):
    whose = ruling(reader, lang, ("counts", "once"))
    d = sales(lang)
    given = []

    def read(_client, _model, _snapshot, d, _others, _shown, rules, **_: Any) -> ReadCalculation:
        given.append([r.says for r in rules])
        return summed(d, "C", carried=carried, asked=asked)

    monkeypatch.setattr(module.dc, "read", read)
    records = registered([d, sales(lang, document_id="memo", candidate_id="c1")])
    ours, both, theirs = whose
    for _ in range(2):  # and from what was kept of the reading
        [found] = reader(SHOP, [d], records)
        calculation = found.calculation
        for rules, are in ((calculation.in_it, inside), (calculation.not_in_it, left)):
            those = zip(whose.items(), are, strict=True)
            assert kept(rules) == [(says, of, False) for (says, of), is_so in those if is_so]
    assert given == [[ours, both, theirs, both]]


@pytest.mark.parametrize("why", ["open", "readings_apart"])
@pytest.mark.parametrize(
    ("roles", "inside", "left"),
    [
        (("counts", "once"), (True, True, True), None),
        # The day a row is of changes nothing until a question names one.
        (("date", "counts"), (False, True, True), (True, False, False)),
        # How a figure is shown is every question's own.
        (("shown", "belongs"), None, None),
    ],
)
@LANGUAGES
def test_a_definition_that_is_not_held_keeps_the_rules_that_make_the_number_another(
    reader, monkeypatch, lang, roles, inside, left, why
):
    """Its sentence is all that anyone is given of it, and says as much less."""
    whose = ruling(reader, lang, roles)
    # Said in two sentences: what is asked of its owner is asked once, the rules are of both.
    two = [sales(lang), sales(lang, candidate_id="c2", meaning=SAYS[lang].column)]
    monkeypatch.setattr(module.dc, "read", lambda *_a, **_k: ReadCalculation(why=why))
    records = registered([*two, sales(lang, document_id="memo", candidate_id="c1")])
    found = reader(SHOP, two, records)
    assert {d.calculation.why for d in found} == {why, "read_together"}
    for d in found:
        assert d.calculation.held is None and not d.calculation.unruled
        for rules, are in ((d.calculation.in_it, inside), (d.calculation.not_in_it, left)):
            those = zip(whose.items(), are or (False,) * 3, strict=True)
            of_day = rules is d.calculation.not_in_it
            assert kept(rules) == [(says, of, of_day) for (says, of), is_so in those if is_so]


@LANGUAGES
def test_a_rule_of_another_word_that_says_this_one_is_none_of_what_this_one_counts(
    reader, monkeypatch, lang
):
    s = SAYS[lang]
    word, rule = s.other
    reader.documents.put_new(published("memo"))
    ruled(reader, "guide", {s.ours: s.word}, s.sentence)
    ruled(reader, "memo", {rule: word}, "-")
    given = []

    def read(_client, _model, _snapshot, d, _others, _shown, rules, **_: Any) -> ReadCalculation:
        given.append({r.says: r.about for r in rules})
        return ReadCalculation(why="open")

    monkeypatch.setattr(module.dc, "read", read)
    records = registered([sales(lang), said(word, "-", document_id="memo", candidate_id="c1")])
    [found] = reader(SHOP, [sales(lang)], records)
    assert given == [{s.ours: "", rule: word}]
    assert kept(found.calculation.in_it) == [(s.ours, [], False)]
    assert found.calculation.not_in_it == []


# A memo on the sales by two ways: its sentence on the sales, the rule after it, which says what
# the sales are made of, and a sentence of another word it defines.
GOES_ON = {
    "en": (
        ("Repair sales by the old way", "Repair sales by the new way"),
        "From May the repair sales are worked out another way.",
        "Fees paid by a voucher are left out.",
        ("Good day", "A good day is told to everyone."),
        "Fees",
    ),
    "ko": (
        ("옛 방식 수리매출", "새 방식 수리매출"),
        "5월부터 수리매출을 달리 낸다.",
        "상품권으로 낸 수리비는 뺀다.",
        ("좋은 날", "좋은 날은 모두에게 알린다."),
        "수리비",
    ),
    "ja": (
        ("旧方式の修理売上", "新方式の修理売上"),
        "5月から修理売上の出し方を変える。",
        "商品券で支払われた修理料金は除く。",
        ("良い日", "良い日は全員に知らせる。"),
        "修理料金",
    ),
}


@LANGUAGES
def test_a_rule_of_a_memo_that_does_not_say_what_it_is_of_goes_on_from_the_sentence_before(
    reader, monkeypatch, lang
):
    """It says what the sales are made of, and was placed on the only words the memo defines, the
    sales by each of two ways: told as those words', the memo's change was none of the sales'."""
    ways, opens, rule, (other, of_other), fees = GOES_ON[lang]
    reader.documents.put_new(published("memo"))
    guide = [sales(lang), said(fees, SAYS[lang].column, candidate_id="c4")]
    ruled(reader, "guide", {SAYS[lang].ours: SAYS[lang].word}, SAYS[lang].sentence)
    ruled(reader, "memo", {opens: ways[0], of_other: other, rule: ways[1]}, "-")
    memo = load_analysis(reader.files, "p", "memo", 1)
    known = [said(w, "-", document_id="memo", candidate_id=f"m{w}") for w in (*ways, other)]
    given: dict[str, tuple[str, str]] = {}

    def read(_client, _model, _snapshot, d, _others, _shown, rules, **_: Any) -> ReadCalculation:
        if d.word == SAYS[lang].word:
            given.update({r.says: (r.about, r.kinds) for r in rules})
        return ReadCalculation(why="open")

    monkeypatch.setattr(module.dc, "read", read)

    def told_of(*page: str) -> tuple[str, str]:
        """What the rule is of, where its page has these sentences in this order."""
        at = {says: n for n, says in enumerate(page)}
        placed = [
            x.model_copy(
                update={
                    "evidence": x.evidence.model_copy(
                        update={"segment": 1, "start": 100 * at[x.text]}
                    )
                }
            )
            if x.text in at
            else x
            for x in memo.statements
        ]
        save_analysis(reader.files, memo.model_copy(update={"statements": placed}))
        given.clear()
        reader(SHOP, guide, registered([*guide, *known]))
        return given[rule]

    assert told_of(opens, rule, of_other) == ("", ways[1])
    # The nearest before it that says one of the memo's words says another.
    assert told_of(opens, of_other, rule) == (ways[1], "")


@LANGUAGES
def test_a_rule_its_own_document_says_is_its_own_whatever_else_another_s_passage_says(
    reader, monkeypatch, lang
):
    s = SAYS[lang]
    ruling(reader, lang, ("counts", "once"))
    memo = load_analysis(reader.files, "p", "memo", 1)
    longer = {"quote": f"{s.both} {s.theirs}"}
    told = [
        x.model_copy(update={"evidence": x.evidence.model_copy(update=longer)})
        if x.text == s.both
        else x
        for x in memo.statements
    ]
    save_analysis(reader.files, memo.model_copy(update={"statements": told}))
    monkeypatch.setattr(module.dc, "read", lambda *_a, **_k: summed(sales(lang), carried=[4]))
    records = registered([sales(lang), sales(lang, document_id="memo", candidate_id="c1")])
    [found] = reader(SHOP, [sales(lang)], records)
    assert kept(found.calculation.in_it) == [(s.both, [], False)]


@LANGUAGES
def test_one_that_stands_over_a_later_reading_keeps_the_rules_it_was_not_kept_with(
    reader, monkeypatch, lang
):
    """Held before the rules it carries out were kept, by a release that says nothing of them: it
    stands where the next reading holds nothing, with those that change the number."""
    whose = ruling(reader, lang, ("counts", "once"))
    first = SAYS[lang].ours
    d = sales(lang)
    monkeypatch.setattr(module.dc, "read", lambda *_a, **_k: summed(d, "C", asked=[1]))
    records = registered([d, sales(lang, document_id="memo", candidate_id="c1")])
    [found] = reader(SHOP, [d], records)
    before = found.calculation.model_copy(update={"in_it": [], "made_from": None})
    assert kept(before.not_in_it) == [(first, [], False)]
    reader.files.items.clear()
    whose_again = ruling_again(reader, lang)
    assert whose_again == whose
    monkeypatch.setattr(module.dc, "read", lambda *_a, **_k: ReadCalculation(why="form"))
    [now] = reader(SHOP, [d.model_copy(update={"calculation": before})], records)
    assert now.calculation.held == before.held
    assert kept(now.calculation.in_it) == [(x, of, False) for x, of in whose.items() if x != first]
    assert now.calculation.not_in_it == before.not_in_it


def ruling_again(reader, lang: str) -> dict[str, list[str]]:
    """The same documents analysed again."""
    s = SAYS[lang]
    ruled(reader, "guide", {s.ours: s.word, s.both: s.word}, s.sentence)
    ruled(reader, "memo", {s.theirs: s.word, s.both: s.word}, "-", role="once")
    return {s.ours: [], s.both: [], s.theirs: ["memo"]}


# ---- what a question is given of them ---------------------------------------------------


def asked(
    lang: str, held: list[DocumentDefinition], *documents: str, question: str = "", **more: Any
) -> Any:
    """What a question saying the word, or this one, is written with: for one who may read these
    documents, of all of the tables; for one who reads the whole data where none is named."""
    tables = frozenset(t.id for t in SHOP.tables)
    allowed = frozenset(f"document:{x}" for x in documents)
    scope = DataScope(tables=tables, documents=allowed) if documents else EVERYTHING
    view, found = held_in_view(
        visible(SHOP, scope), held, whole=scope == EVERYTHING, reads=scope.reads_document
    )
    view = view.model_copy()
    view._document_definitions = found
    return with_documents(view, question or SAYS[lang].ask, **more)


def says(view: Any) -> list[str]:
    return [rule["says"] for rule in view._document_rules]


@LANGUAGES
@pytest.mark.parametrize("structure", [None, FEES], ids=["words", "structure"])
def test_who_may_not_read_who_says_a_column_is_given_the_guide_s_own_rule_beside_its_sentence(
    reader, monkeypatch, lang, structure
):
    """By the whole of what the product does: the analysis, the registry, what the person may
    read, and the terms their question is written with."""
    s = SAYS[lang]
    line = said("fee", s.column, structure={"mapped": True, "table": "dw.repairs", "column": "fee"},
                usable=True, document_id="list", document_name="list.md", candidate_id="c1",
                quotes=[s.column])  # fmt: skip
    reader.documents.put_new(published("list"))
    ruled(reader, "guide", {s.ours: s.word}, s.sentence)
    ruled(reader, "list", {})
    d = sales(lang, structure=structure, usable=bool(structure), read_as_words=not structure,
              named=[] if structure else [("dw.repairs", "fee")])  # fmt: skip
    monkeypatch.setattr(module.dc, "read", lambda *_a, **_k: summed(d, "C", carried=[1]))
    [found] = reader(SHOP, [d], registered([d, line]))
    assert found.calculation.taken_from == ["list"]
    held = pending(registered([found, line]), "p")

    alone = asked(lang, held, "guide")
    assert says(alone) == [s.ours] and not any(t.held for t in alone.terms)
    [given] = [t for t in alone.terms if t.term == s.word]
    assert s.ours not in given.meaning  # no part of what the sentence says
    [told] = unfound_notes(alone, None, "SELECT sum(fee) FROM dw.repairs")
    assert (told.code, told.params) == (
        "figure.document_rules_unfound", {"word": s.word, "rules": s.ours},
    )  # fmt: skip
    assert unfound_notes(alone, None, "SELECT sum(fee) FROM dw.repairs WHERE status <> 'C'") == []

    both = asked(lang, held, "guide", "list")
    assert says(both) == [s.ours] and any(t.held for t in both.terms)
    # Who reads the whole data is given what the documents state another way (question_runner).
    assert says(asked(lang, held)) == []


@LANGUAGES
@pytest.mark.parametrize("structure", [None, FEES], ids=["words", "structure"])
def test_the_rules_of_one_that_is_not_held_are_given_from_the_registry(
    reader, monkeypatch, lang, structure
):
    """Its reading is kept in the registry beside the definition, whose words alone, or whose
    structure, a question is given."""
    s, whose = SAYS[lang], ruling(reader, lang, ("counts", "once"))
    d = sales(lang, structure=structure, usable=bool(structure), read_as_words=not structure,
              named=[] if structure else [("dw.repairs", "fee")])  # fmt: skip
    monkeypatch.setattr(module.dc, "read", lambda *_a, **_k: ReadCalculation(why="open"))
    memo = sales(lang, document_id="memo", document_name="memo.md", candidate_id="c1")
    [found] = reader(SHOP, [d], registered([d, memo]))
    held = pending(registered([found]), "p")
    assert says(asked(lang, held, "guide")) == [s.ours, s.both]
    assert says(asked(lang, held, "guide", "memo")) == [*whose]
    # Of one whose document is gone, what that one alone says is told no more.
    left = pending(registered([found]), "p", usable=lambda _project, at: {*at} - {"memo"})
    assert says(asked(lang, left, "guide", "memo")) == [s.ours, s.both]


@LANGUAGES
def test_a_question_that_says_no_word_of_it_is_given_the_rules_of_what_the_answer_before_was_by(
    reader, monkeypatch, lang
):
    """By the definition that answer was computed by, or the word its asker replied with."""
    s = SAYS[lang]
    ruled(reader, "guide", {s.ours: s.word}, s.sentence)
    d = sales(lang, structure=FEES, usable=True)
    monkeypatch.setattr(module.dc, "read", lambda *_a, **_k: summed(d, "C", carried=[1]))
    [found] = reader(SHOP, [d], registered([d]))
    held = pending(registered([found]), "p")
    by_month = {"en": "And by month?", "ko": "월별로는?", "ja": "月別では?"}[lang]
    measure = {"definition": module.dc.document_id("guide", s.word), "label": "-"}
    prior = QuerySpec.model_validate({"answerable": True, "measures": [measure]})
    assert says(asked(lang, held, "guide", question=by_month)) == []
    assert says(asked(lang, held, "guide", question=by_month, prior=prior)) == [s.ours]
    assert says(asked(lang, held, "guide", question=by_month, replies=[s.word])) == [s.ours]


@LANGUAGES
def test_what_a_document_that_is_gone_says_of_a_word_is_told_beside_no_calculation(
    reader, monkeypatch, lang
):
    """Carried out by what is computed, or left to the question: nobody says it any more."""
    s, whose = SAYS[lang], ruling(reader, lang, ("counts", "once"))
    d = sales(lang, read_as_words=True, named=[("dw.repairs", "fee")])
    memo = sales(lang, document_id="memo", document_name="memo.md", candidate_id="c1")
    for carried, asked_of, stands in (([1, 3], [2, 4], False), ([1], [2, 3, 4], True)):
        reader.files.items.clear()
        ruling_again(reader, lang)
        monkeypatch.setattr(
            module.dc, "read",
            lambda *_a, by=(carried, asked_of): summed(d, "C", carried=by[0], asked=by[1]),
        )  # fmt: skip
        [found] = reader(SHOP, [d], registered([d, memo]))
        records = registered([found])
        [there] = pending(records, "p")
        assert there.calculation == found.calculation
        [left] = pending(records, "p", usable=lambda _project, at: {*at} - {"memo"})
        assert bool(left.calculation.held) is stands
        assert kept(left.calculation.in_it) == [(s.ours, [], False)]
        assert kept(left.calculation.not_in_it) == [(s.both, [], False)]
        assert whose[s.theirs] == ["memo"]
