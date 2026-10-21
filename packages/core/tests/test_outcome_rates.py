"""An outcome rate: the successes over the finished ones, the rate over every row kept as
the other definition of it (analysis/outcomes, interpret, knowledge/definitions)."""

import sys
from datetime import date
from pathlib import Path

from core.analysis.athena import QueryResult
from core.analysis.interpret import Filter, Metric, TableInterpretation, check, evidence
from core.analysis.outcomes import outcome_of, outcome_values
from core.analysis.profile import ColumnProfile, TableProfile, ValueCount
from core.knowledge.definitions import measure_definition_pairs, outcome_rate_pairs
from core.knowledge.model import MetricKnowledge
from core.knowledge.model import ValueLabel as KnownLabel
from core.sources.catalog import Column, SourceValueLabel, Table

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _plain, _ran, column, loaded, snapshot, table


def test_values_and_labels_say_success_or_failure_in_each_language():
    assert outcome_of("SUCCESS") == "success"
    assert outcome_of("ok") == "success"
    assert outcome_of("처리 실패") == "failure"
    assert outcome_of("失敗") == "failure"
    assert outcome_of("token") is None  # "ok" only as a word
    assert outcome_of("부분 성공, 일부 실패") is None  # both: no outcome
    labels = {
        "S": KnownLabel(meaning="성공"),
        "F": KnownLabel(meaning="오류 발생"),
        "W": KnownLabel(meaning="대기"),
        # A label says what its code means, whatever the code spells.
        "SUCCESS_PENDING": KnownLabel(meaning="보류"),
    }
    assert outcome_values(["S", "W"], labels) == [
        {"operation": "", "success": ["S"], "failure": ["F"]}
    ]
    assert outcome_values(["DONE_OK", "WAIT"]) == []  # no failure: no outcome column
    assert outcome_values(["success", "failed", "pending"]) == [
        {"operation": "", "success": ["success"], "failure": ["failed"]}
    ]


TABLE = Table(
    database="db",
    name="jobs",
    columns=[
        Column(name="job_id", type="string"),
        Column(
            name="result",
            type="string",
            value_labels={
                "S": SourceValueLabel(meaning="성공"),
                "F": SourceValueLabel(meaning="실패", display="오류"),
                "W": SourceValueLabel(meaning="대기"),
            },
        ),
    ],
)
# The sample holds no failure: the code table says there is one.
PROFILE = TableProfile(
    database="db",
    table="jobs",
    status="profiled",
    columns=[
        ColumnProfile(
            name="result",
            type="string",
            non_null=10,
            distinct=2,
            values=[ValueCount(value="S", count=8), ValueCount(value="W", count=2)],
            values_complete=True,
        )
    ],
)


def test_the_interpretation_sees_the_outcome_values_and_may_filter_on_labelled_ones():
    found = evidence(TABLE, PROFILE, [], {})
    [result] = [c for c in found["columns"] if c["name"] == "result"]
    assert result["outcome_values"] == [{"operation": "", "success": ["S"], "failure": ["F"]}]

    def interpretation(*filters: Filter) -> TableInterpretation:
        return TableInterpretation(
            description="",
            role="event",
            grain="",
            grain_columns=["job_id"],
            concepts=[],
            columns=[],
            metrics=[
                Metric(
                    name="finished",
                    label="끝난 작업",
                    description="",
                    aggregation="count",
                    filters=list(filters),
                )
            ],
        )

    labelled = interpretation(Filter(column="result", op="in", value=["S", "F"]))
    assert check(labelled, TABLE, PROFILE) == []
    unknown = interpretation(Filter(column="result", op="=", value="X"))
    assert [i.problem for i in check(unknown, TABLE, PROFILE)] == ["result에 없는 값 'X'"]


JOBS = table(
    "g.jobs",
    [
        column("job_id", "string", "identifier"),
        column("result", "string", "code"),
        column("base_dt", "date", "time"),
    ],
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-07-03"},
    partition_bytes=1,
)


def metric(name: str, *filters: tuple[str, list[str]], over: str | None = None):
    return MetricKnowledge(
        id=f"g.jobs.{name}",
        name=name,
        label=name,
        table="g.jobs",
        aggregation="count",
        target_column=None,
        filters=[{"column": c, "op": "in", "value": v} for c, v in filters],
        time_column="base_dt",
        divide_by=f"g.jobs.{over}" if over else None,
    )


DONE = ("result", ["S"])
FINISHED = ("result", ["S", "F"])
METRICS = [
    metric("succeeded", DONE),
    metric("finished", FINISHED),
    metric("jobs"),
    metric("success_rate", DONE, over="finished"),
    metric("success_rate_all", DONE, over="jobs"),
]


def test_a_rate_over_the_finished_and_one_over_every_row_are_two_definitions_of_it():
    known = snapshot([JOBS], [], metrics=METRICS)
    assert [(a.id, b.id) for a, b in outcome_rate_pairs(known)] == [
        ("g.jobs.success_rate", "g.jobs.success_rate_all")
    ]
    # Another numerator, or a denominator narrowed on another column, is no pair.
    other = [
        *METRICS[:3],
        metric("success_rate", DONE, over="finished"),
        metric("failure_rate_all", ("result", ["F"]), over="jobs"),
    ]
    assert outcome_rate_pairs(snapshot([JOBS], [], metrics=other)) == []


def test_the_pair_is_measured_by_day_as_counts_on_two_tables_are():
    known = snapshot([JOBS], [], metrics=METRICS)
    rows = {
        "g.jobs": [
            ("a", "S", date(2026, 7, 3)),
            ("b", "F", date(2026, 7, 3)),
            ("c", "W", date(2026, 7, 3)),
            ("d", "W", date(2026, 7, 3)),
        ]
    }
    db = loaded(known, rows)

    def query_within(cap):
        def run(sql):
            return QueryResult([], [[_plain(v) for v in r] for r in _ran(db, sql)], 40)

        return run

    measured, reads = measure_definition_pairs(known, query_within, 100, source_id="s")
    [pair] = measured.definition_pairs
    assert pair.metrics == ("g.jobs.success_rate", "g.jobs.success_rate_all")
    assert [r.outcome for r in reads] == ["measured"]
    assert [d.values for d in pair.days if d.day == "2026-07-03"] == [(0.5, 0.25)]
    assert (pair.agree, pair.smaller) == (False, "g.jobs.success_rate_all")
