"""The initial-analysis pipeline, one function per stage.

Step Functions calls these through the worker Lambda (`workers.handler`); local runs
and tests call them in order through `InlineStarter`. Either way the stages and the
records they write are the same.
"""

import contextlib
import json
import logging
import math
import time
import uuid
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from application import process_memory
from application.analysis import table_inputs
from application.analysis.analysis_store import (
    AnalysisRepository,
    AnalysisRun,
    SourceBusy,
    TableResult,
    UnreadableRun,
    interpretation_key,
    profile_key,
    references_key,
    relationships_key,
    run_prefix,
    save_profile,
    without_per_source,
)
from application.analysis.deadlines import START_FAILED
from application.analysis.progress import ProgressRepository, Reporter
from application.analysis.publish_measures import PublishMeasures, publish_measures_key
from application.analysis.round_reads import (
    ROUND_RESERVE_S,
    Factory,
    RoundPaused,
    RoundReads,
    link_reads_key,
    publish_reads_key,
)
from application.artifacts import ArtifactNotFound, ArtifactStore
from application.documents.field_dictionaries import needs_document_fields
from application.knowledge.document_definitions import listed
from application.knowledge.expansion_store import InMemoryExpansionRepository
from application.knowledge.identifier_store import IdentifierRepository
from application.knowledge.knowledge_store import (
    InMemoryKnowledgeRepository,
    KnowledgeRepository,
    KnowledgeVersion,
    VersionConflict,
    after_activation,
    discard_version,
    load_snapshot,
    next_version,
    publish_version,
)
from application.knowledge.metric_readings import MetricReadings, locators
from application.knowledge.translation import TranslationStarter
from application.projects.json_links import structural_links
from application.projects.repository import STORED_LANGUAGES
from application.projects.source_store import Source, SourceRepository, load_catalog
from application.questions import cost_metrics
from application.questions.question_store import QuestionRepository
from application.settings import (
    MOVEMENT_SHARE,
    PUBLISH_SHARE,
    SAME_ROWS_SHARE,
    SEMANTICS_BUDGET_SHARE,
)
from core.analysis.athena import (
    QueryResult,
    every_row,
    retrying,
)
from core.analysis.family_metrics import align_family_metrics, align_role_rates
from core.analysis.interpret import (
    InterpretationResult,
    holds_time,
)
from core.analysis.keys_held import HeldKeys, held_keys
from core.analysis.lag import measure_lags
from core.analysis.link import Named, discover
from core.analysis.link_axes import Axis
from core.analysis.link_columns import DefinedValues, Markers
from core.analysis.link_declared import (
    commented_candidates,
    commented_peers,
    declared_candidates,
)
from core.analysis.link_relationships import Relationship
from core.analysis.own_rows import own_rows, with_own_rows
from core.analysis.period_active import with_period_active
from core.analysis.profile import ScanMeter, TableProfile, partition_filter
from core.knowledge.assemble import assemble, label_notes
from core.knowledge.code_sets import by_scope
from core.knowledge.concepts import derive_concepts
from core.knowledge.definitions import measure_definition_pairs
from core.knowledge.described_joins import measure_described_joins
from core.knowledge.discriminator import measure_scope_values
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.edit import replay
from core.knowledge.forms import carried
from core.knowledge.labels import label_collisions
from core.knowledge.merge import SourceMerge, merge_source
from core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from core.knowledge.namesakes import fold_published, one_per_definition
from core.knowledge.null_meanings import with_null_readings
from core.knowledge.paired_references import joined_as_paired
from core.knowledge.reference_readings import (
    ReferenceReading,
    ReferenceReadings,
    joined_as_read,
)
from core.knowledge.row_identity import measure_row_identities
from core.knowledge.same_rows import measure_same_rows
from core.knowledge.scan_floor import answered, propose_floors
from core.knowledge.scope_coverage import measure_scope_coverage
from core.knowledge.semantics import measure_semantics, propose_labels
from core.knowledge.service_namesakes import told_apart
from core.knowledge.thresholds import with_parallel_readings, with_threshold_readings
from core.knowledge.time_partitions import (
    confirm_time_partitions,
    named_metrics,
    one_metric_per_family,
)
from core.knowledge.verify import (
    carry_unverified,
    held_as_verified,
    hold_published_joins,
    joins_by_day,
    plans_once,
    unverified_counts,
    verify_changed,
    verify_exclusions,
    verify_identities,
    verify_keys,
    verify_metrics,
)
from core.query.asked_relations import read_for, ways_asked
from core.query.default_filter import default_filters
from core.source_context.model import ContextError, Revision
from core.source_context.project import apply_context, declared_keys, interpreted_catalog
from core.sources.catalog import Catalog, Table
from core.sources.value_definitions import defined_code
from core.sources.value_definitions import defined_values as source_values
from core.stopping import Stopped, unwanted
from core.validation_errors import error_text

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py): worker, api,


log = logging.getLogger(__name__)

ProfileFn = Callable[[Source, Table, ScanMeter], TableProfile]


class InterpretFn(Protocol):
    """A table interpreted, its words written in `language` (the project's base language)."""

    def __call__(
        self,
        table: Table,
        profile: TableProfile,
        relationships: list[Relationship],
        neighbours: dict[str, Table],
        /,
        *,
        language: str = "ko",
        held: Sequence[HeldKeys] = (),
    ) -> InterpretationResult: ...


@dataclass(frozen=True)
class Stop:
    """The question a query runs for, and whether its asker stopped it (`asked`, a read
    of the question's record): a query running when it is stopped is stopped in Athena.
    So is one of a path wanted no longer, though its question goes on (stopping.unwanted).
    Run in the worker, the worker reads the question's record itself, by its id."""

    project_id: str
    question_id: str
    asked: Stopped

    def requested(self) -> bool:
        return unwanted() or self.asked()


class QueryFactory(Protocol):
    """Runs SQL where the source lives; returns the result and bills the scan to the run.
    `max_scanned_bytes`: a query is stopped past it (within a factory's own limit).
    `stop`: the question it runs for; stopped by its asker, Cancelled is raised.
    `timeout_s`: it is stopped past this, within the time any query has (None: that)."""

    def __call__(
        self,
        source: Source,
        consume: Callable[[int], None],
        max_scanned_bytes: int | None = None,
        /,
        *,
        stop: Stop | None = None,
        timeout_s: float | None = None,
    ) -> Callable[[str], QueryResult]: ...


class ScopedQuery(Protocol):
    """source_query held to a scoped person's session policy."""

    def __call__(
        self,
        source: Source,
        policy: str,
        max_scanned_bytes: int | None = None,
        /,
        *,
        stop: Stop | None = None,
        timeout_s: float | None = None,
    ) -> Callable[[str], QueryResult]: ...


# How many times a publish is merged over a newer active version before the run fails.
PUBLISH_TRIES = 3


# The newest stored answers of a project read for the scan floor's samples at publish.
ANSWERS_SAMPLED = 500
# What of a publish round's invocation its last work (labels, floors, the version written,
# the registry's receipts, the run's record) is begun within at least: it reads nothing and
# keeps nothing, so a round with less stops before it and the next does it. A 6,000-metric
# source takes about 30 s of it locally since its quadratic parts went (over 12 minutes
# before, past the worker's 15).
FINAL_RESERVE_S = 300.0
# The share of the function's memory past which a round does not begin the final work.
FINAL_MEMORY_SHARE = 0.7


class ProfilesRefused(Exception):
    """Tables whose profile failed for a cause outside their data (a grant missing, the
    engine's load): the run fails, coded, the tables listed, and nothing is published, so
    no knowledge is built on what was not read (a version whose profiles were mostly
    refused a grant was otherwise published active)."""

    code = "analysis.profiles_refused"

    def __init__(self, refused: dict[str, str]) -> None:
        self.refused = refused
        listed = ", ".join(f"{t} ({c})" for t, c in sorted(refused.items()))
        super().__init__(f"[{self.code}] {len(refused)}개 테이블을 읽지 못했습니다: {listed}")


def holds_time_on(
    catalog: Catalog,
    profiles: dict[str, TableProfile],
    tables: Iterable[TableKnowledge] = (),
) -> Callable[[str, str], bool]:
    """Whether a table's column holds time, on this run's profile (interpret.holds_time).
    Asked by the knowledge's table id; the catalog and the profiles are by physical name,
    the id only in legacy knowledge: `tables`, the knowledge's, say each id's name."""
    named = {t.id: f"{t.database}.{t.name}" for t in tables}
    types = {
        (f"{t.database}.{t.name}", c.name): c.type
        for t in catalog.tables
        for c in [*t.columns, *t.partition_keys]
    }

    def holds(table: str, column: str) -> bool:
        table = named.get(table, table)
        profile = profiles.get(table)
        observed = next((c for c in profile.columns if c.name == column), None) if profile else None
        return holds_time(types.get((table, column), ""), observed)

    return holds


def renamed_tables(fresh: KnowledgeSnapshot, named: KnowledgeSnapshot) -> dict[str, str]:
    """Each of `fresh`'s table ids as `named`, the same source's tables with the ids the
    knowledge gives them (identifier_source.registered_source), names it: by physical
    name, one source's tables having one each."""
    ids = {(t.database, t.name): t.id for t in named.tables}
    return {
        t.id: ids[(t.database, t.name)]
        for t in fresh.tables
        if (t.database, t.name) in ids and ids[(t.database, t.name)] != t.id
    }


def active_lineage(
    knowledge: KnowledgeRepository,
    project: str,
    versions: Iterable[KnowledgeVersion],
    active: KnowledgeVersion | None,
) -> dict[int, KnowledgeVersion]:
    """The active version and those it was built over, by number: what a merge over it
    holds, so the only versions whose analysis readings are its evidence."""
    known = {version.version: version for version in versions}
    chain: dict[int, KnowledgeVersion] = {}
    current = active
    while current is not None and current.version not in chain:
        chain[current.version] = current
        current = (
            known.get(current.base_version) or knowledge.get(project, current.base_version)
            if current.base_version is not None
            else None
        )
    return chain


def published_run_ids(
    knowledge: KnowledgeRepository,
    project: str,
    versions: Iterable[KnowledgeVersion],
    active: KnowledgeVersion | None,
) -> frozenset[str]:
    """A retry cannot become new evidence after the snapshot's short run list rolls over."""
    known = {version.version: version for version in versions}
    # Older versions predate activation receipts. The active base chain also proves
    # publication; a claimed or held candidate outside that chain proves nothing.
    chain = active_lineage(knowledge, project, known.values(), active)
    proven = knowledge.activated_versions(project) | set(chain)
    return frozenset(
        version.origin
        for number, version in {**known, **chain}.items()
        if number in proven and version.status == "published"
    )


def refuse_outside_failures(profiles: dict[str, TableProfile]) -> None:
    refused = {i: p.cause for i, p in profiles.items() if p.cause}
    if refused:
        raise ProfilesRefused(refused)


@dataclass
class Pipeline:
    runs: AnalysisRepository
    sources: SourceRepository
    artifacts: ArtifactStore
    # The source's warehouse and the model, as the app assembles them (adapters.warehouse
    # .analysis profile_source_table and source_query, adapters.models.analysis
    # interpret_with_bedrock, or a test's own).
    profile_fn: ProfileFn = field(kw_only=True)
    query_factory: QueryFactory = field(kw_only=True)
    knowledge: KnowledgeRepository = field(default_factory=InMemoryKnowledgeRepository)
    context_for_run: Callable[[AnalysisRun], Revision | None] | None = None
    context_current: Callable[[AnalysisRun, Revision], bool] | None = None
    interpret_fn: InterpretFn = field(kw_only=True)
    # Reads what the columns their names leave unsaid refer to (knowledge/reference_readings
    # .py, adapters.models.analysis read_references_with_bedrock). None: they wait for a person.
    references_fn: Callable[[KnowledgeSnapshot], ReferenceReadings] | None = None
    # What share of a run's budget its time-semantics measurement may scan.
    semantics_budget_share: float = SEMANTICS_BUDGET_SHARE
    # The project's questions, whose answers' scans are samples of the scan floor.
    questions: QuestionRepository | None = None
    # The project's knowledge languages, its base first (application.projects.repository
    # .knowledge_languages): the analysis writes its words in the base one. None given:
    # Korean, as every project stored before the setting.
    languages: Callable[[str], tuple[str, ...]] = lambda _: STORED_LANGUAGES
    # Starts the forms of the other languages for a project whose version this run made
    # active (application.knowledge.translation); none given, none are started.
    translations: TranslationStarter | None = None
    # Told the project whose knowledge a version this run made active changed: the
    # documents analysed before any table's knowledge was published are registered again
    # on it (application.documents.documents_before_tables); none given, none are.
    documents_before_tables: Callable[[str], None] | None = None
    # Index published native dictionaries predating the field reader. This needs
    # only the original publication; an unchanged table analysis can perform it.
    document_field_backfill: Callable[[str], None] | None = None
    # Separate, optional observation records. Older runs and workers need none.
    progress: ProgressRepository | None = None
    identifiers: IdentifierRepository | None = None
    expansion: Any = None
    # Each analysis's reading of each metric, kept beside the knowledge
    # (application.knowledge.metric_readings): the registry's rows, the app's own.
    readings: MetricReadings = field(
        default_factory=lambda: MetricReadings(InMemoryExpansionRepository())
    )

    def _defined(self, project: str) -> list[DocumentDefinition]:
        """The definitions registered of the project's documents; none where the pipeline has
        no registry of them."""
        registry = getattr(self.expansion, "registry", None)
        return [] if registry is None else listed(registry.records, project)

    def _report(self, run: AnalysisRun) -> Reporter:
        return Reporter(self.progress, run.project_id, run.id)

    def _run(self, event: dict[str, Any]) -> AnalysisRun:
        run = self.runs.get(event["project_id"], event["run_id"])
        if run is None:
            raise LookupError(f"analysis run {event['run_id']} not found")
        return run

    def prepare(self, event: dict[str, Any]) -> dict[str, Any]:
        run = self._run(event)
        if self.context_for_run:
            context = self.context_for_run(run)
            run = run.model_copy(update={"context_revision": context.id if context else ""})
            self.runs.put(run)
        catalog = load_catalog(self.artifacts, run.catalog_key)
        table_inputs.write(self.artifacts, run, "profile", catalog)
        self._report(run).begin("profile", "tables", len(catalog.tables))
        self.runs.put(run.model_copy(update={"stage": "profile"}))
        return {
            "tables": [
                {**run_ids(run), "database": t.database, "table": t.name} for t in catalog.tables
            ]
        }

    def profile(self, event: dict[str, Any]) -> dict[str, Any]:
        run = self._run(event)
        report = self._report(run)
        report.begin("profile", "tables", run.table_count)
        report.record("profile", _table_id(event), "running")
        source = self.sources.get(run.project_id, run.source_id)
        prepared = table_inputs.read(
            self.artifacts, run, "profile", event["database"], event["table"]
        )
        if prepared is not None:
            table = prepared.table
        else:
            catalog = load_catalog(self.artifacts, run.catalog_key)
            table = next(
                t
                for t in catalog.tables
                if (t.database, t.name) == (event["database"], event["table"])
            )
        meter = ScanMeter(
            consume=lambda n: self.runs.add_scanned(run.project_id, run.id, n, "profile")
        )
        profile = self.profile_fn(source, table, meter)
        save_profile(self.artifacts, run, profile)
        self.runs.add_progress(
            run.project_id, run.id, "profiled", table.database + "." + table.name
        )
        report.record(
            "profile",
            _table_id(event),
            "failed" if profile.status in ("failed", "skipped_budget") else "completed",
        )
        return TableResult(
            database=profile.database,
            table=profile.table,
            status=profile.status,
            scanned_bytes=profile.scanned_bytes,
            error=profile.error,
        ).model_dump()

    def profile_failed(self, event: dict[str, Any]) -> dict[str, Any]:
        """A table whose profile stage crashed (the state machine's Map caught it: a Lambda
        timed out or ran out of memory): failed with the error, like one the profile
        itself failed, so the others are linked, interpreted and published."""
        run = self._run(event)
        error = _caught(event)
        profile = TableProfile(
            database=event["database"], table=event["table"], status="failed", error=error
        )
        save_profile(self.artifacts, run, profile)
        self.runs.add_progress(run.project_id, run.id, "profiled", _table_id(event))
        report = self._report(run)
        report.begin("profile", "tables", run.table_count)
        report.record("profile", _table_id(event), "failed")
        return TableResult(
            database=profile.database,
            table=profile.table,
            status="failed",
            scanned_bytes=0,
            error=error,
        ).model_dump()

    def link(
        self, event: dict[str, Any], remaining_s: Callable[[], float] = lambda: math.inf
    ) -> dict[str, Any]:
        """Discover and measure relationships across every profiled table of the run.

        Run in rounds as a publish is (`round` of the event, 0 the first; `remaining_s`:
        what is left of the invocation): a round with too little left for another read
        returns "continue", every read it made kept, and the next, the state machine's,
        runs the link again from its start, each kept read answered as it was
        (round_reads.py): the relationships come out as one round would have found them.
        """
        run = self._run(event)
        report = self._report(run)
        report.finish("profile")
        source = self.sources.get(run.project_id, run.source_id)
        catalog = load_catalog(self.artifacts, run.catalog_key)
        self.runs.put(run.model_copy(update={"stage": "link"}))
        profiles = [
            TableProfile.model_validate_json(
                self.artifacts.get_json(profile_key(run, t.database, t.name))
            )
            for t in catalog.tables
        ]
        # Before the stages that read and ask the model more: a profile refused for a
        # cause outside the data fails the run here.
        profiled = {f"{p.database}.{p.table}": p for p in profiles}
        refuse_outside_failures(profiled)
        tables = {(t.database, t.name): t for t in catalog.tables}
        filters = {
            f"{p.database}.{p.table}": partition_filter(tables[(p.database, p.table)], p.partition)
            for p in profiles
        }
        consume = lambda n: self.runs.add_scanned(run.project_id, run.id, n, "link")  # noqa: E731
        round_ = int(event.get("round", 0))
        # Written when a round stops alone: a link cut off is failed, not resumed, and its
        # reads hold every dictionary's rows (tens of MB over a large source), which a
        # write every few seconds would write whole again each time.
        reads = RoundReads(
            self.artifacts,
            link_reads_key(run),
            resumed=round_ > 0,
            remaining_s=remaining_s,
            save_every_s=None,
            incremental=True,
        )
        context = self.context_for_run(run) if self.context_for_run else None
        # Keys the source's material declares: peers proposed both ways, measured as any;
        # which side is the parent they do not say.
        peers = declared_candidates(declared_keys(context.context), profiles) if context else []
        # A comment naming a table but a column it lacks (a renamed key): a peer only.
        peers += commented_peers(catalog.tables, profiles)
        # Joins that say their parent: the catalog's column comments ("Foreign key to
        # vendor.vendor_id") and the source's structure.
        directed = [
            *structural_links(source, self.artifacts, profiles),
            *commented_candidates(catalog.tables, profiles),
        ]
        try:
            with report.phase("link"):
                markers, defined_values, by_day = self._link_values(
                    run.project_id, run.source_id, catalog
                )
                # Every link query reads all its rows (a sketch, a lookup): a cut one fails.
                read = report.query(every_row(reads.factory(self.query_factory)(source, consume)))
                result = discover(
                    profiles,
                    filters,
                    read,
                    markers=markers,
                    defined_values=defined_values,
                    provided=[*directed, *peers],
                    directed=directed,
                    by_day=by_day,
                )
                held = None
                if self.references_fn:
                    held = with_own_rows(
                        held_keys(result.relationships, profiled),
                        own_rows(profiles, filters, read, result.relationships),
                    )
        except RoundPaused:
            reads.save()
            log.info(
                "link.paused %s",
                json.dumps(
                    {"run": run.id, "round": round_, "kept": reads.kept, "made": reads.made}
                ),
            )
            return {"continue": True, "round": round_ + 1}
        self.artifacts.put_json(
            relationships_key(run),
            json.dumps(
                {
                    "relationships": [r.model_dump(mode="json") for r in result.relationships],
                    "shared_axes": [a.model_dump() for a in result.shared_axes],
                    "widespread_values": result.widespread_values,
                    "errors": result.errors,
                    "ambiguous_domains": result.ambiguous_domains,
                    "dictionary_rows": result.dictionary_rows,
                    "scanned": result.scanned,
                },
                ensure_ascii=False,
            ),
        )
        counts: dict[str, int] = {}
        table_inputs.write(
            self.artifacts,
            run,
            "interpret",
            interpreted_catalog(catalog, context, profiled),
            result.relationships,
            held,
        )
        for rel in result.relationships:
            counts[rel.status] = counts.get(rel.status, 0) + 1
        return {"relationships": counts, "continue": False, "round": round_}

    def _link_values(
        self, project_id: str, source_id: str, catalog: Catalog
    ) -> tuple[Markers, DefinedValues, Collection[Named]]:
        """Missing markers, positive code exceptions and the published joins whose days are
        asked again, always in the source's scope."""
        defined: DefinedValues = {}
        for table in catalog.tables:
            for column in [*table.columns, *table.partition_keys]:
                if values := source_values(column.description):
                    defined.setdefault(f"{table.database}.{table.name}", {})[column.name] = values
        active = self.knowledge.active(project_id)
        if active is None:
            return {}, defined, ()
        snapshot = load_snapshot(self.artifacts, active)
        captured = {
            (table.database, table.name, column.name): column
            for table in catalog.tables
            for column in [*table.columns, *table.partition_keys]
        }
        markers: Markers = {}
        for table in snapshot.tables:
            if table.source_id != source_id:
                continue
            for column in table.columns:
                current = captured.get((table.database, table.name, column.name))
                if current is None or (current.type, current.description) != (
                    column.type,
                    column.source_description,
                ):
                    continue
                if column.source_value_meanings:
                    # The source's entries as the last analysis read them: one saying no
                    # value is no code to keep in the comparison.
                    read = source_values(column.source_description, column.source_value_meanings)
                    scoped = defined.setdefault(f"{table.database}.{table.name}", {})
                    if read:
                        scoped[column.name] = read
                    else:
                        scoped.pop(column.name, None)
                known = frozenset(
                    v
                    for v in (column.no_value_marker,)
                    if v is not None
                    and not defined_code(column.source_description, v, column.source_value_meanings)
                    and v not in column.declined_no_value_markers
                )
                if known:
                    # By physical name, as the link stage looks them up: a scoped table's
                    # id is not its name.
                    markers.setdefault(f"{table.database}.{table.name}", {})[column.name] = known
                if column.declined_no_value_markers:
                    kept = defined.setdefault(f"{table.database}.{table.name}", {})
                    kept[column.name] = kept.get(column.name, frozenset()) | frozenset(
                        column.declined_no_value_markers
                    )
        return markers, defined, joins_by_day(snapshot, source_id)

    def interpret(self, event: dict[str, Any]) -> dict[str, Any]:
        """Explain one table with the model, grounded in its profile and measured joins."""
        run = self._run(event)
        report = self._report(run)
        report.begin("interpret", "tables", run.table_count)
        report.record("interpret", _table_id(event), "running")
        if run.stage != "interpret":
            self.runs.put(run.model_copy(update={"stage": "interpret"}))
        prepared = table_inputs.read(
            self.artifacts, run, "interpret", event["database"], event["table"]
        )
        if prepared is None:
            catalog = interpreted_catalog(
                load_catalog(self.artifacts, run.catalog_key),
                self.context_for_run(run) if self.context_for_run else None,
            )
            relationships = [
                Relationship.model_validate(r)
                for r in json.loads(self.artifacts.get_json(relationships_key(run)))[
                    "relationships"
                ]
            ]
            table_inputs.write(self.artifacts, run, "interpret", catalog, relationships)
            prepared = table_inputs.read(
                self.artifacts, run, "interpret", event["database"], event["table"]
            )
            assert prepared is not None
        table_id = f"{event['database']}.{event['table']}"
        table = prepared.table
        profile = TableProfile.model_validate_json(
            self.artifacts.get_json(profile_key(run, table.database, table.name))
        )
        language = self.languages(run.project_id)[0]
        result = self.interpret_fn(
            table,
            profile,
            prepared.relationships,
            prepared.neighbours,
            language=language,
            held=prepared.held,
        )
        # The "active in a period" count an entity table's last-activity column gives,
        # which the model's one time column per metric leaves out (period_active.py).
        result = with_period_active(result, table, profile, language)
        # What the table's interpretation cost (each try's call; its prompt is not cached).
        tokens = {"input": result.input_tokens, "output": result.output_tokens}
        cost_metrics.spent(tokens, result.model, engine="analysis")
        self.artifacts.put_json(
            interpretation_key(run, table.database, table.name), result.model_dump_json()
        )
        self.runs.add_progress(run.project_id, run.id, "interpreted", table_id)
        report.record("interpret", table_id, "failed" if result.status == "failed" else "completed")
        metrics = len(result.interpretation.metrics) if result.interpretation else 0
        return {
            "table": table_id,
            "status": result.status,
            "metrics": metrics,
            "issues": len(result.issues),
            "error": result.error,
        }

    def interpret_failed(self, event: dict[str, Any]) -> dict[str, Any]:
        """A table whose interpret stage crashed (caught by the Map): not interpreted, with
        the error, like one the model could not explain; the others are published."""
        run = self._run(event)
        error = _caught(event)
        result = InterpretationResult(
            database=event["database"], table=event["table"], status="failed", error=error
        )
        self.artifacts.put_json(
            interpretation_key(run, event["database"], event["table"]), result.model_dump_json()
        )
        self.runs.add_progress(run.project_id, run.id, "interpreted", _table_id(event))
        report = self._report(run)
        report.begin("interpret", "tables", run.table_count)
        report.record("interpret", _table_id(event), "failed")
        return {
            "table": _table_id(event),
            "status": "failed",
            "metrics": 0,
            "issues": 0,
            "error": error,
        }

    def publish(
        self, event: dict[str, Any], remaining_s: Callable[[], float] = lambda: math.inf
    ) -> dict[str, Any]:
        """Assemble, check every metric against the source, and activate a new version.

        The first knowledge of a project is applied automatically; so is the initial
        analysis of a newly connected source. A candidate run publishes its version
        beside the active one instead, and a candidate it published before (from an
        active version since replaced) is discarded for it.

        Run in rounds (`round` of the event, 0 the first) while a read would not end
        within the invocation (`remaining_s`: what is left of it): a round that stops
        returns "continue" and the next, the state machine's, resumes it with every read
        made before kept (round_reads.py).
        """
        run = self._run(event)
        report = self._report(run)
        report.finish("interpret")
        self.runs.put(run.model_copy(update={"stage": "publish"}))
        round_ = int(event.get("round", 0))
        publication = event.get("publication_job_id")
        # A UI republication has its own read journal. Retrying its first invocation
        # resumes that journal too, without reusing another publication's measurements.
        suffix = (
            f".publication-{uuid.uuid5(uuid.NAMESPACE_URL, str(publication)).hex}"
            if publication
            else ""
        )
        resumed = round_ > 0 or bool(publication)
        reads = RoundReads(
            self.artifacts,
            publish_reads_key(run) + suffix,
            resumed=resumed,
            allow_new=bool(publication) and round_ == 0,
            remaining_s=remaining_s,
            incremental=True,
        )
        # What the definition pairs and scope coverage found in the rounds before, and the
        # time they may still take (publish_measures.py).
        measures = PublishMeasures(
            self.artifacts, publish_measures_key(run) + suffix, resumed=resumed, round_=round_
        )
        try:
            snapshot = None
            if measures.published is None:
                snapshot = self._publish(
                    event, run, reads.factory(self.query_factory), report, measures, remaining_s
                )
            published = self._after_publish(run, measures, remaining_s, snapshot)
        except RoundPaused:
            reads.save()
            measures.save()
            log.info(
                "publish.paused %s",
                json.dumps(
                    {
                        "run": run.id,
                        "round": round_,
                        "kept": reads.kept,
                        "made": reads.made,
                        "pairs": len(measures.pairs),
                        "coverage": len(measures.coverage),
                        "measure_s": round(measures.spent_s),
                    }
                ),
            )
            return {"continue": True, "round": round_ + 1}
        reads.save()
        return {**published, "continue": False, "round": round_}

    def _own_rows(self, run: AnalysisRun, snapshot: KnowledgeSnapshot) -> dict[str, list[str]]:
        """Of each table of the run, by its id, the columns the link stage measured to name other
        rows of it by its key (analysis/own_rows.py), as the interpretation was told of them."""
        found = {}
        for table in snapshot.tables:
            if table.source_id != run.source_id:
                continue
            told = table_inputs.read(self.artifacts, run, "interpret", table.database, table.name)
            named = [
                h.column
                for h in (told.held if told else [])
                if h.alike and [h.key] == table.key_columns
            ]
            if named:
                found[table.id] = named
        return found

    def _references(
        self, run: AnalysisRun, snapshot: KnowledgeSnapshot, remaining_s: Callable[[], float]
    ) -> list[ReferenceReading]:
        """What the run's columns were read to refer to, read once: the publish's next round
        and its publication again take what was kept. A model that did not answer is asked
        again by them."""
        if self.references_fn is None:
            return []
        with contextlib.suppress(ArtifactNotFound):
            kept = self.artifacts.get_json(references_key(run))
            return ReferenceReadings.model_validate_json(kept).readings
        if remaining_s() < ROUND_RESERVE_S:
            raise RoundPaused
        read = self.references_fn(snapshot)
        if read.model:
            cost_metrics.spent(read.tokens, read.model, engine="analysis")
        if not read.failed:
            self.artifacts.put_json(references_key(run), read.model_dump_json())
        return read.readings

    def _publish(
        self,
        event: dict[str, Any],
        run: AnalysisRun,
        query_factory: Factory,
        report: Reporter,
        measures: PublishMeasures,
        remaining_s: Callable[[], float] = lambda: math.inf,
    ) -> KnowledgeSnapshot:
        source = self.sources.get(run.project_id, run.source_id)
        catalog = load_catalog(self.artifacts, run.catalog_key)
        ids = [f"{t.database}.{t.name}" for t in catalog.tables]
        profiles = {
            i: TableProfile.model_validate_json(
                self.artifacts.get_json(profile_key(run, *i.split(".", 1)))
            )
            for i in ids
        }
        refuse_outside_failures(profiles)
        linked = json.loads(self.artifacts.get_json(relationships_key(run)))
        relationships = [Relationship.model_validate(r) for r in linked["relationships"]]
        interpretations = {
            i: InterpretationResult.model_validate_json(
                self.artifacts.get_json(interpretation_key(run, *i.split(".", 1)))
            )
            for i in ids
        }
        # The members of a family (one template's tables, a region's each), interpreted
        # one call apiece, under one metric contract: every member's metrics where its
        # columns hold them, one time column per metric (family_metrics.py).
        interpretations = align_family_metrics(catalog, interpretations, profiles)
        # Each service's success rate of a role the knowledge binds across services, where a
        # table holds its result status and no rate of it (family_metrics.py).
        known = self.knowledge.active(run.project_id)
        interpretations = align_role_rates(
            catalog,
            interpretations,
            profiles,
            derive_concepts(load_snapshot(self.artifacts, known)) if known else None,
            self.languages(run.project_id)[0],
        )
        with report.phase("assemble", "version"):
            fresh = assemble(
                project_id=run.project_id,
                # Numbered again when it is published over the active version (below).
                version=next_version(self.knowledge, run.project_id),
                source_id=run.source_id,
                run_id=run.id,
                catalog=catalog,
                profiles=profiles,
                relationships=relationships,
                interpretations=interpretations,
                dictionary_rows=linked.get("dictionary_rows", {}),
                shared_axes=[Axis.model_validate(a) for a in linked.get("shared_axes", [])],
            ).model_copy(update={"base_language": self.languages(run.project_id)[0]})
        # A figure cut at a threshold its catalog does not state, beside its other readings
        # (knowledge/thresholds.py): verified, measured as pairs and asked like any metric.
        # The active version's own, which a re-analysis keeps, are read so too.
        active_now = self.knowledge.active(run.project_id)
        kept_now = load_snapshot(self.artifacts, active_now) if active_now else None
        # A threshold figure on the other side of a parallel measure (departure / arrival),
        # where the knowledge compares that side so already; then every one's readings.
        fresh = with_parallel_readings(fresh, kept_now)
        fresh = with_threshold_readings(fresh, kept_now)
        # What an empty value means, as the interpretation wrote it, a figure of its own
        # (knowledge/null_meanings.py).
        fresh = with_null_readings(fresh, kept_now)
        consume = lambda n: self.runs.add_scanned(run.project_id, run.id, n, "publish")  # noqa: E731
        # A query the engine turned away for its load is asked again: a failure that
        # stood would stand as a verdict (a metric invalid, a key not unique) until the
        # next analysis.
        query = report.query(retrying(every_row(query_factory(source, consume))))
        # How far each date is from its partition: one pruned query per partitioned table.
        with report.phase("partition_lag"):
            fresh = measure_lags(fresh, profiles, query)
        # A plan is asked of the source once for this publish, whoever asks for it.
        planned = plans_once(query)
        with report.phase("verify_metrics"):
            fresh = verify_metrics(fresh, planned)
        with report.phase("verify_keys"):
            # The identifiers the active version's metrics of these tables count are counted
            # too: a published count of the rows by another key is one figure with a new one.
            active_version = self.knowledge.active(run.project_id)
            fresh = verify_keys(
                fresh,
                query,
                load_snapshot(self.artifacts, active_version) if active_version else None,
            )
            # A reference only the analysis's reading of a column names (a role's key of
            # 1 to n, a manager in the same table), or that the link stage measured a column
            # to make to other rows of its table: measured on the keys just verified.
            fresh = measure_described_joins(fresh, query, self._own_rows(run, fresh))
            # And one no rule finds in the words it is said in, read by a model: as the link
            # stage measured it.
            read = self._references(run, fresh, remaining_s)
            fresh = joined_as_read(fresh, relationships, read, run.source_id)
            # And one a join of two keys sets beside a column whose reference is known by now.
            fresh = joined_as_paired(fresh, relationships, run.source_id)
        # What each metric's number is in time (events, a day's state, a total to date),
        # from how its columns move across the newest days: one query per snapshot table,
        # all of them within a cap of their own, a share of the run's budget.
        measuring = lambda n: self.runs.add_scanned(run.project_id, run.id, n, "semantics")  # noqa: E731
        semantics_budget = int(run.budget_bytes * self.semantics_budget_share)
        # The time semantics may spend MOVEMENT_SHARE of it at most: the rest is reserved for
        # the stages after it: one movement query stopped at its cap could spend the whole
        # share, and the family pick and the person key would not be measured.
        movements_budget = int(semantics_budget * MOVEMENT_SHARE)
        with report.phase("time_semantics"):
            fresh, movements = measure_semantics(
                fresh,
                lambda cap: report.query(every_row(query_factory(source, measuring, cap))),
                movements_budget,
            )
        # The reserve and what the movements left of theirs: the scope values (DAYS partitions
        # a read) leave PUBLISH_SHARE of the reserve to the stages read at publish, on the
        # knowledge as published, so neither starves the other (the scope values could take
        # it all, and no row identity be read): the row identities (one partition a
        # table), then the definition pairs (two tables over their newest days).
        left = semantics_budget - sum(
            (m.scanned_bytes or 0) + (m.probe_bytes or 0) for m in movements
        )
        held_for_publish = int((semantics_budget - movements_budget) * PUBLISH_SHARE)
        # Which code value each table of a family (one per game) holds the rows of: a term
        # naming the code then picks the table (knowledge/discriminator.py).
        with report.phase("scope_values"):
            fresh, scopes = measure_scope_values(
                fresh,
                lambda cap: report.query(every_row(query_factory(source, measuring, cap))),
                max(0, left - held_for_publish),
            )
        # A family member reads the code sets keyed by its own scope value (code_sets.py).
        fresh = by_scope(fresh)
        with report.phase("verify_exclusions"):
            fresh = verify_exclusions(fresh, query)
        with report.phase("verify_identities"):
            fresh = verify_identities(fresh, query)
            # A family that is one table cut by time (a payment table a month), measured
            # so, confirmed by the analysis, and its metrics made once (time_partitions).
            fresh, timed = confirm_time_partitions(
                fresh,
                lambda cap: report.query(every_row(query_factory(source, measuring, cap))),
                max(0, left),
                run.id,
            )
            left -= sum(t.scanned_bytes for t in timed)
            fresh = one_metric_per_family(fresh)
        # One metric per definition on each table, namesakes told apart, on the rows as
        # counted: a count of them is one whichever key it names (namesakes.py).
        fresh = fresh.model_copy(
            update={"metrics": one_per_definition(fresh.metrics, fresh.tables)}
        )
        # What is left, for the row identities and the definition pairs read on the knowledge
        # as published (below), each measured once whatever the publish tries.
        left -= sum(s.scanned_bytes or 0 for s in scopes)
        identified: dict = {}
        # The project's stored answers the QuerySpec path ran: samples of the scan floor
        # beside the analysis's own reads (scan_floor.py).
        answers = (
            answered(
                (q.id, q.answer)
                for q in self.questions.list(run.project_id, ANSWERS_SAMPLED)
                if q.answer is not None
            )
            if self.questions is not None
            else []
        )
        # The scan floor's samples are carried from the newest version, candidate or not
        # (its reads were reads), less those of versions discarded for wrong measurements.
        versions = self.knowledge.list(run.project_id)
        defective = frozenset(
            v.version
            for v in versions
            if v.status == "discarded" and any(d.measurement_defect for d in v.decisions)
        )
        latest = max(versions, key=lambda v: v.version, default=None)
        newest = load_snapshot(self.artifacts, latest) if latest is not None else None
        # A table this run failed keeps what the active version knew of it: one timed-out
        # profile must not take a table's labels, keys and joins out of the knowledge.
        failed = {
            **{i: p.error or "profile failed" for i, p in profiles.items() if p.status == "failed"},
            **{
                i: r.error or "interpretation failed"
                for i, r in interpretations.items()
                if r.status == "failed"
            },
        }
        # Published over the version active when it is published, not the one active when
        # the run began: an edit applied while it verified (minutes of the source's
        # queries) makes a newer active version, which is read again and the analysis
        # merged over it, its edits replayed. What was verified is not asked again.
        for attempt in range(PUBLISH_TRIES):
            active = self.knowledge.active(run.project_id)
            # After every version: a candidate may wait above the active one.
            number = next_version(self.knowledge, run.project_id)
            previous = load_snapshot(self.artifacts, active) if active else None
            from application.knowledge.identifier_source import registered_source

            effective, held = registered_source(
                previous,
                fresh.model_copy(update={"version": number}),
                run.source_id,
                source.name,
                self.identifiers,
                frozenset(failed),
            )
            # What the analyses of the active lineage read of each of the source's
            # metrics: a different definition is proposed when this run reads it again.
            lineage = {
                number
                for number, version in active_lineage(
                    self.knowledge, run.project_id, versions, active
                ).items()
                if version.status == "published"
            }
            read_before = self.readings.of_source(run.project_id, run.source_id)
            located = locators(previous, run.source_id) | locators(effective, run.source_id)
            last_read = read_before.newest(lineage) if read_before.complete(lineage, run.id) else {}
            prior = {
                metric: last_read[locator]
                for metric, locator in located.items()
                if locator in last_read
            }
            merged = merge_source(
                previous,
                effective,
                run.source_id,
                held=held,
                observed_tables=frozenset(
                    table.id
                    for table in effective.tables
                    if profiles[f"{table.database}.{table.name}"].status == "profiled"
                    and interpretations[f"{table.database}.{table.name}"].status == "interpreted"
                ),
                prior_runs=published_run_ids(self.knowledge, run.project_id, versions, active)
                | read_before.runs(),
                readings=prior,
            )
            snapshot = merged.snapshot
            # A different definition read once waits to be read again: not folded away.
            waiting = {
                metric
                for metric, reading in {**prior, **merged.readings}.items()
                if reading.proposal_key
            }
            # The published per-member metrics of a family it confirmed, made once too;
            # one a person's edit or term names stays.
            snapshot = one_metric_per_family(
                snapshot,
                keep=named_metrics(snapshot)
                | waiting
                | {metric.id for metric in snapshot.metrics if metric.proposed or metric.declined},
            )
            # Published metrics of the tables analysed computing alike made one too, but for
            # those a person named (namesakes.fold_published).
            snapshot = fold_published(snapshot, (t.id for t in effective.tables), waiting)
            # Their metrics named apart from other services', the words several services'
            # share given to the registry's count or to none (service_namesakes.py).
            snapshot = told_apart(snapshot, (t.id for t in effective.tables))
            context = self.context_for_run(run) if self.context_for_run else None
            if context:
                required = {
                    target.table
                    for binding in context.context.bindings
                    if binding.accepted
                    for target in binding.targets
                }
                if required & set(failed):
                    raise ContextError("설명 자료를 적용할 테이블을 분석하지 못했습니다.")
                snapshot = apply_context(snapshot, context)
            elif previous and previous.source_context.get(run.source_id):
                raise ContextError("분석 시작 이후 설명 자료가 적용되었습니다. 다시 분석해 주세요.")
            # Who a row is where its identifier holds its no-value marker by group (a group
            # keyed by another identifier), read on the knowledge as merged: its concepts,
            # not one run's grouping of them, say which identifiers are of one thing
            # (row_identity.py). Before the replay: a person's word on it wins.
            with report.phase("row_identities"):
                snapshot, identities = measure_row_identities(
                    snapshot,
                    profiles,
                    lambda cap: report.query(every_row(query_factory(source, measuring, cap))),
                    left,
                    done=identified,
                )
            # People's corrections come after the analysis: they win where both speak.
            snapshot, skipped = replay(snapshot)
            # Each item's words in the other languages, as the version before held them:
            # those that still fit its words stay (settled where it is published).
            snapshot = carried(snapshot, previous)
            # What the analysis did not verify itself (a published metric it kept, an edit
            # that redefined one) is checked against the tables as they now are.
            with report.phase("verify_changes"):
                snapshot = verify_changed(
                    snapshot,
                    effective,
                    planned,
                    holds_time_on(catalog, profiles, effective.tables),
                )
            # What the engine turned away holds what the active version found for it.
            snapshot = carry_unverified(snapshot, previous)
            # A join published before that this analysis would leave unconfirmed stays
            # published until a person approves dropping it: said by reason.
            snapshot, held_joins = hold_published_joins(
                snapshot, previous, relationships, run.source_id
            )
            if held_joins:
                log.info(
                    "knowledge.joins_held %s",
                    json.dumps(
                        {
                            "run": run.id,
                            "by_reason": {r: len(ids) for r, ids in held_joins.items()},
                            "joins": held_joins,
                        },
                        sort_keys=True,
                    ),
                )
            # Every metric as its last check left it: what is published is held to it.
            verified = snapshot
            # How much of each default filter's scope the joins out of its table meet:
            # a join its rows never meet is no path for its questions (scope_coverage.py),
            # read on the knowledge as published (a default filter is a person's term).
            # Before the definition pairs, with a time of its own: it decides answers, a
            # pair only adds a note (publish_measures.py).
            with report.phase("scope_coverage"), measures.measuring("scope_coverage") as time_left:
                snapshot, covered = measure_scope_coverage(
                    snapshot,
                    [ref for _, ref in default_filters(snapshot)],
                    lambda cap: report.query(every_row(query_factory(source, measuring, cap))),
                    left - sum(r.scanned_bytes or 0 for r in identities),
                    done=measures.coverage,
                    time_left=time_left,
                    previous=previous,
                )
            left_to_read = (
                left
                - sum(r.scanned_bytes or 0 for r in identities)
                - sum(c.scanned_bytes or 0 for c in covered)
            )
            # Which of the relationships between two tables reach one row from every row:
            # there a question is not asked which it means (same_rows.py), read on the joins
            # as published, within a share of their own: a source has as many reads of them as
            # pairs of tables, and the definition pairs come after. Then those the documents'
            # definitions ask between, that what was read for them stays known.
            with report.phase("scope_coverage"), measures.measuring("same_rows") as time_left:
                defined = self._defined(run.project_id)
                snapshot, compared = measure_same_rows(
                    snapshot,
                    lambda cap: report.query(every_row(query_factory(source, measuring, cap))),
                    int(left_to_read * SAME_ROWS_SHARE),
                    source_id=run.source_id,
                    done=measures.same_rows,
                    time_left=time_left,
                    previous=previous,
                    asked=ways_asked(defined),
                    since=read_for(previous, defined) if previous is not None else [],
                )
            # Two metrics named as one figure counting one entity on two tables, by day:
            # one figure written twice or two definitions of it, for a person to decide
            # (definitions.py), nominated on the knowledge as published: people's labels
            # and synonyms name most namesakes, and the fresh analysis holds none of them.
            with (
                report.phase("definition_pairs"),
                measures.measuring("definition_pairs") as time_left,
            ):
                snapshot, pairs = measure_definition_pairs(
                    snapshot,
                    lambda cap: report.query(every_row(query_factory(source, measuring, cap))),
                    left_to_read - sum(c.scanned_bytes or 0 for c in compared),
                    source_id=run.source_id,
                    done=measures.pairs,
                    time_left=time_left,
                )
            if covered:
                log.info(
                    "publish.scope_coverage %s",
                    json.dumps([c.model_dump() for c in covered], ensure_ascii=False),
                )
            if compared:
                log.info(
                    "publish.same_rows %s",
                    json.dumps([c.model_dump() for c in compared], ensure_ascii=False),
                )
            # What follows reads nothing: it is not checkpointed, so it starts only with
            # FINAL_RESERVE_S of the invocation left; else this round stops here, every
            # measurement kept, and the next one comes back to it from its reads. The last
            # round measures nothing new and comes here first.
            if not measures.last and remaining_s() < FINAL_RESERVE_S:
                raise RoundPaused
            # The version's write builds its graphs beside everything read so far: started
            # near the function's memory, it thrashes past the invocation's end without a
            # word (2047 of 2048 MB, 7 minutes in its graph modules). What
            # the measurements left unreachable is freed first; still past
            # FINAL_MEMORY_SHARE, the round stops here and the next does it from its reads.
            process_memory.release()
            memory = {
                "resident_mb": process_memory.resident_mb(),
                "share": round(process_memory.share_used(), 2),
            }
            log.info("publish.memory %s", json.dumps({"run": run.id, **memory}))
            if not measures.last and memory["share"] >= FINAL_MEMORY_SHARE:
                raise RoundPaused
            final = time.monotonic()
            unverified = unverified_counts(snapshot, {t.id for t in effective.tables})
            # A label that names metrics of different semantics: distinct labels proposed.
            snapshot = propose_labels(snapshot, run.id)
            # The scan floor each table's own reads measure, proposed apart from the one a
            # question is refused by (scan_floor.py).
            snapshot = propose_floors(
                snapshot,
                [
                    *((m.kind, run.id, m) for m in movements),
                    *(("row_identity", run.id, r) for r in identities),
                    *(("scope", run.id, r) for r in scopes),
                    *(("pair", run.id, r) for r in pairs),
                    *answers,
                ],
                run.id,
                run.source_id,
                newest,
                version=number,
                dropped=defective,
                # The movements and scope values were measured on the analysis as it read
                # the tables, by physical name; the knowledge names them by registry id.
                renamed=renamed_tables(fresh, effective),
            )
            # A first version with a table not read has nothing to keep of it: it waits as
            # a candidate, said on the run, rather than answer as if the table were known.
            held = (
                f"analysis.first_version_incomplete: {len(failed)}개 테이블을 분석하지 못해 "
                "후보로 두었습니다."
                if active is None and failed
                else ""
            )
            if context and self.context_current and not self.context_current(run, context):
                held = "source_context.stale: 분석 중 설명 자료나 데이터 구조가 바뀌었습니다."
            steps = {"labels_floors_s": round(time.monotonic() - final, 1)}
            # No step after the checks redefines a metric: one that did is published
            # invalid, never valid on another definition's verdict (held_as_verified).
            snapshot, changed = held_as_verified(snapshot, verified)
            if changed:
                log.error("publish.changed_after_verification %s", json.dumps(changed))
            try:
                with report.phase("publish", "version"):
                    publishing = time.monotonic()
                    version = publish_version(
                        self.artifacts,
                        self.knowledge,
                        snapshot,
                        origin=run.id,
                        applied="automatic",
                        replaces=active.version if active else None,
                        # A first version with a table not read waits as a candidate.
                        candidate=(
                            (
                                (run.candidate or bool(event.get("review_only")))
                                and active is not None
                            )
                            or bool(held)
                        ),
                    )
                    steps["publish_version_s"] = round(time.monotonic() - publishing, 1)
                    if version.status == "candidate" and not held and not run.candidate:
                        held = (
                            "analysis.semantic_review: 기존 지식의 의미가 달라져 "
                            "검토할 후보 버전으로 두었습니다."
                        )
            except VersionConflict:
                if attempt + 1 == PUBLISH_TRIES:
                    raise
                log.warning(
                    "publish.rebased %s",
                    json.dumps({"run": run.id, "over": active.version if active else None}),
                )
                continue
            break
        staged = self._stage_readings(run, version, merged, located)
        if unverified:
            log.warning("verify.unverified %s", json.dumps(unverified, sort_keys=True))
        # The version is written: the run says so before anything else is done, so a
        # round that stops after it (or a worker that dies) loses no published version.
        recording = time.monotonic()
        self._record_published(
            self._run(event).model_copy(
                update={
                    "knowledge_version": version.version,
                    "knowledge_status": version.status,
                    "skipped_edits": skipped,
                    "unverified": unverified,
                    "failed_tables": failed,
                    # Read in part for the data's own cause (a malformed file, a type its
                    # column does not hold): published, and listed.
                    "partial_tables": {
                        i: p.error[:300] or "partial"
                        for i, p in profiles.items()
                        if p.status == "partial"
                    },
                    "held_candidate": held,
                    "semantics": movements,
                    "scopes": scopes,
                    "row_identities": identities,
                    "same_rows": compared,
                    "definition_pairs": pairs,
                    "semantics_budget_bytes": semantics_budget,
                    # Tables still sharing a label in what was published: shown apart by
                    # their names, theirs to relabel (labels.py).
                    "label_collisions": label_collisions(snapshot.tables),
                    # Labels the model gave that name nothing (a sentence, too long):
                    # written as the description or the derived name instead (assemble).
                    "label_notes": label_notes(interpretations),
                }
            )
        )
        steps["run_record_s"] = round(time.monotonic() - recording, 1)
        log.info(
            "publish.final %s",
            json.dumps({"run": run.id, "metrics": len(snapshot.metrics), **steps}),
        )
        # What is left after it, each step on its own (_after_publish), resumed by the
        # next round from here when this one has no time for it.
        measures.published = {
            "version": version.version,
            "candidate": version.status == "candidate",
            "changed": active is None or version.version != active.version,
            # This run's readings of the metrics, written after it (_after_publish).
            "readings": staged,
            "result": {
                "version": version.version,
                "metrics": version.metrics,
                "valid": version.valid_metrics,
                "unverified": unverified,
            },
            "done": [],
            "deferred": [],
        }
        measures.save()
        return snapshot

    # Each step after the version is written starts only with this much of the invocation
    # left; else the round stops before it and the next resumes it (or, in the last
    # round, it is deferred and said). Expansion stops itself sooner within
    # (expansion_intake.DECISION_RESERVE_S, RECEIPT_RESERVE_S), its rest resumed alike.
    AFTER_PUBLISH_RESERVE_S = 120.0

    def _stage_readings(
        self,
        run: AnalysisRun,
        version: KnowledgeVersion,
        merged: SourceMerge,
        located: dict[str, tuple[str, str, str]],
    ) -> str | None:
        """The run's readings kept for the step that writes them, as read against (or
        published as) `version`. The version is written: readings the store refuses here
        are said and lost, never the run's failure (the next run reads over the readings
        kept before this one)."""
        try:
            return self.readings.stage(
                self.artifacts,
                f"{run_prefix(run)}/metric-readings-v{version.version}.json",
                run.project_id,
                run.source_id,
                run.id,
                version.version,
                {
                    located[metric]: reading
                    for metric, reading in merged.readings.items()
                    if metric in located
                },
                retried=merged.retried,
            )
        except Exception as error:
            log.warning(
                "publish.readings_unstaged %s",
                json.dumps(
                    {"run": run.id, "error": f"{type(error).__name__}: {error_text(error)}"[:300]}
                ),
            )
            return None

    def _after_publish(
        self,
        run: AnalysisRun,
        measures: PublishMeasures,
        remaining_s: Callable[[], float],
        snapshot: KnowledgeSnapshot | None = None,
    ) -> dict[str, Any]:
        """The steps after the version is written (measures.published), each logged as it
        ends: none undoes it, and none left fails the run. `snapshot`: the version as
        published, read from its artifacts when not given (a resumed round)."""
        marker = measures.published
        assert marker is not None
        number = int(marker["version"])
        if snapshot is not None and snapshot.version != number:
            # A publish that changed nothing returns the version already stored: what
            # follows is of that one, never of the number this round would have written.
            snapshot = None

        def published() -> KnowledgeSnapshot:
            nonlocal snapshot
            if snapshot is None:
                stored = self.knowledge.get(run.project_id, number)
                assert stored is not None, f"published version v{number} is gone"
                snapshot = load_snapshot(self.artifacts, stored)
            return snapshot

        def supersede() -> int:
            if marker["candidate"]:
                self._supersede(run, number)
            return 0

        def translate() -> int:
            if (
                not marker["candidate"]
                and marker["changed"]
                and self.translations is not None
                and len(self.languages(run.project_id)) > 1
            ):
                # The words of what it added or changed, in the project's other languages:
                # after it, apart from it (a model call's failure leaves the knowledge as
                # published).
                self.translations(run.project_id)
            return 0

        def current() -> bool:
            # A late round must not recreate the reviews of a version already replaced.
            # Held versions have no effect on the active project's decisions.
            stored = self.knowledge.get(run.project_id, number)
            active = self.knowledge.active(run.project_id)
            return (
                stored is not None
                and stored.status == "published"
                and active is not None
                and active.version == number
            )

        def read() -> int:
            # None staged: the run read nothing anew, or a round of a release that kept
            # no readings wrote this marker.
            if not marker.get("readings"):
                return 0
            left = self.readings.record(self.artifacts, marker["readings"], remaining_s)
            if not left and not marker["candidate"] and current():
                # The review lifecycle reads the readings now written: a case they show
                # replaced closes even where the knowledge, and so its version, is the same.
                after_activation(self.knowledge, published(), published())
            return left

        def expand() -> int:
            if self.expansion is None or marker["candidate"] or not current():
                return 0
            _, left = self.expansion.register_analysis(
                published(), run.id, run.source_id, remaining_s=remaining_s
            )
            return left

        def documents() -> int:
            if (
                self.document_field_backfill is not None
                and not marker["candidate"]
                and current()
                and needs_document_fields(published())
            ):
                self.document_field_backfill(run.project_id)
            if (
                self.documents_before_tables is not None
                and not marker["candidate"]
                and marker["changed"]
                and current()
            ):
                # The definitions of documents analysed before any table's knowledge was,
                # kept unread, read on this version: in a job of its own, a model call
                # each (a publish that changed nothing has no new knowledge to read on).
                self.documents_before_tables(run.project_id)
            return 0

        for name, step in (
            ("supersede", supersede),
            ("readings", read),
            ("translations", translate),
            ("expansion", expand),
            ("documents", documents),
        ):
            if name in marker["done"] or name in marker["deferred"]:
                continue
            if remaining_s() < self.AFTER_PUBLISH_RESERVE_S and not measures.last:
                raise RoundPaused
            started = time.monotonic()
            try:
                left = step() if remaining_s() >= self.AFTER_PUBLISH_RESERVE_S else -1
            except Exception as error:
                # A step's failure (a store briefly unavailable) undoes nothing published:
                # tried again by the next round, deferred and said in the last; never the
                # run's failure.
                log.warning(
                    "publish.step_failed %s",
                    json.dumps(
                        {
                            "run": run.id,
                            "step": name,
                            "error": f"{type(error).__name__}: {error_text(error)}"[:300],
                        }
                    ),
                )
                left = -1
            said = {"run": run.id, "step": name, "s": round(time.monotonic() - started, 1)}
            if left and not measures.last:
                log.info("publish.step %s", json.dumps({**said, "left": left}))
                raise RoundPaused
            if left:
                # The last round: the run ends, this step's rest deferred and said.
                marker["deferred"].append(name)
                log.warning("publish.deferred %s", json.dumps({**said, "left": left}))
            else:
                marker["done"].append(name)
                log.info("publish.step %s", json.dumps(said))
            measures.save()
        return dict(marker["result"])

    def _supersede(self, run: AnalysisRun, number: int) -> None:
        """The run's earlier candidates, made from an active version since replaced."""
        for earlier in self.knowledge.list(run.project_id):
            stale = earlier.status == "candidate" and earlier.version != number
            if stale and earlier.origin == run.id:
                discard_version(
                    self.knowledge,
                    run.project_id,
                    earlier.version,
                    by="analysis",
                    reason=f"같은 분석을 v{number}(으)로 다시 게시했습니다.",
                )

    def finalize(self, event: dict[str, Any]) -> dict[str, Any]:
        run = self._run(event)
        tables = [TableResult.model_validate(r) for r in event["results"]]
        done = run.model_copy(
            update={
                "status": "succeeded",
                "stage": "done",
                "tables": tables,
                "relationships": (event.get("link") or {}).get("relationships", {}),
                "interpreted": sum(
                    r["status"] == "interpreted" for r in event.get("interpretations", [])
                ),
                "metrics": sum(r["metrics"] for r in event.get("interpretations", [])),
                "knowledge_version": (event.get("publish") or {}).get("version"),
                "finished_at": datetime.now(UTC),
            }
        )
        self.runs.put(done)
        return {"status": done.status}

    def _record_published(self, run: AnalysisRun) -> None:
        """The run's record of the version it published. What it measured is said beside
        it, never in its way: a record that cannot be written whole (its store refused
        it) is written with its counts, status and version alone, and one that cannot be
        written at all leaves the version published (finalize says it, and `fail` reads
        the version made by this run)."""
        try:
            self.runs.put(run)
            return
        except Exception:
            log.exception("publish.run_record_failed run=%s", run.id)
        try:
            self.runs.put(without_per_source(run))
        except Exception:
            log.exception("publish.run_record_summary_failed run=%s", run.id)

    def _published_version(self, run: AnalysisRun) -> int | None:
        if run.knowledge_version is not None:
            return run.knowledge_version
        made = [v.version for v in self.knowledge.list(run.project_id) if v.origin == run.id]
        return max(made) if made else None

    def fail(self, event: dict[str, Any]) -> dict[str, Any]:
        error = event.get("error") or {}
        message = _failure_message(error)
        try:
            run = self._run(event)
        except UnreadableRun as unreadable:
            # Its record cannot be read, so no stage ran it: written failed from its
            # item's summary, with what failed (the stage's error, else why it cannot be
            # read), never left "running" until its deadline without a cause.
            message = message if error else str(unreadable)
            log.warning("analysis.unreadable run=%s %s", unreadable.run_id, message)
            written = self.runs.fail_unreadable(unreadable.project_id, unreadable.run_id, message)
            return {"status": "failed" if written else "unchanged", "error": message}
        version = self._published_version(run)
        if version is not None:
            # Its knowledge was published: the analysis did what it is for. What failed
            # after (a step's record, a later step) is said, the run not made failed.
            log.warning("analysis.failed_after_publish run=%s %s", run.id, message)
            self.runs.put(
                run.model_copy(
                    update={
                        "status": "succeeded",
                        "stage": "done",
                        "knowledge_version": version,
                        "error": message,
                        "finished_at": datetime.now(UTC),
                    }
                )
            )
            return {"status": "succeeded"}
        self.runs.put(
            run.model_copy(
                update={"status": "failed", "error": message, "finished_at": datetime.now(UTC)}
            )
        )
        return {"status": "failed"}


def run_ids(run: AnalysisRun) -> dict[str, str]:
    """What names a run in a stage's event (its state machine's input too)."""
    return {"project_id": run.project_id, "run_id": run.id}


def _failure_message(error: dict[str, Any]) -> str:
    """Step Functions passes {Error, Cause}; Cause is often a JSON error from Lambda."""
    cause = error.get("Cause", "")
    with contextlib.suppress(TypeError, ValueError, AttributeError):
        cause = json.loads(cause).get("errorMessage", cause)
    return f"{error.get('Error', 'Error')}: {cause}".strip(": ")[:1000]


class Starter(Protocol):
    def start(self, run: AnalysisRun) -> None: ...


class Deferred:
    """The run record is created here; a state machine starts the execution itself (an
    import's, after the run is stored; a source context's, after its pin is too)."""

    def start(self, run: AnalysisRun) -> None:
        pass


def _table_id(event: dict[str, Any]) -> str:
    return f"{event['database']}.{event['table']}"


def _caught(event: dict[str, Any]) -> str:
    """What the state machine caught ({"Error", "Cause"}), said in one line."""
    caught = event.get("error") or {}
    return f"{caught.get('Error', '')}: {str(caught.get('Cause', ''))[:400]}".strip(": ")


class InlineStarter:
    """Runs every stage in order, synchronously. Local development and tests."""

    def __init__(self, pipeline: Pipeline) -> None:
        self._pipeline = pipeline

    def start(self, run: AnalysisRun) -> None:
        ids = run_ids(run)
        try:
            items = self._pipeline.prepare(ids)["tables"]
            # Each table's stage caught alone, as the state machine's Map catches it.
            results = [
                self._each(self._pipeline.profile, self._pipeline.profile_failed, i) for i in items
            ]
            linked = self._pipeline.link(ids)
            # The state machine's loop: a round that stopped is resumed.
            while linked["continue"]:
                linked = self._pipeline.link({**ids, "round": linked["round"]})
            interpretations = [
                self._each(self._pipeline.interpret, self._pipeline.interpret_failed, i)
                for i in items
            ]
            published = self._pipeline.publish(ids)
            # The state machine's loop: a round that stopped is resumed.
            while published["continue"]:
                published = self._pipeline.publish({**ids, "round": published["round"]})
            self._pipeline.finalize(
                {
                    **ids,
                    "results": results,
                    "link": linked,
                    "interpretations": interpretations,
                    "publish": published,
                }
            )
        except Exception as error:
            log.exception("start failed")
            self._pipeline.fail(
                {**ids, "error": {"Error": type(error).__name__, "Cause": str(error)}}
            )

    @staticmethod
    def _each(
        stage: Callable[[dict[str, Any]], dict[str, Any]],
        failed: Callable[[dict[str, Any]], dict[str, Any]],
        item: dict[str, Any],
    ) -> dict[str, Any]:
        try:
            return stage(item)
        except Exception as error:
            log.exception("table stage failed")
            return failed({**item, "error": {"Error": type(error).__name__, "Cause": str(error)}})


class AlreadyRunning(Exception):
    pass


def start_run(
    runs: AnalysisRepository,
    starter: Starter,
    source: Source,
    default_budget_bytes: int,
    *,
    candidate: bool = False,
    run_id: str | None = None,
    pin_context: Callable[[AnalysisRun], Revision | None] | None = None,
) -> AnalysisRun:
    """The run may scan what the source is set to (its analysis budget), or
    `default_budget_bytes` when it is set to nothing.
    `candidate`: the run publishes its knowledge without making it active."""
    if source.capture is None:
        raise ValueError(f"source {source.id} has no captured catalog yet")
    if run_id is not None:
        existing = runs.get(source.project_id, run_id)
        if existing:
            if (existing.source_id, existing.catalog_key) != (
                source.id,
                source.capture.catalog_key,
            ):
                raise ValueError("분석 ID가 다른 연결이나 캡처에 사용됐습니다.")
            return existing
    if any(r.status == "running" for r in runs.list(source.project_id, source.id)):
        raise AlreadyRunning(source.id)
    run = AnalysisRun(
        id=run_id or f"analysis-{datetime.now(UTC):%Y%m%d%H%M%S}-{uuid.uuid4().hex[:6]}",
        project_id=source.project_id,
        source_id=source.id,
        catalog_key=source.capture.catalog_key,
        status="running",
        stage="queued",
        budget_bytes=source.analysis_budget_or(default_budget_bytes),
        table_count=source.capture.table_count,
        started_at=datetime.now(UTC),
        candidate=candidate,
    )
    if pin_context:
        context = pin_context(run)
        run.context_revision = context.id if context else ""
    # Held before the run is written: a start at the same moment, past the check above
    # too, is refused here rather than making a second run.
    try:
        runs.hold_source(run)
    except SourceBusy as busy:
        raise AlreadyRunning(source.id) from busy
    runs.put(run)
    try:
        starter.start(run)
    except Exception:
        log.exception("start_run failed")
        runs.put(
            run.model_copy(
                update={
                    "status": "failed",
                    "error": START_FAILED,
                    "finished_at": datetime.now(UTC),
                }
            )
        )
        raise
    return runs.get(run.project_id, run.id) or run
