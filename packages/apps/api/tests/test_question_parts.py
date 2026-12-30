"""A question asking independent computations is answered as its parts: the question
split (status split, its parts' ids), each part a question of its own in the same
conversation, asked at its question's time by its person, read within that person's
scope exactly as if asked alone (erased with the project like any question:
test_project_deletion.py)."""

import json
import threading
from datetime import timedelta
from typing import ClassVar

import pytest
from pydantic import ValidationError

from application.analysis import deadlines
from application.analysis.deadlines import PARTS_AT_ONCE
from application.projects.access import Role
from application.questions import question_runner
from application.settings import Settings
from core.query.answer import MOST_PARTS

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}
SALES = "game_dw.sales_txn.sales_txn_rows"
COMPOUND = "7월 결제 건수와 가입 유저 수"


def asked_question(request) -> str:
    """The question a request asks (its payload's), not the person's words sent beside it
    (person_said) nor a retry's text after it."""
    asked = [m for m in request["messages"] if '"question"' in m["content"][0]["text"]]
    return json.loads(asked[-1]["content"][0]["text"])["question"]


class Routed:
    """The model: a spec for each question it is asked, by its words, in the names of the
    knowledge it was set to (`rename`, set by `project`: its ids are the analysis's)."""

    rename = staticmethod(lambda value: value)

    def __init__(self):
        self.calls = []

    def converse(self, **request):
        # The question is the conversation's last asking; a retry follows it.
        text = asked_question(request)
        self.calls.append(text)
        if COMPOUND in text:
            spec = {"answerable": False, "reason": "두 계산", "parts": ["결제 건수", "유저 수"]}
        elif "유저 수" in text:
            users = {"table": "game_dw.user_mst", "column": "guid", "aggregation": "count_distinct"}
            spec = {"answerable": True, "measures": [{**users, "label": "유저 수"}]}
        else:
            spec = {"answerable": True, "measures": [{"metric": SALES, "label": "결제 건수"}]}
        return {
            "output": {"message": {"content": [{"toolUse": {"input": Routed.rename(spec)}}]}},
            "usage": {"inputTokens": 1, "outputTokens": 1},
        }


def project(client, as_user, scoped=None):
    alice = as_user("alice")
    found = client.post("/projects", json={"name": "p"}, headers=alice).json()["id"]
    client.post(f"/projects/{found}/sources", json={"name": "DW", "config": CONFIG}, headers=alice)
    Routed.rename = staticmethod(
        (lambda value: scoped(found, value)) if scoped else (lambda value: value)
    )
    return found


def ask(client, project_id, text, who, conversation=None):
    body = {"question": text, **({"conversation_id": conversation} if conversation else {})}
    return client.post(f"/projects/{project_id}/questions", json=body, headers=who).json()


def submit_scopes(client, project_id, offered, who):
    """A question of up to MOST_PARTS independent queries is run as all of them, nothing
    asked; more are offered first, and no child exists until the person
    submits the saved complete list."""
    if offered["status"] != "needs_clarification":
        # Run at once (split), or failed keeping it: nothing was offered.
        assert not (offered.get("answer") or {}).get("scope_selection")
        return offered
    assert offered["status"] == "needs_clarification"
    assert offered["parts"] == []
    selection = offered["answer"]["scope_selection"]
    before = client.get(
        f"/projects/{project_id}/conversations/{offered['conversation_id']}/questions",
        headers=who,
    ).json()["questions"]
    assert not any(question["parent_id"] == offered["id"] for question in before)
    submitted = client.post(
        f"/projects/{project_id}/questions/{offered['id']}/reply",
        headers=who,
        json={
            "scope_selection_id": selection["id"],
            "selected_parts": [part["index"] for part in selection["parts"]],
        },
    )
    assert submitted.status_code == 202, submitted.text
    return submitted.json()


def test_a_compound_question_is_split_and_each_part_answered_in_its_conversation(
    app, client, as_user, scoped
):
    app.state.question_runner.model_client = Routed
    app.state.question_runner.split_questions = True
    project_id = project(client, as_user, scoped)
    alice = as_user("alice")
    parent = ask(client, project_id, COMPOUND, alice)
    parent = submit_scopes(client, project_id, parent, alice)
    got = client.get(f"/projects/{project_id}/questions/{parent['id']}", headers=alice).json()
    assert got["status"] == "split" and len(got["parts"]) == 2
    listed = client.get(
        f"/projects/{project_id}/conversations/{parent['conversation_id']}/questions",
        headers=alice,
    ).json()["questions"]
    parts = [q for q in listed if q["parent_id"] == parent["id"]]
    assert [q["id"] for q in parts] == got["parts"]
    assert [q["question"] for q in parts] == ["결제 건수", "유저 수"]
    assert {q["status"] for q in parts} == {"answered"}
    # Asked at the question's time, by its person.
    assert {(q["asked_at"], q["asked_by"]) for q in parts} == {(got["asked_at"], "alice")}


def test_each_part_is_read_within_the_askers_scope_as_if_asked_alone(app, client, as_user, scoped):
    app.state.question_runner.model_client = Routed
    app.state.question_runner.split_questions = True
    project_id = project(client, as_user, scoped)
    alice, vera = as_user("alice"), as_user("vera")
    app.state.projects.add_member(project_id, "vera", Role.VIEWER)
    shown = scoped(project_id, SALES.rsplit(".", 1)[0])
    put = client.put(
        f"/projects/{project_id}/members/vera/scope", json={"tables": [shown]}, headers=alice
    )
    assert put.status_code == 200, put.text
    parent = ask(client, project_id, COMPOUND, vera)
    parent = submit_scopes(client, project_id, parent, vera)
    listed = client.get(
        f"/projects/{project_id}/conversations/{parent['conversation_id']}/questions",
        headers=vera,
    ).json()["questions"]
    by_part = {q["question"]: q["status"] for q in listed if q["parent_id"] == parent["id"]}
    alone = {
        text: client.get(
            f"/projects/{project_id}/questions/{ask(client, project_id, text, vera)['id']}",
            headers=vera,
        ).json()["status"]
        for text in by_part
    }
    assert by_part == alone
    assert by_part["결제 건수"] == "answered" and by_part["유저 수"] != "answered"


def test_an_evaluation_scores_a_compound_case_by_its_parts_and_counts_it_split(
    app, client, as_user, source_queries, scoped
):
    """The case's question is split, each part answered as the question it is and each
    gold read against the parts' answers: matched when every gold is one part's answer.
    A case whose golds outnumber the parts does not match; the report counts both as
    split, neither a fall-through nor a refusal."""
    from application.questions.evaluation import EvalCase, EvalPart, evaluate
    from core.analysis.athena import QueryResult

    app.state.question_runner.model_client = Routed
    app.state.question_runner.split_questions = True
    project_id = project(client, as_user, scoped)
    source_queries.result = QueryResult(["n"], [["7"]], 0, types=("bigint",))
    gold = EvalPart(gold_sql="SELECT count(*) FROM game_dw.sales_txn")
    cases = [
        EvalCase(id="two", question=COMPOUND, parts=[gold, gold]),
        EvalCase(id="three", question=COMPOUND, parts=[gold, gold, gold]),
    ]
    report = evaluate(app.state.question_starter._runner, project_id, cases, workers=1)
    found = {
        c.id: (c.status, c.match_v2, c.parts_matched, len(c.parts_asked)) for c in report.cases
    }
    assert found == {"two": ("split", True, 2, 2), "three": ("split", False, 2, 2)}
    assert report.split == 2 and report.scored == 2
    assert all(not c.fallthrough for c in report.cases)
    # Each part kept as it was answered: what a part that missed is read from.
    two = next(c for c in report.cases if c.id == "two")
    assert [(p.question, p.status, p.answer_rows) for p in two.parts] == [
        ("결제 건수", "answered", 1),
        ("유저 수", "answered", 1),
    ]
    assert all(p.sql and p.answer_digest for p in two.parts)
    assert sorted(p.matched_part for p in two.parts) == [0, 1]
    assert report.false_splits == 0


def test_a_question_split_whose_gold_is_one_question_is_wrong_and_counted_a_false_split(
    app, client, as_user, source_queries, scoped
):
    """A case with one gold whose question the answer splits: not matched, and counted
    apart as a false split (the split path's error on a real question), its parts kept."""
    from application.questions.evaluation import EvalCase, evaluate
    from core.analysis.athena import QueryResult

    app.state.question_runner.model_client = Routed
    app.state.question_runner.split_questions = True
    project_id = project(client, as_user, scoped)
    source_queries.result = QueryResult(["n"], [["7"]], 0, types=("bigint",))
    case = EvalCase(id="one", question=COMPOUND, gold_sql="SELECT count(*) FROM game_dw.sales_txn")
    report = evaluate(app.state.question_starter._runner, project_id, [case], workers=1)
    [got] = report.cases
    assert (got.status, got.match, got.match_v2, got.false_split) == (
        "split",
        False,
        False,
        True,
    )
    assert got.parts_asked == ["결제 건수", "유저 수"]
    assert report.false_splits == 1 and report.split == 1 and report.scored == 1


def test_a_part_that_names_nothing_the_knowledge_decides_is_asked_back_on_its_own(
    app, client, as_user, scoped
):
    """A part whose subject is ambiguous (which game) is asked back as any question
    is, through its own clarification; the other part is answered."""
    ambiguous = "그 게임의 유저 수"

    class Asking(Routed):
        def converse(self, **request):
            text = asked_question(request)
            if COMPOUND in text:
                parts = ["결제 건수", ambiguous]
                spec = {"answerable": False, "reason": "두 계산", "parts": parts}
            elif ambiguous in text:
                asked = {"kind": "choice", "term": "그 게임", "question": "어느 게임인가요?"}
                spec = {"answerable": False, "clarify": asked}
            else:
                return super().converse(**request)
            return {
                "output": {"message": {"content": [{"toolUse": {"input": spec}}]}},
                "usage": {"inputTokens": 1, "outputTokens": 1},
            }

    app.state.question_runner.model_client = Asking
    app.state.question_runner.split_questions = True
    project_id = project(client, as_user, scoped)
    alice = as_user("alice")
    parent = ask(client, project_id, COMPOUND, alice)
    parent = submit_scopes(client, project_id, parent, alice)
    listed = client.get(
        f"/projects/{project_id}/conversations/{parent['conversation_id']}/questions",
        headers=alice,
    ).json()["questions"]
    by_part = {q["question"]: q["status"] for q in listed if q["parent_id"] == parent["id"]}
    assert by_part == {"결제 건수": "answered", ambiguous: "needs_clarification"}


def test_with_splitting_off_a_compound_question_is_not_answered_and_its_parts_named(
    app, client, as_user, scoped
):
    """Off (the default until the release before reads a split question): nothing is
    split, no part is asked, and the answer names the parts to ask one by one."""
    app.state.question_runner.model_client = Routed
    project_id = project(client, as_user, scoped)
    alice = as_user("alice")
    parent = ask(client, project_id, COMPOUND, alice)
    got = client.get(f"/projects/{project_id}/questions/{parent['id']}", headers=alice).json()
    assert (got["status"], got["parts"]) == ("not_answerable", [])
    assert "유저 수" in got["answer"]["message"]


THREE = "7월 결제 건수, 유저 수, 그리고 환불 건수"


class Three(Routed):
    def converse(self, **request):
        text = asked_question(request)
        if THREE in text:
            parts = ["결제 건수", "유저 수", "환불 건수"]
            spec = {"answerable": False, "reason": "세 계산", "parts": parts}
            return {
                "output": {"message": {"content": [{"toolUse": {"input": spec}}]}},
                "usage": {"inputTokens": 1, "outputTokens": 1},
            }
        return super().converse(**request)


def _split_runner(app, start):
    runner = app.state.question_runner
    runner.model_client = Three
    runner.split_questions = True
    runner.start_part = start
    return runner


@pytest.fixture
def three_parts(app, client, as_user, scoped):
    """THREE asked and split, its parts handed on by `start` and not yet run: the runner,
    the questions handed on so far, and how to run one (by its place among the parts)."""

    def asked(at_once=2):
        started: list[str] = []
        runner = _split_runner(app, lambda part: started.append(part.question))
        runner.parts_at_once = at_once
        project_id = project(client, as_user, scoped)
        parent = ask(client, project_id, THREE, as_user("alice"))
        parent = submit_scopes(client, project_id, parent, as_user("alice"))
        return (
            runner,
            started,
            lambda place: runner.run(
                {"project_id": project_id, "question_id": parent["parts"][place]}
            ),
        )

    return asked


@pytest.mark.parametrize("first_to_end", [0, 1])
def test_a_waiting_part_starts_when_any_part_before_it_ends(three_parts, first_to_end):
    """Each part is its own worker run (start_part), and one question asks the model no
    more at a time than two questions would. The third part waited for the first to end,
    and stood still while the second had long ended."""
    _, started, run = three_parts()
    assert started == ["결제 건수", "유저 수"]
    run(first_to_end)
    assert started == ["결제 건수", "유저 수", "환불 건수"]
    run(1 - first_to_end)
    run(2)
    assert started == ["결제 건수", "유저 수", "환불 건수"]


def test_as_many_parts_start_at_once_as_the_deployment_says(three_parts):
    _, started, run = three_parts(at_once=4)
    assert started == ["결제 건수", "유저 수", "환불 건수"]
    run(0)
    assert len(started) == 3


def test_two_parts_at_once_unless_the_deployment_says_more(monkeypatch):
    monkeypatch.delenv("KNORIA_PARTS_AT_ONCE", raising=False)
    assert Settings(auth_mode="dev").parts_at_once == PARTS_AT_ONCE == 2
    monkeypatch.setenv("KNORIA_PARTS_AT_ONCE", "4")
    assert Settings(auth_mode="dev").parts_at_once == 4
    # Fewer would outlast the time a waiting part is given (deadlines.PART_WAITING_DEADLINE).
    monkeypatch.setenv("KNORIA_PARTS_AT_ONCE", "1")
    with pytest.raises(ValidationError):
        Settings(auth_mode="dev")


class Here:
    """THREE asked where a split question's first parts are answered in its own run: the
    parts handed on to runs of their own, and those answered here, each with whether its
    question was kept when it began and how many were being answered with it."""

    def __init__(self, app, client, who, project_id, *, fails=()):
        self.started: list[str] = []
        self.answered: dict[str, str] = {}
        self.runner = _split_runner(app, lambda part: self.started.append(part.question))
        self.runner.parts_here = True
        self.project_id, self.client, self.who = project_id, client, who
        run, both = self.runner.run, threading.Barrier(2, timeout=3)

        def answering(event):
            part = self.runner.questions.get(event["project_id"], event["question_id"])
            if not part.parent_id:
                return run(event)
            both.wait()  # the two first parts at once, or this times out
            parent = self.runner.questions.get(project_id, part.parent_id)
            self.answered[part.question] = parent.status
            if part.question in fails:
                raise RuntimeError("the store is away")
            return run(event)

        self.runner.run = answering

    def ask(self):
        parent = ask(self.client, self.project_id, THREE, self.who)
        parent = submit_scopes(self.client, self.project_id, parent, self.who)
        parts = [self.runner.questions.get(self.project_id, id) for id in parent["parts"]]
        return parent, [part.status for part in parts]


@pytest.fixture
def parts_here(app, client, as_user, scoped):
    project_id = project(client, as_user, scoped)
    return lambda **how: Here(app, client, as_user("alice"), project_id, **how)


def test_the_first_parts_are_answered_in_their_question_s_run_where_it_says_so(parts_here):
    """A run of its own first waited for a process to start (4 to 7 s where none was idle),
    while a part needs little of one. The question is kept split before any of them begins:
    its asker reads it, and them, as before. The part after them is a run of its own."""
    here = parts_here()
    parent, parts = here.ask()
    assert parent["status"] == "split"
    assert here.answered == {"결제 건수": "split", "유저 수": "split"}
    assert parts == ["answered", "answered", "running"]
    # Handed on once, by whichever of the two ended first.
    assert here.started == ["환불 건수"]


def test_a_part_that_fails_in_its_question_s_run_takes_nothing_from_the_others(parts_here):
    here = parts_here(fails=("결제 건수",))
    parent, parts = here.ask()
    assert parent["status"] == "split"
    assert parts == ["failed", "answered", "running"]
    assert here.started == ["환불 건수"]


def test_a_question_split_late_in_its_run_hands_every_part_on(parts_here, monkeypatch):
    """A part answered in its question's run has what is left of that run's time."""
    monkeypatch.setattr(question_runner, "PARTS_HERE_WITHIN", timedelta(0))
    here = parts_here()
    _, parts = here.ask()
    assert here.answered == {}
    assert (here.started, parts) == (["결제 건수", "유저 수"], ["running", "running", "running"])


def test_a_part_answered_in_its_question_s_run_has_time_for_its_last_path():
    """The worker is stopped at its timeout, its parts with it: a later path begun as late
    as one may, every try of its model call, still ends in the run."""
    from adapters.models.bedrock import QUESTION_CONFIG

    call = QUESTION_CONFIG.read_timeout * QUESTION_CONFIG.retries["total_max_attempts"]
    late = question_runner.PARTS_HERE_WITHIN.total_seconds() + question_runner.LATER_PATHS_BY
    assert late + call <= deadlines.WORKER_TIMEOUT_SECONDS


def test_a_question_s_own_time_does_not_count_the_parts_answered_in_its_run(parts_here):
    """Its trace is kept when it ends, before its parts do, and each part keeps its own."""
    here = parts_here()
    kept: list[tuple[str, int]] = []
    artifacts = here.runner.artifacts
    put = artifacts.put_json

    def putting(key, text):
        if "/traces/" in key:
            trace = json.loads(text)
            whole = [s for s in trace["spans"] if s["kind"] == "question"]
            kept.append((trace["parent_question_id"] or "", len(whole)))
        return put(key, text)

    artifacts.put_json = putting
    try:
        parent, _ = here.ask()
    finally:
        del artifacts.put_json
    assert sorted(kept) == [("", 1), (parent["id"], 1), (parent["id"], 1)]


def test_parts_are_runs_of_their_own_unless_the_deployment_says_otherwise(monkeypatch):
    monkeypatch.delenv("KNORIA_PARTS_HERE", raising=False)
    assert Settings(auth_mode="dev").parts_here is False
    monkeypatch.setenv("KNORIA_PARTS_HERE", "1")
    assert Settings(auth_mode="dev").parts_here is True


def test_a_part_that_never_ends_holds_no_more_than_its_own_place(three_parts):
    """A run that dies in the middle of a part leaves it running: the parts that wait go on
    in the places left."""
    _, started, run = three_parts()
    run(1)  # the first is never heard of again
    assert started == ["결제 건수", "유저 수", "환불 건수"]


def test_a_part_does_not_wait_for_what_the_run_before_it_still_spends(three_parts, monkeypatch):
    """An answer kept while a later path of its own still runs is billed when that ends,
    up to minutes after: the part that waits for its place begins when the answer is kept."""
    runner, started, run = three_parts()
    seen: list[list[str]] = []
    billed = runner._billed_late

    def late(*args, **kwargs):
        seen.append(list(started))
        return billed(*args, **kwargs)

    monkeypatch.setattr(runner, "_billed_late", late)
    run(0)
    assert seen == [["결제 건수", "유저 수", "환불 건수"]]


def test_a_waiting_part_is_started_once_however_often_it_is_handed_on(app, client, as_user, scoped):
    """A part is claimed with the time it is handed on (its deadline counts from it): a
    second hand, as a part's run delivered again, finds it claimed and starts nothing."""
    started: list[str] = []
    runner = _split_runner(app, lambda part: started.append(part.question))
    project_id = project(client, as_user, scoped)
    parent = ask(client, project_id, THREE, as_user("alice"))
    parent = submit_scopes(client, project_id, parent, as_user("alice"))
    first, _, third = parent["parts"]
    assert started == ["결제 건수", "유저 수"]
    part = runner.questions.get(project_id, first)
    assert part.started_at is not None  # claimed when handed on
    runner.run({"project_id": project_id, "question_id": first})
    runner.run({"project_id": project_id, "question_id": first})  # delivered again
    assert started == ["결제 건수", "유저 수", "환불 건수"]
    assert runner.questions.get(project_id, third).started_at is not None


def test_a_part_that_cannot_be_started_fails_and_the_line_goes_on(app, client, as_user, scoped):
    started: list[str] = []

    def start(part):
        if part.question == "결제 건수":
            raise RuntimeError("throttled")
        started.append(part.question)

    runner = _split_runner(app, start)
    project_id = project(client, as_user, scoped)
    parent = ask(client, project_id, THREE, as_user("alice"))
    parent = submit_scopes(client, project_id, parent, as_user("alice"))
    first = runner.questions.get(project_id, parent["parts"][0])
    assert (first.status, first.error) == ("failed", "job.start_failed")
    assert started == ["유저 수", "환불 건수"]  # in their order, in the place it left


def test_a_split_that_cannot_be_kept_fails_its_parts_and_starts_none(
    app, client, as_user, monkeypatch, scoped
):
    started: list[str] = []
    runner = _split_runner(app, lambda part: started.append(part.question))
    kept = runner._finish

    def full(question, finished):
        if finished["status"] == "split":
            raise RuntimeError("item too large")
        kept(question, finished)

    monkeypatch.setattr(runner, "_finish", full)
    project_id = project(client, as_user, scoped)
    parent = ask(client, project_id, THREE, as_user("alice"))
    parent = submit_scopes(client, project_id, parent, as_user("alice"))
    assert parent["status"] == "failed" and started == []
    parts = [q for q in runner.questions.list(project_id, 50) if q.parent_id == parent["id"]]
    assert len(parts) == 3
    assert {(q.status, q.error.startswith("답을 저장하지 못했습니다")) for q in parts} == {
        ("failed", True)
    }


def test_an_operator_s_evaluation_splits_compound_questions_for_its_run_alone(
    app, client, as_user, source_queries, settings, monkeypatch, scoped
):
    """`split` on an evaluate event is the operator's for that run (a flag change measured
    before it is made): the compound case is split while the deployment's setting is off,
    the report says so, and the runner users' questions are answered by is as it was."""
    from core.analysis.athena import QueryResult
    from knoria_worker import analysis_worker, operator_worker

    monkeypatch.setattr(analysis_worker, "_questions", lambda: app.state.question_runner)
    monkeypatch.setattr(analysis_worker, "get_settings", lambda: settings)
    app.state.question_runner.model_client = Routed
    app.state.question_runner.split_questions = False
    project_id = project(client, as_user, scoped)
    source_queries.result = QueryResult(["n"], [["7"]], 0, types=("bigint",))
    gold = {"gold_sql": "SELECT count(*) FROM game_dw.sales_txn"}
    case = {"id": "two", "question": COMPOUND, "parts": [gold, gold]}
    event = {"action": "evaluate", "project_id": project_id, "cases": [case]}

    split = operator_worker.handler({**event, "split": True}, None)
    assert split["split_questions"] is True
    # The summary totals what is right apart from answers, as the report counts it.
    assert (split["clarify_matched"], split["clarify_unverified"]) == (0, 0)
    assert (split["cases"][0]["status"], split["cases"][0]["match_v2"]) == ("split", True)
    assert app.state.question_runner.split_questions is False
    # Without it, the deployment's setting: not split.
    kept = operator_worker.handler(event, None)
    assert kept["split_questions"] is False and kept["cases"][0]["status"] != "split"


class Dividing(Three):
    """TOGETHER is split with two of its queries left in one part (BOTH), which is then two."""

    TOGETHER = "결제 건수, 가입 유저 수와 환불 건수를 각각"
    BOTH = "결제 건수와 유저 수"
    of: ClassVar = {TOGETHER: [BOTH, "환불 건수"], BOTH: ["결제 건수", "유저 수"]}

    def converse(self, **request):
        parts = self.of.get(asked_question(request))
        if parts is None:
            return super().converse(**request)
        spec = {"answerable": False, "reason": "여러 계산", "parts": parts}
        return {
            "output": {"message": {"content": [{"toolUse": {"input": spec}}]}},
            "usage": {"inputTokens": 1, "outputTokens": 1},
        }


def listed(runner, project_id, parent_id):
    """A split question's parts as it lists them now, its own words of each beside."""
    parent = runner.questions.get(project_id, parent_id)
    parts = [runner.questions.get(project_id, id) for id in parent.parts]
    assert parent.status == "split" and parent.answer.parts == [p.question for p in parts]
    assert str(len(parts)) in parent.answer.message
    return parts


def test_a_part_that_is_two_queries_is_run_as_both_where_it_stood(app, client, as_user, scoped):
    """The person asked for three; that the first division left two of them together is no
    choice of theirs. Until 2026-12-31 they were asked which of the two to run."""
    runner = _split_runner(app, None)
    runner.model_client = Dividing
    project_id = project(client, as_user, scoped)
    asked = ask(client, project_id, Dividing.TOGETHER, as_user("alice"))
    parts = listed(runner, project_id, asked["id"])
    assert [p.question for p in parts] == ["결제 건수", "유저 수", "환불 건수"]
    assert {p.status for p in parts} == {"answered"} and {p.parent_id for p in parts} == {
        asked["id"]
    }
    # The part that was divided says so of itself, and nothing is asked of the person.
    everything = client.get(
        f"/projects/{project_id}/conversations/{asked['conversation_id']}/questions",
        headers=as_user("alice"),
    ).json()["questions"]
    [divided] = [q for q in everything if q["question"] == Dividing.BOTH]
    assert divided["status"] == "split" and divided["parts"] == [p.id for p in parts[:2]]
    assert not any(q["status"] == "needs_clarification" for q in everything)


def test_the_queries_of_a_divided_part_start_as_others_leave_room(app, client, as_user, scoped):
    started: list[str] = []
    runner = _split_runner(app, lambda part: started.append(part.question))
    runner.model_client = Dividing
    project_id = project(client, as_user, scoped)
    asked = ask(client, project_id, Dividing.TOGETHER, as_user("alice"))

    def run(text):
        [part] = [p for p in listed(runner, project_id, asked["id"]) if p.question == text]
        runner.run({"project_id": project_id, "question_id": part.id})

    assert started == [Dividing.BOTH, "환불 건수"]
    run(Dividing.BOTH)  # two at once: beside the one that runs, one of its queries
    assert started[2:] == ["결제 건수"]
    run("환불 건수")
    assert started[2:] == ["결제 건수", "유저 수"]
    for text in ("결제 건수", "유저 수"):
        run(text)
    assert len(started) == 4
    assert {p.status for p in listed(runner, project_id, asked["id"])} == {"answered"}


def _seven(model, *last):
    """`model` splitting TOGETHER into seven, the first of them into `last`."""
    seven = [Dividing.BOTH, *(f"환불 건수 {n}" for n in range(6))]
    return type("Many", (model,), {"of": {Dividing.TOGETHER: seven, Dividing.BOTH: [*last]}})


def test_a_part_asks_which_of_its_queries_to_run_past_the_most_a_question_runs(
    app, client, as_user, scoped
):
    runner = _split_runner(app, None)
    alice = as_user("alice")
    project_id = project(client, as_user, scoped)
    runner.model_client = _seven(Dividing, "결제 건수", "유저 수")
    asked = ask(client, project_id, Dividing.TOGETHER, alice)
    assert len(listed(runner, project_id, asked["id"])) == MOST_PARTS == 8
    runner.model_client = _seven(Dividing, "결제 건수", "유저 수", "환불 건수")
    asked = ask(client, project_id, Dividing.TOGETHER, alice)
    first, *rest = listed(runner, project_id, asked["id"])
    assert (first.status, len(rest)) == ("needs_clarification", 6)
    offered = [p.question for p in first.answer.scope_selection.parts]
    assert offered == ["결제 건수", "유저 수", "환불 건수"] and first.parts == []
    assert {p.status for p in rest} == {"answered"}


@pytest.mark.parametrize("stopped", ["before", "after"])
def test_a_part_stopped_as_it_is_divided_starts_none_of_its_queries(
    app, client, as_user, scoped, monkeypatch, stopped
):
    """Stopped before its queries are put in its place, or just after: none of them runs."""
    started: list[str] = []
    runner = _split_runner(app, lambda part: started.append(part.question))
    runner.model_client = Dividing
    project_id = project(client, as_user, scoped)
    asked = ask(client, project_id, Dividing.TOGETHER, as_user("alice"))
    both = listed(runner, project_id, asked["id"])[0]
    place = runner._in_its_place

    def stopping(question, said):
        stop = lambda: question_runner.update(  # noqa: E731
            runner.questions,
            project_id,
            both.id,
            lambda q: q.model_copy(update={"cancel_requested": True}),
        )
        if stopped == "before":
            stop()
        found = place(question, said)
        if stopped == "after":
            stop()
        return found

    monkeypatch.setattr(runner, "_in_its_place", stopping)
    runner.run({"project_id": project_id, "question_id": both.id})
    assert runner.questions.get(project_id, both.id).status == "cancelled"
    assert started == [Dividing.BOTH, "환불 건수"]
    left = [p for p in listed(runner, project_id, asked["id"]) if p.question != "환불 건수"]
    assert {p.status for p in left} == {"failed"} and {p.error for p in left} == {
        question_runner.CANCELLED
    }


def test_a_part_whose_question_no_longer_lists_it_asks_as_before(
    app, client, as_user, scoped, monkeypatch
):
    """Its question changed while its queries were written: they are dropped, not left
    waiting for a start that does not come."""
    runner = _split_runner(app, lambda part: None)
    runner.model_client = Dividing
    project_id = project(client, as_user, scoped)
    asked = ask(client, project_id, Dividing.TOGETHER, as_user("alice"))
    both = listed(runner, project_id, asked["id"])[0]
    write, made = runner._parts, []

    def meanwhile(question, texts, parent_id=""):
        made.extend(write(question, texts, parent_id))
        question_runner.update(
            runner.questions,
            project_id,
            asked["id"],
            lambda q: q.model_copy(update={"parts": q.parts[1:]}),
        )
        return made

    monkeypatch.setattr(runner, "_parts", meanwhile)
    runner.run({"project_id": project_id, "question_id": both.id})
    kept = runner.questions.get(project_id, both.id)
    assert kept.status == "needs_clarification" and kept.answer.scope_selection is not None
    assert len(made) == 2
    assert {runner.questions.get(project_id, p.id).status for p in made} == {"failed"}


def test_splitting_off_a_compound_question_is_not_divided_and_a_reply_chooses_among_queries(
    app, client, as_user, scoped
):
    class Splits(Routed):
        """Every question it is asked is two."""

        def converse(self, **request):
            spec = {"answerable": False, "reason": "두 계산", "parts": ["가 계산", "나 계산"]}
            return {
                "output": {"message": {"content": [{"toolUse": {"input": spec}}]}},
                "usage": {"inputTokens": 1, "outputTokens": 1},
            }

    runner = app.state.question_runner
    runner.model_client = Splits
    project_id = project(client, as_user, scoped)
    runner.split_questions = False
    off = ask(client, project_id, COMPOUND, as_user("alice"))
    assert off["answer"]["message"].startswith("이 질문은 여러 계산으로 나뉩니다:")
    runner.split_questions = True
    parent = ask(client, project_id, COMPOUND, as_user("alice"))
    # Divided until its question runs as many as it may, and no further.
    parts = listed(runner, project_id, parent["id"])
    assert len(parts) == MOST_PARTS and {p.status for p in parts} == {"needs_clarification"}
    part = client.get(
        f"/projects/{project_id}/questions/{parts[0].id}", headers=as_user("alice")
    ).json()
    selection = part["answer"]["scope_selection"]
    assert [item["question"] for item in selection["parts"]] == ["가 계산", "나 계산"]
    assert part["parts"] == []
    # Choosing the saved subqueries begins one bounded new split, without re-reading
    # the original broad question or recursively expanding anything before selection.
    runner.model_client = Routed
    response = client.post(
        f"/projects/{project_id}/questions/{part['id']}/reply",
        headers=as_user("alice"),
        json={"scope_selection_id": selection["id"], "selected_parts": [0, 1]},
    )
    assert response.status_code == 202, response.text
    continued = response.json()
    assert continued["status"] == "split" and len(continued["parts"]) == 2
    children = [app.state.questions.get(project_id, id) for id in continued["parts"]]
    assert [child.question for child in children] == ["가 계산", "나 계산"]
    assert all(child.status == "answered" for child in children)
    sibling = app.state.questions.get(project_id, parts[1].id)
    assert sibling.status == "needs_clarification" and sibling.parts == []


def test_parts_answered_here_together_run_two_at_a_time_as_the_worker_runs_them(
    app, client, as_user, scoped
):
    """An evaluation answers a split question's parts here (no worker run
    of their own), one after another, while the product runs two at once. With
    parts_together the first two answer at the same time, the third after one of them,
    all before the question's run returns."""
    runner = _split_runner(app, None)
    runner.parts_together = True
    run = runner.run
    both = threading.Barrier(2, timeout=3)
    answered: list[str] = []

    def answering(event):
        part = runner.questions.get(event["project_id"], event["question_id"])
        if part is not None and part.parent_id and part.question != "환불 건수":
            both.wait()  # the two first parts at once, or this times out
        run(event)
        if part is not None and part.parent_id:
            answered.append(part.question)

    runner.run = answering
    project_id = project(client, as_user, scoped)
    parent = ask(client, project_id, THREE, as_user("alice"))
    parent = submit_scopes(client, project_id, parent, as_user("alice"))
    assert sorted(answered) == ["결제 건수", "유저 수", "환불 건수"]
    for part_id in parent["parts"]:
        assert runner.questions.get(project_id, part_id).status == "answered"
