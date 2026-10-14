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
    identifiers = InMemoryIdentifierRepository()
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
            "tables": [fresh.tables[0].model_copy(update={"label": "Reviewed users"})],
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
