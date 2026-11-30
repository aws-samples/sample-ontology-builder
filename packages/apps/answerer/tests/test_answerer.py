import asyncio
import json
import time
from types import SimpleNamespace

import pytest

from application.questions.question_intake import ClarificationReply, QuestionInput
from application.questions.question_store import Question
from knoria_answerer.stream import INVALID, REFUSED, AskInput, ask

COUNTED = {
    "answerable": True,
    "measures": [{"metric": "game_dw.sales_txn.sales_txn_rows", "label": "결제 건수"}],
}

CLARIFY = {
    "answerable": False,
    "clarify": {
        "term": "하늘별",
        "question": "'하늘별'는 어떤 게임인가요?",
        "options": [
            {
                "label": "sales_txn의 게임",
                "meaning": "하늘별는 sales_txn 테이블의 게임이다.",
                "refers": [{"table": "game_dw.sales_txn"}],
            }
        ],
    },
}


def streamed(services, payload, user="alice"):
    async def run():
        return [event async for event in ask(services, user, payload)]

    return asyncio.run(run())


def kinds(events):
    return [e["type"] for e in events]


def stored(client, project_id, question_id, user="alice"):
    headers = {"authorization": f"Bearer {user}"}
    return client.get(f"/projects/{project_id}/questions/{question_id}", headers=headers).json()


def test_a_question_streams_accepted_its_real_steps_the_stored_answer_and_done(
    client, services, connected, model, source_queries
):
    model.spec = COUNTED
    source_queries.sql.clear()
    events = streamed(services, {"project_id": connected, "question": "결제 건수"})

    assert kinds(events) == [
        "accepted",
        "stage",
        "stage",
        "stage",
        "stage",
        "stage",
        "answer",
        "done",
    ]
    accepted = events[0]
    assert accepted["question"]["status"] in {"running", "answered"}
    assert accepted["question"]["id"] == accepted["question_id"]
    # Preparation precedes the path; its data clock is checked before SQL executes.
    assert [(e["stage"], e["step"], e["tried"]) for e in events[1:6]] == [
        ("", "prepare", []),
        ("queryspec", "", []),
        ("queryspec", "interpret", []),
        ("queryspec", "data_clock", []),
        ("queryspec", "query", []),
    ]
    # What the stream says is what is stored, as GET returns it.
    said = events[6]
    kept = stored(client, connected, accepted["question_id"])
    assert said["question"] == kept
    assert said["answer"] == kept["answer"]
    assert kept["status"] == "answered"
    assert kept["stage"] == kept["step"] == "" and kept["tried"] == []
    assert source_queries.sql == [kept["answer"]["sql"]]
    assert events[-1] == {"type": "done", "question_id": kept["id"]}


def test_a_streamed_question_is_stored_as_one_asked_through_the_api(
    client, services, connected, model, as_user
):
    model.spec = COUNTED
    through_api = client.post(
        f"/projects/{connected}/questions", json={"question": "결제 건수"}, headers=as_user("alice")
    ).json()
    streamed_id = streamed(services, {"project_id": connected, "question": "결제 건수"})[0][
        "question_id"
    ]
    api = stored(client, connected, through_api["id"])
    answered = stored(client, connected, streamed_id)

    # One shape: the same fields, the same answer but for what differs by the run.
    assert api.keys() == answered.keys()
    assert api["answer"].keys() == answered["answer"].keys()
    by_run = {"id", "conversation_id", "asked_at", "started_at", "finished_at"}
    assert {k: v for k, v in api.items() if k not in by_run | {"answer"}} == {
        k: v for k, v in answered.items() if k not in by_run | {"answer"}
    }
    timings = {"elapsed_ms"}
    assert {k: v for k, v in api["answer"].items() if k not in timings} == {
        k: v for k, v in answered["answer"].items() if k not in timings
    }
    # Each in a conversation of its own, listed where the API lists them.
    listed = client.get(f"/projects/{connected}/conversations", headers=as_user("alice")).json()
    assert len(listed["conversations"]) == 2


def test_a_follow_up_is_asked_in_its_conversation(client, services, connected, model, as_user):
    model.spec = COUNTED
    first = streamed(services, {"project_id": connected, "question": "결제 건수"})[0]
    conversation = first["question"]["conversation_id"]
    second = streamed(
        services,
        {"project_id": connected, "question": "지난주는?", "conversation_id": conversation},
    )[0]
    assert second["question"]["conversation_id"] == conversation
    listed = client.get(
        f"/projects/{connected}/conversations/{conversation}/questions", headers=as_user("alice")
    ).json()["questions"]
    assert [q["id"] for q in listed] == [first["question_id"], second["question_id"]]


def test_a_greeting_is_replied_to_in_words_without_the_model(services, connected, model):
    events = streamed(services, {"project_id": connected, "question": "안녕"})
    assert kinds(events) == ["accepted", "text", "answer", "done"]
    assert events[0]["question"]["status"] == "chat"
    assert events[1]["text"] == events[2]["answer"]["message"]
    assert events[2]["question"]["status"] == "chat"
    assert model.calls == []


def test_a_question_asked_back_says_its_question_and_its_reply_is_answered(
    client, services, connected, model
):
    model.spec = CLARIFY
    events = streamed(services, {"project_id": connected, "question": "하늘별 결제 건수"})
    asked_back = events[-2]["question"]
    assert asked_back["status"] == "needs_clarification"
    assert {"type": "text", "text": "'하늘별'는 어떤 게임인가요?"} in events

    model.spec = COUNTED
    again = streamed(
        services,
        {"project_id": connected, "reply_to": asked_back["id"], "reply": {"option": 0}},
    )
    assert kinds(again)[0] == "accepted" and kinds(again)[-2:] == ["answer", "done"]
    answered = again[-2]["question"]
    assert answered["status"] == "answered"
    assert answered["term_answer"]["question_id"] == asked_back["id"]
    assert answered["applied_answer"]["term"] == "하늘별"
    assert stored(client, connected, asked_back["id"])["status"] == "clarified"
    # Settled: replied to once more, refused as the API refuses it.
    [refused] = streamed(
        services,
        {"project_id": connected, "reply_to": asked_back["id"], "reply": {"option": 0}},
    )
    assert (refused["code"], refused["status"]) == (REFUSED, 409)


def test_what_the_api_refuses_is_refused_coded_and_nothing_is_recorded(
    services, project_id, connected
):
    [stranger] = streamed(services, {"project_id": connected, "question": "결제"}, user="outsider")
    assert (stranger["type"], stranger["code"], stranger["status"]) == ("error", REFUSED, 404)
    [unread] = streamed(services, {"project_id": connected})
    assert (unread["code"], unread["status"]) == (INVALID, 422)
    [blank] = streamed(services, {"project_id": connected, "question": "  "})
    assert blank["code"] == INVALID
    assert services.api.state.questions.list(connected, 10) == []


def test_without_knowledge_a_question_waits_as_the_api_says(services, project_id):
    [early] = streamed(services, {"project_id": project_id, "question": "결제 건수"})
    assert (early["code"], early["status"]) == (REFUSED, 409)


def test_an_answer_that_fails_is_stored_failed_and_streamed_as_the_answer(
    client, services, connected, model, source_queries
):
    model.spec = COUNTED

    def broken(source, consume, max_scanned_bytes=None, *, stop=None):
        def query(sql):
            raise RuntimeError("athena is down")

        return query

    services.api.state.question_runner.query_factory = broken
    events = streamed(services, {"project_id": connected, "question": "결제 건수"})
    assert kinds(events)[-2:] == ["answer", "done"]
    kept = stored(client, connected, events[0]["question_id"])
    assert events[-2]["question"] == kept
    assert kept["status"] in {"failed", "not_answerable"}


def test_a_silent_answer_is_filled_with_working_beats(services, connected, model, source_queries):
    model.spec = COUNTED
    services.heartbeat = 0.01
    run = source_queries.__call__

    def slow(source, consume, max_scanned_bytes=None, *, stop=None):
        query = run(source, consume, max_scanned_bytes)

        def waited(sql):
            time.sleep(0.1)
            return query(sql)

        return waited

    services.api.state.question_runner.query_factory = slow
    events = streamed(services, {"project_id": connected, "question": "결제 건수"})
    assert "working" in kinds(events)
    assert kinds(events)[-2:] == ["answer", "done"]


def test_a_stream_closed_while_answering_leaves_the_answer_to_be_kept(
    client, services, connected, model
):
    model.spec = COUNTED
    ended: list[str] = []

    def busy():
        ended.append("begun")
        return lambda: ended.append("ended")

    services.busy = busy

    async def run():
        events = ask(services, "alice", {"project_id": connected, "question": "결제 건수"})
        accepted = await anext(events)
        await anext(events)  # the first step, then the screen goes away
        await events.aclose()
        while services.api.state.question_starter.running:
            await asyncio.sleep(0.01)
        return accepted

    accepted = asyncio.run(run())
    assert stored(client, connected, accepted["question_id"])["status"] == "answered"
    assert ended == ["begun", "ended"]


def test_a_stream_closed_right_after_accepted_still_answers_the_question(
    client, services, connected, model
):
    # The boundary the test above misses: the screen goes away on the first event, before
    # any step. The answer was begun before it was said accepted, so it runs once all the
    # same, and the question does not stay running.
    model.spec = COUNTED
    ended: list[str] = []
    runs: list[str] = []
    run = services.api.state.question_runner.run

    def counted(payload, watch):
        runs.append(payload["question_id"])
        return run(payload, watch)

    def busy():
        ended.append("begun")
        return lambda: ended.append("ended")

    services.busy = busy
    services.api.state.question_runner.run = counted

    async def run_and_close():
        events = ask(services, "alice", {"project_id": connected, "question": "결제 건수"})
        accepted = await anext(events)
        assert accepted["type"] == "accepted"
        assert len(services.api.state.question_starter.submitted) == 1
        await events.aclose()
        while services.api.state.question_starter.running:
            await asyncio.sleep(0.01)
        return accepted

    accepted = asyncio.run(run_and_close())
    assert runs == [accepted["question_id"]]
    assert stored(client, connected, accepted["question_id"])["status"] == "answered"
    assert ended == ["begun", "ended"]


def test_a_watcher_that_fails_does_not_fail_the_answer(client, services, connected, model):
    model.spec = COUNTED
    first = streamed(services, {"project_id": connected, "question": "결제 건수"})[0]["question"]
    again = Question.model_validate(first | {"id": "question-again"})
    services.api.state.questions.put(again)

    def gone(live):
        raise RuntimeError("the stream closed")

    services.api.state.question_runner.run({"project_id": connected, "question_id": again.id}, gone)
    assert stored(client, connected, again.id)["status"] == "answered"


def test_the_runtime_refuses_a_request_without_a_token(monkeypatch):
    from knoria_answerer import main
    from knoria_api.auth import Unauthenticated

    class Refusing:
        def authenticate(self, authorization):
            raise Unauthenticated("missing")

    monkeypatch.setattr(main, "_authenticator", lambda: Refusing())

    async def run():
        context = SimpleNamespace(request_headers={})
        return [e async for e in main.invoke({"project_id": "p", "question": "q"}, context)]

    [refused] = asyncio.run(run())
    assert (refused["code"], refused["status"]) == ("answerer.unauthenticated", 401)


def test_deployed_answerer_only_dispatches_stored_questions_and_cannot_run_models_or_sql(
    monkeypatch,
):
    from application import settings
    from knoria_answerer import main
    from knoria_api import mcp_backend

    for name, value in {
        "KNORIA_AUTH_MODE": "dev",
        "KNORIA_TABLE_NAME": "knoria",
        "KNORIA_ARTIFACT_BUCKET": "artifacts",
        "KNORIA_DOCUMENT_BUCKET": "documents",
        # The backend named with it: a deploy worktree's local.env names its own.
        "KNORIA_SEARCH_BACKEND": "opensearch",
        "KNORIA_SEARCH_ENDPOINT": "https://abc123example.ap-northeast-2.aoss.amazonaws.com",
        "KNORIA_QUESTION_FUNCTION_NAME": "knoria-chat-question-worker",
        "AWS_DEFAULT_REGION": "ap-northeast-2",
    }.items():
        monkeypatch.setenv(name, value)
    settings.get_settings.cache_clear()
    main.services.cache_clear()
    started = []

    class Starter:
        def __init__(self, name):
            started.append(name)

        def start(self, question):
            started.append(question.id)

    monkeypatch.setattr(mcp_backend, "LambdaQuestionStarter", Starter)
    try:
        state = main.services().api.state
        with pytest.raises(RuntimeError, match="delegates answering"):
            state.question_runner.query_factory(None, None)
        with pytest.raises(RuntimeError, match="delegates answering"):
            state.question_runner.model_client()
        state.question_starter.start(SimpleNamespace(id="stored-question"))
        assert started == ["knoria-chat-question-worker", "stored-question"]
        # Agent chat's document search: the collection searched (never written or deleted)
        # on the deployed endpoint, the query embedded within a request's time.
        from adapters.models.document_embeddings import QUERY_CONFIG, DocumentEmbeddings
        from adapters.persistence import search_index

        search = state.document_search
        assert isinstance(search.index_records.search, search_index.SearchQueryCall)
        assert (
            search.index_records.search.collection.origin
            == "https://abc123example.ap-northeast-2.aoss.amazonaws.com"
        )
        assert search.index_records.search.collection.http._timeout == search_index.READ_TIMEOUT_S
        for refused in (search.index_records.put, search.index_records.delete):
            with pytest.raises(PermissionError):
                refused("documents-v1", [])
        assert isinstance(search.embed, DocumentEmbeddings) and search.embed.interactive
        config = search.embed.client.meta.config
        assert (config.read_timeout, config.connect_timeout) == (
            QUERY_CONFIG.read_timeout,
            QUERY_CONFIG.connect_timeout,
        )
        assert search.embed.client.meta.region_name == "us-east-1"
    finally:
        settings.get_settings.cache_clear()
        main.services.cache_clear()


OTHER_MODEL = "global.anthropic.claude-opus-5-5"


def test_a_question_is_answered_with_the_model_its_asker_picked(client, services, connected, model):
    model.spec = COUNTED
    model.calls.clear()
    events = streamed(
        services, {"project_id": connected, "question": "결제 건수", "model_id": OTHER_MODEL}
    )
    accepted = events[0]
    assert (accepted["model_id"], accepted["model_fell_back"]) == (OTHER_MODEL, False)
    assert model.calls and {c["modelId"] for c in model.calls} == {OTHER_MODEL}
    # Kept on the question and on its answer: visible later, and in an evaluation.
    kept = stored(client, connected, accepted["question_id"])
    assert (kept["model_id"], kept["answer"]["model_id"]) == (OTHER_MODEL, OTHER_MODEL)


def test_a_model_not_among_the_choices_falls_back_to_the_default_and_says_so(
    client, services, connected, model
):
    model.spec = COUNTED
    model.calls.clear()
    default = services.api.state.question_runner.model_id
    events = streamed(
        services, {"project_id": connected, "question": "결제 건수", "model_id": "vendor.other-1"}
    )
    accepted = events[0]
    assert (accepted["model_id"], accepted["model_fell_back"]) == (default, True)
    assert {c["modelId"] for c in model.calls} == {default}
    assert stored(client, connected, accepted["question_id"])["model_id"] == default


def test_a_question_stopped_mid_answer_ends_cancelled_its_query_stopped_and_billed(
    client, services, connected, model
):
    from core.stopping import Cancelled

    model.spec = COUNTED
    services.api.state.stop_questions = True
    running = asyncio.Event()
    seen: dict[str, object] = {}
    loop: asyncio.AbstractEventLoop | None = None

    def held(source, consume, max_scanned_bytes=None, *, stop=None):
        """Athena with a query that runs until its question is stopped."""

        def query(sql):
            assert stop is not None  # a question's query names its question
            assert loop is not None
            loop.call_soon_threadsafe(running.set)
            while not stop.requested():
                time.sleep(0.01)
            seen["stopped"] = stop.question_id
            raise Cancelled(4_096)

        return query

    services.api.state.question_runner.query_factory = held

    async def run():
        nonlocal loop
        loop = asyncio.get_running_loop()
        events = ask(services, "alice", {"project_id": connected, "question": "결제 건수"})
        accepted = await anext(events)
        reading = asyncio.ensure_future(_rest(events))
        await asyncio.wait_for(running.wait(), 5)
        stop = [
            e
            async for e in ask(
                services,
                "alice",
                {
                    "action": "cancel",
                    "project_id": connected,
                    "question_id": accepted["question_id"],
                },
            )
        ]
        return accepted, stop, await asyncio.wait_for(reading, 10)

    accepted, stop, rest = asyncio.run(run())
    question_id = accepted["question_id"]
    assert kinds(stop) == ["cancelled", "done"]
    assert stop[0]["question"]["cancel_requested"] is True
    # The query running then was stopped, and the answer loop went no further.
    assert seen["stopped"] == question_id
    assert kinds(rest)[-2:] == ["answer", "done"]
    kept = stored(client, connected, question_id)
    assert rest[-2]["question"] == kept
    assert kept["status"] == "cancelled"
    assert kept["answer"]["status"] == "cancelled"
    assert kept["answer"]["billed_bytes"] == 4_096  # what it scanned before it stopped


async def _rest(events):
    return [e async for e in events]


def test_a_stop_is_refused_while_stopping_is_off_and_to_anyone_but_the_asker(
    client, services, connected, model, as_user
):
    model.spec = COUNTED
    [accepted, *_] = streamed(services, {"project_id": connected, "question": "결제 건수"})
    cancel = {"action": "cancel", "project_id": connected, "question_id": accepted["question_id"]}
    [refused] = streamed(services, cancel)
    assert (refused["type"], refused["code"], refused["status"]) == ("error", REFUSED, 409)
    services.api.state.stop_questions = True
    [elsewhere] = streamed(services, cancel, user="outsider")
    assert (elsewhere["code"], elsewhere["status"]) == (REFUSED, 404)
    [unread] = streamed(services, {"action": "cancel", "project_id": connected})
    assert (unread["code"], unread["status"]) == (INVALID, 422)
    # Answered already: said as it is, nothing written.
    ended = streamed(services, cancel)
    assert kinds(ended) == ["cancelled", "done"]
    assert ended[0]["question"]["status"] == "answered"
    assert ended[0]["question"]["cancel_requested"] is False


def test_an_answer_whose_reader_was_narrowed_while_it_ran_is_streamed_withheld(
    app, client, services, connected, model, source_queries, as_user, monkeypatch, scoped
):
    """The stream's answer is the question as the API serves it: held to its asker's
    scope as it is when it is read (answer_scope), not as it was when it was asked."""
    from application.projects.access import Role
    from application.questions.answer_scope import within_scope
    from core.analysis.athena import QueryResult
    from core.query.firewall import DataScope

    table = scoped(connected, COUNTED["measures"][0]["metric"].rsplit(".", 1)[0])
    app.state.projects.add_member(connected, "vera", Role.VIEWER)
    scope = f"/projects/{connected}/members/vera/scope"
    kept = client.put(scope, json={"tables": [table]}, headers=as_user("alice"))
    assert kept.status_code == 200, kept.text
    model.spec = COUNTED
    source_queries.result = QueryResult(["n"], [["424242"]], 0)
    # Narrowed while it is answered (after the run read its scope, before its answer is
    # kept): narrowed after the run returned, the stream could read the answer first
    # (seen on CI).
    converse = model.converse

    def narrowed_while_answering(**request):
        client.put(scope, json={"tables": []}, headers=as_user("alice"))
        return converse(**request)

    monkeypatch.setattr(model, "converse", narrowed_while_answering)
    events = streamed(services, {"project_id": connected, "question": "결제 건수"}, user="vera")

    said = next(e for e in events if e["type"] == "answer")
    assert said["answer"] is None and said["question"]["withheld"] == "access.narrowed"
    assert "424242" not in json.dumps(events) and "text" not in kinds(events)
    assert said["question"] == stored(client, connected, said["question_id"], user="vera")
    kept = services.api.state.questions.get(connected, said["question_id"])
    assert kept.answer is not None and "424242" in kept.answer.model_dump_json()  # as stored
    # Withheld for the narrowing: within the scope it was asked in, it is served.
    names = services.api.state.question_runner.relations(connected)
    asked_within = DataScope(tables=frozenset({table}))
    assert within_scope(kept, asked_within, names).withheld == ""


def test_the_stream_takes_every_field_of_intakes_question_and_passes_it_on():
    # A field QuestionInput gains is one the stream's payload must carry, or it is dropped.
    assert set(QuestionInput.model_fields) <= set(AskInput.model_fields)
    request = AskInput(project_id="p", question=" sales ", conversation_id="c", model_id="m")
    assert request.asked() == QuestionInput(question="sales", conversation_id="c", model_id="m")
    reply = AskInput(project_id="p", reply_to="q", reply=ClarificationReply(option=0), model_id="m")
    assert reply.replied() == ClarificationReply(option=0, model_id="m")
