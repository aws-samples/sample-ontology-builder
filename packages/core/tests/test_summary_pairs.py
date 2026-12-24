"""A table of counts per group and the rows it counts: their rates sharing a name are two
definitions of one figure, once one is measured to count the other's rows by group (a
campaign table's success rate and the devices' completion rate, one figure or another as
the model picked); a spec's label naming the other picks it.
Synthetic tables only."""

import sys
from pathlib import Path

from core.analysis.athena import QueryResult
from core.analysis.interpret import Filter
from core.knowledge.definitions import measure_definition_pairs, summary_pairs
from core.knowledge.model import DefinitionPair, MetricKnowledge
from core.query.metric_choice import namesake_choice
from core.query.spec import Condition, ConditionTree, Dimension, Measure, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _plain, _ran, column, join, loaded, snapshot, table

BATCHES = table(
    "d.batches",
    [
        column("id", "string", "identifier"),
        column("total", "bigint", "measure"),
        column("done", "bigint", "measure"),
    ],
    role="dimension",
    key_columns=["id"],
    key_verified=True,
)
GADGETS = table(
    "d.gadgets",
    [
        column("id", "string", "identifier"),
        column("batch_id", "string", "code"),
        column("state", "string", "dimension"),
    ],
    role="dimension",
    key_columns=["id"],
    key_verified=True,
)
FINISHED = Filter(column="state", op="=", value="finished")


def known(name, label, table_, aggregation, target, *filters, over=None, synonyms=()):
    return MetricKnowledge(
        id=f"{table_}.{name}",
        name=name,
        label=label,
        synonyms=list(synonyms),
        table=table_,
        aggregation=aggregation,
        target_column=target,
        filters=list(filters),
        time_column=None,
        divide_by=f"{table_}.{over}" if over else None,
    )


TOTAL = known("assigned", "배정 기기 수", "d.batches", "sum", "total")
BATCH_RATE = known(
    "batch_rate", "기기 처리 성공률", "d.batches", "sum", "done", over="assigned",
    synonyms=["처리 성공률"],
)  # fmt: skip
ALL = known("gadgets", "기기 수", "d.gadgets", "count_distinct", "id")
GADGET_RATE = known(
    "finish_rate", "처리 완료율", "d.gadgets", "count_distinct", "id", FINISHED,
    over="gadgets", synonyms=["처리 완료 비율", "처리 성공률"],
)  # fmt: skip
METRICS = [TOTAL, BATCH_RATE, ALL, GADGET_RATE]


def data(**extra):
    return snapshot(
        [BATCHES, GADGETS],
        [join("d.gadgets", "d.batches", ("batch_id", "id"))],
        metrics=METRICS,
        **extra,
    )


def measured(totals):
    known_ = data()
    rows = {
        "d.batches": [("b1", totals[0], 1), ("b2", totals[1], 1)],
        "d.gadgets": [
            ("g1", "b1", "finished"),
            ("g2", "b1", "waiting"),
            ("g3", "b2", "finished"),
            ("g4", None, "finished"),
        ],
    }
    db = loaded(known_, rows)

    def query_within(cap):
        def run(sql):
            return QueryResult([], [[_plain(v) for v in r] for r in _ran(db, sql)], 10)

        return run

    return measure_definition_pairs(known_, query_within, 10_000, source_id="s")


def test_a_summary_s_rate_and_the_rows_rate_sharing_a_name_are_a_measured_pair():
    [found] = summary_pairs(data())
    assert (found.a.id, found.b.id, found.counted) == (BATCH_RATE.id, GADGET_RATE.id, "total")
    # The batches count their gadgets: a pair, for a person to rule on.
    after, _ = measured((2, 1))
    [pair] = after.definition_pairs
    assert pair.metrics == (BATCH_RATE.id, GADGET_RATE.id)
    assert pair.summary is not None
    assert (pair.summary.groups, pair.summary.matched) == (2, 2)
    # Counts per group that are not the rows': no pair, said.
    after, reads = measured((5, 1))
    assert after.definition_pairs == []
    assert [r.outcome for r in reads] == ["pair.not_summary"]
    # No name in common, or no join to the summary's key: no candidate.
    apart = GADGET_RATE.model_copy(update={"synonyms": []})
    assert summary_pairs(data().model_copy(update={"metrics": [*METRICS[:3], apart]})) == []
    assert summary_pairs(snapshot([BATCHES, GADGETS], [], metrics=METRICS)) == []


def spec(m, label):
    return QuerySpec(answerable=True, measures=[Measure(metric=m.id, label=label)])


QUESTION = "배정된 기기 중 처리가 끝난 기기의 비율은?"


def test_the_person_s_words_decide_the_pair_and_a_model_label_only_asks():
    """The model's label for the measure is no one's choice. A
    question naming the spec's figure keeps it whatever the label says; one naming the
    other reads that one; a silent question whose label names the other is asked back,
    never switched; a person's ruling stands."""
    paired = data(definition_pairs=[DefinitionPair(metrics=(BATCH_RATE.id, GADGET_RATE.id))])
    rows_label = "배정 기기 중 처리 완료 기기 비율"
    # The question says the batches' own figure: kept, the label notwithstanding.
    out, asked, _ = namesake_choice(
        paired, spec(BATCH_RATE, rows_label), "배치 요약 기준 기기 처리 성공률을 알려줘"
    )
    assert asked is None and out.measures[0].metric == BATCH_RATE.id
    # It says the gadgets' figure: read on them.
    out, asked, _ = namesake_choice(paired, spec(BATCH_RATE, "비율"), "기기 처리 완료율은?")
    assert asked is None and out.measures[0].metric == GADGET_RATE.id
    # Silent, the label naming the other: asked which, both offered.
    out, asked, _ = namesake_choice(paired, spec(BATCH_RATE, rows_label), QUESTION)
    assert asked is not None and len(asked.options) == 2
    assert out.measures[0].metric == BATCH_RATE.id and not out.answerable
    # A label saying the spec's own name, or no pair: nothing changes.
    out, asked, _ = namesake_choice(paired, spec(BATCH_RATE, "기기 처리 성공률"), QUESTION)
    assert asked is None and out.measures[0].metric == BATCH_RATE.id
    out, asked, _ = namesake_choice(data(), spec(BATCH_RATE, rows_label), QUESTION)
    assert asked is None and out.measures[0].metric == BATCH_RATE.id
    # What would be asked, a person's ruling answers.
    decided = data(
        definition_pairs=[
            DefinitionPair(metrics=(BATCH_RATE.id, GADGET_RATE.id), decided=GADGET_RATE.id)
        ]
    )
    out, asked, _ = namesake_choice(decided, spec(BATCH_RATE, rows_label), QUESTION)
    assert asked is None and out.measures[0].metric == GADGET_RATE.id
    # A ruling the question asks nothing of changes nothing (definition_notes say it).
    out, asked, _ = namesake_choice(decided, spec(BATCH_RATE, "기기 처리 성공률"), QUESTION)
    assert asked is None and out.measures[0].metric == BATCH_RATE.id


def test_a_fractional_count_is_no_group_s_rows():
    """Counts compared exactly, never cast to integers first."""
    fractional = BATCHES.model_copy(
        update={
            "columns": [
                column("id", "string", "identifier"),
                column("total", "double", "measure"),
                column("done", "bigint", "measure"),
            ]
        }
    )
    known_ = snapshot(
        [fractional, GADGETS],
        [join("d.gadgets", "d.batches", ("batch_id", "id"))],
        metrics=METRICS,
    )
    rows = {
        "d.batches": [("b1", 2.4, 1), ("b2", 1.4, 1)],
        "d.gadgets": [("g1", "b1", "finished"), ("g2", "b1", "waiting"), ("g3", "b2", "x")],
    }
    db = loaded(known_, rows)

    def query_within(cap):
        return lambda sql: QueryResult([], [[_plain(v) for v in r] for r in _ran(db, sql)], 10)

    after, reads = measure_definition_pairs(known_, query_within, 10_000, source_id="s")
    assert after.definition_pairs == []
    assert [r.outcome for r in reads] == ["pair.not_summary"]


def test_a_summary_measured_before_a_pause_holds_in_the_resumed_round():
    """The groups' read is kept with the pairs (`done`), so a
    publish resumed with no time left keeps the pair it measured, and reads nothing."""
    known_ = data()
    rows = {
        "d.batches": [("b1", 2, 1), ("b2", 1, 1)],
        "d.gadgets": [("g1", "b1", "finished"), ("g2", "b1", "x"), ("g3", "b2", "finished")],
    }
    db = loaded(known_, rows)
    asked: list[str] = []

    def query_within(cap):
        def run(sql):
            asked.append(sql)
            return QueryResult([], [[_plain(v) for v in r] for r in _ran(db, sql)], 10)

        return run

    done: dict = {}
    first, _ = measure_definition_pairs(known_, query_within, 10_000, source_id="s", done=done)
    [pair] = first.definition_pairs
    # What the round keeps, read back as a resumed round reads it (publish_measures).
    from core.knowledge.definitions import PairRead

    kept = {
        k: (DefinitionPair.model_validate_json(p.model_dump_json()), PairRead.model_validate(r))
        for k, (p, r) in done.items()
    }
    reads = len(asked)
    resumed, _ = measure_definition_pairs(
        known_, query_within, 10_000, source_id="s", done=kept, time_left=lambda: 0
    )
    assert [p.metrics for p in resumed.definition_pairs] == [pair.metrics]
    assert resumed.definition_pairs[0].summary == pair.summary
    assert len(asked) == reads


def test_a_denominator_redefined_between_rounds_is_read_again():
    """The kept read is keyed by what it measured; a denominator
    edited between a paused round and the resumed one is measured again, not taken."""
    rows = {
        "d.batches": [("b1", 2, 1, 3), ("b2", 1, 1, 1)],
        "d.gadgets": [("g1", "b1", "finished"), ("g2", "b1", "x"), ("g3", "b2", "finished")],
    }
    expected = column("expected", "bigint", "measure")
    batches = BATCHES.model_copy(update={"columns": [*BATCHES.columns, expected]})

    def known_(total_column):
        over = TOTAL.model_copy(update={"target_column": total_column})
        return snapshot(
            [batches, GADGETS],
            [join("d.gadgets", "d.batches", ("batch_id", "id"))],
            metrics=[over, BATCH_RATE, ALL, GADGET_RATE],
        )

    db = loaded(known_("total"), rows)

    def query_within(cap):
        return lambda sql: QueryResult([], [[_plain(v) for v in r] for r in _ran(db, sql)], 10)

    done: dict = {}
    first, _ = measure_definition_pairs(
        known_("total"), query_within, 10_000, source_id="s", done=done
    )
    assert len(first.definition_pairs) == 1
    # The assigned count edited to another column (3 and 1, the rows 2 and 1): read again.
    edited, reads = measure_definition_pairs(
        known_("expected"), query_within, 10_000, source_id="s", done=done
    )
    assert edited.definition_pairs == []
    assert [r.outcome for r in reads] == ["pair.not_summary"]


def test_a_pair_s_kept_measure_is_keyed_by_what_its_ratios_divide_by():
    """A denominator edited between rounds is measured again."""
    from core.knowledge.definitions import pair_key

    known = data()
    edited = known.model_copy(
        update={
            "metrics": [
                m.model_copy(update={"target_column": "done"}) if m.id == TOTAL.id else m
                for m in known.metrics
            ]
        }
    )
    pair = (BATCH_RATE, GADGET_RATE)
    assert pair_key(known, pair) != pair_key(edited, pair)


def test_a_summary_matching_most_groups_is_a_pair_half_is_not():
    """A summary's counts equal the rows for 64 of 116 groups (counts kept as of each
    group's start drift from rows that moved): held apart at 0.9. A majority of exact groups
    says the summary counts those rows."""
    from core.knowledge.definitions import summarizes
    from core.knowledge.model import SummaryMatch

    assert summarizes(SummaryMatch(column="c", groups=116, matched=64))
    assert not summarizes(SummaryMatch(column="c", groups=2, matched=1))
    assert not summarizes(SummaryMatch(column="c", groups=135, matched=30))
    assert not summarizes(SummaryMatch(column="c", groups=0, matched=0))


PAIR = DefinitionPair(metrics=(BATCH_RATE.id, GADGET_RATE.id))
SAID = "배정 기기 중 처리 완료 기기 비율"
# The batches' rate by a name of its own word, and what a writer calls the gadgets' by it.
PER_ASSIGNED = BATCH_RATE.model_copy(update={"label": "배정 대비 성공률"})
SAID_OF_ROWS = "배정 대비 처리 완료율"


def on(column_: str, op: str, value: str, of: str = "d.batches") -> Condition:
    return Condition(table=of, column=column_, op=op, value=value)


def by(column_: str, of: str = "d.batches") -> dict:
    return {"dimensions": [Dimension(table=of, column=column_, label="기준")]}


def asks(view, given: QuerySpec, question: str = QUESTION) -> bool:
    """Whether the question is asked back which of the two it means; where it is not, the
    spec's own figure is kept."""
    out, asked, _ = namesake_choice(view, given, question)
    assert (asked is None) == (out == given)
    assert asked is None or len(asked.options) == 2
    return asked is not None


def test_a_partner_that_cannot_be_read_as_asked_is_no_reading_to_ask():
    """A spec counting its rows by a condition of its own table ("customers whose debt ratio
    is over 0.5", where that ratio is kept) was asked back which table's count of customers it
    meant (2026-12-24): each other table, one row a customer too, lacks that ratio. One that
    holds the column still can, and a figure the question names is the person's own choice."""
    one_each = join("d.gadgets", "d.batches", ("batch_id", "id")).model_copy(
        update={"cardinality": "1:1"}
    )

    def view(**pair):
        paired = [PAIR.model_copy(update=pair)]
        return data(definition_pairs=paired).model_copy(update={"joins": [one_each]})

    large, one = on("total", ">", "5"), on("id", "=", "b1")
    asked_of = spec(BATCH_RATE, SAID)
    whole = asked_of.model_copy(update={"filters": [large]})
    tree = asked_of.model_copy(update={"filters": [ConditionTree(any_of=[large, one])]})
    own = asked_of.model_copy(
        update={"measures": [Measure(metric=BATCH_RATE.id, label=SAID, filters=[large])]}
    )
    for kept in (whole, tree, own, asked_of.model_copy(update=by("total"))):
        assert not asks(view(), kept)
        # The question names the gadgets' figure, or a person ruled it the one: read on them.
        for of, question in (
            (view(), "기기 처리 완료율은?"),
            (view(decided=GADGET_RATE.id), QUESTION),
        ):
            out, asked, _ = namesake_choice(of, kept, question)
            assert asked is None and out.measures[0].metric == GADGET_RATE.id
    # Another measure's own condition is none of this one's.
    beside = [
        Measure(metric=BATCH_RATE.id, label=SAID),
        Measure(metric=TOTAL.id, label="배정", filters=[large]),
    ]
    assert asks(view(), own.model_copy(update={"measures": beside}))
    # A key both hold, by whatever name each has it: either may be meant.
    assert asks(view(), asked_of.model_copy(update={"filters": [one]}))


def test_a_summary_s_columns_are_each_of_its_rows_too():
    """The pair the ask is for: kept or broken down by a column of the summary's, the figure is
    computed of its rows as well (each has one summary: N:1), and another number than its own."""
    paired = data(definition_pairs=[PAIR])
    batches, gadgets = spec(BATCH_RATE, SAID), spec(GADGET_RATE, "배정 기기 대비 처리 성공률")
    for kept in (
        {"filters": [on("total", ">", "5")]},
        {"filters": [ConditionTree(none_of=[on("total", ">", "5")])]},
        by("total"),
    ):
        assert asks(paired, batches.model_copy(update=kept))
    # Of the rows the summary holds the key they are joined by, and nothing of their own.
    of_rows = "d.gadgets"
    named = paired.model_copy(update={"metrics": [TOTAL, PER_ASSIGNED, ALL, GADGET_RATE]})
    gadgets = spec(GADGET_RATE, SAID_OF_ROWS)
    one = on("batch_id", "=", "b1", of_rows)
    assert asks(named, gadgets.model_copy(update={"filters": [one]}))
    waiting = on("state", "=", "waiting", of_rows)
    assert not asks(named, gadgets.model_copy(update={"filters": [waiting]}))
    assert not asks(named, gadgets.model_copy(update=by("state", of_rows)))


def test_what_dates_the_rows_dates_a_partner_by_its_own_date():
    """ "in March" is each table's own date, called one thing on one and another on the other."""
    batches = BATCHES.model_copy(
        update={"columns": [*BATCHES.columns, column("opened_on", "date", "time")]}
    )
    gadgets = GADGETS.model_copy(
        update={"columns": [*GADGETS.columns, column("changed_at", "date", "time")]}
    )
    dates = {"d.batches": "opened_on", "d.gadgets": "changed_at"}

    def view(**dated):
        metrics = [
            m.model_copy(update={"time_column": dated.get(m.table)})
            for m in (TOTAL, PER_ASSIGNED, ALL, GADGET_RATE)
        ]
        return data(definition_pairs=[PAIR]).model_copy(
            update={"tables": [batches, gadgets], "metrics": metrics}
        )

    march = [
        on("changed_at", op, day, "d.gadgets")
        for op, day in ((">=", "2026-03-01"), ("<", "2026-04-01"))
    ]
    asked_of = spec(GADGET_RATE, SAID_OF_ROWS)
    own = [Measure(metric=GADGET_RATE.id, label=SAID_OF_ROWS, filters=march)]
    for kept in ({"filters": march}, {"measures": own}, by("changed_at", "d.gadgets")):
        assert asks(view(**dates), asked_of.model_copy(update=kept))
        # A summary of no date is of no March.
        undated = {"d.gadgets": "changed_at"}
        assert not asks(view(**undated), asked_of.model_copy(update=kept))


def test_a_partner_another_measure_reads_beside_it_is_no_reading_to_ask():
    """A spec reading each place's count side by side, one measure's label saying a word
    of a paired count's names, would be asked back which count it meant, the pair's other
    count being another measure of the same spec (on its table, or a copy of it per
    region). That other is the spec's own figure read beside it: nothing is asked."""
    unit_columns = [
        column("id", "string", "identifier"),
        column("model", "string", "dimension"),
        column("place", "string", "dimension"),
        column("state", "string", "dimension"),
        column("added", "timestamp", "time"),
    ]
    kits = table(
        "d.kits",
        [column("id", "string", "identifier"), column("kind", "string", "dimension")],
        role="dimension",
    )
    east = table("d.units_east", unit_columns, role="dimension")
    west = table("d.units_west", unit_columns, role="dimension")
    kit_count = known("kits", "키트 수", "d.kits", "count_distinct", "id")
    east_count = known("units", "유닛 수", "d.units_east", "count_distinct", "id")
    west_count = known(
        "units", "유닛 수", "d.units_west", "count_distinct", "id", synonyms=["유닛 대수"]
    )
    paired = snapshot(
        [kits, east, west],
        metrics=[kit_count, east_count, west_count],
        definition_pairs=[DefinitionPair(metrics=(kit_count.id, west_count.id))],
    )
    question = "각 곳에 몇 대씩 있는지 비교해 줘"
    alone = QuerySpec(answerable=True, measures=[Measure(metric=kit_count.id, label="키트 대수")])
    _, asked, _ = namesake_choice(paired, alone, question)
    assert asked is not None and len(asked.options) == 2
    for beside in (west_count, east_count):  # the partner's table, or its copy
        both = alone.model_copy(
            update={"measures": [*alone.measures, Measure(metric=beside.id, label="유닛 대수")]}
        )
        out, asked, _ = namesake_choice(paired, both, question)
        assert asked is None and out == both
