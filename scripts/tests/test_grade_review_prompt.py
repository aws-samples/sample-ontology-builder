"""The live prompt probe is judged by results, not only by a compilable shape."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
from grade_review_prompt import FIXTURE, ROOT, matches, token_totals


@pytest.mark.parametrize(
    "status,rows,expected",
    [
        ("answered", [["0.3333333333"]], True),
        ("answered", [["0.25"]], False),
        ("not_answerable", [], False),
        ("answered", [["0.3333333333"], ["0.3333333333"]], False),
    ],
)
def test_numeric_expectation_distinguishes_wrong_denominators(status, rows, expected):
    assert matches({"kind": "ratio", "expected": 1 / 3}, status, rows) is expected


def test_duplicate_groups_are_not_hidden_by_dictionary_conversion():
    case = {"kind": "origin", "expected": {"CA": 2}}
    assert not matches(case, "answered", [["CA", "2"], ["CA", "2"]])


def test_missing_usage_is_unknown_and_cached_input_is_counted_once():
    answers = [
        {
            "model_response": {
                "usage": {
                    "inputTokens": 10,
                    "cacheReadInputTokens": 100,
                    "cacheWriteInputTokens": 50,
                    "outputTokens": 5,
                    "totalTokens": 165,
                }
            }
        },
        {},
    ]
    found = token_totals(answers)
    assert found["all_input_tokens"] == 160
    assert found["outputTokens"] == 5
    assert found["unknown_usage_calls"] == 1


def test_replay_worker_checks_numbers_roles_and_actual_clarification(tmp_path):
    specs = {
        "ratio_default_ko": {
            "answerable": True,
            "measures": [{"metric": "demo.flights.delay_rate", "label": "지연 비율"}],
        },
        "role_origin": {
            "answerable": True,
            "measures": [{"metric": "demo.flights.total", "label": "항공편 수"}],
            "dimensions": [
                {
                    "table": "demo.airports",
                    "column": "state",
                    "label": "출발 주",
                    "via": ["j_49d08f31d9b54f6eb05ab5cc18e57f01"],
                }
            ],
        },
        "role_unspecified": {
            "answerable": True,
            "measures": [{"metric": "demo.flights.total", "label": "항공편 수"}],
            "dimensions": [{"table": "demo.airports", "column": "state", "label": "주"}],
        },
    }
    report = tmp_path / "report.json"
    report.write_text(
        json.dumps(
            {
                "model": "unused",
                "answers": {
                    "candidate": [
                        {"path": "intent", "case": key, "run": 0, "detail": {"spec": spec}}
                        for key, spec in specs.items()
                    ]
                },
            }
        )
    )
    output = tmp_path / "graded.json"
    done = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/grade_review_prompt.py"),
            "--report",
            str(report),
            "--fixture",
            str(FIXTURE),
            "--out",
            str(output),
            "--side",
            "candidate",
            "--core",
            str(ROOT / "packages"),
        ],
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    assert all(item["match"] for item in json.loads(output.read_text()))
