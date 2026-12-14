"""Evaluations of the deployed stack: a gold set evaluated, the shapes of analysis probed,
a report's QuerySpecs replayed; the sheets and corpora they read (gold-sheet,
golden-capture), and the reports kept whole or not at all."""

import argparse
import json
import os
import sys
from collections.abc import Callable
from typing import Any

import boto3

from ops import Commands


def add(commands: Commands) -> None:
    sheet = commands.add_parser("gold-sheet")
    sheet.add_argument("questions")
    sheet.add_argument("--out", required=True)
    sheet.set_defaults(handler=gold_sheet)
    evaluate = commands.add_parser("evaluate")
    evaluate.add_argument("project_id")
    evaluate.add_argument("cases")
    evaluate.add_argument("--out")
    evaluate.add_argument("--version", type=int, help="a knowledge version (default: active)")
    evaluate.add_argument(
        "--today", help="the day every case is asked on (YYYY-MM-DD), unless it names its own as_of"
    )
    evaluate.add_argument(
        "--split",
        choices=["on", "off"],
        help="split compound questions in parts for this run (default: the deployed setting)",
    )
    evaluate.add_argument(
        "--model", help="the model the questions are asked with, one of the choices (default)"
    )
    evaluate.add_argument(
        "--engine", help="who writes the spec for this run (default: the deployment's)"
    )
    evaluate.set_defaults(handler=evaluate_cases)
    probing = commands.add_parser("probe")
    probing.add_argument("project_id")
    probing.add_argument("--out")
    probing.add_argument("--version", type=int, help="a knowledge version (default: active)")
    probing.add_argument("--reuse", help="a report whose questions are asked again")
    probing.set_defaults(handler=probe_shapes)
    golden = commands.add_parser("golden-capture")
    golden.add_argument("projects", nargs="+")
    golden.add_argument("--out", required=True)
    golden.set_defaults(handler=golden_capture)
    replaying = commands.add_parser("replay")
    replaying.add_argument("report")
    replaying.add_argument("--version", type=int, help="default: the version the report read")
    replaying.add_argument("--cases", help="the cases' gold SQL, for a report without it")
    replaying.add_argument("--out")
    replaying.set_defaults(handler=replay_report)


def evaluate_cases(args: argparse.Namespace) -> None:
    from knoria_ops import deployed_function, invoke_async

    with open(args.cases, encoding="utf-8") as lines:
        cases = [json.loads(line) for line in lines if line.strip()]
    event = {"action": "evaluate", "project_id": args.project_id, "cases": cases}
    if args.today:
        event["today"] = args.today
    if args.version is not None:
        event["version"] = args.version
    if args.split is not None:
        event["split"] = args.split == "on"
    if args.model:
        event["model_id"] = args.model
    if args.engine:
        event["engine"] = args.engine
    report = invoke_async(deployed_function("OperatorWorker"), event)
    if args.out:
        write_report(args.out, report, "evaluate")
    print(f"split questions: {report.get('split_questions')}")
    print(f"model: {report.get('model_id') or 'not said'}")

    # Columns: QuerySpec, Ontop, direct SQL, each on its own; then the cascade.
    def mark(found: dict[str, Any] | None) -> str:
        return ("O" if found["match"] else "X") if found else " "

    print("S O D | cascade      case")
    for index, case in enumerate(report["cases"], start=1):
        engines = mark(case), mark(case.get("ontop")), mark(case.get("direct"))
        engine = case.get("cascade_engine") or "-"
        cascade = f"{'O' if case.get('cascade_match') else 'X'} {engine:<10}"
        fell = case.get("fallthrough") or []
        why = f"{fell[0]['kind']}: {fell[0].get('shape') or fell[0]['reason']}" if fell else ""
        print(f"{' '.join(engines)} | {cascade} {index:<6} {case['status']:<15} {why[:70]}")
    total = report.get("scored", len(report["cases"]))
    unscored = len(report["cases"]) - total
    if unscored:
        print(f"{unscored} case(s) have no gold yet and are not scored")
    gold_by = report.get("gold_by") or {}
    print("Gold written by: " + ", ".join(f"{k} {v}" for k, v in gold_by.items()))
    if set(gold_by) - {"customer"}:
        print("  (gold not written by the customer is not independent of this system)")
    for path, counts in (report.get("by_path") or {}).items():
        answered, matched = counts["answered"], counts["matched"]
        print(f"  cascade via {path:<10} answered {answered:>3}  matched {matched:>3}")
    if report.get("ontop_matched") is not None:
        print(f"Ontop EX {report['ontop_matched']}/{total}")
    if report.get("direct_matched") is not None:
        print(f"Direct EX {report['direct_matched']}/{total}")
    if report.get("cascade_matched") is not None:
        print(f"Cascade EX {report['cascade_matched']}/{total}")
    scanned = report.get("scanned_bytes") or {}
    if scanned:
        # Per case in the report (answer_scanned_bytes, gold_scanned_bytes), to compare
        # one release's cost with another's.
        print(
            f"Scanned: answers {scanned['answer'] / 1e9:.3f} GB, "
            f"gold {scanned['gold'] / 1e9:.3f} GB"
        )
    print(query_usage_lines(report))
    # A run with no case scored (no gold) says so instead of dividing by nothing.
    share = f"{report['matched'] / total:.1%}" if total else "no case scored"
    print(f"EX {report['matched']}/{total} = {share}", end=" ")
    print(f"(knowledge v{report['knowledge_version']}, {report['key']})")
    if report.get("today"):
        print(f"asked on {report['today']} (each case's own as_of before it)")
    if report.get("clarify_matched") is not None:
        # Asked back where the case allows it: right, and not an answer.
        print(
            f"clarify: {report['clarify_matched']} allowed ask-backs"
            f" ({report.get('clarify_unverified', 0)} with no stored options to check)"
        )
        if report.get("answered_after_pick") is not None:
            # The answer the person gets after picking the gold's table.
            print(f"after the pick: {report['answered_after_pick']} answered right")
    if report.get("false_splits"):
        # Split where the gold is one question: wrong, and the split path's own error.
        print(f"false splits: {report['false_splits']} (their gold is one question)")
    if report.get("matched_v2") is not None and total:
        # The comparison by type, beside the six-digit one for a release.
        # Each path's, and the same by who wrote each gold: its independence.
        for said in independence_lines(report):
            print(said)
        rows = {case["id"]: i for i, case in enumerate(report["cases"], start=1)}
        for flip in report.get("flipped_v2") or []:
            turned = f"{flip['path']:<9} case {rows.get(flip['id'], '?')} was {flip['v1']:<5}"
            print(f"  v2 turned {turned} {flip['why'][:80]}")


def probe_shapes(args: argparse.Namespace) -> None:
    """A question of this project's data for each shape of analysis, through the QuerySpec."""
    from knoria_ops import deployed_function, invoke_async

    event = {"action": "probe", "project_id": args.project_id}
    if args.version is not None:
        event["version"] = args.version
    if args.reuse:
        with open(args.reuse, encoding="utf-8") as reused:
            shapes = json.load(reused)["shapes"]
        event["questions"] = {s["shape"]: s["question"] for s in shapes if s["question"]}
    report = invoke_async(deployed_function("OperatorWorker"), event)
    if args.out:
        write_report(args.out, report, "probe")
    marks = {"held": "O", "passed": "X", "none": "-"}
    for shape in report["shapes"]:
        why = f"{shape['kind']}: {shape['reason']}" if shape["outcome"] == "passed" else ""
        asked = shape["question"][:48]
        print(f"{marks[shape['outcome']]} {shape['shape']:<24} {asked:<48} {why[:70]}")
    print(f"held {report['held']}/{report['asked']} asked ({report['key']})")


def replay_report(args: argparse.Namespace) -> None:
    from knoria_ops import deployed_function, invoke_async

    from application.questions.replay import cases_of

    with open(args.report, encoding="utf-8") as opened:
        recorded = json.load(opened)
    gold = {}
    if args.cases:
        with open(args.cases, encoding="utf-8") as lines:
            gold = {
                c["id"]: c.get("gold_sql", "")
                for c in (json.loads(line) for line in lines if line.strip())
            }
    cases = [c.model_dump(mode="json") for c in cases_of(recorded, gold)]
    version = args.version or recorded["knowledge_version"]
    report = invoke_async(
        deployed_function("OperatorWorker"),
        {
            "action": "replay",
            "project_id": recorded["project_id"],
            "version": version,
            "cases": cases,
            "replayed": recorded.get("key") or args.report,
        },
    )
    if args.out:
        write_report(args.out, report, "replay")
    print(replay_lines(report))


def gold_sheet(args: argparse.Namespace) -> None:
    """Questions for the customer's data team to write gold SQL for: one line each, the
    gold empty. Read from a list of cases, {"cases": [...]}, or JSON lines."""
    with open(args.questions, encoding="utf-8") as opened:
        text = opened.read()
    try:
        loaded = json.loads(text)
        cases = loaded["cases"] if isinstance(loaded, dict) else loaded
    except ValueError:
        cases = [json.loads(line) for line in text.splitlines() if line.strip()]
    with open(args.out, "w", encoding="utf-8") as out:
        for case in cases:
            notes = " / ".join(
                str(case[k]) for k in ("expected", "review_focus", "notes") if case.get(k)
            )
            line = {
                "id": case["id"],
                "question": case["question"],
                "gold_sql": case.get("gold_sql", ""),
                "gold_by": case.get("gold_by", ""),
                "as_of": case.get("as_of"),
                "tags": case.get("tags", []),
                "notes": notes,
            }
            out.write(json.dumps(line, ensure_ascii=False) + "\n")
    print(f"{len(cases)} questions -> {args.out}")


def golden_capture(args: argparse.Namespace) -> None:
    """The specs real questions were read as, each with the knowledge it ran on: a corpus
    for packages/core/tests/golden/build.py. It names the customer's tables: keep it
    under docs/local."""
    from knoria_ops import deployed_settings

    from adapters.persistence.artifacts import S3ArtifactStore
    from adapters.persistence.knowledge_store import DynamoKnowledgeRepository
    from adapters.persistence.question_store import DynamoQuestionRepository
    from application.knowledge.knowledge_store import load_snapshot

    settings = deployed_settings()
    knowledge = DynamoKnowledgeRepository(settings.table_name)
    artifacts = S3ArtifactStore(settings.artifact_bucket)
    questions = DynamoQuestionRepository(settings.table_name, artifacts)
    written = 0
    with open(args.out, "w", encoding="utf-8") as out:
        for project in args.projects:
            versions = {v.version: v for v in knowledge.list(project)}
            dumped: dict[int, dict[str, Any]] = {}

            found = [
                (q.answer.knowledge_version, q.answer.spec)
                for q in questions.list(project, 5000)
                if q.answer and q.answer.spec and q.answer.spec.answerable
            ]
            prefixes = [f"projects/{project}/evaluations/", f"projects/{project}/probes/"]
            pages = boto3.client("s3").get_paginator("list_objects_v2")
            for prefix in prefixes:
                listed = pages.paginate(Bucket=settings.artifact_bucket, Prefix=prefix)
                for key in (o["Key"] for page in listed for o in page.get("Contents", [])):
                    report = json.loads(artifacts.get_json(key))
                    for item in report.get("cases") or report.get("shapes") or []:
                        if item.get("spec") and item["spec"].get("answerable"):
                            found.append((report["knowledge_version"], item["spec"]))
            for version, spec in found:
                if version not in versions:
                    continue
                if version not in dumped:
                    loaded = load_snapshot(artifacts, versions[version])
                    dumped[version] = loaded.model_dump(mode="json")
                body = spec if isinstance(spec, dict) else spec.model_dump(mode="json")
                out.write(
                    json.dumps({"snapshot": dumped[version], "spec": body}, ensure_ascii=False)
                    + "\n"
                )
                written += 1
    print(f"{written} specs -> {args.out}")


def write_report(path: str, report: object, command: str) -> None:
    """A report kept whole or not at all: what the worker returned is a report (its cases),
    written beside its place and renamed into it. Otherwise the run fails, saying so, and
    no file is left that could be read as a run (a run can end without a report)."""
    if not isinstance(report, dict) or not isinstance(report.get("cases"), list):
        sys.exit(f"{command}: the worker returned no report: {str(report)[:300]}")
    partial = f"{path}.partial"
    with open(partial, "w", encoding="utf-8") as out:
        json.dump(report, out, ensure_ascii=False, indent=1)
    os.replace(partial, path)


def _mark(value: object) -> str:
    return "-" if value is None else ("=" if value else "X")


def independence_lines(report: dict[str, Any]) -> list[str]:
    """Each path's EX by the comparison by type, and the cascade's, with its Wilson
    interval and, beside it, the same by who wrote each case's gold (an empty gold_by: the
    builder's)."""
    from core.stats import wilson

    scored = [c for c in report["cases"] if c.get("status") not in ("no_gold", "gold_failed")]
    levels = list(dict.fromkeys(c.get("gold_by") or "builder" for c in scored))

    def on(path: str) -> Callable[[dict[str, Any]], bool | None]:
        def matched(c: dict[str, Any]) -> bool | None:
            found = (
                c.get("match_v2") if path == "queryspec" else (c.get(path) or {}).get("match_v2")
            )
            return None if found is None else bool(found)

        return matched

    # The cascade's, as the worker worked it out again from each case (cascade_v2).
    cascades = report.get("cascade_v2") or {}

    def cascade(c: dict[str, Any]) -> bool | None:
        return cascades.get(c.get("id", ""))

    lines = []
    for name, matched in (
        ("QuerySpec", on("queryspec")),
        ("Ontop", on("ontop")),
        ("Direct", on("direct")),
        ("Cascade", cascade),
    ):
        if all(matched(c) is None for c in scored):
            continue
        hits = sum(bool(matched(c)) for c in scored)
        low, high = wilson(hits, len(scored))
        parts = []
        for level in levels:
            mine = [c for c in scored if (c.get("gold_by") or "builder") == level]
            parts.append(f"{level} {sum(bool(matched(c)) for c in mine)}/{len(mine)}")
        lines.append(
            f"v2 {name} EX {hits}/{len(scored)} (95% {low:.0%}-{high:.0%}): {', '.join(parts)}"
        )
    return lines


def query_usage_lines(report: dict[str, Any]) -> str:
    """Print query volumes using report row numbers so case labels stay out of the usage log."""
    from application.questions.evaluation import billing_summary

    cases = report["cases"]
    costs = billing_summary([dict(case, id=index) for index, case in enumerate(cases, start=1)])

    def said(total: dict[str, Any]) -> str:
        if total["billed_bytes"] is None:
            return (
                f"unknown (known {total['known_bytes'] / 1e9:.3f} GB, "
                f"{int(total['unknown_runs'])} unmetered runs)"
            )
        return f"{total['billed_bytes'] / 1e9:.3f} GB"

    lines = [f"Billed: total {said(costs['total'])} (answer paths; excludes gold and pins)"]
    for path in ("queryspec", "ontop", "direct"):
        total = costs["by_path"][path]
        scans = sum(
            (
                case.get("answer_scanned_bytes", 0)
                if path == "queryspec"
                else (case.get(path) or {}).get("scanned_bytes", 0)
            )
            for case in cases
        )
        lines.append(f"  {path}: billed {said(total)}, scanned {scans / 1e9:.3f} GB")
    lines.append("Costliest cases (all evaluated paths, complete meters only):")
    for case in costs["costliest"]:
        lines.append(f"  case {int(case['id'])}: {case['billed_bytes'] / 1e9:.3f} GB")
    if not costs["costliest"]:
        lines.append("  none with a complete meter")
    if costs["incomplete_cases"]:
        lines.append(f"  {int(costs['incomplete_cases'])} case(s) with unknown cost left unranked")
    return "\n".join(lines)


# The operator module also exposes this formatter under its original name.
billing_lines = query_usage_lines


def replay_lines(report: dict[str, Any]) -> str:
    """A replay per case: spec hash, SQL and result as recorded (= same, X differs, -
    unknown), the gold now, and what it scanned."""
    lines = ["spec sql result gold pin | id                         status          bytes"]
    for case in report["cases"]:
        scanned = case["answer_scanned_bytes"] + case["gold_scanned_bytes"]
        marks = [_mark(case[k]) for k in ("same_spec", "same_sql", "same_result")]
        gold = "-" if case["match"] is None else ("O" if case["match"] else "X")
        pin = "P" if case.get("pinned") else "-"
        lines.append(
            f"  {marks[0]}   {marks[1]}    {marks[2]}     {gold}   {pin}  | {case['id']:<26} "
            f"{case['status']:<15} {scanned / 1e6:>9.1f} MB {case['message'][:60]}"
        )
    scanned = report["scanned_bytes"]
    if report.get("unpinned_cases"):
        lines.append(
            f"{report['unpinned_cases']} case(s) kept no pins: read on today's clock, "
            "so a different result may be the data, not the code"
        )
    lines.append(
        f"regressions (pinned, same spec, other SQL or result): {report.get('regressions', 0)}"
    )
    lines.append(
        f"same spec, different result: {report['same_spec_different_result']}"
        f" of {len(report['cases'])}"
        f" (knowledge v{report['knowledge_version']}, {report.get('key', '')})"
    )
    lines.append(
        f"Scanned: answers {scanned['answer'] / 1e9:.3f} GB, gold {scanned['gold'] / 1e9:.3f} GB"
    )
    return "\n".join(lines)
