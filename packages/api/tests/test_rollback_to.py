"""mise run rollback-to: no rollback while a knowledge candidate waits."""

import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

from knoria_api.analysis_store import AnalysisRun, DynamoAnalysisRepository
from knoria_api.artifacts import InMemoryArtifactStore
from knoria_api.knowledge_store import DynamoKnowledgeRepository, publish_version
from knoria_core.knowledge.model import KnowledgeSnapshot, TermKnowledge

sys.path.insert(0, str(Path(__file__).parents[3] / "scripts"))
import rollback_to

TABLE = "knoria-rollback-to"
AT = datetime(2026, 9, 28, tzinfo=UTC)


@pytest.fixture
def table(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-northeast-2")
    for name in ("AWS_PROFILE", "AWS_REGION"):
        monkeypatch.delenv(name, raising=False)
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName=TABLE,
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK")],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
        )
        yield TABLE


def snapshot(project, version, *terms):
    return KnowledgeSnapshot(
        project_id=project,
        version=version,
        created_at=AT,
        analysis_runs=["run"],
        tables=[],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
        terms=[
            TermKnowledge(term=t, meaning=t, source="", added_by="", added_at=AT) for t in terms
        ],
    )


def published(table, project, *, candidates):
    knowledge, artifacts = DynamoKnowledgeRepository(table), InMemoryArtifactStore()
    publish_version(
        artifacts, knowledge, snapshot(project, 1), origin="r", applied="a", replaces=None
    )
    for number in range(2, 2 + candidates):
        publish_version(
            artifacts,
            knowledge,
            snapshot(project, number, f"t{number}"),
            origin="run",
            applied="a",
            replaces=1,
            candidate=True,
        )


@pytest.fixture
def tree(tmp_path):
    """A clean checkout: a repository of its own, one commit."""

    def git(*args):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)

    git("init", "-q")
    (tmp_path / "mise.toml").write_text("")
    git("add", ".")
    git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "release")
    git("tag", "release")
    return tmp_path


def test_every_waiting_candidate_is_discarded_before_the_deploy_runs(table, tree, capsys):
    published(table, "p1", candidates=2)
    published(table, "p2", candidates=1)
    deployed = []

    def deploy(where):
        # By the time the release rolled back to runs, no candidate waits.
        deployed.append((where, rollback_to.waiting(table)))
        return 0

    assert rollback_to.rollback("release", tree, table, deploy=deploy) == 0
    assert deployed == [(tree, [])]
    printed = capsys.readouterr().out
    assert "discarded 3 waiting candidate(s)" in printed
    assert "p1 v2" in printed and "p1 v3" in printed and "p2 v2" in printed
    [version] = [v for v in DynamoKnowledgeRepository(table).list("p1") if v.version == 2]
    assert version.status == "discarded"
    assert (version.decisions[-1].by, version.decisions[-1].reason[:20]) == (
        "rollback",
        "rollback to release:",
    )
    assert DynamoKnowledgeRepository(table).active("p1").version == 1


def test_a_dry_run_lists_and_changes_nothing(table, tree, capsys):
    published(table, "p1", candidates=1)
    assert rollback_to.rollback("release", tree, table, dry_run=True, deploy=None) == 0
    assert "would discard 1" in capsys.readouterr().out
    assert [v.version for v in rollback_to.waiting(table)] == [2]


def test_a_tree_not_at_the_ref_or_not_clean_refuses_before_anything_is_discarded(table, tree):
    published(table, "p1", candidates=1)
    (tree / "stray.txt").write_text("x")
    with pytest.raises(rollback_to.Refused, match="untracked"):
        rollback_to.rollback("release", tree, table, deploy=lambda _: 0)
    (tree / "stray.txt").unlink()
    with pytest.raises(rollback_to.Refused, match="not a commit"):
        rollback_to.rollback("no-such-ref", tree, table, deploy=lambda _: 0)
    with pytest.raises(rollback_to.Refused, match="not a checkout"):
        rollback_to.rollback("release", tree / "missing", table, deploy=lambda _: 0)
    assert len(rollback_to.waiting(table)) == 1


def test_a_running_candidate_analysis_refuses_the_rollback(table, tree):
    published(table, "p1", candidates=1)
    DynamoAnalysisRepository(table).put(
        AnalysisRun(
            id="analysis-1",
            project_id="p1",
            source_id="s",
            catalog_key="k",
            status="running",
            stage="interpret",
            budget_bytes=1,
            table_count=1,
            started_at=AT,
            candidate=True,
        )
    )
    with pytest.raises(rollback_to.Refused, match="p1/analysis-1"):
        rollback_to.rollback("release", tree, table, deploy=lambda _: 0)
    assert len(rollback_to.waiting(table)) == 1


def test_the_task_runs_the_rollback_script():
    import tomllib

    tasks = tomllib.loads((Path(__file__).parents[3] / "mise.toml").read_text())["tasks"]
    assert tasks["rollback-to"]["run"] == "uv run python scripts/rollback_to.py"
