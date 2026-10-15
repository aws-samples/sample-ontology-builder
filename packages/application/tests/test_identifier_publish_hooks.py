import pytest

from application.knowledge.identifier_store import IdentifierConflict
from application.knowledge.translation import after_publish
from application.tests.test_identifier_migrations import case, execute
from application.tests.test_identifier_migrations import migration as _migration

migration = _migration


def prepared(migration):
    manifest, candidate = migration.prepare("p", "owner")
    report = migration.verify("p", manifest.id, [case()], "owner", execute, max_scan_bytes=100)
    return manifest, candidate, report


def promote(migration, manifest, report):
    return migration.promote(
        "p",
        manifest.id,
        "owner",
        "approved migration",
        confirmed_manifest=manifest.id,
        confirmed_verification=report.key,
    )


def test_migration_promotion_loads_graph_then_starts_translation_after_releasing_lease(migration):
    manifest, candidate, report = prepared(migration)
    calls = []

    def load_graph(project, version):
        assert migration.knowledge.active(project).version == version == candidate.version
        assert migration.identifiers.migration(project, manifest.id).status == "promoted"
        token = migration.identifiers.claim_migration(project, manifest.id)
        migration.identifiers.release_migration(project, manifest.id, token)
        calls.append(("graph", project, version))

    migration.after_publish = after_publish(
        load_graph,
        lambda project: calls.append(("translate", project)),
        lambda _: ("ko", "en"),
    )
    assert promote(migration, manifest, report).version == candidate.version
    assert calls == [("graph", "p", candidate.version), ("translate", "p")]


@pytest.mark.parametrize("failure_at", ["graph", "translate"])
def test_retry_recovers_follow_up_failure_without_reactivating_or_duplicating_decision(
    migration, monkeypatch, failure_at
):
    manifest, candidate, report = prepared(migration)
    calls, activations = [], []
    fail = True
    original = migration.knowledge.activate

    def activate(*args):
        activations.append(args)
        return original(*args)

    monkeypatch.setattr(migration.knowledge, "activate", activate)

    def dispatch(kind, *args):
        calls.append((kind, *args))
        if fail and kind == failure_at:
            raise RuntimeError("dispatch unavailable")

    migration.after_publish = after_publish(
        lambda p, v: dispatch("graph", p, v),
        lambda p: dispatch("translate", p),
        lambda _: ("ko", "en"),
    )
    with pytest.raises(RuntimeError, match="dispatch unavailable"):
        promote(migration, manifest, report)
    assert migration.knowledge.active("p").version == candidate.version
    decisions = list(migration.knowledge.get("p", candidate.version).decisions)
    fail = False
    assert promote(migration, manifest, report).version == candidate.version
    assert len(activations) == 1
    assert migration.knowledge.get("p", candidate.version).decisions == decisions
    assert calls[-2:] == [("graph", "p", candidate.version), ("translate", "p")]


def test_rejected_migration_does_not_start_publication_work(migration):
    manifest, _, _ = prepared(migration)
    calls = []
    migration.after_publish = lambda *args: calls.append(args)
    with pytest.raises(IdentifierConflict):
        migration.promote(
            "p",
            manifest.id,
            "owner",
            "wrong proof",
            confirmed_manifest=manifest.id,
            confirmed_verification="different/verification.json",
        )
    assert calls == [] and migration.knowledge.active("p").version == 1
