"""What a document rules of a word, for a person who is given the sentence that defines it and
not what is computed by it (query/rules_beside). A handbook says what the stay price is, and a
page on, that a stay called off is left out of it. Where a price list says a word of a column the
calculation reads, who may read the handbook alone is not given that calculation: they were
answered by the sentence, with the stays called off, and told that it was the handbook's
definition (2026-12-28). A hotel's stays; no model is asked."""

import json
from typing import Any, NamedTuple

import pytest
from test_calculation_rules import HOTEL, definition
from test_documents_of_a_word import SAID, WORDS, asked, guide
from test_row_values import FIRST, _departments
from test_rules_left import request

from core.knowledge.document_definitions import (
    DocumentDefinition,
    RuleLeft,
    rules_beside,
    scoped,
    together,
)
from core.knowledge.edit import TermAdd, apply_changes
from core.knowledge.model import KnowledgeSnapshot, TermKnowledge, ValueLabel
from core.query import direct, sparql
from core.query.definitions_read import read_with
from core.query.document_held import document_id
from core.query.firewall import DataScope, visible
from core.query.held import held_in
from core.query.notes import note
from core.query.own_limits import said_once
from core.query.rules_beside import rules_given, unfound_notes, with_rules_beside
from core.query.spec import QuerySpec


class Rules(NamedTuple):
    # What the handbook leaves out, and what a memo does.
    off: str
    memo: str
    # What is left to the question, and the day a stay is of.
    left: str
    day: str
    # A rule that names a column, one that writes a share and one that writes a number.
    column: str
    share: str
    none: str
    # Two codes and a number of no column it names.
    codes: str
    free: str
    # A department's rule that says the name of the other.
    another: tuple[tuple[str, str], str]


RULES = {
    "en": Rules(
        "A stay called off (state X) is left out of the stay price.",
        "The annex (sort 3) is priced apart from the main house.",
        "Only the stays whose booking stands on the day asked of are priced.",
        "A stay is of the day it was left (left_at), not of the day it was booked.",
        "A stay that no one wrote the guests of is none.",
        "Of a stay booked at the desk, 10% is taken off.",
        "A stay of 0 beds is none.",
        "A stay called off (X) or moved to another house (M) is none.",
        "A stay of which 0 was paid is none.",
        (("Harbour", "Hillside"), "Hillside is priced by the bed."),
    ),
    "ko": Rules(
        "취소된 숙박(state X)은 숙박 단가에서 뺀다.",
        "별관(sort 3)은 본관과 따로 단가를 낸다.",
        "묻는 날에 예약이 살아 있는 숙박만 단가에 넣는다.",
        "숙박은 예약한 날이 아니라 나간 날(left_at)의 것으로 본다.",
        "guests를 적지 않은 숙박은 세지 않는다.",
        "창구에서 예약한 숙박은 10%를 뺀다.",
        "beds가 0인 숙박은 세지 않는다.",
        "취소된 숙박(X)과 다른 집으로 옮긴 숙박(M)은 세지 않는다.",
        "낸 돈이 0인 숙박은 세지 않는다.",
        (("항구점", "언덕점"), "언덕점은 침대 수로 단가를 낸다."),
    ),
    "ja": Rules(
        "取り消された宿泊(state X)は宿泊単価から除く。",
        "別館(sort 3)は本館と分けて単価を出す。",
        "尋ねた日に予約が生きている宿泊だけを単価に入れる。",
        "宿泊は、予約した日ではなく出た日(left_at)のものとする。",
        "guestsを書いていない宿泊は数えない。",
        "窓口で予約した宿泊は10%を引く。",
        "bedsが0の宿泊は数えない。",
        "取り消された宿泊(X)と別の宿へ移った宿泊(M)は数えない。",
        "支払いが0の宿泊は数えない。",
        (("港店", "丘店"), "丘店は寝台の数で単価を出す。"),
    ),
}
LANGUAGES = pytest.mark.parametrize("lang", RULES)
PRICE = {"mapped": True, "table": "hotel.stays", "column": "price", "aggregation": "avg"}
UNFOUND = "figure.document_rules_unfound"


def told(says: str, *of: str, of_day: bool = False) -> RuleLeft:
    return RuleLeft(says=says, of=[*of], of_day=of_day)


def ruled(
    lang: str, *in_it: RuleLeft, left: tuple[RuleLeft, ...] = (), of: str = "", **more: Any
) -> DocumentDefinition:
    """The handbook's definition, its calculation read with these rules and taken from the
    document `of`; `more`: how the definition itself is read."""
    taken = [of] if of else []
    kept = {"in_it": [*in_it], "not_in_it": [*left], "taken_from": taken, "rules_of": {"guide": 1}}
    return guide(SAID[lang], **kept).model_copy(update=more)


# Given by its words alone, or by the structure its sentence was read to.
BY_WORDS: dict[str, Any] = {}
BY_STRUCTURE = {"structure": PRICE, "usable": True, "read_as_words": False, "named": []}
HOW = pytest.mark.parametrize("how", [BY_WORDS, BY_STRUCTURE], ids=["words", "structure"])


def given(
    question: str,
    *held: DocumentDefinition,
    reads: str = "guide",
    view: KnowledgeSnapshot = HOTEL,
    **scope: Any,
) -> KnowledgeSnapshot:
    """What a question is written with, for one kept to part of the data who may read these
    documents; `reads` empty: for one who reads the whole of it."""
    if reads:
        documents = frozenset(f"document:{x}" for x in reads.split())
        view = visible(view, DataScope(documents=documents, **scope))
    return with_rules_beside(asked(question, *held, view=view, reads=reads), question)


def says(view: KnowledgeSnapshot) -> list[str]:
    return [rule["says"] for rule in view._document_rules]


def catalogs(view: KnowledgeSnapshot) -> list[str]:
    """All that the three writers of a query are sent of what they may use."""
    each = [direct.catalog(view), sparql.vocabulary(view)]
    sent = [json.dumps(x, ensure_ascii=False, default=str) for x in each]
    return [*request(view), *sent, direct.system_for(view, ""), sparql.system_for(view)]


# ---- who is given which rule ------------------------------------------------------------


@LANGUAGES
@HOW
def test_who_is_given_the_sentence_alone_is_given_the_rules_its_document_says_of_it(lang, how):
    rules, ask = RULES[lang], SAID[lang].ask
    d = ruled(
        lang,
        told(rules.off),
        told(rules.memo, "memo"),
        left=(told(rules.left),),
        of="prices",
        **how,
    )
    view = given(ask, d)
    assert held_in(view) == {}  # what is computed is taken from what they may not read
    [off, left] = view._document_rules
    assert off == {
        "document": "guide.pdf", "kind": "rule", "bears_on": SAID[lang].word, "says": rules.off,
    }  # fmt: skip
    assert left == {**off, "says": rules.left}
    # Each of its writers has it, with the lines on how such statements are read.
    for sent in (
        json.dumps(x, ensure_ascii=False) for x in (direct.catalog(view), sparql.vocabulary(view))
    ):
        assert rules.off in sent and rules.left in sent
    assert "`document_rules`" in direct.system_for(view, "") and rules.off in request(view)[2]
    assert "`document_rules`" in sparql.system_for(view) and "`document_rules`" in request(view)[0]
    # That another document says more of it, or that they may not read one, nothing tells.
    sent = "".join(catalogs(view)) + "".join(
        x.model_dump_json() for x in view._document_definitions
    )
    assert rules.memo not in sent and "memo" not in sent and '"prices"' not in sent
    # Who may read that one too is told what it rules, by its own name or by none.
    both = given(ask, d, definition("Annex", "-", of="memo", **WORDS), reads="guide memo")
    assert says(both) == [rules.off, rules.memo, rules.left]
    assert [r.get("document") for r in both._document_rules] == [
        "guide.pdf",
        "memo.pdf",
        "guide.pdf",
    ]
    assert "document" not in given(ask, d, reads="guide memo")._document_rules[1]


@LANGUAGES
@HOW
def test_what_is_given_to_who_reads_the_whole_data_is_as_it_was(lang, how):
    """They are given what the documents state of the question's tables by another way."""
    rules, ask = RULES[lang], SAID[lang].ask
    with_them = ruled(lang, told(rules.off), of="prices", **how)
    by_themselves = with_them.model_copy(update={"calculation": None})
    by_themselves._beside = rules_beside(with_them)
    none = with_them.model_copy(update={"calculation": None})
    for d, as_it_was in ((with_them, ruled(lang, **how)), (by_themselves, none)):
        view = given(ask, d, reads="")
        assert says(view) == []
        assert catalogs(view) == catalogs(given(ask, as_it_was, reads=""))


@LANGUAGES
def test_who_is_given_the_calculation_is_given_its_rules_for_the_paths_that_do_not_read_it(lang):
    rules, ask = RULES[lang], SAID[lang].ask
    d = ruled(lang, told(rules.off), told(rules.memo, "memo"), **BY_STRUCTURE)
    view = given(ask, d)
    [held] = held_in(view).values()
    assert held.structure() and says(view) == [rules.off]
    # A question that says nothing of the word is given none of its rules.
    assert says(given("How many beds are there?", d)) == []


@LANGUAGES
@HOW
def test_a_rule_that_names_what_a_person_may_not_see_is_not_told_them(lang, how):
    """A column kept from them, or rows that are another's: nor that there is such a rule, what
    they are sent is to the letter what it is where there is none."""
    rules, ask = RULES[lang], SAID[lang].ask
    hidden = {"denied_columns": frozenset({"hotel.stays.state"})}
    d = ruled(lang, told(rules.off), told(rules.share), of="prices", **how)
    without = ruled(lang, told(rules.share), of="prices", **how)
    assert says(given(ask, d)) == [rules.off, rules.share]
    assert says(given(ask, d, **hidden)) == [rules.share]
    assert catalogs(given(ask, d, **hidden)) == catalogs(given(ask, without, **hidden))
    alone, none = (ruled(lang, *x, of="prices", **how) for x in ((told(rules.off),), ()))
    assert catalogs(given(ask, alone, **hidden)) == catalogs(given(ask, none, **hidden))

    names, another = rules.another
    whole = _departments(*names)
    sold = {"mapped": True, "table": "d.sale", "aggregation": "count"}
    d = DocumentDefinition(
        word="Sold", meaning="All that was sold", document_id="guide", usable=True, structure=sold
    )
    d._beside = d._beside._replace(in_it=[told(another), told(rules.share)])
    _, [theirs] = scoped(visible(whole, FIRST), [d], lambda _: True)
    assert [r.says for r in theirs._beside.in_it] == [rules.share]


@LANGUAGES
@pytest.mark.parametrize("of", ["", "prices"])
def test_a_term_adopted_from_the_document_is_given_the_rules_it_was_adopted_with(lang, of):
    word, rules = SAID[lang], RULES[lang]
    d = ruled(lang, told(rules.off), told(rules.memo, "memo"), of=of)
    term = TermKnowledge(
        term=word.word, meaning=d.meaning, source="document:guide", added_by="u",
        added_at="2026-12-28T00:00:00Z", document_definition=d.model_dump(mode="json"),
    )  # fmt: skip
    known = apply_changes(HOTEL, [TermAdd(term=term)])
    view = given(word.ask, view=known)
    assert says(view) == [rules.off] and bool(held_in(view)) is not of
    sent = "".join(json.dumps(t.model_dump(mode="json"), ensure_ascii=False) for t in view.terms)
    assert rules.memo not in sent + "".join(catalogs(view))
    # Said by the question alone: another's, or one whose meaning a person wrote anew, is theirs.
    assert says(given("How many beds are there?", view=known)) == []
    own = known.model_copy(update={"terms": [term.model_copy(update={"meaning": "What we ask."})]})
    assert says(given(word.ask, view=own)) == []


@LANGUAGES
@pytest.mark.parametrize("first", [True, False])
def test_a_word_its_document_defines_twice_is_given_the_rules_read_with_either(lang, first):
    rules, ask = RULES[lang], SAID[lang].ask
    with_it = ruled(lang, told(rules.off), of="prices")
    again = with_it.model_copy(update={"meaning": f"{with_it.meaning} 2", "calculation": None})
    both = [with_it, again] if first else [again, with_it]
    # As the registry gives them (pending): the rules by themselves, where nothing is held.
    with_it._beside, with_it.calculation = rules_beside(with_it), None
    assert [r.says for r in together(both)._beside.in_it] == [rules.off]
    assert says(given(ask, *both)) == [rules.off]


def built_on(word: str, *in_it: RuleLeft) -> DocumentDefinition:
    """A figure whose words name the other one."""
    says = f"The gap is the {word} less the rebate."
    d = definition("Gap", says, read_as_words=True, named=[("hotel.stays", "rebate")])
    d._beside = d._beside._replace(in_it=[*in_it])
    return d


@LANGUAGES
def test_the_rules_of_what_a_list_names_and_of_what_a_formula_is_built_on_are_given_too(lang):
    """The question says another word, and each of those is what it is answered by."""
    word, rules = SAID[lang], RULES[lang]
    price = ruled(lang, told(rules.off), of="prices", **BY_STRUCTURE)
    figures = [{"word": word.word, "definition": word.word}]
    listed = DocumentDefinition(
        word="Key figures", meaning="-", document_id="guide", usable=True, members=figures
    )
    view = given("Show the key figures.", listed, price)
    assert says(view) == [rules.off] and [of.said for of in rules_given(view)[0].of] == [False]
    # The rule of two words is given once, with both.
    gap = built_on(word.word, told(rules.off))
    [rule] = given(
        "What is the gap?", gap, ruled(lang, told(rules.off), of="prices")
    )._document_rules
    assert rule["bears_on"] == f"Gap; {word.word}" and [of.said for of in rule.of] == [True, False]


# ---- what the answer tells of them ------------------------------------------------------

STAYS = "FROM hotel.stays"
DAY = "came_at >= TIMESTAMP '2026-01-01 00:00:00'"


def unfound(view: KnowledgeSnapshot, sql: str, spec: QuerySpec | None = None) -> list[str]:
    """The rules an answer by this SQL says it could not confirm."""
    found = unfound_notes(view, spec, sql)
    assert {n.code for n in found} <= {UNFOUND}
    return [n.params["rules"] for n in found]


@LANGUAGES
@HOW
@pytest.mark.parametrize(
    ("rule", "sql", "shows"),
    [
        ("off", f"SELECT avg(price) {STAYS}", False),
        ("off", f"SELECT avg(price) {STAYS} WHERE state <> 'X'", True),
        ("off", f"SELECT avg(s.price) {STAYS} AS s WHERE NOT lower(s.state) = 'X'", True),
        ("off", f"SELECT avg(price) FILTER (WHERE state <> 'X') {STAYS}", True),
        ("off", f"SELECT avg(CASE WHEN state <> 'X' THEN price END) {STAYS}", True),
        ("off", f"SELECT avg(CASE state WHEN 'X' THEN NULL ELSE price END) {STAYS}", True),
        ("off", f"WITH s AS (SELECT * {STAYS} WHERE state <> 'X') SELECT avg(price) FROM s", True),
        # By the other codes of the column that the rule names.
        ("off", f"SELECT avg(price) {STAYS} WHERE state IN ('B', 'D')", True),
        # Shown, grouped by or joined by: nothing is left out by it.
        ("off", f"SELECT state, avg(price) {STAYS} GROUP BY state ORDER BY state", False),
        ("off", f"SELECT avg(a.price) {STAYS} a JOIN hotel.stays b ON a.state = b.state", False),
        ("off", f"SELECT avg(price) {STAYS} WHERE sort = '1' AND guests <> 2", False),
        ("off", "SELECT (", False),
        ("column", f"SELECT avg(price) {STAYS} WHERE guests IS NOT NULL", True),
        ("column", f"SELECT guests, avg(price) {STAYS} GROUP BY guests", False),
        ("share", f"SELECT avg(price * 0.1) {STAYS}", True),
        ("share", f"SELECT avg(price * 10 / 100) {STAYS}", True),
        ("share", f"SELECT avg(price) {STAYS} LIMIT 10", False),
        ("share", f"SELECT round(avg(price), 10), CAST(1 AS DECIMAL(10, 2)) {STAYS}", False),
        ("share", f"SELECT avg(price) {STAYS} WHERE left_at < came_at + INTERVAL '10' DAY", True),
        ("none", f"SELECT avg(price) {STAYS} WHERE beds > 0", True),
        ("none", f"SELECT coalesce(avg(price), 0) {STAYS}", False),
        # By what it says of no column by name.
        ("codes", f"SELECT avg(price) {STAYS} WHERE state NOT IN ('X', 'M')", True),
        ("codes", f"SELECT avg(CASE state WHEN 'X' THEN NULL ELSE price END) {STAYS}", True),
        ("codes", f"SELECT avg(price) {STAYS} WHERE state = 'B'", False),
        ("free", f"SELECT avg(price) {STAYS} WHERE price > 0", True),
        ("free", f"SELECT coalesce(avg(price), 0) {STAYS}", False),
    ],
)
def test_the_answer_says_which_rule_nothing_in_its_sql_is(lang, how, rule, sql, shows):
    word, the_rule = SAID[lang], getattr(RULES[lang], rule)
    view = given(word.ask, ruled(lang, told(the_rule), of="prices", **how))
    assert unfound(view, sql) == ([] if shows else [the_rule])
    if not shows:
        [said] = unfound_notes(view, None, sql)
        assert said.params["word"] == word.word and the_rule in said.text


@LANGUAGES
def test_a_code_is_found_by_the_name_the_catalog_has_for_it(lang):
    """The rule writes no code, and the column goes by another name."""
    called = {"en": "called off", "ko": "취소", "ja": "取り消"}[lang]
    rule = RULES[lang].off.replace("(state X)", "")
    stays = HOTEL.tables[0]
    named = [
        c.model_copy(update={"value_labels": {"X": ValueLabel(meaning=called)}})
        if c.name == "state"
        else c
        for c in stays.columns
    ]
    view = HOTEL.model_copy(update={"tables": [stays.model_copy(update={"columns": named})]})
    theirs = given(SAID[lang].ask, ruled(lang, told(rule), of="prices"), view=view)
    assert unfound(theirs, f"SELECT avg(price) {STAYS} WHERE state <> 'X'") == []
    assert unfound(theirs, f"SELECT avg(price) {STAYS} WHERE state <> 'Q'") == [rule]


@LANGUAGES
def test_what_a_definition_s_own_sentence_reads_shows_no_rule_of_it(lang):
    """The price is in every SQL of the stay price, whatever a rule says of it."""
    word = SAID[lang].word
    rule = told(f"{word}: a price that is not written is none.")
    for how in (BY_WORDS, BY_STRUCTURE):
        view = given(SAID[lang].ask, ruled(lang, rule, of="prices", **how))
        assert unfound(view, f"SELECT avg(price) {STAYS}") == [rule.says]
        assert unfound(view, f"SELECT avg(price) {STAYS} WHERE state <> 'X'") == [rule.says]


@LANGUAGES
def test_which_day_a_row_is_of_is_said_where_a_time_is_read_and_what_is_left_to_ask_never(lang):
    rules, ask = RULES[lang], SAID[lang].ask
    d = ruled(
        lang, told(rules.day, of_day=True), left=(told(rules.left),), of="prices", **BY_STRUCTURE
    )
    view = given(ask, d)
    assert says(view) == [rules.day, rules.left]
    assert unfound(view, f"SELECT avg(price) {STAYS}") == []
    assert unfound(view, f"SELECT avg(price) {STAYS} WHERE {DAY}") == [rules.day]
    by_that_day = f"SELECT avg(price) {STAYS} WHERE {DAY.replace('came', 'left')}"
    assert unfound(view, by_that_day) == []
    # Whether or not its own sentence reads that day; and of an SQL no one can read, it is said.
    of_it = d.model_copy(update={"named": [("hotel.stays", "left_at")]})
    assert unfound(given(ask, of_it), by_that_day) == []
    assert unfound(view, "SELECT (") == [rules.day]
    # A day's own name in a function of times is no word of the rule.
    english = ruled("en", told(RULES["en"].day, of_day=True), of="prices")
    by_day = f"SELECT date_trunc('day', came_at), avg(price) {STAYS} GROUP BY 1"
    assert unfound(given(SAID["en"].ask, english), by_day) == [RULES["en"].day]


@LANGUAGES
def test_what_is_computed_by_a_definition_carries_its_rules_and_those_it_is_built_on(lang):
    word, rules = SAID[lang], RULES[lang]
    view = given(word.ask, ruled(lang, told(rules.off), **BY_STRUCTURE))
    sql = f"SELECT avg(price) {STAYS}"

    def by(i: str) -> QuerySpec:
        measure = {"definition": i, "label": "-"}
        return QuerySpec.model_validate({"answerable": True, "measures": [measure]})

    assert unfound(view, sql) == [rules.off]
    assert unfound(view, sql, by(document_id("guide", word.word))) == []
    assert unfound(view, sql, by(document_id("guide", "Another"))) == [rules.off]
    of_gap = given("What is the gap?", built_on(word.word), ruled(lang, told(rules.off)))
    assert unfound(of_gap, sql) == [rules.off]
    assert unfound(of_gap, sql, by(document_id("guide", "Gap"))) == []


@LANGUAGES
def test_a_definition_given_by_the_question_and_by_the_answer_before_has_its_rules_once(lang):
    rules, ask = RULES[lang], SAID[lang].ask
    theirs = visible(HOTEL, DataScope(documents=frozenset({"document:guide"})))
    view = asked(ask, ruled(lang, told(rules.off), of="prices"), view=theirs, reads="guide")
    view = with_rules_beside(view, ask, view._document_definitions)
    [rule] = rules_given(view)
    assert len(rule.of) == 1 and unfound(view, f"SELECT avg(price) {STAYS}") == [rules.off]


def test_the_rules_of_one_word_are_said_together_each_cut_and_of_another_s_limit_none():
    rules = RULES["en"]
    long = "A stay of the harbour is none " + "that is far away " * 30
    d = ruled("en", told(rules.off), told(long), of="prices")
    view = given(SAID["en"].ask, d)
    [said] = unfound_notes(view, None, f"SELECT avg(price) {STAYS}")
    assert said.params["rules"] == f"{rules.off} / {long[:200]}"
    # Counted by a limit of the person's own, the word is not the document's, nor its rules.
    otherwise = note("held.otherwise", term=SAID["en"].word)
    assert said_once([otherwise], [said]) == ([otherwise], [])
    assert said_once([], [said]) == ([], [said])
    # Nobody else is told: neither who reads the whole data nor one with no such rule.
    assert unfound_notes(HOTEL, None, f"SELECT avg(price) {STAYS}") == []


@LANGUAGES
def test_an_answer_is_kept_with_each_document_whose_rule_its_writers_were_given(lang):
    """Shown later to nobody who may not read one of them, as any answer is."""
    rules, ask = RULES[lang], SAID[lang].ask
    d = ruled(lang, told(rules.off), told(rules.memo, "memo"), of="prices")
    for reads, kept in (("guide", {"guide"}), ("guide memo", {"guide", "memo"})):
        view = given(ask, d, reads=reads)
        read = read_with(view, view._document_definitions, ask, f"SELECT avg(price) {STAYS}")
        assert {key.partition("#")[0] for key in read} == kept
        assert {key for key in read if key.endswith("#taken")} == {f"{x}#taken" for x in kept}
