"""Terminal projection/queued-frame races with counted local records.

No clock-dependent model or storage calls are needed to reproduce the old order.
"""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from application.questions.agent_models import DocumentPassage
from application.questions.question_store import AnsweredScope
from knoria_answerer import agent_stream
from packages.apps.answerer.tests.test_agent_observer_frame import Harness


def scenario(monkeypatch, *, delayed_projection, queued_running):
    h = Harness(source=False)
    h.turn.revision = 9
    h.turn.lease_until = datetime.now(UTC) + timedelta(minutes=1)
    h.services.base.poll_seconds = 0.01
    h.services.base.heartbeat = 0.01
    monkeypatch.setattr("knoria_api.chat_capabilities.project_agent_enabled", lambda *_: True)
    original = h.turn.model_copy(deep=True)
    ended = original.model_copy(
        update={
            "status": "completed",
            "revision": 10,
            "finished_at": datetime.now(UTC),
            "text": "The selected purchase queries are complete.",
        }
    )
    final = ended.display()
    published = False

    def project_after_old_read():
        nonlocal published
        # A raw projection was read before the private end became visible. The
        # checked terminal reader retries; the old reader stops after three reads.
        if h.turn.status == "completed" and h.counts["question"] >= 5:
            h.question = final
            published = True

    if delayed_projection:
        h.after_question = project_after_old_read

    async def run():
        nonlocal published
        events = []
        async for event in agent_stream.stream(h.services, "reader", "project", "turn"):
            events.append(event)
            if event["type"] == "accepted":
                h.turn = ended
                if not delayed_projection:
                    h.question = final
                    published = True
                if queued_running:
                    await agent_stream.changed(original)
        return events

    events = asyncio.run(run())
    return events, published


@pytest.mark.parametrize("delayed_projection", [False, True])
@pytest.mark.parametrize("queued_running", [False, True])
def test_terminal_stream_sends_latest_end_and_matching_answer_before_done(
    monkeypatch, delayed_projection, queued_running
):
    events, published = scenario(
        monkeypatch, delayed_projection=delayed_projection, queued_running=queued_running
    )
    turns = [event["turn"] for event in events if event["type"] == "agent_turn"]
    assert published
    assert turns[-1]["status"] == "completed" and turns[-1]["revision"] == 10
    assert events[-2]["type"] == "answer"
    assert events[-2]["question"]["status"] == "chat"
    assert events[-2]["answer"]["message"] == "The selected purchase queries are complete."
    assert events[-1]["type"] == "done"
    if queued_running:
        assert turns[0]["status"] == "running" and turns[0]["revision"] == 9


@pytest.mark.parametrize("missing", [False, True])
def test_reconnecting_a_completed_data_turn_waits_for_its_public_projection(monkeypatch, missing):
    h = Harness(status="completed", source=False)
    final = h.turn.display()
    h.question = (
        None
        if missing
        else final.model_copy(update={"status": "running", "answer": None, "finished_at": None})
    )
    h.services.base.poll_seconds = 0.01
    h.services.base.heartbeat = 0.01
    monkeypatch.setattr("knoria_api.chat_capabilities.project_agent_enabled", lambda *_: True)

    def publish():
        if h.counts["question"] >= 5:
            h.question = final

    h.after_question = publish

    async def collect():
        return [
            event async for event in agent_stream.stream(h.services, "reader", "project", "turn")
        ]

    events = asyncio.run(collect())
    assert events[0]["type"] == "accepted"
    assert events[0]["question"]["status"] == "chat"
    assert events[-2]["question"]["answer"] == final.answer.model_dump(mode="json")
    assert events[-1]["type"] == "done"
    assert h.counts["source"] == h.counts["pins"] == 0


@pytest.mark.parametrize("access", ["allowed", "document_revoked", "membership_revoked"])
def test_newer_queued_completion_refreshes_its_private_evidence_and_access(monkeypatch, access):
    h = Harness(source=False)
    h.turn.revision = 9
    h.turn.lease_until = datetime.now(UTC) + timedelta(minutes=1)
    h.services.base.poll_seconds = 0.01
    h.services.base.heartbeat = 0.01
    monkeypatch.setattr("knoria_api.chat_capabilities.project_agent_enabled", lambda *_: True)
    original = h.turn.model_copy(deep=True)
    old_question = h.question.model_copy(deep=True)
    passage = DocumentPassage(
        document_id="guide",
        document_name="purchase-guide.md",
        text="Approved purchases need a receipt.",
        via="get_document_evidence",
    )
    ended = original.model_copy(
        update={
            "status": "completed",
            "revision": 10,
            "finished_at": datetime.now(UTC),
            "source_scope": AnsweredScope.of(h.scope),
            "source_revisions": {"guide": {"version": 1}},
            # A nonstreaming composer can finish without published_sections.
            "published_sections": [],
            "document_evidence": [passage],
        }
    )
    real_read = agent_stream.read_current
    raced = False
    evidence_revisions = []

    def passages_readable(turn):
        evidence_revisions.append(turn.revision)
        return {"guide"}

    h.agent.passages_readable = passages_readable

    async def completing_during_read(*args):
        nonlocal raced
        if raced:
            return await real_read(*args)
        raced = True
        # The independent reads already captured running/no-source records, but
        # the writer completes and queues its new public revision before return.
        h.turn = ended
        h.question = ended.display()
        if access == "document_revoked":
            h.source_allowed = False
        elif access == "membership_revoked":
            h.role = None
        await agent_stream.changed(ended)
        return original, old_question

    monkeypatch.setattr(agent_stream, "read_current", completing_during_read)

    async def collect():
        return [
            event async for event in agent_stream.stream(h.services, "reader", "project", "turn")
        ]

    events = asyncio.run(collect())
    turns = [event["turn"] for event in events if event["type"] == "agent_turn"]
    if access == "membership_revoked":
        assert not turns
        assert events[-1]["type"] == "error"
    elif access == "document_revoked":
        assert turns and all(turn["withheld"] for turn in turns)
        assert all(not turn["document_evidence"] for turn in turns)
        assert evidence_revisions == []
    else:
        assert turns[-1]["status"] == "completed" and turns[-1]["revision"] == 10
        assert turns[-1]["document_evidence"] == [passage.model_dump(mode="json")]
        assert evidence_revisions == [10]
        assert events[-2]["question"]["status"] == "chat"
        assert events[-1]["type"] == "done"
