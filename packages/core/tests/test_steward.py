import json
from datetime import UTC, date, datetime

import pytest
from pydantic import ValidationError

from core.analysis.athena import QueryResult
from core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    TextForm,
)
from core.knowledge.steward import (
    LookUp,
    MeasureInput,
    Proposal,
    context_of,
    look_up,
    measure,
    stamped,
)

SALES = TableKnowledge(
    id="dw.sales",
    source_id="s",
    database="dw",
    name="sales",
    role="event",
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-07-29"},
    columns=[
        ColumnKnowledge(name="base_dt", type="string", role="time", partition_key=True),
        ColumnKnowledge(name="user_type_cd", type="string", role="code"),
        ColumnKnowledge(name="expt_yn", type="string", role="code", excludes_rows_when="Y"),
        ColumnKnowledge(name="guid", type="string", role="identifier"),
    ],
)
SNAPSHOT = KnowledgeSnapshot(
    project_id="p",
    version=3,
    created_at=datetime.now(UTC),
    analysis_runs=[],
    tables=[SALES],
    joins=[],
    code_domains=[],
    concepts=[],
    metrics=[],
)


CHURNED = {
    "measures": [
        {"aggregation": "count_distinct", "table": "dw.sales", "column": "guid", "label": "이탈"}
    ],
    "filters": [{"table": "dw.sales", "column": "user_type_cd", "op": "=", "value": "CHURN"}],
}
TERM = {
    "kind": "term.add",
    "term": {
        "term": "이탈 유저",
        "meaning": "유저 유형이 CHURN인 유저",
        "refers": [{"table": "dw.sales", "column": "user_type_cd", "values": ["CHURN"]}],
        "source": "",
        "added_by": "",
        "added_at": "",
    },
}


def test_a_measurement_goes_through_the_compiler_and_names_its_columns():
    sql: list[str] = []

    def run_sql(table: str, query: str) -> QueryResult:
        sql.append(query)
        return QueryResult(["m0"], [["0"]], 0)

    check = measure(SNAPSHOT, MeasureInput.model_validate(CHURNED), run_sql)
    # SQL the compiler wrote, not SQL the model wrote; the rule leaving rows out applies.
    assert len(sql) == 1 and "CHURN" in sql[0] and "expt_yn" in sql[0]
    assert (check.label, check.columns, check.rows) == ("이탈", ["이탈"], [["0"]])


def test_a_measurement_the_plan_refuses_is_said_with_its_code_and_never_run():
    def run_sql(table: str, query: str) -> QueryResult:
        raise AssertionError("a refused measurement runs nothing")

    unknown = {"measures": [{"metric": "dw.sales.nothing", "label": "없음"}]}
    check = measure(SNAPSHOT, MeasureInput.model_validate(unknown), run_sql)
    assert check.error.startswith("[metric.unknown] ") and check.sql == ""


def test_a_term_proposed_in_a_conversation_is_its_persons():
    raw = stamped({"summary": "이탈 유저 용어", "changes": [TERM]}, "alice", "chat:c1")
    [change] = Proposal.model_validate(raw).changes
    assert (change.term.added_by, change.term.source) == ("alice", "chat:c1")


def test_a_proposal_may_only_apply_or_withdraw_waiting_changes():
    assert Proposal(summary="묶어서 반영", applies=["c1", "c2"]).changes == []
    with pytest.raises(ValidationError):
        Proposal(summary="아무것도")
    with pytest.raises(ValidationError):
        Proposal(summary="모순", applies=["c1"], replaces=["c1"])


def test_the_knowledge_goes_to_the_model_once_cached_with_every_exclusion():
    from core.untrusted import BLOCK

    system = context_of(SNAPSHOT, date(2026, 7, 30))
    # What the steward reads is material, never an instruction, and is said before it.
    assert system[1] == BLOCK
    assert system[2]["text"].startswith("KNOWLEDGE ") and "cachePoint" in system[3]
    assert '"excluded_from_every_figure": {"dw.sales": {"expt_yn": "Y"}}' in system[2]["text"]
    assert '"base_language": "ko"' in system[2]["text"]
    assert "v3" in system[4]["text"]


def test_looking_up_what_is_not_there_says_what_is():
    found = look_up(SNAPSHOT, LookUp(kind="table", id="dw.nope"))
    assert found["tables"] == ["dw.sales"]


def test_steward_sees_the_selected_metric_wording_separately_from_the_base_words():
    revenue = MetricKnowledge(
        id="dw.sales:revenue",
        name="revenue",
        label="매출",
        table="dw.sales",
        aggregation="count",
        target_column=None,
        time_column=None,
        status="valid",
        i18n={"en": TextForm(label="Revenue", synonyms=["Sales"], origin="edited", basis="basis")},
    )
    view = SNAPSHOT.model_copy(update={"metrics": [revenue]})

    def metric(lang):
        payload = context_of(view, date(2026, 7, 30), lang)[2]["text"]
        return json.loads(payload.removeprefix("KNOWLEDGE "))["metric_definitions"][0]

    assert metric("en")["display_words"] == {
        "language": "en",
        "label": "Revenue",
        "synonyms": ["Sales"],
    }
    assert "display_words" not in metric("ja")
    assert look_up(view, LookUp(kind="metric", id=revenue.id))["label"] == "매출"


def test_the_knowledge_past_the_target_is_cut_as_a_question_s_is(monkeypatch, caplog):
    import logging

    from core.query import trim

    caplog.set_level(logging.WARNING, logger="core.query.trim")
    whole = context_of(SNAPSHOT, date(2026, 7, 30))[2]["text"]
    monkeypatch.setattr(trim, "TARGET_TOKENS", 10)

    cut = context_of(SNAPSHOT, date(2026, 7, 30))[2]["text"]

    assert cut.startswith("KNOWLEDGE ") and len(cut) <= len(whole)
    assert "context.trimmed path=steward" in caplog.text


def test_the_knowledge_past_the_model_s_budget_is_not_sent(monkeypatch):
    from core.query import context
    from core.query.context import ContextTooLarge

    monkeypatch.setattr(context, "CONTEXT_BUDGET", 10)
    with pytest.raises(ContextTooLarge):
        context_of(SNAPSHOT, date(2026, 7, 30))
