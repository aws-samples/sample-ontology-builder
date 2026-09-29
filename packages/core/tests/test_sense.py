"""A metric the question names is read among its namesakes by the question's own sense
of time and each one's measured semantics; a question that says none reads events, then
a day's state, then a total to date; a sense no namesake has is refused, not substituted."""

import pytest
from test_query_semantics import snapshot

from knoria_core.knowledge.model import MetricKnowledge
from knoria_core.query.settle import by_sense
from knoria_core.query.spec import Measure, QuerySpec


def metric(id_, table, semantics, label="활성 유저 수"):
    return MetricKnowledge(
        id=id_,
        name=id_.rsplit(".", 1)[1],
        label=label,
        table=table,
        aggregation="count_distinct",
        target_column="uid",
        time_column="base_dt",
        time_semantics=semantics,
    )


EVENT = metric("dw.pays.payers", "dw.pays", "event")
STATE = metric("dw.users.paid_that_day", "dw.users", "state")
TOTAL = metric("dw.users.paid_to_date", "dw.users", "cumulative")
KNOWN = snapshot([], [], [EVENT, STATE, TOTAL])


def asked(metric_id, sense="unstated"):
    return QuerySpec(
        answerable=True, time_sense=sense, measures=[Measure(metric=metric_id, label="m")]
    )


@pytest.mark.parametrize(
    ("chosen", "sense", "read"),
    [
        (TOTAL.id, "unstated", EVENT.id),  # none said: events first
        (STATE.id, "period", EVENT.id),
        (EVENT.id, "day_state", STATE.id),
        (EVENT.id, "to_date", TOTAL.id),
        (TOTAL.id, "to_date", TOTAL.id),
    ],
)
def test_a_namesake_is_read_by_the_questions_sense_of_time(chosen, sense, read):
    reading = by_sense(KNOWN, asked(chosen, sense))
    assert not reading.refused
    assert reading.spec.measures[0].metric == read
    # The answer says which reading it took and that others exist.
    [said] = [n.text for n in reading.notes]
    assert "활성 유저 수" in said and "기준 지표도 있습니다" in said


def test_a_sense_no_namesake_has_is_refused_not_substituted():
    two = snapshot([], [], [EVENT, STATE])
    reading = by_sense(two, asked(EVENT.id, "to_date"))
    assert "그날까지 누적" in reading.refused
    assert reading.spec.measures[0].metric == EVENT.id


def test_a_metric_without_namesakes_of_another_semantics_is_as_it_was():
    alone = snapshot([], [], [EVENT, metric("dw.users.other", "dw.users", "unknown")])
    reading = by_sense(alone, asked(EVENT.id, "day_state"))
    assert (reading.spec.measures[0].metric, reading.notes, reading.refused) == (EVENT.id, (), "")
