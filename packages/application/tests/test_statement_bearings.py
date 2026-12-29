"""What a document's rules bear on is read after the document is published, twice at once, and
kept beside its analysis: only what was left is read again, nothing read is lost, and it is never
in the publication's way."""

import json
import logging
import threading
from collections.abc import Sequence
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from application.artifacts import InMemoryArtifactStore
from application.documents import statement_bearings as module
from application.documents.document_pipeline import DocumentPipeline
from application.documents.document_store import (
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
    outline_key,
    save_analysis,
)
from application.documents.statement_bearings import (
    CALL_RESERVE_S,
    bearings_key,
    left_of,
    load_bearings,
    read_bearings,
    sections_of,
)
from application.knowledge.document_definitions import OutOfTime
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository
from core.bedrock import LONG_CALL_READ_S
from core.documents import bearings as core_bearings
from core.documents.bearings import PROMPT_VERSION, TOOL
from core.documents.model import (
    Document,
    DocumentAnalysis,
    DocumentSource,
    DocumentStatement,
    Evidence,
    Outline,
    OutlineItem,
)

NOW = datetime(2026, 12, 24, tzinfo=UTC)


def said(n: int, kind: str, text: str, term: str = "", segment: int = 0) -> DocumentStatement:
    at = Evidence(segment=segment, start=0, end=len(text), quote=text)
    return DocumentStatement(id=f"s{n}", kind=kind, term=term, text=text, evidence=at)


def analysis(*statements: DocumentStatement) -> DocumentAnalysis:
    return DocumentAnalysis(
        project_id="p",
        document_id="d",
        version=3,
        content_version=2,
        created_at=NOW,
        model="reader",
        prompt_version="1",
        statements=list(statements),
    )


BOOK = analysis(
    said(0, "metric", "Timely returns over completed loans.", "On-time rate"),
    said(1, "rule", "A second scan moves nothing.", segment=1),
    said(2, "rule", "Days are counted in UTC.", segment=1),
)


def book(rules: int, defines: int = 1) -> DocumentAnalysis:
    """One of `rules` rules after what it defines: s1 to s<rules> where it defines one."""
    words = [said(i, "metric", f"figure {i}", f"F{i}") for i in range(defines)]
    return analysis(*words, *(said(defines + i, "rule", f"rule {i}") for i in range(rules)))


def ids(rules: range) -> list[str]:
    return [f"s{i}" for i in rules]


class Client:
    """A model answering every rule asked, but those of `silent`; one asked of a rule of
    `failing` does not answer at all."""

    def __init__(
        self,
        silent: set[int] | None = None,
        fails: bool = False,
        failing: set[int] | None = None,
    ) -> None:
        self.silent, self.fails, self.asked = silent or set(), fails, []
        self.failing = failing or set()

    @property
    def rules(self) -> list[list[int]]:
        """The numbers of the rules each part was asked of, by both readings."""
        each = sorted([r["n"] for r in shown["rules"]] for _, shown in self.asked)
        assert each[::2] == each[1::2]
        return each[::2]

    def converse(self, **request: Any) -> dict[str, Any]:
        if self.fails:
            raise TimeoutError("model unavailable")
        shown = json.loads(request["messages"][0]["content"][0]["text"])
        self.asked.append((request["modelId"], shown))
        if any(r["n"] in self.failing for r in shown["rules"]):
            raise TimeoutError("throttled")
        rules = [
            {"n": r["n"], "on": [1], "role": "once"}
            for r in shown["rules"]
            if r["n"] not in self.silent
        ]
        use = {"toolUse": {"name": TOOL, "input": {"rules": rules}}}
        return {"output": {"message": {"content": [use]}}, "usage": {"inputTokens": 1}}


def test_what_the_rules_bear_on_is_read_once_and_kept_beside_the_analysis():
    files, client = InMemoryDocumentFiles(), Client()
    assert load_bearings(files, "p", "d", 3) is None
    found = read_bearings(files, BOOK, lambda: client, "m")
    assert found is not None and [(b.statement, b.on) for b in found.bearings] == [
        ("s1", ["s0"]),
        ("s2", ["s0"]),
    ]
    assert (found.project_id, found.document_id, found.analysis_version, found.model) == (
        "p",
        "d",
        3,
        "m",
    )
    assert bearings_key("p", "d", 3).endswith("/analysis/v0003.bearings.json")
    assert load_bearings(files, "p", "d", 3) == found
    # A publication run again, or its definitions registered again, asks nothing.
    assert read_bearings(files, BOOK, lambda: pytest.fail("asked again"), "m") == found
    assert client.rules == [[2, 3]]


def test_the_two_readings_are_asked_at_once_and_what_either_says_of_everything_is_kept(caplog):
    """One after another they would take twice the time a document's publish has for them."""
    files, both = InMemoryDocumentFiles(), threading.Barrier(2, timeout=30)

    class Parting(Client):
        def converse(self, **request: Any) -> dict[str, Any]:
            answer = super().converse(**request)
            if both.wait() == 0:
                [use] = answer["output"]["message"]["content"]
                use["toolUse"]["input"]["rules"][1] = {"n": 3, "every": True, "role": "once"}
            return answer

    with caplog.at_level(logging.INFO):
        found = read_bearings(files, BOOK, Parting, "m")
    assert found is not None and not both.broken
    assert [(b.on, b.every) for b in found.bearings] == [(["s0"], False), ([], True)]
    assert '"of_every": 1' in caplog.text and '"apart": {"every": 1}' in caplog.text


def test_the_reader_is_shown_the_heading_each_statement_stands_under():
    files, client = InMemoryDocumentFiles(), Client()
    assert sections_of(files, BOOK) == {}
    outline = Outline(
        document_id="d",
        items=[
            OutlineItem(index=0, kind="section", title="2. Returns"),
            OutlineItem(index=1, kind="section", title="1. General"),
        ],
    )
    # The outline of the content it was read on, not of a later one.
    files.put_json(outline_key("p", "d", 2), outline.model_dump_json())
    read_bearings(files, BOOK, lambda: client, "m")
    [(model, shown), again] = client.asked
    assert again == (model, shown)
    assert model == "m" and shown["sections"] == ["2. Returns", "1. General"]
    assert [r["in"] for r in shown["rules"]] == ["1. General", "1. General"]


def test_a_rule_left_is_read_with_the_next_registration_and_it_alone():
    files, client = InMemoryDocumentFiles(), Client()
    found = read_bearings(files, BOOK, lambda: Client({3}), "m")
    assert found is not None and found.unread == ["s2"] and len(found.bearings) == 1
    again = read_bearings(files, BOOK, lambda: client, "m")
    assert again is not None and not again.unread and client.rules == [[3]]
    assert [b.statement for b in again.bearings] == ["s1", "s2"]
    assert load_bearings(files, "p", "d", 3) == again


def test_what_one_reading_kept_the_failure_of_the_next_does_not_take():
    """Two parts of eighty rules: each registration asks only the part that is left, and one
    that fails again leaves what was read before it."""
    files, handbook = InMemoryDocumentFiles(), book(160)
    first = read_bearings(files, handbook, lambda: Client(failing={100}), "m")
    assert first is not None and [b.statement for b in first.bearings] == ids(range(1, 81))
    assert first.unread == ids(range(81, 161))
    failing = Client(failing={100})
    assert read_bearings(files, handbook, lambda: failing, "m") == first
    assert failing.rules == [list(range(82, 162))]
    assert load_bearings(files, "p", "d", 3) == first
    last = read_bearings(files, handbook, Client, "m")
    assert last is not None and [b.statement for b in last.bearings] == ids(range(1, 161))
    assert last.unread == [] and left_of(files, handbook).parts == []


def test_the_facts_of_a_call_that_did_not_answer_are_read_with_the_next_registration():
    facts = analysis(*BOOK.statements[:2], said(2, "fact", "It replaces version 2."))
    files, client = InMemoryDocumentFiles(), Client()
    # One left out by a call that answered is of nothing: asked of no more.
    found = read_bearings(files, facts, lambda: Client({3}), "m")
    assert found is not None and found.unread == [] and left_of(files, facts).parts == []
    files = InMemoryDocumentFiles()
    longer = analysis(*facts.statements, *(said(3 + i, "rule", f"rule {i}") for i in range(79)))
    found = read_bearings(files, longer, lambda: Client(failing={3}), "m")
    assert found is not None and "s2" in found.unread
    again = read_bearings(files, longer, lambda: client, "m")
    assert again is not None and "s2" in [b.statement for b in again.bearings]


def test_a_book_past_the_calls_is_read_once_and_one_defining_too_much_never(monkeypatch):
    files, client = InMemoryDocumentFiles(), Client()
    monkeypatch.setattr(core_bearings, "RULES_AT_ONCE", 2)
    monkeypatch.setattr(core_bearings, "MOST_CALLS", 3)
    long = book(8)
    found = read_bearings(files, long, lambda: client, "m")
    assert found is not None and found.unread == ["s7", "s8"] and len(client.rules) == 3
    # Its rules past the calls are no reason to ask of any again.
    assert read_bearings(files, long, lambda: pytest.fail("asked again"), "m") == found
    monkeypatch.setattr(core_bearings, "DEFINED_AT_ONCE", 2)
    glossary = book(2, defines=7)
    assert read_bearings(files, glossary, lambda: pytest.fail("a model was opened"), "m") is None


def test_statements_that_are_others_now_are_read_from_the_first():
    files, client = InMemoryDocumentFiles(), Client()
    found = read_bearings(files, BOOK, Client, "m")
    others = analysis(*BOOK.statements[:2], said(2, "rule", "Days are counted in KST."))
    again = read_bearings(files, others, lambda: client, "m")
    assert client.rules == [[2, 3]] and found is not None and again is not None
    assert again.basis != found.basis
    # The words in another language are none of what was read.
    forms = {"ko": {"label": "", "description": "UTC 기준입니다."}}
    said_so = others.statements[2].model_copy(update={"i18n": forms})
    translated = analysis(*others.statements[:2], said_so)
    assert read_bearings(files, translated, lambda: pytest.fail("asked again"), "m") == again


def test_what_was_kept_before_the_basis_was_is_read_on_from():
    """A file of the release before: its rules left are named, the facts of a call that did
    not answer are not, and nothing says which statements they are of."""
    files = InMemoryDocumentFiles()
    facts = analysis(*BOOK.statements, said(3, "fact", "It replaces version 2."))
    kept = {
        "project_id": "p",
        "document_id": "d",
        "analysis_version": 3,
        "model": "m",
        "prompt_version": PROMPT_VERSION,
        "created_at": NOW.isoformat(),
        "bearings": [{"statement": "s1", "on": ["s0"], "role": "date"}],
        "unread": ["s2"],
    }
    files.put_json(bearings_key("p", "d", 3), json.dumps(kept))
    client = Client()
    found = read_bearings(files, facts, lambda: client, "m")
    assert client.rules == [[3, 4]] and found is not None and found.unread == []
    assert [(b.statement, b.role) for b in found.bearings] == [
        ("s1", "date"),
        ("s2", "once"),
        ("s3", "once"),
    ]
    # One read whole is asked of nothing more.
    whole = {k: v for k, v in kept.items() if k != "unread"}
    files.put_json(bearings_key("p", "d", 3), json.dumps(whole))
    assert left_of(files, facts).parts == []


def test_a_call_is_begun_only_with_the_time_one_may_take(monkeypatch):
    files = InMemoryDocumentFiles()
    assert CALL_RESERVE_S > LONG_CALL_READ_S

    def short() -> float:
        return float(LONG_CALL_READ_S)

    def opened() -> Any:
        pytest.fail("a model was opened")

    assert read_bearings(files, BOOK, opened, "m", short) is None
    # Of the first reading's three parts two are begun before the time is short, and none of the
    # second's: what was read of those is kept, and what is left is read twice.
    monkeypatch.setattr(module, "READ_AT_ONCE", 1)
    client, handbook, calls = Client(), book(240), threading.Semaphore(2)

    def remaining() -> float:
        begins = threading.current_thread() is not threading.main_thread()
        return 100.0 if begins and not calls.acquire(blocking=False) else 900.0

    found = read_bearings(files, handbook, lambda: client, "m", remaining)
    assert len(client.asked) == 2 and found is not None and len(found.unread) == 80
    assert read_bearings(files, handbook, opened, "m", short) == found
    client = Client()
    again = read_bearings(files, handbook, lambda: client, "m")
    assert len(client.rules) == 1 and again is not None and len(again.bearings) == 240


def test_a_call_not_back_as_the_time_runs_out_is_let_go_and_the_rest_kept():
    files, handbook = InMemoryDocumentFiles(), book(160)
    begun, answered, released = threading.Event(), threading.Event(), threading.Event()

    class Stuck(Client):
        """Its second part is asked before the first is answered, and never answered."""

        def converse(self, **request: Any) -> dict[str, Any]:
            shown = json.loads(request["messages"][0]["content"][0]["text"])
            if shown["rules"][0]["n"] == 2:
                assert begun.wait(30)
                answered.set()
            else:
                begun.set()
                released.wait(30)
            return super().converse(**request)

    def remaining() -> float:
        return module.WRITE_RESERVE_S + 0.01 if answered.is_set() else 900.0

    try:
        found = read_bearings(files, handbook, Stuck, "m", remaining)
        assert not released.is_set()
    finally:
        released.set()
    assert found is not None and [b.statement for b in found.bearings] == ids(range(1, 81))
    assert found.unread == ids(range(81, 161)) and load_bearings(files, "p", "d", 3) == found


def test_what_another_release_asked_otherwise_is_read_again(monkeypatch):
    files = InMemoryDocumentFiles()
    read_bearings(files, BOOK, Client, "m")
    monkeypatch.setattr(module, "PROMPT_VERSION", "documents-bearings-next")
    # Asked anew, and what it was read as before kept until it is answered.
    before = load_bearings(files, "p", "d", 3)
    assert read_bearings(files, BOOK, lambda: Client(fails=True), "m") == before
    client = Client()
    read_bearings(files, BOOK, lambda: client, "m")
    assert client.rules == [[2, 3]]


def test_a_read_no_call_answered_keeps_what_was_there(caplog):
    files = InMemoryDocumentFiles()
    with caplog.at_level(logging.INFO):
        assert read_bearings(files, BOOK, lambda: Client(fails=True), "m") is None
    assert load_bearings(files, "p", "d", 3) is None
    assert '"failed": ["TimeoutError"]' in caplog.text and '"unread": 2' in caplog.text
    part = read_bearings(files, BOOK, lambda: Client({3}), "m")
    assert read_bearings(files, BOOK, lambda: Client(fails=True), "m") == part
    assert load_bearings(files, "p", "d", 3) == part


def test_a_document_with_nothing_to_ask_opens_no_model():
    files = InMemoryDocumentFiles()
    plain = analysis(said(0, "rule", "Days are counted in UTC."))
    assert read_bearings(files, plain, lambda: pytest.fail("a model was opened"), "m") is None


def test_what_this_release_cannot_read_is_as_never_read_and_a_failed_read_is_said(caplog):
    files = InMemoryDocumentFiles()
    files.put_json(bearings_key("p", "d", 3), '{"bearings": 1}')
    assert load_bearings(files, "p", "d", 3) is None
    assert "document.bearings_unreadable document=d v3" in caplog.text
    found = read_bearings(files, BOOK, Client, "m")
    assert found is not None and load_bearings(files, "p", "d", 3) == found
    broken = SimpleNamespace(get_json=lambda _key: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        load_bearings(broken, "p", "d", 3)  # type: ignore[arg-type]
    with pytest.raises(ZeroDivisionError):
        sections_of(broken, BOOK)  # type: ignore[arg-type]


def pipeline_of(client: Any, reading: str = "", **held: Any) -> tuple[DocumentPipeline, Document]:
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
    source = DocumentSource(
        collection_id="c", import_id="i", path="b.md", title="Book", reading=reading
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
        source=source if reading else None,
    )
    pipeline.documents.put_new(document)
    save_analysis(pipeline.files, BOOK)
    return pipeline, document


class Registry:
    """The definitions' registry, noting in `done` each registration, "with calculations"
    where they are read with it, and the calculations read after it. `left`: how many the
    time is too short for, one round after another. `changes`: the other documents whose
    figures the published one may change. `late`: how many registrations have no time."""

    def __init__(
        self,
        done: list[str],
        fails: bool = False,
        left: Sequence[int] = (),
        changes: Sequence[str] = (),
        late: int = 0,
    ) -> None:
        self.done, self.fails, self.left, self.changes = done, fails, list(left), list(changes)
        self.late = late

    def counted_with(
        self, _document: Document, place: Any, rules: list[str], _documents: Any
    ) -> list[str]:
        assert place([]) is False and all(isinstance(rule, str) for rule in rules)
        return self.changes

    def document(self, _d: Document, _a: DocumentAnalysis, *, comparer: Any, **_: Any) -> None:
        if self.late:
            self.late -= 1
            raise OutOfTime("d")
        read = comparer.calculations is not None
        self.done.append("registered with calculations" if read else "registered")
        if self.fails:
            raise RuntimeError("the registry did not answer")

    def calculate(self, document: Document, calculations: Any) -> int:
        self.done.append("calculated" if document.id == "d" else f"calculated {document.id}")
        if self.fails:
            raise RuntimeError("the registry did not answer")
        calculations.left = self.left.pop(0) if self.left else 0
        return 1

    def definitions(self, *_: Any) -> list[Any]:
        return []


def test_a_published_document_is_registered_and_linked_before_its_rules_are_read():
    """And its calculations after them, with what they bear on."""
    done: list[str] = []

    class Reading(Client):
        def converse(self, **request: Any) -> dict[str, Any]:
            done.append("read")
            return super().converse(**request)

    pipeline, document = pipeline_of(
        Reading(),
        retire_index=lambda *_: done.append("retired"),
        on_ready=lambda *_: done.append("ready"),
        start_linking=lambda *_: done.append("linked"),
    )
    pipeline.expansion = Registry(done)  # type: ignore[assignment]
    pipeline._after_publish(document, BOOK)
    assert done == ["registered", "retired", "ready", "linked", "read", "read", "calculated"]
    # Registered again: read already, nothing asked, and the calculations with it.
    assert pipeline.register_again("p", "d") and done[7:] == ["registered with calculations"]


def test_the_calculations_are_read_in_the_round_after_the_last_of_the_rules():
    """In the invocation of its own where the rules are read in one: never while some are
    left, for as long as the time was too short for some of them, and by their words where
    no rule is read (document_bearings off)."""
    done: list[str] = []
    pipeline, document = pipeline_of(Client(), start_bearings=lambda *_: done.append("started"))
    pipeline.expansion = Registry(done, left=[2])  # type: ignore[assignment]
    pipeline._after_publish(document, BOOK)
    assert done == ["registered", "started"]
    assert pipeline.bearings_round("p", "d", lambda: 5.0)["more"] and done[2:] == []
    assert pipeline.bearings_round("p", "d")["more"] and done[2:] == ["calculated"]
    assert not pipeline.bearings_round("p", "d")["more"] and done[3:] == ["calculated"]
    pipeline.document_calculations = False
    assert not pipeline.bearings_round("p", "d")["more"] and len(done) == 4
    done.clear()
    pipeline, document = pipeline_of(Client(), document_bearings=False)
    pipeline.expansion = Registry(done)  # type: ignore[assignment]
    pipeline._after_publish(document, BOOK)
    assert done == ["registered with calculations"]


def test_the_figures_a_document_may_change_are_read_again_with_its_rules(monkeypatch):
    """Of another document published before it: one whose own rules are still to be read is
    read with them, later, and one gone is none."""
    done: list[str] = []
    pipeline, document = pipeline_of(Client(), start_bearings=lambda *_: done.append("started"))
    pipeline.expansion = Registry(done, changes=["a", "b", "gone"])  # type: ignore[assignment]
    for other, version in (("a", 4), ("b", 5)):
        pipeline.documents.put_new(
            document.model_copy(update={"id": other, "analysis_version": version})
        )
        update = {"document_id": other, "version": version}
        save_analysis(pipeline.files, BOOK.model_copy(update=update))
    read_bearings(
        pipeline.files, BOOK.model_copy(update={"document_id": "a", "version": 4}), Client, "m"
    )
    assert pipeline.bearings_round("p", "d") == {"document": "d", "more": False}
    assert done == ["calculated", "calculated a"]
    # Its own rules read already, a round is started for theirs alone.
    done.clear()
    pipeline._after_publish(document, BOOK)
    assert done == ["registered with calculations", "started"]
    # What no time is left for is the next round's.
    done.clear()
    assert pipeline.bearings_round("p", "d", lambda: 100.0) == {"document": "d", "more": True}
    assert done == ["calculated"]


def test_the_rules_wait_for_a_registration_made_apart_from_its_publish():
    """Read before it, they would have no definition to carry the calculations onto."""
    done: list[str] = []
    pipeline, document = pipeline_of(
        Client(),
        start_bearings=lambda *_: done.append("started"),
        start_registering=lambda *_: done.append("later"),
    )
    pipeline.expansion = Registry(done, late=1)  # type: ignore[assignment]
    pipeline._after_publish(document, BOOK)
    assert done == ["later"]
    assert pipeline.register_document("p", "d", 3) == {"document": "d", "registered": 0}
    assert done == ["later", "registered", "started"]
    # Out of time there too, or never begun: a question is still given its rules together.
    done.clear()
    pipeline.expansion = Registry(done, late=2)  # type: ignore[assignment]
    assert pipeline.register_document("p", "d", 3) == {"document": "d", "out_of_time": True}
    pipeline.start_registering = None
    pipeline._after_publish(document, BOOK)
    assert done == ["started", "started"]


def test_a_registration_whose_rules_are_read_meanwhile_has_its_calculations_read_after_it():
    """By a round begun before it, which carried them onto what was registered then."""
    done: list[str] = []

    class Meanwhile(Registry):
        def document(self, *of: Any, **held: Any) -> None:
            super().document(*of, **held)
            read_bearings(pipeline.files, BOOK, Client, "m")

    pipeline, _ = pipeline_of(Client(), start_bearings=lambda *_: done.append("started"))
    pipeline.expansion = Meanwhile(done)  # type: ignore[assignment]
    assert pipeline.register_again("p", "d")
    assert done == ["registered", "started"]
    # Read before it began, they are given to its own reading, and no round is owed.
    assert pipeline.register_again("p", "d")
    assert done == ["registered", "started", "registered with calculations"]


def test_rules_that_cannot_be_read_leave_the_calculations_to_their_words(caplog):
    """A model that does not answer for the rules is asked for the calculations all the
    same, and a registry that does not take them leaves the document published."""
    done: list[str] = []
    pipeline, document = pipeline_of(Client(fails=True))
    pipeline.expansion = Registry(done, fails=True)  # type: ignore[assignment]
    pipeline._after_publish(document, BOOK)
    assert done == ["registered", "calculated"]
    assert "document.calculations_skipped error=RuntimeError" in caplog.text


def test_a_publish_short_of_time_leaves_its_rules_to_the_next_registration():
    client = Client()
    pipeline, document = pipeline_of(client)
    pipeline.expansion = Registry([])  # type: ignore[assignment]
    pipeline._after_publish(document, BOOK, lambda: CALL_RESERVE_S - 1.0)
    assert client.asked == [] and load_bearings(pipeline.files, "p", "d", 3) is None
    assert pipeline.register_again("p", "d", lambda: CALL_RESERVE_S + 1.0)
    assert client.rules == [[2, 3]]


def test_the_rules_are_read_in_an_invocation_of_their_own_where_one_is_started():
    """A long handbook's publish leaves no time for a call, and its rules are the ones a
    question is not given whole: read apart from it, round after round."""
    client, started = Client(), []
    pipeline, document = pipeline_of(client, start_bearings=lambda *at: started.append(at))
    pipeline.expansion = Registry([], fails=True)  # type: ignore[assignment]
    pipeline._after_publish(document, BOOK, lambda: 5.0)
    assert client.asked == [] and started == [("p", "d")]
    # Whether its definitions are registered or not.
    assert not pipeline.register_again("p", "d") and started == [("p", "d")] * 2
    assert pipeline.bearings_round("p", "d", lambda: 5.0) == {"document": "d", "more": True}
    assert pipeline.bearings_round("p", "d") == {"document": "d", "more": False}
    assert client.rules == [[2, 3]] and load_bearings(pipeline.files, "p", "d", 3) is not None
    # Nothing is left: no invocation for nothing, and none that goes on for the time alone.
    pipeline._after_publish(document, BOOK)
    assert len(started) == 2
    assert pipeline.bearings_round("p", "d", lambda: 5.0) == {"document": "d", "more": False}
    skipped = {"document": "d", "skipped": "not analyzed"}
    pipeline.documents.put(document.model_copy(update={"status": "running"}))
    assert pipeline.bearings_round("p", "d") == skipped
    assert pipeline.bearings_round("p", "gone") == {**skipped, "document": "gone"}


@pytest.mark.parametrize(
    "change",
    [
        lambda documents, document: documents.delete("p", "d"),
        lambda documents, document: documents.put(
            document.model_copy(update={"analysis_version": 4})
        ),
    ],
    ids=["deleted", "analysed again"],
)
def test_a_document_that_is_another_once_it_is_read_is_left_no_file(change):
    class Meanwhile(Client):
        def converse(self, **request: Any) -> dict[str, Any]:
            change(pipeline.documents, document)
            return super().converse(**request)

    pipeline, document = pipeline_of(Meanwhile())
    assert pipeline.bearings_round("p", "d") == {"document": "d", "more": False}
    assert load_bearings(pipeline.files, "p", "d", 3) is None


def test_a_reading_that_cannot_be_started_leaves_the_document_published(caplog):
    pipeline, document = pipeline_of(Client(), start_bearings=lambda *_: 1 / 0)
    pipeline._after_publish(document, BOOK)
    assert "what the rules of d bear on was not read" in caplog.text


def test_a_document_published_before_this_is_read_as_its_definitions_are_registered_again():
    client = Client()
    pipeline, _ = pipeline_of(client)
    pipeline.expansion = SimpleNamespace(document=lambda *_a, **_k: None)  # type: ignore[assignment]
    assert pipeline.register_again("p", "d")
    assert client.rules == [[2, 3]] and load_bearings(pipeline.files, "p", "d", 3) is not None


@pytest.mark.parametrize(
    ("reading", "held"), [("C", {}), ("D", {}), ("", {"document_bearings": False})]
)
def test_a_page_read_by_code_and_a_deployment_without_it_ask_nothing(reading, held):
    client = Client()
    pipeline, document = pipeline_of(client, reading, **held)
    pipeline._after_publish(document, BOOK)
    assert client.asked == [] and load_bearings(pipeline.files, "p", "d", 3) is None


def test_a_read_that_fails_leaves_the_document_published(caplog):
    pipeline, document = pipeline_of(Client(fails=True))
    pipeline._after_publish(document, BOOK)
    assert load_bearings(pipeline.files, "p", "d", 3) is None
    pipeline.files.put_json = lambda *_: 1 / 0  # type: ignore[method-assign,assignment,return-value]
    pipeline.model_client = Client
    pipeline._after_publish(document, BOOK)
    assert "what the rules of d bear on was not read" in caplog.text
