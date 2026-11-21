from datetime import UTC, datetime

from application.projects.access import Role
from application.questions.question_store import Question
from core.query.answer import Answer


def _project(client, as_user):
    return client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]


def _asked(app, project_id, id, text, status):
    app.state.questions.put(
        Question(
            id=id,
            project_id=project_id,
            conversation_id=id,
            question=text,
            asked_by="alice",
            asked_at=datetime.now(UTC),
            status=status,
            answer=Answer(question=text, knowledge_version=1, status=status, message=""),
        )
    )


def test_an_editor_builds_reads_and_sets_aside_the_gap_queue(app, client, as_user, model):
    project_id = _project(client, as_user)
    _asked(app, project_id, "q1", "주요 국가 매출", "needs_clarification")
    _asked(app, project_id, "q2", "주요 국가의 결제자", "not_answerable")
    app.state.question_embeddings = lambda text, purpose: [1.0, 0.0]
    model.spec = {"missing": "'주요 국가'가 어느 국가인지", "fix": "term"}
    root = f"/projects/{project_id}/gaps"
    assert client.get(root, headers=as_user("alice")).json() is None
    built = client.post(f"{root}/build", headers=as_user("alice")).json()
    [gap] = built["gaps"]
    assert (gap["missing"], gap["fix"], len(gap["questions"])) == (
        "'주요 국가'가 어느 국가인지",
        "term",
        2,
    )
    assert client.get(root, headers=as_user("alice")).json() == built
    aside = client.post(
        f"{root}/{gap['key']}/set-aside",
        json={"reason": "사업부마다 다름"},
        headers=as_user("alice"),
    ).json()
    assert aside["gaps"][0]["set_aside"]["reason"] == "사업부마다 다름"
    app.state.projects.add_member(project_id, "vera", Role.VIEWER)
    assert client.get(root, headers=as_user("vera")).status_code == 403


def test_a_reader_says_an_answer_did_not_help_and_can_take_it_back(app, client, as_user):
    project_id = _project(client, as_user)
    _asked(app, project_id, "q1", "환불 건수", "answered")
    app.state.projects.add_member(project_id, "vera", Role.VIEWER)
    path = f"/projects/{project_id}/questions/q1/feedback"
    said = client.post(
        path, json={"helpful": False, "reason": "취소가 섞였어요"}, headers=as_user("alice")
    )
    assert said.status_code == 200
    kept = app.state.questions.get(project_id, "q1")
    assert (kept.feedback, kept.feedback_reason) == ("down", "취소가 섞였어요")
    # Another member's word on it is none: the question is not theirs to read or mark.
    other = client.post(path, json={"helpful": True}, headers=as_user("vera"))
    assert other.status_code == 404
    assert app.state.questions.get(project_id, "q1").feedback == "down"
    client.post(path, json={"helpful": True}, headers=as_user("alice"))
    assert app.state.questions.get(project_id, "q1").feedback is None


def test_recent_knowledge_takes_a_bounded_span_of_days(app, client, as_user):
    project_id = _project(client, as_user)
    root = f"/projects/{project_id}/knowledge/recent"
    assert client.get(root, params={"days": 10**9}, headers=as_user("alice")).status_code == 422
    assert client.get(root, params={"days": 30}, headers=as_user("alice")).status_code == 200
