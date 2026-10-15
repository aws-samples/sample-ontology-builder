from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from application.knowledge.identifier_store import IdentifierConflict
from application.knowledge.identifier_verification import BenchmarkResult, MigrationVerification
from application.tests.test_identifier_migrations import case, table_probe_case
from application.tests.test_identifier_migrations import migration as _migration
from core.analysis.athena import QueryFailed, QueryResult, ScanStopped

migration = _migration


def error(column="id", sql_type="varchar", path="one", **kwargs):
    return QueryFailed(
        f"HIVE_BAD_DATA: Malformed ORC file. Cannot read SQL type '{sql_type}' "
        f"from ORC stream '.{column}' of type LONG with attributes {{}} [s3://bucket/{path}]",
        scanned_bytes=kwargs.pop("scanned_bytes", 2),
        billing_known=kwargs.pop("billing_known", True),
        **kwargs,
    )


def run(migration, readings, *, probe=True, budget=100):
    manifest, candidate = migration.prepare("p", "owner")
    seen = []
    samples = iter(readings)

    def read(snapshot, benchmark, allowance):
        seen.append(snapshot.version)
        sample = next(samples)
        if isinstance(sample, Exception):
            raise sample
        return sample

    report = migration.verify(
        "p",
        manifest.id,
        [table_probe_case() if probe else case()],
        "owner",
        read,
        max_scan_bytes=budget,
    )
    return manifest, candidate, report, seen


def test_matching_existing_failure_is_rechecked_covered_and_explicitly_promotable(migration):
    manifest, candidate, report, seen = run(
        migration, [error(path="one"), error(path="two"), error(path="three")]
    )
    assert seen == [1, candidate.version, 1]
    assert report.passed and report.format == 2 and not report.uncovered_tables
    result = report.results[0]
    assert result.outcome == "preserved_failure" and result.scanned_bytes == 6
    assert [f.phase for f in result.failures] == ["base", "candidate", "base_again"]
    assert {f.code for f in result.failures} == {"HIVE_BAD_DATA"}
    assert {f.column for f in result.failures} == {"id"}
    assert len({f.message for f in result.failures}) == 3  # Preserve each file path in evidence.
    assert migration.knowledge.pointer("p") == 1
    loaded = MigrationVerification.model_validate_json(migration.artifacts.get_json(report.key))
    assert loaded.passed and loaded.key == report.key
    promoted = migration.promote(
        "p",
        manifest.id,
        "owner",
        "Reviewed preserved source failure",
        confirmed_manifest=manifest.id,
        confirmed_verification=report.key,
    )
    assert promoted.version == candidate.version


SUCCESS = QueryResult(["id"], [["001"]], 1, types=("varchar",))


@pytest.mark.parametrize(
    "readings",
    [
        [SUCCESS, error()],  # candidate-only error
        [error(), SUCCESS],  # an apparent improvement still needs separate review
        [error(), error(column="other")],
        [error(), error(sql_type="bigint")],
        [
            error(),
            QueryFailed("COLUMN_NOT_FOUND: Column 'id' cannot be resolved", billing_known=True),
        ],
        [error(), error(), SUCCESS],  # the second baseline read must agree too
        [error(), error(), error(column="other")],
    ],
)
def test_new_different_or_unstable_failure_cannot_promote(migration, readings):
    manifest, _, report, _ = run(migration, readings)
    assert not report.passed and report.uncovered_tables
    assert report.results[0].outcome == "error"
    with pytest.raises(IdentifierConflict, match="incomplete"):
        migration.promote(
            "p",
            manifest.id,
            "owner",
            "not equivalent",
            confirmed_manifest=manifest.id,
            confirmed_verification=report.key,
        )
    assert migration.knowledge.pointer("p") == 1


@pytest.mark.parametrize(
    "failure",
    [
        error(billing_known=False),
        error(transient=True),
        error(asked_again=True),
        error(scanned_bytes=101),
        QueryFailed("HIVE_BAD_DATA: unrelated or unrecognized data failure", billing_known=True),
        QueryFailed("AccessDenied: no table access", billing_known=True),
        QueryFailed("Query timed out", billing_known=True),
        ScanStopped("scan limit exceeded", 30, billing_known=True),
    ],
)
def test_unknown_transient_unrecognized_and_budget_failures_are_not_preserved(migration, failure):
    _, _, report, seen = run(migration, [failure])
    assert seen == [1] and not report.passed
    assert report.results[0].outcome == "error"


def test_custom_sql_or_metric_benchmarks_cannot_use_the_probe_exception(migration):
    _, _, report, seen = run(migration, [error()], probe=False)
    assert seen == [1] and not report.passed


def test_preserved_failure_cannot_extend_an_expired_proof(migration):
    manifest, _, report, _ = run(migration, [error(), error(), error()])
    expired = report.model_copy(update={"expires_at": datetime.now(UTC) - timedelta(seconds=1)})
    # Store at the existing pointer to exercise expiry independently of the key guard.
    migration.artifacts.put_json(report.key, expired.model_dump_json())
    with pytest.raises(IdentifierConflict):
        migration.promote(
            "p",
            manifest.id,
            "owner",
            "expired",
            confirmed_manifest=manifest.id,
            confirmed_verification=report.key,
        )


def test_preserved_failure_needs_three_samples_and_the_bound_versions(migration):
    _, _, report, _ = run(migration, [error(), error(), error()])
    result = report.results[0]
    with pytest.raises(ValidationError, match="three matching"):
        BenchmarkResult(
            case_id=result.case_id, outcome="preserved_failure", failures=result.failures[:2]
        )
    assert not report.model_copy(update={"format": 1}).passed
    altered = report.model_copy(deep=True)
    altered.results[0].failures[1].version += 1
    assert not altered.passed
    altered = report.model_copy(deep=True)
    altered.cases[0].probe = None
    assert not altered.passed


def test_successful_comparisons_keep_the_old_proof_format_and_serialization(migration):
    _, _, report, _ = run(migration, [SUCCESS, SUCCESS, SUCCESS])
    assert report.passed and report.format == 1
    assert "failures" not in report.results[0].model_dump(mode="json")
    assert MigrationVerification.model_validate_json(report.model_dump_json()).key == report.key


def test_preserved_failure_does_not_cancel_other_tables_in_parallel(migration):
    from application.knowledge.knowledge_store import load_snapshot, publish_version

    before = load_snapshot(migration.artifacts, migration.knowledge.active("p"))
    base_version = before.version
    before.version += 1
    before.tables.append(before.tables[0].model_copy(update={"id": "db.other", "name": "other"}))
    publish_version(
        migration.artifacts,
        migration.knowledge,
        before,
        origin="additional-table",
        applied="approved",
        replaces=base_version,
    )
    manifest, _ = migration.prepare("p", "owner")
    broken = table_probe_case()
    healthy = broken.model_copy(deep=True)
    healthy.id = "other-table"
    healthy.probe.table = "db.other"
    healthy.probe.name = "other"
    seen = []

    def read(snapshot, benchmark, allowance):
        seen.append((benchmark.id, snapshot.version))
        if benchmark.id == broken.id:
            raise error()
        return SUCCESS

    report = migration.verify(
        "p",
        manifest.id,
        [broken, healthy],
        "owner",
        read,
        max_scan_bytes=100,
        workers=2,
    )
    assert report.passed and not report.uncovered_tables
    assert [r.outcome for r in report.results] == ["preserved_failure", "equal"]
    assert len(seen) == 6
