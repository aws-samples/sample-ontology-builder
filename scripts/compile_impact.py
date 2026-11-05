"""Compare a Git revision and the working tree on the same local stored query specs.

    uv run python scripts/compile_impact.py --roots docs/local \
        packages/core/tests/golden --base HEAD \
        --full-out docs/local/compile-impact.full.json \
        --summary-out docs/evals/compile-impact.json

Both cores are frozen before reading the corpus and run in separate offline processes.
Only anonymous hashes, counts and public compiler codes enter the full report. The
public summary excludes per-case rows and pins the exact full report by SHA-256. Original
questions, snapshots and filenames are used only in an automatically removed temporary
directory. No model or warehouse query runs. This measures compilation changes, not
answer accuracy; structural key-path candidates do not establish semantic equivalence.
"""

import argparse
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from collections import Counter, defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from evaluation_artifacts import separate_paths, write_reports

ROOT = Path(__file__).resolve().parents[1]
SKIP = {
    ".git",
    ".venv",
    "node_modules",
    "site-packages",
    "__pycache__",
    ".mypy_cache",
    ".pytest_cache",
    "mutants",
    "cdk.out",
    "build",
    "dist",
}
# Kept separate from corpus discovery: changing the source snapshot must not change
# which stored reports are compared. Apply the same rule to Git and working-tree code.
SOURCE_SKIP = SKIP | {
    "tests",
    ".hypothesis",
    ".ruff_cache",
    ".cache",
    ".tox",
    ".nox",
    "htmlcov",
    ".coverage",
    ".DS_Store",
}


def source_path(path: Path) -> bool:
    return (
        not any(part in SOURCE_SKIP for part in path.parts)
        and path.suffix not in {".pyc", ".pyo"}
        and not path.name.startswith(".coverage.")
    )


def ignore_source(_directory: str, names: list[str]) -> set[str]:
    return {name for name in names if not source_path(Path(name))}


def digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def files(roots: Sequence[Path]) -> Iterator[Path]:
    seen: set[Path] = set()
    for root in roots:
        if root.is_file():
            candidates = [root]
        else:
            candidates = []
            for here, dirs, names in os.walk(root):
                dirs[:] = [
                    name
                    for name in dirs
                    if name not in SKIP
                    and not (
                        (Path(here) / name / "pyproject.toml").exists()
                        and (Path(here) / name / "packages").is_dir()
                    )
                ]
                candidates.extend(Path(here) / name for name in names)
        for path in candidates:
            resolved = path.resolve()
            if resolved not in seen and path.suffix in {".json", ".jsonl"}:
                seen.add(resolved)
                yield path


def documents(path: Path) -> Iterator[Any]:
    if path.suffix == ".jsonl":
        with path.open() as stream:
            for line in stream:
                if line.strip():
                    yield json.loads(line)
    else:
        yield json.loads(path.read_text())


def envelopes(raw: Any) -> Iterator[dict[str, Any]]:
    if isinstance(raw, list):
        for item in raw:
            yield from envelopes(item)
    elif isinstance(raw, dict):
        yield raw
        for key in ("report", "reports", "result", "results", "before", "after", "evaluation"):
            if key in raw:
                yield from envelopes(raw[key])
        body = raw.get("body")
        if isinstance(body, str) and '"cases"' in body:
            try:
                yield from envelopes(json.loads(body))
            except ValueError:
                return


def snapshot_value(raw: dict[str, Any]) -> dict[str, Any] | None:
    value = raw.get("snapshot", raw)
    if (
        isinstance(value, dict)
        and isinstance(value.get("project_id"), str)
        and isinstance(value.get("version"), int)
        and isinstance(value.get("tables"), list)
        and isinstance(value.get("metrics"), list)
    ):
        return value
    return None


@dataclass(frozen=True)
class SnapshotRef:
    path: Path
    document: int
    envelope: int

    def load(self) -> dict[str, Any]:
        for index, raw in enumerate(documents(self.path)):
            if index == self.document:
                for number, item in enumerate(envelopes(raw)):
                    if number == self.envelope:
                        value = snapshot_value(item)
                        if value is not None:
                            return value
        raise ValueError("a snapshot changed while the corpus was read")


def inventory(
    roots: Sequence[Path], max_bytes: int = 100 * 1024 * 1024
) -> tuple[dict[str, Any], dict[str, int], list[dict[str, str]]]:
    """Discover anchored reports and exact snapshot bodies; never guess across conflicts."""
    counts: Counter[str] = Counter()
    snapshots: dict[tuple[str, int], dict[str, SnapshotRef]] = defaultdict(dict)
    occurrences: list[dict[str, Any]] = []
    needed: set[tuple[str, int]] = set()
    for path in files(roots):
        counts["candidate_files"] += 1
        try:
            if path.stat().st_size > max_bytes:
                counts["oversized_files"] += 1
                continue
            with path.open("rb") as stream:
                prefix = stream.read(16384)
            named = any(
                any(word in part.lower() for word in ("eval", "snapshot", "knowledge", "golden"))
                for part in path.parts
            )
            recognizable = (
                b'"snapshot"' in prefix
                or (b'"project_id"' in prefix and b'"version"' in prefix and b'"tables"' in prefix)
                or (
                    b'"knowledge_version"' in prefix
                    and (b'"cases"' in prefix or b'"shapes"' in prefix)
                )
            )
            if not named and not recognizable:
                counts["unrecognized_prefix_files"] += 1
                continue
            counts["parsed_files"] += 1
            for doc_index, raw in enumerate(documents(path)):
                for env_index, item in enumerate(envelopes(raw)):
                    snapshot = snapshot_value(item)
                    if snapshot is not None:
                        key = (snapshot["project_id"], snapshot["version"])
                        hashed = digest(snapshot)
                        snapshots[key].setdefault(hashed, SnapshotRef(path, doc_index, env_index))
                        counts["snapshot_occurrences"] += 1
                    rows = item.get("cases", item.get("shapes"))
                    project, version = item.get("project_id"), item.get("knowledge_version")
                    if (
                        not isinstance(rows, list)
                        or not isinstance(project, str)
                        or not isinstance(version, int)
                    ):
                        continue
                    counts["reports"] += 1
                    key = (project, version)
                    needed.add(key)
                    for row in rows:
                        if not isinstance(row, dict):
                            continue
                        counts["case_occurrences"] += 1
                        spec = row.get("spec")
                        if not isinstance(spec, dict):
                            counts["without_spec"] += 1
                            continue
                        counts["with_spec"] += 1
                        pins = row.get("pins")
                        day = (
                            (pins.get("today") if isinstance(pins, dict) else None)
                            or row.get("as_of")
                            or item.get("today")
                            or str(item.get("started_at") or "")[:10]
                        )
                        occurrences.append(
                            {
                                "key": key,
                                "spec": spec,
                                "pins": pins,
                                "day": day,
                                "question": row.get("question") or "",
                            }
                        )
        except OSError, ValueError, UnicodeError:
            counts["unreadable_files"] += 1
    counts["needed_snapshot_keys"] = len(needed)
    counts["mapped_snapshot_keys"] = sum(len(snapshots[key]) == 1 for key in needed)
    counts["conflicting_snapshot_keys"] = sum(len(snapshots[key]) > 1 for key in needed)
    counts["missing_snapshot_keys"] = sum(not snapshots[key] for key in needed)
    manifest: dict[str, Any] = {"snapshots": {}, "cases": []}
    excluded = []
    seen: set[str] = set()
    pairs: set[str] = set()
    for occurrence in occurrences:
        key = occurrence.pop("key")
        variants = snapshots[key]
        reason = (
            "missing_snapshot"
            if not variants
            else "conflicting_snapshot"
            if len(variants) > 1
            else ""
        )
        try:
            date.fromisoformat(occurrence["day"])
        except TypeError, ValueError:
            reason = reason or "missing_or_invalid_day"
        if reason:
            hashed = digest({"key": key, **occurrence})
            counts[f"excluded_occurrences_{reason}"] += 1
            if hashed not in seen:
                seen.add(hashed)
                excluded.append({"case_hash": hashed[:24], "excluded": reason})
            continue
        snapshot_hash, reference = next(iter(variants.items()))
        hashed = digest({"snapshot_hash": snapshot_hash, **occurrence})
        if hashed in seen:
            counts["duplicate_compile_inputs"] += 1
            continue
        seen.add(hashed)
        if snapshot_hash not in manifest["snapshots"]:
            loaded = reference.load()
            if digest(loaded) != snapshot_hash:
                raise ValueError("a snapshot changed while the corpus was read")
            manifest["snapshots"][snapshot_hash] = loaded
        pairs.add(digest({"snapshot_hash": snapshot_hash, "spec": occurrence["spec"]}))
        manifest["cases"].append(
            {
                "case_hash": hashed[:24],
                "snapshot_hash": snapshot_hash,
                **occurrence,
            }
        )
    counts["unique_compile_inputs"] = len(manifest["cases"])
    counts["unique_spec_snapshot_pairs"] = len(pairs)
    counts["unique_excluded_inputs"] = len(excluded)
    return manifest, dict(counts), excluded


def fingerprint(root: Path) -> str:
    hashed = hashlib.sha256()
    paths: list[Path] = []
    for here, directories, names in os.walk(root):
        directories[:] = [name for name in directories if source_path(Path(name))]
        paths.extend(Path(here) / name for name in names if source_path(Path(name)))
    for path in sorted(paths):
        hashed.update(str(path.relative_to(root)).encode())
        hashed.update(path.read_bytes())
    return hashed.hexdigest()


def freeze(repo: Path, base: str, folder: Path) -> dict[str, str]:
    clean = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    revision = subprocess.run(
        ["git", "rev-parse", "--verify", f"{base}^{{commit}}"],
        cwd=repo,
        env=clean,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    archived = subprocess.run(
        ["git", "archive", "--format=tar", revision, "--", "packages/core"],
        cwd=repo,
        env=clean,
        capture_output=True,
        check=True,
    ).stdout
    base_root, current_root = folder / "base", folder / "current"
    with tarfile.open(fileobj=io.BytesIO(archived)) as archive:
        for member in archive:
            parts = Path(member.name).parts
            if not member.isfile():
                continue
            if parts[:2] != ("packages", "core") or ".." in parts:
                raise ValueError("the Git archive contains an unexpected path")
            if not source_path(Path(*parts[2:])):
                continue
            source = archive.extractfile(member)
            if source is None:
                continue
            destination = base_root / member.name
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(source.read())
    shutil.copytree(
        repo / "packages/core",
        current_root / "packages/core",
        ignore=ignore_source,
    )
    return {
        "base_ref": base,
        "base_commit": revision,
        "fingerprint_scope": "code-config-v2",
        "base_fingerprint": fingerprint(base_root / "packages/core"),
        "current_fingerprint": fingerprint(current_root / "packages/core"),
    }


def run_worker(folder: Path, side: str, manifest: Path, timeout: float) -> list[dict[str, Any]]:
    output = folder / f"{side}-results.json"
    completed = subprocess.run(
        [
            sys.executable,
            "-I",
            str(Path(__file__).with_name("compile_impact_worker.py")),
            "--packages",
            str(folder / side / "packages"),
            "--input",
            str(manifest),
            "--out",
            str(output),
            "--timeout",
            str(timeout),
        ],
        cwd=folder,
        capture_output=True,
    )
    if completed.returncode:
        raise RuntimeError(f"{side} compiler subprocess failed (exit {completed.returncode})")
    value: list[dict[str, Any]] = json.loads(output.read_text())
    return value


def compare(
    base: list[dict[str, Any]], current: list[dict[str, Any]]
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    before, after = ({row["case_hash"]: row for row in rows} for rows in (base, current))
    if before.keys() != after.keys() or len(before) != len(base) or len(after) != len(current):
        raise ValueError("compiler results do not identify the same unique inputs")
    transitions: Counter[str] = Counter()
    behaviors: Counter[str] = Counter()
    causes: Counter[str] = Counter()
    dispositions: Counter[str] = Counter()
    sql_changes: Counter[str] = Counter()
    cases = []
    for hashed in sorted(before):
        left, right = before[hashed], after[hashed]
        transition = f"{left['status']}->{right['status']}"
        transitions[transition] += 1
        outcomes = [
            row.get("disposition", row["status"]) if row["status"] == "ambiguous" else row["status"]
            for row in (left, right)
        ]
        behaviors[f"{outcomes[0]}->{outcomes[1]}"] += 1
        if right["status"] == "ambiguous":
            causes[right.get("cause", "unknown")] += 1
            dispositions[right.get("disposition", "refusal")] += 1
        if left["status"] == right["status"] == "compiled":
            if left["normalized_sql_hash"] != right["normalized_sql_hash"]:
                sql_changes["normalized_changed"] += 1
            elif left["sql_hash"] != right["sql_hash"]:
                sql_changes["formatting_only"] += 1
            else:
                sql_changes["identical"] += 1
        cases.append({"case_hash": hashed, "base": left, "current": right})
    return {
        "status_transitions": dict(transitions),
        "behavior_transitions": dict(behaviors),
        "both_compiled_sql": dict(sql_changes),
        "current_ambiguity_dispositions": dict(dispositions),
        "current_ambiguity_structural_causes": dict(causes),
    }, cases


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--roots", nargs="+", required=True, type=Path)
    parser.add_argument("--base", default="HEAD")
    parser.add_argument("--full-out", required=True, type=Path)
    parser.add_argument("--summary-out", required=True, type=Path)
    parser.add_argument("--repo", type=Path, default=ROOT)
    parser.add_argument("--timeout", type=float, default=10)
    parser.add_argument("--max-file-mb", type=int, default=100)
    args = parser.parse_args(argv)
    if args.timeout <= 0 or args.max_file_mb < 1 or any(not root.exists() for root in args.roots):
        parser.error("roots must exist and limits must be positive")
    separate_paths(args.full_out, args.summary_out)
    with tempfile.TemporaryDirectory(prefix="knoria-compile-impact-") as temporary:
        folder = Path(temporary)
        versions = freeze(args.repo.resolve(), args.base, folder)
        print(json.dumps({"stage": "frozen", **versions}), flush=True)
        manifest, counts, excluded = inventory(
            [root.resolve() for root in args.roots], args.max_file_mb * 1024 * 1024
        )
        manifest_path = folder / "private-inputs.json"
        manifest_path.write_text(json.dumps(manifest))
        print(json.dumps({"stage": "indexed", "counts": counts}), flush=True)
        base = run_worker(folder, "base", manifest_path, args.timeout)
        print(json.dumps({"stage": "base_compiled", "inputs": len(base)}), flush=True)
        current = run_worker(folder, "current", manifest_path, args.timeout)
        summary, cases = compare(base, current)
        result = {
            "schema_version": 1,
            "measured_at_utc": datetime.now(UTC).isoformat(),
            **versions,
            "counts": counts,
            **summary,
            "cases": cases,
            "excluded": excluded,
            "method": {
                "inputs": "identical raw stored spec, snapshot, pins, recorded date and question",
                "deduplication": "exact JSON compiler inputs; no snapshot conflict guessed",
                "sql": "hashes only; normalized by sqlglot Trino rendering, no execution",
                "offline": True,
                "classification": (
                    "structural metadata only; key-path candidates do not prove "
                    "semantic or row equivalence"
                ),
                "coverage": (
                    "local JSON/JSONL with recognizable prefixes or "
                    "evaluation/snapshot/knowledge/golden paths"
                ),
                "limitations": (
                    "not a random sample; exclusions are not part of the comparison denominator"
                ),
            },
        }
        write_reports("compile-impact", result, args.full_out, args.summary_out)
        print(json.dumps({"stage": "finished", **summary}), flush=True)
    return 0


def failure_location(error: Exception) -> str:
    """Name the error and our code location, never its message, arguments or inputs."""
    location = "unknown"
    frame = error.__traceback__
    while frame is not None:
        code = frame.tb_frame.f_code
        if code.co_filename == __file__:
            location = f"{code.co_name}:{frame.tb_lineno}"
        frame = frame.tb_next
    return f"{type(error).__name__} at {location}"


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        raise SystemExit(
            f"compile comparison failed ({failure_location(error)}); "
            "no customer content was printed"
        ) from None
