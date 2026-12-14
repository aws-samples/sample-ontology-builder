"""A join's coverage under a default filter's scope (knowledge/scope_coverage.py), and the
plan's paths avoiding a join that scope never meets (resolve_tables.join_path). Synthetic
tables only."""

from datetime import UTC, datetime

import duckdb
import pytest
import sqlglot

from core.analysis.athena import QueryFailed, QueryResult
from core.knowledge.model import (
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    TableKnowledge,
    TermKnowledge,
    TermRef,
)
from core.knowledge.scope_coverage import CARRIED, TIME_SPENT, measure_scope_coverage, scope_key
from core.query.plan import PlanRefusal
from core.query.plan.resolve_tables import join_path, with_scope_orphans

SCOPE = TermRef(table="d.member", column="org", values=["ours"])
KEY = scope_key(SCOPE)


def table(name, columns):
    return TableKnowledge(
        id=f"d.{name}",
        source_id="s",
        database="d",
        name=name,
        columns=[ColumnKnowledge(name=c, type="string") for c in columns],
    )


def join(child, parent, column, coverage=1.0, scope=None):
    return JoinKnowledge(
        id=f"d.{child}->d.{parent}:{column}",
        child_table=f"d.{child}",
        parent_table=f"d.{parent}",
        pairs=[(column, column)],
        cardinality="N:1",
        inner_safe=True,
        coverage=coverage,
        scope_coverage=scope or {},
    )


def snapshot(*joins, terms=()):
    names = sorted({n.split(".")[1] for j in joins for n in (j.child_table, j.parent_table)})
    columns = ["org", "team", "site", "region"]
    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[table(n, columns) for n in names],
        joins=list(joins),
        code_domains=[],
        concepts=[],
        metrics=[],
        terms=list(terms),
    )


OURS = TermKnowledge(
    term="우리 조직",
    meaning="우리 조직의 행",
    refers=[SCOPE],
    default_filter=True,
    source="test",
    added_by="u",
    added_at=datetime.now(UTC),
)


def engine():
    db = duckdb.connect()
    db.execute("CREATE SCHEMA d")
    db.execute("CREATE TABLE d.member (org VARCHAR, team VARCHAR, site VARCHAR)")
    # Their rows name teams the team table does not hold; the other org's all found.
    db.executemany(
        "INSERT INTO d.member VALUES (?, ?, ?)",
        [
            ("ours", "t9", "s1"),
            ("ours", "t8", "s1"),
            ("theirs", "t1", "s2"),
            ("theirs", "t2", "s2"),
        ],
    )
    db.execute("CREATE TABLE d.team (team VARCHAR, region VARCHAR)")
    # t3 is no member's team.
    db.executemany("INSERT INTO d.team VALUES (?, ?)", [("t1", "r1"), ("t2", "r2"), ("t3", "r3")])
    db.execute("CREATE TABLE d.site (site VARCHAR, region VARCHAR)")
    db.executemany("INSERT INTO d.site VALUES (?, ?)", [("s1", "r1"), ("s2", "r2")])
    sent = []

    def within(cap):
        def query(sql):
            sent.append(sql)
            result = db.execute(sqlglot.transpile(sql, read="trino", write="duckdb")[0])
            return QueryResult(
                [c[0] for c in result.description],
                [[None if v is None else str(v) for v in row] for row in result.fetchall()],
                100,
            )

        return query

    return within, sent


def test_each_join_out_of_a_default_filters_table_is_measured_under_its_scope():
    within, sent = engine()
    known = snapshot(join("member", "team", "team"), join("member", "site", "site"), terms=[OURS])
    measured, reads = measure_scope_coverage(known, [SCOPE], within, 10_000)
    by_id = {j.id: j.scope_coverage for j in measured.joins}
    assert by_id == {
        "d.member->d.team:team": {KEY: 0.0},
        "d.member->d.site:site": {KEY: 1.0},
    }
    assert [r.outcome for r in reads] == ["measured", "measured"] and len(sent) == 2
    # Asked again in a retried publish: nothing read again.
    done = {}
    measure_scope_coverage(known, [SCOPE], within, 10_000, done=done)
    measure_scope_coverage(known, [SCOPE], within, 10_000, done=done)
    assert len(sent) == 4


def test_a_join_not_measured_keeps_no_figure_for_the_scope():
    within, _ = engine()
    known = snapshot(join("member", "team", "team"), terms=[OURS])
    spent, reads = measure_scope_coverage(known, [SCOPE], within, 0)
    assert spent.joins[0].scope_coverage == {} and reads[0].outcome == "scope_coverage.over_budget"

    def failing(cap):
        def query(sql):
            raise QueryFailed("no")

        return query

    failed, reads = measure_scope_coverage(known, [SCOPE], failing, 10_000)
    assert failed.joins[0].scope_coverage == {} and reads[0].outcome == "scope_coverage.failed"
    nobody = TermRef(table="d.member", column="org", values=["none"])
    empty, reads = measure_scope_coverage(known, [nobody], within, 10_000)
    assert empty.joins[0].scope_coverage == {} and reads[0].outcome == "scope_coverage.empty"


# A scope held on a join's parent: the teams of a region, reached by members' rows or not.
def on_team(region):
    return TermRef(table="d.team", column="region", values=[region])


def test_a_join_into_a_default_filters_table_is_measured_on_the_scope_s_parent_rows():
    within, sent = engine()
    known = snapshot(join("member", "team", "team"))
    measured, reads = measure_scope_coverage(
        known, [on_team("r3"), on_team("r1"), on_team("r9")], within, 10_000
    )
    # No member's row holds a team of r3; every team of r1 is some member's; r9 has none.
    assert measured.joins[0].scope_coverage == {
        scope_key(on_team("r3")): 0.0,
        scope_key(on_team("r1")): 1.0,
    }
    assert [r.outcome for r in reads] == ["measured", "measured", "scope_coverage.empty"]
    assert all("LEFT JOIN c" in q for q in sent)
    # A retried publish asks nothing again, the parent side as the child's.
    done: dict = {}
    measure_scope_coverage(known, [on_team("r3")], within, 10_000, done=done)
    measure_scope_coverage(known, [on_team("r3")], within, 10_000, done=done)
    assert len(sent) == 4


def test_the_joins_out_of_a_scope_s_table_are_measured_before_those_into_one():
    within, _ = engine()
    known = snapshot(join("member", "team", "team"))
    left = iter([1.0, 0.0])
    _, reads = measure_scope_coverage(
        known, [on_team("r3"), SCOPE], within, 10_000, time_left=lambda: next(left)
    )
    assert [(r.scope, r.outcome) for r in reads] == [
        (KEY, "measured"),
        (scope_key(on_team("r3")), TIME_SPENT),
    ]


def test_a_chain_into_a_scope_no_child_row_reaches_is_refused_as_the_data_s():
    team_scope = on_team("r3")
    region = TermKnowledge(
        term="우리 권역",
        meaning="r3 권역의 팀",
        refers=[team_scope],
        default_filter=True,
        source="test",
        added_by="u",
        added_at=datetime.now(UTC),
    )
    known = snapshot(join("member", "team", "team", 1.0, {scope_key(team_scope): 0.0}))
    scoped = with_scope_orphans(known.model_copy(update={"terms": [region]}), [region.term])
    with pytest.raises(PlanRefusal) as refused:
        join_path(scoped, "d.member", "d.team")
    assert refused.value.code == "data.join_unmet_scope"


# member reaches region two ways: by its team, which its scope's rows never find, or by
# its site.
VIA_TEAM = [join("member", "team", "team", 0.9, {KEY: 0.0}), join("team", "region", "region")]
VIA_SITE = [join("member", "site", "site", 0.5), join("site", "region", "region")]


def ids(chain):
    return [j.id for j in chain]


def test_missing_scoped_data_cannot_choose_between_different_relationships():
    known = snapshot(*VIA_TEAM, *VIA_SITE, terms=[OURS])
    scoped = with_scope_orphans(known, [OURS.term])
    for view in (known, scoped):
        with pytest.raises(PlanRefusal) as refused:
            join_path(view, "d.member", "d.region")
        assert refused.value.code == "path.ambiguous"
    # Another term applied: nothing skipped.
    assert with_scope_orphans(known, ["다른 말"]) is known


def test_with_no_other_chain_the_orphan_one_is_refused_as_the_data_s_not_followed():
    known = with_scope_orphans(snapshot(*VIA_TEAM, terms=[OURS]), [OURS.term])
    with pytest.raises(PlanRefusal) as refused:
        join_path(known, "d.member", "d.region")
    assert refused.value.code == "data.join_unmet_scope"
    assert refused.value.params["joins"] == VIA_TEAM[0].id


def test_skipping_never_hides_an_ambiguity_among_the_chains_left():
    other = [join("member", "org", "org"), join("org", "region", "region")]
    weak = [j.model_copy(update={"coverage": 1.0}) for j in VIA_SITE]
    known = with_scope_orphans(snapshot(*VIA_TEAM, *weak, *other, terms=[OURS]), [OURS.term])
    with pytest.raises(PlanRefusal) as refused:
        join_path(known, "d.member", "d.region")
    assert refused.value.code == "path.ambiguous"


def test_a_default_scope_does_not_silently_change_the_breakdowns_relationship():
    from datetime import date

    from core.query.plan import compile_plan
    from core.query.spec import Condition, Dimension, Measure, QuerySpec

    known = snapshot(*VIA_TEAM, *VIA_SITE, terms=[OURS])
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="d.member", aggregation="count", label="n")],
        dimensions=[Dimension(table="d.region", column="region", label="권역")],
        filters=[Condition(table="d.member", column="org", op="=", value="ours")],
    )
    for reading in (spec, spec.model_copy(update={"defaulted": [OURS.term]})):
        with pytest.raises(PlanRefusal) as refused:
            compile_plan(known, reading, today_is=date(2026, 10, 1))
        assert refused.value.code == "path.ambiguous"


def test_a_join_past_the_publish_s_time_is_skipped_and_said_one_measured_before_kept():
    within, sent = engine()
    known = snapshot(join("member", "team", "team"), join("member", "site", "site"), terms=[OURS])
    done: dict = {}
    measure_scope_coverage(known, [SCOPE], within, 10_000, done=done)
    assert len(sent) == 2
    # A later round, the time spent: what was measured is kept, nothing read again.
    measured, reads = measure_scope_coverage(
        known, [SCOPE], within, 10_000, done=done, time_left=lambda: 0.0
    )
    assert len(sent) == 2 and [r.outcome for r in reads] == ["measured", "measured"]
    assert {j.id: j.scope_coverage for j in measured.joins}["d.member->d.site:site"] == {KEY: 1.0}
    # Not measured before: skipped, said, planned as before.
    skipped, reads = measure_scope_coverage(known, [SCOPE], within, 10_000, time_left=lambda: 0.0)
    assert len(sent) == 2 and [r.outcome for r in reads] == [TIME_SPENT, TIME_SPENT]
    assert all(j.scope_coverage == {} for j in skipped.joins)


def test_a_resumed_round_reads_within_what_the_rounds_before_it_left():
    """The publish's budget is one for all its rounds: what the rounds before billed
    (`done`) is taken off it, not started again each round."""
    known = snapshot(
        join("member", "team", "team"),
        join("member", "site", "site"),
        join("member", "region", "region"),
        terms=[OURS],
    )
    billed = []

    class Paused(Exception):
        """The round's invocation time is spent before its next read (RoundReads)."""

    def pausing_at(second):
        def within(cap):
            def query(sql):
                if len(billed) + 1 == second:
                    second_read.append(sql)
                    raise Paused
                billed.append(100)
                return QueryResult(["n", "f"], [["10", "5"]], 100)

            return query

        return within

    second_read: list[str] = []
    done: dict = {}
    with pytest.raises(Paused):
        measure_scope_coverage(known, [SCOPE], pausing_at(2), 150, done=done)
    assert len(done) == 1
    _, reads = measure_scope_coverage(known, [SCOPE], pausing_at(0), 150, done=done)
    # One round alone reads two (the second starting with 50 left); so do the two rounds.
    assert sum(billed) == 200
    assert [r.outcome for r in reads] == ["measured", "measured", "scope_coverage.over_budget"]


def test_a_join_not_measured_this_publish_keeps_the_figure_published_before():
    """Unmeasured this time (past the budget, the time, a failure), a join that is what it
    was keeps the figure it was published with; one changed, or measured empty, does not."""
    within, _ = engine()
    before = snapshot(join("member", "team", "team", scope={KEY: 0.0}), terms=[OURS])
    known = snapshot(join("member", "team", "team", coverage=0.9), terms=[OURS])

    spent, reads = measure_scope_coverage(known, [SCOPE], within, 0, previous=before)
    assert reads[0].outcome == "scope_coverage.over_budget"
    assert spent.joins[0].scope_coverage == {KEY: 0.0}
    late, _ = measure_scope_coverage(
        known, [SCOPE], within, 10_000, time_left=lambda: 0.0, previous=before
    )
    assert late.joins[0].scope_coverage == {KEY: 0.0}
    # Another join under the same id (its keys changed): nothing carried.
    other = known.model_copy(
        update={"joins": [known.joins[0].model_copy(update={"pairs": [("site", "team")]})]}
    )
    changed, _ = measure_scope_coverage(other, [SCOPE], within, 0, previous=before)
    assert changed.joins[0].scope_coverage == {}
    # Measured this time, empty: the scope holds no row now, no old figure stands for it.
    nobody = TermRef(table="d.member", column="org", values=["none"])
    was = snapshot(join("member", "team", "team", scope={scope_key(nobody): 1.0}), terms=[OURS])
    empty, reads = measure_scope_coverage(known, [nobody], within, 10_000, previous=was)
    assert reads[0].outcome == "scope_coverage.empty" and empty.joins[0].scope_coverage == {}


def test_a_figure_of_older_data_or_another_source_is_not_carried():
    """A 0 measured on 10-01's partition, carried unmeasured onto 10-02's, must not refuse
    the join (data.join_unmet_scope) that the new rows meet 10 of 10.
    Kept only when it is of the same read: the same partitions, the same source."""
    within, _ = engine()

    def dated(known, day, source="s"):
        tables = [
            t.model_copy(
                update={
                    "source_id": source,
                    "columns": [*t.columns, ColumnKnowledge(name="day", type="string",
                                                            partition_key=True)],
                    "latest_partition": {"day": day},
                }
            )
            for t in known.tables
        ]  # fmt: skip
        return known.model_copy(update={"tables": tables})

    before = dated(snapshot(join("member", "team", "team", scope={KEY: 0.0}), terms=[OURS]), "1001")
    same = dated(snapshot(join("member", "team", "team"), terms=[OURS]), "1001")
    kept, reads = measure_scope_coverage(same, [SCOPE], within, 0, previous=before)
    assert kept.joins[0].scope_coverage == {KEY: 0.0} and reads[0].reason == CARRIED
    newer = dated(snapshot(join("member", "team", "team"), terms=[OURS]), "1002")
    moved, reads = measure_scope_coverage(newer, [SCOPE], within, 0, previous=before)
    assert moved.joins[0].scope_coverage == {} and reads[0].reason == ""
    elsewhere = dated(snapshot(join("member", "team", "team"), terms=[OURS]), "1001", "s2")
    other, _ = measure_scope_coverage(elsewhere, [SCOPE], within, 0, previous=before)
    assert other.joins[0].scope_coverage == {}


def test_rare_matches_and_rare_orphans_keep_their_coverage():
    from core.query.join_contract import measured_coverage

    assert measured_coverage(0, 25_001) == 0.0
    assert measured_coverage(25_001, 25_001) == 1.0
    assert measured_coverage(0, 0) == 0.0
    assert measured_coverage(1, 3) == 0.3333
    assert measured_coverage(1, 25_001) == 1 / 25_001
    assert measured_coverage(25_000, 25_001) == 25_000 / 25_001
    assert measured_coverage(2**60 - 1, 2**60) < 1.0
