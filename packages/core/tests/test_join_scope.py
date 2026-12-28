"""What was measured of a relationship on one partition is read of a later one of the same keys
(knowledge/join_scope.py), wherever a relationship is followed: the plan's joins, the Ontop
mapping's, and a document's reference. A table kept by the day has a new partition the day after
its analysis; no question over the relationship was answered from then on until the next one. What
happened is no such table: the partition of a later day holds that day's alone.

Synthetic: the visits of a clinic, its patients kept whole in a partition for each day, and what was
done at each visit."""

from datetime import UTC, date, datetime

import pytest
from test_query_semantics import _plain, _ran, column, join, loaded, snapshot, table

from core.knowledge.join_scope import holds_on_newest
from core.knowledge.ontop_rows import mapped_joins, via_joins
from core.query.group_evidence import verified_reference
from core.query.join_contract import JoinVerification, signature
from core.query.plan import PlanRefusal, compile_plan
from core.query.spec import Condition, Dimension, Measure, QuerySpec

VISITS = table(
    "clinic.visits",
    [
        column("visit_id", "string", "identifier"),
        column("patient_id", "string", "identifier"),
        column("visited_on", "date", "time"),
    ],
    key_columns=["visit_id"],
    key_verified=True,
)
BY_CITY = QuerySpec(
    answerable=True,
    measures=[Measure(table=VISITS.id, aggregation="count", label="visits")],
    dimensions=[Dimension(table="clinic.patients", column="city", label="city")],
)


def measured(child, parent, column_, then: dict[str, str]):
    """The relationship from `child` to the key of `parent`, as measured on the partition `then`."""
    seen = join(child.id, parent.id, (column_, column_))
    return seen.model_copy(
        update={
            "parent_unique": True,
            "coverage": 1.0,
            "verification": JoinVerification(
                project_id="p",
                source_id="s",
                signature=signature(seen.pairs, []),
                measured_at=datetime(2026, 7, 4, tzinfo=UTC),
                child_sampled=False,
                all_child_rows_matched=True,
                parent_partition=then,
                child_types={column_: "string"},
                parent_types={column_: "string"},
            ),
        }
    )


def known(then: dict[str, str], now: dict[str, str], dated: list[str], **parent):
    """The clinic, its patients' register partitioned by the keys of `now`: the relationship
    measured on the partition `then`, the newest one `now`."""
    patients = table(
        "clinic.patients",
        [
            *(column(k, "string", "time", partition_key=True) for k in now),
            column("patient_id", "string", "identifier"),
            column("city", "string", "code"),
        ],
        **{
            "role": "dimension",
            "temporal_partition_keys": dated,
            "latest_partition": now,
            "key_columns": [*now, "patient_id"],
            "key_verified": True,
            **parent,
        },
    )
    return snapshot([VISITS, patients], [measured(VISITS, patients, "patient_id", then)])


DAY = ["dt"]
STANDS = {
    "the newest measured": ({"dt": "2026-07-04"}, {"dt": "2026-07-04"}, DAY),
    "a later day": ({"dt": "2026-07-04"}, {"dt": "2026-07-05"}, DAY),
    "a later year": ({"dt": "2026-12-31"}, {"dt": "2027-01-01"}, DAY),
    "a day written otherwise": ({"dt": "2026-07-04"}, {"dt": "20260705"}, DAY),
    "the same day written otherwise": ({"dt": "20260704"}, {"dt": "2026-07-04"}, DAY),
    "a later month": ({"dt": "2026-06"}, {"dt": "2026-07"}, DAY),
    "a later hour": ({"dt": "2026-07-04 23"}, {"dt": "2026-07-05 01"}, DAY),
    "a later load of an earlier day": (
        {"loaded": "2026-07-04", "of": "2026-07-04"},
        {"loaded": "2026-07-05", "of": "2026-07-03"},
        ["loaded", "of"],
    ),
    "the same site": ({"dt": "2026-07-04", "site": "n"}, {"dt": "2026-07-05", "site": "n"}, DAY),
}
STANDS_NOT = {
    "an earlier day": ({"dt": "2026-07-05"}, {"dt": "2026-07-04"}, DAY),
    "an earlier load of a later day": (
        {"loaded": "2026-07-05", "of": "2026-07-03"},
        {"loaded": "2026-07-04", "of": "2026-07-04"},
        ["loaded", "of"],
    ),
    "another key": ({"day": "2026-07-04"}, {"dt": "2026-07-05"}, DAY),
    "a key more": ({"dt": "2026-07-04"}, {"dt": "2026-07-05", "site": "n"}, DAY),
    "a key less": ({"dt": "2026-07-04", "site": "n"}, {"dt": "2026-07-05"}, DAY),
    "measured on none": ({}, {"dt": "2026-07-05"}, DAY),
    "none any more": ({"dt": "2026-07-04"}, {}, []),
    "another site": ({"dt": "2026-07-04", "site": "n"}, {"dt": "2026-07-05", "site": "s"}, DAY),
    "a key that names no time": ({"dt": "2026-07-04"}, {"dt": "2026-07-05"}, []),
    "a month before a day": ({"dt": "2026-06"}, {"dt": "2026-07-05"}, DAY),
    "a day before a month": ({"dt": "2026-06-30"}, {"dt": "2026-07"}, DAY),
    "no time": ({"dt": "first"}, {"dt": "2026-07-05"}, DAY),
    "of no time now": ({"dt": "2026-07-04"}, {"dt": "last"}, DAY),
}
CASES = [
    *(pytest.param(*c, True, id=name) for name, c in STANDS.items()),
    *(pytest.param(*c, False, id=name) for name, c in STANDS_NOT.items()),
]


def refused(held, asked) -> str:
    with pytest.raises(PlanRefusal) as found:
        compile_plan(held, asked, today_is=date(2026, 7, 6))
    return found.value.code


def followed_alike(then, now, dated, stands, **parent):
    """Whether the relationship stands, told by the rule and by each that asks it but the plan."""
    held = known(then, now, dated, **parent)
    [seen] = held.joins
    assert holds_on_newest(seen, held.table("clinic.patients")) is stands
    # The mapping: a relationship to a class, and to a table that is none (its key not counted).
    assert mapped_joins(held) == ([seen] if stands else [])
    apart = known(then, now, dated, **parent | {"key_verified": False})
    assert via_joins(apart) == (apart.joins if stands else [])
    # A document's reference, of a register whose key is one column.
    alone = known(then, now, dated, **parent | {"key_columns": ["patient_id"]})
    said = verified_reference(alone, alone.joins[0], alone.table("clinic.patients"), VISITS)
    assert said is stands


@pytest.mark.parametrize(("then", "now", "dated", "stands"), CASES)
def test_a_relationship_measured_on_one_partition_is_read_on_a_later_one_of_its_keys(
    then, now, dated, stands
):
    followed_alike(then, now, dated, stands)
    held = known(then, now, dated)
    patients = held.table("clinic.patients")
    if not stands:
        assert refused(held, BY_CITY) == "join.unverified_scope"
        return
    # The plan reads the newest one now: where each patient lives today.
    rows = {
        VISITS.id: [("v1", "ann", date(2026, 5, 2)), ("v2", "bo", date(2026, 6, 3))],
        patients.id: [
            (*now.values(), "ann", "north"),
            (*now.values(), "bo", "south"),
            *([(*then.values(), "ann", "south")] if list(then.values()) != [*now.values()] else []),
        ],
    }
    read = compile_plan(held, BY_CITY, today_is=date(2026, 7, 6))
    found = sorted(tuple(_plain(v) for v in r) for r in _ran(loaded(held, rows), read.sql))
    assert found == [("north", 1), ("south", 1)]


@pytest.mark.parametrize("changed", ["contract", "signature", "parent_complete", "types", "source"])
def test_a_later_partition_does_not_stand_for_what_else_was_measured(changed):
    held = known({"dt": "2026-07-04"}, {"dt": "2026-07-05"}, DAY)
    [seen] = held.joins
    other = {
        "contract": {"contract": "another"},
        "signature": {"signature": signature([("visit_id", "patient_id")], [])},
        "parent_complete": {"parent_complete": False},
        "types": {"parent_types": {"patient_id": "bigint"}},
        "source": {"source_id": "another"},
    }[changed]
    assert seen.verification is not None
    seen.verification = seen.verification.model_copy(update=other)
    assert mapped_joins(held) == []
    assert refused(held, BY_CITY) == "join.unverified_scope"


@pytest.mark.parametrize("role", ["dimension", "dictionary", "snapshot", "other", "event"])
def test_only_the_events_of_a_later_partition_are_others_than_those_measured(role):
    then, now = {"dt": "2026-07-04"}, {"dt": "2026-07-05"}
    followed_alike(then, now, DAY, role != "event", role=role)
    followed_alike(now, now, DAY, True, role=role)


THEN, NEXT = {"dt": "2026-07-04"}, {"dt": "2026-07-05"}


def of_visits(role: str, then: dict[str, str] = THEN):
    """What was done at each visit; the visits of each day in its partition, or, of another role,
    all of them in each; and the patients, of whom those who try the clinic out are left out."""
    done = table(
        "clinic.done",
        [column("done_id", "string", "identifier"), column("visit_id", "string", "identifier")],
        key_columns=["done_id"],
        key_verified=True,
    )
    visits = table(
        VISITS.id,
        [
            column("dt", "string", "time", partition_key=True),
            *VISITS.columns,
            column("ward", "string", "code"),
        ],
        role=role,
        temporal_partition_keys=DAY,
        latest_partition=NEXT,
        earliest_partition={"dt": "2026-07-03"},
        key_columns=["dt", "visit_id"],
        key_verified=True,
    )
    patients = table(
        "clinic.patients",
        [
            column("patient_id", "string", "identifier"),
            column("trial", "string", "code", excludes_rows_when="Y"),
        ],
        role="dimension",
        key_columns=["patient_id"],
        key_verified=True,
    )
    joins = [measured(done, visits, "visit_id", then), measured(visits, patients, "patient_id", {})]
    return snapshot([done, visits, patients], joins)


DONE = Measure(table="clinic.done", aggregation="count", label="done")
OF_A_WARD = Condition(table=VISITS.id, column="ward", op="=", value="east")
ASKED = {
    "a condition on it": QuerySpec(answerable=True, measures=[DONE], filters=[OF_A_WARD]),
    "by it": QuerySpec(
        answerable=True,
        measures=[DONE],
        dimensions=[Dimension(table=VISITS.id, column="ward", label="ward")],
    ),
    "whose the rule leaves out": QuerySpec(answerable=True, measures=[DONE]),
}
SEEN = [("v1", "ann", "2026-07-03", "east"), ("v2", "bo", "2026-07-04", "west")]
SEEN += [("v3", "ann", "2026-07-05", "west")]


@pytest.mark.parametrize("asked", ASKED.values(), ids=ASKED)
def test_what_was_done_is_not_asked_of_the_events_of_a_day_not_measured(asked):
    """A visit of any other day was no visit there: its ward unknown, and one of whom the rule
    leaves out counted, though said to be left out."""
    assert refused(of_visits("event"), asked) == "join.unverified_scope"


@pytest.mark.parametrize("role", ["dimension", "snapshot"])
@pytest.mark.parametrize(
    ("asked", "found"),
    [*zip(ASKED.values(), [[(1,)], [("east", 1), ("west", 1)], [(2,)]], strict=True)],
    ids=ASKED,
)
def test_what_is_kept_whole_in_each_partition_is_read_on_the_newest_since(asked, found, role):
    held = of_visits(role)
    rows = {
        "clinic.done": [("d1", "v1"), ("d2", "v2"), ("d3", "v3")],
        VISITS.id: [
            (day, visit, whose, date.fromisoformat(on), ward)
            for day in ("2026-07-03", "2026-07-04", "2026-07-05")
            for visit, whose, on, ward in SEEN
            if on <= day
        ],
        "clinic.patients": [("ann", "N"), ("bo", "Y")],
    }
    read = compile_plan(held, asked, today_is=date(2026, 7, 6))
    ran = [tuple(_plain(v) for v in r) for r in _ran(loaded(held, rows), read.sql)]
    assert sorted(ran) == found
