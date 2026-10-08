"""The initial-analysis pipeline, one function per stage.

Step Functions calls these through the worker Lambda (`workers.handler`); local runs
and tests call them in order through `InlineStarter`. Either way the stages and the
records they write are the same.
"""

import contextlib
import json
import logging
import math
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import cache
from typing import Any, Protocol

import boto3
from botocore.config import Config

from knoria_api import lambdas
from knoria_api.analysis_store import (
    AnalysisRepository,
    AnalysisRun,
    SourceBusy,
    TableResult,
    interpretation_key,
    profile_key,
    relationships_key,
    save_profile,
)
from knoria_api.artifacts import ArtifactStore
from knoria_api.deadlines import START_FAILED
from knoria_api.knowledge_store import (
    InMemoryKnowledgeRepository,
    KnowledgeRepository,
    VersionConflict,
    discard_version,
    load_snapshot,
    next_version,
    publish_version,
)
from knoria_api.publish_reads import Factory, PublishPaused, PublishReads
from knoria_api.question_store import QuestionRepository
from knoria_api.settings import MOVEMENT_SHARE, PUBLISH_SHARE, SEMANTICS_BUDGET_SHARE, get_settings
from knoria_api.source_access import session_for, target_for
from knoria_api.source_store import Source, SourceRepository, load_catalog
from knoria_core.analysis.athena import (
    QueryFailed,
    QueryResult,
    ScanStopped,
    every_row,
    retrying,
    run_query,
)
from knoria_core.analysis.interpret import (
    InterpretationResult,
    bedrock_invoke,
    holds_time,
    interpret,
)
from knoria_core.analysis.lag import measure_lags
from knoria_core.analysis.link import discover
from knoria_core.analysis.link_axes import Axis
from knoria_core.analysis.link_columns import Markers
from knoria_core.analysis.link_relationships import Relationship
from knoria_core.analysis.profile import ScanMeter, TableProfile, partition_filter, profile_table
from knoria_core.bedrock import model_client
from knoria_core.knowledge.assemble import assemble, label_notes
from knoria_core.knowledge.code_sets import by_scope
from knoria_core.knowledge.definitions import measure_definition_pairs
from knoria_core.knowledge.discriminator import measure_scope_values
from knoria_core.knowledge.edit import replay
from knoria_core.knowledge.labels import label_collisions
from knoria_core.knowledge.merge import replace_source
from knoria_core.knowledge.row_identity import measure_row_identities
from knoria_core.knowledge.scan_floor import answered, propose_floors
from knoria_core.knowledge.semantics import measure_semantics, propose_labels
from knoria_core.knowledge.verify import (
    carry_unverified,
    plans_once,
    unverified_counts,
    verify_changed,
    verify_exclusions,
    verify_identities,
    verify_keys,
    verify_metrics,
)
from knoria_core.sources.catalog import Catalog, Table
from knoria_core.stopping import Cancelled, Stopped

# Who runs each AWS call made here (packages/apps/api/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "StepFunctionsStarter": ("api",),
}


log = logging.getLogger(__name__)

ProfileFn = Callable[[Source, Table, ScanMeter], TableProfile]
InterpretFn = Callable[
    [Table, TableProfile, list[Relationship], dict[str, Table]], InterpretationResult
]


@dataclass(frozen=True)
class Stop:
    """The question a query runs for, and whether its asker stopped it (`requested`, a read
    of the question's record): a query running when it is stopped is stopped in Athena.
    Run in the worker, the worker reads the question's record itself, by its id."""

    project_id: str
    question_id: str
    requested: Stopped


class QueryFactory(Protocol):
    """Runs SQL where the source lives; returns the result and bills the scan to the run.
    `max_scanned_bytes`: a query is stopped past it (within a factory's own limit).
    `stop`: the question it runs for; stopped by its asker, Cancelled is raised."""

    def __call__(
        self,
        source: Source,
        consume: Callable[[int], None],
        max_scanned_bytes: int | None = None,
        /,
        *,
        stop: Stop | None = None,
    ) -> Callable[[str], QueryResult]: ...


def _within(limit: int | None, asked: int | None) -> int | None:
    return min(c for c in (limit, asked) if c is not None) if limit or asked else None


def profile_source_table(source: Source, table: Table, meter: ScanMeter) -> TableProfile:
    return profile_table(session_for(source), target_for(source, get_settings()), table, meter)


def interpret_with_bedrock(
    table: Table,
    profile: TableProfile,
    relationships: list[Relationship],
    neighbours: dict[str, Table],
) -> InterpretationResult:
    model_id = get_settings().llm_model_id
    return interpret(
        table,
        profile,
        relationships,
        neighbours,
        bedrock_invoke(_bedrock(), model_id),
        model_id,
    )


@cache
def _bedrock() -> Any:
    # Every table is interpreted at once; a throttled call waits and tries again.
    return model_client(Config(retries={"mode": "adaptive", "max_attempts": 10}, read_timeout=300))


def source_query(
    source: Source,
    consume: Callable[[int], None],
    max_scanned_bytes: int | None = None,
    *,
    policy: str | None = None,
    stop: Stop | None = None,
) -> Callable[[str], QueryResult]:
    """`policy`: the session policy a scoped person's queries are held to by the engine
    (knoria_core.sources.scope_policy). `stop`: the question it runs for (QueryFactory)."""
    session = session_for(source, policy)
    target = target_for(source, get_settings())

    def query(sql: str) -> QueryResult:
        try:
            result = run_query(
                session,
                target,
                sql,
                max_rows=50_000,
                max_scanned_bytes=max_scanned_bytes,
                stopped=stop.requested if stop is not None else None,
            )
        except (QueryFailed, Cancelled) as error:
            # Billed though it answered nothing: stopped at its cap, its time or by its
            # asker, or failed.
            consume(error.scanned_bytes)
            raise
        consume(result.scanned_bytes)
        return result

    return query


def capped_query(max_scanned_bytes: int) -> QueryFactory:
    """source_query that stops a query scanning past `max_scanned_bytes`: for the SQL
    written at question time (an answer, SQL the model wrote, a measurement)."""

    def factory(
        source: Source,
        consume: Callable[[int], None],
        asked: int | None = None,
        /,
        *,
        stop: Stop | None = None,
    ) -> Callable[[str], QueryResult]:
        return source_query(source, consume, _within(max_scanned_bytes, asked), stop=stop)

    return factory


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
    ) -> Callable[[str], QueryResult]: ...


def scoped_query(max_scanned_bytes: int) -> ScopedQuery:
    """capped_query's, held to `policy`."""

    def factory(
        source: Source, policy: str, asked: int | None = None, /, *, stop: Stop | None = None
    ) -> Callable[[str], QueryResult]:
        return source_query(
            source, lambda _: None, _within(max_scanned_bytes, asked), policy=policy, stop=stop
        )

    return factory


def worker_scoped_query(function_name: str, max_scanned_bytes: int | None = None) -> ScopedQuery:
    """scoped_query, run in the worker (the API's own role cannot reach customer accounts)."""
    run = worker_query(function_name, max_scanned_bytes)

    def factory(
        source: Source, policy: str, asked: int | None = None, /, *, stop: Stop | None = None
    ) -> Callable[[str], QueryResult]:
        return run(source, lambda _: None, asked, policy, stop=stop)

    return factory


def worker_query(function_name: str, max_scanned_bytes: int | None = None) -> QueryFactory:
    """source_query, run in the worker: the API's own role cannot reach customer accounts.
    A query for a question (`stop`) names it: the worker reads whether it was stopped."""

    def factory(
        source: Source,
        consume: Callable[[int], None],
        asked: int | None = None,
        policy: str | None = None,
        /,
        *,
        stop: Stop | None = None,
    ) -> Callable[[str], QueryResult]:
        def query(sql: str) -> QueryResult:
            body = lambdas.call(
                function_name,
                {
                    "action": "source_query",
                    "project_id": source.project_id,
                    "source_id": source.id,
                    "sql": sql,
                    "max_scanned_bytes": _within(max_scanned_bytes, asked),
                    **({"policy": policy} if policy else {}),
                    **({"question_id": stop.question_id} if stop is not None else {}),
                },
                read_timeout=300,
            )
            if body.get("cancelled"):  # its question stopped: billed though it answered nothing
                consume(body.get("scanned_bytes", 0))
                raise Cancelled(body.get("scanned_bytes", 0))
            if "failed" in body:
                if "stopped_bytes" in body:  # stopped at its cap: billed though it answered nothing
                    consume(body["stopped_bytes"])
                    raise ScanStopped(body["failed"], body["stopped_bytes"])
                # Failed or stopped at its time: what it scanned is billed too.
                billed = body.get("scanned_bytes", 0)
                consume(billed)
                # A worker of an earlier release says no kind: read from its words.
                raise QueryFailed(
                    body["failed"], transient=body.get("transient"), scanned_bytes=billed
                )
            result = QueryResult(
                body["columns"],
                body["rows"],
                body["scanned_bytes"],
                truncated=body.get("truncated", False),
                # Absent from a worker before types were said: none.
                types=tuple(body.get("types", ())),
            )
            consume(result.scanned_bytes)
            return result

        return query

    return factory


# How many times a publish is merged over a newer active version before the run fails.
PUBLISH_TRIES = 3


# The newest stored answers of a project read for the scan floor's samples at publish.
ANSWERS_SAMPLED = 500


class ProfilesRefused(Exception):
    """Tables whose profile failed for a cause outside their data (a grant missing, the
    engine's load): the run fails, coded, the tables listed, and nothing is published, so
    no knowledge is built on what was not read (2026-10-06: 11 of 17 profiles refused a
    grant, and the version was published active)."""

    code = "analysis.profiles_refused"

    def __init__(self, refused: dict[str, str]) -> None:
        self.refused = refused
        listed = ", ".join(f"{t} ({c})" for t, c in sorted(refused.items()))
        super().__init__(f"[{self.code}] {len(refused)}개 테이블을 읽지 못했습니다: {listed}")


def holds_time_on(
    catalog: Catalog, profiles: dict[str, TableProfile]
) -> Callable[[str, str], bool]:
    """Whether a table's column holds time, on this run's profile (interpret.holds_time)."""
    types = {
        (f"{t.database}.{t.name}", c.name): c.type
        for t in catalog.tables
        for c in [*t.columns, *t.partition_keys]
    }

    def holds(table: str, column: str) -> bool:
        profile = profiles.get(table)
        observed = next((c for c in profile.columns if c.name == column), None) if profile else None
        return holds_time(types.get((table, column), ""), observed)

    return holds


def refuse_outside_failures(profiles: dict[str, TableProfile]) -> None:
    refused = {i: p.cause for i, p in profiles.items() if p.cause}
    if refused:
        raise ProfilesRefused(refused)


@dataclass
class Pipeline:
    runs: AnalysisRepository
    sources: SourceRepository
    artifacts: ArtifactStore
    profile_fn: ProfileFn = profile_source_table
    query_factory: QueryFactory = source_query
    knowledge: KnowledgeRepository = field(default_factory=InMemoryKnowledgeRepository)
    interpret_fn: InterpretFn = interpret_with_bedrock
    # What share of a run's budget its time-semantics measurement may scan.
    semantics_budget_share: float = SEMANTICS_BUDGET_SHARE
    # The project's questions, whose answers' scans are samples of the scan floor.
    questions: QuestionRepository | None = None

    def _run(self, event: dict[str, Any]) -> AnalysisRun:
        run = self.runs.get(event["project_id"], event["run_id"])
        if run is None:
            raise LookupError(f"analysis run {event['run_id']} not found")
        return run

    def prepare(self, event: dict[str, Any]) -> dict[str, Any]:
        run = self._run(event)
        catalog = load_catalog(self.artifacts, run.catalog_key)
        self.runs.put(run.model_copy(update={"stage": "profile"}))
        return {
            "tables": [
                {**_ids(run), "database": t.database, "table": t.name} for t in catalog.tables
            ]
        }

    def profile(self, event: dict[str, Any]) -> dict[str, Any]:
        run = self._run(event)
        source = self.sources.get(run.project_id, run.source_id)
        catalog = load_catalog(self.artifacts, run.catalog_key)
        table = next(
            t for t in catalog.tables if (t.database, t.name) == (event["database"], event["table"])
        )
        meter = ScanMeter(
            consume=lambda n: self.runs.add_scanned(run.project_id, run.id, n, "profile")
        )
        profile = self.profile_fn(source, table, meter)
        save_profile(self.artifacts, run, profile)
        self.runs.add_progress(
            run.project_id, run.id, "profiled", table.database + "." + table.name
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
        return TableResult(
            database=profile.database,
            table=profile.table,
            status="failed",
            scanned_bytes=0,
            error=error,
        ).model_dump()

    def link(self, event: dict[str, Any]) -> dict[str, Any]:
        """Discover and measure relationships across every profiled table of the run."""
        run = self._run(event)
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
        refuse_outside_failures({f"{p.database}.{p.table}": p for p in profiles})
        tables = {(t.database, t.name): t for t in catalog.tables}
        filters = {
            f"{p.database}.{p.table}": partition_filter(tables[(p.database, p.table)], p.partition)
            for p in profiles
        }
        consume = lambda n: self.runs.add_scanned(run.project_id, run.id, n, "link")  # noqa: E731
        result = discover(
            profiles,
            filters,
            # Every link query reads all its rows (a sketch, a lookup): a cut one fails.
            every_row(self.query_factory(source, consume)),
            markers=self._markers(run.project_id, run.source_id),
        )
        self.artifacts.put_json(
            relationships_key(run),
            json.dumps(
                {
                    "relationships": [r.model_dump() for r in result.relationships],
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
        for rel in result.relationships:
            counts[rel.status] = counts.get(rel.status, 0) + 1
        return {"relationships": counts}

    def _markers(self, project_id: str, source_id: str) -> Markers:
        """Each column's "no value" markers the knowledge in force knows for the source:
        the one a person confirmed and the one an analysis proposed."""
        active = self.knowledge.active(project_id)
        if active is None:
            return {}
        snapshot = load_snapshot(self.artifacts, active)
        markers: Markers = {}
        for table in snapshot.tables:
            if table.source_id != source_id:
                continue
            for column in table.columns:
                known = frozenset(
                    v
                    for v in (column.no_value_marker, column.proposed_no_value_marker)
                    if v is not None
                )
                if known:
                    markers.setdefault(table.id, {})[column.name] = known
        return markers

    def interpret(self, event: dict[str, Any]) -> dict[str, Any]:
        """Explain one table with the model, grounded in its profile and measured joins."""
        run = self._run(event)
        if run.stage != "interpret":
            self.runs.put(run.model_copy(update={"stage": "interpret"}))
        catalog = load_catalog(self.artifacts, run.catalog_key)
        tables = {f"{t.database}.{t.name}": t for t in catalog.tables}
        table_id = f"{event['database']}.{event['table']}"
        table = tables[table_id]
        profile = TableProfile.model_validate_json(
            self.artifacts.get_json(profile_key(run, table.database, table.name))
        )
        relationships = [
            Relationship.model_validate(r)
            for r in json.loads(self.artifacts.get_json(relationships_key(run)))["relationships"]
        ]
        # The tables it joins, parents first: they say what its keys point at.
        related = [
            r.parent_table
            for r in relationships
            if r.status == "join" and r.child_table == table_id
        ]
        related += [
            r.child_table
            for r in relationships
            if r.status == "join" and r.parent_table == table_id
        ]
        neighbours = {name: tables[name] for name in dict.fromkeys(related) if name in tables}
        result = self.interpret_fn(
            table, profile, relationships, dict(list(neighbours.items())[:3])
        )
        self.artifacts.put_json(
            interpretation_key(run, table.database, table.name), result.model_dump_json()
        )
        self.runs.add_progress(run.project_id, run.id, "interpreted", table_id)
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
        made before kept (publish_reads.py).
        """
        run = self._run(event)
        self.runs.put(run.model_copy(update={"stage": "publish"}))
        round_ = int(event.get("round", 0))
        reads = PublishReads(self.artifacts, run, resumed=round_ > 0, remaining_s=remaining_s)
        try:
            published = self._publish(event, run, reads.factory(self.query_factory))
        except PublishPaused:
            reads.save()
            log.info(
                "publish.paused %s",
                json.dumps(
                    {"run": run.id, "round": round_, "kept": reads.kept, "made": reads.made}
                ),
            )
            return {"continue": True, "round": round_ + 1}
        return {**published, "continue": False, "round": round_}

    def _publish(
        self, event: dict[str, Any], run: AnalysisRun, query_factory: Factory
    ) -> dict[str, Any]:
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
        interpretations = {
            i: InterpretationResult.model_validate_json(
                self.artifacts.get_json(interpretation_key(run, *i.split(".", 1)))
            )
            for i in ids
        }
        fresh = assemble(
            project_id=run.project_id,
            # Numbered again when it is published over the active version (below).
            version=next_version(self.knowledge, run.project_id),
            source_id=run.source_id,
            run_id=run.id,
            catalog=catalog,
            profiles=profiles,
            relationships=[Relationship.model_validate(r) for r in linked["relationships"]],
            interpretations=interpretations,
            dictionary_rows=linked.get("dictionary_rows", {}),
            shared_axes=[Axis.model_validate(a) for a in linked.get("shared_axes", [])],
        )
        consume = lambda n: self.runs.add_scanned(run.project_id, run.id, n, "publish")  # noqa: E731
        # A query the engine turned away for its load is asked again: a failure that
        # stood would stand as a verdict (a metric invalid, a key not unique) until the
        # next analysis.
        query = retrying(every_row(query_factory(source, consume)))
        # How far each date is from its partition: one pruned query per partitioned table.
        fresh = measure_lags(fresh, profiles, query)
        # A plan is asked of the source once for this publish, whoever asks for it.
        planned = plans_once(query)
        fresh = verify_keys(verify_metrics(fresh, planned), query)
        # What each metric's number is in time (events, a day's state, a total to date),
        # from how its columns move across the newest days: one query per snapshot table,
        # all of them within a cap of their own, a share of the run's budget.
        measuring = lambda n: self.runs.add_scanned(run.project_id, run.id, n, "semantics")  # noqa: E731
        semantics_budget = int(run.budget_bytes * self.semantics_budget_share)
        # The time semantics may spend MOVEMENT_SHARE of it at most: the rest is reserved for
        # the stages after it. On 2026-10-04 one movement query stopped at its cap spent the
        # whole share, and the family pick and the person key were not measured.
        movements_budget = int(semantics_budget * MOVEMENT_SHARE)
        fresh, movements = measure_semantics(
            fresh,
            lambda cap: every_row(query_factory(source, measuring, cap)),
            movements_budget,
        )
        # The reserve and what the movements left of theirs: the scope values (DAYS partitions
        # a read) leave PUBLISH_SHARE of the reserve to the stages read at publish, on the
        # knowledge as published, so neither starves the other (2026-10-04: the scope values
        # took it all, and no row identity was read): the row identities (one partition a
        # table), then the definition pairs (two tables over their newest days).
        left = semantics_budget - sum(
            (m.scanned_bytes or 0) + (m.probe_bytes or 0) for m in movements
        )
        held_for_publish = int((semantics_budget - movements_budget) * PUBLISH_SHARE)
        # Which code value each table of a family (one per game) holds the rows of: a term
        # naming the code then picks the table (knowledge/discriminator.py).
        fresh, scopes = measure_scope_values(
            fresh,
            lambda cap: every_row(query_factory(source, measuring, cap)),
            max(0, left - held_for_publish),
        )
        # A family member reads the code sets keyed by its own scope value (code_sets.py).
        fresh = by_scope(fresh)
        fresh = verify_identities(verify_exclusions(fresh, query), query)
        # What is left, for the row identities and the definition pairs read on the knowledge
        # as published (below), each measured once whatever the publish tries.
        left -= sum(s.scanned_bytes or 0 for s in scopes)
        identified: dict = {}
        paired: dict = {}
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
            snapshot = replace_source(
                previous,
                fresh.model_copy(update={"version": number}),
                run.source_id,
                held=frozenset(failed),
            )
            # Who a row is where its identifier holds its no-value marker by group (a group
            # keyed by another identifier), read on the knowledge as merged: its concepts,
            # not one run's grouping of them, say which identifiers are of one thing
            # (row_identity.py). Before the replay: a person's word on it wins.
            snapshot, identities = measure_row_identities(
                snapshot,
                profiles,
                lambda cap: every_row(query_factory(source, measuring, cap)),
                left,
                done=identified,
            )
            # People's corrections come after the analysis: they win where both speak.
            snapshot, skipped = replay(snapshot)
            # What the analysis did not verify itself (a published metric it kept, an edit
            # that redefined one) is checked against the tables as they now are.
            snapshot = verify_changed(snapshot, fresh, planned, holds_time_on(catalog, profiles))
            # What the engine turned away holds what the active version found for it.
            snapshot = carry_unverified(snapshot, previous)
            # Two metrics named as one figure counting one entity on two tables, by day:
            # one figure written twice or two definitions of it, for a person to decide
            # (definitions.py), nominated on the knowledge as published: people's labels
            # and synonyms name most namesakes, and the fresh analysis holds none of them.
            snapshot, pairs = measure_definition_pairs(
                snapshot,
                lambda cap: every_row(query_factory(source, measuring, cap)),
                left - sum(r.scanned_bytes or 0 for r in identities),
                source_id=run.source_id,
                done=paired,
            )
            unverified = unverified_counts(snapshot, {t.id for t in fresh.tables})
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
            )
            # A first version with a table not read has nothing to keep of it: it waits as
            # a candidate, said on the run, rather than answer as if the table were known.
            held = (
                f"analysis.first_version_incomplete: {len(failed)}개 테이블을 분석하지 못해 "
                "후보로 두었습니다."
                if active is None and failed
                else ""
            )
            try:
                version = publish_version(
                    self.artifacts,
                    self.knowledge,
                    snapshot,
                    origin=run.id,
                    applied="automatic",
                    replaces=active.version if active else None,
                    # The first knowledge of a project has nothing to be a candidate beside,
                    # unless it is held for a table not read.
                    candidate=(run.candidate and active is not None) or bool(held),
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
        if unverified:
            log.warning("verify.unverified %s", json.dumps(unverified, sort_keys=True))
        if version.status == "candidate":
            self._supersede(run, version.version)
        # A republish moves the run's version too, so its record names what is active;
        # one that changed nothing keeps the active version.
        self.runs.put(
            self._run(event).model_copy(
                update={
                    "knowledge_version": version.version,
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
        return {
            "version": version.version,
            "metrics": version.metrics,
            "valid": version.valid_metrics,
            "unverified": unverified,
        }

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

    def fail(self, event: dict[str, Any]) -> dict[str, Any]:
        run = self._run(event)
        error = event.get("error") or {}
        message = _failure_message(error)
        self.runs.put(
            run.model_copy(
                update={"status": "failed", "error": message, "finished_at": datetime.now(UTC)}
            )
        )
        return {"status": "failed"}


def _ids(run: AnalysisRun) -> dict[str, str]:
    return {"project_id": run.project_id, "run_id": run.id}


def _failure_message(error: dict[str, Any]) -> str:
    """Step Functions passes {Error, Cause}; Cause is often a JSON error from Lambda."""
    cause = error.get("Cause", "")
    with contextlib.suppress(TypeError, ValueError, AttributeError):
        cause = json.loads(cause).get("errorMessage", cause)
    return f"{error.get('Error', 'Error')}: {cause}".strip(": ")[:1000]


class Starter(Protocol):
    def start(self, run: AnalysisRun) -> None: ...


class StepFunctionsStarter:
    def __init__(self, state_machine_arn: str) -> None:
        self._arn = state_machine_arn
        self._sfn = boto3.client("stepfunctions")

    def start(self, run: AnalysisRun) -> None:
        self._sfn.start_execution(
            stateMachineArn=self._arn, name=run.id, input=json.dumps(_ids(run))
        )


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
        ids = _ids(run)
        try:
            items = self._pipeline.prepare(ids)["tables"]
            # Each table's stage caught alone, as the state machine's Map catches it.
            results = [
                self._each(self._pipeline.profile, self._pipeline.profile_failed, i) for i in items
            ]
            linked = self._pipeline.link(ids)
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
) -> AnalysisRun:
    """The run may scan what the source is set to (its analysis budget), or
    `default_budget_bytes` when it is set to nothing.
    `candidate`: the run publishes its knowledge without making it active."""
    if source.capture is None:
        raise ValueError(f"source {source.id} has no captured catalog yet")
    if any(r.status == "running" for r in runs.list(source.project_id, source.id)):
        raise AlreadyRunning(source.id)
    run = AnalysisRun(
        id=f"analysis-{datetime.now(UTC):%Y%m%d%H%M%S}-{uuid.uuid4().hex[:6]}",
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
