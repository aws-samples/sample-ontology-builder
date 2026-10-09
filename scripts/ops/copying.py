"""A customer's warehouse copied once into our account (PLAN: docs/local/warehouse-copy):
the source's inventory read, then the copy one step a run (warehouse-copy)."""

import argparse
import json
import sys
import time
from typing import Any

import boto3

from ops import Commands


def add(commands: Commands) -> None:
    counting = commands.add_parser(
        "inventory", help="a source's objects and bytes in S3, per table (read only)"
    )
    counting.add_argument("project_id")
    counting.add_argument("source_id")
    counting.add_argument("--out", required=True, help="a JSON file (local: it names tables)")
    counting.set_defaults(handler=inventory)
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
    copying.set_defaults(handler=copy_step)


def inventory(args: argparse.Namespace) -> None:
    """Read only, in the source's session: counts, bytes and encryption kinds, written to a
    local file (table names), summed on the screen."""
    from knoria_ops import deployed_function, invoke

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


def copy_step(args: argparse.Namespace) -> None:
    from knoria_ops import deployed_settings

    sys.exit(warehouse_copy(args, deployed_settings()))


def warehouse_copy(args: argparse.Namespace, settings: Any) -> int:
    """A customer's warehouse copied once into our account, one step a run (PLAN:
    docs/local/warehouse-copy): the manifest (every object, listed with their session),
    the copy (batches of the manifest in parallel, resumable), our catalog, the
    verification (objects and bytes, then rows per partition, source against copy: any
    difference stops), the new project, and the delete. Returns the exit code."""
    from knoria_ops import deployed_function, invoke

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

    from knoria_ops import invoke_async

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
    from knoria_ops import invoke_async

    from core.sources.warehouse_copy import copy_key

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
