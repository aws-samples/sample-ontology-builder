"""Revalidate legacy equality joins and prepare a local, reviewable knowledge candidate.

No knowledge or customer rows are written. --execute reads the source through the
existing bounded warehouse reader; without it the result is a read plan only.
"""

import argparse
import hashlib
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from core.analysis.athena import QueryResult
from core.analysis.link_dates import alignment_sql
from core.analysis.link_relationships import (
    CHILD_MEASURE_ROWS,
    Condition,
    Measurement,
    Pair,
    Relationship,
    fanout_sql,
    judge,
)
from core.analysis.profile import ident
from core.knowledge.model import (
    STORED,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)
from core.knowledge.sql import metric_sql, typed, with_row_rules
from core.knowledge.value_semantics import annotated
from core.query.join_contract import JoinVerification, comparison_supported, signature


def where(table: TableKnowledge) -> str:
    kinds = {c.name: c.type for c in table.columns}
    parts = [
        f"{ident(k)} = {typed(kinds.get(k, 'string'), v).sql(dialect='trino')}"
        for k, v in table.latest_partition.items()
    ]
    return " WHERE " + " AND ".join(parts) if parts else ""


def relation(snapshot: KnowledgeSnapshot, join: JoinKnowledge) -> Relationship:
    child, parent = snapshot.table(join.child_table), snapshot.table(join.parent_table)
    kinds = {c.name: c.type for c in parent.columns}
    return Relationship(
        child_table=f"{child.database}.{child.name}",
        parent_table=f"{parent.database}.{parent.name}",
        pairs=[Pair(child=c, parent=p) for c, p in join.pairs],
        evidence=[],
        parent_conditions=[
            Condition(column=c, value=v, data_type=kinds.get(c, "string"))
            for c, v in join.parent_conditions
        ],
    )


def compare_sql(before: KnowledgeSnapshot, after: KnowledgeSnapshot) -> list[dict[str, Any]]:
    def read(snapshot: KnowledgeSnapshot, metric: MetricKnowledge) -> dict[str, str]:
        try:
            return {"sql": metric_sql(with_row_rules(snapshot), metric)}
        except (ValueError, KeyError) as error:
            return {"error": str(error)}

    compared = []
    for metric in before.metrics:
        left, right = read(before, metric), read(after, metric)
        compared.append(
            {"metric": metric.id, "same": left == right, "before": left, "after": right}
        )
    return compared


def prepare(snapshot: KnowledgeSnapshot) -> tuple[KnowledgeSnapshot, dict[str, Any]]:
    candidate = annotated(snapshot.model_copy(deep=True))
    recovered, incomplete, normal = [], [], []
    for table in candidate.tables:
        for column in table.columns:
            for resolution in column.value_resolutions:
                if any(claim.meaning == "valid_code" for claim in resolution.claims):
                    normal.append(
                        {
                            "table": table.id,
                            "column": column.name,
                            "value": resolution.value,
                            "claims": [claim.model_dump() for claim in resolution.claims],
                        }
                    )
            value = column.proposed_no_value_marker
            if value is not None and value not in column.values:
                if column.values and column.proposed_no_value_share is not None:
                    column.values.append(value)
                    recovered.append(f"{table.id}.{column.name}")
                else:
                    incomplete.append(f"{table.id}.{column.name}")
        approved = {
            (e.get("column"), e.get("marker"), e.get("instead"))
            for e in snapshot.edits
            if e.get("kind") == "row_identity.add" and e.get("table") == table.id
        }
        inferred = [
            i for i in table.row_identities if (i.column, i.marker, i.instead) not in approved
        ]
        table.proposed_row_identities.extend(inferred)
        table.row_identities = [i for i in table.row_identities if i not in inferred]
    candidate = annotated(candidate)
    return candidate, {
        "project_id": snapshot.project_id,
        "base_version": snapshot.version,
        "observed_columns": sum(
            bool(c.value_observations) for t in candidate.tables for c in t.columns
        ),
        "source_defined_codes": normal,
        "restored_observed_values": recovered,
        "incomplete_enum_recovery": incomplete,
        "preserved_edits": len(snapshot.edits),
        "queries_executed": 0,
        "scanned_bytes": 0,
        "joins": [],
        "active_knowledge_changed": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--max-scanned-gib", type=float, default=64)
    parser.add_argument("--per-query-gib", type=float, default=8)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--compare-results", action="store_true")
    parser.add_argument("--aligned-days", type=int, default=3)
    args = parser.parse_args()
    if not 1 <= args.aligned_days <= 366:
        parser.error("--aligned-days must be between 1 and 366")
    raw = json.loads(args.snapshot.read_text())
    snapshot = KnowledgeSnapshot.model_validate(raw.get("snapshot", raw), context=STORED)
    candidate, report = prepare(snapshot)
    previous: dict[str, Any] = {}
    if args.resume and args.out.exists():
        prior = json.loads(args.out.read_text())
        if (prior["project_id"], prior["base_version"]) != (snapshot.project_id, snapshot.version):
            raise ValueError("Resume requires the same project and snapshot version")
        previous = {
            entry["join"]: entry
            for entry in prior["joins"]
            if entry["status"] in {"verified", "rejected"}
        }
        for key in ("queries_executed", "scanned_bytes", "failed_scan_reserve_bytes"):
            if key in prior:
                report[key] = prior[key]
        report["result_comparison"] = prior.get("result_comparison", [])
    readers: dict[str, Any] = {}
    cap = int(args.max_scanned_gib * 1024**3)

    def save() -> None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2))

    def query(source: str, sql: str) -> QueryResult:
        from gold_derive import Warehouse

        if report["scanned_bytes"] >= cap:
            raise ValueError("Total scan budget exhausted")
        if source not in readers:
            readers[source] = Warehouse(
                snapshot.project_id, source, min(args.per_query_gib, args.max_scanned_gib)
            )
        reader = readers[source]
        reader.cap = min(int(args.per_query_gib * 1024**3), cap - report["scanned_bytes"])
        answer = reader.run(sql)
        report["queries_executed"] += 1
        if isinstance(answer, str):
            # The legacy reader does not expose failed-query billing. Reserve its full
            # cap rather than pretending failed reads cost nothing.
            report["scanned_bytes"] += reader.cap
            report["failed_scan_reserve_bytes"] = (
                report.get("failed_scan_reserve_bytes", 0) + reader.cap
            )
            raise ValueError(answer)
        if not isinstance(answer, QueryResult):
            raise TypeError("Expected a complete query result")
        report["scanned_bytes"] += answer.scanned_bytes
        return answer

    kept = []
    for original in snapshot.joins:
        child, parent = snapshot.table(original.child_table), snapshot.table(original.parent_table)
        rel = relation(snapshot, original)
        sql = fanout_sql(rel, where(child), where(parent))
        entry: dict[str, Any] = {"join": original.id, "sql": sql, "status": "not_executed"}
        prior = previous.get(original.id)
        if (
            prior
            and prior["sql"] == sql
            and (
                not original.aligned_on
                or len(prior.get("verification", {}).get("aligned_days", [])) == args.aligned_days
            )
        ):
            entry = prior
            if prior["status"] == "verified":
                proof = JoinVerification.model_validate(prior["verification"])
                proof = proof.model_copy(
                    update={"project_id": snapshot.project_id, "source_id": child.source_id}
                )
                entry["verification"] = proof.model_dump(mode="json")
                measured = Measurement.model_validate(prior["measurement"])
                judge(rel, measured)
                kept.append(
                    original.model_copy(
                        update={
                            "verification": proof,
                            "parent_unique": True,
                            "inner_safe": bool(rel.inner_safe) and not proof.child_sampled,
                            "cardinality": "N:1" if proof.child_sampled else rel.cardinality,
                            "coverage": measured.child_containment,
                        }
                    )
                )
            report["joins"].append(entry)
            continue
        if args.execute:
            try:
                child_types = {c.name: c.type for c in child.columns}
                parent_types = {c.name: c.type for c in parent.columns}
                if any(
                    not comparison_supported(child_types.get(c, ""), parent_types.get(p, ""))
                    for c, p in original.pairs
                ):
                    raise ValueError("Key coercion needs an explicit comparison policy")
                answer = query(child.source_id, sql)
                measured = Measurement(
                    **dict(
                        zip(
                            list(Measurement.model_fields)[:10],
                            [int(v or 0) for v in answer.rows[0]],
                            strict=True,
                        )
                    )
                )
                judge(rel, measured)
                proof = JoinVerification(
                    project_id=snapshot.project_id,
                    source_id=child.source_id,
                    signature=signature(original.pairs, original.parent_conditions),
                    measured_at=datetime.now(UTC),
                    child_scope=where(child),
                    parent_scope=where(parent),
                    child_sampled=not (
                        child.rows == measured.child_rows
                        and measured.child_rows < CHILD_MEASURE_ROWS
                    ),
                    parent_partition=parent.latest_partition,
                    child_types={
                        c.name: c.type
                        for c in child.columns
                        if c.name in {p[0] for p in original.pairs}
                    },
                    parent_types={
                        c.name: c.type
                        for c in parent.columns
                        if c.name
                        in {p[1] for p in original.pairs}
                        | {p[0] for p in original.parent_conditions}
                    },
                )
                if rel.status == "join" and original.aligned_on:
                    cday, pday = original.aligned_on
                    raw_day = min(child.latest_partition[cday], parent.latest_partition[pday])
                    day = (
                        date.fromisoformat(raw_day)
                        if "-" in raw_day
                        else datetime.strptime(raw_day, "%Y%m%d").date()
                    )
                    days = [
                        (day - timedelta(days=n)).strftime(
                            "%Y-%m-%d" if "-" in raw_day else "%Y%m%d"
                        )
                        for n in range(args.aligned_days)
                    ]
                    aligned = query(
                        child.source_id,
                        alignment_sql(rel, (cday, raw_day), (pday, raw_day), days, True),
                    )
                    counts = [int(v or 0) for v in aligned.rows[0]]
                    if counts[2] > 1:
                        rel.status = "shared_domain"
                    proof.aligned_days = days
                    entry["aligned_measurement"] = counts
                entry.update(
                    status="verified" if rel.status == "join" else "rejected",
                    measurement=measured.model_dump(),
                    verification=proof.model_dump(mode="json"),
                )
                if rel.status == "join":
                    kept.append(
                        original.model_copy(
                            update={
                                "verification": proof,
                                "parent_unique": True,
                                "inner_safe": bool(rel.inner_safe) and not proof.child_sampled,
                                "cardinality": "N:1" if proof.child_sampled else rel.cardinality,
                                "coverage": measured.child_containment,
                            }
                        )
                    )
            except Exception as error:
                entry.update(status="unverified", error=str(error))
        else:
            kept.append(original)
        report["joins"].append(entry)
        save()
        print(
            f"{len(report['joins'])}/{len(snapshot.joins)} {original.id}: {entry['status']}",
            flush=True,
        )
    if args.execute:
        candidate.joins = kept
        candidate.schema_version = 4
    report["sql_comparison"] = compare_sql(snapshot, candidate)
    report["sql_differences"] = sum(not row["same"] for row in report["sql_comparison"])
    if args.execute and args.compare_results:
        results = {row["metric"]: row for row in report.get("result_comparison", [])}
        from core.analysis.profile import literal

        for comparison in report["sql_comparison"]:
            if (
                comparison["same"]
                or "sql" not in comparison["before"]
                or "sql" not in comparison["after"]
            ):
                continue
            digest = hashlib.sha256(json.dumps(comparison, sort_keys=True).encode()).hexdigest()
            if results.get(comparison["metric"], {}).get(
                "digest"
            ) == digest and "same" in results.get(comparison["metric"], {}):
                continue
            metric = next(m for m in snapshot.metrics if m.id == comparison["metric"])
            sql = " UNION ALL ".join(
                f"SELECT {literal(side)} AS stage, CAST(value AS VARCHAR) AS value FROM "
                f"({comparison[side]['sql']}) AS measured"
                for side in ("before", "after")
            )
            result: dict[str, Any] = {"metric": metric.id, "digest": digest}
            try:
                answer = query(snapshot.table(metric.table).source_id, sql)
                values = {row[0]: row[1] for row in answer.rows}
                if set(values) != {"before", "after"}:
                    raise ValueError("Both result rows were not returned")
                result.update(values=values, same=values["before"] == values["after"])
            except Exception as error:
                result["error"] = str(error)
            results[metric.id] = result
            report["result_comparison"] = list(results.values())
            save()
            print(f"metric {metric.id}: {result.get('same', 'unverified')}", flush=True)
    report["verified"] = sum(row["status"] == "verified" for row in report["joins"])
    report["rejected"] = sum(row["status"] == "rejected" for row in report["joins"])
    report["unverified"] = sum(row["status"] == "unverified" for row in report["joins"])
    report["candidate_is_complete"] = (
        args.execute
        and not report["unverified"]
        and not any("error" in row for row in report.get("result_comparison", []))
    )
    save()
    args.out.with_suffix(".candidate.json").write_text(candidate.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
