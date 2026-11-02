import pytest

from application.questions.question_runner import QuestionRunner
from core.query.answer import Answer

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}
CHANGE = {"kind": "table.update", "table": "game_dw.sales_txn", "label": "Revised sales"}


@pytest.fixture
def project(client, as_user):
    id = client.post(
        "/projects", json={"name": "review contract"}, headers=as_user("alice")
    ).json()["id"]
    client.post(
        f"/projects/{id}/sources", json={"name": "Data", "config": CONFIG}, headers=as_user("alice")
    )
    return id


@pytest.fixture
def change(project, scoped):
    """CHANGE in the knowledge's ids: the project's analysis issued them."""
    return scoped(project, CHANGE)


def test_raw_apply_requests_require_both_reviewed_version_and_contents(
    client, as_user, project, change
):
    base = f"/projects/{project}/knowledge"
    assert (
        client.post(
            f"{base}/changes", json={"changes": [change], "apply": True}, headers=as_user("alice")
        ).status_code
        == 422
    )
    proposed = client.post(
        f"{base}/changes", json={"changes": [change]}, headers=as_user("alice")
    ).json()
    assert (
        client.post(f"{base}/changes/{proposed['id']}/apply", headers=as_user("alice")).status_code
        == 422
    )
    assert (
        client.post(
            f"{base}/changes/apply", json={"ids": [proposed["id"]]}, headers=as_user("alice")
        ).status_code
        == 422
    )
    assert (
        client.post(f"{base}/chats/unknown/messages/0/apply", headers=as_user("alice")).status_code
        == 422
    )
    active = client.get(f"{base}/pages", headers=as_user("alice")).json()["data"]
    assert active["version"]["version"] == 1


@pytest.mark.parametrize(
    ("before", "after", "column_type"),
    [("12", "13", "bigint"), ("1000000", "1000001", "bigint"), ("00123", "123", "varchar")],
)
def test_changed_values_must_be_reviewed_and_a_new_result_invalidates_old_consent(
    client, as_user, project, monkeypatch, change, before, after, column_type
):
    def ask(self, _project, question, snapshot, **kwargs):
        value = after if snapshot.table(change["table"]).label == "Revised sales" else before
        return Answer(
            question=question,
            status="answered",
            knowledge_version=snapshot.version,
            columns=["count"],
            column_types=[column_type],
            rows=[[value]],
        )

    monkeypatch.setattr(QuestionRunner, "ask", ask)
    evals = f"/projects/{project}/evaluations"
    knowledge = f"/projects/{project}/knowledge"
    reference = client.post(
        f"{evals}/cases",
        json={
            "title": "Count",
            "question": "How many?",
            "checks": [{"kind": "number", "minimum": 0}],
        },
        headers=as_user("alice"),
    ).json()
    impact = client.post(
        f"{knowledge}/impact", json={"changes": [change], "run": False}, headers=as_user("alice")
    ).json()
    started = client.post(
        f"{evals}/runs",
        json={"case_ids": [reference["id"]], "changes": [change]},
        headers=as_user("alice"),
    ).json()
    run = client.get(f"{evals}/runs/{started['id']}", headers=as_user("alice")).json()
    [result] = run["results"]
    assert result["before"]["verdict"] == result["after"]["verdict"] == "passed"
    assert result["change"] == "changed"
    body = {
        "changes": [change],
        "apply": True,
        "base_version": impact["base_version"],
        "impact_token": impact["impact_token"],
    }
    refused = client.post(f"{knowledge}/changes", json=body, headers=as_user("alice"))
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "evaluation.stale"
    receipt = {"evaluation_id": run["id"], "evaluation_revision": run["revision"]}
    refused = client.post(f"{knowledge}/changes", json=body | receipt, headers=as_user("alice"))
    assert (
        refused.status_code == 409
        and refused.json()["detail"]["code"] == "evaluation.review_required"
    )
    confirmed = client.post(
        f"{evals}/runs/{run['id']}/results/{reference['id']}/intended",
        json={
            "revision": run["revision"],
            "reason": "The business definition intentionally changed.",
        },
        headers=as_user("alice"),
    )
    assert confirmed.status_code == 200, confirmed.text
    stale = client.post(f"{knowledge}/changes", json=body | receipt, headers=as_user("alice"))
    assert stale.status_code == 409
    receipt["evaluation_revision"] = confirmed.json()["revision"]
    applied = client.post(f"{knowledge}/changes", json=body | receipt, headers=as_user("alice"))
    assert applied.status_code == 201, applied.text
    final = client.get(f"{evals}/runs/{run['id']}", headers=as_user("alice")).json()["results"][0]
    assert final["change"] == "intended" and final["observed_change"] == "changed"
    assert final["reviewed_by"] == "alice"


def test_registry_rejects_observation_only_cases(client, as_user, project):
    response = client.post(
        f"/projects/{project}/evaluations/cases",
        json={
            "title": "Speed",
            "question": "How many?",
            "checks": [{"kind": "latency", "maximum": 5000}],
        },
        headers=as_user("alice"),
    )
    assert response.status_code == 422
