"""What a document's rules say of rows that repeat is read once its rules' roles are, measured on
the data, and kept beside its analysis; it is read again of other words, roles or tables alone, and
its calculations wait for it (application.documents.statement_repeats, document_pipeline)."""

import json
import logging
import sys
import threading
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from application.artifacts import InMemoryArtifactStore
from application.documents import statement_repeats as module
from application.documents.document_pipeline import DocumentPipeline, load_analysis
from application.documents.document_store import (
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
    save_analysis,
)
from application.documents.statement_bearings import CALL_RESERVE_S, WRITE_RESERVE_S, bearings_key
from application.documents.statement_repeats import (
    left_of,
    load_repeats,
    read_repeats,
    repeats_key,
)
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository
from core.analysis.athena import QueryFailed, QueryResult
from core.documents.bearings import PROMPT_VERSION as BEARINGS_VERSION
from core.documents.bearings import TOOL as BEARINGS_TOOL
from core.documents.model import Document, DocumentAnalysis, DocumentStatement, Evidence
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.rows_alike import RowsAlike
from core.query import document_repeats as core_module
from core.query.document_repeats import READINGS, TOOL, DocumentRepeats

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
sys.path.insert(0, str(Path(__file__).parent))
from test_document_repeats import (
    COPIES,
    EDITION,
    NEWEST,
    NOWHERE,
    SAME,
    SHEETS,
    SURVEY,
    left,
    other,
    rows,
)
from test_statement_units import of_no_unit

NOW = datetime(2026, 12, 28, tzinfo=UTC)
EACH_LANGUAGE = pytest.mark.parametrize("language", SAME)


def analysis(*texts: str) -> DocumentAnalysis:
    return DocumentAnalysis(
        project_id="p",
        document_id="d",
        version=3,
        content_version=2,
        created_at=NOW,
        model="reader",
        prompt_version="1",
        statements=[
            DocumentStatement(
                id=f"s{n}",
                kind="rule",
                text=text,
                evidence=Evidence(segment=0, start=0, end=len(text), quote=text),
            )
            for n, text in enumerate(texts)
        ],
    )


BOOK = analysis(SAME["en"], "Blank sheets do not count.")
ONE = rows(1, SAME["en"], "sheets.form_ref")


def roles(files: InMemoryDocumentFiles, *of: str | None) -> None:
    """What the reading before this one says of each statement of the book."""
    placed = [{"statement": f"s{n}", "role": role} for n, role in enumerate(of)]
    kept = {
        "project_id": "p",
        "document_id": "d",
        "analysis_version": 3,
        "model": "m",
        "prompt_version": BEARINGS_VERSION,
        "created_at": NOW.isoformat(),
        "bearings": placed,
    }
    files.put_json(bearings_key("p", "d", 3), json.dumps(kept))


def filed(*of: str | None) -> InMemoryDocumentFiles:
    files = InMemoryDocumentFiles()
    roles(files, *(of or ("once", "counts")))
    return files


class Client:
    """A model that gives every call these rules; `fails`: how many of its first do not
    answer."""

    def __init__(self, *rules: dict[str, Any], fails: int = 0):
        self.rules, self.fails = list(rules) or [ONE, other(2)], fails
        self.asked: list[dict[str, Any]] = []
        self.lock = threading.Lock()

    def converse(self, **request: Any) -> dict[str, Any]:
        with self.lock:
            self.asked.append(request)
            if len(self.asked) <= self.fails:
                raise TimeoutError("throttled")
        use = {"toolUse": {"name": TOOL, "input": {"rules": self.rules}}}
        return {"output": {"message": {"content": [use]}}, "usage": {"inputTokens": 1}}


class Source:
    """The project's data, of which each query answers the next of these rows; the bytes each
    was held to."""

    def __init__(self, *answers: list[int] | Exception):
        self.answers = list(answers)
        self.asked: list[tuple[str, str, int]] = []

    def __call__(self, source: str, sql: str, cap: int) -> QueryResult:
        self.asked.append((source, sql, cap))
        found = self.answers.pop(0)
        if isinstance(found, Exception):
            raise found
        return QueryResult(columns=[], rows=[[str(v) for v in found]], scanned_bytes=1)


# Of the sheets: three numbers with two each, alike in all of the other seven columns; and none
# of their marks.
ALIKE, NO_MARKS = [3, 6, 3, *[0] * 7], [0, 0, 0]


def no_model() -> Any:
    pytest.fail("a model was opened")


def no_knowledge() -> KnowledgeSnapshot:
    pytest.fail("the knowledge was opened")


def no_query(*_: Any) -> QueryResult:
    pytest.fail("a source was asked")


def read_of(
    files: InMemoryDocumentFiles,
    client: Any = None,
    source: Any = None,
    book: DocumentAnalysis = BOOK,
    view: KnowledgeSnapshot | None = SURVEY,
    **more: Any,
) -> DocumentRepeats | None:
    opened = (lambda: client) if client is not None else no_model
    return read_repeats(files, book, lambda: view, opened, "m", source, **more)


@EACH_LANGUAGE
def test_what_the_rules_say_is_read_once_measured_and_kept_beside_the_analysis(
    language: str, caplog: pytest.LogCaptureFixture
):
    files, book = filed("once", "once"), analysis(SAME[language], COPIES[language])
    client = Client(
        rows(1, SAME[language], "sheets.form_ref"),
        left(2, NOWHERE[language], "sheets.copy_of IS NOT NULL"),
    )
    source = Source(ALIKE, NO_MARKS)
    with caplog.at_level(logging.INFO):
        found = read_of(files, client, source, book)
    assert found is not None and len(client.asked) == READINGS
    assert (found.project_id, found.document_id, found.analysis_version, found.model) == (
        "p",
        "d",
        3,
        "m",
    )
    assert found.kinds == {"s0": "rows", "s1": "left_out"}
    [one, copies] = found.kept
    assert one.data is not None and (one.data.things, one.data.same, one.upheld) == (3, 3, True)
    assert copies.data is None and copies.upheld
    # Its table's source alone is asked, within what one table's measuring may scan.
    assert {s for s, _, _ in source.asked} == {"s"} and source.asked[0][2] == 2 * 1024**3
    assert repeats_key("p", "d", 3).endswith("/analysis/v0003.repeats.json")
    assert load_repeats(files, "p", "d", 3) == found
    assert '"upheld": 2' in caplog.text and '"measured": ["read"]' in caplog.text
    # Read again with its next registration, nothing is asked.
    assert read_of(files, None, no_query, book) == found
    assert not left_of(files, book, lambda: SURVEY).any


def test_the_model_is_shown_the_catalog_and_the_keys():
    client = Client()
    read_of(filed(), client, Source(ALIKE, NO_MARKS))
    told = [b["text"] for b in client.asked[0]["system"] if "text" in b]
    assert any(t.startswith("CATALOG") for t in told) and any(t.startswith("KEYS") for t in told)
    assert client.asked[0]["modelId"] == "m"


def test_a_document_that_says_of_nothing_that_it_is_counted_once_opens_nothing():
    files = filed("counts", "date")
    assert read_repeats(files, BOOK, no_knowledge, no_model, "m", no_query) is None
    assert not left_of(files, BOOK, no_knowledge).any
    unread = InMemoryDocumentFiles()  # what its rules bear on was not read yet
    assert read_repeats(unread, BOOK, no_knowledge, no_model, "m", no_query) is None
    # A project with no table has none to tell the rows on.
    for view in (None, SURVEY.model_copy(update={"tables": []})):
        assert read_of(filed(), None, no_query, view=view) is None


@pytest.mark.parametrize("other_now", ["words", "roles", "tables", "keys"])
def test_of_other_words_roles_or_tables_it_is_read_again(other_now: str):
    files = filed()
    first = read_of(files, Client(), Source(ALIKE, NO_MARKS))
    book, view = BOOK, SURVEY
    if other_now == "words":
        book = analysis(SAME["en"], "A sheet of no answers does not count.")
    if other_now == "roles":
        roles(files, "once", "missing")
    if other_now in ("tables", "keys"):
        of = SURVEY.table(SHEETS)
        now = {"tables": {"label": "Papers"}, "keys": {"key_verified": False}}[other_now]
        tables = [of.model_copy(update=now) if t.id == SHEETS else t for t in SURVEY.tables]
        view = SURVEY.model_copy(update={"tables": tables})
    assert left_of(files, book, lambda: view).any
    # What was read of the others stays until it is answered.
    assert read_of(files, Client(fails=9), no_query, book, view) == first
    client = Client()
    again = read_of(files, client, Source(ALIKE, NO_MARKS), book, view)
    assert len(client.asked) == READINGS and first is not None and again is not None
    assert again.basis != first.basis and load_repeats(files, "p", "d", 3) == again


def test_a_rule_a_call_did_not_answer_is_read_with_the_next_registration(
    monkeypatch: pytest.MonkeyPatch,
):
    files = filed()
    # Of one reading of two nothing is known.
    assert read_of(files, Client(fails=1), no_query) is None
    assert left_of(files, BOOK, lambda: SURVEY).any
    # Of a longer book, what both readings of a part say is kept, and the rest is left.
    monkeypatch.setattr(core_module, "RULES_AT_ONCE", 1)

    class Part(Client):
        def converse(self, **request: Any) -> dict[str, Any]:
            if '"n": 2' in request["messages"][0]["content"][0]["text"]:
                raise TimeoutError("throttled")
            return super().converse(**request)

    found = read_of(files, Part(ONE), Source(ALIKE, NO_MARKS))
    assert found is not None and (found.unread, len(found.kept)) == (["s1"], 1)
    assert left_of(files, BOOK, lambda: SURVEY).any
    again = read_of(files, Client(), Source(ALIKE, NO_MARKS))
    assert again is not None and not again.unread and len(again.kept) == 1


def test_where_no_call_answers_nothing_is_kept(caplog: pytest.LogCaptureFixture):
    files = filed()
    assert read_of(files, Client(fails=9), no_query) is None
    assert load_repeats(files, "p", "d", 3) is None and "TimeoutError" in caplog.text


def test_rows_are_measured_by_what_they_are_not_put_in_order_by(monkeypatch: pytest.MonkeyPatch):
    """Two editions of one number differ in their edition, whatever else they are alike in."""
    ordered: list[list[str]] = []
    read_alike = module.read_alike

    def noted(*of: Any, order: list[str], **more: Any) -> RowsAlike:
        ordered.append(order)
        return read_alike(*of, order=order, **more)

    monkeypatch.setattr(module, "read_alike", noted)
    by = {"which": NEWEST["en"], "order": ["sheets.edition DESC", "sheets.read_at DESC"]}
    for more, order in ((by, ["edition", "read_at"]), ({}, [])):
        book = analysis(EDITION["en"])
        client = Client(rows(1, EDITION["en"], "sheets.form_ref", **more))
        read_of(filed("once"), client, Source(ALIKE, NO_MARKS), book)
        assert ordered.pop() == order


def test_what_could_not_be_measured_is_measured_with_the_next_registration():
    files = filed()
    found = read_of(files, Client(), Source(QueryFailed("SLOW")))
    assert found is not None and found.kept[0].data is not None
    assert (found.kept[0].data.outcome, found.kept[0].upheld) == ("failed", False)
    assert left_of(files, BOOK, lambda: SURVEY).any
    # The source gone, the rule is kept all the same.
    gone = Source(LookupError("no such source"))
    found = read_of(files, None, gone)
    assert found is not None and found.kept[0].data is not None
    assert found.kept[0].data.reason == "LookupError"
    again = read_of(files, None, Source(ALIKE, NO_MARKS))
    assert again is not None and again.kept[0].upheld
    assert load_repeats(files, "p", "d", 3) == again


def test_what_was_measured_of_one_rule_stays_as_it_was_when_another_is():
    files = filed()
    found = read_of(files, Client(), Source(ALIKE, NO_MARKS))
    assert found is not None
    [one] = found.kept
    slow = one.model_copy(update={"data": RowsAlike(outcome="failed", reason="SLOW")})
    two = found.model_copy(update={"kept": [one, slow]})
    files.put_json(repeats_key("p", "d", 3), two.model_dump_json())
    # The source answers the queries of one of them.
    again = read_of(files, None, Source(ALIKE, NO_MARKS))
    assert again is not None and again.kept == [one, one]


def test_what_a_rule_was_given_up_for_is_kept_with_it():
    """No column is of the name its reading said, and told so the model reads nothing of it."""

    class Told(Client):
        def converse(self, **request: Any) -> dict[str, Any]:
            first = len(request["messages"]) == 1
            said = rows(1, SAME["en"], "sheets.number") if first else other(1)
            return Client(said, other(2)).converse(**request)

    files = filed()
    found = read_of(files, Told(), no_query)
    assert found is not None and not found.kept and found.lost == {"s0": "not_read"}
    assert load_repeats(files, "p", "d", 3) == found


def test_what_one_may_not_scan_is_not_asked_again():
    files = filed()

    class Dear(Source):
        def __call__(self, *of: Any) -> QueryResult:
            found = super().__call__(*of)
            return QueryResult(columns=[], rows=found.rows, scanned_bytes=2 * 1024**3)

    found = read_of(files, Client(), Dear(ALIKE))
    assert found is not None and found.kept[0].data is not None
    assert (found.kept[0].data.outcome, found.kept[0].upheld) == ("over_budget", False)
    assert not left_of(files, BOOK, lambda: SURVEY).any
    assert read_of(files, None, no_query) == found


def test_without_a_source_to_ask_a_rule_is_kept_and_not_borne_out():
    files = filed()
    found = read_of(files, Client(), None)
    assert found is not None and found.kept[0].data is None and not found.kept[0].upheld
    assert left_of(files, BOOK, lambda: SURVEY).any


def test_a_call_is_begun_only_with_the_time_one_may_take(monkeypatch: pytest.MonkeyPatch):
    files = filed()
    assert read_of(files, None, no_query, remaining_s=lambda: CALL_RESERVE_S - 1.0) is None
    assert load_repeats(files, "p", "d", 3) is None
    # Time enough to read, and none to measure.
    left = [900.0]

    def slow(*of: Any, **more: Any) -> Any:
        found = core_module.read(*of, **more)
        left[0] = WRITE_RESERVE_S
        return found

    monkeypatch.setattr(module, "read", slow)
    found = read_of(files, Client(), no_query, remaining_s=lambda: left[0])
    assert found is not None and found.kept[0].data is not None
    assert found.kept[0].data.outcome == "over_time"
    assert left_of(files, BOOK, lambda: SURVEY).any


def test_nothing_is_kept_of_an_analysis_the_document_no_longer_holds():
    files = filed()
    found = read_of(files, Client(), Source(ALIKE, NO_MARKS), current=lambda: False)
    assert found is None and load_repeats(files, "p", "d", 3) is None


def test_what_this_release_cannot_read_is_as_never_read(caplog: pytest.LogCaptureFixture):
    files = filed()
    files.put_json(repeats_key("p", "d", 3), '{"kept": 1}')
    assert load_repeats(files, "p", "d", 3) is None
    assert "document.repeats_unreadable document=d v3" in caplog.text
    found = read_of(files, Client(), Source(ALIKE, NO_MARKS))
    assert found is not None and load_repeats(files, "p", "d", 3) == found
    broken = SimpleNamespace(get_json=lambda _key: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        load_repeats(broken, "p", "d", 3)  # type: ignore[arg-type]


# ---- in the pipeline ---------------------------------------------------------------------------


class Model:
    """The reader of a document's rules, noting which reading each call was of."""

    def __init__(self, done: list[str], fails: str = "", role: str = "once"):
        self.done, self.fails, self.role = done, fails, role
        self.lock = threading.Lock()

    def converse(self, **request: Any) -> dict[str, Any]:
        if (none := of_no_unit(request)) is not None:
            return none
        name = request["toolConfig"]["tools"][0]["toolSpec"]["name"]
        with self.lock:
            self.done.append({BEARINGS_TOOL: "roles", TOOL: "repeats"}[name])
        if name == self.fails:
            raise TimeoutError("throttled")
        shown = json.loads(request["messages"][0]["content"][0]["text"])
        said: Any = [ONE, other(2)]
        if name == BEARINGS_TOOL:
            said = [{"n": r["n"], "on": [], "role": self.role} for r in shown["rules"]]
        use = {"toolUse": {"name": name, "input": {"rules": said}}}
        return {"output": {"message": {"content": [use]}}, "usage": {"inputTokens": 1}}


class Registry:
    """The definitions' registry, noting each registration and calculation in `done`."""

    def __init__(self, done: list[str]):
        self.done = done

    def counted_with(self, *_: Any) -> list[str]:
        return []

    def document(self, *_: Any, comparer: Any, **__: Any) -> None:
        read = comparer.calculations is not None
        self.done.append("registered with calculations" if read else "registered")

    def calculate(self, _document: Document, calculations: Any) -> int:
        self.done.append("calculated")
        calculations.left = 0
        return 1

    def definitions(self, *_: Any) -> list[Any]:
        return []


def pipeline_of(
    model: Model, source: Any = None, view: KnowledgeSnapshot | None = SURVEY, **held: Any
) -> tuple[DocumentPipeline, Document]:
    book = analysis(SAME["en"], "Blank sheets do not count.")
    # A rule is read for what it bears on where something is defined.
    figure = book.statements[1].model_copy(update={"id": "m", "kind": "metric", "term": "Returns"})
    save = book.model_copy(update={"statements": [*book.statements, figure]})
    pipeline = DocumentPipeline(
        InMemoryDocumentRepository(),
        InMemoryDocumentFiles(),
        InMemoryArtifactStore(),
        InMemoryKnowledgeRepository(),
        "reader",
        query_factory=lambda *_: pytest.fail("This test must not query a source"),
        model_client=lambda: model,
        **held,
    )
    document = Document(
        id="d",
        project_id="p",
        name="b.md",
        media_type="text/markdown",
        uploaded_by="editor",
        uploaded_at=NOW,
        status="analyzed",
        analysis_version=3,
    )
    pipeline.documents.put_new(document)
    save_analysis(pipeline.files, save)
    pipeline._snapshot = lambda _project: view  # type: ignore[method-assign]
    pipeline._measure = lambda _document: source or Source(ALIKE, NO_MARKS)  # type: ignore[method-assign]
    pipeline.expansion = Registry(model.done)  # type: ignore[assignment]
    return pipeline, document


def test_repeated_rows_are_read_after_the_roles_and_before_the_calculations():
    done: list[str] = []
    pipeline, document = pipeline_of(Model(done))
    pipeline._after_publish(document, load_analysis(pipeline.files, "p", "d", 3))
    read_each = ["roles"] * 2 + ["repeats"] * READINGS
    assert done == ["registered", *read_each, "calculated"]
    found = load_repeats(pipeline.files, "p", "d", 3)
    assert found is not None and [x.upheld for x in found.kept] == [True]
    # Registered again with nothing left to read, its calculations are read with it.
    done.clear()
    assert pipeline.register_again("p", "d") and done == ["registered with calculations"]
    # On tables that are others now, they wait for the rules to be read on those.
    of = SURVEY.table(SHEETS).model_copy(update={"label": "Papers"})
    now = SURVEY.model_copy(update={"tables": [of if t.id == SHEETS else t for t in SURVEY.tables]})
    pipeline._snapshot = lambda _project: now  # type: ignore[method-assign]
    done.clear()
    assert pipeline.register_again("p", "d")
    assert done == ["registered", *["repeats"] * READINGS, "calculated"]


def test_a_document_no_rule_of_which_says_so_is_asked_nothing_more():
    done: list[str] = []
    pipeline, document = pipeline_of(Model(done, role="counts"))
    pipeline._after_publish(document, load_analysis(pipeline.files, "p", "d", 3))
    assert done == ["registered", "roles", "roles", "calculated"]


def test_the_round_after_the_roles_goes_on_until_they_are_read():
    """In an invocation of its own: one with no time left for a call leaves the calculations to
    the next, and one of a page read by code reads none."""
    done: list[str] = []
    pipeline, document = pipeline_of(Model(done), start_bearings=lambda *_: done.append("started"))
    pipeline._after_publish(document, load_analysis(pipeline.files, "p", "d", 3))
    assert done == ["registered", "started"]
    # Its roles are read, and the time is short before the rest is.
    left = iter([900.0] * 6)
    more = pipeline.bearings_round("p", "d", lambda: next(left, 100.0))
    assert more["more"] and "calculated" not in done and "roles" in done
    done.clear()
    assert pipeline.bearings_round("p", "d") == {"document": "d", "more": False}
    assert done == ["repeats"] * READINGS + ["calculated"]


def test_nothing_is_kept_of_a_document_published_again_while_its_rows_were_measured():
    pipeline, document = pipeline_of(Model([]))

    class Later(Source):
        def __call__(self, *of: Any) -> QueryResult:
            pipeline.documents.put(document.model_copy(update={"analysis_version": 4}))
            return super().__call__(*of)

    pipeline._measure = lambda _document: Later(ALIKE, NO_MARKS)  # type: ignore[method-assign]
    pipeline.bearings_round("p", "d")
    assert load_repeats(pipeline.files, "p", "d", 3) is None


def test_a_reading_that_fails_leaves_the_calculations_to_the_words(
    caplog: pytest.LogCaptureFixture,
):
    done: list[str] = []
    pipeline, document = pipeline_of(Model(done, fails=TOOL))
    pipeline._after_publish(document, load_analysis(pipeline.files, "p", "d", 3))
    assert done[-1] == "calculated" and load_repeats(pipeline.files, "p", "d", 3) is None

    def broken(_project: str) -> KnowledgeSnapshot:
        raise RuntimeError("the store did not answer")

    done.clear()
    pipeline, document = pipeline_of(Model(done))
    pipeline._snapshot = broken  # type: ignore[method-assign]
    assert pipeline.bearings_round("p", "d") == {"document": "d", "more": False}
    assert (
        done == ["roles", "roles", "calculated"] and "of repeated rows was not read" in caplog.text
    )
