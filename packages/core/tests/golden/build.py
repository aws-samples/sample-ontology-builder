"""Record the golden results: what the plan compiler returns for each captured spec, run
on rows generated for its knowledge, as the answer path shows it (its head and notes, a
funnel's own labels).

    uv run python packages/core/tests/golden/build.py <capture.jsonl> <out.json>
    uv run python packages/core/tests/golden/build.py --again <corpus.json>

`--again`: the corpus's specs and rows kept, each expect recorded anew (a reviewed
change of what the compiler returns). Rebuild only on purpose: a compiler change that
alters results must be meant.
"""

import json
import sys
from datetime import date

from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query import plan
from knoria_core.query.spec import QuerySpec

sys.path.insert(0, __file__.rsplit("/", 1)[0])
from harness import key, load, rows_for, run

# The calendar's today every case is compiled on: the corpus's own, the same every run.
TODAY = date(2026, 9, 27)


def outcome(snapshot: KnowledgeSnapshot, spec: QuerySpec, db) -> dict:
    try:
        compiled = plan.compile_plan(snapshot, spec, today_is=TODAY)
    except plan.PlanRefusal as error:
        return {"compile_error": f"[{error.code}] {error.text}"[:300]}
    funnel = compiled.bound is not None and bool(compiled.bound.steps)
    return {
        "base_table": compiled.base_table,
        # Notes as the Korean they say: what the answer told its reader.
        "notes": [n.text for n in [*compiled.head, *compiled.notes]],
        "code_columns": compiled.code_columns,
        "name_columns": compiled.name_columns,
        "labels": list(compiled.labels) if funnel else [],
        **_own(compiled, run(db, compiled.sql)),
    }


def _own(compiled, ran: dict) -> dict:
    """The answer's own rows: what it says beside them is not recorded."""
    return {**ran, "rows": plan.answer_rows(compiled, ran["rows"])[0]} if "rows" in ran else ran


def again(path: str) -> None:
    """Each case's expect recorded anew over the corpus's own specs and rows."""
    with open(path, encoding="utf-8") as read:
        corpus = json.load(read)
    dbs: dict[str, object] = {}
    for case_id, case in corpus["cases"].items():
        s_key = case_id.split(":")[0]
        snapshot = KnowledgeSnapshot.model_validate(corpus["snapshots"][s_key])
        if s_key not in dbs:
            dbs[s_key] = load(corpus["data"][s_key], snapshot)
        case["expect"] = outcome(snapshot, QuerySpec.model_validate(case["spec"]), dbs[s_key])
    with open(path, "w", encoding="utf-8") as written:
        json.dump(corpus, written, ensure_ascii=False, default=str)
    _said(corpus["cases"], len(corpus["snapshots"]))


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
    _said(cases, len(snapshots))


def _said(cases: dict, snapshots: int) -> None:
    ran = sum("rows" in c["expect"] for c in cases.values())
    empty = sum("rows" in c["expect"] and not c["expect"]["rows"] for c in cases.values())
    refused = sum("compile_error" in c["expect"] for c in cases.values())
    duck = [c["expect"]["error"] for c in cases.values() if "error" in c["expect"]]
    print(
        f"{len(cases)} cases over {snapshots} snapshots: ran {ran} ({empty} empty), "
        f"refused {refused}, DuckDB could not run {len(duck)}"
    )
    for message in sorted(set(duck))[:20]:
        print("  ", message)


if __name__ == "__main__":
    if sys.argv[1] == "--again":
        again(sys.argv[2])
    else:
        main(*sys.argv[1:])
