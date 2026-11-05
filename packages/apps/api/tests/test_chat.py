import asyncio
import json

import pytest
from mcp_contract.client import McpCallError

from application.projects.access import Role
from knoria_api.auth import Principal
from knoria_api.mcp_bridge import project_client

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}


@pytest.fixture
def project(client, as_user, model, scoped):
    p = client.post("/projects", json={"name": "chat"}, headers=as_user("alice")).json()["id"]
    client.post(
        f"/projects/{p}/sources", json={"name": "DW", "config": CONFIG}, headers=as_user("alice")
    )
    model.spec = scoped(
        p,
        {
            "answerable": True,
            "measures": [{"metric": "game_dw.sales_txn.sales_txn_rows", "label": "결제 건수"}],
        },
    )
    return p


def test_default_chat_uses_mcp_and_returns_the_same_full_question_once(
    app, client, as_user, project, source_queries, monkeypatch
):
    from mcp.client import Client

    calls = []
    original = Client.call_tool

    async def observed(self, name, arguments=None, **kwargs):
        calls.append((name, arguments))
        return await original(self, name, arguments, **kwargs)

    monkeypatch.setattr(Client, "call_tool", observed)
    source_queries.sql.clear()
    root = f"/projects/{project}"
    sent = client.post(
        root + "/chat/questions", json={"question": "결제 건수"}, headers=as_user("alice")
    )
    assert sent.status_code == 202, sent.text
    question = sent.json()
    direct = client.get(root + f"/questions/{question['id']}", headers=as_user("alice")).json()
    assert question == direct
    assert question["revision"] > 0
    assert (
        client.get(root + f"/chat/questions/{question['id']}", headers=as_user("alice")).json()
        == direct
    )
    assert {"spec", "read", "column_types", "scanned_bytes"} <= question["answer"].keys()
    assert source_queries.sql == [question["answer"]["sql"]]
    assert [name for name, _ in calls].count("ask") == 1
    assert all(args["project_id"] == project for _, args in calls)
    for suffix in (
        "/conversations",
        "/question-options",
        f"/conversations/{question['conversation_id']}/questions",
    ):
        assert client.get(root + "/chat" + suffix, headers=as_user("alice")).json() == (
            client.get(root + suffix, headers=as_user("alice")).json()
        )
    assert (
        "progress" not in question and "answered_within" not in question and "lease" not in question
    )
    progress = client.get(
        root + f"/questions/{question['id']}/progress", headers=as_user("alice")
    ).json()
    assert [(e["stage"], e["step"]) for e in progress["events"]] == [
        ("", "prepare"),
        ("queryspec", ""),
        ("queryspec", "interpret"),
        ("queryspec", "data_clock"),
        ("queryspec", "query"),
    ]


@pytest.mark.parametrize("enabled", [False, True])
def test_chat_options_use_the_service_capability_once_outside_the_event_loop(
    app, client, as_user, project, monkeypatch, enabled
):
    from knoria_api import chat_capabilities

    app.state.agent_chat = enabled
    calls = []
    original = chat_capabilities.project_agent_enabled

    def observed(api, project_id, user):
        # Capability checks can read stores; the synchronous service route owns them.
        with pytest.raises(RuntimeError):
            asyncio.get_running_loop()
        result = original(api, project_id, user)
        calls.append((project_id, user, result))
        return result

    monkeypatch.setattr(chat_capabilities, "project_agent_enabled", observed)
    path = f"/projects/{project}/chat/question-options"
    response = client.get(path, headers=as_user("alice"))
    assert response.status_code == 200, response.text
    assert response.json()["agent_chat"] is enabled
    assert calls == [(project, "alice", enabled)]
    assert client.get(path).status_code == 401
    assert client.get(path, headers=as_user("bob")).status_code == 404
    assert calls == [(project, "alice", enabled)]


def test_inner_api_never_gets_a_forwarded_token_or_a_shared_principal(app, project):
    async def scenario():
        async def options(user):
            async with project_client(app, Principal(user, user), project) as client:
                try:
                    return await client.data("question_options")
                except McpCallError as error:
                    return error.status

        allowed, denied = await asyncio.gather(options("alice"), options("stranger"))
        assert isinstance(allowed, dict)
        assert denied == 404
        assert app.dependency_overrides == {}

    asyncio.run(scenario())


def test_auth_ownership_and_service_refusals_keep_their_http_status(app, client, as_user, project):
    root = f"/projects/{project}/chat"
    assert client.get(root + "/question-options").status_code == 401
    assert client.get(root + "/question-options", headers=as_user("bob")).status_code == 404
    app.state.projects.add_member(project, "bob", Role.VIEWER)
    sent = client.post(
        root + "/questions", json={"question": "결제 건수"}, headers=as_user("alice")
    )
    q = sent.json()
    assert client.get(root + f"/questions/{q['id']}", headers=as_user("bob")).status_code == 404
    assert (
        client.get(
            root + f"/conversations/{q['conversation_id']}/questions", headers=as_user("bob")
        ).status_code
        == 404
    )
    app.state.stop_questions = False
    assert (
        client.post(root + f"/questions/{q['id']}/cancel", headers=as_user("alice")).status_code
        == 409
    )
    assert not json.loads(client.get(root + "/conversations", headers=as_user("bob")).text)[
        "conversations"
    ]


def test_chat_reply_preserves_the_canonical_question_revision(
    client, as_user, project, model, scoped
):
    from packages.apps.api.tests.test_questions import CLARIFY

    root = f"/projects/{project}"
    answer = model.spec
    model.spec = scoped(project, CLARIFY)
    asked = client.post(
        root + "/chat/questions",
        json={"question": "하늘별 결제 건수"},
        headers=as_user("alice"),
    ).json()
    assert asked["status"] == "needs_clarification"
    model.spec = answer
    reply = client.post(
        root + f"/chat/questions/{asked['id']}/reply",
        json={"option": 0},
        headers=as_user("alice"),
    )
    assert reply.status_code == 202
    answered = reply.json()
    assert answered["status"] == "answered" and answered["revision"] > 0
    assert (
        answered
        == client.get(root + f"/questions/{answered['id']}", headers=as_user("alice")).json()
    )


def test_chat_cancellation_preserves_the_canonical_question_revision(app, client, as_user, project):
    class Queued:
        def start(self, question):
            pass

    app.state.question_starter = Queued()
    app.state.stop_questions = True
    root = f"/projects/{project}"
    asked = client.post(
        root + "/chat/questions", json={"question": "결제 건수"}, headers=as_user("alice")
    ).json()
    assert asked["status"] == "running"
    cancelled = client.post(
        root + f"/chat/questions/{asked['id']}/cancel", headers=as_user("alice")
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["revision"] > asked["revision"]
    assert (
        cancelled.json()
        == client.get(root + f"/questions/{asked['id']}", headers=as_user("alice")).json()
    )


def test_user_admission_is_shared_between_rest_and_mcp_and_starts_only_two_jobs(
    app, client, as_user, project
):
    started = []

    class Queued:
        def start(self, question):
            started.append(question.id)

    app.state.question_starter = Queued()
    root = f"/projects/{project}"
    for path in (root + "/questions", root + "/chat/questions"):
        assert (
            client.post(path, json={"question": "결제 건수"}, headers=as_user("alice")).status_code
            == 202
        )
    denied = client.post(
        root + "/chat/questions", json={"question": "결제 건수"}, headers=as_user("alice")
    )
    assert denied.status_code == 429 and denied.headers["retry-after"] == "5"
    assert len(started) == 2


@pytest.mark.parametrize(("language", "name"), [("en", "English"), ("ja", "Japanese")])
def test_screen_language_reaches_the_model_and_host_without_rewriting_the_question(
    client, as_user, project, model, monkeypatch, language, name
):
    from application.questions.question_runner import QuestionRunner

    host_languages = []
    original = QuestionRunner.ask

    def observed(self, *args, **kwargs):
        host_languages.append(kwargs.get("response_language"))
        return original(self, *args, **kwargs)

    monkeypatch.setattr(QuestionRunner, "ask", observed)
    model.calls.clear()
    response = client.post(
        f"/projects/{project}/chat/questions",
        headers=as_user("alice"),
        json={"question": "결제 건수", "response_language": language},
    )
    assert response.status_code == 202
    assert response.json()["question"] == "결제 건수"
    assert response.json()["response_language"] == language
    assert host_languages == [language]
    assert model.calls
    assert all(name in call["system"][-1]["text"] for call in model.calls)


def test_greeting_uses_ui_language_instead_of_input_language(client, as_user, project, model):
    model.calls.clear()
    response = client.post(
        f"/projects/{project}/chat/questions",
        headers=as_user("alice"),
        json={"question": "안녕하세요", "response_language": "ja"},
    )
    assert response.status_code == 202
    assert response.json()["answer"]["message"].startswith("こんにちは")
    assert not model.calls


def test_answer_wording_reads_authorized_prose_without_asking_or_changing_answer(
    app, client, as_user, project, source_queries
):
    from application.questions.answer_wording import AnswerWording, answer_texts

    root = f"/projects/{project}/chat"
    question = client.post(
        root + "/questions", json={"question": "결제 건수"}, headers=as_user("alice")
    ).json()
    calls = []

    def translate(q, language):
        calls.append((q.id, language))
        original = answer_texts(q)
        return AnswerWording(language=language, original=original, translated=original)

    app.state.answer_translation_enabled = True
    app.state.answer_translator = translate
    sql = list(source_queries.sql)
    url = root + f"/questions/{question['id']}/wording"
    assert client.post(url, json={"language": "en"}, headers=as_user("stranger")).status_code in {
        403,
        404,
    }
    assert calls == []
    assert client.post(url, json={"language": "zz"}, headers=as_user("alice")).status_code == 422
    result = client.post(url, json={"language": "en"}, headers=as_user("alice"))
    assert result.status_code == 200, result.text
    assert calls == [(question["id"], "en")]
    assert source_queries.sql == sql
    assert (
        client.get(root + f"/questions/{question['id']}", headers=as_user("alice")).json()
        == question
    )
