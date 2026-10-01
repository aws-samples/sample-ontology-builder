"""A word the question says may name metrics of several labels: a label, the alias a label
ends with in parentheses, a synonym. Where such namesakes count different things in time,
the catalog says what each counts, from measured fields only (an event table's events, a
measured semantics), and a daily snapshot's figure never measured is said to be one, not
guessed. Pairs are exact, so a reviewer sees why two were paired."""

from test_query_semantics import column, snapshot, table

from knoria_core.knowledge.model import MetricKnowledge
from knoria_core.knowledge.semantics import (
    COUNTS,
    UNMEASURED_SNAPSHOT,
    catalog_counts,
    namesake_counts,
    namesakes,
)

TXN = table("dw.txn", [column("paid_on", "date", "time"), column("amt", "double", "measure")])
TXN = TXN.model_copy(update={"role": "event"})
DAILY = table(
    "dw.daily", [column("base_dt", "string", "time"), column("amt", "double", "measure")]
).model_copy(update={"role": "snapshot", "temporal_partition_keys": ["base_dt"]})


def metric(id_, label, synonyms=(), semantics=None):
    return MetricKnowledge(
        id=id_,
        name=id_.rsplit(".", 1)[1],
        label=label,
        synonyms=list(synonyms),
        table=id_.rsplit(".", 1)[0],
        aggregation="sum",
        target_column="amt",
        time_column="paid_on" if id_.startswith("dw.txn") else "base_dt",
        time_semantics=semantics,
    )


EVENT = metric("dw.txn.arppu", "ARPPU")
BY_ALIAS = metric("dw.daily.arppu", "결제자당 평균 결제 금액(ARPPU)")
BY_SYNONYM = metric("dw.daily.per_payer", "결제자당 결제액", synonyms=["ARPPU"])
NEAR = metric("dw.daily.arppu2", "ARPPU 2")


def test_a_label_its_alias_or_a_synonym_makes_namesakes_and_nothing_fuzzier():
    assert namesakes(EVENT, BY_ALIAS) and namesakes(BY_ALIAS, EVENT)
    assert namesakes(EVENT, BY_SYNONYM)
    assert not namesakes(EVENT, NEAR)  # no similarity: "ARPPU 2" is another name
    # Two synonyms alone pair nothing: one side must be called so.
    a = metric("dw.txn.a", "가", synonyms=["공통"])
    b = metric("dw.daily.b", "나", synonyms=["공통"])
    assert not namesakes(a, b)


def test_an_event_metric_beside_a_snapshot_s_unmeasured_one_is_told_apart_never_guessed():
    known = snapshot([TXN, DAILY], [], [EVENT, BY_ALIAS, NEAR])
    assert catalog_counts(known) == {
        EVENT.id: COUNTS["event"],  # an event table's: events, by its role
        BY_ALIAS.id: UNMEASURED_SNAPSHOT,  # not measured: said so, not "a state"
    }
    # The labels a person is asked to tell apart stay those that are the same.
    assert namesake_counts(known) == {}


def test_namesakes_that_count_alike_or_of_no_measured_kind_are_said_nothing():
    other_event = metric("dw.txn.arppu_v2", "결제 유저당 매출(ARPPU)")
    assert catalog_counts(snapshot([TXN, DAILY], [], [EVENT, other_event])) == {}
    measured = BY_ALIAS.model_copy(update={"time_semantics": "state"})
    assert catalog_counts(snapshot([TXN, DAILY], [], [EVENT, measured])) == {
        EVENT.id: COUNTS["event"],
        measured.id: COUNTS["state"],
    }


def test_the_spec_writer_s_catalog_says_what_each_namesake_counts():
    from knoria_core.query.intent import catalog

    listed = {m["id"]: m for m in catalog(snapshot([TXN, DAILY], [], [EVENT, BY_ALIAS]))["metrics"]}
    assert listed[EVENT.id]["counts"] == COUNTS["event"]
    assert listed[BY_ALIAS.id]["counts"] == UNMEASURED_SNAPSHOT
