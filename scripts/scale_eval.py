"""Accuracy at scale, locally: the eval questions asked over a project's knowledge cloned
G times (distractor tables, knowledge only), each query read back onto the real tables.

    eval "$(uv run python scripts/knoria_ops.py live-env)"
    env -u AWS_BEARER_TOKEN_BEDROCK mise exec -- uv run python scripts/scale_eval.py \
        PROJECT CASES.jsonl --groups 6 --shape product [--untrimmed] --out OUT.json

A clone renames each table db.t -> db.t__sK and everything that names it (scale_clone);
a query the answer path runs has every __sK taken off its table names first, so a clone
reads its original's rows: EX says whether the question was understood, and linking
says whether the answer stayed on the original tables (group 0) among the distractors.
Nothing is written: evaluate() asks, it stores no question. Counts only on stdout.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent))
from model_budget import Budgeted
from scale_clone import clone, unclone

from adapters.execution.analysis import worker_query
from application.questions.evaluation import EvalCase, evaluate
from application.settings import get_settings
from core.query import linking, trim
from knoria_worker.analysis_worker import _questions


def tables_of_spec(spec: dict[str, Any]) -> set[str]:
    found: set[str] = set()
    for m in spec.get("measures") or []:
        for key in ("metric", "table", "divide_by"):
            if m.get(key):
                found.add(m[key])
    for d in spec.get("dimensions") or []:
        if d.get("table"):
            found.add(d["table"])
    return found


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("project")
    parser.add_argument("cases")
    parser.add_argument("--groups", type=int, required=True)
    parser.add_argument("--shape", choices=["foreign", "product", "distinct"], default="foreign")
    parser.add_argument("--shuffled", action="store_true")
    parser.add_argument("--untrimmed", action="store_true")
    parser.add_argument(
        "--whole", action="store_true", help="no linking, no trim: the whole catalog sent"
    )
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--skip", type=int, default=0, help="the first cases left out")
    parser.add_argument(
        "--max-usd", type=float, required=True, help="the ceiling on the model's cost"
    )
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    if args.untrimmed or args.whole:
        trim.TARGET_TOKENS = 10**12  # the prompt as the catalog renders it, under C1's line
    if args.whole:
        linking.needed = lambda snapshot: False

    runner = _questions()
    budget = Budgeted(runner.model_client(), args.max_usd)
    runner.model_client = lambda: budget
    settings = get_settings()
    # As the API reads a source: through the worker, whose role reaches the customer's
    # account (the operator's does not), read only and within the question scan cap.
    runner.query_factory = worker_query(
        settings.source_function_name, settings.question_scan_limit_bytes
    )
    stored = runner.snapshot(args.project)
    synthetic = clone(stored.model_dump_json(), args.groups, args.shape, shuffled=args.shuffled)
    runner.snapshot = lambda project_id, user=None, scope=None: synthetic  # type: ignore[method-assign]
    made = runner.query_factory

    def factory(source: Any, consume: Any, *asked: Any, **stop: Any) -> Any:
        query = made(source, consume, *asked, **stop)
        return lambda sql: query(unclone(sql))

    runner.query_factory = factory

    lines = Path(args.cases).read_text().splitlines()
    cases = [EvalCase.model_validate_json(line) for line in lines if line.strip()]
    cases = cases[args.skip :]
    cases = cases[: args.limit] if args.limit else cases
    report = evaluate(runner, args.project, cases, workers=1)
    stopped = any("BudgetSpent" in (c.message or "") for c in report.cases)

    off_group = 0
    rows = []
    for case in report.cases:
        spec = case.spec.model_dump() if case.spec else {}
        named = tables_of_spec(spec)
        strayed = any("__s" in n for n in named)
        off_group += strayed
        rows.append({"id": case.id, "status": case.status, "match": case.match, "strayed": strayed})
    summary = {
        "tables": len(synthetic.tables),
        "shape": args.shape,
        "trimmed": not (args.untrimmed or args.whole),
        "linked": not args.whole,
        "cases": len(report.cases),
        "matched": report.matched,
        "answered": sum(c.status == "answered" for c in report.cases),
        "strayed_to_clone": off_group,
        "model_usd": round(budget.spent, 2),
        "stopped_at_ceiling": stopped,
    }
    Path(args.out).write_text(
        json.dumps(
            {"summary": summary, "cases": rows, "report": json.loads(report.model_dump_json())},
            ensure_ascii=False,
            indent=1,
        )
    )
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
