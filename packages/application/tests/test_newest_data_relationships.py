"""The newest data laid over the knowledge as the runner reads it (newest_data._with_newest): a
table kept by the day has a partition the analysis did not see, and what was measured of a
relationship on the newest then is read on the newest now, as on the day of the analysis.
Synthetic: the visits of a clinic, its patients kept whole in a partition for each day, and the
state of each patient on it."""

from datetime import UTC, date, datetime

import pytest

from application.questions import newest_data
from application.questions.newest_data import _with_newest
from core.knowledge.model import (
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    PartitionLag,
    TableKnowledge,
)
from core.query.join_contract import JoinVerification, signature
from core.query.plan import PlanRefusal, compile_plan
from core.query.spec import Dimension, Measure, Period, QuerySpec

ANALYSED, NEXT = "2026-07-04", "2026-07-05"
DAY = ColumnKnowledge(name="dt", type="string", role="time", partition_key=True)


def _table(name: str, columns: list[ColumnKnowledge], role: str, **extra) -> TableKnowledge:
    return TableKnowledge(
        id=f"clinic.{name}",
        source_id="s",
        database="clinic",
        name=name,
        role=role,
        columns=[DAY, *columns],
        temporal_partition_keys=["dt"],
        latest_partition={"dt": ANALYSED},
        earliest_partition={"dt": "2026-06-01"},
        **extra,
    )


PATIENT = ColumnKnowledge(name="patient_id", type="string", role="identifier")
VISITS = _table(
    "visits",
    [PATIENT, ColumnKnowledge(name="visited_on", type="date", role="time")],
    "event",
    partition_lag={
        "visited_on": PartitionLag(
            min_days=0, max_days=0, first="2026-06-21", last=ANALYSED, rows=9
        )
    },
)
PATIENTS = _table(
    "patients",
    [PATIENT, ColumnKnowledge(name="city", type="string", role="code")],
    "dimension",
    key_columns=["dt", "patient_id"],
    key_verified=True,
)
STATES = _table(
    "patient_states",
    [PATIENT, ColumnKnowledge(name="plan", type="string", role="code")],
    "snapshot",
    key_columns=["dt", "patient_id"],
    key_verified=True,
)


def _measured(parent: TableKnowledge, by_day: bool) -> JoinKnowledge:
    """As the analysis writes it on its day (analysis/link.py, link_dates.py)."""
    pairs = [("patient_id", "patient_id")]
    return JoinKnowledge(
        id=f"visits->{parent.name}",
        child_table=VISITS.id,
        parent_table=parent.id,
        pairs=pairs,
        cardinality="N:1",
        inner_safe=True,
        parent_unique=True,
        coverage=1.0,
        aligned_on=("dt", "dt") if by_day else None,
        verification=JoinVerification(
            project_id="p",
            source_id="s",
            signature=signature(pairs, []),
            measured_at=datetime(2026, 7, 4, tzinfo=UTC),
            parent_partition={"dt": ANALYSED},
            aligned_days=[ANALYSED, "2026-07-03", "2026-07-02", "2026-06-01"] if by_day else [],
        ),
    )


STORED = KnowledgeSnapshot(
    project_id="p",
    version=1,
    created_at=datetime(2026, 7, 4, tzinfo=UTC),
    analysis_runs=[],
    tables=[VISITS, PATIENTS, STATES],
    joins=[_measured(PATIENTS, False), _measured(STATES, True)],
    code_domains=[],
    concepts=[],
    metrics=[],
)


def _asked(table: str, column: str, until: str) -> QuerySpec:
    return QuerySpec(
        answerable=True,
        measures=[Measure(table=VISITS.id, aggregation="count", label="visits")],
        dimensions=[Dimension(table=table, column=column, label="by")],
        period=Period(start="2026-07-01", end=until),
    )


@pytest.fixture(autouse=True)
def the_day_after_next(monkeypatch):
    now = datetime(2026, 7, 6, 3, tzinfo=UTC)
    monkeypatch.setattr(newest_data.local_time, "now", lambda: now)


def _seen(*tables: TableKnowledge) -> KnowledgeSnapshot:
    return _with_newest(STORED, {t.id: {"partition": {"dt": NEXT}} for t in tables})


@pytest.mark.parametrize("of", [(PATIENTS.id, "city"), (STATES.id, "plan")])
def test_a_question_over_a_relationship_is_answered_the_day_after_its_analysis(of):
    asked = _asked(*of, NEXT)
    seen = _seen(VISITS, PATIENTS, STATES)
    assert seen.table(of[0]).latest_partition == {"dt": NEXT}  # as the runner reads it
    assert seen.joins == STORED.joins  # what was measured stays what it was
    today = date(2026, 7, 6)
    then = compile_plan(STORED, _asked(*of, ANALYSED), today_is=today).sql
    assert compile_plan(seen, asked, today_is=today).sql == then.replace(ANALYSED, NEXT)


def test_a_day_the_state_s_table_does_not_hold_yet_is_not_read_by_it():
    seen = _seen(VISITS, PATIENTS)
    asked = _asked(STATES.id, "plan", NEXT)
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(seen, asked, today_is=date(2026, 7, 6))
    assert refused.value.code == "join.unverified_scope"
    compile_plan(seen, _asked(STATES.id, "plan", ANALYSED), today_is=date(2026, 7, 6))
