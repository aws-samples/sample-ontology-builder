"""Who a row is where its identifier holds its no-value marker by group (knowledge/
row_identity.py), measured from the marker's share of each group's rows and the other
identifier of the same thing being filled there; a person's word outlives a re-analysis."""

import sys
from pathlib import Path

import pytest

from knoria_core.analysis.athena import QueryResult, ScanStopped
from knoria_core.analysis.profile import ColumnProfile, TableProfile, ValueCount
from knoria_core.knowledge.edit import (
    EditError,
    RowIdentityAdd,
    RowIdentityRemove,
    recorded,
    replay,
)
from knoria_core.knowledge.model import ColumnKnowledge, Concept, RowIdentity, TableKnowledge
from knoria_core.knowledge.row_identity import (
    measure_row_identities,
    read_row_identities,
    row_identity_of,
    row_identity_query,
)

GAMES = ["A", "B", "C"]


def column(name, marker=None, partition=False):
    return ColumnKnowledge(
        name=name, type="string", role="identifier", proposed_no_value_marker=marker,
        partition_key=partition,
    )  # fmt: skip


SALES = TableKnowledge(
    id="dw.sales", source_id="s", database="dw", name="sales", role="event",
    columns=[
        column("base_dt", partition=True), column("game"), column("user_id", marker="_"),
        column("member_no"), column("amount"),
    ],
    temporal_partition_keys=["base_dt"], latest_partition={"base_dt": "2026-07-29"},
)  # fmt: skip


def profile(games=GAMES):
    def of(name, values):
        return ColumnProfile(
            name=name, type="string", non_null=100, distinct=len(values), values_complete=True,
            values=[ValueCount(value=v, count=1) for v in values],
        )  # fmt: skip

    many = [f"m{i}" for i in range(40)]
    return TableProfile(
        database="dw", table="sales", status="profiled",
        columns=[of("game", games), of("user_id", ["_", *many]), of("member_no", many)],
    )  # fmt: skip


def knowing(*tables):
    sys.path.insert(0, str(Path(__file__).parent))
    from test_query_semantics import snapshot

    person = Concept(
        name="user", label="유저", identifiers=["dw.sales.user_id", "dw.sales.member_no"]
    )
    return snapshot(list(tables or [SALES])).model_copy(update={"concepts": [person]})


def answer(rows):
    """The query's answer: grouping, group, rows, marker rows, those with member_no."""
    columns = ["grouping", "grp", "rows", "m:user_id", "f:user_id:member_no"]
    return QueryResult(columns, [[g, v, *map(str, n)] for g, v, *n in rows], 0)


def test_one_query_counts_the_marker_by_every_few_valued_column_and_the_other_id_with_it():
    sql = row_identity_query(knowing(), SALES, profile())
    assert sql is not None and sql.count("UNION ALL") == 0  # one grouping column: game
    assert 'count_if("user_id" = \'_\' AND "member_no" IS NOT NULL)' in sql
    assert "\"base_dt\" = '2026-07-29'" in sql
    # A column of few values is a group, never who a row is.
    assert row_identity_query(knowing(), SALES, profile(games=[])) is None


def test_the_marker_holding_a_group_with_the_other_id_filled_is_who_its_rows_are():
    groups, found = read_row_identities(
        answer([("game", "A", 500, 0, 0), ("game", "B", 400, 400, 400), ("game", "C", 300, 1, 1)])
    )
    assert groups == {"user_id": {"game": ["B"]}}
    assert found == [
        RowIdentity(column="user_id", marker="", instead="member_no", groups={"game": ["B"]})
    ]
    # The other id empty there too: the rows say no one, nothing is read instead.
    _, none = read_row_identities(answer([("game", "B", 400, 400, 10)]))
    assert none == []
    # A marker on a few rows of a group holds none.
    held, _ = read_row_identities(answer([("game", "B", 400, 300, 300)]))
    assert held == {}


def test_measured_within_the_budget_and_kept_on_the_table_its_marker_said():
    known = knowing()

    def within(cap):
        def query(sql):
            return answer([("game", "A", 500, 0, 0), ("game", "B", 400, 400, 400)])

        return query

    measured, reads = measure_row_identities(known, {SALES.id: profile()}, within, 10**9)
    [table] = measured.tables
    assert row_identity_of(table, "user_id") == RowIdentity(
        column="user_id", marker="_", instead="member_no", groups={"game": ["B"]}
    )
    assert next(c for c in table.columns if c.name == "user_id").no_value_groups == {"game": ["B"]}
    assert [r.outcome for r in reads] == ["measured"]

    def stopped(cap):
        def query(sql):
            raise ScanStopped("past its cap", 70)

        return query

    measured, reads = measure_row_identities(known, {SALES.id: profile()}, stopped, 10**9)
    assert measured.tables[0].row_identities == []
    assert [(r.outcome, r.scanned_bytes) for r in reads] == [("row_identity.failed", 70)]
    _, reads = measure_row_identities(known, {SALES.id: profile()}, within, 0)
    assert [r.outcome for r in reads] == ["row_identity.over_budget"]


def test_a_person_adds_or_removes_who_a_row_is_and_a_reanalysis_keeps_it():
    said = RowIdentityAdd(table="dw.sales", column="user_id", marker="0", instead="member_no")
    edited = recorded(knowing(), [said])
    fresh = knowing()  # measured nothing (a digit marker is not found)
    merged, skipped = replay(fresh.model_copy(update={"edits": edited.edits}))
    assert skipped == []
    assert row_identity_of(merged.table("dw.sales"), "user_id") == RowIdentity(
        column="user_id", marker="0", instead="member_no"
    )
    removed = recorded(merged, [RowIdentityRemove(table="dw.sales", column="user_id")])
    assert row_identity_of(removed.table("dw.sales"), "user_id") is None
    with pytest.raises(EditError):
        recorded(knowing(), [said.model_copy(update={"instead": "user_id"})])


def _sales_rows():
    """Games A and B know a payer by user id; game C leaves it '_' and says the member."""
    return {
        "dw.sales": [
            ("2026-07-29", "A", "u1", "m9", "10"), ("2026-07-29", "A", "u2", "m8", "10"),
            ("2026-07-29", "B", "u1", "m7", "10"),
            ("2026-07-29", "C", "_", "m1", "10"), ("2026-07-29", "C", "_", "m2", "10"),
            ("2026-07-29", "C", "_", "m2", "10"), ("2026-07-29", "C", "_", "u1", "10"),
        ]
    }  # fmt: skip


def _known_with_identity():
    measured = RowIdentity(
        column="user_id", marker="_", instead="member_no", groups={"game": ["C"]}
    )
    return knowing(SALES.model_copy(update={"row_identities": [measured]}))


@pytest.mark.parametrize("by_game", [False, True])
def test_phase_one_counts_who_each_row_is_never_the_placeholder_as_one(by_game):
    from test_query_semantics import _ran, loaded

    from knoria_core.query.compiler import compile_spec
    from knoria_core.query.spec import Dimension, Measure, QuerySpec

    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table="dw.sales", column="user_id", aggregation="count_distinct", label="payers"
            )
        ],
        dimensions=[Dimension(table="dw.sales", column="game", label="game")] if by_game else [],
    )  # fmt: skip
    known = _known_with_identity()
    rows = {tuple(r) for r in _ran(loaded(known, _sales_rows()), compile_spec(known, spec).sql)}
    # A: u1, u2; B: u1; C: m1, m2, and member u1 (another key space than user u1).
    assert rows == ({("A", 2), ("B", 1), ("C", 3)} if by_game else {(5,)})
    plain = knowing()
    rows = {tuple(r) for r in _ran(loaded(plain, _sales_rows()), compile_spec(plain, spec).sql)}
    assert rows == ({("A", 2), ("B", 1), ("C", 1)} if by_game else {(3,)})  # '_' as one


def test_a_published_metric_s_sql_counts_who_each_row_is():
    from knoria_core.knowledge.model import MetricKnowledge
    from knoria_core.knowledge.sql import metric_sql

    payers = MetricKnowledge(
        id="dw.sales.payers", name="payers", label="결제 유저 수", table="dw.sales",
        aggregation="count_distinct", target_column="user_id", time_column=None,
    )  # fmt: skip
    sql = metric_sql(_known_with_identity(), payers)
    assert "CASE WHEN user_id = '_' THEN 'member_no|'" in sql.replace('"', "")


def _phase_one(spec, known):
    from test_query_semantics import _ran, loaded

    from knoria_core.query.compiler import compile_spec

    return {tuple(r) for r in _ran(loaded(known, _sales_rows()), compile_spec(known, spec).sql)}


def test_phase_one_breaks_down_and_counts_over_who_each_row_is():
    from knoria_core.query.spec import Dimension, InnerQuery, Measure, QuerySpec

    by_user = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.sales", column="amount", aggregation="count", label="rows")],
        dimensions=[Dimension(table="dw.sales", column="user_id", label="who")],
    )
    assert _phase_one(by_user, _known_with_identity()) == {
        ("u1", 2), ("u2", 1), ("member_no|m1", 1), ("member_no|m2", 2), ("member_no|u1", 1),
    }  # fmt: skip
    # A question over each payer's own figure: the payers are five, not three.
    payers = QuerySpec(
        answerable=True,
        over=InnerQuery(
            measures=[Measure(table="dw.sales", column="amount", aggregation="count", label="n")],
            dimensions=[Dimension(table="dw.sales", column="user_id", label="who")],
        ),
        measures=[Measure(table="over", aggregation="count", label="payers")],
    )
    assert _phase_one(payers, _known_with_identity()) == {(5,)}
    assert _phase_one(payers, knowing()) == {(3,)}


def test_phase_one_ties_a_subject_s_rows_elsewhere_by_who_it_is():
    """Payments by the payers who refunded: the member who refunded, not every row of the
    placeholder."""
    from test_query_semantics import _ran, loaded

    from knoria_core.knowledge.model import SharedAxis
    from knoria_core.query.compiler import compile_spec
    from knoria_core.query.spec import Measure, QuerySpec, RowsIn

    measured = RowIdentity(column="user_id", marker="_", instead="member_no")
    refunds = SALES.model_copy(
        update={"id": "dw.refunds", "name": "refunds", "row_identities": [measured]}
    )
    shared = SharedAxis(
        id="s", table="dw.sales", column="user_id", other_table="dw.refunds",
        other_column="user_id", shared=3, overlap=1.0,
    )  # fmt: skip
    rows = {**_sales_rows(), "dw.refunds": [("2026-07-29", "C", "_", "m2", "5")]}
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.sales", column="amount", aggregation="count", label="rows")],
        rows_in=[RowsIn(table="dw.refunds")],
    )

    def asked(sales, refund):
        known = knowing(sales, refund).model_copy(update={"shared_domains": [shared]})
        return {tuple(r) for r in _ran(loaded(known, rows), compile_spec(known, spec).sql)}

    with_identity = _known_with_identity().table("dw.sales")
    assert asked(with_identity, refunds) == {(2,)}  # member m2's two payments
    plain = refunds.model_copy(update={"row_identities": []})
    assert asked(SALES, plain) == {(4,)}  # every placeholder row, one "subject"


def _planned(spec, known, rows=None):
    from datetime import date

    from test_query_semantics import _ran, loaded

    from knoria_core.query.plan import answer_rows, compile_plan

    compiled = compile_plan(known, spec, today_is=date(2026, 7, 30))
    own, _ = answer_rows(compiled, _ran(loaded(known, rows or _sales_rows()), compiled.sql))
    return {tuple(r) for r in own}


def test_the_plan_counts_breaks_down_and_counts_over_who_each_row_is():
    from knoria_core.query.spec import Dimension, InnerQuery, Measure, QuerySpec

    known = _known_with_identity()
    count = Measure(table="dw.sales", column="user_id", aggregation="count_distinct", label="p")
    by_game = QuerySpec(
        answerable=True, measures=[count],
        dimensions=[Dimension(table="dw.sales", column="game", label="game")],
    )  # fmt: skip
    assert _planned(by_game, known) == {("A", 2), ("B", 1), ("C", 3)}
    assert _planned(by_game, knowing()) == {("A", 2), ("B", 1), ("C", 1)}
    rows = Measure(table="dw.sales", column="amount", aggregation="count", label="rows")
    by_user = QuerySpec(
        answerable=True, measures=[rows],
        dimensions=[Dimension(table="dw.sales", column="user_id", label="who")],
    )  # fmt: skip
    assert _planned(by_user, known) == {
        ("u1", 2), ("u2", 1), ("member_no|m1", 1), ("member_no|m2", 2), ("member_no|u1", 1),
    }  # fmt: skip
    payers = QuerySpec(
        answerable=True,
        over=InnerQuery(
            measures=[rows], dimensions=[Dimension(table="dw.sales", column="user_id", label="w")]
        ),
        measures=[Measure(table="over", aggregation="count", label="payers")],
    )  # fmt: skip
    assert _planned(payers, known) == {(5,)}


def test_the_direct_catalog_says_who_a_column_s_rows_are_and_how_to_count_them():
    from knoria_core.query.direct import SYSTEM, catalog

    [table] = [t for t in catalog(_known_with_identity())["tables"] if t["table"] == "dw.sales"]
    [user] = [c for c in table["columns"] if c["name"] == "user_id"]
    assert user["who"] == "user_id, or member_no where user_id = '_'"
    assert "never the column alone" in SYSTEM
