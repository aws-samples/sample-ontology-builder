"""JSON scalar values and MongoDB Extended JSON, without a database client.

Values are staged as text (or JSON null). Their proposed SQL type never discards
integer digits, decimal precision, a timezone, or sub-millisecond timestamp digits.
"""

import base64
import binascii
import math
import re
import uuid
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from core.sources.csv_files import ColumnType


class JsonFormatError(ValueError):
    """An invalid input, reported without including a record's values."""


def extended(value: Any) -> Any:
    if not isinstance(value, dict) or len(value) != 1:
        return value
    key, inner = next(iter(value.items()))
    try:
        if key == "$oid":
            if not isinstance(inner, str) or not re.fullmatch(r"[0-9a-fA-F]{24}", inner):
                raise ValueError()
            return inner.lower()
        if key in {"$numberInt", "$numberLong"}:
            if not isinstance(inner, str) or not re.fullmatch(r"-?\d+", inner):
                raise ValueError()
            number = int(inner)
            bits = 32 if key == "$numberInt" else 64
            if not -(2 ** (bits - 1)) <= number < 2 ** (bits - 1):
                raise ValueError()
            return number
        if key in {"$numberDouble", "$numberDecimal"}:
            if not isinstance(inner, str):
                raise ValueError()
            number = Decimal(inner)
            # Decimal128 explicitly requests decimal precision, not a binary float.
            return number if key == "$numberDouble" and number.is_finite() else inner
        if key == "$date":
            if isinstance(inner, dict):
                if set(inner) != {"$numberLong"}:
                    raise ValueError()
                millis = extended(inner)
                # Integer arithmetic: no float rounding of the original millisecond.
                seconds, rest = divmod(millis, 1000)
                return datetime.fromtimestamp(seconds, UTC).replace(microsecond=rest * 1000)
            if not isinstance(inner, str):
                raise ValueError()
            found = datetime.fromisoformat(inner.replace("Z", "+00:00"))
            if found.tzinfo is None:
                raise ValueError()
            fraction = re.search(r"\.(\d+)", inner)
            if fraction and any(d != "0" for d in fraction[1][6:]):
                # datetime would truncate nanoseconds before cell() sees them.
                return inner
            return found.astimezone(UTC)
        if key == "$binary":
            if not isinstance(inner, dict) or set(inner) != {"base64", "subType"}:
                raise ValueError()
            subtype = inner["subType"]
            if not isinstance(subtype, str) or not re.fullmatch(r"[0-9a-fA-F]{2}", subtype):
                raise ValueError()
            data = base64.b64decode(inner["base64"], validate=True)
            if subtype == "04":
                if len(data) != 16:
                    raise ValueError()
                return str(uuid.UUID(bytes=data))
            # Other subtypes, including legacy UUIDs, retain their representation.
            return {"binary_base64": inner["base64"], "binary_subtype": subtype}
        if key == "$timestamp":
            if not isinstance(inner, dict) or set(inner) != {"t", "i"}:
                raise ValueError()
            if any(type(v) is not int or not 0 <= v < 2**32 for v in inner.values()):
                raise ValueError()
            return {"timestamp_seconds": inner["t"], "timestamp_increment": inner["i"]}
    except ValueError, TypeError, OverflowError, OSError, InvalidOperation, binascii.Error:
        raise JsonFormatError(f"잘못된 Extended JSON 타입입니다: {key}") from None
    return value


def cell(value: Any) -> tuple[str | None, ColumnType, bool]:
    """Text, proposed type, and whether a numeric value fits an IEEE double exactly
    enough for the source's decimal spelling (large integer IDs never become doubles).
    """
    if value is None:
        return None, "string", True
    if isinstance(value, bool):
        return str(value).lower(), "boolean", True
    if isinstance(value, int):
        return str(value), "bigint" if -(2**63) <= value < 2**63 else "string", abs(value) <= 2**53
    if isinstance(value, Decimal):
        text = str(value)
        if not value.is_finite():
            return text, "string", False
        fits = math.isfinite(float(value)) and Decimal(str(float(value))) == value
        return text, "double" if fits else "string", fits
    if isinstance(value, float):
        if not math.isfinite(value):
            raise JsonFormatError("JSON에는 유한한 숫자만 사용할 수 있습니다.")
        return repr(value), "double", True
    if isinstance(value, datetime):
        utc = value.astimezone(UTC)
        if utc.microsecond % 1000:
            return utc.isoformat(), "string", False
        return (
            utc.strftime("%Y-%m-%d %H:%M:%S.") + f"{utc.microsecond // 1000:03d}",
            "timestamp",
            True,
        )
    if isinstance(value, str):
        # Numeric strings are strings: a code's spelling belongs to its source.
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            try:
                datetime.strptime(value, "%Y-%m-%d")
                return value, "date", True
            except ValueError:
                pass
        return value, "string", True
    raise JsonFormatError("테이블로 변환할 수 없는 JSON 값입니다.")
