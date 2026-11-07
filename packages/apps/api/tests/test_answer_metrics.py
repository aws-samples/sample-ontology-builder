"""How each question's run ended is a metric of our own (answer_metrics, CloudWatch
embedded metric format): one line a run, in all and by the model it was answered with,
for the alarms on the share that failed and on how long an answer takes."""

import json

import pytest

from application.questions import answer_metrics
from application.settings import Settings

SONNET = "global.anthropic.claude-sonnet-5-5"
CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}
ROWS = "game_dw.sales_txn.sales_txn_rows"


@pytest.mark.parametrize(
    ("status", "crashed", "failed"),
    [("answered", False, 0), ("failed", False, 1), ("failed", True, 1), ("cancelled", False, 0)],
)
def test_a_run_s_end_is_one_line_in_all_and_by_model(capsys, status, crashed, failed):
    answer_metrics.finished(status, crashed=crashed, ms=4_200, model_id=SONNET)

    [line] = capsys.readouterr().out.splitlines()
    said = json.loads(line)
    [directive] = said["_aws"]["CloudWatchMetrics"]
    assert directive["Namespace"] == "Knoria"
    assert directive["Dimensions"] == [[], ["Model"]]
    units = {m["Name"]: m["Unit"] for m in directive["Metrics"]}
    assert units == {
        "Questions": "Count",
        "Failed": "Count",
        "Crashed": "Count",
        "RelationshipAsked": "Count",
        "AnswerMs": "Milliseconds",
    }
    assert (said["Questions"], said["Failed"], said["Crashed"]) == (1, failed, int(crashed))
    assert (said["AnswerMs"], said["Model"]) == (4_200, SONNET)
    assert said["RelationshipAsked"] == 0
    # Nothing of a project, a person or the customer's data names a metric.
    assert set(said) == {"_aws", "Model", *units}


def _ended(monkeypatch) -> list[tuple[str, bool, str]]:
    ended: list[tuple[str, bool, str]] = []
    monkeypatch.setattr(
        answer_metrics,
        "finished",
        lambda status, *, crashed, ms, model_id, relationship_asked=False: ended.append(
            (status, crashed, model_id)
        ),
    )
    return ended


def _ask(client, as_user, text: str, spec=None, model=None) -> None:
    """`spec(project)`: what the model answers, set once the source is analysed (its ids
    are the knowledge's, issued by that analysis)."""
    alice = as_user("alice")
    project_id = client.post("/projects", json={"name": "p"}, headers=alice).json()["id"]
    source = {"name": "DW", "config": CONFIG}
    client.post(f"/projects/{project_id}/sources", json=source, headers=alice)
    if spec is not None:
        model.spec = spec(project_id)
    client.post(f"/projects/{project_id}/questions", json={"question": text}, headers=alice)


def test_an_answered_question_says_its_end_once(
    client, as_user, model, source_queries, monkeypatch, scoped
):
    ended = _ended(monkeypatch)
    spec = {"answerable": True, "measures": [{"metric": ROWS, "label": "결제 건수"}]}

    _ask(client, as_user, "결제 건수", spec=lambda project: scoped(project, spec), model=model)

    assert ended == [("answered", False, Settings.model_fields["llm_model_id"].default)]


def test_a_question_whose_run_raised_is_said_crashed_and_failed(
    client, as_user, model, source_queries, monkeypatch
):
    from application.questions.question_runner import QuestionRunner

    ended = _ended(monkeypatch)

    def raises(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(QuestionRunner, "_answer", raises)

    _ask(client, as_user, "q")

    [(status, crashed, model_id)] = ended
    assert (status, crashed) == ("failed", True) and model_id


def test_a_run_that_asks_which_relationship_and_a_reply_that_picks_one_are_counted(capsys):
    answer_metrics.finished(
        "answered", crashed=False, ms=10, model_id=SONNET, relationship_asked=True
    )
    answer_metrics.relationship_chosen()

    asked, chosen = (json.loads(line) for line in capsys.readouterr().out.splitlines())
    assert asked["RelationshipAsked"] == 1
    [directive] = chosen["_aws"]["CloudWatchMetrics"]
    assert directive["Namespace"] == "Knoria" and directive["Dimensions"] == [[]]
    assert [m["Name"] for m in directive["Metrics"]] == ["RelationshipChosen"]
    assert set(chosen) == {"_aws", "RelationshipChosen"}


def test_ontop_projection_refusal_is_one_fixed_counter_without_customer_dimensions(capsys):
    answer_metrics.ontop_projection_unread()

    [line] = capsys.readouterr().out.splitlines()
    said = json.loads(line)
    [directive] = said["_aws"]["CloudWatchMetrics"]
    assert directive["Dimensions"] == [[]]
    assert directive["Metrics"] == [{"Name": "OntopProjectionUnread", "Unit": "Count"}]
    assert said["OntopProjectionUnread"] == 1
    assert set(said) == {"_aws", "OntopProjectionUnread"}
