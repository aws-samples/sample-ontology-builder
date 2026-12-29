"""What a document's calculations leave open, looked for in what else its project's documents say
(application/documents/open_questions.py, core/documents/open_answers.py), and read once more
with what answers it (application/documents/calculation_readings.py)."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace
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
from application.documents.statement_bearings import bearings_key
from core.knowledge.document_definitions import (
    CalculationLack,
    DocumentDefinition,
    ReadCalculation,
    RuleLeft,
)

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_calculation_readings import published, registered, ruled, said
from test_query_semantics import column, snapshot, table

KNOWN = snapshot(
    [
        table(
            "dw.belts",
            [
                column("gone", "double", "measure"),
                column("first", "double", "measure"),
                column("kd_cd", "string", "code"),
            ],
        )
    ]
)
# A class of belts said by its limits alone, what a reading asks of it, and the sentence that
# says it of the whole table of classes, which no rule of the class is.
WORDS = {
    "en": ("Worn belt", "From 40 to 60 percent.", "Of which share?",
           "What the table gives is the share of its first thickness that is gone."),
    "ko": ("마모 벨트", "40에서 60퍼센트까지.", "어느 비율입니까?",
           "표에 적은 것은 처음 두께에서 없어진 몫의 비율이다."),
    "ja": ("摩耗ベルト", "40から60パーセントまで。", "どの割合ですか。",
           "表に書くのは、最初の厚さのうち無くなった分の割合である。"),
}  # fmt: skip
WORD, SAYS, ASKS, TOLD = WORDS["en"]
SHARE = {
    "op": "/",
    "left": {"column": {"table": "dw.belts", "column": "gone"}},
    "right": {"column": {"table": "dw.belts", "column": "first"}},
}


def worn(word: str = WORD, says: str = SAYS, **more: Any) -> DocumentDefinition:
    return said(
        word, says, candidate_id=f"f-{word}", **{"kind": "metric", "quotes": [says], **more}
    )


def held(d: DocumentDefinition, **structure: Any) -> ReadCalculation:
    of = {"id": module.dc.document_id(d.document_id, d.word), "term": d.word, "words": "-"}
    what = structure or {"kind": "figure", "figure": SHARE}
    return ReadCalculation(held={**of, "table": "dw.belts", "whole": True, **what})


def asking(*asks: str, why: str = "other") -> ReadCalculation:
    return ReadCalculation(
        why="open", lacks=[CalculationLack(name="share", why=why, asks=a) for a in asks or (ASKS,)]
    )


def unruled(asked: ReadCalculation) -> ReadCalculation:
    """What is kept of it where the one sentence it was read from has no rule."""
    return asked.model_copy(update={"unruled": True})


def with_rules(asked: ReadCalculation, *says: str) -> ReadCalculation:
    """What is kept of it with the rules of its word, which its sentence is told with."""
    return asked.model_copy(update={"in_it": [RuleLeft(says=x) for x in says]})


class Model:
    """What a reading comes to, by turns, and what is picked of the statements shown: by the
    question's number, the statements by a part of what they say."""

    def __init__(self, monkeypatch, *reads: ReadCalculation, picks: Any = (), **more: Any):
        self.given: list[dict[str, Any]] = []
        self.asked: list[dict[str, Any]] = []
        self.texts: list[str] = []
        self.picks, self.more, self.reads = picks, more, [*reads]
        monkeypatch.setattr(module.dc, "read", self.read)

    def read(self, _client, _model, _snapshot, d, others, _shown, rules, **more):
        self.given.append(
            {"word": d.word, "others": [o.word for o in others], "rules": [*rules], **more}
        )
        return self.reads[min(len(self.given), len(self.reads)) - 1]

    def converse(self, **request: Any) -> dict[str, Any]:
        self.texts.append(request["system"][2]["text"])
        said = json.loads(self.texts[-1])
        asked = json.loads(request["messages"][0]["content"][0]["text"])
        self.asked.append(asked | said)
        if isinstance(self.picks, Exception):
            raise self.picks
        every = [s for d in said["documents"] for s in d["statements"]]
        answers = [
            {
                "question": n,
                "by": [
                    {"n": next(s["n"] for s in every if at in s["says"]), "quote": at}
                    for at in picked
                ],
            }
            | self.more
            for n, picked in enumerate(self.picks, 1)
        ]
        call = {
            "toolUse": {"toolUseId": "t", "name": "record_answers", "input": {"answers": answers}}
        }
        return {"output": {"message": {"role": "assistant", "content": [call]}}}


@pytest.fixture
def reader() -> CalculationReader:
    documents = InMemoryDocumentRepository()
    for document in ("guide", "manual"):
        documents.put_new(published(document))
    found = CalculationReader(InMemoryDocumentFiles(), documents, "synthetic", object)
    ruled(found, "manual", {})
    return found


def of(
    reader: CalculationReader, model: Model, d: DocumentDefinition, *more: Any, before: Any = ()
) -> Any:
    """What it comes to, read with `more` of its document; `before`: of others, registered."""
    reader.client = lambda: model
    return reader(KNOWN, [d, *more], registered([d, *more, *before]))[0].calculation


@pytest.mark.parametrize("lang", WORDS)
def test_what_its_document_says_elsewhere_answers_what_a_definition_leaves_open(
    reader, monkeypatch, lang
):
    word, says, asks, told = WORDS[lang]
    d = worn(word, says)
    ruled(reader, "guide", {told: "Another"})
    model = Model(monkeypatch, asking(asks), held(d), picks=[[told]])
    found = of(reader, model, d)
    assert found.held is not None and found.grounds == [f"share: {told}"]
    first, again = model.given
    assert first["rules"] == [] and "answers" not in first
    assert [r.says for r in again["rules"]] == [told]
    assert again["answers"] == {told: f"share: {asks}"}
    [asked] = model.asked
    assert asked["questions"] == [{"n": 1, "about": "share", "asks": asks}]
    assert asked["definition"] == says and asked["given"] == []
    assert found.rules_of == {"guide": 1} and found.taken_from == []
    # The next registration asks no model.
    assert of(reader, model, d) == found and len(model.given) == 2 and len(model.asked) == 1


@pytest.mark.parametrize("carried", [None, [], [1]])
def test_another_document_s_words_are_kept_as_what_it_is_taken_from(reader, monkeypatch, carried):
    """Who may not read that document is not given it (test_calculation_columns), whether or not
    the reading says it is computed by those words: without them it asked."""
    ruled(reader, "guide", {})
    ruled(reader, "manual", {TOLD: "Another"})
    d = worn()
    again = held(d).model_copy(update={"carried": carried})
    model = Model(monkeypatch, asking(), again, picks=[[TOLD]])
    found = of(reader, model, d)
    assert found.held is not None and found.grounds == [f"share: {TOLD} (Guide.pdf)"]
    assert found.taken_from == ["manual"] and found.rules_of == {"guide": 1, "manual": 1}
    assert found.rules_in["manual"] == "a" * 64
    assert model.given[1]["rules"][0].of == "Guide.pdf"


def test_the_definitions_of_all_documents_are_asked_of_one_text(reader, monkeypatch):
    """What the first of them wrote to the cache the rest read."""
    ruled(reader, "guide", {"Belts are looked at in May.": "Another"})
    ruled(reader, "manual", {"Belts are looked at in June.": "Another"})
    texts: list[str] = []
    for d in (worn(), worn("Thin belt"), worn("Old belt", document_id="manual")):
        model = Model(monkeypatch, asking(), picks=[[]])
        assert of(reader, model, d) == unruled(asking())
        texts += model.texts
    assert len(texts) == 3 and len({*texts}) == 1


@pytest.mark.parametrize("why", ["nothing", "one of two", "apart", "its own words", "not said"])
def test_a_question_nothing_settles_stays_its_owner_s(reader, monkeypatch, why):
    """With one thing left open there is no number, and what is asked is what was asked."""
    ruled(reader, "guide", {TOLD: "Another", "Belts are looked at in May.": "Another"})
    d = worn()
    asks = asking(ASKS, "Of which year?") if why == "one of two" else asking()
    picks = {"nothing": [[]], "one of two": [[TOLD], []], "not said": [["the share of its width"]]}
    model = Model(monkeypatch, asks, held(d), picks=picks.get(why, [[TOLD]]))
    if why == "apart":
        model.more = {"agree": False}
    if why == "its own words":  # what it was read with, which left it open
        d = worn(says=f"{SAYS} {TOLD}")
    if why == "not said":
        model.converse = _picks(model, 1, "the share of its width")
    assert of(reader, model, d) == unruled(asks)
    assert len(model.given) == 1
    # Nor is it asked again of the same words.
    assert of(reader, model, d) == unruled(asks) and len(model.given) == len(model.asked) == 1


def _picks(model: Model, n: int, quote: str) -> Any:
    answer = {"question": 1, "by": [{"n": n, "quote": quote}]}
    call = {"toolUse": {"toolUseId": "t", "name": "x", "input": {"answers": [answer]}}}

    def converse(**request: Any) -> dict[str, Any]:
        model.asked.append(request)
        return {"output": {"message": {"role": "assistant", "content": [call]}}}

    return converse


def test_what_another_document_defines_the_word_as_is_no_answer(reader, monkeypatch):
    ruled(reader, "guide", {"Belts are told in June.": "Another"})
    ruled(reader, "manual", {"Belts are looked at in May.": WORD.upper()}, TOLD)
    model = Model(monkeypatch, asking(), held(worn()), picks=[[TOLD]])
    assert of(reader, model, worn()) == unruled(asking()) and len(model.given) == 1
    [asked] = model.asked
    [own, other] = asked["documents"]
    assert asked["document"] == own["document"]
    assert [s["n"] for s in other["statements"] if s["says"] == TOLD] == asked["given"]


def test_nothing_is_looked_for_before_what_its_rules_bear_on_is_read(reader, monkeypatch):
    """It is read with none of them until then: what it leaves open one of them may say."""
    ruled(reader, "guide", {TOLD: "Another"})
    bearings = reader.files.items.pop(bearings_key("p", "guide", 1))
    model = Model(monkeypatch, asking(), held(worn()), picks=[[TOLD]])
    assert of(reader, model, worn()) == asking() and model.asked == []
    reader.files.items[bearings_key("p", "guide", 1)] = bearings
    assert of(reader, model, worn()).held is not None


def test_a_document_nobody_uses_answers_nothing(reader, monkeypatch):
    ruled(reader, "guide", {"Belts are looked at in May.": "Another"})
    reader.documents.put_new(published("gone").model_copy(update={"status": "failed"}))
    ruled(reader, "gone", {TOLD: "Another"})
    model = Model(monkeypatch, asking(), held(worn()), picks=[[]])
    assert of(reader, model, worn()) == unruled(asking())
    [asked] = model.asked
    assert [d["document"] for d in asked["documents"]] == ["Guide.pdf"]
    assert TOLD not in json.dumps(asked)


def test_a_rule_it_was_read_with_is_no_answer(reader, monkeypatch):
    ruled(reader, "guide", {TOLD: WORD, "Belts are looked at in May.": "Another"})
    model = Model(monkeypatch, asking(), held(worn()), picks=[[TOLD]])
    assert of(reader, model, worn()) == with_rules(asking(), TOLD) and len(model.given) == 1
    assert TOLD in [r.says for r in model.given[0]["rules"]]
    [asked] = model.asked
    [own] = asked["documents"]
    # Beside the one that defines the word.
    assert [s["n"] for s in own["statements"] if s["says"] == TOLD or "word" in s] == [1, 2, 3]
    assert asked["given"] == [1, 3]


def test_a_document_that_says_no_more_than_it_was_read_with_is_not_asked(reader, monkeypatch):
    """Each of its statements is of the definition's words or a rule of it: none is left."""
    ruled(reader, "guide", {TOLD: WORD})
    model = Model(monkeypatch, asking(), held(worn()), picks=[[TOLD]])
    assert of(reader, model, worn()) == with_rules(asking(), TOLD) and len(model.given) == 1
    assert TOLD in [r.says for r in model.given[0]["rules"]] and model.asked == []


def test_what_was_picked_is_looked_for_again_in_a_document_read_anew(reader, monkeypatch):
    """The same words under other ids: what was picked of the first is no statement of these."""
    ruled(reader, "guide", {TOLD: "Another"})
    model = Model(monkeypatch, asking(), held(worn()), picks=[[TOLD]])
    found = of(reader, model, worn())
    analysis = load_analysis(reader.files, "p", "guide", 1)
    again = [s.model_copy(update={"id": f"new-{s.id}"}) for s in analysis.statements]
    save_analysis(reader.files, analysis.model_copy(update={"statements": again}))
    assert of(reader, model, worn()) == found and len(model.asked) == 2


def test_one_read_again_to_nothing_held_asks_what_it_asked(reader, monkeypatch):
    ruled(reader, "guide", {TOLD: "Another"})
    d = worn()
    model = Model(monkeypatch, asking(), asking("Of which year?"), picks=[[TOLD]])
    assert of(reader, model, d) == unruled(asking()) and len(model.given) == 2


def test_what_no_sql_computes_is_looked_for_nowhere(reader, monkeypatch):
    ruled(reader, "guide", {TOLD: "Another"})
    model = Model(monkeypatch, asking(why="operation"), picks=[[TOLD]])
    assert of(reader, model, worn()) == unruled(asking(why="operation")) and model.asked == []


GONE = "Gone share"
MEANS = "The share of its first thickness that is gone."


def defined(
    reader: CalculationReader,
    monkeypatch,
    own: ReadCalculation,
    last: Any,
    *others: DocumentDefinition,
    asks: str = f"What is the {GONE}?",
) -> Any:
    """A class whose reading asks what "Gone share" is, which the guide defines and which was
    read to `own` itself; the class is read once more to `last`. `others`: beside the two."""
    share = worn(GONE, MEANS)
    ruled(reader, "guide", {"Belts are looked at in May.": GONE}, MEANS)
    d = worn(says="From 40 to 60 percent.")
    model = Model(monkeypatch, picks=[[MEANS]])
    reads = {GONE: [own], WORD: [asking(asks), last(d)]}

    def read(_client, _model, _snapshot, d, others, _shown, rules, **more):
        given = {"word": d.word, "others": [o.word for o in others], "rules": [*rules], **more}
        model.given.append(given)
        return reads[d.word].pop(0)

    monkeypatch.setattr(module.dc, "read", read)
    return of(reader, model, d, share, *others), model


BETWEEN = {"compared": {"expression": SHARE, "op": ">=", "value": 0.4}}
OTHER = SHARE | {"right": {"number": 100}}


def of_share(share: dict[str, Any]) -> Any:
    when = {"compared": {"expression": share, "op": ">=", "value": 0.4}}
    return lambda d: held(d, kind="condition", condition=when)


def test_a_definition_that_answers_is_given_as_that_one_and_taken_as_it_is_held(
    reader, monkeypatch
):
    found, model = defined(reader, monkeypatch, held(worn(GONE, MEANS)), of_share(SHARE))
    assert found.held is not None and found.grounds == [f"share: {MEANS}"]
    again = [g for g in model.given if g["word"] == WORD][-1]
    assert again["others"] == [GONE] and again["answers"] == {GONE: f"share: What is the {GONE}?"}
    assert MEANS not in [r.says for r in again["rules"]]


# A class that is all the rest of another, what its reading asks, and what says that other.
REST = {
    "en": ("Sound belt", "A belt that is not worn.", "Which belts are a Worn belt?",
           "Worn belt", "A belt of which 40 percent is gone."),
    "ko": ("성한 벨트", "닳지 않은 벨트.", "마모 벨트는 어떤 벨트입니까?",
           "마모 벨트", "두께의 40퍼센트가 없어진 벨트."),
    "ja": ("健全ベルト", "摩耗していないベルト。", "摩耗ベルトとはどのベルトですか。",
           "摩耗ベルト", "厚さの40パーセントが無くなったベルト。"),
}  # fmt: skip


@pytest.mark.parametrize("lang", REST)
@pytest.mark.parametrize(
    ("last", "is_held"),
    [
        ({"none_of": [BETWEEN]}, True),
        # Less than another part of it gone: another worn belt than the one that is held.
        ({"compared": BETWEEN["compared"] | {"op": "<", "value": 0.3}}, False),
    ],
)
def test_all_the_rest_of_what_a_definition_keeps_takes_it_as_it_is_held(
    reader, monkeypatch, lang, last, is_held
):
    word, says, asks, other, means = REST[lang]
    d, answers = worn(word, says), worn(other, means)
    ruled(reader, "guide", {"Belts are looked at in May.": other}, means)
    model = Model(monkeypatch, picks=[[means]])
    reads = {
        other: [held(answers, kind="condition", condition=BETWEEN)],
        word: [asking(asks), held(d, kind="condition", condition=last)],
    }
    monkeypatch.setattr(module.dc, "read", lambda _c, _m, _s, d, *_, **__: reads[d.word].pop(0))
    found = of(reader, model, d, answers)
    assert (found.held is not None) is is_held and reads == {other: [], word: []}
    assert found.why == ("" if is_held else "open")


@pytest.mark.parametrize(
    ("own", "last", "times"),
    [
        # Computed over again another way: which of the two is meant is open.
        (held(worn(GONE, MEANS)), of_share(OTHER), 2),
        # It leaves something open itself, or nothing of it is held: it is not read again.
        (asking("Of which belt?"), of_share(SHARE), 1),
        (ReadCalculation(why="readings_apart"), of_share(SHARE), 1),
    ],
    ids=["computed otherwise", "open itself", "not held"],
)
def test_a_definition_answers_only_as_what_it_was_read_to(reader, monkeypatch, own, last, times):
    found, model = defined(reader, monkeypatch, own, last)
    assert found == unruled(asking(f"What is the {GONE}?"))
    assert len([g for g in model.given if g["word"] == WORD]) == times


# A figure of a day, what its reading asks and the name it gives that, the word it is named by,
# and what the documents say of the word: how it is written down.
NAMED = {
    "en": ("Load", "What was carried in a day.", "Trial run rows", "Are they counted?",
           "Trial run", "A trial run is written down as T."),
    "ko": ("적재량", "하루에 나른 양.", "시험 운전 기록의 처리", "셉니까?",
           "시험 운전", "시험 운전은 T라고 적는다."),
    "ja": ("積載量", "一日に運んだ量。", "試運転の行の扱い", "数えますか。",
           "試運転", "試運転はTと書く。"),
}  # fmt: skip


def written_as(*kind: str, op: str = "in") -> dict[str, Any]:
    return {"table": "dw.belts", "column": "kd_cd", "op": op, "value": [*kind]}


def named_by_a_word(
    reader: CalculationReader, monkeypatch, lang: str, *, where: str = "guide", why: str = ""
) -> Any:
    """A figure whose question is named by a word that `where` defines, no statement answering
    it: what it comes to, what each reading of it was given, and what was asked."""
    word, says, name, asks, other, means = NAMED[lang]
    left_out = written_as("X") if why == "computed otherwise" else written_as("T", "X", op="not in")
    if why == "asked of alone":
        name, asks = "share", f"{name}: {asks}"
    for at, when in (("guide", "Belts are looked at in May."), ("manual", "And in June.")):
        ruled(reader, at, {when: other if at == where else "Another"}, means)
    if why in ("read with it", "a fact of it"):  # what defines it bears on the figure itself
        analysis = load_analysis(reader.files, "p", "guide", 1)
        [defines, rule] = analysis.statements
        its = defines.model_copy(update={"id": "its", "term": word, "text": says})
        every = [defines, rule, its]
        if why == "a fact of it":  # which bears on nothing, and was not read with it
            night = "It is run at night."
            told = {"id": "told", "kind": "fact", "term": other, "text": night}
            told["evidence"] = defines.evidence.model_copy(update={"quote": night})
            every.append(defines.model_copy(update=told))
        save_analysis(reader.files, analysis.model_copy(update={"statements": every}))
        key, bears = bearings_key("p", "guide", 1), {"statement": defines.id, "on": ["its"]}
        found = json.loads(reader.files.get_json(key))
        found["bearings"].append({**found["bearings"][0], **bears})
        reader.files.put_json(key, json.dumps(found))
    kind = "definition" if why == "words alone" else "metric"
    d, those = worn(word, says), worn(other, means, document_id=where, kind=kind)
    those.candidate_id = "f-other"
    trial = held(those, kind="condition", condition=written_as("T"))
    asked = ReadCalculation(why="open", lacks=[CalculationLack(name=name, why="other", asks=asks)])
    own = asking("Of which belt?") if why == "open itself" else trial
    if where != "guide":
        those.calculation = own
    last = held(d, kind="condition", condition=left_out).model_copy(update={"carried": []})
    reads = {other: [own], word: [asked, last]}
    model = Model(monkeypatch, picks=[[means]] if why == "told otherwise" else [[]])
    model.more = {"agree": False} if why == "told otherwise" else {}

    def read(_client, _model, _snapshot, d, others, _shown, rules, **more):
        given = {"word": d.word, "others": [o.word for o in others], "rules": [*rules], **more}
        model.given.append(given)
        return reads[d.word].pop(0)

    monkeypatch.setattr(module.dc, "read", read)
    every, before = ([d, those], []) if where == "guide" else ([d], [those])
    found = of(reader, model, *every, before=before)
    given = [g for g in model.given if g["word"] == word]
    # The next registration asks no model.
    called = len(model.given), len(model.asked)
    assert of(reader, model, *every, before=before) == found
    assert (len(model.given), len(model.asked)) == called
    return found, given, asked


@pytest.mark.parametrize("lang", NAMED)
@pytest.mark.parametrize("where", ["guide", "manual"])
def test_a_question_named_by_a_word_is_given_what_defines_it(reader, monkeypatch, lang, where):
    """A reading that finds the rows of trial runs unsettled names its question so, and no
    sentence says what those are but the one that defines them. It was not read with that: no word
    of its own says it."""
    _, _, name, asks, other, means = NAMED[lang]
    found, [first, again], _ = named_by_a_word(reader, monkeypatch, lang, where=where)
    assert first["others"] == [] and "answers" not in first
    assert again["others"] == [other] and again["answers"] == {other: f"{name}: {asks}"}
    assert means not in [r.says for r in again["rules"]]
    assert found.held is not None and found.why == ""
    of_it = "" if where == "guide" else " (Guide.pdf)"
    assert found.grounds == [f"{name}: {means}{of_it}"]
    # Whoever may not read that document is given the figure's words alone.
    others = [] if where == "guide" else [where]
    assert found.taken_from == found.words_from == others


@pytest.mark.parametrize("lang", NAMED)
@pytest.mark.parametrize(
    ("why", "times"),
    [
        ("computed otherwise", 2),  # which of the two is meant is open
        ("open itself", 1),
        ("words alone", 1),  # nothing is counted of it, and what it says was there to be picked
        ("asked of alone", 1),  # words said in passing: its name alone is what is not settled
        ("told otherwise", 1),  # two that part on it are the owner's to choose between
        ("read with it", 1),
        ("a fact of it", 1),
    ],
)
def test_what_a_question_is_named_by_does_not_settle_it(reader, monkeypatch, lang, why, times):
    found, given, asked = named_by_a_word(reader, monkeypatch, lang, why=why)
    assert found.why == "open" and found.lacks == asked.lacks and len(given) == times


def test_what_defines_a_word_not_asked_of_answers_as_the_sentence_it_is(reader, monkeypatch):
    """What is held of that word is not what was asked for: its words settle something else."""
    own = asking("Of which belt?")
    found, model = defined(reader, monkeypatch, own, of_share(OTHER), asks="Told of what?")
    again = [g for g in model.given if g["word"] == WORD][-1]
    assert again["others"] == [] and again["answers"] == {MEANS: "share: Told of what?"}
    assert MEANS in [r.says for r in again["rules"]] and found.held is not None


@pytest.mark.parametrize(("other", "answered"), [(OTHER, False), (SHARE, True)])
def test_a_word_two_documents_part_on_answers_nothing(reader, monkeypatch, other, answered):
    """Which of the two is meant is asked where the word is defined, not settled by a pick."""
    own = held(worn(GONE, MEANS))
    ruled(reader, "manual", {"Belts are looked at in June.": GONE}, "What is gone, in hundredths.")
    manual = worn(GONE, "What is gone, in hundredths.", document_id="manual")
    manual.candidate_id = "f-manual"
    manual.calculation = held(manual, kind="figure", figure=other)
    found, model = defined(reader, monkeypatch, own, of_share(SHARE), manual)
    assert (found.held is not None) == answered
    assert len([g for g in model.given if g["word"] == WORD]) == 1 + answered


def test_a_definition_nobody_uses_answers_nothing(reader, monkeypatch):
    """One its owner turned down, or that stands on no card."""
    ruled(reader, "guide", {"Belts are looked at in May.": GONE}, MEANS)
    asks = asking(f"What is the {GONE}?")
    model = Model(monkeypatch, asks, held(worn()), picks=[[MEANS]])
    assert of(reader, model, worn()) == unruled(asks) and len(model.given) == 1


def test_an_outage_leaves_the_question_and_is_asked_again(reader, monkeypatch):
    ruled(reader, "guide", {TOLD: "Another"})
    d = worn()
    model = Model(monkeypatch, asking(), held(d), picks=RuntimeError("busy"))
    assert of(reader, model, d) == unruled(asking()) and len(model.asked) == 1
    model.picks = [[TOLD]]
    assert of(reader, model, d).held is not None and len(model.asked) == 2


def test_what_there_was_no_time_to_look_for_is_left_for_the_next_registration(reader, monkeypatch):
    ruled(reader, "guide", {TOLD: "Another"})
    d = worn()
    model = Model(monkeypatch, asking(), held(d), picks=[[TOLD]])
    late = SimpleNamespace(monotonic=lambda: 10_000.0 * len(model.given))
    with monkeypatch.context() as clock:
        clock.setattr(module, "time", late)
        found = of(reader, model, d)
        assert found == unruled(asking()) and reader.left == 1 and model.asked == []
    assert of(reader, model, d).held is not None and reader.left == 0
