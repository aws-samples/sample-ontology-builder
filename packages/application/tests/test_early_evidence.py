"""The documents' evidence of an answer begun as its spec runs (EarlyEvidence): the
answer's own spec reads the read begun for it; a spec read again otherwise reads its own;
a read past the wait is none, said partial."""

import threading

from application.questions import evidence as early
from application.questions.evidence import EarlyEvidence
from core.documents.evidence import DocumentEvidence, EvidenceRead
from core.query.spec import QuerySpec


def spec(reason: str) -> QuerySpec:
    return QuerySpec(answerable=True, reason=reason)


def found(text: str) -> EvidenceRead:
    return EvidenceRead(
        found=[
            DocumentEvidence(
                document_id="d", document="d", kind="fact", text=text, quote=text, segment=0
            )
        ]
    )


def test_the_answers_spec_reads_the_read_begun_for_it_once():
    asked: list[str] = []

    def read(project, snapshot, s):
        asked.append(s.reason)
        return found(s.reason)

    reads = EarlyEvidence(read, "p", None)
    reads.begin(spec("a"))
    reads.begin(spec("a"))  # the same spec run again: no second read

    assert reads.read(spec("a")).found[0].text == "a"
    assert asked == ["a"]


def test_a_spec_written_again_reads_its_own():
    asked: list[str] = []

    def read(project, snapshot, s):
        asked.append(s.reason)
        return found(s.reason)

    reads = EarlyEvidence(read, "p", None)
    reads.begin(spec("first"))

    assert reads.read(spec("corrected")).found[0].text == "corrected"
    assert "corrected" in asked


def test_a_read_past_the_wait_is_none_and_said_partial(monkeypatch):
    monkeypatch.setattr(early, "EVIDENCE_WAIT_S", 0.05)
    release = threading.Event()

    def read(project, snapshot, s):
        release.wait(timeout=5)
        return found("late")

    reads = EarlyEvidence(read, "p", None)
    reads.begin(spec("a"))
    try:
        got = reads.read(spec("a"))
    finally:
        release.set()

    assert (got.found, got.partial) == ([], True)
