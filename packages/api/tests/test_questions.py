import pytest

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}
ROWS_METRIC = "game_dw.sales_txn.sales_txn_rows"


@pytest.fixture
def project_id(client, as_user):
    return client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]


def ask(client, project_id, headers, text="결제 건수"):
    return client.post(
        f"/projects/{project_id}/questions", json={"question": text}, headers=headers
    )


def test_questions_wait_for_knowledge(client, project_id, as_user):
    response = ask(client, project_id, as_user("alice"))
    assert response.status_code == 409


def test_a_question_is_answered_with_sql_on_the_active_knowledge(
    client, project_id, as_user, model, source_queries
):
    client.post(
        f"/projects/{project_id}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    )
    model.spec = {
        "answerable": True,
        "measures": [{"metric": ROWS_METRIC, "label": "결제 건수"}],
    }
    source_queries.sql.clear()

    asked = ask(client, project_id, as_user("alice"))
    assert asked.status_code == 202
    question = client.get(
        f"/projects/{project_id}/questions/{asked.json()['id']}", headers=as_user("alice")
    ).json()
    assert question["status"] == "answered"
    assert question["answer"]["knowledge_version"] == 1
    assert question["answer"]["columns"] == ["결제 건수"]
    assert source_queries.sql == [question["answer"]["sql"]]
    assert "count(*)" in question["answer"]["sql"]
    assert '"결제 건수"' in model.questions[0]

    listed = client.get(f"/projects/{project_id}/questions", headers=as_user("alice")).json()
    assert [q["id"] for q in listed["questions"]] == [question["id"]]


def test_an_unanswerable_question_runs_no_sql(client, project_id, as_user, source_queries):
    client.post(
        f"/projects/{project_id}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    )
    source_queries.sql.clear()
    question = ask(client, project_id, as_user("alice"), "날씨").json()
    assert (question["status"], question["error"]) == ("not_answerable", "모름")
    assert source_queries.sql == []


def test_only_members_ask_or_read(client, project_id, as_user):
    assert ask(client, project_id, as_user("mallory")).status_code == 404
    listed = client.get(f"/projects/{project_id}/questions", headers=as_user("mallory"))
    assert listed.status_code == 404


def test_an_evaluation_runs_each_question_and_its_gold_query(
    app, client, project_id, as_user, model, source_queries
):
    from knoria_api.evaluation import EvalCase, evaluate

    client.post(
        f"/projects/{project_id}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    )
    model.spec = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "건수"}]}
    source_queries.sql.clear()
    runner = app.state.question_starter._runner
    gold = "SELECT count(*) FROM game_dw.sales_txn"
    report = evaluate(
        runner,
        project_id,
        [
            EvalCase(id="rows", question="결제 건수", gold_sql=gold),
            EvalCase(id="bad", question="지워", gold_sql="DELETE FROM game_dw.sales_txn"),
        ],
        workers=1,
    )
    by_id = {c.id: c for c in report.cases}
    assert (by_id["rows"].status, by_id["rows"].match) == ("answered", True)
    assert by_id["bad"].status == "gold_failed"
    assert not any(sql.startswith("DELETE") for sql in source_queries.sql)
    assert gold in source_queries.sql
