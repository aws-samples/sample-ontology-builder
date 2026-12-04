from datetime import UTC, datetime

import pytest

from core.analysis.interpret import Filter
from core.knowledge.edit import ExclusionReject, ExclusionSet, ProposalReject, apply_changes
from core.knowledge.merge import merge_source, replace_source
from core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    MetricAnalysisObservation,
    MetricKnowledge,
    TableKnowledge,
)

SALES = TableKnowledge(
    id="dw.sales",
    source_id="s1",
    database="dw",
    name="sales",
    columns=[ColumnKnowledge(name="amt", type="double"), ColumnKnowledge(name="yn", type="string")],
)


def revenue(**changes) -> MetricKnowledge:
    fields = {
        "id": "dw.sales.revenue",
        "name": "revenue",
        "label": "매출",
        "table": "dw.sales",
        "aggregation": "sum",
        "target_column": "amt",
        "filters": [Filter(column="yn", op="=", value="N")],
        "time_column": None,
    }
    return MetricKnowledge(**(fields | changes))


def snapshot(version: int, *metrics: MetricKnowledge) -> KnowledgeSnapshot:
    return KnowledgeSnapshot(
        project_id="p",
        version=version,
        created_at=datetime.now(UTC),
        analysis_runs=[f"run{version}"],
        tables=[SALES],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=list(metrics),
    )


class Analyses:
    """Successive analyses of sources, each merged over the readings those before it left,
    as the app keeps them beside the knowledge (application.knowledge.metric_readings)."""

    def __init__(
        self,
        readings: dict[str, MetricAnalysisObservation] | None = None,
        seen: frozenset[str] = frozenset(),
    ) -> None:
        self.readings = dict(readings or {})
        # Every run a kept reading names: none of them reads anew.
        self.seen = seen
        self.retried = False

    def fork(self) -> Analyses:
        """Another lineage from here: its readings are not this one's."""
        return Analyses(self.readings, self.seen)

    def __call__(
        self, active: KnowledgeSnapshot | None, fresh: KnowledgeSnapshot, source="s1", **kwargs
    ) -> KnowledgeSnapshot:
        merged = merge_source(
            active,
            fresh,
            source,
            readings=self.readings,
            prior_runs=kwargs.pop("prior_runs", frozenset()) | self.seen,
            **kwargs,
        )
        self.readings |= merged.readings
        self.seen |= {r for o in merged.readings.values() for r in (o.run_id, *o.confirmations)}
        self.retried = merged.retried
        return merged.snapshot


def test_repeated_reanalyses_propose_but_do_not_redefine_a_published_metric():
    unfiltered = revenue(filters=[])
    new_metric = revenue(id="dw.sales.rows", name="rows", aggregation="count", target_column=None)
    analyse = Analyses()
    merged = analyse(snapshot(1, revenue()), snapshot(2, unfiltered, new_metric))
    assert merged.metrics[0].proposed is None
    merged = analyse(merged, snapshot(3, unfiltered, new_metric))
    by_id = {m.id: m for m in merged.metrics}
    assert by_id["dw.sales.revenue"].filters == revenue().filters
    assert by_id["dw.sales.revenue"].proposed == unfiltered
    assert "dw.sales.rows" in by_id


def test_a_published_metric_survives_an_analysis_that_forgot_it():
    merged = replace_source(snapshot(1, revenue()), snapshot(2), "s1")
    assert [m.id for m in merged.metrics] == ["dw.sales.revenue"]
    assert merged.metrics[0].proposed is None


def test_database_bindings_extend_a_document_concept_without_replacing_its_definition():
    from application.knowledge.knowledge_store import prepare_snapshot
    from core.knowledge.model import Concept, RelationType

    document = snapshot(1).model_copy(
        update={
            "tables": [],
            "concepts": [
                Concept(
                    name="customer",
                    label="고객",
                    description="문서에서 정한 고객",
                    source="document:d",
                ),
                Concept(name="product", label="상품", source="document:d"),
            ],
            "relation_types": [
                RelationType(
                    name="buys",
                    label="구매한다",
                    domain="customer",
                    range="product",
                    source="document:d",
                )
            ],
        }
    )
    customers = TableKnowledge(
        id="db.customers",
        source_id="s1",
        database="db",
        name="customers",
        key_columns=["customer_id"],
        key_verified=True,
        columns=[ColumnKnowledge(name="customer_id", type="string", role="identifier")],
    )
    database = snapshot(2).model_copy(
        update={
            "tables": [customers],
            "concepts": [
                Concept(name="customer", label="DB 고객", identifiers=["db.customers.customer_id"])
            ],
        }
    )
    joined = prepare_snapshot(replace_source(document, database, "s1"), document)
    customer = next(c for c in joined.concepts if c.name == "customer")
    assert customer.label == "고객" and customer.source == "document:d"
    assert customer.identifiers == ["db.customers.customer_id"]
    assert any(binding.table == "db.customers" for binding in customer.bindings)
    assert joined.relation_types == document.relation_types


def test_an_invalid_published_metric_is_simply_replaced():
    broken = revenue(status="invalid", problems=["plan failed"])
    merged = merge_source(snapshot(1, broken), snapshot(2, revenue()), "s1")
    assert merged.snapshot.metrics == [revenue()]
    reading = merged.readings[revenue().id]
    assert (reading.run_id, reading.proposal_key, reading.confirmations) == ("run2", "", [])


def test_the_same_computation_under_a_new_name_becomes_a_synonym():
    renamed = revenue(id="dw.sales.total_payment", name="total_payment", label="총 결제금액")
    merged = replace_source(snapshot(1, revenue()), snapshot(2, revenue(), renamed), "s1")
    assert [m.id for m in merged.metrics] == ["dw.sales.revenue"]
    assert "총 결제금액" in merged.metrics[0].synonyms


def test_what_an_analysis_measured_survives_its_metric_being_renamed_and_folded():
    """The model names a metric anew in a re-analysis: folded into the published one of
    the same definition, what the new analysis measured of it is kept, as when it keeps
    its id; nothing measured is lost to the name."""
    published = revenue()  # published before its time semantics were measured
    renamed = revenue(id="dw.sales.total_payment", name="total_payment", label="총 결제금액")
    for fresh in (renamed, revenue()):  # under another id, and under its own
        measured = fresh.model_copy(update={"time_semantics": "event"})
        merged = replace_source(snapshot(1, published), snapshot(2, measured), "s1")
        [kept] = merged.metrics
        assert (kept.id, kept.time_semantics) == ("dw.sales.revenue", "event")
    # A newer analysis that could not measure it (its table not read) keeps what was.
    known = published.model_copy(update={"time_semantics": "state"})
    merged = replace_source(snapshot(1, known), snapshot(2, renamed), "s1")
    assert merged.metrics[0].time_semantics == "state"


def test_no_edit_a_person_makes_sets_a_metric_s_time_semantics():
    """Only an analysis measures them (semantics.py), so the newer measurement winning
    (merge.measured) overwrites no person's decision: no edit carries them, and one that
    names them is read without them."""
    from core.knowledge.edit import MetricAdd, MetricDefinition, MetricUpdate, apply_change

    for change in (MetricDefinition, MetricUpdate, MetricAdd):
        assert "time_semantics" not in change.model_fields
    added = MetricAdd.model_validate(
        {
            "table": "dw.sales",
            "name": "paid",
            "definition": {"label": "결제", "aggregation": "count", "time_semantics": "state"},
        }
    )
    [made] = [m for m in apply_change(snapshot(1), added).metrics if m.name == "paid"]
    assert made.time_semantics is None


def test_a_metric_redefined_by_a_person_keeps_nothing_measured_of_its_old_definition():
    from core.knowledge.edit import MetricUpdate, apply_change

    measured = revenue(time_semantics="event", unverified="turned away")
    known = snapshot(1, measured)
    # Renamed only: what was measured of the same definition stands.
    [renamed] = apply_change(known, MetricUpdate(metric=measured.id, label="총매출")).metrics
    assert (renamed.time_semantics, renamed.unverified) == ("event", "turned away")
    # Redefined: none of it belongs to the new definition.
    [redefined] = apply_change(known, MetricUpdate(metric=measured.id, filters=[])).metrics
    assert (redefined.time_semantics, redefined.unverified) == (None, None)


def test_terms_users_defined_survive_a_reanalysis():
    from core.knowledge.model import TermKnowledge

    term = TermKnowledge(
        term="하늘별",
        meaning="아스트라리 나이트메어",
        source="conversation:c1",
        added_by="alice",
        added_at=datetime.now(UTC),
    )
    active = snapshot(3, revenue()).model_copy(update={"terms": [term]})
    assert replace_source(active, snapshot(4, revenue()), "s1").terms == [term]


def test_a_proposal_names_the_analysis_that_made_it():
    published = snapshot(1, revenue())
    again = snapshot(2, revenue(filters=[]))
    analyse = Analyses()
    merged = analyse(published, again)
    merged = analyse(merged, snapshot(3, revenue(filters=[])))
    [metric] = merged.metrics
    assert metric.proposed is not None and metric.proposed_by == "run3"
    # The next analysis that agrees with the published definition clears it.
    agreeing = analyse(merged, snapshot(4, revenue()))
    assert agreeing.metrics[0].proposed is None and agreeing.metrics[0].proposed_by is None


def test_an_exclusion_the_checks_held_back_names_the_analysis_too():
    held = SALES.model_copy(
        update={
            "columns": [
                ColumnKnowledge(name="amt", type="double"),
                ColumnKnowledge(name="yn", type="string", proposed_exclusion="Y"),
            ]
        }
    )
    fresh = snapshot(1).model_copy(update={"tables": [held]})
    for merged in (replace_source(None, fresh, "s1"), replace_source(snapshot(0), fresh, "s1")):
        yn = next(c for c in merged.tables[0].columns if c.name == "yn")
        assert yn.proposed_exclusion_by == "run1"


def test_a_declined_definition_is_not_proposed_again():
    published = snapshot(1, revenue())
    unfiltered = revenue(filters=[])
    analyse = Analyses()
    proposed = analyse(published, snapshot(2, unfiltered))
    proposed = analyse(proposed, snapshot(3, unfiltered))
    declined = apply_changes(proposed, [ProposalReject(metric="dw.sales.revenue")])
    again = analyse.fork()(declined, snapshot(4, revenue(filters=[])))
    assert again.metrics[0].proposed is None
    # A definition not declined yet is still proposed.
    other = analyse(declined, snapshot(5, revenue(time_column="amt")))
    assert other.metrics[0].proposed is None
    other = analyse(other, snapshot(6, revenue(time_column="amt")))
    assert other.metrics[0].proposed is not None


@pytest.mark.parametrize("op", ["in", "not in"])
def test_declined_membership_is_not_reproposed_with_reordered_or_duplicate_values(op):
    published = snapshot(1, revenue())
    analyse = Analyses()
    proposed = analyse(
        published,
        snapshot(2, revenue(filters=[Filter(column="yn", op=op, value=["A", "B"])])),
    )
    proposed = analyse(
        proposed,
        snapshot(3, revenue(filters=[Filter(column="yn", op=op, value=["A", "B"])])),
    )
    declined = apply_changes(proposed, [ProposalReject(metric="dw.sales.revenue")])
    repeated = revenue(filters=[Filter(column="yn", op=op, value=["B", "A", "A"])])
    assert analyse.fork()(declined, snapshot(4, repeated)).metrics[0].proposed is None
    changed = revenue(filters=[Filter(column="yn", op=op, value=["A", "C"])])
    waiting = analyse(declined, snapshot(5, changed))
    assert waiting.metrics[0].proposed is None
    assert analyse(waiting, snapshot(6, changed)).metrics[0].proposed is not None


def test_ordered_filter_bounds_remain_different():
    from core.knowledge.merge import _definition

    a = revenue(filters=[Filter(column="amt", op="between", value=["1", "9"])])
    b = revenue(filters=[Filter(column="amt", op="between", value=["9", "1"])])
    assert _definition(a) != _definition(b)


def test_a_declined_exclusion_is_neither_proposed_nor_applied_again():
    def with_yn(**yn) -> KnowledgeSnapshot:
        columns = [
            ColumnKnowledge(name="amt", type="double"),
            ColumnKnowledge(name="yn", type="string", **yn),
        ]
        return snapshot(1).model_copy(
            update={"tables": [SALES.model_copy(update={"columns": columns})]}
        )

    declined = apply_changes(
        replace_source(None, with_yn(proposed_exclusion="Y"), "s1"),
        [ExclusionReject(table="dw.sales", column="yn")],
    )
    for fresh in (with_yn(proposed_exclusion="Y"), with_yn(excludes_rows_when="Y")):
        yn = next(
            c for c in replace_source(declined, fresh, "s1").tables[0].columns if c.name == "yn"
        )
        assert (yn.excludes_rows_when, yn.proposed_exclusion, yn.declined_exclusions) == (
            None,
            None,
            ["Y"],
        )


def test_whom_a_confirmed_exclusion_is_about_holds_across_a_reanalysis_while_the_rule_does():
    def with_yn(value: str) -> KnowledgeSnapshot:
        columns = [
            ColumnKnowledge(name="amt", type="double"),
            ColumnKnowledge(name="yn", type="string", excludes_rows_when=value),
        ]
        return snapshot(1).model_copy(
            update={"tables": [SALES.model_copy(update={"columns": columns})]}
        )

    confirmed = apply_changes(
        replace_source(None, with_yn("Y"), "s1"),
        [ExclusionSet(table="dw.sales", column="yn", value="Y", scope="row")],
    )
    for value, scope in [("Y", "row"), ("D", None)]:
        yn = next(
            c
            for c in replace_source(confirmed, with_yn(value), "s1").tables[0].columns
            if c.name == "yn"
        )
        assert yn.exclusion_scope == scope


def test_a_republished_run_is_listed_once():
    first = snapshot(1)
    again = replace_source(first, snapshot(1), "s1")
    assert again.analysis_runs == ["run1"]


def test_a_published_metric_whose_column_is_gone_is_invalid_after_the_reanalysis():
    from core.knowledge.edit import replay
    from core.knowledge.verify import verify_changed

    renamed = SALES.model_copy(
        update={
            "columns": [
                ColumnKnowledge(name="amt_krw", type="double"),
                ColumnKnowledge(name="yn", type="string"),
            ]
        }
    )
    fresh = snapshot(2).model_copy(update={"tables": [renamed]})
    merged, _ = replay(replace_source(snapshot(1, revenue()), fresh, "s1"))
    asked: list[str] = []
    checked = verify_changed(merged, fresh, lambda sql: asked.append(sql))
    [metric] = checked.metrics
    assert metric.status == "invalid" and any("amt" in p for p in metric.problems)
    assert asked == []  # a column that is gone is known without asking


def test_a_metric_the_analysis_found_as_it_was_is_not_asked_again():
    from core.knowledge.verify import verify_changed

    fresh = snapshot(2, revenue())
    merged = replace_source(snapshot(1, revenue()), fresh, "s1")
    asked: list[str] = []
    verify_changed(merged, fresh, lambda sql: asked.append(sql))
    assert asked == []


def test_two_sources_naming_the_same_table_are_refused_not_overwritten():
    import pytest

    from core.knowledge.merge import SourceConflict

    other = SALES.model_copy(
        update={"source_id": "s2", "columns": [ColumnKnowledge(name="x", type="bigint")]}
    )
    fresh = snapshot(2).model_copy(update={"tables": [other], "metrics": []})
    with pytest.raises(SourceConflict, match=r"dw\.sales"):
        replace_source(snapshot(1, revenue()), fresh, "s2")


def test_an_accepted_proposal_outlives_the_next_reanalysis():
    from core.knowledge.edit import MetricUpdate, ProposalAccept, recorded, replay

    corrected = recorded(
        snapshot(1, revenue()),
        [MetricUpdate(metric="dw.sales.revenue", filters=[Filter(column="yn", op="=", value="Y")])],
    )
    analyse = Analyses()
    proposing, _ = replay(analyse(corrected, snapshot(2, revenue(filters=[]))))
    proposing, _ = replay(analyse(proposing, snapshot(3, revenue(filters=[]))))
    assert proposing.metrics[0].proposed.filters == []
    accepted = recorded(proposing, [ProposalAccept(metric="dw.sales.revenue")])
    assert accepted.metrics[0].filters == []
    again, skipped = replay(analyse(accepted, snapshot(4, revenue(filters=[]))))
    assert (again.metrics[0].filters, skipped) == ([], [])


def test_accepting_a_proposal_keeps_what_was_declined_before():
    from core.knowledge.edit import ProposalAccept, computation

    declined = computation(revenue(aggregation="avg"))
    waiting = revenue(proposed=revenue(filters=[]), declined=[declined])
    [accepted] = apply_changes(snapshot(1, waiting), [ProposalAccept(metric=waiting.id)]).metrics
    assert accepted.filters == [] and accepted.declined == [declined]


def test_a_ratio_lost_by_an_older_writer_is_not_folded_into_the_sum_it_now_looks_like():
    rows = revenue(
        id="dw.sales.rows",
        name="rows",
        label="건수",
        aggregation="count",
        target_column=None,
        filters=[],
    )
    total = revenue(id="dw.sales.total", name="total", label="매출", filters=[])
    # Published by code that did not know divide_by: the ratio reads as the plain sum.
    lost = revenue(id="dw.sales.arppu", name="arppu", label="ARPPU", filters=[])
    ratio = lost.model_copy(update={"divide_by": "dw.sales.rows"})
    analyse = Analyses()
    merged = analyse(snapshot(1, rows, total, lost), snapshot(2, rows, total, ratio))
    merged = analyse(merged, snapshot(3, rows, total, ratio))
    by_id = {m.id: m for m in merged.metrics}
    assert "ARPPU" not in by_id["dw.sales.total"].synonyms
    assert by_id["dw.sales.arppu"].proposed.divide_by == "dw.sales.rows"


def test_a_metric_whose_words_were_edited_is_not_planned_again_and_keeps_its_verdict():
    from core.knowledge.verify import verify_changed

    fresh = snapshot(2, revenue(status="invalid", problems=["SQL 계획 실패: x"]))
    # The published metric kept over the analysis: another label and synonyms, the
    # same figure.
    renamed = revenue(label="총매출", synonyms=["매출액"])
    merged = replace_source(snapshot(1, renamed), fresh, "s1").model_copy(
        update={"metrics": [renamed]}
    )
    asked: list[str] = []

    [metric] = verify_changed(merged, fresh, lambda sql: asked.append(sql)).metrics

    assert asked == []
    assert (metric.label, metric.status, metric.problems) == (
        "총매출",
        "invalid",
        ["SQL 계획 실패: x"],
    )


def test_a_metric_whose_figure_was_edited_is_planned_again():
    from core.analysis.athena import QueryResult
    from core.knowledge.verify import verify_changed

    fresh = snapshot(2, revenue())
    counted = revenue(aggregation="count", target_column=None)
    merged = replace_source(snapshot(1, counted), fresh, "s1").model_copy(
        update={"metrics": [counted]}
    )
    asked: list[str] = []

    verify_changed(
        merged, fresh, lambda sql: asked.append(sql) or QueryResult(["p"], [["plan"]], 0)
    )

    assert len(asked) == 1 and asked[0].startswith("EXPLAIN ")


def test_a_plan_asked_for_by_many_at_once_is_asked_of_the_source_once():
    import threading
    from concurrent.futures import ThreadPoolExecutor

    import pytest

    from core.analysis.athena import QueryFailed, QueryResult
    from core.knowledge.verify import plans_once

    sent: list[str] = []
    gate = threading.Event()

    def source(sql: str) -> QueryResult:
        sent.append(sql)
        gate.wait(1)  # every asker arrives while the first one's plan is out
        if "bad" in sql:
            raise QueryFailed("SYNTAX_ERROR")
        return QueryResult(["p"], [[sql]], 0)

    ask = plans_once(source)
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(ask, "EXPLAIN SELECT 1") for _ in range(6)]
        gate.set()
        answers = [f.result() for f in futures]
    assert sent == ["EXPLAIN SELECT 1"] and {a.rows[0][0] for a in answers} == {"EXPLAIN SELECT 1"}
    # A failure is each asker's, asked once too; a count is no plan, asked each time.
    for _ in range(2):
        with pytest.raises(QueryFailed, match="SYNTAX_ERROR"):
            ask("EXPLAIN SELECT bad")
    ask("SELECT count(*) FROM t")
    ask("SELECT count(*) FROM t")
    assert sent.count("EXPLAIN SELECT bad") == 1 and sent.count("SELECT count(*) FROM t") == 2


def test_a_publish_asks_the_source_one_plan_per_distinct_sql():
    from collections import Counter

    from core.analysis.athena import QueryResult
    from core.knowledge.verify import plans_once, verify_changed, verify_metrics

    # Three metrics the analysis found computing alike; kept over it, one with its words
    # edited and one redefined: as publish verifies them (analysis.Pipeline.publish).
    alike = revenue(id="dw.sales.revenue2", name="revenue2", label="매출 2")
    fresh = snapshot(2, revenue(), alike, revenue(id="dw.sales.n", name="n"))
    kept = [
        revenue(label="총매출"),
        alike,
        revenue(id="dw.sales.n", name="n", aggregation="count", target_column=None),
    ]
    merged = replace_source(snapshot(1, *kept), fresh, "s1").model_copy(update={"metrics": kept})
    sent: list[str] = []
    planned = plans_once(lambda sql: sent.append(sql) or QueryResult(["p"], [["plan"]], 0))

    verified = verify_metrics(fresh, planned)
    verify_changed(merged, verified, planned)

    assert sent and set(Counter(sent).values()) == {1}
    # Two plans: the sum all three were found computing, and n redefined as a count.
    assert len(sent) == 2


def test_a_table_the_analysis_failed_is_held_with_its_joins_to_tables_analysed_again():
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent))
    from test_query_semantics import column, join, table
    from test_query_semantics import snapshot as made

    def orders(*names):
        return table("dw.orders", [column(n, "string", "identifier") for n in names]).model_copy(
            update={"source_id": "s"}
        )

    users = table("dw.users", [column("user_id", "string", "identifier")]).model_copy(
        update={"source_id": "s", "label": "사용자"}
    )
    bought = join("dw.orders", "dw.users", ("user_id", "user_id"))
    active = made([orders("user_id"), users], joins=[bought])
    bare = users.model_copy(update={"label": ""})  # the analysis failed it: knows nothing

    held = replace_source(active, made([orders("user_id"), bare]), "s", frozenset({"dw.users"}))
    assert held.table("dw.users").label == "사용자"
    assert [j.id for j in held.joins] == [bought.id]

    gone = replace_source(active, made([orders("buyer_id"), bare]), "s", frozenset({"dw.users"}))
    assert gone.joins == []  # the column the join read is no longer there
    assert (
        replace_source(active, made([orders("user_id"), bare]), "s").table("dw.users").label == ""
    )


def test_a_kept_metric_s_time_column_verdict_is_given_again_on_the_new_profile():
    """A first analysis whose profiles were refused says its time columns hold no time; the
    next one reads them, and its metrics do not keep that verdict."""
    from core.analysis.athena import QueryResult
    from core.analysis.interpret import TIME_COLUMN_PROBLEM
    from core.knowledge.verify import verify_changed

    dated = SALES.model_copy(
        update={"columns": [*SALES.columns, ColumnKnowledge(name="base_dt", type="string")]}
    )
    stale = revenue(
        time_column="base_dt", status="invalid", problems=[f"{TIME_COLUMN_PROBLEM}base_dt"]
    )
    fresh = snapshot(2).model_copy(update={"tables": [dated]})
    merged = replace_source(snapshot(1, stale).model_copy(update={"tables": [dated]}), fresh, "s1")
    assert [m.status for m in merged.metrics] == ["invalid"]  # kept by the merge, as published

    def query(sql):
        return QueryResult(["plan"], [["ok"]], 0)

    read = verify_changed(merged, fresh, query, lambda table, column: True)
    assert [(m.status, m.problems) for m in read.metrics] == [("valid", [])]
    still = verify_changed(merged, fresh, query, lambda table, column: False)
    assert [(m.status, m.problems) for m in still.metrics] == [
        ("invalid", [f"{TIME_COLUMN_PROBLEM}base_dt"])
    ]
    # Without this analysis's profile, the verdict is carried as before.
    carried = verify_changed(merged, fresh, query)
    assert [m.problems for m in carried.metrics] == [[f"{TIME_COLUMN_PROBLEM}base_dt"]]


def test_a_kept_metric_s_value_absent_from_the_newest_partition_is_counted_again():
    """A verdict that the newest partition holds no row of a filter value was judged on
    that analysis's newest partition: a metric carried into a later version has it counted
    on the newest partition now, lifted where rows hold it, kept where none do."""
    from core.analysis.athena import QueryResult
    from core.analysis.unseen import absent_problem
    from core.knowledge.verify import verify_changed

    absent = absent_problem("yn", "N")
    stale = revenue(status="invalid", problems=[absent])
    fresh = snapshot(2)
    merged = replace_source(snapshot(1, stale), fresh, "s1")
    assert [m.problems for m in merged.metrics] == [[absent]]  # kept by the merge

    def holding(rows):
        asked = []

        def query(sql):
            asked.append(sql)
            if sql.startswith("EXPLAIN "):
                return QueryResult(["plan"], [["ok"]], 0)
            return QueryResult(["n"], [[str(rows)]], 0)

        return query, asked

    now, asked = holding(3)
    read = verify_changed(merged, fresh, now)
    assert [(m.status, m.problems) for m in read.metrics] == [("valid", [])]
    assert any("'N'" in sql and "count(*)" in sql.lower() for sql in asked)
    still, _ = holding(0)
    kept = verify_changed(merged, fresh, still)
    assert [(m.status, m.problems) for m in kept.metrics] == [("invalid", [absent])]
