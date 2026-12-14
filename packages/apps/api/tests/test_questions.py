import sys
import threading
import uuid
from pathlib import Path

import pytest

from application.projects.access import Role

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}
ROWS_METRIC = "game_dw.sales_txn.sales_txn_rows"


@pytest.fixture(autouse=True)
def answers_in_knowledge_ids(app, model, scoped):
    """The fake model answers in the ids of the knowledge it was shown, as a model does:
    a project's first analysis is scoped (registered ids), and the specs these tests write
    name tables and metrics physically. The project is the one whose table ids the request
    holds; SQL is left as written (it names tables physically)."""
    plain = model.converse

    def converse(**request):
        from core.query.prompt_aliases import ALIAS

        shown = str(request)
        active = list(app.state.knowledge._active)
        for project in active:
            tables, _ = scoped._names(project)
            # A QuerySpec request names the ids by aliases (query/prompt_aliases.py): one
            # project's then, the only one active.
            if any(id in shown for id in tables.values()) or (
                len(active) == 1 and ALIAS.search(shown)
            ):
                model.spec = scoped(project, model.spec)
                break
        return plain(**request)

    model.converse = model.answering = converse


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
    client, project_id, as_user, model, source_queries, scoped
):
    client.post(
        f"/projects/{project_id}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    )
    model.spec = scoped(
        project_id,
        {
            "answerable": True,
            "measures": [{"metric": ROWS_METRIC, "label": "결제 건수"}],
        },
    )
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
    assert "count(*)" in question["answer"]["sql"].lower()
    assert '"결제 건수"' in model.questions[0]

    [conversation] = client.get(
        f"/projects/{project_id}/conversations", headers=as_user("alice")
    ).json()["conversations"]
    assert conversation["title"] == "결제 건수"
    listed = client.get(
        f"/projects/{project_id}/conversations/{conversation['id']}/questions",
        headers=as_user("alice"),
    ).json()
    assert [q["id"] for q in listed["questions"]] == [question["id"]]


def test_a_running_question_says_which_path_and_step_it_is_on(
    client, project_id, as_user, model, source_queries
):
    client.post(
        f"/projects/{project_id}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    )
    model.spec = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "결제 건수"}]}
    questions = client.app.state.questions
    put = questions.put
    seen: list[tuple[str, str]] = []

    def watched(question):
        if question.status == "running":
            seen.append((question.stage, question.step))
        return put(question)

    questions.put = watched
    try:
        assert ask(client, project_id, as_user("alice")).status_code == 202
    finally:
        questions.put = put
    # Asked and begun, knowledge preparation, then the path and its steps (no review here).
    assert seen == [
        ("", ""),
        ("", ""),
        ("", "prepare"),
        ("queryspec", ""),
        ("queryspec", "interpret"),
        ("queryspec", "data_clock"),
        ("queryspec", "query"),
    ]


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
    listed = client.get(f"/projects/{project_id}/conversations", headers=as_user("mallory"))
    assert listed.status_code == 404


def test_an_evaluation_runs_each_question_and_its_gold_query(
    app, client, project_id, as_user, model, source_queries
):
    from application.questions.evaluation import EvalCase, evaluate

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


def test_an_evaluation_keeps_what_each_answer_and_each_gold_query_scanned(
    app, client, project_id, as_user, model, source_queries
):
    from application.questions.evaluation import EvalCase, evaluate
    from core.analysis.athena import QueryResult
    from core.query.path import PathAnswer

    client.post(
        f"/projects/{project_id}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    )
    model.spec = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "건수"}]}
    source_queries.result = QueryResult(["n"], [["3"]], 1_000)
    gold = "SELECT count(*) FROM game_dw.sales_txn"
    report = evaluate(
        app.state.question_starter._runner,
        project_id,
        [EvalCase(id="a", question="결제 건수", gold_sql=gold)],
        workers=1,
        direct=lambda *_: PathAnswer(
            status="answered", columns=["n"], rows=[["3"]], scanned_bytes=7
        ),
    )
    [case] = report.cases
    # The answer's own query and the gold's, each as Athena counted it; a later path's apart.
    assert (case.answer_scanned_bytes, case.gold_scanned_bytes) == (1_000, 1_000)
    assert case.direct.scanned_bytes == 7
    assert report.scanned_bytes == {"answer": 1_000, "gold": 1_000}


CLARIFY = {
    "answerable": False,
    "clarify": {
        "term": "하늘별",
        "question": "'하늘별'는 어떤 게임인가요?",
        "options": [
            {
                "label": "sales_txn의 게임",
                "meaning": "하늘별는 sales_txn 테이블의 게임이다.",
                "refers": [{"table": "game_dw.sales_txn"}],
            },
            {
                "label": "없는 테이블",
                "meaning": "근거 없는 선택",
                "refers": [{"table": "nowhere.at_all"}],
            },
        ],
    },
}


def connected(client, project_id, as_user):
    client.post(
        f"/projects/{project_id}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    )


def test_an_unknown_word_is_asked_back_with_grounded_options(client, project_id, as_user, model):
    connected(client, project_id, as_user)
    model.spec = CLARIFY
    question = ask(client, project_id, as_user("alice"), "하늘별 결제 건수").json()

    assert question["status"] == "needs_clarification"
    clarification = question["answer"]["clarification"]
    assert clarification["term"] == "하늘별"
    # An option cannot point at a table the knowledge does not have.
    assert clarification["options"][1]["refers"] == []


def test_a_reply_kept_becomes_a_term_its_teacher_uses_now_and_others_after_review(
    client, project_id, as_user, model
):
    connected(client, project_id, as_user)
    client.app.state.projects.add_member(project_id, "bob", Role.VIEWER)
    model.spec = CLARIFY
    asked = ask(client, project_id, as_user("alice"), "하늘별 결제 건수").json()
    model.spec = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "결제 건수"}]}

    again = client.post(
        f"/projects/{project_id}/questions/{asked['id']}/reply",
        json={"option": 0, "remember": True},
        headers=as_user("alice"),
    )
    assert again.status_code == 202
    answered = again.json()
    assert answered["status"] == "answered"
    added = answered["knowledge_added"]
    assert (added["term"], added["meaning"]) == ("하늘별", "하늘별는 sales_txn 테이블의 게임이다.")
    # No version per word: the term waits, and the knowledge in use is still v1 …
    assert answered["answer"]["knowledge_version"] == 1
    knowledge = client.get(
        f"/projects/{project_id}/knowledge/pages", headers=as_user("alice")
    ).json()["data"]
    assert (knowledge["version"]["version"], knowledge["snapshot"]["terms"]) == (1, [])
    [pending] = client.get(
        f"/projects/{project_id}/knowledge/changes", headers=as_user("alice")
    ).json()["changes"]
    assert pending["id"] == added["change_id"]
    assert (pending["status"], pending["origin"]) == (
        "pending",
        f"conversation:{asked['conversation_id']}",
    )
    # … yet its teacher's question was read with it, and another member's is not.
    assert "하늘별는 sales_txn" in str(model.calls[-1])
    ask(client, project_id, as_user("bob"), "하늘별 결제 건수")
    assert "하늘별는 sales_txn" not in str(model.calls[-1])
    # Asked once more, the reply is refused: the clarification is settled.
    repeat = client.post(
        f"/projects/{project_id}/questions/{asked['id']}/reply",
        json={"option": 0},
        headers=as_user("alice"),
    )
    assert repeat.status_code == 409


def test_words_waiting_for_review_are_applied_together_as_one_version(
    client, project_id, as_user, model
):
    connected(client, project_id, as_user)
    ids = []
    for word in ("하늘별", "아이언윙"):
        model.spec = {
            "answerable": True,
            "measures": [{"metric": ROWS_METRIC, "label": "결제 건수"}],
            "assumed_terms": [
                {"term": word, "meaning": "게임", "refers": [{"table": "game_dw.sales_txn"}]}
            ],
        }
        asked = ask(client, project_id, as_user("alice"), f"{word} 결제 건수").json()
        remembered = client.post(
            f"/projects/{project_id}/questions/{asked['id']}/remember",
            json={"assumption": 0},
            headers=as_user("alice"),
        ).json()
        ids.append(remembered["knowledge_added"]["change_id"])

    applied = client.post(
        f"/projects/{project_id}/knowledge/changes/apply",
        json={"ids": ids},
        headers=as_user("alice"),
    )
    assert applied.status_code == 200
    assert {c["applied_version"] for c in applied.json()["changes"]} == {2}
    knowledge = client.get(
        f"/projects/{project_id}/knowledge/pages", headers=as_user("alice")
    ).json()["data"]
    assert knowledge["version"]["version"] == 2
    assert sorted(t["term"] for t in knowledge["snapshot"]["terms"]) == ["아이언윙", "하늘별"]


def test_a_follow_up_is_read_with_the_conversation_so_far(client, project_id, as_user, model):
    connected(client, project_id, as_user)
    model.spec = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "결제 건수"}]}
    first = ask(client, project_id, as_user("alice"), "결제 건수").json()
    client.post(
        f"/projects/{project_id}/questions",
        json={"question": "그럼 어제는?", "conversation_id": first["conversation_id"]},
        headers=as_user("alice"),
    )
    last = model.calls[-1]["messages"]
    assert last[0]["content"][0]["text"] == "결제 건수"
    assert "결제 건수" in last[1]["content"][0]["text"]  # the earlier answer, summarized


def test_a_question_reads_its_asker_s_waiting_words_alone_not_every_change_set(
    client, project_id, as_user, model, monkeypatch
):
    """rel#8: a person's pending change sets are read by their own entry (pending_by),
    not found among every change the project ever had."""
    connected(client, project_id, as_user)
    model.spec = CLARIFY
    asked = ask(client, project_id, as_user("alice"), "하늘별 결제 건수").json()
    model.spec = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "결제 건수"}]}
    client.post(
        f"/projects/{project_id}/questions/{asked['id']}/reply",
        json={"option": 0, "remember": True},
        headers=as_user("alice"),
    )
    changes = client.app.state.question_runner.changes

    def every(*_args, **_kwargs):
        raise AssertionError("a question read more change sets than its asker's")

    monkeypatch.setattr(changes, "history", every)
    monkeypatch.setattr(changes, "pending", every)
    ask(client, project_id, as_user("alice"), "하늘별 결제 건수")
    assert "하늘별는 sales_txn" in str(model.calls[-1])


def test_only_members_teach_words(client, project_id, as_user, model):
    connected(client, project_id, as_user)
    model.spec = CLARIFY
    asked = ask(client, project_id, as_user("alice"), "하늘별 결제 건수").json()
    response = client.post(
        f"/projects/{project_id}/questions/{asked['id']}/reply",
        json={"option": 0},
        headers=as_user("bob"),
    )
    assert response.status_code == 404  # bob is not a member here at all


def test_an_assumption_the_answer_made_is_remembered_once_confirmed(
    client, project_id, as_user, model
):
    connected(client, project_id, as_user)
    model.spec = {
        "answerable": True,
        "measures": [{"metric": ROWS_METRIC, "label": "결제 건수"}],
        "assumed_terms": [
            {
                "term": "하늘별",
                "meaning": "sales_txn의 게임",
                "refers": [{"table": "game_dw.sales_txn"}],
            }
        ],
    }
    asked = ask(client, project_id, as_user("alice"), "하늘별 결제 건수").json()
    remembered = client.post(
        f"/projects/{project_id}/questions/{asked['id']}/remember",
        json={"assumption": 0},
        headers=as_user("alice"),
    ).json()
    assert remembered["remembered"] == [0]
    change = remembered["knowledge_added"]["change_id"]
    assert change
    pending = client.get(f"/projects/{project_id}/knowledge/changes", headers=as_user("alice"))
    assert [c["id"] for c in pending.json()["changes"]] == [change]
    # Confirming again adds nothing.
    again = client.post(
        f"/projects/{project_id}/questions/{asked['id']}/remember",
        json={"assumption": 0},
        headers=as_user("alice"),
    ).json()
    assert again["knowledge_added"]["change_id"] == change
    pending = client.get(f"/projects/{project_id}/knowledge/changes", headers=as_user("alice"))
    assert len(pending.json()["changes"]) == 1


def test_an_answered_question_can_be_compared_with_ontop(client, project_id, as_user, model):
    connected(client, project_id, as_user)
    model.spec = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "결제 건수"}]}
    asked = ask(client, project_id, as_user("alice")).json()
    assert asked["answer"]["engine"] == "queryspec"
    assert asked["answer"]["sql_pretty"].startswith("SELECT")
    compared = client.post(
        f"/projects/{project_id}/questions/{asked['id']}/compare", headers=as_user("alice")
    )
    assert compared.status_code == 202
    # Locally there is no Ontop service; the comparison says so instead of hanging.
    question = client.get(
        f"/projects/{project_id}/questions/{asked['id']}", headers=as_user("alice")
    ).json()
    assert question["ontop"]["status"] == "failed"


def test_sql_that_writes_or_reads_beyond_the_knowledge_never_reaches_the_source(
    app, client, project_id, as_user, source_queries, scoped
):
    from core.analysis.athena import QueryFailed
    from core.query.firewall import DataScope

    client.post(
        f"/projects/{project_id}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    )
    runner = app.state.question_runner
    snapshot = runner.snapshot(project_id, "alice")
    name = ROWS_METRIC.rsplit(".", 1)[0]
    table = scoped(project_id, name)
    run = runner.sql_runner(project_id, snapshot)
    source_queries.sql.clear()
    source_queries.limits.clear()
    for sql in [f"DROP TABLE {name}", "SELECT * FROM information_schema.tables"]:
        with pytest.raises(QueryFailed):
            run(table, sql)
    kept_out = runner.sql_runner(project_id, snapshot, DataScope(tables=frozenset()))
    with pytest.raises(QueryFailed, match="볼 권한"):
        kept_out(table, f"SELECT count(*) FROM {name}")
    assert source_queries.sql == []
    run(table, f"SELECT count(*) FROM {name}")
    assert len(source_queries.sql) == 1
    # A query asked to stay within fewer bytes (a check of an answer) is stopped there.
    run(table, f"SELECT count(*) FROM {name}", max_scanned_bytes=4096)
    assert source_queries.limits == [None, 4096]


def test_every_query_a_question_runs_is_billed_to_its_answer_answered_or_stopped(
    app, client, project_id, as_user, model, source_queries
):
    """A query stopped at its cap answers nothing and is billed what Athena counted once
    it ended (66.0 GB at a 5 GB cap): the answer says what its queries were
    billed in all, not only what its answering query scanned."""
    from core.analysis.athena import QueryResult, ScanStopped

    client.post(
        f"/projects/{project_id}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    )
    model.spec = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "결제 건수"}]}
    source_queries.result = QueryResult(["n"], [["3"]], 1_000)
    asked = ask(client, project_id, as_user("alice"))
    answered = client.get(
        f"/projects/{project_id}/questions/{asked.json()['id']}", headers=as_user("alice")
    ).json()["answer"]
    assert (answered["status"], answered["scanned_bytes"], answered["billed_bytes"]) == (
        "answered", 1_000, 1_000,
    )  # fmt: skip

    def stopped(source, consume, max_scanned_bytes=None, *, stop=None):
        def query(sql):
            raise ScanStopped("쿼리가 스캔 상한을 넘어 멈췄습니다.", 5_000)

        return query

    app.state.question_runner.query_factory = stopped
    asked = ask(client, project_id, as_user("alice"))
    capped = client.get(
        f"/projects/{project_id}/questions/{asked.json()['id']}", headers=as_user("alice")
    ).json()["answer"]
    assert (capped["status"], capped["scanned_bytes"], capped["billed_bytes"]) == (
        "not_answerable", 0, 5_000,
    )  # fmt: skip


def test_a_query_asked_to_stay_within_fewer_bytes_keeps_the_question_limit_too(monkeypatch):
    from adapters.warehouse import analysis as warehouse_analysis

    asked = []
    monkeypatch.setattr(
        warehouse_analysis,
        "source_query",
        lambda source, consume, limit=None, stop=None: asked.append(limit),
    )
    capped = warehouse_analysis.capped_query(20)
    capped("source", print)
    capped("source", print, 4)
    capped("source", print, 40)
    assert asked == [20, 4, 20]


def test_owners_decide_what_of_the_data_each_member_reads(
    app, client, project_id, as_user, model, source_queries, scoped
):
    client.post(
        f"/projects/{project_id}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    )
    app.state.projects.add_member(project_id, "vera", Role.VIEWER)
    table = scoped(project_id, ROWS_METRIC.rsplit(".", 1)[0])
    members = f"/projects/{project_id}/members"

    assert client.get(members, headers=as_user("vera")).status_code == 403
    set_scope = client.put(
        f"{members}/vera/scope", json={"tables": [], "denied_columns": []}, headers=as_user("alice")
    )
    said = set_scope.json()
    assert {k: said[k] for k in ("sub", "role", "tables", "denied_columns")} == {
        "sub": "vera",
        "role": "viewer",
        "tables": [],
        "denied_columns": [],
    }
    # The owner is told what the engine makes of it: a scope of no table reads nothing.
    assert set(said["engine"].values()) == {"scope.nothing_readable"}
    assert (
        client.put(
            f"{members}/alice/scope", json={"tables": []}, headers=as_user("alice")
        ).status_code
        == 400
    )
    assert (
        client.put(
            f"{members}/nobody/scope", json={"tables": []}, headers=as_user("alice")
        ).status_code
        == 404
    )
    listed = client.get(members, headers=as_user("alice")).json()["members"]
    assert {m["sub"]: m["tables"] for m in listed} == {"alice": None, "vera": []}

    # Vera's knowledge has no table she may not read; nothing runs on it for her.
    runner = app.state.question_runner
    assert runner.snapshot(project_id, "vera").tables == []
    assert table in {t.id for t in runner.snapshot(project_id, "alice").tables}
    model.spec = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "결제 건수"}]}
    source_queries.sql.clear()
    asked = ask(client, project_id, as_user("vera"))
    question = client.get(
        f"/projects/{project_id}/questions/{asked.json()['id']}", headers=as_user("vera")
    ).json()
    assert question["status"] != "answered"
    assert source_queries.sql == []


def test_a_member_kept_to_part_of_the_data_sees_only_that_knowledge_and_no_raw_source(
    app, client, project_id, as_user, scoped
):
    source = client.post(
        f"/projects/{project_id}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    ).json()
    app.state.projects.add_member(project_id, "vera", Role.VIEWER)
    app.state.projects.add_member(project_id, "ed", Role.EDITOR)
    members = f"/projects/{project_id}/members"
    table = scoped(project_id, ROWS_METRIC.rsplit(".", 1)[0])
    catalog = f"/projects/{project_id}/sources/{source['id']}/catalog"
    assert client.get(catalog, headers=as_user("vera")).status_code == 200

    assert (
        client.put(
            f"{members}/ed/scope", json={"tables": [table]}, headers=as_user("alice")
        ).status_code
        == 400
    )
    client.put(f"{members}/vera/scope", json={"tables": [table]}, headers=as_user("alice"))

    knowledge = client.get(
        f"/projects/{project_id}/knowledge/pages", headers=as_user("vera")
    ).json()["data"]
    assert [t["id"] for t in knowledge["snapshot"]["tables"]] == [table]
    everything = client.get(
        f"/projects/{project_id}/knowledge/pages", headers=as_user("alice")
    ).json()["data"]
    assert len(everything["snapshot"]["tables"]) > 1
    assert client.get(catalog, headers=as_user("vera")).status_code == 403
    changes = f"/projects/{project_id}/knowledge/changes"
    assert client.get(changes, headers=as_user("vera")).status_code == 403
    assert client.get(changes, headers=as_user("alice")).status_code == 200


def test_a_reply_answers_its_question_alone_unless_it_is_kept(client, project_id, as_user, model):
    connected(client, project_id, as_user)
    model.spec = CLARIFY
    asked = ask(client, project_id, as_user("alice"), "하늘별 결제 건수").json()
    model.spec = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "결제 건수"}]}

    answered = client.post(
        f"/projects/{project_id}/questions/{asked['id']}/reply",
        json={"option": 0},
        headers=as_user("alice"),
    ).json()
    assert answered["status"] == "answered"
    # Read with the answer, and nothing kept: no term, no change waiting for review.
    assert "하늘별는 sales_txn" in str(model.calls[-1])
    assert answered["knowledge_added"] is None
    assert answered["applied_answer"]["term"] == "하늘별"
    changes = client.get(f"/projects/{project_id}/knowledge/changes", headers=as_user("alice"))
    assert changes.json()["changes"] == []
    ask(client, project_id, as_user("alice"), "하늘별 결제 건수")
    assert "하늘별는 sales_txn" not in str(model.calls[-1])


PROPOSING = {
    "answerable": False,
    "clarify": {
        "term": "등급 점수",
        "kind": "term",
        "reads_as": "mapping",
        "question": "등급마다 몇 점으로 셀까요?",
        "options": [
            {"label": "A 4, B 3, C 2", "meaning": "등급 점수: A 4, B 3, C 2", "refers": []},
            {"label": "A 3, B 2, C 1", "meaning": "등급 점수: A 3, B 2, C 1", "refers": []},
        ],
    },
}


def test_a_proposal_picked_is_this_conversation_s_assumption_never_kept_even_when_asked(
    client, project_id, as_user, model
):
    connected(client, project_id, as_user)
    model.spec = PROPOSING
    asked = ask(client, project_id, as_user("alice"), "등급 점수 평균").json()
    assert asked["answer"]["clarification"]["reads_as"] == "mapping"
    model.spec = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "결제 건수"}]}
    answered = client.post(
        f"/projects/{project_id}/questions/{asked['id']}/reply",
        json={"option": 0, "remember": True},
        headers=as_user("alice"),
    ).json()
    assert answered["status"] == "answered"
    assert answered["knowledge_added"] is None
    assert answered["applied_answer"]["assumption"] == {
        "offered": ["A 4, B 3, C 2", "A 3, B 2, C 1"],
        "agreed": "A 4, B 3, C 2",
    }
    sent = str(model.calls[-1])
    assert "'assumption': 'A 4, B 3, C 2'" in sent or '"assumption": "A 4, B 3, C 2"' in sent
    changes = client.get(f"/projects/{project_id}/knowledge/changes", headers=as_user("alice"))
    assert changes.json()["changes"] == []
    # A later question of the conversation is read with it; another conversation is not.
    client.post(
        f"/projects/{project_id}/questions",
        json={"question": "그럼 지난주는?", "conversation_id": asked["conversation_id"]},
        headers=as_user("alice"),
    )
    assert "A 4, B 3, C 2" in str(model.calls[-1])
    ask(client, project_id, as_user("alice"), "결제 건수")
    assert "A 4, B 3, C 2" not in str(model.calls[-1])


def test_answers_about_one_word_add_up_and_are_not_asked_again(client, project_id, as_user, model):
    connected(client, project_id, as_user)
    model.spec = CLARIFY
    first = ask(client, project_id, as_user("alice"), "하늘별 결제 건수").json()
    # Asked back once more about the same word, narrowing it.
    model.spec = {
        "answerable": False,
        "clarify": {
            "term": "하늘별",
            "kind": "choice",
            "question": "어느 기록 기준인가요?",
            "options": [
                {"label": "가장 최근", "meaning": "가장 최근 기록 기준", "refers": []},
                {"label": "처음", "meaning": "처음 기록 기준", "refers": []},
            ],
        },
    }
    second = client.post(
        f"/projects/{project_id}/questions/{first['id']}/reply",
        json={"option": 0},
        headers=as_user("alice"),
    ).json()
    assert second["status"] == "needs_clarification"
    model.spec = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "결제 건수"}]}
    third = client.post(
        f"/projects/{project_id}/questions/{second['id']}/reply",
        json={"option": 0},
        headers=as_user("alice"),
    ).json()

    assert third["status"] == "answered"
    # Read with both answers, and told they were given: the first is not lost to the second.
    request = str(model.calls[-1])
    assert "하늘별는 sales_txn 테이블의 게임이다. · 가장 최근 기록 기준" in request
    assert '"answered"' in request
    # What this reply itself said is what it shows.
    assert third["applied_answer"]["meaning"] == "가장 최근 기록 기준"


def by_tool(model, **answers):
    """The fake model answering each tool (record_query, record_sql) its own way.

    The later paths ask the model on threads of their own, and the answer travels through
    the one shared `model.spec`: setting it and answering are one step under a lock, or a
    path is answered with another's tool input (2026-12-04: Ontop handed record_sql's)."""
    plain = model.answering
    lock = threading.Lock()

    def converse(**request):
        with lock:
            model.spec = answers[request["toolConfig"]["tools"][0]["toolSpec"]["name"]]
            return plain(**request)

    model.converse = converse


def test_a_question_the_spec_cannot_say_is_answered_by_sql_the_model_writes_within_scope(
    app, client, project_id, as_user, model, source_queries, scoped
):
    from core.analysis.athena import QueryResult

    connected(client, project_id, as_user)
    table = ROWS_METRIC.rsplit(".", 1)[0]
    by_tool(
        model,
        record_query={"answerable": False, "reason": "표현 못 함", "unsupported": "재집계"},
        record_sql={"answerable": True, "sql": f'SELECT count(*) AS "건수" FROM {table}'},
    )
    source_queries.result = QueryResult(["건수"], [["3"]], 0)
    answered = ask(client, project_id, as_user("alice")).json()
    table = scoped(project_id, table)

    assert answered["status"] == "answered"
    assert (answered["answer"]["engine"], answered["answer"]["rows"]) == ("direct", [["3"]])
    [fell] = answered["answer"]["fallthrough"]
    assert (fell["engine"], fell["kind"], fell["shape"]) == ("queryspec", "shape", "재집계")

    # A member kept from that table: the SQL the model writes is refused before it runs.
    app.state.projects.add_member(project_id, "vera", Role.VIEWER)
    other = next(t for t in app.state.question_runner.snapshot(project_id).tables if t.id != table)
    client.put(
        f"/projects/{project_id}/members/vera/scope",
        json={"tables": [other.id]},
        headers=as_user("alice"),
    )
    source_queries.sql.clear()
    refused = ask(client, project_id, as_user("vera")).json()
    assert refused["status"] != "answered" and source_queries.sql == []
    assert [f["engine"] for f in refused["answer"]["fallthrough"]] == ["queryspec", "direct"]


def test_sql_a_later_path_writes_reads_one_row_past_those_shown_and_is_cut_to_them(
    client, project_id, as_user, model, source_queries
):
    from core.analysis.athena import QueryResult
    from core.query.row_cap import at_most
    from core.query.spec import ROWS_SHOWN

    connected(client, project_id, as_user)
    table = ROWS_METRIC.rsplit(".", 1)[0]
    by_tool(
        model,
        record_query={"answerable": False, "reason": "표현 못 함", "unsupported": "재집계"},
        record_sql={"answerable": True, "sql": f'SELECT guid AS "유저" FROM {table} ORDER BY 1'},
    )
    source_queries.result = QueryResult(["유저"], [[str(i)] for i in range(ROWS_SHOWN + 1)], 0)
    source_queries.sql.clear()
    answered = ask(client, project_id, as_user("alice")).json()

    # The rows past those shown counted after: the same SQL without its cap or order.
    assert source_queries.sql[-2].endswith(f"ORDER BY 1\nLIMIT {ROWS_SHOWN + 1}")
    assert source_queries.sql[-1] == (
        f'SELECT COUNT(*) AS row_count FROM (SELECT guid AS "유저" FROM {table}) AS counted_rows'
    )
    assert answered["answer"]["engine"] == "direct"
    # The SQL shown is the SQL that ran: copied and run again, it reads the same rows.
    assert answered["answer"]["sql"].endswith(f"LIMIT {ROWS_SHOWN + 1}")
    assert at_most(answered["answer"]["sql"], ROWS_SHOWN + 1) == answered["answer"]["sql"]
    assert len(answered["answer"]["rows"]) == ROWS_SHOWN
    # The count read back is not a number past those shown: said as more than shown.
    codes = [n["code"] for n in answered["answer"]["notes"]]
    assert "answer.truncated" in codes and "answer.rows_uncounted" in codes
    assert "total_rows" not in answered["answer"]
    # Each note is served with its values and its words, not its code alone (a reader
    # keeping the code alone reads no text note's words: BIRD-Interact s2d's harness).
    truncated = next(n for n in answered["answer"]["notes"] if n["code"] == "answer.truncated")
    assert truncated["params"] and truncated["text"].strip()
    assert all("params" in n and "text" in n for n in answered["answer"]["notes"])


def test_a_question_no_longer_running_is_not_answered_again(
    app, client, project_id, as_user, model, source_queries
):
    connected(client, project_id, as_user)
    model.spec = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "결제 건수"}]}
    asked = ask(client, project_id, as_user("alice")).json()
    assert asked["status"] == "answered"
    calls, queries = len(model.calls), len(source_queries.sql)

    # Delivered again (an async invoke is at least once), or after its deadline failed it.
    got = app.state.question_runner.run({"project_id": project_id, "question_id": asked["id"]})

    assert got == {"status": "answered"}
    assert (len(model.calls), len(source_queries.sql)) == (calls, queries)


def test_an_answer_that_cannot_be_stored_leaves_the_question_failed_not_running(
    app, client, project_id, as_user, model, monkeypatch
):
    connected(client, project_id, as_user)
    model.spec = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "결제 건수"}]}
    questions = app.state.questions
    put = questions.put

    def refused(question):
        if question.status == "answered":
            raise RuntimeError("item too large")
        put(question)

    monkeypatch.setattr(questions, "put", refused)
    asked = ask(client, project_id, as_user("alice")).json()
    monkeypatch.setattr(questions, "put", put)

    stored = client.get(
        f"/projects/{project_id}/questions/{asked['id']}", headers=as_user("alice")
    ).json()
    assert stored["status"] == "failed" and stored["answer"] is None
    assert "item too large" in stored["error"]


def test_an_evaluation_scores_each_path_and_the_cascade_from_them(
    app, client, project_id, as_user, model, source_queries
):
    from application.questions.evaluation import EvalCase, evaluate
    from core.analysis.athena import QueryResult
    from core.query.path import PathAnswer

    connected(client, project_id, as_user)
    model.spec = {"answerable": False, "reason": "표현 못 함", "unsupported": "재집계"}
    source_queries.result = QueryResult(["n"], [["3"]], 0)
    report = evaluate(
        app.state.question_starter._runner,
        project_id,
        [EvalCase(id="c", question="재집계", gold_sql="SELECT count(*) FROM game_dw.sales_txn")],
        workers=1,
        ontop=lambda *_: PathAnswer(status="failed", message="번역 실패"),
        direct=lambda *_: PathAnswer(status="answered", columns=["건수"], rows=[["3"]]),
    )
    [case] = report.cases
    assert (case.match, case.ontop.match, case.direct.match) == (False, False, True)
    assert (case.cascade_engine, case.cascade_match) == ("direct", True)
    assert case.fallthrough[0].shape == "재집계"
    # The QuerySpec path's status beside how the cascade the person sees ended, in the
    # report as written.
    assert case.status != "answered"
    assert (case.final_status, case.final_engine) == ("answered", "direct")
    written = case.model_dump(mode="json")
    assert (written["final_status"], written["final_engine"]) == ("answered", "direct")
    assert (report.matched, report.direct_matched, report.cascade_matched) == (0, 1, 1)
    assert report.by_path == {"direct": {"answered": 1, "matched": 1}}


def test_an_evaluation_lists_questions_without_gold_and_says_whose_gold_it_scores(
    app, client, project_id, as_user, model, source_queries
):
    from application.questions.evaluation import EvalCase, evaluate
    from core.analysis.athena import QueryResult
    from core.query.path import PathAnswer

    connected(client, project_id, as_user)
    # Refused for a column it names, which the catalog lacks (catalog_lacks): final.
    model.spec = {
        "answerable": False,
        "reason": "환불 사유 컬럼이 없습니다.",
        "refused_for": "data",
        "lacks": ["game_dw.sales_txn.refund_reason"],
    }
    source_queries.result = QueryResult(["n"], [["3"]], 0)
    gold = "SELECT count(*) FROM game_dw.sales_txn"
    report = evaluate(
        app.state.question_starter._runner,
        project_id,
        [
            EvalCase(id="a", question="환불 사유별 건수", gold_sql=gold, gold_by="customer"),
            EvalCase(id="b", question="아직 정답이 없는 질문"),
        ],
        workers=1,
        direct=lambda *_: PathAnswer(status="answered", columns=["n"], rows=[["3"]]),
    )
    answered, pending = report.cases
    assert pending.status == "no_gold" and report.scored == 1
    assert report.gold_by == {"customer": 1}
    # What the knowledge does not hold goes to no later path, in the cascade as it is asked.
    assert (answered.status, answered.cascade_engine, answered.cascade_match) == (
        "not_answerable",
        "queryspec",
        False,
    )
    assert (answered.final_status, answered.final_engine) == ("not_answerable", "")
    assert report.by_path == {"queryspec": {"answered": 0, "matched": 0}}


def test_the_questions_passed_on_are_gathered_by_the_shape_the_spec_could_not_say(
    app, client, project_id, as_user, model, source_queries
):
    from core.analysis.athena import QueryResult

    connected(client, project_id, as_user)
    table = ROWS_METRIC.rsplit(".", 1)[0]
    source_queries.result = QueryResult(["건수"], [["3"]], 0)
    for shape in ("재집계", "재집계", "첫 번째 고르기"):
        by_tool(
            model,
            record_query={"answerable": False, "reason": "못 함", "unsupported": shape},
            record_sql={"answerable": True, "sql": f'SELECT count(*) AS "건수" FROM {table}'},
        )
        ask(client, project_id, as_user("alice"), f"{shape} 질문")
    model.converse = model.answering
    model.spec = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "건수"}]}
    ask(client, project_id, as_user("alice"))

    found = client.get(f"/projects/{project_id}/fallthroughs", headers=as_user("alice")).json()
    assert (found["asked"], found["passed_on"]) == (4, 3)
    first, second = found["groups"]
    assert (first["name"], first["count"], first["answered_by"]) == ("재집계", 2, {"direct": 2})
    assert second["name"] == "첫 번째 고르기"
    assert first["examples"][0]["question"] == "재집계 질문"

    app.state.projects.add_member(project_id, "vera", Role.VIEWER)
    assert (
        client.get(f"/projects/{project_id}/fallthroughs", headers=as_user("vera")).status_code
        == 403
    )


def cases_read(model, verdict="usable"):
    """The fake model reading every confirmed case listed for a question `verdict`
    (core.query.relevant_cases), whatever else it answers; that reading is none of
    `model.questions`. Its usage is its own (1000 tokens in, every other call 1)."""
    import json

    from core.query.relevant_cases import TOOL

    plain = model.converse

    def converse(**request):
        if request.get("toolConfig", {}).get("toolChoice", {}).get("tool", {}).get("name") != TOOL:
            return plain(**request)
        model.read.append(request)
        listed = json.loads(request["messages"][-1]["content"][0]["text"])["cases"]
        said = [{"id": c["id"], "why": "the same count", "verdict": verdict} for c in listed]
        use = {"toolUse": {"name": TOOL, "input": {"cases": said}}}
        return {
            "output": {"message": {"content": [use]}},
            "usage": {"inputTokens": 1000, "outputTokens": 1},
        }

    model.read = []
    model.converse = converse


def searched_cases(app):
    """The knowledge index in memory, as deployed: the question runner searches it, and a
    confirmed case is prepared at once (the worker's verified_prepare, run inline) in the
    project's language. One meaning for the questions about repurchases, one for others."""
    from application.artifacts import InMemoryArtifactStore
    from application.knowledge.knowledge_search import KnowledgeSearch
    from application.questions.verified_examples import ExampleIndex, prepare_case
    from application.search.search_index import InMemorySearchIndex

    def embed(text: str, purpose: str) -> list[float]:
        return [1.0, 0.0] if "재구매" in text else [0.0, 1.0]

    memory = InMemorySearchIndex(2)
    runner = app.state.question_runner
    runner.knowledge_search = KnowledgeSearch(
        InMemoryArtifactStore(), memory.index(), embed, "nova-test"
    )
    app.state.case_index = ExampleIndex(memory.index(), embed)
    app.state.prepare_case = lambda project, case: prepare_case(
        runner.verified, app.state.case_index, project, case, runner._whole(project), ("ko",), None
    )
    return memory


def test_an_answer_an_editor_confirms_becomes_an_example_for_questions_alike(
    app, client, project_id, as_user, model, source_queries
):
    from application.search.search_index import KNOWLEDGE
    from core.analysis.athena import QueryResult

    connected(client, project_id, as_user)
    memory = searched_cases(app)
    table = ROWS_METRIC.rsplit(".", 1)[0]
    sql = f'SELECT count(*) AS "건수" FROM {table}'
    by_tool(
        model,
        record_query={"answerable": False, "reason": "못 함", "unsupported": "재집계"},
        record_sql={"answerable": True, "sql": sql},
    )
    source_queries.result = QueryResult(["건수"], [["3"]], 0)
    first = ask(client, project_id, as_user("alice"), "게임별 재구매 플레이어 비율").json()
    verify = f"/projects/{project_id}/questions/{first['id']}/verify"

    app.state.projects.add_member(project_id, "vera", Role.VIEWER)
    assert client.post(verify, headers=as_user("vera")).status_code == 403
    confirmed = client.post(verify, headers=as_user("alice")).json()
    assert confirmed["verified_id"]
    [kept] = client.get(f"/projects/{project_id}/verified", headers=as_user("alice")).json()[
        "verified"
    ]
    assert (kept["question"], kept["tables"], kept["engine"]) == (
        "게임별 재구매 플레이어 비율",
        [table],
        "direct",
    )

    # A question alike is written with it as an example, once the question's model reads
    # it usable for it; one unlike is not. A later path's SQL answered it: its SQL is the
    # example, no spec shown to the QuerySpec's writer.
    cases_read(model)
    ask(client, project_id, as_user("alice"), "게임별 재구매 플레이어 비율 알려줘")
    assert '"examples"' in model.questions[-1] and "재구매" in model.questions[-1]
    assert not any('"worked_examples"' in q for q in model.questions)
    assert len(model.read) == 1
    ask(client, project_id, as_user("alice"), "전혀 다른 물음")
    assert '"examples"' not in model.questions[-1]
    # Read as another calculation, it is not shown.
    cases_read(model, "unrelated")
    ask(client, project_id, as_user("alice"), "게임별 재구매 플레이어 비율 알려줘")
    assert model.read and '"examples"' not in model.questions[-1]

    # Taken away: the case, then its records.
    assert memory.items[KNOWLEDGE]
    client.delete(f"/projects/{project_id}/verified/{kept['id']}", headers=as_user("alice"))
    assert (
        client.get(f"/projects/{project_id}/verified", headers=as_user("alice")).json()["verified"]
        == []
    )
    assert memory.items[KNOWLEDGE] == {}
    ask(client, project_id, as_user("alice"), "게임별 재구매 플레이어 비율 알려줘")
    assert '"examples"' not in model.questions[-1]


def test_a_confirmed_queryspec_answer_is_shown_to_a_question_alike_s_writer_as_its_spec(
    app, client, project_id, as_user, model, source_queries
):
    import json

    from core.analysis.athena import QueryResult

    connected(client, project_id, as_user)
    searched_cases(app)
    model.converse = model.answering
    model.spec = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "건수"}]}
    source_queries.result = QueryResult(["건수"], [["3"]], 0)
    first = ask(client, project_id, as_user("alice"), "재구매 건수").json()
    assert first["answer"]["engine"] == "queryspec"
    client.post(f"/projects/{project_id}/questions/{first['id']}/verify", headers=as_user("alice"))
    [kept] = app.state.question_runner.verified.list(project_id)
    assert kept.spec is not None and kept.written is not None and kept.compiled_sql
    # The documents' definitions it was read with, recorded and kept (none defines its words).
    assert kept.document_definitions == {}
    # Never served: the spec, how it compiled, its words and records.
    [listed] = client.get(f"/projects/{project_id}/verified", headers=as_user("alice")).json()[
        "verified"
    ]
    assert not {"spec", "written", "compiled_sql", "texts", "indexed"} & listed.keys()

    model.questions.clear()
    cases_read(model)
    asked = ask(client, project_id, as_user("alice"), "재구매 건수 알려줘").json()
    [shown] = [json.loads(q) for q in model.questions if '"worked_examples"' in q]
    # Its reading is billed with the question.
    assert len(model.read) == 1 and asked["answer"]["tokens"]["input"] >= 1000
    [one] = shown["worked_examples"]["examples"]
    assert one["question"] == "재구매 건수" and one["spec"]["measures"][0]["label"] == "건수"
    assert "sql" not in json.dumps(one)

    # The documents' definitions unread: no case holds, the question is written without.
    def unread(project: str):
        raise RuntimeError("registry down")

    runner = app.state.question_runner
    runner.definitions, runner._definitions_read = unread, {}
    model.questions.clear()
    ask(client, project_id, as_user("alice"), "재구매 건수 알려줘")
    assert model.questions and not any('"worked_examples"' in q for q in model.questions)


def test_a_reading_of_its_cases_past_the_pick_s_time_is_never_read_and_billed_to_it(
    app, client, project_id, as_user, model, source_queries, monkeypatch, caplog
):
    """The model reading a question's confirmed cases answers past the pick's time
    (verified_examples.PICK_S): its writer is written without them, never waiting for
    the reading, and what the reading spent is the question's once it ends, kept on its
    answer (QuestionRunner._billed_late; 2026-12-10 review §5)."""
    import time

    from application.questions import verified_examples
    from core.analysis.athena import QueryResult
    from core.query.relevant_cases import TOOL

    connected(client, project_id, as_user)
    searched_cases(app)
    model.converse = model.answering
    model.spec = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "건수"}]}
    source_queries.result = QueryResult(["건수"], [["3"]], 0)
    first = ask(client, project_id, as_user("alice"), "재구매 건수").json()
    client.post(f"/projects/{project_id}/questions/{first['id']}/verify", headers=as_user("alice"))
    cases_read(model)
    reading = model.converse

    def slow(**request):
        if request.get("toolConfig", {}).get("toolChoice", {}).get("tool", {}).get("name") == TOOL:
            time.sleep(0.6)
        return reading(**request)

    model.converse = slow
    monkeypatch.setattr(verified_examples, "PICK_S", 0.2)
    model.questions.clear()
    with caplog.at_level("INFO"):
        asked = ask(client, project_id, as_user("alice"), "재구매 건수 알려줘").json()
    assert model.questions and not any('"worked_examples"' in q for q in model.questions)
    # The reading ended after the answer was kept, and was waited for: its 1000 tokens in.
    assert len(model.read) == 1
    stored = app.state.question_runner.questions.get(project_id, asked["id"])
    assert stored is not None and stored.answer is not None
    assert stored.answer.tokens["input"] >= 1000
    assert f"question.late_tokens question={asked['id']}" in caplog.text


def test_an_answer_kept_before_its_definitions_were_recorded_holds_once_asked_again(
    app, client, project_id, as_user, model, source_queries
):
    """An answer stored before it kept the documents' definitions it was read with: its case
    keeps none and is shown to no question, and confirming it again changes nothing (never
    given the definitions held now). Its question asked again is read with the definitions
    as they are now, and that new answer confirmed is a case of its own, shown to a question
    alike (2026-12-10 review §4)."""
    import json

    from application.questions.question_store import update
    from core.analysis.athena import QueryResult

    connected(client, project_id, as_user)
    searched_cases(app)
    model.converse = model.answering
    model.spec = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "건수"}]}
    source_queries.result = QueryResult(["건수"], [["3"]], 0)
    runner = app.state.question_runner
    first = ask(client, project_id, as_user("alice"), "재구매 건수").json()

    def unrecorded(q):
        assert q.answer is not None
        return q.model_copy(
            update={"answer": q.answer.model_copy(update={"document_definitions": None})}
        )

    update(runner.questions, project_id, first["id"], unrecorded)
    verify = f"/projects/{project_id}/questions/{first['id']}/verify"
    client.post(verify, headers=as_user("alice"))
    client.post(verify, headers=as_user("alice"))
    [legacy] = runner.verified.list(project_id)
    assert legacy.document_definitions is None
    cases_read(model)
    model.questions.clear()
    ask(client, project_id, as_user("alice"), "재구매 건수 알려줘")
    assert model.questions and not any('"worked_examples"' in q for q in model.questions)

    again = ask(client, project_id, as_user("alice"), "재구매 건수").json()
    confirmed = client.post(
        f"/projects/{project_id}/questions/{again['id']}/verify", headers=as_user("alice")
    ).json()
    cases = {c.id: c for c in runner.verified.list(project_id)}
    assert set(cases) == {legacy.id, confirmed["verified_id"]}
    assert cases[confirmed["verified_id"]].document_definitions == {}
    assert cases[legacy.id].document_definitions is None
    model.questions.clear()
    ask(client, project_id, as_user("alice"), "재구매 건수 알려줘")
    [shown] = [json.loads(q) for q in model.questions if '"worked_examples"' in q]
    assert [e["question"] for e in shown["worked_examples"]["examples"]] == ["재구매 건수"]


def test_a_confirmed_answer_is_kept_as_a_reference_case_expecting_the_values_it_gave(
    app, client, project_id, as_user, model, source_queries
):
    from core.analysis.athena import QueryResult

    connected(client, project_id, as_user)
    table = ROWS_METRIC.rsplit(".", 1)[0]
    sql = f'SELECT count(*) AS "건수" FROM {table}'
    by_tool(
        model,
        record_query={"answerable": False, "reason": "못 함", "unsupported": "재집계"},
        record_sql={"answerable": True, "sql": sql},
    )
    source_queries.result = QueryResult(["건수"], [["1250"]], 0)
    first = ask(client, project_id, as_user("alice"), "전체 건수").json()
    root = f"/projects/{project_id}"
    client.post(f"{root}/questions/{first['id']}/verify", headers=as_user("alice"))

    listed = client.get(f"{root}/evaluations/cases", headers=as_user("alice")).json()
    [case] = listed["cases"]
    assert (case["origin_question"], case["reference_source"], case["observed_outcome"]) == (
        first["id"],
        "existing_answer",
        "correct",
    )
    assert case["as_of"] and case["tables"] == [table]
    status, number = case["checks"]
    assert (status["kind"], status["value"]) == ("status", "answered")
    assert (number["kind"], number["minimum"], number["maximum"]) == ("number", 1250, 1250)
    assert number["tolerance"] == 0.125
    assert listed["unpaired"] == []
    verified = client.get(f"{root}/verified", headers=as_user("alice")).json()
    assert verified["unpaired"] == []

    # Confirming again keeps no second case.
    client.post(f"{root}/questions/{first['id']}/verify", headers=as_user("alice"))
    assert (
        len(client.get(f"{root}/evaluations/cases", headers=as_user("alice")).json()["cases"]) == 1
    )

    # Either half taken away: the other says it has no pair.
    client.delete(f"{root}/verified/{verified['verified'][0]['id']}", headers=as_user("alice"))
    listed = client.get(f"{root}/evaluations/cases", headers=as_user("alice")).json()
    assert listed["unpaired"] == [case["id"]]


def test_a_member_kept_to_part_of_the_data_confirms_the_example_alone(
    app, client, project_id, as_user, model, source_queries
):
    from core.analysis.athena import QueryResult
    from core.query.firewall import DataScope

    connected(client, project_id, as_user)
    table = ROWS_METRIC.rsplit(".", 1)[0]
    model.converse = model.answering
    model.spec = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "건수"}]}
    source_queries.result = QueryResult(["건수"], [["3"]], 0)
    first = ask(client, project_id, as_user("alice"), "전체 건수").json()
    assert first["answer"]["sql"]
    app.state.projects.add_member(project_id, "edna", Role.EDITOR)
    app.state.projects.set_scope(project_id, "edna", DataScope(tables=frozenset({table})))
    verify = f"/projects/{project_id}/questions/{first['id']}/verify"
    assert client.post(verify, headers=as_user("edna")).status_code == 200
    assert app.state.questions.get(project_id, first["id"]).verified_id
    assert app.state.evaluations.cases(project_id) == []
    # One who reads all the data confirming it again keeps the case.
    client.post(verify, headers=as_user("alice"))
    [case] = app.state.evaluations.cases(project_id)
    assert case.origin_question == first["id"]


def test_ontop_is_asked_about_the_questions_own_project(
    app, client, project_id, as_user, model, source_queries
):
    from core.analysis.athena import QueryResult

    connected(client, project_id, as_user)
    table = ROWS_METRIC.rsplit(".", 1)[0]
    asked = []

    def translate(project, version, sparql):
        asked.append((project, version, sparql))
        return {"sql": f'SELECT count(*) AS "건수" FROM {table}'}

    app.state.question_runner.translate = translate
    by_tool(
        model,
        record_query={"answerable": False, "reason": "못 함", "unsupported": "재집계"},
        record_sparql={"answerable": True, "sparql": "SELECT ?x WHERE { ?x a ?c }"},
        record_sql={"answerable": True, "sql": "SELECT 1"},
    )
    source_queries.result = QueryResult(["건수"], [["3"]], 0)
    answered = ask(client, project_id, as_user("alice")).json()
    version = app.state.question_runner.snapshot(project_id).version
    assert asked == [(project_id, version, "SELECT ?x WHERE { ?x a ?c }")]
    assert (answered["answer"]["engine"], answered["answer"]["source"]) == (
        "ontop",
        "SELECT ?x WHERE { ?x a ?c }",
    )


def test_a_plan_crash_is_kept_counted_and_ontop_asked_after_it(
    app, client, project_id, as_user, model, source_queries, monkeypatch
):
    """The plan alone compiles; its crash ends the QuerySpec path,
    coded plan.crash, the record stored with the question, and Ontop asked after it. A
    later path answering well must not hide the crash: it is counted in the fall-throughs."""
    from core.analysis.athena import QueryResult
    from core.query.plan import check

    connected(client, project_id, as_user)
    table = ROWS_METRIC.rsplit(".", 1)[0]
    monkeypatch.setattr(check, "unconsumed", lambda plan, spec: ["parts"])
    asked = []
    app.state.question_runner.translate = lambda *args: (
        asked.append(args) or {"sql": f'SELECT count(*) AS "건수" FROM {table}'}
    )
    by_tool(
        model,
        record_query={"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "건수"}]},
        record_sparql={"answerable": True, "sparql": "SELECT ?x WHERE { ?x a ?c }"},
        record_sql={"answerable": True, "sql": "SELECT 1"},
    )
    source_queries.result = QueryResult(["건수"], [["3"]], 0)
    answered = ask(client, project_id, as_user("alice")).json()
    assert asked and answered["answer"]["engine"] == "ontop"
    [crashed, *_] = answered["answer"]["fallthrough"]
    assert (crashed["engine"], crashed["kind"], crashed["code"]) == (
        "queryspec",
        "compile",
        "plan.crash",
    )
    # The record is stored with the question, never served.
    assert "plan_crash" not in answered["answer"]
    kept = app.state.question_runner.questions.get(project_id, answered["id"])
    assert kept.answer.plan_crash is not None
    assert kept.answer.plan_crash.error.startswith("PlanBug")
    found = client.get(f"/projects/{project_id}/fallthroughs", headers=as_user("alice")).json()
    [group] = found["groups"]
    assert (group["code"], group["answered_by"]) == ("plan.crash", {"ontop": 1})


def test_a_date_picked_among_no_row_sends_the_spec_back_through_ask(
    app, client, project_id, as_user, model, monkeypatch
):
    """An answer of 0s where the date picked matched no row: the plan's point check
    runs when the answer says nothing, and a date of no row sends the spec back once
    with the conditions that chose none."""
    sys.path.insert(0, str(Path(__file__).parents[3] / "core" / "tests"))
    try:
        from test_query_release_1_2 import MEMBER_ROWS, MEMBERS_SHOP, _after_first
        from test_query_semantics import on_duck
    finally:
        sys.path.pop(0)

    connected(client, project_id, as_user)
    runner = app.state.question_runner
    [source] = runner.sources.list(project_id)
    known = MEMBERS_SHOP.model_copy(
        update={
            "project_id": project_id,
            "tables": [t.model_copy(update={"source_id": source.id}) for t in MEMBERS_SHOP.tables],
        }
    )
    monkeypatch.setattr(runner, "snapshot", lambda *_a, **_k: known)
    duck = on_duck(known, MEMBER_ROWS)
    ran: list[str] = []

    def queries(source, consume, max_scanned_bytes=None, *, stop=None):
        return lambda sql: ran.append(sql) or duck("", sql)

    runner.query_factory = queries
    written = [_after_first("promotion"), _after_first("promo")]
    plain = type(model).converse.__get__(model)

    def converse(**request):
        if request["toolConfig"]["tools"][0]["toolSpec"]["name"] == "record_query":
            model.spec = written.pop(0) if len(written) > 1 else written[0]
        return plain(**request)

    model.converse = converse
    # The question names the kind its first spec keeps, as its core twin does
    # (test_query_release_1_2): a value nothing said is sent back first (untold_values).
    answered = ask(client, project_id, as_user("alice"), "promotion 이벤트 뒤 7일 안의 주문").json()
    assert answered["status"] == "answered" and answered["answer"]["rows"] == [["2"]]
    assert "answer.retried_picked_none" in [n["code"] for n in answered["answer"]["notes"]]
    # The retry was told why: the conditions the date was picked by chose no row.
    assert any("kind = promotion인 행이 없어" in q for q in model.questions)
    # The check ran between the two answers' queries, counting the rows that hold it.
    assert any("count(*)" in sql.lower() and "LIMIT 1" in sql for sql in ran)


def test_a_greeting_is_replied_to_not_failed(client, project_id, as_user, model):
    connected(client, project_id, as_user)
    model.spec = {
        "answerable": False,
        "chat": "안녕하세요. 이 프로젝트의 데이터에 대해 물어보세요.",
    }
    # A greeting is the model's to reply to (its spec's chat): no list of words is.
    replied = ask(client, project_id, as_user("alice"), "오늘 기분 어때?").json()
    assert (replied["status"], replied["answer"]["message"]) == (
        "chat",
        "안녕하세요. 이 프로젝트의 데이터에 대해 물어보세요.",
    )
    assert replied["answer"]["fallthrough"] == []


def test_a_probe_asks_a_question_for_each_shape_and_says_which_held(
    app, client, project_id, as_user, model
):
    from application.questions.probe import probe
    from core.query.shapes import SHAPES

    connected(client, project_id, as_user)
    by_tool(
        model,
        record_probes={
            "probes": [
                {"shape": "total", "question": "결제 건수"},
                {"shape": "funnel", "question": "단계별 전환"},
                {"shape": "no_such_shape", "question": "무시"},
            ]
        },
        record_query={"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "건수"}]},
    )
    report = probe(app.state.question_runner, project_id, workers=1)
    by_shape = {s.shape: s for s in report.shapes}
    assert len(report.shapes) == len(SHAPES) and "no_such_shape" not in by_shape
    assert (by_shape["total"].outcome, by_shape["total"].question) == ("held", "결제 건수")
    assert by_shape["retention"].outcome == "none"
    assert report.asked == 2


def test_a_table_with_no_dated_partition_is_read_with_its_newest_day_measured_once(
    app, client, project_id, as_user, model, source_queries
):
    from core.analysis.athena import QueryResult

    connected(client, project_id, as_user)
    runner = app.state.question_runner
    snapshot = runner.snapshot(project_id)
    table = sales(snapshot)
    undated = table.model_copy(
        update={
            "latest_partition": {},
            "columns": [
                *table.columns,
                type(table.columns[0])(name="paid_on", type="date", role="time"),
            ],
        }
    )
    # The measured days are kept beside the version: asked once.
    runner.snapshot = lambda *_a, **_k: snapshot.model_copy(update={"tables": [undated]})
    source_queries.result = QueryResult(["newest", "earliest"], [["2024-11-26", "2024-01-03"]], 0)
    source_queries.sql.clear()
    read = runner.with_newest(project_id, runner.snapshot(project_id))
    assert read.tables[0].newest_date == "2024-11-26"
    # Its oldest day in the same read: what a calendar of its periods begins at (§2.3).
    assert read.tables[0].earliest_date == "2024-01-03"
    [measured] = [sql.lower() for sql in source_queries.sql if "max(" in sql.lower()]
    assert "min(" in measured
    source_queries.sql.clear()
    assert runner.with_newest(project_id, runner.snapshot(project_id)).tables[0].newest_date
    assert source_queries.sql == []


def test_a_time_column_no_row_of_which_reads_as_a_day_leaves_the_table_unmeasured(
    app, client, project_id, as_user, model, source_queries
):
    """A year written as 2016 reads as no day: measured by it, a film table was said empty
    on every evaluation day, and every question joining it refused."""
    from datetime import date

    from application.questions.newest_data import _measured_as_of
    from core.analysis.athena import QueryResult

    connected(client, project_id, as_user)
    runner = app.state.question_runner
    snapshot = runner.snapshot(project_id)
    table = sales(snapshot)
    yearly = table.model_copy(
        update={
            "latest_partition": {},
            "temporal_partition_keys": [],
            "columns": [
                *table.columns,
                type(table.columns[0])(name="release_year", type="bigint", role="time"),
            ],
        }
    )
    runner.snapshot = lambda *_a, **_k: snapshot.model_copy(update={"tables": [yearly]})
    source_queries.result = QueryResult(["newest", "earliest", "dated"], [[None, None, 0]], 10)
    source_queries.sql.clear()
    measured = runner._measure_newest(project_id, {yearly.id}, {yearly.id: 10})
    assert measured[yearly.id] == {}
    [sql] = [s.lower() for s in source_queries.sql if "max(" in s.lower()]
    assert "count(" in sql and "where" not in sql
    seen = _measured_as_of(runner.snapshot(project_id), measured, date(2026, 11, 15))
    assert seen._data_availability[yearly.id]["state"] == "known"
    # Rows read as days, none by then: empty by then, as before.
    source_queries.result = QueryResult(["newest", "earliest", "dated"], [[None, None, 812]], 10)
    measured = runner._measure_newest(project_id, {yearly.id}, {yearly.id: 10})
    seen = _measured_as_of(runner.snapshot(project_id), measured, date(2026, 11, 15))
    assert seen._data_availability[yearly.id]["state"] == "empty"


def test_an_answer_carries_what_the_documents_say_and_stands_without_it(
    app, client, project_id, as_user, model, source_queries
):
    from application.questions.evidence import with_evidence
    from core.documents.evidence import DocumentEvidence, EvidenceRead

    connected(client, project_id, as_user)
    model.spec = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "결제 건수"}]}
    said = DocumentEvidence(
        document_id="d1",
        document="운영 정책.pdf",
        kind="definition",
        text="결제 건수는 거래 ID 기준이다.",
        quote="결제 건수는 거래 ID",
        segment=2,
        about="결제 건수",
    )
    asked = []

    def read(project, snapshot, spec):
        asked.append([m.label for m in spec.measures])
        return EvidenceRead(found=[said])

    runner = app.state.question_starter._runner
    runner.evidence = with_evidence(read)
    found = ask(client, project_id, as_user("alice")).json()
    assert found["status"] == "answered" and asked == [["결제 건수"]]
    assert found["answer"]["evidence"] == [said.model_dump()]
    partial = "documents.evidence_partial"
    assert partial not in [n["code"] for n in found["answer"]["notes"]]

    def broken(project, snapshot, spec):
        raise TimeoutError("graph unreachable")

    runner.evidence = with_evidence(broken)
    kept = ask(client, project_id, as_user("alice")).json()
    assert (kept["status"], kept["answer"]["evidence"]) == ("answered", [])
    # A read that failed or timed out is not silent: the answer says its evidence may be
    # partial.
    assert partial in [n["code"] for n in kept["answer"]["notes"]]


def test_the_documents_evidence_is_read_beside_the_answers_query(
    app, client, project_id, as_user, model, source_queries, monkeypatch
):
    # Begun as the spec's SQL starts to run, not once the answer is done (after
    # each answered question, in series, it began 5-30 s late).
    import threading

    from application.questions.evidence import with_evidence
    from core.documents.evidence import EvidenceRead

    connected(client, project_id, as_user)
    model.spec = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "결제 건수"}]}
    begun = threading.Event()
    beside: list[bool] = []

    def read(project, snapshot, spec):
        begun.set()
        return EvidenceRead()

    counted = type(source_queries).__call__

    def waiting(self, source, consume, max_scanned_bytes=None, *, stop=None):
        query = counted(self, source, consume, max_scanned_bytes, stop=stop)

        def run(sql):
            if "count(" in sql.lower():
                beside.append(begun.wait(timeout=5))
            return query(sql)

        return run

    monkeypatch.setattr(type(source_queries), "__call__", waiting)
    app.state.question_starter._runner.evidence = with_evidence(read)

    found = ask(client, project_id, as_user("alice")).json()

    assert found["status"] == "answered"
    assert beside and all(beside)


def test_a_scope_is_set_in_the_knowledge_s_names_or_refused(
    app, client, project_id, as_user, scoped
):
    client.post(
        f"/projects/{project_id}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    )
    app.state.projects.add_member(project_id, "vera", Role.VIEWER)
    scope = f"/projects/{project_id}/members/vera/scope"
    table = scoped(project_id, ROWS_METRIC.rsplit(".", 1)[0])
    column = next(
        c.name
        for c in app.state.question_runner.snapshot(project_id).table(table).columns
        if not c.partition_key
    )

    def put(**body):
        return client.put(scope, json=body, headers=as_user("alice"))

    # Named in another case: stored as the knowledge names it, and so denied.
    set_ = put(denied_columns=[f"{table.upper()}.{column.upper()}"])
    assert set_.status_code == 200 and set_.json()["denied_columns"] == [f"{table}.{column}"]
    assert column not in {
        c.name for c in app.state.question_runner.snapshot(project_id, "vera").table(table).columns
    }
    # A name the knowledge does not hold is refused, not stored to deny nothing.
    assert put(denied_columns=[f"{table}.no_such_column"]).status_code == 422
    assert put(tables=["game_dw.no_such_table"]).status_code == 422


def test_a_scope_naming_data_waits_for_the_knowledge(client, project_id, as_user, app):
    app.state.projects.add_member(project_id, "vera", Role.VIEWER)
    scope = f"/projects/{project_id}/members/vera/scope"
    assert (
        client.put(scope, json={"tables": ["game_dw.sales_txn"]}, headers=as_user("alice"))
    ).status_code == 409
    nothing = client.put(scope, json={"tables": []}, headers=as_user("alice"))
    assert nothing.status_code == 200 and nothing.json()["tables"] == []


def test_a_query_of_no_table_from_ontop_is_proved_empty_and_passed_on():
    from datetime import date

    from application.questions.paths import sparql_path
    from core.knowledge.model import KnowledgeSnapshot

    class Model:
        def converse(self, **_):
            written = {"answerable": True, "sparql": "SELECT ?x WHERE { ?x a <urn:t> }"}
            return {
                "output": {"message": {"content": [{"toolUse": {"input": written}}]}},
                "usage": {"inputTokens": 1, "outputTokens": 1},
            }

    ran: list[str] = []
    path = sparql_path(
        project_id="p",
        client=Model(),
        model_id="m",
        today=date(2026, 7, 30),
        translate=lambda *_: {"sql": "SELECT 1 AS uselessVariable FROM (SELECT 1) tdummy"},
        run_sql=lambda _: lambda table, sql: ran.append(sql),
    )
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at="2026-07-30T00:00:00Z",
        analysis_runs=[],
        tables=[],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )
    got = path("질문", snapshot)
    # Proved empty from the mapping: not an answer of no rows, and passed on.
    assert (got.status, ran) == ("not_answerable", [])
    assert got.message.startswith("[ontop.proved_empty]")


def test_a_dated_table_is_read_on_its_newest_partition_now_not_when_it_was_analysed(
    app, client, project_id, as_user, model, source_queries, monkeypatch
):
    from datetime import UTC, datetime, timedelta

    from application.questions import local_time
    from core.analysis.athena import QueryResult

    connected(client, project_id, as_user)
    runner = app.state.question_runner
    snapshot = runner.snapshot(project_id)
    table = sales(snapshot)
    dated = table.model_copy(
        update={
            "temporal_partition_keys": ["base_dt"],
            "latest_partition": {"base_dt": "2026-07-29"},
            "columns": [
                *table.columns,
                type(table.columns[0])(
                    name="base_dt", type="string", role="time", partition_key=True
                ),
            ],
        }
    )
    runner.snapshot = lambda *_a, **_k: snapshot.model_copy(update={"tables": [dated]})
    now = datetime(2026, 9, 27, 9, tzinfo=UTC)
    monkeypatch.setattr(local_time, "now", lambda: now)
    source_queries.result = QueryResult(["newest"], [["2026-09-26"]], 0)
    source_queries.sql.clear()

    read = runner.with_newest(project_id, runner.snapshot(project_id))
    assert read.tables[0].latest_partition == {"base_dt": "2026-09-26"}
    assert any("$partitions" in sql for sql in source_queries.sql)
    # Within the hour it is not asked again; after it, it is.
    source_queries.sql.clear()
    runner.with_newest(project_id, runner.snapshot(project_id))
    assert source_queries.sql == []
    now += timedelta(hours=2)
    runner.with_newest(project_id, runner.snapshot(project_id))
    assert any("$partitions" in sql for sql in source_queries.sql)
    # A partition older than the one analysed (a table being reloaded) is not moved back to.
    now += timedelta(hours=2)
    source_queries.result = QueryResult(["newest"], [["2026-01-01"]], 0)
    read = runner.with_newest(project_id, runner.snapshot(project_id))
    assert read.tables[0].latest_partition == {"base_dt": "2026-09-26"}


def sales(snapshot):
    """The sales_txn table: registered ids do not sort as the physical names did."""
    return next(t for t in snapshot.tables if t.name == "sales_txn")


def dated(app, project_id, analysed):
    """The runner, over a table pinned on its temporal partition keys as `analysed`."""
    runner = app.state.question_runner
    snapshot = runner.snapshot(project_id)
    table = sales(snapshot)
    kind = type(table.columns[0])
    pinned = table.model_copy(
        update={
            "temporal_partition_keys": list(analysed),
            "latest_partition": dict(analysed),
            "columns": [
                *table.columns,
                *(kind(name=k, type="string", role="time", partition_key=True) for k in analysed),
            ],
        }
    )
    runner.snapshot = lambda *_a, **_k: snapshot.model_copy(update={"tables": [pinned]})
    return runner


class PartitionsTable:
    """Athena over a table whose partitions table holds `rows` (a value per key, in
    order); a MAX over one key reads that key's newest. `failure` is raised instead."""

    def __init__(self, keys, rows):
        self.keys, self.rows = keys, rows
        self.failure: Exception | None = None
        # Only the queries naming this table fail, when it is set.
        self.failing: str | None = None
        self.sql: list[str] = []
        self.wait = None

    def __call__(self, source, consume):
        import re

        from core.analysis.athena import QueryResult

        def query(sql):
            self.sql.append(sql)
            if self.wait:
                self.wait()
            if self.failure and (self.failing is None or self.failing in sql):
                raise self.failure
            if "$partitions" not in sql:
                return QueryResult([], [], 0)
            one = re.search(r'max\("(\w+)"\)', sql, re.IGNORECASE)
            if one:
                at = self.keys.index(one.group(1))
                return QueryResult(["newest"], [[max(r[at] for r in self.rows)]], 0)
            return QueryResult(self.keys, self.rows, 0)

        return query


def test_a_partition_value_that_is_no_date_or_after_today_is_not_the_newest(
    app, client, project_id, as_user, monkeypatch
):
    from datetime import UTC, datetime

    from application.questions import local_time

    connected(client, project_id, as_user)
    runner = dated(app, project_id, {"base_dt": "2026-07-29"})
    runner.query_factory = PartitionsTable(
        ["base_dt"],
        [
            ["__HIVE_DEFAULT_PARTITION__"],
            ["99991231"],
            ["backfill"],
            ["2026-09-28"],
            ["2026-09-27"],
            ["2026-09-26"],
        ],
    )
    # 16:00 UTC is already the 27th where the users are.
    monkeypatch.setattr(local_time, "now", lambda: datetime(2026, 9, 26, 16, tzinfo=UTC))
    read = runner.with_newest(project_id, runner.snapshot(project_id))
    assert read.tables[0].latest_partition == {"base_dt": "2026-09-27"}


def test_a_table_with_several_dated_keys_is_read_on_a_partition_that_exists(
    app, client, project_id, as_user, monkeypatch
):
    from datetime import UTC, datetime

    from application.questions import local_time

    connected(client, project_id, as_user)
    runner = dated(app, project_id, {"load_dt": "2026-07-29", "event_dt": "2026-07-29"})
    # Each key's newest alone (09-26, 09-25) is a partition the table does not have.
    runner.query_factory = PartitionsTable(
        ["load_dt", "event_dt"],
        [["2026-09-25", "2026-09-25"], ["2026-09-26", "2026-09-20"]],
    )
    monkeypatch.setattr(local_time, "now", lambda: datetime(2026, 9, 27, 9, tzinfo=UTC))
    read = runner.with_newest(project_id, runner.snapshot(project_id))
    assert read.tables[0].latest_partition == {"load_dt": "2026-09-26", "event_dt": "2026-09-20"}


def test_a_dated_table_s_oldest_partition_is_read_in_the_same_query_as_its_newest(
    app, client, project_id, as_user, monkeypatch
):
    from datetime import UTC, datetime

    from application.questions import local_time

    connected(client, project_id, as_user)
    runner = dated(app, project_id, {"part_day": "2026-07-29"})
    runner.query_factory = table = PartitionsTable(
        ["part_day"],
        [
            ["__HIVE_DEFAULT_PARTITION__"],
            ["00000000x"],
            ["backfill"],
            ["2026-09-28"],
            ["2026-09-26"],
            ["20260302"],
            ["2026-03-05"],
        ],
    )
    monkeypatch.setattr(local_time, "now", lambda: datetime(2026, 9, 27, 9, tzinfo=UTC))
    [read] = runner.with_newest(project_id, runner.snapshot(project_id)).tables
    assert read.latest_partition == {"part_day": "2026-09-26"}
    # A value that names no time, or one after today, is neither end of the range.
    assert read.earliest_partition == {"part_day": "20260302"}
    [sql] = table.sql
    assert "$partitions" in sql and "DESC" in sql and "ASC" in sql


def test_a_table_with_several_dated_keys_has_an_oldest_partition_that_exists(
    app, client, project_id, as_user, monkeypatch
):
    from datetime import UTC, datetime

    from application.questions import local_time

    connected(client, project_id, as_user)
    runner = dated(app, project_id, {"load_day": "2026-07-29", "event_day": "2026-07-29"})
    # Each key's oldest alone (01-02, 01-01) is not the oldest partition: the pair is.
    runner.query_factory = PartitionsTable(
        ["load_day", "event_day"],
        [
            ["2026-01-03", "2026-01-01"],
            ["2026-01-02", "2026-01-05"],
            ["2026-09-26", "2026-09-20"],
        ],
    )
    monkeypatch.setattr(local_time, "now", lambda: datetime(2026, 9, 27, 9, tzinfo=UTC))
    [read] = runner.with_newest(project_id, runner.snapshot(project_id)).tables
    assert read.earliest_partition == {"load_day": "2026-01-02", "event_day": "2026-01-05"}
    assert read.latest_partition == {"load_day": "2026-09-26", "event_day": "2026-09-20"}


def test_the_oldest_partition_is_kept_with_the_newest_and_follows_the_table(
    app, client, project_id, as_user, monkeypatch
):
    import json
    from datetime import UTC, datetime, timedelta

    from application.questions import local_time

    connected(client, project_id, as_user)
    runner = dated(app, project_id, {"part_day": "2026-07-29"})
    table = PartitionsTable(["part_day"], [["2026-03-01"], ["2026-09-26"]])
    runner.query_factory = table
    now = datetime(2026, 9, 27, 9, tzinfo=UTC)
    monkeypatch.setattr(local_time, "now", lambda: now)

    def read():
        return runner.with_newest(project_id, runner.snapshot(project_id)).tables[0]

    assert read().earliest_partition == {"part_day": "2026-03-01"}
    kept = json.loads(runner.artifacts.get_json(f"projects/{project_id}/knowledge/newest.json"))
    [entry] = kept["tables"].values()
    assert entry["earliest"] == {"part_day": "2026-03-01"}
    # Within the hour it is read from what was kept, with no query.
    table.sql.clear()
    assert read().earliest_partition == {"part_day": "2026-03-01"} and table.sql == []
    # Old partitions expired: the oldest moves forward, the newest does not move back.
    now += timedelta(hours=2)
    table.rows = [["2026-04-01"], ["2026-09-20"]]
    got = read()
    assert got.earliest_partition == {"part_day": "2026-04-01"}
    assert got.latest_partition == {"part_day": "2026-09-26"}
    # The metadata cannot be read: the oldest measured before stands.
    now += timedelta(hours=2)
    table.failure = RuntimeError("TABLE_NOT_FOUND")
    assert read().earliest_partition == {"part_day": "2026-04-01"}


def test_a_table_never_measured_keeps_the_oldest_partition_it_was_analysed_with(
    app, client, project_id, as_user, monkeypatch
):
    from datetime import UTC, datetime

    from application.questions import local_time

    connected(client, project_id, as_user)
    runner = dated(app, project_id, {"part_day": "2026-07-29"})
    snapshot = runner.snapshot(project_id)
    analysed = snapshot.model_copy(
        update={
            "tables": [
                snapshot.tables[0].model_copy(
                    update={"earliest_partition": {"part_day": "2026-02-01"}}
                )
            ]
        }
    )
    runner.snapshot = lambda *_a, **_k: analysed
    # No partition the metadata holds names a time: nothing measured replaces it.
    runner.query_factory = PartitionsTable(["part_day"], [["backfill"]])
    monkeypatch.setattr(local_time, "now", lambda: datetime(2026, 9, 27, 9, tzinfo=UTC))
    [read] = runner.with_newest(project_id, runner.snapshot(project_id)).tables
    assert read.earliest_partition == {"part_day": "2026-02-01"}


def test_the_newest_partition_kept_is_never_moved_back_from(
    app, client, project_id, as_user, monkeypatch
):
    from datetime import UTC, datetime, timedelta

    from application.questions import local_time

    connected(client, project_id, as_user)
    runner = dated(app, project_id, {"base_dt": "2026-07-29"})
    table = PartitionsTable(["base_dt"], [["2026-09-26"]])
    runner.query_factory = table
    now = datetime(2026, 9, 27, 9, tzinfo=UTC)
    monkeypatch.setattr(local_time, "now", lambda: now)

    def newest():
        return runner.with_newest(project_id, runner.snapshot(project_id)).tables[0]

    assert newest().latest_partition == {"base_dt": "2026-09-26"}
    # The metadata cannot be read: the partition kept, not the one analysed.
    now += timedelta(hours=2)
    table.failure = RuntimeError("TABLE_NOT_FOUND")
    assert newest().latest_partition == {"base_dt": "2026-09-26"}
    # An older one than kept (a reload), though newer than analysed: still the one kept.
    now += timedelta(hours=2)
    table.failure, table.rows = None, [["2026-09-20"]]
    assert newest().latest_partition == {"base_dt": "2026-09-26"}


def test_a_failed_newest_measurement_is_logged_and_tried_again_soon(
    app, client, project_id, as_user, monkeypatch, caplog, scoped
):
    import logging
    from datetime import UTC, datetime, timedelta

    from application.questions import local_time

    connected(client, project_id, as_user)
    runner = dated(app, project_id, {"base_dt": "2026-07-29"})
    table = PartitionsTable(["base_dt"], [["2026-09-26"]])
    table.failure = RuntimeError("COLUMN_NOT_FOUND: Column 'base_dt' cannot be resolved")
    runner.query_factory = table
    now = datetime(2026, 9, 27, 9, tzinfo=UTC)
    monkeypatch.setattr(local_time, "now", lambda: now)

    def newest():
        return runner.with_newest(project_id, runner.snapshot(project_id)).tables[0]

    with caplog.at_level(logging.WARNING, logger="application.questions.newest_data"):
        assert newest().latest_partition == {"base_dt": "2026-07-29"}
    named = scoped(project_id, "game_dw.sales_txn")
    [logged] = [r for r in caplog.records if named in r.getMessage()]
    assert "$partitions" in logged.getMessage() and "COLUMN_NOT_FOUND" in logged.getMessage()
    # Not taken as measured for the hour: a few minutes later it is measured again.
    table.failure = None
    table.sql.clear()
    now += timedelta(minutes=1)
    assert newest().latest_partition == {"base_dt": "2026-07-29"} and table.sql == []
    now += timedelta(minutes=10)
    assert newest().latest_partition == {"base_dt": "2026-09-26"}
    table.sql.clear()
    now += timedelta(minutes=10)
    assert newest().latest_partition == {"base_dt": "2026-09-26"} and table.sql == []


def test_questions_asked_together_measure_a_table_s_newest_once(
    app, client, project_id, as_user, monkeypatch
):
    import threading
    import time
    from datetime import UTC, datetime

    from application.questions import local_time

    connected(client, project_id, as_user)
    runner = dated(app, project_id, {"base_dt": "2026-07-29"})
    table = PartitionsTable(["base_dt"], [["2026-09-26"]])
    runner.query_factory = table
    monkeypatch.setattr(local_time, "now", lambda: datetime(2026, 9, 27, 9, tzinfo=UTC))
    released = threading.Event()
    table.wait = lambda: released.wait(5)
    read = []

    def question():
        read.append(runner.with_newest(project_id, runner.snapshot(project_id)).tables[0])

    first = threading.Thread(target=question)
    first.start()
    while not table.sql:
        time.sleep(0.01)
    second = threading.Thread(target=question)
    second.start()
    # The second waits for the first's measurement rather than making its own.
    deadline = time.monotonic() + 0.5
    while len(table.sql) < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    released.set()
    first.join(5)
    second.join(5)
    assert len(table.sql) == 1
    assert [t.latest_partition for t in read] == [{"base_dt": "2026-09-26"}] * 2


def test_a_newest_day_after_today_is_not_the_newest(
    app, client, project_id, as_user, source_queries, monkeypatch
):
    from datetime import UTC, datetime

    from application.questions import local_time
    from core.analysis.athena import QueryResult

    connected(client, project_id, as_user)
    runner = app.state.question_runner
    snapshot = runner.snapshot(project_id)
    table = sales(snapshot)
    undated = table.model_copy(
        update={
            "latest_partition": {},
            "columns": [
                *table.columns,
                type(table.columns[0])(name="paid_on", type="date", role="time"),
            ],
        }
    )
    runner.snapshot = lambda *_a, **_k: snapshot.model_copy(update={"tables": [undated]})
    monkeypatch.setattr(local_time, "now", lambda: datetime(2026, 9, 27, 9, tzinfo=UTC))
    source_queries.result = QueryResult(["newest"], [["9999-12-31"]], 0)
    source_queries.sql.clear()
    read = runner.with_newest(project_id, runner.snapshot(project_id))
    assert read.tables[0].newest_date is None
    assert any("2026-09-27" in sql for sql in source_queries.sql)


def undated(table, name):
    """`table` as another one with no dated partition, whose time column is `paid_on`:
    the same table (its registered id) when named as it is, else one of another id."""
    return table.model_copy(
        update={
            "id": table.id if name == table.name else f"table_{uuid.uuid4().hex}",
            "name": name,
            "latest_partition": {},
            "columns": [
                *table.columns,
                type(table.columns[0])(name="paid_on", type="date", role="time"),
            ],
        }
    )


def test_a_large_table_without_a_dated_partition_is_not_scanned_and_the_answer_says_so(
    app, client, project_id, as_user, model, profiler, source_queries
):
    # Profiling it read 50 GB: finding its newest day would read about as much, hourly.
    profiler.scanned = 50 * 1024**3
    connected(client, project_id, as_user)
    runner = app.state.question_runner
    snapshot = runner.snapshot(project_id)
    large = undated(sales(snapshot), "sales_txn")
    runner.snapshot = lambda *_a, **_k: snapshot.model_copy(update={"tables": [large]})
    model.spec = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "결제 건수"}]}
    source_queries.sql.clear()

    found = ask(client, project_id, as_user("alice")).json()
    assert found["status"] == "answered"
    assert not any("max(" in sql.lower() for sql in source_queries.sql)
    [said] = [n for n in found["answer"]["notes"] if n["code"] == "period.newest_unmeasured"]
    assert said["params"]["size"] == "50"


def test_a_table_the_question_cannot_read_is_not_measured_for_it(
    app, client, project_id, as_user, source_queries, caplog
):
    import logging

    from core.analysis.athena import QueryResult

    connected(client, project_id, as_user)
    runner = app.state.question_runner
    snapshot = runner.snapshot(project_id)
    read, other = (undated(sales(snapshot), n) for n in ("sales_txn", "audit_log"))
    runner.snapshot = lambda *_a, **_k: snapshot.model_copy(update={"tables": [read, other]})
    source_queries.result = QueryResult(["newest"], [["2026-09-26"]], 1_234_567)
    source_queries.sql.clear()
    # The question is answered over what its person sees: only sales_txn.
    asked = snapshot.model_copy(update={"tables": [read]})
    with caplog.at_level(logging.INFO, logger="application.questions.newest_data"):
        assert runner.with_newest(project_id, asked).tables[0].newest_date == "2026-09-26"
    assert [sql for sql in source_queries.sql if "audit_log" in sql] == []
    assert any("sales_txn" in sql for sql in source_queries.sql)
    # What the measurement scanned is logged.
    assert any("1234567" in r.getMessage() for r in caplog.records)


def test_only_the_table_whose_measurement_failed_is_measured_again_soon(
    app, client, project_id, as_user, monkeypatch
):
    from datetime import UTC, datetime, timedelta

    from application.questions import local_time

    connected(client, project_id, as_user)
    runner = dated(app, project_id, {"base_dt": "2026-07-29"})
    whole = runner.snapshot(project_id)
    [first] = whole.tables
    second = first.model_copy(update={"id": "game_dw.refund_txn", "name": "refund_txn"})
    runner.snapshot = lambda *_a, **_k: whole.model_copy(update={"tables": [first, second]})
    table = PartitionsTable(["base_dt"], [["2026-09-26"]])
    table.failure, table.failing = RuntimeError("TABLE_NOT_FOUND"), "refund_txn"
    runner.query_factory = table
    now = datetime(2026, 9, 27, 9, tzinfo=UTC)
    monkeypatch.setattr(local_time, "now", lambda: now)

    def newest():
        return {
            t.name: t.latest_partition
            for t in runner.with_newest(project_id, runner.snapshot(project_id)).tables
        }

    assert newest() == {
        "sales_txn": {"base_dt": "2026-09-26"},
        "refund_txn": {"base_dt": "2026-07-29"},
    }
    table.failure = None
    table.sql.clear()
    now += timedelta(minutes=10)
    assert newest() == {
        "sales_txn": {"base_dt": "2026-09-26"},
        "refund_txn": {"base_dt": "2026-09-26"},
    }
    assert table.sql and all("refund_txn" in sql for sql in table.sql)


def test_partition_values_written_two_ways_are_ordered_by_the_time_they_name(
    app, client, project_id, as_user, monkeypatch
):
    from datetime import UTC, datetime

    from application.questions import local_time

    connected(client, project_id, as_user)
    runner = dated(app, project_id, {"base_dt": "2026-07-29"})
    # As text, 20260927 is after 2026-09-30.
    table = PartitionsTable(["base_dt"], [["20260927"], ["2026-09-30"]])
    runner.query_factory = table
    monkeypatch.setattr(local_time, "now", lambda: datetime(2026, 10, 1, 9, tzinfo=UTC))
    read = runner.with_newest(project_id, runner.snapshot(project_id))
    assert read.tables[0].latest_partition == {"base_dt": "2026-09-30"}
    [sql] = table.sql
    assert "ORDER BY REGEXP_REPLACE(" in sql


def test_a_table_of_unknown_size_is_not_scanned_and_the_answer_says_so(
    app, client, project_id, as_user, model, source_queries
):
    connected(client, project_id, as_user)
    runner = app.state.question_runner
    snapshot = runner.snapshot(project_id)
    table = undated(sales(snapshot), "sales_txn")
    # No analysis run keeps a profile of it: how much finding its newest day reads is unknown.
    unprofiled = snapshot.model_copy(update={"tables": [table], "analysis_runs": []})
    runner.snapshot = lambda *_a, **_k: unprofiled
    model.spec = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "결제 건수"}]}
    source_queries.sql.clear()

    found = ask(client, project_id, as_user("alice")).json()
    assert found["status"] == "answered"
    assert not any("max(" in sql.lower() for sql in source_queries.sql)
    assert [n["code"] for n in found["answer"]["notes"] if "newest" in n["code"]] == [
        "period.newest_unsized"
    ]


def test_a_table_s_profile_is_read_once_a_knowledge_version(
    app, client, project_id, as_user, source_queries, monkeypatch
):
    from datetime import UTC, datetime, timedelta

    from application.questions import local_time
    from core.analysis.athena import QueryResult

    connected(client, project_id, as_user)
    runner = app.state.question_runner
    snapshot = runner.snapshot(project_id)
    table = undated(sales(snapshot), "sales_txn")
    current = {"snapshot": snapshot.model_copy(update={"tables": [table]})}
    runner.snapshot = lambda *_a, **_k: current["snapshot"]
    store, read = runner.artifacts, []

    class Counted:
        def get_json(self, key):
            if "/profiles/" in key:
                read.append(key)
            return store.get_json(key)

        def put_json(self, key, body):
            store.put_json(key, body)

    runner.artifacts = Counted()
    source_queries.result = QueryResult(["newest"], [["2026-09-26"]], 0)
    now = datetime(2026, 9, 27, 9, tzinfo=UTC)
    monkeypatch.setattr(local_time, "now", lambda: now)

    def newest():
        return runner.with_newest(project_id, runner.snapshot(project_id)).tables[0].newest_date

    assert newest() == "2026-09-26" and len(read) == 1
    now += timedelta(hours=2)
    assert newest() == "2026-09-26" and len(read) == 1
    current["snapshot"] = current["snapshot"].model_copy(
        update={"version": current["snapshot"].version + 1}
    )
    now += timedelta(hours=2)
    assert newest() == "2026-09-26" and len(read) == 2


def test_ontop_passes_on_a_question_whose_figure_has_an_unmapped_namesake():
    from datetime import date

    from application.questions.paths import sparql_path
    from core.knowledge.model import (
        ColumnKnowledge,
        KnowledgeSnapshot,
        MetricKnowledge,
        TableKnowledge,
    )
    from core.knowledge.rdf import column_property

    def table(name, verified):
        return TableKnowledge(
            id=f"dw.{name}",
            source_id="s",
            database="dw",
            name=name,
            key_columns=["id"],
            key_verified=verified,
            columns=[
                ColumnKnowledge(name="id", type="string"),
                ColumnKnowledge(name="n", type="bigint"),
            ],
        )

    def metric(name):
        return MetricKnowledge(
            id=f"dw.{name}.n",
            name="n",
            label="획득량",
            table=f"dw.{name}",
            aggregation="sum",
            target_column="n",
            time_column="id",
        )

    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at="2026-07-30T00:00:00Z",
        analysis_runs=[],
        tables=[table("a", True), table("b", False)],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[metric("a"), metric("b")],
    )
    sparql = f"SELECT (SUM(?n) AS ?s) WHERE {{ ?r <{column_property(snapshot, 'dw.a', 'n')}> ?n }}"

    class Model:
        def converse(self, **_):
            written = {"answerable": True, "sparql": sparql}
            return {
                "output": {"message": {"content": [{"toolUse": {"input": written}}]}},
                "usage": {"inputTokens": 1, "outputTokens": 1},
            }

    translated: list[str] = []
    path = sparql_path(
        project_id="p",
        client=Model(),
        model_id="m",
        today=date(2026, 7, 30),
        translate=lambda *args: translated.append(args) or {"sql": "SELECT 1"},
        run_sql=lambda _: lambda *_: None,
    )
    got = path("획득량", snapshot)
    assert (got.status, translated) == ("not_answerable", [])
    assert "획득량" in got.message


def test_a_comparison_reads_as_the_answer_paths_read_and_a_cut_result_is_not_compared(
    app, client, project_id, as_user, model, source_queries, monkeypatch, scoped
):
    from datetime import UTC, datetime

    from application.questions.question_store import OntopRun
    from core.analysis.athena import QueryResult
    from core.query.path import PathAnswer
    from core.query.spec import ROWS_SHOWN
    from knoria_worker import analysis_worker

    connected(client, project_id, as_user)
    model.spec = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "결제 건수"}]}
    asked = ask(client, project_id, as_user("alice")).json()
    runner = app.state.question_runner
    runner.translate = lambda *_: ""
    monkeypatch.setattr(analysis_worker, "_questions", lambda: runner)
    table = ROWS_METRIC.rsplit(".", 1)[0]

    def compared(rows: int) -> OntopRun:
        def engine(**kwargs):
            def answer(text, snapshot, periods=()):
                sql = f'SELECT guid AS "유저" FROM {table} ORDER BY 1'
                found = kwargs["run_sql"](snapshot)(scoped(project_id, table), sql)
                return PathAnswer(
                    status="answered",
                    sql=sql,
                    columns=["유저"],
                    column_types=["varchar"],
                    rows=found.rows,
                )

            return answer

        monkeypatch.setattr(analysis_worker, "sparql_path", engine)
        source_queries.result = QueryResult(["유저"], [[str(i)] for i in range(rows)], 0)
        stored = app.state.questions.get(project_id, asked["id"])
        app.state.questions.put(
            stored.model_copy(
                update={"ontop": OntopRun(status="running", started_at=datetime.now(UTC))}
            )
        )
        analysis_worker._compare({"project_id": project_id, "question_id": asked["id"]})
        return app.state.questions.get(project_id, asked["id"]).ontop

    cut = compared(ROWS_SHOWN + 1)
    assert source_queries.sql[-1].endswith(f"LIMIT {ROWS_SHOWN + 1}")
    assert cut.sql.endswith(f"LIMIT {ROWS_SHOWN + 1}")
    assert (cut.truncated, cut.same_as_answer, len(cut.rows)) == (True, None, ROWS_SHOWN)
    whole = compared(3)
    assert (whole.truncated, whole.same_as_answer) == (False, False)
    # Stored with the types of the columns it ran, as an answer is.
    assert (whole.columns, whole.column_types) == (["유저"], ["varchar"])
    # The answer's own rows cut: not compared either.
    from core.query.notes import note

    stored = app.state.questions.get(project_id, asked["id"])
    notes = [*stored.answer.notes, note("answer.truncated", limit=ROWS_SHOWN)]
    app.state.questions.put(
        stored.model_copy(update={"answer": stored.answer.model_copy(update={"notes": notes})})
    )
    assert compared(3).same_as_answer is None


def test_ontops_empty_translation_is_passed_on_but_a_query_finding_no_rows_is_an_answer():
    from datetime import date

    from application.questions.paths import sparql_path
    from core.analysis.athena import QueryResult
    from core.knowledge.model import KnowledgeSnapshot

    class Model:
        def converse(self, **_):
            written = {"answerable": True, "sparql": "SELECT ?x WHERE { ?x a <urn:t> }"}
            return {
                "output": {"message": {"content": [{"toolUse": {"input": written}}]}},
                "usage": {"inputTokens": 1, "outputTokens": 1},
            }

    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at="2026-07-30T00:00:00Z",
        analysis_runs=[],
        tables=[],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )

    def path(sql):
        return sparql_path(
            project_id="p",
            client=Model(),
            model_id="m",
            today=date(2026, 7, 30),
            translate=lambda *_: {"sql": sql},
            run_sql=lambda _: lambda *_: QueryResult(["n"], [], 0),
        )

    proved = path("")("질문", snapshot)
    assert proved.status == "not_answerable" and proved.message.startswith("[ontop.proved_empty]")
    ran = path('SELECT count(*) AS "n" FROM dw.t')("질문", snapshot)
    assert (ran.status, ran.rows) == ("answered", [])


def test_ontops_answer_carries_the_engine_types_of_the_sql_it_ran():
    from datetime import date

    from application.questions.paths import sparql_path
    from core.analysis.athena import QueryResult
    from core.knowledge.model import KnowledgeSnapshot

    class Model:
        def converse(self, **_):
            written = {"answerable": True, "sparql": "SELECT ?x WHERE { ?x a <urn:t> }"}
            return {
                "output": {"message": {"content": [{"toolUse": {"input": written}}]}},
                "usage": {"inputTokens": 1, "outputTokens": 1},
            }

    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at="2026-07-30T00:00:00Z",
        analysis_runs=[],
        tables=[],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )

    sql = 'SELECT r1."ym" AS "m", sum(r1."amt") AS "s" FROM dw.t r1'

    def path(found):
        return sparql_path(
            project_id="p",
            client=Model(),
            model_id="m",
            today=date(2026, 7, 30),
            translate=lambda *_: {"sql": sql},
            run_sql=lambda _: lambda *_: found,
        )

    typed = QueryResult(["m", "s"], [["202606", "10.50"]], 0, types=("varchar", "decimal(38,2)"))
    got = path(typed)("질문", snapshot)
    assert got.status == "answered", got.message
    assert (got.columns, got.column_types) == (["m", "s"], ["varchar", "decimal(38,2)"])
    # A runner that said no types: not known.
    untyped = path(QueryResult(["m", "s"], [["202606", "10.50"]], 0))("질문", snapshot)
    assert (untyped.status, untyped.column_types) == ("answered", [])


def test_an_evaluation_reads_each_answer_by_type_too_and_lists_what_that_turns(
    app, client, project_id, as_user, model, source_queries
):
    """Six significant digits call a count of 36,799,686 the gold's 36,799,692; the
    comparison by type does not, and the report says which verdicts it turned."""
    from application.questions.evaluation import EvalCase, evaluate
    from core.analysis.athena import QueryResult
    from core.query.path import PathAnswer

    client.post(
        f"/projects/{project_id}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    )
    model.spec = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "건수"}]}
    source_queries.result = QueryResult(["n"], [["36799692"]], 0, types=("bigint",))
    report = evaluate(
        app.state.question_starter._runner,
        project_id,
        [EvalCase(id="a", question="결제 건수", gold_sql="SELECT count(*) FROM game_dw.sales_txn")],
        workers=1,
        direct=lambda *_: PathAnswer(
            status="answered", columns=["n"], rows=[["36799686"]], column_types=["bigint"]
        ),
    )
    [case] = report.cases
    assert (case.match, case.match_v2) == (True, True)
    assert (case.direct.match, case.direct.match_v2) == (True, False)
    # Compared by the engine's types on both sides, none inferred; the direct path's
    # flip says what decided it.
    assert "inferred" not in case.verdict_v2 and "inferred" not in case.direct.verdict_v2
    why = "gold column 1 (n): no answer column holds its values"
    assert report.flipped_v2 == [{"id": "a", "path": "direct", "v1": "True", "why": why}]
    assert (report.matched_v2, report.direct_matched_v2) == (1, 0)


def test_an_evaluation_passes_on_a_later_path_s_sparql_that_cannot_compute_the_asked_figure():
    """As the cascade does: the QuerySpec read a top three per group, and the SPARQL
    ranks nothing; the path is scored as not answering, not as a wrong answer."""
    from application.questions.evaluation import EvalCase, _engine_case
    from core.analysis.athena import QueryResult
    from core.query.path import PathAnswer
    from core.query.spec import Dimension, Measure, QuerySpec, TopPerGroup

    asked = QuerySpec(
        answerable=True,
        measures=[Measure(table="t.p", column="amt", aggregation="sum", label="금액")],
        dimensions=[Dimension(table="t.p", column="game", label="게임")],
        top_per_group=TopPerGroup(dimension=0, n=3),
    )
    sparql = "SELECT ?g (SUM(?a) AS ?s) WHERE { ?x <urn:x:g> ?g . ?x <urn:x:a> ?a } GROUP BY ?g"
    got = PathAnswer(status="answered", source=sparql, columns=["g", "s"], rows=[["a", "1"]])
    case = EvalCase(id="c", question="게임별 상위 3개")
    gold = QueryResult(["g", "s"], [["a", "1"]], 0)
    found = _engine_case(lambda *_: got, case, None, gold, lambda _: None, asked)
    assert found.status == "not_answerable" and "sparql.construct_missing" in found.message
    plain = _engine_case(lambda *_: got, case, None, gold, None, None)
    assert plain.status == "answered"


# The fake warehouse answers every query with `source_queries.result`: its columns name
# the gold's.
GAMES_GOLD = (
    "SELECT guid AS game_id, guid AS game_name, count(*) AS n FROM game_dw.sales_txn GROUP BY 1"
)


def test_an_evaluation_reads_a_key_s_alternatives_a_name_one_to_one_with_its_code(
    app, client, project_id, as_user, model, source_queries
):
    from application.questions.evaluation import EvalCase, evaluate
    from core.analysis.athena import QueryResult
    from core.query.path import PathAnswer

    client.post(
        f"/projects/{project_id}/sources",
        json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    )
    model.spec = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "건수"}]}
    source_queries.result = QueryResult(
        ["game_id", "game_name", "n"],
        [["1", "Alpha", "10"], ["2", "Beta", "20"]],
        0,
        types=("bigint", "varchar", "bigint"),
    )
    by_name = PathAnswer(
        status="answered",
        columns=["게임", "건수"],
        rows=[["Alpha", "10"], ["Beta", "20"]],
        column_types=["varchar", "bigint"],
    )
    cases = [
        EvalCase(
            id=i,
            question="게임별 결제 건수",
            gold_sql=GAMES_GOLD,
            key_alternatives=keys,
        )
        for i, keys in (("keyed", [["game_id", "game_name"]]), ("plain", []))
    ]
    report = evaluate(
        app.state.question_starter._runner, project_id, cases, workers=1, direct=lambda *_: by_name
    )
    found = {c.id: c.direct.match_v2 for c in report.cases}
    assert found == {"keyed": True, "plain": False}


def test_the_newest_data_is_measured_on_demand_after_the_model_reads_cached_dates(
    app, client, project_id, as_user, model, source_queries, monkeypatch
):
    """The model reads cached dates; execution's explicit fresh call measures them."""
    import threading
    from datetime import UTC, datetime

    from application.questions import local_time, question_runner
    from core.analysis.athena import QueryResult
    from core.query.answer import Answer

    connected(client, project_id, as_user)
    runner = app.state.question_runner
    snapshot = runner.snapshot(project_id)
    table = sales(snapshot)
    dated = table.model_copy(
        update={
            "temporal_partition_keys": ["base_dt"],
            "latest_partition": {"base_dt": "2026-07-29"},
            "columns": [
                *table.columns,
                type(table.columns[0])(
                    name="base_dt", type="string", role="time", partition_key=True
                ),
            ],
        }
    )
    runner.snapshot = lambda *_a, **_k: snapshot.model_copy(update={"tables": [dated]})
    monkeypatch.setattr(local_time, "now", lambda: datetime(2026, 9, 27, 9, tzinfo=UTC))
    source_queries.result = QueryResult(["newest"], [["2026-09-26"]], 0)

    # The measurement starts only once the model has been asked: were it waited for
    # first, the question would never be asked.
    model_asked = threading.Event()
    measure = runner._newest

    def after_the_model(*args):
        assert model_asked.wait(5), "the newest data was measured before the model read"
        return measure(*args)

    monkeypatch.setattr(runner, "_newest", after_the_model)
    seen: list[dict] = []

    def answering(text, over, **options):
        fresh = options["fresh"]
        model_asked.set()
        seen.append(
            {
                "read": over.tables[0].latest_partition,
                "after": fresh(over).tables[0].latest_partition if fresh else None,
            }
        )
        return Answer(question=text, status="answered", sql="SELECT 1", knowledge_version=1)

    monkeypatch.setattr(question_runner, "answer", answering)
    runner.ask(project_id, "질문", runner.snapshot(project_id))
    assert seen[-1] == {"read": {"base_dt": "2026-07-29"}, "after": {"base_dt": "2026-09-26"}}
    # Measured within the hour: the kept is the newest, read by the model, nothing beside.
    runner.ask(project_id, "질문", runner.snapshot(project_id))
    assert seen[-1] == {"read": {"base_dt": "2026-09-26"}, "after": None}


def test_a_reply_in_words_never_starts_a_data_clock_measurement(
    app, client, project_id, as_user, model, source_queries, monkeypatch
):
    """A chat reply starts no source query, even when every clock is stale."""
    import threading

    from application.questions import newest_data, question_runner
    from core.query.answer import Answer

    connected(client, project_id, as_user)
    runner = app.state.question_runner
    released = threading.Event()
    monkeypatch.setattr(newest_data, "_due", lambda *_a: True)  # all clocks are stale
    measure = runner._newest
    started_measurements = []

    def held(*args):
        started_measurements.append(args)
        released.wait(10)  # a regression would block for ten seconds
        return measure(*args)

    monkeypatch.setattr(runner, "_newest", held)
    monkeypatch.setattr(
        question_runner,
        "answer",
        lambda text, over, **_: Answer(
            question=text, status="chat", message="네.", knowledge_version=1
        ),
    )
    import time

    started = time.monotonic()
    replied = runner.ask(project_id, "오늘 기분 어때?", runner.snapshot(project_id))
    waited = time.monotonic() - started
    released.set()
    # Returned while the measurement was held: it did not wait for it (10 s if it had).
    assert replied.status == "chat" and waited < 2
    assert started_measurements == []


def test_a_source_not_reached_is_said_in_its_own_words_and_no_later_path_tries(
    app, client, project_id, as_user, model, monkeypatch
):
    """An AssumeRole denied once raised past the QuerySpec path, said as its crash
    ("질문을 계산하는 중 오류가 나…"), and the later paths reached the same source. The
    answer says the source's words, coded (source.unreachable), and goes no further."""
    from core.query.path import Path as LaterPath
    from core.query.path import PathAnswer
    from core.sources.athena_glue import SourceUnreachable

    connected(client, project_id, as_user)
    model.spec = {"answerable": True, "measures": [{"metric": ROWS_METRIC, "label": "결제 건수"}]}
    runner = app.state.question_runner
    words = "고객 역할에 접속하지 못했습니다. AccessDenied: not authorized to sts:AssumeRole"

    def unreachable(*_args, **_kwargs):
        def run(*_sql):
            raise SourceUnreachable(words)

        return run

    monkeypatch.setattr(runner, "sql_runner", unreachable)
    tried: list[str] = []

    def later(question, snapshot, periods):
        tried.append(question)
        return PathAnswer(status="answered", sql="SELECT 1", columns=["n"], rows=[["1"]])

    got = runner.ask(
        project_id, "결제 건수", runner.snapshot(project_id), later=[LaterPath("direct", later)]
    )

    assert got.status == "failed"
    assert got.message == f"데이터 원본에 접속하지 못해 질문을 실행하지 못했습니다. {words}"
    assert [(f.engine, f.kind) for f in got.fallthrough] == [("queryspec", "source.unreachable")]
    assert got.plan_crash is None
    assert tried == []


@pytest.fixture
def client(reviewed_client):
    return reviewed_client


def test_native_source_confirmation_and_listing_follow_the_current_edition(
    app, client, project_id, as_user, model, source_queries, monkeypatch
):
    from application.questions.answer_scope import QuestionReads
    from application.questions.question_store import update
    from core.analysis.athena import QueryResult
    from core.query.firewall import DataScope

    connected(client, project_id, as_user)
    table = ROWS_METRIC.rsplit(".", 1)[0]
    sql = f'SELECT count(*) AS "rows" FROM {table}'
    by_tool(
        model,
        record_query={"answerable": False, "reason": "not a spec", "unsupported": "shape"},
        record_sql={"answerable": True, "sql": sql},
    )
    source_queries.result = QueryResult(["rows"], [["52"]], 0)
    q = ask(client, project_id, as_user("alice"), "show row count").json()
    path = f"/projects/{project_id}"
    check = f"{path}/questions/{q['id']}/verify"
    cite = "document:handbook#analysis-1/segment-0@0-30"
    current = {cite: "v1"}
    runner = app.state.question_runner
    update(
        runner.questions,
        project_id,
        q["id"],
        lambda v: v.model_copy(
            update={"answer": v.answer.model_copy(update={"document_definitions": dict(current)})}
        ),
    )
    original = runner.relations
    monkeypatch.setattr(
        runner, "relations", lambda p: QuestionReads(original(p), lambda: dict(current))
    )
    headers = as_user("alice")
    current.clear()
    assert client.post(check, headers=headers).status_code == 403
    assert not runner.verified.list(project_id)
    current[cite] = "v1"
    app.state.projects.add_member(project_id, "sally", Role.EDITOR)
    app.state.projects.set_scope(project_id, "sally", DataScope(tables=frozenset({table})))
    assert client.post(check, headers=as_user("sally")).status_code == 403
    assert client.post(check, headers=headers).status_code == 200
    [example] = client.get(path + "/verified", headers=headers).json()["verified"]
    assert not app.state.evaluations.cases(project_id)
    assert not client.get(path + "/verified", headers=as_user("sally")).json()["verified"]
    current[cite] = "replaced"
    assert not client.get(path + "/verified", headers=headers).json()["verified"]
    assert client.post(check, headers=headers).status_code == 403
    assert client.delete(path + "/verified/" + example["id"], headers=headers).status_code == 404
