"""The knowledge a question needed, from the answers an evaluation judged right: each passed
case's SQL read for the tables and columns it used (real_gold_retrieval.requirements_from_sql,
physical lineage only), on the knowledge version the run asked.

    uv run python scripts/knowledge_access_gold.py <project_id> <out.jsonl> <run_id>...
    uv run python scripts/knowledge_access_gold.py --suite <project_id> <out.jsonl> <suite.log>

A case passed in several runs keeps the latest run's SQL. A case asked back, refused or
failed has no SQL to read and is left out (said in the summary). The output names the
project's tables and columns: keep it under docs/local.
"""

import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent))


def _suite(path: str) -> list[dict[str, Any]]:
    """The questions a suite log holds (knoria_ops ask's records, one after another)."""
    text = Path(path).read_text()
    decoder, at, found = json.JSONDecoder(), 0, []
    while (start := text.find('{\n "id": "question-', at)) >= 0:
        try:
            record, end = decoder.raw_decode(text[start:])
        except json.JSONDecodeError:
            at = start + 1
            continue
        found.append(record)
        at = start + end
    return found


def from_suite(project: str, out: str, log: str) -> None:
    """The knowledge a suite's answers used, read on the active version: the whole
    catalog's answers, which a selection must keep (an equivalence gold, not a judged one)."""
    from knoria_ops import deployed_settings
    from real_gold_retrieval import UnmeasurableGold, requirements_from_sql

    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from application.knowledge.knowledge_store import load_snapshot

    settings = deployed_settings()
    active = DynamoKnowledgeRepository(settings.table_name).active(project)
    if active is None:
        sys.exit("no active knowledge")
    snapshot = load_snapshot(S3ArtifactStore(settings.artifact_bucket), active)
    gold: list[dict[str, Any]] = []
    skipped: dict[str, int] = {}
    for record in _suite(log):
        answer = record.get("answer") or {}
        if record.get("project_id") != project or record.get("status") != "answered":
            continue
        if not answer.get("sql"):
            continue
        try:
            requirements, _ = requirements_from_sql(answer["sql"], snapshot)
        except UnmeasurableGold as error:
            skipped[str(error)] = skipped.get(str(error), 0) + 1
            continue
        gold.append(
            {
                "case_id": record["id"],
                "question": record["question"],
                "run": Path(log).name,
                "version": active.version,
                "tables": sorted({r["id"] for r in requirements if r["kind"] == "table"}),
                "columns": sorted(
                    {f"{r['table']}.{r['column']}" for r in requirements if r["kind"] == "column"}
                ),
            }
        )
    Path(out).write_text("".join(json.dumps(g, ensure_ascii=False) + "\n" for g in gold))
    print(json.dumps({"cases": len(gold), "skipped": skipped}))


def main(argv: list[str]) -> None:
    if argv and argv[0] == "--suite":
        _, project, out, log = argv
        from_suite(project, out, log)
        return
    project, out, *runs = argv
    from knoria_ops import deployed_settings
    from real_gold_retrieval import UnmeasurableGold, requirements_from_sql

    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.evaluation_store import DynamoEvaluationRepository
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from application.knowledge.knowledge_store import find_version, load_snapshot

    settings = deployed_settings()
    artifacts = S3ArtifactStore(settings.artifact_bucket)
    store = DynamoEvaluationRepository(settings.table_name, artifacts)
    knowledge = DynamoKnowledgeRepository(settings.table_name)
    snapshots: dict[int, Any] = {}
    gold: dict[str, dict[str, Any]] = {}
    skipped: dict[str, int] = {}
    for run_id in runs:
        found = store.get_run(project, run_id)
        if found is None:
            sys.exit(f"no run {run_id}")
        run = found.model_dump(mode="json")
        version = run["base_version"]
        if version not in snapshots:
            held = find_version(knowledge, project, version)
            if held is None:
                sys.exit(f"no knowledge v{version}")
            snapshots[version] = load_snapshot(artifacts, held)
        snapshot = snapshots[version]
        questions = {c.get("case_id") or c.get("id"): c.get("question") for c in run["cases"]}
        for result in run["results"]:
            answer = result.get("before") or {}
            if answer.get("verdict") != "passed":
                skipped["not passed"] = skipped.get("not passed", 0) + 1
                continue
            if not answer.get("sql"):
                reason = "no sql (asked back, words)"
                skipped[reason] = skipped.get(reason, 0) + 1
                continue
            try:
                requirements, _ = requirements_from_sql(answer["sql"], snapshot)
            except UnmeasurableGold as error:
                skipped[str(error)] = skipped.get(str(error), 0) + 1
                continue
            question = questions.get(result["case_id"]) or result.get("title", "")
            gold[result["case_id"]] = {
                "case_id": result["case_id"],
                "question": question,
                "run": run_id,
                "version": version,
                "tables": sorted({r["id"] for r in requirements if r["kind"] == "table"}),
                "columns": sorted(
                    {f"{r['table']}.{r['column']}" for r in requirements if r["kind"] == "column"}
                ),
            }
    Path(out).write_text("".join(json.dumps(g, ensure_ascii=False) + "\n" for g in gold.values()))
    tables = [len(g["tables"]) for g in gold.values()]
    print(
        json.dumps(
            {
                "cases": len(gold),
                "skipped": skipped,
                "tables_per_case": sorted(tables),
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main(sys.argv[1:])
