"""An operator's evaluation fails loudly: a worker error, or a body that is not a report,
exits non-zero and leaves no --out file that could be read as a run (knoria_ops.py)."""

import io
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
try:
    import knoria_ops
finally:
    sys.path.pop(0)


class FakeLambda:
    def __init__(self, body, error=False):
        self.response = {"Payload": io.BytesIO(json.dumps(body).encode())}
        if error:
            self.response["FunctionError"] = "Unhandled"

    def invoke(self, **_kwargs):
        return self.response


def evaluate(monkeypatch, tmp_path, worker):
    cases = tmp_path / "cases.jsonl"
    cases.write_text(json.dumps({"id": "c1", "question": "q", "gold_sql": "SELECT 1"}) + "\n")
    out = tmp_path / "report.json"
    monkeypatch.setattr(knoria_ops, "deployed_function", lambda prefix: prefix)
    monkeypatch.setattr(knoria_ops.boto3, "client", lambda *_a, **_k: worker)
    # The report read as a synchronous run's (test_ops_results: the async invocation).
    monkeypatch.setattr(knoria_ops, "invoke_async", knoria_ops.invoke)
    monkeypatch.setattr(
        sys, "argv", ["knoria_ops.py", "evaluate", "p", str(cases), "--out", str(out)]
    )
    return out


def test_a_worker_error_exits_non_zero_and_writes_no_report(monkeypatch, tmp_path):
    out = evaluate(monkeypatch, tmp_path, FakeLambda({"errorMessage": "boom"}, error=True))
    with pytest.raises(SystemExit) as failed:
        knoria_ops.main()
    assert failed.value.code not in (0, None)
    assert not out.exists()
    assert list(tmp_path.glob("*.partial")) == []


def test_a_body_that_is_not_a_report_exits_non_zero_and_writes_nothing(monkeypatch, tmp_path):
    out = evaluate(monkeypatch, tmp_path, FakeLambda({"status": "throttled"}))
    with pytest.raises(SystemExit) as failed:
        knoria_ops.main()
    assert "no report" in str(failed.value.code)
    assert not out.exists()
    assert list(tmp_path.glob("*.partial")) == []


def test_a_report_is_written_whole_with_nothing_left_beside_it(tmp_path):
    out = tmp_path / "report.json"
    knoria_ops.write_report(str(out), {"cases": [], "scored": 0}, "evaluate")
    assert json.loads(out.read_text()) == {"cases": [], "scored": 0}
    assert list(tmp_path.glob("*.partial")) == []


def test_an_evaluation_with_no_case_scored_says_so_instead_of_dividing_by_nothing(
    monkeypatch, tmp_path, capsys
):
    report = {"cases": [], "matched": 0, "scored": 0, "knowledge_version": 1, "key": "k"}
    out = evaluate(monkeypatch, tmp_path, FakeLambda(report))
    knoria_ops.main()
    printed = capsys.readouterr().out
    assert "EX 0/0 = no case scored" in printed and out.exists()


def test_an_evaluation_prints_all_billed_paths_and_its_three_costliest_row_numbers(
    monkeypatch, tmp_path, capsys
):
    report = {
        "cases": [
            {
                "id": "large",
                "billed_bytes": 3_000_000_000,
                "answer_scanned_bytes": 100_000_000,
                "direct": {
                    "billed_bytes": 2_000_000_000,
                    "scanned_bytes": 200_000_000,
                    "match": False,
                },
            },
            {"id": "small", "billed_bytes": 1_000_000_000},
            {"id": "medium", "billed_bytes": 2_000_000_000},
            {"id": "tiny", "billed_bytes": 0},
        ],
        "matched": 0,
        "scored": 4,
        "knowledge_version": 1,
        "key": "synthetic",
        "scanned_bytes": {"answer": 100_000_000, "gold": 400_000_000},
    }
    for case in report["cases"]:
        case.update(status="failed", match=False)
    out = evaluate(monkeypatch, tmp_path, FakeLambda(report))
    knoria_ops.main()
    printed = capsys.readouterr().out
    assert "Scanned: answers 0.100 GB, gold 0.400 GB" in printed
    assert "Billed: total 8.000 GB" in printed
    assert "queryspec: billed 6.000 GB, scanned 0.100 GB" in printed
    assert "direct: billed 2.000 GB, scanned 0.200 GB" in printed
    assert "  case 1: 5.000 GB\n  case 3: 2.000 GB\n  case 2: 1.000 GB" in printed
    assert "  case 4:" not in printed
    assert "large" not in printed and "medium" not in printed
    saved = json.loads(out.read_text())["cases"][0]
    assert saved["id"] == "large" and saved["billed_bytes"] == 3_000_000_000


def test_an_old_report_s_unmetered_runs_are_printed_unknown_and_not_ranked():
    printed = knoria_ops.billing_lines(
        {
            "cases": [
                {"id": "old", "answer_scanned_bytes": 900_000_000, "direct": {"scanned_bytes": 2}},
                {"id": "new", "billed_bytes": 1_000_000_000},
            ]
        }
    )
    assert "Billed: total unknown (known 1.000 GB, 2 unmetered runs)" in printed
    assert "queryspec: billed unknown (known 1.000 GB, 1 unmetered runs)" in printed
    assert "  case 2: 1.000 GB" in printed
    assert "  case 1:" not in printed
    assert "1 case(s) with unknown cost left unranked" in printed
