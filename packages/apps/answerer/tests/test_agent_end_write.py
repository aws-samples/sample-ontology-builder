"""A turn's end is written however it ends (agent_loop._write_end): a record that cannot be
written as it is (past its size, or holding a value no JSON holds) is written without its
private transcript, and a Stop met during the end's write is the end written. Never left
running, to be claimed and run again."""

from application.questions.agent_loop import ModelReply
from application.questions.agent_store import TurnChanged
from packages.apps.answerer.tests.test_agent import Model, create, run
from packages.apps.answerer.tests.test_source_answer_continuity import document, project


def answered(app, client, as_user, *, save):
    p = project(app, client, as_user)
    document(app, p)
    receipt = create(client, as_user, p, question="가격은 얼마인가?")
    turns = app.state.agent_service.turns
    original = turns.save

    def guarded(turn):
        save(turn, original)

    turns.save = guarded
    try:
        run(
            app,
            Model(ModelReply([{"text": "The published price is 10 USD."}])),
            p,
            receipt["turn"]["id"],
        )
    finally:
        turns.save = original
    return app.state.agent_service.get(p, receipt["turn"]["id"], "alice")


def test_an_end_too_large_to_write_is_written_without_its_transcript(app, client, as_user):
    def save(turn, original):
        if turn.status in {"completed", "failed"} and turn.messages:
            raise ValueError("턴의 기록 한도에 도달했습니다.")
        original(turn)

    turn = answered(app, client, as_user, save=save)
    assert turn.status == "completed" and turn.finished_at is not None
    assert turn.messages == [] and turn.text


def test_an_end_that_cannot_be_written_at_all_is_written_failed(app, client, as_user):
    def save(turn, original):
        if turn.status == "completed":
            raise ValueError("no JSON holds this")
        original(turn)

    turn = answered(app, client, as_user, save=save)
    assert turn.status == "failed" and turn.finished_at is not None and not turn.text


def test_a_stop_met_while_its_end_is_written_is_its_end(app, client, as_user):
    met = []

    def save(turn, original):
        if turn.status == "completed" and not met:
            met.append(True)
            raise TurnChanged()  # another wrote between its read and its put
        original(turn)

    turn = answered(app, client, as_user, save=save)
    assert met and turn.status == "completed" and turn.finished_at is not None
