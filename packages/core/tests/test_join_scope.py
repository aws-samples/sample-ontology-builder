"""What was measured of a relationship on one partition is read of a later one of the same keys
(knowledge/join_scope.py), wherever a relationship is followed: the plan's joins, the Ontop
mapping's, and a document's reference. A table kept by the day has a new partition the day after
its analysis; no question over the relationship was answered from then on until the next one.

Synthetic: the visits of a clinic, and its patients kept whole in a partition for each day."""

from datetime import UTC, date, datetime

import pytest
from test_query_semantics import _plain, _ran, column, join, loaded, snapshot, table

from core.knowledge.join_scope import holds_on_newest
from core.knowledge.ontop_rows import mapped_joins, via_joins
from core.query.group_evidence import verified_reference
from core.query.join_contract import JoinVerification, signature
from core.query.plan import PlanRefusal, compile_plan
from core.query.spec import Dimension, Measure, QuerySpec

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
    seen = join(VISITS.id, patients.id, ("patient_id", "patient_id"))
    seen = seen.model_copy(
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
                child_types={"patient_id": "string"},
                parent_types={"patient_id": "string"},
            ),
        }
    )
    return snapshot([VISITS, patients], [seen])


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


@pytest.mark.parametrize(("then", "now", "dated", "stands"), CASES)
def test_a_relationship_measured_on_one_partition_is_read_on_a_later_one_of_its_keys(
    then, now, dated, stands
):
    held = known(then, now, dated)
    [seen], patients = held.joins, held.table("clinic.patients")
    assert holds_on_newest(seen, patients) is stands
    # The mapping: a relationship to a class, and to a table that is none (its key not counted).
    assert mapped_joins(held) == ([seen] if stands else [])
    apart = known(then, now, dated, key_verified=False)
    assert via_joins(apart) == (apart.joins if stands else [])
    # A document's reference, of a register whose key is one column.
    alone = known(then, now, dated, key_columns=["patient_id"])
    said = verified_reference(alone, alone.joins[0], alone.table("clinic.patients"), VISITS)
    assert said is stands
    if not stands:
        with pytest.raises(PlanRefusal) as refused:
            compile_plan(held, BY_CITY, today_is=date(2026, 7, 6))
        assert refused.value.code == "join.unverified_scope"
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
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(held, BY_CITY, today_is=date(2026, 7, 6))
    assert refused.value.code == "join.unverified_scope"
