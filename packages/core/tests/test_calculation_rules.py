"""A definition's calculation read with the rules of its document that bear on it, and with
the names the documents give its codes: a rule left out of it in silence would be left out of
every answer. A hotel's stays; the models are fakes."""

import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from figure_sql import as_written, held_to_words
from test_calculation_reading import Writes, col, num, op
from test_open_classes import Reads
from test_query_semantics import column, run, snapshot, table

from core.analysis.json_text import JsonField
from core.documents.bearings import Bearing, DocumentBearings
from core.documents.definition_rules import (
    Rule,
    in_their_paragraphs,
    limits_said,
    of_its_rows,
    rules_limiting,
    rules_of_rows,
    rules_on,
    rules_saying,
    scales,
    under_headings,
    words_changed,
)
from core.documents.given_rules import plain
from core.documents.model import DocumentStatement, Evidence, StatementShape
from core.knowledge.document_definitions import (
    DocumentDefinition,
    ReadCalculation,
    with_document_labels,
)
from core.knowledge.json_columns import with_field_columns
from core.knowledge.model import Concept, ValueLabel
from core.query import document_calculation as dc
from core.query.definition_choice import definitions_said
from core.query.held import HeldDefinition

STAYS = table(
    "hotel.stays",
    [
        column("stay_id", "string", "identifier"),
        column("state", "string", "code", values=["B", "D", "X", "Q"]),
        column("due_at", "timestamp", "time"),
        column("came_at", "timestamp", "time"),
        column("left_at", "timestamp", "time"),
        column("price", "double", "measure"),
        column("rebate", "double", "measure"),
        column("guests", "bigint", "measure"),
        column("beds", "bigint", "measure"),
        column("sort", "string", "code", values=["1", "2", "3"]),
    ],
    key_columns=["stay_id"],
)
CODES = {"table": "hotel.stays", "column": "state"}
NAMES = [("B", "booked"), ("D", "departed"), ("X", "called off")]


def definition(word: str, *quotes: str, of: str = "guide", version: int = 1, **extra: Any):
    return DocumentDefinition(
        word=word,
        meaning="\n".join(quotes),
        document_id=of,
        document_name=f"{of}.pdf",
        quotes=list(quotes),
        citations=[f"document:{of}#analysis-{version}/segment-0"],
        **extra,
    )


def hotel(stays=STAYS, names=NAMES):
    """The stays, their codes named by the document's own table of them."""
    labels = [CODES | {"value": v, "label": name} for v, name in names]
    labels += [CODES | {"column": "sort", "value": "2", "label": "walk-in"}]
    known = snapshot([stays])
    known._document_definitions = [
        definition("Stay states", "The states.", structure={"mapped": True, "code_labels": labels})
    ]
    return with_document_labels(known)


HOTEL = hotel()


def where(sign: str, value: Any, of: str = "state") -> dict:
    return {"table": "hotel.stays", "column": of, "op": sign, "value": value}


def over(aggregation: str, label: str, *filters: dict, **extra: Any) -> dict:
    return {
        "aggregation": aggregation,
        "table": "hotel.stays",
        "filters": list(filters),
        "label": label,
        **extra,
    }


def measures(*made: dict, **extra: Any) -> dict:
    return {"kind": "measures", "measures": list(made), **extra}


def uses(*each: str) -> list[dict]:
    return [{"n": n, "use": use} for n, use in enumerate(each, 1)]


def quoted(value: str, words: str) -> dict:
    return CODES | {"value": value, "words": words}


def read_as(d: DocumentDefinition, wrote: dict, *rules: Rule, named: tuple = (), view=HOTEL):
    return held_to_words(view, d, named, as_written(wrote), rules)


def held(d: DocumentDefinition, wrote: dict, *rules: Rule) -> HeldDefinition:
    found = read_as(d, wrote, *rules)
    assert isinstance(found, ReadCalculation) and found.held, found
    return HeldDefinition.model_validate(found.held)


def faults(d: DocumentDefinition, wrote: dict, *rules: Rule) -> list[str]:
    found = read_as(d, wrote, *rules)
    assert isinstance(found, list), found
    return [f.code for f in found]


# ---- which rules a definition is read with -------------------------------------------


def said(n: int, kind: str, text: str, term: str = "", quote: str | None = None):
    quote = text if quote is None else quote
    at = Evidence(segment=0, start=0, end=len(quote), quote=quote)
    return DocumentStatement(id=f"s{n}", kind=kind, term=term, text=text, evidence=at)


BOOK = [
    said(0, "rule", "Hours are counted in UTC."),
    said(1, "metric", "Takings are what the stays paid.", "Takings"),
    said(2, "rule", "A stay called off pays nothing."),
    said(3, "rule", "A late stay is one that left past noon.", "Late stay"),
    said(4, "rule", "Noon is the hotel's own.", quote="Noon is ours."),
    said(5, "metric", "Beds taken over beds.", "Fill"),
    said(6, "rule", "A cot is no bed."),
    said(7, "rule", "A stay called  off pays Nothing."),
    said(8, "rule", "Nobody read what this one is of."),
]


def bears(*each: Bearing, unread: tuple[str, ...] = ()) -> DocumentBearings:
    return DocumentBearings(
        project_id="p",
        document_id="guide",
        analysis_version=1,
        model="m",
        created_at=datetime(2026, 12, 24, tzinfo=UTC),
        bearings=list(each),
        unread=list(unread),
    )


KNOWN = bears(
    Bearing(statement="s0", every=True),
    Bearing(statement="s2", on=["s1"], role="counts"),
    Bearing(statement="s3", on=["s1"], role="computes"),
    Bearing(statement="s4", on=["s3"], role="date"),
    Bearing(statement="s6", on=["s5"], role="counts"),
    Bearing(statement="s7", on=["s1"], role="counts"),
    unread=("s8",),
)


def test_a_definition_s_rules_are_those_that_bear_on_it_and_on_them_in_the_document_s_order():
    found = rules_on(BOOK, KNOWN, ["takings"], ["Takings are what the stays paid."])
    # The rule of its rule, those of everything the document defines, and the one nobody
    # placed, which may be its own. One said twice is given once; another figure's is not.
    assert found == [
        Rule("Hours are counted in UTC."),
        Rule("A stay called off pays nothing."),
        Rule("A late stay is one that left past noon."),
        Rule("Noon is the hotel's own.", "Noon is ours."),
        Rule("Nobody read what this one is of."),
    ]
    assert Rule("A cot is no bed.") in rules_on(BOOK, KNOWN, ["Fill"], [])


def test_what_the_analysis_says_of_a_definition_past_its_quote_is_a_rule_of_it():
    more = said(9, "metric", "Wait runs to the door, from the hour booked.", "Wait", "Wait runs.")
    found = rules_on([*BOOK, more], KNOWN, ["Wait"], ["Wait runs."])
    assert found[-1] == Rule("Wait runs to the door, from the hour booked.", "Wait runs.")


def test_a_word_the_document_does_not_state_has_no_rules():
    assert rules_on(BOOK, KNOWN, ["Laundry"], []) == []
    # Of a word read as another document defines it: what this one rules of its own definition
    # of it, that definition left out, which is a second one and no rule of the first.
    beside = rules_on(BOOK, KNOWN, [], [], ["takings"])
    mine = Rule("Takings are what the stays paid.")
    assert mine not in beside
    assert beside == [r for r in rules_on(BOOK, KNOWN, ["Takings"], []) if r != mine]
    assert mine in rules_on(BOOK, KNOWN, ["Takings"], [], ["takings"])


def defined(n: int, term: str, text: str, *, negated: bool = False, passage: int = 1):
    """A definition of a passage, its shape as the reading model said it."""
    made = said(n, "definition", text, term)
    at = made.evidence.model_copy(update={"segment": passage})
    return made.model_copy(update={"evidence": at, "shape": StatementShape(negated=negated)})


# The grades of a machine's belts, each defined by itself, and what is given no grade.
BELTS = {
    "en": (
        ("Grade", "Every belt is graded by how far it is worn."),
        ("Good", "A belt worn by 10% at most is good."),
        ("Worn", "A belt worn by more than 10% is worn."),
        ("New", "A belt that ran for under 5 hours is not graded but written as new."),
        ("The grade goes by the wear of the belt.", "Hours are read off the meter."),
    ),
    "ko": (
        ("등급", "벨트마다 닳은 정도를 보고 등급을 매긴다."),
        ("양호", "10%까지 닳은 벨트는 양호이다."),
        ("마모", "10%보다 더 닳은 벨트는 마모이다."),
        ("신품", "돌린 시간이 5시간이 안 되는 벨트는 등급을 매기지 않고 신품으로 적는다."),
        ("등급은 벨트가 닳은 정도로 매긴다.", "시간은 계기에서 읽는다."),
    ),
    "ja": (
        ("等級", "ベルトごとに摩耗の度合いを見て等級をつける。"),
        ("良好", "摩耗が10%までのベルトは良好である。"),
        ("摩耗", "摩耗が10%を超えるベルトは摩耗である。"),
        ("新品", "運転が5時間に満たないベルトは等級をつけず、新品と書く。"),
        ("等級はベルトの摩耗の度合いでつける。", "時間は計器で読む。"),
    ),
}


def belts(lang: str = "en", negated: bool = True, passage: int = 1, **new: Any):
    """The page on the grades, by the ids s1 to s6, and what its last word is otherwise."""
    *words, last, (way, hours) = BELTS[lang]
    each = [defined(n, *word) for n, word in enumerate(words, 1)]
    last = defined(4, *last, negated=negated, passage=passage).model_copy(update=new)
    return [*each, last, said(5, "rule", way), said(6, "rule", hours)]


# The way of grading is ruled of the grade and its classes, and the meter of what says hours.
GRADED = Bearing(statement="s5", on=["s1", "s2", "s3"], role="computes")
METER = Bearing(statement="s6", on=["s4"], role="holds")


@pytest.mark.parametrize("lang", BELTS)
def test_what_is_given_no_class_is_a_rule_of_every_class_of_its_scale(lang):
    page, known = belts(lang), bears(GRADED, METER)
    grade, good, worn, new = (word for word, _ in BELTS[lang][:4])
    way, hours = BELTS[lang][4]
    for word, says in BELTS[lang][:3]:
        found = [r.says for r in rules_on(page, known, [word], [says])]
        # With it what is ruled of it, in the document's order.
        assert found == [BELTS[lang][3][1], way, hours]
    # Of a figure made of a class, and of the word as another document defines it.
    assert rules_on(page, known, ["Good belts", good], [BELTS[lang][1][1]])[0].says == page[3].text
    assert [r.says for r in rules_on(page, known, [], [], [worn])] == [page[3].text, way, hours]
    # No class is a rule of what is given none; what is given with it already is said once.
    assert [r.says for r in rules_on(page, known, [new], [page[3].text])] == [hours]
    words = [page[0].text, page[3].text]
    assert [r.says for r in rules_on(page, known, [grade, new], words)] == [way, hours]


@pytest.mark.parametrize(
    ("new", "graded", "given"),
    [
        ({}, {}, True),
        # The way of grading was placed on what is given no grade as well.
        ({}, {"on": ["s1", "s2", "s3", "s4"]}, True),
        ({}, {"on": ["s2", "s3"]}, True),
        # One class and what is none of it are no scale, nor is one word said twice.
        ({}, {"on": ["s2", "s4"]}, False),
        ({"term": "worn"}, {"on": ["s2", "s3"]}, False),
        # It says only what it is; it stands on another page; it is a figure, or of no word.
        ({"negated": False}, {}, False),
        ({"shape": None}, {}, False),
        ({"passage": 2}, {}, False),
        ({"kind": "metric"}, {}, False),
        ({"term": " "}, {}, False),
        # What they have in common is no way of computing, or it is every word's.
        ({}, {"role": "counts"}, False),
        ({}, {"role": "shown"}, False),
        ({}, {"role": None}, False),
        ({}, {"on": [], "every": True}, False),
    ],
)
def test_a_scale_is_the_words_of_one_page_that_one_way_of_computing_is_ruled_of(new, graded, given):
    page = belts(**new)
    rules = rules_on(page, bears(GRADED.model_copy(update=graded)), ["Good"], [page[1].text])
    assert (page[3].text in [r.says for r in rules]) is given


MILL = table(
    "mill.belts",
    [
        column("belt_id", "string", "identifier"),
        column("worn", "bigint", "measure", label="Worn, in %"),
        column("hours", "bigint", "measure", label="Hours run"),
    ],
    key_columns=["belt_id"],
)
RAN = [("a", 5, 40), ("b", 5, 3), ("c", 30, 90), ("d", 10, 5), ("e", 30, 2)]


@pytest.mark.parametrize("lang", BELTS)
def test_it_is_taken_out_of_each_class_whose_own_limit_stays(lang):
    """What is given no grade comes before every grade: of the belts each grade's own words
    say, those that hardly ran are none of it, and no other belt becomes one."""
    page, known, view = belts(lang), bears(GRADED, METER), snapshot([MILL])
    of = {"table": "mill.belts"}
    ran = {**of, "column": "hours", "op": ">=", "value": "5"}

    def rows(d: DocumentDefinition, kept: dict, rules: list[Rule], *first: str):
        use = [{"n": 1, "use": x} for x in first]
        use += [{"n": 2, "use": "computed"}, {"n": 3, "use": "unchanged"}]
        wrote = {"kind": "condition", "condition": kept, "rules": use}
        found = held_to_words(view, d, (), as_written(wrote), rules)
        if isinstance(found, list):
            return [f.code for f in found]
        belts_of = dc.alone(HeldDefinition.model_validate(found.held))
        return run(view, belts_of, {"mill.belts": RAN})[0][-1]

    for (word, says), sign, own, graded in (
        (BELTS[lang][1], "<=", 3, 2),  # a, b and d; b hardly ran
        (BELTS[lang][2], ">", 2, 1),  # c and e; e hardly ran
    ):
        d, rules = definition(word, says), rules_on(page, known, [word], [says])
        limit = {**of, "column": "worn", "op": sign, "value": "10"}
        assert rows(d, {"all_of": [limit, ran]}, rules, "computed") == graded
        assert rows(d, limit, rules, "unchanged") == own
        # Its own limit is no less its own for what comes before it, and none is held that
        # does not say what it does with that.
        assert rows(d, ran, rules, "computed") == ["number_unused"]
        assert rows(d, limit, rules) == ["rule_unanswered"]


# A scale under its own heading, whose classes are cut out of one sentence: what those numbers are
# of the heading's word alone says, and no rule tells how it goes. And what is given no class.
MOODS = {
    "en": (
        "4.2 Mood",
        ("Mood", "The mood of a hut goes by its lodgers of a month."),
        ("Lively", "over 20 it is lively"),
        ("Hushed", "under 5 it is hushed"),
        ("Untold", "A hut of under 4 nights is given no mood, and is written as untold."),
    ),
    "ko": (
        "4.2 분위기",
        ("분위기", "산장의 분위기는 한 달에 묵은 사람 수로 매긴다."),
        ("활기찬", "20명을 넘으면 활기찬 곳이고"),
        ("한산", "5명이 안 되면 한산이다"),
        ("미정", "나흘이 안 되는 산장은 분위기를 매기지 않고 미정이라 적는다."),
    ),
    "ja": (
        "4.2 雰囲気",
        ("雰囲気", "山小屋の雰囲気は、月の泊まりの数で付ける。"),
        ("陽気", "20人を超えれば陽気"),
        ("静か", "5人に満たなければ静か"),
        ("未定", "4晩に満たない山小屋には雰囲気を付けず、未定と書く。"),
    ),
}


def moods(lang: str = "en", *more: DocumentStatement, **last: Any):
    """The section on moods, by the ids s1 to s4, and what its last sentence is otherwise."""
    title, *words = MOODS[lang]
    each = [defined(n, *word) for n, word in enumerate(words, 1)]
    each[3] = defined(4, *words[3], negated=True).model_copy(update=last)
    return [*each, *more], {1: title, 2: "5. Beds"}


@pytest.mark.parametrize("lang", MOODS)
def test_what_a_scale_gives_no_class_is_told_under_its_own_heading(lang):
    page, under = moods(lang)
    _, (mood, way), *words, (none, says) = MOODS[lang]
    for word, own in words:
        # (Read beside the scale's word, a class is given no other one of it.)
        for those in ([word], [word, mood]):
            found = rules_on(page, bears(), those, [own, way], (), under, [word])
            assert [r.says for r in found] == [says]
    assert rules_on(page, bears(), [none, mood], [says, way], (), under, [none]) == []
    for word, own in ((mood, way), *words):
        assert rules_on(page, bears(), [word], [own]) == []
    # The scale's own word is given each class that its own sentences do not tell.
    found = rules_on(page, bears(), [mood], [way], (), under, [mood])
    assert [r.says for r in found] == [*(own for _, own in words), says]
    page[0].evidence.quote = f"{way} {words[0][1].upper()}, {words[1][1]}."
    found = rules_on(page, bears(), [mood], [way], (), under, [mood])
    assert [r.says for r in found] == [says]
    [scale] = scales(page, under)
    assert scale.word == mood
    ids = [[s.id for s in of] for of in (scale.own, scale.classes, scale.none)]
    assert ids == [["s1"], ["s2", "s3", "s4"], ["s4"]]


@pytest.mark.parametrize(
    ("title", "last", "more", "is_scale"),
    [
        ("Mood", {}, (), True),
        ("## 4.2. mood (of a hut)", {}, (), True),
        # A heading of more than the word, or of none it defines.
        ("4.2 Mood and beds", {}, (), False),
        ("4.2 Beds", {}, (), False),
        ("", {}, (), False),
        # It says only what it is, or is a figure, or a rule of no word.
        ("Mood", {"shape": StatementShape()}, (), False),
        ("Mood", {"shape": None}, (), False),
        ("Mood", {"kind": "metric"}, (), False),
        ("Mood", {"term": ""}, (), False),
        # One class and what is none of it are no scale: nor is one word said twice.
        ("Mood", {"term": "Hushed"}, (), False),
        ("Mood", {"term": "Hushed"}, (defined(5, "Merry", "over 10 it is merry"),), True),
        ("Mood", {"term": "lively"}, (defined(5, "Lively", "20 or more"),), False),
        # The last stands under another heading.
        ("Mood", {"evidence": Evidence(segment=2, start=0, end=1, quote="-")}, (), False),
    ],
)
def test_a_scale_stands_whole_under_the_heading_that_is_its_word(title, last, more, is_scale):
    page, under = moods("en", *more, **last)
    assert bool(scales(page, under | {1: title})) is is_scale


def test_a_class_a_page_says_twice_is_one():
    again = defined(7, "GOOD", "A good belt is left on.")
    page, twice = [*belts(), again], GRADED.model_copy(update={"on": ["s2", "s7"]})
    assert page[3].text not in [r.says for r in rules_on(page, bears(twice), ["Good"], [])]


def test_a_word_s_own_sentence_is_not_all_that_is_counted_of_it_where_a_rule_says_more():
    # The rules that bear on the very sentence: of no word, of another, of the word itself.
    assert words_changed(BOOK, KNOWN) == {"takings", "fill"}
    own = said(9, "rule", "A bed nobody made is no bed.", "Fill")
    of_it = bears(Bearing(statement="s9", on=["s5"], role="counts"))
    assert words_changed([*BOOK, own], of_it) == {"fill"}
    # Which day a row is of is a question's to ask for; what a rule says of a rule is its own.
    assert not words_changed(BOOK, bears(Bearing(statement="s4", on=["s3", "s1"], role="date")))
    assert not words_changed(BOOK, bears(Bearing(statement="s4", on=["s2"], role="counts")))
    # One of everything changes every word.
    every = bears(Bearing(statement="s0", every=True, role="once"))
    assert words_changed(BOOK, every) == {"takings", "late stay", "fill"}


def test_the_rules_of_which_rows_a_word_counts_are_those_placed_on_it():
    off, cot, again = (BOOK[n].text for n in (2, 6, 7))
    # (Which of its rules says how it is made, or of which day a row is, is none of them.)
    assert of_its_rows(BOOK, KNOWN, ["takings"]) == {off, again}
    assert of_its_rows(BOOK, KNOWN, [" FILL "]) == {cot}
    assert of_its_rows(BOOK, KNOWN, ["Takings", "Fill"]) == {off, again, cot}
    assert of_its_rows(BOOK, KNOWN, ["Late stay"]) == of_its_rows(BOOK, KNOWN, ["Rooms"]) == set()

    def placed(**of: Any) -> set[str]:
        return of_its_rows(BOOK, bears(Bearing(statement="s2", **of)), ["Takings"])

    assert placed(on=["s5", "s1"], role="once") == {off}
    # Of another word, of a rule of the word, of everything, or of another kind.
    for of in (
        {"on": ["s5"], "role": "counts"},
        {"on": ["s3"], "role": "counts"},
        {"every": True, "role": "counts"},
        {"on": ["s1"], "role": "missing"},
        {"on": ["s1"], "role": "date"},
    ):
        assert placed(**of) == set()


@pytest.mark.parametrize(
    ("words", "limits"),
    [
        ("A stay of 3 nights, or 3 Nights.", {("3", "n")}),
        ("A 3-night stay.", {("3", "n")}),
        ("3박 이상이거나 3 박.", {("3", "박")}),
        ("\uff13泊以上、\uff13 泊。", {("3", "泊")}),
        # What it is of tells one number from another.
        ("60분을 넘고 60장.", {("60", "분"), ("60", "장")}),
        ("Over 1,200.50 euros, or 3% (3 %) of it.", {("1200.5", "e"), ("3", "%")}),
        ("\uff13\uff05", {("3", "%")}),
        # A number of a name, or of nothing said, is no limit.
        ("Room B12, t0 and v2.5: 7.", set()),
    ],
)
def test_a_limit_is_a_number_and_what_it_is_of(words, limits):
    assert limits_said(words) == {(Decimal(n), of) for n, of in limits}


def test_what_else_is_ruled_by_a_limit_taken_from_a_rule_is_a_rule_of_the_same_rows():
    each = [
        said(0, "rule", "Only stays of 3 nights or more are counted."),
        said(1, "rule", "A 3-night stay is none.", quote="Under 3 nights is no stay, nor late."),
        said(2, "fact", "In May one stayed 3 nights."),
        said(3, "rule", "A room holds 3 guests."),
        said(4, "rule", "Late ones are none.", quote="Late, or under 3 nights: none."),
        said(5, "rule", "Under 3 nights is told by phone.", quote="Such ones we tell."),
    ]
    limits = {(Decimal(3), "n")}
    found = [r.says for r in rules_limiting(each, limits, [])]
    assert found == [each[n].text for n in (0, 1, 4, 5)]
    # What is given already is said once.
    assert [r.says for r in rules_limiting(each, limits, [each[4].text])] == [*found[:2], found[3]]
    assert rules_limiting(each, set(), []) == []


# Three figures of the stays, one of the guests, and how what is handed out twice is counted.
TWICE = {
    "en": (
        ("Late stay", "Dear stay", "Short stay", "Loyal guest"),
        "A wristband handed out twice to one guest is one wristband.",
    ),
    "ko": (
        ("늦은 숙박", "비싼 숙박", "짧은 숙박", "단골 손님"),
        "한 손님에게 두 번 준 손목띠는 하나로 본다.",
    ),
    "ja": (
        ("遅い宿泊", "高い宿泊", "短い宿泊", "常連の客"),
        "一人の客に二度渡した腕輪は一つとみなす。",
    ),
}


def twice(
    lang: str,
    *on: str,
    tables: tuple[str, ...] = ("hotel.stays",),
    says: str = "",
    quote: str | None = None,
    said_already: tuple[str, ...] = (),
    **bearing: Any,
) -> list[Rule]:
    """The rules of the rows of `tables` on a page that defines those words, its rule placed on
    `on` of them: each word but the last was read of the stays."""
    words, rule = TWICE[lang]
    each = [said(n, "definition", f"{word}: -.", word) for n, word in enumerate(words)]
    each.append(said(9, "rule", says or rule, quote=quote))
    read = {plain(word): {"hotel.stays"} for word in words[:3]}
    read[plain(words[3])] = {"hotel.guests"}
    placed = bears(Bearing(statement="s9", on=on, **{"role": "once", **bearing}))
    names = definitions_said(HOTEL, words)
    return rules_of_rows(each, placed, read, tables, names, said_already)


@pytest.mark.parametrize("lang", TWICE)
def test_how_rows_that_repeat_are_counted_is_ruled_of_every_figure_of_those_rows(lang):
    """2026-12-28: such a rule was placed on seven of the figures that count some rows and not
    on an eighth, which counted each one that repeats."""
    words, rule = TWICE[lang]
    assert twice(lang, "s0", "s1") == [Rule(rule)]
    assert twice(lang, "s0", "s1", tables=("hotel.beds", "hotel.stays")) == [Rule(rule)]
    # Of other rows than those it is of, and of one figure, which it may be of alone.
    assert twice(lang, "s0", "s1", tables=("hotel.guests",)) == []
    assert twice(lang, "s0") == twice(lang) == twice(lang, "s0", "s3") == []
    # One whose words name what it is of, as the page says it or as it was read.
    named = f"{words[0]}: {rule}"
    assert twice(lang, "s0", "s1", says=named) == twice(lang, "s0", "s1", quote=named) == []
    # What is given already is not said again.
    assert twice(lang, "s0", "s1", said_already=(f"- {rule}",)) == []


@pytest.mark.parametrize(
    "more", [{"role": "counts"}, {"role": "belongs"}, {"role": None}, {"on": [], "every": True}]
)
def test_a_rule_of_another_kind_or_of_everything_is_none_of_the_rows_alone(more):
    on = more.pop("on", ["s0", "s1"])
    assert twice("en", *on, **more) == []


def test_a_figure_and_what_is_made_of_it_are_not_two_figures_a_rule_is_of():
    words = [*TWICE["en"][0][:1], "Late stay share"]
    each = [said(n, "definition", f"{word}: -.", word) for n, word in enumerate(words)]
    each.append(said(9, "rule", TWICE["en"][1]))
    read = {plain(word): {"hotel.stays"} for word in [*words, "Dear stay"]}

    def found(*on: str) -> list[Rule]:
        of = bears(Bearing(statement="s9", on=on, role="once"))
        return rules_of_rows(each, of, read, ["hotel.stays"], definitions_said(HOTEL, words), [])

    assert found("s0", "s1") == []
    each.append(said(2, "definition", "Dear stay: -.", "Dear stay"))
    assert found("s0", "s1", "s2") == [Rule(TWICE["en"][1])]


@pytest.mark.parametrize("lang", TWICE)
def test_a_rule_stands_under_each_heading_its_document_says_it_under(lang):
    """2026-12-29: "in no figure of section 5" is no rule of what stands in section 3, and a rule
    said again under another heading is of what stands there too."""
    words, rule = TWICE[lang]
    each = [said(n, "rule", says) for n, says in enumerate((rule, words[0], rule, rule, "Twigs."))]
    each = [
        s.model_copy(update={"evidence": s.evidence.model_copy(update={"segment": n})})
        for s, n in zip(each, (8, 2, 5, 9, 4), strict=True)
    ]
    headings = {8: "Moss", 2: " Huts ", 5: words[1], 9: "Moss", 4: "", 3: "Else"}
    given = [Rule(rule), Rule(words[0], about="Hut"), Rule("Twigs."), Rule("Said by nobody.")]
    now = under_headings(given, each, headings)
    assert [r.at for r in now] == [f"Moss; {words[1]}", "Huts", "", ""]
    assert [r._replace(at="") for r in now] == given
    assert under_headings(given, each, {}) == given


@pytest.mark.parametrize("lang", TWICE)
def test_a_rule_is_led_by_what_stands_before_the_words_quoted_of_it(lang):
    """An analysis tells one sentence in the same words of its own twice, or another so: what
    stands before each is that of the one the rule was made of."""
    (word, other, *_), rule = TWICE[lang]
    each = [
        said(0, "rule", rule, quote=word),
        said(1, "rule", rule, quote=other),
        said(2, "rule", rule, quote=f" {other} "),
        said(3, "fact", other),
        said(4, "definition", word, word),
    ]
    asked: list[list[str]] = []

    def before(statements):
        asked.append([s.id for s in statements])
        return {s.id: f"{s.id}: " for s in statements if s.id != "s4"}

    given = [
        Rule(rule, other, of="x"),
        Rule(other, about=word),
        Rule(word),
        Rule("Said by nobody."),
    ]
    now = in_their_paragraphs(given, each, before)
    assert [r.before for r in now] == ["s1: ", "s3: ", "", ""]
    assert [r._replace(before="") for r in now] == given
    assert asked == [["s1", "s3", "s4"]]
    assert [r.shown() for r in now] == [f"s1: {other}", f"s3: {other}", "", ""]
    assert [r.words() for r in now] == [r.words() for r in given]


def test_the_limits_of_a_calculation_are_those_a_rule_of_it_says_and_its_words_do_not():
    d = definition("Long stay", "A stay of more than 2 guests that is not short.")
    of = {"id": dc.document_id(d.document_id, d.word), "term": d.word, "words": "-"}
    of |= {"table": "hotel.stays", "whole": True}
    each = [where(">", "2", "guests"), where(">=", "3", "beds"), where("<", "0.05", "rebate")]
    held = {**of, "kind": "condition", "condition": {"all_of": [*each, where("=", "1", "sort")]}}
    rules = [
        Rule("Short is under 3 nights."),
        Rule("One of over 2 guests.", "It has 5% off, 1 bed and 9 chairs."),
    ]
    limits = dc.limits_of_rules(held, [d], rules)
    assert limits == {(Decimal(3), "n"), (Decimal(5), "%")}
    assert not dc.limits_of_rules(held, [d], [])
    assert not dc.limits_of_rules(held | {"kind": "of an older form"}, [d], rules)
    # A word it is made of says it for it.
    assert dc.limits_of_rules(held, [d, definition("Short", "Under 3 nights.")], rules) == {
        (Decimal(5), "%")
    }


def test_another_document_s_rules_that_say_the_word_are_given_whatever_it_defines():
    """A memo changes a guide's figure in rules that bear on nothing of its own."""
    memo = [
        said(0, "metric", "Takings by the old way: 18.", "Old takings"),
        said(1, "rule", "From 1 May 2026 a cot is counted.", quote="Takings count a cot now."),
        said(2, "fact", "The takings of April stay as they are."),
        said(3, "rule", "The kitchen closes at ten."),
        said(4, "rule", "Takings are what the stays paid."),
    ]
    says = definitions_said(HOTEL, ["Takings"])
    assert rules_saying(memo, says, ["Takings are what the stays paid."]) == [
        Rule("From 1 May 2026 a cot is counted.", "Takings count a cot now."),
        Rule("The takings of April stay as they are."),
    ]


def test_a_rule_of_what_another_document_defines_says_what_it_is_of():
    """It says the word in passing: whose rule it is goes with it."""
    memo = [
        said(0, "metric", "Takings by the old way: 18.", "Old takings"),
        said(1, "rule", "From 1 May 2026 takings count a cot."),
        said(2, "rule", "The takings of a closed day are none."),
        said(3, "rule", "Such takings are shown apart."),
        said(4, "rule", "A day is good when its takings pass 900.", "Good day"),
        said(5, "rule", "Takings are in euros."),
        said(6, "rule", "The takings of a stay are its price."),
        said(7, "metric", "What a night costs.", "Price"),
    ]
    bearings = bears(
        Bearing(statement="s1", on=[]),
        Bearing(statement="s2", on=["s0"], role="empty"),
        Bearing(statement="s3", on=["s2"], role="shown"),
        Bearing(statement="s4", on=[]),
        Bearing(statement="s5", every=True),
        Bearing(statement="s6", on=["s0", "s7"], role="computes"),
    )
    says = definitions_said(HOTEL, ["Takings"])

    def about(*words: str, read: DocumentBearings | None = bearings) -> dict[str, str]:
        rules = rules_saying(memo, says, [], read, words)
        return {r.says.split()[-1]: r.about or (r.kinds and f"kinds {r.kinds}") for r in rules}

    # One of nothing the memo defines, or of all of it, may be of any word.
    of_none = {"cot.": "", "euros.": ""}
    # What it calls the old takings are takings: a rule of them that says the word may be its.
    old = "kinds Old takings"
    of_others = {"none.": old, "apart.": old, "900.": "Good day"}
    assert about("Takings", "price") == of_none | of_others | {"price.": ""}
    assert about("Takings") == of_none | of_others | {"price.": "Old takings, Price"}
    assert about("good  day", "Old takings", "Price") == dict.fromkeys(about("Takings"), "")
    # What its rules bear on not read, the words they define themselves are known.
    assert {k for k, of in about("Takings", read=None).items() if of} == {"900."}


@pytest.mark.parametrize(
    ("word", "old", "new", "rule", "alone", "another"),
    [
        (
            "Takings",
            "Takings by the old way",
            "Takings by the new way",
            "From 1 May 2026 takings count a cot.",
            "Takings by the new way are 18.",
            "Good day",
        ),
        (
            "매출",
            "옛 방식 매출",
            "새 방식 매출",
            "2026년 5월 1일부터 매출을 낼 때 간이침대도 센다.",
            "새 방식 매출은 18이다.",
            "좋은 날",
        ),
        (
            "売上",
            "旧方式の売上",
            "新方式の売上",
            "2026年5月1日から売上には簡易ベッドも数える。",
            "新方式の売上は18である。",
            "良い日",
        ),
    ],
)
def test_a_rule_of_kinds_of_the_word_that_says_the_word_may_be_of_the_word(
    word, old, new, rule, alone, another
):
    """A memo works an example by the old way and one by the new, and its rules hang on both."""
    memo = [said(0, "metric", "18.", old), said(1, "metric", "20.", new)]
    memo += [said(2, "rule", rule), said(3, "rule", alone)]
    memo.append(said(4, "metric", "900.", another))
    says = definitions_said(HOTEL, [word])

    def given(*on: str) -> dict[str, tuple[str, str]]:
        read = bears(Bearing(statement="s2", on=list(on)), Bearing(statement="s3", on=["s1"]))
        return {r.says: (r.about, r.kinds) for r in rules_saying(memo, says, [], read, [word])}

    assert given("s0", "s1")[rule] == ("", f"{old}, {new}")
    # One that says the kind alone says nothing of the word, and is that kind's.
    assert given("s0", "s1")[alone] == (new, "")
    # Nor is one of another word beside them.
    assert given("s0", "s4")[rule] == (f"{old}, {another}", "")
    assert given()[rule] == ("", "")
    # What it says is told as of kinds, and is carried out as a rule of the word is.
    of = Rule(rule, of="Memo.pdf", kinds=f"{old}, {new}")
    [told] = dc._given(definition(word, "."), [], [of], {})["rules"]
    assert (told["kinds"], "about" in told) == (f"{old}, {new}", False)
    many = where(">", "5", "guests")
    counts = {"kind": "condition", "condition": many, "rules": uses("computed")}
    rows = definition("Full stay", FULL)
    more = Rule("A full stay has more than 5 guests.", of="Memo.pdf")
    aside = {"left_out": [{"quote": "more than 3 guests", "why": "note"}]}
    assert held(rows, counts | aside, more._replace(kinds="Full stay of the old way")).whole
    other = more._replace(about="Stays to look at")
    assert held(rows, counts | aside, other).whole
    assert faults(rows, counts | aside, other._replace(defines=True)) == ["rule_of_another"]


@pytest.mark.parametrize(
    ("says", "quote", "kinds", "of_the_word"),
    [
        # The word stands beside its kinds in the analysis's words, or in the document's.
        ("From May takings count a cot.", "Old takings: a cot too.", ("Old takings",), True),
        ("Old takings count a cot.", "Takings count a cot.", ("Old takings",), True),
        ("Old takings count a cot.", "Old takings count a cot.", ("Old takings",), False),
        ("OLD TAKINGS count a cot.", "", ("Old takings",), False),
        # A longer kind is one, whatever shorter one it is made of.
        (
            "Old takings per new takings are worked out by hand.",
            "",
            ("Old takings", "Old takings per new takings"),
            False,
        ),
        # Another word of the definition's is not the one they are kinds of.
        ("Old takings are shown beside the rebate.", "", ("Old takings",), False),
        ("Old takings are shown beside takings and the rebate.", "", ("Old takings",), True),
    ],
)
def test_the_word_is_said_by_itself_beside_its_kinds(says, quote, kinds, of_the_word):
    memo = [said(n, "metric", "18.", kind) for n, kind in enumerate(kinds)]
    memo.append(said(7, "rule", says, quote=quote))
    bearing = bears(Bearing(statement="s7", on=[f"s{n}" for n in range(len(kinds))]))
    words = ["Takings", "Rebate"]
    [rule] = rules_saying(memo, definitions_said(HOTEL, words), [], bearing, words)
    named = ", ".join(kinds)
    assert (rule.about, rule.kinds) == (("", named) if of_the_word else (named, ""))


# ---- every rule given is answered ----------------------------------------------------

TAKINGS = definition("Takings", "Takings are what the stays paid.")
OFF = Rule("A stay called off pays nothing.")
SHOWN = Rule("Amounts are shown to 2 decimal places.")
PAID = over("sum", "Takings", where("!=", "X"), column="price")
OFF_SAID = [quoted("X", "called off")]


def test_a_calculation_is_held_where_every_rule_given_is_answered():
    kept = held(
        TAKINGS, measures(PAID, rules=uses("computed", "asked"), codes=OFF_SAID), OFF, SHOWN
    )
    rows = {"hotel.stays": [stay("a", "D", price=70.0), stay("b", "X", price=20.0)]}
    assert run(HOTEL, dc.alone(kept), rows) == [(70.0,)]


SAFE = Rule("The takings are put in the safe every evening.", of="Evening.pdf")


def test_a_calculation_keeps_the_rules_it_carries_out_and_none_it_was_only_read_beside():
    """By the number each was given under, as either reading of the words says it."""
    wrote = {
        use: measures(PAID, rules=uses("computed", use), codes=OFF_SAID)
        for use in ("asked", "unchanged", "computed")
    }
    for use, kept in (("asked", [1]), ("unchanged", [1]), ("computed", [1, 2])):
        found = read_as(TAKINGS, wrote[use], OFF, SAFE)
        assert (found.carried, found.checks) == (kept, dc.CHECKS)
    plain = measures(over("sum", "Takings", column="price"))
    assert read_as(TAKINGS, plain).carried == []

    def read(*uses_: str) -> ReadCalculation:
        model = Writes(*(wrote[use] for use in uses_))
        return dc.read(model, "m", HOTEL, TAKINGS, [TAKINGS], "the catalog", [OFF, SAFE])

    assert read("unchanged", "unchanged").carried == [1]
    assert read("unchanged", "computed").carried == read("computed", "asked").carried == [1, 2]


@pytest.mark.parametrize(
    ("word", "words", "rule", "name"),
    [
        ("Takings", "What the stays paid.", "The Evening  Purse is locked away.", "evening purse"),
        ("숙박료", "숙박이 낸 돈이다.", "저녁 마감액은 금고에 넣는다.", "저녁 마감액"),
        ("宿泊料", "宿泊の支払額である。", "夕方の締め額は金庫に入れる。", "夕方の締め額"),
    ],
    ids=["en", "ko", "ja"],
)
def test_a_figure_is_of_the_document_that_alone_writes_its_name(word, words, rule, name):
    """A question is shown the figure under it, whatever the reading calls the rule."""
    other, unlike = Rule(rule, of="Evening.pdf"), Rule("19:00.", of="Memo.pdf")
    every = uses("unchanged", "unchanged")
    named = measures(over("sum", name, column="price"), rules=every)
    assert read_as(definition(word, words), named, unlike, other).carried == [2]
    # Not where the definition writes it too, is called so, or a rule of its own document does.
    for own in (definition(word, words, f"= {name}"), definition(name, words)):
        assert read_as(own, named, unlike, other).carried == []
    assert read_as(definition(word, words), named, Rule(rule), other).carried == []
    # Nor of a name no document writes: what the reading calls the figure itself.
    called = measures(over("sum", "Σ", column="price"), rules=every)
    assert read_as(definition(word, words), called, unlike, other).carried == []


def stay(key: str, state: str, came: str = "", left: str = "", **held: Any) -> tuple:
    day = "2026-01-01 "
    return (
        key,
        state,
        None,
        day + came if came else None,
        day + left if left else None,
        held.get("price"),
        held.get("rebate"),
        held.get("guests"),
        held.get("beds"),
        held.get("sort"),
    )


def test_a_column_compared_with_another_is_a_value_of_every_row():
    """ "Came after it was due", of two readings: neither column was on the rows the two are
    computed on, and the comparison failed with the reading it was of."""

    def counted(*filters: dict) -> HeldDefinition:
        made = over("count", "late stays", *filters)
        by = {"id": dc.document_id("guide", "Late stays"), "term": "Late stays"}
        by |= {"kind": "measures", "table": "hotel.stays"}
        return HeldDefinition.model_validate(by | {"words": "-", "measures": [made], "whole": True})

    def pair(one: str, sign: str, other: str) -> dict:
        of = [{"table": "hotel.stays", "column": c} for c in (one, other)]
        return {"columns": {"column": of[0], "op": sign, "other": of[1]}}

    late = counted(pair("came_at", ">", "due_at"))
    assert dc.alike(HOTEL, late, counted(pair("due_at", "<", "came_at")))
    for other in ([pair("came_at", ">=", "due_at")], [pair("came_at", "<", "due_at")], []):
        assert not dc.alike(HOTEL, late, counted(*other))
    # Beside a day one of the two is compared with, which is written in words.
    may = where(">=", "2026-05-01", "due_at")
    since = counted(pair("came_at", ">", "due_at"), may)
    assert dc.alike(HOTEL, since, counted(may, pair("due_at", "<", "came_at")))
    assert not dc.alike(HOTEL, since, late)
    assert not dc.alike(HOTEL, since, counted(may))


def test_a_rule_left_unanswered_or_answered_two_ways_is_told():
    left = measures(PAID, rules=uses("computed"), codes=OFF_SAID)
    [fault] = read_as(TAKINGS, left, OFF, SHOWN)
    assert fault.code == "rule_unanswered" and "2" in fault.said
    both = [*uses("computed", "asked"), {"n": 2, "use": "computed"}]
    assert faults(TAKINGS, measures(PAID, rules=both, codes=OFF_SAID), OFF, SHOWN) == [
        "rule_unanswered"
    ]


def test_a_rule_said_to_be_carried_out_is_where_the_codes_it_names_are_looked_at():
    """ "One called off pays nothing", carried out by a sum that never asks whether it was."""
    takings = definition("Takings", "Takings are what the stays paid.")
    off = Rule("A stay called off pays nothing.")
    total = over("sum", "takings", column="price")
    said = {"rules": uses("computed")}
    assert faults(takings, measures(total, **said), off) == ["rule_uncounted"]
    kept = over("sum", "takings", where("!=", "X"), column="price")
    held(takings, measures(kept, codes=[quoted("X", "called off")], **said), off)
    # By another code of that column, or where it changes nothing or is named in passing.
    gone = over("sum", "takings", where("=", "D"), column="price")
    left = [quoted("D", "departed")]
    held(takings, measures(gone, codes=left, **said), Rule("Called off or not, only departed pay."))
    held(takings, measures(total, rules=uses("unchanged")), off)
    aside = {"left_out": [{"quote": "called off", "why": "note"}], **said}
    held(takings, measures(total, **aside), Rule("All pay, called off by phone or by letter."))
    # What the defined word itself is called names no code.
    held(
        definition("Booked", "Booked is what the stays pay."),
        measures(total, **said),
        Rule("Booked is in euros."),
    )
    # Nor does another name of what is counted: a guest some call a walk-in is any guest.
    guest = Concept(name="guest", label="Guest", synonyms=["walk-in"], identifiers=[])
    known = HOTEL.model_copy(update={"concepts": [guest]})
    assert definitions_said(known, ["walk-in"])("A guest pays the price.")
    every = [Rule("A guest pays the price.")]
    found = read_as(takings, measures(total, **said), *every, view=known)
    assert isinstance(found, ReadCalculation) and found.held, found


@pytest.mark.parametrize(
    ("word", "says", "unsaid"),
    [
        (
            "Rooms in use",
            "Rooms in use is the stays that were not called off.",
            "A stay with no state is taken as booked.",
        ),
        (
            "사용 객실",
            "사용 객실은 called off가 아닌 투숙의 수다.",
            "상태가 비어 있는 투숙은 booked로 본다.",
        ),
        (
            "使用室数",
            "使用室数は called off でない宿泊の数である。",
            "状態が空欄の宿泊は booked とみなす。",
        ),
    ],
)
def test_a_row_of_no_code_is_read_as_the_one_the_document_takes_it_for(word, says, unsaid):
    """2026-12-27: `COALESCE(state, 'B') <> 'X'`, "with no state it is booked", was told to be a
    text where a number is computed, and written otherwise it was the same rows."""
    rows = {"hotel.stays": [stay("a", "D"), stay("b", "X"), stay("c", None), stay("d", "Q")]}
    told = {"rules": uses("computed"), "says_how": says}
    told["codes"] = [quoted("X", "called off"), quoted("B", "booked")]

    def counted(sql: str) -> HeldDefinition:
        count = {"label": "n", "sql": f"COUNT(stays.*) FILTER (WHERE {sql})"}
        wrote = {"kind": "measures", "measures": [count], **told}
        found = dc.held_to_words(HOTEL, definition(word, says), (), wrote, [Rule(unsaid)])
        assert isinstance(found, ReadCalculation) and found.held, found
        return HeldDefinition.model_validate(found.held)

    kept = counted("COALESCE(stays.state, 'B') <> 'X'")
    assert run(HOTEL, dc.alone(kept), rows) == [(3,)]
    for same in ("stays.state IS NULL OR stays.state <> 'X'", "stays.state <> 'X'"):
        assert dc.alike(HOTEL, kept, counted(same))
    # Taken as one of those called off it is not among the others.
    other = counted("COALESCE(stays.state, 'X') <> 'X'")
    assert run(HOTEL, dc.alone(other), rows) == [(2,)]
    assert not dc.alike(HOTEL, kept, other)


def test_a_code_a_field_is_kept_under_is_looked_at_where_the_field_is_read():
    """What was given back of each state is written under the state's own code."""
    fields = [JsonField(path=["back", code], kind="number", seen=3) for code in ("X", "D")]
    back = column("sums", "string", "dimension").model_copy(update={"json_fields": fields})
    stays = STAYS.model_copy(update={"columns": [*STAYS.columns, back]})
    view = with_field_columns(hotel(stays))
    given_back = definition("Given back", "What the stays were given back, added up.")
    rule = Rule("What a stay called off was given back counts.")

    def read(field: str):
        sql = {"label": "back", "sql": f"SUM(stays.sums.back.{field})"}
        wrote = {"kind": "measures", "measures": [sql], "rules": uses("computed")}
        return held_to_words(view, given_back, [], wrote, [rule])

    found = read("X")
    assert isinstance(found, ReadCalculation) and found.held, found
    other = read("D")
    assert isinstance(other, list) and [f.code for f in other] == ["rule_uncounted"]


@pytest.mark.parametrize(
    ("called", "rule"),
    [
        ("pool", "A stay that waits at the pool is counted from the bell as before."),
        ("수영장", "수영장에서 기다린 손님의 숙박은 예전처럼 벨이 울린 때부터 센다."),
        ("プール", "プールで待つ客の宿泊は、これまでどおり呼び鈴から数える。"),
    ],
)
def test_what_a_json_column_s_own_keys_are_called_is_no_code_to_who_reads_none(called, rule):
    """The marks a stay gives each thing of the house are kept under that thing's key, and the
    guide says what each key is. A rule that says such a thing names no kind of stay."""

    def marked(name: str, *paths: list[str]):
        fields = [JsonField(path=path, kind="number", seen=3) for path in paths]
        made = column(name, "string", "attribute")
        return made.model_copy(update={"json_fields": fields})

    marks = marked("marks", ["pol"], ["bed"], ["spa", "tub"])
    stays = STAYS.model_copy(
        update={"columns": [*STAYS.columns, marks, marked("extras", ["cot"], ["fan"])]}
    )

    def told(value: str, sql: str) -> list[str]:
        """What is said back of a calculation, where `value` is what the guide calls so."""
        labels = [{"table": "hotel.stays", "column": "marks", "value": value, "label": called}]
        known = snapshot([stays])
        known._document_definitions = [
            definition("Marks", "The marks.", structure={"mapped": True, "code_labels": labels})
        ]
        found = held_to_words(
            with_field_columns(with_document_labels(known)),
            definition("Counted", "What is added up of the stays."),
            [],
            {
                "kind": "measures",
                "measures": [{"label": "n", "sql": sql}],
                "rules": uses("computed"),
            },
            [Rule(rule)],
        )
        return [] if isinstance(found, ReadCalculation) else [f.code for f in found]

    assert told("pol", "SUM(stays.guests)") == []
    assert told("spa", "SUM(stays.guests)") == []
    # The keys of another column tell nothing of whether this one's are read.
    assert told("pol", "SUM(stays.extras.cot)") == []
    # One that adds the marks up, and this thing's are not in it, does not do what is said of it.
    assert told("pol", "SUM(stays.marks.bed)") == ["rule_uncounted"]
    assert told("pol", "SUM(stays.marks.pol)") == []
    # What is no key of the column is a code its values hold.
    assert told("old", "SUM(stays.guests)") == ["rule_uncounted"]


@pytest.mark.parametrize(
    ("words", "says", "quote", "clause"),
    [
        (
            "Takings are what the stays paid: up to 90 is a small one (called off or not).",
            "Takings up to 90 are small (called off or not).",
            "Takings are what the stays paid: up to 90 is a small one",
            "up to 90 is a small one (called off or not)",
        ),
        (
            "Takings는 숙박이 낸 돈이다. 90까지는 소액이다(called off 포함).",
            "Takings가 90까지면 소액(called off 포함).",
            "90까지는 소액이다",
            "90까지는 소액이다(called off 포함)",
        ),
        (
            "Takingsは宿泊の支払額である。90までは少額とする(called offを含む)。",
            "Takingsが90までなら少額(called offを含む)。",
            "90までは少額とする",
            "90までは少額とする(called offを含む)",
        ),
    ],
)
def test_a_code_named_in_a_clause_left_out_is_named_in_passing_however_the_analysis_words_it(
    words: str, says: str, quote: str, clause: str
):
    """2026-12-25: "0.2 to 0.5 is moderate (occasional comments)" was refused for a code called
    Occasional of another column, and again with that clause left out as it was told to."""
    takings = definition("Takings", words)
    total = over("sum", "takings", column="price")
    small = measures(total, rules=uses("computed"))
    assert "rule_uncounted" in faults(takings, small, Rule(says, quote))
    aside = small | {"left_out": [{"quote": clause, "why": "note"}]}
    assert "rule_uncounted" not in faults(takings, aside, Rule(says, quote))
    # Where the document's own words of the rule still say it, or the rule is left out whole.
    still = Rule(says, f"{quote}. A stay called off pays nothing.")
    assert "rule_uncounted" in faults(takings, aside, still)
    assert "rule_uncounted" in faults(takings, aside, Rule("One called off is out.", clause))


@pytest.mark.parametrize(
    ("says", "quote", "clauses"),
    [
        (
            "Special cases: a late stay pays in full; one called off is told by phone.",
            "1. Late. The full price is due. 2. Called off. The desk tells the guest by phone.",
            ("one called off is told by phone", "2. Called off."),
        ),
        (
            "특별한 경우: 늦은 숙박은 전액을 낸다; called off는 전화로 알린다.",
            "1. 늦음. 전액을 받는다. 2. called off. 손님에게 전화로 알린다.",
            ("called off는 전화로 알린다", "2. called off."),
        ),
        (
            "例外は二つ。遅い宿泊は全額を払う。called offは電話で知らせる。",
            "1. 遅れ。全額を受け取る。2. called off。客に電話で知らせる。",
            ("called offは電話で知らせる", "2. called off。"),
        ),
    ],
)
def test_a_code_named_in_a_clause_left_out_of_one_wording_of_a_rule_is_in_the_other_s_too(
    says: str, quote: str, clauses: tuple[str, str]
):
    """2026-12-27: a rule of several cases is said in the analysis's words and in the document's.
    The clause left out of the one names the code by the case, and the other still did."""
    takings = definition("Takings", "Takings are what the stays paid.")
    both = Rule(says, quote)
    total = measures(over("sum", "takings", column="price"), rules=uses("computed"))
    assert faults(takings, total, both) == ["rule_uncounted"]
    for clause in clauses:
        held(takings, total | {"left_out": [{"quote": clause, "why": "note"}]}, both)
    # Said in another clause of each as well, it is not all of it that is left out.
    more = Rule(f"{says} A stay called off pays nothing.", f"{quote} One called off is free.")
    aside = total | {"left_out": [{"quote": clause, "why": "note"} for clause in clauses]}
    assert faults(takings, aside, more) == ["rule_uncounted"]
    # Nor is a code that no clause left out names, whichever of the two names it.
    free = "One still booked pays nothing."
    for other in (Rule(f"{says} {free}", quote), Rule(says, f"{quote} {free}")):
        assert faults(takings, aside, other) == ["rule_uncounted"]


# What a sentence leaves out by the name of a code, as each language writes it of a thing; and
# one that names the code in passing, with the clause that does.
BUT_FOR = {
    "en": ("Takings are the prices of the stays, but for those called off.", "called off"),
    "en, joined": ("Takings are the prices of the stays. Called-off stays are out.", "called off"),
    "ko": ("매출은 취소 건을 뺀 숙박 요금의 합이다.", "취소"),
    "ko, with an ending": ("매출은 숙박 요금의 합이다. 취소된 숙박은 넣지 않는다.", "취소"),
    "ja": ("売上は、取消の宿泊を除いた料金の合計である。", "取消"),
    "ja, with an ending": ("売上は料金の合計である。取消された宿泊は入れない。", "取消"),
}  # fmt: skip


def called_so(names: dict[str, str]):
    """The stays and the trips of a hotel, with what its guide calls the code X of each."""
    of = [column("trip_id", "string", "identifier"), column("state", "string", "code")]
    known = snapshot([STAYS, table("hotel.trips", of, key_columns=["trip_id"])])
    labels = [
        {"table": at, "column": "state", "value": "X", "label": name} for at, name in names.items()
    ]
    known._document_definitions = [
        definition("States", "The states.", structure={"mapped": True, "code_labels": labels})
    ]
    return with_document_labels(known)


@pytest.mark.parametrize("said", BUT_FOR)
def test_what_a_definition_leaves_out_by_the_name_of_a_code_is_looked_at(said):
    """By its own sentence as by a rule's: what is left out of a number in words was held with
    it in, though both readings dropped it alike."""
    words, called = BUT_FOR[said]
    view = called_so({"hotel.stays": called})
    takings = definition("Takings", words, kind="metric")
    total = over("sum", "takings", column="price")

    def told(wrote: dict, *rules: Rule) -> list[str]:
        d = definition("Takings", "Takings are what the stays paid.") if rules else takings
        found = read_as(d, wrote, *rules, view=view)
        return [] if isinstance(found, ReadCalculation) else [f.code for f in found]

    assert told(measures(total)) == ["code_uncounted"]
    kept = over("sum", "takings", where("!=", "X"), column="price")
    written = "Called-off" if "Called-off" in words else called
    code = {"codes": [quoted("X", written)]}
    assert told(measures(kept, **code)) == []
    aside = {"left_out": [{"quote": written, "why": "note"}]}
    assert told(measures(total, **aside)) == []
    # So it is of a rule said to be carried out.
    use = {"rules": uses("computed")}
    assert told(measures(total, **use), Rule(words)) == ["rule_uncounted"]
    assert told(measures(kept, **use, **code), Rule(words)) == []


def test_a_code_of_a_table_a_definition_does_not_read_is_said_in_passing():
    """In its own words: a rule answers for each code it names, wherever that is."""
    says = "Guests are those the stays were for, a trip called off or not."
    d = definition("Guests", says, kind="metric")
    guests = measures(over("sum", "guests", column="guests"))
    found = read_as(d, guests, view=called_so({"hotel.trips": "called off"}))
    assert isinstance(found, ReadCalculation) and found.held, found
    both = called_so({"hotel.trips": "called off", "hotel.stays": "called off"})
    [fault] = read_as(d, guests, view=both)
    assert fault.code == "code_uncounted" and "(called off)" in fault.said


# What a figure is, a rule of its rows, and the common word of that rule that is what a code is
# called by as well.
IN_PASSING = {
    "en": (
        "Takings are the prices of the stays.",
        "A stay is of the day its guest was expected to arrive.",
        "expected",
    ),
    "ko": ("매출은 숙박 요금의 합이다.", "숙박은 손님이 오기로 예정된 날의 것이다.", "예정"),
    "ja": ("売上は料金の合計である。", "宿泊は、客の到着が予定された日のものである。", "予定"),
}


@pytest.mark.parametrize("own", [False, True], ids=["of a rule", "of its own words"])
@pytest.mark.parametrize("language", IN_PASSING)
def test_a_name_said_in_passing_is_asked_of_once_and_so_answered(language, own):
    """No code tells a name from the common word it is: a reading that wrote the same after it
    was asked was lost for it, and what each of 15 lost so computed was right (2026-12-28)."""
    figure, rule, called = IN_PASSING[language]
    view = called_so({"hotel.stays": called})
    takings = definition("Takings", *([figure, rule] if own else [figure]), kind="metric")
    use = {} if own else {"rules": uses("computed")}
    total = measures(over("sum", "Takings", column="price"), **use)
    left = over("sum", "Takings", where("!=", "X"), column="price")
    kept = measures(left, codes=[quoted("X", called)], **use)
    code = "code_uncounted" if own else "rule_uncounted"
    rows = {"hotel.stays": [stay("a", "D", price=70.0), stay("b", "X", price=20.0)]}

    def read(*records: dict) -> Any:
        """What two readings of three hold, by what it comes to; else why none does."""
        model = Writes(*records)
        rules = [] if own else [Rule(rule)]
        found = dc.read(model, "m", view, takings, [takings], "the catalog", rules)
        assert not model.records
        # Each is told of it once, and in the same words as ever.
        said = [m["content"][0]["toolResult"]["content"][0]["text"] for m in model.asked[1][2:]]
        assert len(said) == 1 and f"{called})" in said[0]
        if found.held is None:
            return found.why
        return run(view, dc.alone(HeldDefinition.model_validate(found.held)), rows)

    [fault] = held_to_words(view, takings, [], as_written(total), [] if own else [Rule(rule)])
    assert fault.code == code and len(fault.asks) == 1
    assert read(total, total, total, total) == [(90.0,)]
    # Mended, it is held as it is then; and what one insists on is one reading's word.
    assert read(total, kept, kept) == read(total, total, kept, kept) == [(70.0,)]
    assert read(total, total, kept, total, total) == [(90.0,)]


def test_what_was_not_asked_of_a_name_is_not_answered():
    view = hotel(names=[("B", "expected"), ("X", "called off")])
    day = Rule("A stay is of the day its guest was expected to arrive.")
    total = over("sum", "Takings", column="price")

    def read(*each: tuple[str, str]) -> ReadCalculation:
        model = Writes(*(measures(total, rules=uses(*two)) for two in each))
        found = dc.read(model, "m", view, TAKINGS, [TAKINGS], "the catalog", [day, OFF])
        assert not model.records
        return found

    one, said = ("computed", "asked"), ("computed", "computed")
    # Asked of the one, it says as much of the other: that one it was not asked of.
    assert read(one, said, one, said).why == "rule_uncounted"
    # Asked of both, it is taken at its word for both; and says of one that it is not written.
    assert read(said, said, said, said).held is not None
    found = read(said, ("computed", "unwritten"))
    assert (found.held, found.why, [x.name for x in found.lacks]) == (None, "open", [OFF.says])


# A figure, the rule of its document on which rows it counts, what that calls their code, and one
# that takes none away.
WHICH_ROWS = {
    "en": (
        "Takings are the prices of the stays.",
        "A stay called off is no part of them.",
        "called off",
        "Prices are shown without cents.",
    ),
    "ko": (
        "매출은 숙박 요금의 합이다.",
        "취소된 숙박은 넣지 않는다.",
        "취소",
        "요금은 끝자리 없이 적는다.",
    ),
    "ja": (
        "売上は料金の合計である。",
        "取消の宿泊は入れない。",
        "取消",
        "料金は端数なしで示す。",
    ),
}


@pytest.mark.parametrize("language", WHICH_ROWS)
def test_a_rule_that_takes_rows_away_is_left_to_whoever_asks_only_where_it_is_said_twice(language):
    """Whoever asks is told of no row that is left out. The rule may name the code in passing all
    the same: a reading that says so again is taken at its word."""
    figure, rule, called, of_a_list = WHICH_ROWS[language]
    view = called_so({"hotel.stays": called})
    takings = definition("Takings", figure, kind="metric")
    left = measures(over("sum", "Takings", column="price"), rules=uses("asked"))
    kept = measures(
        over("sum", "Takings", where("!=", "X"), column="price"),
        codes=[quoted("X", called)],
        rules=uses("computed"),
    )
    rows = {"hotel.stays": [stay("a", "D", price=70.0), stay("b", "X", price=20.0)]}

    def read(*records: dict, says: str = rule, counts: bool = True) -> tuple[list, list[int]]:
        model = Writes(*records)
        of = [Rule(says, counts=counts)]
        found = dc.read(model, "m", view, takings, [takings], "the catalog", of)
        assert not model.records and found.held is not None, found
        held = dc.alone(HeldDefinition.model_validate(found.held))
        return run(view, held, rows), found.asked

    [fault] = held_to_words(view, takings, [], as_written(left), [Rule(rule, counts=True)])
    assert fault.code == "rows_left" and f"(1: {called})" in fault.said
    assert read(left, kept, kept) == ([(70.0,)], [])
    assert read(left, left, left, left) == ([(90.0,)], [1])
    # One that names no code, and one its document places on no word, are so by the first word.
    assert read(left, left, says=of_a_list) == read(left, left, counts=False) == ([(90.0,)], [1])


def test_of_each_rule_that_takes_rows_away_a_reading_is_asked_by_the_code_it_names():
    view = called_so({"hotel.stays": "called off"})
    rules = [Rule(says, counts=True) for says in ("None called off.", "A cot pays.", "Called off?")]
    left = measures(over("sum", "Takings", column="price"), rules=uses("asked", "asked", "asked"))
    [fault] = held_to_words(view, TAKINGS, [], as_written(left), rules)
    assert "(1: called off; 3: called off)" in fault.said
    assert fault.asks == {"left 1: called off", "left 3: called off"}
    # A calculation that reads the column looked at what they say.
    kept = measures(
        over("sum", "Takings", where("!=", "X"), column="price"),
        codes=[quoted("X", "called off")],
        rules=uses("computed", "asked", "asked"),
    )
    assert isinstance(held_to_words(view, TAKINGS, [], as_written(kept), rules), ReadCalculation)


# A word that is two others of its document side by side, those, and what it says of them.
BESIDE = {
    "en": (
        "Guests / Beds",
        ("Guests", "Beds"),
        "Guests are those who stayed. Beds are those they slept in.",
    ),
    "ko": ("손님·이불", ("손님", "이불"), "손님은 묵은 사람이다. 이불은 그들이 덮은 것이다."),
    "ja": (
        "宿泊客・寝台",
        ("宿泊客", "寝台"),
        "宿泊客は泊まった人である。寝台はその人たちが寝たものである。",
    ),
}


@pytest.mark.parametrize("language", BESIDE)
def test_a_word_that_lists_two_others_has_no_number_of_its_own(language):
    """The numbers of both were written, and the last was held for the two of them (2026-12-28)."""
    word, (first, second), says = BESIDE[language]
    d, *named = (definition(w, says, kind="metric") for w in (word, first, second))
    guests, beds = over("sum", first, column="guests"), over("sum", second, column="beds")
    share = {"label": word, "derive": {"op": "ratio", "of": 0, "other": 1}}
    asks = {"missing": [{"name": first, "why": "other", "asks": f"{first}?"}]}
    for wrote in (
        measures(guests, beds),
        measures(beds),
        measures(guests, beds, share),
        measures(guests, beds, **asks),
    ):
        model = Writes(wrote)
        found = dc.read(model, "m", HOTEL, d, [d, *named], "the catalog")
        # One reading tells, and nobody is asked what makes no number of it.
        assert (found.held, found.why, found.lacks) == (None, "words_listed", [])
        assert found.detail == [first.casefold(), second.casefold()] and not model.records
    # Each by itself has its own; and rows may be of either of two.
    alone = held_to_words(HOTEL, named[1], [named[0]], as_written(measures(beds)), [])
    assert isinstance(alone, ReadCalculation) and alone.held
    either = {"kind": "condition", "condition": where("in", ["B", "D"])}
    found = held_to_words(HOTEL, d, named, as_written(either), [])
    assert isinstance(found, list) or found.why != "words_listed"


@pytest.mark.parametrize(
    ("word", "others", "beside"),
    [
        ("Births / Deaths", ("Deaths", "Births"), ["births", "deaths"]),
        ("deaths&BIRTHS", ("Births", "Deaths", "Deaths & births"), ["deaths", "births"]),
        ("출생·사망", ("사망", "출생"), ["출생", "사망"]),
        ("出生・婚姻", ("婚姻", "出生"), ["出生", "婚姻"]),
        ("Births, deaths, moves", ("Moves", "Births", "Deaths"), ["births", "deaths", "moves"]),
        # The longer of two words is the one that stands there.
        ("Late births / births", ("Births", "Late births"), ["late births", "births"]),
        # A name and its short form, a word of two, one of what is made of them, one said more of.
        ("Births (B)", ("Births", "B"), []),
        ("Births - deaths", ("Births", "Deaths"), []),
        ("Births + deaths", ("Births", "Deaths"), []),
        ("Births deaths", ("Births", "Deaths"), []),
        ("Births / deaths a year", ("Births", "Deaths"), []),
        ("Births / Deaths", ("Births", "Rebirths"), []),
        ("Births /", ("Births",), []),
        ("Births / Deaths", ("Births / Deaths",), []),
        ("Births / Deaths", (), []),
    ],
)
def test_words_side_by_side_are_told_by_the_mark_between_them(word, others, beside):
    assert dc._side_by_side(word, others) == beside


# A word its document tells two numbers of, what each is called, and the word with a short form.
TWO_NUMBERS = {
    "en": (
        "Night guests",
        "The number of the stays and of the guests they were for.",
        ("stays", "guests"),
        "Night guests (NG)",
    ),
    "ko": ("야간 손님", "숙박의 수와 손님의 수다.", ("숙박의 수", "손님의 수"), "야간 손님(야손)"),
    "ja": ("夜の客", "宿泊の数と客の数である。", ("宿泊の数", "客の数"), "夜の客(夜客)"),
}


@pytest.mark.parametrize("language", TWO_NUMBERS)
def test_of_two_numbers_the_words_tell_none_is_dropped_in_silence(language):
    word, says, (stays, guests), short = TWO_NUMBERS[language]
    d = definition(word, says, kind="metric")
    count, total = over("count", stays), over("sum", guests, column="guests")
    rows = {"hotel.stays": [stay("a", "D", guests=3), stay("b", "D", guests=1)]}

    def read(*records: dict, d: DocumentDefinition = d) -> Any:
        """What the readings hold, by what it comes to; else why they hold nothing."""
        model = Writes(*records)
        found = dc.read(model, "m", HOTEL, d, [d], "the catalog")
        assert not model.records
        if found.held is None:
            return found.why, found.detail
        return run(HOTEL, dc.alone(HeldDefinition.model_validate(found.held)), rows)

    both, turned = measures(count, total), measures(total, count)
    assert read(both, turned) == ("several_numbers", [stays, guests])
    asks = {"missing": [{"name": stays, "why": "other", "asks": "?"}]}
    assert read(measures(count, total, **asks), both)[0] == "several_numbers"
    # Two readings that hold one number stand over one that wrote two.
    assert read(both, measures(total), measures(total)) == [(4,)]
    # What of it does not read is told first: a number may be all that it left out.
    one = as_written(measures(total))
    unread = {**one, "measures": [{"label": stays, "sql": "COUNT(stays.a)"}, *one["measures"]]}
    model = Reads(unread, one, one)
    assert dc.read(model, "m", HOTEL, d, [d], "the catalog").held and not model.records
    # Called by the word itself, or a form of it, the last is its number: the other is a part.
    named = over("sum", word, column="guests")
    assert read(measures(count, named), measures(named)) == [(4,)]
    for form in (short, short.partition("(")[0].strip(), short.partition("(")[2].rstrip(")")):
        last = over("sum", form, column="guests")
        of_short = definition(short, says, kind="metric")
        assert read(measures(count, last), measures(last), d=of_short) == [(4,)]


@pytest.mark.parametrize(
    ("written", "several"),
    [
        ([("Fee", "SUM(a)")], []),
        ([("Fees", "SUM(a)"), ("Stays", "COUNT(b)"), ("Rate", '"Fees" / "stays "')], []),
        ([("Fees", "SUM(a)"), ("Net", '"Fees" - 1'), ("Rate", '"Net" / COUNT(b)')], []),
        ([("Fees", "SUM(a)"), ("Stays", "COUNT(b)"), ("Rate", '"Fees" / 2')], ["Stays", "Rate"]),
        ([("Fees", "SUM(a)"), ("Stays", "COUNT(b)")], ["Fees", "Stays"]),
        ([("Fees", "SUM(a)"), ("FEE", "SUM(a) / COUNT(b)")], []),
        # One label twice: named by it is the first, and the last is the last.
        ([("Net", "SUM(a)"), ("Net", '"Net" * 0.97')], []),
        ([("Net", "SUM(a)"), ("Net", "SUM(b)")], ["Net", "Net"]),
    ],
)
def test_a_measure_is_a_part_of_the_last_by_the_labels_that_lead_to_it(written, several):
    made = [dc.Written(label=label, sql=sql) for label, sql in written]
    assert dc._several_numbers("Fee", made) == several


# Words that call a code by its name, as each language says it of a thing, that name, and what
# another code of the column and a third are called.
CALLED = {
    "en": ("Takings are the prices of the stays departed.", "departed", "departed", "called off"),
    "ko": ("매출은 완료된 숙박의 요금을 더한 것이다.", "완료된", "완료", "취소"),
    "ja": ("売上は、完了した宿泊の料金を合計したものである。", "完了した", "完了", "取消"),
}


@pytest.mark.parametrize("language", CALLED)
def test_words_that_are_the_name_of_another_code_do_not_mean_this_one(language):
    says, words, name, other = CALLED[language]
    view = hotel(names=[("D", name), ("X", other), ("Q", f"{words} ({other})")])
    d = definition("Takings", says, kind="metric")

    def told(code: str, quote: str) -> list[str]:
        kept = over("sum", "takings", where("=", code), column="price")
        found = read_as(d, measures(kept, codes=[quoted(code, quote)]), view=view)
        return [] if isinstance(found, ReadCalculation) else [f.code for f in found]

    assert told("D", words) == []
    assert told("X", words) == ["code_of_another"]
    # What is a part of its own name may mean it, and so may words that say more than a name.
    assert told("Q", words) == []
    assert told("X", says) == []


def test_a_rule_that_changes_the_number_and_is_not_written_leaves_it_its_words():
    dropped = measures(over("sum", "Takings", column="price"), rules=uses("unwritten"))
    found = read_as(TAKINGS, dropped, OFF)
    assert isinstance(found, ReadCalculation)
    assert (found.held, found.why) == (None, "open")
    assert [(x.name, x.why) for x in found.lacks] == [(OFF.says, "operation")]


def test_a_number_is_said_by_the_rule_the_calculation_carries_out_and_by_no_other():
    half = Rule("A stay called off pays half (0.5).")
    due = {
        "case": {
            "branches": [
                {"when": where("=", "X"), "then": op("*", num(0.5), col("price", "hotel.stays"))}
            ],
            "otherwise": col("price", "hotel.stays"),
        }
    }
    wrote = over("sum", "Takings", expression=due)
    assert held(TAKINGS, measures(wrote, rules=uses("computed"), codes=OFF_SAID), half).measures
    aside = measures(wrote, rules=uses("unchanged"), codes=OFF_SAID)
    assert faults(TAKINGS, aside, half) == ["number_invented", "value_unsaid"]
    # Its numbers need not all be written: what it says may be done with fewer.
    late = Rule("A stay called off pays nothing, within 7 days or not.")
    assert held(TAKINGS, measures(PAID, rules=uses("computed"), codes=OFF_SAID), late).whole


@pytest.mark.parametrize(
    ("words", "rule"),
    [
        ("An early stay is one due before 3 July.", "The new price is of 3 July 2026 and after."),
        ("An early stay is due before July 3, or never.", "The price is from July 3, 2026."),
        ("이른 숙박은 7월 3일 전에 끝날 숙박이다.", "새 요금은 2026년 7월 3일부터다."),
        ("早い宿泊とは7月3日より前が期限の宿泊をいう。", "新料金は2026年7月3日から。"),
    ],
)
def test_a_day_written_without_its_year_is_said_by_the_condition_on_it(words: str, rule: str):
    """2026-12-27: "before 1 April" was held to be two numbers the calculation leaves out, beside
    the rule that writes the year of it."""
    early = definition("Early stay", words)

    def before(day: str) -> dict:
        condition = where("<", day, "due_at")
        return {"kind": "condition", "condition": condition, "rules": uses("computed")}

    kept = held(early, before("2026-07-03"), Rule(rule))
    assert kept.condition.value == "2026-07-03"
    # Of another day neither the words nor the rule say it.
    for other in ("2026-07-13", "2026-08-03"):
        assert "number_unused" in faults(early, before(other), Rule(rule))
    # Its year is one the words write, or nobody does.
    asked = before("2026-07-03") | {"rules": uses("unchanged")}
    assert faults(early, asked, Rule(rule)) == ["value_unsaid"]


def test_two_numbers_of_no_day_are_said_by_no_condition_on_one():
    late = definition("Late stay", "A stay due from 3 July 2026 on, with 7 guests and 3 beds.")
    since = {"kind": "condition", "condition": where(">=", "2026-07-03", "due_at")}
    assert faults(late, since) == ["number_unused"]


FULL = "A stay is full with more than 3 guests."


def looked_at(says: str) -> Rule:
    """What a memo says of its own word, which its reading names it by."""
    return Rule(says, of="Memo.pdf", about="Stays to look at", defines=True)


@pytest.mark.parametrize(
    ("own", "theirs"),
    [
        (FULL, "Look at a full stay when it has more than 3 guests, or paid over 900."),
        (
            "객실이 찬 숙박은 손님이 3명을 넘는 숙박이다.",
            "손님이 3명을 넘거나 900을 넘게 낸 숙박은 따로 살핀다.",
        ),
        (
            "満室の宿泊は客が3人を超える宿泊をいう。",
            "客が3人を超えるか、900を超えて払った宿泊は見直す。",
        ),
    ],
)
def test_what_defines_another_word_alone_says_is_no_part_of_this_one(own, theirs):
    """A glossary's word for what to look at, read by a manual's rule of when to look at it, was
    held with the manual's limit too, and counted the rows of both (2026-12-25)."""
    full, look = definition("Full stay", own), looked_at(theirs)
    many, dear = where(">", "3", "guests"), where(">", "900", "price")

    def rows(tree: dict, use: str = "computed") -> dict:
        return {"kind": "condition", "condition": tree, "rules": uses(use)}

    # One more way to be it, or one less: neither is what its own words say.
    for more in ("any_of", "all_of"):
        found = read_as(full, rows({more: [many, dear]}), look)
        assert isinstance(found, list) and [f.code for f in found] == ["rule_of_another"]
        assert "rule 1 is of 'Stays to look at'" in found[0].said
        assert "no part of this calculation: 900." in found[0].said
        # The same rule of this word, or of none its document defines, is carried out.
        assert held(full, rows({more: [many, dear]}), look._replace(about="")).whole
    # What the words say themselves is theirs, whatever else says it too.
    assert (
        held(full, rows(many), look).condition
        == held(full, rows(many, "unchanged"), look).condition
    )
    # A class, a figure and a count of its rows take none of it either.
    named = {"kind": "classes", "classes": [("Full stay", {"any_of": [many, dear]})]}
    counted = over("count", "Full stay", {"any_of": [many, dear]})
    scored = {"case": {"branches": [{"when": dear, "then": num(1)}], "otherwise": num(0)}}
    for wrote in (measures(counted), {"kind": "figure", "figure": scored}, named):
        assert "rule_of_another" in faults(full, wrote | {"rules": uses("computed")}, look)


def test_a_condition_of_no_number_is_asked_whose_it_is_beside_another_word_s_rule():
    """Whether there is a value, a yes or no and two columns compared show no words they are
    by: with another word's rule said to be carried out, they may be its."""
    full = definition("Full stay", FULL)
    look = looked_at("A full stay nobody left is looked at.")
    many = where(">", "3", "guests")
    gone = {"table": "hotel.stays", "column": "left_at", "op": "is null"}
    late = {
        "columns": {
            "column": {"table": "hotel.stays", "column": "came_at"},
            "op": ">",
            "other": {"table": "hotel.stays", "column": "due_at"},
        }
    }
    for more in (gone, late):
        wrote = {"kind": "condition", "condition": {"all_of": [many, more]}}
        found = read_as(full, wrote | {"rules": uses("computed")}, look)
        assert isinstance(found, list) and [f.code for f in found] == ["rule_of_another"]
        assert "the condition on" in found[0].said
        # Said not to change it, the condition is the definition's own.
        assert held(full, wrote | {"rules": uses("unchanged")}, look).whole
    # Which column holds a thing, that rule may tell.
    paid = definition("Rebate", "What a guest is given back.")
    note = Rule("The rebate stands beside the price.", of="Memo.pdf", about="Takings")
    figure = {
        "kind": "figure",
        "figure": op("-", col("price", "hotel.stays"), col("rebate", "hotel.stays")),
    }
    assert held(paid, figure | {"rules": uses("computed")}, note).figure is not None


# ---- a code by the name the documents give it ----------------------------------------


def test_a_code_is_said_by_the_words_that_mean_it_where_the_documents_name_it():
    answered = {"rules": uses("computed")}
    assert held(TAKINGS, measures(PAID, **answered, codes=OFF_SAID), OFF).whole
    # No words quoted for it, or none of the document's: the code is a guess.
    assert faults(TAKINGS, measures(PAID, **answered), OFF) == ["value_unsaid"]
    made_up = [quoted("X", "cancelled")]
    assert faults(TAKINGS, measures(PAID, **answered, codes=made_up), OFF) == ["value_unsaid"]
    # Nor is a code of a letter said by a word it stands in (the b of "beds").
    bed = over("sum", "Takings", where("!=", "B"), column="price")
    beds = Rule("Beds nobody slept in pay nothing.")
    assert faults(TAKINGS, measures(bed, **answered), beds) == ["value_unsaid"]
    assert held(TAKINGS, measures(bed, **answered), Rule("A stay in state B pays nothing.")).whole
    # A code nobody named is not said by any words quoted for it.
    unnamed = over("sum", "Takings", where("!=", "Q"), column="price")
    wrote = measures(unnamed, **answered, codes=[quoted("Q", "called off")])
    assert faults(TAKINGS, wrote, OFF) == ["value_unsaid"]


def test_the_scale_a_rule_writes_is_the_one_its_scores_are_held_to():
    """The points of each state stand in a rule of the figure, not in its own words."""

    def scored(booked: float, departed: float) -> dict:
        numbers = [{"value": "B", "number": booked}, {"value": "D", "number": departed}]
        wrote = {"kind": "figure", "table": "hotel.stays", "rules": uses("computed")}
        return wrote | {"figure": {"mapped": CODES | {"numbers": numbers}}}

    points = Rule("Points of a stay (state: B=1, D=3).")
    d = definition("Stay points", "Stay points: the points its state gives a stay.")
    assert held(d, scored(1, 3), points).figure is not None
    assert faults(d, scored(3, 1), points) == ["value_swapped"]
    # Written in its own words, whatever a rule says of another's (the reading is told by them).
    its_own = definition("Stay points", "Stay points: state B adds 3 and state D adds 1.")
    assert held(its_own, scored(3, 1), points).figure is not None


def test_a_code_that_is_a_number_is_said_by_the_words_that_mean_it():
    d = definition("Walk-ins", "The guests of the walk-in stays.")
    codes = [CODES | {"column": "sort", "value": "2", "words": "walk-in stays"}]

    def guests(value: str, **extra: Any) -> dict:
        kept = where("=", value, "sort")
        return over("sum", "Walk-ins", kept, **({"column": "guests"} | extra))

    assert held(d, measures(guests("2"), codes=codes)).measures[0].filters
    # Not the words that mean it said, it is a number the document does not write.
    [untold] = read_as(d, measures(guests("2")))
    assert untold.code == "number_invented" and "`codes`" in untold.said
    # A code no document names is a guess whatever is quoted for it, and the number of a code
    # is no weight.
    other = [codes[0] | {"value": "3"}]
    assert faults(d, measures(guests("3"), codes=other)) == ["number_invented"]
    twice = op("*", {"column": {"table": "hotel.stays", "column": "guests"}}, num(2))
    weighed = guests("2", column=None, expression=twice)
    assert faults(d, measures(weighed, codes=codes)) == ["number_invented"]


@pytest.mark.parametrize(
    ("values", "labels", "said"),
    [
        (["Y", "N"], {}, []),
        (["true"], {}, []),
        (["Y", "N", "Q"], {}, ["value_unsaid"]),
        (["Y", "X"], {}, ["value_unsaid"]),
        ([], {}, ["value_unsaid"]),
        # Named by a document, they are codes as any other.
        (["Y", "N"], {"Y": "went", "N": "stayed in"}, ["value_unsaid"]),
    ],
)
def test_a_yes_or_no_of_text_is_said_by_its_column_s_name(values, labels, said):
    named = {v: ValueLabel(meaning=name) for v, name in labels.items()}
    staff = column("staff_yn", "string", "dimension", values=values, value_labels=named)
    rooms = table("hotel.stays", [*STAYS.columns, staff], key_columns=["stay_id"])
    keep = where("!=", values[0] if values else "Y", "staff_yn")
    wrote = measures(over("sum", "Takings", keep, column="price"), rules=uses("computed"))
    found = read_as(TAKINGS, wrote, Rule("Staff pay nothing."), view=snapshot([rooms]))
    assert ([f.code for f in found] if isinstance(found, list) else []) == said


# ---- a day the words write -----------------------------------------------------------


@pytest.mark.parametrize(
    "from_",
    ["1 May 2026", "May 1st, 2026", "2026-05-01", "2026. 5. 1", "2026\ub144 5\uc6d4 1\uc77c"],
)
def test_a_day_is_said_however_the_words_write_it(from_):
    """What another document changes from a day on is computed by each side of that day."""
    since = Rule(f"From {from_} a stay called off pays its price.", of="Memo.pdf")
    paid = {"any_of": [where("!=", "X"), where(">=", "2026-05-01", "due_at")]}

    def wrote(tree: dict) -> dict:
        made = over("sum", "Takings", tree, column="price")
        return measures(made, rules=uses("computed", "computed"), codes=OFF_SAID)

    kept = held(TAKINGS, wrote(paid), OFF, since)
    rows = {
        "hotel.stays": [
            (key, state, f"2026-{month}-01 00:00:00", None, None, 10.0, *[None] * 4)
            for key, state, month in (("a", "D", "04"), ("b", "X", "04"), ("c", "X", "05"))
        ]
    }
    assert run(HOTEL, dc.alone(kept), rows) == [(20.0,)]
    # A day not written is a guess: another, or the one after it but as its end.
    for sign, day in ((">=", "2026-05-03"), (">", "2026-05-02")):
        another = {"any_of": [where("!=", "X"), where(sign, day, "due_at")]}
        assert "value_unsaid" in faults(TAKINGS, wrote(another), OFF, since)


@pytest.mark.parametrize(
    ("rule", "day"),
    [
        ("From 2026-05-01 a stay called off pays its price.", "2026-05-01"),
        ("Until 30 April 2026 a stay called off pays nothing.", "2026-05-01"),
    ],
)
def test_a_rule_that_holds_from_a_day_is_not_answered_without_the_day(rule, day):
    """Carried out for every row, or said to change nothing, it would count the rows of one
    side of the day by the other's rule."""
    since = Rule(rule, of="Memo.pdf")
    for use in ("computed", "asked", "unchanged"):
        answered = measures(PAID, rules=uses("computed", use), codes=OFF_SAID)
        assert faults(TAKINGS, answered, OFF, since) == ["rule_undated"]
    each_side = {"any_of": [where("!=", "X"), where(">=", day, "due_at")]}
    made = over("sum", "Takings", each_side, column="price")
    dated = measures(made, rules=uses("computed", "computed"), codes=OFF_SAID)
    assert held(TAKINGS, dated, OFF, since).whole
    # Told, it may say that the day is of no effect: copied as the rule writes it.
    noted = {"left_out": [{"quote": rule.split(" a stay")[0], "why": "note"}]}
    answered = measures(PAID, rules=uses("computed", "unchanged"), codes=OFF_SAID, **noted)
    assert held(TAKINGS, answered, OFF, since).whole
    unwritten = measures(PAID, rules=uses("computed", "unwritten"), codes=OFF_SAID)
    found = read_as(TAKINGS, unwritten, OFF, since)
    assert isinstance(found, ReadCalculation) and found.why == "open"


# ---- the time between two dates ------------------------------------------------------

STAYED = definition("Time stayed", "Time stayed is the minutes from coming to leaving.")


def lasted(start: str = "came_at", end: str = "left_at", unit: str = "minute", **extra) -> dict:
    ends = {
        side: {"table": "hotel.stays", "column": of}
        for side, of in (("start", start), ("end", end))
    }
    return over("avg", "Time stayed", between=ends | {"unit": unit}, **extra)


def test_the_time_from_one_date_of_a_row_to_another_is_a_figure():
    kept = held(STAYED, measures(lasted()))
    rows = {"hotel.stays": [stay("a", "D", "10:00", "10:30"), stay("b", "D", "11:00", "12:30")]}
    assert run(HOTEL, dc.alone(kept), rows) == [(60.0,)]


@pytest.mark.parametrize(
    ("other", "one"),
    [
        (lasted(), True),
        (lasted(unit="hour"), False),
        (lasted("left_at", "came_at"), False),
        (lasted("due_at"), False),
        (over("avg", "Time stayed", column="guests"), False),
    ],
)
def test_two_readings_of_a_time_are_one_where_they_run_between_the_same_dates(other, one):
    a, b = (held(STAYED, measures(m)) for m in (lasted(), other))
    assert dc.alike(HOTEL, a, b) is one
    assert dc.alike(HOTEL, b, a) is one


# ---- what a missing value counts as --------------------------------------------------


def fill(*filters: dict) -> dict:
    made = [over("sum", of, *filters, column=of) for of in ("guests", "beds")]
    return measures(*made, {"derive": {"op": "ratio", "of": 0, "other": 1}, "label": "Fill"})


def test_readings_that_treat_a_missing_value_apart_are_apart():
    of = definition("Fill", "Fill is the guests over the beds.")
    counted = {"table": "hotel.stays", "column": "guests", "op": "is not null", "value": ""}
    left, kept = held(of, fill(counted)), held(of, fill())
    assert dc.alike(HOTEL, left, left) and dc.alike(HOTEL, kept, kept)
    assert not dc.alike(HOTEL, left, kept) and not dc.alike(HOTEL, kept, left)


# ---- the readings --------------------------------------------------------------------


def test_the_reader_is_given_the_rules_by_number_and_one_of_none_is_asked_as_before():
    wrote = measures(PAID, rules=uses("computed", "asked"), codes=OFF_SAID)
    model = Writes(wrote, wrote)
    noon = Rule("Noon is the hotel's own.", "Noon is ours.", "Memo.pdf", "Late stay")
    found = dc.read(model, "m", HOTEL, TAKINGS, [TAKINGS], "the catalog", [OFF, noon])
    assert found.held is not None and model.asked[0] == model.asked[1]
    given = json.loads(model.asked[0][0]["content"][0]["text"])
    assert given["rules"] == [
        {"n": 1, "says": OFF.says},
        {"n": 2, "says": noon.says, "quote": noon.quote, "document": "Memo.pdf"}
        | {"about": "Late stay"},
    ]
    plain = over("sum", "Takings", column="price")
    model = Writes(measures(plain), measures(plain))
    assert dc.read(model, "m", HOTEL, TAKINGS, [TAKINGS], "the catalog").held is not None
    assert set(json.loads(model.asked[0][0]["content"][0]["text"])) == {
        "word",
        "definition",
        "others",
    }


def test_a_rule_unanswered_is_told_once_then_not_held():
    left, whole = (
        measures(PAID, rules=uses(*each), codes=OFF_SAID)
        for each in (["computed"], ["computed", "asked"])
    )

    def read(*records: dict) -> ReadCalculation:
        model = Writes(*records)
        return dc.read(model, "m", HOTEL, TAKINGS, [TAKINGS], "the catalog", [OFF, SHOWN])

    assert read(left, whole, whole).held is not None
    found = read(left, left, left, left)
    assert (found.held, found.why) == (None, "rule_unanswered")


OF_NO_STATE = {
    "en": "A stay whose state is not noted is taken as booked.",
    "ko": "상태를 적지 않은 숙박은 booked로 본다.",
    "ja": "状態が書かれていない宿泊はbookedとみなす。",
}


@pytest.mark.parametrize("lang", OF_NO_STATE)
def test_a_rule_said_not_to_be_in_what_is_written_whole_is_settled_by_two_others(lang):
    """2026-12-27: a reading kept the rows of no state, as the rule had it, and said of the
    rule that it was not written. By that word alone the definition was held by none."""
    rule = Rule(OF_NO_STATE[lang])
    with_none = {"any_of": [where("!=", "X"), where("is null", "")]}

    def wrote(use: str, *rows: dict, **more) -> dict:
        made = over("sum", "Takings", *(rows or [with_none]), column="price")
        return measures(made, rules=uses("computed", use, "unchanged"), codes=OFF_SAID, **more)

    # What it says of the others is not doubted: this one names a code it reads no column for.
    rules = [OFF, rule, Rule("A walk-in is told the price at the door.")]

    def read(*records: dict) -> tuple[ReadCalculation, int]:
        model = Writes(*records)
        found = dc.read(model, "m", HOTEL, TAKINGS, [TAKINGS], "the catalog", rules)
        assert not model.records
        return found, len(model.asked)

    marked, whole = wrote("unwritten"), wrote("computed")
    other = wrote("computed", where("!=", "X"), where("is not null", ""))
    asking = wrote("computed", missing=[{"name": "a", "why": "other", "asks": "Which stays?"}])
    for readings in ((marked, whole, whole), (whole, marked, whole)):
        found, asked = read(*readings)
        assert asked == 3 and found.held is not None
        kept = HeldDefinition.model_validate(found.held)
        assert dc.alike(HOTEL, kept, held(TAKINGS, whole, *rules))
    # By no fewer: one other alone, two that part, one that says so as well, one that asks.
    lost = wrote("computed", where("!=", "Y"))
    for *readings, asked in (
        (marked, whole, other, 3),
        (marked, whole, lost, lost, 4),
        (marked, marked, 2),
        (marked, asking, 2),
    ):
        found, times = read(*readings)
        assert (found.held, found.why, times) == (None, "open", asked)
        assert [(x.name, x.why) for x in found.lacks] == [(rule.says, "operation")]


@pytest.mark.parametrize(
    ("rule", "made"),
    [
        # It reads nothing that the rule tells apart, or no date from which the rule holds.
        ("A stay called off pays nothing.", over("sum", "Takings", column="price")),
        ("From 2026-05-01 a stay called off pays its price.", PAID),
        # And what is no calculation by itself is none with the rule in it.
        ("A stay called off pays nothing.", over("sum", "Takings", where("!=", "Y"))),
    ],
)
def test_a_rule_that_code_finds_no_part_of_in_the_calculation_is_not_written_as_it_says(rule, made):
    wrote = measures(made, rules=uses("unwritten"), codes=OFF_SAID)
    model = Writes(wrote)
    found = dc.read(model, "m", HOTEL, TAKINGS, [TAKINGS], "the catalog", [Rule(rule)])
    assert (found.held, found.why, len(model.asked)) == (None, "open", 1)
    assert [x.name for x in found.lacks] == [rule]


def test_a_calculation_read_with_the_rules_of_documents_stands_while_they_are_those():
    note = definition("Rebate", "A rebate is what a guest is given back.", of="note", version=3)
    kept = read_as(TAKINGS, measures(over("sum", "Takings", column="price")), named=(note,))
    assert isinstance(kept, ReadCalculation)

    def read_with(rules_of: dict[str, int]) -> DocumentDefinition:
        now = kept.model_copy(update={"rules_of": rules_of})
        return TAKINGS.model_copy(update={"calculation": now})

    def stands(d: DocumentDefinition, *others: DocumentDefinition) -> bool:
        return dc.as_read(HOTEL, d, [d, *others]) is not None

    read = read_with({"guide": 1, "note": 3})
    assert stands(read, note)
    later = note.model_copy(update={"citations": ["document:note#analysis-4/segment-0"]})
    assert not stands(read, later)
    # A document published since that says its word may count it otherwise; one that does not
    # say it is none of its own, nor is another definition of its own document.
    memo = definition("Old takings", "The takings by the old way were 18.", of="memo")
    assert not stands(read, note, memo) and stands(
        read_with({"guide": 1, "note": 3, "memo": 1}), note, memo
    )
    # Nor one that says a word its own word holds, whose rules it was read with.
    kilos = definition("Old weight", "The weight by the old way.", of="memo")
    assert stands(read, note, kilos)
    of_words = read.calculation.model_copy(update={"of_words": ["Weight"]})
    assert not stands(read.model_copy(update={"calculation": of_words}), note, kilos)
    laundry = definition("Laundry", "Laundry is by the kilo.", of="memo")
    assert stands(read, note, laundry, memo.model_copy(update={"document_id": "guide"}))
    # One read by its own words alone, before its rules were read with it: as it was.
    assert stands(read_with({}), later, memo)
