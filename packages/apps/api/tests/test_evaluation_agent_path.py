"""A reference evaluation answered as a person's question is, where the deployment answers
through the first-screen agent: the same loop, prompts and MCP tools, privately."""

import json
import re
import threading
from datetime import UTC, datetime

import pytest
from mcp_contract.agent import ALLOWED

from adapters.execution.evaluations import execution_config
from adapters.models.observed import ObservedClient
from application.documents.document_store import save_segment
from application.knowledge.evaluation_diagnostics import checked_artifact
from application.projects.access import Role
from application.questions.question_runner import QuestionRunner
from core.analysis.athena import QueryResult
from core.documents.model import Document, Segment
from core.model_budget import has_budget
from core.query.answer import Answer

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}
PRECONDITION = "A license must be issued before a device is enrolled."


def case(question, checks):
    return {"title": question[:40], "question": question, "suite": "agent", "checks": checks}


class Routed:
    """The Bedrock client an evaluation's answer calls: the agent's requests (those that
    offer compose_answer) answered from `script`, every other (the engine's, a grade's)
    by `engine`."""

    def __init__(self, engine, *script, coverage=None):
        self.engine, self.script = engine, list(script)
        self.agent_requests: list[dict] = []
        self.coverage = coverage
        self.coverage_requests = []

    def converse(self, **request):
        names = {
            t["toolSpec"]["name"]
            for t in request.get("toolConfig", {}).get("tools", [])
            if "toolSpec" in t  # a cache point is no tool
        }
        if "record_answer_coverage" in names and self.coverage is not None:
            self.coverage_requests.append(request)
            return {
                "output": {
                    "message": {
                        "role": "assistant",
                        "content": tool(
                            "record_answer_coverage",
                            self.coverage,
                        ),
                    }
                },
                "usage": {"inputTokens": 10, "outputTokens": 5},
                "stopReason": "tool_use",
            }
        if "compose_answer" not in names:
            return self.engine.converse(**request)
        self.agent_requests.append(json.loads(json.dumps(request, default=str)))
        content = self.script.pop(0)
        # A step of the script written from what the agent was sent (an id it was given).
        content = content(request) if callable(content) else content
        return {
            "output": {"message": {"role": "assistant", "content": content}},
            "usage": {"inputTokens": 10, "outputTokens": 5},
            "stopReason": "tool_use" if any("toolUse" in b for b in content) else "end_turn",
        }


def tool(name, arguments, id="call-1"):
    if name in ALLOWED:
        arguments = {
            "commentary": "I will check the information needed for this question.",
            **arguments,
        }
    return [{"toolUse": {"toolUseId": id, "name": name, "input": arguments}}]


def text(words):
    return [{"text": words}]


@pytest.fixture
def project(client, as_user, app):
    id = client.post("/projects", json={"name": "evaluation"}, headers=as_user("alice")).json()[
        "id"
    ]
    client.post(
        f"/projects/{id}/sources", json={"name": "DW", "config": CONFIG}, headers=as_user("alice")
    )
    app.state.projects.add_member(id, "viewer", Role.VIEWER)
    return id


@pytest.fixture
def agent_chat(app):
    """The deployment answers its users through the agent (KNORIA_AGENT_CHAT=1)."""
    app.state.agent_chat = True
    app.state.connection_settings = app.state.connection_settings.model_copy(
        update={"agent_chat": True}
    )


@pytest.fixture
def counted(monkeypatch):
    from application.questions import cost_metrics

    said = []
    monkeypatch.setattr(cost_metrics, "spent", lambda tokens, model_id, engine: said.append(engine))
    return said


@pytest.fixture
def document(app, project):
    found = Document(
        id="document-policy",
        project_id=project,
        name="policy.txt",
        media_type="text/plain",
        uploaded_by="alice",
        uploaded_at=datetime.now(UTC),
        status="analyzed",
        segments=1,
    )
    app.state.documents.put(found)
    save_segment(
        app.state.document_files,
        project,
        found.id,
        Segment(index=0, kind="page", page=1, text=PRECONDITION),
    )
    return found


def counting(answers):
    """QuestionRunner.ask as an engine answering a count, each call recorded."""

    def ask(self, project_id, text, snapshot, *args, **kwargs):
        answers.append({"runner": self, "text": text, **kwargs})
        return Answer(
            question=text,
            status="answered",
            engine="queryspec",
            knowledge_version=snapshot.version,
            columns=["count"],
            rows=[["2"]],
        )

    return ask


def start(client, as_user, project, cases, **body):
    base = f"/projects/{project}/evaluations"
    ids = [
        client.post(f"{base}/cases", json=c, headers=as_user("alice")).json()["id"] for c in cases
    ]
    response = client.post(f"{base}/runs", json={"case_ids": ids, **body}, headers=as_user("alice"))
    assert response.status_code == 202, response.text
    return client.get(f"{base}/runs/{response.json()['id']}", headers=as_user("alice")).json()


def operational_writes(app, project):
    """What a person's question would leave: questions, turns, conversations, words."""
    return (
        app.state.questions.list(project, 100),
        [t for t in app.state.agent_service.turns._items.values() if t.project_id == project],
        app.state.conversations.of_user(project, "alice"),
        app.state.knowledge_changes.pending(project),
    )


def test_a_case_needing_a_document_is_answered_from_its_evidence(
    client, as_user, app, project, document, agent_chat, counted
):
    routed = Routed(
        app.state.evaluation_model_client(),
        tool("get_document_evidence", {"document_id": document.id, "segment_index": 0}),
        text("The license comes first: it must be issued before enrollment."),
        coverage={
            "requirements": [
                {
                    "asked": "the precondition for enrollment",
                    "requested": "Enrollment prerequisite",
                    "kind": "procedure",
                    "status": "complete",
                    "references": [document.id],
                    "reason": "The cited policy requires a license first.",
                }
            ]
        },
    )
    app.state.evaluation_model_client = lambda: routed
    run = start(
        client,
        as_user,
        project,
        [
            case(
                "What do the documents give as the precondition for enrollment?",
                [{"kind": "contains", "value": "license", "required": True}],
            )
        ],
    )
    assert run["status"] == "completed", run
    assert run["runtime"]["answer_path"] == "agent"
    [result] = run["results"]
    before = result["before"]
    assert before["answer_path"] == "agent"
    assert before["verdict"] == "passed", before
    assert len(routed.coverage_requests) == 1
    assert before["coverage"]["state"] == "complete"
    assert before["documents"] == [document.id]
    assert "license" in before["message"]
    diagnostic = checked_artifact(app.state.artifacts, project, run["id"], before["diagnostic_ref"])
    assert "license" in diagnostic["answers"][-1]["message"]
    assert any(s["kind"] == "agent" for trace in diagnostic["child_traces"] for s in trace["spans"])
    # The agent read the document's evidence through the shared MCP tool.
    seen = json.dumps(routed.agent_requests[-1]["messages"], ensure_ascii=False)
    assert PRECONDITION in seen
    # Its model calls are said once, as the evaluation's; never as the agent chat's.
    assert "agent_chat" not in counted and "evaluation" in counted
    assert operational_writes(app, project) == ([], [], [], [])


@pytest.mark.parametrize("exhaust", [False, True])
def test_nested_agent_questions_keep_budget_context_and_diagnostic_traces(
    client,
    as_user,
    app,
    project,
    agent_chat,
    monkeypatch,
    exhaust,
):
    calls = []

    class Provider:
        def converse(self, **request):
            calls.append(request)
            return {"usage": {"inputTokens": 5, "outputTokens": 2}}

    def ask(self, project_id, question, snapshot, *args, **kwargs):
        assert has_budget(), "The question worker lost the case's budget context"
        ObservedClient(Provider()).converse(
            modelId=self.model_id,
            messages=[{"role": "user", "content": [{"text": "synthetic"}]}],
            inferenceConfig={"maxTokens": 100_000_000 if exhaust else 10},
        )
        return Answer(
            question=question,
            status="answered",
            engine="queryspec",
            knowledge_version=snapshot.version,
            columns=["count"],
            rows=[["2"]],
        )

    monkeypatch.setattr(QuestionRunner, "ask", ask)
    routed = Routed(
        app.state.evaluation_model_client(),
        tool("ask", {"question": "How many payments?"}),
        text("There were 2 payments."),
    )
    app.state.evaluation_model_client = lambda: ObservedClient(routed)
    run = start(
        client,
        as_user,
        project,
        [case("How many payments?", [{"kind": "number", "minimum": 2, "maximum": 2}])],
        max_model_usd=10,
    )
    if exhaust:
        assert run["status"] == "failed", run
        assert not calls
    else:
        assert run["status"] == "completed", run
        assert len(calls) == 1
        result = run["results"][0]["before"]
        diagnostic = checked_artifact(
            app.state.artifacts, project, run["id"], result["diagnostic_ref"]
        )
        assert any(a["rows"] == [["2"]] for a in diagnostic["answers"])
        kinds = {s["kind"] for trace in diagnostic["child_traces"] for s in trace["spans"]}
        assert {"agent", "question", "model"} <= kinds
    stored = app.state.evaluations.get_run(project, run["id"])
    assert stored.model_spent_micros > 0
    assert stored.model_reserved_micros == 0
    assert operational_writes(app, project) == ([], [], [], [])


def test_the_agents_ask_runs_on_the_private_runner_with_the_cases_pins(
    client, as_user, app, project, agent_chat, monkeypatch
):
    answers: list[dict] = []
    monkeypatch.setattr(QuestionRunner, "ask", counting(answers))
    routed = Routed(
        app.state.evaluation_model_client(),
        tool("ask", {"question": "How many payments were there?"}),
        text("There were 2 payments."),
    )
    app.state.evaluation_model_client = lambda: routed
    run = start(
        client,
        as_user,
        project,
        [
            case(
                "How many payments were there?",
                [{"kind": "number", "minimum": 2, "maximum": 2}],
            )
        ],
        today="2026-08-01",
    )
    assert run["status"] == "completed", run
    [result] = run["results"]
    before = result["before"]
    assert (before["answer_path"], before["status"], before["verdict"]) == (
        "agent",
        "answered",
        "passed",
    )
    assert before["rows"] == [["2"]] and before["message"] == "There were 2 payments."
    [asked] = answers
    # The evaluation's private runner: its own questions, the run's budget-bound queries,
    # the case's pins and day, never the operational store.
    assert asked["runner"].questions is not app.state.questions
    assert asked["runner"].operational is False
    assert asked["pins"].today.isoformat() == "2026-08-01"
    assert asked["today"].isoformat() == "2026-08-01"
    assert operational_writes(app, project) == ([], [], [], [])


def test_the_runs_scan_budget_still_stops_the_agents_data_questions(
    client, as_user, app, project, agent_chat, source_queries, monkeypatch
):
    source_queries.result = QueryResult([], [], 100)

    def ask(self, project_id, text, snapshot, *args, **kwargs):
        # Two queries: the first spends the whole budget, the second may not begin.
        for _ in range(2):
            self.query_factory(object(), lambda _bytes: None)("select 1")
        raise AssertionError("the second query ran past the budget")

    monkeypatch.setattr(QuestionRunner, "ask", ask)
    source_queries.sql.clear()
    routed = Routed(
        app.state.evaluation_model_client(),
        tool("ask", {"question": "How many payments were there?"}),
        text("unused"),
    )
    app.state.evaluation_model_client = lambda: routed
    run = start(
        client,
        as_user,
        project,
        [case("How many payments were there?", [{"kind": "number", "minimum": 2}])],
        max_scan_bytes=50,
    )
    assert run["status"] == "failed", run
    assert "스캔 예산" in run["error"]
    assert len(source_queries.sql) == 1
    assert app.state.evaluations.get_run(project, run["id"]).scanned_bytes == 100
    assert operational_writes(app, project) == ([], [], [], [])


def test_the_engine_path_is_unchanged_where_the_deployment_does_not_use_the_agent(
    client, as_user, app, project, monkeypatch
):
    app.state.agent_chat = False
    app.state.document_chat = False
    answers: list[dict] = []
    monkeypatch.setattr(QuestionRunner, "ask", counting(answers))
    run = start(
        client,
        as_user,
        project,
        [case("How many payments were there?", [{"kind": "number", "minimum": 2, "maximum": 2}])],
    )
    assert run["status"] == "completed", run
    assert run["runtime"]["answer_path"] == "engine"
    [result] = run["results"]
    assert result["before"]["answer_path"] == "engine"
    assert result["before"]["verdict"] == "passed"
    assert result["before"]["documents"] == []
    # Asked directly: the evaluation's runner, not a question an agent recorded.
    [asked] = answers
    assert type(asked["runner"]) is QuestionRunner


def test_the_fingerprint_differs_by_path_and_a_run_is_never_answered_on_the_other(
    client, as_user, app, project, agent_chat, monkeypatch
):
    from adapters.persistence import evaluation_store
    from knoria_worker import analysis_worker

    runner, settings = app.state.question_runner, app.state.connection_settings
    assert (
        execution_config(runner, settings, "engine")[0]
        != execution_config(runner, settings, "agent")[0]
    )
    app.state.evaluation_start = lambda *_: None
    run = start(
        client,
        as_user,
        project,
        [case("How many payments were there?", [{"kind": "number", "minimum": 2}])],
    )
    assert run["status"] == "queued" and run["runtime"]["answer_path"] == "agent"
    monkeypatch.setattr(analysis_worker, "_questions", lambda: app.state.question_runner)
    monkeypatch.setattr(analysis_worker, "DynamoProjectRepository", lambda _: app.state.projects)
    monkeypatch.setattr(
        analysis_worker,
        "get_settings",
        lambda: settings.model_copy(update={"table_name": "test", "question_function_name": ""}),
    )
    monkeypatch.setattr(
        evaluation_store, "DynamoEvaluationRepository", lambda *_: app.state.evaluations
    )
    # A worker without the agent (the general worker's bundle) answers no agent-path run.
    monkeypatch.setattr(analysis_worker, "_AGENT", None)
    refused = analysis_worker._evaluate_registered({"project_id": project, "run_id": run["id"]})
    assert "failed" in refused
    stopped = app.state.evaluations.get_run(project, run["id"])
    assert stopped.status != "completed" and not stopped.results


def test_the_evaluation_worker_answers_an_agent_path_run_with_its_agent(
    client, as_user, app, project, document, agent_chat, monkeypatch
):
    from adapters.persistence import evaluation_store
    from knoria_api.evaluation_agent import EvaluationAgent
    from knoria_worker import analysis_worker

    settings = app.state.connection_settings
    routed = Routed(
        app.state.evaluation_model_client(),
        tool("get_document_evidence", {"document_id": document.id, "segment_index": 0}),
        text("The license comes first."),
        coverage={
            "requirements": [
                {
                    "asked": "the precondition for enrollment",
                    "requested": "Enrollment prerequisite",
                    "kind": "procedure",
                    "status": "complete",
                    "references": [document.id],
                    "reason": "The cited policy requires a license first.",
                }
            ]
        },
    )
    app.state.evaluation_model_client = lambda: routed
    app.state.evaluation_start = lambda *_: None
    run = start(
        client,
        as_user,
        project,
        [
            case(
                "What do the documents give as the precondition for enrollment?",
                [{"kind": "contains", "value": "license", "required": True}],
            )
        ],
    )
    monkeypatch.setattr(
        analysis_worker,
        "_questions",
        lambda: app.state.question_runner,
    )
    monkeypatch.setattr(analysis_worker, "DynamoProjectRepository", lambda _: app.state.projects)
    monkeypatch.setattr(
        analysis_worker,
        "get_settings",
        lambda: settings.model_copy(update={"table_name": "test", "question_function_name": ""}),
    )
    monkeypatch.setattr(
        evaluation_store, "DynamoEvaluationRepository", lambda *_: app.state.evaluations
    )
    monkeypatch.setattr(
        "adapters.models.evaluation.evaluation_client", lambda: routed, raising=True
    )
    agent = EvaluationAgent(app, settings)
    monkeypatch.setattr(analysis_worker, "_AGENT", agent)
    done = analysis_worker._evaluate_registered({"project_id": project, "run_id": run["id"]})
    assert done == {"run_id": run["id"]}
    # Nothing of the run's reads outlives the invocation in a warm worker.
    assert not agent._runs
    stored = app.state.evaluations.get_run(project, run["id"])
    assert stored.status == "completed", stored.error
    [result] = stored.results
    assert result.before.answer_path == "agent" and result.before.verdict == "passed"
    assert result.before.documents == [document.id]
    assert operational_writes(app, project) == ([], [], [], [])


def test_a_run_leaving_documents_out_is_answered_without_them_and_kept_as_such(
    client, as_user, app, project, document, agent_chat, monkeypatch
):
    from adapters.persistence import evaluation_store
    from application.knowledge import evaluation_runner
    from knoria_api.evaluation_agent import EvaluationAgent
    from knoria_worker import analysis_worker

    settings = app.state.connection_settings
    routed = Routed(app.state.evaluation_model_client(), text("No document says."))
    app.state.evaluation_model_client = lambda: routed
    app.state.evaluation_start = lambda *_: None
    run = start(
        client,
        as_user,
        project,
        [
            case(
                "What do the documents give as the precondition?",
                [{"kind": "contains", "value": "license"}],
            )
        ],
        ablate=["documents"],
    )
    assert run["runtime"]["ablate"] == "documents"
    left_out = []
    real = evaluation_runner.ablated

    def seen(runner, snapshot, ablate):
        runner, snapshot = real(runner, snapshot, ablate)
        left_out.append((list(ablate), runner.graph_rules, snapshot._document_definitions))
        return runner, snapshot

    monkeypatch.setattr(evaluation_runner, "ablated", seen)
    # The agent's tools read what its answer is computed on, not the stored version.
    served = []
    of = evaluation_runner.CaseRunner.of

    def case_runner(*args, **kwargs):
        made = of(*args, **kwargs)
        served.append(made.case_served)
        return made

    monkeypatch.setattr(evaluation_runner.CaseRunner, "of", case_runner)
    monkeypatch.setattr(analysis_worker, "_questions", lambda: app.state.question_runner)
    monkeypatch.setattr(analysis_worker, "DynamoProjectRepository", lambda _: app.state.projects)
    monkeypatch.setattr(
        analysis_worker,
        "get_settings",
        lambda: settings.model_copy(update={"table_name": "test", "question_function_name": ""}),
    )
    monkeypatch.setattr(
        evaluation_store, "DynamoEvaluationRepository", lambda *_: app.state.evaluations
    )
    monkeypatch.setattr(
        "adapters.models.evaluation.evaluation_client", lambda: routed, raising=True
    )
    monkeypatch.setattr(analysis_worker, "_AGENT", EvaluationAgent(app, settings))
    # Its fingerprint holds what it leaves out: the worker answers it, as recorded.
    done = analysis_worker._evaluate_registered({"project_id": project, "run_id": run["id"]})
    assert done == {"run_id": run["id"]}
    stored = app.state.evaluations.get_run(project, run["id"])
    assert stored.status == "completed", stored.error
    assert stored.ablate == ["documents"]
    assert left_out and all(a == ["documents"] and r is None and d == [] for a, r, d in left_out)
    assert served and all(served)


def test_a_runs_cases_share_one_graph_one_knowledge_read_and_bounded_question_threads(
    client, as_user, app, project, agent_chat, monkeypatch, caplog
):
    """Each case read its own cold graph and snapshot, and ran two questions of its own
    at once: a run of four lanes held four of each and ran its worker out of memory."""
    from application.knowledge.evaluation_runner import CASE_LANES
    from knoria_api import evaluation_agent

    answers: list[dict] = []
    monkeypatch.setattr(QuestionRunner, "ask", counting(answers))
    seen: list[evaluation_agent.RunReads] = []
    private = evaluation_agent.EvaluationAgent._private

    def recorded(self, runner, version, answering, reads=None):
        if reads is not None:
            seen.append(reads)
        return private(self, runner, version, answering, reads)

    monkeypatch.setattr(evaluation_agent.EvaluationAgent, "_private", recorded)

    class Turns(Routed):
        """Each case's agent asks once, then answers: by its own turn's messages, as the
        two cases' turns run at once."""

        lock = threading.Lock()

        def converse(self, **request):
            names = {
                t["toolSpec"]["name"]
                for t in request.get("toolConfig", {}).get("tools", [])
                if "toolSpec" in t  # a cache point is no tool
            }
            if "compose_answer" not in names:
                return super().converse(**request)
            with self.lock:
                answered = any(
                    "toolResult" in block
                    for message in request["messages"]
                    for block in message["content"]
                )
                self.script = [
                    text("2 payments.")
                    if answered
                    else tool("ask", {"question": "How many payments were there?"})
                ]
                return super().converse(**request)

    routed = Turns(app.state.evaluation_model_client())
    app.state.evaluation_model_client = lambda: routed
    run = start(
        client,
        as_user,
        project,
        [
            case(f"How many payments were there? ({n})", [{"kind": "number", "minimum": 2}])
            for n in range(2)
        ],
    )
    assert run["status"] == "completed", run
    # Each wave says the worker's peak memory: a worker killed for it says nothing.
    [wave] = [m for m in caplog.messages if m.startswith("evaluation.wave")]
    assert "path=agent" in wave and "done=2 of=2" in wave and "peak_mb=" in wave
    assert len(seen) == 2 and seen[0] is seen[1]
    assert seen[0].pool._max_workers == CASE_LANES
    # The graph, knowledge and pages are the run's; a case's questions stay its own.
    assert seen[0].graph is not None and seen[0].graph is not app.state.project_graph
    assert len({id(a["runner"].questions) for a in answers}) == 2
    assert operational_writes(app, project) == ([], [], [], [])


def test_a_candidate_s_knowledge_is_read_apart_from_the_stored_version_s(app):
    """A candidate's cases read its served snapshot under the stored version's key: they
    may not share the base's reads, nor another run's."""
    from types import SimpleNamespace

    from knoria_api.evaluation_agent import EvaluationAgent

    agent = EvaluationAgent(app, app.state.connection_settings)
    version = SimpleNamespace(project_id="p", version=3, snapshot_key="k")
    snapshot = SimpleNamespace(model_dump_json=lambda: "{}")
    base = SimpleNamespace(case_served=False, case_changed=False, case_snapshot=snapshot)
    candidate = SimpleNamespace(case_served=True, case_changed=True, case_snapshot=snapshot)
    first = SimpleNamespace(project_id="p", id="r1")
    other = SimpleNamespace(project_id="p", id="r2")
    stored = agent._reads(base, first, version)
    assert agent._reads(base, first, version) is stored
    served = agent._reads(candidate, first, version)
    assert served is not stored and served.artifacts.get_json("k") == "{}"
    later = agent._reads(base, other, version)
    assert later is not stored
    # One run's reads alone are kept: another run's, base and candidate, are let go.
    assert stored.pool._shutdown and served.pool._shutdown and not later.pool._shutdown
    assert list(agent._runs.values()) == [later]


def test_an_invocation_s_end_lets_go_of_every_run_s_reads(app):
    """A warm worker held its runs' reads (graph, snapshots, pages, threads) from one
    invocation to the next: a run began at 2955 MB and timed out at 4094."""
    from types import SimpleNamespace

    from knoria_api.evaluation_agent import EvaluationAgent

    agent = EvaluationAgent(app, app.state.connection_settings)
    version = SimpleNamespace(project_id="p", version=3, snapshot_key="k")
    snapshot = SimpleNamespace(model_dump_json=lambda: "{}")
    run = SimpleNamespace(project_id="p", id="r1")
    held = [
        agent._reads(SimpleNamespace(case_served=changed, case_snapshot=snapshot), run, version)
        for changed in (False, True)
    ]
    agent.release()
    assert not agent._runs and all(reads.pool._shutdown for reads in held)
    # The next invocation reads afresh.
    again = agent._reads(SimpleNamespace(case_served=False, case_snapshot=snapshot), run, version)
    assert again is not held[0] and not again.pool._shutdown


def test_the_agent_s_host_reads_a_running_question_about_once_a_second(
    client, as_user, app, project, agent_chat, monkeypatch, caplog
):
    """Every read is a whole in-process request: at 20 a second, four lanes' reads took
    the interpreter from the questions they waited on."""
    import logging
    import time

    answers: list[dict] = []
    answer = counting(answers)

    def slow(self, *args, **kwargs):
        time.sleep(1.5)
        return answer(self, *args, **kwargs)

    monkeypatch.setattr(QuestionRunner, "ask", slow)
    routed = Routed(
        app.state.evaluation_model_client(),
        tool("ask", {"question": "How many payments were there?"}),
        text("There were 2 payments."),
    )
    app.state.evaluation_model_client = lambda: routed
    with caplog.at_level(logging.INFO, logger="httpx"):
        run = start(
            client,
            as_user,
            project,
            [case("How many payments were there?", [{"kind": "number", "minimum": 2}])],
        )
    assert run["status"] == "completed", run
    reads = [r for r in caplog.messages if "knoria.internal" in r and "/questions/question-" in r]
    assert 1 <= len(reads) <= 4, len(reads)


def test_a_default_filter_note_of_the_agents_data_question_reaches_the_case_record(
    client, as_user, app, project, agent_chat, monkeypatch
):
    from core.query.notes import note

    unapplied = note(
        "scope.default_filter_unapplied", term="ours", column="devices.customer", values="c-001"
    )

    def ask(self, project_id, text, snapshot, *args, **kwargs):
        return Answer(
            question=text,
            status="answered",
            engine="direct",
            knowledge_version=snapshot.version,
            columns=["count"],
            rows=[["2"]],
            notes=[unapplied],
        )

    monkeypatch.setattr(QuestionRunner, "ask", ask)
    routed = Routed(
        app.state.evaluation_model_client(),
        tool("ask", {"question": "How many devices?"}),
        text("There are 2 devices."),
    )
    app.state.evaluation_model_client = lambda: routed
    run = start(
        client,
        as_user,
        project,
        [case("How many devices?", [{"kind": "number", "minimum": 2, "maximum": 2}])],
    )
    assert run["status"] == "completed", run
    before = run["results"][0]["before"]
    assert before["answer_path"] == "agent"
    diagnostic = checked_artifact(app.state.artifacts, project, run["id"], before["diagnostic_ref"])
    # The composed answer, graded and recorded last, carries its data question's note.
    composed = diagnostic["answers"][-1]
    assert composed["message"] == "There are 2 devices."
    assert unapplied.code in [n["code"] for n in composed["notes"]]


def test_a_case_records_its_time_to_first_result_and_the_run_its_percentiles(
    client, as_user, app, project, agent_chat
):
    from application.knowledge.evaluation_models import summary

    routed = Routed(
        app.state.evaluation_model_client(),
        tool("ask", {"question": "How many payments were there?"}),
        text("There were 2 payments."),
    )
    app.state.evaluation_model_client = lambda: routed
    run = start(
        client,
        as_user,
        project,
        [case("How many payments were there?", [{"kind": "number", "minimum": 2, "maximum": 2}])],
    )
    assert run["status"] == "completed", run
    before = run["results"][0]["before"]
    # Its data result was shown before its words: the first result, within its time.
    assert isinstance(before["first_result_ms"], int)
    assert 0 <= before["first_result_ms"] <= before["elapsed_ms"]
    said = summary(app.state.evaluations.get_run(project, run["id"]))
    assert said.first_result_p50_ms == said.first_result_p95_ms == before["first_result_ms"]


def test_on_the_engine_path_the_first_result_is_the_answer(client, as_user, app, project):
    app.state.agent_chat = False
    app.state.document_chat = False
    run = start(
        client,
        as_user,
        project,
        [case("How many payments were there?", [{"kind": "number", "minimum": 2, "maximum": 2}])],
    )
    before = run["results"][0]["before"]
    assert before["first_result_ms"] == before["elapsed_ms"]


def test_a_turn_answering_past_a_part_s_settled_card_is_graded_answered(
    client, as_user, app, project, agent_chat, monkeypatch
):
    """An evaluation case's shape: the question split by region copy; the EU part found the license
    within the default, the US part asked whose rows (0 / every customer's 1); the agent
    read the US part again by its id and answered from the EU part. The settled card
    rides on no result: the case is answered, no clarification."""
    from core.knowledge.model import TermKnowledge
    from core.query.outside_default import Outside, asked_back, meanings

    value = "license-name-0002"
    eu, us = f"EU 라이선스 {value} 잔여", f"US 라이선스 {value} 잔여"
    ours = TermKnowledge(
        term="우리 회사", meaning="", refers=[], default_filter=True, source="t", added_by="t",
        added_at=datetime(2026, 1, 1, tzinfo=UTC),
    )  # fmt: skip
    outside = Outside(ours, None, "고객", value, lambda: 1)  # type: ignore[arg-type]
    card = asked_back(outside, us, 0, 1)
    assert card.options[0].meaning == meanings(value, ours, "고객")["ours"]

    def ask(self, project_id, text, snapshot, *args, **kwargs):
        common = {"question": text, "knowledge_version": snapshot.version}
        if text == eu:
            return Answer(
                **common, status="answered", engine="queryspec", columns=["remaining"],
                rows=[["236"]], sql=f"SELECT remaining FROM d.eu WHERE name = '{value}' "
                "AND customer_id = 'c-001'",
            )  # fmt: skip
        if text == us:
            return Answer(
                **common, status="needs_clarification", clarification=card,
                message=card.question,
            )  # fmt: skip
        return Answer(**common, status="split", parts=[eu, us])

    monkeypatch.setattr(QuestionRunner, "ask", ask)

    def reread(request):
        # The US part's id, as the split's result gave it: read again by its id.
        seen = json.dumps(request["messages"], ensure_ascii=False)
        ids = re.findall(r"question-[0-9a-f-]+", seen)
        return tool("get_question", {"question_id": ids[-1]}, id="call-2")

    routed = Routed(
        app.state.evaluation_model_client(),
        tool("ask", {"question": f"라이선스 {value}의 잔여 수량"}),
        reread,
        text("EU에서 확인: 잔여 236. US에는 기본 필터 범위 안에 없습니다."),
    )
    app.state.evaluation_model_client = lambda: routed
    checks = [{"kind": "number", "minimum": 236, "maximum": 236}]
    run = start(client, as_user, project, [case(f"라이선스 {value}의 잔여 수량", checks)])
    assert run["status"] == "completed", run
    before = run["results"][0]["before"]
    assert before["status"] == "answered", before
    assert "236" in before["message"] and "어느 범위" not in before["message"]


def test_an_ablation_with_a_candidate_reads_the_candidates_knowledge_apart(app):
    """Both sides of an ablated candidate run serve their own snapshot: the base's ablated
    (a definition of 120 or more), the candidate's ablated and changed (150 or more). The
    candidate's tools read the base's under one key before (synthetic, reported)."""
    from types import SimpleNamespace

    from knoria_api.evaluation_agent import EvaluationAgent

    agent = EvaluationAgent(app, app.state.connection_settings)
    version = SimpleNamespace(project_id="p", version=3, snapshot_key="k")
    run = SimpleNamespace(project_id="p", id="r1")
    base = SimpleNamespace(
        case_served=True,
        case_changed=False,
        case_snapshot=SimpleNamespace(model_dump_json=lambda: '{"threshold": 120}'),
    )
    candidate = SimpleNamespace(
        case_served=True,
        case_changed=True,
        case_snapshot=SimpleNamespace(model_dump_json=lambda: '{"threshold": 150}'),
    )
    read_base = agent._reads(base, run, version)
    read_candidate = agent._reads(candidate, run, version)
    assert read_candidate is not read_base
    assert read_base.artifacts.get_json("k") == '{"threshold": 120}'
    assert read_candidate.artifacts.get_json("k") == '{"threshold": 150}'
    # Each side keeps its own reads across its cases.
    assert agent._reads(candidate, run, version) is read_candidate
