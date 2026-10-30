"""The first text skips empty startup snapshots, never public/state transitions."""

import asyncio
from datetime import UTC, datetime, timedelta
from threading import Barrier, Event
from types import SimpleNamespace

import pytest

from application.questions.agent_models import (
    AgentTurn,
    CallView,
    NarrationView,
    PublishedSection,
    TurnProgress,
    view,
)
from application.questions.question_store import AnsweredScope
from application.refusals import Refused
from core.query.firewall import EVERYTHING
from knoria_answerer import agent_stream
from knoria_api.auth import Principal


def initial_turn():
    now = datetime.now(UTC)
    return AgentTurn(
        id="turn",
        project_id="project",
        user="reader",
        request_id="request-00000001",
        conversation_id="conversation",
        question="q",
        model_id="fake",
        created_at=now,
        deadline=now + timedelta(minutes=5),
        scope=AnsweredScope.of(EVERYTHING),
        status="running",
        model_calls=1,
    )


def test_empty_startup_updates_coalesce_into_the_first_draft():
    turn = initial_turn()
    queue = asyncio.Queue(maxsize=32)
    key = (turn.project_id, turn.id)

    async def scenario():
        agent_stream._OBSERVERS.setdefault(key, set()).add(queue)
        try:
            for _ in range(4):
                turn.revision += 1
                await agent_stream.changed(turn)
            turn.progress.append(TurnProgress(sequence=1, phase="compose"))
            turn.draft = "확인할 내용을 먼저 말씀드립니다."
            turn.revision += 1
            await agent_stream.changed(turn)
            assert queue.qsize() == 1
            first = queue.get_nowait()
            assert first.draft == turn.draft
            assert first.progress == turn.progress
        finally:
            agent_stream._OBSERVERS.pop(key, None)

    asyncio.run(scenario())


def test_pending_blank_yields_to_first_text_but_keeps_following_transition():
    blank = view(initial_turn())
    first = blank.model_copy(update={"draft": "첫 문장", "revision": 2})
    transition = first.model_copy(update={"draft": "", "revision": 3, "model_calls": 2})
    queue = asyncio.Queue(maxsize=32)
    queue.put_nowait(blank.model_copy(update={"revision": 1}))
    queue.put_nowait(first)
    queue.put_nowait(transition)
    assert agent_stream.take_update(queue, blank, transition) is first
    assert queue.get_nowait() is transition
    assert queue.empty()


@pytest.mark.parametrize(
    "change",
    [
        {"draft": "already public"},
        {"status": "completed"},
        {"cancel_requested": True},
        {"withheld": "access.narrowed"},
        {"question_ids": ["child"]},
        {"model_calls": 2},
        {"calls": [CallView(id="call", name="ask", status="running", elapsed_ms=0)]},
        {"narration": [NarrationView(sequence=1, source="agent", text="already said")]},
    ],
)
def test_coalescing_never_discards_a_public_or_state_transition(change):
    initial = view(initial_turn())
    protected = initial.model_copy(update={"revision": 1, **change})
    later = initial.model_copy(update={"revision": 2, "draft": "next text"})
    queue = asyncio.Queue(maxsize=32)
    queue.put_nowait(later)
    assert agent_stream.take_update(queue, protected, later) is protected
    assert queue.get_nowait() is later


def test_coalescing_requires_current_revision_and_cumulative_progress():
    initial = view(initial_turn()).model_copy(
        update={"revision": 2, "progress": [TurnProgress(sequence=1, phase="understand")]}
    )
    assert not agent_stream.initial_update(initial, initial.model_copy(update={"revision": 1}))
    assert not agent_stream.initial_update(initial, initial.model_copy(update={"progress": []}))
    assert not agent_stream.initial_update(initial, initial.model_copy(update={"id": "other"}))


def test_independent_guarded_reads_overlap(monkeypatch):
    barrier = Barrier(2, timeout=2)
    turn, question = initial_turn(), object()

    def get(*_args):
        barrier.wait()
        return turn

    def get_question(*_args):
        barrier.wait()
        return question

    monkeypatch.setattr(agent_stream, "get_question", get_question)
    services = SimpleNamespace(
        agent=SimpleNamespace(get=get, presented=lambda *_: None),
        base=SimpleNamespace(
            api=SimpleNamespace(
                state=SimpleNamespace(
                    projects=None,
                    questions=None,
                    question_runner=None,
                )
            )
        ),
    )
    found, shown = asyncio.run(
        agent_stream.read_current(services, Principal("reader", "reader"), "project", "turn")
    )
    assert found is turn and shown is question


def test_parallel_read_keeps_original_authority_error_and_settles_both(monkeypatch):
    attempted = set()
    denied = Refused(403, "no longer a reader")

    def get(*_args):
        attempted.add("turn")
        raise denied

    def get_question(*_args):
        attempted.add("question")
        raise Refused(404, "question unavailable")

    monkeypatch.setattr(agent_stream, "get_question", get_question)
    services = SimpleNamespace(
        agent=SimpleNamespace(get=get, presented=lambda *_: None),
        base=SimpleNamespace(
            api=SimpleNamespace(
                state=SimpleNamespace(
                    projects=None,
                    questions=None,
                    question_runner=None,
                )
            )
        ),
    )
    with pytest.raises(Refused) as error:
        asyncio.run(
            agent_stream.read_current(services, Principal("reader", "reader"), "project", "turn")
        )
    assert error.value is denied
    assert attempted == {"turn", "question"}


@pytest.mark.parametrize("missing", [False, True])
def test_terminal_projection_is_read_after_concurrent_settlement(monkeypatch, missing):
    turn = initial_turn()
    old = turn.display()
    turn.status = "cancelled"
    turn.cancel_requested = True
    turn.finished_at = datetime.now(UTC)
    settled = turn.display()
    first_read = Event()
    current = [old]
    reads = []

    def get(*_args):
        assert first_read.wait(2)
        current[0] = settled
        return turn

    def get_question(*_args):
        result = current[0]
        reads.append(result)
        first_read.set()
        if missing and result is old:
            raise Refused(404, "projection not written yet")
        return result

    monkeypatch.setattr(agent_stream, "get_question", get_question)
    services = SimpleNamespace(
        agent=SimpleNamespace(get=get, presented=lambda *_: None),
        base=SimpleNamespace(
            api=SimpleNamespace(
                state=SimpleNamespace(
                    projects=None,
                    questions=None,
                    question_runner=None,
                )
            )
        ),
    )
    found, shown = asyncio.run(
        agent_stream.read_current(services, Principal("reader", "reader"), "project", "turn")
    )
    assert found is turn
    assert reads == [old, settled]
    assert shown is settled
    assert shown.status == "cancelled"


def test_pending_cumulative_draft_advances_without_crossing_the_next_transition():
    pending = view(initial_turn()).model_copy(update={"draft": "확인", "revision": 1})
    partial = pending.model_copy(update={"draft": "확인할 내용을", "revision": 2})
    latest = pending.model_copy(update={"draft": "확인할 내용을 찾아보겠습니다.", "revision": 3})
    transition = latest.model_copy(update={"draft": "", "revision": 4, "model_calls": 2})
    following = transition.model_copy(update={"draft": "찾은 결과입니다.", "revision": 5})
    queue = asyncio.Queue(maxsize=32)
    for item in (partial, latest, transition, following):
        queue.put_nowait(item)

    assert agent_stream.take_update(queue, pending, following) is latest
    assert queue.get_nowait() is transition
    assert queue.get_nowait() is following
    assert queue.empty()


@pytest.mark.parametrize(
    "change",
    [
        {"id": "other-turn"},
        {"conversation_id": "other-conversation"},
        {"revision": 0},
        {"model_id": "other-model"},
        {"model_calls": 2},
        {"question_ids": ["child"]},
        {"status": "completed"},
        {"status": "failed"},
        {"status": "cancelled"},
        {"status": "waiting"},
        {"cancel_requested": True},
        {"withheld": "access.narrowed"},
        {"draft": "Different response"},
        {"progress": [TurnProgress(sequence=1, phase="query")]},
        {"calls": [CallView(id="call", name="ask", status="running", elapsed_ms=0)]},
        {"narration": [NarrationView(sequence=1, source="agent", text="Another action")]},
        {
            "published_sections": [
                PublishedSection(
                    id="section",
                    index=0,
                    text="A verified section",
                    kinds=["source"],
                    references=[],
                )
            ]
        },
    ],
)
def test_pending_draft_cannot_coalesce_across_a_read_or_publication_boundary(change):
    pending = view(initial_turn()).model_copy(update={"draft": "A", "revision": 1})
    next_state = pending.model_copy(update={"draft": "A longer sentence", "revision": 2, **change})
    queue = asyncio.Queue(maxsize=32)
    queue.put_nowait(next_state)
    assert not agent_stream.same_draft(pending, next_state)
    assert agent_stream.take_update(queue, pending, next_state) is pending
    assert queue.get_nowait() is next_state


@pytest.mark.parametrize(
    "protection", [{"cancel_requested": True}, {"withheld": "access.narrowed"}]
)
def test_protected_snapshots_are_never_coalesced_even_with_matching_flags(protection):
    pending = view(initial_turn()).model_copy(update={"draft": "A", "revision": 1, **protection})
    following = pending.model_copy(update={"draft": "A longer sentence", "revision": 2})
    assert not agent_stream.same_draft(pending, following)
