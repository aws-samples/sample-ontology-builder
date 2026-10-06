"""Which code value a family member's rows are of, measured (knowledge/discriminator.py),
and a term or condition naming the value picking that member (query/alike_tables).
The rule at 95% (Wilson): the lower bound of a value's containment in a member is at
least 0.90 and above the next member's upper bound by 0.50. Synthetic knowledge."""

from datetime import UTC, datetime

import sqlglot

from knoria_core.analysis.athena import QueryResult
from knoria_core.knowledge.discriminator import (
    CONTAINED,
    Coded,
    coded_tables,
    containment_query,
    measure_scope_values,
    scope_values,
)
from knoria_core.knowledge.model import (
    ColumnKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    ScopeValue,
    TableKnowledge,
    TermKnowledge,
    TermRef,
)
from knoria_core.query.alike_tables import family_choice, family_gate
from knoria_core.query.firewall import guard_sql, source_columns
from knoria_core.query.spec import Condition, Measure, QuerySpec
from knoria_core.stats import wilson

GAMES = ("alpha", "bravo", "charlie")


def master(game: str) -> TableKnowledge:
    return TableKnowledge(
        id=f"dw.{game}_user_mst", source_id="s", database="dw", name=f"{game}_user_mst",
        role="snapshot", label=f"{game} 유저 마스터",
        columns=[
            ColumnKnowledge(name="day", type="string", role="time", partition_key=True),
            ColumnKnowledge(name="uid", type="string", role="identifier"),
            *(ColumnKnowledge(name=f"c{i}", type="string", role="other") for i in range(6)),
        ],
        temporal_partition_keys=["day"], latest_partition={"day": "2026-07-29"},
        key_columns=["day", "uid"], key_verified=True, partition_bytes=1,
    )  # fmt: skip


# Each partition 1 byte whole: a containment read's bound is the sales' DAYS partitions and
# each member's newest, 33 bytes.
SALES = TableKnowledge(
    id="dw.sales", source_id="s", database="dw", name="sales", role="event", label="결제",
    columns=[
        ColumnKnowledge(name="day", type="string", role="time", partition_key=True),
        ColumnKnowledge(name="uid", type="string", role="identifier"),
        ColumnKnowledge(name="game", type="string", role="code", values=["A", "B", "C"]),
        ColumnKnowledge(name="vendor", type="string", role="code", values=["ONE", "TWO"]),
        ColumnKnowledge(name="only", type="string", role="code", values=["X"]),
    ],
    temporal_partition_keys=["day"], latest_partition={"day": "2026-07-29"},
    partition_bytes=1,
)  # fmt: skip


def knowing(*terms: TermKnowledge, scoped: bool = False) -> KnowledgeSnapshot:
    tables = [master(g) for g in GAMES]
    if scoped:
        held = [
            ScopeValue(
                table="dw.sales",
                column="game",
                value=v,
                containment=1.0,
                margin=1.0,
                entities=500,
            )
            for v in ["A", "B", "C"]
        ]
        tables = [
            t.model_copy(update={"scope_values": [v]}) for t, v in zip(tables, held, strict=True)
        ]
    metrics = [
        MetricKnowledge(
            id=f"dw.{g}_user_mst.au",
            name="au",
            label="AU",
            table=f"dw.{g}_user_mst",
            aggregation="count",
            target_column=None,
            filters=[],
            time_column=None,
        )
        for g in GAMES
    ]
    return KnowledgeSnapshot(
        project_id="p", version=1, created_at=datetime.now(UTC), analysis_runs=[],
        tables=[*tables, SALES], joins=[], code_domains=[], concepts=[], metrics=metrics,
        terms=list(terms),
    )  # fmt: skip


def test_the_rule_reads_the_evidence_at_95_percent_not_a_share_alone():
    assert wilson(2, 2)[0] < 0.40 and wilson(51067, 51067)[0] > 0.999
    assert wilson(35, 35)[0] >= CONTAINED > wilson(34, 34)[0] - 0.01  # passes from about 35
    coded = Coded(SALES, "uid", ("game", "vendor"))
    matrix = {
        "dw.alpha_user_mst": {("game", "A"): (51067, 51067), ("game", "B"): (2, 2),
                              ("vendor", "ONE"): (60000, 20000)},
        "dw.bravo_user_mst": {("game", "A"): (51067, 0), ("game", "B"): (2, 0),
                              ("vendor", "ONE"): (60000, 20000)},
        "dw.charlie_user_mst": {("game", "A"): (51067, 0), ("game", "B"): (2, 0),
                                ("vendor", "ONE"): (60000, 20000)},
    }  # fmt: skip
    for member, found_c in (
        ("dw.alpha_user_mst", 0),
        ("dw.bravo_user_mst", 0),
        ("dw.charlie_user_mst", 900),
    ):
        matrix[member][("game", "C")] = (900, found_c)
    found = scope_values(matrix, coded)
    # A clean value is its member's; 2 of 2 is no evidence; a value every member holds a
    # third of (a vendor) has no margin.
    assert {m: (v.column, v.value) for m, v in found.items()} == {
        "dw.alpha_user_mst": ("game", "A"),
        "dw.charlie_user_mst": ("game", "C"),
    }
    # A value split between two members is no one's.
    split = {m: {("game", "A"): (1000, 500 if m != "dw.charlie_user_mst" else 0)} for m in matrix}
    assert scope_values(split, coded) == {}


def test_a_member_holding_two_values_gets_neither():
    coded = Coded(SALES, "uid", ("game",))
    matrix = {
        "dw.alpha_user_mst": {("game", "A"): (500, 500), ("game", "B"): (500, 500)},
        "dw.bravo_user_mst": {("game", "A"): (500, 0), ("game", "B"): (500, 0)},
    }
    assert scope_values(matrix, coded) == {}


MEMBERS = [f"dw.{g}_user_mst" for g in GAMES]


def answered(per_member, cost: int, members=MEMBERS) -> QueryResult:
    """One containment query's answer: per (column, value), its entities and each
    member's found, in the family's order (found_0, found_1, ...)."""
    pairs = sorted({pair for m in members for pair in per_member(m)})
    rows = [
        [c, v, str(per_member(members[0]).get((c, v), (0, 0))[0])]
        + [str(per_member(m).get((c, v), (0, 0))[1]) for m in members]
        for c, v in pairs
    ]
    found = [f"found_{i}" for i in range(len(members))]
    return QueryResult(["code_column", "code", "entities", *found], rows, cost)


def _own_game(member: str) -> dict[tuple[str, str], tuple[int, int]]:
    own = member.removeprefix("dw.")[0].upper()
    return {("game", v): (400, 400 if v == own else 0) for v in "ABC"}


def test_the_tables_across_a_family_and_the_query_it_is_measured_by():
    known = knowing()
    family = [t for t in known.tables if t.name.endswith("_user_mst")]
    [coded] = coded_tables(known, family)
    # A code of one value (`only`) is not a candidate; the members are not either.
    assert (coded.table.id, coded.entity, coded.codes) == ("dw.sales", "uid", ("game", "vendor"))
    sql = containment_query(family, coded)
    assert sql is not None
    tree = sqlglot.parse_one(sql, read="trino")
    names = [t.name for t in tree.find_all(sqlglot.exp.Table) if t.db]
    # The days of the table across the family once, each member's newest partition once.
    assert sorted(names) == ["alpha_user_mst", "bravo_user_mst", "charlie_user_mst", "sales"]
    assert "'2026-06-30' AND '2026-07-29'" in sql and "= '2026-07-29'" in sql
    # It passes the firewall the worker's source query runs it through.
    assert guard_sql(sql, source_columns(known, "s")) == {"dw.sales", *MEMBERS}
    # A member with no newest partition: no margin can be read, no query.
    unknown = family[1].model_copy(update={"latest_partition": {}})
    assert containment_query([family[0], unknown, family[2]], coded) is None


def test_measured_values_are_kept_on_the_members_and_a_failed_read_keeps_none():
    from knoria_core.analysis.athena import QueryFailed

    def query(sql: str) -> QueryResult:
        return answered(_own_game, 10)

    measured, reads = measure_scope_values(knowing(), lambda cap: query, 10**12)
    held = {t.id: [(v.column, v.value) for v in t.scope_values] for t in measured.tables}
    assert held["dw.alpha_user_mst"] == [("game", "A")] and held["dw.charlie_user_mst"] == [
        ("game", "C")
    ]
    assert [(r.outcome, r.members, r.coded) for r in reads] == [("measured", MEMBERS, "dw.sales")]
    # Its estimate kept beside what it scanned: several tables, no one table's sample.
    assert reads[0].estimate is not None and reads[0].estimate.table is None

    def failing(sql: str) -> QueryResult:
        raise QueryFailed("stopped")

    measured, reads = measure_scope_values(knowing(), lambda cap: failing, 10**12)
    assert all(not t.scope_values for t in measured.tables)
    assert [r.outcome for r in reads] == ["scope.failed"]


def test_the_reads_stay_within_the_budget_left_and_a_stopped_read_is_charged():
    from knoria_core.analysis.athena import ScanStopped

    caps: list[int] = []
    # Two tables across the family: the sales, then a second (its id after) of the game.
    second = CROSS.model_copy(update={"id": "dw.sales_x", "name": "sales_x"})
    known = knowing().model_copy(update={"tables": [*knowing().tables, second]})

    def within(cap: int):
        caps.append(cap)

        def query(sql: str) -> QueryResult:
            if '"sales_x"' in sql:
                raise ScanStopped("past its cap", 70)
            return answered(_own_game, 25)

        return query

    measured, reads = measure_scope_values(known, within, 100)
    # The sales scan 25; the second is read within the 75 left, stopped at 70 and charged.
    assert caps == [100, 75]
    assert [(r.outcome, r.bound_bytes, r.scanned_bytes) for r in reads] == [
        ("measured", 33, 25), ("scope.failed", 33, 70),
    ]  # fmt: skip
    assert [len(t.scope_values) for t in measured.tables[:3]] == [1, 1, 1]
    # 20: the sales scan 25 of it, and nothing is left for the second.
    _, reads = measure_scope_values(known, within, 20)
    assert [r.outcome for r in reads] == ["measured", "scope.over_budget"]

    measured, reads = measure_scope_values(knowing(), within, 0)
    assert {r.outcome for r in reads} == {"scope.over_budget"}
    assert all(not t.scope_values for t in measured.tables)


def test_a_partition_bound_far_past_the_budget_never_refuses_a_read():
    """A whole partition's bytes are every column's: a containment read takes two of them
    (on ORC nothing measures less, 2026-10-04: 1,616 GB bound on a 27 GB share). Each read
    runs within what is left, stopped past it if it must be, never refused on the bound:
    its bound is recorded beside it, noted when past what was left or not known."""
    huge = knowing()
    huge = huge.model_copy(
        update={"tables": [t.model_copy(update={"partition_bytes": 10**13}) for t in huge.tables]}
    )

    def within(cap: int):
        def query(sql: str) -> QueryResult:
            return answered(_own_game, 3)

        return query

    _, reads = measure_scope_values(huge, within, 100)
    assert {r.outcome for r in reads} == {"measured"} and sum(r.scanned_bytes for r in reads) <= 100
    assert [(r.bound_bytes, r.bound_note) for r in reads] == [(33 * 10**13, "scope.over_bound")]
    _, reads = measure_scope_values(knowing(), within, 100)
    assert [(r.bound_bytes, r.bound_note) for r in reads] == [(33, "")]
    unsized = huge.model_copy(
        update={"tables": [t.model_copy(update={"partition_bytes": None}) for t in huge.tables]}
    )
    _, reads = measure_scope_values(unsized, within, 100)
    assert [(r.outcome, r.bound_bytes, r.bound_note) for r in reads] == [
        ("measured", None, "scope.unbounded")
    ]


def _au(game: str, *conditions: Condition) -> QuerySpec:
    return QuerySpec(
        answerable=True, measures=[Measure(metric=f"dw.{game}_user_mst.au", label="AU")],
        filters=list(conditions),
    )  # fmt: skip


def test_a_term_or_a_condition_naming_a_measured_value_picks_its_member():
    word = TermKnowledge(
        term="별칭", meaning="한 게임",
        refers=[TermRef(table="dw.sales", column="game", values=["B"])],
        source="t", added_by="a", added_at=datetime.now(UTC),
    )  # fmt: skip
    known = knowing(word, scoped=True)
    spec, asked = family_choice(known, _au("alpha"), "별칭 AU 알려줘")
    assert asked is None and [m.metric for m in spec.measures] == ["dw.bravo_user_mst.au"]
    asked, _ = family_gate(known, "별칭 AU", {"dw.bravo_user_mst"})
    assert asked is None
    # Unmeasured, the same term picks nothing: asked back.
    _, asked = family_choice(knowing(word), _au("alpha"), "별칭 AU 알려줘")
    assert asked is not None
    # The question's own words win over a measured value.
    spec, asked = family_choice(known, _au("alpha"), "charlie 별칭 AU")
    assert asked is None and [m.metric for m in spec.measures] == ["dw.charlie_user_mst.au"]


def test_a_value_two_members_both_hold_has_no_margin_and_is_neither_s():
    """Players of one game in another's master too (an id across games): both hold the
    value whole, and the margin over the next member's upper bound is what refuses it."""
    coded = Coded(SALES, "uid", ("game",))
    both = {
        "dw.alpha_user_mst": {("game", "A"): (5000, 5000)},
        "dw.bravo_user_mst": {("game", "A"): (5000, 4990)},
        "dw.charlie_user_mst": {("game", "A"): (5000, 0)},
    }
    assert scope_values(both, coded) == {}


# The shape a warehouse showed: the game code an analysis called a dimension, and beside
# it a server code each game has several of and a payment method one game alone used.
CROSS = SALES.model_copy(
    update={
        "columns": [
            ColumnKnowledge(name="day", type="string", role="time", partition_key=True),
            ColumnKnowledge(name="uid", type="string", role="identifier"),
            ColumnKnowledge(name="game", type="string", role="dimension", values=["A", "B", "C"]),
            ColumnKnowledge(name="server", type="string", role="code",
                            values=["S1", "S2", "S3", "S4"]),
            ColumnKnowledge(name="method", type="string", role="code", values=["M1", "M2"]),
        ]
    }
)  # fmt: skip
OWN = {"dw.alpha_user_mst": ("A", "S1", "S2"), "dw.bravo_user_mst": ("B", "S3", "S4")}


def _crossed(member: str) -> dict[tuple[str, str], tuple[int, int]]:
    """A member's containment of each (column, value) of CROSS: its game's and servers'
    entities whole, alpha's alone the method M1, charlie's game too few to tell."""
    own = OWN.get(member, ())
    counts = {("game", v): (5000, 5000 if v in own else 0) for v in "AB"}
    counts[("game", "C")] = (2, 2 if member == "dw.charlie_user_mst" else 0)
    counts |= {("server", s): (2500, 2500 if s in own else 0) for s in ("S1", "S2", "S3", "S4")}
    counts[("method", "M1")] = (300, 300 if member == "dw.alpha_user_mst" else 0)
    counts[("method", "M2")] = (9000, 3000)
    return counts


def test_a_code_column_is_a_candidate_whatever_role_the_analysis_gave_it():
    known = knowing().model_copy(update={"tables": [*knowing().tables[:3], CROSS]})
    family = [t for t in known.tables if t.name.endswith("_user_mst")]
    [coded] = coded_tables(known, family)
    assert coded.codes == ("game", "server", "method")


def test_the_family_code_column_is_the_one_giving_most_members_one_value_each():
    """Each member's own servers and alpha's lone payment method are measured whole too:
    the column that is the family's code is the one that gives the most members exactly one
    value; a member holding several of a column (its servers) is told by none of them."""
    coded = Coded(CROSS, "uid", ("game", "server", "method"))
    matrix = {m: _crossed(m) for m in (t.id for t in knowing().tables[:3])}
    found = scope_values(matrix, coded)
    assert {m: (v.column, v.value) for m, v in found.items()} == {
        "dw.alpha_user_mst": ("game", "A"),
        "dw.bravo_user_mst": ("game", "B"),
    }
    # A column telling one member apart is no code across the family: a member's own
    # table holds every value of its columns, and gives no member a scope value.
    alone = {m: {("game", "A"): (500, 500 if m == "dw.alpha_user_mst" else 0)} for m in matrix}
    assert scope_values(alone, Coded(CROSS, "uid", ("game",))) == {}
    # Two columns telling as many members apart are no one code column: none, asked back.
    tied = {
        m: {**c, ("method", "M1"): (300, 300 if m == "dw.alpha_user_mst" else 0),
            ("method", "M2"): (300, 300 if m == "dw.bravo_user_mst" else 0)}
        for m, c in matrix.items()
    }  # fmt: skip
    assert scope_values(tied, coded) == {}


def test_a_term_naming_a_game_code_picks_its_member_measured_from_that_shape():
    """End to end: the term names the game code on the table across the family, and only
    that; measured, it picks the member the code's entities are held by."""
    word = TermKnowledge(
        term="별칭", meaning="한 게임",
        refers=[TermRef(table="dw.sales", column="game", values=["B"])],
        source="t", added_by="a", added_at=datetime.now(UTC),
    )  # fmt: skip
    known = knowing(word).model_copy(update={"tables": [*knowing().tables[:3], CROSS]})

    def query(sql: str) -> QueryResult:
        return answered(_crossed, 10)

    measured, _ = measure_scope_values(known, lambda cap: query, 10**12)
    spec, asked = family_choice(measured, _au("alpha"), "별칭 AU 알려줘")
    assert asked is None and [m.metric for m in spec.measures] == ["dw.bravo_user_mst.au"]


def _game_term(term: str, value: str) -> TermKnowledge:
    return TermKnowledge(
        term=term, meaning="한 게임",
        refers=[TermRef(table="dw.sales", column="game", values=[value])],
        source="t", added_by="a", added_at=datetime.now(UTC),
    )  # fmt: skip


def test_two_games_named_are_asked_back_never_one_picked():
    known = knowing(_game_term("별칭비", "B"), _game_term("별칭씨", "C"), scoped=True)
    spec, asked = family_choice(known, _au("alpha"), "별칭비 별칭씨 AU 알려줘")
    assert asked is not None and [m.metric for m in spec.measures] == ["dw.alpha_user_mst.au"]
    asked, _ = family_gate(known, "별칭비 별칭씨 AU", {"dw.bravo_user_mst"})
    assert asked is not None
    # Both members read on purpose: answered as asked, a figure per member.
    both = _au("bravo").model_copy(
        update={"measures": [*_au("bravo").measures, *_au("charlie").measures]}
    )
    spec, asked = family_choice(known, both, "별칭비 별칭씨 AU 알려줘")
    assert asked is None and spec == both


def test_a_term_whose_value_no_member_holds_is_asked_back():
    known = knowing(_game_term("다른게임", "Z"), scoped=True)
    _, asked = family_choice(known, _au("alpha"), "다른게임 AU 알려줘")
    assert asked is not None
    asked, _ = family_gate(known, "다른게임 AU", {"dw.alpha_user_mst"})
    assert asked is not None


def test_a_code_column_that_partitions_the_table_is_not_measured():
    """A code the table is partitioned by is listed from its partitions, never read from
    rows the way containment is counted: not a candidate, and a family whose only code it
    is stays unmeasured (asked back)."""
    parted = SALES.model_copy(
        update={
            "columns": [
                c.model_copy(update={"partition_key": True}) if c.name == "game" else c
                for c in SALES.columns
            ]
        }
    )
    known = knowing().model_copy(update={"tables": [*knowing().tables[:3], parted]})
    family = [t for t in known.tables if t.name.endswith("_user_mst")]
    [coded] = coded_tables(known, family)
    assert "game" not in coded.codes


def test_a_member_holding_another_game_s_rows_in_small_numbers_keeps_its_value():
    """A member's master holding a few players of another game (an id across games): a
    small share of the other's entities, or all of a value too few to be evidence (the
    Wilson bound: 2 of 2 is 0.34, about 35 of 35 passes), leaves its own value its own."""
    coded = Coded(SALES, "uid", ("game",))
    matrix = {
        "dw.alpha_user_mst": {("game", "A"): (5000, 5000), ("game", "B"): (4000, 120),
                              ("game", "C"): (20, 20)},
        "dw.bravo_user_mst": {("game", "A"): (5000, 40), ("game", "B"): (4000, 4000),
                              ("game", "C"): (20, 0)},
        "dw.charlie_user_mst": {("game", "A"): (5000, 0), ("game", "B"): (4000, 0),
                                ("game", "C"): (20, 0)},
    }  # fmt: skip
    found = scope_values(matrix, coded)
    assert {m: v.value for m, v in found.items()} == {
        "dw.alpha_user_mst": "A",
        "dw.bravo_user_mst": "B",
    }


def test_the_containment_reads_the_days_once_with_the_rows_a_query_per_member_gives():
    """One query for the family: the coded table's days read once (grouping sets, not a
    select per code column; one query, not one per member, each of which read them again).
    Its rows, on DuckDB, are those of a query per member over a select per code column,
    an entity two members hold counted once among the entities and for each."""
    import duckdb

    known = knowing()
    family = [t for t in known.tables if t.name.endswith("_user_mst")]
    [coded] = coded_tables(known, family)
    sql = containment_query(family, coded)
    assert sql is not None
    tree = sqlglot.parse_one(sql, read="trino")
    assert [t.name for t in tree.find_all(sqlglot.exp.Table)].count("sales") == 1
    db = duckdb.connect()
    db.execute("CREATE SCHEMA dw")
    db.execute(
        "CREATE TABLE dw.sales AS SELECT CASE WHEN i % 7 = 0 THEN '2026-05-01' ELSE '2026-07-01' "
        "END AS day, CASE WHEN i % 11 = 0 THEN NULL ELSE 'u' || (i % 40) END AS uid, "
        "CASE WHEN i % 6 = 0 THEN NULL ELSE ['A', 'B', 'C'][i % 3 + 1] END AS game, "
        "['ONE', 'TWO'][i % 2 + 1] AS vendor, 'X' AS only FROM range(500) t(i)"
    )
    # alpha and bravo share u20..u24; charlie holds none of the sales' entities.
    for name, first in (("alpha", 0), ("bravo", 20), ("charlie", 100)):
        db.execute(
            f"CREATE TABLE dw.{name}_user_mst AS SELECT CASE WHEN i % 2 = 0 THEN '2026-07-29' "
            f"ELSE '2026-07-28' END AS day, 'u' || (i // 2 + {first}) AS uid FROM range(50) t(i)"
        )
    union = " UNION ALL ".join(
        f"SELECT DISTINCT '{c}' AS code_column, CAST({c} AS VARCHAR) AS code, uid AS entity "
        f"FROM dw.sales WHERE day BETWEEN '2026-06-30' AND '2026-07-29' AND {c} IS NOT NULL "
        "AND uid IS NOT NULL"  # a row of no entity is no one's (a query per member counted it)
        for c in coded.codes
    )

    def per_member(member: TableKnowledge) -> dict[tuple[str, str], tuple[int, int]]:
        rows = db.execute(
            f"WITH g AS ({union}), m AS (SELECT DISTINCT uid AS entity FROM dw.{member.name} "
            "WHERE day = '2026-07-29') SELECT g.code_column, g.code, count(*), count(m.entity) "
            "FROM g LEFT JOIN m ON g.entity = m.entity GROUP BY 1, 2"
        ).fetchall()
        return {(c, v): (n, f) for c, v, n, f in rows}

    each = [per_member(m) for m in family]
    want = sorted((c, v, n, *(e[(c, v)][1] for e in each)) for (c, v), (n, _) in each[0].items())
    assert sorted(db.execute(sql).fetchall()) == want
    assert len(want) == 5 and any(row[3] and row[4] for row in want)  # shared entities read


def test_a_value_two_tables_across_the_family_tell_is_held_once_as_the_stronger_says():
    second = SALES.model_copy(update={"id": "dw.sales_x", "name": "sales_x"})
    known = knowing().model_copy(update={"tables": [*knowing().tables, second]})

    def within(cap: int):
        def query(sql: str) -> QueryResult:
            few = '"sales_x"' in sql  # the second tells the same games on fewer entities
            n = 60 if few else 400
            return answered(
                lambda m: {(c, v): (n, n if f else 0) for (c, v), (_, f) in _own_game(m).items()},
                5,
            )

        return query

    measured, reads = measure_scope_values(known, within, 10**12)
    assert [r.coded for r in reads] == ["dw.sales", "dw.sales_x"]
    for table in measured.tables[:3]:
        [value] = table.scope_values
        assert (value.table, value.entities) == ("dw.sales", 400)
