"""A rule that a document's reading placed on another word than the one that is computed
(Rule.about). Where its sentence does not say what it is of, it is of what the sentence before it
says; and what a reading takes from one that does not define that other word stands. A hotel's
stays; the models are fakes."""

from collections.abc import Collection
from typing import Any, NamedTuple

import pytest
from figure_sql import held_to_words
from test_calculation_rules import HOTEL, bears, definition, quoted, said, uses
from test_open_classes import Reads

from core.documents.bearings import Bearing
from core.documents.definition_rules import Rule, rules_saying
from core.documents.model import DocumentStatement
from core.knowledge.document_definitions import ReadCalculation
from core.query import document_calculation as dc
from core.query.definition_choice import definitions_said

# ---- what a rule is of, by the sentence it goes on from ------------------------------------


class Memo(NamedTuple):
    # A figure, what it is made of, and the figure by each of two ways, as a memo names them.
    word: str
    part: str
    old: str
    new: str
    # Its sentence on the figure, and the rule after it, which says what the figure is made of.
    opens: str
    rule: str
    # Another word it defines, a sentence of that, and one of no word.
    other: str
    of_other: str
    of_none: str


MEMOS = {
    "en": Memo(
        "Takings",
        "Nights",
        "Takings by the old way",
        "Takings by the new way",
        "From 1 May 2026 the takings are made another way.",
        "The nights on a cot are counted too.",
        "Good day",
        "A good day is told to everyone.",
        "The desk was told of it on Monday.",
    ),
    "ko": Memo(
        "매출",
        "숙박일",
        "옛 방식 매출",
        "새 방식 매출",
        "2026년 5월 1일부터 매출을 달리 낸다.",
        "간이침대에서 잔 숙박일도 센다.",
        "좋은 날",
        "좋은 날은 모두에게 알린다.",
        "프런트에는 월요일에 알렸다.",
    ),
    "ja": Memo(
        "売上",
        "宿泊日",
        "旧方式の売上",
        "新方式の売上",
        "2026年5月1日から売上の出し方を変える。",
        "簡易ベッドの宿泊日も数える。",
        "良い日",
        "良い日は全員に知らせる。",
        "フロントには月曜日に伝えた。",
    ),
}
LANGUAGES = pytest.mark.parametrize("lang", MEMOS)


def placed(
    m: Memo,
    *before: str,
    rule: str = "",
    on: Collection[str] = ("s0", "s1"),
    page: int = 1,
    after: str = "",
    term: str = "",
    quote: str | None = None,
) -> tuple[str, str]:
    """What the memo's rule is told to be of (about, kinds) to who reads the figure, with these
    sentences before it on its page (or on `page`) and `after` behind it; the last of those before
    is of `term`, and says `quote` in the document. Its reading placed the rule on `on`."""

    def at(s: DocumentStatement, segment: int, start: int) -> DocumentStatement:
        where = s.evidence.model_copy(update={"segment": segment, "start": start})
        return s.model_copy(update={"evidence": where})

    memo = [said(0, "metric", "18.", m.old), said(1, "metric", "20.", m.new)]
    memo.append(said(2, "metric", "900.", m.other))
    for n, text in enumerate(before):
        last = n == len(before) - 1
        s = said(10 + n, "fact", text, term if last else "", quote if last else None)
        memo.append(at(s, page, 100 * n))
    memo.append(at(said(3, "rule", rule or m.rule), 1, 1000))
    memo += [at(said(4, "fact", after), 1, 2000)] if after else []
    of = definitions_said(HOTEL, [m.old, m.new, m.other])
    says = definitions_said(HOTEL, [m.word, m.part])
    read = bears(Bearing(statement="s3", on=list(on)))
    found = set()
    # However the analysis lists them, they stand on the page where they do.
    for listed in (memo, memo[::-1]):
        given = {r.says: r for r in rules_saying(listed, says, [], read, [m.word, m.part], of)}
        # What each is of is said in the order they are listed in.
        about, kinds = (sorted(x.split(", ")) for x in given[rule or m.rule][3:5])
        found.add((", ".join(about), ", ".join(kinds)))
    [one] = found
    return one


def both_of(*words: str) -> str:
    return ", ".join(sorted(words))


@LANGUAGES
def test_a_rule_that_does_not_say_what_it_is_of_is_of_what_the_sentence_before_it_says(lang):
    """A memo opens with the figure, and goes on with what is counted for it. Its rules were
    placed on the figure by the old way and by the new, the only words it defines, and told as
    those words' to who reads the figure (2026-12-29)."""
    m = MEMOS[lang]
    ways = both_of(m.old, m.new)
    assert placed(m, m.opens) == ("", ways)
    # A sentence of no word stands between them, or it is said by the analysis's words alone, or
    # by the document's.
    assert placed(m, m.opens, m.of_none) == ("", ways)
    assert placed(m, m.opens, quote=m.of_none) == ("", ways)
    assert placed(m, m.of_none, quote=m.opens) == ("", ways)
    # Nothing on its page before it says the word.
    assert placed(m) == placed(m, m.of_none) == (ways, "")
    assert placed(m, m.opens, page=2) == placed(m, after=m.opens) == (ways, "")


@LANGUAGES
def test_the_nearest_sentence_that_says_a_word_of_the_document_is_the_one_it_goes_on_from(lang):
    m = MEMOS[lang]
    ways = both_of(m.old, m.new)
    assert placed(m, m.opens, m.of_other) == (ways, "")
    assert placed(m, m.of_other, m.opens) == ("", ways)
    # One of the figure by a single way alone does not say the figure, in its words or as what
    # it is the sentence of.
    assert placed(m, m.opens, f"{m.new}: 20.") == (ways, "")
    assert placed(m, m.opens, "20.", term=m.new) == (ways, "")


@LANGUAGES
def test_a_rule_that_says_what_it_is_of_goes_on_from_nothing(lang):
    m = MEMOS[lang]
    ways = both_of(m.old, m.new)
    for word in (m.other, m.new):
        assert placed(m, m.opens, rule=f"{word}: {m.rule}") == (ways, "")
    assert placed(m, m.of_other, rule=f"{m.word}: {m.rule}") == ("", ways)
    # Nor does the sentence before it make one of another word a rule of this.
    assert placed(m, m.opens, on=["s2"]) == (m.other, "")
    assert placed(m, m.opens, on=["s0", "s2"]) == (both_of(m.old, m.other), "")


def test_a_rule_that_names_a_word_defines_it_and_one_that_was_placed_on_it_does_not():
    memo = [said(0, "metric", "18.", "Good day"), said(1, "rule", "Nights over 9.", "Good day")]
    memo += [said(2, "rule", "Nights on a cot count."), said(3, "rule", "Nights are whole.")]
    read = bears(Bearing(statement="s2", on=["s0"]), Bearing(statement="s1", on=[]))
    says = definitions_said(HOTEL, ["Nights"])
    given = {r.says: r for r in rules_saying(memo, says, [], read, ["Nights"])}
    assert [(r.about, r.defines) for r in given.values()] == [
        ("Good day", True),
        ("Good day", False),
        ("", False),
    ]


def test_whether_it_defines_its_word_is_nothing_a_reading_is_kept_by_or_told():
    rule = Rule("Nights over 9.", about="Good day")
    assert rule.kept_by() == rule._replace(defines=True, always=True).kept_by()
    others = [{"about": ""}, {"kinds": "x"}, {"counts": True}, {"steps": True}]
    others += [{"at": "x"}, {"before": "x"}]
    for other in others:
        assert rule.kept_by() != rule._replace(**other).kept_by()
    assert rule._replace(at="x").kept_by() != rule._replace(before="x").kept_by()
    d = definition("Takings", "Takings are what the stays paid.")
    assert dc._given(d, [], [rule], {}) == dc._given(d, [], [rule._replace(defines=True)], {})


# ---- what is taken from one that is only placed on another word ----------------------------

# A word, a memo's rule that its reading placed on another, and that other word.
BIG = {
    "en": (
        "Full stay",
        "A stay is full with more than 3 guests.",
        "One with no more than 1 bed is not counted.",
        "Takings by the new way",
    ),
    "ko": (
        "객실이 찬 숙박",
        "객실이 찬 숙박은 손님이 3명을 넘는 숙박이다.",
        "침대가 1개 이하이면 세지 않는다.",
        "새 방식 매출",
    ),
    "ja": (
        "満室の宿泊",
        "満室の宿泊は客が3人を超える宿泊をいう。",
        "ベッドが1台以下のものは数えない。",
        "新方式の売上",
    ),
}
GUESTS, BEDS = "stays.guests > 3", "stays.guests > 3 AND stays.beds > 1"


def rows(sql: str, *use: str, **more: Any) -> dict:
    return {"kind": "condition", "condition": sql, "rules": uses(*use), **more}


def told(sql: str, *rules: Rule, says: str = BIG["en"][1], **more: Any) -> dict[str, str]:
    """What a reading of the full stays that carries out all of `rules` is told."""
    record = rows(sql, *["computed"] * len(rules), **more)
    found = held_to_words(HOTEL, definition("Full stay", says), [], record, rules)
    if isinstance(found, ReadCalculation):
        assert found.held is not None, found
        return {}
    return {f.code: f.said for f in found}


@pytest.mark.parametrize("lang", BIG)
def test_what_is_taken_from_a_rule_that_was_only_placed_on_another_word_stands(lang):
    """Sent back as the other word's, readings that had counted by such a rule took it out again,
    and so did those that were asked whether it was of theirs (2026-12-29)."""
    word, says, rule, other = BIG[lang]
    d = definition(word, says)
    given = Rule(rule, of="Memo.pdf", about=other)
    more, less = rows(BEDS, "computed"), rows(GUESTS, "unchanged")

    def read(*records: dict, of: Rule = given) -> tuple[bool | str, list[int], int]:
        """What two readings of three hold, the rules it carries out, and how often one was told
        anything."""
        model = Reads(*records)
        found = dc.read(model, "m", HOTEL, d, [d], "the catalog", [of])
        assert not model.records
        sent = [m[-1]["content"][0] for m in model.asked if "toolResult" in m[-1]["content"][0]]
        if not found.held:
            return found.why, [], len(sent)
        return "beds" in str(found.held["condition"]), found.carried or [], len(sent)

    # The reading is told where the rule was placed, and says itself whether it carries it out.
    [shown] = dc._given(d, [], [given], {})["rules"]
    assert shown["about"] == other
    assert read(more, more) == (True, [1], 0)
    assert read(less, less) == (False, [], 0)
    # What defines the other word is that word's alone, however often it is written.
    defines = given._replace(defines=True)
    [fault] = held_to_words(HOTEL, d, [], more, [defines])
    assert fault.code == "rule_of_another" and f"rule 1 is of {other!r}" in fault.said
    assert read(more, more, more, more, of=defines) == ("rule_of_another", [], 2)
    assert read(more, less, more, less, of=defines) == (False, [], 2)


def test_beside_a_rule_that_defines_another_word_one_that_was_placed_there_says_its_own():
    placed_on = Rule("One with no more than 1 bed is not counted.", about="Takings")
    defines = Rule("One over 900 is looked at.", about="Looks", defines=True)
    dear = f"{BEDS} AND stays.price > 900"
    for rules in ((defines, placed_on), (placed_on, defines)):
        found = told(dear, *rules)
        assert list(found) == ["rule_of_another"]
        n = rules.index(defines) + 1
        assert found["rule_of_another"].startswith(f"rule {n} is of 'Looks', not of this word")
        assert "no part of this calculation: 900. " in found["rule_of_another"]
    # What both say may be said of this word.
    both = placed_on._replace(says="One with no more than 1 bed, or 900, is not counted.")
    assert told(dear, defines, both) == {}


def test_a_value_and_a_day_are_the_calculation_s_as_a_number_is():
    off = {"codes": [quoted("X", "called off")]}
    rule = Rule("One called off is not counted, nor one due before 3 July 2026.", about="Takings")
    sql = f"{GUESTS} AND stays.state <> 'X' AND stays.due_at >= DATE '2026-07-03'"
    assert told(sql, rule, **off) == {}
    found = told(sql, rule._replace(defines=True), **off)
    assert list(found) == ["rule_of_another"]
    assert "X" in found["rule_of_another"] and "2026-07-03" in found["rule_of_another"]


# A condition of no number and no value, and the column it is told of beside what defines another
# word. A comparison passes over a row with no value there, and "or it has none" beside it says
# no more than all but those.
WORDLESS = {
    "none": ("stays.state IS NULL", "state"),
    "one it has": ("stays.left_at IS NOT NULL", "left_at"),
    "none, or one it is": ("stays.state IS NULL OR stays.state = 'D'", "state"),
    "none, or not that of another": ("stays.rebate IS NULL OR stays.state <> 'X'", "rebate"),
    "none, and not that": ("stays.state IS NULL AND stays.state <> 'X'", "state"),
    "one it has, or not that": ("stays.state IS NOT NULL OR stays.state <> 'X'", "state"),
    "all but": ("stays.state IS NULL OR stays.state <> 'X'", ""),
    "all but, the other way round": ("stays.state <> 'X' OR stays.state IS NULL", ""),
    "all but two": ("stays.state IS NULL OR stays.state NOT IN ('X', 'D')", ""),
    "all but each of two": (
        "stays.state IS NULL OR (stays.state <> 'X' AND stays.state <> 'D')",
        "",
    ),
    "all but those of a day": (
        "stays.state IS NULL OR stays.state <> 'X' OR stays.due_at >= DATE '2026-07-03'",
        "",
    ),
}


@pytest.mark.parametrize("what", WORDLESS)
def test_a_row_with_no_value_beside_all_but_one_is_no_condition_of_its_own(what):
    """ "All but those called off" is written with the rows that say nothing of it, which SQL would
    pass over, and was asked whose it is beside a rule of another word: of 46 readings most were
    sent back for nothing else (2026-12-29)."""
    sql, column = WORDLESS[what]
    own = (
        "A stay is full with more than 3 guests that was not called off, departed ones apart, "
        "or due from 3 July 2026 on."
    )
    codes = [quoted("X", "called off"), quoted("D", "departed")]
    more = {"codes": [c for c in codes if f"'{c['value']}'" in sql]}
    aside = [("not called off", "X"), ("departed ones apart", "D"), ("3 July 2026", "2026-07-03")]
    more["left_out"] = [{"quote": q, "why": "note"} for q, v in aside if v not in sql]
    rule = Rule("Those of the kitchen are told apart.", about="Takings", defines=True)
    found = told(f"{GUESTS} AND ({sql})", rule, says=own, **more)
    assert list(found) == (["rule_of_another"] if column else [])
    assert not column or f"the condition on {column}. " in found["rule_of_another"]


def test_all_but_those_that_begin_so_keep_the_rows_of_no_value_too():
    says = "A stay is full with more than 3 guests and a state that does not begin with X."
    rule = Rule("Those of the kitchen are told apart.", about="Takings", defines=True)
    sql = f"{GUESTS} AND (stays.state IS NULL OR stays.state NOT LIKE 'X%')"
    assert told(sql, rule, says=says) == {}
