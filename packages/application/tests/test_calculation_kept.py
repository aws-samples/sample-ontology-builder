"""When what was held of a definition is not read again, and when it stands though it was, with
more rules beside it (application/documents/calculation_readings.py, core/query/read_again.py): a
project is read document by document, and each further reading of the same words is a chance to
lose what two readings had held of them."""

import sys
from pathlib import Path
from typing import Any

import pytest

from application.documents import calculation_readings as module
from application.documents.calculation_readings import CalculationReader
from application.documents.document_store import (
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
    load_analysis,
    save_analysis,
)
from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_calculation_codes import KNOWN as TILL
from test_calculation_codes import LINES, by_code, figure, listing
from test_calculation_columns import again
from test_calculation_readings import left, published, registered, ruled, said
from test_query_semantics import column, snapshot, table

NIGHTS = table(
    "dw.nights",
    [
        column("lodgers", "bigint", "measure"),
        column("lanterns", "bigint", "measure"),
        column("told_at", "timestamp", "time"),
    ],
)
KNOWN = snapshot([NIGHTS])
# A word of the guide's; what a manual says of a column it is not read of, once with the word
# itself; and what it says of the one it is read of.
WORDS = {
    "en": (
        "Full hut",
        "A hut of over 6 lodgers is full.",
        "`lanterns`: how many lanterns were lit.",
        "`lanterns`: the lanterns of a Full hut.",
        "`lodgers`: who slept there, the warden left out.",
    ),
    "ko": (
        "꽉 찬 산장",
        "묵은 이가 6명을 넘는 산장.",
        "`lanterns`: 켠 등불의 수.",
        "`lanterns`: 꽉 찬 산장의 등불 수.",
        "`lodgers`: 묵은 사람의 수. 산장지기는 뺀다.",
    ),
    "ja": (
        "混んだ山小屋",
        "泊まりが6人を超える山小屋。",
        "`lanterns`: 灯した灯りの数。",
        "`lanterns`: 混んだ山小屋の灯りの数。",
        "`lodgers`: 泊まった人の数。番人は数えない。",
    ),
}
WORD, SAYS, LIT, LIT_WHEN_FULL, SLEPT = WORDS["en"]


def beside_the_manual() -> CalculationReader:
    """Reads the guide's definitions, of a project with a manual besides."""
    documents = InMemoryDocumentRepository()
    for document in ("guide", "manual"):
        documents.put_new(published(document))
    found = CalculationReader(InMemoryDocumentFiles(), documents, "synthetic", object)
    for document in ("guide", "manual"):
        ruled(found, document, {})
    return found


@pytest.fixture
def reader() -> CalculationReader:
    return beside_the_manual()


def full(word: str = WORD, says: str = SAYS) -> DocumentDefinition:
    return said(word, says, partial=left("condition"), candidate_id="f")


def line(says: str, document: str = "manual") -> DocumentDefinition:
    """What a document says of the column its line begins with."""
    name = says.split("`")[1]
    read = {"mapped": True, "table": "dw.nights", "column": name}
    of = {"document_id": document, "document_name": f"{document}.md", "quotes": [says]}
    return said(name, says, structure=read, candidate_id=f"l-{document}-{name}", **of)


def of_a_night(d: DocumentDefinition, limit: str = "6", **more: Any) -> ReadCalculation:
    """What `d` was read as: the nights of more lodgers than `limit`."""
    over = {"table": "dw.nights", "column": "lodgers", "op": ">", "value": limit}
    return of_kind(d, "condition", over, **more)


def of_kind(d: DocumentDefinition, kind: str, what: Any, **more: Any) -> ReadCalculation:
    of = {"id": module.dc.document_id(d.document_id, d.word), "term": d.word, "words": "-"}
    held = {**of, "kind": kind, "table": "dw.nights", "whole": True, kind: what}
    return ReadCalculation(held=held, written_with={}, checks=module.dc.CHECKS, **more)


def asks(question: str = "?", why: str = "other", carried: list[int] | None = None) -> Any:
    """A reading that holds nothing: what it asks, and the rules it does not say to change
    nothing."""
    lack = {"name": "-", "why": why, "asks": question}
    return ReadCalculation(why="open", lacks=[lack], carried=carried)


def in_turn(monkeypatch, *each: ReadCalculation) -> list[list[str]]:
    """The rules a model was given each time it was asked: it reads the next of `each`, the last
    ever after."""
    given: list[list[str]] = []

    def read(_client, _model, _snapshot, _d, _others, _shown, rules):
        given.append([r.says for r in rules])
        return each[min(len(given), len(each)) - 1]

    monkeypatch.setattr(module.dc, "read", read)
    return given


@pytest.mark.parametrize("lang", WORDS)
@pytest.mark.parametrize(
    ("told", "times"), [("another", 1), ("another, by its word", 2), ("its own", 2)]
)
def test_what_is_said_of_a_column_it_does_not_read_is_no_reason_to_read_it_again(
    reader, monkeypatch, lang, told, times
):
    """Of 18 databases' definitions 107 times one was read again, its words and its rules the same
    to the letter, for what a further document said of another column (2026-12-29)."""
    word, says, lit, lit_when_full, slept = WORDS[lang]
    d = full(word, says)
    given = in_turn(monkeypatch, of_a_night(d))
    [first] = reader(KNOWN, [d], registered([d]))
    was = first.calculation
    new = line({"another": lit, "another, by its word": lit_when_full, "its own": slept}[told])
    [found] = reader(KNOWN, [first], registered([first, new]))
    now = found.calculation
    assert len(given) == times and now.held == was.held
    # What says the column it reads is among what it is taken from: read again, or it would not be.
    assert now.taken_from == (["manual"] if told == "its own" else [])
    assert now.made_from.rules == was.made_from.rules
    assert (now.made_from.catalog == was.made_from.catalog) is (times == 1)
    # One that asks when it is read again is heard as before.
    in_turn(monkeypatch, asks(carried=[]))
    reader.files.items = {k: v for k, v in reader.files.items.items() if "/calculations/" not in k}
    [found] = reader(KNOWN, [first], registered([first, new]))
    assert (found.calculation.held is not None) is (times == 1)


@pytest.mark.parametrize("lang", WORDS)
@pytest.mark.parametrize(
    "changed",
    [
        *("day", "grain", "rule", "words", "model", "form", "prompt", "checks", "column"),
        *("kept before", "a later form"),
    ],
)
def test_what_was_held_is_read_again_where_anything_it_is_read_from_is_other(
    reader, monkeypatch, lang, changed
):
    word, says, *_ = WORDS[lang]
    d, known, new = full(word, says), KNOWN, line(WORDS[lang][2])
    read = of_a_night(d)
    if changed == "column":  # as it stands: what its sizes are called says more of it
        read = of_kind(d, "figure", {"table": "dw.nights", "column": "lodgers"})
    given = in_turn(monkeypatch, read)
    [first] = reader(known, [d], registered([d]))
    if changed in ("day", "grain"):
        more = {"day": {"newest_date": "2031-05-05"}, "grain": {"grain": "a hut each night"}}
        known = snapshot([NIGHTS.model_copy(update=more[changed])])
    if changed == "rule":
        ruled(reader, "guide", {"It is told anew each night.": word}, says)
    if changed == "words":
        first = first.model_copy(update={"meaning": f"{says} -", "calculation": first.calculation})
    if changed == "model":
        reader.model = "another"
    if changed == "form":
        monkeypatch.setattr(module.dc, "tool_spec", lambda: {"another": "form"})
    if changed == "prompt":
        monkeypatch.setattr(module, "text", lambda _name: "Read it so.")
    if changed == "checks":
        monkeypatch.setattr(module.dc, "CHECKS", module.dc.CHECKS + 1)
    if changed == "kept before":
        was = first.calculation.model_copy(update={"made_from": None})
        first = first.model_copy(update={"calculation": was})
    if changed == "a later form":
        was = first.calculation.model_copy(update={"held": {"kind": "another"}})
        first = first.model_copy(update={"calculation": was})
    [found] = reader(known, [first], registered([first, new]))
    # How far the data goes is no part of what a definition says.
    assert len(given) == (1 if changed == "day" else 2)
    assert found.calculation.held == read.held


# What the page rules of every line of the till, that a figure is read with once it is found to
# read one: by a number, by a day, and by its name; and a question of each, and of none.
RULED = {
    "en": (
        "One of under 3 coins counts for nothing.",
        "From 5 May 2031 one struck out counts for nothing.",
        "A Till line of the night before is none of today's.",
        (
            "Does one of 3 coins count?",
            "Which counted before 5 May 2031?",
            "Which Till line is it?",
        ),
        ("Is it of 8 coins?", "Which counted before August 2034?", "What is a refund?"),
    ),
    "ko": (
        "동전 3개가 안 되는 것은 세지 않는다.",
        "2031년 5월 5일부터 지운 것은 세지 않는다.",
        "전날 밤의 계산대 줄은 오늘 것이 아니다.",
        (
            "동전 3개인 것도 셉니까?",
            "2031년 5월 5일 전에는 무엇을 셉니까?",
            "어느 계산대 줄을 셉니까?",
        ),
        ("동전 8개입니까?", "2034년 8월 전에는 무엇을 셉니까?", "환불이 무엇입니까?"),
    ),
    "ja": (
        "硬貨3枚に満たないものは数えない。",
        "2031年5月5日から消したものは数えない。",
        "前の晩のレジの行は今日のものではない。",
        ("硬貨3枚も数えますか。", "2031年5月5日より前は何を数えますか。", "どのレジの行ですか。"),
        ("硬貨8枚ですか。", "2034年8月より前は何を数えますか。", "返金とは何ですか。"),
    ),
}


def till(
    reader: CalculationReader, lang: str, *rules: str, own: tuple[str, ...] = ()
) -> tuple[DocumentDefinition, Any]:
    """A figure of the guide's and what the manual lists of the till, its `rules` of each line;
    and the guide's own rules of the figure."""
    word, says, name, _ = LINES[lang]
    d, lines = figure(word, says), listing(name)
    ruled(reader, "guide", dict.fromkeys(own, word), says)
    ruled(reader, "manual", dict.fromkeys(rules, name), lines.meaning)
    return d, registered([d, lines])


@pytest.mark.parametrize("lang", RULED)
@pytest.mark.parametrize(
    ("then", "stands"),
    [
        (asks(carried=[]), True),
        (ReadCalculation(why="readings_apart", carried=[]), True),
        (ReadCalculation(why="number_unused", detail=["-"], carried=[]), True),
        # What the rules say may be all it asks.
        (asks(carried=[2]), False),
        (asks(carried=[1, 2, 3]), False),
        # Read before that was kept.
        (asks(), False),
        # What no words say, and what no SQL writes.
        (asks(why="which_rows", carried=[]), False),
        (asks(why="which_join", carried=[]), False),
        (asks(why="operation", carried=[]), False),
    ],
)
def test_it_stands_over_a_reading_that_finds_nothing_in_the_rules_it_was_found_to_need(
    reader, monkeypatch, lang, then, stands
):
    """Two readings held it, and it was read once more with what is ruled of the rows it reads:
    six of the figures of eight businesses were let go there (2026-12-29)."""
    d, records = till(reader, lang, *RULED[lang][:3])
    first = by_code(d, "R", carried=[])
    given = in_turn(monkeypatch, first, then)
    [found] = reader(TILL, [d], records)
    assert given == [[], [*RULED[lang][:3]]]
    held = found.calculation
    assert (held.held == first.held) is stands and held.why == ("" if stands else then.why)
    if stands:
        # As one read with those rules, none of which is in it: what its code is the manual says.
        assert held.rules_of == {"guide": 1, "manual": 1} and held.of_codes == [LINES[lang][2]]
        assert held.taken_from == ["manual"] and held.carried is None
        assert held.in_it == held.not_in_it == []
        assert len(held.made_from.rules) == 3
    # Read from what was kept of the two readings, it is what it was.
    [again] = reader(TILL, [d], records)
    assert len(given) == 2 and again.calculation == held


@pytest.mark.parametrize("lang", RULED)
def test_it_is_heard_where_what_it_asks_is_in_what_is_new(reader, monkeypatch, lang):
    """The very reading that asks since when a thing is no longer counted says of the rule that
    tells it that it changes nothing."""
    *rules, of_them, of_none = RULED[lang]
    for questions, stands in ((of_them, False), (of_none, True)):
        for question in questions:
            reader.files = InMemoryDocumentFiles()
            d, records = till(reader, lang, *rules)
            in_turn(monkeypatch, by_code(d, "R", carried=[]), asks(question, carried=[]))
            [found] = reader(TILL, [d], records)
            assert (found.calculation.held is not None) is stands, question


def test_the_rules_it_stands_by_are_told_as_they_are_numbered_with_the_new_ones(
    reader, monkeypatch
):
    """Its first rule is left to what is asked, its second is in it, and its third, what the word
    is of two nights, is left though it was asked of that: with one more before them, those are
    the second, the third and the fourth."""
    counts, nights = "Only what is told by candle is one.", "It is of the night it is told."
    d, name, of_two = figure(), LINES["en"][2], "That of two nights is both added up."
    lines, struck = listing(name, "guide"), LINES["en"][3]
    ruled(reader, "guide", {struck: name, nights: d.word, counts: d.word}, lines.meaning)
    analysis = load_analysis(reader.files, "p", "guide", 1)
    [its_own] = [s for s in analysis.statements if s.term == d.word]
    its_own.text = its_own.evidence.quote = d.meaning
    more = its_own.model_copy(update={"id": "s9", "text": of_two}, deep=True)
    more.evidence.quote = of_two
    analysis.statements.append(more)
    save_analysis(reader.files, analysis)
    first = by_code(d, "R", carried=[1, 2, 3], asked=[1, 3], left_again=[3])
    given = in_turn(monkeypatch, first, asks(carried=[]))
    [found, _] = reader(TILL, [d, lines], registered([d, lines]))
    assert given == [[nights, counts, of_two], [struck, nights, counts, of_two]]
    held = found.calculation
    assert held.held is not None
    assert [r.says for r in held.in_it] == [counts]
    assert [r.says for r in held.not_in_it] == [nights, of_two]


NEW_RULE = {
    "en": "One boarded up is told of elsewhere.",
    "ko": "문을 막은 곳은 따로 적는다.",
    "ja": "板を打った所は別に書く。",
}


@pytest.mark.parametrize("lang", WORDS)
@pytest.mark.parametrize(
    ("then", "stands"),
    [(asks(carried=[]), True), (asks(carried=[1]), False), (asks(), False)],
)
def test_it_stands_over_a_reading_that_finds_nothing_in_what_a_further_document_rules(
    reader, monkeypatch, lang, then, stands
):
    word, says, lit, *_ = WORDS[lang]
    d = full(word, says)
    given = in_turn(monkeypatch, of_a_night(d), then)
    [first] = reader(KNOWN, [d], registered([d]))
    reader.documents.put_new(published("memo"))
    theirs = said(word, says, document_id="memo", candidate_id="m")
    ruled(reader, "memo", {NEW_RULE[lang]: word}, says)
    [found] = reader(KNOWN, [first], registered([first, theirs]))
    assert given == [[], [NEW_RULE[lang]]]
    held = found.calculation
    assert (held.held == first.calculation.held) is stands
    if not stands:
        assert held.why == "open"
        return
    assert held.rules_of == {"guide": 1, "memo": 1} and held.made_from.rules != []
    # And is read from just that from then on.
    [again] = reader(KNOWN, [found], registered([found, theirs, line(lit)]))
    assert len(given) == 2 and again.calculation.held == held.held


@pytest.mark.parametrize(
    ("rules", "times", "stands"),
    [
        # All that is new in the file is of something else.
        ([], 1, True),
        (["A mattress is for one."], 2, True),
        # A rule taken back may be what made it what it was.
        (None, 2, False),
    ],
)
def test_it_stands_by_another_file_of_its_document_that_rules_of_it_as_before(
    reader, monkeypatch, rules, times, stands
):
    d, warden = full(), "A warden is no lodger."
    ruled(reader, "guide", {warden: WORD}, SAYS)
    given = in_turn(monkeypatch, of_a_night(d, carried=[]), asks(carried=[]))
    [first] = reader(KNOWN, [d], registered([d]))
    now = [] if rules is None else [warden, *rules]
    ruled(reader, "guide", dict.fromkeys(now or ["A mattress is for one."], WORD), SAYS)
    again(reader, "guide", "b" * 64)
    [found] = reader(KNOWN, [first], registered([first]))
    assert len(given) == times
    held = found.calculation
    assert (held.held == first.calculation.held) is stands
    assert not stands or (held.rules_of, held.rules_in) == ({"guide": 2}, {"guide": "b" * 64})
