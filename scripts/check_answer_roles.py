"""Grade complete saved answers using only the public role/of v1 contract.

This independent standard-library checker never imports the product, interprets SQL,
uses headers to select a column, or derives expected values from answer cells.
Its numeric, bag and pinned-CSV comparison policies retain the prior suite contract.
"""

import argparse
import calendar
import csv
import hashlib
import io
import json
import re
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from itertools import pairwise
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo


class ReferenceUnavailable(ValueError):
    pass


@dataclass
class Verdict:
    outcome: str
    reason: str
    measure_index: int | None = None
    key_index: int | None = None
    observed: str | None = None
    expected: int | None = None
    reference_day: str | None = None
    source_sha256: str | None = None


ROLES = frozenset({"dimension", "dimension_label", "dimension_kind", "measure", "unknown"})
DEPENDENT = frozenset({"dimension_label", "dimension_kind"})


def column_roles(answer: dict[str, Any]) -> tuple[list[str], list[dict[str, Any]]]:
    """Validate the wire contract without reading values, labels' meanings, or spec."""
    columns = answer.get("columns")
    if (
        not isinstance(columns, list)
        or not columns
        or not all(isinstance(column, str) for column in columns)
    ):
        raise ReferenceUnavailable("columns_missing")
    schema = answer.get("column_schema")
    if not isinstance(schema, dict):
        raise ReferenceUnavailable("schema_missing")
    if type(schema.get("version")) is not int or schema["version"] != 1:
        raise ReferenceUnavailable("schema_version_unsupported")
    if set(schema) != {"version", "columns"}:
        raise ReferenceUnavailable("schema_fields_invalid")
    roles = schema.get("columns")
    if not isinstance(roles, list) or len(roles) != len(columns):
        raise ReferenceUnavailable("schema_length_invalid")
    for item in roles:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("role"), str)
            or item["role"] not in ROLES
        ):
            raise ReferenceUnavailable("role_invalid")
        role = item["role"]
        if role in DEPENDENT:
            parent = item.get("of")
            if (
                set(item) != {"role", "of"}
                or type(parent) is not int
                or not 0 <= parent < len(roles)
                or not isinstance(roles[parent], dict)
                or roles[parent].get("role") != "dimension"
            ):
                raise ReferenceUnavailable("of_invalid")
        elif set(item) != {"role"}:
            raise ReferenceUnavailable("role_fields_invalid")
    return columns, roles


def numeric_type(value: Any) -> bool:
    """A known SQL numeric type; cells and the expected number never supply a type."""
    if not isinstance(value, str):
        return False
    value = " ".join(value.lower().split())
    if value in {
        "tinyint",
        "smallint",
        "int",
        "integer",
        "bigint",
        "real",
        "float",
        "double",
        "double precision",
        "decimal",
        "numeric",
    }:
        return True
    parsed = re.fullmatch(r"(?:decimal|numeric)\((\d+)(?:,(\d+))?\)", value.replace(" ", ""))
    if not parsed:
        return False
    precision, scale = int(parsed[1]), int(parsed[2] or 0)
    return 1 <= precision <= 38 and 0 <= scale <= precision


def measure_column(answer: dict[str, Any]) -> tuple[int, list[dict[str, Any]]]:
    columns, roles = column_roles(answer)
    if any(item["role"] == "unknown" for item in roles):
        raise ReferenceUnavailable("roles_unknown")
    measures = [index for index, item in enumerate(roles) if item["role"] == "measure"]
    if len(measures) != 1:
        raise ReferenceUnavailable("single_measure_required")
    types = answer.get("column_types")
    if not isinstance(types, list) or len(types) != len(columns):
        raise ReferenceUnavailable("types_missing_or_misaligned")
    if not numeric_type(types[measures[0]]):
        raise ReferenceUnavailable("measure_type_not_numeric")
    return measures[0], roles


def key_column(roles: list[dict[str, Any]], key: dict[str, Any]) -> int:
    """The fixture declares its mode in advance; no name or value chooses that mode."""
    if (
        not isinstance(key, dict)
        or set(key) != {"mode", "values"}
        or key.get("mode") not in {"dimension", "name_label"}
        or not isinstance(key.get("values"), list)
        or not key["values"]
        or not all(
            isinstance(value, (str, int, float)) and not isinstance(value, bool)
            for value in key["values"]
        )
    ):
        raise ReferenceUnavailable("key_reference_invalid")
    dimensions = [i for i, item in enumerate(roles) if item["role"] == "dimension"]
    labels = [i for i, item in enumerate(roles) if item["role"] == "dimension_label"]
    if len(dimensions) != 1 or len(labels) > 1:
        raise ReferenceUnavailable("key_role_ambiguous")
    if key["mode"] == "dimension":
        return dimensions[0]
    if len(labels) != 1 or roles[labels[0]]["of"] != dimensions[0]:
        raise ReferenceUnavailable("name_label_missing")
    return labels[0]


def full_data(receipt: dict[str, Any], answer: dict[str, Any]) -> bool:
    """Compact views change values and can hide another measure outside their 40 columns."""
    compact_fields = {
        "row_offset",
        "rows_available",
        "next_offset",
        "sql_truncated",
        "notes_truncated",
        "preview_clipped",
    }
    return not any(compact_fields & set(item) for item in (receipt, answer))


def check(records: list[dict[str, Any]], expectation: dict[str, Any], base: Path) -> Verdict:
    matching = [
        record
        for record in records
        if isinstance(record.get("question"), str) and expectation["q"] in record["question"]
    ]
    if len(matching) != 1:
        return Verdict("FAIL", "question_missing" if not matching else "question_ambiguous")
    receipt = matching[0]
    status, want = receipt.get("status"), expectation["expect"]
    if status == "needs_clarification" and (
        want == "clarify" or (want == "any" and not expectation.get("no_clarify"))
    ):
        return Verdict("PASS", "allowed_clarification")
    if want == "not_answerable":
        return Verdict("PASS" if status == want else "FAIL", "status")
    answer = receipt.get("answer")
    if not isinstance(answer, dict):
        return Verdict("UNVERIFIED" if status == "answered" else "FAIL", "full_answer_missing")
    if status != "answered" or answer.get("status", status) != "answered":
        return Verdict("FAIL", "not_answered")
    if not full_data(receipt, answer):
        return Verdict("UNVERIFIED", "full_data_required")
    # Legacy field selectors are never interpreted by this checker.
    if "value_column" in expectation or "gold_key" in expectation:
        return Verdict("UNVERIFIED", "legacy_selector_unsupported")
    rows = answer.get("rows") or []
    needs_value = any(
        key in expectation
        for key in ("gold", "gold_any", "gold_source", "key", "order_by", "gold_rows")
    )
    result = Verdict("FAIL", "value_mismatch")
    value = None
    if needs_value:
        try:
            result.measure_index, roles = measure_column(answer)
            columns = answer["columns"]
            if not isinstance(rows, list) or not all(
                isinstance(row, list) and len(row) == len(columns) for row in rows
            ):
                return Verdict("FAIL", "row_width_invalid")
            if "key" in expectation:
                result.key_index = key_column(roles, expectation["key"])
                matched = [
                    index
                    for index, row in enumerate(rows)
                    if row[result.key_index] in expectation["key"]["values"]
                ]
                if len(matched) != 1:
                    result.reason = "single_key_row_required"
                    return result
                if expectation.get("ordered") and matched[0] != 0:
                    result.reason = "leading_key_not_first"
                    return result
                value = rows[matched[0]][result.measure_index]
            else:
                if (
                    not expectation.get("ordered")
                    and "gold_rows" not in expectation
                    and len(rows) != 1
                ):
                    result.reason = "scalar_requires_one_row"
                    return result
                value = rows[0][result.measure_index] if rows else None
        except ReferenceUnavailable as error:
            result.outcome, result.reason = "UNVERIFIED", str(error)
            return result
        result.observed = str(value) if value is not None else None
    observed = number(value)
    if "gold_rows" in expectation:
        gold_rows = expectation["gold_rows"]
        if not isinstance(gold_rows, list) or not all(isinstance(row, list) for row in gold_rows):
            return Verdict("UNVERIFIED", "full_row_reference_invalid")
        if answer.get("truncated") or any(
            isinstance(note, dict) and str(note.get("code", "")).startswith("answer.truncated")
            for note in answer.get("notes", [])
        ):
            return Verdict("UNVERIFIED", "full_rows_unavailable")
        ok = want in {"answer", "any"} and rows_match(
            rows, gold_rows, ordered=expectation.get("ordered", False)
        )
    elif "gold_source" in expectation:
        try:
            reference = expectation["gold_source"]
            if not isinstance(reference, dict):
                raise ReferenceUnavailable("invalid reference")
            gold, start, day, digest = csv_reference(receipt, reference, base)
        except ValueError, KeyError, OSError, TypeError, OverflowError:
            return Verdict("UNVERIFIED", "date_reference_unavailable")
        result.expected, result.reference_day, result.source_sha256 = gold, day.isoformat(), digest
        spec = answer.get("spec")
        period = spec.get("period") if isinstance(spec, dict) else None
        if not isinstance(period, dict):
            return Verdict("UNVERIFIED", "answer_period_unavailable")
        if (period.get("start"), period.get("end")) != (
            start.isoformat(),
            (day - timedelta(days=1)).isoformat(),
        ):
            result.reason = "period_mismatch"
            return result
        ok = observed == gold and want in {"answer", "any"}
    elif want == "any":
        gold_values = [
            *expectation.get("gold_any", []),
            *([expectation["gold"]] if "gold" in expectation else []),
        ]
        ok = any(near(observed, gold) for gold in gold_values)
    else:
        ok = want == "answer" and ("gold" not in expectation or near(observed, expectation["gold"]))
    if "order_by" in expectation:
        order = expectation["order_by"]
        if (
            not isinstance(order, dict)
            or set(order) != {"direction"}
            or order["direction"] not in {"asc", "desc"}
        ):
            return Verdict("UNVERIFIED", "order_reference_invalid")
        values = [number(row[result.measure_index]) for row in rows]
        if any(value is None for value in values) or not all(
            left is not None
            and right is not None
            and (left <= right if order["direction"] == "asc" else left >= right)
            for left, right in pairwise(values)
        ):
            result.reason = "order_mismatch"
            return result
    flat = " ".join(str(cell) for row in rows for cell in row)
    if any(word not in flat for word in expectation.get("must_contain", [])):
        result.reason = "required_text_missing"
        return result
    result.outcome = "PASS" if ok else "FAIL"
    result.reason = "reference_satisfied" if ok else "value_mismatch"
    return result


def read_receipts(path: Path) -> list[dict[str, Any]]:
    """Only complete raw JSON, not a compact tool transcript or partial log scrape."""
    value = json.loads(path.read_text())
    if isinstance(value, dict):
        value = [value]
    if not isinstance(value, list) or not all(
        isinstance(item, dict)
        and isinstance(item.get("question"), str)
        and isinstance(item.get("status"), str)
        for item in value
    ):
        raise ValueError("raw_receipts_required")
    identities = [item.get("id") for item in value if item.get("id") is not None]
    if len(identities) != len(set(identities)):
        raise ValueError("duplicate_receipt_ids")
    return value


def summarize(results: list[Verdict]) -> dict[str, Any]:
    outcomes = Counter(result.outcome for result in results)
    return {
        "outcomes": {name: outcomes[name] for name in ("PASS", "FAIL", "UNVERIFIED")},
        "unverified_reasons": dict(
            Counter(result.reason for result in results if result.outcome == "UNVERIFIED")
        ),
    }


def read_logged_receipts(path: Path) -> list[dict[str, Any]]:
    """Extract complete raw receipt objects from the old CLI's mixed stdout transport.

    This changes neither result cells nor column selection. A later serialized
    receipt with the same ID replaces its progress record, as the old CLI did.
    Compact-view markers are still rejected by check().
    """
    text = path.read_text()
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


def compat_main(argv: list[str] | None = None) -> int:
    """Old invocation/verdict-list format over this module's sole role-only checker."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path)
    parser.add_argument("expected", type=Path, nargs="?")
    parser.add_argument("--reference-base", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    records = read_logged_receipts(args.log)
    if args.expected is None:
        if args.out:
            parser.error("--out requires an expected-case file")
        print(json.dumps({"receipts": len(records)}))
        return 0
    expectations = json.loads(args.expected.read_text())
    if not isinstance(expectations, list) or len(records) != len(expectations):
        raise ValueError("receipt_count_mismatch")
    results = [
        check(records, expected, args.reference_base or args.expected.parent)
        for expected in expectations
    ]
    for index, result in enumerate(results, 1):
        print(f"  {result.outcome}  case {index} | {result.reason}")
    summary = summarize(results)
    summary["outcomes"] = {key.lower(): value for key, value in summary["outcomes"].items()}
    print("summary: " + json.dumps(summary, ensure_ascii=False))
    print(f"{sum(result.outcome == 'PASS' for result in results)}/{len(results)} passed")
    if args.out:
        args.out.write_text(
            json.dumps(
                [
                    {"question": expected["q"], **asdict(result)}
                    for expected, result in zip(expectations, results, strict=True)
                ],
                ensure_ascii=False,
                indent=2,
            )
            + "\n"
        )
    return int(any(result.outcome != "PASS" for result in results))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipts", type=Path)
    parser.add_argument("expected", type=Path)
    parser.add_argument("--reference-base", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    records = read_receipts(args.receipts)
    expectations = json.loads(args.expected.read_text())
    if not isinstance(expectations, list) or len(records) != len(expectations):
        raise ValueError("receipt_count_mismatch")
    results = [
        check(records, expected, args.reference_base or args.expected.parent)
        for expected in expectations
    ]
    report = {"summary": summarize(results), "cases": [asdict(result) for result in results]}
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    # No questions, identifiers, answers, SQL, or gold values are printed.
    print(json.dumps(report["summary"], ensure_ascii=False))
    return int(any(result.outcome != "PASS" for result in results))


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


def rows_match(rows: list[list[Any]], gold: list[list[Any]], *, ordered: bool = False) -> bool:
    """Compare complete rows, retaining multiplicity and exact numeric values.

    JSON numeric gold cells accept their SQL string representation. String keys stay
    exact: an identifier "01" is not the number 1. A bag requires a complete matching,
    not a set comparison that would discard duplicate or missing rows.
    """
    if len(rows) != len(gold) or not all(isinstance(row, list) for row in rows):
        return False

    def matches(actual: list[Any], expected: list[Any]) -> bool:
        if len(actual) != len(expected):
            return False
        return all(
            number(e) is not None and number(a) == number(e)
            if isinstance(e, (int, float, Decimal)) and not isinstance(e, bool)
            else a == e
            for a, e in zip(actual, expected, strict=True)
        )

    if ordered:
        return all(matches(row, expected) for row, expected in zip(rows, gold, strict=True))
    # Exact string keys and numeric cells can overlap (e.g. "1" and 1). Find a
    # complete matching rather than letting a greedy choice consume a stricter row.
    owner: dict[int, int] = {}
    assigned: dict[int, int] = {}
    for wanted in range(len(gold)):
        queue, reached, parents = [wanted], {wanted}, {}
        free: int | None = None
        for expected_index in queue:
            for actual_index, row in enumerate(rows):
                if actual_index in parents or not matches(row, gold[expected_index]):
                    continue
                parents[actual_index] = expected_index
                if actual_index not in owner:
                    free = actual_index
                    break
                previous = owner[actual_index]
                if previous not in reached:
                    reached.add(previous)
                    queue.append(previous)
            if free is not None:
                break
        if free is None:
            return False
        while free is not None:
            expected_index = parents[free]
            previous_match = assigned.get(expected_index)
            assigned[expected_index], owner[free] = free, expected_index
            free = previous_match
    return True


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


if __name__ == "__main__":
    raise SystemExit(main())
