"""Synthetic contracts for the capture gate; no customer fixtures or external ports."""

import json
import socket
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import check_ontop_role_captures as gate

from core.knowledge.model import KnowledgeSnapshot
from core.query.path import Path as AnswerPath

SOURCE = (
    "SELECT ?bucket (SUM(?amount) AS ?total) WHERE { "
    "?r <urn:bucket> ?bucket; <urn:amount> ?amount } GROUP BY ?bucket"
)
HEAD = (
    "ans1(bucket, total)\n"
    "CONSTRUCT [bucket, total] [bucket/RDF(k,xsd:string), total/RDF(s,xsd:integer)]\n"
    "NATIVE [k, s]"
)
NATIVE = "SELECT bucket AS k, SUM(amount) AS s FROM offline.events GROUP BY bucket"
EXPECTED_SQL = (
    'SELECT "ontop"."k" AS "bucket", "ontop"."s" AS "total" '
    "FROM (SELECT bucket AS k, SUM(amount) AS s FROM offline.events GROUP BY bucket) "
    'AS ontop ORDER BY "total" DESC, "bucket" ASC\nLIMIT 1001'
)


@pytest.fixture
def inputs():
    snapshot = KnowledgeSnapshot(
        project_id="offline",
        version=1,
        created_at="2026-11-07T00:00:00Z",
        analysis_runs=[],
        tables=[],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )
    capture = {
        "sparql": SOURCE,
        "head": HEAD,
        "native_sql": NATIVE,
        "expected_roles": ["dimension", "measure"],
    }
    context = {
        "snapshot_provenance": "synthetic",
        "rows_provenance": "synthetic",
        "today": "2026-11-07",
        "snapshot": snapshot.model_dump(mode="json"),
        "result_stub": {
            "columns": ["bucket", "total"],
            "types": ["varchar", "bigint"],
            "rows": [["group", "7"]],
        },
    }
    expected = {
        "columns": ["bucket", "total"],
        "basis": "The synthetic head declaration and literal SQL above.",
        "sql_sha256": gate.text_hash(EXPECTED_SQL),
    }
    return capture, context, expected


def test_actual_producer_cap_roundtrip_and_private_receipt(inputs):
    report = gate.run_capture(*inputs, "synthetic-code")
    assert report["passed"] and all(report["checks"].values())
    assert report["answer"]["sql"] == EXPECTED_SQL
    assert report["answer"]["column_schema"] == {
        "version": 1,
        "columns": [{"role": "dimension"}, {"role": "measure"}],
    }
    assert report["route_evidence"]["sql_sha256"] == gate.text_hash(EXPECTED_SQL)
    assert report["model_calls"] == report["aws_calls"] == report["sql_executions"] == 0
    assert report["sql_stub_responses"] == report["fixed_model_responses"] == 1


def test_original_cap_copy_schema_loss_is_detected(inputs, monkeypatch):
    original = gate.QuestionRunner.later

    def lossy(self, *args, **kwargs):
        [path] = original(self, *args, **kwargs)

        def run(*values):
            answer = path.run(*values)
            return answer.model_copy(update={"sql": answer.sql})

        return [AnswerPath(path.engine, run)]

    monkeypatch.setattr(gate.QuestionRunner, "later", lossy)
    report = gate.run_capture(*inputs, "synthetic-code")
    assert not report["passed"]
    assert not report["checks"]["expected_roles"]
    assert not report["checks"]["roundtrip_preserves_schema"]
    assert not report["checks"]["no_missing_or_unknown_roles"]


def test_precap_receipt_hash_is_detected(inputs, monkeypatch):
    from application.questions import paths

    # The producer can already carry its cap before this receipt helper. Inject
    # genuinely uncapped receipt text; identity is no longer a missing-cap fault.
    uncapped = EXPECTED_SQL.removesuffix("\nLIMIT 1001")
    assert uncapped != EXPECTED_SQL
    monkeypatch.setattr(paths, "later_sql", lambda sql: uncapped)
    report = gate.run_capture(*inputs, "synthetic-code")
    assert not report["passed"]
    assert report["checks"]["expected_roles"]
    assert not report["checks"]["receipt_is_measured"]
    assert not report["checks"]["receipt_matches_final_sql"]


def test_wrong_expected_roles_are_not_learned_from_running_output(inputs):
    capture, context, expected = inputs
    capture["expected_roles"] = ["measure", "dimension"]
    report = gate.run_capture(capture, context, expected, "synthetic-code")
    assert not report["passed"] and not report["checks"]["expected_roles"]


def test_unexpected_head_order_is_not_repaired_with_result_values(inputs):
    capture, context, expected = inputs
    capture["head"] = HEAD.replace("ans1(bucket, total)", "ans1(total, bucket)")
    report = gate.run_capture(capture, context, expected, "synthetic-code")
    assert not report["passed"]
    assert not report["checks"]["no_missing_or_unknown_roles"]


def test_changing_stub_values_does_not_change_role_or_receipt_decision(inputs):
    capture, context, expected = inputs
    before = gate.run_capture(capture, context, expected, "synthetic-code")
    context["result_stub"]["rows"] = [["different", "-9001"]]
    after = gate.run_capture(capture, context, expected, "synthetic-code")
    assert before["passed"] and after["passed"]
    assert before["answer"]["column_schema"] == after["answer"]["column_schema"]
    assert before["route_evidence"] == after["route_evidence"]


@pytest.mark.parametrize(
    "attempt",
    [
        lambda: socket.create_connection(("offline.invalid", 443)),
        lambda: socket.getaddrinfo("offline.invalid", 443),
        lambda: socket.socket().connect(("127.0.0.1", 9)),
        lambda: socket.socket().connect_ex(("127.0.0.1", 9)),
    ],
)
def test_unexpected_network_ports_are_closed(attempt):
    with gate.no_network() as attempts, pytest.raises(RuntimeError, match="offline_network"):
        attempt()
    assert attempts == ["blocked"]


def write_pin(path, value):
    path.write_text(json.dumps(value))
    return {"path": str(path), "sha256": gate.sha256(path)}


def manifest_for(tmp_path, inputs):
    files = {
        name: write_pin(tmp_path / f"{name}.json", value)
        for name, value in zip(("capture", "context", "expected"), inputs, strict=True)
    }
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "cases": [files],
                "code_pins": [
                    {"path": str(source), "sha256": gate.sha256(source)}
                    for source in gate.runtime_sources()
                ],
            }
        )
    )
    return manifest


def test_manifest_checks_all_pins_before_running_or_creating_output(tmp_path, inputs, monkeypatch):
    manifest = manifest_for(tmp_path, inputs)
    (tmp_path / "context.json").write_text("{}")
    monkeypatch.setattr(gate, "run_capture", lambda *_: pytest.fail("capture must not run"))
    with pytest.raises(ValueError, match="pinned_input_changed"):
        gate.run_manifest(manifest, tmp_path / "result")
    assert not (tmp_path / "result").exists()


def test_manifest_preserves_existing_results_and_writes_only_private_output(tmp_path, inputs):
    manifest = manifest_for(tmp_path, inputs)
    out = tmp_path / "result"
    summary = gate.run_manifest(manifest, out)
    assert summary["passed"] == 1 and summary["failed"] == 0
    assert json.loads((out / "case-001.json").read_text())["passed"]
    before = (out / "summary.json").read_bytes()
    with pytest.raises(FileExistsError):
        gate.run_manifest(manifest, out)
    assert (out / "summary.json").read_bytes() == before


def test_invalid_stub_or_unstated_context_fails_before_model(inputs, monkeypatch):
    capture, context, expected = inputs
    context.pop("snapshot_provenance")
    monkeypatch.setattr(gate.FixedModel, "converse", lambda *_: pytest.fail("model must not run"))
    with pytest.raises(ValueError, match="snapshot_provenance_required"):
        gate.run_capture(capture, context, expected, "synthetic-code")


def test_different_checkouts_runtime_is_rejected(monkeypatch):
    from application.questions import paths

    monkeypatch.setattr(
        paths, "__file__", "/other-checkout/packages/application/questions/paths.py"
    )
    with pytest.raises(ValueError, match="runtime_from_different_checkout"):
        gate.runtime_sources()
