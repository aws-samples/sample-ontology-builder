"""A document's calculations read with what is ruled of the rows their codes are of
(application/documents/calculation_readings.py, core/knowledge/codes_told.py)."""

import sys
from pathlib import Path
from typing import Any

import pytest

from application.documents import calculation_readings as module
from application.documents.calculation_readings import CalculationReader
from application.documents.document_store import (
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
)
from application.documents.statement_bearings import bearings_key
from application.knowledge.document_definitions import counted_with
from application.knowledge.expansion_store import InMemoryExpansionRepository
from core.knowledge.document_definitions import (
    DocumentDefinition,
    ReadCalculation,
    held_in_view,
)
from core.knowledge.model import Concept, ConceptBinding, ValueLabel

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_calculation_readings import published, registered, ruled, said, unplaced
from test_query_semantics import column, snapshot, table

KNOWN = snapshot(
    [table("dw.lines", [column("amount", "double", "measure"), column("kind", "string", "code")])]
)
KIND = {"table": "dw.lines", "column": "kind"}
# What is paid back, what the page calls each row of the till, and what it rules of every one.
LINES = {
    "en": ("Refunds", "What was paid back.", "Till line", "One struck out counts for nothing."),
    "ko": ("환불액", "손님에게 돌려준 돈.", "계산대 줄", "지운 것은 어디에도 세지 않는다."),
    "ja": ("返金額", "客に返した金額。", "レジの行", "消したものは何にも数えない。"),
}
PAID_BACK, SAYS, LINE, STRUCK = LINES["en"]


@pytest.fixture
def reader() -> CalculationReader:
    documents = InMemoryDocumentRepository()
    for document in ("guide", "manual"):
        documents.put_new(published(document))
    return CalculationReader(InMemoryDocumentFiles(), documents, "synthetic", object)


def figure(word: str = PAID_BACK, says: str = SAYS, **codes: str) -> DocumentDefinition:
    """A figure of the guide's: the code its words were read to, `whole` or in `part`."""
    left = {"mapped": False, "table": "dw.lines", "left_out": [{"words": "-", "what": "condition"}]}
    whole = {"mapped": True, "table": "dw.lines", "aggregation": "sum", "column": "amount"}
    only = [{**KIND, "op": "=", "value": code} for code in codes.values()]
    if "whole" in codes:
        read = {"kind": "metric", "structure": {**whole, "conditions": only}}
    else:
        read = {"partial": {**left, "conditions": only}}
    return said(word, says, candidate_id=f"f-{word}", **read)


def listing(word: str = LINE, document: str = "manual", *codes: str) -> DocumentDefinition:
    """What a document calls the rows of `codes`: it says no number of them."""
    labels = [{**KIND, "value": code, "label": "-"} for code in codes or ("S", "R")]
    structure = {"mapped": True, "code_labels": labels}
    says = f"{word} is what the till writes."
    return said(word, says, structure=structure, document_id=document, candidate_id=f"l-{word}")


def by_code(d: DocumentDefinition, code: str, **more: Any) -> ReadCalculation:
    """What `d` was read as: the rows of one kind."""
    of = {"id": module.dc.document_id(d.document_id, d.word), "term": d.word, "words": "-"}
    of |= {"kind": "condition", "table": "dw.lines", "whole": True}
    return ReadCalculation(
        checks=module.dc.CHECKS,
        held={**of, "condition": {**KIND, "op": "=", "value": code}},
        written_with={},
        **more,
    )


def readings(monkeypatch, *codes: str) -> list[tuple[str, list[str]]]:
    """What a model was asked, in turn: each time it reads the next of `codes`, the last ever
    after ("": it asks)."""
    asked: list[tuple[str, list[str]]] = []

    def read(_client, _model, _snapshot, d, _others, _shown, rules):
        asked.append((d.word, [r.says for r in rules]))
        code = codes[min(len(asked), len(codes)) - 1]
        open_ = ReadCalculation(why="open", lacks=[{"name": "-", "why": "other", "asks": "?"}])
        return by_code(d, code) if code else open_

    monkeypatch.setattr(module.dc, "read", read)
    return asked


@pytest.mark.parametrize("lang", LINES)
@pytest.mark.parametrize("document", ["guide", "manual"])
@pytest.mark.parametrize("read_to", [{"whole": "R"}, {"part": "R"}, {}])
def test_a_figure_is_read_with_what_is_ruled_of_the_rows_its_code_is_of(
    reader, monkeypatch, lang, document, read_to
):
    """Its words name no till line: a rule of those was given to no reader of it, and what was
    struck out was counted (2026-12-26). By the codes its words were read to it is given at
    once; by those its calculation reads, that is read again."""
    word, says, line, struck = LINES[lang]
    d, lines = figure(word, says, **read_to), listing(line, document)
    ruled(reader, "guide", {struck: line} if document == "guide" else {}, lines.meaning)
    ruled(reader, "manual", {struck: line} if document == "manual" else {}, lines.meaning)
    asked = readings(monkeypatch, "R")
    stated = [d, lines] if document == "guide" else [d]
    records = registered([d, lines])
    [found, *_] = reader(KNOWN, stated, records)
    assert asked == ([(word, [struck])] if read_to else [(word, []), (word, [struck])])
    held = found.calculation
    assert held.held is not None and held.of_codes == [line] and document in held.rules_of
    assert module.dc.as_read(KNOWN, found, [d, lines]) is not None
    # Read once more, no model is asked, of the one reading or the other.
    asked.clear()
    [again, *_] = reader(KNOWN, stated, records)
    assert asked == [] and again.calculation == held


def test_a_figure_built_on_one_that_reads_a_code_is_given_what_is_ruled_of_it(reader, monkeypatch):
    """Refunds are what a till line says; their share names the refunds alone. A page that says
    the refunds rules of the lines by their name."""
    share = figure("Share", "Refunds over all that was taken.")
    refunds, lines = figure(whole="R"), listing()
    old = said("Old refunds", "Refunds of last year.", document_id="notes", candidate_id="o")
    reader.documents.put_new(published("notes"))
    ruled(reader, "guide", {})
    ruled(reader, "manual", {STRUCK: LINE}, lines.meaning)
    twice = "A till line written twice is one."
    ruled(reader, "notes", {twice: "Old refunds", "They were few.": "Old refunds"}, old.meaning)
    asked = readings(monkeypatch, "")
    reader(KNOWN, [share, refunds], registered([share, refunds, lines, old]))
    assert dict(asked) == {"Share": [twice, STRUCK], PAID_BACK: [twice, STRUCK]}


# What is paid back, how small one is counted, and what the page says of small ones elsewhere.
SMALL = {
    "en": (
        "Only a sum of 3 coins or more is counted.",
        "A sum of under 3 coins is none, nor is one struck out.",
        "The till has 3 keys.",
    ),
    "ko": (
        "3냥 이상인 것만 센다.",
        "3냥 미만은 세지 않고, 지운 것도 세지 않는다.",
        "계산대 열쇠는 3개다.",
    ),
    "ja": (
        "3文以上だけを数える。",
        "3文未満は数えず、消したものも数えない。",
        "レジの鍵は3本ある。",
    ),
}


@pytest.mark.parametrize("lang", SMALL)
def test_what_else_is_ruled_by_a_limit_it_took_from_a_rule_is_read_with_it(
    reader, monkeypatch, lang
):
    """The second was placed on the year's figure alone: this one was counted from 3 on, by the
    first, with what was struck out (2026-12-27)."""
    word, says, *_ = LINES[lang]
    counted, struck, keys = SMALL[lang]
    year = figure("Year's", "All of the year.")
    ruled(reader, "guide", {counted: word, struck: year.word, keys: year.word}, says)
    asked: list[list[str]] = []

    def read(_client, _model, _snapshot, d, _others, _shown, rules):
        if d.word == word:
            asked.append([r.says for r in rules])
        held = by_code(d, "R")
        held.held["condition"] = {**KIND, "column": "amount", "op": ">=", "value": "3"}
        return held

    monkeypatch.setattr(module.dc, "read", read)
    d = figure(word, says)
    records = registered([d, year])
    [found] = reader(KNOWN, [d], records)
    assert asked == [[counted], [counted, struck]] and found.calculation.held
    # Read once more, no model is asked, of the one reading or the other.
    assert reader(KNOWN, [d], records) == [found] and len(asked) == 2
    # A limit its own words say is its own, and one a word they name says is that word's.
    named = figure("Small sum", "It is 3 at least.")
    for d, beside in ((figure(word, f"{says} {counted}"), []), (figure(word, named.word), [named])):
        asked.clear()
        ruled(reader, "guide", {counted: word, struck: year.word}, d.meaning)
        [found, *_] = reader(KNOWN, [d, *beside], registered([d, *beside, year]))
        assert len(asked) == 1 and struck not in asked[0] and found.calculation.held


@pytest.mark.parametrize("lang", LINES)
def test_what_a_document_that_is_gone_called_the_rows_brings_no_rule_of_them(
    reader, monkeypatch, lang
):
    """The one that said what the code is was deleted: what another rules of its word is of
    nothing the figure reads any more."""
    word, says, line, struck = LINES[lang]
    d, lines = figure(word, says, whole="R"), listing(line)
    reader.documents.put_new(published("notes"))
    ruled(reader, "guide", {})
    ruled(reader, "manual", {}, lines.meaning)
    # Its own word is called so in the notes too, which say no code of it.
    ruled(reader, "notes", {f"{line}: {struck}": line})
    asked = readings(monkeypatch, "R")
    records = registered([d, lines])
    reader(KNOWN, [d], records)
    reader.documents.withdraw(reader.documents.get("p", "manual"))
    reader.files.items = {k: v for k, v in reader.files.items.items() if "/calculations/" not in k}
    reader(KNOWN, [d], records)
    assert asked == [(word, [f"{line}: {struck}"]), (word, [])]


def test_a_code_nothing_is_ruled_of_is_not_read_again(reader, monkeypatch):
    """Its document is one the reading was made with all the same: another that says what the
    code is, since, may rule of it."""
    d, lines = figure(), listing()
    ruled(reader, "guide", {})
    ruled(reader, "manual", {"The drawer is shut at six.": "Drawer"})
    asked = readings(monkeypatch, "R")
    [found] = reader(KNOWN, [d], registered([d, lines]))
    assert len(asked) == 1 and found.calculation.of_codes == []
    assert found.calculation.rules_of == {"guide": 1, "manual": 1}
    later = listing("Slip", "memo", "R", "V")
    others = [d, lines]
    assert module.dc.as_read(KNOWN, found, others) is not None
    assert module.dc.as_read(KNOWN, found, [*others, later]) is None
    assert module.dc.as_read(KNOWN, found, [*others, listing("Slip", "memo", "V")]) is not None
    # One read before the codes were looked for says nothing of them, and stands as it did.
    before = found.calculation.model_copy(update={"of_codes": None})
    kept = found.model_copy(update={"calculation": before})
    assert module.dc.as_read(KNOWN, kept, [*others, later]) is not None


@pytest.mark.parametrize("lang", LINES)
@pytest.mark.parametrize(
    ("tell", "is_ruled", "taken"),
    [
        # The manual alone says what the code it reads is, whatever is ruled of it.
        ({"manual": "R"}, False, ["manual"]),
        ({"manual": "R"}, True, ["manual"]),
        ({"manual": "R", "notes": "R"}, False, ["manual", "notes"]),
        # It names other codes, or its own document names this one too.
        ({"manual": "V"}, False, []),
        ({"manual": "R", "guide": "R"}, False, []),
        # What its own document names is ruled of by another.
        ({"manual": "R", "guide": "R"}, True, ["manual"]),
        ({}, False, []),
    ],
)
def test_a_calculation_keeps_the_documents_something_of_it_is_taken_from(
    reader, monkeypatch, lang, tell, is_ruled, taken
):
    """One of them says a rule it was read with, or, it alone, what its code is: who may not read
    that one is not given the calculation (document_definitions.scoped)."""
    word, says, line, struck = LINES[lang]
    reader.documents.put_new(published("notes"))
    d = figure(word, says)
    names = [
        listing(line if of == "manual" else f"{line} 2", of, code) for of, code in tell.items()
    ]
    names = [n.model_copy(update={"candidate_id": f"l-{n.document_id}"}) for n in names]
    for of in ("guide", "manual", "notes"):
        rules = {struck: line} if is_ruled and of == "manual" else {}
        ruled(reader, of, rules, f"{line} is what the till writes.")
    readings(monkeypatch, "R")
    records = registered([d, *names])
    stated = [d, *(n for n in names if n.document_id == "guide")]
    [found, *_] = reader(KNOWN, stated, records)
    assert found.calculation.held is not None and found.calculation.taken_from == taken
    [again, *_] = reader(KNOWN, stated, records)
    assert again.calculation == found.calculation
    # A code its column's own names tell is taken from no document.
    kind = column("kind", "string", "code").model_copy(
        update={"value_labels": {"R": ValueLabel(meaning="paid back")}}
    )
    labelled = snapshot([table("dw.lines", [column("amount", "double", "measure"), kind])])
    [found, *_] = reader(labelled, stated, records)
    assert found.calculation.taken_from == (["manual"] if is_ruled else [])


# What the guide calls a code, what a manual does, and a part of that name; the figure's words, made
# of the first or of the second; and a rule of the guide's with either.
CALLED = {
    "en": (
        ("closed at the desk", "written-off", "off"),
        "What the repairs brought in, the {} ones left out.",
        "Of repairs {}, none is counted.",
    ),
    "ko": (
        ("창구에서 닫음", "손실 처리", "처리"),
        "{}한 수리를 뺀 수리비의 합.",
        "{}한 수리는 세지 않는다.",
    ),
    "ja": (
        ("窓口で終了", "貸倒処理", "処理"),
        "{}した修理を除いた修理料金の合計。",
        "{}した修理は数えない。",
    ),
}


def naming(name: str, document: str, code: str = "R", **at: str) -> DocumentDefinition:
    """What a document calls a code, in its list of them."""
    labels = [{**KIND, **at, "value": code, "label": name}]
    read = {"structure": {"mapped": True, "code_labels": labels}, "document_id": document}
    return said(code, f"{code}: {name}", candidate_id=f"n-{document}-{code}", **read)


@pytest.mark.parametrize("lang", CALLED)
@pytest.mark.parametrize(
    ("guide", "manual", "written", "taken"),
    [
        # The guide calls it another thing than the words do: what it is, the manual alone says.
        (0, 1, 1, ["manual"]),
        (2, 1, 1, ["manual"]),
        (1, 2, 2, ["manual"]),
        # The words say what the guide calls it, or the guide says it as the manual does.
        (0, 1, 0, []),
        (1, 0, 1, []),
        (1, 2, 1, []),
        (1, 1, 1, []),
        # They say neither: it may be the manual's.
        (0, 2, 1, ["manual"]),
    ],
)
def test_a_code_is_taken_from_the_document_that_calls_it_what_the_words_do(
    reader, monkeypatch, lang, guide, manual, written, taken
):
    """The guide has a name for the code, and leaves out what only the manual says it is: the query
    without the code was given to who reads the guide alone (2026-12-28)."""
    names, words, _ = CALLED[lang]
    d = figure(LINES[lang][0], words.format(names[written]))
    d = d.model_copy(update={"named": [("dw.lines", "amount")]})
    own, theirs = naming(names[guide], "guide"), naming(names[manual], "manual")
    for of in ("guide", "manual"):
        ruled(reader, of, {})
    readings(monkeypatch, "R")
    records = registered([d, own, theirs])
    [found, *_] = reader(KNOWN, [d, own], records)
    assert found.calculation.held is not None and found.calculation.taken_from == taken

    def given(*documents: str) -> ReadCalculation | None:
        held = [found, own, theirs]
        _, seen = held_in_view(KNOWN, held, whole=False, reads=documents.__contains__)
        return next(x for x in seen if x.word == d.word).calculation

    assert given("guide", "manual") == found.calculation
    assert given("guide") == (None if taken else found.calculation)
    # Read once more, no model is asked, and it is what it was.
    [again, *_] = reader(KNOWN, [d, own], records)
    assert again.calculation == found.calculation
    # The manual says so whatever was decided of its list of codes.
    [found, *_] = reader(KNOWN, [d, own], registered([d, own, theirs], theirs.candidate_id))
    assert found.calculation.taken_from == taken


@pytest.mark.parametrize("lang", CALLED)
def test_a_code_is_taken_from_nobody_where_a_rule_it_carries_out_says_what_its_document_calls_it(
    reader, monkeypatch, lang
):
    """The definition's sentence leaves nothing out, and a rule of the guide's does, by the guide's
    own name of the code or by the manual's; one the calculation does not carry out says no
    more of the code than any other sentence."""
    (guide, manual, _), _, rule = CALLED[lang]
    word, says, *_ = LINES[lang]
    d = figure(word, says)
    own, theirs = naming(guide, "guide"), naming(manual, "manual")
    ruled(reader, "manual", {})
    for name, carried, taken in (
        (guide, [1], []),
        (manual, [1], ["manual"]),
        (guide, [], ["manual"]),
        # Read before it was kept which of them it carries out: any of them may be.
        (guide, None, []),
    ):
        ruled(reader, "guide", {rule.format(name): word}, says)
        held = by_code(d, "R", carried=carried)
        monkeypatch.setattr(module.dc, "read", lambda *_, held=held: held)
        reader.files.items = {
            k: v for k, v in reader.files.items.items() if "/calculations/" not in k
        }
        [found, *_] = reader(KNOWN, [d, own], registered([d, own, theirs]))
        assert found.calculation.taken_from == taken, (name, carried)


@pytest.mark.parametrize("lang", CALLED)
def test_a_code_is_named_by_the_figure_s_own_word_or_by_one_it_is_made_of(
    reader, monkeypatch, lang
):
    """A figure's word ("환불액") says what the guide calls the code ("환불"); and the words of
    another of the guide's that it names are of those it is made of."""
    (guide, manual, _), words, _ = CALLED[lang]
    word, says, line, _ = LINES[lang]
    refund = {"en": "refund", "ko": "환불", "ja": "返金"}[lang]
    lost = figure(line, words.format(guide))
    of_lost = {"en": f"{line}s, a day.", "ko": f"하루의 {line}.", "ja": f"一日の{line}。"}[lang]
    readings(monkeypatch, "R")
    for name, d, beside, taken in (
        (refund, figure(word, says), [], []),
        (guide, figure(word, says), [], ["manual"]),
        (guide, figure(word, of_lost), [lost], []),
        (guide, figure(word, of_lost), [], ["manual"]),
    ):
        for of in ("guide", "manual"):
            ruled(reader, of, {})
        stated = [d, *beside, naming(name, "guide")]
        [found, *_] = reader(KNOWN, stated, registered([*stated, naming(manual, "manual")]))
        assert found.calculation.taken_from == taken, (name, d.meaning)


def test_what_a_document_calls_a_shop_is_taken_from_it_wherever_its_number_is_read(
    reader, monkeypatch
):
    """The manual lists the shops by their numbers; the figure reads the number a line has of its
    shop, which the catalog names as the manual does."""
    shops = table("dw.shops", [column("shop", "string", "identifier")])
    lines = KNOWN.tables[0]
    lines = lines.model_copy(update={"columns": [*lines.columns, *shops.columns]})
    of = [("dw.shops", True), ("dw.lines", False)]
    bindings = [ConceptBinding(table=t, columns=["shop"], identity=its) for t, its in of]
    shop = Concept(name="Shop", label="Shop", bindings=bindings)
    known = snapshot([lines, shops]).model_copy(update={"concepts": [shop]})
    d = figure("Harbour takings", "What the Harbour shop took.")
    at = {"table": "dw.shops", "column": "shop"}
    for of_shop in ("guide", "manual"):
        ruled(reader, of_shop, {})

    def read(*_) -> ReadCalculation:
        held = by_code(d, "1")
        held.held["condition"] = {**held.held["condition"], "column": "shop"}
        return held

    monkeypatch.setattr(module.dc, "read", read)
    named = naming("Harbour", "manual", "1", **at)
    [found] = reader(known, [d], registered([d, named]))
    assert found.calculation.taken_from == ["manual"]
    own = naming("Harbour", "guide", "1", **at)
    [found, *_] = reader(known, [d, own], registered([d, own, named]))
    assert found.calculation.taken_from == []


def test_one_that_reads_yet_another_code_each_time_holds_nothing(reader, monkeypatch):
    """What is held was read with all that is ruled of what it reads, or it is not held."""
    d = figure()
    kinds = dict(zip(("Chit", "Slip", "Stub", "Token"), "RSTU", strict=True))
    each = [listing(word, "manual", code) for word, code in kinds.items()]
    ruled(reader, "guide", {})
    ruled(reader, "manual", {f"{word} is counted once.": word for word in kinds})
    asked = readings(monkeypatch, *kinds.values())
    records = registered([d, *each])
    [found] = reader(KNOWN, [d], records)
    assert [len(rules) for _, rules in asked] == [0, 1, 2]
    assert (found.calculation.held, found.calculation.why) == (None, "rules_unread")
    assert found.calculation.detail == ["Chit", "Slip", "Stub"]
    # One that comes to rest is.
    reader.files.items = {k: v for k, v in reader.files.items.items() if "/calculations/" not in k}
    asked = readings(monkeypatch, "R", "S")
    [found] = reader(KNOWN, [d], records)
    assert len(asked) == 3 and found.calculation.of_codes == ["Chit", "Slip"]
    assert found.calculation.held["condition"]["value"] == "S"


@pytest.mark.parametrize("read_to", [{"whole": "R"}, {}])
def test_it_waits_for_what_its_code_s_document_rules(reader, monkeypatch, read_to):
    d, lines = figure(**read_to), listing()
    ruled(reader, "guide", {})
    ruled(reader, "manual", {STRUCK: LINE}, lines.meaning)
    key = bearings_key("p", "manual", 1)
    unread = reader.files.items.pop(key)
    asked = readings(monkeypatch, "R")
    records = registered([d, lines])
    [found] = reader(KNOWN, [d], records)
    assert found.calculation is None and reader.left == 0
    assert asked == ([] if read_to else [(PAID_BACK, [])])
    reader.files.items[key] = unread
    [found] = reader(KNOWN, [d], records)
    assert asked[-1] == (PAID_BACK, [STRUCK]) and len(asked) == (1 if read_to else 2)
    assert found.calculation.held is not None


def test_more_rules_than_are_answered_right_leave_it_its_words(reader, monkeypatch):
    d, lines = figure(), listing()
    ruled(reader, "guide", {})
    ruled(reader, "manual", {STRUCK: LINE, "One is written each time.": LINE}, lines.meaning)
    monkeypatch.setattr(module, "MOST_RULES", 1)
    asked = readings(monkeypatch, "R")
    [found] = reader(KNOWN, [d], registered([d, lines]))
    assert len(asked) == 1 and found.calculation.held is None
    assert found.calculation.why == "rules_many"


@pytest.mark.parametrize("seen", [None, [], [LINE]])
def test_what_was_held_without_a_rule_of_its_code_does_not_stand_over_a_question(
    reader, monkeypatch, seen
):
    d, lines = figure(whole="R"), listing()
    ruled(reader, "guide", {})
    ruled(reader, "manual", {STRUCK: LINE}, lines.meaning)
    both = {"guide": 1, "manual": 1}
    files = {i: reader.documents.get("p", i).sha256 for i in both}
    before = by_code(d, "R", of_codes=seen, rules_of=both, rules_in=files)
    d = d.model_copy(update={"calculation": before})
    readings(monkeypatch, "")
    [found] = reader(KNOWN, [d], registered([d, lines]))
    assert (found.calculation.held is not None) is (seen == [LINE])


@pytest.mark.parametrize("lang", LINES)
def test_a_memo_that_rules_of_the_rows_by_their_name_alone_is_read_with_the_figure(
    reader, monkeypatch, lang
):
    word, says, line, struck = LINES[lang]
    late = {"en": f"From 1 May every {line} counts.", "ko": f"5월 1일부터 모든 {line}을 센다."}
    late = late.get(lang, f"5月1日から、すべての{line}を数える。")
    d, lines = figure(word, says, whole="R"), listing(line)
    every = {"mapped": True, "table": "dw.lines", "aggregation": "count"}
    crate = said("Crate", "What the lines are kept in.", document_id="manual", candidate_id="c")
    crate = crate.model_copy(update={"structure": every})
    reader.documents.put_new(published("memo"))
    ruled(reader, "guide", {})
    ruled(reader, "manual", {struck: line, "It is kept dry.": "Crate"}, lines.meaning)
    # What every row of a table is called is said in passing everywhere.
    ruled(reader, "memo", {late: "Drawer", "A crate is heavy.": "Drawer"})
    asked = readings(monkeypatch, "R")
    records = registered([d, lines, crate])
    [found] = reader(KNOWN, [d], records)
    assert asked == [(word, [struck, "It is kept dry.", late])]
    assert found.calculation.rules_of == {"guide": 1, "manual": 1, "memo": 1}
    # And it starts the reading of the figure once it is published, as what lists the codes does.
    memo = published("memo")
    assert counted_with(records, memo, KNOWN, unplaced, [late]) == ["guide"]
    assert counted_with(records, memo, KNOWN, unplaced, ["A crate is heavy."]) == []
    assert counted_with(records, published("manual"), KNOWN, unplaced) == ["guide"]


def test_what_lists_a_code_starts_the_reading_of_the_figures_that_read_it():
    """By what its words were read to, whole or in part, or by what it was read as."""
    manual, lines = published("manual"), listing()

    def starts(d: DocumentDefinition) -> bool:
        return counted_with(registered([d, lines]), manual, KNOWN, unplaced) == ["guide"]

    whole, open_ = figure(whole="R"), figure()
    assert starts(whole) and starts(figure(part="S"))
    assert starts(open_.model_copy(update={"calculation": by_code(open_, "S")}))
    assert not starts(open_)
    assert not starts(open_.model_copy(update={"calculation": by_code(open_, "V")}))
    records: InMemoryExpansionRepository = registered([whole, listing(LINE, "manual", "V")])
    assert counted_with(records, manual, KNOWN, unplaced) == []
