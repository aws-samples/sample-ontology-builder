"""Amounts a writer can compare across sentences in this turn.

Use only complete, scalar result rows. Never infer a pair by searching for two
numbers in unrelated tools. Older transcripts may name the two parts explicitly.
No comparison here is a judgement about membership or completeness of a list.
"""

import re
from decimal import Decimal, localcontext
from typing import Any

from core.query.said_figures import Difference

type Result = dict[str, Any]


def _amounts(data: Result, width: int) -> tuple[list[str], list[str], list[Decimal]] | None:
    rows, columns, kinds = data.get("rows"), data.get("columns"), data.get("column_types")
    if (
        data.get("status") != "answered"
        or any(
            data.get(k)
            for k in (
                "withheld",
                "unconfirmed",
                "cancel_requested",
                "tool_error",
                "truncated",
                "data_truncated",
                "row_offset",
                "next_offset",
                "column_readings",
                "preview_clipped",
            )
        )
        or data.get("total_rows") != 1
        or data.get("rows_available") != 1
        or not isinstance(rows, list)
        or len(rows) != 1
        or not isinstance(rows[0], list)
        or not isinstance(columns, list)
        or not isinstance(kinds, list)
        or any(len(v) != width for v in (rows[0], columns, kinds))
    ):
        return None
    if not all(isinstance(c, str) and c.strip() for c in columns):
        return None
    values = []
    for kind, value in zip(kinds, rows[0], strict=True):
        if not (
            isinstance(kind, str)
            and (match := re.fullmatch(r"decimal\((\d{1,2}),\s*(\d{1,2})\)", kind.lower()))
            and isinstance(value, str)
            and re.fullmatch(r"-?\d{1,38}(?:\.\d{1,38})?", value)
        ):
            return None
        precision, scale = map(int, match.groups())
        whole, _, fraction = value.lstrip("-").partition(".")
        if (
            not 0 <= scale <= precision <= 38
            or len(fraction) > scale
            or len(whole.lstrip("0")) > precision - scale
        ):
            return None
        values.append(Decimal(value))
    return columns, kinds, values


def comparison(data: Result) -> Difference | None:
    """One row with two bounds for the same figure, or two named scalar parts."""
    if data.get("status") == "answered":
        row = _amounts(data, 2)
        if not row:
            return None
        (a, b), (ka, kb), (x, y) = row
        if (
            ka == kb
            and a != b
            and re.sub(r"\d+", "#", a) == re.sub(r"\d+", "#", b)
            and any(c.isalpha() for c in a)
        ):
            return Difference(x, y)
        return None

    link = data.get("sum_comparison")
    if (
        data.get("status") != "split"
        or not isinstance(link, dict)
        or any(data.get(k) for k in ("withheld", "cancel_requested", "tool_error"))
        or link.get("contributions") == "conflict"
    ):
        return None
    parts, ids = data.get("part_results"), data.get("parts")
    base = link.get("base_part")
    alternative = link.get("alternative_part")
    if type(base) is not int or type(alternative) is not int:
        return None
    positions = base, alternative
    if (
        not isinstance(parts, list)
        or not isinstance(ids, list)
        or len(parts) != len(ids)
        or not 2 <= len(ids) <= 4
        or not all(isinstance(k, str) and k for k in ids)
        or len(set(ids)) != len(ids)
        or base == alternative
        or not all(1 <= i <= len(ids) for i in positions)
    ):
        return None
    left, right = (parts[i - 1] for i in positions)
    for part, index in zip((left, right), positions, strict=True):
        if not isinstance(part, dict) or part.get("question_id") != ids[index - 1]:
            return None
        # compact_split elides equal project and conversation ids.
        for key in ("project_id", "conversation_id", "knowledge_version"):
            if (
                not data.get(key)
                or part.get(key, data[key] if key != "knowledge_version" else None) != data[key]
            ):
                return None
    first, second = _amounts(left, 1), _amounts(right, 1)
    if (
        not first
        or not second
        or first[:2] != second[:2]
        or left.get("period") != right.get("period")
    ):
        return None
    x, y = first[2][0], second[2][0]
    with localcontext() as context:
        context.prec = 80
        if link.get("alternative_minus_base") != format(y - x, "f"):
            return None
    return Difference(x, y, declared=True)
