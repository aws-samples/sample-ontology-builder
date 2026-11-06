"""How often schema linking finds the tables a question needs, at scale; no model call.

    uv run python scripts/linking_bench.py SNAPSHOT.json --cases CASES.jsonl \\
        [--specs SPECS.json] --groups 1 6 12 30 [--out OUT.json]

Two answer sets, reported apart:
- gold: each eval case's gold SQL, the tables it reads (sqlglot, its CTEs left out);
  written independently of this system;
- specs: {question: spec} of answers the system gave (the golden captures), the tables
  each spec names (its metrics', its measures', dimensions' and filters' tables). Not
  independent: what the system chose is taken as right.

For each size (the snapshot cloned G times, scale_clone, `distinct` and `product` with
the tables shuffled) and k: a question is a hit when every table of its answer set is
among the tables linking sends (the production needed_tables expansion by default). For `product`,
a clone stands for its original (its tables are the original's under another name).
Counts only on stdout.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import sqlglot
from pydantic import BaseModel
from sqlglot import exp
from sqlglot.optimizer.scope import traverse_scope

sys.path.insert(0, str(Path(__file__).parent))
from model_budget import Budgeted, BudgetSpent, warmed
from ontology_mentions import MentionIndex, seed_tables
from scale_clone import clone, original

from core.query.alike_tables import _table_fields
from core.query.follow_up import TEST_LABEL
from core.query.linking import Bm25, documents, expanded
from core.query.prompt_knowledge import needed_tables
from core.query.spec import QuerySpec

KS = (3, 5, 8, 12, 20)


def gold_tables(sql: str) -> set[str]:
    tree = sqlglot.parse_one(sql, dialect="trino")
    return {
        f"{source.db}.{source.name}" if source.db else source.name
        for scope in traverse_scope(tree)
        for source in scope.sources.values()
        if isinstance(source, exp.Table)
    }


def mapped_gold_tables(sql: str, snapshot: Any) -> set[str]:
    """Unknown or ambiguous physical refs must never silently disappear from gold."""
    mapped = set()
    for reference in gold_tables(sql):
        candidates = {
            table.id
            for table in snapshot.tables
            if reference in {table.id, f"{table.database}.{table.name}", table.name}
        }
        if len(candidates) != 1:
            raise ValueError("Gold SQL has an unresolved or ambiguous physical table")
        mapped.update(candidates)
    if not mapped:
        raise ValueError("Gold SQL contains no measurable table references")
    return mapped


def spec_tables(
    spec: QuerySpec,
    metric_tables: dict[str, str],
    denominators: dict[str, str] | None = None,
) -> set[str]:
    found: set[str] = set()
    dependencies = denominators or {}

    def metric(id_: str, seen: frozenset[str] = frozenset()) -> None:
        if id_ in seen:
            return
        if id_ not in metric_tables:
            raise ValueError("Saved spec refers to an unavailable metric")
        found.add(metric_tables[id_])
        if id_ in dependencies:
            metric(dependencies[id_], seen | {id_})

    def visit(value: Any) -> None:
        if isinstance(value, BaseModel):
            tables = _table_fields(value)
            for key in type(value).model_fields:
                if isinstance(value, QuerySpec) and key in {"clarify", "assumed_terms", "parts"}:
                    continue
                item = getattr(value, key)
                if key in tables and isinstance(item, str) and item:
                    found.add(item)
                elif key in {"metric", "divide_by"} and isinstance(item, str) and item:
                    metric(item)
                else:
                    visit(item)
        elif isinstance(value, list | tuple):
            for item in value:
                visit(item)

    visit(spec)
    return found


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("snapshot")
    parser.add_argument("--cases", required=True)
    parser.add_argument("--specs", help="{question: spec} of answers the system gave")
    parser.add_argument("--groups", type=int, nargs="+", default=[1, 6, 12, 30])
    parser.add_argument("--joined", choices=["beside", "parents", "both"], default="beside")
    parser.add_argument(
        "--legacy-expansion",
        action="store_true",
        help="reproduce historical expanded() results; default uses production needed_tables()",
    )
    parser.add_argument(
        "--mentions",
        action="store_true",
        help="observe ontology mentions and their union with BM25; never changes production",
    )
    parser.add_argument(
        "--model",
        help="also R2 (the model picks from every table), R3 (it picks among R1's top 20) and "
        "R1 + R2 (both sets), with this model id: one call per question and retriever",
    )
    parser.add_argument("--most", type=int, default=8)
    parser.add_argument(
        "--max-usd",
        type=float,
        default=0.0,
        help="the ceiling on the model's cost (required with --model)",
    )
    parser.add_argument("--out")
    args = parser.parse_args()
    text = Path(args.snapshot).read_text()
    stored = clone(text, 1)
    known = {t.id for t in stored.tables}
    metric_tables = {m.id: m.table for m in stored.metrics}
    denominators = {m.id: m.divide_by for m in stored.metrics if m.divide_by}

    sets: dict[str, list[tuple[str, set[str]]]] = {"gold": [], "specs": []}
    for line in Path(args.cases).read_text().splitlines():
        if line.strip():
            case = json.loads(line)
            if case.get("gold_sql"):
                question = TEST_LABEL.sub(" ", case["question"]).strip() or case["question"]
                sets["gold"].append((question, mapped_gold_tables(case["gold_sql"], stored)))
    if args.specs:
        for question, spec in json.loads(Path(args.specs).read_text()).items():
            named = spec_tables(QuerySpec.model_validate(spec), metric_tables, denominators)
            if not named <= known:
                raise ValueError("Saved spec refers to an unavailable table")
            if named:
                sets["specs"].append((TEST_LABEL.sub(" ", question).strip() or question, named))
    sets = {k: [(q, a) for q, a in v if a] for k, v in sets.items()}

    client = None
    if args.model:
        from botocore.config import Config

        from adapters.models.bedrock import model_client

        if args.max_usd <= 0:
            parser.error("--model needs --max-usd")
        client = Budgeted(
            model_client(Config(read_timeout=120, retries={"mode": "adaptive"})), args.max_usd
        )
        args.budget = client
    spent: dict[str, int] = {}
    report = []
    for groups in args.groups:
        for shape in ("foreign", "distinct", "product"):
            if groups == 1 and shape == "product":
                continue
            snapshot = clone(text, groups, shape, shuffled=groups > 1)
            index = Bm25(documents(snapshot))
            mention_index = MentionIndex(snapshot) if args.mentions else None
            for name, answers in sets.items():
                if not answers:
                    continue
                hits = {k: 0 for k in KS}
                sent = {k: 0 for k in KS}
                for question, answer in answers:
                    ranked = [i for i, _ in index.rank(question)]
                    for k in KS:
                        chosen = _expanded(snapshot, ranked[:k], question, args)
                        sent[k] += len(chosen)
                        have = {original(i) for i in chosen} if shape == "product" else chosen
                        hits[k] += answer <= have
                if client is not None and shape == "foreign":
                    try:
                        report += _by_model(snapshot, index, answers, name, client, args, spent)
                    except BudgetSpent as stop:
                        print(json.dumps({"stopped": str(stop)}))
                        client = None
                row = {
                    "expansion": "legacy" if args.legacy_expansion else "production",
                    "tables": len(snapshot.tables),
                    "shape": shape,
                    "set": name,
                    "questions": len(answers),
                    "recall": {k: round(hits[k] / len(answers), 3) for k in KS},
                    "misses": {k: len(answers) - hits[k] for k in KS},
                    "tables_sent": {k: round(sent[k] / len(answers), 1) for k in KS},
                }
                report.append(row)
                print(json.dumps(row))
                if mention_index is not None:
                    for retriever in ("mentions", "bm25+mentions"):
                        count = sent_count = 0
                        for question, expected in answers:
                            seeds = seed_tables(mention_index.find(question))
                            if retriever == "bm25+mentions":
                                seeds.update(i for i, _ in index.rank(question)[: args.most])
                            chosen = _expanded(snapshot, seeds, question, args)
                            have = {original(i) for i in chosen} if shape == "product" else chosen
                            count += expected <= have
                            sent_count += len(chosen)
                        observed = {
                            "expansion": "legacy" if args.legacy_expansion else "production",
                            "mode": "observation only",
                            "retriever": retriever,
                            "tables": len(snapshot.tables),
                            "shape": shape,
                            "set": name,
                            "questions": len(answers),
                            "recall": round(count / len(answers), 3),
                            "tables_sent": round(sent_count / len(answers), 1),
                        }
                        report.append(observed)
                        print(json.dumps(observed))
    if spent:
        print(json.dumps({"model_tokens": spent}))
    if args.model:
        print(json.dumps({"model_usd": round(args.budget.spent, 2)}))
    if args.out:
        Path(args.out).write_text(json.dumps(report, indent=1))


def _expanded(snapshot: Any, seeds: Any, question: str, args: argparse.Namespace) -> set[str]:
    if args.legacy_expansion:
        return expanded(snapshot, seeds, question, joined=args.joined)
    return needed_tables(snapshot, seeds, question)


def _by_model(
    snapshot: Any,
    index: Bm25,
    answers: list[tuple[str, set[str]]],
    name: str,
    client: Any,
    args: argparse.Namespace,
    spent: dict[str, int],
) -> list[dict[str, Any]]:
    """R2, R3 and R1 + R2 at --most, their tables expanded as R1's are."""
    from core.query.linking import pick_tables

    def one(asked: tuple[str, set[str]]) -> tuple[set[str], str, dict[str, list[str]], Any]:
        question, answer = asked
        ranked = [i for i, _ in index.rank(question)]
        r2, t2 = pick_tables(question, snapshot, client, args.model, most=args.most)
        r3, t3 = pick_tables(
            question, snapshot, client, args.model, most=args.most, among=ranked[:20]
        )
        sets = {"r2": r2, "r3": r3, "r1+r2": [*ranked[: args.most], *r2]}
        return answer, question, sets, (t2, t3)

    # The first question alone: the tier-0 prefix written once, then read by the rest.
    done = warmed(answers, one)
    rows = []
    for retriever in ("r2", "r3", "r1+r2"):
        hits = sent = 0
        for answer, question, sets, _ in done:
            chosen = _expanded(snapshot, sets[retriever], question, args)
            hits += answer <= chosen
            sent += len(chosen)
        row = {
            "expansion": "legacy" if args.legacy_expansion else "production",
            "tables": len(snapshot.tables),
            "shape": "foreign",
            "set": name,
            "retriever": retriever,
            "most": args.most,
            "questions": len(done),
            "recall": round(hits / len(done), 3),
            "misses": len(done) - hits,
            "tables_sent": round(sent / len(done), 1),
        }
        rows.append(row)
        print(json.dumps(row))
    for _, _, _, used in done:
        for t in used:
            for k, v in t.items():
                spent[k] = spent.get(k, 0) + v
    return rows


if __name__ == "__main__":
    main()
