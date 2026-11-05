"""Isolated, offline compiler subprocess for compile_impact.py.

Only anonymous IDs, status codes, structural classifications and SQL hashes leave this
process. The input manifest stays in the controller's temporary directory.
"""

import argparse
import contextlib
import hashlib
import importlib
import io
import json
import logging
import signal
import socket
import sys
from pathlib import Path
from typing import Any


def hashed(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def block_network(*_args: Any, **_kwargs: Any) -> Any:
    raise RuntimeError("network is disabled in the compiler comparison")


def sql_hashes(sql: str) -> dict[str, str]:
    import sqlglot

    tree = sqlglot.parse_one(sql, read="trino")
    normalized = tree.sql(dialect="trino", pretty=False, normalize=True)
    return {"sql_hash": hashed(sql), "normalized_sql_hash": hashed(normalized)}


def _verified_key(table: Any, columns: list[str]) -> bool:
    if table.temporal_partition_keys or table.latest_partition:
        return False
    wanted = set(columns)
    candidates = [set(key) for key in table.unique_sets]
    if table.key_verified:
        candidates.append(set(table.key_columns))
    return bool(wanted) and wanted in candidates


def ambiguity_cause(snapshot: Any, paths: list[list[str]]) -> str:
    """Structural evidence only; this never establishes equality of result rows."""
    if len(paths) < 2:
        return "unknown"
    joins = {join.id: join for join in snapshot.joins}
    tables = {table.id: table for table in snapshot.tables}
    try:
        chains = [[joins[name] for name in path] for path in paths]
    except KeyError:
        return "unknown"
    if any(not chain for chain in chains):
        return "unknown"
    definitions = [
        [
            (
                join.child_table,
                join.parent_table,
                sorted(join.pairs),
                sorted(join.parent_conditions),
                join.aligned_on,
            )
            for join in chain
        ]
        for chain in chains
    ]
    if len({hashed(value) for value in definitions}) == 1:
        return "equivalent_key_path_candidate"
    if all(len(chain) == 1 for chain in chains):
        direct = [chain[0] for chain in chains]
        if (
            len({(j.child_table, j.parent_table) for j in direct}) == 1
            and all(_verified_key(tables[j.parent_table], [p for _, p in j.pairs]) for j in direct)
            and (
                len({tuple(sorted(j.parent_conditions)) for j in direct}) > 1
                or (
                    len({tuple(sorted(c for c, _ in j.pairs)) for j in direct}) > 1
                    and all(
                        not _verified_key(tables[j.child_table], [c for c, _ in j.pairs])
                        for j in direct
                    )
                )
            )
        ):
            return "different_role_keys"
    mappings = []
    for chain in chains:
        mapping: dict[str, str] = {}
        for i, join in enumerate(chain):
            if (
                join.cardinality != "1:1"
                or join.parent_conditions
                or join.aligned_on
                or not _verified_key(tables[join.child_table], [c for c, _ in join.pairs])
                or not _verified_key(tables[join.parent_table], [p for _, p in join.pairs])
            ):
                return "unknown"
            step = dict(join.pairs)
            if i == 0:
                mapping = step
            elif not set(mapping.values()) <= step.keys():
                return "unknown"
            else:
                mapping = {origin: step[current] for origin, current in mapping.items()}
        mappings.append(mapping)
    return (
        "equivalent_key_path_candidate"
        if len({hashed(mapping) for mapping in mappings}) == 1
        else "unknown"
    )


def ambiguity(snapshot: Any, spec: Any, params: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {"disposition": "refusal", "cause": "unknown", "options": 0}
    try:
        choice = importlib.import_module("core.query.join_choice")
        candidates = importlib.import_module("core.query.plan.resolve_tables").candidate_paths
        paths = [
            list(path) for path in candidates(snapshot, params.get("start"), params.get("goal"))
        ]
        if len(paths) <= 8:
            result["cause"] = ambiguity_cause(snapshot, paths)
        offered = choice.offer(snapshot, spec, params)
        if offered is not None:
            fields = {
                option.join_path.field for option in offered.options if option.join_path is not None
            }
            complete = all(option.join_path is not None for option in offered.options)
            if complete and len(fields) == 1 and 2 <= len(offered.options) <= 8:
                result.update(disposition="clarification", options=len(offered.options))
    except Exception:
        # Old compilers have no choice API; malformed or oversized offers stay refusals.
        pass
    return result


def with_pins(snapshot: Any, pins: dict[str, Any] | None) -> Any:
    """The same recorded data clock is applied to both compiler inputs."""
    if not pins:
        return snapshot
    aliases = snapshot.table_aliases
    entries = {aliases.get(name, name): value for name, value in pins.get("tables", {}).items()}
    tables = []
    for table in snapshot.tables:
        pin = entries.get(table.id)
        tables.append(
            table.model_copy(
                update={
                    "latest_partition": pin.get("latest_partition") or {},
                    "newest_date": pin.get("newest_date"),
                    "earliest_date": pin.get("earliest_date") or table.earliest_date,
                }
            )
            if pin
            else table
        )
    result = snapshot.model_copy(update={"tables": tables})
    result._data_availability = {
        name: {"state": pin.get("availability", "unknown"), "as_of": pin["availability_as_of"]}
        for name, pin in entries.items()
        if pin.get("availability_as_of")
    }
    return result


def expired(_signum: int, _frame: Any) -> None:
    raise TimeoutError()


def run(manifest: dict[str, Any], timeout: float) -> list[dict[str, Any]]:
    from datetime import date

    model = importlib.import_module("core.knowledge.model")
    contract = importlib.import_module("core.query.spec")
    plan = importlib.import_module("core.query.plan")
    settle = importlib.import_module("core.query.settle")
    snapshots: dict[str, Any] = {}
    invalid: set[str] = set()
    for key, value in manifest["snapshots"].items():
        try:
            snapshots[key] = model.KnowledgeSnapshot.model_validate(
                value, context=getattr(model, "STORED", None)
            )
        except Exception:
            invalid.add(key)
    results = []
    signal.signal(signal.SIGALRM, expired)
    for case in manifest["cases"]:
        record: dict[str, Any] = {"case_hash": case["case_hash"]}
        parsing = True
        signal.setitimer(signal.ITIMER_REAL, timeout)
        try:
            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                if case["snapshot_hash"] in invalid:
                    raise ValueError("unreadable snapshot")
                snapshot = with_pins(snapshots[case["snapshot_hash"]], case.get("pins"))
                spec = contract.QuerySpec.model_validate(
                    case["spec"], context=getattr(model, "STORED", None)
                )
                compiled_spec = spec
                today = date.fromisoformat(case["day"])
                parsing = False
                sensed = settle.by_sense(snapshot, spec)
                if sensed.refused:
                    record.update(status="refused", code=sensed.code or "sense.refused")
                else:
                    compiled_spec = sensed.spec
                    compiled = plan.compile_plan(
                        snapshot,
                        sensed.spec,
                        today_is=today,
                        question=case.get("question") or None,
                        sense_read=sensed.read,
                    )
                    record.update(status="compiled", **sql_hashes(compiled.sql))
        except plan.PlanRefusal as error:
            code = error.code
            record.update(
                status="ambiguous"
                if code == "path.ambiguous"
                else "unsupported"
                if code in {"plan.unplanned", "period.relative_unresolved"}
                else "refused",
                code=code,
            )
            if code == "path.ambiguous":
                record.update(ambiguity(snapshot, compiled_spec, error.params))
        except TimeoutError:
            record["status"] = "timeout"
        except ValueError, KeyError, TypeError:
            record["status"] = "invalid_input" if parsing else "exception"
        except Exception:
            record["status"] = "exception"
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
        results.append(record)
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--packages", required=True, type=Path)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--timeout", type=float, default=10)
    args = parser.parse_args()
    sys.path.insert(0, str(args.packages))
    logging.disable(logging.CRITICAL)
    socket.create_connection = block_network
    socket.socket.connect = block_network  # type: ignore[method-assign]
    socket.socket.connect_ex = block_network  # type: ignore[method-assign]
    args.out.write_text(json.dumps(run(json.loads(args.input.read_text()), args.timeout)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
