"""Offline preview cannot initialize live services or quietly prepare a version."""

import json
import sys
from pathlib import Path

import pytest

from application.tests.test_reference_repair import repair as _repair

repair = _repair

sys.path.insert(0, str(Path(__file__).parents[1]))
try:
    import repair_knowledge_references as cli
finally:
    sys.path.pop(0)


def test_offline_preview_never_connects_to_services(repair, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "services", lambda: pytest.fail("Offline preview connected"))
    version = repair.knowledge.active("p")
    snapshot = json.loads(repair.artifacts.get_json(version.snapshot_key))
    path, output = tmp_path / "knowledge.json", tmp_path / "report.json"
    path.write_text(json.dumps({"snapshot": snapshot, "version": version.model_dump(mode="json")}))
    cli.main(["preview", "p", "--snapshot", str(path), "--out", str(output)])
    summary = json.loads(capsys.readouterr().out)
    assert summary["safe"] and summary["removed_pairs"] == 2
    assert summary["priority_pairs"] == [1, 0]
    assert json.loads(output.read_text())["normalization"]["changed"]
    with pytest.raises(ValueError, match="different project"):
        cli.main(["preview", "other", "--snapshot", str(path)])


def test_preparation_requires_both_parts_of_the_reviewed_basis():
    with pytest.raises(SystemExit):
        cli.parser().parse_args(["prepare", "p"])
    with pytest.raises(SystemExit):
        cli.parser().parse_args(["prepare", "p", "--expected-version", "1"])
