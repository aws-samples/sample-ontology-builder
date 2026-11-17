"""How much of the knowledge a question needed each step of the access keeps: the
entry points (exact names, the knowledge search, BM25), the tables linked, the columns
the prompt's detail keeps, and the prompt's size. Against a gold of right answers' tables
and columns (knowledge_access_gold.py). No model call but Nova's query embedding.

    uv run python scripts/knowledge_access_recall.py <project_id> <gold.jsonl> <out.json>
        [--pick tables|cards]

A step's recall is the share of the gold's tables (columns) it holds; "complete" the share
of questions holding every one. The report names the project's tables: docs/local.
"""

import argparse
import json
import statistics
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent))


# A table of a confirmed partitioned family (knowledge/partitions.confirmed) stands for the
# family: a spec reads one member combined and the compiler reads them all, so the prompt
# needs one member, while the gold's SQL names every one.
_FAMILY: dict[str, str] = {}


def _canon(item: str) -> str:
    table, dot, column = item.partition(".")
    return _FAMILY.get(table, table) + dot + column


def _share(found: set[str], wanted: list[str]) -> float:
    want = {_canon(w) for w in wanted}
    return len({_canon(f) for f in found} & want) / len(want) if want else 1.0


def main(argv: list[str]) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("project")
    parser.add_argument("gold")
    parser.add_argument("out")
    parser.add_argument("--pick", action="store_true", help="also ask the model's table pick")
    args = parser.parse_args(argv)
    from knoria_ops import deployed_settings

    from adapters.models.document_embeddings import DocumentEmbeddings
    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from adapters.persistence.search_backends import backend, search_index
    from application.knowledge.knowledge_search import KnowledgeSearch
    from application.knowledge.knowledge_store import find_version, load_snapshot
    from core.knowledge.partitions import confirmed
    from core.query import intent, linking
    from core.query.context import estimated_tokens
    from core.query.prompt_knowledge import detail, needed_tables
    from core.query.seeds import named, named_widely

    settings = deployed_settings()
    artifacts = S3ArtifactStore(settings.artifact_bucket)
    knowledge = DynamoKnowledgeRepository(settings.table_name)
    index = search_index(settings, search=True)
    if index is None:
        sys.exit("The deployed API names no search index")
    search = KnowledgeSearch(
        artifacts,
        index,
        DocumentEmbeddings(
            settings.document_embedding_model, settings.document_embedding_region, interactive=True
        ),
        settings.document_embedding_model,
        backend=backend(settings),
    )
    client = None
    if args.pick:
        from adapters.models.bedrock import question_client

        client = question_client()
    cases = [json.loads(line) for line in Path(args.gold).read_text().splitlines() if line]
    snapshots: dict[int, Any] = {}
    rows = []
    for case in cases:
        version = case["version"]
        if version not in snapshots:
            held = find_version(knowledge, args.project, version)
            if held is None:
                sys.exit(f"no knowledge v{version}")
            snapshots[version] = load_snapshot(artifacts, held)
        snap = snapshots[version]
        _FAMILY.clear()
        _FAMILY.update({member: min(family) for member, family in confirmed(snap).items()})
        question = case["question"]
        exact = named(snap, question)
        found = search.find(snap, question)
        bm25 = [i for i, _ in linking.index_for(snap).rank(question)][:8]
        searched_tables = (
            found.table_ids(snap) | {c.rsplit(".", 1)[0] for c in found.columns} | found.tables
        )
        picked: list[str] = []
        if client is not None:
            picked, _ = linking.pick_tables(question, snap, client, settings.llm_model_id)
        roots = [*exact.table_ids(snap), *found.tables]
        linked = needed_tables(snap, [*roots, *bm25, *picked], question)
        lean = needed_tables(snap, [*roots, *picked], question) if picked else set()
        chosen = linking.Linked(
            frozenset(linked),
            linking.tier0(snap),
            8,
            question=question,
            seeds=exact,
            found=found | named_widely(snap, question),
        )
        fitted = intent.fitted_catalog(linking.linked(snap, chosen))
        kept_full = detail(snap, linked, question, seeds=exact, found=chosen.found)
        kept_compact = detail(snap, linked, question, compact=True, seeds=exact, found=chosen.found)

        def columns(shown: Any) -> set[str]:
            return {f"{t.id}.{c.name}" for t in shown.tables for c in t.columns}

        def size(shown: Any) -> int:
            return estimated_tokens(
                "CATALOG " + json.dumps(intent.catalog(shown), ensure_ascii=False)
            )

        core = set(picked) | exact.table_ids(snap) | found.tables
        lean_tables = lean or linked
        lean_full = detail(snap, lean_tables, question, seeds=exact, found=chosen.found)
        lean_whole = detail(
            snap, lean_tables, question, compact=True, seeds=exact, found=chosen.found, whole=core
        )
        tier_full = estimated_tokens(json.dumps(linking.tier0(snap), ensure_ascii=False))
        tier_short = estimated_tokens(
            json.dumps([[t.id, t.label] for t in snap.tables], ensure_ascii=False)
        )

        whole_fit = intent.fitted_catalog(snap)
        whole_tokens = estimated_tokens((whole_fit.text or "") + (whole_fit.detail or ""))
        production: dict[str, Any] = {}
        if client is not None:
            # The paths as a question runs them: link() and the prompt's fitting.
            for mode in ("wide", "lean"):
                made = linking.link(
                    question, snap, client, settings.llm_model_id, found=found, lean=mode == "lean"
                )
                fit = intent.fitted_catalog(linking.linked(snap, made))
                text = fit.detail or ""
                body = (
                    json.loads(text[text.find("CATALOG ") + len("CATALOG ") :])
                    if "CATALOG " in text
                    else {}
                )
                shown_columns = {
                    f"{t['id']}.{c['name']}"
                    for t in body.get("tables", [])
                    for c in t.get("columns", [])
                }
                production[mode] = {
                    "tables": _share(set(made.tables), case["tables"]),
                    "columns": _share(shown_columns, case["columns"]),
                    "linked": len(made.tables),
                    "tokens": estimated_tokens((fit.text or "") + text),
                }
        rows.append(
            {
                "case": case["case_id"],
                "question": question,
                "gold_tables": case["tables"],
                "steps": {
                    "exact": _share(exact.table_ids(snap), case["tables"]),
                    "search": _share(searched_tables, case["tables"]),
                    "bm25_top8": _share(set(bm25), case["tables"]),
                    "linked": _share(linked, case["tables"]),
                    "picked": _share(set(picked), case["tables"]),
                    "lean": _share(lean, case["tables"]),
                },
                "lean_tables": len(lean),
                "columns": {
                    "detail": _share(columns(kept_full), case["columns"]),
                    "compact": _share(columns(kept_compact), case["columns"]),
                    "lean_full": _share(columns(lean_full), case["columns"]),
                    "lean_whole": _share(columns(lean_whole), case["columns"]),
                },
                "tokens": {
                    "detail": size(kept_full),
                    "lean_full": size(lean_full),
                    "lean_whole": size(lean_whole),
                    "tier0": tier_full,
                    "tier0_short": tier_short,
                },
                "missed_columns": sorted(
                    {_canon(c) for c in case["columns"]} - {_canon(c) for c in columns(lean_whole)}
                ),
                "linked_tables": len(linked),
                "prompt_tokens": estimated_tokens((fitted.text or "") + (fitted.detail or "")),
                "missed_by_linking": sorted(
                    {_canon(t) for t in case["tables"]} - {_canon(t) for t in linked}
                ),
                "production": production,
                "whole_tokens": whole_tokens,
            }
        )
        print(
            case["case_id"][-8:],
            json.dumps(rows[-1]["steps"]),
            rows[-1]["prompt_tokens"],
            file=sys.stderr,
        )

    def summary(key: str, step: str) -> dict[str, float]:
        values = [r[key][step] for r in rows]
        return {
            "recall": round(statistics.mean(values), 3),
            "complete": round(sum(v == 1.0 for v in values) / len(values), 3),
        }

    production_summary = {
        mode: {
            key: round(statistics.mean(r["production"][mode][key] for r in rows), 3)
            for key in ("tables", "columns", "linked", "tokens")
        }
        | {
            "complete": round(
                sum(
                    r["production"][mode]["tables"] == 1.0
                    and r["production"][mode]["columns"] == 1.0
                    for r in rows
                )
                / len(rows),
                3,
            ),
            "tokens_median": statistics.median(r["production"][mode]["tokens"] for r in rows),
        }
        for mode in ("wide", "lean")
        if rows and rows[0]["production"]
    }
    report = {
        "production": production_summary,
        "whole_tokens_median": statistics.median(r["whole_tokens"] for r in rows),
        "project": args.project,
        "cases": len(rows),
        "tables": {
            s: summary("steps", s)
            for s in ("exact", "search", "bm25_top8", "picked", "lean", "linked")
        },
        "lean_tables_median": statistics.median(r["lean_tables"] for r in rows),
        "columns": {
            s: summary("columns", s) for s in ("detail", "compact", "lean_full", "lean_whole")
        },
        "tokens_median": {
            k: statistics.median(r["tokens"][k] for r in rows)
            for k in ("detail", "lean_full", "lean_whole", "tier0", "tier0_short")
        },
        "linked_tables_median": statistics.median(r["linked_tables"] for r in rows),
        "prompt_tokens_median": statistics.median(r["prompt_tokens"] for r in rows),
        "rows": rows,
    }
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=1))
    print(
        json.dumps({k: v for k, v in report.items() if k != "rows"}, ensure_ascii=False, indent=1)
    )


if __name__ == "__main__":
    main(sys.argv[1:])
