"""Checked calculations never finish a worker or bypass current read authority."""

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from application.analysis import deadlines
from application.questions.agent_service import AgentService
from application.questions.answer_scope import QuestionReads, within_scope
from application.questions.calculation_preview import active, eligible, publish
from application.questions.question_runner import QuestionRunner
from application.questions.question_store import (
    CalculationPreview,
    InMemoryQuestionRepository,
    Question,
    RunLease,
    claim,
    stored_json,
    update,
)
from core.documents.evidence import EvidenceRead
from core.query.answer import Answer
from core.query.firewall import EVERYTHING, DataScope
from core.query.notes import note
from core.query.spec import Measure, QuerySpec
from core.query.spec_running import spec_runs


def calculated():
    return Answer(
        question="Count",
        knowledge_version=1,
        status="answered",
        sql="SELECT COUNT(*) AS n FROM dw.sales",
        columns=["n"],
        column_types=["bigint"],
        rows=[["424242"]],
        spec=QuerySpec(
            answerable=True,
            measures=[Measure(table="dw.sales", aggregation="count", label="Count")],
        ),
        billed_bytes=73,
    )


def world(*, membership_writes=False):
    now = datetime.now(UTC)
    question = Question(
        id="q",
        project_id="p",
        conversation_id="c",
        asked_by="u",
        asked_at=now,
        question="Count",
        status="running",
        lease=RunLease(token="private-run-token", until=now + timedelta(minutes=5)),
    )
    questions = InMemoryQuestionRepository(membership_writes=membership_writes)
    questions.put(question)
    return questions, question


def test_preview_is_private_until_scoped_and_survives_repeated_scope_projection():
    questions, question = world()
    answer = calculated()
    assert publish(questions, question, answer, EVERYTHING)
    stored = questions.get("p", "q")
    assert stored.status == "running" and stored.answer is None and stored.finished_at is None
    assert active(stored) is not None
    assert "424242" not in stored.model_dump_json()
    assert "private-run-token" not in stored.model_dump_json()
    encoded = json.loads(stored_json(stored))
    assert encoded["pending_calculation"]["run_token"] == "private-run-token"
    assert "revision" not in encoded
    restored = Question.model_validate(encoded).at_rev(stored.rev)
    first = within_scope(restored, EVERYTHING, lambda value: value)
    second = within_scope(first, EVERYTHING, lambda value: value)
    assert first.calculation_preview.observed_at >= first.calculation_preview.created_at
    assert second.calculation_preview.observed_at >= first.calculation_preview.observed_at
    assert second.calculation_preview.expires_at == first.calculation_preview.expires_at
    assert "observed_at" not in encoded["pending_calculation"]
    assert second.calculation_preview.answer.rows == [["424242"]]
    assert second.revision == stored.rev == second.calculation_preview.revision
    assert "private-run-token" not in second.model_dump_json()
    narrowed = within_scope(second, DataScope(tables=frozenset()), lambda value: value)
    assert narrowed.calculation_preview is None
    assert "424242" not in narrowed.model_dump_json()
    with pytest.raises(ValueError):
        stored_json(second)
    # The evidence appended by the worker cannot mutate the already stored preview.
    answer.notes.append(note("documents.evidence_partial"))
    assert not restored.pending_calculation.answer.notes


def test_document_guarded_preview_round_trips_privately_and_checks_again_after_withdrawal():
    questions, question = world()
    answer = calculated()
    proof = {"document:guide#analysis-2/segment-1@2-26": "bound words"}
    answer.document_definitions = dict(proof)
    assert publish(questions, question, answer, EVERYTHING)
    stored = questions.get("p", "q")
    answer.document_definitions.clear()
    restored = Question.model_validate_json(stored_json(stored))
    assert restored.pending_calculation.answer.document_definitions == proof
    access = QuestionReads(lambda name: name, lambda: dict(proof))
    served = within_scope(restored, EVERYTHING, access)
    assert served.calculation_preview.answer.rows == [["424242"]]
    assert "bound words" not in served.model_dump_json()
    proof.clear()
    assert within_scope(served, EVERYTHING, access).calculation_preview is None


@pytest.mark.parametrize("change", ["cancel", "ended", "replaced", "expired"])
def test_a_preview_is_removed_from_public_reads_when_its_owner_is_no_longer_live(change):
    questions, question = world()
    assert publish(questions, question, calculated(), EVERYTHING)
    current = questions.get("p", "q")
    if change == "cancel":
        current.cancel_requested = True
    elif change == "ended":
        current.status = "failed"
    elif change == "replaced":
        current.lease = current.lease.model_copy(update={"token": "replacement"})
    else:
        current.lease = current.lease.model_copy(
            update={"until": datetime.now(UTC) - timedelta(seconds=1)}
        )
    assert active(current) is None
    assert within_scope(current, EVERYTHING, lambda value: value).calculation_preview is None
    questions.put(current)
    assert not publish(questions, question, calculated(), EVERYTHING)


@pytest.mark.parametrize(
    "kind", ["asked", "failed", "missing_figure", "missing_service", "doubted"]
)
def test_unconfirmed_or_incomplete_results_are_never_previewed(kind):
    answer = calculated()
    if kind in {"asked", "failed"}:
        answer.status = "needs_clarification" if kind == "asked" else "failed"
    elif kind == "missing_figure":
        answer.notes = [note("across.figures_unmet", figures="Revenue")]
    elif kind == "missing_service":
        answer.notes = [
            note("service.assumed", service="Chosen", others="Another", services="Another")
        ]
    else:
        from core.query.path import Fallthrough

        answer.fallthrough = [Fallthrough(engine="queryspec", kind="doubted", reason="uncertain")]
    assert not eligible(answer)
    questions, question = world()
    assert not publish(questions, question, answer, EVERYTHING)
    assert questions.get("p", "q").pending_calculation is None


def test_a_reclaim_clears_the_previous_preview_and_blocks_its_late_owner():
    questions, question = world()
    assert publish(questions, question, calculated(), EVERYTHING)
    current = questions.get("p", "q")
    current.lease = current.lease.model_copy(
        update={"until": datetime.now(UTC) - timedelta(seconds=1)}
    )
    questions.put(current)
    replacement = claim(questions, "p", "q", timedelta(minutes=5))
    assert replacement.lease.token != question.lease.token
    assert replacement.pending_calculation is None
    assert not publish(questions, question, calculated(), EVERYTHING)
    assert questions.get("p", "q").lease == replacement.lease


def published_question(questions, question):
    assert publish(questions, question, calculated(), EVERYTHING)
    current = questions.get(question.project_id, question.id)
    current.calculation_preview = CalculationPreview.model_validate(
        current.pending_calculation.model_dump(exclude={"run_token"})
    )
    return current


@pytest.mark.parametrize("already_cancelled", [False, True])
def test_agent_cancellation_removes_preview_data_but_keeps_the_running_owner(already_cancelled):
    questions, question = world()
    current = published_question(questions, question)
    current.cancel_requested = already_cancelled
    questions.put(current)
    service = SimpleNamespace(questions=questions)
    turn = SimpleNamespace(project_id="p", user="u", question_ids=["q"], calls=[])

    AgentService.cancel_children(service, turn)

    cancelled = questions.get("p", "q")
    assert cancelled.status == "running" and cancelled.cancel_requested
    assert cancelled.lease == question.lease and cancelled.finished_at is None
    assert cancelled.pending_calculation is None and cancelled.calculation_preview is None
    assert "424242" not in stored_json(cancelled) and "SELECT COUNT" not in stored_json(cancelled)
    assert not publish(questions, question, calculated(), EVERYTHING)
    # Repeated cleanup neither renews the lease nor produces another revision.
    AgentService.cancel_children(service, turn)
    assert questions.get("p", "q").rev == cancelled.rev


def test_deadline_settlement_discards_preview_data_in_the_guarded_writeback():
    questions, question = world()
    current = published_question(questions, question)
    now = datetime.now(UTC)
    current.started_at = now - deadlines.QUESTION_DEADLINE - timedelta(seconds=1)
    current.lease = current.lease.model_copy(update={"until": now - timedelta(seconds=1)})
    questions.put(current)
    overdue = deadlines.Overdue(questions, deadlines.question, clock=lambda: now, keep=True)

    settled = overdue.get("p", "q")

    assert settled.status == "failed" and settled.error == deadlines.DEADLINE_PASSED
    assert settled.pending_calculation is None and settled.calculation_preview is None
    stored = questions.get("p", "q")
    assert stored.pending_calculation is None and stored.calculation_preview is None
    assert "424242" not in stored_json(stored) and "SELECT COUNT" not in stored_json(stored)
    assert not publish(questions, question, calculated(), EVERYTHING)


@pytest.mark.parametrize("cancelled", [False, True])
def test_unstarted_failure_discards_preview_data_only_after_the_lease_expires(cancelled):
    questions, question = world()
    current = published_question(questions, question)
    current.cancel_requested = cancelled
    questions.put(current)
    runner = SimpleNamespace(questions=questions, project_open=lambda _: True)

    assert QuestionRunner._fail_unstarted(runner, question) is True
    assert questions.get("p", "q").pending_calculation == current.pending_calculation
    assert questions.get("p", "q").rev == current.rev

    expired = questions.get("p", "q")
    expired.lease = expired.lease.model_copy(
        update={"until": datetime.now(UTC) - timedelta(seconds=1)}
    )
    questions.put(expired)
    assert QuestionRunner._fail_unstarted(runner, question) is False
    finished = questions.get("p", "q")
    assert finished.status == ("cancelled" if cancelled else "failed")
    assert finished.lease is None and finished.finished_at is not None
    assert finished.pending_calculation is None and finished.calculation_preview is None
    assert "424242" not in stored_json(finished) and "SELECT COUNT" not in stored_json(finished)
    assert not publish(questions, question, calculated(), EVERYTHING)


@pytest.mark.parametrize("evidence_fails", [False, True])
def test_the_worker_publishes_before_evidence_and_keeps_final_answer_and_spend(
    monkeypatch, evidence_fails
):
    from packages.application.tests.test_spend_on_any_exit import SPEC_CALL
    from packages.application.tests.test_spend_on_any_exit import world as runner_world

    released, published = threading.Event(), threading.Event()

    def answer(self, _project, _text, _snapshot, *_args, billed, **_kwargs):
        # Stand in for the completed core answer: the observation starts only after
        # this fully returned result, and model/query spend still uses the real owner.
        self.model_client().converse(messages=[])
        billed.add(73)
        result = calculated()
        spec_runs(result.spec)
        return result

    monkeypatch.setattr(QuestionRunner, "ask", answer)

    def evidence(*_):
        assert released.wait(timeout=5)
        if evidence_fails:
            raise RuntimeError("synthetic unavailable evidence")
        return EvidenceRead()

    runner, questions, question = runner_world(lambda *_a, **_k: None)
    runner.evidence = evidence
    original_put = questions.put

    def observed_put(value):
        original_put(value)
        if value.pending_calculation is not None:
            published.set()

    monkeypatch.setattr(questions, "put", observed_put)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(runner.run, {"project_id": "p", "question_id": question.id})
        try:
            assert published.wait(timeout=5)
            previewed = questions.get("p", question.id)
            assert previewed.status == "running" and previewed.finished_at is None
            assert previewed.lease is not None and not future.done()
            shown = within_scope(previewed, EVERYTHING, lambda value: value)
            assert shown.calculation_preview.answer.rows == [["424242"]]
            assert shown.answer is None
        finally:
            released.set()
        assert future.result(timeout=5)["status"] == "answered"
    final = questions.get("p", question.id)
    assert final.pending_calculation is None and final.lease is None
    assert final.answer.rows == [["424242"]]
    assert final.answer.tokens == SPEC_CALL and final.answer.billed_bytes == 73
    assert bool(final.answer.notes) is evidence_fails

    # Same execution with only the observation write disabled has the same answer.
    import application.questions.calculation_preview as preview_module

    fast_publications = []
    monkeypatch.setattr(
        preview_module, "publish", lambda *_: fast_publications.append(True) or False
    )
    baseline_runner, baseline_questions, baseline_question = runner_world(lambda *_a, **_k: None)
    baseline_runner.evidence = evidence
    assert (
        baseline_runner.run({"project_id": "p", "question_id": baseline_question.id})["status"]
        == "answered"
    )
    baseline = baseline_questions.get("p", baseline_question.id)
    assert final.answer.model_dump() == baseline.answer.model_dump()
    assert fast_publications == []


def test_finalization_clears_preview_even_when_cancellation_arrives_after_publication():
    questions, question = world()
    assert publish(questions, question, calculated(), EVERYTHING)
    update(
        questions, "p", "q", lambda current: current.model_copy(update={"cancel_requested": True})
    )
    current = questions.get("p", "q")
    finished = QuestionRunner._kept(
        current, question.lease, {"status": "answered", "answer": calculated()}
    )
    assert finished.status == "cancelled" and finished.lease is None
    assert finished.pending_calculation is None and finished.calculation_preview is None
    assert finished.answer.billed_bytes == 73


def test_slow_observation_does_not_delay_final_visibility_or_overwrite_the_finished_answer(
    monkeypatch,
):
    import application.questions.calculation_preview as preview_module
    from packages.application.tests.test_spend_on_any_exit import SPEC_CALL
    from packages.application.tests.test_spend_on_any_exit import world as runner_world

    writer_entered, writer_release, final_stored = (
        threading.Event(),
        threading.Event(),
        threading.Event(),
    )
    real_publish = preview_module.publish
    writes = []

    def slow_publish(*args):
        writer_entered.set()
        assert writer_release.wait(timeout=5)
        writes.append(real_publish(*args))
        return writes[-1]

    monkeypatch.setattr(preview_module, "publish", slow_publish)

    def answer(self, _project, _text, _snapshot, *_args, billed, **_kwargs):
        self.model_client().converse(messages=[])
        billed.add(73)
        result = calculated()
        spec_runs(result.spec)
        return result

    monkeypatch.setattr(QuestionRunner, "ask", answer)
    runner, questions, question = runner_world(lambda *_a, **_k: None)

    def evidence(*_):
        assert writer_entered.wait(timeout=5)
        return EvidenceRead()

    runner.evidence = evidence
    original_put = questions.put

    def observed_put(value):
        original_put(value)
        if value.status == "answered":
            final_stored.set()

    monkeypatch.setattr(questions, "put", observed_put)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(runner.run, {"project_id": "p", "question_id": question.id})
        try:
            assert writer_entered.wait(timeout=5)
            assert final_stored.wait(timeout=5)
            # The worker owns cleanup, but polling/streaming can already read its
            # final answer while the optional observation storage is blocked.
            assert not future.done()
            final = questions.get("p", question.id)
            public = within_scope(final, EVERYTHING, lambda value: value)
            assert public.status == "answered"
            assert public.answer.rows == [["424242"]]
            assert public.answer.tokens == SPEC_CALL and public.answer.billed_bytes == 73
            assert public.calculation_preview is None and final.lease is None
            finished_revision = final.rev
        finally:
            writer_release.set()
        assert future.result(timeout=5)["status"] == "answered"
    assert writes == [False]  # late observation lost the status/lease condition
    assert questions.get("p", question.id).rev == finished_revision


def test_inline_starter_disables_observation_that_its_caller_cannot_read():
    from application.questions.question_starters import InlineQuestionStarter

    calls = []

    class Runner:
        def run(self, event):
            calls.append(event)

    _, question = world()
    InlineQuestionStarter(Runner()).start(question)
    assert calls == [{"project_id": "p", "question_id": "q", "calculation_previews": False}]


@pytest.mark.parametrize("parallel", [False, True])
@pytest.mark.parametrize("inline", [False, True])
def test_split_children_inherit_inline_observation_policy(monkeypatch, parallel, inline):
    from application.questions.calculation_preview import defer
    from application.questions.question_starters import InlineQuestionStarter
    from packages.application.tests.test_spend_on_any_exit import world as runner_world

    observed = []

    def answer(self, question, _scope, _watch=None, spent=None, billed=None):
        if question.parent_id:
            defer(lambda: observed.append(question.id))
            return {"status": "answered", "answer": calculated()}
        return {
            "status": "split",
            "answer": Answer(
                question=question.question,
                knowledge_version=1,
                status="split",
                parts=["First", "Second", "Third"],
            ),
        }

    monkeypatch.setattr(QuestionRunner, "_answer", answer)
    runner, questions, question = runner_world(lambda *_a, **_k: None)
    runner.parts_together = parallel
    if inline:
        InlineQuestionStarter(runner).start(question)
    else:
        runner.run({"project_id": "p", "question_id": question.id})
    parent = questions.get("p", question.id)
    assert parent.status == "split" and len(parent.parts) == 3
    assert all(questions.get("p", child).status == "answered" for child in parent.parts)
    assert sorted(observed) == ([] if inline else sorted(parent.parts))
