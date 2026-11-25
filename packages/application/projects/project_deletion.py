"""Deleting a project, and everything it made.

The owner deletes; the project leaves every member's list at once (its memberships go
first, and its record is marked as being deleted), then what it made is erased in the
worker, most derived first so a run that stops can simply run again: the graphs, its
documents' search vectors, the results of the queries that read its CSV sources, their
Glue databases, its files (artifacts, documents, uploaded and imported CSV, query
results), and last its records, the project's own record at the very end.

A file is erased with every version of it: the artifact and data lake buckets keep old
versions, and a delete that only hides the current one leaves the data where it was.
The eraser refuses a project that is still active: only one its owner deleted (its
record marked, or already gone) is erased.

What belongs to a customer is never touched: an Athena/Glue source is only read, and
its query results live in the customer's own location.
"""

import hashlib
import json
import logging
import re
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol

from application.analysis.analysis_store import AnalysisRepository
from application.documents.collection_store import CollectionRepository
from application.documents.document_store import DocumentRepository
from application.install_names import install_names
from application.projects.csv_import import glue_database_for
from application.projects.repository import ProjectRepository
from application.projects.source_store import SourceRepository
from application.questions.emf import say
from core.documents.model import Document
from core.outside_errors import answered, error_code

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py): worker, api,


log = logging.getLogger(__name__)

# A project's id names a folder of its own in every store; nothing else may.
_PROJECT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*\Z")
# The id of an Athena query, which names the files of its result.
EXECUTION_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")

State = Literal["active", "deleting", "gone"]


class ProjectActive(Exception):
    """The project was not deleted by its owner; nothing of it is erased."""


def checked(project_id: str) -> str:
    """The id as a folder name: never empty, never a path, never a pattern."""
    if not _PROJECT_ID.match(project_id):
        raise ValueError(f"not a project id: {project_id!r}")
    return project_id


def is_project_folder(name: str) -> bool:
    """A folder named as projects are (`project-<hex>`), not one of ours (`tables`)."""
    return name.startswith("project-") and bool(_PROJECT_ID.match(name))


def folder(parent: str, project_id: str) -> str:
    """The project's own folder under `parent`: `projects/project-ab/`, which
    `projects/project-abc/` does not begin with."""
    if parent and not parent.endswith("/"):
        raise ValueError(f"a parent folder ends with '/': {parent!r}")
    return f"{parent}{checked(project_id)}/"


def split_s3(url: str) -> tuple[str, str]:
    """`s3://bucket/some/prefix/` as the bucket and the prefix (ending with '/')."""
    if not url.startswith("s3://"):
        raise ValueError(f"not an S3 location: {url!r}")
    bucket, _, prefix = url[len("s3://") :].partition("/")
    return bucket, prefix.rstrip("/") + "/" if prefix else ""


@dataclass(frozen=True)
class Place:
    """A bucket and the folder under which each project has a folder of its own."""

    bucket: str
    parent: str

    def of(self, project_id: str) -> str:
        return folder(self.parent, project_id)


def project_places(
    artifact_bucket: str, document_bucket: str, datalake_bucket: str, csv_query_output: str
) -> list[Place]:
    """Every folder a project writes to: one list for the eraser and for the operator's
    inventory of what deleted projects left behind."""
    places = [
        Place(artifact_bucket, "projects/"),
        Place(document_bucket, "projects/"),
        Place(datalake_bucket, "uploads/"),
        Place(datalake_bucket, "csv/"),
        Place(datalake_bucket, "json-prepared/"),
    ]
    if csv_query_output:
        places.append(Place(*split_s3(csv_query_output)))
    return [p for p in places if p.bucket]


@dataclass(frozen=True)
class ObjectVersion:
    key: str
    version_id: str
    size: int = 0
    marker: bool = False


@dataclass
class Removed:
    versions: int = 0
    markers: int = 0
    bytes: int = 0

    def add(self, version: ObjectVersion) -> None:
        if version.marker:
            self.markers += 1
        else:
            self.versions += 1
            self.bytes += version.size

    def __str__(self) -> str:
        return f"{self.versions} versions, {self.markers} delete markers, {self.bytes} bytes"


class Prefixes(Protocol):
    def delete_prefix(self, prefix: str) -> Removed | None:
        """Everything under `prefix`, gone; what was removed, where it is counted."""

    def any(self, prefix: str) -> bool:
        """Whether anything is under `prefix`, an old version or a delete marker too."""


@dataclass(frozen=True)
class Deleting:
    """A project its owner deleted whose record is still there: since when, and how
    often a re-drive tried to erase it."""

    project_id: str
    since: datetime
    attempts: int = 0


@dataclass(frozen=True)
class Tombstone:
    """What stays of an erased project (SK ERASED, beside nothing else): when it was
    erased, and when a write that landed after the erasure was last erased again. No
    name, nothing of its content. Every other reader sees no META, and so no project."""

    project_id: str
    erased_at: datetime
    late_at: datetime | None = None
    # The Glue databases the erasure dropped: a late import makes one again by the same
    # name, found by it (glue:GetDatabase) where the catalog cannot be listed.
    databases: tuple[str, ...] = ()


class Records(Protocol):
    def state(self, project_id: str) -> State:
        """Active; deleting (its owner deleted it, its record is still there); gone."""

    def erase(self, project_id: str, databases: Iterable[str] = ()) -> int:
        """Every record of the project, its own last; how many there were. The tombstone
        keeps the Glue databases dropped (`databases`), with those kept before."""

    def deleting(self) -> list[Deleting]:
        """Every project in the deleting state."""

    def tried(self, project_id: str, error: str) -> None:
        """A re-drive's erasure of it failed, with the error."""

    def tombstones(self) -> list[Tombstone]:
        """Every erased project's tombstone."""

    def items(self, project_id: str) -> int:
        """How many records of the project there are beside its tombstone (up to 2)."""

    def forget(self, project_id: str) -> None:
        """Its tombstone, gone: nothing was written after the erasure for long enough."""


def busy_with(
    project_id: str,
    sources: SourceRepository,
    analyses: AnalysisRepository,
    documents: DocumentRepository,
    collections: CollectionRepository | None = None,
) -> str:
    """What is still running in the project, in words; empty when nothing is."""
    for source in sources.list(project_id):
        if source.status == "importing":
            # An import writes the source's tables and catalog, and a run, after it.
            return f"'{source.name}' 파일을 가져오는 중입니다."
        if any(run.status == "running" for run in analyses.list(project_id, source.id)):
            return f"'{source.name}' 분석이 진행 중입니다."
    for document in documents.list(project_id):
        # A collection's document waits as uploaded until its import is confirmed, or for
        # good when it is not; one waiting its turn in the analysis queue runs nothing
        # yet (its turn, taken after the project is deleted, is never begun): only one
        # being analyzed is running.
        if (document.status == "processing" and document.queue_ticket is None) or (
            document.status == "uploaded" and document.source is None
        ):
            return f"문서 '{document.name}'을(를) 분석하는 중입니다."
    for collection in collections.list(project_id) if collections else []:
        running = collection.pending_import and collections.get_import(
            project_id, collection.pending_import
        )
        # An import analyzing is its documents' turns, each said above while it runs.
        if running and running.phase == "preparing":
            return f"자료 묶음 '{collection.name}'을(를) 처리하는 중입니다."
    return ""


def ours(database: str) -> bool:
    """Whether a Glue database is one this install made: a CSV or file source's
    (csv_import.glue_database_for, under the install's prefix)."""
    prefix = re.escape(install_names().csv_database_prefix)
    return re.fullmatch(prefix + r"[a-z0-9_]+", database) is not None


class SharedResults(Protocol):
    """The query results written before each project had a folder of its own, all in one
    folder (adapters.persistence.project_deletion SharedQueryResults)."""

    def erase(self, project_id: str, databases: set[str]) -> Removed: ...


@dataclass
class ProjectEraser:
    """Erasing a project removes only what Knoria made, in its own account: the project's
    records, the files under its folders in Knoria's buckets, the Glue databases of its
    CSV uploads, its graphs and its query results; never a customer's warehouse (its
    Glue, S3 or tables) nor anything of another account: nothing here assumes a customer's
    role, and a warehouse source's databases are never among those dropped."""

    sources: SourceRepository
    documents: DocumentRepository
    records: Records
    # Each store and the folder under which each project has its own.
    files: list[tuple[Prefixes, str]]
    # Drops a Glue database with its tables; none where CSV is not imported (locally).
    drop_database: Callable[[str], list[str]] | None = None
    # The CSV sources whose tables are in the data lake under the project's folder: a
    # source whose record is already gone still has its database found.
    lake_sources: Callable[[str], list[str]] | None = None
    # The results of queries that ran before results had a folder per project.
    shared_results: SharedResults | None = None
    # Drops the project's named graphs, its documents' to the latest version of each;
    # none without a graph.
    drop_graphs: Callable[[str, dict[str, int]], None] | None = None
    # Deletes its documents' search vectors (DocumentSearch.forget), how many: before its
    # files, which hold each version's ledger of them.
    drop_vectors: Callable[[list[Document]], int] | None = None
    # Deletes its knowledge's search records (KnowledgeSearch.forget), how many: before its
    # files, which hold the ledger of them.
    drop_knowledge_records: Callable[[str], int] | None = None
    # How many named graphs the project has (the graph loader counts them).
    count_graphs: Callable[[str], int] | None = None
    # Whether a Glue database of this name is there (glue:GetDatabase, which the worker
    # may call where it may not list the catalog).
    glue_exists: Callable[[str], bool] | None = None

    def erase(self, project_id: str, databases: Iterable[str] = ()) -> list[str]:
        """What was removed, a line each (the worker's eraser serves many projects).
        `databases`: Glue databases of the project found besides its sources' (the
        sweep's listing, when it may list)."""
        checked(project_id)
        state = self.records.state(project_id)
        if state == "active":
            raise ProjectActive(f"{project_id} is active: only a project its owner deleted")
        lines: list[str] = []

        def note(line: str) -> None:
            log.info("project erase %s: %s", project_id, line)
            lines.append(line)

        listed = self.documents.list(project_id)
        documents = [d.id for d in listed]
        csv = {
            s.id
            for s in getattr(self.sources, "list_metadata", self.sources.list)(project_id)
            if s.kind in {"csv_upload", "file_upload"}
        }
        if self.lake_sources:
            csv |= set(self.lake_sources(project_id))
        # A source deleted before the project: its upload's database, empty, stays named.
        removed = getattr(self.sources, "removed", None)
        if removed:
            csv |= {s for s, kind in removed(project_id) if kind in {"csv_upload", "file_upload"}}
        # The databases its sources name: erasing never lists the catalog (GetDatabases
        # is not the worker's), so what is dropped is what the project's sources made.
        named = {glue_database_for(s) for s in csv} | set(databases)
        # Only a database of Knoria's making is dropped, whatever named it.
        for other in sorted(n for n in named if not ours(n)):
            log.error(
                "erase.refused_database project_hash=%s database=%s", _hash(project_id), other
            )
        databases = sorted(n for n in named if ours(n))
        note(f"project {project_id} ({state})")
        if self.drop_graphs:
            self.drop_graphs(project_id, {d.id: d.analysis_version or 0 for d in listed})
            note(f"graphs: ontology, mapping, {len(documents)} documents")
        if self.drop_vectors:
            note(f"document vectors: {self.drop_vectors(listed)}")
        if self.drop_knowledge_records:
            note(f"knowledge search records: {self.drop_knowledge_records(project_id)}")
        if self.shared_results:
            removed = self.shared_results.erase(project_id, set(databases))
            note(f"query results before project folders: {removed}")
        if self.drop_database:
            for database in databases:
                tables = self.drop_database(database)
                note(f"glue: {database} ({len(tables)} tables)")
        for store, parent in self.files:
            prefix = folder(parent, project_id)
            removed = store.delete_prefix(prefix)
            note(f"files: {prefix}" + (f" {removed}" if removed else ""))
        note(f"records: {self.records.erase(project_id, databases)}")
        return lines

    def left(self, tomb: Tombstone, *, graphs: bool) -> tuple[dict[str, int], list[str], list[str]]:
        """What of an erased project is there again (written after its erasure), by
        kind, the kinds with any: records, files, Glue databases, and (with `graphs`)
        named graphs; the stores it could not read (refused: the worker may not), which
        count nothing; the Glue databases found. A database is looked for by the names
        the erasure dropped (a late import makes one again by its source's name): the
        catalog is not listed (glue:GetDatabases is not the worker's, and need not be),
        so one made under a name not known then is not found."""
        project_id = tomb.project_id
        unread: list[str] = []

        def read(store: str, count: Callable[[], int]) -> int:
            try:
                return count()
            except Exception as error:
                if not (answered(error) and _denied(error)):
                    raise
                unread.append(store)
                log.warning(
                    "late_write.unreadable store=%s project_hash=%s", store, _hash(project_id)
                )
                return 0

        databases: list[str] = []
        if self.glue_exists is not None and tomb.databases:
            exists = self.glue_exists

            def named() -> int:
                databases.extend(d for d in tomb.databases if exists(d))
                return len(databases)

            read("glue", named)
        found = {
            "records": self.records.items(project_id),
            "files": read(
                "s3",
                lambda: sum(store.any(folder(parent, project_id)) for store, parent in self.files),
            ),
            "glue": len(databases),
            "graphs": read("graph", lambda: self.count_graphs(project_id))
            if graphs and self.count_graphs
            else 0,
        }
        return {kind: n for kind, n in found.items() if n}, unread, databases


def meta_state(item: dict[str, Any] | None) -> State:
    if item is None:
        return "gone"
    return "deleting" if "deleting_at" in item else "active"


@dataclass(frozen=True)
class Execution:
    id: str
    query: str


def databases_named(query: str) -> set[str]:
    """This install's CSV databases a query names (glue_database_for)."""
    prefix = re.escape(install_names().csv_database_prefix)
    found = re.findall(r"\b" + prefix + r"[a-z0-9_]+\b", query, re.IGNORECASE)
    return {name.lower() for name in found}


def projects_of(
    execution: Execution, database_projects: dict[str, str], lake_bucket: str
) -> set[str | None]:
    """The projects whose data a query of our workgroup read or wrote: those of the CSV
    databases it names and of the data lake folders it writes to (a CTAS). None stands
    for a database no project is known to own."""
    found: set[str | None] = set()
    for database in databases_named(execution.query):
        found.add(database_projects.get(database))
    for match in re.finditer(rf"s3://{re.escape(lake_bucket)}/csv/([^/'\s]+)/", execution.query):
        found.add(match.group(1))
    return found


def execution_of(key: str) -> str | None:
    """The query a result file belongs to: `<id>.csv`, `<id>.txt.metadata`,
    `tables/<id>-manifest.csv`."""
    found = EXECUTION_ID.match(key.rsplit("/", 1)[-1])
    return found.group(0) if found else None


class EraseStarter(Protocol):
    def start(self, project_id: str) -> None: ...


# A project its owner deleted whose erasure has not ended (its start was lost, or it
# stopped): erased again once it has been deleting this long, longer than an erasure
# lives (the worker's 900 s), a few of the oldest a sweep. A sweep starts no erasure
# with less than REDRIVE_ROOM_S of its own time left; one the worker's timeout cuts
# short is erased again by the next, erasing being safe to run again.
REDRIVE_AFTER = timedelta(minutes=20)
REDRIVE_MOST = 3
REDRIVE_ROOM_S = 300
# Tried this often and still there: said so each sweep (no alarm), and tried again.
STUCK_AFTER = 5
RedriveMode = Literal["off", "dry_run", "on"]
# An erased project's tombstone (its SK): kept while a write may still land after the
# erasure, and forgotten once none has for TOMBSTONE_KEPT.
ERASED = "ERASED"
TOMBSTONE_KEPT = timedelta(days=30)
# A graph load reads its Turtle from the project's folder before it writes: a late graph
# comes with a late file, except a load that read its file before the erasure and wrote
# after it. The graph loader lives 10 minutes; the graphs are counted for this long.
GRAPH_WATCH = timedelta(hours=1)


def redrive(
    eraser: ProjectEraser,
    *,
    mode: RedriveMode,
    now: datetime,
    remaining_s: Callable[[], float],
) -> list[dict[str, Any]]:
    """Erase again the projects left deleting (Deleting) past REDRIVE_AFTER, oldest
    first, at most REDRIVE_MOST, within the sweep's time. dry_run erases nothing and
    says, of each, what an erasure would find. A line each, logged."""
    if mode == "off":
        log.info("project.redrive_summary %s", json.dumps({"mode": mode}))
        return []
    due = sorted(
        (d for d in eraser.records.deleting() if now - d.since >= REDRIVE_AFTER),
        key=lambda d: d.since,
    )
    lines: list[dict[str, Any]] = []
    for found in due[:REDRIVE_MOST]:
        if remaining_s() < REDRIVE_ROOM_S:
            log.info("project.erase_redrive %s", json.dumps({"stopped": "time", "left": len(due)}))
            break
        line: dict[str, Any] = {
            "project_hash": _hash(found.project_id),
            "deleting_min": int((now - found.since).total_seconds() // 60),
            "attempts": found.attempts,
            "mode": mode,
        }
        if mode == "dry_run":
            line["documents"] = len(eraser.documents.list(found.project_id))
            line["sources"] = len(eraser.sources.list(found.project_id))
        else:
            try:
                eraser.erase(found.project_id)
                line["ok"] = True
            except Exception as error:
                log.exception("project re-erase failed")
                eraser.records.tried(found.project_id, f"{type(error).__name__}: {error}")
                erase_failed()
                line |= {"ok": False, "error": type(error).__name__}
                if found.attempts + 1 >= STUCK_AFTER:
                    log.warning("project.erase_stuck %s", json.dumps(line, sort_keys=True))
        log.info("project.erase_redrive %s", json.dumps(line, sort_keys=True))
        lines.append(line)
    late = _late_writes(eraser, mode, now, remaining_s, REDRIVE_MOST - len(lines))
    # Once a cycle, which mode ran and what it did: the log says it, not the function's env.
    said = {
        "mode": mode,
        "deleting_due": len(due),
        "redriven": len(lines),
        "late": sum("late" in line for line in late),
        "forgotten": sum(line.get("tombstone") == "forgotten" for line in late),
        "errors": sum(line.get("ok") is False for line in (*lines, *late)),
    }
    log.info("project.redrive_summary %s", json.dumps(said, sort_keys=True))
    return lines + late


def erase_failed() -> None:
    """An erasure that raised, as a metric (alarmed: packages/infra monitoring.ts
    watchErasures): no project in it, only that one failed."""
    say({"ProjectEraseFailed": 1}, {}, ((),), {})


def erase_once(eraser: ProjectEraser, project_id: str) -> list[str]:
    """The erasure its owner's deletion starts: a failure is kept on the project (its
    error, an attempt: the sweep's redrive reads them) and counted, then raised."""
    try:
        return eraser.erase(project_id)
    except Exception as error:
        log.exception("project erase failed")
        try:
            eraser.records.tried(project_id, f"{type(error).__name__}: {error}")
        except Exception:
            log.exception("project erase failure not recorded")
        erase_failed()
        raise


# What AWS answers a call the caller's role may not make.
_DENIED = {"AccessDenied", "AccessDeniedException", "UnauthorizedOperation"}


def _denied(error: BaseException) -> bool:
    return error_code(error) in _DENIED


def _hash(project_id: str) -> str:
    return hashlib.sha256(project_id.encode()).hexdigest()[:12]


def _late_writes(
    eraser: ProjectEraser,
    mode: RedriveMode,
    now: datetime,
    remaining_s: Callable[[], float],
    most: int,
) -> list[dict[str, Any]]:
    """The erased projects (Tombstone) that something was written to after their
    erasure: erased again, `most` at most; those that nothing was written to for
    TOMBSTONE_KEPT: their tombstone forgotten. Graphs are counted while a load that read
    its Turtle before the erasure may still be writing (GRAPH_WATCH): after it, a late
    graph comes with a late file under the project's folder, which is found."""
    lines: list[dict[str, Any]] = []
    erased = 0
    unreadable: Counter[str] = Counter()
    for tomb in sorted(eraser.records.tombstones(), key=lambda t: t.late_at or t.erased_at):
        if remaining_s() < REDRIVE_ROOM_S:
            break
        found, unread, databases = eraser.left(tomb, graphs=now - tomb.erased_at < GRAPH_WATCH)
        unreadable.update(unread)
        # A store it could not read may hold a late write: not forgotten on its word.
        quiet = now - (tomb.late_at or tomb.erased_at) > TOMBSTONE_KEPT and not unread
        if not found and not quiet:
            continue
        line: dict[str, Any] = {"project_hash": _hash(tomb.project_id), "mode": mode}
        if found:
            if erased >= most:
                continue
            erased += 1
            line |= {"late": found}
            if mode == "on":
                try:
                    eraser.erase(tomb.project_id, databases)
                    line["ok"] = True
                except Exception as error:
                    log.exception("project late re-erase failed")
                    line |= {"ok": False, "error": type(error).__name__}
            log.warning("project.late_write_erased %s", json.dumps(line, sort_keys=True))
        else:
            line["tombstone"] = "forgotten"
            if mode == "on":
                eraser.records.forget(tomb.project_id)
            log.info("project.erase_redrive %s", json.dumps(line, sort_keys=True))
        lines.append(line)
    if unreadable:
        # What the sweep could not look at, once: a limit of the worker's permissions.
        said = {"mode": mode, **dict(unreadable)}
        log.warning("late_write.unreadable_summary %s", json.dumps(said, sort_keys=True))
    return lines


class InlineEraseStarter:
    """Erases before returning. Local development and tests."""

    def __init__(self, eraser: ProjectEraser) -> None:
        self._eraser = eraser

    def start(self, project_id: str) -> None:
        self._eraser.erase(project_id)


class InMemoryRecords:
    """In memory, the project itself is the record that lists it."""

    def __init__(self, projects: ProjectRepository) -> None:
        self._projects = projects
        self.attempts: dict[str, int] = {}
        self.errors: dict[str, str] = {}
        self.erased: dict[str, Tombstone] = {}
        # Records a test writes after the erasure, by project.
        self.late: dict[str, int] = {}

    def state(self, project_id: str) -> State:
        if self._projects.closed(project_id):
            return "deleting"
        return "gone" if self._projects.get(project_id) is None else "active"

    def erase(self, project_id: str, databases: Iterable[str] = ()) -> int:
        self._projects.forget(project_id)
        now = datetime.now(UTC)
        before = self.erased.get(project_id)
        late = before is not None and self.late.pop(project_id, 0) > 0
        kept = set(before.databases) if before else set()
        self.erased[project_id] = Tombstone(
            project_id,
            before.erased_at if before else now,
            now if late else None,
            tuple(sorted(kept | set(databases))),
        )
        return 1

    def tombstones(self) -> list[Tombstone]:
        return list(self.erased.values())

    def items(self, project_id: str) -> int:
        return min(self.late.get(project_id, 0), 2)

    def forget(self, project_id: str) -> None:
        self.erased.pop(project_id, None)

    def deleting(self) -> list[Deleting]:
        return [
            Deleting(p, since, self.attempts.get(p, 0))
            for p, since in self._projects.closed_since().items()  # type: ignore[attr-defined]
        ]

    def tried(self, project_id: str, error: str) -> None:
        self.attempts[project_id] = self.attempts.get(project_id, 0) + 1
        self.errors[project_id] = error
