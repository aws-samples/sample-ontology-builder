"""A reproducible discrimination report: no model/network calls, only synthetic DBs.

Run from the repo root:
  PYTHONPATH=packages/core/tests .venv/bin/python -m answer_suite.report \
    --out /tmp/answer-suite.json
"""

import argparse
import json
from pathlib import Path

from .cases import CASES
from .runner import database, run_answer, same_table


def report(cases=None):
    include_followups = cases is None
    cases = CASES if cases is None else cases
    cases_report = []
    passed = True
    for case in cases:
        entry = {
            "case": case.name,
            "category": case.category,
            "question": case.question,
            "provenance": case.provenance,
            "answers": [],
            "wrong_answers": [],
        }
        for world in case.worlds:
            with database(case, world) as db:
                reference = db.execute(case.gold_sql).fetchall()
            gold_ok = same_table(reference, world.expected, case.columns)
            passed &= gold_ok
            for reading in case.readings:
                answer, sql, calls = run_answer(case, world, reading)
                matches = (
                    gold_ok
                    and bool(sql)
                    and calls > 0
                    and answer.engine == "queryspec"
                    and len(answer.columns) == len(case.columns)
                    and answer.status == "answered"
                    and same_table(answer.rows, world.expected, case.columns)
                )
                passed &= matches
                entry["answers"].append(
                    {
                        "world": world.name,
                        "reading": reading.name,
                        "matches": matches,
                        "expected": world.expected,
                        "actual": answer.rows,
                        "status": answer.status,
                        "model_calls": calls,
                        "sql_count": len(sql),
                        **({"executed_sql": sql, "message": answer.message} if not matches else {}),
                    }
                )
        for wrong in case.wrong_answers:
            witnesses, collisions = [], []
            for world in case.worlds:
                with database(case, world) as db:
                    actual = db.execute(wrong.sql).fetchall()
                (
                    collisions if same_table(actual, world.expected, case.columns) else witnesses
                ).append(world.name)
            passed &= bool(witnesses) and bool(collisions)
            entry["wrong_answers"].append(
                {
                    "name": wrong.name,
                    "mistake": wrong.mistake,
                    "caught_by": witnesses,
                    "passes_on": collisions,
                }
            )
        cases_report.append(entry)
    followups = []
    if include_followups:
        from .category_name import WORLDS, MissingWinnerName, check_winner, run
        from .monthly_registration import check_registration

        for size in (37, 727):
            try:
                details = check_registration(size)
                followups.append(
                    {"check": f"monthly_registration/{size}", "status": "passed", **details}
                )
            except AssertionError as error:
                passed = False
                followups.append(
                    {
                        "check": f"monthly_registration/{size}",
                        "status": "failed",
                        "detail": str(error),
                    }
                )
        for world in WORLDS:
            result, _sql = run(world)
            try:
                check_winner(result, world)
            except MissingWinnerName as error:
                status, detail = "xfail", str(error)
            except AssertionError as error:
                status, detail, passed = "failed", str(error), False
            else:
                status, detail, passed = (
                    "xpass",
                    "Name is now present: remove the strict xfail",
                    False,
                )
            followups.append(
                {
                    "check": f"category_name/{world.name}",
                    "status": status,
                    "detail": detail,
                    "expected": world.expected,
                    "actual": result.rows,
                }
            )
    return {
        "passed": bool(passed),
        "followups": followups,
        "known_failure_count": sum(item["status"] == "xfail" for item in followups),
        "case_count": len(cases),
        "world_count": sum(len(c.worlds) for c in cases),
        "wrong_answer_count": sum(len(c.wrong_answers) for c in cases),
        "cases": cases_report,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="Write the full JSON discrimination matrix")
    args = parser.parse_args()
    result = report()
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str) + "\n")
    print(
        f"{'PASS' if result['passed'] else 'FAIL'}: {result['case_count']} cases, "
        f"{result['world_count']} worlds, {result['wrong_answer_count']} wrong answers"
    )
    for item in result["followups"]:
        print(f"  {item['status'].upper()}: {item['check']}")
    if result["known_failure_count"]:
        print(f"  {result['known_failure_count']} known failures remain (strict xfail)")
    for case in result["cases"]:
        for wrong in case["wrong_answers"]:
            print(
                f"  {case['case']}/{wrong['name']}: "
                f"caught by {', '.join(wrong['caught_by']) or 'NONE'}"
            )
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
