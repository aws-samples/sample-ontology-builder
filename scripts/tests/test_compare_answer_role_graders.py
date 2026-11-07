import copy
import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import check_answer_roles as checker
import compare_answer_role_graders as paired


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def pin(path):
    return {"path": str(path), "sha256": paired.sha256(path)}


def write(path, data):
    path.write_text(json.dumps(data))
    return pin(path)


def prepared(tmp_path, engine="queryspec", route=None, schema=True):
    baseline = tmp_path / "baseline.py"
    baseline.write_text(
        "from types import SimpleNamespace\ncalls = 0\n"
        "def check(records, expected, base):\n"
        "    global calls\n    calls += 1\n"
        "    return SimpleNamespace(outcome='PASS', reason='old fixture')\n"
    )
    body = {
        "engine": engine,
        "columns": ["new"],
        "column_types": ["bigint"],
        "rows": [["30"]],
        "knowledge_version": 1,
        "source": "source",
        "sql": "sql",
    }
    if schema:
        body["column_schema"] = {"version": 1, "columns": [{"role": "measure"}]}
    records = [{"id": "r", "question": "question", "status": "answered", "answer": body}]
    record_pin = write(tmp_path / "receipts.json", records)
    old_gold = write(tmp_path / "old.json", [{"q": "question", "expect": "answer", "gold": 30}])
    new_gold = write(tmp_path / "new.json", [{"q": "question", "expect": "answer", "gold": 30}])
    questions = tmp_path / "questions.txt"
    questions.write_text("question\n")
    plan = {
        "total_questions": 1,
        "cases": [
            {
                "id": "case-0",
                "suite": "synthetic",
                "index": 0,
                "question_sha256": digest("question"),
                "supported": True,
            }
        ],
        "route_policy": {"allowed_unsupported_reasons": ["computed_group", "nested_select"]},
    }
    execution = {
        "schema_version": 1,
        "plan": write(tmp_path / "plan.json", plan),
        "candidate_sha256": "candidate",
        "checkers": {"old": pin(baseline), "new": pin(Path(checker.__file__))},
        "suites": [
            {
                "name": "synthetic",
                "count": 1,
                "baseline_expected": old_gold,
                "expected": new_gold,
                "questions": pin(questions),
                "reference_base": str(tmp_path),
            }
        ],
    }
    execution_path = tmp_path / "execution.json"
    write(execution_path, execution)
    evidence = {}
    if route:
        evidence["case-0"] = {
            "candidate_sha256": "candidate",
            "source_sha256": digest("source"),
            "sql_sha256": digest("sql"),
            "knowledge_version": 1,
            **route,
        }
    batch = {
        "schema_version": 1,
        "execution_sha256": paired.sha256(execution_path),
        "complete": True,
        "suites": [
            {
                "name": "synthetic",
                "receipts": record_pin,
                "route_evidence": write(tmp_path / "routes.json", evidence),
            }
        ],
    }
    batch_path = tmp_path / "batch.json"
    write(batch_path, batch)
    return execution_path, batch_path


def test_both_graders_run_once_on_same_receipts_and_no_automatic_approval(tmp_path, monkeypatch):
    execution, batch = prepared(tmp_path)
    calls = []
    original = checker.check

    def seen(*args):
        calls.append(copy.deepcopy(args[0]))
        return original(*args)

    monkeypatch.setattr(checker, "check", seen)
    report = paired.compare(execution, batch)
    assert len(calls) == 1
    assert sys.modules["pinned_previous_role_checker"].calls == 1
    assert report["summary"]["transitions"]["PASS"]["PASS"] == 1
    assert report["summary"]["new"]["UNVERIFIED"] == 0
    assert report["approval"]["ready"] is False


@pytest.mark.parametrize(
    "engine,route,measurement",
    [
        ("direct", None, "route_not_measured"),
        ("ontop", {"status": "unsupported", "reason": "computed_group"}, "route_not_measured"),
        ("ontop", {"status": "unsupported", "reason": "parse_failed"}, "invalid"),
        ("ontop", {"status": "invalid", "reason": "missing_head"}, "invalid"),
        ("ontop", {"status": "unsupported", "reason": "temporal_group"}, "invalid"),
        ("ontop", None, "invalid"),
        ("queryspec", None, "measured"),
    ],
)
def test_route_exceptions_never_rewrite_raw_unverified(engine, route, measurement, tmp_path):
    execution, batch = prepared(tmp_path, engine, route, schema=False)
    report = paired.compare(execution, batch)
    row = report["cases"][0]
    assert row["new"] == "UNVERIFIED"
    assert row["measurement_status"] == measurement
    assert report["summary"]["new"]["UNVERIFIED"] == 1
    assert report["summary"]["supported_unexpected_unverified"] == (
        measurement != "route_not_measured"
    )


def test_simple_ontop_evidence_is_bound_to_actual_result_and_candidate(tmp_path):
    execution, batch = prepared(tmp_path, "ontop", {"status": "supported"})
    report = paired.compare(execution, batch)
    assert report["cases"][0]["measurement_status"] == "measured"
    manifest = json.loads(batch.read_text())
    path = Path(manifest["suites"][0]["route_evidence"]["path"])
    evidence = json.loads(path.read_text())
    evidence["case-0"]["sql_sha256"] = "different"
    manifest["suites"][0]["route_evidence"] = write(path, evidence)
    write(batch, manifest)
    report = paired.compare(execution, batch)
    assert report["summary"]["route_evidence_violations"] == 1


@pytest.mark.parametrize("problem", ["partial", "missing_suite", "changed_receipt", "wrong_count"])
def test_partial_or_unpinned_batches_cannot_be_reported_as_a_pass(tmp_path, problem):
    execution, batch = prepared(tmp_path)
    data = json.loads(batch.read_text())
    if problem == "partial":
        data["complete"] = False
    elif problem == "missing_suite":
        data["suites"] = []
    else:
        path = Path(data["suites"][0]["receipts"]["path"])
        path.write_text("[]")
        if problem == "wrong_count":
            data["suites"][0]["receipts"] = pin(path)
    write(batch, data)
    with pytest.raises(ValueError):
        paired.compare(execution, batch)


def test_cli_cannot_overwrite_and_regrade_an_existing_comparison(tmp_path, capsys):
    execution, batch = prepared(tmp_path)
    out = tmp_path / "paired.json"
    argv = ["--execution", str(execution), "--batch", str(batch), "--out", str(out)]
    assert paired.main(argv) == 0
    assert "question" not in capsys.readouterr().out.replace('"questions"', "")
    with pytest.raises(ValueError, match="already_exists"):
        paired.main(argv)
