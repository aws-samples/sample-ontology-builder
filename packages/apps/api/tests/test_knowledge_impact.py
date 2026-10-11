import pytest

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}
ROWS_METRIC = "game_dw.sales_txn.sales_txn_rows"
TERM = {
    "kind": "term.add",
    "term": {
        "term": "결제 건",
        "meaning": "매출 거래 한 건",
        "refers": [{"table": "game_dw.sales_txn"}],
        "source": "chat:c1",
        "added_by": "alice",
        "added_at": "2026-09-25T10:00:00+00:00",
    },
}


@pytest.fixture
def project_id(client, as_user, model):
    headers = as_user("alice")
    project = client.post("/projects", json={"name": "p"}, headers=headers).json()["id"]
    client.post(
        f"/projects/{project}/sources", json={"name": "DW", "config": CONFIG}, headers=headers
    )
    model.spec = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "결제 건수"}]}
    asked = client.post(
        f"/projects/{project}/questions", json={"question": "결제 건수"}, headers=headers
    ).json()
    # Its person confirmed this answer: the knowledge must keep giving it.
    repo = client.app.state.questions
    repo.put(repo.get(project, asked["id"]).model_copy(update={"verified_id": "verified-1"}))
    return project


def impact_of(client, project_id, as_user, **body):
    return client.post(
        f"/projects/{project_id}/knowledge/impact", json=body, headers=as_user("alice")
    )


def test_removing_a_metric_breaks_the_confirmed_question_that_counts_with_it(
    client, project_id, as_user
):
    found = impact_of(
        client, project_id, as_user, changes=[{"kind": "metric.remove", "metric": ROWS_METRIC}]
    ).json()
    assert found["questions_read"] == 1 and found["counts"]["breaks"] == 1
    [broken] = found["differing"]
    assert (broken["question"], broken["how"], broken["confirmed"]) == ("결제 건수", "breaks", True)
    assert found["safe"] is False
    assert {"kind": "metric", "id": ROWS_METRIC, "how": "removed"}.items() <= found["reached"][
        0
    ].items()


def test_a_new_word_reaches_the_term_and_changes_no_answer(client, project_id, as_user):
    found = impact_of(client, project_id, as_user, changes=[TERM]).json()
    assert found["counts"] == {"same": 1, "changes": 0, "breaks": 0, "mends": 0}
    assert found["safe"] is True
    assert [(r["kind"], r["how"]) for r in found["reached"]] == [("term", "added")]


def test_remembering_an_assumption_is_not_confirmation_of_the_answer(
    client, project_id, as_user, app
):
    [question] = app.state.questions.list(project_id, 10)
    app.state.questions.put(question.model_copy(update={"verified_id": "", "remembered": [0]}))
    found = impact_of(client, project_id, as_user, changes=[TERM]).json()
    assert found["questions_read"] == 1
    assert found["confirmed_read"] == 0
    assert found["safe"] is False


def test_waiting_changes_are_read_with_the_proposal_and_a_bad_one_is_refused(
    client, project_id, as_user
):
    waiting = client.post(
        f"/projects/{project_id}/knowledge/changes",
        json={"title": "문서에서", "changes": [TERM]},
        headers=as_user("alice"),
    ).json()
    found = impact_of(client, project_id, as_user, applies=[waiting["id"]]).json()
    assert [r["id"] for r in found["reached"]] == ["결제 건"]
    refused = impact_of(
        client, project_id, as_user, changes=[{"kind": "metric.remove", "metric": "nope"}]
    )
    assert refused.status_code == 422


def test_a_rule_that_leaves_rows_out_changes_the_sql_and_both_are_run_and_compared(
    client, project_id, as_user, source_queries
):
    ran = len(source_queries.sql)
    rule = {"kind": "exclusion.set", "table": "game_dw.sales_txn", "column": "guid", "value": "x"}
    found = impact_of(client, project_id, as_user, changes=[rule]).json()
    [changed] = found["differing"]
    assert changed["how"] == "changes" and "guid" in changed["after_sql"]
    # Both readings ran where the data is; with the same (empty) rows they agree.
    assert len(source_queries.sql) == ran + 2
    assert changed["compared"]["same"] is True
    assert found["safe"] is True
    # Asked not to run, only the SQL is compared.
    quiet = impact_of(client, project_id, as_user, changes=[rule], run=False).json()
    assert quiet["differing"][0]["compared"] is None and len(source_queries.sql) == ran + 2


def test_a_version_says_what_it_changed_and_where_it_came_from_and_can_be_gone_back_from(
    client, project_id, as_user
):
    headers = as_user("alice")
    first = client.get(f"/projects/{project_id}/knowledge/pages", headers=headers).json()["data"][
        "version"
    ]
    applied = client.post(
        f"/projects/{project_id}/knowledge/changes",
        json={"title": "결제 건 정의", "changes": [TERM], "apply": True},
        headers=headers,
    ).json()
    version = applied["applied_version"]
    told = client.get(
        f"/projects/{project_id}/knowledge/versions/{version}/changes", headers=headers
    ).json()
    assert told["previous"] == first["version"]
    assert [s["title"] for s in told["sources"]] == ["결제 건 정의"]
    assert [(r["kind"], r["id"], r["how"]) for r in told["reached"]] == [
        ("term", "결제 건", "added")
    ]
    # New lately, for the graph to light.
    recent = client.get(f"/projects/{project_id}/knowledge/recent", headers=headers).json()
    assert [r["id"] for r in recent["reached"]] == ["결제 건"]

    back = client.post(
        f"/projects/{project_id}/knowledge/versions/{first['version']}/restore", headers=headers
    ).json()
    assert back["version"] == version + 1 and back["origin"] == f"restore:{first['version']}"
    now = client.get(f"/projects/{project_id}/knowledge/pages", headers=headers).json()["data"]
    assert now["snapshot"]["terms"] == []
    # Going back is a version too: what it undid is told like any other.
    undone = client.get(
        f"/projects/{project_id}/knowledge/versions/{back['version']}/changes", headers=headers
    ).json()
    assert [(r["id"], r["how"]) for r in undone["reached"]] == [("결제 건", "removed")]


@pytest.fixture
def client(reviewed_client):
    return reviewed_client
