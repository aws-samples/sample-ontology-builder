"""A definition left open by a rule of rows in no figure is read once more with which rows those
are, where the rule was read to them by itself (application/documents/calculation_readings.py,
statement_uncounted.py): what each is told, that it is kept with it, what becomes of all it had
asked, and that nothing changes for one that no such rule is of."""

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from application.documents.calculation_readings import CalculationReader
from application.documents.document_store import load_analysis
from application.documents.statement_uncounted import read_uncounted, uncounted_key
from application.knowledge.document_definitions import counted_with
from core.knowledge.document_definitions import (
    CalculationLack,
    DocumentDefinition,
    ReadCalculation,
    RuleLeft,
)
from core.query.document_uncounted import TOOL, DocumentUncounted, RowsOut, Uncounted
from core.query.spec import Condition
from core.query.uncounted_evidence import read_with

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_calculation_readings import (
    NOW,
    TWO_FIGURES,
    definition,
    module,
    published,
    reader,
    registered,
    ruled,
    unplaced,
)
from test_calculations_counted_once import KNOWN, MOVES, of_table
from test_rows_alike import Asks

__all__ = ["reader"]

# A word, a rule of which moves are in no figure, and another of the word.
SAID = {
    "en": ("Reach", "A move made to try a cart is in none of our figures.",
           "A move called off reaches nothing."),
    "ko": ("도달 거리", "수레를 시험하려고 한 이동은 어느 집계에도 넣지 않는다.",
           "취소한 이동은 도달하지 않은 것이다."),
    "ja": ("到達距離", "荷車を試すための移動は、どの集計にも入れない。",
           "取り消した移動は到達していない。"),
}  # fmt: skip
TRIAL = "moves.note_no IS NULL"
SOME = RowsOut(rows=6, out=2)


def read_to(
    reader: CalculationReader, document: str, data: RowsOut | None = SOME, at: str = "r0"
) -> None:
    """The statement `at` of a document read by itself to the moves with no note."""
    out = Condition(table=MOVES, column="note_no", op="is null", value="")
    kept = Uncounted(statement=at, quote="q", out=out, said=TRIAL, data=data)
    found = DocumentUncounted(
        project_id="p",
        document_id=document,
        analysis_version=1,
        model="synthetic",
        created_at=NOW,
        kept=[kept],
    )
    reader.files.put_json(uncounted_key("p", document, 1), found.model_dump_json())


def asks(*names: str) -> ReadCalculation:
    lacks = [CalculationLack(name=name, why="which_rows", asks=f"Which {name}?") for name in names]
    return ReadCalculation(why="open", lacks=lacks, carried=[1])


class Asked:
    """What each reading was given beside its rules. Of its rows it was told nothing, a definition
    asks what `first` names, which carts are on trial; told them it is what `then` says, by its
    word. `picks`: by the name of a question, the words that answer it where what is shown says
    them; `again`: that of the one asked since which asks the same. `put`: what the model was asked
    of the questions, of those `before` and of those the documents may answer."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, reader: Any = None, **then: Any):
        self.then, self.given = then, list[dict[str, Any]]()
        self.first, self.put = ["trial"], list[dict[str, Any]]()
        self.picks: Any = {"trial": TRIAL}
        self.again = dict[str, str]()
        monkeypatch.setattr(module.dc, "read", self.read)
        if reader is not None:
            reader.client = lambda: self

    def read(self, _client, _model, _snapshot, d, _others, _shown, rules, **more: Any) -> Any:
        says = [r.says for r in rules]
        self.given.append({"word": d.word, "rules": says, **more})
        rows = more["kept"].rows if "kept" in more else ()
        then = self.then.get(d.word, "held") if rows else "asks"
        if isinstance(then, list):  # by turns, the last again
            then = then.pop(0) if len(then) > 1 else then[0]
        if callable(then):
            return then(d, says.index(rows[0][0]) + 1)
        if then == "held":
            return of_table(d, MOVES, carried=[says.index(rows[0][0]) + 1])
        if then == "aside":  # the number counts nothing such a row could be
            return of_table(d, MOVES, carried=[])
        if isinstance(then, ReadCalculation):
            return then
        return asks(*(self.first if not rows else ["climb"]))

    def converse(self, **request: Any) -> dict[str, Any]:
        asked = json.loads(request["messages"][0]["content"][0]["text"])
        tool = request["toolConfig"]["toolChoice"]["tool"]["name"]
        self.put.append(asked)
        if isinstance(self.picks, Exception):
            raise self.picks
        if tool == "record_asked_before":
            answered = {"questions": [self._became(q, asked) for q in asked["before"]]}
        elif tool == "record_answers":
            said = json.loads(request["system"][2]["text"])["documents"]
            each = [(s["n"], [s["says"]]) for d in said for s in d["statements"]]
            answered = {"answers": [self._picked(q, each) for q in asked["questions"]]}
        else:
            answered = {"same": []}
        call = {"toolUse": {"name": tool, "input": answered}}
        content = [call] if self.picks is not None else [{"text": "Nothing."}]
        return {"output": {"message": {"content": content}}}

    def _became(self, q: dict[str, Any], asked: dict[str, Any]) -> dict[str, Any]:
        now = [x["n"] for x in asked["now"] if x["about"] == self.again.get(q["about"])]
        by = self._picked(q, [(r["n"], [r["says"], r["rows"]]) for r in asked["rules"]])
        return by | ({"same_as": now[0]} if now else {})

    def _picked(self, q: dict[str, Any], each: list[tuple[int, list[str]]]) -> dict[str, Any]:
        quote = (self.picks or {}).get(q["about"], "")
        by = [n for n, words in each if quote and any(quote in w for w in words)]
        return {"question": q["n"], "by": [{"n": n, "quote": quote} for n in by][:1]}

    def told(self) -> list[tuple[str, list[tuple[str, str]]]]:
        kept = [(g["word"], g.get("kept")) for g in self.given]
        return [(word, [*k.rows] if k is not None else []) for word, k in kept]


def calculated(reader: CalculationReader, *stated: DocumentDefinition) -> dict[str, Any]:
    of = [d.model_copy(update={"candidate_id": f"c{n}"}) for n, d in enumerate(stated)]
    mine = [d for d in of if d.document_id == "guide"]
    return {d.word: d.calculation for d in reader(KNOWN, mine, registered(of))}


@pytest.mark.parametrize("language", list(SAID))
def test_a_definition_that_waits_for_a_rule_s_rows_is_read_once_more_with_them(
    reader, monkeypatch, language: str
):
    word, trial, off = SAID[language]
    asked = Asked(monkeypatch, reader)
    ruled(reader, "guide", {trial: word, off: word})
    # The rule not read by itself yet: what it leaves open is asked of its owner.
    before = calculated(reader, definition(word))[word]
    assert (before.why, before.held, asked.told()) == ("open", None, [(word, [])])
    assert before.rows_told is None
    read_to(reader, "guide")
    asked.given.clear()
    asked.put.clear()
    found = calculated(reader, definition(word))[word]
    assert asked.told() == [(word, [(trial, TRIAL)])] and asked.given[0]["rules"] == [trial, off]
    assert found.held is not None and [r.says for r in found.in_it] == [trial]
    # Whoever reviews it is told by which rows, and what bears the rule out that it was told them.
    assert found.grounds == [f"{trial}: {TRIAL}"]
    assert found.rows_told == [RuleLeft(says=trial)]
    # What it had asked is held against the rule and those rows alone, and they answer it.
    [put] = asked.put
    assert put.pop("definition").startswith(definition(word).meaning) and put == {
        "word": word,
        "document": "Guide.pdf",
        "rules": [{"n": 1, "says": trial, "rows": TRIAL}],
        "before": [{"n": 1, "about": "trial", "asks": "Which trial?"}],
        "now": [],
    }
    assert found.still_asks == []
    # Read once: with the next registration no model is asked, and it is what it was.
    asked.given.clear()
    asked.put.clear()
    assert calculated(reader, definition(word))[word] == found and asked.given == asked.put == []


def test_it_asks_what_is_left_and_is_held_by_the_rule_only_where_it_carries_it_out(
    reader, monkeypatch
):
    _, trial, off = SAID["en"]
    asked = Asked(monkeypatch, reader, Reach="asks", Pace="aside", Load="held")
    words = {trial: "Reach", off: "Pace", "A cart is one cart.": "Load"}
    ruled(reader, "guide", words, every=True)
    read_to(reader, "guide")
    found = calculated(reader, *map(definition, words.values()))
    assert [lack.name for lack in found["Reach"].lacks] == ["climb"] and not found["Reach"].grounds
    assert found["Pace"].held is not None and found["Pace"].grounds == found["Pace"].in_it == []
    assert found["Load"].grounds == [f"{trial}: {TRIAL}"]
    # Both were told the rows, the one that says they are none of its own too.
    assert found["Pace"].rows_told == found["Load"].rows_told == [RuleLeft(says=trial)]
    assert found["Reach"].rows_told is None and not found["Load"].still_asks
    assert sorted(asked.told()) == sorted(
        [(word, rows) for word in ("Reach", "Pace", "Load") for rows in ([], [(trial, TRIAL)])]
    )


@pytest.mark.parametrize(
    "then",
    [
        ReadCalculation(why="form", carried=[1]),
        ReadCalculation(
            why="open", lacks=[CalculationLack(name="climb", why="operation")], carried=[1]
        ),
    ],
)
def test_one_that_comes_to_nothing_with_them_and_asks_nothing_asks_what_it_did(
    reader, monkeypatch, then: ReadCalculation
):
    word, trial, _ = SAID["en"]
    asked = Asked(monkeypatch, **{word: then})
    ruled(reader, "guide", {trial: word})
    read_to(reader, "guide")
    for _ in range(2):  # and as it is read back with the next registration
        found = calculated(reader, definition(word))[word]
        assert [lack.name for lack in found.lacks] == ["trial"] and found.held is None
    assert asked.told() == [(word, []), (word, [(trial, TRIAL)])]


# What a figure asks of two kinds of moves, one of which the rule with its rows says.
OFF = {"en": "moves called off", "ko": "취소한 이동", "ja": "取り消した移動"}


@pytest.mark.parametrize("then", ["held", "asks", "nothing"])
@pytest.mark.parametrize("language", list(SAID))
def test_what_neither_the_rule_nor_its_rows_answer_is_asked_on(
    reader, monkeypatch, language: str, then: str
):
    """That a later reading asks it no more is no answer to it (2026-12-30 review)."""
    (word, trial, _), off = SAID[language], OFF[language]
    comes = {"nothing": ReadCalculation(why="open", carried=[1])}.get(then, then)
    asked = Asked(monkeypatch, reader, **{word: comes})
    asked.first = ["trial", off]
    ruled(reader, "guide", {trial: word})
    read_to(reader, "guide")
    for turn in range(2):  # and as it is read back with the next registration
        found = calculated(reader, definition(word))[word]
        names = {"held": [], "asks": ["climb", off], "nothing": ["trial", off]}[then]
        assert [lack.name for lack in found.lacks] == names and (found.held is None) == (
            then != "held"
        )
        assert found.still_asks == (asks(off).lacks if then == "held" else [])
        assert not turn or asked.put == asked.given == []
        asked.put.clear()
        asked.given.clear()


@pytest.mark.parametrize("picks", [TimeoutError("throttled"), None, {}])
def test_all_it_asked_is_asked_on_where_nobody_says_what_is_answered(
    reader, monkeypatch, picks: Any
):
    word, trial, _ = SAID["en"]
    asked = Asked(monkeypatch, reader)
    asked.first, asked.picks = ["trial", "moves called off"], picks
    ruled(reader, "guide", {trial: word})
    read_to(reader, "guide")
    found = calculated(reader, definition(word))[word]
    assert found.held is not None and found.still_asks == asks(*asked.first).lacks
    # What was not said is asked again with the next registration; that nothing does is kept.
    asked.picks = {"trial": TRIAL}
    asked.given.clear()
    found = calculated(reader, definition(word))[word]
    left = asked.first if picks == {} else asked.first[1:]
    assert found.still_asks == asks(*left).lacks and asked.given == []


@pytest.mark.parametrize("then", ["held", "asks", "silent", "failed"])
def test_what_no_calculation_can_hold_as_it_was_written_is_no_question(
    reader, monkeypatch, then: str
):
    """It is nobody's to answer, whether or not the model says what became of the others, and says
    nothing against looking for what answers those."""
    word, trial, _ = SAID["en"]
    says = "A climb is the metres a cart goes up."
    asked = Asked(monkeypatch, reader, **{word: ["asks" if then == "asks" else "held", "held"]})
    none = {"silent": None, "failed": TimeoutError("throttled")}
    asked.picks = none.get(then, {"trial": TRIAL, "climb": says})
    wrote = CalculationLack(
        name="moves.note_no IN (SELECT m2.note_no FROM moves AS m2)", why="operation"
    )
    asks_too = CalculationLack(name="the move before", why="operation", asks="Which is it?")
    read = asked.read

    def at_first(*of: Any, **more: Any) -> ReadCalculation:
        found = read(*of, **more)
        if "kept" in more:
            return found
        return found.model_copy(update={"lacks": [wrote, *found.lacks, asks_too]})

    monkeypatch.setattr(module.dc, "read", at_first)
    ruled(reader, "guide", {trial: word, says: "Another"})
    read_to(reader, "guide")
    found = calculated(reader, definition(word))[word]
    put = next(x for x in asked.put if "before" in x)
    assert [q["about"] for q in put["before"]] == ["trial", "the move before"]
    left = [*asks("trial").lacks, asks_too] if then in none else [asks_too]
    assert found.held is not None and found.still_asks == left
    assert found.grounds == [f"{trial}: {TRIAL}"] + ([f"climb: {says}"] if then == "asks" else [])


def test_what_it_asks_then_in_other_words_is_asked_once(reader, monkeypatch):
    """Whoever is asked both would be asked one thing twice; what it leaves of it is asked on."""
    word, trial, _ = SAID["en"]
    now = asks("moves that never left", "climb").lacks
    then = ReadCalculation(why="open", lacks=now, carried=[1])
    asked = Asked(monkeypatch, reader, **{word: then})
    asked.first = ["trial", "moves called off", "yards"]
    asked.again = {"moves called off": "moves that never left", "yards": "roads"}
    ruled(reader, "guide", {trial: word})
    read_to(reader, "guide")
    for _ in range(2):  # and as it is read back with the next registration
        found = calculated(reader, definition(word))[word]
        assert [lack.name for lack in found.lacks] == ["moves that never left", "climb", "yards"]
    put = next(x for x in asked.put if "now" in x)
    assert [(q["n"], q["about"]) for q in put["now"]] == [
        (1, "moves that never left"),
        (2, "climb"),
    ]
    assert [q["about"] for q in put["before"]] == asked.first


def test_what_it_asks_then_under_the_same_name_is_asked_once(reader, monkeypatch):
    word, trial, _ = SAID["en"]
    asked = Asked(monkeypatch, reader, **{word: asks("Moves  called OFF")})
    asked.first = ["trial", "moves called off", "yards"]
    ruled(reader, "guide", {trial: word})
    read_to(reader, "guide")
    found = calculated(reader, definition(word))[word]
    assert [lack.name for lack in found.lacks] == ["Moves  called OFF", "yards"]


def test_what_is_asked_on_is_looked_for_in_what_else_the_documents_say(reader, monkeypatch):
    """As of any that is open: read again with what answers it, and the rows, it asks no more."""
    word, trial, _ = SAID["en"]
    says = "What was called off is counted as any other."
    asked = Asked(monkeypatch, reader)
    asked.first = ["trial", "moves called off", "yards"]
    asked.picks = {"trial": TRIAL, "moves called off": says}
    ruled(reader, "guide", {trial: word, says: "Another"})
    read_to(reader, "guide")
    found = calculated(reader, definition(word))[word]
    assert found.held is not None and found.still_asks == asks("yards").lacks
    assert [(g["rules"], g.get("answers")) for g in asked.given[1:]] == [
        ([trial], None),
        ([trial, says], {says: "moves called off: Which moves called off?"}),
    ]
    assert asked.told()[-1] == (word, [(trial, TRIAL)])
    assert found.grounds == [f"{trial}: {TRIAL}", f"moves called off: {says}"]
    assert found.rows_told == [RuleLeft(says=trial)]
    # As it is read back, nothing is asked.
    asked.given.clear()
    asked.put.clear()
    assert calculated(reader, definition(word))[word] == found and asked.given == asked.put == []


@pytest.mark.parametrize("last", [asks("yards"), ReadCalculation(why="form", carried=[1])])
def test_held_to_nothing_with_that_it_is_what_it_was(reader, monkeypatch, last: ReadCalculation):
    word, trial, _ = SAID["en"]
    says = "What was called off is counted as any other."
    asked = Asked(monkeypatch, reader, **{word: ["held", last]})
    asked.first, asked.picks = ["trial", "off"], {"trial": TRIAL, "off": says}
    ruled(reader, "guide", {trial: word, says: "Another"})
    read_to(reader, "guide")
    found = calculated(reader, definition(word))[word]
    assert len(asked.given) == 3 and found.held is not None
    assert found.still_asks == asks("off").lacks and found.grounds == [f"{trial}: {TRIAL}"]


def test_what_it_asks_on_is_answered_by_a_document_that_comes_later(reader, monkeypatch):
    """It stands as it was read before, and is read with that beside the rows it was told."""
    word, trial, _ = SAID["en"]
    says = "What was called off is counted as any other."
    asked = Asked(monkeypatch, reader)
    asked.first, asked.picks = ["trial", "off"], {"trial": TRIAL, "off": says}
    ruled(reader, "guide", {trial: word})
    read_to(reader, "guide")
    assert calculated(reader, definition(word))[word].still_asks == asks("off").lacks
    reader.documents.put_new(published("memo"))
    ruled(reader, "memo", {says: "Another"})
    asked.given.clear()
    found = calculated(reader, definition(word))[word]
    assert found.held is not None and found.still_asks == []
    assert asked.told() == [(word, [(trial, TRIAL)])]
    assert found.grounds == [f"{trial}: {TRIAL}", f"off: {says} (Guide.pdf)"]
    assert found.rows_told == [RuleLeft(says=trial)]


def test_what_was_to_answer_it_in_vain_does_not_undo_what_it_is_held_to(reader, monkeypatch):
    """Another document defines the word it asks of, and works it out two ways."""
    word, trial, _ = SAID["en"]
    asked = Asked(monkeypatch, reader, **{word: ["held", ReadCalculation(why="form", carried=[1])]})
    asked.first = ["trial", "Dead leg"]
    asked.picks = {"trial": TRIAL, "Dead leg": "Dead leg is worked out"}
    reader.documents.put_new(published("memo"))
    ruled(reader, "guide", {trial: word})
    ruled(reader, "memo", {"A cart is one cart.": "Dead leg"})
    read_to(reader, "guide")
    leg = definition("Dead leg", "memo").model_copy(update={"example_apart": TWO_FIGURES})
    found = calculated(reader, definition(word), leg)[word]
    assert len(asked.given) == 3 and found.held is not None
    assert found.still_asks == asks("Dead leg").lacks


def test_what_is_held_by_the_rows_and_taken_for_another_thing_asks_on(reader, monkeypatch):
    """A far move is one of a pace of 5 or more, and a pace is the average of many moves."""
    word, trial, _ = SAID["en"]
    made = {"words": "-", "table": MOVES, "whole": True}
    far = {"table": MOVES, "column": "distance", "op": ">=", "value": "5"}
    number = {"aggregation": "avg", "table": MOVES, "column": "distance", "label": "Pace"}
    pace = {"id": "doc:pace", "term": "Pace", "kind": "measures", "measures": [number], **made}
    reach = {"id": "doc:reach", "term": word, "kind": "condition", "condition": far, **made}
    asked = Asked(monkeypatch, reader)
    asked.then[word] = lambda d, rule: ReadCalculation(held=reach, carried=[rule])
    asked.first = ["trial", "off"]
    read = asked.read

    def by_word(*of: Any, **more: Any) -> ReadCalculation:
        return ReadCalculation(held=pace) if of[3].word == "Pace" else read(*of, **more)

    monkeypatch.setattr(module.dc, "read", by_word)
    ruled(reader, "guide", {trial: word})
    read_to(reader, "guide")
    far_one = definition(word, meaning="Reach is a move of a Pace of 5 or more.")
    found = calculated(reader, far_one, definition("Pace"))
    assert found["Pace"].held is not None and found[word].why == "open"
    assert [(lack.name, lack.why) for lack in found[word].lacks] == [
        ("Pace", "operation"),
        ("off", "which_rows"),
    ]


def test_what_it_asks_then_is_answered_though_what_it_asks_on_is_not(reader, monkeypatch):
    """It is held by that answer, and asks the other beside it, as one held at once does."""
    word, trial, _ = SAID["en"]
    says = "A climb is the metres a cart goes up."
    asked = Asked(monkeypatch, reader, **{word: ["asks", "held"]})
    asked.first, asked.picks = ["trial", "moves called off"], {"trial": TRIAL, "climb": says}
    ruled(reader, "guide", {trial: word, says: "Another"})
    read_to(reader, "guide")
    found = calculated(reader, definition(word))[word]
    assert found.held is not None and found.still_asks == asks("moves called off").lacks
    assert found.grounds == [f"{trial}: {TRIAL}", f"climb: {says}"]


@pytest.mark.parametrize("asks_of", ["lacks", "still_asks"])
def test_a_document_that_says_the_word_asked_of_starts_its_reading_again(asks_of: str):
    """Held or not: that one may say what is asked."""
    word, *_ = SAID["en"]
    d = definition(word)
    left = asks("off").lacks[0].model_copy(update={"asks": "Does a Dead leg count?"})
    held = of_table(d, MOVES) if asks_of == "still_asks" else ReadCalculation(why="open")
    read = {"calculation": held.model_copy(update={asks_of: [left]}), "candidate_id": "c1"}
    says = definition("Dead leg", "memo", "A move of an empty cart.")
    says = says.model_copy(update={"kind": "definition", "candidate_id": "c2"})
    for given, starts in ((d.model_copy(update=read), ["guide"]), (definition(word), [])):
        given = given.model_copy(update={"candidate_id": "c1"})
        records = registered([given, says])
        assert counted_with(records, published("memo"), KNOWN, unplaced) == starts


def noted(d: DocumentDefinition, rule: int) -> ReadCalculation:
    """The metres of the moves with a note, by a rule."""
    read = of_table(d, MOVES, carried=[rule])
    assert read.held is not None
    [figure] = read.held["measures"]
    kept = [{"table": MOVES, "column": "note_no", "op": "is not null", "value": ""}]
    return read.model_copy(
        update={"held": {**read.held, "measures": [{**figure, "filters": kept}]}}
    )


@pytest.mark.parametrize("by_words", [0, 1, 2])
@pytest.mark.parametrize("language", list(SAID))
def test_a_rule_is_borne_out_by_what_is_held_without_its_rows_alone(
    reader, monkeypatch, language: str, by_words: int
):
    """The whole of it, twice over: the figures read, the rule by itself, and those left open once
    more with its rows. `by_words`: how many of them the words alone were read to."""
    _, trial, _ = SAID[language]
    words = ["Reach", "Pace", "Load", "Wait"]
    asked = Asked(monkeypatch, reader, **dict.fromkeys(words, noted))
    read = asked.read

    def by_turn(*of: Any, **more: Any) -> ReadCalculation:
        found, d = read(*of, **more), of[3]
        return noted(d, 1) if d.word in words[:by_words] else found

    monkeypatch.setattr(module.dc, "read", by_turn)
    others = {f"A cart is one cart, as {w} has it.": w for w in words[1:]}
    ruled(reader, "guide", {trial: words[0], **others}, every=True)
    book = load_analysis(reader.files, "p", "guide", 1)
    # The words are stated first, then each rule: the one of these rows, and three that say nothing
    # of the kind.
    rules = [{"n": 5, "kind": "uncounted", "quote": trial, "condition": TRIAL}]
    rules += [{"n": n, "kind": "other"} for n in (6, 7, 8)]
    source = Asks({MOVES: [(1, None, 5.0), (2, "a", 7.0), (3, "b", 9.0)]}, KNOWN)

    class Client:
        def converse(self, **_: Any) -> dict[str, Any]:
            use = {"toolUse": {"name": TOOL, "input": {"rules": rules}}}
            return {"output": {"message": {"content": [use]}}, "usage": {"inputTokens": 1}}

    stated = [
        definition(w).model_copy(update={"candidate_id": f"c{n}"}) for n, w in enumerate(words)
    ]
    for turn in range(3):
        stated = reader(KNOWN, stated, registered(stated))
        judged = read_uncounted(
            reader.files,
            book,
            lambda of=stated: of,
            lambda: KNOWN,
            Client,
            "synthetic",
            lambda _source, sql, cap: source(cap)(sql),
        )
        assert judged is not None
        [kept] = judged.kept
        held = [d.word for d in stated if d.calculation and d.calculation.held]
        assert held == (words if turn else words[:by_words])
        assert sorted(kept.by) == sorted(words[:by_words]) and kept.told
        assert kept.upheld == (by_words == 2)
        told = [one.word for one in read_with(stated, "guide", trial) if one.told]
        assert told == (words[by_words:] if turn else [])


def test_of_a_word_said_in_several_statements_the_first_asks_on(reader, monkeypatch):
    word, trial, _ = SAID["en"]
    asked = Asked(monkeypatch, reader)
    asked.first = ["trial", "moves called off"]
    ruled(reader, "guide", {trial: word})
    read_to(reader, "guide")
    twice = [
        definition(word, meaning=f"{word}: {says}").model_copy(
            update={"citations": [f"document:guide#analysis-1/segment-{n}"], "candidate_id": says}
        )
        for n, says in enumerate(("the metres moved.", "added up over the moves."))
    ]
    first, second = (d.calculation for d in reader(KNOWN, twice, registered(twice)))
    assert first.still_asks == asks("moves called off").lacks and second.still_asks == []
    assert first.model_copy(update={"still_asks": []}) == second and second.held is not None


@pytest.mark.parametrize(
    "data", [None, RowsOut(rows=6), RowsOut(rows=6, out=6), RowsOut(rows=6, out=2, counted=1)]
)
def test_rows_that_are_not_to_be_told_change_nothing(reader, monkeypatch, data: RowsOut | None):
    word, trial, _ = SAID["en"]
    asked = Asked(monkeypatch)
    ruled(reader, "guide", {trial: word})
    read_to(reader, "guide", data)
    assert calculated(reader, definition(word))[word].why == "open"
    assert asked.told() == [(word, [])]


def test_nothing_changes_for_one_that_is_held_or_that_no_such_rule_is_of(reader, monkeypatch):
    word, trial, off = SAID["en"]
    asked = Asked(monkeypatch)
    ruled(reader, "guide", {trial: word, off: "Pace"})
    given: list[str] = []

    def read(_client, _model, _snapshot, d, _others, _shown, rules, **more: Any) -> Any:
        assert "kept" not in more
        given.append(d.word)
        return of_table(d, MOVES, carried=[1]) if d.word == word else asks("trial")

    monkeypatch.setattr(module.dc, "read", read)
    before = calculated(reader, definition(word), definition("Pace"))
    read_to(reader, "guide")
    found = calculated(reader, definition(word), definition("Pace"))
    assert sorted(given) == ["Pace", word] and asked.given == []
    assert found[word].held is not None and found[word].grounds == []
    assert found["Pace"].why == "open" and found["Pace"] == before["Pace"]
    # But that it was told none of the rows, once those of its rule are known.
    assert found[word].rows_told == [] and before[word].rows_told is None
    assert found[word].model_copy(update={"rows_told": None}) == before[word]


def test_the_rows_of_another_document_s_rule_are_told_with_it_and_it_is_that_one_s(
    reader, monkeypatch
):
    word, trial, off = SAID["en"]
    asked = Asked(monkeypatch)
    reader.documents.put_new(published("memo"))
    says = "Reach is by the note."
    ruled(reader, "guide", {off: word})
    ruled(reader, "memo", {trial: word}, says)
    read_to(reader, "memo")
    memo = definition(word, "memo", says)
    found = calculated(reader, definition(word), memo)[word]
    assert asked.told() == [(word, []), (word, [(trial, TRIAL)])]
    assert asked.given[-1]["rules"] == [off, trial]
    # It is computed for who may read the memo, as with any rule of another's it carries out.
    assert found.held is not None and found.taken_from == ["memo"]
    assert (
        [(r.says, r.of) for r in found.in_it]
        == [(trial, ["memo"])]
        == [(r.says, r.of) for r in found.rows_told]
    )
