"""What deleted projects left behind: listed without changing anything, then deleted
exactly as listed.

`discover` reads every store a project writes to (project_places, the Glue databases
of CSV sources, the shared query results, the records) and finds the projects that
have data there but are not active. Anything it cannot give to exactly one project
(a folder not named as a project, a database no project owns or several do, a query
result Athena no longer remembers) is listed as ambiguous and never deleted.

`delete_listed` deletes the versions, tables and records a manifest names, and
nothing it does not name: nothing is looked for again. A project that became active
since the listing is refused.
"""

import contextlib
import json
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any

from adapters.persistence.project_deletion import S3Prefixes, delete_keys
from application.install_names import install_names
from application.projects.csv_import import glue_database_for
from application.projects.project_deletion import (
    ERASED,
    Execution,
    ObjectVersion,
    Place,
    Removed,
    checked,
    execution_of,
    folder,
    is_project_folder,
    meta_state,
    projects_of,
)

MANIFEST_KIND = "knoria-leftovers"


@dataclass(frozen=True)
class Stores:
    account: str
    region: str
    table: str
    artifact_bucket: str
    document_bucket: str
    datalake_bucket: str
    csv_query_output: str
    workgroup: str


def _versions(entries: Iterable[ObjectVersion]) -> list[list[Any]]:
    return [[v.key, v.version_id, v.size, v.marker] for v in entries]


def _loaded(entries: list[list[Any]]) -> list[ObjectVersion]:
    return [ObjectVersion(k, vid, size, marker) for k, vid, size, marker in entries]


def count(entries: Iterable[ObjectVersion]) -> Removed:
    counted = Removed()
    for v in entries:
        counted.add(v)
    return counted


@dataclass
class Found:
    """One project's leftovers, each named exactly."""

    project_id: str
    state: str
    files: list[dict[str, Any]] = field(default_factory=list)
    results: list[ObjectVersion] = field(default_factory=list)
    databases: dict[str, list[str]] = field(default_factory=dict)
    records: list[dict[str, str]] = field(default_factory=list)


def discover(
    stores: Stores,
    places: list[Place],
    output: Place | None,  # one of `places`: the query results, some outside any folder
    s3: Any,
    table: Any,
    glue: Any,
    executions: Iterable[Execution],
) -> dict[str, Any]:
    """The manifest: every leftover named exactly, the ambiguous counted, the active
    projects' data counted and kept. Only reads."""
    ambiguous: list[dict[str, Any]] = []

    # Records: a project is active while its record has no deletion mark.
    items: dict[str, list[dict[str, Any]]] = defaultdict(list)
    scan: dict[str, Any] = {"ProjectionExpression": "PK, SK, deleting_at", "ConsistentRead": True}
    while True:
        page = table.scan(**scan)
        for item in page["Items"]:
            # An erased project's tombstone is no leftover: the sweep keeps it while a
            # late write may still land (project_deletion.ERASED), then forgets it.
            admission = item["SK"] == "ADMISSION" and re.fullmatch(
                r"MCP_MANAGEMENT#[a-f0-9]{64}", item["PK"]
            )
            # Global admission leases belong to the API, not to a deleted project.
            if item["SK"] != ERASED and not admission:
                items[item["PK"]].append(item)
        if "LastEvaluatedKey" not in page:
            break
        scan["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    states: dict[str, str] = {}
    owners: dict[str, set[str]] = defaultdict(set)  # Glue database -> projects
    for pk, records in items.items():
        if not pk.startswith("PROJECT#"):
            ambiguous.append(
                {"what": "records", "where": pk.split("#", 1)[0], "why": "no project in the key"}
                | {"count": len(records)}
            )
            continue
        project = pk.removeprefix("PROJECT#")
        states[project] = meta_state(next((i for i in records if i["SK"] == "META"), None))
        for item in records:
            if item["SK"].startswith("SOURCE#"):
                owners[glue_database_for(item["SK"].removeprefix("SOURCE#"))].add(project)

    def state_of(project: str) -> str:
        return states.get(project, "gone")

    # Files, grouped by the folder they are in.
    folders: dict[tuple[str, str], dict[str, list[ObjectVersion]]] = {}
    shared: list[ObjectVersion] = []
    for place in places:
        grouped: dict[str, list[ObjectVersion]] = defaultdict(list)
        for version in S3Prefixes(place.bucket, s3).versions(place.parent):
            rest = version.key[len(place.parent) :]
            head = rest.split("/", 1)[0] if "/" in rest else ""
            if place == output and not is_project_folder(head):
                shared.append(version)
            elif is_project_folder(head):
                grouped[head].append(version)
            else:
                grouped["" if not head else f"?{head}"].append(version)
        for head, found in grouped.items():
            if not is_project_folder(head):
                counted = count(found)
                where = f"s3://{place.bucket}/{place.parent}{head[1:] + '/' if head else ''}"
                ambiguous.append(
                    {
                        "what": "files",
                        "where": where,
                        "why": "not in a folder named as a project",
                        "count": counted.versions + counted.markers,
                        "bytes": counted.bytes,
                    }
                )
        folders[(place.bucket, place.parent)] = {
            h: f for h, f in grouped.items() if is_project_folder(h)
        }
        if place.parent == "csv/" and place.bucket == stores.datalake_bucket:
            for project, found in grouped.items():
                if is_project_folder(project):
                    for source in {v.key.split("/")[2] for v in found if v.key.count("/") > 2}:
                        owners[glue_database_for(source)].add(project)

    # Glue databases of CSV sources, each owned by the one project that says so.
    databases: dict[str, list[str]] = {}
    for page in glue.get_paginator("get_databases").paginate():
        for database in page["DatabaseList"]:
            name = database["Name"]
            if not name.startswith(install_names().csv_database_prefix):
                continue
            tables = [
                t
                for p in glue.get_paginator("get_tables").paginate(DatabaseName=name)
                for t in p["TableList"]
            ]
            databases[name] = sorted(t["Name"] for t in tables)
            said = (database.get("Parameters") or {}).get("knoria_project")
            if said:
                owners[name].add(said)
            lake = f"s3://{stores.datalake_bucket}/csv/"
            for t in tables:
                location = t.get("StorageDescriptor", {}).get("Location", "")
                if location.startswith(lake):
                    owners[name].add(location[len(lake) :].split("/", 1)[0])
    database_projects: dict[str, str] = {}
    for name in databases:
        found_owners = owners.get(name, set())
        if len(found_owners) == 1:
            database_projects[name] = next(iter(found_owners))
        else:
            ambiguous.append(
                {
                    "what": "glue",
                    "where": name,
                    "why": "no project owns it" if not found_owners else "several projects",
                    "count": len(databases[name]),
                }
            )
    # A source's database is known by its records even once the database is gone.
    known = {d: next(iter(o)) for d, o in owners.items() if len(o) == 1}

    # Query results outside any project's folder, each given to the one project it read.
    remembered = {e.id: e for e in executions}
    results: dict[str, list[ObjectVersion]] = defaultdict(list)
    reasons: dict[str, list[ObjectVersion]] = defaultdict(list)
    for version in shared:
        execution = remembered.get(execution_of(version.key) or "")
        if execution is None:
            reasons["Athena no longer remembers the query"].append(version)
            continue
        read = projects_of(execution, known, stores.datalake_bucket)
        only = next(iter(read)) if len(read) == 1 else None
        if only is not None:
            results[only].append(version)
        elif not read:
            reasons["the query names no project's data"].append(version)
        elif None in read:
            reasons["the query names a database no project owns"].append(version)
        else:
            reasons["the query read several projects' data"].append(version)
    for why, found in reasons.items():
        counted = count(found)
        where = f"s3://{output.bucket}/{output.parent}" if output else ""
        ambiguous.append(
            {
                "what": "query results",
                "where": where,
                "why": why,
                "count": counted.versions + counted.markers,
                "bytes": counted.bytes,
            }
        )

    # Every project with data anywhere; those not active are the leftovers.
    seen = set(states) | set(database_projects.values()) | set(results)
    for grouped in folders.values():
        seen |= set(grouped)
    leftovers: list[Found] = []
    kept: dict[str, dict[str, Any]] = {}
    for project in sorted(seen):
        files: list[dict[str, Any]] = [
            {"bucket": bucket, "prefix": folder(parent, project), "versions": grouped[project]}
            for (bucket, parent), grouped in folders.items()
            if project in grouped
        ]
        if state_of(project) == "active":
            kept[project] = {
                "files": {
                    f"s3://{f['bucket']}/{f['prefix']}": _summary(f["versions"]) for f in files
                },
                "shared query results": _summary(results.get(project, [])),
                "databases": sorted(d for d, p in database_projects.items() if p == project),
                "records": len(items.get(f"PROJECT#{project}", [])),
            }
            continue
        leftovers.append(
            Found(
                project_id=project,
                state=state_of(project),
                files=files,
                results=results.get(project, []),
                databases={d: databases[d] for d, p in database_projects.items() if p == project},
                records=[
                    {"PK": i["PK"], "SK": i["SK"]} for i in items.get(f"PROJECT#{project}", [])
                ],
            )
        )

    return {
        "kind": MANIFEST_KIND,
        "version": 1,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "account": stores.account,
        "region": stores.region,
        "stores": asdict(stores),
        "query_output": {"bucket": output.bucket, "parent": output.parent} if output else None,
        "places": [{"bucket": p.bucket, "parent": p.parent} for p in places],
        "remembered_queries": len(remembered),
        "projects": [
            {
                "project_id": f.project_id,
                "state": f.state,
                "files": [
                    {
                        "bucket": x["bucket"],
                        "prefix": x["prefix"],
                        "versions": _versions(x["versions"]),
                    }
                    for x in f.files
                ],
                "results": _versions(f.results),
                "databases": f.databases,
                "records": f.records,
                "graph": f"urn:knoria:{f.project_id}:graph/",
            }
            for f in leftovers
        ],
        "ambiguous": ambiguous,
        "kept": kept,
    }


def _summary(versions: list[ObjectVersion]) -> dict[str, int]:
    counted = count(versions)
    return {"versions": counted.versions, "markers": counted.markers, "bytes": counted.bytes}


def _size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024  # type: ignore[assignment]
    return f"{n} B"


def render(manifest: dict[str, Any], manifest_path: str) -> str:
    """The dry-run report: what the listed deletion would remove, per project, and
    what is left alone. Names stores, folders and tables; holds no data."""
    lines = [
        "Knoria 삭제된 프로젝트 잔여 데이터 — DRY RUN (아무것도 지우지 않았습니다)",
        f"생성: {manifest['generated_at']}  계정: {manifest['account']}"
        f"  리전: {manifest['region']}",
        f"목록(삭제 입력): {manifest_path}",
        f"Athena가 기억하는 쿼리 수(workgroup {manifest['stores']['workgroup']}): "
        f"{manifest['remembered_queries']}",
        "",
        "== 확인한 곳 ==",
        *(
            f"  s3://{p['bucket']}/{p['parent']}<project-id>/ (모든 버전·삭제 마커)"
            for p in manifest["places"]
        ),
        "  s3 쿼리 결과 폴더 밖의 파일: Athena 기록의 쿼리가 읽은 CSV DB로 프로젝트를 정함",
        "  Glue knoria_* DB (소유: DB 파라미터, 테이블 위치 csv/<project>/, SOURCE# 레코드)",
        f"  DynamoDB {manifest['stores']['table']} 전체 (PROJECT#<id> 파티션, META 상태)",
        "",
        "== 삭제 대상: 활성 프로젝트가 아닌데 데이터가 남은 프로젝트 ==",
    ]
    total = Removed()
    for project in manifest["projects"]:
        lines.append(f"\n[{project['project_id']}] 상태: {project['state']}")
        for f in project["files"]:
            counted = count(_loaded(f["versions"]))
            total.versions += counted.versions
            total.markers += counted.markers
            total.bytes += counted.bytes
            lines.append(
                f"  s3://{f['bucket']}/{f['prefix']}: 버전 {counted.versions}개,"
                f" 삭제 마커 {counted.markers}개, {_size(counted.bytes)}"
                f" -> {len(f['versions'])}건 모두 영구 삭제"
            )
        if project["results"]:
            counted = count(_loaded(project["results"]))
            total.versions += counted.versions
            total.markers += counted.markers
            total.bytes += counted.bytes
            lines.append(
                f"  공유 쿼리 결과(프로젝트 폴더 이전): {counted.versions}개,"
                f" {_size(counted.bytes)} -> 삭제"
            )
        for database, tables in project["databases"].items():
            lines.append(f"  Glue {database}: 테이블 {len(tables)}개 {tables} -> 테이블과 DB 삭제")
        if project["records"]:
            kinds = Counter(r["SK"].split("#", 1)[0] for r in project["records"])
            lines.append(f"  DynamoDB 레코드 {len(project['records'])}개 {dict(kinds)} -> 삭제")
        else:
            lines.append("  DynamoDB 레코드 없음")
        lines.append(
            f"  그래프 {project['graph']}* -> graph loader가 DROP SILENT"
            " (VPC 안이라 읽기 전용으로 셀 수 없음)"
        )
    lines += [
        "",
        f"요약: 프로젝트 {len(manifest['projects'])}개, 객체 버전 {total.versions}개,"
        f" 삭제 마커 {total.markers}개, {_size(total.bytes)}",
        "",
        "== 모호함: 지우지 않음 ==",
    ]
    if not manifest["ambiguous"]:
        lines.append("  없음")
    for item in manifest["ambiguous"]:
        size = f", {_size(item['bytes'])}" if "bytes" in item else ""
        lines.append(f"  {item['what']} {item['where']}: {item['count']}개{size} — {item['why']}")
    lines += ["", "== 활성 프로젝트: 유지 (참고용 집계) =="]
    for project, kept in manifest["kept"].items():
        lines.append(f"  [{project}] 레코드 {kept['records']}개, Glue {kept['databases']}")
        for where, s in kept["files"].items():
            lines.append(
                f"    {where}: 버전 {s['versions']}개, 삭제 마커 {s['markers']}개,"
                f" {_size(s['bytes'])}"
            )
        s = kept["shared query results"]
        lines.append(f"    공유 쿼리 결과: {s['versions']}개, {_size(s['bytes'])}")
    return "\n".join(lines) + "\n"


@dataclass
class Deleter:
    """Deletes exactly what a manifest names; writes a line for each thing it did."""

    account: str
    s3: Any
    table: Any
    glue: Any
    write: Callable[[dict[str, Any]], None]
    drop_graphs: Callable[[str], None] | None = None

    def run(self, manifest: dict[str, Any]) -> None:
        if manifest.get("kind") != MANIFEST_KIND or manifest.get("version") != 1:
            raise ValueError("not a leftovers manifest")
        if manifest["account"] != self.account:
            raise ValueError(f"listed in {manifest['account']}, running in {self.account}")
        output = manifest.get("query_output")
        for project in manifest["projects"]:
            self.project(project, output)

    def _log(self, project: str, step: str, **what: Any) -> None:
        self.write({"at": datetime.now(UTC).isoformat(), "project": project, "step": step} | what)

    def project(self, listed: dict[str, Any], output: dict[str, str] | None) -> None:
        project = checked(listed["project_id"])
        meta = self.table.get_item(
            Key={"PK": f"PROJECT#{project}", "SK": "META"}, ConsistentRead=True
        ).get("Item")
        if meta_state(meta) == "active":
            self._log(project, "refused", why="the project is active")
            return
        if self.drop_graphs:
            self.drop_graphs(project)
            self._log(project, "graphs", graph=listed["graph"])
        if listed["results"]:
            if output is None:
                raise ValueError("query results listed without their folder")
            results = _loaded(listed["results"])
            for v in results:
                rest = v.key[len(output["parent"]) :]
                inside = "/" in rest and is_project_folder(rest.split("/", 1)[0])
                if not v.key.startswith(output["parent"]) or inside:
                    raise ValueError(f"not a shared query result: {v.key}")
            removed = S3Prefixes(output["bucket"], self.s3).delete_versions(results, Removed())
            self._log(project, "shared query results", bucket=output["bucket"], **removed.__dict__)
        for database, tables in listed["databases"].items():
            self.database(project, database, tables)
        for f in listed["files"]:
            prefix = f["prefix"]
            if not prefix.endswith(f"/{project}/") and prefix != f"{project}/":
                raise ValueError(f"{prefix} is not {project}'s folder")
            versions = _loaded(f["versions"])
            if any(not v.key.startswith(prefix) for v in versions):
                raise ValueError(f"a listed key is outside {prefix}")
            removed = S3Prefixes(f["bucket"], self.s3).delete_versions(versions, Removed())
            self._log(project, "files", bucket=f["bucket"], prefix=prefix, **removed.__dict__)
        keys = listed["records"]
        if any(k["PK"] != f"PROJECT#{project}" for k in keys):
            raise ValueError(f"a listed record is not {project}'s")
        delete_keys(self.table, keys)
        self._log(project, "records", count=len(keys))

    def database(self, project: str, database: str, tables: list[str]) -> None:
        missing = self.glue.exceptions.EntityNotFoundException
        for name in tables:
            with contextlib.suppress(missing):
                self.glue.delete_table(DatabaseName=database, Name=name)
        try:
            left = self.glue.get_tables(DatabaseName=database, MaxResults=1)["TableList"]
        except missing:
            self._log(project, "glue", database=database, tables=len(tables), database_gone=True)
            return
        if left:
            # A table made after the listing is not deleted, nor the database it is in.
            self._log(project, "glue", database=database, tables=len(tables), kept="new tables")
            return
        self.glue.delete_database(Name=database)
        self._log(project, "glue", database=database, tables=len(tables), database_dropped=True)


def load_manifest(path: str) -> dict[str, Any]:
    """The manifest a dry run wrote: the `.json` beside its `.txt` report, or itself."""
    if path.endswith(".txt"):
        path = path[: -len(".txt")] + ".json"
    with open(path, encoding="utf-8") as found:
        manifest: dict[str, Any] = json.load(found)
    return manifest
