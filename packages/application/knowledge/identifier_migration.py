"""Prepare, compare and explicitly promote an immutable identifier migration candidate."""

import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation

from pydantic import BaseModel, Field

from application.artifacts import ArtifactStore
from application.knowledge import evidence
from application.knowledge.identifier_manifest import (
    IdentifierManifest,
    MigrationNotice,
    ScopeApproval,
    empty_snapshot,
    migrated,
    plan,
)
from application.knowledge.identifier_probe_failures import (
    ProbePhase,
    ProbeReadFailure,
    probe_failure,
)
from application.knowledge.identifier_store import (
    IdentifierConflict,
    IdentifierRepository,
    MigrationRun,
)
from application.knowledge.identifier_verification import (
    BenchmarkCase,
    BenchmarkResult,
    MigrationVerification,
)
from application.knowledge.knowledge_store import (
    DecisionRefused,
    KnowledgeRepository,
    KnowledgeVersion,
    VersionConflict,
    load_snapshot,
    next_version,
    promote_version,
    publish_version,
    require_migration_artifacts,
)
from application.knowledge.scan_budget import ScanBudget
from core.analysis.athena import QueryResult
from core.knowledge.model import STORED, KnowledgeSnapshot
from core.knowledge.proposal_identity import fingerprint
from core.knowledge.wording import renamed


class ReferenceInventory(BaseModel):
    records: dict[str, list[dict]] = Field(default_factory=dict)
    notices: list[MigrationNotice] = Field(default_factory=list)

    @property
    def digest(self) -> str:
        return fingerprint(self.model_dump(mode="json"))

    @property
    def counts(self) -> dict[str, int]:
        return {kind: len(items) for kind, items in self.records.items()}


def benchmark_tables(snapshot: KnowledgeSnapshot, case: BenchmarkCase) -> set[str]:
    from application.knowledge.evaluation_results import sql_base
    from core.query.firewall import guard_sql, source_columns
    from core.query.plan import compile_plan

    if case.spec is not None:
        return set(compile_plan(snapshot, case.spec, today_is=case.as_of).reads)
    if case.probe is not None:
        table, sql = case.probe.sql(snapshot)
        source = snapshot.table(table).source_id
        return guard_sql(sql, source_columns(snapshot, source))
    base = sql_base(snapshot, case.sql, case.tables)
    source = snapshot.table(base).source_id
    return guard_sql(case.sql, source_columns(snapshot, source))


def result_fingerprint(result: QueryResult, comparison: str = "values") -> str:
    """Exact typed values; identifier strings such as 001 are never treated as numbers."""
    if comparison == "columns_and_rows":
        return fingerprint([result.columns, list(result.types), len(result.rows)])
    rows = []
    for row in result.rows:
        values = []
        for index, value in enumerate(row):
            kind = result.types[index].lower() if index < len(result.types) else ""
            numeric = kind.startswith(
                (
                    "tinyint",
                    "smallint",
                    "integer",
                    "bigint",
                    "int",
                    "double",
                    "real",
                    "float",
                    "decimal",
                    "numeric",
                )
            )
            if value is not None and numeric:
                try:
                    number = Decimal(str(value))
                except InvalidOperation as error:
                    raise ValueError("Invalid numeric benchmark result") from error
                if not number.is_finite():
                    raise ValueError("Non-finite benchmark result")
                # Decimal.normalize() rounds through the ambient decimal context.
                # Canonicalize the exact coefficient instead, including DECIMAL(38).
                sign, digits, exponent = number.as_tuple()
                if not any(digits):
                    sign, digits, exponent = 0, (0,), 0
                else:
                    while digits[-1] == 0:
                        digits = digits[:-1]
                        exponent += 1
                values.append(("number", f"{sign}:{''.join(map(str, digits))}:{exponent}"))
            else:
                values.append(("null", "") if value is None else ("text", str(value)))
        rows.append(values)
    return fingerprint([result.columns, sorted(rows)])


@contextmanager
def held(registry: IdentifierRepository, run: MigrationRun) -> Iterator[str]:
    token = registry.claim_migration(run.project_id, run.id)
    stop = threading.Event()
    errors: list[Exception] = []

    def renew() -> None:
        while not stop.wait(30):
            try:
                registry.renew_migration(run.project_id, run.id, token)
            except Exception as error:
                errors.append(error)
                return

    thread = threading.Thread(target=renew, name="identifier-migration-lease", daemon=True)
    thread.start()
    try:
        yield token
        if errors:
            raise IdentifierConflict("Migration lease was lost") from errors[0]
    finally:
        stop.set()
        thread.join(timeout=2)
        registry.release_migration(run.project_id, run.id, token)


@dataclass
class IdentifierMigrations:
    artifacts: ArtifactStore
    knowledge: KnowledgeRepository
    identifiers: IdentifierRepository
    inventory: Callable[[str, KnowledgeSnapshot], ReferenceInventory]
    source_names: Callable[[str], dict[str, str]]
    read_evidence: (
        Callable[[KnowledgeVersion, KnowledgeSnapshot], evidence.EvidenceLedger] | None
    ) = None
    after_publish: Callable[[str, int], None] | None = None
    membership_writes: bool = False

    def _basis(self, manifest: IdentifierManifest) -> KnowledgeSnapshot:
        active = self.knowledge.active(manifest.project_id)
        if (active.version if active else 0) != manifest.base_version or (
            self.knowledge.source_revision(manifest.project_id) != manifest.source_revision
        ):
            raise VersionConflict(manifest.project_id)
        snapshot = (
            load_snapshot(self.artifacts, active) if active else empty_snapshot(manifest.project_id)
        )
        if self.inventory(manifest.project_id, snapshot).digest != manifest.inventory_digest:
            raise IdentifierConflict("References changed after the manifest was reviewed")
        return snapshot

    def manifest(self, project: str, id: str) -> IdentifierManifest:
        run = self.identifiers.migration(project, id)
        if run is None:
            raise LookupError("Migration not found")
        manifest = IdentifierManifest.model_validate_json(self.artifacts.get_json(run.manifest_key))
        if (manifest.project_id, manifest.id) != (project, id):
            raise IdentifierConflict("Migration manifest does not match its registry record")
        return manifest

    def prepare(
        self, project: str, by: str, approvals: list[ScopeApproval] | None = None
    ) -> tuple[IdentifierManifest, KnowledgeVersion]:
        active = self.knowledge.active(project)
        snapshot = load_snapshot(self.artifacts, active) if active else empty_snapshot(project)
        revision = self.knowledge.source_revision(project)
        inventory = self.inventory(project, snapshot)
        manifest = plan(snapshot, self.identifiers, revision, approvals, self.source_names(project))
        manifest = manifest.model_copy(
            update={
                "inventory_digest": inventory.digest,
                "inventory_counts": inventory.counts,
                "notices": [*manifest.notices, *inventory.notices],
            }
        )
        if any(notice.severity == "block" for notice in manifest.notices):
            raise IdentifierConflict(
                "The reference inventory has blockers; inspect it before migration"
            )
        original = manifest
        for attempt in range(1000):
            prior_run = self.identifiers.migration(project, manifest.id)
            if prior_run is None or prior_run.candidate_version is None:
                break
            prior_candidate = self.knowledge.get(project, prior_run.candidate_version)
            if prior_candidate is not None and prior_candidate.status != "discarded":
                break
            if prior_candidate is None and prior_run.status == "prepared":
                break  # Reserved number: retry the same attempt, never allocate another.
            manifest = original.model_copy(
                update={
                    "notices": [
                        *original.notices,
                        MigrationNotice(
                            kind="migration_retry",
                            target=str(attempt + 1),
                            severity="information",
                            reason="A preceding migration candidate was discarded or removed.",
                        ),
                    ]
                }
            )
        else:
            raise IdentifierConflict("Too many abandoned migration attempts")
        self._basis(manifest)
        self.artifacts.put_json(manifest.key, manifest.model_dump_json())
        self.artifacts.put_json(
            manifest.key.replace("manifest.json", "references.json"), inventory.model_dump_json()
        )
        run = self.identifiers.start_migration(
            MigrationRun(
                id=manifest.id,
                project_id=project,
                manifest_key=manifest.key,
                base_version=manifest.base_version,
                source_revision=revision,
                created_by=by,
                created_at=datetime.now(UTC),
            )
        )
        with held(self.identifiers, run) as token:
            run = self.identifiers.migration(project, manifest.id)
            assert run is not None
            self._basis(manifest)
            origin = f"identifier-migration:{manifest.id}"
            if run.candidate_version is not None:
                candidate = self.knowledge.get(project, run.candidate_version)
                if candidate is not None and candidate.origin != origin:
                    # The reservation is only a journal entry until claim succeeds.
                    # A normal publication may have won that number. Never reuse or
                    # release its files; fence a fresh reservation under this lease.
                    run = self.identifiers.save_migration(
                        run.model_copy(
                            update={
                                "candidate_version": None,
                                "status": "prepared",
                                "verification_key": "",
                            }
                        ),
                        token,
                    )
                    candidate = None
                if candidate is not None:
                    if (candidate.base_version or 0) != manifest.base_version:
                        raise IdentifierConflict("Migration candidate has a different basis")
                    if candidate.status == "discarded":
                        raise IdentifierConflict(
                            "This attempt was discarded; prepare a new attempt"
                        )
                    # A claimed version is visible before its artifacts finish writing.
                    if self._candidate_ready(candidate):
                        if run.status == "prepared":
                            self.identifiers.save_migration(
                                run.model_copy(update={"status": "candidate"}), token
                            )
                        return manifest, candidate
            # Recovery after the candidate published but its journal write lost its reply.
            found = [
                version for version in self.knowledge.list(project) if version.origin == origin
            ]
            if len(found) > 1:
                raise IdentifierConflict("Multiple candidates claim the same migration")
            if found and (
                (found[0].base_version or 0) != manifest.base_version
                or found[0].status == "discarded"
            ):
                raise IdentifierConflict("Migration candidate is discarded or has another basis")
            if found and self._candidate_ready(found[0]):
                candidate = found[0]
            else:
                if run.status != "prepared":
                    run = self.identifiers.save_migration(
                        run.model_copy(update={"status": "prepared", "verification_key": ""}),
                        token,
                    )
                if run.candidate_version is None:
                    run = self.identifiers.save_migration(
                        run.model_copy(
                            update={
                                "candidate_version": found[0].version
                                if found
                                else next_version(self.knowledge, project)
                            }
                        ),
                        token,
                    )
                self.identifiers.renew_migration(project, manifest.id, token)
                transformed = migrated(snapshot, manifest)
                prior = (
                    self.read_evidence(active, snapshot)
                    if self.read_evidence is not None and active is not None
                    else evidence.carry(
                        evidence.read(self.artifacts, project, manifest.base_version)
                        if manifest.base_version
                        else None,
                        snapshot,
                    )
                )
                old_meanings, new_meanings = (
                    evidence.meanings(snapshot),
                    evidence.meanings(transformed),
                )
                carried = prior.model_copy(
                    update={
                        "definitions": {
                            target: support.model_copy(update={"meaning": new_meanings[target]})
                            if target in new_meanings
                            and support.meaning == old_meanings.get(target)
                            else support
                            for target, support in prior.definitions.items()
                        },
                        "words": None
                        if prior.words is None
                        else renamed(prior.words, snapshot, transformed),
                    }
                )
                source = self.knowledge
                identities = self.identifiers

                class ReservedCandidate:
                    def __getattr__(self, name):
                        return getattr(source, name)

                    def claim(self, version):
                        identities.renew_migration(project, manifest.id, token)
                        existing = source.get(project, version.version)
                        if existing is None:
                            return source.claim(version)
                        if (
                            existing.origin != version.origin
                            or existing.status != "candidate"
                            or existing.base_version != version.base_version
                            or source.pointer(project) == version.version
                        ):
                            raise IdentifierConflict(
                                "The reserved version belongs to another publication"
                            )

                    def release(self, version):
                        # Keep the reserved slot for repair. A failed old writer
                        # must not delete a candidate completed by a newer lease.
                        return None

                candidate = publish_version(
                    self.artifacts,
                    ReservedCandidate(),
                    transformed.model_copy(
                        update={
                            "version": run.candidate_version,
                            "created_at": run.created_at,
                        }
                    ),
                    origin=origin,
                    applied="approved",
                    replaces=manifest.base_version or None,
                    candidate=True,
                    source_revision=revision,
                    evidence=carried,
                )
            self.identifiers.save_migration(
                run.model_copy(
                    update={
                        "candidate_version": candidate.version,
                        "status": "candidate",
                        "error": "",
                    }
                ),
                token,
            )
            return manifest, candidate

    def _candidate_ready(self, version: KnowledgeVersion) -> bool:
        try:
            require_migration_artifacts(self.artifacts, version)
        except DecisionRefused:
            return False
        return True

    def verify(
        self,
        project: str,
        id: str,
        cases: list[BenchmarkCase],
        by: str,
        execute: Callable[[KnowledgeSnapshot, BenchmarkCase, int], QueryResult],
        *,
        max_scan_bytes: int,
        valid_for: timedelta = timedelta(hours=1),
        workers: int = 1,
    ) -> MigrationVerification:
        from application.questions.membership_writes import admit_spec

        for case in cases:
            admit_spec(case.spec, enabled=self.membership_writes)
        manifest = self.manifest(project, id)
        try:
            manifest.require_current_reference_policy()
        except ValueError as error:
            raise IdentifierConflict(str(error)) from error
        run = self.identifiers.migration(project, id)
        if run is not None and run.status not in {"candidate", "verified", "promoted"}:
            raise IdentifierConflict("Finish preparing the reserved candidate before verification")
        if run is None or run.candidate_version is None:
            raise IdentifierConflict("Prepare the migration candidate first")
        if len({case.id for case in cases}) != len(cases) or max_scan_bytes <= 0:
            raise ValueError("Benchmark IDs must be unique and the scan budget positive")
        if not 1 <= workers <= 8 or (workers > 1 and any(case.probe is None for case in cases)):
            raise ValueError("Parallel verification requires bounded probes and 1..8 workers")
        for case in cases:
            if sum((bool(case.sql), case.spec is not None, case.probe is not None)) != 1:
                raise ValueError("Each benchmark must contain exactly one SQL, QuerySpec or probe")
            if case.probe is not None and (
                case.probe.input_bytes > 5_000_000_000
                or case.probe.input_bytes > max_scan_bytes
                or case.probe.checked_at < datetime.now(UTC) - timedelta(minutes=30)
                or case.probe.checked_at > datetime.now(UTC) + timedelta(minutes=1)
            ):
                raise ValueError("Refresh the bounded scan plan before verification")
        with held(self.identifiers, run) as token:
            run = self.identifiers.migration(project, id)
            assert run is not None and run.candidate_version is not None
            if run.status not in {"candidate", "verified", "promoted"}:
                raise IdentifierConflict("Candidate preparation is not complete")
            before = self._basis(manifest)
            candidate = self.knowledge.get(project, run.candidate_version)
            if (
                candidate is None
                or candidate.status == "discarded"
                or candidate.origin != f"identifier-migration:{manifest.id}"
                or (candidate.base_version or 0) != manifest.base_version
                or not self._candidate_ready(candidate)
            ):
                raise IdentifierConflict("Migration candidate not found")
            after = load_snapshot(self.artifacts, candidate)
            budget = ScanBudget(max_scan_bytes)
            cases = [
                case.model_copy(update={"as_of": case.as_of or before.created_at.date()})
                for case in cases
            ]

            def compare(case: BenchmarkCase) -> tuple[BenchmarkResult, set[str]]:
                used = 0
                failures: list[ProbeReadFailure] = []
                try:
                    old_tables = benchmark_tables(before, case)
                    new_tables = benchmark_tables(after, case)
                    mapped_tables = {manifest.table_map.get(table, table) for table in old_tables}
                    if mapped_tables != new_tables:
                        raise ValueError("The benchmark changed the tables it reads")
                    outputs = []
                    phases: tuple[ProbePhase, ...] = ("base", "candidate", "base_again")
                    for phase, snapshot in zip(phases, (before, after, before), strict=True):
                        if workers == 1:
                            self.identifiers.renew_migration(project, id, token)
                        if case.probe is not None:
                            upper = budget.reserve_read(case.probe.input_bytes, 5_000_000_000)
                        else:
                            upper = max_scan_bytes - budget.used
                            if upper <= 0:
                                raise ValueError("Benchmark scan budget exhausted")
                            budget.reserve(upper)
                        try:
                            result = execute(snapshot, case, upper)
                        except Exception as error:
                            billed = getattr(error, "scanned_bytes", None)
                            budget.finish(
                                upper, billed, known=getattr(error, "billing_known", False) is True
                            )
                            used += max(0, billed or 0)
                            failed = probe_failure(error, phase, snapshot.version)
                            if case.probe is not None and failed is not None and not budget.stopped:
                                failures.append(failed)
                                if outputs or not failed.same_error(failures[0]):
                                    raise ValueError(
                                        "The probe failure differs across versions"
                                    ) from error
                                continue
                            raise
                        budget.finish(upper, result.scanned_bytes, known=result.billing_known)
                        used += max(0, result.scanned_bytes)
                        if not result.billing_known:
                            raise ValueError("Query scan usage is not confirmed")
                        if not 0 <= result.scanned_bytes <= upper:
                            raise ValueError("Query exceeded its reserved scan allowance")
                        if budget.stopped:
                            raise ValueError("Verification stopped after another failed read")
                        if failures:
                            raise ValueError("The probe changed from failure to success")
                        if case.probe is not None and len(result.rows) > 1:
                            raise ValueError("The probe did not obey LIMIT 1")
                        outputs.append(result)
                    if failures:
                        return (
                            BenchmarkResult(
                                case_id=case.id,
                                outcome="preserved_failure",
                                scanned_bytes=used,
                                failures=failures,
                            ),
                            new_tables,
                        )
                    first, second, _ = outputs
                    a, b, again = (
                        result_fingerprint(result, case.comparison) for result in outputs
                    )
                    outcome = (
                        "incomplete"
                        if any(result.truncated for result in outputs)
                        else "unstable"
                        if a != again
                        else "equal"
                        if a == b
                        else "expected_change"
                        if b == case.expected_digest and case.expected_reason.strip()
                        else "changed"
                    )
                    return (
                        BenchmarkResult(
                            case_id=case.id,
                            outcome=outcome,
                            before=a,
                            after=b,
                            before_rows=len(first.rows),
                            after_rows=len(second.rows),
                            scanned_bytes=used,
                        ),
                        new_tables if outcome in {"equal", "expected_change"} else set(),
                    )
                except Exception as error:
                    budget.stop()
                    return (
                        BenchmarkResult(
                            case_id=case.id,
                            outcome="error",
                            scanned_bytes=used,
                            error=str(error)[:1000],
                            failures=failures,
                        ),
                        set(),
                    )

            # held() keeps the lease alive while independent table reads run. Registry
            # writes and the final basis check remain on the coordinator thread.
            self.identifiers.renew_migration(project, id, token)
            if workers == 1:
                compared = [compare(case) for case in cases]
            else:
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    compared = list(pool.map(compare, cases))
            results = [result for result, _ in compared]
            covered = set().union(*(tables for _, tables in compared))
            now = datetime.now(UTC)
            report = MigrationVerification(
                format=2 if any(result.outcome == "preserved_failure" for result in results) else 1,
                project_id=project,
                manifest_id=id,
                base_version=manifest.base_version,
                candidate_version=candidate.version,
                source_revision=manifest.source_revision,
                inventory_digest=manifest.inventory_digest,
                cases_digest=fingerprint([case.model_dump(mode="json") for case in cases]),
                by=by,
                completed_at=now,
                expires_at=now + valid_for,
                results=results,
                uncovered_tables=sorted({table.id for table in after.tables} - covered),
                cases=cases,
            )
            self._basis(manifest)
            key = report.key
            self.artifacts.put_json(key, report.model_dump_json())
            self.identifiers.save_migration(
                run.model_copy(
                    update={
                        "verification_key": key,
                        "status": "verified" if report.passed else "candidate",
                    }
                ),
                token,
            )
            return report

    def promote(
        self,
        project: str,
        id: str,
        by: str,
        reason: str,
        *,
        confirmed_manifest: str,
        confirmed_verification: str,
    ) -> KnowledgeVersion:
        """Activate durably before scheduling the same work as a normal publication.

        An already-active retry repeats the follow-up calls, so a failed dispatch can
        be recovered without another activation or another promotion decision.
        """
        promoted = self._promote(
            project,
            id,
            by,
            reason,
            confirmed_manifest=confirmed_manifest,
            confirmed_verification=confirmed_verification,
        )
        if self.after_publish is not None:
            self.after_publish(project, promoted.version)
        return promoted

    def _promote(
        self,
        project: str,
        id: str,
        by: str,
        reason: str,
        *,
        confirmed_manifest: str,
        confirmed_verification: str,
    ) -> KnowledgeVersion:
        if confirmed_manifest != id or not reason.strip():
            raise ValueError("Confirm the exact reviewed manifest and give a reason")
        manifest = self.manifest(project, id)
        try:
            manifest.require_current_reference_policy()
        except ValueError as error:
            raise IdentifierConflict(str(error)) from error
        run = self.identifiers.migration(project, id)
        if run is None or not run.verification_key or run.candidate_version is None:
            raise IdentifierConflict("A completed migration comparison is required")
        with held(self.identifiers, run) as token:
            run = self.identifiers.migration(project, id)
            assert run is not None and run.candidate_version is not None
            if run.verification_key != confirmed_verification:
                raise IdentifierConflict("Confirm the exact reviewed comparison")
            active = self.knowledge.active(project)
            if active is not None and active.version == run.candidate_version:
                self.identifiers.save_migration(
                    run.model_copy(update={"status": "promoted"}), token
                )
                return active
            self._basis(manifest)
            report = MigrationVerification.model_validate_json(
                self.artifacts.get_json(run.verification_key),
                context=STORED,
            )
            if (
                not report.passed
                or report.expires_at <= datetime.now(UTC)
                or (
                    report.project_id,
                    report.manifest_id,
                    report.candidate_version,
                )
                != (project, id, run.candidate_version)
            ):
                raise IdentifierConflict(
                    "Migration comparison is incomplete, stale or belongs to another candidate"
                )
            self.identifiers.renew_migration(project, id, token)
            promoted = promote_version(
                self.artifacts,
                self.knowledge,
                project,
                run.candidate_version,
                by=by,
                reason=reason,
                identifier_verification=run.verification_key,
            )
            self.identifiers.save_migration(run.model_copy(update={"status": "promoted"}), token)
            return promoted
