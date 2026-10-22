"""A family confirmed to be one population in parts (knowledge/partitions.py, 정의 표
family.combined): measured, proposed, confirmed by a person, and read combined. Synthetic:
orders kept in two copies of one table, orders_kr and orders_jp, each region's customers'.

Hand computations (July, status CANCEL left out by the table's rule):
    orders_kr: k1 10.0 (7-01), k2 5.0 (7-02), k2 1.0 (7-29)     -> 16.0, 3 rows
    orders_jp: j1 20.0 (7-01), j2 2.0 (7-29)                     -> 22.0, 2 rows
    together: 38.0 over 5 rows (average 7.6), 4 customers; the newest partition
    (20260729): 1.0 + 2.0 = 3.0.
"""

import sys
from datetime import date
from pathlib import Path

import pytest

from core.analysis.athena import QueryFailed, QueryResult
from core.knowledge.edit import EditError, FamilyPartitioned, TermAdd, apply_change, replay
from core.knowledge.model import STORED, FamilyPartition, KnowledgeSnapshot, TermKnowledge, TermRef
from core.knowledge.partitions import (
    ENOUGH,
    confirmed,
    disjoint,
    identity_key,
    measure_partitions,
    overlap_query,
    partition_problems,
    read_overlap,
)
from core.query.alike_tables import alike_tables, family_choice, family_gate
from core.query.plan import PlanRefusal, answer_rows, compile_plan
from core.query.spec import ColumnRef, Dimension, Measure, Period, QuerySpec, RowsIn

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _plain, _ran, column, join, loaded, snapshot, table

T = date(2026, 9, 27)
KR, JP = "dw.orders_kr", "dw.orders_jp"
MEMBERS = [JP, KR]  # as table_families orders them
JULY = Period(
    start=date(2026, 7, 1), end=date(2026, 7, 31), column=ColumnRef(table=KR, column="ordered_on")
)


def orders(name: str, source_id: str = "s", **extra) -> object:
    return table(
        f"dw.{name}",
        [
            column("base_dt", "string", "time", partition_key=True),
            column("ordered_on", "date", "time"),
            column("user_id", "string", "identifier"),
            column("status", "string", "code", excludes_rows_when="CANCEL"),
            column("amt", "double", "measure"),
            # Five of its own: a partition key is no template's column (labels._shape).
            column("channel", "string", "dimension"),
        ],
        **{
            "temporal_partition_keys": ["base_dt"],
            "latest_partition": {"base_dt": "20260729"},
            "key_columns": ["base_dt", "user_id"],
            "key_verified": True,
            **extra,
        },
    ).model_copy(update={"source_id": source_id})


USERS = table(
    "dw.users",
    [
        column("user_id", "string", "identifier"),
        column("country", "string", "code"),
        column("signup_on", "date", "time"),
    ],
    role="dimension",
    key_columns=["user_id"],
    key_verified=True,
)
MEASURED = FamilyPartition(
    members=MEMBERS, key="user_id", held={JP: ENOUGH, KR: ENOUGH + 5}, shared=0, run="r1"
)


def knowing(kr=None, jp=None, joins=None, partitioned=(MEASURED,), terms=()) -> KnowledgeSnapshot:
    return snapshot(
        [kr or orders("orders_kr"), jp or orders("orders_jp"), USERS],
        joins
        if joins is not None
        else [
            join(KR, "dw.users", ("user_id", "user_id")),
            join(JP, "dw.users", ("user_id", "user_id")),
        ],
        partitioned_families=list(partitioned),
        terms=list(terms),
    )


ROWS = {
    KR: [
        ("20260701", date(2026, 7, 1), "k1", "OK", 10.0, "web"),
        ("20260702", date(2026, 7, 2), "k2", "OK", 5.0, "web"),
        ("20260702", date(2026, 7, 2), "k1", "CANCEL", 100.0, "web"),
        ("20260729", date(2026, 7, 29), "k2", None, 1.0, "web"),
    ],
    JP: [
        ("20260701", date(2026, 7, 1), "j1", "OK", 20.0, "web"),
        ("20260729", date(2026, 7, 29), "j2", "OK", 2.0, "web"),
        ("20260630", date(2026, 6, 30), "j1", "OK", 40.0, "web"),
    ],
    "dw.users": [
        (u, c, date(2026, 6, 1))
        for u, c in (("k1", "KR"), ("k2", "KR"), ("j1", "JP"), ("j2", "JP"))
    ],
}


def spec(*measures, combined=(KR,), **fields) -> QuerySpec:
    return QuerySpec(answerable=True, measures=list(measures), combined=list(combined), **fields)


def amount(table_id=KR, aggregation="sum", column_name="amt") -> Measure:
    return Measure(table=table_id, aggregation=aggregation, column=column_name, label="n")


def _rule_dropped() -> object:
    """orders_jp whose status leaves no row out: not orders_kr's shape."""
    other = orders("orders_jp")
    other.columns[3] = other.columns[3].model_copy(update={"excludes_rows_when": None})
    return other


def combined_refused() -> list[tuple[QuerySpec, KnowledgeSnapshot]]:
    """A spec and knowledge making each of family.combined's refusals (test_plan_check)."""
    newest_apart = orders("orders_jp", latest_partition={"base_dt": "20260728"})
    return [
        (spec(amount()), knowing(partitioned=())),
        (spec(amount()), knowing(jp=_rule_dropped())),
        (
            spec(amount(), dimensions=[Dimension(table="dw.users", column="country", label="c")]),
            knowing(joins=[join(KR, "dw.users", ("user_id", "user_id"))]),
        ),
        (spec(amount()), knowing(jp=newest_apart)),
    ]


def answered(question: QuerySpec, known=None, rows=ROWS):
    known = known or knowing()
    compiled = compile_plan(known, question, today_is=T)
    ran = [list(r) for r in _ran(loaded(known, rows), compiled.sql)]
    own, _ = answer_rows(compiled, ran)
    return compiled, sorted(tuple(_plain(v) for v in r) for r in own)


def refused(question: QuerySpec, known=None) -> PlanRefusal:
    with pytest.raises(PlanRefusal) as error:
        compile_plan(known or knowing(), question, today_is=T)
    return error.value


# --- answering: the rows together --------------------------------------------------------


def test_a_family_read_combined_counts_every_member_s_rows_as_one_table_s():
    by_country = Dimension(table="dw.users", column="country", label="국가")
    compiled, rows = answered(spec(amount(), dimensions=[by_country], period=JULY))
    assert rows == [("JP", 22.0), ("KR", 16.0)]
    assert compiled.reads == {KR, JP, "dw.users"}
    [said] = [n for n in compiled.notes if n.code == "table.combined"]
    assert said.params["n"] == 2 and said.params["tables"] == "orders_kr, orders_jp"
    _, [(total,)] = answered(spec(amount(), period=JULY))
    assert total == 38.0
    _, [(customers,)] = answered(
        spec(amount(aggregation="count_distinct", column_name="user_id"), period=JULY)
    )
    assert customers == 4
    _, [(average,)] = answered(spec(amount(aggregation="avg"), period=JULY))
    assert average == pytest.approx(38.0 / 5)
    # No period: the newest partition, every member's (each branch reads that one only).
    compiled, [(newest,)] = answered(spec(amount()))
    assert newest == 3.0
    assert compiled.sql.count("\"base_dt\" = '20260729'") >= 2


def test_a_member_named_alone_is_read_alone_and_a_condition_reads_the_rows_together():
    _, [(kr,)] = answered(spec(amount(), combined=(), period=JULY))
    assert kr == 16.0
    jp_period = JULY.model_copy(update={"column": ColumnRef(table=JP, column="ordered_on")})
    _, [(jp,)] = answered(spec(amount(JP), combined=(), period=jp_period))
    assert jp == 22.0
    from core.query.spec import Condition

    customer = Condition(table=KR, column="user_id", op="=", value="j1")
    _, [(j1,)] = answered(spec(amount(), filters=[customer], period=JULY))
    assert j1 == 20.0  # a JP customer, through the KR member asked combined


def test_rows_elsewhere_of_a_family_read_combined_are_its_members_rows_together():
    """A rows_in on the combined table reads its other rows together too."""
    had = RowsIn(table=KR, present=True, within="ever")
    users = Measure(table="dw.users", aggregation="count", label="n")
    _, [(n,)] = answered(spec(users, rows_in=[had]))
    assert n == 4


def test_a_date_picked_among_a_family_s_rows_is_picked_among_them_all_and_checked_so():
    """정의 표 point.pick over the rows together: each customer's first order, from their
    signup (6-01): k1 7-01 (30 days; the cancelled order is none), k2 7-02 (31), j1 6-30
    (29), j2 7-29 (58), averaged: 37. Read from orders_kr alone: k1 and k2 only, 30.5."""
    from core.query.spec import Between, DatePoint

    between = Between(
        start=DatePoint(table="dw.users", column="signup_on"),
        end=DatePoint(table=KR, column="ordered_on", pick="earliest"),
    )
    first = Measure(table="dw.users", aggregation="avg", label="첫 주문까지", between=between)
    compiled, [(days,)] = answered(spec(first))
    assert days == 37.0
    [point] = compiled.points
    assert point.sql.count("UNION ALL") == 1
    assert [tuple(r) for r in _ran(loaded(knowing(), ROWS), point.sql)] == [(1,)]
    _, [(alone,)] = answered(spec(first, combined=()))
    assert alone == 30.5


def test_members_whose_newest_partitions_differ_are_refused_their_newest_and_said_otherwise():
    known = knowing(jp=orders("orders_jp", latest_partition={"base_dt": "20260728"}))
    assert refused(spec(amount()), known).code == "family.newest_differs"
    compiled, [(total,)] = answered(spec(amount(), period=JULY), known)
    assert total == 38.0
    [days] = [n for n in compiled.notes if n.code == "table.combined_days"]
    assert days.params["days"] == "orders_kr 2026-07-29, orders_jp 2026-07-28"


def test_a_family_not_confirmed_or_of_members_read_otherwise_is_not_read_combined():
    assert refused(spec(amount()), knowing(partitioned=())).code == "family.not_partitioned"
    # A rule one member's column holds and the other's does not: not one table's rows.
    other = orders("orders_jp")
    other.columns[3] = other.columns[3].model_copy(update={"excludes_rows_when": None})
    assert refused(spec(amount()), knowing(jp=other)).code == "family.columns_differ"
    # A member joined to a parent the other is not.
    lone = knowing(joins=[join(KR, "dw.users", ("user_id", "user_id"))])
    compile_plan(lone, spec(amount()), today_is=T)  # the unused join does not matter
    error = refused(
        spec(
            amount(),
            dimensions=[
                Dimension(table="dw.users", column="country", label="country"),
            ],
        ),
        lone,
    )
    assert error.code == "family.joins_differ" and error.params["parent"] == "dw.users"
    # Two members of one family asked combined at once.
    assert refused(spec(amount(), combined=(KR, JP))).code == "plan.unplanned"
    # A member read besides the combined one, or as the parent of a join.
    beside = spec(amount(), amount(JP), period=JULY)
    assert refused(beside).code == "plan.unplanned"


def test_a_combined_table_reached_as_a_join_s_parent_is_not_planned():
    """A fact table joined to a family of masters: the masters' rows together as a parent
    are no table measured one row per key: not planned."""
    masters = [
        table(
            f"dw.users_{r}",
            [column(f"c{i}", "string", "other") for i in range(4)]
            + [column("user_id", "string", "identifier")],
            role="dimension",
            key_columns=["user_id"],
            key_verified=True,
        )
        for r in ("kr", "jp")
    ]
    sales = table(
        "dw.sales",
        [column("user_id", "string", "identifier"), column("amt", "double", "measure")],
    )
    known = snapshot(
        [*masters, sales],
        [join("dw.sales", "dw.users_kr", ("user_id", "user_id"))],
        partitioned_families=[
            MEASURED.model_copy(update={"members": ["dw.users_jp", "dw.users_kr"]})
        ],
    )
    by = Dimension(table="dw.users_kr", column="c0", label="c")
    asked = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.sales", aggregation="sum", column="amt", label="n")],
        dimensions=[by],
        combined=["dw.users_kr"],
    )
    assert refused(asked, known).code == "plan.unplanned"


# --- the choice: never asked which part ------------------------------------------------


def test_a_question_naming_no_member_of_a_confirmed_family_reads_them_all_never_asked():
    asked = spec(amount(), combined=(), period=JULY)
    moved, clarification = family_choice(knowing(), asked, "7월 주문 금액")
    assert clarification is None and moved.combined == [KR]
    # Said by the plan, not as a table alike.
    assert alike_tables(knowing(), moved, "7월 주문 금액") == []
    # A member named: that one, read alone.
    named, clarification = family_choice(knowing(), asked, "7월 jp 주문 금액")
    assert clarification is None and named.combined == []
    assert named.measures[0].table == JP


def test_a_family_measured_to_share_keys_or_only_proposed_is_asked_back_as_before():
    asked = spec(amount(), combined=(), period=JULY)
    # Not confirmed (a proposal waiting for review is no confirmation).
    _, clarification = family_choice(knowing(partitioned=()), asked, "7월 주문 금액")
    assert clarification is not None and clarification.kind == "choice"
    # A family that grew since it was confirmed is another family: asked as before.
    grown = knowing(
        partitioned=(MEASURED.model_copy(update={"members": [JP, KR, "dw.orders_us"]}),)
    )
    assert confirmed(grown) == {}
    _, clarification = family_choice(grown, asked, "7월 주문 금액")
    assert clarification is not None


def test_the_gate_reads_the_rows_together_as_asked_and_refuses_one_part_never_asks():
    asked, said = family_gate(knowing(), "7월 주문 금액", {KR, JP, "dw.users"})
    assert asked is None and said is None
    asked, said = family_gate(knowing(), "7월 주문 금액", {KR})
    assert asked is None and said is not None and said.code == "table.partition_part"
    assert said.params == {"table": "orders_kr", "others": "orders_jp"}
    # A member the question names is its choice.
    assert family_gate(knowing(), "7월 kr 주문 금액", {KR}) == (None, None)
    # Not confirmed: asked back, as before.
    asked, _ = family_gate(knowing(partitioned=()), "7월 주문 금액", {KR})
    assert asked is not None


def test_through_the_answer_a_later_path_reading_one_part_is_refused_not_asked():
    from test_query import FakeModel

    from core.query.answer import answer
    from core.query.path import Path as AnswerPath
    from core.query.path import PathAnswer

    cannot = {"answerable": False, "unsupported": "재집계", "reason": "표현 못 함"}

    def through(sql: str):
        later = AnswerPath(
            engine="direct",
            run=lambda q, s, p: PathAnswer(status="answered", sql=sql, columns=["n"], rows=[["7"]]),
        )
        return answer(
            "7월 주문 금액", knowing(), client=FakeModel(cannot), model_id="m",
            run_sql=lambda *a: QueryResult(["n"], [["7"]], 0), today=date(2026, 7, 30),
            later=[later],
        )  # fmt: skip

    part = through('SELECT sum("amt") AS "n" FROM "dw"."orders_kr"')
    assert part.status == "not_answerable" and part.rows == [] and part.sql == ""
    assert part.fallthrough[-1].kind == "family.partial"
    both = 'SELECT sum("amt") AS "n" FROM (SELECT "amt" FROM "dw"."orders_kr" UNION ALL '
    both += 'SELECT "amt" FROM "dw"."orders_jp")'
    assert through(both).status == "answered"


def test_a_default_filter_s_value_one_part_holds_is_counted_over_the_parts_together():
    """Eval J 2026-10-21: the default filter's customer is held by one region's copy only;
    the value probe picked that member, and the gate refused it as one part. The family
    read combined, the condition on every member's rows, is the figure (k2's in the
    newest partition: 1.0, orders_kr's only)."""
    from datetime import UTC, datetime

    from test_query import FakeModel

    from core.query.answer import answer
    from core.query.spec import Condition

    ours = TermKnowledge(
        term="우리 회사", meaning="이 프로젝트를 쓰는 고객", default_filter=True,
        refers=[TermRef(table=t, column="user_id", values=["k2"]) for t in (KR, JP)],
        source="test", added_by="tester", added_at=datetime(2026, 10, 21, tzinfo=UTC),
    )  # fmt: skip

    def whole(name, users):  # read whole by the profile: its users known (value_probe)
        read = orders(name, rows=len(ROWS[f"dw.{name}"]))
        read.columns[2] = read.columns[2].model_copy(update={"values": users})
        return read

    known = knowing(kr=whole("orders_kr", ["k1", "k2"]), jp=whole("orders_jp", ["j1", "j2"]))
    known = known.model_copy(update={"terms": [ours]})
    from core.query.value_probe import one_holder

    assert one_holder(known, MEMBERS, [], "주문 금액", None) == (KR, "user_id", "k2")
    db = loaded(known, ROWS)

    def run_sql(table_id, sql, *checked):
        found = _ran(db, sql)
        return QueryResult([f"c{i}" for i in range(len(found[0]) if found else 1)], found, 0)

    for read in (JP, KR):  # the member without the value, and the one holding it
        written = spec(amount(read), combined=()).model_dump(
            mode="json", exclude={"defaulted", "combined"}
        )
        given = answer(
            "주문 금액", known, client=FakeModel(written), model_id="m",
            run_sql=run_sql, today=date(2026, 7, 30),
        )  # fmt: skip
        assert given.status == "answered", given.message
        assert given.spec.combined == [read] and given.spec.defaulted == ["우리 회사"]
        assert Condition(table=read, column="user_id", op="=", value="k2") in given.spec.filters
        assert "orders_kr" in given.sql and "orders_jp" in given.sql
        assert [[_plain(v) for v in r] for r in given.rows] == [[1.0]]
        assert "family.partial" not in [f.kind for f in given.fallthrough]
    # A member the question names is read alone, its term over both no pick of the other.
    jc = TermKnowledge(
        term="orders", meaning="주문", refers=[TermRef(table=KR), TermRef(table=JP)],
        source="test", added_by="tester", added_at=datetime(2026, 10, 21, tzinfo=UTC),
    )  # fmt: skip
    both = knowing(terms=[jc])
    assert family_gate(both, "7월 jp orders 금액", {JP}) == (None, None)
    named, asked = family_choice(both, spec(amount(), combined=()), "7월 jp orders 금액")
    assert asked is None and named.combined == [] and named.measures[0].table == JP


# --- the knowledge: a person's confirmation of a measurement ---------------------------


def test_a_confirmation_is_kept_with_its_measurement_and_undone_by_a_person():
    plain = knowing(partitioned=())
    done = apply_change(plain, FamilyPartitioned(members=[KR, JP], measured=MEASURED))
    assert done.partitioned_families == [MEASURED] and set(confirmed(done)) == {KR, JP}
    # Additive: no schema floor raised, so the release before reads it (and keeps it).
    assert done.schema_version == plain.schema_version
    stored = KnowledgeSnapshot.model_validate_json(done.model_dump_json(), context=STORED)
    assert stored.partitioned_families == [MEASURED]
    undone = apply_change(done, FamilyPartitioned(members=[JP, KR], partitioned=False))
    assert undone.partitioned_families == []
    with pytest.raises(EditError, match="확인된 묶음이 아닙니다"):
        apply_change(undone, FamilyPartitioned(members=[JP, KR], partitioned=False))


@pytest.mark.parametrize(
    ("members", "measured", "code"),
    [
        ([KR], MEASURED, "family.partition_not_family"),
        ([KR, "dw.users"], MEASURED, "family.partition_not_family"),
        ([KR, JP], None, "family.partition_unmeasured"),
        ([KR, JP], MEASURED.model_copy(update={"shared": 1}), "family.partition_unmeasured"),
        (
            [KR, JP],
            MEASURED.model_copy(update={"held": {KR: 40, JP: ENOUGH - 1}}),
            "family.partition_unmeasured",
        ),
        (
            [KR, JP],
            MEASURED.model_copy(update={"members": [KR, "dw.users"]}),
            "family.partition_unmeasured",
        ),
    ],
)
def test_a_confirmation_needs_the_whole_family_measured_disjoint_among_enough_keys(
    members, measured, code
):
    plain = knowing(partitioned=())
    with pytest.raises(EditError, match=rf"\[{code}\]"):
        apply_change(
            plain,
            FamilyPartitioned.model_construct(
                kind="family.partitioned", members=members, partitioned=True, measured=measured
            ),
        )


def test_members_of_two_shapes_or_a_family_s_default_cannot_be_confirmed_and_the_reverse():
    other = orders("orders_jp")
    other.columns[3] = other.columns[3].model_copy(update={"excludes_rows_when": None})
    problems = partition_problems(knowing(jp=other, partitioned=()), [KR, JP], MEASURED)
    assert [p.split("]")[0] for p in problems] == ["[family.partition_columns_differ"]
    elsewhere = orders("orders_jp", source_id="s2")
    problems = partition_problems(knowing(jp=elsewhere, partitioned=()), [KR, JP], MEASURED)
    assert [p.split("]")[0] for p in problems] == ["[family.partition_sources"]
    from datetime import UTC, datetime

    default = TermKnowledge(
        term="기본 지역", meaning="지역을 말하지 않으면 KR", refers=[TermRef(table=KR)],
        source="t", added_by="a", added_at=datetime.now(UTC), default_scope=True,
    )  # fmt: skip
    with pytest.raises(EditError, match=r"\[family.partition_default_scope\]"):
        apply_change(
            knowing(partitioned=(), terms=[default]),
            FamilyPartitioned(members=MEMBERS, measured=MEASURED),
        )
    with pytest.raises(EditError, match=r"\[term.default_scope_partitioned\]"):
        apply_change(knowing(), TermAdd(term=default))


def test_a_confirmation_outlives_a_re_analysis_and_one_no_longer_true_is_named():
    from core.knowledge.edit import recorded

    kept = recorded(
        knowing(partitioned=()), [FamilyPartitioned(members=MEMBERS, measured=MEASURED)]
    )
    fresh = kept.model_copy(update={"partitioned_families": []})
    again, skipped = replay(fresh)
    assert again.partitioned_families == [MEASURED] and skipped == []
    # A member gone from the family since: the edit no longer applies, and is named.
    gone = fresh.model_copy(update={"tables": [t for t in fresh.tables if t.id != JP]})
    _, skipped = replay(gone)
    assert len(skipped) == 1 and "family.partition_not_family" in skipped[0]


def test_a_confirmation_carried_by_a_re_analysis_is_not_named_lost_for_its_place():
    # 2026-10-22: a candidate holding every confirmed family as the active one did was
    # said to have lost four of five, each confirmed again moved after the others.
    from core.knowledge.edit import lost_edits, recorded

    kept = recorded(
        knowing(partitioned=()), [FamilyPartitioned(members=MEMBERS, measured=MEASURED)]
    )
    other = MEASURED.model_copy(update={"members": ["dw.a", "dw.b"]})
    both = kept.model_copy(update={"partitioned_families": [MEASURED, other]})
    assert apply_change(both, FamilyPartitioned(members=MEMBERS, measured=MEASURED)) == both
    assert lost_edits(both, both) == []


# --- the measurement -------------------------------------------------------------------


def _ran_on(known, rows):
    db = loaded(known, rows)

    def within(cap: int):
        def run(sql: str) -> QueryResult:
            found = _ran(db, sql)
            return QueryResult(
                ["entities", "shared", "held_0", "held_1"], [list(r) for r in found], 100
            )

        return run

    return within


def _upper(monkeypatch, bound):
    import core.knowledge.partitions as partitions

    monkeypatch.setattr(partitions, "upper_bound", lambda snapshot, sql: bound)


def test_the_overlap_is_one_query_counting_each_member_s_keys_and_those_two_share(monkeypatch):
    known = knowing(partitioned=())
    family = [known.table(JP), known.table(KR)]
    assert identity_key(family) == "user_id"
    sql = overlap_query(family)
    assert sql is not None and sql.count("WITH k AS") == 1 and 'count_if("n" > 1)' in sql
    # Each member on its newest partition, read once.
    assert sql.count("\"base_dt\" = '20260729'") == 2
    rows = {**ROWS, KR: [*ROWS[KR], ("20260729", date(2026, 7, 29), "j2", "OK", 1.0, "web")]}
    _upper(monkeypatch, 1_000)
    [read] = measure_partitions(known, _ran_on(known, rows), 10_000, "r2")
    assert read.outcome == "measured" and read.measured is not None
    assert read.measured.held == {JP: 1, KR: 2} and read.measured.shared == 1
    assert not disjoint(read.measured)
    [read] = measure_partitions(known, _ran_on(known, ROWS), 10_000, "r2")
    assert read.measured is not None and read.measured.shared == 0
    assert read.measured.held == {JP: 1, KR: 1} and read.measured.run == "r2"
    assert not disjoint(read.measured)  # disjoint, but too few keys to say so


def test_the_overlap_is_read_only_within_the_budget_and_said_when_it_is_not(monkeypatch):
    known = knowing(partitioned=())

    def never(cap: int):
        raise AssertionError("not started")

    _upper(monkeypatch, None)
    assert [r.outcome for r in measure_partitions(known, never, 10_000, "r")] == [
        "partition.unbounded"
    ]
    _upper(monkeypatch, 20_000)
    assert [r.outcome for r in measure_partitions(known, never, 10_000, "r")] == [
        "partition.over_bound"
    ]

    def failing(cap: int):
        def run(sql: str):
            raise QueryFailed("boom", scanned_bytes=7)

        return run

    _upper(monkeypatch, 10)
    [read] = measure_partitions(known, failing, 10_000, "r")
    assert read.outcome == "partition.failed" and read.scanned_bytes == 7
    # No identity key, members in two sources, a dated member of no newest partition.
    unkeyed = knowing(kr=orders("orders_kr", key_verified=False), partitioned=())
    assert [r.outcome for r in measure_partitions(unkeyed, never, 10_000, "r")] == [
        "partition.no_query"
    ]
    assert overlap_query([orders("orders_kr"), orders("orders_jp", source_id="s2")]) is None
    assert overlap_query([orders("orders_kr"), orders("orders_jp", latest_partition={})]) is None


def test_a_member_who_knows_another_identifier_is_measured_by_who_its_rows_are():
    from core.knowledge.model import RowIdentity

    with_identity = orders(
        "orders_kr", row_identities=[RowIdentity(column="user_id", marker="-", instead="status")]
    )
    sql = overlap_query([orders("orders_jp"), with_identity])
    assert sql is not None and "'status|'" in sql


def test_a_result_is_read_by_its_columns_names():
    known = knowing(partitioned=())
    family = [known.table(JP), known.table(KR)]
    result = QueryResult(["held_1", "entities", "held_0", "shared"], [["40", "70", "30", "0"]], 1)
    read = read_overlap(result, family, "r")
    assert read.held == {JP: 30, KR: 40} and read.shared == 0 and disjoint(read)


def test_the_steward_proposes_no_family_confirmation_its_schema_unchanged():
    import json

    from core.knowledge.steward import Proposal

    schema = json.dumps(Proposal.model_json_schema())
    assert "family.partitioned" not in schema and "row_identity.add" in schema


def test_members_keyed_by_different_columns_are_measured_by_one_every_member_holds():
    """An export may key one copy by another of its columns: a verified key of one member
    that every member holds is the measure; one no member is keyed by alone is not."""
    kr = orders("orders_kr", key_columns=["base_dt", "user_id"])
    jp = orders("orders_jp", key_columns=["base_dt", "ordered_on"])
    assert identity_key([jp, kr]) in {"user_id", "ordered_on"}
    assert identity_key([kr, kr.model_copy(update={"id": "dw.orders_jp"})]) == "user_id"
    several = orders("orders_jp", key_columns=["base_dt", "user_id", "status"])
    assert identity_key([kr, several]) is None


@pytest.mark.parametrize("written", ["_record_id", "_parent_id", "_index"])
def test_a_column_the_import_wrote_is_never_the_measure_of_who_the_rows_are(written):
    """A flattened row's own record id is unique by making: two members never share one,
    so a family keyed by it would read as disjoint whatever its rows are."""
    extra = [column(written, "string", "identifier")]

    def keyed(name):
        base = orders(name, key_columns=["base_dt", written])
        return base.model_copy(update={"columns": [*base.columns, *extra]})

    assert identity_key([keyed("orders_kr"), keyed("orders_jp")]) is None
    assert overlap_query([keyed("orders_kr"), keyed("orders_jp")]) is None


def test_a_term_assumed_of_every_member_is_no_member_read_and_the_family_is_combined():
    """N-review fix 2: the spec assumed a term referring to both members and reads one;
    the term's refers are no table read, so the confirmed family is read combined."""
    from core.knowledge.model import TermRef
    from core.query.alike_tables import _read
    from core.query.spec import AssumedTerm

    assumed = AssumedTerm(
        term="주문", meaning="두 지역의 주문", refers=[TermRef(table=KR), TermRef(table=JP)]
    )
    asked = spec(amount(), combined=(), period=JULY).model_copy(update={"assumed_terms": [assumed]})
    assert JP not in _read(knowing(), asked, scope_refs=True)
    moved, clarification = family_choice(knowing(), asked, "7월 주문 금액")
    assert clarification is None and moved.combined == [KR]
