"""In which unit a document says its data is kept is read once, with its rules, and kept beside its
analysis: the statements that speak of one are found for the words as they are, what they say of
the columns is read again for others, and a document that says of no data in which unit it is kept
is asked nothing more (application.documents.statement_units, document_pipeline)."""

import json
import logging
import sys
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from application.artifacts import InMemoryArtifactStore
from application.documents.document_pipeline import DocumentPipeline
from application.documents.document_store import (
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
    save_analysis,
)
from application.documents.statement_bearings import CALL_RESERVE_S
from application.documents.statement_units import (
    left_of,
    load_units,
    read_units,
    units_key,
)
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository
from core.documents.model import Document, DocumentAnalysis, DocumentStatement, Evidence
from core.knowledge.model import KnowledgeSnapshot
from core.query.document_units import FOUND, MOST_STATEMENTS, READINGS, TOOL, DocumentUnits

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_document_units import (
    BOTH,
    CENTS_SAID,
    DOLLARS_SAID,
    IN_CENTS,
    IN_DOLLARS,
    SHOP,
    TAKEN,
    TILL,
    given,
    kept,
    unit,
)

NOW = datetime(2026, 12, 30, tzinfo=UTC)
EACH_LANGUAGE = pytest.mark.parametrize("language", IN_CENTS)
# How many calls a document that says so is read by: one to find what speaks of a unit.
CALLS = 1 + READINGS


def analysis(*texts: str, document: str = "d", version: int = 3) -> DocumentAnalysis:
    return DocumentAnalysis(
        project_id="p",
        document_id=document,
        version=version,
        content_version=2,
        created_at=NOW,
        model="reader",
        prompt_version="1",
        statements=[
            DocumentStatement(
                id=f"s{n}",
                kind="fact",
                text=text,
                evidence=Evidence(segment=0, start=0, end=len(text), quote=text),
            )
            for n, text in enumerate(texts)
        ],
    )


BOOK = analysis(*BOTH)


class Client:
    """A model that finds these statements, and says these units of the columns; `fails`: which of
    its calls do not answer, by their order."""

    def __init__(self, found: Any = None, *units: dict[str, Any], fails: tuple[int, ...] = ()):
        self.found = {"kept": [1], "given": [2]} if found is None else found
        self.units, self.fails = list(units) or [unit(TAKEN)], fails
        self.asked: list[str] = []
        self.requests: list[dict[str, Any]] = []
        self.lock = threading.Lock()

    def converse(self, **request: Any) -> dict[str, Any]:
        tool = request["toolConfig"]["toolChoice"]["tool"]["name"]
        with self.lock:
            self.asked.append(tool)
            self.requests.append(request)
            if len(self.asked) in self.fails:
                raise TimeoutError("throttled")
        wrote = self.found if tool == FOUND else {"units": self.units}
        use = {"toolUse": {"name": tool, "input": wrote}}
        return {"output": {"message": {"content": [use]}}, "usage": {"inputTokens": 1}}


def of_no_unit(request: dict[str, Any]) -> dict[str, Any] | None:
    """What a model says of a document none of whose statements speaks of a unit; None for any
    other call. For the tests of what else is read with a document."""
    if request["toolConfig"]["tools"][0]["toolSpec"]["name"] != FOUND:
        return None
    answered: dict[str, Any] = Client({"kept": [], "given": []}).converse(**request)
    return answered


def no_model() -> Any:
    pytest.fail("a model was opened")


def nothing() -> Any:
    pytest.fail("the knowledge was opened")


def read_of(
    files: InMemoryDocumentFiles,
    client: Any = None,
    book: DocumentAnalysis = BOOK,
    view: KnowledgeSnapshot | None = SHOP,
    **more: Any,
) -> DocumentUnits | None:
    opened = (lambda: client) if client is not None else no_model
    return read_units(files, book, lambda: view, opened, "m", **more)


def is_left(
    files: InMemoryDocumentFiles,
    book: DocumentAnalysis = BOOK,
    view: KnowledgeSnapshot | None = SHOP,
) -> bool:
    return left_of(files, book, lambda: view).any


def of_columns(**more: Any) -> KnowledgeSnapshot:
    """The shop with its takings described otherwise."""
    till = SHOP.table(TILL)
    now = [c.model_copy(update=more) if c.name == "taken" else c for c in till.columns]
    tables = [till.model_copy(update={"columns": now}) if t.id == TILL else t for t in SHOP.tables]
    return SHOP.model_copy(update={"tables": tables})


@EACH_LANGUAGE
def test_the_unit_is_read_once_and_kept_beside_the_analysis(
    language: str, caplog: pytest.LogCaptureFixture
):
    files, book = InMemoryDocumentFiles(), analysis(IN_CENTS[language], IN_DOLLARS[language])
    said = unit(
        TAKEN, kept=kept(quote=CENTS_SAID[language]), given=given(quote=DOLLARS_SAID[language])
    )
    client = Client(None, said)
    with caplog.at_level(logging.INFO):
        found = read_of(files, client, book)
    assert found is not None and client.asked == [FOUND, *[TOOL] * READINGS]
    assert (found.document_id, found.analysis_version, found.model) == ("d", 3, "m")
    assert (found.says_kept, found.says_given) == (["s0"], ["s1"])
    [one] = found.kept
    assert (one.table, one.columns, one.by, one.turned) == (TILL, ["taken"], 100, True)
    assert units_key("p", "d", 3).endswith("/analysis/v0003.units.json")
    assert load_units(files, "p", "d", 3) == found
    assert '"says": [1, 1], "columns": 1, "turned": 1' in caplog.text
    # Read again with its next registration, nothing is asked.
    assert read_of(files, None, book) == found and not is_left(files, book)


def test_the_columns_are_shown_to_the_one_that_says_which_they_are():
    client = Client()
    read_of(InMemoryDocumentFiles(), client)
    first, *rest = [json.dumps(r["system"], ensure_ascii=False) for r in client.requests]
    assert "taken" not in first and all("taken" in x for x in rest)
    [asked] = [b["text"] for b in client.requests[-1]["messages"][0]["content"]]
    beside = [{"n": 1, "says": BOTH[0]}, {"n": 2, "says": BOTH[1]}]
    assert json.loads(asked) == {"sections": [{"heading": "", "statements": beside}]}


def test_a_document_that_says_it_of_no_data_is_asked_once_and_never_again():
    """That its reports are in dollars says nothing of any column: whatever the project's are."""
    files, client = InMemoryDocumentFiles(), Client({"kept": [], "given": [2]})
    found = read_of(files, client)
    assert found is not None and client.asked == [FOUND]
    assert (found.says_kept, found.says_given, found.kept) == ([], ["s1"], [])
    assert not left_of(files, BOOK, nothing).any
    assert read_units(files, BOOK, nothing, no_model, "m") == found


def test_a_document_that_states_nothing_opens_nothing():
    files, empty = InMemoryDocumentFiles(), analysis()
    assert read_units(files, empty, nothing, no_model, "m") is None
    assert not left_of(files, empty, nothing).any


@pytest.mark.parametrize("view", [None, SHOP.model_copy(update={"tables": []})])
def test_a_project_with_no_column_of_numbers_has_none_kept_in_a_unit(view: Any):
    files = InMemoryDocumentFiles()
    assert read_of(files, view=view) is None and not is_left(files, view=view)


def test_of_other_words_it_is_found_again_and_of_other_columns_read_alone():
    files = InMemoryDocumentFiles()
    first = read_of(files, Client())
    now = of_columns(unit="cents of a dollar")
    assert is_left(files, view=now)
    client = Client(None, unit(TAKEN, given=given(by=1000)))
    second = read_of(files, client, view=now)
    assert second is not None and client.asked == [TOOL] * READINGS
    assert second.kept[0].by == 1000 and first is not None and first.kept[0].by == 100
    # What is no column of numbers changes nothing of it.
    assert not is_left(files, view=now.model_copy(update={"metrics": [], "terms": []}))
    other = analysis(BOTH[0], "Every amount is shown in dollars.")
    assert is_left(files, other, now)
    client = Client({"kept": [1], "given": []}, unit(TAKEN, given=None))
    third = read_of(files, client, other, now)
    assert third is not None and client.asked == [FOUND, *[TOOL] * READINGS]
    assert third.kept[0].given is None and load_units(files, "p", "d", 3) == third


def test_what_did_not_answer_is_asked_by_the_next_run_alone(caplog: pytest.LogCaptureFixture):
    files = InMemoryDocumentFiles()
    assert read_of(files, Client(fails=(1,))) is None and is_left(files)
    assert load_units(files, "p", "d", 3) is None
    assert "document.units_unfound error=TimeoutError" in caplog.text
    # The statements found are kept, and what they say of the columns is left.
    found = read_of(files, Client(fails=(3,)))
    assert found is not None and (found.says_kept, found.kept, found.basis) == (["s0"], [], "")
    assert "document.units_failed ['TimeoutError']" in caplog.text and is_left(files)
    client = Client()
    found = read_of(files, client)
    assert found is not None and client.asked == [TOOL] * READINGS
    assert [x.columns for x in found.kept] == [["taken"]] and not is_left(files)


def test_a_reading_that_fails_leaves_what_was_read_of_other_columns_to_be_read_again():
    files = InMemoryDocumentFiles()
    read_of(files, Client())
    now = of_columns(label="Takings")
    found = read_of(files, Client(fails=(1, 2)), view=now)
    # What it said of the columns as they were is not said of these.
    assert found is not None and found.kept == [] and is_left(files, view=now)
    assert read_of(files, Client(), view=now) == load_units(files, "p", "d", 3)


def test_a_call_is_begun_only_with_the_time_one_may_take():
    files = InMemoryDocumentFiles()
    short = CALL_RESERVE_S - 1.0
    assert read_of(files, remaining_s=lambda: short) is None and is_left(files)
    # Time to find them, and none to read the columns.
    left = [900.0]

    class Slow(Client):
        def converse(self, **request: Any) -> dict[str, Any]:
            left[0] = short
            return super().converse(**request)

    client = Slow()
    found = read_of(files, client, remaining_s=lambda: left[0])
    assert found is not None and client.asked == [FOUND]
    assert found.says_kept == ["s0"] and found.basis == "" and is_left(files)


def test_nothing_is_kept_of_an_analysis_the_document_no_longer_holds():
    files = InMemoryDocumentFiles()
    assert read_of(files, Client(), current=lambda: False) is None
    assert load_units(files, "p", "d", 3) is None


def test_what_this_release_cannot_read_is_as_never_read(caplog: pytest.LogCaptureFixture):
    files = InMemoryDocumentFiles()
    files.put_json(units_key("p", "d", 3), '{"kept": 1}')
    assert load_units(files, "p", "d", 3) is None
    assert "document.units_unreadable document=d v3" in caplog.text
    found = read_of(files, Client())
    assert found is not None and load_units(files, "p", "d", 3) == found
    broken = SimpleNamespace(get_json=lambda _key: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        load_units(broken, "p", "d", 3)  # type: ignore[arg-type]


def test_a_document_of_many_such_statements_is_asked_of_the_first_that_say_what_is_kept():
    many = MOST_STATEMENTS + 3
    book = analysis(*(f"The file of {n} is written in cents." for n in range(many)), BOTH[1])
    client = Client({"kept": [*range(1, many + 1)], "given": [many + 1]}, *[])
    read_of(InMemoryDocumentFiles(), client, book)
    [asked] = [b["text"] for b in client.requests[-1]["messages"][0]["content"]]
    [section] = json.loads(asked)["sections"]
    assert [x["n"] for x in section["statements"] if "n" in x] == [*range(1, MOST_STATEMENTS + 1)]


# ---- in the pipeline ---------------------------------------------------------------------------


class Registry:
    """The definitions' registry, noting in `done` each registration and calculation."""

    def __init__(self, done: list[str]):
        self.done = done

    def counted_with(self, *_: Any) -> list[str]:
        return []

    def document(self, *_: Any, **__: Any) -> None:
        self.done.append("registered")

    def calculate(self, document: Document, calculations: Any) -> int:
        self.done.append(f"calculated {document.id}")
        calculations.left = 0
        return 1

    def definitions(self, _project: str, _documents: Any) -> list[Any]:
        return []


def pipeline_of(
    client: Client, done: list[str], *texts: str, media: str = "text/markdown", **held: Any
) -> DocumentPipeline:
    """A document published, none of whose statements is a rule."""
    pipeline = DocumentPipeline(
        InMemoryDocumentRepository(),
        InMemoryDocumentFiles(),
        InMemoryArtifactStore(),
        InMemoryKnowledgeRepository(),
        "reader",
        query_factory=lambda *_: pytest.fail("This test must not query a source"),
        model_client=lambda: client,
        **held,
    )
    pipeline._snapshot = lambda _project: SHOP  # type: ignore[method-assign]
    pipeline.expansion = Registry(done)  # type: ignore[assignment]
    save_analysis(pipeline.files, analysis(*(texts or BOTH)))
    pipeline.documents.put_new(
        Document(
            id="d",
            project_id="p",
            name="d.md",
            media_type=media,
            uploaded_by="editor",
            uploaded_at=NOW,
            status="analyzed",
            analysis_version=3,
        )
    )
    return pipeline


def test_a_document_is_read_so_when_it_is_registered():
    done, client = [], Client()
    pipeline = pipeline_of(client, done)
    assert pipeline.register_again("p", "d") and len(client.asked) == CALLS
    found = load_units(pipeline.files, "p", "d", 3)
    assert found is not None and [x.columns for x in found.kept] == [["taken"]]
    # Registered again with nothing left, nothing more is asked.
    assert pipeline.register_again("p", "d") and len(client.asked) == CALLS
    assert pipeline.bearings_round("p", "d") == {"document": "d", "more": False}
    assert len(client.asked) == CALLS


def test_it_is_read_in_an_invocation_of_its_own_where_the_rules_are():
    done, client = [], Client()
    pipeline = pipeline_of(client, done, start_bearings=lambda *_: done.append("started"))
    assert pipeline.register_again("p", "d")
    assert done == ["registered", "started"] and client.asked == []
    # With too little time for a call, the next one reads it, and the calculations after it.
    left = [float(CALL_RESERVE_S) - 1]
    assert pipeline.bearings_round("p", "d", lambda: left[0]) == {"document": "d", "more": True}
    assert client.asked == [] and done == ["registered", "started"]
    left[0] = 900.0
    assert pipeline.bearings_round("p", "d", lambda: left[0]) == {"document": "d", "more": False}
    assert len(client.asked) == CALLS and done[-1] == "calculated d"


def test_none_is_read_where_no_rule_is():
    client = Client()
    pipeline = pipeline_of(client, [], document_bearings=False)
    assert pipeline.register_again("p", "d") and client.asked == []


def test_a_page_read_by_code_is_asked_nothing(monkeypatch: pytest.MonkeyPatch):
    client = Client()
    pipeline = pipeline_of(client, [])
    monkeypatch.setattr(pipeline, "_by_code", lambda _document: True)
    assert pipeline.bearings_round("p", "d")["more"] is False and client.asked == []


@pytest.mark.parametrize("broken", ["the model", "the knowledge"])
def test_a_reading_that_fails_leaves_the_document_as_it_was(
    broken: str, caplog: pytest.LogCaptureFixture
):
    done: list[str] = []
    client = Client(fails=(1,)) if broken == "the model" else Client()
    pipeline = pipeline_of(client, done)
    if broken == "the knowledge":
        pipeline._snapshot = lambda _project: 1 / 0  # type: ignore[method-assign]
    assert pipeline.bearings_round("p", "d") == {"document": "d", "more": False}
    assert load_units(pipeline.files, "p", "d", 3) is None and done == ["calculated d"]
    said = "units_unfound" if broken == "the model" else "what d says of units was not found"
    assert said in caplog.text


def test_nothing_is_kept_of_a_document_published_again_while_it_was_read():
    class Later(Client):
        def converse(self, **request: Any) -> dict[str, Any]:
            held = pipeline.documents.get("p", "d")
            assert held is not None
            pipeline.documents.put(held.model_copy(update={"analysis_version": 4}))
            return super().converse(**request)

    client = Later()
    pipeline = pipeline_of(client, [])
    pipeline.bearings_round("p", "d")
    assert client.asked and load_units(pipeline.files, "p", "d", 3) is None


def test_a_failure_while_reading_is_no_failure_of_the_round(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    from application.documents import statement_units as module

    done: list[str] = []
    pipeline = pipeline_of(Client(), done)

    def fails(*_: Any, **__: Any) -> Callable[..., Any]:
        raise RuntimeError("the store did not answer")

    monkeypatch.setattr(module, "read_units", fails)
    assert pipeline.bearings_round("p", "d") == {"document": "d", "more": False}
    assert "what d says of units was not read" in caplog.text and done == ["calculated d"]
