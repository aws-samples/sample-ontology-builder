"""Compare bounded prompt inputs on frozen evaluation questions; no model or SQL calls."""

import argparse
import hashlib
import json
import statistics
import tempfile
from pathlib import Path
from typing import Any

from prompt_ab import FIXTURE_CASES, ROOT, Side, core_of, run_sides

from core.query.context import estimated_tokens, prompt_text


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--source-context", type=Path, required=True)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--base", default="a3d8b77d")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    run = json.loads(args.inputs.read_text())
    with tempfile.TemporaryDirectory(prefix="knoria-input-comparison-") as folder_name:
        folder = Path(folder_name)
        questions = folder / "questions.jsonl"
        questions.write_text(
            "\n".join(
                json.dumps(
                    {"id": case["id"], "question": case["question"], "as_of": case.get("as_of")},
                    ensure_ascii=False,
                )
                for case in run["cases"]
            )
        )
        built = run_sides(
            [
                Side("base", core_of(args.base, folder / "base")),
                Side("candidate", ROOT / "packages"),
            ],
            "requests",
            [
                "--snapshot",
                str(args.snapshot.resolve()),
                "--source-context",
                str(args.source_context.resolve()),
                "--cases",
                str(FIXTURE_CASES),
                "--questions",
                str(questions),
                "--today",
                run["today"],
                "--linked",
                "--paths",
                "intent",
            ],
            folder,
        )
        report: dict[str, Any] = {
            "base": args.base,
            "evaluation": run.get("id", ""),
            "knowledge_version": run["base_version"],
            "today": run["today"],
            "model_id": run["model_id"],
            "requester": run["requested_by"],
            "scope": "whole-data evaluation",
            "selection": "fixed BM25 seeds; no selection-model calls",
            "snapshot_sha256": hashlib.sha256(args.snapshot.read_bytes()).hexdigest(),
            "source_context_sha256": hashlib.sha256(args.source_context.read_bytes()).hexdigest(),
            "model_calls": 0,
            "sql_calls": 0,
            "by_case": [],
            "summary": {},
        }
        for side in ("base", "candidate"):
            sizes = []
            for case, request in zip(run["cases"], built[side]["requests"]["intent"], strict=True):
                failed = request.get("_build_error") or request.get("error")
                size = estimated_tokens(prompt_text(request)) if not failed else None
                if size is not None:
                    sizes.append(size)
                report["by_case"].append(
                    {
                        "side": side,
                        "case": case["id"],
                        "estimated_tokens": size,
                        "request_bytes": len(json.dumps(request, ensure_ascii=False).encode())
                        if not failed
                        else None,
                        "error": failed,
                    }
                )
            report["summary"][side] = {
                "built": len(sizes),
                "missing": len(run["cases"]) - len(sizes),
                "median_estimated_tokens": statistics.median(sizes) if sizes else None,
                "maximum_estimated_tokens": max(sizes, default=None),
                "over_200k": sum(value > 200000 for value in sizes),
            }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(report["summary"], indent=2))


if __name__ == "__main__":
    main()
