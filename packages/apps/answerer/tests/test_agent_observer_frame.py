"""One fresh source frame, with no cross-frame authorization cache.

The ordinary source-free startup path intentionally retains its parallel reads.
"""

import asyncio
from collections import Counter
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from application.projects.access import Role
from application.questions.agent_models import ENDED, AgentTurn, PublishedSection, view
from application.questions.agent_service import AgentService
from application.questions.answer_scope import QuestionReads
from application.questions.question_store import AnsweredScope, KnowledgeAdded
from application.refusals import Refused
from core.query.firewall import EVERYTHING, DataScope
from knoria_answerer import agent_stream
from knoria_api.auth import Principal

Frame = agent_stream.SourceFrame
candidate_frame = agent_stream.read_source_frame
candidate_matches = agent_stream.matches_frame


async def candidate_observation(services, principal, project, turn_id, pending=None):
    frame = await candidate_frame(services, principal, project, turn_id)
    if pending is not None and pending.revision > frame.turn.revision:
        frame = await candidate_frame(services, principal, project, turn_id)
    withheld = frame.question.withheld or ("" if frame.readable else "access.narrowed")
    if (
        withheld
        or frame.turn.cancel_requested
        or frame.turn.status in {"failed", "cancelled"}
        or pending is None
        or not candidate_matches(frame.turn, pending)
    ):
        current = view(frame.turn, withheld=withheld)
    else:
        current = pending
    return frame, current


class Harness:
    """Real presentation/scope semantics over deterministic counted repositories."""

    def __init__(self, status="running", source=True, original=None):
        self.counts = Counter()
        self.order = []
        self.role = Role.VIEWER
        self.scope = DataScope(tables=frozenset({"allowed"}))
        self.source_allowed = True
        self.pins_current = True
        self.spoken = None
        self.after_question = None
        self.during_source = None
        now = datetime(2026, 10, 31, tzinfo=UTC)
        self.turn = (
            original.model_copy(deep=True)
            if original
            else AgentTurn(
                id="turn",
                project_id="project",
                user="reader",
                request_id="request-00000001",
                conversation_id="conversation",
                question="What does the purchase guide say?",
                model_id="global.anthropic.claude-sonnet-5-5",
                created_at=now,
                deadline=now + timedelta(minutes=5),
                status=status,
                finished_at=now + timedelta(seconds=5) if status in ENDED else None,
                scope=AnsweredScope.of(EVERYTHING if source else self.scope),
                source_scope=AnsweredScope.of(self.scope) if source else None,
                source_revisions={"guide": {"version": 1}} if source else {},
                published_sections=[
                    PublishedSection(
                        id="section",
                        index=0,
                        text="Approved purchases need a receipt.",
                        kinds=["source"],
                        references=[{"id": "guide", "kind": "source", "document_id": "guide"}],
                    )
                ]
                if source
                else [],
                revision=7,
                model_calls=2,
                text="Approved purchases need a receipt.",
            )
        )
        self.question = self.turn.display()
        self.projects = SimpleNamespace(
            get=self.project, role_of=self.role_of, scope_of=self.scope_of
        )
        self.turns = SimpleNamespace(get=self.get_turn)
        self.questions = SimpleNamespace(get=self.get_question)
        self.agent = AgentService(
            self.turns,
            self.projects,
            None,
            None,
            self.questions,
            ("global.anthropic.claude-sonnet-5-5",),
            relations=self.relations,
        )
        self.agent.source_readable = self.source_readable
        self.agent.sections_readable = self.sections_readable
        original_readable = self.agent.readable

        def readable(*args, **kwargs):
            self.counts["readable"] += 1
            return original_readable(*args, **kwargs)

        self.agent.readable = readable
        self.services = SimpleNamespace(
            agent=self.agent,
            base=SimpleNamespace(
                api=SimpleNamespace(
                    state=SimpleNamespace(
                        projects=self.projects,
                        questions=self.questions,
                        question_runner=SimpleNamespace(relations=self.relations),
                    )
                )
            ),
        )

    def project(self, *_):
        self.counts["project"] += 1
        return SimpleNamespace(id="project")

    def role_of(self, *_):
        self.counts["role"] += 1
        return self.role

    def scope_of(self, *_):
        self.counts["scope"] += 1
        return self.scope

    def relations(self, *_):
        self.counts["relations"] += 1
        return QuestionReads(lambda name: name, dict, self.spoken)

    def get_turn(self, *_):
        self.counts["turn"] += 1
        self.order.append("turn")
        return self.turn.model_copy(deep=True)

    def get_question(self, *_):
        self.counts["question"] += 1
        self.order.append("question")
        result = self.question.model_copy(deep=True) if self.question else None
        if self.after_question:
            self.after_question()
        return result

    def source_readable(self, *_):
        self.counts["source"] += 1
        if self.during_source:
            self.during_source()
        return self.source_allowed

    def sections_readable(self, *_):
        self.counts["pins"] += 1
        return self.pins_current

    async def baseline(self):
        turn, question = await agent_stream.read_current(
            self.services, Principal("reader", "reader"), "project", "turn"
        )
        readable = await asyncio.to_thread(self.agent.readable, turn)
        return Frame(turn, question, readable)

    async def candidate(self):
        return await candidate_frame(
            self.services, Principal("reader", "reader"), "project", "turn"
        )


def public(frame):
    withheld = frame.question.withheld or ("" if frame.readable else "access.narrowed")
    return {
        "turn": view(frame.turn, withheld=withheld).model_dump(mode="json"),
        "question": frame.question.model_dump(mode="json"),
    }


@pytest.mark.parametrize("status", ["running", "completed", "cancelled", "failed"])
@pytest.mark.parametrize("source", [False, True])
def test_source_frame_preserves_public_payloads_and_checks_once(status, source):
    baseline = Harness(status, source)
    proposed = Harness(original=baseline.turn)
    proposed.scope = baseline.scope
    proposed.question = baseline.question.model_copy(update={"verified_id": "kept-reference"})
    baseline.question = proposed.question.model_copy(deep=True)
    before = asyncio.run(baseline.baseline())
    after = asyncio.run(proposed.candidate())
    assert public(after) == public(before)
    assert proposed.counts["readable"] == 1
    assert proposed.counts["turn"] == 1
    assert proposed.counts["role"] == 2
    assert proposed.order[0:2] == ["question", "turn"]
    if source:
        assert baseline.counts["readable"] >= 2
        assert baseline.counts["turn"] >= 2
        assert proposed.counts["source"] == proposed.counts["pins"] == 1


@pytest.mark.parametrize("change", ["role", "scope", "document", "pins"])
def test_source_frame_withholds_or_refuses_each_current_authority_change(change):
    h = Harness()
    if change == "role":
        h.after_question = lambda: setattr(h, "role", None)
        with pytest.raises(Refused) as caught:
            asyncio.run(h.candidate())
        assert caught.value.status_code == 404
        return
    if change == "scope":
        h.after_question = lambda: setattr(h, "scope", DataScope(tables=frozenset()))
    elif change == "document":
        h.source_allowed = False
    else:
        h.pins_current = False
    frame = asyncio.run(h.candidate())
    assert not frame.readable
    assert frame.question.withheld
    assert public(frame)["turn"]["published_sections"] == []


@pytest.mark.parametrize("change", ["role", "scope"])
def test_change_during_evidence_validation_cannot_reuse_the_old_grant(change):
    h = Harness()
    if change == "role":
        h.during_source = lambda: setattr(h, "role", None)
        with pytest.raises(Refused):
            asyncio.run(h.candidate())
    else:
        h.during_source = lambda: setattr(h, "scope", DataScope(tables=frozenset()))
        frame = asyncio.run(h.candidate())
        assert not frame.readable and frame.question.withheld
        assert h.counts["readable"] == 2


@pytest.mark.parametrize(
    "target,field,value",
    [
        ("question", "id", "other"),
        ("question", "project_id", "other"),
        ("question", "asked_by", "other"),
        ("question", "conversation_id", "other"),
        ("turn", "id", "other"),
        ("turn", "project_id", "other"),
        ("turn", "user", "other"),
    ],
)
def test_mismatched_question_and_turn_identity_is_never_published(target, field, value):
    h = Harness()
    setattr(h, target, getattr(h, target).model_copy(update={field: value}))
    with pytest.raises((Refused, HTTPException)):
        asyncio.run(h.candidate())


@pytest.mark.parametrize("missing", [False, True])
def test_terminal_settlement_is_followed_by_a_fresh_projection_read(missing):
    h = Harness(status="cancelled")
    final = h.turn.display()
    h.question = (
        None if missing else final.model_copy(update={"status": "running", "finished_at": None})
    )

    def settle(turn):
        h.question = final
        return turn

    h.agent.settle = settle
    frame = asyncio.run(h.candidate())
    assert frame.question.status == "cancelled"
    assert h.counts["question"] == 2


def test_private_scope_widened_after_projection_read_is_checked_before_display():
    h = Harness()
    wider = AnsweredScope.of(EVERYTHING)
    h.after_question = lambda: setattr(h.turn, "source_scope", wider)
    frame = asyncio.run(h.candidate())
    assert not frame.readable and frame.question.withheld


@pytest.mark.parametrize(
    "update",
    [
        {"id": "other"},
        {"conversation_id": "other"},
        {"revision": -1},
        {"revision": 99},
        {"model_calls": 99},
        {"status": "completed"},
        {"question_ids": ["not-in-the-private-turn"]},
        {
            "published_sections": [
                PublishedSection(
                    id="unverified",
                    index=0,
                    text="Must not escape",
                    kinds=["source"],
                    references=[],
                )
            ]
        },
    ],
)
def test_unverified_queued_identity_revision_or_section_uses_the_checked_private_view(update):
    h = Harness()
    pending = view(h.turn).model_copy(update=update)
    frame, shown = asyncio.run(
        candidate_observation(h.services, Principal("reader", "reader"), "project", "turn", pending)
    )
    assert shown == view(frame.turn)
    assert "Must not escape" not in shown.model_dump_json()


def test_a_newer_queued_scope_requires_a_new_private_validation():
    h = Harness()
    future = h.turn.model_copy(
        update={"revision": h.turn.revision + 1, "source_scope": AnsweredScope.of(EVERYTHING)}
    )
    pending = view(future)
    calls = 0
    original = h.agent.get

    def updated(*args):
        nonlocal calls
        calls += 1
        if calls == 2:
            h.turn = future
        return original(*args)

    h.agent.get = updated
    frame, shown = asyncio.run(
        candidate_observation(h.services, Principal("reader", "reader"), "project", "turn", pending)
    )
    assert calls == 2
    assert frame.turn.revision == future.revision
    assert not frame.readable
    assert shown.withheld and not shown.published_sections


def test_continuously_changing_scope_refuses_instead_of_building_a_partial_redaction():
    h = Harness()
    limited = h.scope
    h.during_source = lambda: setattr(h, "scope", EVERYTHING if h.scope == limited else limited)
    with pytest.raises(Refused) as caught:
        asyncio.run(h.candidate())
    assert caught.value.status_code == 409
    assert h.counts["readable"] == 2


@pytest.mark.parametrize("missing", [False, True])
def test_source_stream_waits_for_terminal_projection_before_accepted_and_done(monkeypatch, missing):
    h = Harness(status="completed")
    final = h.turn.display()
    h.question = (
        None
        if missing
        else final.model_copy(update={"status": "running", "answer": None, "finished_at": None})
    )
    h.services.base.poll_seconds = 0.01
    h.services.base.heartbeat = 0.01
    monkeypatch.setattr("knoria_api.chat_capabilities.project_agent_enabled", lambda *_: True)

    async def scenario():
        published = False
        events = []

        async def project_later():
            nonlocal published
            await asyncio.sleep(0.04)
            h.question = final
            published = True

        write = asyncio.create_task(project_later())
        async for event in agent_stream.stream(h.services, "reader", "project", "turn"):
            if event["type"] in {"accepted", "answer", "done"}:
                assert published
            events.append(event)
        await write
        return events

    events = asyncio.run(scenario())
    assert events[-1]["type"] == "done"
    assert events[-2]["question"]["status"] == "chat"
    assert events[-2]["answer"]["message"] == final.answer.message
    assert h.counts["question"] > 2


@pytest.mark.parametrize("missing", [False, True])
def test_absent_terminal_projection_fails_as_read_retry_never_empty_success(monkeypatch, missing):
    h = Harness(status="completed")
    h.question = (
        None
        if missing
        else h.question.model_copy(
            update={"status": "running", "answer": None, "finished_at": None}
        )
    )
    h.services.base.poll_seconds = 0.01
    h.services.base.heartbeat = 0.01
    monkeypatch.setattr(agent_stream, "PROJECTION_WAIT_SECONDS", 0.025)
    monkeypatch.setattr("knoria_api.chat_capabilities.project_agent_enabled", lambda *_: True)

    async def scenario():
        return [
            event async for event in agent_stream.stream(h.services, "reader", "project", "turn")
        ]

    events = asyncio.run(scenario())
    assert not any(event["type"] in {"accepted", "answer", "done"} for event in events)
    assert events[-1]["type"] == "error" and events[-1]["status"] == 503
    assert ("project", "turn") not in agent_stream._OBSERVERS


def test_a_settled_projection_another_release_wrote_is_served_as_stored_after_the_wait(
    monkeypatch,
):
    """A turn an older release ended (or a Question changed since)
    never equals this release's display(); after the wait it is served as stored, not
    refused 503, and read again without waiting again."""
    from collections import OrderedDict

    h = Harness(status="completed")
    final = h.turn.display()
    stored = final.model_copy(
        update={
            "answer": final.answer.model_copy(update={"message": "older release's words"}),
            "finished_at": final.finished_at - timedelta(seconds=1),
        }
    )
    assert not agent_stream.terminal_projected(h.turn, stored)
    h.question = stored
    h.services.base.poll_seconds = 0.01
    h.services.base.heartbeat = 0.01
    monkeypatch.setattr(agent_stream, "PROJECTION_WAIT_SECONDS", 0.05)
    monkeypatch.setattr(agent_stream, "_SERVED_AS_STORED", OrderedDict())
    monkeypatch.setattr("knoria_api.chat_capabilities.project_agent_enabled", lambda *_: True)

    async def scenario():
        return [
            event async for event in agent_stream.stream(h.services, "reader", "project", "turn")
        ]

    events = asyncio.run(scenario())
    assert events[-1]["type"] == "done"
    assert events[-2]["answer"]["message"] == "older release's words"
    assert not any(event["type"] == "error" for event in events)
    # Reconnected: served at once, with no second wait.
    monkeypatch.setattr(agent_stream, "PROJECTION_WAIT_SECONDS", 30.0)
    started = datetime.now(UTC)
    again = asyncio.run(scenario())
    assert again[-1]["type"] == "done" and datetime.now(UTC) - started < timedelta(seconds=5)


def test_private_source_fence_redacts_an_older_projection_without_its_guard_marker(monkeypatch):
    h = Harness(status="completed")
    h.scope = EVERYTHING
    h.source_allowed = False
    h.question = h.question.model_copy(
        update={
            "source_access_guard": False,
            "error": "private source error",
            "knowledge_added": KnowledgeAdded(term="private term", meaning="private meaning"),
        }
    )
    h.services.base.poll_seconds = 0.01
    h.services.base.heartbeat = 0.01
    monkeypatch.setattr("knoria_api.chat_capabilities.project_agent_enabled", lambda *_: True)

    async def scenario():
        return [
            event async for event in agent_stream.stream(h.services, "reader", "project", "turn")
        ]

    events = asyncio.run(scenario())
    assert events[-1]["type"] == "done"
    final = events[-2]["question"]
    assert final["withheld"]
    assert final["answer"] is None and final["parts"] == []
    assert final["knowledge_added"] is None and final["error"] == ""
    assert all(not event.get("turn", {}).get("published_sections") for event in events)


@pytest.mark.parametrize("status", ["completed", "cancelled"])
@pytest.mark.parametrize("allowed", [False, True])
def test_stable_source_stream_events_match_the_previous_guarded_reader(
    monkeypatch, status, allowed
):
    h = Harness(status=status)
    h.source_allowed = allowed
    h.services.base.poll_seconds = 0.01
    h.services.base.heartbeat = 0.01
    monkeypatch.setattr("knoria_api.chat_capabilities.project_agent_enabled", lambda *_: True)

    async def collect():
        return [
            event async for event in agent_stream.stream(h.services, "reader", "project", "turn")
        ]

    current = asyncio.run(collect())

    async def previous(*_args):
        return await h.baseline()

    monkeypatch.setattr(agent_stream, "source_frame", previous)
    original = asyncio.run(collect())
    assert current == original


def test_first_parallel_read_transition_to_completed_source_waits_for_its_projection(monkeypatch):
    h = Harness(source=False)
    h.turn.lease_until = datetime.now(UTC) + timedelta(minutes=1)
    completed = Harness(status="completed").turn
    final = completed.display()
    h.services.base.poll_seconds = 0.01
    h.services.base.heartbeat = 0.01
    monkeypatch.setattr("knoria_api.chat_capabilities.project_agent_enabled", lambda *_: True)

    async def scenario():
        published = False
        writing = None
        events = []

        async def publish_later():
            nonlocal published
            await asyncio.sleep(0.04)
            h.question = final
            published = True

        async for event in agent_stream.stream(h.services, "reader", "project", "turn"):
            events.append(event)
            if event["type"] == "accepted":
                # The first loop began without source state; its new read sees a
                # completed source turn before the separate projection write.
                h.turn = completed
                writing = asyncio.create_task(publish_later())
            elif event["type"] in {"agent_turn", "answer", "done"}:
                assert published
        assert writing is not None
        await writing
        return events

    events = asyncio.run(scenario())
    assert events[-1]["type"] == "done"
    assert events[-2]["answer"]["message"] == final.answer.message
