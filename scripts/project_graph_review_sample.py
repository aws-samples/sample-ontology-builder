"""Prepare a blind human-review sample from frozen originals, not linker predictions."""

import argparse
import csv
import hashlib
import json
from pathlib import Path
from typing import Any


def prepare(baseline: Path, output: Path) -> dict[str, Any]:
    snapshot_path = baseline / "mx-active-snapshot.json"
    snapshot = json.loads(snapshot_path.read_text())
    documents = json.loads((baseline / "mx-documents.json").read_text())["documents"]
    contexts = [json.loads(path.read_text()) for path in sorted(baseline.glob("context-*.json"))]
    tables = {t["id"]: t for t in snapshot["tables"]}
    physical = {f"{t['database']}.{t['name']}": t for t in tables.values()}
    bindings = [b for revision in contexts for b in revision["context"]["bindings"]]
    rows = []
    hashes = {}
    for document in sorted(documents, key=lambda d: d["id"]):
        path = baseline / f"{document['id']}-analysis.json"
        analysis = json.loads(path.read_text())
        hashes[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
        proofs = []
        for binding in bindings:
            if binding["material"] != document["id"] or not binding["targets"]:
                continue
            if not binding["accepted"] or binding["status"] != "exact":
                continue
            target = binding["targets"][0]
            table = tables.get(target["table"]) or physical.get(target["table"])
            if table:
                proofs.append(
                    (
                        binding["claim"]["citation"],
                        table,
                        target.get("column", ""),
                        "prior_approved_binding",
                    )
                )
        if not proofs:
            candidates = sorted(tables.values(), key=lambda t: t["id"])
            evidence = [
                e for concept in analysis.get("class_proposals", []) for e in concept["evidence"]
            ] + [s["evidence"] for s in analysis.get("statements", [])]
            for index, proof in enumerate(evidence[:30]):
                table = candidates[
                    int(hashlib.sha256(f"{document['id']}:{index}".encode()).hexdigest()[:8], 16)
                    % len(candidates)
                ]
                proofs.append((proof, table, "", "independent_unresolved_pair"))
        if not proofs:
            raise ValueError(f"No grounded sample for {document['id']}")
        for index in range(15):
            proof, table, column, stratum = proofs[index % len(proofs)]
            rows.append(
                {
                    "pair_id": hashlib.sha256(f"{document['id']}:{index}".encode()).hexdigest()[
                        :16
                    ],
                    "document": document["name"],
                    "document_id": document["id"],
                    "analysis_version": document["analysis_version"],
                    "segment": proof["segment"],
                    "quote": proof["quote"],
                    "table_id": table["id"],
                    "table": f"{table['database']}.{table['name']}",
                    "table_label": table.get("label", ""),
                    "column": column,
                    "stratum": stratum,
                    "expected_relation": "",
                    "db_link_supported": "",
                    "reason": "",
                    "reviewer": "",
                    "second_reviewer": "",
                }
            )
    output.mkdir(parents=True, exist_ok=True)
    with (output / "review-pairs.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    report = {
        "status": "awaiting_human_judgment",
        "project": snapshot["project_id"],
        "knowledge_version": snapshot["version"],
        "snapshot_sha256": hashlib.sha256(snapshot_path.read_bytes()).hexdigest(),
        "pairs": len(rows),
        "documents": len(documents),
        "analysis_hashes": hashes,
        "linker_predictions_used": False,
        "instructions": (
            "Judge from originals and the pinned DB, then obtain an independent second review. "
            "Use expected_relation=same_concept/explains/distinct/insufficient. "
            "Only mark db_link_supported=yes when current evidence supports a DB link. "
            "Strata are sampling provenance, not ground-truth labels. "
            "Expand the sample if fewer than 30 supported and 30 distinct pairs are confirmed."
        ),
    }
    (output / "manifest.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    report = prepare(args.baseline, args.output)
    print(json.dumps({k: report[k] for k in ("status", "pairs", "documents", "knowledge_version")}))
