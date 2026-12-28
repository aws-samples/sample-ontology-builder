"""The same figure over several independent populations, one table each (services, each
with its own customer column), compared side by side: each counted on its own rows and
held to its own share of the asker's default scope, never joined to another service's
(resolve._share_held_apart); a part the data does not link is named in the answer, the
others still counted (part_unmet.py). Synthetic: four services' device tables.

Hand computations (c-001 the default customer, model M-1 counted):
    a: a1 c-001 M-1, a2 c-001 M-1, a3 c-002 M-1, a4 c-001 M-2          -> 2
    b: b1 c-001 M-1, b2 c-002 M-1, b3 c-001 M-1, b4 c-001 M-1          -> 3
    c: c1 c-001 M-1, c2 c-001 M-2                                       -> 1
    d: d1 c-001 M-1, d2 c-001 M-1, d3 c-001 M-1, d4 c-002 M-1          -> 3
       (read through d -> b and b's customer: d1 alone, 1, another population)
    b's ACTIVE devices: b1, b3 -> 2 of a's in scope link to none (the join a -> b meets
    no row of a's scope, measured): a's figure over b's state is not computable.
"""

import sys
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from core.analysis.athena import QueryResult
from core.knowledge.model import JoinKnowledge, KnowledgeSnapshot, TermKnowledge, TermRef
from core.knowledge.scope_coverage import scope_key
from core.query.default_filter import with_default_filters
from core.query.plan import PartUnmet, PlanRefusal, answer_rows, compile_plan
from core.query.plan.resolve import resolve
from core.query.plan.resolve_fields import set_fields
from core.query.spec import (
    Condition,
    ConditionTree,
    Dimension,
    InnerQuery,
    Measure,
    MeasureCompare,
    QuerySpec,
)

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _plain, _ran, column, loaded, snapshot, table

T = date(2026, 10, 21)
OURS = "우리 회사"
A, B, C, D = "dw.svc_a", "dw.svc_b", "dw.svc_c", "dw.svc_d"
# Each service names its customer column its own way.
E = "dw.svc_e"
CUSTOMER = {A: "customer_id", B: "cust_id", C: "customer", D: "tenant_customer", E: "owner"}
QUESTION = "M-1 모델이 서비스마다 몇 대씩 있는지 비교해 줘"


def _service(id_: str):
    columns = [
        column("device_id", "string", "identifier"),
        column("koid", "string", "identifier"),
        column(CUSTOMER[id_], "string", "identifier", label="고객사"),
        column("model", "string", "code", label="모델", values=["M-1", "M-2"]),
        column("state", "string", "code", label="상태", values=["ACTIVE", "IDLE"]),
    ]
    return table(id_, columns, role="dimension", key_columns=["device_id"], key_verified=True)


def _refer(id_: str) -> TermRef:
    return TermRef(table=id_, column=CUSTOMER[id_], values=["c-001"])


def _one_to_one(child: str, parent: str, **extra) -> JoinKnowledge:
    return JoinKnowledge(
        id=f"{child}->{parent}",
        child_table=child,
        parent_table=parent,
        pairs=[("koid", "koid")],
        cardinality="1:1",
        parent_unique=True,
        inner_safe=False,
        **extra,
    )


def _services() -> KnowledgeSnapshot:
    term = TermKnowledge(
        term=OURS,
        meaning="이 프로젝트를 쓰는 고객사",
        refers=[_refer(t) for t in (A, B, C, D)],
        default_filter=True,
        source="test",
        added_by="tester",
        added_at=datetime(2026, 10, 21, tzinfo=UTC),
    )
    return snapshot(
        [_service(t) for t in (A, B, C, D)],
        [
            # a's rows of the default scope were measured to meet no row of b.
            _one_to_one(A, B, coverage=0.4, scope_coverage={scope_key(_refer(A)): 0.0}),
            # d meets b well: read through it, d's count would be of b's customers' rows.
            _one_to_one(D, B, coverage=0.9),
        ],
        terms=[term],
    )


ROWS = {
    A: [
        ("a1", "k1", "c-001", "M-1", "ACTIVE"),
        ("a2", "k2", "c-001", "M-1", "ACTIVE"),
        ("a3", "k3", "c-002", "M-1", "ACTIVE"),
        ("a4", "k4", "c-001", "M-2", "ACTIVE"),
    ],
    B: [
        ("b1", "k5", "c-001", "M-1", "ACTIVE"),
        ("b2", "k6", "c-002", "M-1", "ACTIVE"),
        ("b3", "k7", "c-001", "M-1", "ACTIVE"),
        ("b4", "k8", "c-001", "M-1", "IDLE"),
    ],
    C: [("c1", "", "c-001", "M-1", "ACTIVE"), ("c2", "", "c-001", "M-2", "ACTIVE")],
    D: [
        ("d1", "k5", "c-001", "M-1", "ACTIVE"),
        ("d2", "k6", "c-001", "M-1", "ACTIVE"),
        ("d3", "k9", "c-001", "M-1", "ACTIVE"),
        ("d4", "k10", "c-002", "M-1", "ACTIVE"),
    ],
}
LABELS = {A: "A 단말 수", B: "B 단말 수", C: "C 단말 수", D: "D 단말 수"}


def _m1(id_: str) -> Condition:
    return Condition(table=id_, column="model", op="=", value="M-1")


def _each_service(**extra: list[Condition]) -> QuerySpec:
    """One count per service, its model condition its own (as the model writes it)."""
    return QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table=t,
                aggregation="count_distinct",
                column="device_id",
                label=LABELS[t],
                filters=[_m1(t), *extra.get(t, [])],
            )
            for t in (A, B, C, D)
        ],
    )


def _counted(known: KnowledgeSnapshot, spec: QuerySpec) -> list[tuple]:
    compiled = compile_plan(known, spec, today_is=T, question=QUESTION)
    ran = [list(r) for r in _ran(loaded(known, ROWS), compiled.sql)]
    own, _ = answer_rows(compiled, ran)
    return [tuple(_plain(v) for v in r) for r in own]


def _alone(id_: str) -> QuerySpec:
    """One service counted alone, its customer condition written by hand."""
    measure = Measure(table=id_, aggregation="count_distinct", column="device_id", label="n")
    held = Condition(table=id_, column=CUSTOMER[id_], op="=", value="c-001")
    return QuerySpec(answerable=True, measures=[measure], filters=[_m1(id_), held])


def test_each_service_is_counted_on_its_own_rows_held_to_its_own_customer_by_hand():
    known = _services()
    applied = with_default_filters(known, _each_service(), QUESTION)
    assert applied.defaulted == [OURS]
    assert [c.table for c in applied.filters] == [A, B, C, D]
    # Not refused for a's join that meets no row of the scope, and d not counted over b's
    # customers: every service, each its own population.
    assert _counted(known, applied) == [(2, 3, 1, 3)]
    alone = [_counted(known, _alone(t))[0][0] for t in (A, B, C, D)]
    assert alone == [2, 3, 1, 3]
    compiled = compile_plan(known, applied, today_is=T, question=QUESTION)
    # No part reads another service's table: four scans, side by side.
    for t in (A, B, C, D):
        assert compiled.sql.count(f'"dw"."{t.split(".")[1]}"') == 1


def test_a_condition_of_another_service_a_person_wrote_is_still_read_through_its_join():
    # Not a default's share: d's devices whose b device is ACTIVE are asked, read through
    # the join d -> b as before (d1 and d2 link to ACTIVE b1, b2; d3 links to none).
    known = _services()
    active = Condition(table=B, column="state", op="=", value="ACTIVE")
    asked = _each_service(**{D: [active]})
    applied = with_default_filters(known, asked, QUESTION)
    assert _counted(known, applied) == [(2, 3, 1, 2)]


def test_a_part_holding_no_share_of_its_own_still_reads_one_through_its_join():
    # d's customer column is no refer of the default: d holds no share of its own, so it
    # is held to b's through d -> b as before (d1 links to b1 of c-001; d2 to b2 of c-002,
    # d3 to none): 1, never d counted unscoped (4).
    known = _services()
    term = known.terms[0].model_copy(update={"refers": [_refer(t) for t in (A, B, C)]})
    known = known.model_copy(update={"terms": [term]})
    applied = with_default_filters(known, _each_service(), QUESTION)
    assert [c.table for c in applied.filters] == [A, B, C]
    assert _counted(known, applied) == [(2, 3, 1, 1)]


def test_a_part_the_data_does_not_link_is_refused_with_its_figures_named():
    known = _services()
    # a's figure over b's state: a's rows of the scope meet no b row (measured).
    active = Condition(table=B, column="state", op="=", value="ACTIVE")
    applied = with_default_filters(known, _each_service(**{A: [active]}), QUESTION)
    with pytest.raises(PartUnmet) as refused:
        compile_plan(known, applied, today_is=T, question=QUESTION)
    assert refused.value.code == "data.join_unmet_scope"
    assert refused.value.figures == (0,)


def _answered(spec: QuerySpec):
    from test_query import FakeModel

    from core.query.answer import answer

    known = _services()
    db = loaded(known, ROWS)
    ran: list[str] = []

    def run_sql(table_id, sql, *checked):
        ran.append(sql)
        rows = _ran(db, sql)
        return QueryResult(
            [f"m{i}" for i in range(len(rows[0]))], [[str(v) for v in r] for r in rows], 0
        )

    written = spec.model_dump(mode="json", exclude={"defaulted", "combined"})
    given = answer(
        QUESTION, known, client=FakeModel(written), model_id="m", run_sql=run_sql, today=T
    )
    return given, ran


def test_through_the_answer_every_service_is_answered():
    given, ran = _answered(_each_service())
    assert given.status == "answered", given.message
    assert given.columns == [LABELS[t] for t in (A, B, C, D)]
    assert given.rows == [["2", "3", "1", "3"]]
    assert len(ran) == 1


def test_through_the_answer_a_part_that_fails_is_named_and_the_others_answered():
    active = Condition(table=B, column="state", op="=", value="ACTIVE")
    given, ran = _answered(_each_service(**{A: [active]}))
    assert given.status == "answered", given.message
    assert len(ran) == 1  # the rest, side by side in one query
    assert given.columns == [LABELS[t] for t in (B, C, D)]
    assert given.rows == [["3", "1", "3"]]
    [left_out] = [n for n in given.notes if n.code == "across.figures_unmet"]
    assert left_out.params["figures"] == LABELS[A]
    assert LABELS[A] in left_out.text
    # The answer's spec is what was counted; the figure left out is the note's.
    assert given.spec is not None and len(given.spec.measures) == 3


def test_figures_read_by_position_are_not_answered_in_part():
    # A comparison of a with b reads a's figure: without it the rest is another question.
    active = Condition(table=B, column="state", op="=", value="ACTIVE")
    spec = _each_service(**{A: [active]}).model_copy(
        update={"compare": [MeasureCompare(measure=1, op=">", other=0)]}
    )
    given, ran = _answered(spec)
    assert given.status == "not_answerable"
    assert given.refusal is not None and given.refusal.code == "data.join_unmet_scope"
    assert ran == []


# Table a's rows of the scope all find b rows (of other customers), and b's rows of the
# scope were measured to meet no a row. A part counting a over b's state, holding a's
# own share (b's held apart), reads the join on a's side: answered.
#     b' rows: b1 k1 c-002 ACTIVE, b2 k2 c-002 ACTIVE, b3 k4 c-002 ACTIVE, b4 k7 c-001
#     a of the scope over ACTIVE b: a1 (k1), a2 (k2) -> 2 (a4 is M-2)
#     b of the scope, M-1: b4 -> 1; c 1; d over its own customer 3
PARENT_SIDE_ROWS = {
    **ROWS,
    B: [
        ("b1", "k1", "c-002", "M-1", "ACTIVE"),
        ("b2", "k2", "c-002", "M-1", "ACTIVE"),
        ("b3", "k4", "c-002", "M-1", "ACTIVE"),
        ("b4", "k7", "c-001", "M-1", "ACTIVE"),
    ],
}


def test_the_other_side_s_coverage_of_a_share_held_apart_refuses_no_part():
    joins = [
        _one_to_one(
            A,
            B,
            coverage=1.0,
            scope_coverage={scope_key(_refer(A)): 1.0, scope_key(_refer(B)): 0.0},
        ),
        _one_to_one(D, B, coverage=0.9),
    ]
    known = _services().model_copy(update={"joins": joins})
    active = Condition(table=B, column="state", op="=", value="ACTIVE")
    applied = with_default_filters(known, _each_service(**{A: [active]}), QUESTION)
    compiled = compile_plan(known, applied, today_is=T, question=QUESTION)
    ran = [list(r) for r in _ran(loaded(known, PARENT_SIDE_ROWS), compiled.sql)]
    own, _ = answer_rows(compiled, ran)
    assert [tuple(_plain(v) for v in r) for r in own] == [(2, 1, 1, 3)]
    # Held on b's side (b's own figure over a's column), the same key still refuses.
    on_b = Condition(table=A, column="state", op="=", value="ACTIVE")
    b_side = QuerySpec(
        answerable=True,
        measures=[
            Measure(table=A, aggregation="count_distinct", column="device_id", label="a"),
            Measure(
                table=A,
                aggregation="count_distinct",
                column="device_id",
                label="a2",
                filters=[_m1(A)],
            ),
        ],
        filters=[on_b, Condition(table=B, column=CUSTOMER[B], op="=", value="c-001")],
        defaulted=[OURS],
    )
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(known, b_side, today_is=T, question=QUESTION)
    assert refused.value.code == "data.join_unmet_scope"


# F27: a part holding no share of its own (d: its column no refer of the default) holds
# b's share through d -> b. b's figure over e's state is not linked (b's rows of the
# scope meet no e row): left out, b's share is still d's, d counted 1 (d1 -> b1 of c-001),
# never unscoped (4).


def test_a_share_another_part_borrows_is_kept_when_its_own_figure_is_left_out():
    from test_query import FakeModel

    from core.query.answer import answer

    base = _services()
    term = base.terms[0].model_copy(update={"refers": [_refer(t) for t in (A, B, C)]})
    joins = [
        _one_to_one(D, B, coverage=0.9),
        _one_to_one(B, E, coverage=0.4, scope_coverage={scope_key(_refer(B)): 0.0}),
    ]
    known = base.model_copy(
        update={"terms": [term], "joins": joins, "tables": [*base.tables, _service(E)]}
    )
    rows = {**ROWS, E: [("e1", "k5", "x", "M-1", "ACTIVE")]}
    db = loaded(known, rows)

    def run_sql(table_id, sql, *checked):
        found = _ran(db, sql)
        cells = [[str(v) for v in r] for r in found]
        return QueryResult([f"m{i}" for i in range(len(found[0]))], cells, 0)

    e_active = Condition(table=E, column="state", op="=", value="ACTIVE")
    written = _each_service(**{B: [e_active]}).model_dump(
        mode="json", exclude={"defaulted", "combined"}
    )
    given = answer(
        QUESTION, known, client=FakeModel(written), model_id="m", run_sql=run_sql, today=T
    )
    assert given.status == "answered", given.message
    assert given.columns == [LABELS[t] for t in (A, C, D)]
    assert given.rows == [["2", "1", "1"]]
    assert [n.params["figures"] for n in given.notes if n.code == "across.figures_unmet"] == [
        LABELS[B]
    ]


# a's and d's devices and the b device of the same number, whoever's customer that one is of. In
# scope, a1 of b1, a2 of b2 and a4 of none; d1 of b3, d2 of b4 and d3 of none.
LINKED_ROWS = {
    **ROWS,
    B: [
        ("b1", "k1", "c-002", "M-1", "ACTIVE"),
        ("b2", "k2", "c-001", "M-1", "IDLE"),
        ("b3", "k5", "c-002", "M-1", "ACTIVE"),
        ("b4", "k6", "c-001", "M-1", "ACTIVE"),
    ],
}


def _linked() -> KnowledgeSnapshot:
    joins = [_one_to_one(t, B, coverage=0.9) for t in (A, D)]
    return _services().model_copy(update={"joins": joins})


def _a_and_d(known: KnowledgeSnapshot, asked: QuerySpec) -> list[tuple]:
    """The devices of a and of d, as the interpreter counts them too."""
    from oracle.engine import differ

    applied = with_default_filters(known, asked, QUESTION)
    assert applied.defaulted == [OURS]
    out = differ(known, applied, LINKED_ROWS)
    assert out.kind == "match", (out.kind, out.detail)
    return sorted(out.actual, key=str)


COUNTS = [
    Measure(table=t, aggregation="count_distinct", column="device_id", label=LABELS[t])
    for t in (A, D)
]
STATE = Dimension(table=B, column="state", label="b의 상태")


def test_a_share_on_a_table_read_only_for_a_condition_is_no_part_s():
    """a's and d's devices whose b device is ACTIVE: each its own customer's, whoever b's is. b's
    customer is asked of no figure's rows, and the plan was refused for a condition left unread."""
    known = _linked()
    active = Condition(table=B, column="state", op="=", value="ACTIVE")
    asked = QuerySpec(answerable=True, measures=COUNTS, filters=[active])
    applied = with_default_filters(known, asked, QUESTION)
    assert {c.table for c in applied.filters} == {A, B, D}
    assert _a_and_d(known, asked) == [(1, 2)]
    # The plan is still held to read every other condition: only b's customer is left out.
    [whose] = [i for i, c in enumerate(applied.filters) if c.column == CUSTOMER[B]]
    left = set_fields(applied) - resolve(known, applied, today=T).set_fields
    assert {f.partition(".")[0] for f in left} == {f"filters[{whose}]"}
    by_state = QuerySpec(answerable=True, measures=COUNTS, dimensions=[STATE])
    assert _a_and_d(known, by_state) == [("ACTIVE", 1, 2), ("IDLE", 1, 0), (None, 1, 1)]


@pytest.mark.parametrize(
    ("shares", "counts"),
    [
        # Of a's and of d's own customer, whoever b's is.
        ((A, B, D), (1, 2)),
        # d's table names no customer of its own: its rows are those of b's.
        ((A, B), (1, 1)),
    ],
)
def test_a_share_written_among_conditions_that_all_hold_is_the_scope_s_all_the_same(shares, counts):
    """The asker's own customer said of b beside its state, or of every table at once, as one
    condition that both hold: read as each of them written apart (D36)."""
    known = _linked()
    term = known.terms[0].model_copy(update={"refers": [_refer(t) for t in shares]})
    known = known.model_copy(update={"terms": [term]})
    ours = {t: Condition(table=t, column=CUSTOMER[t], op="=", value="c-001") for t in shares}
    active = Condition(table=B, column="state", op="=", value="ACTIVE")
    for written in (
        [ConditionTree(all_of=[ours[B], active])],
        [ours[B], active],
        [ConditionTree(all_of=[*ours.values()]), active],
    ):
        asked = QuerySpec(answerable=True, measures=COUNTS, filters=written)
        assert _a_and_d(known, asked) == [counts]


def test_figures_of_several_tables_asked_first_are_each_held_to_their_own_share():
    """The devices of a and of d that each b device has, added up again: as many as the same two
    figures alone, never those of b's customers."""
    asked = QuerySpec(
        answerable=True,
        over=InnerQuery(
            measures=COUNTS, dimensions=[Dimension(table=B, column="device_id", label="b")]
        ),
        measures=[
            Measure(table="over", aggregation="sum", column=f"m{i}", label=m.label)
            for i, m in enumerate(COUNTS)
        ],
    )
    known = _linked()
    assert _a_and_d(known, asked) == [(3, 3)]
    assert _a_and_d(known, QuerySpec(answerable=True, measures=COUNTS)) == [(3, 3)]


def test_an_inner_question_over_rows_the_scope_does_not_link_is_refused_as_it_is_alone():
    """a's rows of the scope were measured to meet no b row: their figure by b's state is not
    computable, asked alone or asked first and counted again."""
    known = _services()
    one = QuerySpec(answerable=True, measures=COUNTS[:1], dimensions=[STATE])
    again = QuerySpec(
        answerable=True,
        over=InnerQuery(measures=COUNTS[:1], dimensions=[STATE]),
        measures=[Measure(table="over", aggregation="max", column="m0", label="n")],
    )
    for asked in (one, again):
        applied = with_default_filters(known, asked, QUESTION)
        assert applied.defaulted == [OURS]
        with pytest.raises(PlanRefusal) as refused:
            compile_plan(known, applied, today_is=T, question=QUESTION)
        assert refused.value.code == "data.join_unmet_scope"
