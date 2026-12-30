"""A definition left open by a rule of rows in no figure is read once more with which rows those
are, where the rule was read to them by itself (application/documents/calculation_readings.py,
statement_uncounted.py): what each is told, that it is kept with it and bears nothing of the rule
out, and that nothing changes for one that no such rule is of."""

import sys
from pathlib import Path
from typing import Any

import pytest

from application.documents.calculation_readings import CalculationReader
from application.documents.document_store import load_analysis
from application.documents.statement_uncounted import read_uncounted, uncounted_key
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
from test_calculation_readings import NOW, definition, module, published, reader, registered, ruled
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
    asks which carts are on trial; told them it is what `then` says, by its word."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, **then: Any):
        self.then, self.given = then, list[dict[str, Any]]()
        monkeypatch.setattr(module.dc, "read", self.read)

    def read(self, _client, _model, _snapshot, d, _others, _shown, rules, **more: Any) -> Any:
        says = [r.says for r in rules]
        self.given.append({"word": d.word, "rules": says, **more})
        rows = more["kept"].rows if "kept" in more else ()
        then = self.then.get(d.word, "held") if rows else "asks"
        if callable(then):
            return then(d, says.index(rows[0][0]) + 1)
        if then == "held":
            return of_table(d, MOVES, carried=[says.index(rows[0][0]) + 1])
        if then == "aside":  # the number counts nothing such a row could be
            return of_table(d, MOVES, carried=[])
        if isinstance(then, ReadCalculation):
            return then
        return asks(*(["trial"] if not rows else ["climb"]))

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
    asked = Asked(monkeypatch)
    ruled(reader, "guide", {trial: word, off: word})
    # The rule not read by itself yet: what it leaves open is asked of its owner.
    before = calculated(reader, definition(word))[word]
    assert (before.why, before.held, asked.told()) == ("open", None, [(word, [])])
    assert before.rows_told is None
    read_to(reader, "guide")
    asked.given.clear()
    found = calculated(reader, definition(word))[word]
    assert asked.told() == [(word, [(trial, TRIAL)])] and asked.given[0]["rules"] == [trial, off]
    assert found.held is not None and [r.says for r in found.in_it] == [trial]
    # Whoever reviews it is told by which rows, and what bears the rule out that it was told them.
    assert found.grounds == [f"{trial}: {TRIAL}"]
    assert found.rows_told == [RuleLeft(says=trial)]
    # Read once: with the next registration no model is asked, and it is what it was.
    asked.given.clear()
    assert calculated(reader, definition(word))[word] == found and asked.given == []


def test_it_asks_what_is_left_and_is_held_by_the_rule_only_where_it_carries_it_out(
    reader, monkeypatch
):
    _, trial, off = SAID["en"]
    asked = Asked(monkeypatch, Reach="asks", Pace="aside", Load="held")
    words = {trial: "Reach", off: "Pace", "A cart is one cart.": "Load"}
    ruled(reader, "guide", words, every=True)
    read_to(reader, "guide")
    found = calculated(reader, *map(definition, words.values()))
    assert [lack.name for lack in found["Reach"].lacks] == ["climb"] and not found["Reach"].grounds
    assert found["Pace"].held is not None and found["Pace"].grounds == found["Pace"].in_it == []
    assert found["Load"].grounds == [f"{trial}: {TRIAL}"]
    # Both were told the rows, the one that says they are none of its own too.
    assert found["Pace"].rows_told == found["Load"].rows_told == [RuleLeft(says=trial)]
    assert found["Reach"].rows_told is None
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
    asked = Asked(monkeypatch, **dict.fromkeys(words, noted))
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
