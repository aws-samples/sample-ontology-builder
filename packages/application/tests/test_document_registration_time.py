"""A document whose definitions no time is left to read is registered later, whole, and until
then holds what it held: its definitions kept by their words alone lost the table and the
conditions they were read onto, and their observation, made once, refused the later reading
(2026-12-24)."""

import logging
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from botocore.exceptions import ClientError, ReadTimeoutError

sys.path.insert(0, str(Path(__file__).parent))
from test_document_definitions import PROJECT, analysis, document, knowledge_snapshot

from application.artifacts import InMemoryArtifactStore
from application.documents.document_pipeline import DocumentPipeline
from application.documents.document_store import (
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
    save_analysis,
)
from application.documents.documents_before_tables import DocumentsBeforeTables
from application.knowledge.document_definitions import OutOfTime, pending, unread_documents
from application.knowledge.expansion_intake import ExpansionIntake
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import InMemoryExpansionRepository
from application.knowledge.identifier_store import InMemoryIdentifierRepository
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, publish_version
from core.documents.model import Document
from core.knowledge.definition_structure import StructuredDefinition, structured

KEY_ACCOUNT = ("definition", "Key account", "A key account is a vendor whose active_flag is Y.")
PREFERRED = ("definition", "Preferred", "A preferred vendor is one whose active_flag is Y.")
WHOLE = {
    "mapped": True,
    "table": "shop.vendor",
    "aggregation": "count_distinct",
    "column": "vendor_id",
    "conditions": [{"table": "shop.vendor", "column": "active_flag", "op": "=", "value": "Y"}],
}


class Publishing:
    """Documents published one after another by the pipeline, a model reading each definition
    onto the catalog; what each publish did beside, and what it started."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, mode: str = "observe") -> None:
        self.asked: list[str] = []
        self.done: list[str] = []
        self.started: list[tuple[str, str, int]] = []
        # What happens while the next definition is read.
        self.meanwhile: list[Callable[[], Any]] = []

        def structured(_client, _model, _snapshot, _tables, word, _meaning, **_: Any):
            self.asked.append(word)
            if self.meanwhile:
                self.meanwhile.pop()()
            return StructuredDefinition.model_validate(WHOLE)

        monkeypatch.setattr("core.knowledge.definition_structure.structured", structured)
        artifacts, self.versions = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
        self.registry = ExpansionRegistry(InMemoryExpansionRepository(), artifacts)
        self.pipeline = DocumentPipeline(
            InMemoryDocumentRepository(),
            InMemoryDocumentFiles(),
            artifacts,
            self.versions,
            "synthetic",
            query_factory=lambda *_: pytest.fail("This test must not query a source"),
            model_client=lambda: SimpleNamespace(),
            document_bearings=False,
            document_calculations=False,
            expansion=ExpansionIntake(
                self.registry, mode, InMemoryIdentifierRepository(), self.versions
            ),
            retire_index=lambda *_: self.done.append("retired"),
            on_ready=lambda *_: self.done.append("ready"),
            start_linking=lambda *_: self.done.append("linked"),
            start_registering=lambda *asked: self.started.append(asked),
        )

    def tables(self) -> None:
        publish_version(
            self.pipeline.artifacts,
            self.versions,
            knowledge_snapshot(),
            origin="tables",
            applied="automatic",
            replaces=None,
        )

    def publish(
        self, seconds: float, version: int = 1, id_: str = "guide", said: Any = KEY_ACCOUNT
    ) -> Document:
        """The document published as analysis `version`, `seconds` left of its invocation."""
        published = document(id_, f"{id_}.md").model_copy(
            update={"status": "analyzed", "analysis_version": version}
        )
        read = analysis(id_, said).model_copy(update={"version": version})
        self.pipeline.documents.put(published)
        save_analysis(self.pipeline.files, read)
        self.done.clear()
        self.pipeline._after_publish(published, read, lambda: seconds)
        assert self.done[-3:] == ["retired", "ready", "linked"]
        return published

    def held(self) -> list[tuple[str, int, str]]:
        """The definitions questions read: the table each is read onto, how many conditions it
        holds, and the analysis it is cited from."""
        return [
            (
                (d.structure or {}).get("table", ""),
                len((d.structure or {}).get("conditions", [])),
                d.citations[0].split("#")[1].split("/")[0],
            )
            for d in pending(self.registry.records, PROJECT)
        ]

    def words(self) -> set[str]:
        return {d.word for d in pending(self.registry.records, PROJECT)}


@pytest.mark.parametrize("mode", ["observe", "review"])
def test_a_document_analysed_again_with_no_time_left_keeps_what_it_held(monkeypatch, mode):
    work = Publishing(monkeypatch, mode)
    work.tables()
    work.publish(800.0)
    assert work.held() == [("shop.vendor", 1, "analysis-1")] and work.started == []
    # Short of time: nothing of it is registered, what was before stays as it was, and all
    # that follows a publish follows it.
    work.publish(100.0, version=2)
    assert work.held() == [("shop.vendor", 1, "analysis-1")]
    assert work.asked == ["Key account"] and work.started == [(PROJECT, "guide", 2)]
    # In an invocation of its own it is the analysis's own observation, the first made of it.
    later = work.pipeline.register_document(PROJECT, "guide", 2, lambda: 800.0)
    assert later == {"document": "guide", "registered": 1}
    assert work.held() == [("shop.vendor", 1, "analysis-2")]
    # Asked for twice, it says the same.
    assert work.pipeline.register_document(PROJECT, "guide", 2, lambda: 800.0) == later
    assert work.held() == [("shop.vendor", 1, "analysis-2")]


BUSY = [
    ClientError({"Error": {"Code": "ThrottlingException", "Message": "Too many"}}, "Converse"),
    ReadTimeoutError(endpoint_url="https://bedrock-runtime"),
]


@pytest.mark.parametrize("mode", ["observe", "review"])
@pytest.mark.parametrize("busy", BUSY, ids=["throttled", "timed out"])
def test_a_document_analysed_again_while_the_model_is_busy_keeps_what_it_held(
    monkeypatch, caplog, mode, busy
):
    """Kept by its words alone, it lost its table and conditions for good (2026-12-24)."""
    answers: list[Any] = []

    def converse(**_: Any) -> Any:
        if isinstance(answer := answers[-1], Exception):
            raise answer
        use = {"toolUse": {"toolUseId": "1", "name": "record_definition", "input": answer}}
        usage = {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2}
        return {"output": {"message": {"content": [use]}}, "usage": usage, "stopReason": "tool_use"}

    work = Publishing(monkeypatch, mode)
    monkeypatch.setattr("core.knowledge.definition_structure.structured", structured)
    work.pipeline.model_client = lambda: SimpleNamespace(converse=converse)
    work.tables()
    answers.append(WHOLE)
    work.publish(800.0)
    assert work.held() == [("shop.vendor", 1, "analysis-1")] and work.started == []
    answers.append(busy)
    work.publish(800.0, version=2)
    assert work.held() == [("shop.vendor", 1, "analysis-1")]
    assert work.started == [(PROJECT, "guide", 2)]
    # Busy in the invocation of its own too: said, and what was held stays.
    asked = (PROJECT, "guide", 2, lambda: 800.0)
    found = work.pipeline.register_document(*asked)
    assert found == {"document": "guide", "out_of_time": True}
    assert work.held() == [("shop.vendor", 1, "analysis-1")]
    assert "definitions_unregistered" in caplog.text
    answers.append(WHOLE)
    assert work.pipeline.register_document(*asked) == {"document": "guide", "registered": 1}
    assert work.held() == [("shop.vendor", 1, "analysis-2")]
    # An answer it cannot be read from, however often it is asked, holds up none of them.
    answers.append({"mapped": "perhaps", "conditions": 3})
    work.publish(800.0, version=3)
    assert work.held() == [("", 0, "analysis-3")] and len(work.started) == 1


def test_a_document_first_published_with_no_time_left_is_registered_by_what_it_starts(
    monkeypatch, caplog
):
    work = Publishing(monkeypatch)
    work.tables()
    work.publish(100.0)
    assert work.held() == [] and work.started == [(PROJECT, "guide", 1)]
    assert '"document": "guide", "version": 1, "later": true' in caplog.text
    # Out of time there too: said, and still nothing half read.
    late = work.pipeline.register_document(PROJECT, "guide", 1, lambda: 100.0)
    assert late == {"document": "guide", "out_of_time": True} and work.held() == []
    assert "document.definitions_unregistered" in caplog.text
    done = work.pipeline.register_document(PROJECT, "guide", 1, lambda: 800.0)
    assert done["registered"] == 1 and work.held() == [("shop.vendor", 1, "analysis-1")]


def test_a_registration_left_to_an_analysis_no_longer_the_documents_is_passed_over(monkeypatch):
    work = Publishing(monkeypatch)
    work.tables()
    work.publish(100.0)
    work.publish(800.0, version=2)
    skipped = {"document": "guide", "skipped": "not this analysis"}
    assert work.pipeline.register_document(PROJECT, "guide", 1) == skipped
    assert work.held() == [("shop.vendor", 1, "analysis-2")]
    assert work.pipeline.register_document(PROJECT, "gone", 1) == {**skipped, "document": "gone"}


@pytest.mark.parametrize("mode", ["observe", "review"])
@pytest.mark.parametrize("begun_by", ["an invocation of its own", "its publish", "the tables"])
def test_a_document_analysed_again_while_its_definitions_are_read_keeps_the_later_ones(
    monkeypatch, caplog, mode, begun_by
):
    """The earlier analysis's, written last, took the later one's for gone (2026-12-24)."""
    work = Publishing(monkeypatch, mode)
    if begun_by == "the tables":  # published after the document, its definitions kept unread
        work.publish(100.0)
        work.tables()
    else:
        work.tables()
    if begun_by == "an invocation of its own":
        work.publish(100.0)

    def again() -> None:
        work.publish(800.0, version=2, said=PREFERRED)
        assert work.words() == {"Preferred"}

    work.meanwhile = [again]
    if begun_by == "an invocation of its own":
        found = work.pipeline.register_document(PROJECT, "guide", 1, lambda: 800.0)
        assert found == {"document": "guide", "registered": 0}
    elif begun_by == "its publish":
        work.publish(800.0)
    else:
        assert work.pipeline.register_again(PROJECT, "guide", lambda: 800.0) is False
    assert work.held() == [("shop.vendor", 1, "analysis-2")] and work.words() == {"Preferred"}
    assert work.asked == ["Key account", "Preferred"] and not work.meanwhile
    assert 'definitions_superseded {"document": "guide", "version": 1}' in caplog.text


@pytest.mark.parametrize("mode", ["observe", "review"])
def test_a_document_analysed_again_while_its_definitions_are_written_keeps_the_later_ones(
    monkeypatch, mode
):
    work = Publishing(monkeypatch, mode)
    work.tables()
    observe = work.registry.observe

    def observed(*asked: Any, **more: Any) -> Any:
        work.registry.observe = observe
        work.publish(800.0, version=2, said=PREFERRED)
        return observe(*asked, **more)

    work.registry.observe = observed
    work.publish(800.0)
    assert "Preferred" in work.words()


def test_a_document_removed_while_its_definitions_are_read_leaves_none(monkeypatch):
    work = Publishing(monkeypatch)
    work.tables()
    work.meanwhile = [lambda: work.pipeline.documents.delete(PROJECT, "guide")]
    work.publish(800.0)
    assert work.held() == []


def test_a_registration_that_cannot_be_started_is_said_and_the_publish_goes_on(monkeypatch, caplog):
    work = Publishing(monkeypatch)
    work.tables()
    work.pipeline.start_registering = lambda *_: 1 / 0
    work.publish(100.0)
    assert '"later": false' in caplog.text and "was not started" in caplog.text
    work.pipeline.start_registering = None
    work.publish(100.0)
    assert work.held() == []


def test_a_document_the_time_ran_out_on_begins_the_next_round(monkeypatch, caplog):
    """Of three documents analysed before the tables, the second runs out of the time the
    first left it: the next round begins with it. One with an invocation's whole time before
    it and too long all the same is passed over, not begun with for ever."""
    caplog.set_level(logging.INFO)
    work = Publishing(monkeypatch)
    for id_ in ("a", "b", "c"):
        work.publish(800.0, id_=id_)
    assert work.asked == [] and unread_documents(work.registry.records, PROJECT) == ["a", "b", "c"]
    work.tables()
    left = {"a": 800.0, "b": 100.0, "c": 800.0}

    def register_again(project: str, document_id: str, _remaining: Any) -> bool:
        return work.pipeline.register_again(project, document_id, lambda: left[document_id])

    job = DocumentsBeforeTables(work.registry.records, register_again)
    first = job.run(PROJECT)
    assert (first.registered, first.failed, first.more, first.last) == (1, 0, True, "a")
    assert unread_documents(work.registry.records, PROJECT) == ["b", "c"]
    second = job.run(PROJECT, after=first.last)
    assert (second.registered, second.failed, second.more, second.last) == (1, 1, False, "c")
    assert unread_documents(work.registry.records, PROJECT) == ["b"]
    assert "out_of_time document=b" in caplog.text
    left["b"] = 800.0
    assert job.run(PROJECT).registered == 1
    assert {table for table, _, _ in work.held()} == {"shop.vendor"}


def test_a_definition_is_never_read_as_its_words_for_want_of_time(monkeypatch):
    """Wherever one is read: of a metric's word, of none, a rule of no word."""
    from application.knowledge.document_definitions import Comparer, compared
    from core.knowledge.document_definitions import DocumentDefinition

    def structure(*_: Any) -> None:
        raise OutOfTime("guide")

    view = knowledge_snapshot()
    for word, meaning in (
        (view.metrics[0].label, "The amount of all orders, tax left out."),
        ("Key account", KEY_ACCOUNT[2]),
        ("", "A vendor whose active_flag is Y is a key account."),
    ):
        asked = DocumentDefinition(word=word, meaning=meaning, document_id="guide")
        with pytest.raises(OutOfTime):
            compared(view, asked, Comparer(structure=structure))
