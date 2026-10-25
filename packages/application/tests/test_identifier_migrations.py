import json
from datetime import UTC, datetime

import duckdb
import pytest

from application.artifacts import InMemoryArtifactStore
from application.knowledge.identifier_migration import (
    BenchmarkCase,
    IdentifierMigrations,
    ReferenceInventory,
    result_fingerprint,
)
from application.knowledge.identifier_store import IdentifierConflict, InMemoryIdentifierRepository
from application.knowledge.knowledge_store import (
    DecisionRefused,
    InMemoryKnowledgeRepository,
    load_snapshot,
    mapping_form,
    promote_version,
    publish_version,
    version_prefix,
)
from core.analysis.athena import QueryResult
from core.knowledge.model import (
    ColumnKnowledge,
    Concept,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)
from core.knowledge.ontop_rows import MAPPING_FORMAT_FILE
from core.query.plan import compile_plan
from core.query.spec import Measure, QuerySpec


@pytest.fixture
def migration():
    artifacts, knowledge = InMemoryArtifactStore(), InMemoryKnowledgeRepository()
    identifiers = InMemoryIdentifierRepository(knowledge.source_epoch)
    table = TableKnowledge(
        id="db.users",
        source_id="s",
        database="db",
        name="users",
        columns=[ColumnKnowledge(name="id", type="string", role="identifier", values=["001", "1"])],
        key_columns=["id"],
        key_verified=True,
    )
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime(2026, 10, 1, tzinfo=UTC),
        tables=[table],
        analysis_runs=[],
        joins=[],
        code_domains=[],
        concepts=[Concept(name="customer", label="Customer", identifiers=["db.users.id"])],
        metrics=[
            MetricKnowledge(
                id="db.users.count",
                name="count",
                label="Customers",
                table="db.users",
                aggregation="count_distinct",
                target_column="id",
                time_column=None,
            )
        ],
    )
    publish_version(
        artifacts, knowledge, snapshot, origin="seed", applied="approved", replaces=None
    )
    service = IdentifierMigrations(
        artifacts,
        knowledge,
        identifiers,
        lambda project, snapshot: ReferenceInventory(records={}),
        lambda project: {"s": "Source"},
    )
    return service


def case():
    return BenchmarkCase(
        id="customers",
        title="Customers",
        spec=QuerySpec(
            answerable=True,
            measures=[
                Measure(metric="db.users.count", label="Customers"),
            ],
        ),
        tables=["db.users"],
    )


def execute(snapshot, benchmark, budget):
    compiled = compile_plan(snapshot, benchmark.spec, today_is=benchmark.as_of)
    with duckdb.connect() as db:
        db.execute("CREATE SCHEMA db")
        db.execute("CREATE TABLE db.users (id VARCHAR)")
        db.execute("INSERT INTO db.users VALUES ('001'), ('1'), ('1')")
        result = db.execute(compiled.sql)
        rows = [
            [str(value) if value is not None else None for value in row]
            for row in result.fetchall()
        ]
        return QueryResult(
            [column[0] for column in result.description],
            rows,
            1,
            types=tuple(str(column[1]) for column in result.description),
        )


def test_migration_is_candidate_only_and_retries_reuse_one_candidate(migration):
    old = load_snapshot(migration.artifacts, migration.knowledge.active("p"))
    original = old.model_dump_json()
    manifest, candidate = migration.prepare("p", "owner")
    assert candidate.status == "candidate" and migration.knowledge.pointer("p") == 1
    new = load_snapshot(migration.artifacts, candidate)
    assert (
        new.identifier_format == "scoped-v1" and mapping_form(migration.artifacts, candidate) == 5
    )
    assert new.tables[0].id == manifest.table_map["db.users"]
    assert new.tables[0].source_name == "Source"
    assert new.metrics[0].id == "db.users.count" and new.metrics[0].table == new.tables[0].id
    assert new.concepts[0].identifiers == [f"{new.tables[0].id}.id"]
    again, reused = migration.prepare("p", "owner")
    assert again.id == manifest.id and reused.version == candidate.version
    assert len(migration.knowledge.list("p")) == 2
    assert old.model_dump_json() == original


def table_probe_case():
    from application.knowledge.identifier_verification import TableProbe

    return BenchmarkCase(
        id="table-users",
        title="Every physical table",
        comparison="columns_and_rows",
        probe=TableProbe(
            table="db.users",
            source_id="s",
            database="db",
            name="users",
            input_bytes=20,
            inventory_digest="a" * 64,
            checked_at=datetime.now(UTC),
        ),
    )


def test_bounded_probe_verifies_real_shape_and_covers_the_table(migration):
    manifest, candidate = migration.prepare("p", "owner")
    reads = []

    def execute_probe(snapshot, case, budget):
        table, sql = case.probe.sql(snapshot)
        reads.append((snapshot.version, table, sql, budget))
        return QueryResult(["id"], [[str(snapshot.version)]], 5, types=("varchar",))

    report = migration.verify(
        "p",
        manifest.id,
        [table_probe_case()],
        "owner",
        execute_probe,
        max_scan_bytes=100,
        workers=2,
    )
    assert report.passed and not report.uncovered_tables
    assert [r[0] for r in reads] == [1, candidate.version, 1]
    assert all(r[2] == 'SELECT * FROM "db"."users" LIMIT 1' and 20 <= r[3] <= 100 for r in reads)
    assert migration.knowledge.pointer("p") == 1
    assert migration.identifiers.migration("p", manifest.id).status == "verified"


@pytest.mark.parametrize("difference", ["columns", "rows", "limit", "budget"])
def test_probe_failure_never_grants_full_coverage(migration, difference):
    manifest, candidate = migration.prepare("p", "owner")

    def read(snapshot, case, budget):
        changed = snapshot.version == candidate.version
        columns = ["other"] if changed and difference == "columns" else ["id"]
        rows = [] if changed and difference == "rows" else [["1"]]
        if changed and difference == "limit":
            rows.append(["2"])
        scanned = budget + 1 if changed and difference == "budget" else 1
        return QueryResult(columns, rows, scanned, types=("varchar",))

    report = migration.verify(
        "p", manifest.id, [table_probe_case()], "owner", read, max_scan_bytes=100
    )
    assert not report.passed and report.uncovered_tables
    assert migration.knowledge.pointer("p") == 1


def test_athena_metering_above_object_length_does_not_fail_a_probe_within_its_limits(migration):
    manifest, _ = migration.prepare("p", "owner")
    probe = table_probe_case()
    probe.probe.input_bytes = 19_908_698
    seen = []

    def read(snapshot, case, allowance):
        seen.append(allowance)
        return QueryResult(["id"], [["x"]], 19_936_228, types=("varchar",))

    report = migration.verify("p", manifest.id, [probe], "owner", read, max_scan_bytes=100_000_000)
    assert report.passed
    assert report.results[0].scanned_bytes == 3 * 19_936_228
    assert all(probe.probe.input_bytes < allowed <= 100_000_000 for allowed in seen)


def test_a_review_decision_invalidates_an_older_migration_verification(migration):
    from application.knowledge.knowledge_store import VersionConflict
    from core.knowledge.reference_reviews import ReferenceReview

    manifest, _ = migration.prepare("p", "owner")
    report = migration.verify("p", manifest.id, [case()], "owner", execute, max_scan_bytes=100)
    review = ReferenceReview(
        concept="customer",
        table=manifest.table_map["db.users"],
        source_id="s",
        columns=["id"],
        basis="a" * 64,
        outcome="unlinked",
        by="owner",
        reason="A newer source decision",
        at=datetime.now(UTC),
    )
    migration.identifiers.save_reference_review("p", review, 0)
    with pytest.raises(VersionConflict):
        migration.promote(
            "p",
            manifest.id,
            "owner",
            "Do not overwrite the newer decision",
            confirmed_manifest=manifest.id,
            confirmed_verification=report.key,
        )
    assert migration.knowledge.pointer("p") == 1


def test_reference_scope_policy_preserves_historical_manifest_ids(migration):
    from application.knowledge.identifier_manifest import IdentifierManifest, migrated, plan
    from core.knowledge.proposal_identity import fingerprint

    snapshot = load_snapshot(migration.artifacts, migration.knowledge.active("p"))
    current = plan(snapshot, migration.identifiers, 0)
    historical_body = current.model_dump(
        mode="json", exclude={"reference_scope_policy", "reference_scopes"}
    )
    historical = IdentifierManifest.model_validate(historical_body)
    assert historical.model_dump(mode="json") == historical_body
    assert historical.id == fingerprint(historical_body)
    assert current.reference_scope_policy == "verified-parent-v1"
    assert current.id != historical.id
    with pytest.raises(ValueError, match="prepare a new candidate"):
        migrated(snapshot, historical)


def historical_candidate(migration):
    """An intact candidate as a writer without reference-scope policy metadata stored it."""
    from application.knowledge.identifier_manifest import IdentifierManifest, migrated, plan
    from application.knowledge.identifier_store import MigrationRun

    before = load_snapshot(migration.artifacts, migration.knowledge.active("p"))
    inventory = migration.inventory("p", before)
    current = plan(before, migration.identifiers, 0, source_names={"s": "Source"}).model_copy(
        update={"inventory_digest": inventory.digest, "inventory_counts": inventory.counts}
    )
    historical = IdentifierManifest.model_validate(
        current.model_dump(exclude={"reference_scope_policy", "reference_scopes"})
    )
    migration.artifacts.put_json(current.key, current.model_dump_json())
    scoped = migrated(before, current).model_copy(update={"version": 2})
    candidate = publish_version(
        migration.artifacts,
        migration.knowledge,
        scoped,
        origin=f"identifier-migration:{current.id}",
        applied="approved",
        replaces=1,
        candidate=True,
    ).model_copy(update={"origin": f"identifier-migration:{historical.id}"})
    migration.knowledge.put_version(candidate)
    migration.artifacts.put_json(
        candidate.snapshot_key,
        load_snapshot(migration.artifacts, candidate)
        .model_copy(update={"identifier_manifest": historical.key})
        .model_dump_json(),
    )
    migration.artifacts.put_json(historical.key, historical.model_dump_json())
    migration.identifiers.start_migration(
        MigrationRun(
            id=historical.id,
            project_id="p",
            manifest_key=historical.key,
            base_version=1,
            source_revision=0,
            created_by="historical-writer",
            created_at=before.created_at,
            candidate_version=candidate.version,
            status="candidate",
        )
    )
    return historical, candidate


def test_new_reference_policy_never_reuses_or_rewrites_a_historical_candidate(migration):
    historical, old_candidate = historical_candidate(migration)
    original = {
        key: body
        for key, body in migration.artifacts._items.items()
        if key.startswith(f"{version_prefix('p', old_candidate.version)}/") or key == historical.key
    }
    assert migration.manifest("p", historical.id) == historical
    assert load_snapshot(migration.artifacts, old_candidate).identifier_manifest == historical.key
    manifest, candidate = migration.prepare("p", "owner")
    assert manifest.id != historical.id
    assert candidate.version == 3 and old_candidate.version == 2
    assert migration.knowledge.get("p", 2) == old_candidate
    assert migration.knowledge.pointer("p") == 1
    for key, body in original.items():
        assert migration.artifacts.get_json(key) == body
    again, reused = migration.prepare("p", "owner")
    assert again.id == manifest.id and reused.version == candidate.version


def test_historical_scope_policy_refuses_verification_and_both_promotion_paths(migration):
    historical, candidate = historical_candidate(migration)
    with pytest.raises(IdentifierConflict, match="reference scope policy"):
        migration.verify("p", historical.id, [case()], "owner", execute, max_scan_bytes=100)
    with pytest.raises(IdentifierConflict, match="reference scope policy"):
        migration.promote(
            "p",
            historical.id,
            "owner",
            "Do not promote the old scope transformation",
            confirmed_manifest=historical.id,
            confirmed_verification="old-verification",
        )
    with pytest.raises(DecisionRefused, match="참조 개체 범위 정책"):
        promote_version(
            migration.artifacts,
            migration.knowledge,
            "p",
            candidate.version,
            by="owner",
            reason="The generic force path must reject the old policy too",
            identifier_verification="old-verification",
            force=True,
        )
    assert migration.knowledge.pointer("p") == 1


def test_reference_scope_manifest_proves_the_ordered_target_and_effective_scope():
    from application.knowledge.identifier_manifest import ScopeApproval, migrated, plan
    from core.knowledge.identifiers import binding_key
    from core.knowledge.model import JoinKnowledge

    parent = TableKnowledge(
        id="db.parents",
        source_id="s",
        database="db",
        name="parents",
        columns=[
            ColumnKnowledge(name="tenant", type="string"),
            ColumnKnowledge(name="id", type="string"),
        ],
        key_columns=["tenant", "id"],
        key_verified=True,
    )
    child = TableKnowledge(
        id="db.children",
        source_id="s",
        database="db",
        name="children",
        columns=[
            ColumnKnowledge(name="parent_id", type="string"),
            ColumnKnowledge(name="tenant_id", type="string"),
        ],
    )
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime(2026, 10, 1, tzinfo=UTC),
        tables=[parent, child],
        joins=[
            JoinKnowledge(
                id="child-parent",
                child_table=child.id,
                parent_table=parent.id,
                pairs=[("parent_id", "id"), ("tenant_id", "tenant")],
                cardinality="N:1",
                inner_safe=True,
                parent_unique=True,
                coverage=1,
            )
        ],
        concepts=[
            Concept(
                name="parent", label="Parent", identifiers=["db.parents.tenant", "db.parents.id"]
            )
        ],
        analysis_runs=[],
        code_domains=[],
        metrics=[],
    )
    identities = InMemoryIdentifierRepository()
    manifest = plan(
        snapshot,
        identities,
        0,
        [
            ScopeApproval(
                scope="approved-parent",
                bindings=[binding_key("parent", parent.id, ["tenant", "id"])],
                by="owner",
                reason="Parent key scope",
            )
        ],
    )
    [proof] = manifest.reference_scopes
    assert proof.concept == "parent" and proof.join_id == "child-parent"
    assert proof.reference_binding == binding_key(
        "parent", manifest.table_map[child.id], ["tenant_id", "parent_id"]
    )
    assert proof.target_binding == binding_key(
        "parent", manifest.table_map[parent.id], ["tenant", "id"]
    )
    assert proof.scope == "approved-parent"
    result = migrated(snapshot, manifest)
    assert {binding.identity_scope for binding in result.concepts[0].bindings} == {
        "approved-parent"
    }
    with pytest.raises(ValueError, match="derived reference scopes"):
        migrated(snapshot, manifest.model_copy(update={"reference_scopes": []}))
    with pytest.raises(ValueError, match="derived reference scopes"):
        migrated(
            snapshot,
            manifest.model_copy(
                update={"reference_scopes": [proof.model_copy(update={"scope": "unreviewed"})]}
            ),
        )
    assert snapshot.tables[0].id == "db.parents" and snapshot.identifier_format == "legacy"


def test_ambiguous_reference_requires_a_matching_scope_and_remains_visible_until_reviewed():
    from application.knowledge.identifier_manifest import ScopeApproval, migrated, plan
    from core.knowledge.identifiers import binding_key, independent_scope
    from core.knowledge.model import JoinKnowledge

    parents = [
        TableKnowledge(
            id=f"db.{name}",
            source_id="s",
            database="db",
            name=name,
            columns=[ColumnKnowledge(name="id", type="string")],
            key_columns=["id"],
            key_verified=True,
        )
        for name in ("parents_a", "parents_b")
    ]
    child = TableKnowledge(
        id="db.children",
        source_id="s",
        database="db",
        name="children",
        columns=[ColumnKnowledge(name="parent_id", type="string")],
    )
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime(2026, 10, 1, tzinfo=UTC),
        tables=[*parents, child],
        joins=[
            JoinKnowledge(
                id=f"child-{parent.name}",
                child_table=child.id,
                parent_table=parent.id,
                pairs=[("parent_id", "id")],
                cardinality="N:1",
                inner_safe=True,
                parent_unique=True,
                coverage=1,
            )
            for parent in parents
        ],
        concepts=[
            Concept(name="parent", label="Parent", identifiers=[f"{p.id}.id" for p in parents])
        ],
        analysis_runs=[],
        code_domains=[],
        metrics=[],
    )
    identities = InMemoryIdentifierRepository()
    unreviewed = plan(snapshot, identities, 0)
    child_key = binding_key("parent", unreviewed.table_map[child.id], ["parent_id"])
    notices = [n for n in unreviewed.notices if n.kind == "unresolved_reference_scope"]
    assert len(notices) == 1 and notices[0].target == child_key
    assert notices[0].severity == "review"
    unresolved = migrated(snapshot, unreviewed)
    assert not next(b for b in unresolved.concepts[0].bindings if not b.identity).aligned
    target_scope = independent_scope("p", "parent", unreviewed.table_map[parents[0].id], ["id"])
    approval = ScopeApproval(
        scope=target_scope,
        bindings=[binding_key("parent", child.id, ["parent_id"])],
        by="owner",
        reason="This reference points at parents_a",
    )
    reviewed = plan(snapshot, identities, 0, [approval])
    assert not any(n.kind == "unresolved_reference_scope" for n in reviewed.notices)
    resolved = migrated(snapshot, reviewed)
    reference = next(b for b in resolved.concepts[0].bindings if not b.identity)
    assert reference.aligned and reference.identity_scope == target_scope
    assert reference.join == "child-parents_a"
    assert len({b.identity_scope for b in resolved.concepts[0].bindings if b.identity}) == 2
    # An explicit decision is kept in scopes, never represented as an inferred proof.
    assert reviewed.reference_scopes == []
    with pytest.raises(ValueError, match="select one verified target"):
        plan(snapshot, identities, 0, [approval.model_copy(update={"scope": "unrelated"})])


def test_scope_approval_can_select_an_existing_alternate_order_but_never_create_a_binding():
    import json

    from application.knowledge.identifier_manifest import ScopeApproval, migrated, plan
    from core.knowledge.identifiers import binding_key, independent_scope
    from core.knowledge.model import JoinKnowledge

    parents = [
        TableKnowledge(
            id=f"db.{name}",
            source_id="s",
            database="db",
            name=name,
            columns=[
                ColumnKnowledge(name="tenant", type="string"),
                ColumnKnowledge(name="id", type="string"),
            ],
            key_columns=["tenant", "id"],
            key_verified=True,
        )
        for name in ("parents_a", "parents_b")
    ]
    child = TableKnowledge(
        id="db.children",
        source_id="s",
        database="db",
        name="children",
        columns=[ColumnKnowledge(name=name, type="string") for name in ("left", "right")],
    )
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime(2026, 10, 1, tzinfo=UTC),
        tables=[*parents, child],
        joins=[
            JoinKnowledge(
                id=f"child-{parent.name}",
                child_table=child.id,
                parent_table=parent.id,
                pairs=list(zip(columns, ["tenant", "id"], strict=True)),
                cardinality="N:1",
                inner_safe=True,
                parent_unique=True,
                coverage=1,
            )
            for parent, columns in zip(parents, [["left", "right"], ["right", "left"]], strict=True)
        ],
        concepts=[
            Concept(
                name="parent",
                label="Parent",
                identifiers=[
                    f"{parent.id}.{column}" for parent in parents for column in ("tenant", "id")
                ],
            )
        ],
        analysis_runs=[],
        code_domains=[],
        metrics=[],
    )
    identities = InMemoryIdentifierRepository()
    initial = plan(snapshot, identities, 0)
    original = next(
        binding
        for binding in migrated(snapshot, initial).concepts[0].bindings
        if not binding.identity
    )
    assert original.columns == ["left", "right"] and not original.aligned
    target_scope = independent_scope(
        "p", "parent", initial.table_map[parents[1].id], ["tenant", "id"]
    )
    approval = ScopeApproval(
        scope=target_scope,
        bindings=[binding_key("parent", child.id, ["right", "left"])],
        by="owner",
        reason="The reversed child key names parents_b",
    )
    reviewed = plan(snapshot, identities, 0, [approval])
    reference = next(
        binding
        for binding in migrated(snapshot, reviewed).concepts[0].bindings
        if not binding.identity
    )
    assert reference.aligned and reference.columns == ["right", "left"]
    assert reference.join == "child-parents_b" and reference.identity_scope == target_scope
    for invalid in (
        ["parent", child.id, "right"],
        ["unknown", child.id, ["right", "left"]],
        ["parent", "db.unknown", ["right", "left"]],
        ["parent", child.id, ["right", "unknown"]],
        ["parent", child.id, ["right", "right"]],
    ):
        with pytest.raises(ValueError, match="binding"):
            plan(
                snapshot,
                identities,
                0,
                [approval.model_copy(update={"bindings": [json.dumps(invalid)]})],
            )


def test_only_an_exact_reviewed_comparison_can_promote(migration):
    manifest, candidate = migration.prepare("p", "owner")
    with pytest.raises(DecisionRefused, match="대응표"):
        promote_version(
            migration.artifacts,
            migration.knowledge,
            "p",
            candidate.version,
            by="owner",
            reason="bypass",
            force=True,
        )
    report = migration.verify("p", manifest.id, [case()], "owner", execute, max_scan_bytes=100)
    assert report.passed and report.results[0].outcome == "equal"
    with pytest.raises(IdentifierConflict, match="exact"):
        migration.promote(
            "p",
            manifest.id,
            "owner",
            "reviewed",
            confirmed_manifest=manifest.id,
            confirmed_verification="other",
        )
    promoted = migration.promote(
        "p",
        manifest.id,
        "owner",
        "reviewed",
        confirmed_manifest=manifest.id,
        confirmed_verification=report.key,
    )
    assert promoted.status == "published" and migration.knowledge.pointer("p") == candidate.version
    assert (
        migration.promote(
            "p",
            manifest.id,
            "owner",
            "retry",
            confirmed_manifest=manifest.id,
            confirmed_verification=report.key,
        ).version
        == promoted.version
    )


def test_inventory_change_invalidates_reviewed_migration(migration):
    manifest, _ = migration.prepare("p", "owner")
    report = migration.verify("p", manifest.id, [case()], "owner", execute, max_scan_bytes=100)
    migration.inventory = lambda project, snapshot: ReferenceInventory(
        records={"new_reference": [{"id": "x"}]}
    )
    with pytest.raises(IdentifierConflict, match="References changed"):
        migration.promote(
            "p",
            manifest.id,
            "owner",
            "reviewed",
            confirmed_manifest=manifest.id,
            confirmed_verification=report.key,
        )
    assert migration.knowledge.pointer("p") == 1


def test_declared_coverage_is_not_evidence_of_a_query_reading_the_table(migration):
    manifest, _ = migration.prepare("p", "owner")
    report = migration.verify("p", manifest.id, [], "owner", execute, max_scan_bytes=100)
    assert not report.passed and report.uncovered_tables == list(manifest.table_map.values())


def test_identifier_strings_and_exact_large_numbers_are_not_rounded_away():
    assert result_fingerprint(
        QueryResult(["id"], [["001"]], 0, types=("varchar",))
    ) != result_fingerprint(QueryResult(["id"], [["1"]], 0, types=("varchar",)))
    assert result_fingerprint(
        QueryResult(["n"], [["1000000000001"]], 0, types=("bigint",))
    ) != result_fingerprint(QueryResult(["n"], [["1000000000002"]], 0, types=("bigint",)))


def test_reanalysis_reuses_ids_and_an_independent_same_named_source_gets_new_ids(migration):
    from application.knowledge.identifier_source import registered_source
    from core.knowledge.merge import replace_source

    old = load_snapshot(migration.artifacts, migration.knowledge.active("p"))
    _, candidate = migration.prepare("p", "owner")
    active = load_snapshot(migration.artifacts, candidate)
    again, held = registered_source(
        active,
        old,
        "s",
        "Source",
        migration.identifiers,
        frozenset({"db.users"}),
    )
    assert again.tables[0].id == active.tables[0].id
    assert again.metrics[0].id == active.metrics[0].id
    assert held == frozenset({active.tables[0].id})
    other = old.model_copy(
        update={
            "tables": [table.model_copy(update={"source_id": "another"}) for table in old.tables],
        }
    )
    new, _ = registered_source(
        active,
        other,
        "another",
        "Other source",
        migration.identifiers,
        frozenset(),
    )
    assert new.tables[0].id != active.tables[0].id
    assert new.metrics[0].id != active.metrics[0].id
    merged = replace_source(active, new, "another")
    assert len(merged.tables) == len(merged.metrics) == 2
    assert len({table.id for table in merged.tables}) == 2


def test_reference_rewrite_keeps_literal_values_and_moves_codes_and_translated_columns():
    from core.knowledge.edit import CodeSetAttach, FormSet, TermUpdate
    from core.knowledge.identifier_references import remap_references
    from core.knowledge.model import CodeSet, TermRef

    table = "table_" + "a" * 32
    mapping = {"db.users": table}
    term = TermUpdate(
        term="Users",
        meaning="db.users is literal text",
        refers=[
            TermRef(table="db.users", column="payload.id", values=["db.users"]),
        ],
    )
    updated = remap_references(term, mapping)
    assert updated.meaning == term.meaning
    assert updated.refers[0].table == table and updated.refers[0].values == ["db.users"]
    codes = CodeSet(
        id="codes",
        name="Codes",
        table="db.users",
        code_column="id",
        key=[],
        codes=["db.users"],
        columns=["db.users.payload.id"],
    )
    assert remap_references(codes, mapping).columns == [f"{table}.payload.id"]
    attached = CodeSetAttach(code_set="codes", column="db.users.payload.id")
    assert remap_references(attached, mapping).column == f"{table}.payload.id"
    translated = FormSet(target="column", id="db.users.payload.id", lang="en", label="Identifier")
    assert remap_references(translated, mapping).id == f"{table}.payload.id"


def test_saved_changes_apply_through_aliases_and_conflict_with_canonical_writes(migration):
    from application.knowledge.change_review import conflicting_writes
    from core.knowledge.edit import TableUpdate, apply_changes

    _, candidate = migration.prepare("p", "owner")
    active = load_snapshot(migration.artifacts, candidate)
    old = TableUpdate(table="db.users", label="Customers")
    current = TableUpdate(table=active.tables[0].id, label="Different")
    assert apply_changes(active, [old]).tables[0].label == "Customers"
    assert conflicting_writes(active, [], groups=[[old], [current]])


def test_empty_project_can_adopt_scoped_identifiers_before_its_first_source():
    service = IdentifierMigrations(
        InMemoryArtifactStore(),
        InMemoryKnowledgeRepository(),
        InMemoryIdentifierRepository(),
        lambda project, snapshot: ReferenceInventory(),
        lambda project: {},
    )
    manifest, candidate = service.prepare("empty", "owner")
    assert manifest.base_version == 0 and service.knowledge.pointer("empty") is None
    report = service.verify(
        "empty",
        manifest.id,
        [],
        "owner",
        lambda *args: pytest.fail("No query is needed for empty knowledge"),
        max_scan_bytes=1,
    )
    assert report.passed
    service.promote(
        "empty",
        manifest.id,
        "owner",
        "Initialize scoped identifiers",
        confirmed_manifest=manifest.id,
        confirmed_verification=report.key,
    )
    assert service.knowledge.pointer("empty") == candidate.version


def test_comparison_failure_or_budget_exhaustion_cannot_promote(migration):
    manifest, _ = migration.prepare("p", "owner")
    calls = []

    def changed(snapshot, benchmark, budget):
        calls.append(snapshot.identifier_format)
        return QueryResult(["n"], [["1" if snapshot.identifier_format == "legacy" else "2"]], 1)

    report = migration.verify("p", manifest.id, [case()], "owner", changed, max_scan_bytes=100)
    assert not report.passed and report.results[0].outcome == "changed"
    with pytest.raises(IdentifierConflict):
        migration.promote(
            "p",
            manifest.id,
            "owner",
            "review",
            confirmed_manifest=manifest.id,
            confirmed_verification=report.key,
        )
    calls.clear()
    report = migration.verify("p", manifest.id, [case()], "owner", changed, max_scan_bytes=1)
    assert not report.passed and calls == ["legacy"]
    assert migration.knowledge.pointer("p") == 1


def test_literal_mutation_cannot_be_smuggled_into_an_identifier_candidate(migration):
    from application.knowledge.knowledge_store import NewerKnowledge
    from core.knowledge.edit import TableUpdate, apply_changes

    manifest, candidate = migration.prepare("p", "owner")
    altered = apply_changes(
        load_snapshot(migration.artifacts, candidate),
        [
            TableUpdate(table=manifest.table_map["db.users"], label="Unreviewed change"),
        ],
    ).model_copy(update={"version": 3})
    with pytest.raises(NewerKnowledge, match="대응표 밖"):
        publish_version(
            migration.artifacts,
            migration.knowledge,
            altered,
            origin=f"identifier-migration:{manifest.id}",
            applied="approved",
            replaces=1,
            candidate=True,
        )
    assert migration.knowledge.get("p", 3) is None


def test_identifier_changes_preserve_document_evidence_and_ownership(migration):
    from application.knowledge import evidence

    before = load_snapshot(migration.artifacts, migration.knowledge.active("p"))
    target = "metric:db.users.count"
    prior = evidence.EvidenceLedger(
        project_id="p",
        version=1,
        definitions={
            target: evidence.Support(
                meaning=evidence.meanings(before)[target],
                ownership="document",
                references=["document:proof#analysis-1/segment-0"],
                decided_by="reviewer",
                decision="original-decision",
            ),
        },
    )
    migration.artifacts.put_json(evidence.key("p", 1), prior.model_dump_json())
    _, candidate = migration.prepare("p", "owner")
    moved = load_snapshot(migration.artifacts, candidate)
    ledger = evidence.read(migration.artifacts, "p", candidate.version)
    assert ledger.definitions[target].meaning == evidence.meanings(moved)[target]
    assert ledger.definitions[target].ownership == "document"
    assert ledger.definitions[target].references == prior.definitions[target].references
    assert ledger.definitions[target].decision == "original-decision"
    assert ledger.definitions[target].decided_by == "reviewer"


def test_reanalysis_and_promotion_keep_legacy_permissions_and_approved_scopes(migration):
    from application.knowledge.identifier_manifest import ScopeApproval
    from application.knowledge.identifier_source import registered_source
    from core.knowledge.identifiers import binding_key
    from core.knowledge.merge import replace_source
    from core.query.firewall import DataScope, Refused, guard_sql, source_columns, visible

    old = load_snapshot(migration.artifacts, migration.knowledge.active("p"))
    table = migration.identifiers.table("p", "s", "db", "users")
    approval = ScopeApproval(
        scope="approved-customer-space",
        bindings=[binding_key("customer", table.id, ["id"])],
        by="owner",
        reason="Verified issuer",
    )
    manifest, _candidate = migration.prepare("p", "owner", [approval])
    report = migration.verify("p", manifest.id, [case()], "owner", execute, max_scan_bytes=100)
    migration.promote(
        "p",
        manifest.id,
        "owner",
        "Reviewed",
        confirmed_manifest=manifest.id,
        confirmed_verification=report.key,
    )
    active = load_snapshot(migration.artifacts, migration.knowledge.active("p"))
    fresh, held = registered_source(active, old, "s", "Source", migration.identifiers, frozenset())
    fresh = fresh.model_copy(
        update={
            "tables": [fresh.tables[0].model_copy(update={"description": "Reviewed users"})],
        }
    )
    merged = replace_source(active, fresh, "s", held).model_copy(update={"version": 3})
    publish_version(
        migration.artifacts,
        migration.knowledge,
        merged,
        origin="reanalysis",
        applied="approved",
        replaces=2,
        candidate=True,
    )
    promote_version(
        migration.artifacts, migration.knowledge, "p", 3, by="owner", reason="Reviewed analysis"
    )
    after = load_snapshot(migration.artifacts, migration.knowledge.active("p"))
    for snapshot in (active, after):
        with pytest.raises(Refused):
            guard_sql(
                "SELECT id FROM db.users",
                source_columns(snapshot, "s"),
                DataScope(denied_columns=frozenset({"db.users.id"})),
            )
        assert len(visible(snapshot, DataScope(tables=frozenset({"db.users"}))).tables) == 1
        assert snapshot.concepts[0].bindings[0].identity_scope == "approved-customer-space"
        assert compile_plan(snapshot, case().spec).reads


def test_decimal38_comparison_never_rounds_and_cannot_promote_different_results(migration):
    from decimal import localcontext

    a, b = "12345678901234567890123456789012345678", "12345678901234567890123456789012345679"

    def result(value):
        return QueryResult(["n"], [[value]], 0, types=("decimal(38,0)",))

    with localcontext() as context:
        context.prec = 3
        assert result_fingerprint(result(a)) != result_fingerprint(result(b))
        assert result_fingerprint(result("1.000")) == result_fingerprint(result("1e0"))
        assert result_fingerprint(result("-0.0")) == result_fingerprint(result("0"))
    manifest, _ = migration.prepare("p", "owner")
    report = migration.verify(
        "p",
        manifest.id,
        [case()],
        "owner",
        lambda snapshot, *_: result(a if snapshot.identifier_format == "legacy" else b),
        max_scan_bytes=100,
    )
    assert not report.passed and report.results[0].outcome != "equal"
    with pytest.raises(IdentifierConflict):
        migration.promote(
            "p",
            manifest.id,
            "owner",
            "Must fail",
            confirmed_manifest=manifest.id,
            confirmed_verification=report.key,
        )
    assert migration.knowledge.pointer("p") == 1


def test_discarded_migration_can_be_prepared_again_without_reusing_its_proof(migration):
    from application.knowledge.knowledge_store import discard_version

    manifest, candidate = migration.prepare("p", "owner")
    discard_version(migration.knowledge, "p", candidate.version, by="owner", reason="Retry")
    new_manifest, new_candidate = migration.prepare("p", "owner")
    assert new_manifest.id != manifest.id and new_candidate.version != candidate.version
    assert new_manifest.table_map == manifest.table_map
    again, same = migration.prepare("p", "owner")
    assert again.id == new_manifest.id and same.version == new_candidate.version


def test_recreated_metric_does_not_block_subsequent_analysis(migration):
    from application.knowledge.identifier_source import registered_source
    from core.knowledge.edit import MetricAdd, MetricDefinition, MetricRemove, apply_changes
    from core.knowledge.merge import replace_source

    old = load_snapshot(migration.artifacts, migration.knowledge.active("p"))
    _, candidate = migration.prepare("p", "owner")
    active = load_snapshot(migration.artifacts, candidate)
    registered_source(active, old, "s", "Source", migration.identifiers, frozenset())
    recreated = apply_changes(
        active,
        [
            MetricRemove(metric=active.metrics[0].id),
            MetricAdd(
                table=active.tables[0].id,
                name="count",
                definition=MetricDefinition(
                    label="Customers", aggregation="count_distinct", target_column="id"
                ),
            ),
        ],
    )
    fresh, held = registered_source(
        recreated, old, "s", "Source", migration.identifiers, frozenset()
    )
    after = replace_source(recreated, fresh, "s", held)
    assert len(after.metrics) == 1 and after.metrics[0].id == recreated.metrics[0].id


def test_old_migration_cannot_use_general_promotion_after_another_migration(migration):
    from application.knowledge.identifier_manifest import ScopeApproval
    from core.knowledge.identifiers import binding_key

    first, one = migration.prepare("p", "owner")
    table = first.table_map["db.users"]
    _second, two = migration.prepare(
        "p",
        "owner",
        [
            ScopeApproval(
                scope="another-scope",
                bindings=[binding_key("customer", table, ["id"])],
                by="owner",
                reason="Alternative",
            )
        ],
    )
    report = migration.verify("p", first.id, [case()], "owner", execute, max_scan_bytes=100)
    migration.promote(
        "p",
        first.id,
        "owner",
        "Reviewed",
        confirmed_manifest=first.id,
        confirmed_verification=report.key,
    )
    assert migration.knowledge.pointer("p") == one.version
    with pytest.raises(DecisionRefused, match="대응표"):
        promote_version(
            migration.artifacts,
            migration.knowledge,
            "p",
            two.version,
            by="owner",
            reason="Must not bypass",
            force=True,
        )
    assert migration.knowledge.pointer("p") == one.version


def test_lost_prepare_lease_cannot_allocate_a_second_candidate(migration, monkeypatch):
    from application.knowledge import identifier_migration as module
    from application.knowledge.knowledge_store import VersionConflict

    original = module.publish_version
    interrupted = False

    def publish(*args, **kwargs):
        nonlocal interrupted
        if not interrupted:
            interrupted = True
            [(key, (token, _))] = migration.identifiers._migration_claims.items()
            migration.identifiers.release_migration(*key, token)
            migration.prepare("p", "owner")
        return original(*args, **kwargs)

    monkeypatch.setattr(module, "publish_version", publish)
    with pytest.raises((VersionConflict, IdentifierConflict)):
        migration.prepare("p", "owner")
    candidates = [
        version for version in migration.knowledge.list("p") if version.status == "candidate"
    ]
    assert len(candidates) == 1
    _, again = migration.prepare("p", "owner")
    assert again.version == candidates[0].version


def test_analysis_start_between_verification_and_activation_refuses_promotion(
    migration, monkeypatch
):
    from application.knowledge.knowledge_store import VersionConflict

    manifest, _ = migration.prepare("p", "owner")
    report = migration.verify("p", manifest.id, [case()], "owner", execute, max_scan_bytes=100)
    activate = migration.knowledge.activate

    def racing(version, replaces):
        migration.knowledge.source_epoch.advance("p")
        return activate(version, replaces)

    monkeypatch.setattr(migration.knowledge, "activate", racing)
    with pytest.raises(VersionConflict):
        migration.promote(
            "p",
            manifest.id,
            "owner",
            "Reviewed",
            confirmed_manifest=manifest.id,
            confirmed_verification=report.key,
        )
    assert migration.knowledge.pointer("p") == 1


@pytest.mark.parametrize("filename", ["mapping.ttl", "ontop-metadata.json", MAPPING_FORMAT_FILE])
def test_interrupted_candidate_artifacts_resume_in_the_reserved_version(
    migration, monkeypatch, filename
):
    write = migration.artifacts.put_json
    failed = False

    def interrupted(key, body):
        nonlocal failed
        if key.endswith(f"/{filename}") and not failed:
            failed = True
            raise OSError("interrupted artifact write")
        return write(key, body)

    monkeypatch.setattr(migration.artifacts, "put_json", interrupted)
    with pytest.raises(OSError):
        migration.prepare("p", "owner")
    assert migration.knowledge.pointer("p") == 1
    versions = migration.knowledge.list("p")
    assert len(versions) == 2
    manifest, repaired = migration.prepare("p", "owner")
    assert repaired.version == 2 and len(migration.knowledge.list("p")) == 2
    assert load_snapshot(migration.artifacts, repaired).identifier_format == "scoped-v1"
    assert migration.artifacts.get_json(f"{version_prefix('p', 2)}/{filename}")
    assert mapping_form(migration.artifacts, repaired) == 5
    report = migration.verify("p", manifest.id, [case()], "owner", execute, max_scan_bytes=100)
    assert report.passed
    migration.promote(
        "p",
        manifest.id,
        "owner",
        "Repaired artifacts reviewed",
        confirmed_manifest=manifest.id,
        confirmed_verification=report.key,
    )
    assert migration.knowledge.pointer("p") == 2


def test_reserved_version_taken_by_another_candidate_is_replaced_on_retry(migration, monkeypatch):
    from application.knowledge import identifier_migration as module

    publish = module.publish_version
    competitor = None

    def racing(artifacts, repository, snapshot, **kwargs):
        nonlocal competitor
        if competitor is None:
            active = load_snapshot(artifacts, migration.knowledge.active("p"))
            competitor = publish(
                artifacts,
                migration.knowledge,
                active.model_copy(
                    update={
                        "version": snapshot.version,
                        "metrics": [
                            metric.model_copy(update={"label": "Ordinary edited label"})
                            for metric in active.metrics
                        ],
                    }
                ),
                origin="ordinary-candidate",
                applied="approved",
                replaces=1,
                candidate=True,
            )
        return publish(artifacts, repository, snapshot, **kwargs)

    monkeypatch.setattr(module, "publish_version", racing)
    with pytest.raises(IdentifierConflict, match="another publication"):
        migration.prepare("p", "owner")
    original_artifacts = dict(migration.artifacts._items)
    manifest, candidate = migration.prepare("p", "owner")
    assert candidate.version == 3
    assert candidate.origin == f"identifier-migration:{manifest.id}"
    assert migration.knowledge.get("p", 2) == competitor
    for key, body in original_artifacts.items():
        if key.startswith(f"{version_prefix('p', 2)}/"):
            assert migration.artifacts.get_json(key) == body
    _, again = migration.prepare("p", "owner")
    assert again.version == candidate.version
    assert len(migration.knowledge.list("p")) == 3
    report = migration.verify("p", manifest.id, [case()], "owner", execute, max_scan_bytes=100)
    assert report.passed
    migration.promote(
        "p",
        manifest.id,
        "owner",
        "Recovered reservation reviewed",
        confirmed_manifest=manifest.id,
        confirmed_verification=report.key,
    )
    assert migration.knowledge.pointer("p") == 3


@pytest.mark.parametrize("filename", ["ontop-metadata.json", MAPPING_FORMAT_FILE])
def test_missing_ontop_files_refuse_verification_and_both_promotion_paths(migration, filename):
    manifest, candidate = migration.prepare("p", "owner")
    report = migration.verify("p", manifest.id, [case()], "owner", execute, max_scan_bytes=100)
    key = f"{version_prefix('p', candidate.version)}/{filename}"
    migration.artifacts.delete(key)
    with pytest.raises(IdentifierConflict, match="candidate not found"):
        migration.verify("p", manifest.id, [case()], "owner", execute, max_scan_bytes=100)
    with pytest.raises(DecisionRefused, match="필수 파일"):
        migration.promote(
            "p",
            manifest.id,
            "owner",
            "Must refuse incomplete artifacts",
            confirmed_manifest=manifest.id,
            confirmed_verification=report.key,
        )
    with pytest.raises(DecisionRefused, match="필수 파일"):
        promote_version(
            migration.artifacts,
            migration.knowledge,
            "p",
            candidate.version,
            by="owner",
            reason="Direct promotion must also refuse",
            identifier_verification=report.key,
        )
    assert migration.knowledge.pointer("p") == 1
    _, repaired = migration.prepare("p", "owner")
    assert repaired.version == candidate.version
    assert migration.artifacts.get_json(key)
    assert migration.identifiers.migration("p", manifest.id).verification_key == ""


# A new project: scoped from its first version, with nothing to migrate.


def first_analysis(project="n", version=1):
    """One source's analysis as the pipeline builds it, in physical names: two tables, a
    join, a metric and a concept over both."""
    from core.knowledge.model import JoinKnowledge

    users = TableKnowledge(
        id="db.users",
        source_id="s",
        database="db",
        name="users",
        columns=[ColumnKnowledge(name="id", type="string", role="identifier")],
        key_columns=["id"],
        key_verified=True,
    )
    orders = TableKnowledge(
        id="db.orders",
        source_id="s",
        database="db",
        name="orders",
        columns=[ColumnKnowledge(name="customer_id", type="string")],
    )
    return KnowledgeSnapshot(
        project_id=project,
        version=version,
        created_at=datetime(2026, 10, 16, tzinfo=UTC),
        analysis_runs=[f"run-{version}"],
        tables=[users, orders],
        joins=[
            JoinKnowledge(
                id="orders-users",
                child_table="db.orders",
                parent_table="db.users",
                pairs=[("customer_id", "id")],
                cardinality="N:1",
                inner_safe=True,
                parent_unique=True,
                coverage=1,
            )
        ],
        code_domains=[],
        concepts=[Concept(name="customer", label="Customer", identifiers=["db.users.id"])],
        metrics=[
            MetricKnowledge(
                id="db.users.count",
                name="count",
                label="Customers",
                table="db.users",
                aggregation="count_distinct",
                target_column="id",
                time_column=None,
            )
        ],
    )


def analyse(artifacts, knowledge, identifiers, project="n", *, candidate=False):
    """What Pipeline.analyse does with an analysis: its ids registered over the active
    knowledge, merged, published over it."""
    from application.knowledge.identifier_source import registered_source
    from application.knowledge.knowledge_store import next_version
    from core.knowledge.merge import replace_source

    active = knowledge.active(project)
    previous = load_snapshot(artifacts, active) if active else None
    fresh = first_analysis(project, next_version(knowledge, project))
    effective, held = registered_source(previous, fresh, "s", "Source", identifiers, frozenset())
    return publish_version(
        artifacts,
        knowledge,
        replace_source(previous, effective, "s", held=held),
        origin=fresh.analysis_runs[0],
        applied="automatic",
        replaces=active.version if active else None,
        candidate=candidate,
    )


@pytest.fixture
def new_project():
    knowledge = InMemoryKnowledgeRepository()
    return InMemoryArtifactStore(), knowledge, InMemoryIdentifierRepository(knowledge.source_epoch)


def test_a_new_projects_first_analysis_is_scoped_with_registry_ids(new_project):
    from rdflib import Graph

    from application.knowledge.identifier_source import member_key
    from core.knowledge.identifiers import FIRST_VERSION_SCOPED, TABLE_ID
    from core.knowledge.ontop import db_metadata
    from core.knowledge.rdf import RR, validate_iri_names
    from core.knowledge.references import validate_references

    artifacts, knowledge, identifiers = new_project
    version = analyse(artifacts, knowledge, identifiers)
    assert version.status == "published" and knowledge.pointer("n") == version.version
    assert version.schema_version == 3 and mapping_form(artifacts, version) == 5
    snapshot = load_snapshot(artifacts, version)
    assert snapshot.identifier_format == "scoped-v1"
    assert snapshot.identifier_manifest == FIRST_VERSION_SCOPED
    assert snapshot.table_aliases == {}
    ids = {t.name: t.id for t in snapshot.tables}
    assert all(TABLE_ID.fullmatch(id) for id in ids.values())
    assert ids == {name: identifiers.table("n", "s", "db", name).id for name in ("users", "orders")}
    assert {t.source_name for t in snapshot.tables} == {"Source"}
    [metric], [join] = snapshot.metrics, snapshot.joins
    assert metric.table == ids["users"]
    assert metric.id == identifiers.member("n", "s", "metric", member_key(metric)).id
    assert metric.id.startswith("metric_") and join.id.startswith("join_")
    assert (join.child_table, join.parent_table) == (ids["orders"], ids["users"])
    assert snapshot.concepts[0].identifiers == [f"{ids['users']}.id"]
    assert snapshot.concepts[0].bindings[0].identity_scope
    validate_iri_names(snapshot)
    validate_references(snapshot, None)
    mapping = Graph().parse(data=artifacts.get_json(version.mapping_key), format="turtle")
    relations = {str(o) for o in mapping.objects(None, RR.tableName)}
    # Ontop reads each table's rows view, named by its registry id (mapping form 5).
    assert relations and {r.rsplit(".", 1)[1].strip('"') for r in relations} <= set(ids.values())
    Graph().parse(data=artifacts.get_json(version.ontology_key), format="turtle")
    prefix = version_prefix("n", version.version)
    metadata = json.loads(artifacts.get_json(f"{prefix}/ontop-metadata.json"))
    assert metadata == db_metadata(snapshot)
    compiled = compile_plan(
        snapshot, QuerySpec(answerable=True, measures=[Measure(metric=metric.id, label="n")])
    )
    assert compiled.base_table == ids["users"] and '"db"."users"' in compiled.sql


def test_a_second_analysis_keeps_the_first_versions_ids(new_project):
    artifacts, knowledge, identifiers = new_project
    first = load_snapshot(artifacts, analyse(artifacts, knowledge, identifiers))
    edited = first.model_copy(
        update={
            "version": 2,
            "tables": [
                t.model_copy(update={"description": "Reviewed"}) if t.name == "users" else t
                for t in first.tables
            ],
        }
    )
    publish_version(artifacts, knowledge, edited, origin="edit", applied="approved", replaces=1)
    second = load_snapshot(artifacts, analyse(artifacts, knowledge, identifiers))
    assert second.version == 3 and second.identifier_format == "scoped-v1"
    assert second.identifier_manifest == first.identifier_manifest
    assert [t.id for t in second.tables] == [t.id for t in first.tables]
    assert [m.id for m in second.metrics] == [m.id for m in first.metrics]
    assert [j.id for j in second.joins] == [j.id for j in first.joins]


def test_a_first_analysis_without_the_registry_writer_is_refused(new_project):
    from application.knowledge.identifier_source import registered_source

    with pytest.raises(IdentifierConflict, match="registry"):
        registered_source(None, first_analysis(), "s", "Source", None, frozenset())


def test_legacy_knowledge_is_analysed_as_before_until_it_is_migrated(migration):
    from application.knowledge.identifier_source import registered_source

    active = load_snapshot(migration.artifacts, migration.knowledge.active("p"))
    fresh = active.model_copy(update={"version": 2})
    again, held = registered_source(
        active, fresh, "s", "Source", migration.identifiers, frozenset({"db.users"})
    )
    assert again is fresh and held == frozenset({"db.users"})


def test_the_first_version_marker_does_not_bypass_a_migration(migration):
    from application.knowledge.identifier_manifest import first_snapshot
    from application.knowledge.knowledge_store import NewerKnowledge

    over_legacy = first_snapshot("p").model_copy(update={"version": 2})
    for candidate in (False, True):
        with pytest.raises(NewerKnowledge, match="대응표"):
            publish_version(
                migration.artifacts,
                migration.knowledge,
                over_legacy,
                origin="x",
                applied="approved",
                replaces=1,
                candidate=candidate,
            )
    assert migration.knowledge.pointer("p") == 1 and len(migration.knowledge.list("p")) == 1


def test_a_project_with_only_discarded_versions_starts_scoped(new_project):
    from application.knowledge.knowledge_store import discard_version

    artifacts, knowledge, identifiers = new_project
    legacy = first_analysis()
    publish_version(
        artifacts,
        knowledge,
        legacy,
        origin="old",
        applied="approved",
        replaces=None,
        candidate=True,
    )
    discard_version(knowledge, "n", 1, by="owner", reason="Wrong source")
    version = analyse(artifacts, knowledge, identifiers)
    assert version.version == 2 and knowledge.pointer("n") == 2
    assert load_snapshot(artifacts, version).identifier_format == "scoped-v1"


def test_a_waiting_legacy_candidate_keeps_a_project_from_starting_scoped(new_project):
    from application.knowledge.knowledge_store import NewerKnowledge

    artifacts, knowledge, identifiers = new_project
    publish_version(
        artifacts,
        knowledge,
        first_analysis(),
        origin="old",
        applied="approved",
        replaces=None,
        candidate=True,
    )
    with pytest.raises(NewerKnowledge, match="후보"):
        analyse(artifacts, knowledge, identifiers)
    assert knowledge.pointer("n") is None and len(knowledge.list("n")) == 1


def test_a_scoped_first_candidate_is_analysed_again_and_promoted_without_a_manifest(new_project):
    artifacts, knowledge, identifiers = new_project
    held = analyse(artifacts, knowledge, identifiers, candidate=True)
    assert held.status == "candidate" and knowledge.pointer("n") is None
    again = analyse(artifacts, knowledge, identifiers, candidate=True)
    assert again.version == 2
    assert [t.id for t in load_snapshot(artifacts, again).tables] == [
        t.id for t in load_snapshot(artifacts, held).tables
    ]
    promoted = promote_version(artifacts, knowledge, "n", 2, by="owner", reason="All tables read")
    assert promoted.status == "published" and knowledge.pointer("n") == 2


def test_a_document_only_project_starts_scoped_and_its_analysis_stays_scoped(new_project):
    from application.knowledge.identifier_manifest import first_snapshot
    from core.knowledge.edit import ConceptAdd, apply_changes

    artifacts, knowledge, identifiers = new_project
    defined = apply_changes(
        first_snapshot("n"), [ConceptAdd(name="customer", label="Customer", description="A buyer")]
    ).model_copy(update={"version": 1})
    version = publish_version(
        artifacts, knowledge, defined, origin="change:c", applied="approved", replaces=None
    )
    assert load_snapshot(artifacts, version).identifier_format == "scoped-v1"
    analysed = load_snapshot(artifacts, analyse(artifacts, knowledge, identifiers))
    assert analysed.identifier_format == "scoped-v1" and len(analysed.tables) == 2
    assert {c.name for c in analysed.concepts} == {"customer"}


def test_an_analysis_reads_are_renamed_to_the_tables_registry_ids(new_project):
    """The scan floor's reads of a run are measured before registered_source: they are
    pooled on the table as the published knowledge names it (analysis.renamed_tables)."""
    from application.analysis.analysis import renamed_tables
    from application.knowledge.identifier_source import registered_source

    _artifacts, _knowledge, identifiers = new_project
    fresh = first_analysis()
    effective, _ = registered_source(None, fresh, "s", "Source", identifiers, frozenset())
    ids = {t.name: t.id for t in effective.tables}
    assert renamed_tables(fresh, effective) == {
        "db.users": ids["users"],
        "db.orders": ids["orders"],
    }
    assert renamed_tables(fresh, fresh) == {}  # legacy: the ids are the names
