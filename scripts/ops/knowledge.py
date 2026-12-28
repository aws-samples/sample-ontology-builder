"""A person's edits to a project's knowledge decided outside the web, applied through the
same code as the API: a metric's proposal accepted, edits from a file; and what is
measured on the active knowledge for a person to decide, never applied here (partitions:
whether a family's members are one population in parts, proposed for review; json-fields:
the fields of its JSON columns profiled as an analysis now profiles them, a candidate
version to promote; same-rows: which relationships between two tables reach one row, a
version of its own with --apply)."""

import argparse
import json
import sys
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel

from ops import Commands


def add(commands: Commands) -> None:
    accept = commands.add_parser("accept-proposal")
    accept.add_argument("project_id")
    accept.add_argument("metric")
    accept.add_argument("--by", default="ops")
    accept.set_defaults(handler=accept_proposal)
    applying = commands.add_parser("apply-edits")
    applying.add_argument("project_id")
    applying.add_argument(
        "edits",
        help='JSON: {"changes": [...]} or {"edit": {...}}',
    )
    applying.add_argument(
        "--source",
        default="",
        help="the document the file's words are from (document:<id>, collection:<id>:<import>): "
        "only who may read it is shown them. Without it they are taken for the operator's own",
    )
    applying.add_argument("--title", required=True, help="the change set's title: why")
    applying.add_argument("--by", default="ops")
    applying.add_argument(
        "--check", action="store_true", help="applied to the active version in memory only"
    )
    applying.set_defaults(handler=apply_edits)
    pending = commands.add_parser("apply-pending")
    pending.add_argument("project_id")
    pending.add_argument("change_ids", nargs="+", help="the pending change sets, in order")
    pending.add_argument("--by", default="ops")
    pending.set_defaults(handler=apply_pending)
    parts = commands.add_parser(
        "partitions",
        help="measure whether each family's members share identity keys (read only)",
    )
    parts.add_argument("project_id")
    parts.add_argument(
        "--budget-gib", type=float, default=2.0, help="what all the reads may scan together"
    )
    parts.add_argument(
        "--propose",
        action="store_true",
        help="put each disjoint family up for review as a pending change set (not applied)",
    )
    parts.add_argument("--by", default="ops")
    parts.set_defaults(handler=measure_family_partitions)
    fields = commands.add_parser(
        "json-fields",
        help="profile the JSON fields the active knowledge never profiled, and find the "
        "positions and JSON texts its JSON columns hold (a dry run unless --prepare)",
    )
    fields.add_argument("project_id")
    fields.add_argument(
        "--budget-gib", type=float, default=2.0, help="what all the reads may scan together"
    )
    fields.add_argument(
        "--prepare",
        action="store_true",
        help="make the measured knowledge a candidate version (not active: promote it)",
    )
    fields.set_defaults(handler=refresh_json_fields)
    same = commands.add_parser(
        "same-rows",
        help="read which of the relationships between two tables reach one row from every row, "
        "where a question then asks nothing back (a dry run unless --apply)",
    )
    same.add_argument("project_id")
    same.add_argument(
        "--budget-gib", type=float, default=2.0, help="what all the reads may scan together"
    )
    same.add_argument(
        "--apply", action="store_true", help="make the knowledge so read the active version"
    )
    same.add_argument("--by", default="ops")
    same.set_defaults(handler=read_same_rows)


def published(settings: Any) -> Any:
    """What follows a version these edits publish, as in the API: its graph loaded, its words
    in the project's other languages started in the worker."""
    from adapters.execution.question_starters import graph_loader
    from adapters.execution.translation import translation_starter
    from adapters.persistence.repository import DynamoProjectRepository
    from application.knowledge.translation import after_publish
    from application.projects.repository import knowledge_languages

    projects = DynamoProjectRepository(settings.table_name)
    return after_publish(
        graph_loader(settings.graph_loader_function_name),
        translation_starter(settings.source_function_name),
        lambda project_id: knowledge_languages(projects, project_id),
    )


def evidence_review(settings: Any) -> Any:
    """The knowledge and its changes, with the documents either may be in the words of: a
    version these commands publish says whose its words are, as the API's does."""
    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.change_store import DynamoChangeRepository
    from adapters.persistence.document_collections import DynamoCollectionRepository
    from adapters.persistence.document_store import DynamoDocumentRepository, S3DocumentFiles
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from application.knowledge.evidence_review import EvidenceReview

    return EvidenceReview(
        DynamoKnowledgeRepository(settings.table_name),
        S3ArtifactStore(settings.artifact_bucket),
        DynamoChangeRepository(settings.table_name),
        DynamoDocumentRepository(settings.table_name),
        DynamoCollectionRepository(settings.table_name),
        S3DocumentFiles(settings.document_bucket),
    )


def accept_proposal(args: argparse.Namespace) -> None:
    """Take the definition an analysis proposed for a metric, as an editor's change set
    applied through the same code as the API: a new version, loaded into the graph."""
    from knoria_ops import deployed_settings

    from application.knowledge.change_store import new_change_set
    from application.knowledge.knowledge_store import load_snapshot
    from core.knowledge.edit import ProposalAccept
    from knoria_api.edit_verification import proposals_verified
    from knoria_api.knowledge_changes import apply_sets

    settings = deployed_settings()
    review = evidence_review(settings)
    knowledge, artifacts, changes = review.knowledge, review.artifacts, review.changes
    active = knowledge.active(args.project_id)
    if active is None:
        sys.exit(f"{args.project_id} has no active knowledge version")
    snapshot = load_snapshot(artifacts, active)
    metric = next(m for m in snapshot.metrics if m.id == args.metric)
    if metric.proposed is None:
        sys.exit(f"{args.metric} has no proposal waiting")
    change = new_change_set(
        args.project_id,
        [ProposalAccept(metric=args.metric)],
        title=f"분석 제안 반영: {metric.label}",
        author=args.by,
        base_version=snapshot.version,
        origin="ops",
    )
    changes.put(change)
    [applied] = apply_sets(
        published(settings),
        knowledge,
        artifacts,
        [change],
        args.by,
        # The analysis verified the proposal as it made it: nothing else is applied.
        proposals_verified,
        evidence_review=review,
    )
    changes.put(applied)
    print(f"{args.metric}: v{snapshot.version} -> v{applied.applied_version} ({applied.id})")


def apply_edits(args: argparse.Namespace) -> None:
    """A person's edits decided outside the web (a ruling given there), as an editor's
    change set applied through the same code as the API: recorded, a new version,
    loaded into the graph. A metric edited needs the API's verification (its SQL run):
    refused here."""
    from pathlib import Path

    from knoria_ops import deployed_settings
    from pydantic import TypeAdapter

    from application.knowledge.change_store import new_change_set
    from application.knowledge.knowledge_store import load_snapshot
    from core.knowledge.edit import Change, apply_changes
    from core.knowledge.verify import edited_metrics
    from knoria_api.knowledge_changes import apply_sets

    given = json.loads(Path(args.edits).read_text(encoding="utf-8"))
    stamped = stamped_edits(given, args.title, args.by, datetime.now(UTC))
    edits = TypeAdapter(list[Change]).validate_python(stamped)
    unread = [k for k in given if k not in ("changes", "edit")] + [
        f"{edit.kind}.{key}"
        for one, edit in zip(stamped, edits, strict=True)
        for key in unread_keys(one, edit)
    ]
    if unread:
        sys.exit(
            f"no edit reads these: {', '.join(unread)}. "
            "The document the words are from is named with --source"
        )
    settings = deployed_settings()
    review = evidence_review(settings)
    knowledge, artifacts, changes = review.knowledge, review.artifacts, review.changes
    if args.source and not _is_document(review, args.project_id, args.source):
        sys.exit(f"--source {args.source}: no such document in {args.project_id}")
    active = knowledge.active(args.project_id)
    if active is None:
        sys.exit(f"{args.project_id} has no active knowledge version")
    snapshot = load_snapshot(artifacts, active)

    def no_metrics(before: Any, after: Any) -> Any:
        if edited := edited_metrics(before, after):
            metrics = ", ".join(m.id for m in edited)
            sys.exit(f"edits a metric ({metrics}): apply it through the API")
        return after

    no_metrics(snapshot, apply_changes(snapshot, edits))  # raises EditError when wrong
    if args.check:
        print(f"{len(edits)} edit(s) apply to v{snapshot.version}; nothing published")
        return
    change = new_change_set(
        args.project_id,
        edits,
        title=args.title,
        author=args.by,
        base_version=snapshot.version,
        origin=args.source or "ops",
    )
    changes.put(change)
    [applied] = apply_sets(
        published(settings),
        knowledge,
        artifacts,
        [change],
        args.by,
        no_metrics,
        evidence_review=review,
    )
    changes.put(applied)
    print(f"v{snapshot.version} -> v{applied.applied_version} ({applied.id})")


def _is_document(review: Any, project_id: str, source: str) -> bool:
    """Whether the project has the document, or the import of a collection, a source names."""
    kind, _, named = source.partition(":")
    if kind == "document":
        return review.documents.get(project_id, named) is not None
    collection, _, edition = named.partition(":")
    held = review.collections.get_import(project_id, edition) if kind == "collection" else None
    return held is not None and held.collection_id == collection


def unread_keys(given: Any, made: Any, at: str = "") -> list[str]:
    """The keys a file writes for an edit that has no such field: read as nothing, without a
    word of it (a "source" on a change of what is already there)."""
    if isinstance(given, dict) and isinstance(made, BaseModel):
        held = type(made).model_fields
        return [
            key
            for name, value in given.items()
            for key in (
                unread_keys(value, getattr(made, name), f"{at}{name}.")
                if name in held
                else [f"{at}{name}"]
            )
        ]
    if isinstance(given, list) and isinstance(made, list | tuple):
        return [
            key
            for one, item in zip(given, made, strict=False)
            for key in unread_keys(one, item, at)
        ]
    return []


def apply_pending(args: argparse.Namespace) -> None:
    """Pending change sets (a proposal a person said to apply without reviewing it in
    the web: links-synonyms, hierarchy-propose), applied in order through the same code
    as the API: each a new version, recorded as decided by `--by`. A metric edited needs
    the API's verification: refused here."""
    from knoria_ops import deployed_settings

    from application.knowledge.knowledge_store import load_snapshot
    from core.knowledge.edit import apply_changes
    from core.knowledge.verify import edited_metrics
    from knoria_api.knowledge_changes import apply_sets

    settings = deployed_settings()
    review = evidence_review(settings)
    knowledge, artifacts, changes = review.knowledge, review.artifacts, review.changes

    def no_metrics(before: Any, after: Any) -> Any:
        if edited := edited_metrics(before, after):
            metrics = ", ".join(m.id for m in edited)
            sys.exit(f"edits a metric ({metrics}): apply it through the API")
        return after

    for change_id in args.change_ids:
        pending = changes.get(args.project_id, change_id)
        if pending is None or pending.status != "pending":
            sys.exit(f"{change_id}: no pending change set")
        active = knowledge.active(args.project_id)
        if active is None:
            sys.exit(f"{args.project_id} has no active knowledge version")
        snapshot = load_snapshot(artifacts, active)
        no_metrics(snapshot, apply_changes(snapshot, pending.changes))  # EditError if wrong
        [applied] = apply_sets(
            published(settings),
            knowledge,
            artifacts,
            [pending],
            args.by,
            no_metrics,
            evidence_review=review,
        )
        changes.put(applied)
        print(f"{change_id}: v{snapshot.version} -> v{applied.applied_version}")


def stamped_edits(given: dict[str, Any], title: str, by: str, now: datetime) -> list[Any]:
    """apply-edits' file ({"changes": [...]} or {"edit": {...}}) as its changes, a term
    added stamped with who taught it and when (as the API stamps a person's), where the
    file does not say."""
    raw = [dict(c) for c in (given["changes"] if "changes" in given else [given["edit"]])]
    stamp = {"source": f"ops:{title}", "added_by": by, "added_at": now.isoformat()}
    for one in raw:
        if one.get("kind") == "term.add":
            one["term"] = {**stamp, **one["term"]}
    return raw


def measure_family_partitions(args: argparse.Namespace) -> None:
    """Whether each family of the active knowledge (labels.table_families) is one
    population in parts, measured without a re-analysis (knowledge/partitions.py): one
    query a family through the deployed worker's source_query, each started only when its
    upper bound fits what --budget-gib has left. Prints each family's counts; with
    --propose, each disjoint one not confirmed yet waits for review as a change set of its
    own (family.partitioned with the measurement): nothing is applied here. Proposing
    waits for KNORIA_FAMILY_PARTITIONS=1 (reader first, partitions.WRITES)."""
    from knoria_ops import deployed_function, deployed_settings, invoke

    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.change_store import DynamoChangeRepository
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from application.knowledge.change_store import new_change_set
    from application.knowledge.knowledge_store import load_snapshot
    from core.knowledge.edit import FamilyPartitioned
    from core.knowledge.partitions import (
        WRITES,
        confirmed,
        disjoint,
        measure_partitions,
        writes_enabled,
    )

    if args.propose and not writes_enabled():
        # Reader first (partitions.WRITES): the release a rollback goes to reads none of
        # the project's change sets once one holds the kind.
        sys.exit(f"--propose waits for {WRITES}=1: a rollback's release must read it first")
    settings = deployed_settings()
    knowledge = DynamoKnowledgeRepository(settings.table_name)
    artifacts = S3ArtifactStore(settings.artifact_bucket)
    active = knowledge.active(args.project_id)
    if active is None:
        sys.exit(f"{args.project_id} has no active knowledge version")
    snapshot = load_snapshot(artifacts, active)
    worker = deployed_function("OperatorWorker")
    if snapshot.source_context:
        from application.projects.source_context_objects import load_revisions
        from core.source_context.project import runtime_view

        snapshot._source_context = runtime_view(
            snapshot, load_revisions(artifacts, snapshot), whole=True
        )
    run = f"ops:{datetime.now(UTC):%Y%m%dT%H%M%SZ}"
    reads = measure_partitions(
        snapshot,
        lambda cap: _source_query(invoke, worker, snapshot, args.project_id, cap),
        int(args.budget_gib * 1024**3),
        run,
    )
    already = set(confirmed(snapshot))
    changes = DynamoChangeRepository(settings.table_name) if args.propose else None
    for read in reads:
        measured = read.measured
        line = f"{', '.join(read.members)}: {read.outcome}"
        if measured is not None:
            held = ", ".join(f"{m} {n}" for m, n in measured.held.items())
            line += f" key={measured.key} held=({held}) shared={measured.shared}"
            line += " disjoint" if disjoint(measured) else " not disjoint"
        print(line + (f" ({read.reason})" if read.reason else ""))
        if changes is None or measured is None or not disjoint(measured):
            continue
        if set(measured.members) <= already:
            print("  already confirmed")
            continue
        change = new_change_set(
            args.project_id,
            [FamilyPartitioned(members=measured.members, measured=measured)],
            title="같은 모집단을 나눈 테이블: 합쳐 읽기 제안",
            author=args.by,
            base_version=snapshot.version,
            origin="ops",
            evidence=[
                f"{measured.key}: 테이블마다 {min(measured.held.values())}개 이상, 겹침 0 ({run})"
            ],
        )
        changes.put(change)
        print(f"  proposed for review: {change.id}")


# The fields one profile query of json-fields reads. Its answer comes back in the worker's
# synchronous response (at most 6 MB): a field's row holds up to VALUES_PER_COLUMN (250)
# values of MAX_VALUE_LENGTH (100) characters, about 30 KB, so 40 stay near 1.2 MB.
FIELDS_PER_RESPONSE = 40
# The JSON columns one read of their objects whole asks: a column's answer holds up to
# JSON_VALUES_PER_COLUMN + JSON_RARE_VALUES (60) values of MAX_JSON_LENGTH (20,000) characters,
# at most 3.6 MB written in UTF-8 (three bytes a character), so one stays within the response.
OBJECT_COLUMNS_PER_RESPONSE = 1


def refresh_json_fields(args: argparse.Namespace) -> None:
    """The fields of the active knowledge's JSON columns no profile measured (knowledge
    from before field profiles: application/knowledge/json_field_refresh.py), each
    profiled as an analysis now profiles it, and the fields beyond keys of the columns
    never read for them (a tuple's positions, a text holding JSON: knowledge from before
    those), found and profiled, without a re-analysis: its queries run by the
    deployed worker's source_query, each stopped past what --budget-gib has left. Prints
    each field as it would change. With --prepare, the knowledge so measured waits as a
    candidate version made from the active one, for a person to promote (knoria_ops
    promote); a candidate already made from it is taken again, and nothing is read."""
    from knoria_ops import deployed_function, deployed_settings, invoke

    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from adapters.warehouse.profile import profile_json_fields
    from application.knowledge.json_field_refresh import (
        changes_between,
        digest_of,
        measure,
        prepare,
        unprofiled,
        unsought,
        waiting,
    )
    from application.knowledge.knowledge_store import load_snapshot
    from core.analysis.athena import QueryFailed, QueryResult
    from core.analysis.profile import ScanMeter

    settings = deployed_settings()
    knowledge = DynamoKnowledgeRepository(settings.table_name)
    artifacts = S3ArtifactStore(settings.artifact_bucket)
    active = knowledge.active(args.project_id)
    if active is None:
        sys.exit(f"{args.project_id} has no active knowledge version")
    snapshot = load_snapshot(artifacts, active)
    revision = knowledge.source_revision(args.project_id)
    promote = f"knoria_ops promote {args.project_id} {{}} --reason '<why>'"
    found = waiting(knowledge, args.project_id, snapshot.version, digest_of(snapshot), revision)
    if found is not None:
        print(f"candidate v{found.version} made from v{snapshot.version} waits; nothing read")
        for change in changes_between(snapshot, load_snapshot(artifacts, found)):
            print(f"  {change.said()}")
        print(f"to apply it: {promote.format(found.version)}")
        return
    if not any(unprofiled(t) or unsought(t) for t in snapshot.tables):
        print(f"v{snapshot.version}: every JSON field is profiled; nothing to measure")
        return
    worker = deployed_function("OperatorWorker")
    left = int(args.budget_gib * 1024**3)

    def run(sql: str) -> QueryResult:
        nonlocal left
        if left <= 0:
            raise QueryFailed("--budget-gib is spent", scanned_bytes=0)
        query = _source_query(invoke, worker, snapshot, args.project_id, left, whole=True)
        try:
            answer: QueryResult = query(sql)
        except QueryFailed as error:
            left -= error.scanned_bytes
            raise
        left -= answer.scanned_bytes
        return answer

    refresh = measure(
        snapshot,
        lambda table, pin, columns, sought: profile_json_fields(
            table,
            pin,
            columns,
            run,
            ScanMeter(lambda _: None),
            sought=sought,
            per_query=FIELDS_PER_RESPONSE,
            per_sample=OBJECT_COLUMNS_PER_RESPONSE,
        ),
        source_revision=revision,
    )
    print(
        f"v{snapshot.version}: {len(refresh.changes)} field(s) change, "
        f"{len(refresh.unread)} not read, {refresh.scanned_bytes / 1024**3:.3f} GiB scanned"
    )
    for name in refresh.sought:
        print(f"  {name}: its objects read for lists' positions and JSON written as text")
    for change in refresh.changes:
        print(f"  {change.said()}")
    for name in refresh.unread:
        print(f"  not read: {name}")
    if refresh.unexpected:
        print(f"  refused: it changes more than JSON fields ({', '.join(refresh.unexpected)})")
    if not args.prepare:
        print("dry run: nothing written (--prepare makes it a candidate version)")
        return
    if not refresh.changes and not refresh.sought:
        return
    candidate = prepare(artifacts, knowledge, refresh)
    print(f"candidate v{candidate.version} made from v{snapshot.version}, not active")
    print(f"to apply it: {promote.format(candidate.version)}")


def read_same_rows(args: argparse.Namespace) -> None:
    """Which of the relationships between two tables of the active knowledge reach one row
    from every row (application/knowledge/same_rows_refresh.py: knowledge from before they
    were read), read without a re-analysis: a query for each two tables run by the deployed
    worker's source_query, each stopped past what --budget-gib has left. Prints how each
    ended. With --apply, the knowledge so read is made a candidate version and promoted as
    knoria_ops promote does it, refused where it would change a confirmed answer; a candidate
    already made from the active version is promoted, and nothing is read. Nothing is written
    where that would leave out what the version knows of two tables that could not be read:
    they are named."""
    from knoria_ops import deployed_function, deployed_settings, invoke

    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from application.knowledge.json_field_refresh import digest_of, waiting
    from application.knowledge.knowledge_store import load_snapshot
    from application.knowledge.same_rows_refresh import (
        ORIGIN,
        derived_again,
        learned,
        measure,
        prepare,
        unread,
    )
    from ops.versions import decide_version

    settings = deployed_settings()
    knowledge = DynamoKnowledgeRepository(settings.table_name)
    artifacts = S3ArtifactStore(settings.artifact_bucket)
    active = knowledge.active(args.project_id)
    if active is None:
        sys.exit(f"{args.project_id} has no active knowledge version")
    snapshot = load_snapshot(artifacts, active)
    revision = knowledge.source_revision(args.project_id)
    found = waiting(
        knowledge, args.project_id, snapshot.version, digest_of(snapshot), revision, ORIGIN
    )
    if found is None:
        worker = deployed_function("OperatorWorker")
        read, made = measure(
            snapshot,
            lambda cap: _source_query(invoke, worker, snapshot, args.project_id, cap, whole=True),
            int(args.budget_gib * 1024**3),
        )
        for r in made:
            said = f"{r.rows} rows" + (f"; {r.reason}" if r.reason else "")
            print(f"  {r.table} -> {r.other_table}: {r.paths} relationships, {r.outcome} ({said})")
        scanned = sum(r.scanned_bytes or 0 for r in made) / 1024**3
        print(f"v{snapshot.version}: {len(made)} pair(s) of tables, {scanned:.3f} GiB scanned")
        if left := unread(snapshot, read, made):
            for f in left:
                print(
                    f"  {f.table} -> {f.other_table}: one relationship in v{snapshot.version},"
                    " not read now, and nothing says its tables' files are as they were"
                )
            print("nothing written, for it would be asked about again: give a larger --budget-gib")
            return
        if not learned(snapshot, read):
            print("as the version already knows them: nothing to apply")
            return
        for name, (was, now) in derived_again(snapshot).items():
            print(f"  {name}: {was} held, {now} derived from it now, as by any publish")
        if not args.apply:
            print("dry run: nothing written (--apply makes it the active version)")
            return
        found = prepare(artifacts, knowledge, snapshot, read, revision)
        print(f"candidate v{found.version} made from v{snapshot.version}")
    else:
        print(f"candidate v{found.version} made from v{snapshot.version} waits; nothing read")
        if not args.apply:
            return
    decide_version(
        argparse.Namespace(
            command="promote",
            project_id=args.project_id,
            version=found.version,
            reason="the relationships that reach one row read, nothing else changed",
            by=args.by,
            evaluation=[],
        )
    )


def _source_query(
    invoke: Any, worker: str, snapshot: Any, project_id: str, cap: int, *, whole: bool = False
) -> Any:
    """`sql` run by the deployed worker on the source the family's tables are in, stopped
    past `cap` bytes, as a QueryResult (or QueryFailed, its scan billed). `whole`: a
    result the worker cut short fails, as a profile's does (athena.run_query's whole)."""
    from core.analysis.athena import QueryFailed, QueryResult
    from core.query.evaluate import read_only_tables

    def run(sql: str) -> QueryResult:
        [source] = {snapshot.table(t).source_id for t in _ids(snapshot, read_only_tables(sql))}
        body = invoke(
            worker,
            {
                "action": "source_query",
                "project_id": project_id,
                "source_id": source,
                "sql": sql,
                "max_scanned_bytes": cap,
            },
        )
        if "failed" in body:
            raise QueryFailed(
                str(body["failed"]),
                scanned_bytes=int(body.get("scanned_bytes") or body.get("stopped_bytes") or 0),
            )
        if whole and body.get("truncated"):
            raise QueryFailed(
                "the result was cut short", scanned_bytes=int(body.get("scanned_bytes") or 0)
            )
        return QueryResult(body["columns"], body["rows"], body["scanned_bytes"])

    return run


def _ids(snapshot: Any, physical: set[str]) -> set[str]:
    """The knowledge's ids of the tables a query names as database.table."""
    by_name = {f"{t.database}.{t.name}".lower(): t.id for t in snapshot.tables}
    return {by_name[name.lower()] for name in physical if name.lower() in by_name}
