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
        column("base_dt", partition=True), column("segment"), column("account_ref", marker="-"),
        column("alt_ref"), column("amount"),
    ],
    temporal_partition_keys=["base_dt"], latest_partition={"base_dt": "2026-07-29"},
    partition_bytes=1000,
)  # fmt: skip


def profile(segments=GAMES):
    def of(name, values):
        return ColumnProfile(
            name=name, type="string", non_null=100, distinct=len(values), values_complete=True,
            values=[ValueCount(value=v, count=1) for v in values],
        )  # fmt: skip

    many = [f"m{i}" for i in range(40)]
    return TableProfile(
        database="dw", table="sales", status="profiled",
        columns=[of("segment", segments), of("account_ref", ["-", *many]), of("alt_ref", many)],
    )  # fmt: skip


def knowing(*tables):
    sys.path.insert(0, str(Path(__file__).parent))
    from test_query_semantics import snapshot

    person = Concept(
        name="account", label="계정", identifiers=["dw.sales.account_ref", "dw.sales.alt_ref"]
    )
    return snapshot(list(tables or [SALES])).model_copy(update={"concepts": [person]})


def answer(rows):
    """The query's answer: grouping, group, rows, marker rows, those with alt_ref."""
    columns = ["grouping", "grp", "rows", "m:account_ref", "f:account_ref:alt_ref"]
    return QueryResult(columns, [[g, v, *map(str, n)] for g, v, *n in rows], 0)


def test_one_query_counts_the_marker_by_every_few_valued_column_and_the_other_id_with_it():
    sql = row_identity_query(knowing(), SALES, profile())
    assert sql is not None and sql.count("UNION ALL") == 0  # one grouping column: game
    assert 'count_if("account_ref" = \'-\' AND "alt_ref" IS NOT NULL)' in sql
    assert "\"base_dt\" = '2026-07-29'" in sql
    # A column of few values is a group, never who a row is.
    assert row_identity_query(knowing(), SALES, profile(segments=[])) is None


def test_the_query_reads_the_partition_once_with_the_rows_a_select_per_grouping_gives():
    """Grouping sets, one scan: a select per grouping column joined by UNION ALL read the
    newest partition again for each (3-16 times the partition on a warehouse, 2026-10-04).
    Its rows, on DuckDB, are the union's, row for row."""
    import duckdb

    two = SALES.model_copy(update={"columns": [*SALES.columns, column("channel")]})
    prof = profile()
    prof = prof.model_copy(
        update={"columns": [*prof.columns, prof.columns[0].model_copy(update={"name": "channel"})]}
    )
    sql = row_identity_query(knowing(two), two, prof)
    assert sql is not None and "UNION" not in sql and sql.count("FROM") == 1
    db = duckdb.connect()
    db.execute("CREATE SCHEMA dw")
    db.execute(
        "CREATE TABLE dw.sales AS SELECT CASE WHEN i % 9 = 0 THEN '2026-07-28' ELSE '2026-07-29' "
        "END AS base_dt, ['A', 'B', 'C'][i % 3 + 1] AS segment, CASE WHEN i % 5 = 0 THEN NULL "
        "ELSE ['A', 'B'][i % 2 + 1] END AS channel, CASE WHEN i % 3 = 1 THEN '-' ELSE 'r' || i "
        "END AS account_ref, CASE WHEN i % 4 = 0 THEN NULL ELSE 'a' || i END AS alt_ref, "
        "i * 1.0 AS amount FROM range(600) t(i)"
    )
    counts = (
        "count(*) AS rows, count_if(account_ref = '-') AS m, "
        "count_if(account_ref = '-' AND alt_ref IS NOT NULL) AS f"
    )
    union = " UNION ALL ".join(
        f"SELECT '{g}', CAST({g} AS VARCHAR), {counts} FROM dw.sales "
        f"WHERE base_dt = '2026-07-29' GROUP BY 2"
        for g in ("segment", "channel")
    )
    assert sorted(db.execute(sql).fetchall(), key=repr) == sorted(
        db.execute(union).fetchall(), key=repr
    )


def test_the_marker_holding_a_group_with_the_other_id_filled_is_who_its_rows_are():
    groups, found = read_row_identities(
        answer(
            [
                ("segment", "A", 500, 0, 0),
                ("segment", "B", 400, 400, 400),
                ("segment", "C", 300, 1, 1),
            ]
        )
    )
    assert groups == {"account_ref": {"segment": ["B"]}}
    assert found == [
        RowIdentity(column="account_ref", marker="", instead="alt_ref", groups={"segment": ["B"]})
    ]
    # The other id empty there too: the rows say no one, nothing is read instead.
    _, none = read_row_identities(answer([("segment", "B", 400, 400, 10)]))
    assert none == []
    # A marker on a few rows of a group holds none.
    held, _ = read_row_identities(answer([("segment", "B", 400, 300, 300)]))
    assert held == {}


def test_measured_within_the_budget_and_kept_on_the_table_its_marker_said():
    known = knowing()

    def within(cap):
        def query(sql):
            return answer([("segment", "A", 500, 0, 0), ("segment", "B", 400, 400, 400)])

        return query

    measured, reads = measure_row_identities(known, {SALES.id: profile()}, within, 10**9)
    [table] = measured.tables
    assert row_identity_of(table, "account_ref") == RowIdentity(
        column="account_ref", marker="-", instead="alt_ref", groups={"segment": ["B"]}
    )
    assert next(c for c in table.columns if c.name == "account_ref").no_value_groups == {
        "segment": ["B"]
    }
    assert [r.outcome for r in reads] == ["measured"]
    # Its estimate kept beside what it scanned: one table, one SQL (scan_floor's sample).
    assert reads[0].estimate is not None and reads[0].estimate.table == SALES.id

    def stopped(cap):
        def query(sql):
            raise ScanStopped("past its cap", 70)

        return query

    measured, reads = measure_row_identities(known, {SALES.id: profile()}, stopped, 10**9)
    assert measured.tables[0].row_identities == []
    assert [(r.outcome, r.scanned_bytes) for r in reads] == [("row_identity.failed", 70)]
    _, reads = measure_row_identities(known, {SALES.id: profile()}, within, 0)
    assert [r.outcome for r in reads] == ["row_identity.over_budget"]


def test_a_read_starts_only_when_its_partition_fits_what_the_billed_reads_left():
    """Each read's bound is its newest partition whole (1000 bytes here). What each read
    was billed, answered or stopped, is taken off; one whose bound is then past what is
    left is not asked of the engine. A publish tried again charges what it read before."""
    other = SALES.model_copy(update={"id": "dw.refunds", "name": "refunds"})
    known = knowing(SALES, other)
    profiles = {SALES.id: profile(), other.id: profile()}
    asked: list[int] = []

    def within(cap):
        def query(sql):
            asked.append(cap)
            if '"refunds"' in sql:
                raise AssertionError("not started")
            raise ScanStopped("past its cap", 700)

        return query

    _, reads = measure_row_identities(known, profiles, within, 1500)
    # The first: 1000 fits 1500, stopped and billed 700; the second's 1000 is past the 800.
    assert [(r.table, r.outcome, r.bound_bytes, r.scanned_bytes) for r in reads] == [
        ("dw.sales", "row_identity.failed", 1000, 700),
        ("dw.refunds", "row_identity.over_budget", 1000, None),
    ]
    assert asked == [1500]
    # A publish tried again: the first is not read twice, and its 700 is still spent.
    done: dict = {}
    measure_row_identities(knowing(SALES), profiles, within, 1500, done)
    asked.clear()
    _, reads = measure_row_identities(known, profiles, within, 1500, done)
    assert [r.outcome for r in reads] == ["row_identity.failed", "row_identity.over_budget"]
    assert asked == []
    unsized = other.model_copy(update={"partition_bytes": None})
    _, reads = measure_row_identities(knowing(unsized), {other.id: profile()}, within, 10**9)
    assert [(r.outcome, r.bound_bytes) for r in reads] == [("row_identity.unbounded", None)]


def test_a_person_adds_or_removes_who_a_row_is_and_a_reanalysis_keeps_it():
    said = RowIdentityAdd(table="dw.sales", column="account_ref", marker="0", instead="alt_ref")
    edited = recorded(knowing(), [said])
    fresh = knowing()  # measured nothing (a digit marker is not found)
    merged, skipped = replay(fresh.model_copy(update={"edits": edited.edits}))
    assert skipped == []
    assert row_identity_of(merged.table("dw.sales"), "account_ref") == RowIdentity(
        column="account_ref", marker="0", instead="alt_ref"
    )
    removed = recorded(merged, [RowIdentityRemove(table="dw.sales", column="account_ref")])
    assert row_identity_of(removed.table("dw.sales"), "account_ref") is None
    with pytest.raises(EditError):
        recorded(knowing(), [said.model_copy(update={"instead": "account_ref"})])


def _sales_rows():
    """Segments A and B know a subject by its account reference; segment C leaves that
    '-' and says the other reference."""
    return {
        "dw.sales": [
            ("2026-07-29", "A", "u1", "m9", "10"), ("2026-07-29", "A", "u2", "m8", "10"),
            ("2026-07-29", "B", "u1", "m7", "10"),
            ("2026-07-29", "C", "-", "m1", "10"), ("2026-07-29", "C", "-", "m2", "10"),
            ("2026-07-29", "C", "-", "m2", "10"), ("2026-07-29", "C", "-", "u1", "10"),
        ]
    }  # fmt: skip


def _known_with_identity():
    measured = RowIdentity(
        column="account_ref", marker="-", instead="alt_ref", groups={"segment": ["C"]}
    )
    return knowing(SALES.model_copy(update={"row_identities": [measured]}))


@pytest.mark.parametrize("by_group", [False, True])
def test_phase_one_counts_who_each_row_is_never_the_placeholder_as_one(by_group):
    from test_query_semantics import _ran, loaded

    from knoria_core.query.compiler import compile_spec
    from knoria_core.query.spec import Dimension, Measure, QuerySpec

    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table="dw.sales",
                column="account_ref",
                aggregation="count_distinct",
                label="subjects",
            )
        ],
        dimensions=(
            [Dimension(table="dw.sales", column="segment", label="segment")] if by_group else []
        ),
    )  # fmt: skip
    known = _known_with_identity()
    rows = {tuple(r) for r in _ran(loaded(known, _sales_rows()), compile_spec(known, spec).sql)}
    # A: u1, u2; B: u1; C: m1, m2, and other u1 (another key space than user u1).
    assert rows == ({("A", 2), ("B", 1), ("C", 3)} if by_group else {(5,)})
    plain = knowing()
    rows = {tuple(r) for r in _ran(loaded(plain, _sales_rows()), compile_spec(plain, spec).sql)}
    assert rows == ({("A", 2), ("B", 1), ("C", 1)} if by_group else {(3,)})  # '-' as one


def test_a_published_metric_s_sql_counts_who_each_row_is():
    from knoria_core.knowledge.model import MetricKnowledge
    from knoria_core.knowledge.sql import metric_sql

    subjects = MetricKnowledge(
        id="dw.sales.subjects", name="subjects", label="대상 수", table="dw.sales",
        aggregation="count_distinct", target_column="account_ref", time_column=None,
    )  # fmt: skip
    sql = metric_sql(_known_with_identity(), subjects)
    assert "CASE WHEN account_ref = '-' THEN 'alt_ref|'" in sql.replace('"', "")


def _phase_one(spec, known):
    from test_query_semantics import _ran, loaded

    from knoria_core.query.compiler import compile_spec

    return {tuple(r) for r in _ran(loaded(known, _sales_rows()), compile_spec(known, spec).sql)}


def test_phase_one_breaks_down_and_counts_over_who_each_row_is():
    from knoria_core.query.spec import Dimension, InnerQuery, Measure, QuerySpec

    by_user = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.sales", column="amount", aggregation="count", label="rows")],
        dimensions=[Dimension(table="dw.sales", column="account_ref", label="who")],
    )
    assert _phase_one(by_user, _known_with_identity()) == {
        ("u1", "account_ref", 2), ("u2", "account_ref", 1), ("m1", "alt_ref", 1),
        ("m2", "alt_ref", 2), ("u1", "alt_ref", 1),
    }  # fmt: skip
    # A question over each subject's own figure: the subjects are five, not three.
    subjects = QuerySpec(
        answerable=True,
        over=InnerQuery(
            measures=[Measure(table="dw.sales", column="amount", aggregation="count", label="n")],
            dimensions=[Dimension(table="dw.sales", column="account_ref", label="who")],
        ),
        measures=[Measure(table="over", aggregation="count", label="subjects")],
    )
    assert _phase_one(subjects, _known_with_identity()) == {(5,)}
    assert _phase_one(subjects, knowing()) == {(3,)}


def test_phase_one_ties_a_subject_s_rows_elsewhere_by_who_it_is():
    """Rows by the subjects who returned: the other who returned, not every row of the
    placeholder."""
    from test_query_semantics import _ran, loaded

    from knoria_core.knowledge.model import SharedAxis
    from knoria_core.query.compiler import compile_spec
    from knoria_core.query.spec import Measure, QuerySpec, RowsIn

    measured = RowIdentity(column="account_ref", marker="-", instead="alt_ref")
    returns = SALES.model_copy(
        update={"id": "dw.returns", "name": "returns", "row_identities": [measured]}
    )
    shared = SharedAxis(
        id="s", table="dw.sales", column="account_ref", other_table="dw.returns",
        other_column="account_ref", shared=3, overlap=1.0,
    )  # fmt: skip
    rows = {**_sales_rows(), "dw.returns": [("2026-07-29", "C", "-", "m2", "5")]}
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.sales", column="amount", aggregation="count", label="rows")],
        rows_in=[RowsIn(table="dw.returns")],
    )

    def asked(sales, other):
        known = knowing(sales, other).model_copy(update={"shared_domains": [shared]})
        return {tuple(r) for r in _ran(loaded(known, rows), compile_spec(known, spec).sql)}

    with_identity = _known_with_identity().table("dw.sales")
    assert asked(with_identity, returns) == {(2,)}  # other m2's two rows
    plain = returns.model_copy(update={"row_identities": []})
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
    count = Measure(table="dw.sales", column="account_ref", aggregation="count_distinct", label="p")
    by_group = QuerySpec(
        answerable=True, measures=[count],
        dimensions=[Dimension(table="dw.sales", column="segment", label="segment")],
    )  # fmt: skip
    assert _planned(by_group, known) == {("A", 2), ("B", 1), ("C", 3)}
    assert _planned(by_group, knowing()) == {("A", 2), ("B", 1), ("C", 1)}
    rows = Measure(table="dw.sales", column="amount", aggregation="count", label="rows")
    by_user = QuerySpec(
        answerable=True, measures=[rows],
        dimensions=[Dimension(table="dw.sales", column="account_ref", label="who")],
    )  # fmt: skip
    assert _planned(by_user, known) == {
        ("u1", "account_ref", 2), ("u2", "account_ref", 1), ("m1", "alt_ref", 1),
        ("m2", "alt_ref", 2), ("u1", "alt_ref", 1),
    }  # fmt: skip
    subjects = QuerySpec(
        answerable=True,
        over=InnerQuery(
            measures=[rows],
            dimensions=[Dimension(table="dw.sales", column="account_ref", label="w")],
        ),
        measures=[Measure(table="over", aggregation="count", label="subjects")],
    )  # fmt: skip
    assert _planned(subjects, known) == {(5,)}


def test_the_direct_catalog_says_who_a_column_s_rows_are_and_how_to_count_them():
    from knoria_core.query.direct import SYSTEM, catalog

    [table] = [t for t in catalog(_known_with_identity())["tables"] if t["table"] == "dw.sales"]
    [user] = [c for c in table["columns"] if c["name"] == "account_ref"]
    assert user["who"] == "account_ref, or alt_ref where account_ref = '-'"
    assert "never the column alone" in SYSTEM


def _people():
    """Rows and returns, each N:1 to a user master keyed by the account reference, each knowing
    the other reference where the account reference is the placeholder."""
    from test_query_semantics import join, table

    from knoria_core.knowledge.model import ColumnKnowledge as Col

    users = table(
        "dw.users", [Col(name="account_ref", type="string", role="identifier")],
        role="dimension", key_columns=["account_ref"], key_verified=True,
    )  # fmt: skip
    measured = RowIdentity(column="account_ref", marker="-", instead="alt_ref")
    sales = SALES.model_copy(update={"row_identities": [measured]})
    returns = sales.model_copy(update={"id": "dw.returns", "name": "returns"})
    joins = [
        join("dw.sales", "dw.users", ("account_ref", "account_ref")),
        join("dw.returns", "dw.users", ("account_ref", "account_ref")),
    ]
    return knowing(sales, returns, users).model_copy(update={"joins": joins})


@pytest.mark.parametrize("compiler", ["phase1", "plan"])
def test_rows_of_the_subjects_who_returned_tie_by_who_each_row_is(compiler):
    from test_query_semantics import _ran, loaded

    from knoria_core.query.compiler import compile_spec
    from knoria_core.query.spec import Measure, QuerySpec, RowsIn

    rows = {
        **_sales_rows(),
        "dw.returns": [("2026-07-29", "C", "-", "m2", "5")],
        "dw.users": [("u1",), ("u2",), ("-",)],
    }
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table="dw.sales", aggregation="count", label="rows",
                rows_in=[RowsIn(table="dw.returns", within="ever")],
            )
        ],
    )  # fmt: skip
    known = _people()
    if compiler == "plan":
        assert _planned(spec, known, rows) == {(2,)}  # other m2's two rows
    else:
        assert {tuple(r) for r in _ran(loaded(known, rows), compile_spec(known, spec).sql)} == {
            (2,)
        }


@pytest.mark.parametrize("compiler", ["phase1", "plan"])
def test_a_numeric_identifier_with_a_numeric_marker_counts_and_breaks_down_typed(compiler):
    """I14: an account reference of numbers whose marker a person said (-1), the other
    reference text:
    the shown value is text, the marker compared as a number, on DuckDB's types."""
    from test_query_semantics import _ran, loaded

    from knoria_core.knowledge.model import ColumnKnowledge as Col
    from knoria_core.query.compiler import compile_spec
    from knoria_core.query.compiler.result import answer_rows
    from knoria_core.query.spec import Dimension, Measure, QuerySpec

    numbered = SALES.model_copy(
        update={
            "columns": [
                Col(name=c.name, type="bigint", role=c.role) if c.name == "account_ref" else c
                for c in SALES.columns
            ],
            "row_identities": [RowIdentity(column="account_ref", marker="-1", instead="alt_ref")],
        }
    )
    known = knowing(numbered)
    rows = {"dw.sales": [
        ("2026-07-29", "A", 7, "m9", "10"), ("2026-07-29", "C", -1, "m1", "10"),
        ("2026-07-29", "C", -1, "m1", "10"), ("2026-07-29", "C", -1, "7", "10"),
    ]}  # fmt: skip
    count = Measure(table="dw.sales", column="account_ref", aggregation="count_distinct", label="p")
    rows_ = Measure(table="dw.sales", aggregation="count", label="rows")
    by_user = QuerySpec(
        answerable=True, measures=[rows_],
        dimensions=[Dimension(table="dw.sales", column="account_ref", label="who")],
    )  # fmt: skip
    total = QuerySpec(answerable=True, measures=[count])
    if compiler == "plan":
        assert _planned(total, known, rows) == {(3,)}
        assert _planned(by_user, known, rows) == {
            ("7", "account_ref", 1),
            ("m1", "alt_ref", 2),
            ("7", "alt_ref", 1),
        }
        return
    for spec, expected in (
        (total, {(3,)}),
        (by_user, {("7", "account_ref", 1), ("m1", "alt_ref", 2), ("7", "alt_ref", 1)}),
    ):
        compiled = compile_spec(known, spec)
        own, _ = answer_rows(compiled, _ran(loaded(known, rows), compiled.sql))
        said = {tuple(str(v) for v in r) for r in own}
        assert said == {tuple(str(v) for v in r) for r in expected}


@pytest.mark.parametrize("compiler", ["phase1", "plan"])
def test_figures_of_two_tables_are_never_met_on_an_identifier_one_knows_another_for(compiler):
    """Met on the value alone, the rows' other m2 met the returns' user m2 (another
    person): the question is refused, on either compiler, never met so (79's review)."""
    from knoria_core.knowledge.model import SharedAxis
    from knoria_core.query.compiler import CompileError, compile_spec
    from knoria_core.query.plan import PlanRefusal
    from knoria_core.query.spec import Dimension, Measure, QuerySpec

    returns = SALES.model_copy(update={"id": "dw.returns", "name": "returns"})
    axis = SharedAxis(
        id="a", table="dw.sales", column="account_ref", other_table="dw.returns",
        other_column="account_ref", shared=2, overlap=1.0,
    )  # fmt: skip
    sales = _known_with_identity().table("dw.sales")
    known = knowing(sales, returns).model_copy(update={"shared_axes": [axis]})
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="dw.sales", aggregation="count", label="paid"),
            Measure(table="dw.returns", aggregation="count", label="returned"),
        ],
        dimensions=[Dimension(table="dw.sales", column="account_ref", label="who")],
    )
    if compiler == "phase1":
        with pytest.raises(CompileError, match=r"meet\.row_identity"):
            compile_spec(known, spec)
        return
    with pytest.raises(PlanRefusal):
        _planned(spec, known)


def _named_people():
    """A user master keyed by the account reference with its name, which says the other reference on
    the rows of the segments keyed so (its account reference their placeholder)."""
    from test_query_semantics import table

    from knoria_core.knowledge.model import ColumnKnowledge as Col

    people = table(
        "dw.people",
        [Col(name=c, type="string", role="identifier") for c in ("account_ref", "alt_ref", "nick")],
        role="dimension", key_columns=["account_ref", "alt_ref"], key_verified=True,
        names={"account_ref": "nick"},
        row_identities=[RowIdentity(column="account_ref", marker="-", instead="alt_ref")],
    )  # fmt: skip
    rows = {
        "dw.people": [("u1", "x", "one"), ("u2", "y", "two"), ("-", "m1", "?"), ("-", "m2", "?")]
    }
    return knowing(people), rows


@pytest.mark.parametrize("compiler", ["phase1", "plan"])
def test_a_name_of_one_identifier_is_empty_on_the_others_rows_and_said(compiler):
    from test_query_semantics import _ran, loaded

    from knoria_core.query.answer import _name_label
    from knoria_core.query.compiler import compile_spec
    from knoria_core.query.compiler.result import answer_rows
    from knoria_core.query.plan import answer_rows as plan_rows
    from knoria_core.query.plan import compile_plan
    from knoria_core.query.spec import Dimension, Measure, QuerySpec

    known, rows = _named_people()
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.people", aggregation="count", label="n")],
        dimensions=[Dimension(table="dw.people", column="account_ref", label="who")],
    )
    if compiler == "plan":
        from datetime import date

        compiled = compile_plan(known, spec, today_is=date(2026, 7, 30))
        own, _ = plan_rows(compiled, _ran(loaded(known, rows), compiled.sql))
        notes = [n.code for n in compiled.notes]
    else:
        compiled = compile_spec(known, spec)
        own, _ = answer_rows(compiled, _ran(loaded(known, rows), compiled.sql))
        notes = [n.code for n in compiled.notes]
    assert compiled.kind_columns == {"d0": "alt_ref"}
    assert {tuple(r) for r in own} == {
        ("u1", "account_ref", "one", 1), ("u2", "account_ref", "two", 1),
        ("m1", "alt_ref", None, 1), ("m2", "alt_ref", None, 1),
    }  # fmt: skip
    assert "groups.other_identifier" in notes
    assert _name_label("who") == "who 이름"


@pytest.mark.parametrize("compiler", ["phase1", "plan"])
def test_the_first_of_each_group_is_ranked_within_who_the_group_is(compiler):
    """The other reference equal to an account reference is another group: ranked apart
    (79's review)."""
    from knoria_core.query.spec import Dimension, Measure, QuerySpec, TopPerGroup

    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.sales", aggregation="count", label="rows")],
        dimensions=[
            Dimension(table="dw.sales", column="account_ref", label="who"),
            Dimension(table="dw.sales", column="segment", label="segment"),
        ],
        top_per_group=TopPerGroup(dimension=0, measure=0, n=1),
    )
    known = _known_with_identity()
    expected = {
        ("u1", "account_ref", "A", 1), ("u2", "account_ref", "A", 1), ("m1", "alt_ref", "C", 1),
        ("m2", "alt_ref", "C", 2), ("u1", "alt_ref", "C", 1),
    }  # fmt: skip
    got = _planned(spec, known) if compiler == "plan" else _phase_one(spec, known)
    # u1 as an account reference is one group (A or B, one kept), u1 as another reference another.
    assert len(got) == 5 and {r[:2] for r in got} == {r[:2] for r in expected}


def test_the_same_reads_give_the_same_identity_however_a_run_splits_the_concepts():
    """Measured on the knowledge as merged (the publish loop): a run that put the two ids
    in two concepts has them merged into the published one, which says they are of one
    thing, and the identity is read as before. Read on the run's own split, none is. The
    query is read once, whatever the publish tries (`done`)."""
    from knoria_core.knowledge.merge import replace_source

    published = knowing()
    [person] = published.concepts
    split = [
        person.model_copy(update={"name": "account_main", "identifiers": [person.identifiers[0]]}),
        person.model_copy(update={"name": "account_alt", "identifiers": [person.identifiers[1]]}),
    ]
    fresh = published.model_copy(update={"concepts": split, "version": 2})
    merged = replace_source(published, fresh, "s")
    asked: list[str] = []

    def within(cap):
        def query(sql):
            asked.append(sql)
            found = answer([("segment", "A", 500, 0, 0), ("segment", "B", 400, 400, 400)])
            if "f:account_ref:alt_ref" in sql:
                return found
            # The split run's query counts no other id beside the marker: none answered.
            return QueryResult(found.columns[:4], [r[:4] for r in found.rows], 0)

        return query

    done: dict = {}
    on_merged, _ = measure_row_identities(merged, {SALES.id: profile()}, within, 10**9, done)
    on_split, _ = measure_row_identities(fresh, {SALES.id: profile()}, within, 10**9)
    assert [i.instead for i in on_merged.tables[0].row_identities] == ["alt_ref"]
    assert on_split.tables[0].row_identities == []
    again, reads = measure_row_identities(merged, {SALES.id: profile()}, within, 10**9, done)
    assert again.tables[0].row_identities == on_merged.tables[0].row_identities
    assert len([sql for sql in asked if "alt_ref" in sql]) == 1  # the merged query, once
    assert [r.outcome for r in reads] == ["measured"]


def test_a_candidate_that_lost_a_person_s_edit_is_named_one_that_kept_it_is_not():
    """A re-analysis that drops a person's ruling in silence is not handed off: an edit
    the active version holds is shown in a candidate when applying it again changes
    nothing; a candidate without its effect has it named (edit.lost_edits)."""
    from knoria_core.knowledge.edit import lost_edits

    said = RowIdentityAdd(table="dw.sales", column="account_ref", marker="0", instead="alt_ref")
    active = recorded(knowing(), [said])
    kept, _ = replay(knowing().model_copy(update={"edits": active.edits}))
    assert lost_edits(active, kept) == []
    # The edits not replayed: the identity is gone, and the edit is named.
    assert lost_edits(active, knowing()) == [
        "row_identity.add dw.sales.account_ref: not in the candidate"
    ]
