"""Check saved question receipts against an independent local suite.

Relative-date references use the receipt's execution day and a pinned CSV, never the
answer's value or its SQL to derive the expected count. Unavailable references are
reported as UNVERIFIED, not as application regressions or passes.

    python scripts/check_question_suite.py questions.log expected.json

This standalone, standard-library-only script also serves local suite runners.
"""

import argparse
import calendar
import csv
import hashlib
import io
import json
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo


class ReferenceUnavailable(ValueError):
    pass


@dataclass
class Verdict:
    question: str
    outcome: str
    reason: str
    question_id: str = ""
    observed: str | None = None
    expected: int | None = None
    reference_day: str | None = None
    source_sha256: str | None = None


def questions(text: str) -> list[dict[str, Any]]:
    """Ignore log metadata; later receipts of the same request replace earlier ones."""
    decoder, cursor = json.JSONDecoder(), 0
    found: dict[str, dict[str, Any]] = {}
    while (start := text.find("{", cursor)) >= 0:
        try:
            item, cursor = decoder.raw_decode(text, start)
        except ValueError:
            cursor = start + 1
            continue
        if (
            isinstance(item, dict)
            and isinstance(item.get("question"), str)
            and isinstance(item.get("status"), str)
        ):
            found[str(item.get("id") or f"receipt-{len(found)}")] = item
    return list(found.values())


def number(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
        return parsed if parsed.is_finite() else None
    except InvalidOperation:
        return None


def near(value: Decimal | None, gold: Any) -> bool:
    expected = number(gold)
    if value is None or expected is None:
        return False
    return abs(value - expected) < Decimal("0.5") or (
        expected > 1 and value <= 1 and abs(value * 100 - expected) < Decimal("0.05")
    )


def month_start(day: date, months: int) -> date:
    year, month = divmod(day.year * 12 + day.month - 1 - months, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def csv_reference(
    receipt: dict[str, Any], reference: dict[str, Any], base: Path
) -> tuple[int, date, date, str]:
    """UTC timestamps as stored in a timestamp column; the question day has its own zone."""
    if reference.get("kind") != "recent_calendar_months_csv":
        raise ReferenceUnavailable("unknown reference kind")
    asked = datetime.fromisoformat(receipt.get("started_at") or receipt["asked_at"])
    if asked.tzinfo is None:
        raise ReferenceUnavailable("question timestamp has no timezone")
    day = asked.astimezone(ZoneInfo(reference["question_timezone"])).date()
    months = reference["months"]
    if isinstance(months, bool) or not isinstance(months, int) or not 1 <= months <= 1200:
        raise ReferenceUnavailable("invalid reference month count")
    start = month_start(day, months)
    raw = (base / reference["file"]).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != reference["sha256"]:
        raise ReferenceUnavailable("reference CSV differs from its pinned SHA-256")
    rows = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    field, identity = reference["date_column"], reference["distinct_column"]
    if not {field, identity} <= set(rows.fieldnames or []):
        raise ReferenceUnavailable("reference CSV lacks required columns")
    included = set()
    for row in rows:
        if row[field] is None or row[identity] is None:
            raise ReferenceUnavailable("reference CSV row is incomplete")
        if not row[field].strip():
            continue
        moment = datetime.fromisoformat(row[field])
        if moment.tzinfo is not None:
            moment = moment.astimezone(UTC).replace(tzinfo=None)
        if start <= moment.date() < day:
            if not row[identity]:
                raise ReferenceUnavailable("reference row lacks an identity")
            included.add(row[identity])
    return len(included), start, day, digest


def check(records: list[dict[str, Any]], expectation: dict[str, Any], base: Path) -> Verdict:
    label = expectation["q"]
    matching = [r for r in records if label in r["question"]]
    if len(matching) != 1:
        return Verdict(label, "FAIL", "not asked" if not matching else "ambiguous question match")
    receipt = matching[0]
    answer = receipt.get("answer") or {}
    status = receipt["status"]
    rows = answer.get("rows") or []
    value = rows[0][-1] if rows and rows[0] else None
    result = Verdict(
        label,
        "FAIL",
        f"got {status}",
        str(receipt.get("id", "")),
        str(value) if value is not None else None,
    )
    want = expectation["expect"]
    if status == "needs_clarification" and (
        want == "clarify" or (want == "any" and not expectation.get("no_clarify"))
    ):
        result.outcome, result.reason = "PASS", "allowed clarification"
        return result
    if want == "not_answerable":
        result.outcome = "PASS" if status == "not_answerable" else "FAIL"
        return result
    if status != "answered" or answer.get("status", status) != "answered":
        return result
    observed = number(value)
    if "gold_source" in expectation:
        try:
            reference = expectation["gold_source"]
            if not isinstance(reference, dict):
                raise ReferenceUnavailable("invalid reference")
            gold, start, day, digest = csv_reference(receipt, reference, base)
        except ValueError, KeyError, OSError, TypeError, OverflowError:
            # A missing or changed oracle is not evidence of a wrong application answer.
            result.outcome, result.reason = "UNVERIFIED", "date reference unavailable or changed"
            return result
        result.expected, result.reference_day, result.source_sha256 = gold, day.isoformat(), digest
        period = (answer.get("spec") or {}).get("period")
        if not isinstance(period, dict):
            result.outcome, result.reason = "UNVERIFIED", "answer period not recorded"
            return result
        if (period.get("start"), period.get("end")) != (
            start.isoformat(),
            (day - timedelta(days=1)).isoformat(),
        ):
            result.reason = f"wrong period: expected {start} <= time < {day}"
            return result
        ok = observed == gold and want in {"answer", "any"}
        result.reason = f"independent CSV count on {day}: expected {gold}, got {value}"
    elif want == "any":
        ok = any(near(observed, gold) for gold in expectation.get("gold_any", []))
    else:
        ok = want == "answer" and ("gold" not in expectation or near(observed, expectation["gold"]))
    flat = " ".join(str(cell) for row in rows for cell in row)
    missing = [word for word in expectation.get("must_contain", []) if word not in flat]
    if missing:
        result.reason = "missing " + ", ".join(missing)
    result.outcome = "PASS" if ok and not missing else "FAIL"
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path)
    parser.add_argument("expected", type=Path, nargs="?")
    parser.add_argument(
        "--out", type=Path, help="save structured verdicts, without question bodies"
    )
    args = parser.parse_args()
    records = questions(args.log.read_text())
    if args.expected is None:
        if args.out:
            parser.error("--out requires an expected-case file")
        for receipt in records:
            answer = receipt.get("answer") or {}
            print(
                "Q:",
                receipt["question"],
                "|",
                receipt["status"],
                "| v",
                answer.get("knowledge_version"),
            )
            print("  cols:", answer.get("columns"))
            print("  rows:", (answer.get("rows") or [])[:5])
        return 0
    expectations = json.loads(args.expected.read_text())
    results = [check(records, expected, args.expected.parent) for expected in expectations]
    for result in results:
        print(f"  {result.outcome}  {result.question} | {result.reason} | got {result.observed}")
    print(f"{sum(r.outcome == 'PASS' for r in results)}/{len(results)} passed")
    if args.out:
        args.out.write_text(
            json.dumps([asdict(r) for r in results], ensure_ascii=False, indent=2) + "\n"
        )
    return int(any(r.outcome != "PASS" for r in results))


if __name__ == "__main__":
    raise SystemExit(main())
