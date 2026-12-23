"""A join of two daily tables checked day by day: whether it pairs the days too, over the
newest ALIGN_DAYS of them and the oldest and middle day both tables hold (part of link).
"""

import re
from collections.abc import Callable
from datetime import date, timedelta

from core.analysis.athena import QueryFailed, QueryResult
from core.analysis.link_relationships import Pair, Relationship, _and, key_sql
from core.analysis.profile import TableProfile, ident, literal
from core.query.join_contract import measured_coverage, null_key

# The newest days a date-aligned join is checked over (with its oldest and middle day), and
# how close its day-by-day match must stay to the match on the newest day alone.
ALIGN_DAYS = 3
ALIGN_TOLERANCE = 0.05


def _day(value: str) -> date | None:
    """A partition value as its day; None for another form or a day no calendar has."""
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            return date.fromisoformat(value)
        if re.fullmatch(r"\d{8}", value):
            return date(int(value[:4]), int(value[4:6]), int(value[6:]))
    except ValueError:
        return None
    return None


def _as_written(example: str, day: date) -> str:
    return day.isoformat() if "-" in example else day.strftime("%Y%m%d")


def date_key(table: TableProfile) -> tuple[str, str] | None:
    """The table's one date partition key and its newest value, when it has one."""
    pin = table.partition
    if pin is None or len(pin.temporal_keys) != 1:
        return None
    key = pin.temporal_keys[0]
    value = pin.values.get(key, "")
    return (key, value) if _day(value) else None


def alignment_sql(
    rel: Relationship,
    child: tuple[str, str],
    parent: tuple[str, str],
    days: list[str],
    quoted: bool,
) -> str:
    """Over a few recent days: child rows, those whose key finds a parent row of the same
    day, the most parent rows one (key, day) has, and how many days the child holds."""
    child_db, child_table = rel.child_table.split(".", 1)
    parent_db, parent_table = rel.parent_table.split(".", 1)
    listed = ", ".join(literal(d) if quoted else d for d in days)
    child_key, parent_key = (
        key_sql([p.child for p in rel.pairs]),
        key_sql([p.parent for p in rel.pairs]),
    )
    where_parent = _and(f" WHERE {ident(parent[0])} IN ({listed})", rel.parent_conditions)
    parent_nulls = null_key([p.parent for p in rel.pairs]).sql(dialect="trino")
    child_nulls = null_key([p.child for p in rel.pairs]).sql(dialect="trino")
    where_parent += f" AND NOT ({parent_nulls})"
    return (
        f"WITH c AS (SELECT CASE WHEN {child_nulls} THEN NULL ELSE {child_key} END AS k, "
        f"CAST({ident(child[0])} AS VARCHAR) AS d, "
        f"count(*) AS f FROM {ident(child_db)}.{ident(child_table)} "
        f"WHERE {ident(child[0])} IN ({listed}) GROUP BY 1, 2), "
        f"p AS (SELECT {parent_key} AS k, CAST({ident(parent[0])} AS VARCHAR) AS d, "
        f"count(*) AS f FROM {ident(parent_db)}.{ident(parent_table)}{where_parent} "
        "GROUP BY 1, 2), "
        "pg AS (SELECT *, max(f) OVER () AS widest FROM p) "
        "SELECT coalesce(sum(c.f), 0), "
        "coalesce(sum(CASE WHEN p.k IS NOT NULL THEN c.f END), 0), "
        "coalesce(max(p.widest), 0), count(DISTINCT c.d) "
        "FROM c LEFT JOIN pg AS p ON c.k = p.k AND c.d = p.d"
    )


def align(
    rel: Relationship,
    profiles: dict[str, TableProfile],
    filters: dict[str, str],
    query: Callable[[str], QueryResult],
) -> None:
    """A join between two daily tables is checked day by day: if the parent holds one
    row per key each day and the child still finds it on earlier days, the join pairs
    the days too. Otherwise a question over a period would attach every day of the child
    to the parent's newest day. Known paired or not, it is so said (days_read): its days
    were asked and answered, or one of its tables is not kept by the day."""
    if rel.measurement is None:
        return
    child_profile, parent_profile = profiles.get(rel.child_table), profiles.get(rel.parent_table)
    child = date_key(child_profile) if child_profile else None
    parent = date_key(parent_profile) if parent_profile else None
    if child is None or parent is None:
        rel.days_read = child_profile is not None and parent_profile is not None
        return
    child_day, parent_day = _day(child[1]), _day(parent[1])
    assert child_day is not None and parent_day is not None  # date_key keeps only a day
    newest = min(child_day, parent_day)
    recent = [newest - timedelta(days=n) for n in range(ALIGN_DAYS)]
    # Beside the newest days, the oldest and the middle day both tables hold: a question is
    # read only within the days checked (plan: verified_days), and a warehouse of daily
    # snapshots is asked of its past as often as of its last three days.
    firsts = [
        _day(p.partition.first.get(key, ""))
        for p, key in ((child_profile, child[0]), (parent_profile, parent[0]))
        if p is not None and p.partition is not None
    ]
    oldest = max((d for d in firsts if d is not None), default=None)
    spread = (
        [oldest, oldest + (newest - oldest) / 2]
        if oldest is not None and oldest < recent[-1]
        else []
    )
    days = [_as_written(child[1], day) for day in dict.fromkeys([*recent, *spread])]
    # Written the way the table's own filter writes it: quoted, or a number.
    quoted = "'" in filters.get(rel.child_table, "'")
    try:
        values = [
            int(v or 0) for v in query(alignment_sql(rel, child, parent, days, quoted)).rows[0]
        ]
    except QueryFailed as error:
        rel.error = f"날짜 맞춤을 재지 못함: {str(error)[:300]}"
        return
    rows, matched, most, seen = values
    rel.days_read = True
    coverage = matched / rows if rows else 0.0
    if seen >= 2 and most <= 1 and coverage >= rel.measurement.child_containment - ALIGN_TOLERANCE:
        rel.aligned_on = Pair(child=child[0], parent=parent[0])
        rel.aligned_coverage = measured_coverage(matched, rows)
        if rel.verification:
            rel.verification.aligned_days = days
