"""Exact calculations over preserved CSV values, separate from document interpretation."""

from collections import defaultdict
from decimal import Decimal, InvalidOperation


def aggregate_rows(
    columns: list[str], rows: list[dict[str, str]], group_by: str, operation: str, value_column: str
) -> tuple[list[str], list[dict]]:
    if operation not in {"count", "average", "sum", "min", "max"}:
        raise ValueError("Unsupported aggregation")
    if group_by and group_by not in columns:
        raise ValueError("Unknown grouping column")
    if operation != "count" and value_column not in columns:
        raise ValueError("Choose a numeric source column")
    groups = defaultdict(list)
    for row in rows:
        groups[row[group_by] if group_by else ""].append(row)
    if not rows and not group_by:
        groups[""] = []
    value_name = "count" if operation == "count" else f"{operation}({value_column})"
    output = []
    for key, members in sorted(groups.items()):
        result = {group_by: key} if group_by else {}
        if operation == "count":
            result[value_name] = len(members)
        else:
            values = []
            for row in members:
                text = row[value_column].strip()
                if not text:
                    continue
                if len(text) > 100:
                    raise ValueError("Numeric value exceeds supported precision")
                try:
                    value = Decimal(text)
                except InvalidOperation as error:
                    raise ValueError("The selected column contains non-numeric values") from error
                if not value.is_finite() or abs(value.adjusted()) > 308:
                    raise ValueError("The selected column contains non-finite values")
                values.append(value)
            total = sum(values, Decimal(0))
            value = (
                (
                    total / len(values)
                    if operation == "average"
                    else total
                    if operation == "sum"
                    else min(values)
                    if operation == "min"
                    else max(values)
                )
                if values
                else None
            )
            result[value_name] = str(value) if value is not None else None
            result["numeric_rows"] = len(values)
        output.append(result)
    return ([group_by] if group_by else []) + [value_name] + (
        ["numeric_rows"] if operation != "count" else []
    ), output
