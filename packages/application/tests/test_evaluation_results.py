import pytest

from application.knowledge.evaluation_checks import check_answer, overall
from application.knowledge.evaluation_models import EvaluationAnswer, EvaluationCheck
from application.knowledge.evaluation_results import (
    answer_digest,
    exact_answer_digest,
    full_sql,
)
from application.knowledge.evaluation_runner import outcome
from core.analysis.athena import QueryResult
from core.query.answer import Answer
from core.query.notes import note


def evaluated(rows, types=("varchar",)):
    answer = Answer(
        question="Values",
        knowledge_version=1,
        status="answered",
        columns=["value"],
        rows=rows,
        column_types=list(types),
    )
    result = QueryResult(answer.columns, rows, 0, types=types)
    checks = [
        check_answer(
            EvaluationCheck(kind="row_count", minimum=0),
            answer.question,
            answer,
            0,
            lambda _: result,
            actual=result,
        )
    ]
    return EvaluationAnswer(
        status=answer.status,
        checks=checks,
        verdict=overall(checks, answer.status),
        result_digest=answer_digest(answer, result),
        exact_result_digest=exact_answer_digest(answer, result),
    )


@pytest.mark.parametrize(
    ("before", "after", "types"),
    [
        ("00123", "123", ("varchar",)),
        ("1000000", "1000001", ("bigint",)),
        ("1.000001", "1.000002", ("decimal(12,6)",)),
        (" code ", "code", ("varchar",)),
    ],
)
def test_exact_changes_are_detected_even_when_the_legacy_digest_and_checks_agree(
    before, after, types
):
    old, new = evaluated([[before]], types), evaluated([[after]], types)
    assert old.verdict == new.verdict == "passed"
    # Keep this digest for rollback; changing its meaning would break old checkpoints.
    assert old.result_digest == new.result_digest
    assert outcome(old, new) == "changed"


def test_exact_comparison_preserves_types_nulls_and_duplicate_rows():
    old = evaluated([["123"]])
    assert outcome(old, evaluated([["123"]], ("bigint",))) == "changed"
    assert outcome(old, evaluated([["123"]], ())) == "changed"
    assert outcome(evaluated([[None]]), evaluated([[""]])) == "changed"
    assert outcome(evaluated([[None]]), evaluated([["null"]])) == "changed"
    assert outcome(old, evaluated([["123"], ["123"]])) == "changed"


def test_row_order_is_irrelevant_and_a_saved_exact_digest_stays_comparable():
    old = evaluated([["b"], [None], ["a"], ["a"]])
    new = evaluated([["a"], ["b"], ["a"], [None]])
    saved = EvaluationAnswer.model_validate_json(new.model_dump_json())
    assert outcome(old, saved) == "unchanged"


@pytest.mark.parametrize(
    ("left", "right"),
    [("", ""), ("", "known"), ("known", ""), ("unknown", "known"), ("unknown", "unknown")],
)
@pytest.mark.parametrize("new_value", ["123", "456"])
def test_missing_legacy_or_unsupported_digests_never_claim_a_change_or_no_change(
    left, right, new_value
):
    old, new = evaluated([["123"]]), evaluated([[new_value]])
    for record, kind in [(old, left), (new, right)]:
        if kind == "":
            stored = record.model_dump()
            stored.pop("exact_result_digest")
            legacy = EvaluationAnswer.model_validate(stored)
            assert "exact_result_digest" not in legacy.model_dump()
            record.exact_result_digest = legacy.exact_result_digest
        elif kind == "unknown":
            record.exact_result_digest = record.exact_result_digest.replace("v1:", "v2:", 1)
    assert outcome(old, new) == "unverified"


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        ("failed", "passed", "improved"),
        ("passed", "failed", "regressed"),
        ("unverified", "passed", "unverified"),
        ("passed", "unverified", "unverified"),
    ],
)
def test_check_verdict_transitions_do_not_require_comparable_digests(before, after, expected):
    old = EvaluationAnswer(status="answered", verdict=before)
    new = EvaluationAnswer(status="answered", verdict=after)
    assert outcome(old, new) == expected


@pytest.mark.parametrize("engine", ["direct", "ontop"])
@pytest.mark.parametrize(
    ("limit", "total", "whole"),
    [
        # Counted past the runner's cap: the screen alone cut it, its order kept.
        (" LIMIT 1001", 1100, "SELECT a FROM dw.t ORDER BY a"),
        # Not counted: its writer's own limit, the newest rows chosen inside it, a count failed.
        (" LIMIT 1001", None, None),
        # Said to be no more than the row shown: a record that counts nothing past it.
        (" LIMIT 1001", 1, None),
        (" LIMIT 1001", 0, None),
        (" LIMIT 1001", 2, "SELECT a FROM dw.t ORDER BY a"),
        (" LIMIT 500", 1100, None),
        ("", None, "SELECT a FROM dw.t ORDER BY a"),
    ],
)
def test_only_the_runners_cap_is_taken_off_a_later_paths_sql(engine, limit, total, whole):
    cut = Answer(
        question="Values",
        knowledge_version=1,
        status="answered",
        engine=engine,
        sql=f"SELECT a FROM dw.t ORDER BY a{limit}",
        columns=["a"],
        rows=[["1"]],
        total_rows=total,
        notes=[note("answer.truncated", limit=1000)],
    )
    assert full_sql(cut) == whole
    assert full_sql(cut.model_copy(update={"notes": []})) is None
