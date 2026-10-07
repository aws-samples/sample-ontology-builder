"""The plan's refusals, notes and explain, over the approved synthetic specs and worlds.

    uv run python packages/core/tests/golden/approval.py [corpus.json]
    uv run python packages/core/tests/golden/approval.py [corpus.json] --write

Without --write, compare only and name changed cases. With it, record new expectations
for the same inputs, after their meaning has been reviewed. A PlanBug or an unexpected
exception is never an approved refusal and stops the build before anything is written.
"""

import argparse
import json
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter

from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query import plan
from knoria_core.query.spec import PlanSpec, QuerySpec

HERE = Path(__file__).parent
JSON_VALUE = TypeAdapter(Any)


def outcome(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    options: dict[str, Any],
    compile_plan: Callable[..., plan.PlanCompiled],
) -> dict[str, Any]:
    """What the reader and model are told, with each code's values kept as data too.
    The caller supplies the compiler so the normal test calls the mutated compiler."""
    options = dict(options)
    options["today_is"] = date.fromisoformat(options["today_is"])
    if "sense_read" in options:
        options["sense_read"] = tuple(options["sense_read"])
    try:
        compiled = compile_plan(snapshot, spec, **options)
    except plan.PlanRefusal as error:
        return {
            "refusal": {
                "code": error.code,
                "params": JSON_VALUE.dump_python(error.params, mode="json"),
                "text": error.text,
            }
        }
    return {
        "head": [n.model_dump(mode="json") for n in compiled.head],
        "notes": [n.model_dump(mode="json") for n in compiled.notes],
        "basis": [n.model_dump(mode="json") for n in compiled.basis],
        "explain": compiled.explain,
        "explain_json": compiled.explain_json,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path, nargs="?", default=HERE / "approval.json")
    parser.add_argument("--write", action="store_true", help="record reviewed expectations")
    parser.add_argument("--output", type=Path, help="write an approved candidate to this corpus")
    args = parser.parse_args(argv)
    if args.output is not None and not args.write:
        parser.error("--output requires --write after reviewing the candidate")
    corpus = json.loads(args.corpus.read_text(encoding="utf-8"))
    changed = []
    for case in corpus["cases"]:
        snapshot = KnowledgeSnapshot.model_validate(corpus["snapshots"][case["snapshot"]])
        spec = PlanSpec.model_validate(case["spec"])
        found = outcome(snapshot, spec, case["options"], plan.compile_plan)
        if found != case["expect"]:
            changed.append(case["id"])
            case["expect"] = found
    print(f"approval: {len(corpus['cases'])} cases, {len(changed)} changed")
    for case_id in changed:
        print(f"  {case_id}")
    if args.write:
        (args.output or args.corpus).write_text(
            json.dumps(corpus, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
        )
        print("approval: reviewed expectations written")
    elif changed:
        print("approval: not written; review each change before --write")
    return 0 if args.write or not changed else 1


if __name__ == "__main__":
    raise SystemExit(main())
