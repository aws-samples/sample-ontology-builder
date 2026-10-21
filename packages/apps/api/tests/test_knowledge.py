import json
from datetime import UTC, datetime

import pytest

from application.knowledge.knowledge_store import (
    InMemoryKnowledgeRepository,
    KnowledgeVersion,
    VersionConflict,
    promote_version,
)

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}


@pytest.fixture
def project_id(client, as_user):
    return client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]


def connect(client, project_id, as_user, name="DW", database="game_dw"):
    return client.post(
        f"/projects/{project_id}/sources",
        json={"name": name, "config": CONFIG | {"databases": [database]}},
        headers=as_user("alice"),
    ).json()


def active(client, project_id, as_user):
    return client.get(f"/projects/{project_id}/knowledge/pages", headers=as_user("alice"))


def test_nothing_is_known_before_an_analysis(client, project_id, as_user):
    assert active(client, project_id, as_user).status_code == 404


def test_the_first_analysis_is_applied_automatically(client, project_id, as_user):
    connect(client, project_id, as_user)

    body = active(client, project_id, as_user).json()["data"]
    assert body["version"]["version"] == 1
    assert body["version"]["applied"] == "automatic"
    assert sorted(t["name"] for t in body["snapshot"]["tables"]) == ["sales_txn", "user_mst"]
    assert {m["name"] for m in body["snapshot"]["metrics"]} == {"sales_txn_rows", "user_mst_rows"}
    assert all(m["status"] == "valid" for m in body["snapshot"]["metrics"])


def test_a_reanalysis_keeps_other_sources_and_makes_a_version_only_for_a_change(
    app, client, project_id, as_user, connector
):
    first = connect(client, project_id, as_user, "A")
    connector.tables = ["refund_txn"]
    # A source of another database: a table is named by its database and name.
    second = connect(client, project_id, as_user, "B", "game_meta")
    assert app.state.knowledge.active(project_id).version == 1
    assert app.state.knowledge.get(project_id, 2).status == "candidate"
    promote_version(
        app.state.artifacts,
        app.state.knowledge,
        project_id,
        2,
        by="alice",
        reason="Approve the new source",
    )
    body = active(client, project_id, as_user).json()["data"]
    assert body["version"]["version"] == 2
    assert {t["name"] for t in body["snapshot"]["tables"]} == {
        "sales_txn",
        "user_mst",
        "refund_txn",
    }

    # Analysed again over the same data, it finds the same: no new version.
    client.post(f"/projects/{project_id}/sources/{second['id']}/analyses", headers=as_user("alice"))
    body = active(client, project_id, as_user).json()["data"]
    assert body["version"]["version"] == 2
    assert {t["source_id"] for t in body["snapshot"]["tables"]} == {first["id"], second["id"]}
    # A table more is a change, and a version.
    connector.tables = ["refund_txn", "user_mst"]
    client.post(f"/projects/{project_id}/sources/{second['id']}/capture", headers=as_user("alice"))
    client.post(f"/projects/{project_id}/sources/{second['id']}/analyses", headers=as_user("alice"))
    versions = client.get(
        f"/projects/{project_id}/knowledge/versions", headers=as_user("alice")
    ).json()["versions"]
    assert [v["version"] for v in versions] == [3, 2, 1]
    assert versions[0]["status"] == "candidate"
    assert active(client, project_id, as_user).json()["data"]["version"]["version"] == 2


def test_the_pointer_only_moves_from_the_version_it_replaces():
    repo = InMemoryKnowledgeRepository()

    def version(n):
        return KnowledgeVersion(
            project_id="p",
            version=n,
            created_at=datetime.now(UTC),
            origin="r",
            applied="automatic",
            snapshot_key="s",
            ontology_key="o",
            mapping_key="m",
            tables=0,
            joins=0,
            metrics=0,
            valid_metrics=0,
        )

    repo.put_version(version(1))
    repo.activate(version(1), None)
    repo.put_version(version(2))
    repo.activate(version(2), 1)
    with pytest.raises(VersionConflict):
        repo.activate(version(3), 1)  # someone already moved it to 2
    assert repo.active("p").version == 2


def test_an_earlier_version_is_there_to_look_back_at(app, client, project_id, as_user, connector):
    connect(client, project_id, as_user, "A")
    connector.tables = ["refund_txn"]
    connect(client, project_id, as_user, "B", "game_meta")
    promote_version(
        app.state.artifacts,
        app.state.knowledge,
        project_id,
        2,
        by="alice",
        reason="Approve the new source",
    )
    assert active(client, project_id, as_user).json()["data"]["version"]["version"] == 2

    first = client.get(
        f"/projects/{project_id}/knowledge/pages?version=1", headers=as_user("alice")
    ).json()["data"]
    assert first["version"]["version"] == 1
    assert sorted(t["name"] for t in first["snapshot"]["tables"]) == ["sales_txn", "user_mst"]
    missing = client.get(
        f"/projects/{project_id}/knowledge/pages?version=9", headers=as_user("alice")
    )
    assert missing.status_code == 404
    assert (
        client.get(
            f"/projects/{project_id}/knowledge/pages?version=1", headers=as_user("bob")
        ).status_code
        == 404
    )


def test_a_metric_whose_plan_the_engine_turned_away_once_is_planned_again_not_invalid(
    app, client, project_id, as_user, source_queries, monkeypatch
):
    from core.analysis import athena
    from core.analysis.athena import QueryFailed

    monkeypatch.setattr(athena, "_sleep", lambda seconds: None)
    turned_away: set[str] = set()

    def busy_once(source, consume, max_scanned_bytes=None):
        query = source_queries(source, consume, max_scanned_bytes)

        def ask(sql):
            if sql.startswith("EXPLAIN ") and sql not in turned_away:
                turned_away.add(sql)
                raise QueryFailed("TOO_MANY_REQUESTS: Rate exceeded")
            return query(sql)

        return ask

    app.state.analysis_starter._pipeline.query_factory = busy_once
    connect(client, project_id, as_user)

    body = active(client, project_id, as_user).json()["data"]
    assert turned_away and len(body["snapshot"]["metrics"]) == 2
    assert all(m["status"] == "valid" for m in body["snapshot"]["metrics"])


def test_a_reanalysis_whose_plans_the_engine_kept_turning_away_holds_the_verdicts_it_had(
    app, client, project_id, as_user, source_queries, monkeypatch
):
    from core.analysis import athena
    from core.analysis.athena import QueryFailed

    monkeypatch.setattr(athena, "_sleep", lambda seconds: None)
    source = connect(client, project_id, as_user)

    def busy(source, consume, max_scanned_bytes=None):
        query = source_queries(source, consume, max_scanned_bytes)

        def ask(sql):
            if sql.startswith("EXPLAIN "):
                raise QueryFailed("TOO_MANY_REQUESTS: Rate exceeded")
            return query(sql)

        return ask

    app.state.analysis_starter._pipeline.query_factory = busy
    runs = f"/projects/{project_id}/sources/{source['id']}/analyses"
    client.post(runs, headers=as_user("alice"))

    body = active(client, project_id, as_user).json()["data"]
    assert all(m["status"] == "valid" and m["unverified"] for m in body["snapshot"]["metrics"])
    latest = client.get(runs, headers=as_user("alice")).json()["analyses"][0]
    assert latest["unverified"] == {"metrics": 2}


def test_a_linked_question_its_tables_do_not_answer_is_linked_wider_once_then_a_miss(
    app, client, project_id, as_user, model, monkeypatch
):
    from core.query import linking

    connect(client, project_id, as_user)
    monkeypatch.setattr(linking, "needed", lambda snapshot: True)
    model.spec = {"answerable": False, "reason": "이 테이블로는 모름"}
    runner = app.state.question_runner

    got = runner.ask(project_id, "매출", runner.snapshot(project_id))

    asked_for_tables = [
        c for c in model.calls if c["toolConfig"]["tools"][0]["toolSpec"]["name"] == "record_tables"
    ]
    picks = [json.loads(c["messages"][0]["content"][0]["text"])["most"] for c in asked_for_tables]
    assert picks == [linking.MOST, 2 * linking.MOST]
    assert got.status == "not_answerable"
    assert ("linking", "linking.miss") in [(f.engine, f.kind) for f in got.fallthrough]


def test_widening_keeps_the_first_attempt_time_and_clarifications_do_not_widen(
    app, client, project_id, as_user, monkeypatch
):
    import application.questions.question_runner as running
    from core.query import linking
    from core.query.answer import Answer

    connect(client, project_id, as_user)
    runner = app.state.question_runner
    snapshot = runner.snapshot(project_id)
    monkeypatch.setattr(linking, "needed", lambda _: True)
    picks = []

    def link(text, known, *args, **kwargs):
        picks.append(kwargs.get("most", linking.MOST))
        tables = known.tables[:1] if len(picks) == 1 else known.tables
        return linking.Linked(frozenset(t.id for t in tables), linking.tier0(known), picks[-1])

    monkeypatch.setattr(linking, "link", link)
    attempts = iter(
        [
            Answer(
                question="q",
                status="not_answerable",
                knowledge_version=1,
                elapsed_ms={"intent": 1200, "query": 500},
                tokens={"input": 7},
            ),
            Answer(
                question="q",
                status="answered",
                knowledge_version=1,
                elapsed_ms={"intent": 800},
                tokens={"input": 3},
            ),
        ]
    )
    monkeypatch.setattr(running, "answer", lambda *a, **k: next(attempts))
    found = runner.ask(project_id, "q", snapshot)
    assert found.elapsed_ms == {"intent": 2000, "query": 500}
    assert found.tokens["input"] == 10
    picks.clear()
    monkeypatch.setattr(
        running,
        "answer",
        lambda *a, **k: Answer(question="q", status="needs_clarification", knowledge_version=1),
    )
    assert runner.ask(project_id, "q", snapshot).status == "needs_clarification"
    assert len(picks) == 1


def test_a_question_back_the_knowledge_decides_is_asked_before_the_tables_are_linked(
    app, client, project_id, as_user, monkeypatch
):
    import application.questions.question_runner as running
    from core.query import linking
    from core.query.answer import Answer
    from core.query.spec import Clarification

    connect(client, project_id, as_user)
    runner = app.state.question_runner
    snapshot = runner.snapshot(project_id)
    monkeypatch.setattr(linking, "needed", lambda _: True)
    linked = []
    monkeypatch.setattr(linking, "link", lambda *a, **k: linked.append(a) or None)
    back = Clarification(kind="choice", term="t", question="어느 범위로 볼까요?")
    monkeypatch.setattr(running, "early_choice", lambda *a: back)
    asked = []

    def answered(text, known, **kwargs):
        asked.append(known._linked)
        return Answer(question=text, status="needs_clarification", knowledge_version=1)

    monkeypatch.setattr(running, "answer", answered)
    assert runner.ask(project_id, "q", snapshot).status == "needs_clarification"
    # No tables linked (no model call for them), the whole view given to the answer.
    assert linked == [] and asked == [None]


def test_a_linked_question_that_is_answered_reads_the_choices_made_before_it(
    app, client, project_id, as_user, model, source_queries, monkeypatch, scoped
):
    """Answered past the target (linking on), its answer still reads what the person
    picked earlier in the conversation, not the tables linked for it (2026-10-11: the
    tables were kept under the same name, and an answered linked question failed with
    "'Linked' object is not iterable")."""
    from core.analysis.athena import QueryResult
    from core.query import linking

    connect(client, project_id, as_user)
    monkeypatch.setattr(linking, "needed", lambda snapshot: True)
    rows = scoped(project_id, "game_dw.sales_txn.sales_txn_rows")
    model.spec = {"answerable": True, "measures": [{"metric": rows, "label": "건수"}]}
    source_queries.result = QueryResult(["건수"], [["42"]], 0)
    runner = app.state.question_runner

    got = runner.ask(project_id, "결제 건수", runner.snapshot(project_id), chosen=("x",))

    assert got.status == "answered" and got.rows == [["42"]]


def test_a_linked_question_counts_every_model_call_it_made(
    app, client, project_id, as_user, model, monkeypatch
):
    from core.query import linking

    connect(client, project_id, as_user)
    monkeypatch.setattr(linking, "needed", lambda snapshot: True)
    model.spec = {"answerable": False, "reason": "이 테이블로는 모름"}
    runner = app.state.question_runner
    before = len(model.calls)

    got = runner.ask(project_id, "매출", runner.snapshot(project_id))

    # Each fake call reads one token: the tables picked twice, each answer's calls too.
    assert got.tokens["input"] == len(model.calls) - before
