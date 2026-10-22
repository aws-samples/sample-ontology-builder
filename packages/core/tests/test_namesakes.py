"""One table's metrics under one name: alike ones made one, others told apart, and a ratio
counting one key over another found wrong (2026-10-22 N review, No 6). Synthetic."""

import sys
from pathlib import Path

import pytest

from core.analysis.interpret import (
    COUNTED_APART,
    Concept,
    Filter,
    Metric,
    TableInterpretation,
    check,
)
from core.analysis.profile import TableProfile
from core.knowledge.edit import EditError, check_denominator
from core.knowledge.model import MetricKnowledge
from core.knowledge.namesakes import one_per_definition
from core.sources.catalog import Column, Table

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, snapshot, table

DONE = Filter(column="state", op="=", value="OK")
FINISHED = Filter(column="state", op="in", value=["OK", "FAIL"])


def known(name, label, *filters, target="id", over=None, synonyms=(), status="valid"):
    return MetricKnowledge(
        id=f"d.devices.{name}",
        name=name,
        label=label,
        synonyms=list(synonyms),
        table="d.devices",
        aggregation="count_distinct",
        target_column=target,
        filters=list(filters),
        time_column=None,
        divide_by=f"d.devices.{over}" if over else None,
        status=status,
    )


def test_alike_metrics_of_one_table_are_one_and_namesakes_are_told_apart():
    metrics = [
        known("finished", "결과 확정 단말 수", FINISHED),
        # The same count, its condition spelled otherwise: one with the first.
        known("finished_2", "완료 단말 수", Filter(column="state", op="in", value=["FAIL", "OK"])),
        known("rate", "구성 성공률", DONE, over="finished"),
        known("rate_2", "구성 성공률", DONE, over="finished_2", synonyms=["성공률"]),
        # Another figure under the same label.
        known("rate_all", "구성 성공률", DONE, over="all"),
        known("all", "전체 단말 수"),
    ]
    out = {m.name: m for m in one_per_definition(metrics)}
    assert set(out) == {"finished", "rate", "rate_all", "all"}
    assert out["finished"].synonyms == ["완료 단말 수"]
    assert out["rate"].divide_by == "d.devices.finished"
    assert "성공률" in out["rate"].synonyms
    assert (out["rate"].label, out["rate_all"].label) == (
        "구성 성공률 (rate)",
        "구성 성공률 (rate_all)",
    )
    # One found wrong keeps its own words, whatever it computes.
    wrong = known("finished_3", "최신 단말 수", FINISHED, status="invalid")
    assert {m.name for m in one_per_definition([metrics[0], wrong])} == {"finished", "finished_3"}


def test_a_ratio_counting_one_key_over_another_is_invalid_unless_one_entity():
    source = Table(
        database="d",
        name="devices",
        columns=[
            Column(name="id", type="string"),
            Column(name="koid", type="string"),
            Column(name="state", type="string"),
        ],
    )

    def ratio(concepts=()):
        return TableInterpretation(
            description="",
            role="snapshot",
            grain="",
            grain_columns=["id"],
            concepts=list(concepts),
            columns=[],
            metrics=[
                Metric(
                    name="rate",
                    label="구성 성공률",
                    description="",
                    aggregation="count_distinct",
                    target_column="id",
                    filters=[DONE],
                    divide_by="finished",
                ),
                Metric(
                    name="finished",
                    label="결과 확정 단말 수",
                    description="",
                    aggregation="count_distinct",
                    target_column="koid",
                    filters=[FINISHED],
                ),
            ],
        )

    profile = TableProfile(database="d", table="devices", status="profiled", columns=[])
    [issue] = check(ratio(), source, profile)
    assert (issue.where, issue.problem) == ("metric rate", f"{COUNTED_APART}: id / koid")
    # Two identifiers of one device count it alike.
    same = Concept(name="device", label="단말", identifier_columns=["id", "koid"])
    assert check(ratio([same]), source, profile) == []

    # And on the knowledge, as an edit or a kept metric is checked.
    devices = table(
        "d.devices",
        [column("id", "string", "identifier"), column("koid", "string", "identifier")],
        grain_columns=["id"],
    )
    held = snapshot(
        [devices],
        metrics=[
            known("rate", "구성 성공률", DONE, over="finished"),
            known("finished", "x", target="koid"),
        ],
    )
    with pytest.raises(EditError, match="id / koid"):
        check_denominator(held, held.metrics[0])


def test_a_figure_per_entity_counts_two_things_by_design_and_is_no_mixed_share():
    """2026-10-22 v80: 151 of 153 ratios flagged as counting apart were figures per
    entity (rows per parent, users per customer). Only a share, its numerator the
    denominator's rows narrowed, is read for its keys."""
    from core.analysis.metric_validity import counted_apart

    def apart(n, d, nf=(), df=()):
        return counted_apart(n, d, ["_record_id"], lambda a, b: False, nf, df)

    # Roles per user, users per customer: no conditions narrowed, no share.
    assert apart(("count", None), ("count_distinct", "_parent_id")) is None
    assert apart(("count_distinct", "id"), ("count_distinct", "customerid")) is None
    # A share of one key over all of another: some of the ids over every koid.
    assert apart(("count_distinct", "id"), ("count_distinct", "koid"), [DONE], [FINISHED]) == (
        "id",
        "koid",
    )
    assert apart(("count_distinct", "id"), ("count_distinct", "koid"), [DONE]) == ("id", "koid")
    # The same conditions on both sides: a figure per entity, not a share.
    assert apart(("count_distinct", "id"), ("count_distinct", "koid"), [DONE], [DONE]) is None
    # The same condition spelled `=` on one side and `IN` of its one value on the other
    # is one population, no share (c550633f2 review).
    one = Filter(column="state", op="in", value=["OK"])
    assert apart(("count_distinct", "id"), ("count_distinct", "koid"), [DONE], [one]) is None
    assert apart(("count_distinct", "id"), ("count_distinct", "koid"), [one], [DONE]) is None
    both = Filter(column="state", op="in", value=["FAIL", "OK", "OK"])
    assert apart(("count_distinct", "id"), ("count_distinct", "koid"), [both], [FINISHED]) is None
    # Narrowed still is: `= 'OK'` within `IN ('OK','FAIL')`, and a further condition.
    assert apart(("count_distinct", "id"), ("count_distinct", "koid"), [DONE], [both]) == (
        "id",
        "koid",
    )
    other = Filter(column="kind", op="!=", value="test")
    other_in = Filter(column="kind", op="not in", value=["test"])
    assert (
        apart(("count_distinct", "id"), ("count_distinct", "koid"), [one, other], [DONE, other_in])
        is None
    )
    assert apart(("count_distinct", "id"), ("count_distinct", "koid"), [one, other], [DONE]) == (
        "id",
        "koid",
    )
