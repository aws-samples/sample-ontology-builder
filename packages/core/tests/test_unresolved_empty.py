"""An executed query with unresolved scope/shape doubts cannot prove data absence."""

import importlib
from datetime import UTC, date, datetime

import pytest

from core.documents.evidence import DocumentEvidence
from core.knowledge.model import KnowledgeSnapshot
from core.query.answer import UNRESOLVED_EMPTY, Answer, Refusal, _gated, unresolved_empty_answer
from core.query.path import Fallthrough, Path, PathAnswer
from core.query.read import Read
from core.query.replanning import repair_for

UPLOADS = "SELECT d.id FROM demo.uploads u LEFT JOIN demo.devices d ON u.device_id = d.id"
LEDGER = "SELECT d.id FROM demo.devices d LEFT JOIN demo.uploads u ON u.device_id = d.id"


def doubt(**changes):
    values = dict(
        engine="queryspec",
        kind="doubted",
        sql=UPLOADS,
        difference="other",
        reason="Starting from uploads drops devices that have no upload.",
        stated="devices and their upload history",
    )
    return Fallthrough(**(values | changes))


def empty_answer(**changes):
    values = dict(
        question="Show devices and their upload history.",
        status="answered",
        knowledge_version=1,
        engine="queryspec",
        sql=UPLOADS,
        sql_pretty=UPLOADS,
        columns=["Device"],
        column_types=["varchar"],
        rows=[],
        total_rows=0,
        fallthrough=[doubt()],
        evidence=[
            DocumentEvidence(
                document_id="definition",
                document="Device guide",
                kind="definition",
                text="A device may have no uploads.",
                quote="Uploads are optional.",
                segment=1,
            )
        ],
        read=Read(knowledge_version=1, tables=[], rules=[]),
    )
    return Answer(**(values | changes))


def knowledge():
    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[],
        joins=[],
        concepts=[],
        code_domains=[],
        metrics=[],
    )


@pytest.mark.parametrize("difference", ["other", "period", "breakdown", "ranks"])
def test_current_doubted_empty_is_unconfirmed_without_changing_its_diagnostics(difference):
    original = empty_answer(fallthrough=[doubt(difference=difference)])
    before = original.model_dump()
    protected = unresolved_empty_answer(original)
    assert protected.status == "not_answerable"
    assert protected.refusal == Refusal(
        code=UNRESOLVED_EMPTY,
        params={
            "problem": original.fallthrough[0].reason,
            "stated": original.fallthrough[0].stated,
        },
    )
    assert "확정할 수 없습니다" in protected.message
    assert protected.total_rows is None
    assert protected.sql == original.sql and protected.sql_pretty == original.sql_pretty
    assert protected.columns == original.columns and protected.evidence == original.evidence
    assert protected.read == original.read and protected.fallthrough == original.fallthrough
    assert original.model_dump() == before
    assert unresolved_empty_answer(protected) is protected
    repair = repair_for(knowledge(), protected)
    assert not repair.widen and repair.kept == "expressed"


@pytest.mark.parametrize(
    "changes",
    [
        {"fallthrough": []},
        {"rows": [["0"]]},
        {"rows": [["device-1"]]},
        {"rows": [[None]]},
        {"engine": "direct"},
        {"sql": LEDGER},
        {"fallthrough": [doubt(sql="")]},
        {"fallthrough": [doubt(kind="empty")]},
        {"sql": "", "fallthrough": [doubt(sql="")]},
        {"status": "cancelled"},
        {"status": "failed"},
        {
            "status": "not_answerable",
            "refusal": Refusal(code="review.figure"),
            "message": "Kept refusal",
        },
    ],
)
def test_normal_empty_real_zero_and_unrelated_or_repaired_doubts_are_unchanged(changes):
    original = empty_answer(**changes)
    assert unresolved_empty_answer(original) is original


@pytest.mark.parametrize("difference", ["condition_missing", "condition_extra", "figure"])
def test_existing_hard_refusal_keeps_priority_over_unresolved_empty(difference):
    failed = doubt(difference=difference, column="demo.devices.id")
    original = empty_answer(fallthrough=[failed])
    protected = _gated(original, failed)
    assert protected.status == "not_answerable"
    assert protected.refusal.code == f"review.{difference}"
    assert protected.sql == UPLOADS and protected.evidence == original.evidence


@pytest.mark.parametrize("review_fails", [False, True])
def test_an_empty_fallback_is_not_promoted_or_newly_reviewed(monkeypatch, review_fails):
    module = importlib.import_module("core.query.answer")
    first = empty_answer()
    monkeypatch.setattr(module, "_by_spec", lambda *args, **kwargs: (first, first.fallthrough[0]))
    # It passes the existing default-scope check, so held_empty is populated.
    monkeypatch.setattr(module, "sql_scope", lambda *args: [{"term": "current company"}])
    calls = []

    class Reviewer:
        def converse(self, **request):
            calls.append(request)
            if review_fails:
                raise RuntimeError("A failed review normally lets an answer stand")
            return {"output": {"message": {"content": [{"toolUse": {"input": {"answers": True}}}]}}}

    later_calls = []

    def fallback(*args):
        later_calls.append(args)
        return PathAnswer(status="answered", sql=LEDGER, columns=["Device"], rows=[])

    protected = module._cascade(
        first.question,
        knowledge(),
        client=Reviewer(),
        model_id="fake",
        today=date(2026, 11, 1),
        run_sql=lambda *args: pytest.fail("No additional SQL is authorized"),
        later=[Path("direct", fallback)],
        check=True,
    )
    assert len(later_calls) == 1 and calls == []
    assert protected.status == "not_answerable" and protected.refusal.code == UNRESOLVED_EMPTY
    assert protected.engine == "queryspec" and protected.sql == UPLOADS
    assert [(f.engine, f.kind) for f in protected.fallthrough] == [
        ("queryspec", "doubted"),
        ("direct", "empty"),
    ]


def test_a_reviewed_nonempty_fallback_still_recovers_the_original_doubt(monkeypatch):
    module = importlib.import_module("core.query.answer")
    first = empty_answer()
    monkeypatch.setattr(module, "_by_spec", lambda *args, **kwargs: (first, first.fallthrough[0]))
    calls = []

    class Reviewer:
        def converse(self, **request):
            calls.append(request)
            return {"output": {"message": {"content": [{"toolUse": {"input": {"answers": True}}}]}}}

    recovered = module._cascade(
        first.question,
        knowledge(),
        client=Reviewer(),
        model_id="fake",
        today=date(2026, 11, 1),
        run_sql=lambda *args: pytest.fail("The supplied path already executed its query"),
        later=[
            Path(
                "direct",
                lambda *args: PathAnswer(
                    status="answered",
                    sql=LEDGER,
                    columns=["Device"],
                    rows=[["device-1"]],
                ),
            )
        ],
        check=True,
    )
    assert len(calls) == 1
    assert recovered.status == "answered" and recovered.engine == "direct"
    assert recovered.rows == [["device-1"]] and recovered.sql == LEDGER
    assert unresolved_empty_answer(recovered) is recovered


@pytest.mark.parametrize(
    "rows,expected",
    [
        ([], False),
        ([[None, None]], False),
        ([["0", None]], True),
        ([[None, "0"]], True),
    ],
)
def test_sql_result_values_do_not_depend_on_projection_order(rows, expected):
    from core.query.answer import _has_result_values
    from core.query.column_schema import unknown_schema

    result = PathAnswer(
        status="answered", columns=["a", "b"], rows=rows, column_schema=unknown_schema(2)
    )
    assert _has_result_values(result) is expected


def test_group_keys_alone_do_not_establish_a_measure_value():
    from core.query.answer import _has_result_values
    from core.query.column_schema import ColumnRole, ColumnSchema

    roles = ColumnSchema(columns=(ColumnRole(role="measure"), ColumnRole(role="dimension")))
    result = PathAnswer(
        status="answered", columns=["value", "group"], rows=[[None, "A"]], column_schema=roles
    )
    assert not _has_result_values(result)
