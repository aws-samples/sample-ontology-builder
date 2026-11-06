"""Public summaries preserve measurements while pinning the complete local evidence."""

import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
from evaluation_artifacts import main, summarize_file, summary, write_reports


@pytest.fixture
def compilation():
    return {
        "schema_version": 1,
        "measured_at_utc": "2026-11-05T12:00:00+00:00",
        "base_ref": "HEAD",
        "base_commit": "a" * 40,
        "fingerprint_scope": "code-config-v2",
        "base_fingerprint": "b" * 64,
        "current_fingerprint": "c" * 64,
        "counts": {"unique_compile_inputs": 1, "unique_excluded_inputs": 2},
        "status_transitions": {"compiled->compiled": 1},
        "behavior_transitions": {"compiled->compiled": 1},
        "both_compiled_sql": {"identical": 1},
        "current_ambiguity_dispositions": {},
        "current_ambiguity_structural_causes": {},
        "method": {"offline": True, "limitations": "not answer accuracy"},
        "cases": [{"case_hash": "PRIVATE PER-CASE DETAIL"}],
        "excluded": [
            {"case_hash": "PRIVATE DETAIL", "excluded": "missing_snapshot"},
            {"case_hash": "OTHER PRIVATE DETAIL", "excluded": "missing_snapshot"},
        ],
        "unexpected_field": "PRIVATE FIELD",
    }


def test_existing_full_bytes_are_immutable_and_reproduce_the_same_summary(compilation, tmp_path):
    full, output = tmp_path / "full.json", tmp_path / "summary.json"
    # Deliberately non-canonical JSON: the digest must describe original bytes,
    # including whitespace, rather than a re-encoded JSON object.
    payload = (json.dumps(compilation, indent=4) + "\n\n").encode()
    full.write_bytes(payload)
    main(["--kind", "compile-impact", "--full", str(full), "--summary-out", str(output)])
    first = output.read_bytes()
    result = json.loads(first)
    assert full.read_bytes() == payload
    assert result["full_report"] == {
        "sha256": hashlib.sha256(payload).hexdigest(),
        "bytes": len(payload),
        "schema_version": 1,
    }
    assert result["counts"] == compilation["counts"]
    assert result["method"] == compilation["method"]
    assert result["excluded_unique_inputs_by_reason"] == {"missing_snapshot": 2}
    assert b"PRIVATE" not in first
    summarize_file("compile-impact", full, output)
    assert output.read_bytes() == first
    args = [
        "--kind",
        "compile-impact",
        "--full",
        str(full),
        "--summary-out",
        str(output),
        "--check",
    ]
    main(args)
    full.write_bytes(payload + b"\n")
    with pytest.raises(SystemExit) as error:
        main(args)
    assert error.value.code == 2
    assert output.read_bytes() == first


@pytest.mark.parametrize("kind", ["compile-impact", "real-gold-retrieval"])
def test_summaries_cannot_be_relabelled_as_full_reports(kind, compilation, tmp_path):
    compiled = summary("compile-impact", json.dumps(compilation).encode())
    full, output = tmp_path / "full.json", tmp_path / "summary.json"
    with pytest.raises(ValueError, match="full report"):
        write_reports(kind, compiled, full, output)
    assert not full.exists() and not output.exists()


@pytest.mark.parametrize("alias", ["same", "symlink", "hardlink"])
def test_full_evidence_cannot_be_overwritten_by_its_summary(alias, compilation, tmp_path):
    full, output = tmp_path / "full.json", tmp_path / "summary.json"
    original = json.dumps(compilation).encode()
    full.write_bytes(original)
    if alias == "same":
        output = full
    elif alias == "symlink":
        output.symlink_to(full)
    else:
        output.hardlink_to(full)
    with pytest.raises(ValueError, match="different files"):
        summarize_file("compile-impact", full, output)
    assert full.read_bytes() == original


def test_incomplete_full_report_cannot_reuse_an_aggregate(compilation):
    compilation["cases"] = []
    with pytest.raises(ValueError, match="case count"):
        summary("compile-impact", json.dumps(compilation).encode())


def test_unfitted_retrieval_is_not_counted_as_zero_token_success():
    report = {
        "schema": 1,
        "execution": "offline",
        "reference_source": "gold_sql",
        "manifest_sha256": "a" * 64,
        "code_sha256": "b" * 64,
        "most": 8,
        "counts": {"measured_cases": 2},
        "gold_authorship": {"reviewer": 2},
        "sql_extraction": {},
        "summary": {"production": {"methods": {"bm25": {"cases": 2, "fits": 1}}}},
        "limitations": ["not answer accuracy"],
        "cohorts": [
            {
                "snapshot_file_sha256": "c" * 64,
                "gold_file_sha256": "d" * 64,
                "tables": 100,
                "counts": {"measured_cases": 2},
                "gold_authorship": {"reviewer": 2},
                "modes": {
                    "production": {
                        "production_linking_needed": True,
                        "rows": [
                            {"retriever": "bm25", "fit": True, "catalog_tokens": 120},
                            {"retriever": "bm25", "fit": False},
                        ],
                    }
                },
            }
        ],
    }
    result = summary("real-gold-retrieval", json.dumps(report).encode())
    assert result["fitted_catalog_tokens_total"] == {"production": {"bm25": 120}}
    assert result["summary"] == report["summary"]
    assert result["limitations"] == report["limitations"]
    assert result["cohorts"][0]["production_linking_needed"] is True
    assert "rows" not in json.dumps(result)
