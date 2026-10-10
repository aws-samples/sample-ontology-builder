"""A member whose scope is narrowed after they asked is shown none of what their answers
read: before, an answer kept its rows and SQL, and every read of it (the question, the
conversation's history) served them as computed under the scope it was asked with.
Now each read holds the answer to the scope as it is (answer_scope): one that read a
table no longer allowed, or a column now denied, is the question alone, said withheld
(access.narrowed). An owner, who reads all of the data, is shown theirs as they are.
"""

import json

import pytest

from application.projects.access import Role
from core.analysis.athena import QueryResult

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}
ROWS_METRIC = "game_dw.sales_txn.sales_txn_rows"
TABLE = ROWS_METRIC.rsplit(".", 1)[0]
COUNTED = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "결제 건수"}]}
# The figure the answer found: nowhere in what a narrowed member is served.
FIGURE = "424242"


@pytest.fixture
def asked(app, client, as_user, model, source_queries):
    """A project whose viewer, vera, kept to one table, asked a question answered from
    it; the owner asked it too."""
    alice, vera = as_user("alice"), as_user("vera")
    project_id = client.post("/projects", json={"name": "p"}, headers=alice).json()["id"]
    client.post(
        f"/projects/{project_id}/sources", json={"name": "DW", "config": CONFIG}, headers=alice
    )
    app.state.projects.add_member(project_id, "vera", Role.VIEWER)
    scope(client, project_id, alice, [TABLE])
    model.spec = COUNTED
    source_queries.result = QueryResult(["건수"], [[FIGURE]], 0)
    question = ask(client, project_id, vera)
    assert question["status"] == "answered" and question["answer"]["sql"]
    assert FIGURE in json.dumps(question)
    owners = ask(client, project_id, alice)
    assert owners["status"] == "answered"
    return project_id, question, owners


def ask(client, project_id, headers):
    said = client.post(
        f"/projects/{project_id}/questions", json={"question": "결제 건수"}, headers=headers
    )
    assert said.status_code == 202, said.text
    return said.json()


def scope(client, project_id, owner, tables, denied=()):
    set_ = client.put(
        f"/projects/{project_id}/members/vera/scope",
        json={"tables": tables, "denied_columns": list(denied)},
        headers=owner,
    )
    assert set_.status_code == 200, set_.text


def withheld(question, text="결제 건수"):
    """The question alone, said withheld: nothing of what its answer read."""
    body = json.dumps(question, ensure_ascii=False)
    assert question["withheld"] == "access.narrowed"
    assert question["question"] == text
    assert question["answer"] is None and question["ontop"] is None
    assert FIGURE not in body and "SELECT" not in body.upper() and TABLE not in body
    return True


def reads(client, project_id, question, headers):
    """Every read of a stored question a person makes: the question, and its
    conversation's history."""
    one = client.get(f"/projects/{project_id}/questions/{question['id']}", headers=headers)
    held = client.get(
        f"/projects/{project_id}/conversations/{question['conversation_id']}/questions",
        headers=headers,
    )
    assert one.status_code == held.status_code == 200
    [listed] = [q for q in held.json()["questions"] if q["id"] == question["id"]]
    return [one.json(), listed]


def test_within_the_scope_it_was_asked_in_the_answer_is_served_whole(client, as_user, asked):
    project_id, question, _ = asked
    for read in reads(client, project_id, question, as_user("vera")):
        assert read["withheld"] == "" and read["answer"]["rows"] == question["answer"]["rows"]


def test_a_viewer_narrowed_to_no_table_sees_no_rows_on_any_path(client, as_user, asked):
    project_id, question, owners = asked
    alice, vera = as_user("alice"), as_user("vera")
    scope(client, project_id, alice, [])

    assert all(withheld(read) for read in reads(client, project_id, question, vera))
    # What is asked of the answer itself is refused: it would read what it read.
    base = f"/projects/{project_id}/questions/{question['id']}"
    compared = client.post(f"{base}/compare", headers=vera)
    remembered = client.post(f"{base}/remember", json={"assumption": 0}, headers=vera)
    assert compared.status_code == remembered.status_code == 403
    # The owner reads all of the data: theirs is as it was.
    [one, listed] = reads(client, project_id, owners, alice)
    assert one["withheld"] == listed["withheld"] == ""
    assert FIGURE in json.dumps(one) and one["answer"]["sql"] == owners["answer"]["sql"]


def test_a_column_the_answer_read_denied_since_withholds_it(
    app, client, as_user, asked, model, source_queries
):
    """SQL the model wrote, reading a column by name: denied since, it is withheld; an
    answer that counts the table's rows (COUNT(*), no column) still is not."""
    project_id, counted, _ = asked
    vera = as_user("vera")
    plain = type(model).converse.__get__(model)
    answers = {
        "record_query": {"answerable": False, "reason": "표현 못 함", "unsupported": "재집계"},
        "record_sql": {"answerable": True, "sql": f'SELECT guid AS "유저" FROM {TABLE}'},
    }

    def converse(**request):
        model.spec = answers[request["toolConfig"]["tools"][0]["toolSpec"]["name"]]
        return plain(**request)

    model.converse = converse
    named = ask(client, project_id, vera)
    assert named["answer"]["engine"] == "direct" and FIGURE in json.dumps(named)

    scope(client, project_id, as_user("alice"), [TABLE], denied=[f"{TABLE}.guid"])

    assert all(withheld(read) for read in reads(client, project_id, named, vera))
    for read in reads(client, project_id, counted, vera):
        assert read["withheld"] == "" and FIGURE in json.dumps(read)


def test_scope_given_back_shows_the_answer_again(client, as_user, asked):
    """Nothing was taken from the stored answer: only what is served."""
    project_id, question, _ = asked
    scope(client, project_id, as_user("alice"), [])
    scope(client, project_id, as_user("alice"), [TABLE])
    for read in reads(client, project_id, question, as_user("vera")):
        assert read["withheld"] == "" and FIGURE in json.dumps(read)


def test_a_follow_up_is_not_read_in_the_light_of_an_answer_withheld(
    app, client, as_user, asked, model
):
    """The turns a follow-up is read with are the ones its person may see now: an answer
    withheld says nothing to the model."""
    project_id, question, _ = asked
    vera = as_user("vera")
    other = next(
        t.id for t in app.state.question_runner.snapshot(project_id).tables if t.id != TABLE
    )

    def earlier_turns():
        model.calls.clear()
        client.post(
            f"/projects/{project_id}/questions",
            json={"question": "그럼 지난주는?", "conversation_id": question["conversation_id"]},
            headers=vera,
        )
        first = model.calls[0]["messages"]
        return [m["content"][0].get("text", "") for m in first[:-1]]

    assert "결제 건수" in earlier_turns()  # within the scope: read in its light
    scope(client, project_id, as_user("alice"), [other])
    assert "결제 건수" not in earlier_turns()


def test_an_answer_keeps_the_scope_it_was_made_within_and_never_serves_it(app, client, asked):
    """The runner stores the scope the asker had (AnsweredScope): vera's one table, the
    owner's every table. The question as served names neither."""
    project_id, question, owners = asked
    kept = app.state.questions.get(project_id, question["id"])
    assert kept.answered_within is not None and kept.answered_within.tables == [TABLE]
    whole = app.state.questions.get(project_id, owners["id"])
    assert whole.answered_within is not None and whole.answered_within.tables is None
    assert "answered_within" not in json.dumps(question)


def test_a_greeting_a_narrowed_viewer_was_replied_is_shown_again(client, as_user, asked):
    """A greeting reads no data: the reply is within every scope, read again as it was
    said, not withheld."""
    project_id, _, _ = asked
    vera = as_user("vera")
    said = client.post(
        f"/projects/{project_id}/questions", json={"question": "안녕하세요"}, headers=vera
    )
    assert said.status_code == 202 and said.json()["status"] == "chat"
    again = client.get(f"/projects/{project_id}/questions/{said.json()['id']}", headers=vera)
    assert again.json()["withheld"] == "" and again.json()["answer"]["message"]


def test_a_run_that_fails_is_held_to_the_scope_it_ran_within_not_one_narrowed_since(
    app, client, as_user, asked, monkeypatch
):
    """Asked with two tables, narrowed to one while it ran, failed naming the other's
    column: the error is what the wider scope read. The run keeps the scope it read once,
    as it keeps it answered, so the narrowed member is not shown the column (before, the
    error was held to the scope read again when it failed: the narrower, covering it)."""
    project_id, _, _ = asked
    alice, vera = as_user("alice"), as_user("vera")
    runner = app.state.question_runner
    other = next(t.id for t in runner.snapshot(project_id).tables if t.id != TABLE)
    scope(client, project_id, alice, [TABLE, other])
    hidden = f"{other}.price"

    def narrowed_then_failed(*_args, **_kwargs):
        scope(client, project_id, alice, [TABLE])
        raise RuntimeError(f"{hidden} 를 읽지 못했습니다")

    monkeypatch.setattr(runner, "ask", narrowed_then_failed)
    failed = ask(client, project_id, vera)
    assert failed["status"] == "failed"
    kept = app.state.questions.get(project_id, failed["id"])
    assert kept.answered_within is not None
    assert set(kept.answered_within.tables or []) == {TABLE, other}
    again = client.get(f"/projects/{project_id}/questions/{failed['id']}", headers=vera)
    assert again.json()["withheld"] == "access.narrowed" and hidden not in again.text
