"""The raw equality contract shared by relationship measurement and query execution.

Discovery may down-rank unusual values. This contract never guesses their meaning.
Composite keys remain typed tuples, never delimiter-joined strings.
"""

import hashlib
import json
import math
import re
from collections.abc import Sequence
from datetime import datetime

from pydantic import BaseModel, Field
from sqlglot import exp

from core.sqltree import column as sql_column

VERSION = "raw-equality-v1"


def comparison_supported(child_type: str, parent_type: str) -> bool:
    """Group keys only where equality preserves each side's key distinctions.

    Integer widening and varchar lengths preserve values. A floating-point coercion
    can collapse distinct large integer keys, so it needs a separate explicit policy.
    """

    def kind(value: str) -> str:
        value = value.lower().replace(" ", "")
        if value in {"tinyint", "smallint", "int", "integer", "bigint"}:
            return "integer"
        if value == "string" or re.fullmatch(r"varchar(?:\(\d+\))?", value):
            return "varchar"
        return value

    return bool(child_type and parent_type) and kind(child_type) == kind(parent_type)


class JoinVerification(BaseModel):
    project_id: str = ""
    source_id: str = ""
    contract: str = VERSION
    signature: str
    measured_at: datetime
    child_scope: str = ""
    parent_scope: str = ""
    child_sampled: bool = True
    # Exact count comparison within this measured scope. Older, empty or sampled reads
    # have no complete-child witness; a rounded coverage percentage cannot supply one.
    all_child_rows_matched: bool | None = Field(
        default=None, strict=True, exclude_if=lambda value: value is None
    )
    parent_complete: bool = True
    parent_partition: dict[str, str] = Field(default_factory=dict)
    child_types: dict[str, str] = Field(default_factory=dict)
    parent_types: dict[str, str] = Field(default_factory=dict)
    aligned_days: list[str] = Field(default_factory=list)


def measured_coverage(matched: int, total: int) -> float:
    """A reported share whose zero and one mean exactly none and all of the counted rows."""
    if not 0 <= matched <= total:
        raise ValueError("Matched rows must be between zero and the measured row count")
    if total == 0:
        return 0.0
    ratio = matched / total
    rounded = round(ratio, 4)
    if 0 < matched < total and rounded in (0.0, 1.0):
        # A filter may rule out a join at zero, or treat two populations alike at one.
        # An integer count can also exceed the precision of the float itself.
        return min(max(ratio, math.nextafter(0.0, 1.0)), math.nextafter(1.0, 0.0))
    return rounded


def signature(pairs: Sequence[tuple[str, str]], conditions: Sequence[tuple[str, str]]) -> str:
    return hashlib.sha256(json.dumps([VERSION, list(pairs), list(conditions)]).encode()).hexdigest()


def column(name: str, alias: str | None = None) -> exp.Column:
    return sql_column(alias, name)


def equalities(pairs: Sequence[tuple[str, str]], child: str, parent: str) -> list[exp.Expr]:
    return [
        exp.EQ(this=column(left, child), expression=column(right, parent)) for left, right in pairs
    ]


def key(columns: Sequence[str]) -> exp.Expr:
    if not columns:
        raise ValueError("A join key needs at least one column")
    values = [column(name) for name in columns]
    return values[0] if len(values) == 1 else exp.Tuple(expressions=values)


def null_key(columns: Sequence[str]) -> exp.Expr:
    return exp.or_(*(exp.Is(this=column(name), expression=exp.Null()) for name in columns))
