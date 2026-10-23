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


@pytest.mark.parametrize("required", [False, True])
@pytest.mark.parametrize("kind", ["status", "latency", "scan_bytes", "not_contains"])
def test_no_case_passes_with_observations_alone(kind, required):
    assert overall([CheckResult(kind=kind, required=required, verdict="passed")]) == "unverified"


def test_an_optional_correctness_check_cannot_make_status_only_requirements_pass():
    assert (
        overall(
            [
                CheckResult(kind="status", required=True, verdict="passed"),
                CheckResult(kind="number", required=False, verdict="failed"),
            ]
        )
        == "unverified"
    )


@pytest.mark.parametrize("kind", ["contains", "not_contains", "rubric", "semantic", "sql_result"])
def test_empty_expectations_are_rejected(kind):
    with pytest.raises(ValueError):
        EvaluationCheck(kind=kind)


def test_a_refusal_cannot_pass_on_latency_scan_or_absent_words():
    refused = Answer(question="count", status="not_answerable", knowledge_version=1)
    checks = [
        EvaluationCheck(kind="latency", maximum=5000),
        EvaluationCheck(kind="scan_bytes", maximum=1000),
        EvaluationCheck(kind="not_contains", value="forbidden"),
    ]
    results = [check_answer(c, "count", refused, 50, None) for c in checks]
    assert overall(results, refused.status) != "passed"
    status = check_answer(
        EvaluationCheck(kind="status", value="not_answerable"), "", refused, 50, None
    )
    assert overall([status, results[0]], refused.status) == "unverified"
    refused.message = "업무 정의가 없습니다."
    reason = check_answer(
        EvaluationCheck(kind="contains", value="업무 정의가 없습니다."), "", refused, 50, None
    )
    assert overall([status, reason, results[0]], refused.status) == "passed"


def test_excluded_text_is_checked_beyond_the_twentieth_preview_row():
    found = answer([["ordinary"]] * 20 + [["forbidden value"]])
    check = EvaluationCheck(kind="not_contains", value="forbidden")
    assert check_answer(check, "", found, 0, None).verdict == "failed"


def test_a_display_cap_is_unverified_until_full_rows_are_supplied():
    from core.query.notes import note

    found = answer([[str(i)] for i in range(1000)], notes=[note("answer.truncated", limit=1000)])
    count = EvaluationCheck(kind="row_count", minimum=1005, maximum=1005)
    assert check_answer(count, "", found, 0, None).verdict == "unverified"
    full = QueryResult(["revenue"], [[str(i)] for i in range(1005)], 0)
    assert check_answer(count, "", found, 0, None, actual=full).verdict == "passed"


def test_sql_comparison_allows_a_fixed_date_column_omitted_from_the_answer():
    check = EvaluationCheck(
        kind="sql_result", value="SELECT day, revenue FROM shop.sales WHERE day = DATE '2026-08-01'"
    )
    expected = QueryResult(["day", "revenue"], [["2026-08-01", "12"]], 0, types=("date", "bigint"))
    assert check_answer(check, "", answer(), 0, lambda _: expected).verdict == "passed"


def test_a_question_asked_back_is_graded_once():
    from application.knowledge.evaluation_checks import grader_view
    from core.query.spec import Clarification

    asked = "어느 지역의 상점으로 볼까요?"
    found = Answer(
        question="상점 수",
        status="needs_clarification",
        knowledge_version=1,
        message=asked,
        clarification=Clarification(kind="choice", term="상점", question=asked),
    )
    assert grader_view(found).text.count(asked) == 1
    other = found.model_copy(update={"message": "상점이 두 지역에 있습니다."})
    shown = grader_view(other).text
    assert shown.count(asked) == 1 and "두 지역" in shown


def test_a_long_correct_answer_is_graded_on_a_bounded_view_that_says_what_it_left_out():
    import json

    from application.knowledge.evaluation_checks import HARD_LIMIT, grader_view

    rows = [[f"상점-{i:04d}", str(1000 + i)] for i in range(3000)]
    rows[1700] = ["상점-1700", "19141"]
    long = "요약 " + "설명 " * 3000 + "맺음말 합계 88,123"
    found = Answer(
        question="상점별 매출",
        status="answered",
        knowledge_version=1,
        message=long,
        columns=["shop", "revenue"],
        rows=rows,
    )
    view = grader_view(found, "상점-1700의 매출은 19,141입니다.")
    assert len(view.text) <= HARD_LIMIT
    shown = json.loads(view.text)
    kept = {r["row"]: r["cells"] for r in shown["rows"]}
    # The row the reference names, the first and the last rows, and the text's ends.
    assert kept[1701] == ["상점-1700", "19141"] and 1 in kept and 3000 in kept
    assert shown["content"][0].startswith("요약") and "88,123" in shown["content"][0]
    assert shown["total_rows"] == 3000
    # What was left out is said to the grader and to whoever reads the verdict.
    assert view.omitted and shown["omitted"].count("행") >= 1
    assert f"결과 3,000행 중 {3000 - len(kept):,}행" in view.omitted


def test_a_response_within_the_bound_is_sent_whole_and_unmarked():
    from application.knowledge.evaluation_checks import grader_view

    view = grader_view(answer([["12"], ["15"]]), "12")
    assert view.omitted == "" and "omitted" not in view.text


def test_numbers_from_the_omitted_middle_of_a_long_text_are_kept():
    import json

    from application.knowledge.evaluation_checks import grader_view

    middle = "가" * 3000 + " 7,461 " + "나" * 3000
    view = grader_view(
        Answer(question="q", status="answered", knowledge_version=1, message=middle), "7,461"
    )
    shown = json.loads(view.text)
    assert "7,461" not in shown["content"][0] and "7,461" in shown["numbers_in_omitted_text"]
    assert "가운데" in view.omitted


def test_an_accepted_ask_back_is_judged_by_its_grade_alone():
    from application.knowledge.evaluation_checks import grade_clarification
    from core.query.spec import Clarification

    asked = Answer(
        question="매출",
        status="needs_clarification",
        knowledge_version=1,
        message="어느 지역으로 볼까요?",
        clarification=Clarification(kind="choice", term="매출", question="어느 지역으로 볼까요?"),
    )
    seen = []

    def judge(check, question, answer):
        seen.append(check)
        return 0.9, "지역을 묻습니다."

    grade = grade_clarification(["지역", "서비스"], "매출", asked, judge)
    assert grade.verdict == "passed" and grade.reason == "지역을 묻습니다."
    assert "지역, 서비스" in seen[0].value and seen[0].kind == "rubric"
    failed = CheckResult(kind="number", required=True, verdict="failed")
    assert overall([failed], asked.status, grade) == "passed"
    other = grade_clarification(["기간"], "매출", asked, lambda *_: (0.1, "지역을 묻습니다."))
    assert overall([failed], asked.status, other) == "failed"
    unjudged = grade_clarification(["지역"], "매출", asked, None)
    assert overall([], asked.status, unjudged) == "unverified"
    # Only an ask-back is judged by it; an answer keeps its checks.
    assert overall([failed], "answered", grade) == "failed"
    assert overall([failed], "not_answerable", grade) == "failed"


def test_an_ask_back_is_graded_by_the_choice_it_asks_with_the_options_shown():
    """Graded by meaning, the grader reads the options the person would choose from: an
    ask-back naming its choice by another word, or only by its options, still asks it."""
    from application.knowledge.evaluation_checks import (
        clarification_criterion,
        grade_clarification,
    )
    from core.query.spec import Clarification, Option

    criterion = clarification_criterion(["지역", "서비스"])
    assert "뜻으로" in criterion.value and "선택지" in criterion.value
    assert not criterion.required
    question = "어느 제품으로 볼까요?"
    asked = Answer(
        question="사용량",
        status="needs_clarification",
        knowledge_version=1,
        message=question,
        clarification=Clarification(
            kind="choice",
            term="사용량",
            question=question,
            options=[
                Option(label="알파", description="첫째 서비스의 단말"),
                Option(label="베타", description=""),
            ],
        ),
    )
    shown = []

    def judge(check, question, answer):
        shown.append(answer.message)
        return 1.0, "서비스를 고르게 합니다."

    grade = grade_clarification(["서비스"], "사용량", asked, judge)
    assert grade.verdict == "passed" and grade.required
    assert shown == [f"{question}\n\n선택지:\n- 알파: 첫째 서비스의 단말\n- 베타"]
    # The graded answer itself is unchanged.
    assert asked.message == question


def test_a_share_said_as_a_percentage_is_graded_on_its_kept_value_and_its_words():
    """A share shown as 39.49% keeps 0.3949 in its rows (core readings): a number check
    reads the value, a text check finds either form."""
    shown = Answer(
        question="비율", status="answered", knowledge_version=1, columns=["비율"],
        rows=[["0.3949"]], column_readings=["percent"], message="비율은 39.49%입니다.",
    )  # fmt: skip
    number = EvaluationCheck(kind="number", minimum=0.39, maximum=0.4)
    assert check_answer(number, "비율", shown, 0, None).verdict == "passed"
    for said in ("0.3949", "39.49%"):
        check = EvaluationCheck(kind="contains", value=said)
        assert check_answer(check, "비율", shown, 0, None).verdict == "passed", said
