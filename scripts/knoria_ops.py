"""Operator commands against the deployed stack, using the same code paths as the API.

    uv run python scripts/knoria_ops.py sources
    uv run python scripts/knoria_ops.py analyze <project_id> <source_id> [--wait] [--candidate]
    uv run python scripts/knoria_ops.py run <project_id> <run_id>
    uv run python scripts/knoria_ops.py republish <project_id> <run_id>
    uv run python scripts/knoria_ops.py ask <project_id> "<question>" ["<question>" ...]
    uv run python scripts/knoria_ops.py live-env   # env for a local API over deployed data
    uv run python scripts/knoria_ops.py evaluate <project_id> <cases.jsonl> [--out results.json]
        [--version <n>]
    uv run python scripts/knoria_ops.py probe <project_id> [--out r.json] [--version <n>]
    uv run python scripts/knoria_ops.py replay <report.json> [--version <n>] [--cases c.jsonl]
        [--out replay.json]
    uv run python scripts/knoria_ops.py versions <project_id>
    uv run python scripts/knoria_ops.py diff-versions <project_id> <a> <b>
    uv run python scripts/knoria_ops.py compare-versions <project_id> <active> <candidate>
    uv run python scripts/knoria_ops.py promote <project_id> <version> --reason "<why>"
        [--evaluation <key> ...] [--compare <active-key> <candidate-key>] [--by <who>]
        [--force]
    uv run python scripts/knoria_ops.py discard <project_id> <version> --reason "<why>"
    uv run python scripts/knoria_ops.py gold-sheet <questions.json|jsonl> --out <cases.jsonl>
    uv run python scripts/knoria_ops.py accept-proposal <project_id> <metric_id> [--by <who>]
    uv run python scripts/knoria_ops.py apply-edits <project_id> <edits.json> --title "<why>"
        [--by <who>] [--check]   # a person's edits (terms, joins ...), as the API applies them
    uv run python scripts/knoria_ops.py golden-capture <project_id>... --out <capture.jsonl>
    uv run python scripts/knoria_ops.py document <project_id> <file> [--by <sub>]
    uv run python scripts/knoria_ops.py csp-reports [--hours 24]   # read-only: Logs Insights
    uv run python scripts/knoria_ops.py cost [--days 7]   # read-only: questions' spend by day
    uv run python scripts/knoria_ops.py hold-conversations [--apply]  # counts; --apply writes
    uv run python scripts/knoria_ops.py index-pending [--apply]       # counts; --apply writes
    uv run python scripts/knoria_ops.py shadow-report [--hours 24] # read-only: plan beside phase 1
        [--since <iso>] [--gate <shape> --at-least 100]   # exit 1 when the gate is not met
    uv run python scripts/knoria_ops.py leftovers [--out docs/local/deletion-dryrun-<date>.txt]
    uv run python scripts/knoria_ops.py delete-leftovers --from <dry-run .txt|.json> [--confirm]

`leftovers` only reads: what projects that are not active left in each store, written
as a report (.txt) and the exact list the deletion takes (.json beside it), both under
a gitignored folder since they name the customer's files and tables.
`delete-leftovers --confirm` deletes exactly what that list names, nothing it does not.

replay compiles the QuerySpecs an evaluation (or probe) report kept with the deployed
code, over the knowledge version the report read (or --version), runs them read-only
within the question scan limit, and compares each with the recorded answer and the gold
run now: "same spec, different result" is what changed since the report. A report that
kept no gold SQL takes it from --cases.

A candidate (analyze --candidate) is published beside the active version: questions keep
the active one while evaluate/probe --version read the candidate. promote makes it active
and keeps the version it replaced, which promoting again rolls back to; it refuses when a
version was published since the candidate was made (republish its run first), unless
--force. discard marks it discarded; its files stay. compare-versions scores the active
version's evaluation and the candidate's under one condition (the paths both ran for
every case, Ontop among them: it serves a candidate's mapping too), each answer judged by
the comparison by type (match_v2) where its report read it so, from report files or
their S3 keys; promote --compare keeps that comparison, its condition included, in the
promotion record.

An evaluation case is one JSON line: {"id", "question", "gold_sql", "gold_by", "as_of",
"tags", "notes"} (docs/EVALUATION.md). A case without gold_sql is listed, not scored.

Settings are read from the deployed API function's environment, so the script acts
on exactly what the API sees. Runs with the operator's AWS credentials (AWS_PROFILE).
"""

import argparse
import json
import os
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import boto3
from botocore.config import Config

if TYPE_CHECKING:
    from knoria_api.knowledge_store import KnowledgeVersion


def deployed_function(prefix: str) -> str:
    resources = boto3.client("cloudformation").describe_stack_resources(StackName="Knoria-App")
    function: str
    [function] = [
        r["PhysicalResourceId"]
        for r in resources["StackResources"]
        if r["ResourceType"] == "AWS::Lambda::Function"
        and r["LogicalResourceId"].startswith(prefix)
    ]
    return function


def invoke(function: str, payload: dict[str, Any]) -> dict[str, Any]:
    # A synchronous run lasts up to the worker's 15 minutes; a retry would start it again.
    config = Config(read_timeout=900, retries={"total_max_attempts": 1})
    response = boto3.client("lambda", config=config).invoke(
        FunctionName=function, Payload=json.dumps(payload).encode()
    )
    body: dict[str, Any] = json.loads(response["Payload"].read())
    if "FunctionError" in response:
        sys.exit(f"{function} failed: {body}")
    return body


def warehouse_copy(args: argparse.Namespace, settings: Any) -> int:
    """A customer's warehouse copied once into our account, one step a run (PLAN:
    docs/local/warehouse-copy): the manifest (every object, listed with their session),
    the copy (batches of the manifest in parallel, resumable), our catalog, the
    verification (objects and bytes, then rows per partition, source against copy: any
    difference stops), the new project, and the delete. Returns the exit code."""
    worker = deployed_function("AnalysisWorker")
    ids = {"project_id": args.project, "source_id": args.source, "import_id": args.import_id}
    if args.step in ("manifest", "catalog", "connect", "delete"):
        action = {"manifest": "copy_manifest", "catalog": "copy_catalog",
                  "connect": "copy_connect", "delete": "copy_delete"}[args.step]  # fmt: skip
        payload = {**ids, "name": args.name} if args.step == "connect" else ids
        done = invoke(worker, {"action": action, **payload})
        print(json.dumps(done, ensure_ascii=False))
        return 1 if "failed" in done or done.get("refused") else 0
    manifest = _manifest(settings.copies_bucket, args.import_id)
    if args.step == "run":
        return _copy_run(worker, ids, manifest, args)
    return _copy_verify(worker, manifest, args, settings.copies_bucket)


def _manifest(bucket: str, import_id: str) -> list[dict[str, Any]]:
    body = boto3.client("s3").get_object(Bucket=bucket, Key=f"{import_id}/manifest.jsonl")
    return [json.loads(line) for line in body["Body"].read().decode().splitlines() if line]


# A copy batch sized by the throughput measured so far, to run about BATCH_SECONDS (well
# under the worker's 15 minutes); the first one FIRST_BATCH, every one within the clamp.
FIRST_BATCH = 1024**3
BATCH_CLAMP = (256 * 1024**2, 32 * 1024**3)
MEASURED = 64 * 1024**2  # bytes copied in a batch for its throughput to count


def _copy_run(
    worker: str, ids: dict[str, Any], manifest: list[dict[str, Any]], args: argparse.Namespace
) -> int:
    """The manifest copied in batches, --workers at a time, each invoked asynchronously; a
    batch's size is the throughput measured so far (bytes copied a second, a batch) times
    --batch-seconds, and --batch-objects at most (each object is requests of its own, and
    the batch's list is the async invocation's payload). A batch whose run failed is said
    and copied again by the next run (what is done is skipped). Each batch's duration is
    logged."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    lock = threading.Lock()
    left = [{k: obj[k] for k in ("bucket", "key", "size", "etag")} for obj in manifest]
    left.reverse()  # taken from the end, in the manifest's order
    rates: list[float] = []
    outcomes: dict[str, int] = {}
    totals = {"bytes": 0, "batches": 0}

    def target() -> int:
        if not rates:
            return FIRST_BATCH
        rate = sorted(rates)[len(rates) // 2]  # the median: one slow or fast batch moves it not
        return int(min(max(rate * args.batch_seconds, BATCH_CLAMP[0]), BATCH_CLAMP[1]))

    def take() -> list[dict[str, Any]]:
        with lock:
            limit, size = target(), 0
            batch: list[dict[str, Any]] = []
            while left and len(batch) < args.batch_objects:
                if batch and size + left[-1]["size"] > limit:
                    break
                batch.append(left.pop())
                size += batch[-1]["size"]
            return batch

    def one(batch: list[dict[str, Any]]) -> list[dict[str, Any]]:
        try:
            done = invoke_async(worker, {"action": "copy_objects", **ids, "objects": batch})
        except SystemExit as error:  # the worker raised: the batch as failed
            return [{"key": o["key"], "size": o["size"], "outcome": "failed",
                     "reason": str(error)[:200]} for o in batch]  # fmt: skip
        results: list[dict[str, Any]] = done.get("objects", [])
        return results

    def run() -> None:
        while batch := take():
            began = time.monotonic()
            results = one(batch)
            seconds = time.monotonic() - began
            copied = sum(r["size"] for r in results if r["outcome"] == "copied")
            with lock:
                if copied >= MEASURED:
                    rates.append(copied / seconds)
                for r in results:
                    outcomes[r["outcome"]] = outcomes.get(r["outcome"], 0) + 1
                    totals["bytes"] += r["size"] if r["outcome"] != "failed" else 0
                totals["batches"] += 1
                n = totals["batches"]
                line = {"batch": n, "objects": len(batch), "bytes": sum(o["size"] for o in batch),
                        "copied": copied, "seconds": round(seconds, 1)}  # fmt: skip
                if args.log:
                    with open(args.log, "a", encoding="utf-8") as log:
                        log.write(json.dumps({**line, "results": results}) + "\n")
                print(f"{json.dumps(line)} {outcomes}", flush=True)

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for running in [pool.submit(run) for _ in range(args.workers)]:
            running.result()
    total = sum(o["size"] for o in manifest)
    print(f"objects {len(manifest)}, bytes {totals['bytes']}/{total}, {outcomes}")
    return 1 if outcomes.get("failed") else 0


def _copy_verify(
    worker: str, manifest: list[dict[str, Any]], args: argparse.Namespace, bucket: str
) -> int:
    """The copy against the source: each table's objects and bytes (the manifest against
    our bucket), then its rows per partition (Athena on each side). Any difference: 1."""
    from knoria_core.sources.warehouse_copy import copy_key

    listed: dict[str, int] = {}
    pages = boto3.client("s3").get_paginator("list_objects_v2")
    for page in pages.paginate(Bucket=bucket, Prefix=f"{args.import_id}/"):
        for o in page.get("Contents", []):
            listed[o["Key"]] = o["Size"]
    missing = [
        o
        for o in manifest
        if listed.get(copy_key(args.import_id, o["bucket"], o["key"])) != o["size"]
    ]
    total = sum(o["size"] for o in manifest)
    print(f"objects {len(manifest)}, bytes {total}; not copied whole: {len(missing)}")
    if missing:
        return 1
    cap = int(args.max_gb * 1024**3)
    source = invoke_async(worker, {"action": "copy_counts", "project_id": args.project,
                             "source_id": args.source, "max_scanned_bytes": cap})  # fmt: skip
    copy = invoke_async(worker, {"action": "copy_counts", "project_id": args.copy_project,
                           "source_id": args.copy_source, "max_scanned_bytes": cap})  # fmt: skip
    differ = differing(source["counts"], copy["counts"])
    rows = sum(n for c in source["counts"].values() if "failed" not in c for n in c.values())
    print(f"tables {len(source['counts'])}, rows {rows}, differ or unverified {len(differ)}; "
          f"scanned {source['scanned_bytes']} + {copy['scanned_bytes']}")  # fmt: skip
    if args.out:  # local: it names tables and partitions
        with open(args.out, "w", encoding="utf-8") as kept:
            json.dump({"source": source, "copy": copy, "differ": differ}, kept, indent=1)
    names = sorted(set(source["counts"]) | set(copy["counts"]))
    for line in count_differences(source["counts"], copy["counts"], names, differ):
        print(line)
    return 1 if differ else 0


def differing(source: dict[str, dict[str, Any]], copy: dict[str, dict[str, Any]]) -> list[str]:
    """The tables whose counts differ, or are not counted on a side: one failed on both
    sides, the same way, is no match (2026-10-06: both stopped at the scan cap, equal)."""
    return sorted(
        t
        for t in set(source) | set(copy)
        if source.get(t) != copy.get(t)
        or "failed" in source.get(t, {})
        or "failed" in copy.get(t, {})
    )


def count_differences(
    source: dict[str, dict[str, Any]],
    copy: dict[str, dict[str, Any]],
    names: list[str],
    differ: list[str],
) -> list[str]:
    """Each differing or unverified table said by its index in `names` (no name on the
    screen): a side that failed, or its partitions missing on a side, differing, and the
    rows apart."""

    def side(counts: dict[str, Any] | None) -> str:
        if counts is None:
            return "absent"
        if "failed" in counts:
            return "failed (its reason in --out)"
        return f"{len(counts)} partitions"

    lines = []
    for name in differ:
        theirs, ours = source.get(name), copy.get(name)
        said = f"t{names.index(name) + 1:02d}: source {side(theirs)}, copy {side(ours)}"
        if theirs and ours and "failed" not in theirs and "failed" not in ours:
            only = len(set(theirs) ^ set(ours))
            apart = sum(1 for k in set(theirs) & set(ours) if theirs[k] != ours[k])
            rows = sum(ours.values()) - sum(theirs.values())
            said += f"; partitions on one side {only}, counted apart {apart}, rows {rows:+d}"
        lines.append(said)
    return lines


# What an asynchronous invocation may carry (Lambda's limit is 256 KB), and how long it is
# waited for: the worker's 15 minutes, its queue, and a margin.
ASYNC_PAYLOAD = 250_000
ASYNC_WAIT = 1500


def invoke_async(function: str, payload: dict[str, Any], *, poll: float = 10.0) -> dict[str, Any]:
    """The worker run as invoke does, without holding a connection open while it runs: an
    asynchronous invocation, its result kept by the worker under ops-results/ and polled
    for (2026-10-06: a 10-minute synchronous response was lost with the worker done)."""
    import uuid

    from knoria_api.artifacts import S3ArtifactStore

    key = f"ops-results/{datetime.now(UTC):%Y%m%d%H%M%S}-{uuid.uuid4().hex[:8]}.json"
    body = json.dumps({**payload, "result_key": key}).encode()
    if len(body) > ASYNC_PAYLOAD:  # too large to queue: run synchronously, as before
        print(f"{len(body)} bytes: over {ASYNC_PAYLOAD}, invoked synchronously", file=sys.stderr)
        return invoke(function, payload)
    lambdas = boto3.client("lambda")
    # Where the invoked function keeps it: its own bucket, read from its configuration (no
    # Settings here: a command may run before load_deployed_settings, 2026-10-06).
    config = lambdas.get_function_configuration(FunctionName=function)
    store = S3ArtifactStore(config["Environment"]["Variables"]["KNORIA_ARTIFACT_BUCKET"])
    lambdas.invoke(FunctionName=function, InvocationType="Event", Payload=body)
    waited = 0.0
    while waited < ASYNC_WAIT:
        time.sleep(poll)
        waited += poll
        try:
            kept: dict[str, Any] = json.loads(store.get_json(key))
        except Exception as error:
            if getattr(error, "response", {}).get("Error", {}).get("Code") in ("NoSuchKey", "404"):
                continue  # not done yet
            raise
        store.delete(key)
        if kept.get("raised"):
            sys.exit(f"{function} failed: {kept['failed']}")
        return kept
    sys.exit(f"{function}: no result under {key} after {ASYNC_WAIT}s")


def lost_in_candidate(project_id: str, active: int, candidate: int, settings: Any) -> int:
    """Read only: the person edits of version `active` that `candidate` lost, each named;
    1 if any (a re-analysis that dropped a person's ruling is not handed off)."""
    from knoria_api.artifacts import S3ArtifactStore
    from knoria_api.knowledge_store import DynamoKnowledgeRepository, find_version, load_snapshot
    from knoria_core.knowledge.edit import lost_edits

    repo = DynamoKnowledgeRepository(settings.table_name)
    store = S3ArtifactStore(settings.artifact_bucket)
    snapshots = []
    for number in (active, candidate):
        version = find_version(repo, project_id, number)
        if version is None:
            print(f"v{number} of {project_id} is not found")
            return 1
        snapshots.append(load_snapshot(store, version))
    lost = lost_edits(snapshots[0], snapshots[1])
    print(f"edits v{active} {len(snapshots[0].edits)}, lost in v{candidate} {len(lost)}")
    for said in lost:
        print(f"  LOST {said}")
    return 1 if lost else 0


def write_report(path: str, report: object, command: str) -> None:
    """A report kept whole or not at all: what the worker returned is a report (its cases),
    written beside its place and renamed into it. Otherwise the run fails, saying so, and
    no file is left that could be read as a run (2026-10-01: a run ended without one)."""
    if not isinstance(report, dict) or not isinstance(report.get("cases"), list):
        sys.exit(f"{command}: the worker returned no report: {str(report)[:300]}")
    partial = f"{path}.partial"
    with open(partial, "w", encoding="utf-8") as out:
        json.dump(report, out, ensure_ascii=False, indent=1)
    os.replace(partial, path)


def load_deployed_settings() -> None:
    function = deployed_function("ApiFunction")
    env = boto3.client("lambda").get_function_configuration(FunctionName=function)["Environment"][
        "Variables"
    ]
    os.environ.update({k: v for k, v in env.items() if k.startswith("KNORIA_")})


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


def _mark(value: object) -> str:
    return "-" if value is None else ("=" if value else "X")


def independence_lines(report: dict[str, Any]) -> list[str]:
    """Each path's EX by the comparison by type, and the cascade's, with its Wilson
    interval and, beside it, the same by who wrote each case's gold (an empty gold_by: the
    builder's)."""
    from knoria_core.stats import wilson

    scored = [c for c in report["cases"] if c.get("status") not in ("no_gold", "gold_failed")]
    levels = list(dict.fromkeys(c.get("gold_by") or "builder" for c in scored))

    def on(path: str) -> Callable[[dict[str, Any]], bool | None]:
        def matched(c: dict[str, Any]) -> bool | None:
            found = (
                c.get("match_v2") if path == "queryspec" else (c.get(path) or {}).get("match_v2")
            )
            return None if found is None else bool(found)

        return matched

    # The cascade's, as the worker worked it out again from each case (cascade_v2).
    cascades = report.get("cascade_v2") or {}

    def cascade(c: dict[str, Any]) -> bool | None:
        return cascades.get(c.get("id", ""))

    lines = []
    for name, matched in (
        ("QuerySpec", on("queryspec")),
        ("Ontop", on("ontop")),
        ("Direct", on("direct")),
        ("Cascade", cascade),
    ):
        if all(matched(c) is None for c in scored):
            continue
        hits = sum(bool(matched(c)) for c in scored)
        low, high = wilson(hits, len(scored))
        parts = []
        for level in levels:
            mine = [c for c in scored if (c.get("gold_by") or "builder") == level]
            parts.append(f"{level} {sum(bool(matched(c)) for c in mine)}/{len(mine)}")
        lines.append(
            f"v2 {name} EX {hits}/{len(scored)} (95% {low:.0%}-{high:.0%}): {', '.join(parts)}"
        )
    return lines


def version_line(v: KnowledgeVersion, status: str) -> str:
    """A knowledge version as `versions` lists it, with its last decision when it has one."""
    last = v.decisions[-1] if v.decisions else None
    said = f"  {last.action} by {last.by} {last.at:%Y-%m-%d %H:%M}: {last.reason}" if last else ""
    base = f"v{v.base_version}" if v.base_version else "-"
    return (
        f"v{v.version:<4} {status:<9} {v.created_at:%Y-%m-%d %H:%M}"
        f"  from {base:<5} {v.origin:<36} tables {v.tables} joins {v.joins}"
        f" metrics {v.valid_metrics}/{v.metrics}{said}"
    )


def shadow_entries(lines: list[str]) -> list[dict[str, Any]]:
    """The plan shadow's log lines (query/plan/shadow.py) as their JSON, others dropped."""
    found = []
    for raw in lines:
        try:
            message = json.loads(raw).get("message", "")
        except ValueError:
            message = raw
        if isinstance(message, str) and message.startswith("plan.shadow "):
            found.append(json.loads(message.removeprefix("plan.shadow ")))
    return found


def crash_records(entries: list[dict[str, Any]], questions: Iterable[Any]) -> list[str]:
    """Each plan.crash line's spec_hash beside the stored question whose answer keeps its
    record (Answer.plan_crash: the spec compiled, the exception, the plan's frames), to
    reproduce it: ids and hashes only, the spec stays where it is stored."""
    crashed = sorted({e["spec_hash"] for e in entries if e.get("plan_code") == "plan.crash"})
    kept: dict[str, list[str]] = {}
    for q in questions:
        record = q.answer.plan_crash if q.answer is not None else None
        if record is not None and record.spec_hash in crashed:
            kept.setdefault(record.spec_hash, []).append(f"{q.project_id}/{q.id}")
    return [
        f"crash {h}: "
        + (
            ", ".join(kept[h])
            if h in kept
            else "no stored record (answered before records were kept)"
        )
        for h in crashed
    ]


def shadow_summary(entries: list[dict[str, Any]]) -> list[str]:
    """What the plan did beside phase 1, once per spec (its latest line): by shape, the
    same SQL or another; and what it did not plan, refused or crashed on."""
    latest = {e["spec_hash"]: e for e in entries}
    lines = [f"specs {len(latest)} (lines {len(entries)})"]
    planned: dict[str, dict[str, int]] = {}
    missed: dict[str, int] = {}
    for e in latest.values():
        code = e.get("plan_code")
        if code == "plan.unplanned":
            key = f"unplanned {e.get('plan_field')}"
        elif code == "plan.crash":
            key = f"crash {e.get('plan_error')}"
        elif code:
            key = f"refused {code}"
        else:
            shape = "+".join(e.get("shapes") or ["?"])
            kind = "same SQL" if e.get("sql_equal") else "other SQL"
            planned.setdefault(shape, {}).setdefault(kind, 0)
            planned[shape][kind] += 1
            continue
        missed[key] = missed.get(key, 0) + 1
    for shape, kinds in sorted(planned.items()):
        lines.append(f"  {shape}: " + ", ".join(f"{n} {k}" for k, n in sorted(kinds.items())))
    for key, n in sorted(missed.items(), key=lambda x: -x[1]):
        lines.append(f"  {key}: {n}")
    return lines


def shadow_gate(entries: list[dict[str, Any]], shape: str, at_least: int) -> tuple[list[str], bool]:
    """Whether the shadow says a shape may be switched (e5's precondition): at least
    `at_least` specs the plan planned as the shape alone, and no spec of any shape the plan
    crashed on (a PlanBug or another exception: its shape is not known, so none may stand).
    Its refusal codes are listed, for the flip request to say.

    The threshold (d5, 2026-10-03): 100 specs of the shape on the deployed build that
    carries the plan code to be switched. A shape of fewer than 100 distinct stored specs
    anywhere (live, pins, post-check reports) has every one of them replayed through the
    deployed worker instead (knoria_ops replay), and that count is its n. With none
    failing, the failure rate is below 3/n at 95% (the rule of three), said beside it."""
    latest = {e["spec_hash"]: e for e in entries}
    planned = sum(
        1 for e in latest.values() if not e.get("plan_code") and e.get("shapes") == [shape]
    )
    crashed = Counter(
        e.get("plan_error") or "?" for e in latest.values() if e.get("plan_code") == "plan.crash"
    )
    refused = Counter(
        e["plan_code"]
        for e in latest.values()
        if e.get("plan_code") and e.get("plan_code") != "plan.crash"
    )
    ok = planned >= at_least and not crashed
    bound = f"; failure rate below {3 / planned:.1%} at 95%" if planned and not crashed else ""
    lines = [
        f"{shape}: {planned} specs planned as it alone (at least {at_least}){bound}",
        f"crashed (PlanBug or other, any shape): {sum(crashed.values())}"
        + "".join(f"; {k} {n}" for k, n in sorted(crashed.items())),
        "refused: " + (", ".join(f"{k} {n}" for k, n in sorted(refused.items())) or "-"),
        f"gate {shape}: " + ("met" if ok else "not met"),
    ]
    return lines, ok


def billing_lines(report: dict[str, Any]) -> str:
    """An evaluation's answer costs, unknown where an old report kept no meter. Gold
    and pin measurements are not answer runs; the existing scanned line keeps gold apart."""
    from knoria_api.evaluation import billing_summary

    costs = billing_summary(report["cases"])

    def said(total: dict[str, Any]) -> str:
        if total["billed_bytes"] is None:
            return (
                f"unknown (known {total['known_bytes'] / 1e9:.3f} GB, "
                f"{total['unknown_runs']} unmetered runs)"
            )
        return f"{total['billed_bytes'] / 1e9:.3f} GB"

    lines = [f"Billed: total {said(costs['total'])} (answer paths; excludes gold and pins)"]
    for path, total in costs["by_path"].items():
        scans = sum(
            (
                case.get("answer_scanned_bytes", 0)
                if path == "queryspec"
                else (case.get(path) or {}).get("scanned_bytes", 0)
            )
            for case in report["cases"]
        )
        lines.append(f"  {path}: billed {said(total)}, scanned {scans / 1e9:.3f} GB")
    lines.append("Costliest cases (all evaluated paths, complete meters only):")
    for case in costs["costliest"]:
        lines.append(f"  {case['id']}: {case['billed_bytes'] / 1e9:.3f} GB")
    if not costs["costliest"]:
        lines.append("  none with a complete meter")
    if costs["incomplete_cases"]:
        lines.append(f"  {costs['incomplete_cases']} case(s) with unknown cost left unranked")
    return "\n".join(lines)


def replay_lines(report: dict[str, Any]) -> str:
    """A replay per case: spec hash, SQL and result as recorded (= same, X differs, -
    unknown), the gold now, and what it scanned."""
    lines = ["spec sql result gold pin | id                         status          bytes"]
    for case in report["cases"]:
        scanned = case["answer_scanned_bytes"] + case["gold_scanned_bytes"]
        marks = [_mark(case[k]) for k in ("same_spec", "same_sql", "same_result")]
        gold = "-" if case["match"] is None else ("O" if case["match"] else "X")
        pin = "P" if case.get("pinned") else "-"
        lines.append(
            f"  {marks[0]}   {marks[1]}    {marks[2]}     {gold}   {pin}  | {case['id']:<26} "
            f"{case['status']:<15} {scanned / 1e6:>9.1f} MB {case['message'][:60]}"
        )
    scanned = report["scanned_bytes"]
    if report.get("unpinned_cases"):
        lines.append(
            f"{report['unpinned_cases']} case(s) kept no pins: read on today's clock, "
            "so a different result may be the data, not the code"
        )
    lines.append(
        f"regressions (pinned, same spec, other SQL or result): {report.get('regressions', 0)}"
    )
    lines.append(
        f"same spec, different result: {report['same_spec_different_result']}"
        f" of {len(report['cases'])}"
        f" (knowledge v{report['knowledge_version']}, {report.get('key', '')})"
    )
    lines.append(
        f"Scanned: answers {scanned['answer'] / 1e9:.3f} GB, gold {scanned['gold'] / 1e9:.3f} GB"
    )
    return "\n".join(lines)


def ignored(path: str) -> None:
    """The listing names the customer's files and tables: never where git would take it."""
    if subprocess.run(["git", "check-ignore", "-q", path], check=False).returncode != 0:
        sys.exit(f"{path} is not ignored by git: write it under docs/local/")


def leftover_command(args: argparse.Namespace) -> None:
    from knoria_api import lambdas
    from knoria_api.leftovers import Deleter, Stores, discover, load_manifest, render
    from knoria_api.project_deletion import Place, athena_executions, project_places, split_s3
    from knoria_api.settings import get_settings

    settings = get_settings()
    account = boto3.client("sts").get_caller_identity()["Account"]
    table = boto3.resource("dynamodb").Table(settings.table_name)

    if args.command == "leftovers":
        stores = Stores(
            account=account,
            region=boto3.session.Session().region_name or "",
            table=settings.table_name,
            artifact_bucket=settings.artifact_bucket,
            document_bucket=settings.document_bucket,
            datalake_bucket=settings.datalake_bucket,
            csv_query_output=settings.csv_query_output,
            workgroup=settings.csv_workgroup,
        )
        output = Place(*split_s3(settings.csv_query_output)) if settings.csv_query_output else None
        manifest = discover(
            stores,
            project_places(
                settings.artifact_bucket,
                settings.document_bucket,
                settings.datalake_bucket,
                settings.csv_query_output,
            ),
            output,
            boto3.client("s3"),
            table,
            boto3.client("glue"),
            athena_executions(settings.csv_workgroup),
        )
        listing = args.out.removesuffix(".txt") + ".json"
        for path in (args.out, listing):
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            ignored(path)
        with open(listing, "w", encoding="utf-8") as out:
            json.dump(manifest, out, ensure_ascii=False, indent=1)
        report = render(manifest, listing)
        with open(args.out, "w", encoding="utf-8") as out:
            out.write(report)
        print(report)
        print(f"report -> {args.out}\nlist   -> {listing}")
        return

    manifest = load_manifest(args.listed)
    print(render(manifest, args.listed))
    if not args.confirm:
        sys.exit("nothing deleted: run again with --confirm to delete exactly the list above")
    ignored(args.log)
    os.makedirs(os.path.dirname(args.log) or ".", exist_ok=True)
    graph = settings.graph_loader_function_name
    with open(args.log, "a", encoding="utf-8") as log:

        def write(line: dict[str, Any]) -> None:
            log.write(json.dumps(line, ensure_ascii=False) + "\n")
            log.flush()
            print(line)

        Deleter(
            account,
            boto3.client("s3"),
            table,
            boto3.client("glue"),
            write,
            drop_graphs=(
                (lambda p: lambdas.call(graph, {"project_id": p, "drop": []}, read_timeout=300))
                if graph
                else None
            ),
        ).run(manifest)
    print(f"log -> {args.log}")


def scan_all(table: Any, **scan: Any) -> list[dict[str, Any]]:
    """Every item a DynamoDB scan returns, page after page: one call reads one page (up to
    1 MB), and a table grown past it holds items no single page lists."""
    items: list[dict[str, Any]] = []
    while True:
        page = table.scan(**scan)
        items += page["Items"]
        if "LastEvaluatedKey" not in page:
            return items
        scan = {**scan, "ExclusiveStartKey": page["LastEvaluatedKey"]}


def deployed_log_group(prefix: str) -> str:
    resources = boto3.client("cloudformation").describe_stack_resources(StackName="Knoria-App")
    group: str
    [group] = [
        r["PhysicalResourceId"]
        for r in resources["StackResources"]
        if r["ResourceType"] == "AWS::Logs::LogGroup" and r["LogicalResourceId"].startswith(prefix)
    ]
    return group


def insights(group: str, query: str, hours: float) -> list[dict[str, str]]:
    """Rows of a Logs Insights query over the last `hours`: it reads, it writes nothing."""
    logs = boto3.client("logs")
    end = int(time.time())
    started = logs.start_query(
        logGroupName=group, startTime=end - int(hours * 3600), endTime=end, queryString=query
    )
    while True:
        result = logs.get_query_results(queryId=started["queryId"])
        if result["status"] not in {"Scheduled", "Running"}:
            break
        time.sleep(1)
    if result["status"] != "Complete":
        sys.exit(f"Logs Insights query {result['status']}")
    return [{f["field"]: f["value"] for f in row} for row in result["results"]]


def main() -> None:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("sources")
    analyze = commands.add_parser("analyze")
    analyze.add_argument("project_id")
    analyze.add_argument("source_id")
    analyze.add_argument("--wait", action="store_true")
    analyze.add_argument(
        "--candidate", action="store_true", help="publish without making it active"
    )
    run = commands.add_parser("run")
    run.add_argument("project_id")
    run.add_argument("run_id")
    probe = commands.add_parser(
        "scope-probe",
        help="whether the engine holds a scope: a session held to INSIDE reads it, and OUTSIDE",
    )
    probe.add_argument("project_id")
    probe.add_argument("source_id")
    probe.add_argument("inside", help="database.table the session may read")
    probe.add_argument("outside", help="database.table it may not")
    probe.add_argument(
        "--partition",
        metavar="KEY=VALUE",
        action="append",
        default=[],
        help="read INSIDE's partition named by its values too (glue:GetPartition)",
    )
    republish = commands.add_parser("republish")
    republish.add_argument("project_id")
    republish.add_argument("run_id")
    ask = commands.add_parser("ask")
    ask.add_argument("project_id")
    ask.add_argument("questions", nargs="+")
    document = commands.add_parser("document")
    document.add_argument("project_id")
    document.add_argument("file")
    document.add_argument("--by", default="ops")
    commands.add_parser("live-env")
    sheet = commands.add_parser("gold-sheet")
    sheet.add_argument("questions")
    sheet.add_argument("--out", required=True)
    evaluate = commands.add_parser("evaluate")
    evaluate.add_argument("project_id")
    evaluate.add_argument("cases")
    evaluate.add_argument("--out")
    evaluate.add_argument("--version", type=int, help="a knowledge version (default: active)")
    evaluate.add_argument(
        "--today", help="the day every case is asked on (YYYY-MM-DD), unless it names its own as_of"
    )
    evaluate.add_argument(
        "--split",
        choices=["on", "off"],
        help="split compound questions in parts for this run (default: the deployed setting)",
    )
    evaluate.add_argument(
        "--model", help="the model the questions are asked with, one of the choices (default)"
    )
    probing = commands.add_parser("probe")
    probing.add_argument("project_id")
    probing.add_argument("--out")
    probing.add_argument("--version", type=int, help="a knowledge version (default: active)")
    probing.add_argument("--reuse", help="a report whose questions are asked again")
    golden = commands.add_parser("golden-capture")
    golden.add_argument("projects", nargs="+")
    golden.add_argument("--out", required=True)
    accept = commands.add_parser("accept-proposal")
    accept.add_argument("project_id")
    accept.add_argument("metric")
    accept.add_argument("--by", default="ops")
    applying = commands.add_parser("apply-edits")
    applying.add_argument("project_id")
    applying.add_argument("edits", help='JSON: {"changes": [...]} or {"edit": {...}}')
    applying.add_argument("--title", required=True, help="the change set's title: why")
    applying.add_argument("--by", default="ops")
    applying.add_argument(
        "--check", action="store_true", help="applied to the active version in memory only"
    )
    leftovers = commands.add_parser("leftovers")
    leftovers.add_argument(
        "--out", default=time.strftime("docs/local/deletion-dryrun-%Y-%m-%d.txt")
    )
    delete_leftovers = commands.add_parser("delete-leftovers")
    delete_leftovers.add_argument("--from", dest="listed", required=True)
    delete_leftovers.add_argument("--confirm", action="store_true")
    delete_leftovers.add_argument(
        "--log", default=time.strftime("docs/local/deletion-log-%Y%m%dT%H%M%S.jsonl")
    )
    passed = commands.add_parser("fallthroughs")
    passed.add_argument("project_id")
    passed.add_argument("--merge", action="store_true", help="gather shape names with the model")
    for name in ("promote", "discard"):
        decide = commands.add_parser(name)
        decide.add_argument("project_id")
        decide.add_argument("version", type=int)
        decide.add_argument("--reason", required=True)
        decide.add_argument("--by", default="ops")
        decide.add_argument(
            "--evaluation", action="append", default=[], help="an evaluation or probe report key"
        )
        if name == "discard":
            decide.add_argument(
                "--measurement-defect",
                action="store_true",
                help="its measurements (sizes, bounds) were wrong: drop its scan-floor samples",
            )
        if name == "promote":
            decide.add_argument(
                "--force", action="store_true", help="drop versions published since it was made"
            )
            decide.add_argument(
                "--compare",
                nargs=2,
                metavar=("ACTIVE_KEY", "CANDIDATE_KEY"),
                help="the two evaluations' S3 keys, compared and kept with the promotion",
            )
            decide.add_argument(
                "--other-days",
                action="store_true",
                help="the compared runs were asked on different days (kept with the decision)",
            )
            decide.add_argument(
                "--other-builds",
                action="store_true",
                help="the compared runs ran on different builds (kept with the decision)",
            )
    counting = commands.add_parser(
        "inventory", help="a source's objects and bytes in S3, per table (read only)"
    )
    counting.add_argument("project_id")
    counting.add_argument("source_id")
    counting.add_argument("--out", required=True, help="a JSON file (local: it names tables)")
    copying = commands.add_parser(
        "warehouse-copy", help="a customer's warehouse copied once into our account"
    )
    copying.add_argument(
        "step", choices=["manifest", "run", "catalog", "verify", "connect", "delete"]
    )
    copying.add_argument("import_id", help="the import's id (its prefix and kcopy_ database)")
    copying.add_argument("--project", help="the copied project (manifest, run, catalog, verify)")
    copying.add_argument("--source", help="the copied source (manifest, run, catalog, verify)")
    copying.add_argument("--copy-project", help="the copy's project (verify)")
    copying.add_argument("--copy-source", help="the copy's source (verify)")
    copying.add_argument("--name", help="the new project's name (connect)")
    copying.add_argument("--workers", type=int, default=8)
    copying.add_argument(
        "--batch-seconds", type=float, default=240.0, help="how long a copy batch is sized to run"
    )
    copying.add_argument(
        "--batch-objects", type=int, default=1000, help="the most objects a copy batch holds"
    )
    copying.add_argument("--max-gb", type=float, default=50.0, help="a count query's scan cap")
    copying.add_argument("--log", help="a local JSON lines file of what each batch did")
    copying.add_argument("--out", help="verify: a local JSON file of both sides' counts")

    carried = commands.add_parser(
        "carried", help="the person edits of the active version a candidate lost (exit 1)"
    )
    carried.add_argument("project_id")
    carried.add_argument("active", type=int)
    carried.add_argument("candidate", type=int)
    comparing = commands.add_parser("compare-versions")
    comparing.add_argument(
        "--other-days", action="store_true", help="compare runs asked on different days"
    )
    comparing.add_argument(
        "--other-builds", action="store_true", help="compare runs of different builds"
    )
    comparing.add_argument("project_id")
    comparing.add_argument("active_report", help="a report file, or its S3 key")
    comparing.add_argument("candidate_report", help="a report file, or its S3 key")
    replaying = commands.add_parser("replay")
    replaying.add_argument("report")
    replaying.add_argument("--version", type=int, help="default: the version the report read")
    replaying.add_argument("--cases", help="the cases' gold SQL, for a report without it")
    replaying.add_argument("--out")
    listing = commands.add_parser("versions")
    listing.add_argument("project_id")
    differ = commands.add_parser("diff-versions")
    differ.add_argument("project_id")
    differ.add_argument("before", type=int)
    differ.add_argument("after", type=int)
    shadow = commands.add_parser("shadow-report")
    shadow.add_argument("--hours", type=float, default=24)
    shadow.add_argument("--since", help="ISO time to read from (a release's deploy), not --hours")
    shadow.add_argument("--gate", metavar="SHAPE", help="say whether SHAPE may be switched")
    shadow.add_argument(
        "--at-least",
        type=int,
        default=100,
        help="specs the gate needs (fewer stored anywhere: every one, replayed)",
    )
    cost = commands.add_parser("cost")
    cost.add_argument("--days", type=int, default=7)
    index = commands.add_parser("index-pending")
    index.add_argument("--apply", action="store_true", help="write; without, only count")
    hold = commands.add_parser("hold-conversations")
    hold.add_argument("--apply", action="store_true")
    csp = commands.add_parser("csp-reports")
    csp.add_argument("--hours", type=float, default=24)
    csp.add_argument("--top", type=int, default=15)
    args = parser.parse_args()

    if args.command == "replay":
        from knoria_api.replay import cases_of

        with open(args.report, encoding="utf-8") as opened:
            recorded = json.load(opened)
        gold = {}
        if args.cases:
            with open(args.cases, encoding="utf-8") as lines:
                gold = {
                    c["id"]: c.get("gold_sql", "")
                    for c in (json.loads(line) for line in lines if line.strip())
                }
        cases = [c.model_dump(mode="json") for c in cases_of(recorded, gold)]
        version = args.version or recorded["knowledge_version"]
        report = invoke_async(
            deployed_function("AnalysisWorker"),
            {
                "action": "replay",
                "project_id": recorded["project_id"],
                "version": version,
                "cases": cases,
                "replayed": recorded.get("key") or args.report,
            },
        )
        if args.out:
            write_report(args.out, report, "replay")
        print(replay_lines(report))
        return

    if args.command in ("promote", "discard"):
        decided = invoke(
            deployed_function("AnalysisWorker"),
            {
                "action": f"{args.command}_version",
                "project_id": args.project_id,
                "version": args.version,
                "reason": args.reason,
                "by": args.by,
                "evaluations": args.evaluation,
                **({"force": True} if getattr(args, "force", False) else {}),
                **({"compare": args.compare} if getattr(args, "compare", None) else {}),
                **({"other_days": True} if getattr(args, "other_days", False) else {}),
                **(
                    {"measurement_defect": True}
                    if getattr(args, "measurement_defect", False)
                    else {}
                ),
                **({"other_builds": True} if getattr(args, "other_builds", False) else {}),
            },
        )
        if "refused" in decided:
            sys.exit(f"refused: {decided['refused']}")
        print(json.dumps(decided, ensure_ascii=False, indent=1))
        return

    if args.command == "shadow-report":
        # The plan compiler beside phase 1 (KNORIA_PLAN_SHADOW): read only, digests and codes.
        logs = boto3.client("logs")
        group = deployed_log_group("AnalysisWorkerLogs")
        if args.since:
            since = int(datetime.fromisoformat(args.since).timestamp() * 1000)
        else:
            since = int((time.time() - args.hours * 3600) * 1000)
        raw: list[str] = []
        for page in logs.get_paginator("filter_log_events").paginate(
            logGroupName=group, startTime=since, filterPattern='"plan.shadow"'
        ):
            raw += [e["message"] for e in page["events"]]
        entries = shadow_entries(raw)
        print("\n".join(shadow_summary(entries)))
        if any(e.get("plan_code") == "plan.crash" for e in entries):
            # Where each crash's spec is kept (its answer's plan_crash), for its repro.
            from boto3.dynamodb.conditions import Attr as MetaAttr

            from knoria_api.artifacts import S3ArtifactStore
            from knoria_api.question_store import DynamoQuestionRepository
            from knoria_api.settings import get_settings as deployed_settings

            load_deployed_settings()
            kept_in = deployed_settings()
            stored = DynamoQuestionRepository(
                kept_in.table_name, S3ArtifactStore(kept_in.artifact_bucket)
            )
            metas = (
                boto3.resource("dynamodb")
                .Table(kept_in.table_name)
                .scan(FilterExpression=MetaAttr("SK").eq("META"), ProjectionExpression="PK")[
                    "Items"
                ]
            )
            asked = [
                q
                for item in metas
                for q in stored.list(item["PK"].removeprefix("PROJECT#"), 5000)
                if q.asked_at.timestamp() * 1000 >= since
            ]
            print("\n".join(crash_records(entries, asked)))
        if args.gate:
            gate_lines, ok = shadow_gate(entries, args.gate, args.at_least)
            print("\n".join(gate_lines))
            sys.exit(0 if ok else 1)
        return

    if args.command == "cost":
        # What questions cost (the worker's Knoria metrics, cost_metrics.py): no alarm
        # reads them, this does. Dollars at knoria_core.bedrock.PRICES, list prices.
        from knoria_api.cost_metrics import spend

        cost_days = spend(args.days, boto3.client("cloudwatch"))
        print(f"{'day':10}  {'path':10} {'questions':>9} {'usd':>9} {'cache written':>14}")
        for spent in cost_days:
            print(
                f"{spent.day:10}  {spent.engine:10} {spent.questions:>9}"
                f" {spent.usd:>9.2f} {spent.written:>14,}"
            )
        cost_usd = sum(d.usd for d in cost_days)
        cost_questions = sum(d.questions for d in cost_days)
        print(f"{cost_questions} questions, ${cost_usd:.2f} in the last {args.days} days")
        return

    if args.command == "index-pending":
        # Once, around the deploy that reads a person's pending change sets by GSI1
        # (pending_by): the pending ones written before are given their entry.
        from boto3.dynamodb.conditions import Attr as ChangeAttr

        from knoria_api.change_store import index_pending
        from knoria_api.settings import get_settings as deployed_settings

        load_deployed_settings()
        change_table = boto3.resource("dynamodb").Table(deployed_settings().table_name)
        scan_changes: dict[str, Any] = {
            "FilterExpression": ChangeAttr("SK").begins_with("CHANGE#"),
            "ProjectionExpression": "PK",
        }
        changing = {
            i["PK"].removeprefix("PROJECT#") for i in scan_all(change_table, **scan_changes)
        }
        for change_project in sorted(changing):
            indexed = index_pending(change_table, change_project, apply=args.apply)
            print(change_project, json.dumps(indexed), "" if args.apply else "(dry run)")
        return

    if args.command == "hold-conversations":
        # Once, around the deploy that reads conversations by the questions they hold
        # (question_ids): the questions asked before are given to theirs. Again is free.
        from boto3.dynamodb.conditions import Attr as HeldAttr

        from knoria_api.question_store import hold_in_conversations
        from knoria_api.settings import get_settings as deployed_settings

        load_deployed_settings()
        conversation_table = boto3.resource("dynamodb").Table(deployed_settings().table_name)
        scan: dict[str, Any] = {
            "FilterExpression": HeldAttr("SK").begins_with("CONVERSATION#"),
            "ProjectionExpression": "PK",
        }
        holding = {i["PK"].removeprefix("PROJECT#") for i in scan_all(conversation_table, **scan)}
        for held_project in sorted(holding):
            held_counts = hold_in_conversations(conversation_table, held_project, apply=args.apply)
            print(held_project, json.dumps(held_counts), "" if args.apply else "(dry run)")
        return

    if args.command == "csp-reports":
        # CSP violations browsers reported (csp_reports.py): how many, and what was blocked.
        group = deployed_log_group("ApiLogs")
        seen = 'filter message = "csp-violation"'
        [total] = insights(group, f"{seen} | stats count(*) as reports", args.hours) or [{}]
        print(f"{total.get('reports', '0')} CSP violation reports in the last {args.hours:g} h")
        rows = insights(
            group,
            f"{seen} | stats count(*) as reports by blocked_origin, directive"
            f" | sort reports desc | limit {args.top}",
            args.hours,
        )
        for row in rows:
            print(f"{row['reports']:>6}  {row['directive']:<16} {row['blocked_origin']}")
        return

    if args.command == "scope-probe":
        probed = invoke(
            deployed_function("AnalysisWorker"),
            {
                "action": "scope_probe",
                "project_id": args.project_id,
                "source_id": args.source_id,
                "inside": args.inside,
                "outside": args.outside,
                "partition": dict(p.split("=", 1) for p in args.partition),
            },
        )
        print(json.dumps(probed, ensure_ascii=False, indent=1))
        outside = str(probed.get("outside", ""))
        held = (
            probed.get("inside") == "read"
            and probed.get("inside_partition", "read") == "read"
            and outside.startswith("refused")
        )
        print(
            "engine holds the scope"
            if held
            else "ENGINE DOES NOT HOLD THE SCOPE: turn KNORIA_SCOPE_ENGINE off"
        )
        return

    if args.command == "republish":
        ids = {"project_id": args.project_id, "run_id": args.run_id}
        published = invoke(deployed_function("AnalysisWorker"), {"action": "publish", **ids})
        print("published", published)
        graph = invoke(
            deployed_function("GraphLoader"),
            {"project_id": args.project_id, "version": published["version"]},
        )
        print("graph", graph)
        return

    if args.command == "gold-sheet":
        # Questions for the customer's data team to write gold SQL for: one line each, the
        # gold empty. Read from a list of cases, {"cases": [...]}, or JSON lines.
        with open(args.questions, encoding="utf-8") as opened:
            text = opened.read()
        try:
            loaded = json.loads(text)
            cases = loaded["cases"] if isinstance(loaded, dict) else loaded
        except ValueError:
            cases = [json.loads(line) for line in text.splitlines() if line.strip()]
        with open(args.out, "w", encoding="utf-8") as out:
            for case in cases:
                notes = " / ".join(
                    str(case[k]) for k in ("expected", "review_focus", "notes") if case.get(k)
                )
                line = {
                    "id": case["id"],
                    "question": case["question"],
                    "gold_sql": case.get("gold_sql", ""),
                    "gold_by": case.get("gold_by", ""),
                    "as_of": case.get("as_of"),
                    "tags": case.get("tags", []),
                    "notes": notes,
                }
                out.write(json.dumps(line, ensure_ascii=False) + "\n")
        print(f"{len(cases)} questions -> {args.out}")
        return

    if args.command == "live-env":
        # A local API (dev auth, localhost only) acting as the initial user on deployed data.
        function = deployed_function("ApiFunction")
        env = boto3.client("lambda").get_function_configuration(FunctionName=function)[
            "Environment"
        ]["Variables"]
        user = boto3.client("cognito-idp").admin_get_user(
            UserPoolId=env["KNORIA_COGNITO_USER_POOL_ID"],
            Username=os.environ["KNORIA_INITIAL_USERNAME"],
        )
        sub = next(a["Value"] for a in user["UserAttributes"] if a["Name"] == "sub")
        live = {k: v for k, v in env.items() if k.startswith("KNORIA_")}
        live.update(KNORIA_AUTH_MODE="dev", KNORIA_DEV_SUB=sub)
        for key, value in sorted(live.items()):
            print(f"export {key}={value}")
        return

    if args.command == "evaluate":
        with open(args.cases, encoding="utf-8") as lines:
            cases = [json.loads(line) for line in lines if line.strip()]
        event = {"action": "evaluate", "project_id": args.project_id, "cases": cases}
        if args.today:
            event["today"] = args.today
        if args.version is not None:
            event["version"] = args.version
        if args.split is not None:
            event["split"] = args.split == "on"
        if args.model:
            event["model_id"] = args.model
        report = invoke_async(deployed_function("AnalysisWorker"), event)
        if args.out:
            write_report(args.out, report, "evaluate")
        print(f"split questions: {report.get('split_questions')}")
        print(f"model: {report.get('model_id') or 'not said'}")

        # Columns: QuerySpec, Ontop, direct SQL, each on its own; then the cascade.
        def mark(found: dict[str, Any] | None) -> str:
            return ("O" if found["match"] else "X") if found else " "

        print("S O D | cascade      id")
        for case in report["cases"]:
            engines = mark(case), mark(case.get("ontop")), mark(case.get("direct"))
            engine = case.get("cascade_engine") or "-"
            cascade = f"{'O' if case.get('cascade_match') else 'X'} {engine:<10}"
            fell = case.get("fallthrough") or []
            why = f"{fell[0]['kind']}: {fell[0].get('shape') or fell[0]['reason']}" if fell else ""
            print(
                f"{' '.join(engines)} | {cascade} {case['id']:<26} {case['status']:<15} {why[:70]}"
            )
        total = report.get("scored", len(report["cases"]))
        unscored = len(report["cases"]) - total
        if unscored:
            print(f"{unscored} case(s) have no gold yet and are not scored")
        gold_by = report.get("gold_by") or {}
        print("Gold written by: " + ", ".join(f"{k} {v}" for k, v in gold_by.items()))
        if set(gold_by) - {"customer"}:
            print("  (gold not written by the customer is not independent of this system)")
        for path, counts in (report.get("by_path") or {}).items():
            answered, matched = counts["answered"], counts["matched"]
            print(f"  cascade via {path:<10} answered {answered:>3}  matched {matched:>3}")
        if report.get("ontop_matched") is not None:
            print(f"Ontop EX {report['ontop_matched']}/{total}")
        if report.get("direct_matched") is not None:
            print(f"Direct EX {report['direct_matched']}/{total}")
        if report.get("cascade_matched") is not None:
            print(f"Cascade EX {report['cascade_matched']}/{total}")
        scanned = report.get("scanned_bytes") or {}
        if scanned:
            # Per case in the report (answer_scanned_bytes, gold_scanned_bytes), to compare
            # one release's cost with another's.
            print(
                f"Scanned: answers {scanned['answer'] / 1e9:.3f} GB, "
                f"gold {scanned['gold'] / 1e9:.3f} GB"
            )
        print(billing_lines(report))
        # A run with no case scored (no gold) says so instead of dividing by nothing.
        share = f"{report['matched'] / total:.1%}" if total else "no case scored"
        print(f"EX {report['matched']}/{total} = {share}", end=" ")
        print(f"(knowledge v{report['knowledge_version']}, {report['key']})")
        if report.get("today"):
            print(f"asked on {report['today']} (each case's own as_of before it)")
        if report.get("clarify_matched") is not None:
            # Asked back where the case allows it: right, and not an answer.
            print(
                f"clarify: {report['clarify_matched']} allowed ask-backs"
                f" ({report.get('clarify_unverified', 0)} with no stored options to check)"
            )
            if report.get("answered_after_pick") is not None:
                # The answer the person gets after picking the gold's table.
                print(f"after the pick: {report['answered_after_pick']} answered right")
        if report.get("false_splits"):
            # Split where the gold is one question: wrong, and the split path's own error.
            print(f"false splits: {report['false_splits']} (their gold is one question)")
        if report.get("matched_v2") is not None and total:
            # The comparison by type (finding 5), beside the six-digit one for a release.
            # Each path's, and the same by who wrote each gold: its independence.
            for said in independence_lines(report):
                print(said)
            for flip in report.get("flipped_v2") or []:
                turned = f"{flip['path']:<9} {flip['id']:<26} was {flip['v1']:<5}"
                print(f"  v2 turned {turned} {flip['why'][:80]}")
        return

    load_deployed_settings()
    if args.command in ("leftovers", "delete-leftovers"):
        leftover_command(args)
        return
    from boto3.dynamodb.conditions import Attr

    from knoria_api import deadlines
    from knoria_api.analysis import StepFunctionsStarter, start_run
    from knoria_api.analysis_store import DynamoAnalysisRepository
    from knoria_api.deadlines import Overdue
    from knoria_api.settings import get_settings
    from knoria_api.source_store import DynamoSourceRepository, Source

    settings = get_settings()
    # Read as the API reads it (deadlines.Overdue): a run past its deadline is failed,
    # so a wait on it ends, rather than polling a stale record forever.
    runs = Overdue(DynamoAnalysisRepository(settings.table_name), deadlines.run)
    sources = DynamoSourceRepository(settings.table_name)

    if args.command == "ask":
        import uuid

        from knoria_api.artifacts import S3ArtifactStore
        from knoria_api.question_store import DynamoQuestionRepository, Question

        questions = DynamoQuestionRepository(
            settings.table_name, S3ArtifactStore(settings.artifact_bucket)
        )
        worker = deployed_function("AnalysisWorker")
        for text in args.questions:
            now = datetime.now(UTC)
            question = Question(
                id=f"question-{now:%Y%m%d%H%M%S}-{uuid.uuid4().hex[:6]}",
                project_id=args.project_id,
                question=text,
                asked_by="ops",
                asked_at=now,
                status="running",
            )
            questions.put(question)
            # Synchronously, so the answer can be printed; the API invokes without waiting.
            invoke(
                worker, {"action": "ask", "project_id": args.project_id, "question_id": question.id}
            )
            answered = questions.get(args.project_id, question.id)
            assert answered is not None  # put above
            print(json.dumps(answered.model_dump(mode="json"), ensure_ascii=False, indent=1))
        return

    if args.command == "probe":
        # A question of this project's data for each shape of analysis, through the QuerySpec.
        event = {"action": "probe", "project_id": args.project_id}
        if args.version is not None:
            event["version"] = args.version
        if args.reuse:
            with open(args.reuse, encoding="utf-8") as reused:
                shapes = json.load(reused)["shapes"]
            event["questions"] = {s["shape"]: s["question"] for s in shapes if s["question"]}
        report = invoke_async(deployed_function("AnalysisWorker"), event)
        if args.out:
            write_report(args.out, report, "probe")
        marks = {"held": "O", "passed": "X", "none": "-"}
        for shape in report["shapes"]:
            why = f"{shape['kind']}: {shape['reason']}" if shape["outcome"] == "passed" else ""
            asked = shape["question"][:48]
            print(f"{marks[shape['outcome']]} {shape['shape']:<24} {asked:<48} {why[:70]}")
        print(f"held {report['held']}/{report['asked']} asked ({report['key']})")
        return

    if args.command == "compare-versions":
        from knoria_api.artifacts import S3ArtifactStore
        from knoria_api.comparison import compare_reports, render
        from knoria_api.evaluation import EvaluationReport
        from knoria_core.knowledge.model import STORED

        artifacts = S3ArtifactStore(settings.artifact_bucket)

        def read_report(where: str) -> EvaluationReport:
            if os.path.exists(where):
                with open(where, encoding="utf-8") as found:
                    text = found.read()
            else:
                text = artifacts.get_json(where)
            return EvaluationReport.model_validate_json(text, context=STORED)

        compared = compare_reports(
            read_report(args.active_report),
            read_report(args.candidate_report),
            active_key=args.active_report,
            candidate_key=args.candidate_report,
            other_days=args.other_days,
            other_builds=args.other_builds,
        )
        if compared.active.version == compared.candidate.version:
            print("warning: both reports are of one version")
        if not all(compared.condition["builds"]):
            print("warning: a report does not say the build it ran on (kept before it was)")
        print("\n".join(render(compared)))
        return

    if args.command == "inventory":
        # Read only, in the source's session: counts, bytes and encryption kinds, written to a
        # local file (table names), summed on the screen.
        counted = invoke(
            deployed_function("AnalysisWorker"),
            {
                "action": "source_inventory",
                "project_id": args.project_id,
                "source_id": args.source_id,
            },
        )
        if "failed" in counted:
            sys.exit(f"failed: {counted['failed']}")
        with open(args.out, "w", encoding="utf-8") as kept:
            json.dump(counted, kept, ensure_ascii=False, indent=1)
        tables = counted["tables"]
        print(
            f"tables {len(tables)}, objects {sum(t['objects'] for t in tables)}, "
            f"bytes {sum(t['bytes'] for t in tables)}, "
            f"encryption {sorted({t['encryption'] or '-' for t in tables})}, "
            f"regions {sorted({t['region'] or '-' for t in tables})}, "
            f"unread {sorted({u for t in tables for u in t['unread']})}"
        )
        return

    if args.command == "warehouse-copy":
        sys.exit(warehouse_copy(args, settings))

    if args.command == "carried":
        sys.exit(lost_in_candidate(args.project_id, args.active, args.candidate, settings))

    if args.command in ("versions", "diff-versions"):
        # Read only: the versions as the worker keeps them, and their snapshots.
        from knoria_api.analysis_store import measured_relationships
        from knoria_api.artifacts import S3ArtifactStore
        from knoria_api.knowledge_store import (
            DynamoKnowledgeRepository,
            find_version,
            load_snapshot,
            version_status,
        )
        from knoria_core.knowledge.diff import diff_versions
        from knoria_core.knowledge.diff import render as render_diff

        knowledge = DynamoKnowledgeRepository(settings.table_name)
        artifacts = S3ArtifactStore(settings.artifact_bucket)
        if args.command == "versions":
            active = knowledge.active(args.project_id)
            for v in sorted(knowledge.list(args.project_id), key=lambda v: v.version):
                print(version_line(v, version_status(v, active)))
            return
        snapshots = []
        for number in (args.before, args.after):
            version = find_version(knowledge, args.project_id, number)
            if version is None:
                sys.exit(f"no knowledge v{number}")
            snapshot = load_snapshot(artifacts, version)
            source_ids = {t.source_id for t in snapshot.tables}
            measured = measured_relationships(
                artifacts, args.project_id, source_ids, snapshot.analysis_runs
            )
            snapshots.append((snapshot, measured))
        (before, measured_before), (after, measured_after) = snapshots
        print("\n".join(render_diff(diff_versions(before, after, measured_before, measured_after))))
        return

    if args.command == "golden-capture":
        # The specs real questions were read as, each with the knowledge it ran on: a corpus
        # for packages/core/tests/golden/build.py. It names the customer's tables: keep it
        # under docs/local.
        from knoria_api.artifacts import S3ArtifactStore
        from knoria_api.knowledge_store import DynamoKnowledgeRepository, load_snapshot
        from knoria_api.question_store import DynamoQuestionRepository

        knowledge = DynamoKnowledgeRepository(settings.table_name)
        artifacts = S3ArtifactStore(settings.artifact_bucket)
        questions = DynamoQuestionRepository(settings.table_name, artifacts)
        written = 0
        with open(args.out, "w", encoding="utf-8") as out:
            for project in args.projects:
                versions = {v.version: v for v in knowledge.list(project)}
                dumped: dict[int, dict[str, Any]] = {}

                found = [
                    (q.answer.knowledge_version, q.answer.spec)
                    for q in questions.list(project, 5000)
                    if q.answer and q.answer.spec and q.answer.spec.answerable
                ]
                prefixes = [f"projects/{project}/evaluations/", f"projects/{project}/probes/"]
                pages = boto3.client("s3").get_paginator("list_objects_v2")
                for prefix in prefixes:
                    listed = pages.paginate(Bucket=settings.artifact_bucket, Prefix=prefix)
                    for key in (o["Key"] for page in listed for o in page.get("Contents", [])):
                        report = json.loads(artifacts.get_json(key))
                        for item in report.get("cases") or report.get("shapes") or []:
                            if item.get("spec") and item["spec"].get("answerable"):
                                found.append((report["knowledge_version"], item["spec"]))
                for version, spec in found:
                    if version not in versions:
                        continue
                    if version not in dumped:
                        loaded = load_snapshot(artifacts, versions[version])
                        dumped[version] = loaded.model_dump(mode="json")
                    body = spec if isinstance(spec, dict) else spec.model_dump(mode="json")
                    out.write(
                        json.dumps({"snapshot": dumped[version], "spec": body}, ensure_ascii=False)
                        + "\n"
                    )
                    written += 1
        print(f"{written} specs -> {args.out}")
        return

    if args.command == "accept-proposal":
        # Take the definition an analysis proposed for a metric, as an editor's change set
        # applied through the same code as the API: a new version, loaded into the graph.
        from knoria_api.artifacts import S3ArtifactStore
        from knoria_api.change_store import DynamoChangeRepository, new_change_set
        from knoria_api.edit_verification import proposals_verified
        from knoria_api.knowledge_changes import apply_sets
        from knoria_api.knowledge_store import DynamoKnowledgeRepository, load_snapshot
        from knoria_api.question_starters import graph_loader
        from knoria_core.knowledge.edit import ProposalAccept

        knowledge = DynamoKnowledgeRepository(settings.table_name)
        artifacts = S3ArtifactStore(settings.artifact_bucket)
        changes = DynamoChangeRepository(settings.table_name)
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
            graph_loader(settings.graph_loader_function_name),
            knowledge,
            artifacts,
            [change],
            args.by,
            # The analysis verified the proposal as it made it: nothing else is applied.
            proposals_verified,
        )
        changes.put(applied)
        print(f"{args.metric}: v{snapshot.version} -> v{applied.applied_version} ({applied.id})")
        return

    if args.command == "apply-edits":
        # A person's edits decided outside the web (a ruling the user gave), as an editor's
        # change set applied through the same code as the API: recorded, a new version,
        # loaded into the graph. A metric edited needs the API's verification (its SQL run):
        # refused here.
        from pathlib import Path

        from pydantic import TypeAdapter

        from knoria_api.artifacts import S3ArtifactStore
        from knoria_api.change_store import DynamoChangeRepository, new_change_set
        from knoria_api.knowledge_changes import apply_sets
        from knoria_api.knowledge_store import DynamoKnowledgeRepository, load_snapshot
        from knoria_api.question_starters import graph_loader
        from knoria_core.knowledge.edit import Change, apply_changes
        from knoria_core.knowledge.verify import edited_metrics

        given = json.loads(Path(args.edits).read_text(encoding="utf-8"))
        edits = TypeAdapter(list[Change]).validate_python(
            stamped_edits(given, args.title, args.by, datetime.now(UTC))
        )
        knowledge = DynamoKnowledgeRepository(settings.table_name)
        artifacts = S3ArtifactStore(settings.artifact_bucket)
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
        changes = DynamoChangeRepository(settings.table_name)
        change = new_change_set(
            args.project_id,
            edits,
            title=args.title,
            author=args.by,
            base_version=snapshot.version,
            origin="ops",
        )
        changes.put(change)
        [applied] = apply_sets(
            graph_loader(settings.graph_loader_function_name),
            knowledge,
            artifacts,
            [change],
            args.by,
            no_metrics,
        )
        changes.put(applied)
        print(f"v{snapshot.version} -> v{applied.applied_version} ({applied.id})")
        return

    if args.command == "fallthroughs":
        # The questions the QuerySpec passed on, gathered by why: what it should learn next.
        from model_account import as_profile

        from knoria_api.artifacts import S3ArtifactStore
        from knoria_api.fallthroughs import report as fallthrough_report
        from knoria_api.question_store import DynamoQuestionRepository
        from knoria_core.bedrock import model_client
        from knoria_core.query.shapes import merge_shapes

        as_profile()

        def merge(shapes: list[str]) -> dict[str, str]:
            return merge_shapes(shapes, model_client(), settings.llm_model_id)

        fallthroughs = fallthrough_report(
            DynamoQuestionRepository(
                settings.table_name, S3ArtifactStore(settings.artifact_bucket)
            ).list(args.project_id, 500),
            merge=merge if args.merge else None,
        )
        print(f"{fallthroughs.passed_on} of the last {fallthroughs.asked} questions were passed on")
        for gathered in fallthroughs.groups:
            answered = ", ".join(f"{k or 'none'} {v}" for k, v in gathered.answered_by.items())
            print(f"{gathered.count:>4}  {gathered.kind:<14} {gathered.name or '-'}  ({answered})")
            for example in gathered.examples[:3]:
                print(f"        {example.question}")
        return

    if args.command == "document":
        # Upload and analyze a document through the deployed state machine, as the API does.
        import uuid
        from pathlib import Path

        from knoria_api.document_pipeline import StepFunctionsDocumentStarter
        from knoria_api.document_store import (
            DynamoDocumentRepository,
            S3DocumentFiles,
            original_key,
        )
        from knoria_api.documents import media_type_of
        from knoria_core.documents.model import Document

        documents = DynamoDocumentRepository(settings.table_name)
        path = Path(args.file)
        now = datetime.now(UTC)
        content = path.read_bytes()
        record = Document(
            id=f"document-{now:%Y%m%d%H%M%S%f}-{uuid.uuid4().hex[:6]}",
            project_id=args.project_id,
            name=path.name,
            media_type=media_type_of(path.name),
            size=len(content),
            uploaded_by=args.by,
            uploaded_at=now,
            status="processing",
            stage="prepare",
        )
        S3DocumentFiles(settings.document_bucket).write(
            original_key(record), content, record.media_type
        )
        documents.put(record)
        StepFunctionsDocumentStarter(settings.document_state_machine_arn).start(record)
        started = time.monotonic()
        while True:
            time.sleep(5)
            uploaded = documents.get(args.project_id, record.id)
            assert uploaded is not None  # put above
            print(
                f"{time.monotonic() - started:5.0f}s {uploaded.status} {uploaded.stage}"
                f" {uploaded.extracted}/{uploaded.segments}"
            )
            if uploaded.status in {"analyzed", "failed"}:
                print(record.id, uploaded.error)
                return

    if args.command == "sources":
        table = boto3.resource("dynamodb").Table(settings.table_name)
        for item in scan_all(table, FilterExpression=Attr("SK").begins_with("SOURCE#")):
            source = Source.model_validate_json(item["source"])
            print(source.project_id, source.id, source.kind, source.status, repr(source.name))
        return

    if args.command == "analyze":
        target = sources.get(args.project_id, args.source_id)
        if target is None:
            sys.exit("source not found")
        started_run = start_run(
            runs,
            StepFunctionsStarter(settings.analysis_state_machine_arn),
            target,
            settings.analysis_budget_bytes,
            candidate=args.candidate,
        )
        print("started", started_run.id, "(candidate)" if args.candidate else "")
        run_id = started_run.id
        if not args.wait:
            return
    else:
        run_id = args.run_id

    while True:
        current = runs.get(args.project_id, run_id)
        if current is None:
            sys.exit(f"no run {run_id}")
        if current.status != "running" or args.command == "run":
            break
        print(f"  {current.stage} … scanned {current.scanned_bytes / 1024**2:.1f} MB", flush=True)
        time.sleep(15)
    print(json.dumps(current.model_dump(mode="json"), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
