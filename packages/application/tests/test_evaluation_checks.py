import pytest

from application.knowledge.evaluation_checks import check_answer, overall
from application.knowledge.evaluation_models import CheckResult, EvaluationCheck
from core.analysis.athena import QueryResult
from core.query.answer import Answer


def answer(rows=None, **kw):
    return Answer(
        question="매출",
        status="answered",
        knowledge_version=1,
        columns=["revenue"],
        rows=rows if rows is not None else [["12"]],
        **kw,
    )


def test_numeric_failure_is_not_hidden_by_a_fast_answer():
    found = answer()
    number = check_answer(EvaluationCheck(kind="number", minimum=20), "매출", found, 30, None)
    latency = check_answer(
        EvaluationCheck(kind="latency", maximum=100, required=False), "매출", found, 30, None
    )
    assert number.verdict == "failed" and latency.verdict == "passed"
    assert overall([number, latency]) == "failed"


def test_null_and_multiple_rows_are_not_accepted_as_a_scalar_zero():
    check = EvaluationCheck(kind="number", maximum=0)
    assert check_answer(check, "", answer([[None]]), 0, None).verdict == "failed"
    assert check_answer(check, "", answer([["0"], ["1"]]), 0, None).verdict == "unverified"


def test_sql_check_compares_results_not_spelling_and_checks_full_rows():
    check = EvaluationCheck(kind="sql_result", value="SELECT revenue FROM shop.sales")
    actual = answer([["12"], ["15"]], sql="select amount as revenue from shop.sales")
    assert (
        check_answer(
            check,
            "",
            actual,
            0,
            lambda _: QueryResult(["revenue"], [["15"], ["12"]], 0),
        ).verdict
        == "passed"
    )
    assert (
        check_answer(
            check,
            "",
            actual,
            0,
            lambda _: QueryResult(["revenue"], [["12"], ["16"]], 0),
        ).verdict
        == "failed"
    )
    assert (
        check_answer(
            check,
            "",
            actual,
            0,
            lambda _: QueryResult(["revenue"], [["12"]], 0, truncated=True),
        ).verdict
        == "unverified"
    )


def test_sql_order_is_a_case_requirement():
    check = EvaluationCheck(kind="sql_result", value="SELECT revenue FROM shop.sales", ordered=True)
    assert (
        check_answer(
            check,
            "",
            answer([["12"], ["15"]]),
            0,
            lambda _: QueryResult(["revenue"], [["15"], ["12"]], 0),
        ).verdict
        == "failed"
    )


def test_judge_error_is_missing_evidence_and_the_score_has_its_own_threshold():
    check = EvaluationCheck(kind="semantic", value="결제한 사용자", threshold=0.9)
    assert (
        check_answer(
            check,
            "",
            answer(),
            0,
            None,
            lambda *_: (0.8, "집계 대상이 다릅니다."),
        ).verdict
        == "failed"
    )
    assert check_answer(check, "", answer(), 0, None).verdict == "unverified"
    assert (
        overall([CheckResult(kind="semantic", required=True, verdict="unverified")]) == "unverified"
    )


def test_no_case_passes_with_observations_alone():
    assert overall([CheckResult(kind="latency", required=False, verdict="passed")]) == "unverified"


@pytest.mark.parametrize("kind", ["contains", "not_contains", "rubric", "semantic", "sql_result"])
def test_empty_expectations_are_rejected(kind):
    with pytest.raises(ValueError):
        EvaluationCheck(kind=kind)
