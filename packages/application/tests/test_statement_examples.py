"""An analysis is published with the words that its document's worked examples leave standing
(application/documents/statement_examples.py, DocumentPipeline.publish): what is asked and how
often, what is kept beside it, and that everything made of the analysis has those words."""

import json
import math
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from threading import Event
from typing import Any

import pytest

from application.artifacts import InMemoryArtifactStore
from application.documents import document_pipeline as pipeline_module
from application.documents import statement_examples as module
from application.documents.document_pipeline import PUBLISH_RESERVE_S, DocumentPipeline
from application.documents.document_queue import QueueTurns, job_of, queued
from application.documents.document_store import (
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
    load_analysis,
    original_key,
)
from application.documents.knowledge_input import capture_basis
from application.documents.statement_examples import BEGIN_S, Unread, examples_key, held_to_examples
from application.knowledge.display_texts import TextPreparer
from application.knowledge.document_definitions import (
    EXTRACTOR,
    PENDING,
    definitions_of,
    pending,
)
from application.knowledge.expansion_intake import ExpansionIntake
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import InMemoryExpansionRepository
from application.knowledge.identifier_store import InMemoryIdentifierRepository
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository
from core.documents.example_checks import APPLIED, FOUND, WRITTEN, Unanswered
from core.documents.extract import ExtractedStatement, Extraction
from core.documents.model import (
    Document,
    DocumentAnalysis,
    DocumentSource,
    DocumentStatement,
    Evidence,
    ExampleApart,
    PageAnalysis,
    Segment,
)
from core.documents.reading import SegmentReading
from core.knowledge.forms import Generated
from core.knowledge.translate import Batch

# Of each language: what rules how the wear of a belt is made, a case worked out in numbers, the
# word, what a reading wrote of the case, and how the page writes the numbers of it.
SAID = {
    "en": {
        "rule": "The wear of a belt is the thickness that is gone by the thickness when new.",
        "told": "Say a belt was 20 mm thick when it was new, and 12 mm are left.",
        "result": "Then 8 of 20 are gone, and its wear is 40 percent.",
        "word": "wear",
        "wrong": "Wear is what is left of a belt by its thickness when new.",
        "right": "Wear is what is gone of a belt by its thickness when new.",
        "written": ("20 mm", "12 mm", "8", "40 percent"),
        "apart": "60 percent",
    },
    "ko": {
        "rule": "벨트의 마모율은 없어진 두께를 새것의 두께로 나눈 값이다.",
        "told": "새것의 두께가 20mm였고 지금 12mm가 남았다고 하자.",
        "result": "그러면 20 가운데 8이 없어져 마모율은 40%이다.",
        "word": "마모율",
        "wrong": "마모율은 남은 두께를 새것의 두께로 나눈 값이다.",
        "right": "마모율은 없어진 두께를 새것의 두께로 나눈 값이다.",
        "written": ("20mm", "12mm", "8", "40%"),
        "apart": "60%",
    },
    "ja": {
        "rule": "ベルトの摩耗率は、無くなった厚さを新品の厚さで割った値である。",
        "told": "新品の厚さが20mmで、いま12mm残っているとする。",
        "result": "20のうち8が無くなり、摩耗率は40%である。",
        "word": "摩耗率",
        "wrong": "摩耗率は、残っている厚さを新品の厚さで割った値である。",
        "right": "摩耗率は、無くなった厚さを新品の厚さで割った値である。",
        "written": ("20mm", "12mm", "8", "40%"),
        "apart": "60%",
    },
}
LANGS = [*SAID]
GONE, LEFT, NONE = "(a - b) / a", "b / a", ""


def page_of(lang: str) -> str:
    of = SAID[lang]
    return f"# A\n\n{of['rule']}\n\n# B\n\n{of['told']} {of['result']}\n"


class Model:
    """Works each case by the formulas it was given for a statement's words (`own`), for what the
    document says elsewhere (`rule`) and for words written once more (`later`), one a reading."""

    def __init__(self, lang: str, own=(GONE,), rule=(NONE,), again: str = "", later: str = NONE):
        self.lang, self.again, self.later = lang, again, later
        self.own, self.rule = [*own], [*rule]
        self.asked: Counter[str] = Counter()
        self.requests: list[dict[str, Any]] = []
        self.opened = 0
        # What happens as each call is made.
        self.meanwhile: Callable[[str], Any] = lambda name: None

    def __call__(self) -> Model:
        self.opened += 1
        return self

    def converse(self, **request: Any) -> dict[str, Any]:
        name = request["toolConfig"]["toolChoice"]["tool"]["name"]
        self.asked[name] += 1
        self.requests.append(request)
        self.meanwhile(name)
        asked = json.loads(request["messages"][0]["content"][0]["text"])
        said = {FOUND: self.found, APPLIED: self.applied, WRITTEN: self.written}[name](asked)
        content = [{"toolUse": {"name": name, "input": said}}]
        return {"output": {"message": {"content": content}}, "usage": {}}

    def found(self, asked: dict[str, Any]) -> dict[str, Any]:
        new, left, gone, wear = SAID[self.lang]["written"]
        case = {
            "told": [SAID[self.lang]["told"]],
            "given": [
                {"value": 20, "words": new, "what": "when new"},
                {"value": 12, "words": left, "what": "left"},
            ],
            "worked_out": [{"value": 8, "words": gone}],
            "result": {"value": 40, "words": wear},
        }
        return {"worked": [{"n": w["n"]} | case for p in asked["passages"] for w in p["words"]]}

    def applied(self, asked: dict[str, Any]) -> dict[str, Any]:
        def formula(one: dict[str, Any]) -> str:
            if "says" not in one:
                return self.rule.pop(0)
            return self.later if one["says"] == self.again else self.own.pop(0)

        # By the first thing the document says elsewhere, where it goes by that.
        by = [1] if asked.get("statements") else []
        taken = [{"named": "what counts", "letters": "a"}]
        return {
            "formulas": [
                {"n": one["n"], "by": by, "takes": taken, "formula": formula(one)}
                for one in asked["asked"]
            ]
        }

    def written(self, asked: dict[str, Any]) -> dict[str, Any]:
        return {"texts": [{"n": one["n"], "says": self.again} for one in asked["figures"]]}


def statement(lang: str, quote: str, text: str, kind: str, id: str) -> DocumentStatement:
    at = page_of(lang).index(quote)
    evidence = Evidence(segment=0, start=at, end=at + len(quote), quote=quote)
    term = "" if kind == "rule" else SAID[lang]["word"]
    return DocumentStatement(id=id, kind=kind, term=term, text=text, evidence=evidence)


def analysis_of(lang: str, says: str = "wrong") -> DocumentAnalysis:
    of = SAID[lang]
    return DocumentAnalysis(
        project_id="p",
        document_id="d",
        version=2,
        created_at=datetime(2026, 12, 29, tzinfo=UTC),
        model="synthetic",
        prompt_version="1",
        statements=[
            statement(lang, of["rule"], of["rule"], "rule", "ruled"),
            statement(lang, of["result"], of.get(says, says), "metric", "worked"),
        ],
    )


def held(
    model: Model,
    files: InMemoryDocumentFiles | None = None,
    says: str = "wrong",
    left_s: Callable[[], float] = lambda: math.inf,
) -> DocumentAnalysis:
    page = Segment(index=0, kind="section", text=page_of(model.lang))
    return held_to_examples(
        files or InMemoryDocumentFiles(),
        analysis_of(model.lang, says),
        {0: page}.get,
        "Belts.md",
        model,
        "synthetic",
        left_s,
    )


def text_of(analysis: DocumentAnalysis) -> str:
    [_, worked] = analysis.statements
    return worked.text


# ---- what is asked, and what is made of the statement


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize(
    ("own", "rule", "later", "stands", "calls"),
    [
        # Its words compute what the page writes, and what the document rules does or says nothing.
        ([GONE], [GONE], NONE, "wrong", (1, 2, 0)),
        ([GONE], [NONE], NONE, "wrong", (1, 2, 0)),
        # One slip of a reading takes nothing from them.
        ([LEFT, GONE], [NONE], NONE, "wrong", (2, 3, 0)),
        ([LEFT, NONE, NONE], [NONE], NONE, "wrong", (3, 4, 0)),
        # They fail twice, and the document's rule says what the page computed.
        ([LEFT, LEFT], [GONE], NONE, "result", (2, 3, 0)),
        ([LEFT, LEFT], [LEFT], NONE, "result", (2, 3, 0)),
        # Nothing else says it: written once more, they stand where they come to it.
        ([LEFT, LEFT], [NONE], GONE, "right", (2, 4, 1)),
        ([LEFT, LEFT], [NONE], LEFT, "result", (2, 4, 1)),
        ([LEFT, LEFT], [NONE], NONE, "result", (2, 4, 1)),
        # Not said how it is computed, there is nothing to hold it to.
        ([NONE], [LEFT], NONE, "wrong", (1, 2, 0)),
    ],
)
def test_the_words_that_stand_are_those_the_page_computes(lang, own, rule, later, stands, calls):
    model = Model(lang, own, rule, SAID[lang]["right"], later)
    found = held(model)
    assert text_of(found) == SAID[lang][stands]
    assert tuple(model.asked[name] for name in (FOUND, APPLIED, WRITTEN)) == calls
    # Nothing else of the analysis is another.
    before = analysis_of(lang)
    assert found.statements[0] == before.statements[0]
    kept = {"id", "term", "kind", "evidence"}
    assert found.statements[1].model_dump(include=kept) == before.statements[1].model_dump(
        include=kept
    )
    assert found.statements[1].example_apart is None
    assert found.statements[1].reworded == (stands != "wrong")


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize(
    ("rule", "later", "apart"),
    [
        ([LEFT, LEFT], LEFT, True),
        # Read once more, the rule says what the page computes: it was misread before.
        ([LEFT, LEFT], GONE, False),
        ([LEFT, LEFT], NONE, False),
        ([LEFT, GONE], LEFT, False),
        ([LEFT, NONE, NONE], LEFT, False),
    ],
)
def test_a_document_that_says_two_things_of_a_word_is_said_to(lang, rule, later, apart):
    model = Model(lang, [GONE] * 3, rule, SAID[lang]["right"], later)
    [_, worked] = held(model).statements
    of = SAID[lang]
    says = ExampleApart(by_rule=of["apart"], written=of["written"][-1]) if apart else None
    assert worked.text == of["wrong"] and worked.example_apart == says
    # The rule is written once more from where it stands, never the statement.
    asked = [r for r in model.requests if WRITTEN in str(r["toolConfig"]["toolChoice"])]
    for request in asked:
        [figure] = json.loads(request["messages"][0]["content"][0]["text"])["figures"]
        assert figure["passages"] == [of["rule"]] and figure["says"] == of["rule"]
    assert len(asked) == (rule in ([LEFT, LEFT],))


def test_a_page_that_works_nothing_out_is_asked_nothing_and_leaves_no_file():
    files, model = InMemoryDocumentFiles(), Model("en")
    before = analysis_of("en")
    page = Segment(index=0, kind="section", text=SAID["en"]["rule"])
    after = held_to_examples(files, before, {0: page}.get, "Belts.md", model, "synthetic")
    assert after is before and model.opened == 0 and files.items == {}


# ---- what is kept beside the analysis


@pytest.mark.parametrize("lang", LANGS)
def test_what_was_read_is_kept_and_a_publish_begun_again_is_not_asked_twice(lang):
    files, model = InMemoryDocumentFiles(), Model(lang, [LEFT, LEFT], [GONE])
    first = held(model, files)
    [key] = files.items
    assert key == examples_key("p", "d", 2) and key.endswith("/analysis/v0002.examples.json")
    kept = json.loads(files.get_json(key))
    [check] = kept["checks"]
    of = SAID[lang]
    assert (kept["analysis_version"], kept["model"]) == (2, "synthetic")
    assert {k: check[k] for k in ("statement", "was", "kept", "says", "written", "own")} == {
        "statement": "worked",
        "was": of["wrong"],
        "kept": "quoted",
        "says": of["result"],
        "written": of["written"][-1],
        "own": of["apart"],
    }
    again = Model(lang)
    assert held(again, files) == first and again.opened == 0


@pytest.mark.parametrize("lang", LANGS)
def test_a_case_is_worked_by_what_is_said_elsewhere_alone(lang):
    model = Model(lang)
    held(model)
    asked = [json.loads(r["messages"][0]["content"][0]["text"]) for r in model.requests]
    [elsewhere] = [a for a in asked if "statements" in a]
    assert elsewhere["statements"] == [{"n": 1, "says": SAID[lang]["rule"]}]


def test_other_statements_or_another_way_of_asking_are_asked_of_again(monkeypatch):
    files = InMemoryDocumentFiles()
    held(Model("en"), files)
    other = Model("en")
    held(other, files, says="Wear is how thin a belt is.")
    assert other.opened == 1
    same = Model("en")
    held(same, files, says="Wear is how thin a belt is.")
    assert same.opened == 0
    monkeypatch.setattr(module, "PROMPT_VERSION", "another")
    held(same, files, says="Wear is how thin a belt is.")
    assert same.opened == 1


def test_a_file_that_is_not_read_is_as_none_and_one_that_cannot_be_is_said():
    files, model = InMemoryDocumentFiles(), Model("en", [LEFT, LEFT], [GONE])
    files.put_json(examples_key("p", "d", 2), '{"checks": 1}')
    assert text_of(held(model, files)) == SAID["en"]["result"]

    def refuse(_key: str) -> str:
        raise PermissionError("no")

    files.get_json = refuse  # type: ignore[method-assign]
    with pytest.raises(PermissionError):
        held(model, files)


# ---- where it is not answered


def test_a_call_that_fails_keeps_nothing():
    files, model = InMemoryDocumentFiles(), Model("en", [LEFT, LEFT], [GONE])

    def refuse(name: str) -> None:
        if name == APPLIED:
            raise TimeoutError("busy")

    model.meanwhile = refuse
    with pytest.raises(TimeoutError):
        held(model, files)
    assert files.items == {}


def test_an_answer_of_another_form_keeps_nothing():
    files, model = InMemoryDocumentFiles(), Model("en")
    model.found = lambda asked: {"worked": "none"}  # type: ignore[method-assign]
    with pytest.raises(Unanswered):
        held(model, files)
    assert files.items == {}


def test_it_is_not_begun_without_the_time_nor_waited_for_past_it():
    files, model = InMemoryDocumentFiles(), Model("en", [LEFT, LEFT], [GONE])
    with pytest.raises(Unread):
        held(model, files, left_s=lambda: BEGIN_S - 1)
    assert model.opened == 0
    # It runs out as the second round is asked.
    left, ended = [BEGIN_S], Event()

    def slow(_name: str) -> None:
        if model.asked[FOUND] > 1:
            left[0] = -1.0
            ended.wait(5)

    model.meanwhile = slow
    try:
        with pytest.raises(Unread):
            held(model, files, left_s=lambda: left[0])
    finally:
        ended.set()
    assert files.items == {}


@pytest.mark.parametrize("late", [1, 2])
def test_none_is_waited_for_past_the_time_of_all_of_them(monkeypatch, late):
    """Asked together by its own words and by the document's, one of the two is not answered."""
    monkeypatch.setattr(module, "READ_FOR_S", 0.3)
    files, model, ended = InMemoryDocumentFiles(), Model("en"), Event()

    def slow(name: str) -> None:
        if name == APPLIED and model.asked[APPLIED] == late:
            ended.wait(5)

    model.meanwhile = slow
    try:
        with pytest.raises(Unread):
            held(model, files)
    finally:
        ended.set()
    assert model.asked[APPLIED] == 2 and files.items == {}


# ---- a whole publish


class Translator:
    """Says each item's words in each language asked, and keeps what it was given."""

    def __init__(self) -> None:
        self.given: list[str] = []

    def __call__(self, items, _base):
        self.given += [item.description for item, _ in items]
        return Batch(
            forms=[
                Generated(
                    kind=item.kind,
                    id=item.id,
                    lang=lang,
                    basis=item.basis,
                    label=item.label and f"{item.label}[{lang}]",
                    description=item.description and f"{item.description}[{lang}]",
                    synonyms=(),
                )
                for item, langs in items
                for lang in langs
            ],
            error="",
        )


class Publishing:
    """A document published from its upload on, its pages read to what a reading wrote."""

    def __init__(
        self, lang: str, model: Model, reading: str = "", page: str = "", **more: Any
    ) -> None:
        self.lang, self.model, self.translate = lang, model, Translator()
        self.files, documents = InMemoryDocumentFiles(), InMemoryDocumentRepository()
        artifacts, versions = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
        self.artifacts = artifacts
        self.records, self.indexed = InMemoryExpansionRepository(), []
        of = SAID[lang]

        def read(segment: Segment, _context: dict[str, Any], _whole: bool) -> SegmentReading:
            says = [
                ("rule", "", of["rule"], of["rule"]),
                ("metric", of["word"], of["result"], of["wrong"]),
            ]
            statements = [
                ExtractedStatement(kind=kind, term=term, quote=quote, text=text)
                for kind, term, quote, text in says
                if quote in segment.text
            ]
            pieces = [([segment], Extraction(summary="", statements=statements))]
            return SegmentReading(page=PageAnalysis(summary=""), pieces=pieces)

        def index(_document: Document, analysis: DocumentAnalysis, _segments: Any) -> str:
            self.indexed.append(text_of(analysis))
            return ""

        self.pipeline = DocumentPipeline(
            documents,
            self.files,
            artifacts,
            versions,
            "synthetic",
            query_factory=lambda *_: pytest.fail("This test must not query a source"),
            model_client=model,
            read_text=read,
            languages=lambda _: (lang, *(x for x in LANGS if x != lang)),
            texts=TextPreparer(self.translate, "synthetic"),
            index_document=index,
            document_bearings=False,
            expansion=ExpansionIntake(
                ExpansionRegistry(self.records, artifacts),
                "observe",
                InMemoryIdentifierRepository(),
                versions,
            ),
            **more,
        )
        source = DocumentSource(
            collection_id="c", import_id="i", path="b.md", title="Belts", reading=reading
        )
        self.document = Document(
            id="d",
            project_id="p",
            name="Belts.md",
            media_type="text/markdown",
            uploaded_by="editor",
            uploaded_at=datetime.now(UTC),
            source=source if reading else None,
        )
        documents.put(self.document)
        said = (page or page_of(lang)).encode()
        self.files.write(original_key(self.document), said, "text/markdown")

    def run(self, remaining_s: Callable[[], float] = lambda: math.inf) -> DocumentAnalysis:
        pipeline = self.pipeline
        basis = capture_basis(pipeline.knowledge, "p")
        started = queued(self.document, 1, knowledge_basis=basis)
        pipeline.documents.start(started, self.document.status)
        turn = QueueTurns(pipeline.documents, lambda _: None).claim(job_of(started))
        request = {"started_at": turn["input"]["started_at"]}
        event = {"project_id": "p", "document_id": "d", "request": request}
        event |= {"version": (prepared := pipeline.prepare(event))["version"]}
        batches = pipeline.batches({**event, **prepared})["batches"]
        self.event = event | {"batches": [pipeline.extract({**event, **b}) for b in batches]}
        pipeline.publish(self.event, remaining_s)
        return load_analysis(self.files, "p", "d", event["version"])


@pytest.mark.parametrize("lang", LANGS)
def test_all_that_is_made_of_an_analysis_has_the_words_that_stand(lang):
    work = Publishing(lang, Model(lang, [LEFT, LEFT], [GONE]))
    published = work.run()
    of = SAID[lang]
    assert text_of(published) == of["result"]
    [_, worked] = published.statements
    # Said in the other languages by the words that stand, and never by those that do not.
    for other in LANGS:
        if other != lang:
            assert worked.i18n[other].description == f"{of['result']}[{other}]"
    assert of["result"] in work.translate.given and of["wrong"] not in work.translate.given
    assert work.indexed == [of["result"]]
    [definition] = pending(work.records, "p")
    assert (definition.word, definition.meaning) == (of["word"], of["result"])
    # What was read of the page is kept beside it alone, and is in no graph of it.
    kept = {key: work.files.get_json(key) for key in work.files.items if "/analysis/" in key}
    assert any(key.endswith(".ttl") and of["rule"] in data for key, data in kept.items())
    beside = [key for key, data in kept.items() if of["wrong"] in data]
    assert beside == [examples_key("p", "d", published.version)]


@pytest.mark.parametrize("lang", LANGS)
def test_a_definition_says_that_its_document_says_two_things(lang):
    of = SAID[lang]
    work = Publishing(lang, Model(lang, [GONE] * 2, [LEFT, LEFT], of["right"], LEFT))
    work.run()
    [definition] = pending(work.records, "p")
    apart = ExampleApart(by_rule=of["apart"], written=of["written"][-1])
    assert (definition.meaning, definition.example_apart) == (of["wrong"], apart)
    # It is no part of what was observed: the analysis before it observed the same.
    rows, _ = work.records.page("p", "OBSERVATION#", 50, "")
    of_words = [o for r in rows if (o := r.data["observation"])["extractor"] == EXTRACTOR]
    [observed] = [json.loads(work.artifacts.get_json(o["original_key"])) for o in of_words]
    assert observed["statement"]["meaning"] == of["wrong"]
    assert "example_apart" not in observed["statement"]
    rows, _ = work.records.page("p", PENDING, 50, "")
    assert [row.data["definition"]["example_apart"] for row in rows] == [apart.model_dump()]


@pytest.mark.parametrize("at", [0, 1])
def test_what_is_said_twice_in_the_same_words_says_two_things_where_either_does(at):
    of = SAID["en"]
    apart = ExampleApart(by_rule=of["apart"], written=of["written"][-1])
    analysis = analysis_of("en", of["wrong"])
    [rule, worked] = analysis.statements
    said = [worked, worked.model_copy(update={"id": "s9"})]
    said[at] = said[at].model_copy(update={"example_apart": apart})
    published = analysis.model_copy(update={"statements": [rule, *said]})
    document = Publishing("en", Model("en")).document
    assert [d.example_apart for d in definitions_of(document, published)] == [None, apart]


def test_a_publish_is_never_kept_from_by_what_is_not_answered(caplog):
    model = Model("en", [LEFT, LEFT], [GONE])

    def refuse(_name: str) -> None:
        raise TimeoutError("busy")

    model.meanwhile = refuse
    work = Publishing("en", model)
    published = work.run()
    assert text_of(published) == SAID["en"]["wrong"]
    assert "document.examples_unasked error=TimeoutError" in caplog.text
    assert pending(work.records, "p")[0].meaning == SAID["en"]["wrong"]
    assert examples_key("p", "d", published.version) not in work.files.items


def test_what_comes_after_it_keeps_its_time(monkeypatch, caplog):
    short = Publishing("en", Model("en", [LEFT, LEFT], [GONE]))
    published = short.run(lambda: PUBLISH_RESERVE_S + BEGIN_S - 1)
    assert text_of(published) == SAID["en"]["wrong"] and short.model.asked == Counter()
    assert "document.examples_unasked error=Unread" in caplog.text
    long = Publishing("en", Model("en", [LEFT, LEFT], [GONE]))
    assert text_of(long.run(lambda: PUBLISH_RESERVE_S + BEGIN_S)) == SAID["en"]["result"]


@pytest.mark.parametrize("off", [{"document_calculations": False}, {"reading": "C"}, {}])
def test_a_document_no_calculation_is_read_of_is_asked_nothing(off):
    """Its page defines the word under a heading of it, as one that code reads is read."""
    model = Model("en", [LEFT, LEFT], [GONE])
    page = page_of("en").replace("# B", "# Wear")
    published = Publishing("en", model, page=page, **off).run()
    assert "definition" in {s.kind for s in published.statements} or "reading" not in off
    assert (model.asked[FOUND] > 0) is (not off)


def test_a_publish_that_failed_after_it_is_told_the_same(monkeypatch):
    model = Model("en", [LEFT, LEFT], [GONE])
    work = Publishing("en", model)
    keep = pipeline_module.save_analysis

    def fail(*_: Any) -> None:
        raise ConnectionError("lost")

    monkeypatch.setattr(pipeline_module, "save_analysis", fail)
    with pytest.raises(ConnectionError):
        work.run()
    asked = Counter(model.asked)
    monkeypatch.setattr(pipeline_module, "save_analysis", keep)
    work.pipeline.publish(work.event)
    published = load_analysis(work.files, "p", "d", work.event["version"])
    assert text_of(published) == SAID["en"]["result"] and model.asked == asked
