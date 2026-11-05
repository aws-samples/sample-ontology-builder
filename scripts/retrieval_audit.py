"""Offline production-fit retrieval audit; no model, SQL or AWS calls.

Cases supply independent requirements, not inferred correctness from a prior answer.
Optional model_tables are supplied picks; their declared origin is recorded separately.
Only hashes and aggregate counts leave this script. Mention candidates are observational.
"""

import argparse
import hashlib
import json
import time
from pathlib import Path
from typing import Any

from ontology_mentions import MentionIndex, seed_tables

from core.knowledge.model import KnowledgeSnapshot
from core.query.context import ContextTooLarge, estimated_tokens
from core.query.follow_up import TEST_LABEL
from core.query.intent import catalog, fitted_catalog
from core.query.linking import Linked, index_for, linked, needed, tier0
from core.query.prompt_knowledge import needed_tables


def _id(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def catalog_from_fit(
    snapshot: KnowledgeSnapshot,
    seeds: set[str],
    question: str,
    *,
    force_linked: bool = True,
) -> tuple[Any, Any]:
    view = snapshot
    if force_linked:
        chosen = needed_tables(snapshot, seeds, question)
        view = linked(
            snapshot, Linked(frozenset(chosen), tier0(snapshot), len(seeds), question=question)
        )
    fitted = fitted_catalog(view)
    text = fitted.detail or fitted.text
    marker = 0 if text.startswith("CATALOG ") else text.find("\nCATALOG ") + 1
    if not text[marker:].startswith("CATALOG "):
        raise ValueError("Fitted catalog missing")
    return json.loads(text[marker + len("CATALOG ") :]), fitted


def requirement_present(
    current: dict[str, Any], full: dict[str, Any], requirement: dict[str, Any]
) -> bool:
    kind = requirement["kind"]
    id_ = requirement.get("id", "")
    if kind in {"table", "metric", "join", "term"}:
        group, field = {
            "table": ("tables", "id"),
            "metric": ("metrics", "id"),
            "join": ("joins", "id"),
            "term": ("terms", "term"),
        }[kind]
        expected = next((item for item in full.get(group, []) if item[field] == id_), None)
        found = next((item for item in current.get(group, []) if item[field] == id_), None)
        if expected is None:
            raise ValueError("Requirement does not exist in full catalog")
        if kind == "table":
            return found is not None
        if kind == "metric" and found is not None:

            def alternatives(body: dict[str, Any], item: dict[str, Any]) -> set[str]:
                alternatives = set(item.get("alike", []))
                for members in body.get("alike", []):
                    if item["id"] in members:
                        alternatives.update(members)
                return alternatives - {item["id"]}

            return {k: v for k, v in found.items() if k != "alike"} == {
                k: v for k, v in expected.items() if k != "alike"
            } and alternatives(current, found) == alternatives(full, expected)
        return bool(found == expected)
    if kind not in {"column", "code", "literal"}:
        raise ValueError("Unknown requirement kind")

    def column(value: dict[str, Any]) -> dict[str, Any] | None:
        table = next((t for t in value.get("tables", []) if t["id"] == requirement["table"]), None)
        return (
            next((c for c in table["columns"] if c["name"] == requirement["column"]), None)
            if table
            else None
        )

    expected_column, found_column = column(full), column(current)
    if expected_column is None:
        raise ValueError("Required column does not exist in full catalog")
    if kind == "column":
        return found_column is not None
    if kind == "literal":
        value = requirement["value"]
        if value in expected_column.get("value_labels", {}):
            return bool(
                found_column
                and found_column.get("value_labels", {}).get(value)
                == expected_column["value_labels"][value]
            )
        if value not in expected_column.get("values", []):
            raise ValueError("Required literal is not represented on this column")
        return bool(found_column and value in found_column.get("values", []))
    domain = requirement["domain"]
    value = requirement["value"]
    expected_codes = full.get("code_lists", {}).get(domain, {})
    if expected_column.get("code_list") != domain or value not in expected_codes:
        raise ValueError("Required code does not belong to this column and domain")
    codes = current.get("code_lists", {}).get(domain, {})
    return bool(
        found_column
        and found_column.get("code_list") == domain
        and value in codes
        and codes[value] == expected_codes[value]
    )


def audit(
    snapshot: KnowledgeSnapshot,
    cases: list[dict[str, Any]],
    most: int = 8,
    *,
    catalog_mode: str = "forced_linked",
) -> dict[str, Any]:
    if most < 1 or not cases:
        raise ValueError("A positive candidate count and nonempty independent cases are required")
    if catalog_mode not in {"forced_linked", "production"}:
        raise ValueError("Unknown catalog mode")
    linking_needed = needed(snapshot)
    force_linked = catalog_mode == "forced_linked" or linking_needed
    began = time.perf_counter()
    bm25, mentions = index_for(snapshot), MentionIndex(snapshot)
    preparation_ms = (time.perf_counter() - began) * 1000
    full = catalog(snapshot)
    known = {t.id for t in snapshot.tables}
    rows = []
    for case in cases:
        question = TEST_LABEL.sub(" ", case["question"]).strip() or case["question"]
        requirements = case["requirements"]
        if not requirements:
            raise ValueError("Cases require explicit independent requirements")
        for requirement in requirements:
            if not requirement_present(full, full, requirement):
                raise ValueError("Invalid requirement")
        lexical = {id_ for id_, _ in bm25.rank(question)[:most]}
        hits = mentions.find(question)
        observed = seed_tables(hits)
        methods = {
            "bm25": lexical,
            "mentions": observed,
            "bm25+mentions": lexical | observed,
        }
        if "model_tables" in case:
            picked = set(case["model_tables"])
            if not picked <= known:
                raise ValueError("Recorded model picks contain unavailable tables")
            methods.update(
                {
                    "model": picked,
                    "bm25+model": lexical | picked,
                    "bm25+model+mentions": lexical | picked | observed,
                }
            )
        for method, seeds in methods.items():
            started = time.perf_counter()
            row: dict[str, Any] = {
                "case_hash": _id(case.get("identity", question)),
                "retriever": method,
                "seed_count": len(seeds),
                "required": len(requirements),
                "by_kind": {
                    kind: {
                        "required": sum(req["kind"] == kind for req in requirements),
                        "preserved": 0,
                    }
                    for kind in sorted({req["kind"] for req in requirements})
                },
            }
            if "model" in method:
                origin = case.get("model_tables_origin", "unspecified")
                row["model_tables_origin"] = (
                    origin if origin in {"recorded", "synthetic_fixture"} else "unspecified"
                )
            try:
                actual, fitted = catalog_from_fit(
                    snapshot, seeds, question, force_linked=force_linked
                )
                preserved = [requirement_present(actual, full, req) for req in requirements]
                kinds = {req["kind"] for req in requirements}
                row.update(
                    fit=True,
                    preserved=sum(preserved),
                    complete=all(preserved),
                    by_kind={
                        kind: {
                            "required": sum(req["kind"] == kind for req in requirements),
                            "preserved": sum(
                                found
                                for req, found in zip(requirements, preserved, strict=True)
                                if req["kind"] == kind
                            ),
                        }
                        for kind in sorted(kinds)
                    },
                    catalog_hash=_id(actual),
                    catalog_tokens=estimated_tokens(fitted.text + fitted.detail),
                    tables_shown=len(actual["tables"]),
                    dropped=list(fitted.dropped),
                )
            except ContextTooLarge:
                row.update(fit=False, preserved=0, complete=False)
            row["fit_ms"] = round((time.perf_counter() - started) * 1000, 3)
            rows.append(row)
    return {
        "schema": 1,
        "mode": "offline observation; production selection unchanged",
        "catalog_mode": catalog_mode,
        "production_linking_needed": linking_needed,
        "snapshot_hash": _id(snapshot.model_dump(mode="json")),
        "case_set_hash": _id(cases),
        "most": most,
        "tables": len(known),
        "cases": len(cases),
        "preparation_ms": round(preparation_ms, 3),
        "rows": rows,
        "limitations": [
            "Explicit requirements must be independently reviewed; this does not grade answers.",
            "Supplied picks do not measure a fresh model; each model row identifies their origin.",
            "Catalog tokens exclude surrounding instructions and the tool schema.",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument(
        "--cases", type=Path, required=True, help="JSON list with independent requirements"
    )
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--most", type=int, default=8)
    parser.add_argument(
        "--catalog-mode", choices=["forced_linked", "production"], default="forced_linked"
    )
    args = parser.parse_args()
    snapshot = KnowledgeSnapshot.model_validate_json(args.snapshot.read_text())
    result = audit(
        snapshot,
        json.loads(args.cases.read_text()),
        args.most,
        catalog_mode=args.catalog_mode,
    )
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"cases": result["cases"], "observations": len(result["rows"])}))


if __name__ == "__main__":
    main()
