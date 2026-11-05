"""knoria_ops partitions: each family of the active knowledge measured through the deployed
worker's source_query, without a re-analysis; with --propose, a disjoint one waits for
review as a pending change set, never applied. Synthetic: orders in two copies of one
table, orders_kr and orders_jp."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
sys.path.insert(0, str(Path(__file__).parents[2] / "packages" / "core" / "tests"))
import knoria_ops
from test_family_partitions import JP, KR, knowing


def _held(n_kr: int, n_jp: int, shared: int) -> list[list[str]]:
    return [[str(n_kr + n_jp - shared), str(shared), str(n_jp), str(n_kr)]]


@pytest.fixture
def deployed(monkeypatch):
    """The deployed stack as the command reaches it: its settings, the worker, the stores."""
    import adapters.persistence.artifacts as artifacts
    import adapters.persistence.change_store as change_store
    import adapters.persistence.knowledge_store as knowledge_store
    import application.knowledge.knowledge_store as loading
    import core.knowledge.partitions as partitions

    put: list = []
    invoked: list = []
    state = SimpleNamespace(rows=_held(40, 35, 0), put=put, invoked=invoked)
    monkeypatch.setattr(
        knoria_ops,
        "deployed_settings",
        lambda: SimpleNamespace(table_name="t", artifact_bucket="b"),
    )
    monkeypatch.setattr(knoria_ops, "deployed_function", lambda prefix: f"fn-{prefix}")

    def invoke(function, payload):
        invoked.append((function, payload))
        columns = ["entities", "shared", "held_0", "held_1"]
        return {"columns": columns, "rows": state.rows, "scanned_bytes": 1024}

    monkeypatch.setattr(knoria_ops, "invoke", invoke)
    monkeypatch.setattr(
        knowledge_store,
        "DynamoKnowledgeRepository",
        lambda table: SimpleNamespace(active=lambda p: "v1"),
    )
    monkeypatch.setattr(artifacts, "S3ArtifactStore", lambda bucket: None)
    monkeypatch.setattr(loading, "load_snapshot", lambda store, version: state.known)
    monkeypatch.setattr(
        change_store, "DynamoChangeRepository", lambda table: SimpleNamespace(put=put.append)
    )
    monkeypatch.setattr(partitions, "upper_bound", lambda snapshot, sql: 10_000)
    state.known = knowing(partitioned=())
    monkeypatch.setenv("KNORIA_FAMILY_PARTITIONS", "1")
    return state


def _run(monkeypatch, *argv: str) -> None:
    monkeypatch.setattr(sys, "argv", ["knoria_ops.py", "partitions", "p1", *argv])
    knoria_ops.main()


def test_a_family_is_measured_through_the_worker_bounded_and_nothing_is_written(
    deployed, monkeypatch, capsys
):
    _run(monkeypatch)
    [(function, payload)] = deployed.invoked
    assert function == "fn-OperatorWorker" and payload["action"] == "source_query"
    assert payload["source_id"] == "s" and payload["max_scanned_bytes"] == 2 * 1024**3
    assert "count_if" in payload["sql"]
    said = capsys.readouterr().out
    assert f"{JP}, {KR}: measured key=user_id" in said and "shared=0 disjoint" in said
    assert deployed.put == []


def test_proposed_a_disjoint_family_waits_for_review_and_a_shared_one_proposes_nothing(
    deployed, monkeypatch, capsys
):
    _run(monkeypatch, "--propose", "--by", "d5")
    [change] = deployed.put
    assert change.status == "pending" and change.author == "d5" and change.origin == "ops"
    [edit] = change.changes
    assert edit.kind == "family.partitioned" and edit.partitioned
    assert edit.measured.held == {JP: 35, KR: 40} and edit.measured.shared == 0
    assert "proposed for review" in capsys.readouterr().out
    deployed.put.clear()
    deployed.rows = _held(40, 35, 3)
    _run(monkeypatch, "--propose")
    assert deployed.put == [] and "not disjoint" in capsys.readouterr().out
    # Too few keys to say: nothing proposed either.
    deployed.rows = _held(40, 5, 0)
    _run(monkeypatch, "--propose")
    assert deployed.put == []


def test_a_family_already_confirmed_is_not_proposed_again(deployed, monkeypatch, capsys):
    deployed.known = knowing()
    _run(monkeypatch, "--propose")
    assert deployed.put == [] and "already confirmed" in capsys.readouterr().out


def test_a_failed_read_is_said_and_the_rest_goes_on(deployed, monkeypatch, capsys):
    monkeypatch.setattr(
        knoria_ops, "invoke", lambda f, p: {"failed": "stopped", "stopped_bytes": 9}
    )
    _run(monkeypatch, "--propose")
    assert "partition.failed (stopped)" in capsys.readouterr().out and deployed.put == []


def test_proposing_waits_for_the_reader_first_setting(deployed, monkeypatch):
    monkeypatch.delenv("KNORIA_FAMILY_PARTITIONS")
    with pytest.raises(SystemExit, match="KNORIA_FAMILY_PARTITIONS=1"):
        _run(monkeypatch, "--propose")
    assert deployed.invoked == [] and deployed.put == []
    _run(monkeypatch)  # measuring alone writes nothing: it runs
    assert len(deployed.invoked) == 1


def test_a_change_set_confirming_a_family_waits_for_the_reader_first_setting(monkeypatch):
    from test_family_partitions import MEASURED, MEMBERS

    from application.knowledge.change_store import new_change_set
    from core.knowledge.edit import EditError, FamilyPartitioned

    change = FamilyPartitioned(members=MEMBERS, measured=MEASURED)
    monkeypatch.delenv("KNORIA_FAMILY_PARTITIONS", raising=False)
    with pytest.raises(EditError, match=r"\[family.partition_writes\]"):
        new_change_set("p", [change], title="t", author="a", base_version=1)
    monkeypatch.setenv("KNORIA_FAMILY_PARTITIONS", "1")
    made = new_change_set("p", [change], title="t", author="a", base_version=1)
    assert made.status == "pending" and made.changes == [change]
