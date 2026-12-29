"""A document's calculations read when it is published (application/documents/
calculation_readings.py): some at once, each kept as it is read, none of them the publish's
to fail or to outlast."""

import json
import sys
import threading
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from application.artifacts import InMemoryArtifactStore
from application.documents import calculation_readings as module
from application.documents.calculation_readings import CalculationReader
from application.documents.document_pipeline import DocumentPipeline
from application.documents.document_store import (
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
    load_analysis,
    outline_key,
    save_analysis,
    save_segment,
)
from application.documents.passages import Passages
from application.documents.statement_bearings import bearings_key
from application.knowledge.document_definitions import (
    CONTEXT,
    PENDING,
    _context,
    _keep_pending,
    computed,
    counted_with,
    pending,
    with_calculations,
)
from application.knowledge.expansion_intake import ExpansionIntake
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import InMemoryExpansionRepository
from application.knowledge.identifier_store import InMemoryIdentifierRepository
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version
from core.documents.bearings import Bearing, DocumentBearings
from core.documents.model import (
    Document,
    DocumentAnalysis,
    DocumentSource,
    DocumentStatement,
    Evidence,
    ExampleApart,
    Outline,
    OutlineItem,
    Segment,
    StatementShape,
)
from core.knowledge.definition_structure import read_definition
from core.knowledge.document_definitions import (
    OF_ANOTHER,
    CalculationLack,
    DocumentDefinition,
    ReadCalculation,
    for_questions,
)
from core.knowledge.model import STORED

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_calculation_rules import MOODS, moods
from test_query_semantics import column, snapshot, table

NOW = datetime(2026, 12, 24, tzinfo=UTC)
KNOWN = snapshot([table("dw.moves", [column("distance", "double", "measure")])])
HILLS = snapshot(
    [table("dw.moves", [column(n, "double", "measure") for n in ("distance", "climb")])]
)
WORDS = ["Reach", "Pace", "Load", "Wait", "Drift", "Yield"]


def definition(word: str, document: str = "guide", meaning: str = "") -> DocumentDefinition:
    return DocumentDefinition(
        document_id=document,
        document_name="Guide.pdf",
        word=word,
        meaning=meaning or f"{word} is worked out as this page says.",
        kind="metric",
        citations=[],
        quotes=[],
    )


def published(document: str) -> Document:
    return Document(
        id=document,
        project_id="p",
        name="Guide.pdf",
        media_type="application/pdf",
        uploaded_by="alice",
        uploaded_at=NOW,
        status="analyzed",
        analysis_version=1,
        sha256="a" * 64,
    )


def unplaced(_definitions: list[DocumentDefinition]) -> None:
    """No passage found of any: they are read by what is quoted of them."""


@pytest.fixture
def reader() -> CalculationReader:
    documents = InMemoryDocumentRepository()
    documents.put_new(published("guide"))
    return CalculationReader(InMemoryDocumentFiles(), documents, "synthetic", object)


def ruled(
    reader: CalculationReader,
    document: str,
    rules: dict[str, str],
    meaning: str = "",
    role: str = "counts",
    every: bool = False,
) -> None:
    """The document as its analysis states it (each word and `rules`, by what they say: the
    word each bears on), and what its rules bear on kept beside it: each what `role` says of
    the computing, of everything the document defines where it is of `every`."""
    words = {w: f"s{i}" for i, w in enumerate(dict.fromkeys(rules.values()))}

    def said(at: str, kind: str, text: str, term: str = "") -> DocumentStatement:
        evidence = Evidence(segment=0, start=0, end=len(text), quote=text)
        return DocumentStatement(id=at, kind=kind, term=term, text=text, evidence=evidence)

    analysis = DocumentAnalysis(
        project_id="p",
        document_id=document,
        version=1,
        created_at=NOW,
        model="synthetic",
        prompt_version="1",
        statements=[
            *(
                said(at, "metric", definition(w, meaning=meaning).meaning, w)
                for w, at in words.items()
            ),
            *(said(f"r{i}", "rule", says) for i, says in enumerate(rules)),
        ],
    )
    save_analysis(reader.files, analysis)
    found = DocumentBearings(
        project_id="p",
        document_id=document,
        analysis_version=1,
        model="synthetic",
        created_at=NOW,
        bearings=[
            Bearing(statement=f"r{i}", on=[] if every else [words[w]], every=every, role=role)
            for i, w in enumerate(rules.values())
        ],
    )
    reader.files.put_json(bearings_key("p", document, 1), found.model_dump_json())


def rules_given(monkeypatch) -> dict[str, list[str]]:
    """What each definition asked of a model was given of the rules, as it is asked."""
    given: dict[str, list[str]] = {}

    def read(_client, _model, _snapshot, d, _others, _shown, rules):
        given[d.word] = [r.says for r in rules]
        return ReadCalculation(why="missing", detail=[d.word])

    monkeypatch.setattr(module.dc, "read", read)
    return given


def run(reader: CalculationReader) -> dict[str, list[str] | None]:
    """What each definition was read as, in the order they were given."""
    given = [definition(w) for w in WORDS]
    found = reader(KNOWN, given, InMemoryExpansionRepository())
    assert [d.word for d in found] == WORDS
    return {d.word: d.calculation.detail if d.calculation else None for d in found}


def test_calculations_are_read_some_at_once_and_each_kept_with_its_own(reader, monkeypatch):
    # Each waits for as many as are read at once: one after another, none would go on.
    together = threading.Barrier(2)
    asked = []

    def read(_client, _model, _snapshot, d, _others, _shown, _rules):
        asked.append(d.word)
        together.wait(timeout=20)
        return ReadCalculation(why="missing", detail=[d.word])

    monkeypatch.setattr(module.dc, "read", read)
    assert run(reader) == {w: [w] for w in WORDS}
    assert sorted(asked) == sorted(WORDS)
    # Kept: the next registration asks nothing.
    assert run(reader) == {w: [w] for w in WORDS} and len(asked) == len(WORDS)


def said(word: str, says: str = "", **read: Any) -> DocumentDefinition:
    """A definition of no number: what its structure was read to, whole or in part."""
    return definition(word, meaning=says).model_copy(update={"kind": "definition", **read})


def left(*each: str) -> dict[str, Any]:
    parts = [{"words": "-", "what": what} for what in each]
    return {"mapped": False, "table": "dw.moves", "left_out": parts}


def one_of(*limits: int, **read: Any) -> dict[str, Any]:
    """What was read of "over 5 far, or over 30 far with a load": each limit a condition, one of
    which is enough. Whether another is needed beside one of them it does not say."""
    where = {"table": "dw.moves", "column": "distance", "op": ">"}
    each = [{**where, "value": str(limit)} for limit in limits]
    return {"mapped": False, "table": "dw.moves", "joined": "any", "conditions": each, **read}


OVER_3 = {k: v for k, v in one_of(3).items() if k in ("table", "conditions")}
# What one of two readings that part leaves: a remark beside it, and what the other said.
APART = {"mapped": False, "unmapped": ["-"], **left("remark")}
FURTHER = {"table": "dw.moves", "column": "distance", "op": ">", "other": "planned"}
A_LOAD = {"table": "dw.loads", "conditions": []}


@pytest.mark.parametrize(
    ("d", "is_read"),
    [
        (definition("Reach"), True),
        (said("Reach", formula="Reach = distance * 2"), True),
        # In part: another definition's figure, one of two conditions, one of its classes.
        (said("Far", partial=left("condition")), True),
        (said("Far", partial=left("remark", "other_class")), True),
        (said("Far", partial=left("remark")), False),
        # One of several conditions is enough: no other part is left out, or a remark is.
        (said("Far", partial=one_of(5, 30)), True),
        (said("Far", partial=one_of(5, 30, left_out=left("remark")["left_out"])), True),
        (said("Far", partial=one_of(5, left_out=left("remark")["left_out"])), False),
        # Held against a metric of its word: what was read of it stands as its structure.
        (said("Far", structure=one_of(5, 30), pending=["m1"]), True),
        (said("Far", structure={"mapped": False, **left("condition")}, pending=["m1"]), True),
        (said("Far", structure={"mapped": False, **left("remark")}, pending=["m1"]), False),
        (said("Far", structure={"mapped": True, **left("remark")}, metrics=["m1"]), False),
        # What a column's numbers are called, by its words alone.
        (said("Far", "Below 3 is near, 3 to 6 far.", structure={"column": "distance"}), True),
        (said("Far", "How far it went.", structure={"column": "distance"}), False),
        (
            said("Far", "Far is above 3.", structure={"column": "distance", "conditions": ["-"]}),
            False,
        ),
        # Read as the column, and its limits as conditions of it: what a size of it is called.
        (said("Far", partial={"mapped": False, "column": "distance", **OVER_3}), True),
        (said("Far", partial={"mapped": False, "column": "load", **OVER_3}), False),
        (said("Far", partial={"mapped": False, **OVER_3}), False),
        # Its two readings part on which rows it means, only one of them holding any apart.
        (said("Far", partial={**APART, **OVER_3}), True),
        (said("Far", partial={**APART, **OVER_3, "aggregation": "count"}), True),
        (said("Far", partial={**APART, "comparisons": [FURTHER]}), True),
        (said("Far", partial={**APART, "related_rows": [A_LOAD]}), True),
        (said("Far", partial=APART), False),
        (said("Far", partial={**APART, "aggregation": "count"}), False),
        # They part on a column: what its numbers are called, by its words alone.
        (
            said("Far", "Below 3 is near, 3 to 6 far.", partial={**APART, "column": "distance"}),
            True,
        ),
        (said("Far", "How far it went.", partial={**APART, "column": "distance"}), False),
        (said("Far", "Far is above 3."), False),
        (said("", partial=left("condition")), False),
        (said("Key figures", partial=left("condition"), members=[{"word": "Reach"}]), False),
    ],
)
def test_a_calculation_is_read_of_a_number_and_of_rows_no_structure_holds_whole(d, is_read):
    assert computed(d) is is_read


class TwoReaders:
    """A model that reads a definition twice, each time as the next of `wrote`."""

    def __init__(self, *wrote: dict[str, Any]) -> None:
        self.wrote = list(wrote)

    def converse(self, **_asked: Any) -> dict[str, Any]:
        use = {"toolUseId": "1", "name": "record_definition", "input": self.wrote.pop(0)}
        return {"output": {"message": {"content": [{"toolUse": use}]}}, "stopReason": "tool_use"}


@pytest.mark.parametrize(
    ("word", "says", "remark"),
    [
        ("알맞은 거리", "2에서 8 사이는 알맞은 거리로, 기사가 쉬기 좋다.", "기사가 쉬기 좋다"),
        ("Good way", "Between 2 and 8 is a good way to go, easy on the crew.", "easy on the crew"),
        ("適切な距離", "2から8の間は適切な距離で、乗務員が休みやすい。", "乗務員が休みやすい"),
    ],
)
def test_a_definition_two_readers_took_for_other_rows_is_read_as_a_calculation(word, says, remark):
    """2026-12-26: "between 2 and 8 is safe" was read once as the rows between, counted, and
    once as what a size of the column is called. Neither was kept, and no calculation was read:
    the definition held nothing, where the same document read once more held it whole."""
    beside = {"left_out": [{"words": remark, "what": "remark"}]}
    between = {"table": "dw.moves", "column": "distance", "op": "between", "value": ["2", "8"]}
    rows = {"table": "dw.moves", "aggregation": "count", "conditions": [between]}
    size = {"table": "dw.moves", "column": "distance", "conditions": [between]}
    named = {"table": "dw.moves", "column": "distance"}
    for wrote in ((rows, size), (rows, named), (named, rows)):
        model = TwoReaders(*(w | beside for w in wrote))
        found = read_definition(model, "synthetic", KNOWN, [], word, says)
        assert not model.wrote and not found.mapped
        assert computed(said(word, says, partial=found.model_dump(mode="json")))
    # The two agree: it is whole, and says no more than its rows.
    found = read_definition(
        TwoReaders(rows | beside, rows | beside), "synthetic", KNOWN, [], word, says
    )
    assert found.mapped and not computed(said(word, says, structure=found.model_dump(mode="json")))


BANDS = "Reach\nHow far it went, in miles.\nBelow 3 is near, 3 to 6 is far."


@pytest.mark.parametrize(
    ("passage", "more", "is_read"),
    [
        (BANDS, {"structure": {"column": "distance"}}, True),
        # Read to nothing but a remark, and to nothing at all.
        (BANDS, {"partial": left("remark")}, True),
        (BANDS, {"partial": {**APART, "column": "distance"}}, True),
        (BANDS, {}, True),
        ("Reach\nHow far it went, in miles.", {"structure": {"column": "distance"}}, False),
        ("", {"structure": {"column": "distance"}}, False),
        # What was read of it says the rows it means, or what its codes are.
        (BANDS, {"structure": {"table": "dw.moves", "aggregation": "count"}}, False),
        (BANDS, {"structure": {"column": "distance", "code_labels": ["-"]}}, False),
    ],
)
def test_the_numbers_of_its_passage_that_nothing_read_of_it_says_are_read(passage, more, is_read):
    """2026-12-25: a dictionary's first sentence was quoted ("how far it went"), and the bands
    after it, of its paragraph alone, were never given to a reading."""
    d = said("Reach", "How far it went, in miles.", **more)
    assert not computed(d)
    d._passage = passage
    assert computed(d) is is_read


def test_the_figures_are_read_first(reader, monkeypatch):
    asked = []

    def read(_client, _model, _snapshot, d, _others, _shown, _rules):
        asked.append(d.word)
        return ReadCalculation(why="missing", detail=[d.word])

    monkeypatch.setattr(module, "READ_AT_ONCE", 1)
    monkeypatch.setattr(module.dc, "read", read)
    given = [said("Far", partial=left("condition")), definition("Reach"), definition("Load")]
    found = reader(KNOWN, given, InMemoryExpansionRepository())
    assert asked == ["Reach", "Load", "Far"]
    assert [d.word for d in found] == ["Far", "Reach", "Load"]
    assert all(d.calculation.detail == [d.word] for d in found)


def test_a_reading_that_fails_leaves_its_definition_s_words_and_is_read_again(reader, monkeypatch):
    failing = {"Load"}

    def read(_client, _model, _snapshot, d, _others, _shown, _rules):
        if d.word in failing:
            raise TimeoutError("throttled")
        return ReadCalculation(why="missing", detail=[d.word])

    monkeypatch.setattr(module.dc, "read", read)
    assert run(reader) == {w: None if w == "Load" else [w] for w in WORDS}
    failing.clear()
    assert run(reader)["Load"] == ["Load"]


def test_a_definition_is_read_with_the_rules_that_bear_on_it_and_again_when_they_change(
    reader, monkeypatch
):
    given = rules_given(monkeypatch)
    # Its rules not read: by its own words, as before.
    assert run(reader) == {w: [w] for w in WORDS} and given == {w: [] for w in WORDS}
    given.clear()
    ruled(reader, "guide", {"A move called off reaches nothing.": "Reach"})
    run(reader)
    assert given == {"Reach": ["A move called off reaches nothing."]}
    given.clear()
    run(reader)
    assert given == {}
    ruled(
        reader,
        "guide",
        {"A move called off reaches nothing.": "Reach", "Idle time is no pace.": "Pace"},
    )
    run(reader)
    assert given == {"Pace": ["Idle time is no pace."]}


def test_the_rules_of_another_document_s_word_are_given_and_pinned(reader, monkeypatch):
    """What a definition names by a word of another document is counted as that one says."""
    records = InMemoryExpansionRepository()
    reader.documents.put_new(published("manual"))
    span = definition("Span", "manual").model_copy(update={"candidate_id": "c1"})
    _keep_pending(records, "p", span)
    records.transact("p", {"CANDIDATE#c1": None}, {"CANDIDATE#c1": {"status": "open"}})
    reach = definition("Reach", meaning="The Span of a move, twice.")
    ruled(reader, "manual", {"A span is measured on the ground.": "Span"})
    ruled(reader, "guide", {"A move called off reaches nothing.": "Reach"}, reach.meaning)
    asked = []
    held = ReadCalculation.model_validate(
        {"held": {"id": "reach", "table": "dw.moves", "expression": {"column": "distance"}}}
    )

    def read(_client, _model, _snapshot, d, others, _shown, rules):
        asked.append((d.word, [o.word for o in others], [r.says for r in rules]))
        return held

    monkeypatch.setattr(module.dc, "read", read)
    [found] = reader(KNOWN, [reach], records)
    rules = ["A move called off reaches nothing.", "A span is measured on the ground."]
    assert asked == [("Reach", ["Span"], rules)]
    assert found.calculation is not None
    assert found.calculation.rules_of == {"guide": 1, "manual": 1}
    # A person who may not read the manual is not given it; of one it rules nothing of, whether
    # they are told what the word means decides.
    assert found.calculation.taken_from == found.calculation.stands_on == ["manual"]
    ruled(reader, "manual", {})
    [found] = reader(KNOWN, [reach], records)
    assert found.calculation.rules_of == {"guide": 1, "manual": 1}
    assert found.calculation.taken_from == ["manual"] and found.calculation.stands_on == []


# A figure the guide defines, the word it is made of, what that means and a rule of it.
MADE_OF = {
    "en": (
        "Reach",
        "The Span of a move, twice.",
        "Span",
        "How far apart its ends are.",
        "is whole.",
    ),
    "ko": ("도달", "이동폭을 두 배 한 것.", "이동폭", "양 끝이 떨어진 거리.", "은 정수이다."),
    "ja": ("到達", "移動幅を二倍したもの。", "移動幅", "両端が離れた距離。", "は整数である。"),
}


@pytest.mark.parametrize("lang", MADE_OF)
@pytest.mark.parametrize(
    ("tell", "rule", "taken", "words"),
    [
        # The manual alone says what the word means, and rules nothing of it.
        (["manual"], [], ["manual"], ["manual"]),
        # It rules of it too: more is taken of it than what a word means.
        (["manual"], ["manual"], ["manual"], []),
        # Two say it alike, one of them ruling of it.
        (["manual", "notes"], [], ["manual", "notes"], ["manual", "notes"]),
        (["manual", "notes"], ["notes"], ["notes", "manual"], ["manual"]),
        # Its own document says what it means, whoever says so too.
        (["guide", "manual"], [], [], []),
        (["guide", "manual"], ["manual"], ["manual"], []),
        (["guide"], [], [], []),
    ],
)
def test_a_calculation_keeps_the_documents_that_say_what_a_word_it_is_made_of_means(
    reader, monkeypatch, lang, tell, rule, taken, words
):
    word, says, part, means, ruling = MADE_OF[lang]
    d = definition(word, meaning=says).model_copy(update={"candidate_id": "c"})
    parts = [
        definition(part, of, means).model_copy(update={"candidate_id": f"c-{of}"}) for of in tell
    ]
    for of in ("manual", "notes"):
        reader.documents.put_new(published(of))
    for of in ("guide", "manual", "notes"):
        # In a sentence of its own document's: where the word is of its definition alone.
        ruled(reader, of, {f"{part} {ruling}": part} if of in rule else {}, means)
    held = {"id": "x", "table": "dw.moves", "measures": []}

    def read(_client, _model, _snapshot, d, named, _shown, _rules, **_: Any) -> ReadCalculation:
        return ReadCalculation(held=held, written_with={o.word: o.meaning for o in named})

    monkeypatch.setattr(module.dc, "read", read)
    records = registered([d, *parts])
    stated = [d, *(p for p in parts if p.document_id == "guide")]
    [found, *_] = reader(KNOWN, stated, records)
    kept = found.calculation
    # Where it is taken from more than a word, that is said among the words too.
    more = [OF_ANOTHER] if {*taken} - {*words} else []
    assert kept is not None and [*kept.written_with] == [part, *more]
    assert kept.taken_from == taken and kept.words_from == words
    # Read again from what was kept of the reading: of the same documents.
    [again, *_] = reader(KNOWN, stated, records)
    assert again.calculation == kept


# What two papers rule of a guide's figure, and what the guide rules of it itself.
FAR, NEAR, OWN = (
    "Two moves of one day are one reach.",
    "In the yard a reach is none.",
    "A move called off reaches nothing.",
)


@pytest.mark.parametrize(
    ("own", "papers", "carried", "taken"),
    [
        # Each is given; what is computed is taken from those it carries out.
        (OWN, {"far": FAR, "near": NEAR}, [1], []),
        (OWN, {"far": FAR, "near": NEAR}, [], []),
        (OWN, {"far": FAR, "near": NEAR}, [1, 2], ["far"]),
        (OWN, {"far": FAR, "near": NEAR}, [3], ["near"]),
        # Read before that was kept, it may be of any.
        (OWN, {"far": FAR, "near": NEAR}, None, ["far", "near"]),
        # The guide says it in the same words: nothing is taken from who says it too.
        (FAR, {"far": FAR, "near": NEAR}, [1, 2], []),
        (FAR, {"far": FAR, "near": NEAR}, None, ["near"]),
        # Two papers of one name, saying it alike: a rule of both.
        (OWN, {"far": FAR, "near": FAR}, [2], ["far", "near"]),
    ],
)
def test_a_calculation_is_taken_from_the_documents_whose_rules_it_carries_out(
    reader, monkeypatch, own, papers, carried, taken
):
    ruled(reader, "guide", {own: "Reach"})
    for paper, rule in papers.items():
        reader.documents.put_new(published(paper))
        ruled(reader, paper, {rule: "Bench"}, "A bench is a reach.")
    d = definition("Reach").model_copy(update={"candidate_id": "c"})
    asked = []

    def read(_client, _model, _snapshot, d, _others, _shown, rules, **_: Any) -> ReadCalculation:
        asked.append([(r.says, r.of) for r in rules])
        return summed(d, carried=carried)

    monkeypatch.setattr(module.dc, "read", read)
    others = [
        definition("Bench", paper, "A bench is a reach.").model_copy(
            update={"candidate_id": f"c-{paper}"}
        )
        for paper in papers
    ]
    records = registered([d, *others])
    [found] = reader(KNOWN, [d], records)
    given = [(own, ""), *dict.fromkeys((rule, "Guide.pdf") for rule in papers.values())]
    assert asked == [given]
    kept = found.calculation
    assert kept.taken_from == taken and kept.words_from == [] and kept.carried is None
    assert kept.written_with == ({OF_ANOTHER: ""} if taken else {})
    # Every one of them was read with it: another of its analyses is read with it again.
    assert kept.rules_of == {"guide": 1, "far": 1, "near": 1}
    # Read again from what was kept of the reading: of the same documents.
    [again] = reader(KNOWN, [d], records)
    assert again.calculation == kept and asked == [given]


@pytest.mark.parametrize("read", [{"why": "readings_apart"}, {"why": "open"}, {"why": "form"}])
@pytest.mark.parametrize(
    ("own", "elsewhere", "unruled"),
    [
        # Its document was asked and rules nothing of it, nor does another that says its word.
        ("", None, True),
        ("", "", True),
        # A rule bears on it: what was not held may be that.
        (OWN, None, False),
        ("", NEAR, False),
    ],
)
def test_what_no_rule_bears_on_and_was_not_held_says_so(
    reader, monkeypatch, own, elsewhere, unruled, read
):
    """2026-12-27: a definition its sentence was read to whole was given in its words alone, for a
    slip of the reading that was made of it beside. Nothing else says more of it."""
    ruled(reader, "guide", {own or "A bench is cleaned daily.": "Reach" if own else "Bench"})
    others = []
    if elsewhere is not None:
        reader.documents.put_new(published("memo"))
        ruled(reader, "memo", {elsewhere or "A bench is new.": "Bench"}, "A bench is a reach.")
        bench = definition("Bench", "memo", "A bench is a reach.")
        others = [bench.model_copy(update={"candidate_id": "c-memo"})]
        if not elsewhere:
            key = bearings_key("p", "memo", 1)
            said_of = json.loads(reader.files.get_json(key))
            said_of["bearings"] = [b | {"on": []} for b in said_of["bearings"]]
            reader.files.put_json(key, json.dumps(said_of))
    d = definition("Reach").model_copy(update={"candidate_id": "c"})
    monkeypatch.setattr(module.dc, "read", lambda *_a, **_k: ReadCalculation(**read))
    for _ in range(2):  # and from what was kept of the reading
        [found] = reader(KNOWN, [d], registered([d, *others]))
        kept = found.calculation
        assert (kept.held, kept.why, kept.unruled) == (None, read["why"], unruled)


def test_one_said_in_two_sentences_or_whose_rules_nobody_was_asked_of_is_no_whole_sentence(
    reader, monkeypatch
):
    monkeypatch.setattr(module.dc, "read", lambda *_a, **_k: ReadCalculation(why="form"))
    one, two = (
        definition("Reach", meaning=says).model_copy(update={"candidate_id": f"c{n}"})
        for n, says in enumerate(("How far a crew moves.", "It is told in tens."))
    )

    def read(*stated: DocumentDefinition) -> list[bool]:
        found = reader(KNOWN, list(stated), registered(list(stated)))
        return [d.calculation.unruled for d in found]

    # Its document's rules are not asked for yet.
    assert read(one) == [False]
    ruled(reader, "guide", {"A bench is cleaned daily.": "Bench"})
    assert read(one) == [True]
    assert read(one, two) == [False, False]


def summed(d: DocumentDefinition, column: str = "distance", **more: Any) -> ReadCalculation:
    """What a definition was read as: a column of the moves added up."""
    made = {"table": "dw.moves", "aggregation": "sum", "label": d.word, "column": column}
    held = {"id": module.dc.document_id(d.document_id, d.word), "term": d.word, "words": "-"}
    held |= {"kind": "measures", "table": "dw.moves", "measures": [made], "whole": True}
    return ReadCalculation(held=held, **more)


def both_define_reach(reader: CalculationReader) -> dict[str, DocumentDefinition]:
    """A guide and a memo that each define Reach and rule of it, saying the word or not."""
    reader.documents.put_new(published("memo"))
    ruled(reader, "guide", {"A move called off reaches nothing.": "Reach"})
    ruled(reader, "memo", {"Two moves of one day are one.": "Reach"}, "Reach is by the day.")
    mine = definition("Reach").model_copy(update={"candidate_id": "c0"})
    memo = definition("Reach", "memo", "Reach is by the day.")
    return {"guide": mine, "memo": memo.model_copy(update={"candidate_id": "c1"})}


def test_the_rules_of_other_documents_come_in_one_order_whatever_ids_were_drawn(
    reader, monkeypatch
):
    """Two memos rule of a guide's figure, their own definitions each on a card its owner is to
    decide. Its id is drawn when it is made: by the order of the ids the same documents, read in
    another project, gave the figure the same rules in another order."""
    ruled(reader, "guide", {"A move called off reaches nothing.": "Reach"})
    says = {"far": "Two moves of one day are one reach.", "near": "In the yard a reach is none."}
    for memo, rule in says.items():
        reader.documents.put_new(published(memo))
        ruled(reader, memo, {rule: memo.title()}, f"{memo.title()} is a reach.")
    asked = []

    def read(_client, _model, _snapshot, _d, _others, _shown, rules):
        asked.append([r.says for r in rules])
        return ReadCalculation(why="open", lacks=[{"name": "-", "why": "other", "asks": "?"}])

    monkeypatch.setattr(module.dc, "read", read)
    for drawn in (("a", "b"), ("b", "a")):
        records = InMemoryExpansionRepository()
        for memo, at in zip(says, drawn, strict=True):
            d = definition(memo.title(), memo, f"{memo.title()} is a reach.")
            card = {"definition": {"alternatives": [d.model_dump(mode="json")]}}
            records.transact("p", {CONTEXT + at: None}, {CONTEXT + at: card})
        reader(KNOWN, [definition("Reach")], records)
    assert asked == [["A move called off reaches nothing.", *says.values()]]


@pytest.mark.parametrize("decided", [(), ("c1",)])
def test_what_a_document_rules_of_its_own_definition_of_the_word_is_given(
    reader, monkeypatch, decided
):
    """Two documents define one word: what the memo says of how a move is counted hangs on its
    own definition and never says the word, so it was given to the memo's reading alone, and
    the guide's summed every move (2026-12-24). It is ruled of the word whichever is read, and
    whatever was decided of the memo's definition; that one is no rule of the guide's."""
    each = both_define_reach(reader)
    records = registered(list(each.values()), *decided)
    given = rules_given(monkeypatch)
    guide, memo = "A move called off reaches nothing.", "Two moves of one day are one."
    reader(KNOWN, [each["guide"]], records)
    assert given == {"Reach": [guide, memo]}
    given.clear()
    reader(KNOWN, [each["memo"]], records)
    assert given == ({} if decided else {"Reach": [memo, guide]})


@pytest.mark.parametrize("lang", MADE_OF)
def test_a_rule_placed_on_the_very_word_is_given_as_one_of_which_rows_it_counts(
    reader, monkeypatch, lang
):
    """Read of the word, a rule of the kind is asked about where it is left to a question. One of
    a word it is made of is that one's own; and one of everything a document defines, of the day
    a row is in or of a value nobody wrote down is given as it was before."""
    word, meaning, part, _, _ = MADE_OF[lang]
    ours, theirs, memos = (f"{n} {part}?" for n in (1, 2, 3))
    of = [definition(word, "guide", meaning), definition(word, "memo", meaning), definition(part)]
    of = [d.model_copy(update={"candidate_id": f"c{n}"}) for n, d in enumerate(of)]
    records = registered(of)
    reader.documents.put_new(published("memo"))
    given: dict[str, list[tuple[str, bool]]] = {}

    def read(_client, _model, _snapshot, d, _others, _shown, rules):
        given[d.word] = [(r.says, r.counts) for r in rules]
        return summed(d)

    monkeypatch.setattr(module.dc, "read", read)

    def marked(role: str, of_memo: str, **placed: Any) -> list[tuple[str, bool]] | None:
        ruled(reader, "guide", {ours: word, theirs: part}, meaning, role=role, **placed)
        ruled(reader, "memo", {memos: word}, meaning, role=of_memo, **placed)
        given.clear()
        reader(KNOWN, [of[0], of[2]], records)
        return given.get(word)

    # The memo rules of the same word by a sentence of its own.
    assert marked("counts", "once") == [(ours, True), (theirs, False), (memos, True)]
    assert marked("missing", "date") == [(ours, False), (theirs, False), (memos, False)]
    # Given the same again, it was read already.
    assert marked("counts", "once", every=True) is None


# A word and another, a rule of the guide's that a question has to say something for, one of a
# memo's, one that both say, and one of the memo's other word that says this one in passing.
TO_THE_QUESTION = {
    "en": (
        ("Reach", "Pace"),
        "Only the moves still under way on the day asked of have a reach.",
        "Reach by night is counted apart from that by day.",
        "A move of a crew in training has no reach on the days it trains.",
        "Reach past 900 is told beside the pace.",
    ),
    "ko": (
        ("도달거리", "속도"),
        "묻는 날에 아직 가는 중인 이동만 도달거리에 넣는다.",
        "밤의 도달거리는 낮과 따로 센다.",
        "교육 중인 조의 이동은 그 기간에 도달거리가 없다.",
        "도달거리가 900을 넘으면 속도 옆에 적는다.",
    ),
    "ja": (
        ("到達距離", "速さ"),
        "尋ねた日にまだ移動中のものだけを到達距離に入れる。",
        "夜の到達距離は昼と分けて数える。",
        "訓練中の組の移動は、その期間は到達距離がない。",
        "到達距離が900を超えたら速さの横に書く。",
    ),
}


# What the guide's rules say of the computing and what the memo's do; then of the guide's own, of
# the one both say and of the memo's own, whether it is one of a day (None: it is not kept).
@pytest.mark.parametrize(
    ("guides", "memos", "of_a_day"),
    [
        ("counts", "once", (False, False, False)),
        ("counts", "date", (False, False, True)),
        ("date", "date", (True, True, True)),
        ("date", "shown", (True, True, None)),
        ("shown", "belongs", (None, None, None)),
    ],
)
@pytest.mark.parametrize("lang", TO_THE_QUESTION)
def test_a_rule_left_to_the_question_is_kept_beside_what_is_computed_with_whose_it_is(
    reader, monkeypatch, lang, guides, memos, of_a_day
):
    """A handbook counts what is still open on the day asked of, and every reading left that to the
    question: the figure was held of all there is, and nothing told whoever asked that there was a
    rule (2026-12-28). One of the day a row is in is told apart; how a figure is shown, any
    question has to say."""
    (word, other), ours, theirs, both, passing = TO_THE_QUESTION[lang]
    reader.documents.put_new(published("memo"))
    ruled(reader, "guide", {ours: word, both: word}, role=guides)
    ruled(reader, "memo", {theirs: word, both: word, passing: other}, role=memos)
    mine = definition(word).model_copy(update={"candidate_id": "c0"})
    memo = [
        definition(w, "memo").model_copy(update={"candidate_id": f"c{n}"})
        for n, w in enumerate((word, other), 1)
    ]
    records = registered([mine, *memo])
    given: list[list[tuple[str, str]]] = []

    def read(_client, _model, _snapshot, d, _others, _shown, rules):
        given.append([(r.says, r.about) for r in rules])
        return summed(d, asked=[*range(1, len(rules) + 1)])

    def left() -> list[tuple[str, list[str], bool]]:
        [found] = reader(KNOWN, [mine], records)
        assert found.calculation.held is not None and found.calculation.asked == []
        return [(r.says, r.of, r.of_day) for r in found.calculation.not_in_it]

    monkeypatch.setattr(module.dc, "read", read)
    # The memo is named where it alone says the rule: who may not read it is told nothing of it.
    whose = {ours: [], both: [], theirs: ["memo"]}
    each = zip(whose.items(), of_a_day, strict=True)
    kept = [(says, of, day) for (says, of), day in each if day is not None]
    assert left() == kept
    assert given == [[(ours, ""), (both, ""), (theirs, ""), (both, ""), (passing, other)]]
    # What was read is on file by the rules' numbers, and is as good the next time.
    assert left() == kept and len(given) == 1
    [at] = [k for k in reader.files.items if "/calculations/" in k]
    before = ReadCalculation.model_validate_json(reader.files.get_json(at), context=STORED)
    assert before.asked == [1, 2, 3, 4, 5] and before.not_in_it == []
    # One answered otherwise where the other document says it is not left to the question; and
    # one read before the numbers were kept says nothing of any.
    for asked, now in (([1, 3, 4, 5], [r for r in kept if r[0] != both]), ([], [])):
        reader.files.put_json(at, before.model_copy(update={"asked": asked}).model_dump_json())
        assert left() == now and len(given) == 1


def test_a_word_another_document_was_read_otherwise_of_waits_for_its_owner(reader, monkeypatch):
    """The guide's figure is held, and the memo's of the same word is not, or is another: the
    guide's is used once the memo's definition is settled, with no model asked again."""
    each = both_define_reach(reader)
    asked = []

    def read(_client, _model, _snapshot, d, _others, _shown, _rules):
        asked.append(d.document_id)
        return summed(d)

    monkeypatch.setattr(module.dc, "read", read)
    known = HILLS
    settled = [
        (ReadCalculation(why="open"), False),
        (summed(each["memo"], "climb"), False),
        (summed(each["memo"]), True),
        (ReadCalculation(why="read_together"), True),
        (None, True),
    ]
    for memo, stands in settled:
        beside = each["memo"].model_copy(update={"calculation": memo})
        [found] = reader(known, [each["guide"]], registered([each["guide"], beside]))
        assert found.calculation is not None and found.calculation.held
        # A rule of the memo for some rows of the word defines it no other way.
        rule = beside.model_copy(update={"partial": left("condition") | {"assigns": "Reach"}})
        assert module.dc.read_otherwise(known, found, found.calculation, [rule]) == []
        assert (module.dc.as_read(known, found, [found, beside]) is not None) is stands
        # Turned down, or withdrawn with its document, it is no longer in the way.
        assert module.dc.as_read(known, found, [found]) is not None
    assert asked == ["guide"]


CREWS = snapshot(
    [
        table(
            "dw.moves",
            [
                column("crew", "string", "identifier"),
                column("moved_on", "date", "time"),
                column("distance", "double", "measure"),
            ],
        )
    ]
)
AVERAGE = {"table": "dw.moves", "aggregation": "avg", "label": "r", "column": "distance"}
LAST_MOVE = {"one_row": {"table": "dw.moves", "each": ["crew"], "by": "moved_on"}}
SOME_WAY = {"table": "dw.moves", "column": "distance", "op": ">", "value": "0"}


@pytest.mark.parametrize("own", [True, False])
@pytest.mark.parametrize(
    ("kind", "of_moves"),
    [
        ("measures", {"measures": [AVERAGE]}),
        ("condition", {"condition": {"all_of": [LAST_MOVE, SOME_WAY]}}),
    ],
)
def test_a_word_taken_for_something_else_than_it_was_read_to_is_left_open_and_asks_no_model_again(
    reader, monkeypatch, kind, of_moves, own
):
    """ "A far move is one of a Reach over 5", Reach the average of the moves, or what counts
    by the last move of a crew alone: the reading, of every move, is not used, and says of what
    it is not. Reach is its document's own, or another's, read before."""
    of = "guide" if own else "manual"
    reach = definition("Reach", of, "Reach is worked out of the moves.").model_copy(
        update={"candidate_id": "c0"}
    )
    far = said("Far", "Far is a Reach over 5.", partial=left("condition"), candidate_id="c1")

    def made(d: DocumentDefinition, kind: str, **held: Any) -> ReadCalculation:
        by = module.dc.document_id(d.document_id, d.word)
        told = {"Reach": module.dc.says(reach)} if d.word == "Far" else {}
        whole = {"id": by, "term": d.word, "kind": kind, "table": "dw.moves", "words": "-"}
        return ReadCalculation(held=whole | held | {"whole": True}, written_with=told)

    over = SOME_WAY | {"value": "5"}
    asked = []

    def read(_client, _model, _snapshot, d, _others, _shown, _rules):
        asked.append(d.word)
        if d.word == "Reach":
            return made(d, kind, **of_moves)
        return made(d, "condition", condition=over)

    monkeypatch.setattr(module.dc, "read", read)
    if own:
        given = [reach, far]
    else:
        reader.documents.put_new(published("manual"))
        reach = reach.model_copy(update={"calculation": made(reach, kind, **of_moves)})
        given = [far]
    records = registered([reach, far])
    for _ in range(2):
        found = {d.word: d.calculation for d in reader(CREWS, given, records)}
        assert found["Far"].held is None and found["Far"].why == "open"
        assert [(x.name, x.why) for x in found["Far"].lacks] == [("Reach", "operation")]
        assert not own or found["Reach"].held is not None
    assert sorted(asked) == (["Far", "Reach"] if own else ["Far"])


def test_a_document_that_says_the_word_is_read_with_it_once_its_own_rules_are(reader, monkeypatch):
    """A memo that changes a guide's figure from a day on: its rules of that word are given,
    and until they are read the guide's figure waits, read by neither."""
    records = InMemoryExpansionRepository()
    reader.documents.put_new(published("memo"))
    old = definition("Old reach", "memo", "Reach the old way.").model_copy(
        update={"candidate_id": "c1"}
    )
    _keep_pending(records, "p", old)
    records.transact("p", {"CANDIDATE#c1": None}, {"CANDIDATE#c1": {"status": "open"}})
    changes = {
        "From 1 May the reach of a move called off is counted.": "Old reach",
        "The memo is kept by the clerk.": "Old reach",
    }
    ruled(reader, "guide", {"A move called off reaches nothing.": "Reach"})
    ruled(reader, "memo", changes, old.meaning)
    key = bearings_key("p", "memo", 1)
    unread = reader.files.items.pop(key)
    given = rules_given(monkeypatch)
    [found] = reader(KNOWN, [definition("Reach")], records)
    assert given == {} and found.calculation is None and reader.left == 0
    reader.files.items[key] = unread
    [found] = reader(KNOWN, [definition("Reach")], records)
    assert given == {"Reach": ["A move called off reaches nothing.", next(iter(changes))]}
    # And of a guide that states no rule of its own.
    given.clear()
    ruled(reader, "guide", {})
    reader.files.items.pop(bearings_key("p", "guide", 1))
    reader(KNOWN, [definition("Reach")], records)
    assert given == {"Reach": [next(iter(changes))]}


RULED = [
    ("Reach", "From 1 May the reach of a move called off is counted."),
    ("도달거리", "5월 1일부터는 취소한 이동도 도달거리에 넣는다."),
    ("到達距離", "5月1日から、取り消した移動も到達距離に数える。"),
]


@pytest.mark.parametrize(("word", "rule"), RULED)
@pytest.mark.parametrize("defines", ["", "Depot"])
def test_a_document_that_defines_none_of_a_figure_s_words_rules_of_it_all_the_same(
    reader, monkeypatch, word, rule, defines
):
    """A memo of nothing but the change, or that defines something else: the figure was read
    without it, and counted the old way after the day it names (2026-12-26)."""
    reader.documents.put_new(published("memo"))
    off = f"A move called off adds nothing to {word}."
    ruled(reader, "guide", {off: word})
    ruled(reader, "memo", {rule: defines, "The depot is kept by the clerk.": defines})
    key = bearings_key("p", "memo", 1)
    unread = reader.files.items.pop(key)
    asked: list[tuple[str, list[tuple[str, str]]]] = []

    def read(_client, _model, _snapshot, d, _others, _shown, rules):
        asked.append((d.word, [(r.says, r.about) for r in rules]))
        return ReadCalculation(held={"id": "reach"})

    monkeypatch.setattr(module.dc, "read", read)
    records = InMemoryExpansionRepository()
    if defines:
        # What its rules bear on is still to be read: the figure waits for it.
        [found] = reader(KNOWN, [definition(word)], records)
        assert asked == [] and found.calculation is None
        reader.files.items[key] = unread
    [found] = reader(KNOWN, [definition(word)], records)
    assert asked == [(word, [(off, ""), (rule, defines)])]
    assert found.calculation is not None
    assert found.calculation.rules_of == {"guide": 1, "memo": 1}
    # And the memo, published after the guide, starts the reading of the guide's figure.
    _keep_pending(records, "p", definition(word).model_copy(update={"candidate_id": "c0"}))
    assert counted_with(records, published("memo"), KNOWN, unplaced) == []
    assert counted_with(records, published("memo"), KNOWN, unplaced, [rule]) == ["guide"]


def test_a_document_that_rules_of_other_things_alone_is_not_read_with_a_figure(reader, monkeypatch):
    """One not to be used, or whose rules say none of its words."""
    ruled(reader, "guide", {"A move called off reaches nothing.": "Reach"})
    for document in ("notes", "gone"):
        reader.documents.put_new(published(document))
        ruled(reader, document, {"Doors are blue.": "Door"})
    ruled(reader, "gone", {"The reach is doubled.": "Door"})
    away = published("gone").model_copy(update={"status": "failed"})
    reader.documents.put(away)
    # Nor one that only tells something of them.
    reader.documents.put_new(published("news"))
    ruled(reader, "news", {"The reach was praised by the board.": "Door"})
    news = load_analysis(reader.files, "p", "news", 1)
    told = [
        s.model_copy(update={"kind": "fact"} if s.kind == "rule" else {}) for s in news.statements
    ]
    save_analysis(reader.files, news.model_copy(update={"statements": told}))
    # What is still to be read of one is waited for only where it rules of them.
    key = bearings_key("p", "notes", 1)
    unread = reader.files.items.pop(key)
    given = rules_given(monkeypatch)
    reader(KNOWN, [definition("Reach")], InMemoryExpansionRepository())
    assert given == {"Reach": ["A move called off reaches nothing."]}
    # Of one whose own word holds another word, it rules by that.
    night, door = definition("Night door", meaning="The same by night."), definition("Door")
    ruled(reader, "guide", {"A move called off reaches nothing.": "Night door"}, night.meaning)
    reader(KNOWN, [night, door], InMemoryExpansionRepository())
    assert "Night door" not in given
    reader.files.items[key] = unread
    reader(KNOWN, [night, door], InMemoryExpansionRepository())
    assert "Doors are blue." in given["Night door"]


def test_a_rule_elsewhere_of_a_word_a_figure_is_built_on_is_given_with_it(reader, monkeypatch):
    """Said in its words, or in those quoted of it."""
    reader.documents.put_new(published("memo"))
    reach, span = definition("Reach", meaning="The Span of a move, twice."), definition("Span")
    ruled(reader, "guide", {"A move called off reaches nothing.": "Reach"}, reach.meaning)
    ruled(reader, "memo", {"It is measured on the ground.": "Depot"})
    memo = load_analysis(reader.files, "p", "memo", 1)
    quote = "A span is measured on the ground from 1 May."
    [other, rule] = memo.statements
    rule = rule.model_copy(update={"evidence": rule.evidence.model_copy(update={"quote": quote})})
    save_analysis(reader.files, memo.model_copy(update={"statements": [other, rule]}))
    given = rules_given(monkeypatch)
    reader(KNOWN, [reach, span], InMemoryExpansionRepository())
    assert given == {
        "Reach": ["A move called off reaches nothing.", "It is measured on the ground."],
        "Span": ["It is measured on the ground."],
    }


DEPOT = {"table": "dw.moves"}
MOVES = {"table": "dw.moves", "column": "state"}


@pytest.mark.parametrize(
    ("says", "is_given"),
    [
        # What a thing is, or in which column it stands.
        (DEPOT, False),
        (MOVES, False),
        # Which rows are meant by it, whole or in part, and what a code of it is.
        ({**DEPOT, "conditions": [{**MOVES, "op": "=", "value": "A"}]}, True),
        (
            {"mapped": False, "comparisons": [{**DEPOT, "column": "a", "op": ">", "other": "b"}]},
            True,
        ),
        ({**DEPOT, "code_labels": [{**MOVES, "value": "A", "label": "depot"}]}, True),
        ({"mapped": False, "code_labels": [{**MOVES, "value": "A", "label": "depot"}]}, True),
    ],
)
def test_a_thing_said_in_passing_brings_no_rules_of_a_document_that_defines_nothing_of_a_figure(
    reader, monkeypatch, says, is_given
):
    """What a figure counts is said in every other document ("the depot is locked at six"):
    of those that define none of its words, only what is ruled of a word that says what is
    counted. One that defines a word of it is read whole, as before."""
    reach = definition("Reach", meaning="How far a move gets from a depot.")
    held = "structure" if says.get("mapped", True) else "partial"
    depot = definition("Depot", meaning="Where a move begins.").model_copy(
        update={"kind": "definition", held: {"mapped": True, **says}}
    )
    rule = "The depot is locked at six."
    ruled(reader, "guide", {"A move called off reaches nothing.": "Reach"}, reach.meaning)
    for document in ("memo", "manual"):
        reader.documents.put_new(published(document))
    ruled(reader, "memo", {rule: "Gate"})
    ruled(reader, "manual", {})
    records = InMemoryExpansionRepository()
    given = rules_given(monkeypatch)
    reader(KNOWN, [reach, depot], records)
    own = ["A move called off reaches nothing."]
    assert given["Reach"] == [*own, *([rule] if is_given else [])]
    for n, d in enumerate([reach, depot]):
        _keep_pending(records, "p", d.model_copy(update={"candidate_id": f"c{n}"}))
    again = counted_with(records, published("memo"), KNOWN, unplaced, [rule])
    assert again == (["guide"] if is_given else [])
    # Of one that rules of the figure too, that alone.
    late = "From 1 May the reach is told at night."
    ruled(reader, "memo", {rule: "Gate", late: "Gate"})
    reader(KNOWN, [reach, depot], InMemoryExpansionRepository())
    assert given["Reach"] == [*own, *([rule] if is_given else []), late]
    ruled(reader, "memo", {rule: "Gate"})
    # One that defines a word which says the figure's, whatever its rules say.
    old = definition("Old reach", "manual", "Reach the old way.")
    swept = "The depot is swept at ten."
    ruled(reader, "manual", {swept: "Old reach", late: "Old reach"}, old.meaning)
    _keep_pending(records, "p", old.model_copy(update={"candidate_id": "c2"}))
    for at in ("CANDIDATE#c0", "CANDIDATE#c1", "CANDIDATE#c2"):
        records.transact("p", {at: None}, {at: {"status": "open"}})
    reader(KNOWN, [reach, depot], records)
    assert given["Reach"] == [*own, swept, late, *([rule] if is_given else [])]


@pytest.mark.parametrize("reading", ["C", "D", "A"])
def test_a_page_read_by_code_is_not_waited_for(reader, monkeypatch, reading):
    """What its lines bear on is asked of no model, and would never be read."""
    page = published("page").model_copy(
        update={
            "source": DocumentSource(collection_id="c", import_id="i", path="p", reading=reading)
        }
    )
    reader.documents.put_new(page)
    ruled(reader, "guide", {"A move called off reaches nothing.": "Reach"})
    ruled(reader, "page", {"The reach is told in metres.": "Door"})
    reader.files.items.pop(bearings_key("p", "page", 1))
    given = rules_given(monkeypatch)
    reader(KNOWN, [definition("Reach")], InMemoryExpansionRepository())
    both = ["A move called off reaches nothing.", "The reach is told in metres."]
    assert given == ({} if reading == "A" else {"Reach": both})


@pytest.mark.parametrize(
    ("meaning", "theirs", "of"),
    [
        ("Reach is worked out as this page says.", "Far move", ("Far move", "")),
        # One that is of a kind of the word may be of the word itself.
        ("Reach is worked out as this page says.", "Old reach", ("", "Old reach")),
        # Its own words say the memo's word: what the memo rules of that is ruled of this.
        ("Reach is the Old reach of a move, twice.", "Old reach", ("", "")),
    ],
)
def test_a_rule_of_what_a_memo_defines_is_given_as_that_word_s(
    reader, monkeypatch, meaning, theirs, of
):
    """It says the word in passing: the reading is told whose it is."""
    records = InMemoryExpansionRepository()
    reader.documents.put_new(published("memo"))
    old = definition(theirs, "memo", "Reach the old way.").model_copy(update={"candidate_id": "c1"})
    _keep_pending(records, "p", old)
    records.transact("p", {"CANDIDATE#c1": None}, {"CANDIDATE#c1": {"status": "open"}})
    off, apart = "A move called off reaches nothing.", "A reach past 900 is shown apart."
    reach = definition("Reach", meaning=meaning)
    ruled(reader, "guide", {off: "Reach"}, meaning)
    ruled(reader, "memo", {apart: theirs}, old.meaning)
    given: dict[str, tuple[str, str]] = {}

    def read(_client, _model, _snapshot, _d, _others, _shown, rules):
        given.update({r.says: (r.about, r.kinds) for r in rules})
        return ReadCalculation(why="missing")

    monkeypatch.setattr(module.dc, "read", read)
    reader(KNOWN, [reach], records)
    assert given == {off: ("", ""), apart: of}


@pytest.mark.parametrize("limit", ["MOST_RULES", "MOST_TOLD"])
def test_a_definition_of_more_rules_than_are_answered_right_keeps_its_words(
    reader, monkeypatch, limit
):
    ruled(reader, "guide", {"A move called off reaches nothing.": "Reach"})
    given = rules_given(monkeypatch)
    monkeypatch.setattr(module, limit, 0)
    [found] = reader(KNOWN, [definition("Reach")], InMemoryExpansionRepository())
    assert given == {} and found.calculation and found.calculation.why == "rules_many"
    assert found.calculation.detail == ["1 rules" if limit == "MOST_RULES" else "1 documents"]


# A rule of a word in its own document, one of a memo of another word that says it in passing (and
# that word), and one of a third document of all that this one defines.
PASSING = {
    "en": ("A move called off gets nowhere.", "Pace", "The pace is taken of the reach of a day.",
           "The reach is no more than 900."),
    "ko": ("취소된 이동은 가지 않은 것이다.", "속도", "속도는 하루의 도달 거리로 낸다.",
           "도달 거리는 900을 넘지 않는다."),
    "ja": ("取り消した移動は進んでいない。", "速さ", "速さは一日の到達距離で出す。",
           "到達距離は900を超えない。"),
}  # fmt: skip


@pytest.mark.parametrize("lang", PASSING)
@pytest.mark.parametrize("made", ["the word", "of a memo's word"])
@pytest.mark.parametrize("used", ["own", "third", "both", "none"])
def test_rules_of_another_word_are_left_aside_first_and_whose_words_it_takes_is_the_same(
    reader, monkeypatch, lang, made, used
):
    """A definition of a few rules more than are read right kept its words for what other documents
    rule of their own other words (2026-12-29). Whose words a calculation is made of, which is
    who may be given it, is told of the rules it carries out, of whichever are given."""
    own, other, passing, third = PASSING[lang]
    (word, far), _, (twice, there_and_back), _ = TWO[lang]
    d = definition(word, meaning=far)
    records = [d]
    if made == "of a memo's word":  # the word itself is said by the memo alone
        records = [d := definition(twice, meaning=there_and_back)]
        [reach] = writes(reader, "manual", (word, far))
        reach.calculation = summed(reach)
        records.append(reach)
    for of in ("memo", "roster"):
        reader.documents.put_new(published(of))
    ruled(reader, "guide", {own: d.word}, d.meaning)
    ruled(reader, "memo", {passing: other})
    ruled(reader, "roster", {third: "Load"}, every=True)
    says = {"own": [own], "third": [third], "both": [own, third], "none": []}[used]

    def read(_client, _model, _snapshot, d, _others, _shown, rules, **_more):
        given.append([r.says for r in rules])
        return summed(d, carried=[n for n, r in enumerate(rules, 1) if r.says in says])

    monkeypatch.setattr(module.dc, "read", read)
    found = []
    for most, whole in ((3, True), (2, False)):
        given: list[list[str]] = []
        monkeypatch.setattr(module, "MOST_RULES", most)
        reader.files.items = {k: v for k, v in reader.files.items.items() if "/calc" not in k}
        [read_to] = reader(KNOWN, [d], registered(records))
        assert given == [[own, passing, third] if whole else [own, third]]
        found.append(read_to.calculation)
    every, fewer = found
    assert every.held is not None and fewer.held is not None
    of_memo = ["manual"] if made == "of a memo's word" else []
    assert fewer.taken_from == [*(["roster"] if third in says else []), *of_memo]
    assert fewer.words_from == of_memo
    for told in ("taken_from", "words_from", "rules_of", "rules_in", "in_it", "not_in_it"):
        assert getattr(every, told) == getattr(fewer, told), told
    # Another reading of the memo is one that may change it, though none of its rules is given.
    assert "memo" in fewer.rules_of
    monkeypatch.setattr(module, "MOST_RULES", 1)
    reader.files.items = {k: v for k, v in reader.files.items.items() if "/calc" not in k}
    [read_to] = reader(KNOWN, [d], registered(records))
    assert read_to.calculation == ReadCalculation(why="rules_many", detail=["2 rules"])


def test_a_document_defining_more_than_its_rules_are_asked_of_gives_those_of_the_word(
    reader, monkeypatch
):
    """A dictionary of thousands of words is asked nothing of what its rules bear on
    (core.documents.bearings.parts_of): a figure of it is not read as one of no rule."""
    monkeypatch.setattr("core.documents.bearings.MOST_CALLS", 0)
    rules = {"A move called off adds nothing to Reach.": "Reach", "Doors are blue.": "Door"}
    ruled(reader, "guide", rules)
    reader.files.items.pop(bearings_key("p", "guide", 1))
    given = rules_given(monkeypatch)
    reader(KNOWN, [definition("Reach")], InMemoryExpansionRepository())
    assert given == {"Reach": ["A move called off adds nothing to Reach."]}


def test_what_is_ruled_of_a_word_is_ruled_of_the_definition_whose_own_word_holds_it(
    reader, monkeypatch
):
    """ "The fleet's is worked out the same way", said of Fleet Reach, names no Reach: what a
    memo changes of Reach would be left out of it in silence."""
    records = InMemoryExpansionRepository()
    reader.documents.put_new(published("memo"))
    old = definition("Old way", "memo", "The old way.").model_copy(update={"candidate_id": "c1"})
    _keep_pending(records, "p", old)
    records.transact("p", {"CANDIDATE#c1": None}, {"CANDIDATE#c1": {"status": "open"}})
    fleet = definition("Fleet Reach", meaning="The fleet's is worked out the same way.")
    off = "A move called off adds nothing."
    ruled(reader, "guide", {off: "Reach", "Doors are blue.": "Door"})
    memo = "From 1 May the reach of a move called off is counted."
    ruled(reader, "memo", {memo: "Old way"}, "The old way of Reach.")
    asked = []

    def read(_client, _model, _snapshot, d, others, _shown, rules):
        asked.append((d.word, [o.word for o in others], [r.says for r in rules]))
        return ReadCalculation(held={"id": "fleet"})

    monkeypatch.setattr(module.dc, "read", read)
    # The memo says the word itself among what it defines.
    said = old.model_copy(update={"quotes": ["The old way of Reach."]})
    _keep_pending(records, "p", said)
    found, _ = reader(KNOWN, [fleet, definition("Reach")], records)
    reach = definition("Reach").meaning
    assert ("Fleet Reach", [], [reach, off, memo]) in asked
    assert found.calculation is not None and found.calculation.of_words == ["Reach"]
    assert found.calculation.rules_of == {"guide": 1, "memo": 1}
    # And the memo starts the reading of the guide for it.
    named = InMemoryExpansionRepository()
    for n, d in enumerate([fleet, said]):
        _keep_pending(named, "p", d.model_copy(update={"candidate_id": f"d{n}"}))
    assert counted_with(named, published("memo"), KNOWN, unplaced) == []
    reached = definition("Reach", "memo", "Every move.").model_copy(update={"candidate_id": "d9"})
    _keep_pending(named, "p", reached)
    assert counted_with(named, published("memo"), KNOWN, unplaced) == ["guide"]


CODED = snapshot([table("dw.moves", [column("state", "string", "dimension", values=["OK", "XX"])])])


def called(word: str, state: str, name: str, document: str = "guide") -> DocumentDefinition:
    """What a document says of the moves of one state: what it calls that code."""
    label = {"table": "dw.moves", "column": "state", "value": state, "label": name}
    structure = {"mapped": True, "table": "dw.moves", "code_labels": [label]}
    d = said(word, f"A move whose state is {state} was {name}.", structure=structure)
    return d.model_copy(update={"document_id": document, "candidate_id": f"{document}-{word}"})


def test_the_catalog_is_shown_with_the_names_the_document_gives_its_codes(reader, monkeypatch):
    seen = []

    def read(_client, _model, view, _d, _others, shown, _rules):
        seen.append((shown, view))
        return ReadCalculation(why="missing", detail=["-"])

    monkeypatch.setattr(module.dc, "read", read)
    names = called("Call off", "XX", "called off")
    reader(CODED, [definition("Reach"), names], InMemoryExpansionRepository())
    [(shown, view)] = seen
    assert "called off" in shown
    [state] = [c for c in view.tables[0].columns if c.name == "state"]
    assert state.value_labels["XX"].meaning == "called off"


def test_a_calculation_is_read_once_in_whatever_order_the_definitions_are_handed_over(
    reader, monkeypatch
):
    """A registration hands a document's definitions over as they were read, and its next step as
    they are kept; another document's come first where that one is read. The catalog named its
    codes in the order they came, and each calculation, kept by that text, was read again at
    every step (2026-12-27). It names them in one order, the same for every document; and what
    one place of a document says of a word twice is said in one order too."""
    reader.documents.put_new(published("manual"))
    seen: list[tuple[str, str]] = []

    def read(_client, _model, _view, d, _others, shown, _rules, headings=None):
        seen.append((d.word, shown))
        return ReadCalculation(why="open", lacks=[{"name": "-", "why": "other", "asks": "?"}])

    monkeypatch.setattr(module.dc, "read", read)
    guide = [definition("Reach"), definition("Reach", meaning="Reach is how far a move gets.")]
    guide += [called("Call off", "XX", "called off"), called("Clear", "OK", "cleared")]
    manual = [definition("Pace", "manual"), called("Undo", "XX", "undone", "manual")]
    records = registered([d for d in [*guide, *manual] if d.candidate_id])
    for these in (guide, manual, guide[::-1], manual[::-1]):
        reader(CODED, these, records)
    assert [word for word, _ in seen] == ["Reach", "Pace"]
    assert len({shown for _, shown in seen}) == 1


def kept(records: InMemoryExpansionRepository, prefix: str) -> list[dict[str, Any]]:
    return [row.data for row in records.page("p", prefix)[0]]


def test_the_calculations_read_after_the_registration_are_carried_onto_its_definitions(caplog):
    """What the rules bear on is read once the definitions are registered, and their
    calculations after it: onto the cards and the pending notes as they are by then."""
    records = InMemoryExpansionRepository()
    reach = definition("Reach").model_copy(update={"candidate_id": "c1"})
    pace = definition("Pace").model_copy(update={"candidate_id": "c2"})
    load = definition("Load").model_copy(update={"candidate_id": "c3", "metrics": ["load"]})
    theirs = definition("Load", "manual").model_copy(update={"metrics": ["load"]})
    for d in (reach, pace):
        _keep_pending(records, "p", d)
    card = _context(KNOWN, "case", [load, theirs])
    records.transact("p", {CONTEXT + "case": None}, {CONTEXT + "case": card})
    held = ReadCalculation.model_validate(
        {"held": {"id": "x", "figure": {"column": {"table": "dw.moves", "column": "distance"}}}}
    )
    open_ = ReadCalculation(why="open", detail=["which move is counted"])
    asked = []

    def calculations(current, definitions, given):
        assert current is KNOWN and given is records
        asked.append([d.word for d in definitions])
        by = {"Reach": held, "Pace": open_, "Load": held}
        return [d.model_copy(update={"calculation": by[d.word]}) for d in definitions]

    guide = published("guide")
    assert with_calculations(records, guide, KNOWN, calculations) == 3
    assert [sorted(a) for a in asked] == [["Load", "Pace", "Reach"]]
    notes = {n["definition"]["word"]: n for n in kept(records, PENDING)}
    assert notes["Reach"]["definition"]["calculation"]["held"]["id"] == "x"
    assert "calculation_diagnostic" not in notes["Reach"]
    # With what it is computed by, for the next analysis to keep it by (kept_definitions).
    assert list(notes["Reach"]["definition"]["read_from"]["columns"]) == ["dw.moves.distance"]
    # One not held stays its words, what is asked of it beside them.
    assert "calculation" not in notes["Pace"]["definition"]
    assert notes["Pace"]["calculation_diagnostic"] == open_.model_dump(mode="json")
    [now] = kept(records, CONTEXT)
    ours, other = now["definition"]["alternatives"]
    assert ours["calculation"]["held"]["id"] == "x" and "calculation" not in other
    assert {k: v for k, v in now.items() if k != "definition"} == {
        k: v for k, v in card.items() if k != "definition"
    }
    # Read the same again, nothing is written.
    assert with_calculations(records, guide, KNOWN, calculations) == 0


def test_a_definition_that_says_something_else_by_then_is_left_its_words():
    records = InMemoryExpansionRepository()
    reach = definition("Reach").model_copy(update={"candidate_id": "c1"})
    _keep_pending(records, "p", reach)
    held = ReadCalculation.model_validate(
        {"held": {"id": "x", "table": "dw.moves", "expression": {"column": "distance"}}}
    )

    def calculations(_current, definitions, _records):
        # Registered again while it was read.
        _keep_pending(records, "p", reach.model_copy(update={"formula": "distance * 2"}))
        return [d.model_copy(update={"calculation": held}) for d in definitions]

    assert with_calculations(records, published("guide"), KNOWN, calculations) == 0
    [note] = kept(records, PENDING)
    d = DocumentDefinition.model_validate(note["definition"], context=STORED)
    assert d.formula == "distance * 2" and d.calculation is None


def test_a_document_may_change_the_figures_that_say_its_words_or_whose_word_it_says():
    records = InMemoryExpansionRepository()
    for n, d in enumerate(
        [
            definition("Reach", "guide"),
            definition("Load", "manual", "The Span of the crate, twice."),
            definition("Pace", "notes"),
            # No figure: what it means is no computing.
            definition("Stop", "glossary", "A stop is where Reach ends.").model_copy(
                update={"kind": "definition"}
            ),
            definition("Span", "memo"),
            definition("Old way", "memo", "Reach was worked out by the old way."),
            # Built on a word of a third document's, which the memo says too.
            definition("Rest", "roster", "The Idle days of a crew over all its days."),
            definition("Idle", "terms", "A day of no move.").model_copy(
                update={"kind": "definition"}
            ),
            definition("New way", "memo", "From April an Idle day is one of no order."),
        ]
    ):
        _keep_pending(records, "p", d.model_copy(update={"candidate_id": f"c{n}"}))
    assert counted_with(records, published("memo"), KNOWN, unplaced) == [
        "guide",
        "manual",
        "roster",
    ]
    assert counted_with(records, published("notes"), KNOWN, unplaced) == []
    assert counted_with(records, published("nothing"), KNOWN, unplaced) == []


TARE = {"name": "The tare", "why": "other", "asks": "Is it taken off what a crate weighs?"}


@pytest.mark.parametrize(
    "read, again",
    [
        ({"why": "open", "lacks": [TARE]}, True),
        (
            {"why": "open", "lacks": [TARE | {"name": "Off", "asks": "Is the tare taken off?"}]},
            True,
        ),
        ({"why": "open", "lacks": [TARE | {"name": "What is taken off"}]}, False),
        # What another reading said on the way to nothing was not left for an answer.
        ({"why": "unread", "lacks": [TARE]}, False),
        (None, False),
    ],
)
def test_a_document_that_says_what_a_figure_asks_of_starts_its_reading(read, again):
    load = definition("Load", meaning="What the crates of a move weigh together.")
    load.calculation = None if read is None else ReadCalculation.model_validate(read)
    records = InMemoryExpansionRepository()
    for n, d in enumerate([load, definition("Tare", "memo", "A crate with nothing in it.")]):
        _keep_pending(records, "p", d.model_copy(update={"candidate_id": f"c{n}"}))
    found = counted_with(records, published("memo"), KNOWN, unplaced)
    assert found == (["guide"] if again else [])


def test_none_is_begun_past_the_time_a_publish_has_and_the_next_registration_goes_on(
    reader, monkeypatch
):
    now = [0.0]
    asked = []

    def read(_client, _model, _snapshot, d, _others, _shown, _rules):
        asked.append(d.word)
        now[0] += module.READ_FOR_S / 2
        return ReadCalculation(why="missing", detail=[d.word])

    monkeypatch.setattr(module, "READ_AT_ONCE", 1)
    monkeypatch.setattr(module.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(module.dc, "read", read)
    assert run(reader) == {w: [w] if w in WORDS[:2] else None for w in WORDS}
    assert run(reader) == {w: [w] if w in WORDS[:4] else None for w in WORDS}
    assert asked == WORDS[:4]


def test_the_calculations_are_read_within_the_time_the_invocation_has_left(reader, monkeypatch):
    """What the registration needs after them is kept: with no more than that and a reading's
    own time left none is begun, and the definitions are registered with their words."""
    asked = []

    def read(_client, _model, _snapshot, d, _others, _shown, _rules):
        asked.append(d.word)
        return ReadCalculation(why="missing", detail=[d.word])

    monkeypatch.setattr(module.dc, "read", read)
    reader.remaining_s = lambda: module.REGISTER_RESERVE_S + module.READING_S
    assert run(reader) == dict.fromkeys(WORDS) and asked == []
    reader.remaining_s = lambda: 900.0
    assert run(reader) == {w: [w] for w in WORDS}


def test_a_reading_not_back_in_time_is_let_go_and_those_read_are_kept(reader, monkeypatch):
    begun, released = threading.Event(), threading.Event()
    answered = []

    def read(_client, _model, _snapshot, d, _others, _shown, _rules):
        if d.word == WORDS[-1]:
            begun.set()
            released.wait(30)
        else:
            assert begun.wait(30)
        answered.append(d.word)
        return ReadCalculation(why="missing", detail=[d.word])

    monkeypatch.setattr(module, "READ_AT_ONCE", len(WORDS))
    monkeypatch.setattr(module.dc, "read", read)
    reader.remaining_s = lambda: (
        module.REGISTER_RESERVE_S + 0.01 if len(answered) == len(WORDS) - 1 else 900.0
    )
    try:
        assert run(reader) == {w: [w] if w != WORDS[-1] else None for w in WORDS}
        assert not released.is_set()
    finally:
        released.set()


def publishing(
    reader: CalculationReader, known: Any = KNOWN
) -> tuple[DocumentPipeline, InMemoryExpansionRepository]:
    """What follows the analysis of a document, no model asked but of the calculations."""
    artifacts, versions = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    publish_version(artifacts, versions, known, origin="t", applied="automatic", replaces=None)
    records = InMemoryExpansionRepository()
    registry = ExpansionRegistry(records, artifacts)

    def converse(**_: Any) -> Any:
        raise TimeoutError("only the calculations are read here")

    pipeline = DocumentPipeline(
        reader.documents,
        reader.files,
        artifacts,
        versions,
        "synthetic",
        query_factory=lambda *_: pytest.fail("This test must not query a source"),
        model_client=lambda: SimpleNamespace(converse=converse),
        expansion=ExpansionIntake(registry, "observe", InMemoryIdentifierRepository(), versions),
    )
    return pipeline, records


def noted(records: InMemoryExpansionRepository) -> list[DocumentDefinition]:
    """The definitions as they are registered."""
    notes = [n["definition"] for n in kept(records, PENDING)]
    return [DocumentDefinition.model_validate(n, context=STORED) for n in notes]


@pytest.mark.parametrize(
    ("other", "meaning", "stood"),
    [
        ("Old way", "Reach was worked out by the old way.", False),
        # It defines nothing of the figure: only its rule says the word.
        ("Depot", "A depot is where the moves end.", True),
    ],
)
def test_a_memo_published_after_a_guide_changes_the_guide_s_figure(
    reader, monkeypatch, other, meaning, stood
):
    """From the publication of one to that of the other: the guide's figure is held with its
    own rules, is used no more once the memo's definitions say its word, and is held again
    with both."""
    pipeline, records = publishing(reader)
    asked = []

    def read(_client, _model, _snapshot, d, _others, _shown, rules, **_):
        asked.append((d.word, [(r.says, r.of) for r in rules]))
        distance = {"expression": {"column": {"table": "dw.moves", "column": "distance"}}}
        made = {"table": "dw.moves", "aggregation": "sum", "label": d.word} | distance
        by = module.dc.document_id(d.document_id, d.word)
        held = {"id": by, "term": d.word, "kind": "measures", "table": "dw.moves", "words": "-"}
        return ReadCalculation(held=held | {"measures": [made], "whole": True, "figure": None})

    monkeypatch.setattr(module.dc, "read", read)

    def publish(document: str, rules: dict[str, str], meaning: str = "") -> None:
        ruled(reader, document, rules, meaning)
        analysis = load_analysis(reader.files, "p", document, 1)
        pipeline._after_publish(reader.documents.get("p", document), analysis)

    def figures() -> dict[str, DocumentDefinition]:
        return {d.word: d for d in noted(records)}

    off, may = "A move called off reaches nothing.", "From 1 May the reach is doubled."
    publish("guide", {off: "Reach"})
    first = figures()
    assert asked == [("Reach", [(off, "")])]
    assert module.dc.as_read(KNOWN, first["Reach"], list(first.values())) is not None
    asked.clear()
    reader.documents.put_new(published("memo").model_copy(update={"name": "Memo.pdf"}))
    publish("memo", {may: other}, meaning)
    now = figures()
    # The figure as it was is one read without the memo.
    held = module.dc.as_read(KNOWN, first["Reach"], list(now.values()))
    assert (held is not None) is stood
    assert ("Reach", [(off, ""), (may, "Memo.pdf")]) in asked
    again = now["Reach"].calculation
    assert again is not None and again.rules_of == {"guide": 1, "memo": 1}
    assert module.dc.as_read(KNOWN, now["Reach"], list(now.values())) is not None


# ---- a word a document says in several places -----------------------------------------


def places(
    reader: CalculationReader, *each: tuple[int, str, str], document: str = "guide"
) -> list[DocumentDefinition]:
    """The document as its analysis states it (segment, word, sentence), its own definitions."""
    statements = [
        DocumentStatement(
            id=f"s{i}",
            kind="metric",
            term=word,
            text=says,
            evidence=Evidence(segment=n, start=i, end=i + len(says), quote=says),
        )
        for i, (n, word, says) in enumerate(each)
    ]
    analysis = DocumentAnalysis(
        project_id="p",
        document_id=document,
        version=1,
        created_at=NOW,
        model="synthetic",
        prompt_version="1",
        statements=statements,
    )
    save_analysis(reader.files, analysis)
    return [
        definition(word, document, says).model_copy(
            update={
                "quotes": [says],
                "citations": [f"document:{document}#analysis-1/segment-{n}"],
                "candidate_id": f"c{i}",
            }
        )
        for i, (n, word, says) in enumerate(each)
    ]


FAR = "Reach is how far a move gets."
OFF = "A move called off is no part of Reach."
# What the case that a document works out comes to by its rule, and what it writes.
TWO_FIGURES = ExampleApart(by_rule="12", written="10")


def registered(definitions: list[DocumentDefinition], *decided: str) -> InMemoryExpansionRepository:
    """The definitions as candidates, those of `decided` turned down by someone."""
    records = InMemoryExpansionRepository()
    for d in definitions:
        _keep_pending(records, "p", d)
        key = f"CANDIDATE#{d.candidate_id}"
        status = "rejected" if d.candidate_id in decided else "open"
        records.transact("p", {key: None}, {key: {"status": status}})
    return records


def statements_given(monkeypatch, result: ReadCalculation | None = None) -> list[tuple]:
    """What each definition asked of a model was given of its word: its statements."""
    asked: list[tuple] = []

    def read(_client, _model, _snapshot, d, others, _shown, _rules, headings=None):
        asked.append(
            (d.word, [module.dc.own_words(p) for p in d.parts], [o.word for o in others], headings)
        )
        return result or ReadCalculation(
            held={"id": module.dc.document_id(d.document_id, d.word)},
            written_with={o.word: module.dc.says(o) for o in others},
        )

    monkeypatch.setattr(module.dc, "read", read)
    return asked


def test_a_word_said_in_several_places_is_read_once_and_every_place_keeps_it(reader, monkeypatch):
    # Listed as they were found, not as the document says them.
    off, far, pace = places(reader, (9, "Reach", OFF), (2, "Reach", FAR), (4, "Pace", "Pace."))
    asked = statements_given(monkeypatch)
    records = registered([off, far, pace])
    found = reader(KNOWN, [off, far, pace], records)
    asked.sort(key=str)
    assert asked == [("Pace", ["Pace."], [], None), ("Reach", [FAR, OFF], [], None)]
    of_reach = {d.calculation.held["id"] for d in found[:2]}
    assert of_reach == {module.dc.document_id("guide", "Reach")}
    assert [d.candidate_id for d in found] == ["c0", "c1", "c2"]


def headed(reader: CalculationReader, document: str, titles: dict[int, str]) -> None:
    """What the segments of a document stand under, as it was prepared."""
    items = [OutlineItem(index=n, title=title, kind="section") for n, title in titles.items()]
    outline = Outline(document_id=document, items=items)
    page = load_analysis(reader.files, "p", document, 1)
    assert page is not None
    key = outline_key("p", document, page.content_version)
    reader.files.put_json(key, outline.model_dump_json())


def analysed_again(
    reader: CalculationReader, given: list[DocumentDefinition], version: int
) -> list[DocumentDefinition]:
    """The definitions as another analysis of the same document finds them again."""
    reader.documents.put(published("guide").model_copy(update={"analysis_version": version}))
    analysis = load_analysis(reader.files, "p", "guide", 1)
    assert analysis is not None
    save_analysis(reader.files, analysis.model_copy(update={"version": version}))
    on = DocumentBearings.model_validate_json(reader.files.get_json(bearings_key("p", "guide", 1)))
    again = on.model_copy(update={"analysis_version": version})
    reader.files.put_json(bearings_key("p", "guide", version), again.model_dump_json())
    now = f"#analysis-{version}/"
    cited = [[c.replace("#analysis-1/", now) for c in d.citations] for d in given]
    return [d.model_copy(update={"citations": c}) for d, c in zip(given, cited, strict=True)]


# A figure, how it is said twice, what is no part of some figures alone, and where each stands.
SOME_ALONE = {
    "en": (
        ("Reach", FAR, "Reach is told in full."),
        "A scribble is not counted in the figures of section 5.",
        ("3. How far", "5. Lanterns", "8. Scribbles"),
    ),
    "ko": (
        ("도달거리", "도달거리는 이동이 나아간 거리이다.", "도달거리는 모두 적는다."),
        "낙서는 5절의 수에 넣지 않는다.",
        ("3. 어디까지", "5. 등불", "8. 낙서"),
    ),
    "ja": (
        ("到達距離", "到達距離は移動が進んだ距離である。", "到達距離はすべて書く。"),
        "落書きは第5節の数に入れない。",
        ("3. どこまで", "5. 灯り", "8. 落書き"),
    ),
}


@pytest.mark.parametrize("lang", SOME_ALONE)
def test_a_definition_and_the_rules_of_its_document_are_given_with_what_they_stand_under(
    reader, monkeypatch, lang
):
    """2026-12-29: what a page leaves out of the figures of two of its sections was left out of a
    word that stands in another: a reading was told of neither where it stands."""
    (word, says, more), rule, (far, lanterns, scribbles) = SOME_ALONE[lang]
    given: list[tuple[list[str], list[tuple[str, str]]]] = []

    def read(_client, _model, _snapshot, d, _others, _shown, rules, headings=None):
        at = module.dc.headings_of(d, headings or {})
        given.append((at, [(r.at, r.of) for r in rules]))
        return ReadCalculation(why="missing", detail=[d.word])

    monkeypatch.setattr(module.dc, "read", read)

    def stands(*segments: int) -> list[DocumentDefinition]:
        """The document with the word said in each of them, and the rule, of all it says, in the
        eighth."""
        ruled(reader, "guide", {rule: word}, every=True)
        said = zip(segments, (says, more), strict=False)
        found = places(reader, *((n, word, x) for n, x in said))
        page = load_analysis(reader.files, "p", "guide", 1)
        assert page is not None
        at = Evidence(segment=8, start=0, end=len(rule), quote=rule)
        page.statements.append(
            DocumentStatement(id="r0", kind="rule", term="", text=rule, evidence=at)
        )
        save_analysis(reader.files, page)
        return found

    def asked(definitions: list[DocumentDefinition]) -> list[tuple[list[str], list[Any]]]:
        given.clear()
        reader(KNOWN, definitions, registered(definitions))
        return [*given]

    titles = {3: far, 5: lanterns, 8: scribbles}
    # Another document's section 8 is none of this one's.
    reader.documents.put_new(published("memo"))
    ruled(reader, "memo", {f"{word}: {rule}": "Scribble"})
    headed(reader, "memo", {0: lanterns})
    its = [(scribbles, ""), ("", "Guide.pdf")]
    once = stands(3)
    headed(reader, "guide", titles)
    assert asked(once) == [([far], its)]
    # Asked again of nothing, by the next analysis of the same page either; and where it, or the
    # rule, stands elsewhere now, of all.
    assert asked(once) == [] == asked(analysed_again(reader, once, 2))
    reader.documents.put(published("guide"))
    headed(reader, "guide", titles | {4: lanterns})
    assert asked(once) == []
    headed(reader, "guide", titles | {3: lanterns})
    assert asked(once) == [([lanterns], its)]
    headed(reader, "guide", titles | {8: far})
    assert asked(once) == [([far], [(far, ""), its[1]])]
    # Said in two places, it is of both.
    headed(reader, "guide", titles)
    twice = stands(3, 5)
    assert asked(twice) == [([far, lanterns], its)]
    assert asked(twice) == [] == asked(analysed_again(reader, twice, 3))


# A figure, a paragraph that says first of which figures it is and then its rule, what an analysis
# says of the second sentence alone, and what another document says before that rule.
OF_SOME = {
    "en": (
        ("Reach", FAR),
        ("What follows is for the figures of section 5 alone. ", "A scribble is not counted."),
        "Scribbles are never counted.",
        "The wardens alone are told this. ",
    ),
    "ko": (
        ("도달거리", "도달거리는 이동이 나아간 거리이다."),
        ("이 단락은 5절의 수에만 쓴다. ", "낙서는 수에 넣지 않는다."),
        "낙서는 어느 수에도 넣지 않는다.",
        "산장지기에게만 알린다. ",
    ),
    "ja": (
        ("到達距離", "到達距離は移動が進んだ距離である。"),
        ("この段落は第5節の数だけのものである。", "落書きは数に入れない。"),
        "落書きはどの数にも入れない。",
        "番人だけに知らせる。",
    ),
}


@pytest.mark.parametrize("lang", OF_SOME)
def test_a_rule_is_given_from_where_its_paragraph_begins_and_another_document_s_as_quoted(
    reader, monkeypatch, lang
):
    """2026-12-29: which figures a rule is of stood in the sentence before the one an analysis
    quoted, and what it said of that one was of all. What another document says around a rule of
    it is given to nobody: who may see that document is not who may see this one."""
    (word, says), (first, rule), told, apart = OF_SOME[lang]
    given: list[dict[str, Any]] = []

    def read(_client, _model, _snapshot, d, others, _shown, rules, headings=None):
        given.append(module.dc._given(d, others, rules, headings or {}))
        return summed(d, rules=[{"n": n, "use": "unchanged"} for n in range(1, len(rules) + 1)])

    monkeypatch.setattr(module.dc, "read", read)

    def paged(document: str, before: str, text: str, words: dict[str, str]) -> list[Any]:
        """The document with a page of the rule after `before`, that its analysis tells as `text`
        and of all the document says."""
        found = written(reader, document, [says, f"{before}{rule}"], words)
        page = load_analysis(reader.files, "p", document, 1)
        assert page is not None
        at = Evidence(segment=1, start=len(before), end=len(before) + len(rule), quote=rule)
        page.statements.append(
            DocumentStatement(id="r0", kind="rule", term="", text=text, evidence=at)
        )
        save_analysis(reader.files, page)
        on = DocumentBearings(
            project_id="p",
            document_id=document,
            analysis_version=1,
            model="synthetic",
            created_at=NOW,
            bearings=[Bearing(statement="r0", on=[], every=True, role="counts")],
        )
        reader.files.put_json(bearings_key("p", document, 1), on.model_dump_json())
        return found

    reader.documents.put_new(published("memo"))
    paged("memo", apart, f"{word}: {told}", {})
    figure = paged("guide", first, told, {word: says})

    def asked() -> list[dict[str, Any]]:
        given.clear()
        reader(KNOWN, figure, registered(figure))
        return [rule for each in given for rule in each["rules"]]

    theirs = {"n": 2, "says": f"{word}: {told}", "quote": rule, "document": "Guide.pdf"}
    assert asked() == [{"n": 1, "says": told, "quote": first + rule}, theirs]
    # Nothing that is kept of the reading says it either, nor what stands before this one's.
    kept = [str(json.loads(v[-1])) for k, v in reader.files.items.items() if "/calcul" in k]
    assert kept and all(x.strip() not in each for each in kept for x in (first, apart))
    # What stands before the rule there makes no other reading, and what does here one.
    paged("memo", f"{apart}{apart}", f"{word}: {told}", {})
    assert asked() == []
    paged("guide", f"{first}{first}", told, {word: says})
    assert asked() == [{"n": 1, "says": told, "quote": first * 2 + rule}, theirs]


def test_what_is_open_of_it_is_asked_once_and_the_next_registration_asks_no_model(
    reader, monkeypatch
):
    given = places(reader, (2, "Reach", FAR), (9, "Reach", OFF))
    open_ = ReadCalculation(why="open", detail=["how far"])
    asked = statements_given(monkeypatch, open_)
    first, second = reader(KNOWN, given, registered(given))
    assert first.calculation == open_
    assert second.calculation is not None and second.calculation.why == "read_together"
    assert second.calculation.held is None and not second.calculation.lacks
    again = reader(KNOWN, given, registered(given))
    assert [d.calculation for d in again] == [first.calculation, second.calculation]
    assert len(asked) == 1
    # One of them says something else: the word is read again.
    now = [given[0], given[1].model_copy(update={"quotes": ["Reach counts every move."]})]
    reader(KNOWN, now, registered(now))
    assert [a[1] for a in asked[1:]] == [[FAR, "Reach counts every move."]]


def test_a_statement_someone_turned_down_is_no_part_of_it(reader, monkeypatch):
    given = places(reader, (2, "Reach", FAR), (9, "Reach", OFF))
    asked = statements_given(monkeypatch)
    records = registered(given, "c1")
    far, off = reader(KNOWN, given, records)
    assert [a[1] for a in asked] == [[FAR]]
    assert far.calculation.held is not None and off.calculation is None
    # Nor when the document is analysed again: its statements are no candidates yet.
    again = [d.model_copy(update={"candidate_id": ""}) for d in given]
    far, off = reader(KNOWN, again, records)
    assert [a[1] for a in asked] == [[FAR], [FAR]]
    assert far.calculation.held is not None and off.calculation is None


def test_a_word_against_itself_holds_nothing_of_what_is_built_on_it(reader, monkeypatch):
    given = places(
        reader,
        (2, "Reach", FAR),
        (9, "Reach", OFF),
        (3, "Span", "Span is Reach, there and back."),
    )

    def read(_client, _model, _snapshot, d, others, _shown, _rules, headings=None):
        if d.word == "Reach":
            return ReadCalculation(why=module.APART)
        assert [len(o.parts) for o in others] == [2]
        return ReadCalculation(held={"id": "span"})

    monkeypatch.setattr(module.dc, "read", read)
    reach, _, span = reader(KNOWN, given, registered(given))
    assert reach.calculation.why == module.APART
    assert (span.calculation.held, span.calculation.why) == (None, "ambiguous_dependency")
    assert span.calculation.detail == ["Reach"]


@pytest.mark.parametrize("at", [0, 1])
def test_a_word_its_document_works_out_otherwise_than_it_rules_is_asked_of_its_owner(
    reader, monkeypatch, at
):
    """No model is asked what is computed of it, whichever of its statements says so."""
    given = places(
        reader,
        (2, "Reach", FAR),
        (9, "Reach", OFF),
        (3, "Span", "Span is Reach, there and back."),
        (4, "Pace", "Pace is how fast it goes."),
    )
    given[at] = given[at].model_copy(update={"example_apart": TWO_FIGURES})
    asked = statements_given(monkeypatch)
    first, second, span, pace = reader(KNOWN, given, registered(given))
    assert sorted(word for word, *_ in asked) == ["Pace", "Span"]
    lack = CalculationLack(name="Reach", why="other")
    assert first.calculation == ReadCalculation(why=module.APART, lacks=[lack])
    assert second.calculation.why == "read_together"
    assert span.calculation == ReadCalculation(why="ambiguous_dependency", detail=["Reach"])
    assert pace.calculation.held is not None
    # Its document says one thing of it again: it is read.
    given[at] = given[at].model_copy(update={"example_apart": None})
    found = reader(KNOWN, given, registered(given))
    assert "Reach" in {word for word, *_ in asked}
    assert all(d.calculation.held for d in found)


@pytest.mark.parametrize("apart", [False, True])
def test_nothing_is_made_of_a_word_another_document_works_out_otherwise(reader, monkeypatch, apart):
    [span] = places(reader, (3, "Span", "Span is Reach, there and back."))
    [reach] = writes(reader, "manual", ("Reach", FAR))
    if apart:
        reach = reach.model_copy(update={"example_apart": TWO_FIGURES})
    asked = statements_given(monkeypatch)
    [found] = reader(KNOWN, [span], registered([span, reach]))
    assert [(word, others) for word, _, others, _ in asked] == [("Span", ["Reach"])]
    if apart:
        assert found.calculation == ReadCalculation(why="ambiguous_dependency", detail=["Reach"])
    else:
        assert found.calculation.held is not None


def test_a_word_two_documents_write_the_same_of_is_one_and_otherwise_none(reader, monkeypatch):
    [span] = places(reader, (3, "Span", "Span is Reach, there and back."))
    for document in ("manual", "memo"):
        reader.documents.put_new(published(document))
        ruled(reader, document, {})
    asked = statements_given(monkeypatch)

    def read_with(says: str) -> ReadCalculation:
        records = InMemoryExpansionRepository()
        for document, words in (("manual", FAR), ("memo", says)):
            d = definition("Reach", document, words).model_copy(
                update={"quotes": [words], "candidate_id": document}
            )
            _keep_pending(records, "p", d)
            key = f"CANDIDATE#{document}"
            records.transact("p", {key: None}, {key: {"status": "open"}})
        [found] = reader(KNOWN, [span], records)
        assert found.calculation is not None
        return found.calculation

    assert read_with(FAR).held is not None
    apart = read_with("Reach is what the clerk says.")
    assert (apart.held, apart.why, apart.detail) == (None, "ambiguous_dependency", ["Reach"])
    assert [(a[0], a[2]) for a in asked] == [("Span", ["Reach"])]


# ---- a word another document defines too -----------------------------------------------

# A figure as a handbook makes it, as a memo words it, one made of it, and what a memo says of it
# that makes nothing.
TWO = {
    "en": (
        ("Reach", "Reach is how far a move gets."),
        "The distance of a move is its Reach.",
        ("Span", "Span is Reach, there and back."),
        "The yard calls Reach the haul.",
    ),
    "ko": (
        ("도달 거리", "도달 거리는 한 번의 이동이 간 거리이다."),
        "이동마다 간 거리를 도달 거리로 본다.",
        ("왕복 거리", "왕복 거리는 도달 거리의 두 배이다."),
        "현장에서는 도달 거리를 뻗기라고 부른다.",
    ),
    "ja": (
        ("到達距離", "到達距離は一回の移動で進んだ距離である。"),
        "移動ごとに進んだ距離を到達距離とする。",
        ("往復距離", "往復距離は到達距離の2倍である。"),
        "現場では到達距離を伸びと呼ぶ。",
    ),
}


def writes(
    reader: CalculationReader, document: str, *each: tuple[str, str]
) -> list[DocumentDefinition]:
    """A document of these words, each in a sentence of its own, as candidates."""
    if reader.documents.get("p", document) is None:
        reader.documents.put_new(published(document))
    found = places(reader, *((n, *one) for n, one in enumerate(each)), document=document)
    return [d.model_copy(update={"candidate_id": f"{document}-{d.word}"}) for d in found]


def read_as_sums(monkeypatch, column: str = "distance") -> list[tuple[str, str, dict]]:
    """Every definition is read as the sum of `column`: whose, which, and what it was given of
    the others, each by the documents that say it."""
    asked: list[tuple[str, str, dict]] = []

    def read(_client, _model, _snapshot, d, others, *_, **__):
        of = {o.word: sorted({p.document_id for p in o.parts}) for o in others}
        asked.append((d.document_id, d.word, of))
        return summed(d, column)

    monkeypatch.setattr(module.dc, "read", read)
    return asked


@pytest.mark.parametrize("lang", TWO)
@pytest.mark.parametrize(
    ("theirs", "is_one"),
    [
        (summed, True),
        # It was found to differ from what this one was before, and from what the roster was: what
        # each is now is told of what each holds.
        (lambda d: summed(d, otherwise=["guide"]), True),
        (lambda d: summed(d, otherwise=["guide", "roster"]), True),
        (lambda d: summed(d, "climb", otherwise=["guide", "roster"]), False),
        (lambda d: summed(d, "climb"), False),
        (lambda d: ReadCalculation(why="open"), False),
        (lambda d: None, False),
    ],
)
def test_what_is_made_of_a_word_several_documents_define_waits_for_what_each_is_read_to(
    reader, monkeypatch, lang, theirs, is_one
):
    """2026-12-27: a memo that worded a handbook's rate in its own way, to the same figure, left
    everything the handbook makes of the rate unread."""
    (word, far), near, (made, twice), _ = TWO[lang]
    ours = writes(reader, "guide", (made, twice), (word, far))
    [memo], [roster] = (writes(reader, of, (word, near)) for of in ("memo", "roster"))
    memo.calculation, roster.calculation = theirs(memo), summed(roster)
    asked = read_as_sums(monkeypatch)
    span, reach = reader(HILLS, ours, registered([*ours, memo, roster]))
    assert reach.calculation is not None and reach.calculation.held is not None
    first = ("guide", word, {})
    if is_one:
        # Read once each is known, with what they all say of it as one definition.
        assert asked == [first, ("guide", made, {word: ["guide", "memo", "roster"]})]
        assert span.calculation is not None and span.calculation.held is not None
    else:
        assert asked == [first]
        assert span.calculation == ReadCalculation(why="ambiguous_dependency", detail=[word])
    assert reader.apart is not is_one


@pytest.mark.parametrize("lang", TWO)
@pytest.mark.parametrize("column", ["distance", "climb"])
def test_two_documents_found_apart_are_one_once_the_other_is_read_to_the_same(
    reader, monkeypatch, lang, column
):
    """A guide is read while a memo's figure of its word is another still, and keeps that it is.
    The memo is read after it, by what both say: nothing read the guide again for that, and
    neither was used, in a question by the word or in what is made of it (2026-12-29)."""
    (word, far), near, (made, twice), _ = TWO[lang]
    ours = writes(reader, "guide", (made, twice), (word, far))
    [memo] = writes(reader, "memo", (word, near))
    memo.calculation = summed(memo, "climb")
    asked = read_as_sums(monkeypatch)
    span, reach = reader(HILLS, ours, registered([*ours, memo]))
    assert asked == [("guide", word, {})] and reach.calculation.otherwise == ["memo"]
    memo.calculation = None
    read_as_sums(monkeypatch, column)
    [memo] = reader(HILLS, [memo], registered([span, reach, memo]))
    is_one = column == "distance"
    assert memo.calculation.otherwise == ([] if is_one else ["guide"])
    each = [span, reach, memo]
    assert [module.dc.as_read(HILLS, d, each) is not None for d in (reach, memo)] == [is_one] * 2
    asked = read_as_sums(monkeypatch)
    span, reach = reader(HILLS, [span, reach], registered(each))
    assert asked == [("guide", made, {word: ["guide", "memo"]})] * is_one
    assert (span.calculation.held is not None) is is_one and reader.apart is not is_one


def test_each_is_read_once_what_it_is_made_of_is_known(reader, monkeypatch):
    """A trip of two spans, a span of two reaches: the memo defines the last two as well."""
    trip, *more = writes(
        reader,
        "guide",
        ("Trip", "Trip is a Span, done twice."),
        ("Span", "Span is Reach, there and back."),
        ("Reach", FAR),
        ("Pace", "Pace is how fast it goes."),
    )
    theirs = writes(
        reader, "memo", ("Span", "Reach both ways is the Span."), ("Reach", "Reach: a move.")
    )
    for d in theirs:
        d.calculation = summed(d)
    asked = read_as_sums(monkeypatch)
    ours = [trip, *more]
    found = reader(HILLS, ours, registered([*ours, *theirs]))
    assert sorted(word for _, word, _ in asked[:2]) == ["Pace", "Reach"]
    both = ["guide", "memo"]
    assert asked[2:] == [
        ("guide", "Span", {"Reach": both}),
        ("guide", "Trip", {"Span": both, "Reach": both}),
    ]
    assert all(d.calculation and d.calculation.held for d in found) and not reader.apart
    # One it cannot tell leaves what is made of it, and nothing else.
    theirs[0].calculation = summed(theirs[0], "climb")
    asked.clear()
    found = reader(HILLS, ours, registered([*ours, *theirs]))
    assert [bool(d.calculation.held) for d in found] == [False, True, True, True]
    assert found[0].calculation.detail == ["Span"] and reader.apart and asked == []


@pytest.mark.parametrize("lang", TWO)
@pytest.mark.parametrize("kind", ["remark", "rule"])
def test_what_defines_no_word_is_no_second_definition_of_one(reader, monkeypatch, lang, kind):
    """A memo that says what the yard calls the figure, or puts more rows in its class."""
    (word, far), _, (made, twice), beside = TWO[lang]
    ours = writes(reader, "guide", (made, twice), (word, far))
    [memo] = writes(reader, "memo", (word, beside))
    part = {"mapped": False, "left_out": [{"words": beside, "what": "remark"}]}
    if kind == "rule":
        part = left("condition") | {"assigns": word}
    asked = read_as_sums(monkeypatch)
    told = memo.model_copy(update={"kind": "definition", "partial": part})
    span, reach = reader(HILLS, ours, registered([*ours, told]))
    assert sorted(asked) == sorted(
        [("guide", word, {}), ("guide", made, {word: ["guide"]})], key=str
    )
    assert span.calculation.held and reach.calculation.held and not reader.apart
    # Not read yet, what it says is not known.
    asked.clear()
    span, _ = reader(HILLS, ours, registered([*ours, memo]))
    assert span.calculation.why == "ambiguous_dependency" and reader.apart and asked == []


@pytest.mark.parametrize("column", ["distance", "climb"])
def test_a_document_is_read_once_more_when_those_that_define_its_word_were_read_with_it(
    reader, monkeypatch, column
):
    """The memo is there first. What it says of Reach is to be read with the rules of the guide,
    which is published now, before what the guide makes of Reach is known to be of one thing."""
    pipeline, records = publishing(reader, HILLS)
    asked: list[tuple[str, str, dict]] = []

    def read(_client, _model, _snapshot, d, others, *_, **__):
        of = {o.word: sorted({p.document_id for p in o.parts}) for o in others}
        asked.append((d.document_id, d.word, of))
        return summed(d, column if d.document_id == "memo" else "distance")

    monkeypatch.setattr(module.dc, "read", read)
    for document, each in (
        ("memo", [("Reach", "Reach: the distance of a move.")]),
        ("guide", [("Span", "Span is Reach, there and back."), ("Reach", FAR)]),
    ):
        writes(reader, document, *each)
        analysis = load_analysis(reader.files, "p", document, 1)
        pipeline._after_publish(reader.documents.get("p", document), analysis)
    found = {(d.document_id, d.word): d for d in noted(records)}
    span, every = found["guide", "Span"], list(found.values())
    of_each = [("memo", "Reach", {}), ("guide", "Reach", {})]
    if column == "distance":
        assert asked == [*of_each, ("guide", "Span", {"Reach": ["guide", "memo"]})]
        assert module.dc.as_read(HILLS, span, every) is not None
    else:
        assert asked == of_each and span.calculation is None


# ---- read in the whole passage of the document ----------------------------------------


def written(
    reader: CalculationReader, document: str, pages: list[str], quotes: dict[str, str]
) -> list[DocumentDefinition]:
    """A document of these pages, its analysis quoting a sentence of each word (`quotes`):
    its definitions, each by that sentence and in words of the analysis's own."""
    statements, found = [], []
    for word, quote in quotes.items():
        at = next(n for n, page in enumerate(pages) if quote in page)
        start = pages[at].index(quote)
        evidence = Evidence(segment=at, start=start, end=start + len(quote), quote=quote)
        meaning = f"{word}, in the analysis's words."
        statements.append(
            DocumentStatement(id=word, kind="metric", term=word, text=meaning, evidence=evidence)
        )
        found.append(definition(word, document, meaning).model_copy(update={"quotes": [quote]}))
    for n, page in enumerate(pages):
        save_segment(reader.files, "p", document, Segment(index=n, kind="page", text=page))
    analysis = DocumentAnalysis(
        project_id="p",
        document_id=document,
        version=1,
        created_at=NOW,
        model="synthetic",
        prompt_version="1",
        statements=statements,
    )
    save_analysis(reader.files, analysis)
    bearings = DocumentBearings(
        project_id="p", document_id=document, analysis_version=1, model="synthetic", created_at=NOW
    )
    reader.files.put_json(bearings_key("p", document, 1), bearings.model_dump_json())
    return found


REACH = "Reach\nShows how far a truck gets.\nThe Pace of its moves, times 8."
PACE = "Pace\nShows how fast it is.\nDistance over hours, the Wait left out."
WAIT = "Wait\nShows what is lost.\nHours at a gate."
SHOWN = {
    "Reach": "Shows how far a truck gets.",
    "Pace": "Shows how fast it is.",
    "Wait": "Shows what is lost.",
}


def words_given(monkeypatch) -> dict[str, tuple[str, dict[str, str], list[str]]]:
    """What a model is given of each definition: its words, those of the others, the rules."""
    given = {}

    def read(_client, _model, _snapshot, d, others, _shown, rules):
        words = {o.word: module.dc.own_words(o) for o in others}
        given[d.word] = (module.dc.own_words(d), words, [r.says for r in rules])
        return ReadCalculation(why="missing", detail=[d.word])

    monkeypatch.setattr(module.dc, "read", read)
    return given


def test_a_definition_is_read_in_its_whole_passage_with_those_the_passage_names(
    reader, monkeypatch
):
    """2026-12-25: a sentence quoted of it said what it is for; how it is computed, and by
    which other definitions, stood in the next."""
    given = words_given(monkeypatch)
    found = written(reader, "guide", [f"{REACH}\n\n{PACE}", WAIT], SHOWN)
    records = InMemoryExpansionRepository()
    kept = reader(KNOWN, found, records)
    # What the analysis says of a word is no rule beside the passage it was read from.
    assert given == {
        "Reach": (REACH, {"Pace": PACE, "Wait": WAIT}, []),
        "Pace": (PACE, {"Wait": WAIT}, []),
        "Wait": (WAIT, {}, []),
    }
    # The passage is not kept with the definition, and another one is read again.
    assert [d.model_copy(update={"calculation": None}) for d in kept] == found
    given.clear()
    reader(KNOWN, written(reader, "guide", [f"{REACH}\n\n{PACE}", WAIT], SHOWN), records)
    assert given == {}
    slower = PACE.replace("hours", "days")
    reader(KNOWN, written(reader, "guide", [f"{REACH}\n\n{slower}", WAIT], SHOWN), records)
    assert given.keys() == {"Reach", "Pace"}


def test_a_passage_that_is_not_the_word_s_leaves_it_its_quotes_and_its_rule(reader, monkeypatch):
    given = words_given(monkeypatch)
    page = f"{SHOWN['Reach']} {SHOWN['Pace']}"  # one paragraph of two words
    found = written(reader, "guide", [page], {w: SHOWN[w] for w in ("Reach", "Pace")})
    reader(KNOWN, found, InMemoryExpansionRepository())
    assert given == {
        w: (SHOWN[w], {}, [f"{w}, in the analysis's words."]) for w in ("Reach", "Pace")
    }


def test_the_passages_of_another_document_s_definition_are_read_only_where_it_is_named(
    reader, monkeypatch
):
    given = words_given(monkeypatch)
    records = InMemoryExpansionRepository()
    reader.documents.put_new(published("manual"))
    pages = [PACE, "Load\nShows how full it is.\nTons over room."]
    theirs = written(
        reader, "manual", pages, {"Pace": SHOWN["Pace"], "Load": "Shows how full it is."}
    )
    for n, d in enumerate(theirs):
        _keep_pending(records, "p", d.model_copy(update={"candidate_id": f"c{n}"}))
        records.transact("p", {f"CANDIDATE#c{n}": None}, {f"CANDIDATE#c{n}": {"status": "open"}})
    found = written(reader, "guide", [REACH], {"Reach": SHOWN["Reach"]})
    opened = []
    get = reader.files.get_json
    monkeypatch.setattr(reader.files, "get_json", lambda key: opened.append(key) or get(key))
    reader(KNOWN, found, records)
    assert given == {"Reach": (REACH, {"Pace": PACE}, [])}
    pages_read = [key for key in opened if "/segments/" in key]
    assert len(pages_read) == 2 and sum("manual" in key for key in pages_read) == 1


def test_a_document_that_defines_a_word_of_a_passage_starts_its_reading_again(reader):
    """The figure's quote names nothing; its passage, a word the later document defines."""
    records = InMemoryExpansionRepository()
    figure = written(reader, "guide", [REACH], {"Reach": SHOWN["Reach"]})
    reader.documents.put_new(published("memo"))
    memo = written(reader, "memo", [PACE], {"Pace": SHOWN["Pace"]})
    for n, d in enumerate([*figure, *memo]):
        _keep_pending(records, "p", d.model_copy(update={"candidate_id": f"c{n}"}))
    place = Passages(reader.files, reader.documents, "p").place
    assert counted_with(records, published("memo"), KNOWN, place) == ["guide"]
    assert counted_with(records, published("memo"), KNOWN, unplaced) == []
    # Of one a quote names already, no passage is looked for.
    named = definition("Drift", "roster").model_copy(
        update={"quotes": ["The Pace of a drift."], "candidate_id": "c9"}
    )
    _keep_pending(records, "p", named)
    asked: list[str] = []
    found = counted_with(
        records, published("memo"), KNOWN, lambda of: asked.extend(d.word for d in of)
    )
    assert found == ["roster"] and asked == ["Reach"]


def test_a_definition_whose_document_is_gone_or_unreadable_has_no_passage(reader):
    (reach,) = written(reader, "guide", [REACH], {"Reach": SHOWN["Reach"]})
    passages = Passages(reader.files, reader.documents, "p")
    away = [
        reach.model_copy(update={"document_id": "gone"}),
        reach.model_copy(update={"quotes": ["No sentence of it."]}),
        reach.model_copy(update={"word": "Pace"}),
        reach.model_copy(update={"quotes": []}),
    ]
    for d in (*away, reach):
        d._passage = None
    assert passages.place([*away, reach]) and not passages.place([*away, reach])
    assert [d._passage for d in away] == [""] * 4 and reach._passage == REACH
    # Its page not kept: its quotes, as before.
    reader.documents.put_new(published("lost"))
    lost = written(reader, "lost", [REACH], {"Reach": SHOWN["Reach"]})
    lost_files = InMemoryDocumentFiles()
    save_analysis(lost_files, load_analysis(reader.files, "p", "lost", 1))
    assert Passages(lost_files, reader.documents, "p").place(lost)
    assert [d._passage for d in lost] == [""]
    unread = published("unread").model_copy(update={"analysis_version": None})
    reader.documents.put_new(unread)
    assert passages.analysis("unread") is None


def held_over(d: DocumentDefinition, limit: str, **more: Any) -> ReadCalculation:
    """What `d` was read as: the moves longer than `limit`."""
    over = {"table": "dw.moves", "column": "distance", "op": ">", "value": limit}
    of = {"id": module.dc.document_id(d.document_id, d.word), "term": d.word, "words": "-"}
    whole = {**of, "kind": "condition", "table": "dw.moves", "condition": over, "whole": True}
    return ReadCalculation(**{"held": whole, "checks": module.dc.CHECKS, **more})


def asking(why: str, asks: str = "Of which kind of move?") -> ReadCalculation:
    return ReadCalculation(why="open", lacks=[{"name": "-", "why": why, "asks": asks}])


FAR_MOVES = {
    "en": ("Far move", "A move over 5 far. 9 is a day's drive.", "Is 9 a limit of it too?"),
    "ko": ("먼 이동", "5를 넘게 간 이동. 9는 하루 운전 거리다.", "9도 그 기준입니까?"),
    "ja": ("遠い移動", "5を超えて動いた移動。9は一日の運転だ。", "9も基準ですか。"),
}


@pytest.mark.parametrize("lang", FAR_MOVES)
@pytest.mark.parametrize(
    ("after", "stands"),
    [
        (asking("no_column"), True),
        (asking("other"), True),
        (asking("no_numbers_given"), True),
        # What the words do not say, whoever reads them: the first took one for granted.
        (asking("which_join"), False),
        (asking("which_rows"), False),
        # Lost by how it was written, or by two readings that part.
        (ReadCalculation(why="number_unused", detail=["-"]), True),
        (ReadCalculation(why="readings_apart"), True),
        # The document says one thing two ways, or a rule no SQL writes.
        (ReadCalculation(why="statements_apart"), False),
        (ReadCalculation(why="unwritten"), False),
    ],
)
def test_what_was_held_stands_over_a_later_reading_that_holds_nothing(
    reader, monkeypatch, lang, after, stands
):
    """2026-12-26: four definitions were read, held to their words, and let go when another
    document was published and the words were read once more."""
    word, says, number = FAR_MOVES[lang]
    d = said(word, says, partial=left("condition"), candidate_id="c1")
    clause = says.split(".")[1] if lang == "en" else says.split("。" if lang == "ja" else ". ")[1]
    before = held_over(d, "5", left_out=[clause])
    monkeypatch.setattr(module.dc, "read", lambda *_a, **_k: after)
    given = d.model_copy(update={"calculation": before})
    for _ in range(2):  # and read from what was kept of that reading
        [found] = reader(KNOWN, [given], registered([given]))
        assert (found.calculation.held == before.held) is stands
        assert stands or found.calculation.why == after.why
    # A number of its words that it left unused is asked of: nothing else tells what it is.
    monkeypatch.setattr(module.dc, "read", lambda *_a, **_k: asking("no_column", number))
    reader.files = InMemoryDocumentFiles()
    [found] = reader(KNOWN, [given], registered([given]))
    assert found.calculation.held is None


@pytest.mark.parametrize("lang", FAR_MOVES)
@pytest.mark.parametrize("checks", [None, module.dc.CHECKS - 1, module.dc.CHECKS + 1])
def test_what_other_checks_held_stands_over_no_later_reading(reader, monkeypatch, lang, checks):
    """A check is changed for what it let through: what the ones before held is not brought back
    by a later reading that holds nothing, nor told from one that holds something else."""
    word, says, _ = FAR_MOVES[lang]
    d = said(word, says, partial=left("condition"), candidate_id="c1")
    given = d.model_copy(update={"calculation": held_over(d, "9", checks=checks)})
    monkeypatch.setattr(module.dc, "read", lambda *_a, **_k: asking("no_column"))
    [found] = reader(KNOWN, [given], registered([given]))
    assert (found.calculation.held, found.calculation.why) == (None, "open")
    reader.files, now = InMemoryDocumentFiles(), held_over(d, "5")
    monkeypatch.setattr(module.dc, "read", lambda *_a, **_k: now)
    [found] = reader(KNOWN, [given], registered([given]))
    assert found.calculation.held == now.held and found.calculation.read_anew is None


def test_what_other_checks_read_is_read_again(reader, monkeypatch):
    """A reading kept is of the checks it was held by, as it is of the words it was given."""
    asked = rules_given(monkeypatch)
    records = InMemoryExpansionRepository()
    d, checks = definition("Reach"), module.dc.CHECKS
    for now, is_asked in ((checks, True), (checks, False), (checks + 1, True), (checks, False)):
        monkeypatch.setattr(module.dc, "CHECKS", now)
        asked.clear()
        reader(KNOWN, [d], records)
        assert bool(asked) is is_asked, now


@pytest.mark.parametrize(
    ("changed", "stands"),
    [
        (None, True),
        # The word it names says something else, or its document's rules were of another file.
        ("named", False),
        ("again", True),
        ("file", False),
        # Its file was not kept with it: its analysis tells.
        ("unfiled", True),
        ("unfiled, again", False),
        # Another document rules of the word since; or its own does, not read then.
        ("unseen", False),
        ("unruled", False),
    ],
)
def test_it_stands_while_all_it_was_read_with_is_what_it_was(reader, monkeypatch, changed, stands):
    reach = definition("Reach", meaning="Reach is how far a move gets.")
    far = said("Far", "Far is a Reach over 5.", partial=left("condition"), candidate_id="c1")
    ruled(reader, "guide", {"A move called off is not far.": "Far"}, far.meaning)
    before = held_over(
        far,
        "5",
        written_with={"Reach": module.dc.says(reach)},
        rules_of={"guide": 1},
        rules_in={"guide": "a" * 64},
    )
    if changed == "unruled":
        before = before.model_copy(update={"rules_of": {}, "rules_in": {}})
    if "unfiled" in (changed or ""):
        before = before.model_copy(update={"rules_in": {}})
    far, elsewhere = far.model_copy(update={"calculation": before}), []
    stated = [far, reach.model_copy(update={"candidate_id": "c2"})]
    if changed == "named":
        stated[1] = stated[1].model_copy(update={"meaning": "Reach is the farthest a move gets."})
    if changed in ("again", "file", "unfiled, again"):
        now = {"analysis_version": 2, **({"sha256": "b" * 64} if changed == "file" else {})}
        reader.documents.put(published("guide").model_copy(update=now))
        analysis = load_analysis(reader.files, "p", "guide", 1).model_copy(update={"version": 2})
        save_analysis(reader.files, analysis)
        said_of = reader.files.get_json(bearings_key("p", "guide", 1))
        reader.files.put_json(
            bearings_key("p", "guide", 2),
            said_of.replace('"analysis_version":1', '"analysis_version":2'),
        )
    if changed == "unseen":
        reader.documents.put_new(published("memo"))
        ruled(reader, "memo", {"A Far move of a holiday is none.": "Far"}, "Far is a long way.")
        elsewhere = [said("Far", "Far is a long way.", document_id="memo", candidate_id="c3")]
    monkeypatch.setattr(module.dc, "read", lambda *_a, **_k: asking("no_column"))
    found, _ = reader(KNOWN, stated, registered([*stated, *elsewhere]))
    assert (found.calculation.held is not None) is stands
    if changed == "again":
        assert found.calculation.rules_of == {"guide": 2}


def test_two_readings_of_the_same_words_that_part_leave_the_first(reader, monkeypatch):
    """Nothing it was read with is new, only who reads it: which is right the words tell no
    surer than before, and what was answered with is not changed in silence."""
    d = said("Far", "Far is over 5.", partial=left("condition"), candidate_id="c1")
    monkeypatch.setattr(module.dc, "read", lambda *_a, **_k: held_over(d, "5"))
    [first] = reader(KNOWN, [d], registered([d]))
    now = held_over(d, "7")
    monkeypatch.setattr(module.dc, "read", lambda *_a, **_k: now)
    reader.model = "another"
    [found] = reader(KNOWN, [first], registered([first]))
    assert found.calculation.held == first.calculation.held
    assert found.calculation.read_anew == now.held
    # The same number written another way is no other reading.
    monkeypatch.setattr(module.dc, "read", lambda *_a, **_k: held_over(d, "5.0"))
    reader.model = "a third"
    [found] = reader(KNOWN, [first], registered([first]))
    assert found.calculation.held["condition"]["value"] == "5.0"
    # Read with more than it was, the later one is what the word is computed by.
    more = said("Far", "Far is over 5. Or 7 by sea.", partial=left("condition"))
    more = more.model_copy(update={"candidate_id": "c1", "calculation": first.calculation})
    monkeypatch.setattr(module.dc, "read", lambda *_a, **_k: now)
    [found] = reader(KNOWN, [more], registered([more]))
    assert found.calculation.held == now.held and found.calculation.read_anew is None


# Another document's figure made of the far moves: it rules nothing of them.
FAR_SHARES = {
    "en": ("Long haul share", "The miles of every Far move over all miles driven."),
    "ko": ("장거리 비중", "먼 이동의 거리를 전체 거리로 나눈 값."),
    "ja": ("長距離の割合", "遠い移動の距離を全体の距離で割った値。"),
}


def far_read(
    lang: str = "en", limit: str = "5", **more: Any
) -> tuple[DocumentDefinition, ReadCalculation, DocumentDefinition]:
    """A far move, what its words were read to, and the figure another document makes of it."""
    word, says, _ = FAR_MOVES[lang]
    d = said(word, says, partial=left("condition"), candidate_id="c1")
    clause = says.split("。" if lang == "ja" else ". ")[1]
    share = said(*FAR_SHARES[lang], document_id="memo", candidate_id="c2", **more)
    return d, held_over(d, limit, left_out=[clause.rstrip(".。")]), share


def read_since(
    reader: CalculationReader,
    monkeypatch,
    d: DocumentDefinition,
    first: ReadCalculation,
    then: ReadCalculation,
    *since: DocumentDefinition,
    rules: dict[str, str] | None = None,
    known: Any = KNOWN,
) -> DocumentDefinition:
    """`d` read to `first`, and once more to `then` when other documents have come: what they
    define (`since`), and rule (`rules`, by what they say: the word each is of)."""
    ruled(reader, d.document_id, {}, d.meaning)
    monkeypatch.setattr(module.dc, "read", lambda *_a, **_k: first)
    [d] = reader(known, [d], registered([d]))
    assert d.calculation.held == first.held and d.calculation.given
    assert [*d.calculation.rules_of] == [d.document_id]
    for o in since:
        reader.documents.put_new(published(o.document_id))
        ruled(reader, o.document_id, rules or {}, o.meaning)
    monkeypatch.setattr(module.dc, "read", lambda *_a, **_k: then)
    reader.model = "another"
    [d] = reader(known, [d], registered([d, *since]))
    return d


A_SLIP = ReadCalculation(why="number_unused", detail=["-"])
TWO_CODES = snapshot(
    [
        table(
            "dw.moves",
            [column(n, "string", "dimension", values=["OK", "XX"]) for n in ("state", "kind")],
        )
    ]
)


def by_a_code(
    tells: dict[str, str],
) -> tuple[DocumentDefinition, ReadCalculation, DocumentDefinition]:
    """The same three, the far moves told by a code, and one code named by the other document."""
    labels = {"mapped": True, "code_labels": [{"table": "dw.moves", "label": "-", **tells}]}
    d, first, share = far_read(structure=labels)
    code = {"table": "dw.moves", "column": "state", "op": "=", "value": "XX"}
    held = {**first.held, "condition": code}
    read = ReadCalculation(held=held, left_out=["over 5 far", "9 is"], checks=module.dc.CHECKS)
    return d, read, share


@pytest.mark.parametrize("lang", FAR_MOVES)
@pytest.mark.parametrize(
    ("then", "stands"),
    [
        (A_SLIP, True),
        (ReadCalculation(why="readings_apart"), True),
        # A question asked with that document there is heard, whatever it asks.
        (asking("other"), False),
        (asking("no_column"), False),
        (ReadCalculation(why="statements_apart"), False),
    ],
)
def test_a_document_that_makes_a_figure_of_the_word_lets_a_slip_undo_nothing(
    reader, monkeypatch, lang, then, stands
):
    """2026-12-27: a calculation stood over two slips and was let go at the next document, which
    made a figure of its own of the word and ruled nothing of it. All that was given to each of
    its readings was the same."""
    d, first, share = far_read(lang)
    found = read_since(reader, monkeypatch, d, first, then, share)
    assert (found.calculation.held == first.held) is stands
    if stands:
        # A question reads it beside that figure, as it would one read with it there.
        assert module.dc.as_read(KNOWN, found, [found, share]) is not None
        assert found.calculation.rules_in == {"guide": "a" * 64, "memo": "a" * 64}
    else:
        assert found.calculation.why == then.why


def test_a_later_document_that_defines_what_its_word_holds_is_one_it_was_read_with(
    reader, monkeypatch
):
    """What is ruled of a move from now on is ruled of a far one: none was, and that was read."""
    d = said("Far move", "Over 5 far.", partial=left("condition"), candidate_id="c1")
    first = held_over(d, "5")
    move = said("Move", "One drive of a truck.", document_id="memo", candidate_id="c2")
    found = read_since(reader, monkeypatch, d, first, A_SLIP, move)
    assert found.calculation.held == first.held
    assert (found.calculation.of_words, found.calculation.rules_of) == (
        ["Move"],
        {"guide": 1, "memo": 1},
    )
    note = said("Night work", "A Move after ten.", document_id="note", candidate_id="c3")
    assert module.dc.as_read(KNOWN, found, [found, move]) is not None
    assert module.dc.as_read(KNOWN, found, [found, move, note]) is None


def test_what_a_later_document_rules_of_the_word_has_the_later_reading_stand(reader, monkeypatch):
    holiday = {"A Far move of a holiday is none.": "Far move"}
    for then in (A_SLIP, held_over(far_read()[0], "7")):
        reader.documents = InMemoryDocumentRepository()
        reader.documents.put_new(published("guide"))
        reader.files, reader.model = InMemoryDocumentFiles(), "synthetic"
        d, first, share = far_read()
        found = read_since(reader, monkeypatch, d, first, then, share, rules=holiday)
        assert (found.calculation.held, found.calculation.why) == (then.held, then.why)
        assert found.calculation.read_anew is None


@pytest.mark.parametrize(
    ("tells", "stands"),
    [
        ({"column": "state", "value": "XX"}, False),
        # What another of its codes is may be what this one is not.
        ({"column": "state", "value": "OK"}, False),
        ({"column": "kind", "value": "XX"}, True),
    ],
)
def test_a_later_document_that_says_what_its_code_is_has_the_later_reading_heard(
    reader, monkeypatch, tells, stands
):
    """The names of codes stand in the catalog a reading is given, not in what is kept of it."""
    d, first, share = by_a_code(tells)
    found = read_since(reader, monkeypatch, d, first, A_SLIP, share, known=TWO_CODES)
    assert (found.calculation.held == first.held) is stands


def test_a_code_the_document_that_named_it_is_gone_of_has_the_later_reading_heard(
    reader, monkeypatch
):
    d, first, share = by_a_code({"column": "state", "value": "XX"})
    ruled(reader, "guide", {}, d.meaning)
    reader.documents.put_new(published("memo"))
    ruled(reader, "memo", {}, share.meaning)
    monkeypatch.setattr(module.dc, "read", lambda *_a, **_k: first)
    [d] = reader(TWO_CODES, [d], registered([d, share]))
    assert d.calculation.held == first.held and [*d.calculation.rules_of] == ["guide", "memo"]
    monkeypatch.setattr(module.dc, "read", lambda *_a, **_k: A_SLIP)
    reader.model = "another"
    [found] = reader(TWO_CODES, [d], registered([d, share]))
    assert found.calculation.held == first.held
    [found] = reader(TWO_CODES, [d], registered([d]))
    assert found.calculation.held is None


@pytest.mark.parametrize("file", ["b", "a"])
def test_a_new_edition_that_says_the_same_of_the_word_lets_a_slip_undo_nothing(
    reader, monkeypatch, file
):
    d, first, share = far_read()
    ruled(reader, "guide", {}, d.meaning)
    reader.documents.put_new(published("memo"))
    ruled(reader, "memo", {}, share.meaning)
    monkeypatch.setattr(module.dc, "read", lambda *_a, **_k: first)
    [d] = reader(KNOWN, [d], registered([d, share]))
    assert d.calculation.rules_of == {"guide": 1, "memo": 1}
    now = {"analysis_version": 2, "sha256": file * 64}
    reader.documents.put(published("memo").model_copy(update=now))
    analysis = load_analysis(reader.files, "p", "memo", 1).model_copy(update={"version": 2})
    save_analysis(reader.files, analysis)
    monkeypatch.setattr(module.dc, "read", lambda *_a, **_k: A_SLIP)
    reader.model = "another"
    [found] = reader(KNOWN, [d], registered([d, share]))
    assert found.calculation.held == first.held
    assert found.calculation.rules_of == {"guide": 1, "memo": 2}
    assert found.calculation.rules_in == {"guide": "a" * 64, "memo": file * 64}
    # Kept before the digest of what it was given was: only the same file says the same.
    older = d.calculation.model_copy(update={"given": ""})
    d = d.model_copy(update={"calculation": older})
    [found] = reader(KNOWN, [d], registered([d, share]))
    assert (found.calculation.held == first.held) is (file == "a")


def test_two_readings_that_part_leave_the_first_whatever_figure_is_made_of_the_word(
    reader, monkeypatch
):
    d, first, share = far_read()
    then = held_over(d, "7")
    found = read_since(reader, monkeypatch, d, first, then, share)
    assert found.calculation.held == first.held and found.calculation.read_anew == then.held


def sizes(d: DocumentDefinition, *columns: str) -> ReadCalculation:
    """What `d` was read as: what a size of each of `columns` is called."""
    of = {"id": module.dc.document_id(d.document_id, d.word), "term": d.word, "words": "-"}
    called = [
        {"label": n, "when": {"table": "dw.moves", "column": c, "op": "<=", "value": "5"}}
        for n, c in zip(("near", "low"), columns, strict=False)
    ]
    labels = {"branches": called, "otherwise": "far"}
    whole = {**of, "kind": "classes", "table": "dw.moves", "labels": labels, "whole": True}
    return ReadCalculation(held=whole, checks=module.dc.CHECKS)


@pytest.mark.parametrize("since", [False, True])
@pytest.mark.parametrize(
    ("columns", "are_one"),
    [(["distance"], True), (["climb"], False), (["distance", "climb"], False)],
)
def test_the_sizes_of_a_column_stand_over_the_column_alone_whichever_was_read_first(
    reader, monkeypatch, columns, are_one, since
):
    """2026-12-27: "how far a move went; up to 5 is near, more is far" was held as the column by
    one reading and as what its sizes are called by the next. Both are said, and who asks for
    either is told more by the second."""
    d, _, share = far_read()
    of = {"id": module.dc.document_id(d.document_id, d.word), "term": d.word, "words": "-"}
    figure = {"column": {"table": "dw.moves", "column": "distance"}}
    alone = ReadCalculation(
        held={**of, "kind": "figure", "table": "dw.moves", "figure": figure, "whole": True},
        left_out=["A move over 5 far", "9 is a day's drive"],
        checks=module.dc.CHECKS,
    )
    named = sizes(d, *columns)
    beside = [share] if since else []
    for first, then in ((alone, named), (named, alone)):
        reader.documents = InMemoryDocumentRepository()
        reader.documents.put_new(published("guide"))
        reader.files, reader.model = InMemoryDocumentFiles(), "synthetic"
        found = read_since(reader, monkeypatch, d, first, then, *beside, known=HILLS)
        stands = named if are_one else first
        assert found.calculation.held == stands.held
        assert found.calculation.read_anew == (None if are_one else then.held)


@pytest.mark.parametrize(
    ("figure", "says_figure", "word", "says", "plain"),
    [
        (
            "Usual reach",
            "The average distance of a crew's moves.",
            "Far crew",
            "A crew whose Usual reach is over 5.",
            "A crew that went over 5 far.",
        ),
        (
            "평소 거리",
            "한 조가 간 이동 거리의 평균.",
            "먼 조",
            "평소 거리가 5를 넘는 조.",
            "5를 넘게 간 조.",
        ),
        (
            "普段の距離",
            "班の移動距離の平均。",
            "遠い班",
            "普段の距離が5を超える班。",
            "5を超えて動いた班。",
        ),
    ],
)
def test_rows_read_by_the_name_of_another_documents_figure_are_read_as_a_calculation(
    reader, monkeypatch, figure, says_figure, word, says, plain
):
    """2026-12-26: "a patient of a rate below 1", the rate another page's average, was read as the
    rows below 1, nothing left out. A question is given its words alone, and no calculation of
    them was ever read."""
    reader.documents.put_new(published("manual"))
    over = {"table": "dw.moves", "column": "distance", "op": ">", "value": "5"}
    rows = {"mapped": True, "table": "dw.moves", "aggregation": "count", "conditions": [over]}
    average = {"mapped": True, "table": "dw.moves", "aggregation": "avg", "column": "distance"}
    held = {"usable": True, "candidate_id": "c1"}
    of_it, alone = (said(word, words, structure=rows, **held) for words in (says, plain))
    usual = said(figure, says_figure, structure=average, usable=True, document_id="manual")
    usual.candidate_id = "c2"
    records = registered([of_it, usual])
    given = rules_given(monkeypatch)
    reader(KNOWN, [of_it], records)
    assert list(given) == [word]
    # Of the same rows by its own words alone nothing is asked, nor where no page says the other.
    given.clear()
    reader(KNOWN, [alone], registered([alone, usual]))
    reader(KNOWN, [of_it], registered([of_it]))
    assert not given
    # Told by the page that says the figure, published after it.
    assert counted_with(records, published("manual"), KNOWN, unplaced) == ["guide"]
    assert counted_with(registered([alone, usual]), published("manual"), KNOWN, unplaced) == []


OVER_5 = {"table": "dw.moves", "column": "distance", "op": ">", "value": "5"}
FAR_ROWS = {"mapped": True, "table": "dw.moves", "aggregation": "count", "conditions": [OVER_5]}
OFF_MOVES = {**MOVES, "value": "XX", "label": "called off"}
WHOLE = {
    "en": ("Far move", "A move over 5.", "A move called off counts in nothing."),
    "ko": ("먼 이동", "5를 넘는 이동.", "취소한 이동은 어떤 수에도 넣지 않는다."),
    "ja": ("遠い移動", "5を超える移動。", "取り消した移動はどの数にも入れない。"),
}


@pytest.mark.parametrize("lang", WHOLE)
def test_rows_a_sentence_says_whole_are_read_with_the_rule_said_of_them_elsewhere(
    reader, monkeypatch, lang
):
    """2026-12-27: 76 definitions of eight businesses' documents were counted by their sentence
    alone, each with a rule elsewhere in its document of what is counted, or of what a value
    nobody wrote is taken for."""
    word, says, rule = WHOLE[lang]
    given = rules_given(monkeypatch)
    far = said(word, says, structure=FAR_ROWS, usable=True)
    ruled(reader, "guide", {rule: word}, says)
    reader(KNOWN, [far], InMemoryExpansionRepository())
    assert given == {word: [rule]}


@pytest.mark.parametrize(
    ("role", "is_read"),
    [
        ("counts", True),
        ("once", True),
        ("missing", True),
        ("computes", True),
        # Of the period or the group a question asks for, or of how it is shown.
        ("date", False),
        ("belongs", False),
        ("empty", False),
        ("shown", False),
        ("holds", False),
        (None, False),
    ],
)
@pytest.mark.parametrize("every", [False, True])
def test_a_rule_that_changes_the_number_alone_has_a_whole_sentence_read(
    reader, monkeypatch, role, is_read, every
):
    word, says, rule = WHOLE["en"]
    given = rules_given(monkeypatch)
    far = said(word, says, structure=FAR_ROWS, usable=True)
    ruled(reader, "guide", {rule: word}, says, role, every)
    reader(KNOWN, [far], InMemoryExpansionRepository())
    assert bool(given) is is_read


@pytest.mark.parametrize(
    ("structure", "is_read"),
    [
        (FAR_ROWS, True),
        ({"mapped": True, "table": "dw.moves", "aggregation": "avg", "column": "distance"}, True),
        # The rows of the one code it names; what each of several is called; a column.
        ({"mapped": True, "code_labels": [OFF_MOVES]}, True),
        ({"mapped": True, "code_labels": [OFF_MOVES, {**OFF_MOVES, "value": "OK"}]}, False),
        ({"mapped": True, "table": "dw.moves", "column": "distance"}, False),
    ],
)
def test_what_a_code_is_called_or_a_column_holds_is_no_rows_a_rule_changes(
    reader, monkeypatch, structure, is_read
):
    word, says, rule = "Far move", "It is as the sheet says.", "A move called off counts for none."
    given = rules_given(monkeypatch)
    ruled(reader, "guide", {rule: word}, says)
    reader(CODED, [said(word, says, structure=structure, usable=True)], registered([]))
    assert bool(given) is is_read


def test_a_rule_of_another_word_or_said_of_none_leaves_a_sentence_as_it_is(reader, monkeypatch):
    word, says, rule = WHOLE["en"]
    given = rules_given(monkeypatch)
    far = said(word, says, structure=FAR_ROWS, usable=True)
    ruled(reader, "guide", {rule: "Near move"}, says)
    reader(KNOWN, [far], InMemoryExpansionRepository())
    assert not given
    # One no reading has placed yet says nothing of which it is of, and the words are read.
    ruled(reader, "guide", {rule: word}, says)
    del reader.files.items[bearings_key("p", "guide", 1)]
    assert reader(KNOWN, [far], InMemoryExpansionRepository()) == [far] and not given


# Two grades of a move, and what is given none.
GRADES = {
    "en": (
        ("Far", "A move over 5 is far."),
        ("Near", "A move of 5 or less is near."),
        ("Unread", "A move with no reading is not graded but written as unread."),
        "The grade goes by the distance.",
    ),
    "ko": (
        ("원거리", "5를 넘는 이동은 원거리이다."),
        ("근거리", "5까지의 이동은 근거리이다."),
        ("미측정", "잰 값이 없는 이동은 등급을 매기지 않고 미측정으로 적는다."),
        "등급은 거리로 매긴다.",
    ),
    "ja": (
        ("遠距離", "5を超える移動は遠距離である。"),
        ("近距離", "5までの移動は近距離である。"),
        ("未計測", "計測値のない移動は等級をつけず、未計測と書く。"),
        "等級は距離でつける。",
    ),
}


@pytest.mark.parametrize("lang", GRADES)
def test_a_grade_is_read_with_what_its_page_says_is_given_none(reader, monkeypatch, lang):
    """2026-12-27: a grade whose own sentence says its limits was held for every thing, those the
    page gives no grade among them: which rule bears on it was asked of rules alone."""
    *words, way = GRADES[lang]
    given = rules_given(monkeypatch)
    ruled(reader, "guide", {way: words[0][0]}, role="computes")
    page = load_analysis(reader.files, "p", "guide", 1)
    assert page is not None
    [rule] = [s for s in page.statements if s.kind == "rule"]
    shapes = [StatementShape(), StatementShape(), StatementShape(negated=True)]
    page.statements = [
        rule.model_copy(
            update={"id": f"d{n}", "kind": "definition", "term": word, "text": says, "shape": shape}
        )
        for n, ((word, says), shape) in enumerate(zip(words, shapes, strict=True))
    ] + [rule]
    save_analysis(reader.files, page)
    key = bearings_key("p", "guide", 1)
    kept = DocumentBearings.model_validate_json(reader.files.get_json(key))
    kept.bearings[0].on = ["d0", "d1"]
    reader.files.put_json(key, kept.model_dump_json())
    far = said(*words[0], structure=FAR_ROWS, usable=True)
    reader(KNOWN, [far], InMemoryExpansionRepository())
    assert given == {words[0][0]: [words[2][1], way]}


@pytest.mark.parametrize("lang", MOODS)
def test_a_class_is_read_with_the_word_of_the_scale_it_is_told_under(reader, monkeypatch, lang):
    """ "Over 20 it is lively": of what the 20 are, the sentence on moods says alone, and no word
    of the class names it. Two of five grades were asked of so, and a third was held for what is
    given none (2026-12-29)."""
    page, under = moods(lang)
    (mood, says), *classes, (none, _) = MOODS[lang][1:]
    given: dict[str, tuple[list[str], list[str]]] = {}

    def read(_client, _model, _snapshot, d, others, _shown, rules, **_):
        given[d.word] = [o.word for o in others], [r.says for r in rules]
        return ReadCalculation(why="missing", detail=[d.word])

    monkeypatch.setattr(module.dc, "read", read)
    ruled(reader, "guide", {})
    analysis = load_analysis(reader.files, "p", "guide", 1)
    save_analysis(reader.files, analysis.model_copy(update={"statements": page}))
    headed(reader, "guide", under)
    each = [said(s.term, s.text, partial=left("condition"), candidate_id=s.id) for s in page]
    reader(KNOWN, each, registered(each))
    last = page[3].text
    assert given == {
        mood: ([], [*(own for _, own in classes), last]),
        **{word: ([mood], [last]) for word, _ in classes},
        none: ([mood], []),
    }
    # Another document's word of that name is another scale: which is meant is not asked of a
    # class whose own words do not say it, and it is read by them as before.
    given.clear()
    reader.documents.put_new(published("memo"))
    ruled(reader, "memo", {})
    theirs = said(mood, f"{says} -", document_id="memo", candidate_id="m")
    reader(KNOWN, each, registered([*each, theirs]))
    read_with = {word: others for word, (others, _) in given.items()}
    assert read_with == {word: [] for word, _ in classes}


# Three figures of the moves, and how one drawn twice is counted.
TWICE = {
    "en": (("Far", "Steep", "Slow"), "A sketch drawn twice of one path is one sketch."),
    "ko": (("원거리", "급경사", "저속"), "한 길을 두 번 그린 약도는 한 장으로 본다."),
    "ja": (("遠距離", "急勾配", "低速"), "一つの道を二度描いた略図は一枚とみなす。"),
}


def drawn_twice(
    reader: CalculationReader, lang: str, *on: str, document: str = "guide", **says: Any
) -> list[DocumentDefinition]:
    """The document states the three (or `words`) and the `rule`, placed on those `on` names,
    and each word was first read, in part, of the moves."""
    words, rule = TWICE[lang]
    words, rule = says.get("words", words), says.get("rule", rule)
    ruled(reader, document, {rule: words[0]}, role="once")
    page = load_analysis(reader.files, "p", document, 1)
    assert page is not None
    [*_, last] = page.statements
    page.statements = [
        last.model_copy(
            update={"id": w, "kind": "metric", "term": w, "text": definition(w).meaning}
        )
        for w in words
    ] + [last]
    save_analysis(reader.files, page)
    key = bearings_key("p", document, 1)
    kept = DocumentBearings.model_validate_json(reader.files.get_json(key))
    kept.bearings[0].on = [*on]
    reader.files.put_json(key, kept.model_dump_json())
    read = {"partial": left("condition"), "document_id": document}
    return [said(word, candidate_id=word, **read) for word in words]


@pytest.mark.parametrize("lang", TWICE)
def test_how_rows_that_repeat_are_counted_is_told_of_each_figure_of_those_rows(
    reader, monkeypatch, lang
):
    """2026-12-28: the rule was placed on seven of the figures that count some rows, and the
    eighth counted each one that repeats."""
    (far, steep, slow), rule = TWICE[lang]
    given = rules_given(monkeypatch)
    each = drawn_twice(reader, lang, far, steep)
    reader(KNOWN, each, registered(each))
    assert given == {far: [rule], steep: [rule], slow: [rule]}
    # Placed on one figure it may be of that alone.
    given.clear()
    each = drawn_twice(reader, lang, far)
    reader(KNOWN, each, registered(each))
    assert rule not in given.get(slow, []) + given.get(steep, [])


@pytest.mark.parametrize(("placed", "about"), [(2, ""), (1, "Far")])
def test_what_a_memo_places_on_figures_of_the_same_rows_is_of_the_word_it_says_in_passing(
    reader, monkeypatch, placed, about
):
    """Said of the memo's own two alone, it would be told of the word as a rule of others: what
    it says of the computing is then written nowhere."""
    (far, steep, slow), _ = TWICE["en"]
    reader.documents.put_new(published("memo"))
    ruled(reader, "guide", {"A path nobody walked is none.": slow})
    twice = "One sketch of a Slow path, drawn twice, is one."
    memo = {"document": "memo", "words": (far, steep), "rule": twice}
    each = drawn_twice(reader, "en", *(far, steep)[:placed], **memo)
    mine = said(slow, partial=left("condition"), candidate_id=slow)
    given: dict[str, list[tuple[str, str]]] = {}

    def read(_client, _model, _snapshot, d, _others, _shown, rules):
        given[d.word] = [(r.says, r.about) for r in rules]
        return ReadCalculation(why="missing")

    monkeypatch.setattr(module.dc, "read", read)
    reader(KNOWN, [mine], registered([mine, *each]))
    assert given == {slow: [("A path nobody walked is none.", ""), (twice, about)]}


def test_what_was_first_read_of_nothing_is_read_again_with_what_is_ruled_of_its_rows(
    reader, monkeypatch
):
    (far, steep, slow), rule = TWICE["en"]
    each = drawn_twice(reader, "en", far, steep)
    third = said(slow, formula="Slow = distance > 5", candidate_id=slow)
    asked: list[tuple[str, list[str]]] = []

    def read(_client, _model, _snapshot, d, _others, _shown, rules):
        asked.append((d.word, [r.says for r in rules]))
        return held_over(d, "5")

    monkeypatch.setattr(module.dc, "read", read)
    records = registered([*each[:2], third])
    reader(KNOWN, [*each[:2], third], records)
    assert [rule in rules for word, rules in asked if word == slow] == [False, True]
    # What was read is kept by what it was read with: the next registration asks nothing.
    asked.clear()
    [*_, found] = reader(KNOWN, [*each[:2], third], records)
    assert asked == [] and found.calculation.held == held_over(third, "5").held


def test_what_is_ruled_of_the_rows_of_one_table_is_not_told_of_another_s(reader, monkeypatch):
    (far, steep, slow), rule = TWICE["en"]
    given = rules_given(monkeypatch)
    each = drawn_twice(reader, "en", far, steep)
    rest = {**left("condition"), "table": "dw.rests"}
    each[2] = said(slow, partial=rest, candidate_id=slow)
    known = snapshot(
        [
            table(name, [column("distance", "double", "measure")])
            for name in ("dw.moves", "dw.rests")
        ]
    )
    reader(known, each, registered(each))
    assert given == {far: [rule], steep: [rule], slow: []}


def test_the_figures_come_first_then_the_words_and_last_what_a_sentence_says_whole(
    reader, monkeypatch
):
    monkeypatch.setattr(module, "READ_AT_ONCE", 1)
    given = rules_given(monkeypatch)
    word, says, rule = WHOLE["en"]
    part = {"mapped": False, "unmapped": ["-"], **left("condition")}
    each = [
        said(word, says, structure=FAR_ROWS, usable=True),
        said("Odd move", "One nobody planned.", partial=part),
        definition("Reach"),
    ]
    ruled(reader, "guide", {rule: word, "It is as it is.": "Reach"}, says)
    reader(KNOWN, each, InMemoryExpansionRepository())
    assert list(given) == ["Reach", "Odd move", word]


@pytest.mark.parametrize("lang", WHOLE)
def test_what_is_read_with_the_rule_is_what_a_question_is_given(reader, monkeypatch, lang):
    """Held, it computes the word; held by nothing, the words are asked with, and the sentence
    alone never again. Where the rule changes nothing the sentence stands."""
    word, says, rule = WHOLE[lang]
    far = said(word, says, structure=FAR_ROWS, usable=True, candidate_id="c1")
    ruled(reader, "guide", {rule: word}, says)
    less = {"all_of": [OVER_5, {**OVER_5, "op": "<", "value": "90"}]}
    asked = {"asks": "Which are they?", "name": "-", "why": "no_column"}
    for read, by_sentence in (
        (held_over(far, "5"), True),
        (held_over(far, "5").model_copy(), False),
        (ReadCalculation(why="open", lacks=[asked]), False),
        (ReadCalculation(why="readings_apart"), False),
    ):
        if not by_sentence and read.held:
            read.held = {**read.held, "condition": less}
        records = registered([far])
        assert for_questions(KNOWN, pending(records, "p")) == [far]
        monkeypatch.setattr(module.dc, "read", lambda *_a, _read=read, **_k: _read)
        files = reader.files.items
        reader.files.items = {at: kept for at, kept in files.items() if "/calculations/" not in at}
        assert with_calculations(records, published("guide"), KNOWN, reader) == 1
        [now] = for_questions(KNOWN, pending(records, "p"))
        assert (now.structure is not None, now.usable) == (by_sentence, by_sentence)
        assert now.read_as_words is not by_sentence
        assert (now.calculation is not None and now.calculation.held) == read.held
