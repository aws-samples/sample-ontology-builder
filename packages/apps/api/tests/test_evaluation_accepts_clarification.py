"""A case may accept an ask-back about an open choice it names as a correct outcome."""

import pytest

from application.knowledge.evaluation_runner import execute
from application.questions.question_runner import QuestionRunner
from core.query.answer import Answer
from core.query.spec import Clarification

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["shop_dw"],
    "output_location": "s3://results/athena/",
}
# Each question's response: an ask-back about its words, or the answer.
ASKED = {"지역별 매출은?": "어느 지역으로 볼까요?", "상품별 매출은?": "어느 상품군으로 볼까요?"}


def case(question: str, **more: object) -> dict[str, object]:
    return {
        "title": question,
        "question": question,
        "checks": [{"kind": "number", "minimum": 2, "maximum": 2}],
        **more,
    }


def judge(check, question, answer):
    """A grader that reads only the criterion's named choices and the ask-back."""
    named = check.value.split(": ", 1)[1].split(". ", 1)[0].split(", ")
    asked = answer.clarification.question if answer.clarification else ""
    hit = next((n for n in named if n in asked), "")
    return (1.0, f"{hit}을 묻습니다.") if hit else (0.0, "다른 것을 묻습니다.")


@pytest.fixture
def project(client, as_user, app, monkeypatch):
    id = client.post("/projects", json={"name": "asks"}, headers=as_user("alice")).json()["id"]
    client.post(
        f"/projects/{id}/sources", json={"name": "DW", "config": CONFIG}, headers=as_user("alice")
    )

    def ask(self, project_id, text, snapshot, **kwargs):
        if text in ASKED:
            return Answer(
                question=text,
                status="needs_clarification",
                knowledge_version=snapshot.version,
                message=ASKED[text],
                clarification=Clarification(kind="choice", term="매출", question=ASKED[text]),
            )
        return Answer(
            question=text,
            status="answered",
            knowledge_version=snapshot.version,
            columns=["revenue"],
            rows=[["2"]],
        )

    monkeypatch.setattr(QuestionRunner, "ask", ask)
    app.state.evaluation_start = lambda *_: None
    return id


def run(client, as_user, app, project, cases):
    base = f"/projects/{project}/evaluations"
    ids = []
    for body in cases:
        response = client.post(f"{base}/cases", json=body, headers=as_user("alice"))
        assert response.status_code == 201, response.text
        ids.append(response.json()["id"])
    started = client.post(f"{base}/runs", json={"case_ids": ids}, headers=as_user("alice")).json()
    execute(app.state.evaluations, app.state.question_runner, project, started["id"], judge)
    found = app.state.evaluations.get_run(project, started["id"])
    return {r.case_id: r.before for r in found.results}, ids


def test_an_ask_back_about_a_named_choice_passes_and_says_so(client, as_user, app, project):
    found, ids = run(
        client,
        as_user,
        app,
        project,
        [case("지역별 매출은?", accepts_clarification=["지역", "기간"])],
    )
    graded = found[ids[0]]
    assert graded.verdict == "passed" and graded.passed_by == "clarification"
    assert graded.clarification is not None and graded.clarification.reason == "지역을 묻습니다."
    assert graded.model_dump(mode="json")["passed_by"] == "clarification"


def test_an_ask_back_about_something_else_fails(client, as_user, app, project):
    found, ids = run(
        client, as_user, app, project, [case("상품별 매출은?", accepts_clarification=["지역"])]
    )
    graded = found[ids[0]]
    assert graded.verdict == "failed" and graded.passed_by == ""
    assert graded.clarification is not None and graded.clarification.verdict == "failed"


def test_a_correct_answer_still_passes_by_its_checks(client, as_user, app, project):
    found, ids = run(
        client, as_user, app, project, [case("전체 매출은?", accepts_clarification=["지역"])]
    )
    graded = found[ids[0]]
    assert graded.verdict == "passed" and graded.passed_by == "answer"
    assert graded.clarification is None


def test_without_the_field_an_ask_back_is_graded_as_before(client, as_user, app, project):
    found, ids = run(client, as_user, app, project, [case("지역별 매출은?")])
    graded = found[ids[0]]
    assert graded.verdict == "failed" and graded.clarification is None
    assert "passed_by" not in graded.model_dump(mode="json")
    stored = client.get(
        f"/projects/{project}/evaluations/cases/{ids[0]}", headers=as_user("alice")
    ).json()
    assert "accepts_clarification" not in stored


def test_the_field_is_kept_through_update(client, as_user, app, project):
    base = f"/projects/{project}/evaluations/cases"
    made = client.post(
        base,
        json=case("지역별 매출은?", accepts_clarification=[" 지역 "]),
        headers=as_user("alice"),
    ).json()
    assert made["accepts_clarification"] == ["지역"]
    changed = client.put(
        f"{base}/{made['id']}",
        json=case("지역별 매출은?", accepts_clarification=["지역", "서비스"], revision=1),
        headers=as_user("alice"),
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["accepts_clarification"] == ["지역", "서비스"]
    blank = client.post(base, json=case("q", accepts_clarification=[""]), headers=as_user("alice"))
    assert blank.status_code == 422
