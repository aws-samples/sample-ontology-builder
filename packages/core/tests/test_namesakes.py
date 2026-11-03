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


def _gadgets(**extra):
    return table(
        "d.devices",
        [
            column("id", "string", "identifier"),
            column("ref", "string", "identifier"),
            column("owner", "string", "identifier"),
            column("state", "string", "code"),
        ],
        grain_columns=["id"],
        key_columns=["id"],
        key_verified=True,
        **extra,
    )


def test_a_count_of_the_rows_is_one_figure_whichever_key_it_counts():
    """2026-10-23 review O, No 3: the distinct values of the verified key, of another
    column counted one a row, and the rows themselves are one count under one condition
    and time column: one metric, its other labels synonyms, never two namesakes told
    apart by their names."""
    metrics = [
        known("ready", "준비 완료 단말 수", DONE),
        known("ready_by_ref", "준비 시작 단말 수", DONE, target="ref", synonyms=["준비 단말"]),
        MetricKnowledge(
            id="d.devices.ready_rows",
            name="ready_rows",
            label="준비 완료 단말 수",
            table="d.devices",
            aggregation="count",
            target_column=None,
            filters=[DONE],
            time_column=None,
        ),
        known("all", "전체 단말 수"),
        known("all_by_ref", "전체 단말 수", target="ref"),
        known("rate", "준비율", DONE, over="all_by_ref"),
    ]
    counted = _gadgets(unique_sets=[["ref"]])
    out = {m.name: m for m in one_per_definition(metrics, [counted])}
    assert set(out) == {"ready", "all", "rate"}
    assert out["ready"].label == "준비 완료 단말 수"
    assert out["ready"].synonyms == ["준비 시작 단말 수", "준비 단말"]
    assert out["all"].label == "전체 단말 수"
    assert out["rate"].divide_by == "d.devices.all"
    # Another column, not counted one a row (an owner has many devices), is another count.
    owners = known("owners", "준비 완료 단말 수", DONE, target="owner")
    assert {m.name for m in one_per_definition([metrics[0], owners], [counted])} == {
        "ready",
        "owners",
    }
    # Not counted unique, or the rows of a dated table (a device's day each): apart.
    assert len(one_per_definition(metrics[:2], [_gadgets()])) == 2
    dated = _gadgets(unique_sets=[["ref"]], temporal_partition_keys=["day"])
    assert len(one_per_definition(metrics[:3], [dated])) == 3
    # Without what was counted, as before: by the key each names.
    assert len(one_per_definition(metrics[:2])) == 2


def test_name_collisions_and_namesake_asks_see_one_count_of_the_rows():
    """The same counts published apart (an older analysis's by one key, a newer's by
    another): no word of theirs collides, and a question saying one is not asked which."""
    from core.knowledge.name_collisions import name_collisions
    from core.query.metric_choice import namesake_choice
    from core.query.spec import Measure, QuerySpec

    by_id = known("ready", "준비 단말 수", DONE)
    by_ref = known("ready_by_ref", "준비 단말 수", DONE, target="ref")
    other = known("ready_owners", "준비 단말 수", DONE, target="owner")
    counted = snapshot([_gadgets(unique_sets=[["ref"]])], metrics=[by_id, by_ref])
    assert name_collisions(counted) == []
    apart = snapshot([_gadgets()], metrics=[by_id, by_ref])
    assert [c.metrics for c in name_collisions(apart)] == [[by_id.id, by_ref.id]]
    held = snapshot([_gadgets(unique_sets=[["ref"]])], metrics=[by_id, by_ref, other])
    held = held.model_copy(update={"name_collisions": name_collisions(held)})
    spec = QuerySpec(answerable=True, measures=[Measure(metric=by_id.id, label=by_id.label)])
    _, asked, _ = namesake_choice(held, spec, "준비 단말 수 알려줘")
    # Asked between the spec's count and the owners' only, not its own figure by `ref`.
    assert asked is not None and len(asked.options) == 2
    lone = held.model_copy(update={"metrics": [by_id, by_ref]})
    lone = lone.model_copy(update={"name_collisions": name_collisions(apart)})
    assert namesake_choice(lone, spec, "준비 단말 수 알려줘")[1] is None


def _published(*metrics, **extra):
    columns = [column("id", "string", "identifier"), column("state", "string", "code")]
    tables = [table("d.devices", columns), table("d.other", columns)]
    return snapshot(tables, metrics=list(metrics), **extra)


def test_published_metrics_computing_alike_are_made_one_unless_a_person_named_them():
    from core.knowledge.model import DefinitionPair, MetricComputation
    from core.knowledge.namesakes import fold_published

    metrics = [
        known("all", "전체 단말 수"),
        known("finished", "결과 확정 단말 수", FINISHED),
        known("finished_2", "완료 단말 수", Filter(column="state", op="in", value=["FAIL", "OK"])),
        known("rate", "완료율", DONE, over="finished", synonyms=["완료 비율"]),
        known("share", "완료 단말 비율", DONE, over="finished_2"),
        # Waiting on its denominator: its proposal and a declined definition divide by it.
        known("waits", "대기율", DONE, over="all").model_copy(
            update={
                "proposed": known("waits", "대기율", DONE, over="finished_2"),
                "declined": [
                    MetricComputation(
                        aggregation="count_distinct",
                        target_column="id",
                        time_column=None,
                        divide_by="d.devices.finished_2",
                    )
                ],
            }
        ),
    ]
    pair = DefinitionPair(metrics=("d.devices.share", "d.devices.all"))
    out = fold_published(_published(*metrics, definition_pairs=[pair]), ["d.devices"])
    by = {m.name: m for m in out.metrics}
    assert set(by) == {"all", "finished", "rate", "waits"}
    assert by["finished"].synonyms == ["완료 단말 수"]
    assert by["rate"].synonyms == ["완료 비율", "완료 단말 비율"]
    assert by["waits"].proposed.divide_by == "d.devices.finished"
    assert by["waits"].declined[0].divide_by == "d.devices.finished"
    # A pair holding one folded away is measured again, not kept naming nothing.
    assert out.definition_pairs == []

    # A person's edit names the second: it is the one kept, the first folds into it.
    edits = [{"kind": "metric.update", "metric": "d.devices.share", "label": "완료 단말 비율"}]
    named = fold_published(_published(*metrics, edits=edits), ["d.devices"])
    assert {m.name for m in named.metrics} == {"all", "finished", "share", "waits"}
    assert "완료율" in next(m for m in named.metrics if m.name == "share").synonyms
    # Both named: both stay.
    both = [*edits, {"kind": "metric.update", "metric": "d.devices.rate", "label": "완료율"}]
    kept = fold_published(_published(*metrics, edits=both), ["d.devices"])
    assert {"rate", "share"} <= {m.name for m in kept.metrics}
    # Not this analysis's tables, or a proposal waiting on it: not folded away.
    assert fold_published(_published(*metrics), ["d.other"]).metrics == metrics
    proposing = metrics[4].model_copy(update={"proposed": known("share", "x", DONE, over="all")})
    waiting = fold_published(_published(*metrics[:4], proposing), ["d.devices"])
    assert "share" in {m.name for m in waiting.metrics}


def test_a_metric_folded_away_by_another_named_later_folds_into_that_one():
    from core.knowledge.namesakes import fold_alike

    metrics = [
        known("a", "확정 수", FINISHED),
        known("b", "완료 수", FINISHED),
        known("c", "끝난 수", FINISHED),
        known("rate", "완료율", DONE, over="a"),
    ]
    out = {m.name: m for m in fold_alike(metrics, keep=frozenset({"d.devices.c"}))}
    assert set(out) == {"c", "rate"}
    assert out["c"].synonyms == ["확정 수", "완료 수"]
    assert out["rate"].divide_by == "d.devices.c"


def test_an_unconfirmed_analysis_definition_keeps_its_published_target():
    from core.knowledge.model import MetricAnalysisObservation
    from core.knowledge.namesakes import fold_published

    first = known("first", "확정 수", FINISHED)
    waiting = known("waiting", "완료 수", FINISHED).model_copy(
        update={
            "analysis_observation": MetricAnalysisObservation(
                run_id="r1",
                basis_key="current",
                proposal_key="different",
                confirmations=["r1"],
            )
        }
    )
    done = fold_published(_published(first, waiting), ["d.devices"])
    assert waiting.id in {m.id for m in done.metrics}
    kept = next(m for m in done.metrics if m.id == waiting.id)
    assert kept.analysis_observation == waiting.analysis_observation
