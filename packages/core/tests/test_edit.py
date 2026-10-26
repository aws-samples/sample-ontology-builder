import re
from datetime import UTC, datetime

import pytest

from core.analysis.interpret import Filter
from core.knowledge.edit import (
    ColumnUpdate,
    EditError,
    ExclusionReject,
    ExclusionSet,
    JoinRemove,
    MetricAdd,
    MetricDefinition,
    MetricRemove,
    MetricUpdate,
    ProposalAccept,
    ProposalReject,
    TableUpdate,
    TermAdd,
    TermRemove,
    TermUpdate,
    apply_changes,
    recorded,
    replay,
)
from core.knowledge.merge import replace_source
from core.knowledge.model import (
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    TermKnowledge,
)

SALES = TableKnowledge(
    id="dw.sales",
    source_id="s1",
    database="dw",
    name="sales",
    label="매출",
    columns=[
        ColumnKnowledge(name="amt", type="double"),
        ColumnKnowledge(name="yn", type="string"),
        ColumnKnowledge(name="flag", type="bigint"),
        ColumnKnowledge(name="dt", type="string"),
    ],
)
COUNTRY = TableKnowledge(
    id="dw.country",
    source_id="s1",
    database="dw",
    name="country",
    columns=[ColumnKnowledge(name="cd", type="string")],
)
REVENUE = MetricKnowledge(
    id="dw.sales.revenue",
    name="revenue",
    label="매출",
    table="dw.sales",
    aggregation="sum",
    target_column="amt",
    time_column="dt",
)
JOIN = JoinKnowledge(
    id="j1",
    child_table="dw.sales",
    parent_table="dw.country",
    pairs=[("yn", "cd")],
    cardinality="N:1",
    inner_safe=False,
)


def snapshot(**changes) -> KnowledgeSnapshot:
    base = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[SALES, COUNTRY],
        joins=[JOIN],
        code_domains=[],
        concepts=[],
        metrics=[REVENUE],
    )
    return base.model_copy(update=changes)


def test_labels_descriptions_and_synonyms_change_in_place():
    edited = apply_changes(
        snapshot(),
        [
            TableUpdate(table="dw.sales", label="공통 매출", description="결제 한 줄"),
            ColumnUpdate(table="dw.sales", column="amt", label="결제금액", synonyms=["매출액"]),
        ],
    )
    sales = edited.table("dw.sales")
    assert (sales.label, sales.description) == ("공통 매출", "결제 한 줄")
    amt = next(c for c in sales.columns if c.name == "amt")
    assert (amt.label, amt.synonyms) == ("결제금액", ["매출액"])


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (MetricUpdate(metric="dw.sales.revenue", target_column="yn"), "숫자 컬럼"),
        (MetricUpdate(metric="dw.sales.revenue", target_column="ghost"), "없는 컬럼 ghost"),
        (
            MetricUpdate(
                metric="dw.sales.revenue", filters=[Filter(column="flag", op="=", value="Y")]
            ),
            "조건 flag",
        ),
        (MetricUpdate(metric="dw.sales.nope"), "없는 지표"),
        (ColumnUpdate(table="dw.sales", column="ghost", label="x"), "없는 컬럼"),
        (ExclusionSet(table="dw.sales", column="flag", value="Y"), "제외 값"),
    ],
)
def test_an_edit_that_could_not_run_is_refused_with_its_reason(change, reason):
    with pytest.raises(EditError, match=reason):
        apply_changes(snapshot(), [change])


def test_metrics_are_added_edited_and_removed():
    added = apply_changes(
        snapshot(),
        [
            MetricAdd(
                table="dw.sales",
                name="paid_rows",
                definition=MetricDefinition(
                    label="결제 건수",
                    aggregation="count",
                    filters=[Filter(column="yn", op="=", value="N")],
                ),
            ),
            MetricUpdate(
                metric="dw.sales.revenue",
                filters=[Filter(column="yn", op="=", value="N")],
                clear_time=True,
            ),
        ],
    )
    revenue = next(m for m in added.metrics if m.id == "dw.sales.revenue")
    assert (revenue.filters[0].value, revenue.time_column) == ("N", None)
    assert [m.id for m in added.metrics] == ["dw.sales.revenue", "dw.sales.paid_rows"]
    removed = apply_changes(added, [MetricRemove(metric="dw.sales.paid_rows")])
    assert [m.id for m in removed.metrics] == ["dw.sales.revenue"]


def test_proposals_are_accepted_or_rejected():
    proposed = REVENUE.model_copy(update={"filters": [Filter(column="yn", op="=", value="N")]})
    waiting = snapshot(
        metrics=[REVENUE.model_copy(update={"proposed": proposed, "proposed_by": "run2"})]
    )
    accepted = apply_changes(waiting, [ProposalAccept(metric="dw.sales.revenue")])
    assert accepted.metrics[0].filters == proposed.filters
    assert (accepted.metrics[0].proposed, accepted.metrics[0].proposed_by) == (None, None)
    rejected = apply_changes(waiting, [ProposalReject(metric="dw.sales.revenue")])
    assert (rejected.metrics[0].filters, rejected.metrics[0].proposed) == ([], None)
    assert rejected.metrics[0].proposed_by is None

    columns = [
        c.model_copy(update={"proposed_exclusion": "Y", "proposed_exclusion_by": "run2"})
        if c.name == "yn"
        else c
        for c in SALES.columns
    ]
    flagged = snapshot(tables=[SALES.model_copy(update={"columns": columns}), COUNTRY])
    for change, rule in [
        (ExclusionSet(table="dw.sales", column="yn", value="Y"), "Y"),
        (ExclusionReject(table="dw.sales", column="yn"), None),
    ]:
        yn = next(
            c for c in apply_changes(flagged, [change]).table("dw.sales").columns if c.name == "yn"
        )
        assert (yn.excludes_rows_when, yn.proposed_exclusion) == (rule, None)
        assert yn.proposed_exclusion_by is None
    # Whom it is about, confirmed with it; unconfirmed, knowledge/sql.rule_scope proposes.
    for scope in ("entity", "row", None):
        change = ExclusionSet(table="dw.sales", column="yn", value="Y", scope=scope)
        yn = next(
            c for c in apply_changes(flagged, [change]).table("dw.sales").columns if c.name == "yn"
        )
        assert yn.exclusion_scope == scope


def test_terms_and_joins():
    term = TermKnowledge(
        term="하늘별",
        meaning="잘못된 이름",
        source="conversation:c1",
        added_by="alice",
        added_at=datetime.now(UTC),
    )
    edited = apply_changes(
        snapshot(terms=[term]),
        [TermUpdate(term="하늘별", meaning="카오스 제로 나이트메어"), JoinRemove(join="j1")],
    )
    assert edited.terms[0].meaning == "카오스 제로 나이트메어"
    assert edited.joins == []
    assert apply_changes(edited, [TermRemove(term="하늘별")]).terms == []


def test_the_whole_change_set_applies_or_none_of_it():
    with pytest.raises(EditError, match="변경 2"):
        apply_changes(
            snapshot(),
            [TableUpdate(table="dw.sales", label="x"), JoinRemove(join="missing")],
        )


def test_a_persons_corrections_outlive_a_reanalysis():
    edited = recorded(
        snapshot(),
        [
            TableUpdate(table="dw.sales", label="공통 매출"),
            JoinRemove(join="j1"),
            ExclusionSet(table="dw.sales", column="yn", value="Y"),
            MetricRemove(metric="dw.sales.revenue"),
        ],
    )
    # A re-analysis finds the original label, join and metric again.
    fresh = snapshot(version=2)
    merged, skipped = replay(replace_source(edited, fresh, "s1"))
    assert merged.table("dw.sales").label == "공통 매출"
    assert merged.joins == []
    assert (
        next(c for c in merged.table("dw.sales").columns if c.name == "yn").excludes_rows_when
        == "Y"
    )
    assert merged.metrics == []
    assert skipped == []
    # An edit whose table is gone is skipped and named, not fatal.
    gone, skipped = replay(merged.model_copy(update={"tables": [COUNTRY]}))
    assert gone.tables == [COUNTRY]
    assert skipped and "없는 테이블" in skipped[0]


def test_a_taught_word_is_added_or_replaces_the_same_word():
    word = TermKnowledge(
        term="하늘별",
        meaning="게임",
        refers=[],
        source="conversation:c1",
        added_by="alice",
        added_at=datetime.now(UTC),
    )
    added = apply_changes(snapshot(), [TermAdd(term=word)])
    again = apply_changes(added, [TermAdd(term=word.model_copy(update={"meaning": "게임 이름"}))])
    assert [(t.term, t.meaning) for t in added.terms] == [("하늘별", "게임")]
    assert [(t.term, t.meaning) for t in again.terms] == [("하늘별", "게임 이름")]


def test_a_label_edit_does_not_make_an_invalid_metric_valid():
    from datetime import UTC, datetime

    from core.knowledge.edit import MetricUpdate, apply_changes
    from core.knowledge.model import (
        ColumnKnowledge,
        KnowledgeSnapshot,
        MetricKnowledge,
        TableKnowledge,
    )

    table = TableKnowledge(
        id="dw.sales",
        source_id="s1",
        database="dw",
        name="sales",
        columns=[ColumnKnowledge(name="amt", type="double")],
    )
    broken = MetricKnowledge(
        id="dw.sales.revenue",
        name="revenue",
        label="매출",
        table="dw.sales",
        aggregation="sum",
        target_column="amt",
        time_column=None,
        status="invalid",
        problems=["SQL 계획 실패: COLUMN_NOT_FOUND"],
    )
    known = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[table],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[broken],
    )
    [relabelled] = apply_changes(known, [MetricUpdate(metric=broken.id, label="총매출")]).metrics
    assert (relabelled.label, relabelled.status, relabelled.problems) == (
        "총매출",
        "invalid",
        broken.problems,
    )


SENTENCE = "게임별 결제 거래를 한 건씩 담는 테이블입니다."


@pytest.mark.parametrize(
    "change, where",
    [
        (TableUpdate(table="dw.sales", label=SENTENCE), "table dw.sales"),
        (
            ColumnUpdate(table="dw.sales", column="amt", label="결제 금액 " * 13),  # 78 characters
            "column dw.sales.amt",
        ),
        (MetricUpdate(metric="dw.sales.revenue", label=SENTENCE), "metric dw.sales.revenue"),
        (
            MetricAdd(
                table="dw.sales",
                name="pay_count",
                definition=MetricDefinition(label=SENTENCE, aggregation="count"),
            ),
            "metric dw.sales.pay_count",
        ),
    ],
)
def test_an_edit_writes_no_label_that_names_nothing_by_the_rule_an_analysis_writes_by(
    change, where
):
    with pytest.raises(EditError, match=rf"\[label\.not_a_name\] {re.escape(where)}"):
        apply_changes(snapshot(), [change])


def test_a_label_already_naming_nothing_is_not_the_edits():
    # Knowledge an analysis wrote before the rule: an edit of something else applies.
    old = snapshot(tables=[SALES.model_copy(update={"label": SENTENCE}), COUNTRY])
    edited = apply_changes(old, [TableUpdate(table="dw.sales", description="결제 한 줄")])
    assert edited.table("dw.sales").label == SENTENCE


def _kept(*changes) -> KnowledgeSnapshot:
    """Knowledge holding edits a person made before labels were held to be names."""
    return snapshot(edits=[c.model_dump(mode="json") for c in changes])


def test_a_replayed_edit_from_before_the_rule_keeps_its_decisions_and_its_label_as_description():
    only_filter = Filter(column="yn", op="=", value="N")
    merged, said = replay(
        _kept(MetricUpdate(metric="dw.sales.revenue", label=SENTENCE, filters=[only_filter]))
    )
    [revenue] = merged.metrics
    # The person's filter stands; the sentence is the description it lacked, not its label.
    assert revenue.filters == [only_filter]
    assert (revenue.label, revenue.description) == ("매출", SENTENCE)
    assert said == [
        "metric.update: [label.not_a_name] replayed edit dw.sales.revenue: "
        "label kept as description"
    ]


def test_a_replayed_label_beside_a_description_is_dropped_and_one_alone_is_not_applied_said():
    merged, said = replay(
        _kept(
            TableUpdate(table="dw.sales", label=SENTENCE, description="결제 한 줄"),
            ColumnUpdate(table="dw.sales", column="amt", label=SENTENCE),
        )
    )
    sales = merged.table("dw.sales")
    assert (sales.label, sales.description) == ("매출", "결제 한 줄")
    amt = next(c for c in sales.columns if c.name == "amt")
    assert (amt.label, amt.description) == ("", "")
    assert said == [
        "table.update: [label.not_a_name] replayed edit dw.sales: label dropped",
        "column.update: [label.not_a_name] replayed edit dw.sales.amt: "
        "its label alone, which is no name: not applied",
    ]


def test_a_replayed_metric_added_before_the_rule_is_named_by_its_name():
    added = MetricAdd(
        table="dw.sales",
        name="pay_count",
        definition=MetricDefinition(label=SENTENCE, aggregation="count"),
    )
    merged, said = replay(_kept(added))
    pay = merged.metrics[-1]
    assert (pay.id, pay.label, pay.description) == ("dw.sales.pay_count", "pay_count", SENTENCE)
    assert said == [
        "metric.add: [label.not_a_name] replayed edit dw.sales.pay_count: label kept as description"
    ]


def test_a_condition_on_a_missing_value_types_no_value():
    """2026-10-26 flights: a count of the rows with no time ("x is null") on a number
    column was refused as the empty value not being a number."""
    added = apply_changes(
        snapshot(),
        [
            MetricAdd(
                table="dw.sales",
                name="unflagged",
                definition=MetricDefinition(
                    label="미표시 건수",
                    aggregation="count",
                    filters=[Filter(column="flag", op="is null", value="")],
                ),
            )
        ],
    )
    assert "dw.sales.unflagged" in [m.id for m in added.metrics]
