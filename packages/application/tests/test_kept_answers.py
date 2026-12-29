"""What the readings of a calculation wrote, kept for a release with other checks (application/
documents/kept_answers.py): it holds that to its own, asks no model again, and lets go of nothing
that two readings had answered alike."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from application.documents import calculation_readings as module
from application.documents.calculation_readings import CalculationReader
from application.documents.document_store import InMemoryDocumentFiles, document_prefix
from application.documents.kept_answers import WrittenBy, keep_answers, still_holds
from application.knowledge import kept_definitions
from core.documents.definition_rules import Rule
from core.knowledge.document_definitions import (
    DocumentDefinition,
    ReadCalculation,
    Wrote,
    together,
)
from core.knowledge.model import STORED
from core.query import document_calculation as dc
from core.query import read_again

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from figure_sql import answered, as_written
from test_calculation_kept import KNOWN, NIGHTS, WORDS, beside_the_manual, full
from test_calculation_readings import publishing, registered, ruled, said
from test_query_semantics import snapshot

# What the manual rules of the guide's word: it changes nothing of which huts are full.
RULE = {
    "en": "A Full hut under moss is told of elsewhere.",
    "ko": "이끼 낀 꽉 찬 산장은 따로 적는다.",
    "ja": "苔むした混んだ山小屋は別に書く。",
}
OVER = {"table": "dw.nights", "column": "lodgers", "op": ">", "value": "6"}
FULL = {"kind": "condition", "condition": OVER}
ASKS = {"kind": "none", "missing": [{"name": "-", "why": "other", "asks": "?"}]}


@pytest.fixture
def reader() -> CalculationReader:
    return beside_the_manual()


class Model:
    """Writes the next of `records` each time a definition is read, the last ever after, and of
    each rule it is given that it changes nothing."""

    def __init__(self, *records: dict[str, Any]):
        self.records, self.asked = list(records), 0

    def converse(self, **request: Any) -> dict[str, Any]:
        wrote = as_written(self.records[min(self.asked, len(self.records) - 1)])
        self.asked += 1
        given = json.loads(request["messages"][0]["content"][0]["text"])
        uses = [{"n": r["n"], "use": "unchanged"} for r in given.get("rules", [])]
        call = {"toolUseId": "t", "name": dc.TOOL}
        call["input"] = answered(request, {"rules": uses, **wrote})
        return {
            "output": {"message": {"role": "assistant", "content": [{"toolUse": call}]}},
            "usage": {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2},
            "stopReason": "tool_use",
        }


def by(reader: CalculationReader, *records: dict[str, Any]) -> Model:
    """Who the reader asks from now on."""
    model = Model(*records)
    reader.client = lambda: model
    return model


def read(reader: CalculationReader, *of: DocumentDefinition, known: Any = KNOWN) -> Any:
    """The guide's own definition as it is read now, beside the manual's."""
    [found] = reader(known, [of[0]], registered(list(of)))
    return found


def written_by(reader: CalculationReader, of: ReadCalculation) -> dict[str, Any]:
    """Who wrote what is kept of a calculation of the guide's, as the file says."""
    kept = reader.files.get_json(f"{document_prefix('p', 'guide')}/readings/{of.readings}.json")
    return json.loads(kept)["by"]


def another_release(monkeypatch, changed: str, reader: CalculationReader) -> None:
    if changed == "checks":
        now = dc.CHECKS + 1
        for of in (dc, read_again, kept_definitions):
            monkeypatch.setattr(of, "CHECKS", now)
    elif changed == "what it is told":
        monkeypatch.setattr(module, "text", lambda _name: "Read it so.")
    elif changed == "form":
        monkeypatch.setattr(dc, "tool_spec", lambda: {"another": "form"})
    else:
        reader.model = "another"


@pytest.mark.parametrize("lang", WORDS)
@pytest.mark.parametrize("changed", ["checks", "what it is told", "form", "model"])
def test_a_later_release_holds_what_was_written_and_asks_no_model(
    reader,
    monkeypatch,
    lang,
    changed,
):
    word, says, *_ = WORDS[lang]
    ruled(reader, "manual", {RULE[lang]: word}, says)
    by(reader, FULL)
    first = read(reader, full(word, says))
    was = first.calculation
    assert was.held and was.checks == dc.CHECKS and was.readings
    assert ReadCalculation.model_validate_json(was.model_dump_json(), context=STORED) == was
    wrote = written_by(reader, was)
    assert (wrote["model"], wrote["checks"]) == ("synthetic", dc.CHECKS)
    another_release(monkeypatch, changed, reader)
    model = by(reader, ASKS)
    now = read(reader, first).calculation
    assert model.asked == 0
    # Whoever wrote it is still said of it, should all of theirs be read again.
    assert written_by(reader, now) == wrote != reader._written_by().model_dump()
    assert now.checks == dc.CHECKS and now.made_from.by != was.made_from.by
    changes = {"checks": was.checks, "made_from": was.made_from}
    assert now.model_copy(update=changes) == was
    # And is kept as one of this release: nothing of it is held to anything again.
    monkeypatch.setattr(module, "still_holds", lambda *_: pytest.fail("held already"))
    assert read(reader, first.model_copy(update={"calculation": now})).calculation == now


@pytest.mark.parametrize("lang", WORDS)
@pytest.mark.parametrize("changed", ["checks", "what it is told", "form", "model"])
def test_one_left_open_is_read_again_by_a_later_release(reader, monkeypatch, lang, changed):
    """A release that is told more may hold what one before it had to ask about. The same release
    asks no model of it twice."""
    word, says, *_ = WORDS[lang]
    by(reader, ASKS)
    first = read(reader, full(word, says))
    assert (first.calculation.held, first.calculation.why) == (None, "open")
    model = by(reader, FULL)
    assert read(reader, first).calculation == first.calculation
    assert model.asked == 0
    another_release(monkeypatch, changed, reader)
    found = read(reader, first).calculation
    assert model.asked == 2 and found.held is not None
    assert read(reader, first).calculation == found and model.asked == 2


@pytest.mark.parametrize("lang", WORDS)
@pytest.mark.parametrize("changed", ["rule", "words", "column"])
def test_it_is_read_again_where_what_it_was_read_from_is_other(
    reader,
    monkeypatch,
    lang,
    changed,
):
    """What was answered of other words, of other rules or of a column told otherwise answers
    nothing of these."""
    word, says, *_ = WORDS[lang]
    d, known = full(word, says), KNOWN
    by(reader, FULL)
    first = read(reader, d)
    another_release(monkeypatch, "checks", reader)
    if changed == "rule":
        ruled(reader, "manual", {RULE[lang]: word}, says)
    if changed == "words":
        first = first.model_copy(update={"meaning": f"{says} -"})
    if changed == "column":
        told = [c.model_copy(update={"source_description": "who lay down"}) for c in NIGHTS.columns]
        known = snapshot([NIGHTS.model_copy(update={"columns": told})])
    model = by(reader, FULL)
    found, was = read(reader, first, known=known).calculation, first.calculation
    assert model.asked == 2 and found.checks == dc.CHECKS
    assert {**found.held, "words": "-"} == {**was.held, "words": "-"}
    assert found.readings != was.readings


@pytest.mark.parametrize("lang", WORDS)
@pytest.mark.parametrize("again", ["held", "asks"])
@pytest.mark.parametrize("kind", ["wrong", "asked of"])
def test_what_the_checks_of_now_do_not_hold_is_read_again_and_not_kept(
    reader,
    monkeypatch,
    lang,
    again,
    kind,
):
    word, says, *_ = WORDS[lang]
    by(reader, FULL)
    first = read(reader, full(word, says))
    another_release(monkeypatch, "checks", reader)
    asks = frozenset() if kind == "wrong" else frozenset({"new"})
    new = dc.Fault("a_new_check", "It is not so.", asks)

    def rest(reading, _whole):  # it says so of what is quoted whole
        return [new] if reading.record.says_how == says else []

    monkeypatch.setattr(dc, "_rest", rest)
    part = says.rstrip(".。")
    model = by(reader, {**FULL, "says_how": part} if again == "held" else ASKS)
    found = read(reader, first).calculation
    assert model.asked == (2 if again == "held" else 1)
    if again == "held":
        assert found.held == first.calculation.held and found.checks == dc.CHECKS
    else:
        assert found.held is None and found.why == "open"


def test_what_is_asked_of_a_record_now_is_answered_by_none_written_before():
    """A record written after another fault was told answers that one alone: what the checks of now
    ask of the first is a question that nobody was asked."""
    told = dc.Fault("a_check", "It is not so.")
    asked = dc.Fault("another", "Is it so?", frozenset({"new"}))
    d, faults = full(), {}

    def held(_view, _d, _named, wrote, _rules, _headings, answers):
        found = [f for f in faults.get(wrote["n"], []) if not f.asks or not f.asks <= answers]
        return found or ReadCalculation(held={"n": wrote["n"]})

    def of(**more: Any) -> ReadCalculation | None:
        faults.clear()
        faults.update({1: [told], **more.get("faults", {})})
        first = [Wrote({"n": 1}), Wrote({"n": 2}, frozenset(more.get("then", ())))]
        return dc.read_of_answers(KNOWN, d, [], [], [first, first][: more.get("readings", 2)])

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(dc, "held_to_words", held)
        patch.setattr(dc, "_but_for_relations", lambda *a: a[6])
        patch.setattr(dc, "_but_for_its_word", lambda *_: "")
        patch.setattr(dc, "_one_number", lambda *_: True)
        patch.setattr(dc, "alike", lambda *_: True)
        patch.setattr(dc, "_ever", lambda _: 0)
        patch.setattr(dc.HeldDefinition, "model_validate", lambda x: SimpleNamespace(**x))
        patch.setattr(dc, "_with_settled", lambda found, *_: found)
        assert of().held == {"n": 2}
        # What is wrong with the last of them, or asked of the first and not then.
        assert of(faults={2: [told]}) is not None and of(faults={2: [told]}).held is None
        assert of(faults={2: [asked]}) is None
        assert of(faults={1: [told, asked]}) is None
        assert of(faults={1: [told, asked]}, then=["new"]).held == {"n": 2}
        # Of one reading alone, another is to be asked.
        assert of(readings=1) is None


@pytest.mark.parametrize("lang", WORDS)
def test_the_words_of_each_document_are_kept_with_it_alone(reader, monkeypatch, lang):
    """One that is deleted leaves none of them behind, and what was read with them is read again."""
    word, says, *_ = WORDS[lang]
    ruled(reader, "manual", {RULE[lang]: word}, says)
    by(reader, FULL)
    first = read(reader, full(word, says))
    kept = {k: v[-1].decode() for k, v in reader.files.items.items() if "/readings/" in k}
    of = {
        at: [says for k, says in kept.items() if k.startswith(f"{document_prefix('p', at)}/")]
        for at in ("guide", "manual")
    }
    assert [len(each) for each in of.values()] == [1, 1]
    told = [json.dumps(x, ensure_ascii=False)[1:-1] for x in (says, RULE[lang])]
    assert told[0] in of["guide"][0] and told[1] not in of["guide"][0]
    assert told[1] in of["manual"][0]
    another_release(monkeypatch, "checks", reader)
    reader.files.delete_prefix(f"{document_prefix('p', 'manual')}/readings")
    model = by(reader, FULL)
    assert read(reader, first).calculation.held and model.asked == 2


def test_what_could_not_be_kept_is_held_all_the_same(reader, monkeypatch):
    def full_disk(*_: Any) -> str:
        raise OSError("no room")

    monkeypatch.setattr(module, "keep_answers", full_disk)
    by(reader, FULL)
    first = read(reader, full())
    assert first.calculation.held and first.calculation.readings == ""
    another_release(monkeypatch, "checks", reader)
    model = by(reader, FULL)
    assert read(reader, first).calculation.held and model.asked == 2


def test_none_is_held_again_once_the_time_is_out(reader, monkeypatch):
    by(reader, FULL)
    first = read(reader, full())
    another_release(monkeypatch, "checks", reader)
    reader.remaining_s = lambda: module.REGISTER_RESERVE_S
    records = registered([first])
    assert reader.by_now(KNOWN, [first], records) == [first]
    reader.remaining_s = lambda: module.REGISTER_RESERVE_S + 1
    [now] = reader.by_now(KNOWN, [first], records)
    assert now.calculation.checks == dc.CHECKS


def test_what_is_kept_is_given_back_as_it_was_given(monkeypatch):
    """A word said in two places under their headings, made of one that two documents say alike,
    read with rules of both, one of them and a clause held by code, and with what answers a
    question of each kind."""

    def stated(word: str, says: str, of: str, at: int, passage: str = "") -> DocumentDefinition:
        cites = [f"document:{of}#analysis-1/segment-{at}"]
        found = said(word, says, document_id=of, quotes=[says], citations=cites)
        found._passage = passage or None
        return found

    d = together(
        [
            stated("Full hut", "A hut of over 6 lodgers is full.", "guide", 0, "Full. Over 6."),
            stated("Full hut", "One boarded up is not.", "guide", 4),
        ]
    )
    named = [
        together([stated("Hut", "A hut has a whistle", at, n) for n, at in enumerate(("x", "y"))])
    ]
    rules = [
        Rule("One under moss is none.", "Moss is none.", counts=True, always=True),
        Rule("Two lanterns are one.", of="Y.pdf", about="Lantern", kinds="Hut", steps=True),
    ]
    headings = {"document:guide#analysis-1/segment-4": "Huts", "document:guide#other": "Else"}
    answers = {"Hut": "Which hut?", rules[1].says: "How many?"}
    kept = dc.KeptByCode([rules[0].says], ["has a whistle", "not of any words"])
    wrote = [[Wrote({"a": 1}), Wrote(None, frozenset({"b", "a"}))], [Wrote({"c": [0.5, "7"]})]]
    result = ReadCalculation(held={"of": "it"}, carried=[1], asked=[2], left_again=[2])
    result._wrote = wrote
    files = InMemoryDocumentFiles()
    who = WrittenBy(model="m", prompt="p", form="f", checks=1)
    number = keep_answers(
        files, "p", d, named, rules, [[], ["y", "x"]], headings, answers, kept, result, who
    )
    assert sorted(k.rpartition("/")[0] for k in files.items) == [
        f"{document_prefix('p', at)}/readings" for at in ("guide", "x", "y")
    ]
    given: list[Any] = []

    def again(*those: Any) -> ReadCalculation:
        given.extend(those)
        return result

    monkeypatch.setattr(dc, "read_of_answers", again)
    of_it = result.model_copy(update={"readings": number})
    assert still_holds(files, KNOWN, "guide", of_it)
    _, d_now, named_now, rules_now, wrote_now, headings_now, _, answers_now, kept_now = given
    for then, now in ((d, d_now), *zip(named, named_now, strict=True)):
        assert [(p, p._passage) for p in then.parts] == [(p, p._passage) for p in now.parts]
        assert dc.own_words(then) == dc.own_words(now) and dc.says(then) == dc.says(now)
    assert (rules_now, wrote_now, answers_now) == (rules, wrote, answers)
    assert headings_now == {"document:guide#analysis-1/segment-4": "Huts"}
    assert (list(kept_now.rules), list(kept_now.clauses)) == (kept.rules, kept.clauses)
    # Held by other rules, or to another number, it is not what was read.
    for more in ({"carried": [2]}, {"asked": []}, {"left_again": []}, {"held": None}):
        other = result.model_copy(update=more)
        monkeypatch.setattr(dc, "read_of_answers", lambda *_, other=other: other)
        assert not still_holds(files, KNOWN, "guide", of_it)
    monkeypatch.setattr(dc, "read_of_answers", lambda *_: None)
    assert not still_holds(files, KNOWN, "guide", of_it)


@pytest.mark.parametrize("ahead", [True, False])
@pytest.mark.parametrize("lang", WORDS)
def test_analysed_again_by_a_later_release_it_stands(reader, monkeypatch, lang, ahead):
    """All of a project is analysed again with a new release, its rules read first or not: what the
    analysis before was held to is what the new one is told to stand by."""
    word, says, *_ = WORDS[lang]
    pipeline, records = publishing(reader, KNOWN)
    document = reader.documents.get("p", "guide")
    by(reader, FULL)
    first = read(reader, full(word, says).model_copy(update={"quotes": [says]}))
    another_release(monkeypatch, "checks", reader)
    model = by(reader, ASKS)
    pipeline.model_client = lambda: model
    comparer = pipeline._comparer(document, rules_ahead=ahead)
    assert (comparer.calculations is None) is ahead
    [now] = comparer.by_now(KNOWN, [first], records)
    assert now.calculation.checks == dc.CHECKS and model.asked == 0


def test_a_release_that_knows_no_such_number_reads_what_is_kept_with_it():
    """One that is gone back to reads the rows a later one wrote."""
    d = full().model_copy(update={"calculation": ReadCalculation(held={"of": "it"})})
    row = d.model_dump(mode="json")
    row["calculation"]["a_number_of_later"] = "0123"
    assert DocumentDefinition.model_validate(row, context=STORED) == d
