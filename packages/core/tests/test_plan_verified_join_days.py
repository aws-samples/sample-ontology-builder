"""A verified day-aligned relationship is used only within the days it measured."""

from datetime import UTC, date, datetime

import pytest
from test_query_semantics import column, join, loaded, snapshot, table
from trino_duckdb import to_duckdb

from core.query import scan_estimate
from core.query.join_contract import JoinVerification, signature
from core.query.plan import compile_plan
from core.query.plan.errors import ResolveError
from core.query.plan.nodes import JoinN1, walk
from core.query.spec import Dimension, Measure, Period, QuerySpec

TODAY = date(2026, 7, 5)
FIRST, LAST = date(2026, 7, 1), date(2026, 7, 3)


def dated(id_, day, columns, *, role):
    return table(
        id_,
        [column(day, "date", "time", partition_key=True), *columns],
        role=role,
        temporal_partition_keys=[day],
        earliest_partition={day: "2026-06-30"},
        latest_partition={day: "2026-07-04"},
        key_columns=[day, columns[0].name],
        key_verified=True,
    )


SALES = dated(
    "d.sales",
    "sale_day",
    [
        column("member_id", "string", "identifier"),
        column("amount", "bigint", "measure"),
    ],
    role="event",
)
MEMBERS = dated(
    "d.members",
    "member_day",
    [
        column("member_id", "string", "identifier"),
        column("region_id", "string", "identifier"),
    ],
    role="snapshot",
)
REGIONS = dated(
    "d.regions",
    "region_day",
    [
        column("region_id", "string", "identifier"),
        column("label", "string", "attribute"),
    ],
    role="snapshot",
)


def verified(child, parent, pair, days=(FIRST, LAST)):
    relation = join(child.id, parent.id, pair)
    return relation.model_copy(
        update={
            "aligned_on": (
                child.temporal_partition_keys[0],
                parent.temporal_partition_keys[0],
            ),
            "verification": JoinVerification(
                project_id="p",
                source_id="s",
                signature=signature(relation.pairs, relation.parent_conditions),
                measured_at=datetime(2026, 7, 4, tzinfo=UTC),
                aligned_days=[str(day) for day in days],
            ),
        }
    )


TO_MEMBER = verified(SALES, MEMBERS, ("member_id", "member_id"))
TO_REGION = verified(MEMBERS, REGIONS, ("region_id", "region_id"))
KNOWN = snapshot([SALES, MEMBERS, REGIONS], [TO_MEMBER, TO_REGION])
ROWS = {
    SALES.id: [(date(2026, 7, day), "m", 10 * day) for day in (1, 2, 3)],
    MEMBERS.id: [(date(2026, 7, day), "m", "r") for day in (1, 2, 3)],
    REGIONS.id: [(date(2026, 7, day), "r", label) for day, label in ((1, "A"), (2, "B"), (3, "C"))],
}


def asked(period):
    return QuerySpec(
        answerable=True,
        measures=[Measure(table=SALES.id, column="amount", aggregation="sum", label="sales")],
        dimensions=[Dimension(table=REGIONS.id, column="label", label="region")],
        period=period,
    )


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        (FIRST, LAST, [("A", 10), ("B", 20), ("C", 30)]),
        (FIRST, FIRST, [("A", 10)]),
        (LAST, LAST, [("C", 30)]),
        (date(2026, 7, 2), date(2026, 7, 2), [("B", 20)]),
    ],
)
def test_verified_days_include_both_ends_and_follow_each_hops_own_day(start, end, expected):
    planned = compile_plan(KNOWN, asked(Period(start=start, end=end)), today_is=TODAY)
    followed = {
        relation.id: relation
        for node in walk(planned.plan)
        if isinstance(node, JoinN1)
        for relation in node.via
    }
    assert set(followed) == {TO_MEMBER.id, TO_REGION.id}
    assert all(relation.verified_days == (FIRST, LAST) for relation in followed.values())
    # Renaming the day at each hop must also keep its partition bound. Matching the
    # right rows while scanning every older snapshot is not the same read contract.
    reads = scan_estimate.estimate(KNOWN, planned.sql).reads
    assert {read.table: read.partitions for read in reads} == {
        source.id: (end - start).days + 1 for source in (SALES, MEMBERS, REGIONS)
    }
    with loaded(KNOWN, ROWS) as db:
        actual = db.execute(to_duckdb(planned.sql)).fetchall()
    assert sorted(actual) == expected


@pytest.mark.parametrize(
    "period",
    [
        Period(start=date(2026, 6, 30), end=LAST),
        Period(start=FIRST, end=date(2026, 7, 4)),
        None,
    ],
)
def test_an_aligned_join_refuses_an_unknown_or_partly_unverified_day_range(period):
    with pytest.raises(ResolveError) as caught:
        compile_plan(KNOWN, asked(period), today_is=TODAY)
    assert caught.value.code == "join.unverified_scope"
    assert caught.value.params["join"] == TO_MEMBER.id


@pytest.mark.parametrize(
    "days",
    [
        (date(2026, 7, 2), LAST),
        (FIRST, date(2026, 7, 2)),
    ],
)
def test_each_later_hop_must_cover_the_original_rows_days(days):
    later = verified(MEMBERS, REGIONS, ("region_id", "region_id"), days)
    known = snapshot([SALES, MEMBERS, REGIONS], [TO_MEMBER, later])
    with pytest.raises(ResolveError) as caught:
        compile_plan(known, asked(Period(start=FIRST, end=LAST)), today_is=TODAY)
    assert caught.value.code == "join.unverified_scope"
    assert caught.value.params["join"] == TO_REGION.id
