from datetime import UTC, datetime

from knoria_core.knowledge.diff import diff_versions, relationship_id, render
from knoria_core.knowledge.model import (
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    PartitionLag,
    TableKnowledge,
    TermKnowledge,
)

AT = datetime(2026, 9, 28, tzinfo=UTC)


def table(name, *, excludes=None, scope=None, lag=None):
    return TableKnowledge(
        id=f"db.{name}",
        source_id="s",
        database="db",
        name=name,
        columns=[
            ColumnKnowledge(name="id", type="bigint"),
            ColumnKnowledge(
                name="flag", type="string", excludes_rows_when=excludes, exclusion_scope=scope
            ),
        ],
        partition_lag={"paid_at": lag} if lag else {},
    )


def join(child, parent, cardinality="N:1", coverage=0.99):
    return JoinKnowledge(
        id=f"db.{child}->db.{parent}:id",
        child_table=f"db.{child}",
        parent_table=f"db.{parent}",
        pairs=[("id", "id")],
        cardinality=cardinality,
        inner_safe=True,
        coverage=coverage,
    )


def metric(name, aggregation="count"):
    return MetricKnowledge(
        id=f"db.a.{name}",
        name=name,
        label=name,
        table="db.a",
        aggregation=aggregation,
        target_column=None if aggregation == "count" else "id",
        time_column=None,
    )


def snapshot(version, tables, joins, metrics, terms=()):
    return KnowledgeSnapshot(
        project_id="p",
        version=version,
        created_at=AT,
        analysis_runs=[f"run{version}"],
        tables=tables,
        joins=joins,
        code_domains=[],
        concepts=[],
        metrics=metrics,
        terms=list(terms),
    )


def test_a_version_diff_names_each_record_that_changed_and_how():
    word = TermKnowledge(term="고래", meaning="큰 손", source="", added_by="u", added_at=AT)
    lag = PartitionLag(min_days=0, max_days=1, first="20260901", last="20260927", rows=10)
    before = snapshot(
        4,
        [table("a"), table("b"), table("c")],
        [join("a", "b"), join("a", "c")],
        [metric("rows"), metric("gone")],
        [word],
    )
    after = snapshot(
        5,
        [table("a", excludes="TEST", scope="entity", lag=lag), table("b"), table("c"), table("d")],
        [join("a", "b", "1:1", 0.95), join("d", "b")],
        [metric("rows", "count_distinct"), metric("new")],
        [word.model_copy(update={"meaning": "월 100만원 이상"})],
    )
    measured_after = [
        {
            "child_table": "db.a",
            "parent_table": "db.c",
            "pairs": [{"child": "id", "parent": "id"}],
            "status": "failed",
            "cardinality": "N:M",
            "why": "parent key repeats",
        }
    ]
    assert relationship_id(measured_after[0]) == "db.a->db.c:id"

    diff = diff_versions(before, after, [], measured_after)
    by = {(d.kind, d.id): d for d in diff.differences}

    changed = by[("join", "db.a->db.b:id")]
    assert changed.how == "changed"
    assert changed.fields == {"cardinality": ("N:1", "1:1"), "coverage": (0.99, 0.95)}
    removed = by[("join", "db.a->db.c:id")]
    assert removed.how == "removed" and removed.measured == ("", "failed N:M: parent key repeats")
    assert by[("join", "db.d->db.b:id")].how == "added"
    assert by[("metric", "db.a.rows")].fields["aggregation"] == ("count", "count_distinct")
    assert {by[("metric", "db.a.gone")].how, by[("metric", "db.a.new")].how} == {
        "removed",
        "added",
    }
    assert by[("term", "고래")].fields == {"meaning": ("큰 손", "월 100만원 이상")}
    exclusion = by[("exclusion", "db.a.flag")]
    assert exclusion.how == "added"
    assert exclusion.fields["exclusion_scope"] == (None, "entity")
    lagged = by[("table", "db.a")]
    assert lagged.fields["partition_lag"][1]["paid_at"]["max_days"] == 1
    assert by[("table", "db.d")].how == "added"
    assert diff.counts["joins"] == (2, 2)

    text = "\n".join(render(diff))
    assert "knowledge v4 -> v5" in text
    assert "joins: +1 -1 ~1" in text
    assert "measured: - -> failed N:M: parent key repeats" in text
    assert 'cardinality: "N:1" -> "1:1"' in text
    assert 'exclusion_scope: "entity"' in text


def test_two_versions_that_hold_the_same_records_differ_in_nothing():
    same = snapshot(1, [table("a")], [], [metric("rows")])
    diff = diff_versions(same, same.model_copy(update={"version": 2}))
    assert diff.differences == []
    assert render(diff)[-1] == "no record differs"


def test_a_version_diff_counts_the_names_left_to_a_description():
    """A table or column the interpreting model left unnamed reads as its description (or
    nothing): the count is the promotion's check that a prompt edit did not empty them."""
    named = table("a").model_copy(update={"label": "매출", "description": "결제 한 건씩."})
    described = named.model_copy(update={"label": "결제 한 건씩."})
    unnamed_column = named.model_copy(
        update={"columns": [c.model_copy(update={"label": ""}) for c in named.columns]}
    )
    before = snapshot(4, [named], [], [])
    after = snapshot(5, [described], [], [])
    assert diff_versions(before, after).counts["unnamed"] == (2, 3)
    assert diff_versions(before, snapshot(5, [unnamed_column], [], [])).counts["unnamed"] == (
        2,
        2,
    )
    # A label that is a sentence names nothing either (labels.a_name), its description or not.
    sentence = named.model_copy(update={"label": "게임별 결제 거래를 한 건씩 담습니다."})
    assert diff_versions(before, snapshot(5, [sentence], [], [])).counts["unnamed"] == (2, 3)
