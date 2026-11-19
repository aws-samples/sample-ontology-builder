"""How an evaluation scores a case beyond its gold's own result: a gold result stored for
its SQL and day is read instead of run again (a run that had to run it says so); an
answer asking back between tables the case allows is right, counted apart from the
answers; and an answer matching one of the reviewer's other answers is a match, the
report naming which."""

from datetime import date

import pytest

from application.questions.evaluation import (
    EvalAlternative,
    EvalCase,
    StoredResult,
    evaluate,
    gold_key,
)
from core.analysis.athena import QueryResult

CONFIG = {
    "role_arn": "arn:aws:iam::123456789012:role/CustomerDataAccess",
    "region": "ap-northeast-2",
    "databases": ["game_dw"],
    "output_location": "s3://results/athena/",
}
ROWS = "game_dw.sales_txn.sales_txn_rows"
GOLD = "SELECT count(*) AS n FROM game_dw.sales_txn WHERE 1 = 1"


@pytest.fixture
def project_id(client, as_user, model, scoped):
    project = client.post("/projects", json={"name": "p"}, headers=as_user("alice")).json()["id"]
    client.post(
        f"/projects/{project}/sources", json={"name": "DW", "config": CONFIG},
        headers=as_user("alice"),
    )  # fmt: skip
    model.spec = scoped(
        project, {"answerable": True, "measures": [{"metric": ROWS, "label": "건수"}]}
    )
    return project


def stored(n: str) -> StoredResult:
    return StoredResult(columns=["n"], types=["bigint"], rows=[[n]])


def scored(app, project_id, *cases):
    return evaluate(app.state.question_runner, project_id, list(cases), workers=1)


def test_a_stored_gold_is_read_while_it_was_run_for_this_sql_and_day(
    app, project_id, source_queries
):
    source_queries.result = QueryResult(["n"], [["3"]], 10, types=("bigint",))
    case = EvalCase(
        id="rows", question="결제 건수", gold_sql=GOLD,
        gold_result=stored("3"), gold_result_for=gold_key(GOLD, None),
    )  # fmt: skip
    report = scored(app, project_id, case)
    [result] = report.cases
    assert result.match_v2 and not result.gold_rerun and report.gold_reruns == 0
    assert GOLD not in source_queries.sql
    # Stored for another SQL (the gold changed): run again, and said.
    source_queries.sql.clear()
    moved = case.model_copy(update={"gold_result_for": gold_key(GOLD + " ", None) + "x"})
    report = scored(app, project_id, moved)
    assert report.cases[0].gold_rerun and report.gold_reruns == 1
    assert GOLD in source_queries.sql


def test_asking_back_between_allowed_tables_is_right_and_counted_apart(
    app, project_id, model, source_queries, scoped
):
    sales, users = scoped(project_id, ["game_dw.sales_txn", "game_dw.user_mst"])
    model.spec = {
        "answerable": False,
        "clarify": {
            "kind": "choice", "term": "건수", "question": "어느 쪽인가요?",
            "options": [{"label": "결제", "refers": [{"table": sales}]}],
        },
    }  # fmt: skip
    source_queries.result = QueryResult(["n"], [["3"]], 10, types=("bigint",))
    allowed = EvalCase(
        id="asked", question="건수", gold_sql=GOLD, gold_result=stored("3"),
        gold_result_for=gold_key(GOLD, None),
        clarify_acceptable=[sales, users],
    )  # fmt: skip
    not_allowed = allowed.model_copy(update={"id": "not", "clarify_acceptable": []})
    elsewhere = allowed.model_copy(update={"id": "else", "clarify_acceptable": [users]})
    report = scored(app, project_id, allowed, not_allowed, elsewhere)
    by = {c.id: c for c in report.cases}
    assert by["asked"].status == "needs_clarification"
    assert by["asked"].clarify_tables == [sales] and by["asked"].clarify_correct
    assert not by["not"].clarify_correct and not by["else"].clarify_correct
    # Never read as an answer: the answers' count is untouched.
    assert report.clarify_matched == 1 and report.matched_v2 == 0 and report.cascade_matched == 0


def test_an_answer_matching_the_reviewer_s_other_answer_is_a_match_that_says_which(
    app, project_id, source_queries
):
    source_queries.result = QueryResult(["n"], [["3"]], 10, types=("bigint",))
    other = "SELECT count(*) AS n FROM game_dw.sales_txn WHERE 2 = 2"
    case = EvalCase(
        id="alt", question="결제 건수", gold_sql=GOLD,
        gold_result=stored("4"), gold_result_for=gold_key(GOLD, None),
        alternatives=[EvalAlternative(
            gold_sql=other, gold_result=stored("3"), gold_result_for=gold_key(other, None),
            note="another window",
        )],
    )  # fmt: skip
    [result] = scored(app, project_id, case).cases
    assert result.match_v2 and result.matched_alternative == "another window"
    alone = case.model_copy(update={"alternatives": []})
    [result] = scored(app, project_id, alone).cases
    assert not result.match_v2 and result.matched_alternative == ""


def test_a_stored_report_s_ask_backs_are_scored_again_and_nothing_else_moves():
    """A report kept before options were (an earlier release's): its asks back on a case that
    allows them are taken as right, counted apart as unverified; every other case reads
    as it did."""
    from datetime import UTC, datetime

    from application.questions.evaluation import CaseResult, EvaluationReport, clarify_rescored

    def kept(case_id: str, status: str, match: bool) -> CaseResult:
        return CaseResult(
            id=case_id, question="q", tags=[], status=status, match=match, match_v2=match
        )

    report = EvaluationReport(
        project_id="p", knowledge_version=1, started_at=datetime.now(UTC),
        cases=[
            kept("lord", "needs_clarification", False), kept("lord", "needs_clarification", False),
            kept("lord", "answered", True), kept("other", "needs_clarification", False),
            kept("sales", "answered", True),
        ],
    )  # fmt: skip
    gold = [
        EvalCase(id="lord", question="q", gold_sql=GOLD, clarify_acceptable=["a.t1", "a.t2"]),
        EvalCase(id="other", question="q", gold_sql=GOLD),
        EvalCase(id="sales", question="q", gold_sql=GOLD),
    ]
    again = clarify_rescored(report, gold)
    lord = [c for c in again.cases if c.id == "lord"]
    assert sum(c.clarify_correct or bool(c.match_v2) for c in lord) == 3
    assert again.clarify_unverified == 2 and again.clarify_matched == 2
    assert [c.clarify_correct for c in again.cases if c.id != "lord"] == [False, False]
    assert [c.match_v2 for c in again.cases] == [c.match_v2 for c in report.cases]


def test_a_run_asks_every_case_on_one_day_and_says_which(
    app, project_id, source_queries, monkeypatch
):
    """A case naming no day is asked on the run's day (one for the whole run, every path),
    and the report says it: two runs asked on different days are not alike."""
    from datetime import date

    asked = []
    pin = app.state.question_runner.pin

    def recorded(project, snapshot, today=None):
        asked.append(today)
        return pin(project, snapshot, today)

    monkeypatch.setattr(app.state.question_runner, "pin", recorded)
    source_queries.result = QueryResult(["n"], [["3"]], 10, types=("bigint",))
    plain = EvalCase(id="plain", question="건수", gold_sql="SELECT count(*) FROM game_dw.sales_txn")
    dated = plain.model_copy(update={"id": "dated", "as_of": date(2026, 7, 29)})
    report = evaluate(
        app.state.question_runner, project_id, [plain, dated], workers=1, today=date(2026, 10, 2)
    )
    assert report.today == date(2026, 10, 2)
    assert sorted(asked) == [date(2026, 7, 29), date(2026, 10, 2)]
    # With no day given, the run's own first day: still one day, and said.
    assert scored(app, project_id, plain).today is not None


def test_a_case_a_compiler_refused_records_the_refusal_s_code_and_values(
    app, project_id, model, source_queries
):
    """The report keeps the answer's refusal (Answer.refusal): a run's refusals are counted
    by code, not read back from words."""
    model.spec = {
        "answerable": True,
        "measures": [{"metric": "game_dw.sales_txn.nope", "label": "x"}],
    }
    source_queries.result = QueryResult(["n"], [["3"]], 10, types=("bigint",))
    case = EvalCase(
        id="refused", question="결제 건수", gold_sql=GOLD,
        gold_result=stored("3"), gold_result_for=gold_key(GOLD, None),
    )  # fmt: skip
    [result] = scored(app, project_id, case).cases
    assert result.refusal is not None
    assert (result.refusal.code, result.refusal.params) == (
        "metric.unknown",
        {"metric": "game_dw.sales_txn.nope"},
    )


def test_each_case_s_later_paths_are_asked_on_its_own_day(app, project_id, source_queries):
    """A case of 07-29 tells the later paths 07-29 as today, as its QuerySpec reads it; the
    others the run's day (not one day for every path, which told a case of 07-29 the
    run's). Each day's paths are made once."""
    from core.query.path import PathAnswer

    source_queries.result = QueryResult(["n"], [["3"]], 10, types=("bigint",))
    made: list[date] = []
    told: dict[str, date] = {}

    def later_at(day):
        made.append(day)

        def direct(question, snapshot, periods=()):
            told[question] = day
            return PathAnswer(status="not_answerable", message="-")

        return {"direct": direct}

    plain = EvalCase(id="plain", question="건수", gold_sql="SELECT count(*) FROM game_dw.sales_txn")
    dated = plain.model_copy(
        update={"id": "dated", "question": "그날 건수", "as_of": date(2026, 7, 29)}
    )
    again = dated.model_copy(update={"id": "again", "question": "그날 건수 다시"})
    report = evaluate(
        app.state.question_runner,
        project_id,
        [plain, dated, again],
        workers=1,
        today=date(2026, 10, 5),
        later_at=later_at,
    )
    assert report.paths == ["queryspec", "direct"]
    assert told == {
        "건수": date(2026, 10, 5),
        "그날 건수": date(2026, 7, 29),
        "그날 건수 다시": date(2026, 7, 29),
    }
    assert sorted(made) == [date(2026, 7, 29), date(2026, 10, 5)]
