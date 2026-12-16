from datetime import UTC, datetime

from core.knowledge.edit import ColumnUpdate, apply_changes
from core.knowledge.impact import Asked, effects, reached, reread
from core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    TextForm,
)
from core.query.spec import Measure, QuerySpec

SNAPSHOT = KnowledgeSnapshot(
    project_id="p",
    version=3,
    created_at=datetime.now(UTC),
    analysis_runs=[],
    tables=[
        TableKnowledge(
            id="dw.sales",
            source_id="s",
            database="dw",
            name="sales",
            role="event",
            columns=[
                ColumnKnowledge(name="amt", type="bigint", role="measure"),
                ColumnKnowledge(name="guid", type="string", role="identifier"),
            ],
        )
    ],
    joins=[],
    code_domains=[],
    concepts=[],
    metrics=[
        MetricKnowledge(
            id="dw.sales.revenue",
            name="revenue",
            label="매출",
            table="dw.sales",
            aggregation="sum",
            target_column="amt",
            time_column=None,
        )
    ],
)


def test_changed_and_removed_metric_carry_their_stored_display_names():
    metric = SNAPSHOT.metrics[0].model_copy(
        update={"i18n": {"en": TextForm(label="Revenue", origin="edited", basis="saved")}}
    )
    translated = SNAPSHOT.model_copy(update={"metrics": [metric]})
    removed = SNAPSHOT.model_copy(update={"metrics": []})
    for before, after in [(SNAPSHOT, translated), (translated, removed)]:
        [change] = reached(before, after)
        assert change.label == "매출"
        assert change.labels == {"en": "Revenue"}


def test_a_column_s_new_label_changes_words_and_reaches_nothing_resting_on_it():
    after = apply_changes(
        SNAPSHOT, [ColumnUpdate(table="dw.sales", column="amt", label="결제금액")]
    )
    found = reached(SNAPSHOT, after)
    assert [(r.kind, r.id, r.how, r.effect) for r in found] == [
        ("column", "dw.sales.amt", "changed", "words"),
    ]


def test_a_changed_column_reaches_the_metric_that_sums_it_and_nothing_else():
    [table] = SNAPSHOT.tables
    amt = table.columns[0].model_copy(update={"type": "double"})
    after = SNAPSHOT.model_copy(
        update={"tables": [table.model_copy(update={"columns": [amt, table.columns[1]]})]}
    )
    found = reached(SNAPSHOT, after)
    assert [(r.kind, r.id, r.how, r.through, r.effect) for r in found] == [
        ("column", "dw.sales.amt", "changed", "", "answers"),
        ("metric", "dw.sales.revenue", "depends", "amt", "answers"),
    ]


# As the answer path keeps it: its metric already read by the question's sense of time.
SAID_PERIOD = QuerySpec(
    answerable=True,
    measures=[Measure(metric="dw.sales.revenue", label="매출")],
    time_sense="period",
)


def test_a_saved_question_is_read_again_as_the_answer_path_compiles_it():
    """Its sense of time read as the answer path reads it (settle.by_sense) before the plan,
    which refuses a spec field no one consumed."""
    after = apply_changes(
        SNAPSHOT, [ColumnUpdate(table="dw.sales", column="amt", label="결제금액")]
    )
    [read] = reread(SNAPSHOT, after, [Asked("q1", "매출", SAID_PERIOD)])
    assert (read.how, read.error) == ("same", "")
    assert read.after_sql and read.table == "dw.sales"


def test_a_question_the_plan_refuses_after_the_change_breaks_with_its_code():
    after = SNAPSHOT.model_copy(update={"metrics": []})
    plain = SAID_PERIOD.model_copy(update={"time_sense": "unstated"})
    [read] = reread(SNAPSHOT, after, [Asked("q1", "매출", plain, confirmed=True)])
    assert (read.how, read.after_sql) == ("breaks", "")
    assert read.error.startswith("[metric.unknown] ")
    # A sense of time stated of a metric the change removed: the metric is unknown, not a
    # figure of no time (a sense refusal would hide an unknown id from its repair).
    [read] = reread(SNAPSHOT, after, [Asked("q1", "매출", SAID_PERIOD, confirmed=True)])
    assert (read.how, read.error[: read.error.index("]") + 1]) == ("breaks", "[metric.unknown]")


# A ratio over revenue, and a share over that ratio: what rests on revenue, followed on.
RATIO = MetricKnowledge(
    id="dw.sales.ratio", name="ratio", label="매출 비율", table="dw.sales",
    aggregation="sum", target_column="amt", time_column=None, divide_by="dw.sales.revenue",
)  # fmt: skip
SHARE = MetricKnowledge(
    id="dw.sales.share", name="share", label="비율의 비율", table="dw.sales",
    aggregation="sum", target_column="amt", time_column=None, divide_by="dw.sales.ratio",
)  # fmt: skip
WITH_RATIOS = SNAPSHOT.model_copy(update={"metrics": [*SNAPSHOT.metrics, RATIO, SHARE]})


def test_a_metric_s_column_changed_reaches_every_ratio_resting_on_it_through_the_first_cause():
    revenue = WITH_RATIOS.metrics[0].model_copy(update={"target_column": "guid"})
    after = WITH_RATIOS.model_copy(update={"metrics": [revenue, RATIO, SHARE]})
    found = reached(WITH_RATIOS, after)
    assert [(r.id, r.how, r.through, r.effect) for r in found] == [
        ("dw.sales.revenue", "changed", "", "answers"),
        ("dw.sales.ratio", "depends", "매출", "answers"),
        ("dw.sales.share", "depends", "매출", "answers"),
    ]
    assert effects(found) == {"breaks": 0, "answers": 3, "words": 0}


def test_a_metric_s_label_alone_changes_words_and_reaches_no_ratio():
    revenue = WITH_RATIOS.metrics[0].model_copy(update={"label": "총매출", "synonyms": ["매상"]})
    after = WITH_RATIOS.model_copy(update={"metrics": [revenue, RATIO, SHARE]})
    found = reached(WITH_RATIOS, after)
    assert [(r.id, r.how, r.effect) for r in found] == [("dw.sales.revenue", "changed", "words")]


def test_a_removed_metric_breaks_what_rests_on_it():
    after = WITH_RATIOS.model_copy(update={"metrics": [RATIO, SHARE]})
    found = reached(WITH_RATIOS, after)
    assert [(r.id, r.how, r.effect) for r in found] == [
        ("dw.sales.revenue", "removed", "breaks"),
        ("dw.sales.ratio", "depends", "breaks"),
        ("dw.sales.share", "depends", "breaks"),
    ]
    assert effects(found)["breaks"] == 3


def test_records_resting_on_each_other_in_a_cycle_are_each_reached_once():
    a = RATIO.model_copy(update={"divide_by": "dw.sales.share"})
    b = SHARE.model_copy(update={"divide_by": "dw.sales.ratio"})
    cyclic = SNAPSHOT.model_copy(update={"metrics": [*SNAPSHOT.metrics, a, b]})
    changed = a.model_copy(update={"target_column": "guid"})
    after = cyclic.model_copy(update={"metrics": [SNAPSHOT.metrics[0], changed, b]})
    found = reached(cyclic, after)
    assert [(r.id, r.how) for r in found] == [
        ("dw.sales.ratio", "changed"),
        ("dw.sales.share", "depends"),
    ]
