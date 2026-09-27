"""Record the golden results: what the compiler returns for each captured spec, run on
rows generated for its knowledge.

    uv run python packages/core/tests/golden/build.py <capture.jsonl> <out.json>

Rebuild only on purpose: a compiler change that alters results must be meant.
"""

import json
import sys

from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query.compiler import CompileError, compile_spec
from knoria_core.query.compiler.result import answer_rows
from knoria_core.query.spec import QuerySpec

sys.path.insert(0, __file__.rsplit("/", 1)[0])
from harness import key, load, rows_for, run


def outcome(snapshot: KnowledgeSnapshot, spec: QuerySpec, db) -> dict:
    try:
        compiled = compile_spec(snapshot, spec)
    except CompileError as error:
        return {"compile_error": str(error)[:300]}
    return {
        "base_table": compiled.base_table,
        # Notes as the Korean they say: what the answer told its reader.
        "notes": [n.text for n in compiled.notes],
        "code_columns": compiled.code_columns,
        "name_columns": compiled.name_columns,
        "labels": compiled.labels,
        **_own(compiled, run(db, compiled.sql)),
    }


def _own(compiled, ran: dict) -> dict:
    """The answer's own rows: what it says beside them is not recorded."""
    return {**ran, "rows": answer_rows(compiled, ran["rows"])[0]} if "rows" in ran else ran


def main(capture: str, out: str) -> None:
    snapshots: dict[str, dict] = {}
    specs: dict[str, dict] = {}
    with open(capture, encoding="utf-8") as lines:
        items = [json.loads(line) for line in lines]
    for item in items:
        s_key, q_key = key(item["snapshot"]), key(item["spec"])
        snapshots[s_key] = item["snapshot"]
        specs[f"{s_key}:{q_key}"] = item["spec"]
    by_snapshot: dict[str, list[str]] = {}
    for case in specs:
        by_snapshot.setdefault(case.split(":")[0], []).append(case)
    data, cases = {}, {}
    for s_key, keys in by_snapshot.items():
        snapshot = KnowledgeSnapshot.model_validate(snapshots[s_key])
        parsed = [QuerySpec.model_validate(specs[k]) for k in keys]
        rows = rows_for(snapshot, parsed)
        data[s_key] = rows
        db = load(rows, snapshot)
        for k, spec in zip(keys, parsed, strict=True):
            cases[k] = {"spec": specs[k], "expect": outcome(snapshot, spec, db)}
    with open(out, "w", encoding="utf-8") as written:
        json.dump(
            {"snapshots": snapshots, "data": data, "cases": cases},
            written,
            ensure_ascii=False,
            default=str,
        )
    ran = sum("rows" in c["expect"] for c in cases.values())
    empty = sum("rows" in c["expect"] and not c["expect"]["rows"] for c in cases.values())
    refused = sum("compile_error" in c["expect"] for c in cases.values())
    duck = [c["expect"]["error"] for c in cases.values() if "error" in c["expect"]]
    print(
        f"{len(cases)} cases over {len(snapshots)} snapshots: ran {ran} ({empty} empty), "
        f"refused {refused}, DuckDB could not run {len(duck)}"
    )
    for message in sorted(set(duck))[:20]:
        print("  ", message)


if __name__ == "__main__":
    main(*sys.argv[1:])
