import hashlib
import json
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
from check_question_suite import check, month_start, questions


def receipt(value="3", status="answered"):
    return {
        "id": "q",
        "question": "recent year visits",
        "asked_at": "2024-03-01T01:00:00+00:00",
        "status": status,
        "answer": {
            "status": status,
            "rows": [[value]],
            "spec": {"period": {"start": "2023-03-01", "end": "2024-02-29"}},
        },
    }


@pytest.fixture
def reference(tmp_path):
    content = (
        b"Id,START\n"
        b"before,2023-02-28T23:59:59Z\n"
        b"start,2023-03-01T00:00:00Z\n"
        b"middle,2023-10-25T12:00:00Z\n"
        b"middle,2023-10-25T12:00:00Z\n"
        b"end,2024-02-29T23:59:59Z\n"
        b"today,2024-03-01T00:00:00Z\n"
    )
    (tmp_path / "visits.csv").write_bytes(content)
    return {
        "q": "recent year",
        "expect": "answer",
        "gold_source": {
            "kind": "recent_calendar_months_csv",
            "file": "visits.csv",
            "sha256": hashlib.sha256(content).hexdigest(),
            "question_timezone": "Asia/Seoul",
            "months": 12,
            "date_column": "START",
            "distinct_column": "Id",
        },
    }


def test_the_csv_supplies_an_independent_count_at_calendar_boundaries(tmp_path, reference):
    result = check([receipt()], reference, tmp_path)
    assert (result.outcome, result.expected, result.reference_day) == ("PASS", 3, "2024-03-01")
    assert result.source_sha256 == reference["gold_source"]["sha256"]
    assert check([receipt("435")], reference, tmp_path).outcome == "FAIL"
    assert check([receipt("3.1")], reference, tmp_path).outcome == "FAIL"
    wrong = receipt()
    wrong["answer"]["spec"]["period"]["start"] = "2023-03-02"
    assert (
        check([wrong], reference, tmp_path).outcome == "FAIL"
    )  # even the same value is insufficient


@pytest.mark.parametrize(
    "problem", ["missing", "changed", "bad_time", "missing_period", "incomplete"]
)
def test_an_unavailable_reference_never_passes_or_becomes_an_application_failure(
    tmp_path,
    reference,
    problem,
):
    found = receipt()
    path = tmp_path / "visits.csv"
    if problem == "missing":
        path.unlink()
    elif problem == "changed":
        path.write_text("modified")
    elif problem == "bad_time":
        found["asked_at"] = "2024-03-01"  # no execution timezone
    elif problem == "missing_period":
        found["answer"]["spec"] = None
    else:
        path.write_text("Id,START\nid\n")
        reference["gold_source"]["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    assert check([found], reference, tmp_path).outcome == "UNVERIFIED"


def test_execution_time_wins_over_queue_time_across_midnight(tmp_path, reference):
    found = receipt()
    found["asked_at"] = "2024-02-29T14:59:00Z"
    found["started_at"] = "2024-02-29T15:01:00Z"
    assert check([found], reference, tmp_path).outcome == "PASS"
    found.pop("started_at")
    assert check([found], reference, tmp_path).outcome == "FAIL"


def test_month_arithmetic_is_not_always_365_days():
    assert month_start(date(2024, 3, 1), 12) == date(2023, 3, 1)
    assert month_start(date(2024, 2, 29), 12) == date(2023, 2, 28)
    assert month_start(date(2026, 1, 31), 2) == date(2025, 11, 30)


@pytest.mark.parametrize("reference", [None, {}, "unsupported"])
def test_invalid_reference_configuration_is_unverified_not_an_application_failure(
    tmp_path, reference
):
    expected = {"q": "recent year", "expect": "answer", "gold_source": reference}
    assert check([receipt()], expected, tmp_path).outcome == "UNVERIFIED"


@pytest.mark.parametrize("status", ["failed", "cancelled", "running", "not_answerable"])
def test_nonanswers_do_not_pass_an_answer_case_without_a_number(tmp_path, status):
    expectation = {"q": "recent year", "expect": "answer"}
    assert check([receipt(None, status)], expectation, tmp_path).outcome == "FAIL"


def test_legacy_values_clarifications_and_missing_questions_still_apply(tmp_path):
    expectation = {"q": "recent year", "expect": "any", "gold_any": [6, 8]}
    assert check([receipt("6")], expectation, tmp_path).outcome == "PASS"
    assert check([receipt("35")], expectation, tmp_path).outcome == "FAIL"
    assert check([receipt(None, "needs_clarification")], expectation, tmp_path).outcome == "PASS"
    assert check([], expectation, tmp_path).outcome == "FAIL"
    expectation["no_clarify"] = True
    assert check([receipt(None, "needs_clarification")], expectation, tmp_path).outcome == "FAIL"


def test_metadata_is_ignored_and_the_same_questions_final_receipt_is_used(tmp_path):
    log = "INFO " + json.dumps({"message": "metadata"})
    log += "\n" + json.dumps(receipt(None, "running"))
    log += "\n" + json.dumps(receipt("3"))
    found = questions(log)
    assert len(found) == 1 and found[0]["status"] == "answered"
    duplicate = {**receipt(), "id": "another"}
    expectation = {"q": "recent year", "expect": "answer", "gold": 3}
    assert check([*found, duplicate], expectation, tmp_path).outcome == "FAIL"
