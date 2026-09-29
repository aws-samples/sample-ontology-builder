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
among the tables linking sends (linking.expanded of the top k by Bm25). For `product`,
a clone stands for its original (its tables are the original's under another name).
Counts only on stdout.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import sqlglot
from sqlglot import exp

sys.path.insert(0, str(Path(__file__).parent))
from model_budget import Budgeted, BudgetSpent, warmed
from scale_clone import clone, original

from knoria_core.query.linking import Bm25, documents, expanded
from knoria_core.query.spec import QuerySpec

KS = (3, 5, 8, 12, 20)


def gold_tables(sql: str) -> set[str]:
    tree = sqlglot.parse_one(sql, dialect="trino")
    ctes = {c.alias_or_name for c in tree.find_all(exp.CTE)}
    return {f"{t.db}.{t.name}" for t in tree.find_all(exp.Table) if t.db and t.name not in ctes}


def spec_tables(spec: QuerySpec, metric_tables: dict[str, str]) -> set[str]:
    found: set[str] = set()
    for m in spec.measures:
        if m.metric in metric_tables:
            found.add(metric_tables[m.metric])
        if m.table:
            found.add(m.table)
        if m.divide_by in metric_tables:
            found.add(metric_tables[m.divide_by])
    found |= {d.table for d in spec.dimensions if d.table}
    found |= {f.table for f in spec.filters if getattr(f, "table", None)}
    return found


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("snapshot")
    parser.add_argument("--cases", required=True)
    parser.add_argument("--specs", help="{question: spec} of answers the system gave")
    parser.add_argument("--groups", type=int, nargs="+", default=[1, 6, 12, 30])
    parser.add_argument("--joined", choices=["beside", "parents", "both"], default="beside")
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

    sets: dict[str, list[tuple[str, set[str]]]] = {"gold": [], "specs": []}
    for line in Path(args.cases).read_text().splitlines():
        if line.strip():
            case = json.loads(line)
            if case.get("gold_sql"):
                sets["gold"].append((case["question"], gold_tables(case["gold_sql"]) & known))
    if args.specs:
        for question, spec in json.loads(Path(args.specs).read_text()).items():
            named = spec_tables(QuerySpec.model_validate(spec), metric_tables) & known
            if named:
                sets["specs"].append((question, named))
    sets = {k: [(q, a) for q, a in v if a] for k, v in sets.items()}

    client = None
    if args.model:
        from botocore.config import Config

        from knoria_core.bedrock import model_client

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
            for name, answers in sets.items():
                if not answers:
                    continue
                hits = {k: 0 for k in KS}
                sent = {k: 0 for k in KS}
                for question, answer in answers:
                    ranked = [i for i, _ in index.rank(question)]
                    for k in KS:
                        chosen = expanded(snapshot, ranked[:k], question, joined=args.joined)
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
    if spent:
        print(json.dumps({"model_tokens": spent}))
    if args.model:
        print(json.dumps({"model_usd": round(args.budget.spent, 2)}))
    if args.out:
        Path(args.out).write_text(json.dumps(report, indent=1))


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
    from knoria_core.query.linking import pick_tables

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
            chosen = expanded(snapshot, sets[retriever], question, joined=args.joined)
            hits += answer <= chosen
            sent += len(chosen)
        row = {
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
