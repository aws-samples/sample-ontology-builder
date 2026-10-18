"""The evaluation Lambda's entry: the worker's evaluation admission, with the agent."""

import pytest


def test_the_entry_gives_the_worker_its_agent_and_admits_only_stored_ids():
    from knoria_worker import analysis_worker

    before = analysis_worker._AGENT
    try:
        from knoria_evaluation_worker import handler

        analysis_worker.answer_with_agent(handler.Agent())
        assert isinstance(analysis_worker._AGENT, handler.Agent)
        with pytest.raises(ValueError, match="registered evaluation"):
            handler.handler({"action": "ask", "project_id": "p", "question_id": "q"}, None)
    finally:
        # The general worker, in the other tests of this process, has no agent.
        analysis_worker._AGENT = before if not isinstance(before, handler.Agent) else None


def test_the_backends_own_starter_answers_nothing():
    from knoria_evaluation_worker.handler import NoWorker

    with pytest.raises(RuntimeError):
        NoWorker().start(None)  # type: ignore[arg-type]
