"""Evaluation transports exact output roles without changing numerical scoring."""

from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest

from application.knowledge.evaluation_models import (
    EvaluationAnswer,
    EvaluationCheck,
    ReferenceResult,
)
from application.knowledge.evaluation_results import (
    answer_digest,
    bounded_result,
    exact_answer_digest,
    result_of,
)
from application.knowledge.evaluation_runner import _graded, _Spent
from application.questions.evaluation import (
    CaseResult,
    EngineResult,
    EvalCase,
    PartResult,
    _engine_case,
)
from application.questions.replay import ReplayCase, _one, cases_of
from application.questions.scoped_sql import Billed
from core.analysis.athena import QueryResult
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.answer import Answer
from core.query.column_schema import ColumnRole, ColumnSchema, unknown_schema
from core.query.notes import note
from core.query.path import PathAnswer
from core.query.spec import Measure, QuerySpec

SCHEMA = ColumnSchema(columns=(ColumnRole(role="dimension"), ColumnRole(role="measure")))
KNOWN = KnowledgeSnapshot(
    project_id="p",
    version=1,
    created_at=datetime.now(UTC),
    analysis_runs=[],
    joins=[],
    code_domains=[],
    concepts=[],
    metrics=[],
    tables=[
        TableKnowledge(
            id="dw.t",
            source_id="source",
            database="dw",
            name="t",
            columns=[
                ColumnKnowledge(name="d", type="string", role="dimension"),
                ColumnKnowledge(name="m", type="bigint", role="measure"),
            ],
        )
    ],
)


def answered(**updates):
    fields = {
        "question": "counts",
        "status": "answered",
        "engine": "ontop",
        "knowledge_version": 1,
        "sql": "SELECT d, COUNT(*) AS m FROM dw.t GROUP BY d",
        "columns": ["d", "m"],
        "column_types": ["varchar", "bigint"],
        "column_schema": SCHEMA,
        "rows": [["one", "3"]],
    }
    return Answer(**(fields | updates))


def test_bounded_evaluation_projects_roles_and_downgrades_a_removed_parent():
    columns = [f"c{i}" for i in range(42)]
    roles = [ColumnRole(role="measure") for _ in columns]
    roles[0] = roles[41] = ColumnRole(role="dimension")
    roles[1] = ColumnRole(role="dimension_label", of=41)
    full = EvaluationAnswer(
        status="answered",
        columns=columns,
        rows=[["value"] * 42],
        column_schema=ColumnSchema(columns=tuple(roles)),
    )
    result = ReferenceResult(case_id="c", revision=1, title="case", before=full)
    saved = bounded_result(result)
    assert len(saved.before.columns) == len(saved.before.column_schema.columns) == 40
    assert saved.before.column_schema.columns[1].role == "unknown"
    assert saved.before.column_schema.columns[1].of is None
    assert len(full.columns) == len(full.column_schema.columns) == 42
    assert EvaluationAnswer.model_validate_json(saved.before.model_dump_json()) == saved.before


@pytest.mark.parametrize("reread", ["no", "success", "failure"])
def test_full_sql_results_do_not_inherit_display_roles(reread):
    answer = answered(notes=[note("answer.truncated", limit=1000)] if reread != "no" else [])
    calls = []

    def query(*_):
        calls.append("read")
        if reread == "failure":
            raise RuntimeError("unavailable")
        # Even identical headings do not establish that the raw projection is the
        # displayed one: a renderer may have inserted columns with these headings.
        return QueryResult(["d", "m"], [["two", "7"]], 0, types=("varchar", "bigint"))

    runner = SimpleNamespace(
        sql_runner=lambda *_a, **_k: query, _reference_day=lambda: date(2026, 1, 1)
    )
    case = SimpleNamespace(
        question=answer.question,
        checks=[EvaluationCheck(kind="row_count", minimum=0)],
        accepts_clarification=[],
    )
    control = SimpleNamespace(check=lambda *_: None, stop=None)
    result = _graded(
        runner,
        SimpleNamespace(project_id="p"),
        case,
        KNOWN,
        control,
        SimpleNamespace(read=lambda _: None),
        None,
        answer,
        Billed(),
        _Spent(turns=1, elapsed=4),
        "none",
        "engine",
        [],
    )
    assert result.column_schema == (None if reread == "success" else SCHEMA)
    assert calls == ([] if reread == "no" else ["read"])
    assert result.rows == ([["two", "7"]] if reread == "success" else [["one", "3"]])
    assert result.verdict == ("unverified" if reread == "failure" else "passed")


def test_evaluation_preview_from_the_original_output_uses_the_same_column_projection():
    columns = [f"c{i}" for i in range(41)]
    answer = answered(
        columns=columns,
        column_types=["bigint"] * 41,
        column_schema=ColumnSchema(columns=tuple(ColumnRole(role="measure") for _ in columns)),
        rows=[["1"] * 41],
    )
    result = _graded(
        SimpleNamespace(),
        SimpleNamespace(project_id="p"),
        SimpleNamespace(question="q", checks=[], accepts_clarification=[]),
        KNOWN,
        SimpleNamespace(check=lambda *_: None, stop=None),
        SimpleNamespace(read=lambda _: None),
        None,
        answer,
        Billed(),
        _Spent(turns=1, elapsed=4),
        "none",
        "engine",
        [],
    )
    assert len(result.columns) == len(result.rows[0]) == len(result.column_schema.columns) == 40


def test_roles_are_not_part_of_the_existing_numeric_digests():
    first = answered()
    second = first.model_copy(update={"column_schema": unknown_schema(2)})
    for digest in (answer_digest, exact_answer_digest):
        assert digest(first, result_of(first)) == digest(second, result_of(second))


@pytest.mark.parametrize("model", [EvaluationAnswer, CaseResult, EngineResult, ReplayCase])
def test_legacy_and_invalid_report_metadata_are_isolated(model):
    fields = {
        "id": "c",
        "question": "q",
        "tags": [],
        "status": "answered",
        "match": True,
        "columns": ["d", "m"],
        "answer_columns": ["d", "m"],
    }
    legacy = model.model_validate(fields)
    invalid = model.model_validate(fields | {"column_schema": {"version": 99}})
    assert legacy.column_schema is invalid.column_schema is None
    assert "column_schema" not in legacy.model_dump()
    assert "column_schema" not in invalid.model_dump()


@pytest.mark.parametrize("previous", [None, SCHEMA, unknown_schema(2)])
def test_replay_compares_roles_separately_from_unchanged_values(previous):
    spec = QuerySpec(
        answerable=True, measures=[Measure(table="dw.t", aggregation="count", label="n")]
    )
    answer = answered(engine="queryspec", spec=spec)
    case = ReplayCase(
        id="c",
        question="q",
        spec=spec,
        sql=answer.sql,
        status="answered",
        answer_rows=1,
        answer_sample=answer.rows,
        answer_columns=answer.columns,
        column_schema=previous,
    )
    restored = cases_of({"cases": [case.model_dump(mode="json")]})[0]
    result = _one(SimpleNamespace(ask=lambda *_a, **_k: answer), "p", KNOWN, restored)
    assert result.same_sql is result.same_result is True
    assert result.column_schema == SCHEMA
    assert result.same_column_schema == (None if previous is None else previous == SCHEMA)


def test_independent_path_evaluation_keeps_that_paths_roles():
    native = PathAnswer(
        status="answered",
        columns=["d", "m"],
        rows=[["one", "3"]],
        column_types=["varchar", "bigint"],
        column_schema=SCHEMA,
    )
    result = _engine_case(
        lambda *_: native,
        EvalCase(id="c", question="q"),
        KNOWN,
        QueryResult(["d", "m"], [["one", "3"]], 0, types=("varchar", "bigint")),
    )
    assert result.match
    assert result.answer_columns == native.columns
    assert result.column_schema == SCHEMA


def test_nonanswers_drop_roles_and_a_part_keeps_only_its_actual_answer_after_a_choice():
    failed = EngineResult(status="failed", answer_columns=["d", "m"], column_schema=SCHEMA)
    assert failed.column_schema is None
    part = PartResult(
        question="q",
        status="needs_clarification",
        after_pick_status="answered",
        answer_columns=["d", "m"],
        column_schema=SCHEMA,
    )
    assert part.column_schema == SCHEMA
    assert part.model_copy(update={"after_pick_status": "failed"}).column_schema is None
    assert part.model_copy(update={"answer_columns": ["m", "d"]}).column_schema is None
