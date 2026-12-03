"""The "active in a period" count of an entity table keeping each entity's last activity
(analysis/period_active.py), and the reading of a period an event log does not reach back
to by it (query/settle.py _covering). Synthetic tables only."""

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, join, snapshot, table

from core.analysis.interpret import (
    ColumnMeaning,
    Concept,
    InterpretationResult,
    Metric,
    TableInterpretation,
)
from core.analysis.period_active import with_period_active
from core.analysis.profile import ColumnProfile, TableProfile, ValueCount
from core.knowledge.model import Concept as KnownConcept
from core.knowledge.model import MetricKnowledge
from core.query.settle import by_sense
from core.query.spec import Measure, Period, QuerySpec
from core.sources.catalog import Column, Table


def profiled(name, values):
    return ColumnProfile(
        name=name,
        type="string",
        non_null=len(values),
        distinct=len(set(values)),
        values_complete=True,
        values=[ValueCount(value=v, count=1) for v in values],
    )


GADGETS = Table(
    database="d",
    name="gadget",
    columns=[
        Column(name="gadget_id", type="string"),
        Column(name="created_at", type="timestamp"),
        Column(name="last_heartbeat_at", type="timestamp"),
        Column(name="color", type="string"),
    ],
)
PROFILE = TableProfile(
    database="d",
    table="gadget",
    status="profiled",
    columns=[
        profiled("gadget_id", [f"g{i}" for i in range(10)]),
        profiled("color", ["red", "blue"] * 5),
    ],
)


def interpreted(grain=("gadget_id",), role="dimension", metrics=(), last_sense="last_activity"):
    meaning = TableInterpretation(
        label="기기",
        description="기기마다 한 행",
        role=role,
        grain="기기 하나",
        grain_columns=list(grain),
        concepts=[Concept(name="gadget", label="기기", identifier_columns=["gadget_id"])],
        columns=[
            ColumnMeaning(column="gadget_id", label="기기 ID", description="", role="identifier"),
            ColumnMeaning(
                column="last_heartbeat_at",
                label="마지막 하트비트",
                description="",
                role="time",
                time_sense=last_sense,
            ),
        ],
        metrics=[
            Metric(
                name="gadget_count",
                label="기기 수",
                description="등록된 기기 수",
                aggregation="count_distinct",
                target_column="gadget_id",
                time_column="created_at",
            ),
            *metrics,
        ],
    )
    return InterpretationResult(
        database="d", table="gadget", status="interpreted", interpretation=meaning
    )


def added(result, table_=GADGETS, language="ko"):
    out = with_period_active(result, table_, PROFILE, language).interpretation
    assert out is not None
    return [m for m in out.metrics if m.name not in {"gadget_count", "seen"}]


def test_an_entity_tables_last_activity_column_gives_a_period_active_count():
    [metric] = added(interpreted())
    assert metric.name == "active_gadget_count"
    assert (metric.aggregation, metric.target_column, metric.time_column) == (
        "count_distinct",
        "gadget_id",
        "last_heartbeat_at",
    )
    assert metric.label == "활성 기기 수"
    assert "접속 기기 수" in metric.synonyms
    # What it cannot count is said: only the last activity is kept.
    assert metric.unknowns
    [english] = added(interpreted(), language="en")
    assert english.label == "active 기기 count" and "connected 기기s" in english.synonyms


def test_a_last_activity_column_is_the_one_the_model_said_is_one():
    # The model's reading of the column decides, never its name: a column it read as when
    # the row was written, or did not place, gives no period-active count.
    assert added(interpreted(last_sense="record_keeping")) == []
    assert added(interpreted(last_sense=None)) == []


def test_no_period_active_count_without_one_row_per_entity_or_when_given():
    # An event table, a grain of two columns, a grain column not unique: none.
    assert added(interpreted(role="event")) == []
    assert added(interpreted(grain=("gadget_id", "color"))) == []
    repeated = interpreted(grain=("color",))
    assert added(repeated) == []
    # The model gave it already.
    given = Metric(
        name="seen",
        label="본 기기",
        description="",
        aggregation="count_distinct",
        target_column="gadget_id",
        time_column="last_heartbeat_at",
    )
    assert added(interpreted(metrics=[given])) == []
    # No last-activity column, or one that holds no time.
    plain = GADGETS.model_copy(update={"columns": GADGETS.columns[:2]})
    assert added(interpreted(), plain) == []
    untimed = GADGETS.model_copy(
        update={
            "columns": [
                *GADGETS.columns[:2],
                Column(name="last_heartbeat_at", type="string"),
            ]
        }
    )
    assert added(interpreted(), untimed) == []


# The knowledge as published: an event log of connections kept from 2026-09-01, and
# the gadget table with its last heartbeat; both count gadgets, named alike.
LOG = table(
    "d.connection",
    [
        column("dt", "string", "time", partition_key=True),
        column("gadget_id", "string", "identifier"),
    ],
    temporal_partition_keys=["dt"],
    earliest_partition={"dt": "2026-09-01"},
    latest_partition={"dt": "2026-10-20"},
)
ENTITY = table(
    "d.gadget",
    [
        column("gadget_id", "string", "identifier"),
        column("last_heartbeat_at", "timestamp", "time", time_sense="last_activity"),
        column("created_at", "timestamp", "time", time_sense="occurred"),
    ],
    role="dimension",
    grain_columns=["gadget_id"],
)


def metric(table_id, name, time_column, label, **extra):
    return MetricKnowledge(
        id=f"{table_id}.{name}",
        name=name,
        label=label,
        table=table_id,
        aggregation="count_distinct",
        target_column="gadget_id",
        time_column=time_column,
        **extra,
    )


CONNECTED = metric("d.connection", "connected", "dt", "접속 기기 수", time_semantics="event")
ACTIVE = metric(
    "d.gadget",
    "active_gadget_count",
    "last_heartbeat_at",
    "활성 기기 수",
    synonyms=["접속 기기 수"],
)
REGISTERED = metric("d.gadget", "registered", "created_at", "접속 기기 수")


def known(*metrics, joined=True):
    return snapshot(
        [LOG, ENTITY],
        joins=[join("d.connection", "d.gadget", ("gadget_id", "gadget_id"))] if joined else [],
        metrics=list(metrics),
    )


def asked(period):
    return QuerySpec(
        answerable=True,
        measures=[Measure(metric=CONNECTED.id, label="접속 기기 수")],
        period=period,
    )


JULY = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
OCTOBER = Period(start=date(2026, 10, 1), end=date(2026, 10, 15))


def test_a_period_the_log_does_not_reach_is_read_from_the_entitys_last_activity():
    reading = by_sense(known(CONNECTED, ACTIVE), asked(JULY))
    assert reading.spec.measures[0].metric == ACTIVE.id
    assert "measure.covering_period" in [n.code for n in reading.notes]


def test_a_period_the_log_covers_keeps_the_logs_figure():
    reading = by_sense(known(CONNECTED, ACTIVE), asked(OCTOBER))
    assert reading.spec.measures[0].metric == CONNECTED.id
    assert reading.notes == ()


def test_only_a_last_activity_count_of_the_same_entities_replaces_it():
    # A namesake along the creation time is another figure (registered, not active).
    assert by_sense(known(CONNECTED, REGISTERED), asked(JULY)).spec.measures[0].metric == (
        CONNECTED.id
    )
    # Not named alike: not read for the same word.
    unnamed = ACTIVE.model_copy(update={"synonyms": []})
    assert by_sense(known(CONNECTED, unnamed), asked(JULY)).spec.measures[0].metric == (
        CONNECTED.id
    )
    # Neither joined nor of one concept: not the same entities.
    assert by_sense(known(CONNECTED, ACTIVE, joined=False), asked(JULY)).spec.measures[
        0
    ].metric == (CONNECTED.id)
    concept = KnownConcept(
        name="gadget",
        label="기기",
        identifiers=["d.connection.gadget_id", "d.gadget.gadget_id"],
    )
    one = known(CONNECTED, ACTIVE, joined=False).model_copy(update={"concepts": [concept]})
    assert by_sense(one, asked(JULY)).spec.measures[0].metric == ACTIVE.id
    # A count of some of them (a filter) is not the count of those active.
    from core.analysis.interpret import Filter

    some = CONNECTED.model_copy(update={"filters": [Filter(column="gadget_id", op="=", value="x")]})
    assert by_sense(known(some, ACTIVE), asked(JULY)).spec.measures[0].metric == CONNECTED.id


# What a table's rows are in time (analysis/time_character.py), and a past period read
# from a history rather than the current state (query/settle.py _history).
def test_a_tables_time_character_is_read_from_role_grain_partitions_and_uniqueness():
    from core.analysis.time_character import time_character

    def character(result, table_=GADGETS, keys=None):
        return time_character(result.interpretation, table_, PROFILE, keys)

    # One row per entity, unique in the profile, with its last activity: the current state.
    assert character(interpreted()) == "current_state"
    # An event table is one row per occurrence, partitioned or not.
    assert character(interpreted(role="event")) == "event"
    assert character(interpreted(role="event"), keys=["dt"]) == "event"
    # One row per entity within each dated partition, or a snapshot by the model: periodic.
    assert character(interpreted(), keys=["dt"]) == "periodic"
    assert character(interpreted(grain=("gadget_id", "dt"), role="snapshot"), keys=["dt"]) == (
        "periodic"
    )
    # A grain of an entity and a time: an occurrence then, a state when said to be one.
    assert character(interpreted(grain=("gadget_id", "created_at"))) == "event"
    assert character(interpreted(grain=("gadget_id", "created_at"), role="snapshot")) == (
        "periodic"
    )
    # A grain not unique, a dictionary, no interpretation: not decided.
    assert character(interpreted(grain=("color",))) is None
    assert character(interpreted(role="dictionary")) is None
    assert time_character(None, GADGETS, PROFILE) is None


def test_the_time_character_is_stored_only_when_decided():
    stored = ENTITY.model_copy(update={"time_character": "current_state"})
    assert stored.model_dump()["time_character"] == "current_state"
    assert "time_character" not in ENTITY.model_dump()


# The log kept from June: it covers July. The gadget table's state read on 2026-10-20.
HISTORY = LOG.model_copy(
    update={"earliest_partition": {"dt": "2026-06-01"}, "time_character": "event"}
)
CURRENT = ENTITY.model_copy(update={"time_character": "current_state", "newest_date": "2026-10-20"})


def asked_active(period):
    return QuerySpec(
        answerable=True,
        measures=[Measure(metric=ACTIVE.id, label="활성 기기 수")],
        period=period,
    )


def read(tables, period, *metrics):
    known = snapshot(
        tables,
        joins=[join("d.connection", "d.gadget", ("gadget_id", "gadget_id"))],
        metrics=list(metrics),
    )
    return by_sense(known, asked_active(period))


def test_a_past_period_of_the_last_activity_is_read_from_a_history_covering_it():
    reading = read([HISTORY, CURRENT], JULY, CONNECTED, ACTIVE)
    assert reading.spec.measures[0].metric == CONNECTED.id
    assert [n.code for n in reading.notes] == ["measure.history_period"]


def test_a_period_reaching_the_current_state_keeps_the_last_activity_silently():
    current = Period(start=date(2026, 10, 1), end=date(2026, 10, 31))
    reading = read([HISTORY, CURRENT], current, CONNECTED, ACTIVE)
    assert reading.spec.measures[0].metric == ACTIVE.id
    assert reading.notes == ()


def test_a_past_period_no_history_covers_says_the_last_activity_undercounts():
    # The log starts after July: nothing kept of July but the last activity.
    reading = read([LOG, CURRENT], JULY, CONNECTED, ACTIVE)
    assert reading.spec.measures[0].metric == ACTIVE.id
    [said] = reading.notes
    assert said.code == "measure.last_activity_past" and said.params["as_of"] == "2026-10-20"
    # No history at all: the same.
    alone = read([CURRENT], JULY, ACTIVE)
    assert [n.code for n in alone.notes] == ["measure.last_activity_past"]
    # A log's figure read for a period it does not reach, by the last activity: both said.
    known = snapshot(
        [LOG, CURRENT],
        joins=[join("d.connection", "d.gadget", ("gadget_id", "gadget_id"))],
        metrics=[CONNECTED, ACTIVE],
    )
    covering = by_sense(known, asked(JULY))
    assert covering.spec.measures[0].metric == ACTIVE.id
    assert [n.code for n in covering.notes] == [
        "measure.covering_period",
        "measure.last_activity_past",
    ]


def test_only_a_current_state_tables_last_activity_is_doubted():
    # A periodic observation keeps each day's rows: its last activity is that day's.
    periodic = CURRENT.model_copy(update={"time_character": "periodic"})
    reading = read([HISTORY, periodic], JULY, CONNECTED, ACTIVE)
    assert reading.spec.measures[0].metric == ACTIVE.id
    assert reading.notes == ()
    # A history that is not an event log is not read for it.
    unlogged = HISTORY.model_copy(update={"time_character": "periodic"})
    reading = read([unlogged, CURRENT], JULY, CONNECTED, ACTIVE)
    assert [n.code for n in reading.notes] == ["measure.last_activity_past"]
