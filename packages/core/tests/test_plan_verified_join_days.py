"""A verified day-aligned relationship is used only within the days it measured, and on those since
where the last of them was its parent's newest then (knowledge/join_scope.py)."""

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


def verified(child, parent, pair, days=(FIRST, LAST), newest_then=None):
    """`newest_then`: the parent's newest day when it was measured; not known if None."""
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
                parent_partition=(
                    {parent.temporal_partition_keys[0]: str(newest_then)} if newest_then else {}
                ),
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


def held_until(
    member_newest,
    region_newest,
    *,
    member_then=LAST,
    region_then=LAST,
    sales="2026-07-06",
    role="snapshot",
):
    """The sales, their members and the members' regions, both relationships checked to LAST: each
    parent's newest day now, and what it was when they were measured. `role`: the parents'."""

    def at(source, day, **more):
        [key] = source.temporal_partition_keys
        return source.model_copy(update={"latest_partition": {key: str(day)}, **more})

    members = at(MEMBERS, member_newest, role=role)
    regions = at(REGIONS, region_newest, role=role)
    return snapshot(
        [at(SALES, sales), members, regions],
        [
            verified(SALES, members, ("member_id", "member_id"), newest_then=member_then),
            verified(members, regions, ("region_id", "region_id"), newest_then=region_then),
        ],
    )


FIFTH = date(2026, 7, 5)
SINCE = {
    SALES.id: [(date(2026, 7, day), "m", 10 * day) for day in (1, 2, 3, 4, 5)],
    MEMBERS.id: [(date(2026, 7, day), "m", "r") for day in (1, 2, 3, 4, 5)],
    REGIONS.id: [(date(2026, 7, d), "r", at) for d, at in enumerate("ABCDE", start=1)],
}


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        (FIRST, FIFTH, [("A", 10), ("B", 20), ("C", 30), ("D", 40), ("E", 50)]),
        (FIFTH, FIFTH, [("E", 50)]),
        (LAST, date(2026, 7, 4), [("C", 30), ("D", 40)]),
        (FIRST, LAST, [("A", 10), ("B", 20), ("C", 30)]),
    ],
)
@pytest.mark.parametrize("role", ["snapshot", "event"])
def test_the_days_since_are_read_where_the_last_checked_was_the_newest_then(
    start, end, expected, role
):
    """Checked until the newest day there was, a relationship by day has held on each day since: the
    day after the analysis, a question to its newest day was refused. What happened on each day is
    met by those of that day too."""
    known = held_until(FIFTH, FIFTH, role=role)
    planned = compile_plan(known, asked(Period(start=start, end=end)), today_is=date(2026, 7, 6))
    with loaded(known, SINCE) as db:
        assert sorted(db.execute(to_duckdb(planned.sql)).fetchall()) == expected


def test_a_question_of_no_period_reads_the_newest_day_since():
    known = held_until(FIFTH, FIFTH, sales=FIFTH)
    planned = compile_plan(known, asked(None), today_is=date(2026, 7, 6))
    with loaded(known, SINCE) as db:
        assert db.execute(to_duckdb(planned.sql)).fetchall() == [("E", 50)]


@pytest.mark.parametrize(
    ("known", "start", "end", "refuses"),
    [
        pytest.param(held_until(FIFTH, FIFTH), date(2026, 6, 30), LAST, TO_MEMBER, id="before"),
        pytest.param(
            held_until(FIFTH, FIFTH), FIRST, date(2026, 7, 6), TO_MEMBER, id="after the parent's"
        ),
        # Of each relationship, its own parent's newest day.
        pytest.param(
            held_until(date(2026, 7, 4), FIFTH), FIRST, FIFTH, TO_MEMBER, id="the first's"
        ),
        pytest.param(held_until(FIFTH, date(2026, 7, 4)), FIRST, FIFTH, TO_REGION, id="the next's"),
        # The parent held a later day than the last checked, or its newest is not known.
        pytest.param(
            held_until(FIFTH, FIFTH, member_then=date(2026, 7, 4)),
            FIRST,
            date(2026, 7, 4),
            TO_MEMBER,
            id="not the newest then",
        ),
        pytest.param(
            held_until(FIFTH, FIFTH, region_then=None),
            FIRST,
            date(2026, 7, 4),
            TO_REGION,
            id="the newest then not known",
        ),
    ],
)
def test_no_other_day_is_read(known, start, end, refuses):
    with pytest.raises(ResolveError) as caught:
        compile_plan(known, asked(Period(start=start, end=end)), today_is=date(2026, 7, 7))
    assert caught.value.code == "join.unverified_scope"
    assert caught.value.params["join"] == refuses.id


def test_a_question_of_every_day_there_is_is_not_read_by_the_days_checked():
    """Day by day with no period: every partition is read, those before the first checked too."""
    of_every_day = asked(None)
    by_day = Dimension(table=SALES.id, column="sale_day", time_grain="day", label="day")
    of_every_day.dimensions.append(by_day)
    with pytest.raises(ResolveError) as caught:
        compile_plan(held_until(FIFTH, FIFTH), of_every_day, today_is=date(2026, 7, 6))
    assert caught.value.code == "join.unverified_scope"


def test_asked_of_an_earlier_day_the_days_checked_stay_what_they_were():
    known = held_until(date(2026, 7, 2), date(2026, 7, 2), sales=date(2026, 7, 2))
    period = Period(start=FIRST, end=LAST)
    planned = compile_plan(known, asked(period), today_is=date(2026, 7, 2))
    followed = [r for n in walk(planned.plan) if isinstance(n, JoinN1) for r in n.via]
    assert {(r.verified_days, r.verified_until) for r in followed} == {((FIRST, LAST), LAST)}


@pytest.mark.parametrize("days", [(), ("2026-07-01", "each")])
def test_a_relationship_of_days_not_known_is_not_followed(days):
    unknown = TO_MEMBER.model_copy(
        update={
            "verification": TO_MEMBER.verification.model_copy(update={"aligned_days": list(days)})
        }
    )
    with pytest.raises(ResolveError) as caught:
        compile_plan(
            snapshot([SALES, MEMBERS, REGIONS], [unknown, TO_REGION]),
            asked(Period(start=FIRST, end=FIRST)),
            today_is=TODAY,
        )
    assert (caught.value.code, caught.value.params["join"]) == (
        "join.unverified_scope",
        TO_MEMBER.id,
    )
