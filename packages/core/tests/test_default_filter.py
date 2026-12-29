"""A project's default filter, the asker's scope (query/default_filter.py, definition table
scope.default_filter): a term a person marked, whose refers hold each table's customer
column to one value, is the condition of a question naming no customer; one naming
another, or all, or breaking the figure down by customer, is counted as it asks. Opt-in:
a term not marked is never applied. Synthetic: devices and tickets of two customers.

Hand computations (devices of service "svc-x", state ACTIVE counted):
    c-001: d1, d2 (svc-x), d3 (svc-y)       -> svc-x: 2
    c-002: d4 (svc-x), d5 (svc-x)           -> svc-x: 2
    all customers, svc-x: 4; c-001 tickets: t1, t2 (2); all tickets: 3
    devices of svc-x with a ticket: c-001 d1 (t1 on d1) -> 1; all: d1, d4 -> 2
"""

import sys
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, date, datetime
from functools import partial
from pathlib import Path

import pytest

from core.analysis.athena import QueryResult
from core.knowledge.edit import EditError, TermAdd, TermUpdate, apply_change
from core.knowledge.model import (
    Concept,
    ConceptBinding,
    DefinitionCondition,
    KnowledgeSnapshot,
    MetricKnowledge,
    TermKnowledge,
    TermRef,
)
from core.query.answer import answer
from core.query.default_filter import (
    DEFAULT_UNAPPLIED,
    counted_without,
    default_filter_notes,
    left_behind,
    lifted_notes,
    unapplied_notes,
    with_default_filters,
    without_placed,
)
from core.query.defined_concepts import with_definitions
from core.query.held import HeldDefinition
from core.query.path import PathAnswer
from core.query.plan import PlanRefusal, answer_rows, compile_plan
from core.query.plan.held import tagged
from core.query.plan.resolve import ResolveError
from core.query.previous_answer import PreviousAnswer, following, payload
from core.query.spec import (
    ColumnRef,
    Condition,
    ConditionTree,
    Derived,
    Dimension,
    During,
    Expression,
    InnerQuery,
    Measure,
    MeasureCompare,
    NumbersCompared,
    QuerySpec,
    RowsIn,
    StatedScope,
    things_asked,
)
from core.query.spec_attempt import read_held
from core.query.spec_edit import SpecChange, SpecEdit
from core.query.stated_scopes import reading

sys.path.insert(0, str(Path(__file__).parent))
from test_defined_near import HOMES, NEAR, STORES, brand, relation
from test_defined_near import term as defined_by
from test_held_answer import NoModel
from test_held_things import term
from test_plan_membership import E as THINGS
from test_plan_membership import asked as by_memberships
from test_plan_membership import counts as of_each
from test_plan_membership import ran as counted_by_memberships
from test_plan_membership import world as with_memberships
from test_query_semantics import _plain, _ran, column, join, loaded, on_duck, snapshot, table
from test_spec_edit import Edits

T = date(2026, 9, 27)
DEVICES, TICKETS, SERVICES = "dw.devices", "dw.tickets", "dw.services"
OURS = "우리 회사"


def _tables():
    devices = table(
        DEVICES,
        [
            column("device_id", "string", "identifier"),
            column(
                "customer_id", "string", "identifier", label="고객사", values=["c-001", "c-002"]
            ),
            column("service", "string", "code", label="서비스"),
            column("state", "string", "code"),
        ],
        role="dimension",
        key_columns=["device_id"],
        key_verified=True,
    )
    tickets = table(
        TICKETS,
        [
            column("ticket_id", "string", "identifier"),
            column("device_id", "string", "identifier"),
            column("customer_id", "string", "identifier", label="고객사"),
        ],
    )
    services = table(
        SERVICES,
        [column("service", "string", "code", label="서비스"), column("tier", "string", "code")],
        role="dimension",
        key_columns=["service"],
        key_verified=True,
    )
    return [devices, tickets, services]


def ours(marked=True, refers=None) -> TermKnowledge:
    return TermKnowledge(
        term=OURS,
        meaning="이 프로젝트를 쓰는 고객사",
        refers=refers
        or [
            TermRef(table=DEVICES, column="customer_id", values=["c-001"]),
            TermRef(table=TICKETS, column="customer_id", values=["c-001"]),
        ],
        default_filter=marked,
        source="test",
        added_by="tester",
        added_at=datetime(2026, 10, 19, tzinfo=UTC),
    )


def knowing(*terms: TermKnowledge) -> KnowledgeSnapshot:
    return snapshot(
        _tables(),
        [join(TICKETS, DEVICES, ("device_id", "device_id"))],
        terms=list(terms) if terms else [ours()],
    )


ROWS = {
    DEVICES: [
        ("d1", "c-001", "svc-x", "ACTIVE"),
        ("d2", "c-001", "svc-x", "ACTIVE"),
        ("d3", "c-001", "svc-y", "ACTIVE"),
        ("d4", "c-002", "svc-x", "ACTIVE"),
        ("d5", "c-002", "svc-x", "ACTIVE"),
    ],
    TICKETS: [("t1", "d1", "c-001"), ("t2", "d3", "c-001"), ("t3", "d4", "c-002")],
    SERVICES: [("svc-x", "gold"), ("svc-y", "free")],
}
SVC_X = Condition(table=DEVICES, column="service", op="=", value="svc-x")


def devices(*filters: Condition, **fields) -> QuerySpec:
    measure = Measure(table=DEVICES, aggregation="count", label="n")
    return QuerySpec(answerable=True, measures=[measure], filters=[SVC_X, *filters], **fields)


def counted(known: KnowledgeSnapshot, spec: QuerySpec, rows: dict = ROWS) -> list[tuple]:
    compiled = compile_plan(known, spec, today_is=T)
    ran = [list(r) for r in _ran(loaded(known, rows), compiled.sql)]
    own, _ = answer_rows(compiled, ran)
    return sorted(tuple(_plain(v) for v in r) for r in own)


BY_CUSTOMER = Dimension(table=DEVICES, column="customer_id", label="고객사")


def every(of: str, quote: str) -> StatedScope:
    """The intent's reading of words asking every one of a kind (stated_scopes)."""
    return StatedScope(reading="every", of=of, quote=quote)


def left_out(of: str, quote: str) -> StatedScope:
    """The intent's reading of words leaving one out (stated_scopes)."""
    return StatedScope(reading="except", of=of, quote=quote)


OWN = Condition(table=DEVICES, column="customer_id", op="=", value="c-001")


def test_a_question_naming_no_customer_is_counted_as_the_default_customer_s_by_hand():
    known = knowing()
    asked = devices()
    applied = with_default_filters(known, asked, "서비스 svc-x의 디바이스 수")
    assert applied.filters == [SVC_X, OWN] and applied.defaulted == [OURS]
    # The hand computation: the same spec with the condition written by hand.
    assert counted(known, applied) == counted(known, devices(OWN)) == [(2,)]
    assert counted(known, asked) == [(4,)]
    [said] = default_filter_notes(known, applied)
    assert said.code == "scope.default_filter" and said.params["term"] == OURS
    assert said.params["values"] == "c-001" and "고객사" in str(said.params["column"])
    # Settled once, the same: applied again it adds nothing.
    assert with_default_filters(known, applied, "서비스 svc-x의 디바이스 수") == applied


def test_a_figure_holding_the_column_to_the_default_s_own_value_keeps_the_default_held():
    # The asker's own value said again is no other scope: the default holds where the
    # rows are counted, the other figure's too (oracle draw 418, whose hand computation
    # had read any condition on the column as a lift).
    own = Measure(table=DEVICES, aggregation="count", label="ours", filters=[OWN])
    every = Measure(table=DEVICES, aggregation="count", label="n")
    asked = QuerySpec(answerable=True, measures=[own, every], filters=[SVC_X])
    known = knowing()
    applied = with_default_filters(known, asked, "서비스 svc-x의 우리 디바이스 수와 전체 수")
    assert applied.filters == [SVC_X, OWN] and applied.defaulted == [OURS]
    by_hand = asked.model_copy(update={"filters": [SVC_X, OWN]})
    assert counted(known, applied) == counted(known, by_hand) == [(2, 2)]
    assert counted(known, asked) == [(2, 4)]
    assert lifted_notes(known, asked, "svc-x 디바이스 수") == []


@pytest.mark.parametrize(
    ("question", "spec"),
    [
        ("c-002 고객사의 svc-x 디바이스 수", devices(OWN.model_copy(update={"value": "c-002"}))),
        ("c-002의 svc-x 디바이스 수", devices()),  # a value of the column, in its words
        ("전체 고객사의 svc-x 디바이스 수", devices(scopes=[every("고객사", "전체 고객사")])),
        ("svc-x devices across all customers", devices(scopes=[every("customers", "all customers")])),  # noqa: E501
        ("고객사별 svc-x 디바이스 수", devices(scopes=[every("고객사", "고객사별")])),
        ("svc-x 디바이스 수", devices(dimensions=[BY_CUSTOMER])),
        ("우리 회사 제외 svc-x 디바이스 수", devices(scopes=[left_out(OURS, "우리 회사 제외")])),
    ],
)  # fmt: skip
def test_a_question_naming_another_customer_or_all_of_them_is_counted_as_it_asks(question, spec):
    assert with_default_filters(knowing(), spec, question) == spec
    # Lifted, and said so: never a silent change of scope.
    [said] = lifted_notes(knowing(), spec, question)
    assert said.code == "scope.default_filter_lifted" and said.params["term"] == OURS


def test_a_row_list_showing_the_customer_column_is_still_the_default_customer_s_by_hand():
    # Listing devices with their customer is no breakdown across customers: no figure is
    # counted per customer, so the rows listed are the asker's (d1, d2), not all four.
    shown = [
        Dimension(table=DEVICES, column="device_id", label="디바이스"),
        BY_CUSTOMER,
    ]
    listed = QuerySpec(answerable=True, dimensions=shown, filters=[SVC_X])
    known = knowing()
    applied = with_default_filters(known, listed, "svc-x 디바이스 목록")
    assert applied.filters == [SVC_X, OWN] and applied.defaulted == [OURS]
    assert counted(known, applied) == [("d1", "c-001"), ("d2", "c-001")]
    assert len(counted(known, listed)) == 4
    assert lifted_notes(known, listed, "svc-x 디바이스 목록") == []
    # The same columns with a figure counted per customer is a breakdown: lifted, said.
    per_customer = devices(dimensions=[BY_CUSTOMER])
    assert with_default_filters(known, per_customer, "svc-x 디바이스 수") == per_customer
    [said] = lifted_notes(known, per_customer, "svc-x 디바이스 수")
    assert said.code == "scope.default_filter_lifted"


def test_a_breakdown_of_an_inner_query_by_the_customer_lifts_the_default():
    inner = QuerySpec(
        answerable=True,
        over=InnerQuery(
            measures=[Measure(table=DEVICES, aggregation="count", label="n")],
            dimensions=[BY_CUSTOMER],
        ),
        measures=[Measure(table="over", aggregation="max", column="m0", label="n")],
    )
    assert with_default_filters(knowing(), inner, "디바이스가 가장 많은 수") == inner
    assert [n.code for n in lifted_notes(knowing(), inner, "디바이스가 가장 많은 수")] == [
        "scope.default_filter_lifted"
    ]


def test_another_term_of_the_column_names_its_customer_and_a_term_not_marked_never_applies():
    partner = ours(marked=False).model_copy(
        update={
            "term": "협력사",
            "refers": [TermRef(table=DEVICES, column="customer_id", values=["c-002"])],
        }
    )
    known = knowing(ours(), partner)
    assert with_default_filters(known, devices(), "협력사 svc-x 디바이스 수") == devices()
    used = devices(used_terms=["협력사"])
    assert with_default_filters(known, used, "svc-x 디바이스 수") == used
    plain = knowing(ours(marked=False))
    assert with_default_filters(plain, devices(), "svc-x 디바이스 수") == devices()


def test_only_the_tables_it_refers_to_that_the_spec_reads_are_held_to_it():
    # Services: no refer of the term; the spec reading it alone is as it was.
    tiers = QuerySpec(
        answerable=True,
        measures=[Measure(table=SERVICES, aggregation="count", label="n")],
    )
    assert with_default_filters(knowing(), tiers, "서비스 수") == tiers
    # Tickets counted: its own refer; devices not read, nothing on it.
    tickets = QuerySpec(
        answerable=True, measures=[Measure(table=TICKETS, aggregation="count", label="n")]
    )
    applied = with_default_filters(knowing(), tickets, "티켓 수")
    assert [(c.table, c.column, c.value) for c in applied.filters] == [
        (TICKETS, "customer_id", "c-001")
    ]
    assert counted(knowing(), applied) == [(2,)] and counted(knowing(), tickets) == [(3,)]


def test_the_rows_a_figure_reads_elsewhere_and_an_inner_query_s_rows_are_held_to_it():
    with_ticket = devices(rows_in=[RowsIn(table=TICKETS, within="ever")])
    applied = with_default_filters(knowing(), with_ticket, "티켓이 있는 svc-x 디바이스 수")
    assert applied.rows_in[0].filters == [
        Condition(table=TICKETS, column="customer_id", op="=", value="c-001")
    ]
    assert applied.filters == [SVC_X, OWN]
    assert counted(knowing(), applied) == [(1,)] and counted(knowing(), with_ticket) == [(2,)]
    inner = QuerySpec(
        answerable=True,
        over=InnerQuery(
            measures=[Measure(table=TICKETS, aggregation="count", label="t")],
            dimensions=[Dimension(table=TICKETS, column="device_id", label="d")],
        ),
        measures=[Measure(table="over", aggregation="max", column="m0", label="n")],
    )
    applied = with_default_filters(knowing(), inner, "디바이스당 최대 티켓 수")
    assert applied.filters == [] and applied.over.filters == [
        Condition(table=TICKETS, column="customer_id", op="=", value="c-001")
    ]


def test_a_path_writing_its_own_sql_says_whether_it_held_the_column_to_the_default():
    known = knowing()
    tables = {DEVICES}
    loose = 'SELECT count(*) FROM "dw"."devices" WHERE "service" = \'svc-x\''
    [said] = unapplied_notes(known, "svc-x 디바이스 수", tables, loose)
    assert said.code == "scope.default_filter_unapplied"
    held = loose + " AND \"customer_id\" = 'c-001'"
    assert [n.code for n in unapplied_notes(known, "svc-x 디바이스 수", tables, held)] == [
        "scope.default_filter"
    ]
    other = loose + " AND \"customer_id\" NOT IN ('c-001')"
    lifted = ["scope.default_filter_lifted"]
    assert [n.code for n in unapplied_notes(known, "svc-x 디바이스 수", tables, other)] == lifted
    # The intent read the question as asking every customer: lifted on this path too.
    with reading([every("고객사", "전체 고객사")]):
        said = unapplied_notes(known, "전체 고객사 svc-x 디바이스 수", tables, loose)
    assert [n.code for n in said] == lifted
    # Words the intent read so, quoted from another question, state nothing of this one.
    with reading([every("고객사", "전체 고객사")]):
        said = unapplied_notes(known, "svc-x 디바이스 수", tables, loose)
    assert [n.code for n in said] == ["scope.default_filter_unapplied"]
    assert unapplied_notes(knowing(ours(marked=False)), "svc-x 디바이스 수", tables, loose) == []


def test_sql_listing_rows_by_the_customer_column_leaves_it_unconditioned_not_broken_down():
    known = knowing()
    tables = {DEVICES}
    listed = 'SELECT "device_id", "customer_id" FROM "dw"."devices" GROUP BY 1, "customer_id"'
    [said] = unapplied_notes(known, "svc-x 디바이스 목록", tables, listed)
    assert said.code == "scope.default_filter_unapplied"
    per_customer = 'SELECT "customer_id", count(*) FROM "dw"."devices" GROUP BY "customer_id"'
    [said] = unapplied_notes(known, "svc-x 디바이스 수", tables, per_customer)
    assert said.code == "scope.default_filter_lifted"


# What a device's tickets come to, asked of it as a condition on its row (ConditionTree.thing_rows),
# which stands wherever one does: what a document's definition is placed as where it is one of
# several that are enough, or what classes are told by. Of c-001's devices d1 and d3 have a ticket,
# of c-002's d4. The default names the customer on the tickets alone, so every device is counted.
A_DEVICE = {"table": DEVICES, "aggregation": "count", "label": "n"}
SERVICE = {"table": DEVICES, "column": "service", "label": "service"}
NO_SERVICE = {"table": DEVICES, "column": "service", "op": "=", "value": "svc-z"}
SOME = {"op": ">=", "value": 1}
OF_TICKETS = TermRef(table=TICKETS, column="customer_id", values=["c-001"])
OURS_THERE = Condition(table=TICKETS, column="customer_id", op="=", value="c-001")


def ours_on(*refers: TermRef) -> KnowledgeSnapshot:
    return knowing(ours(refers=[*refers]))


def its_tickets(**said) -> dict:
    """A device's tickets, over every day: one or more, unless `said`."""
    return {"table": TICKETS, "within": "ever", "having": {"aggregation": "count", **SOME}, **said}


def made_of(*figures: dict) -> dict:
    return {"having": {"aggregation": "made", "figures": [*figures], **SOME}}


def of_devices(*filters: dict, **said) -> QuerySpec:
    asked = {"answerable": True, "measures": [A_DEVICE], "filters": [*filters], **said}
    return QuerySpec.model_validate(asked)


def in_classes(when: dict) -> QuerySpec:
    labels = {"branches": [{"label": "with", "when": when}], "otherwise": "without"}
    return of_devices(dimensions=[{"table": DEVICES, "label": "class", "labels": labels}])


def over_each(when: dict) -> QuerySpec:
    each = {"table": DEVICES, "column": "device_id", "label": "d"}
    inner = {"measures": [A_DEVICE], "dimensions": [each], "filters": [when]}
    of_each = {"table": "over", "aggregation": "count", "label": "n"}
    return of_devices(over=inner, measures=[of_each])


TICKETED = {"thing_rows": its_tickets()}
EITHER = {"any_of": [TICKETED, NO_SERVICE]}
IN_TURN = {"all_of": [{"any_of": [{"none_of": [EITHER]}, NO_SERVICE]}]}
OF_EITHER = A_DEVICE | {"label": "either", "filters": [EITHER]}
MADE = {"thing_rows": its_tickets(**made_of({"aggregation": "count"}))}


@pytest.mark.parametrize(
    ("spec", "of_ours", "of_everyone"),
    [
        (of_devices(rows_in=[its_tickets()]), [(2,)], [(3,)]),
        (of_devices(TICKETED), [(2,)], [(3,)]),
        (of_devices({"thing_rows": its_tickets(having=None)}), [(2,)], [(3,)]),
        (of_devices(MADE), [(2,)], [(3,)]),
        (of_devices({"thing_rows": its_tickets(present=False)}), [(3,)], [(2,)]),
        (of_devices(EITHER), [(2,)], [(3,)]),
        (of_devices({"none_of": [TICKETED]}), [(3,)], [(2,)]),
        (of_devices(IN_TURN), [(3,)], [(2,)]),
        (of_devices(measures=[A_DEVICE, OF_EITHER]), [(5, 2)], [(5, 3)]),
        (in_classes(TICKETED), [("with", 2), ("without", 3)], [("with", 3), ("without", 2)]),
        (over_each(EITHER), [(2,)], [(3,)]),
    ],
    ids=[
        "rows elsewhere",
        "alone",
        "any at all",
        "made of figures",
        "none there",
        "either",
        "none of them",
        "in turn",
        "a figure's",
        "a label's",
        "an inner query's",
    ],
)
def test_what_a_thing_s_rows_come_to_is_of_the_asker_s_rows_wherever_it_is_asked(
    spec, of_ours, of_everyone
):
    """Asked as a condition it was read of every customer's tickets, and the answer said nothing of
    it (2026-12-29: of what a spec asks of rows elsewhere, rows_in alone was a place)."""
    known, question = ours_on(OF_TICKETS), "티켓이 있는 디바이스 수"
    applied = with_default_filters(known, spec, question)
    assert applied.defaulted == [OURS]
    assert counted(known, applied) == of_ours and counted(known, spec) == of_everyone
    # Said as it is of rows_in, placed once however often, and taken off as it was placed.
    elsewhere = with_default_filters(known, of_devices(rows_in=[its_tickets()]), question)
    assert default_filter_notes(known, applied) == default_filter_notes(known, elsewhere) != []
    assert with_default_filters(known, applied, question) == applied
    assert without_placed(known, applied) == spec


NOT_TICKETED = {"any_of": [{"none_of": [TICKETED]}, NO_SERVICE]}
A_CASE = {"case": {"branches": [{"when": NOT_TICKETED, "then": {"number": 1}}]}}
OF_ITS_SERVICE = {"table": DEVICES, "subject": SERVICES}
WITH_ONE_TICKETED = OF_ITS_SERVICE | made_of({"aggregation": "count", "filters": [TICKETED]})


@pytest.mark.parametrize(
    "spec",
    [
        of_devices(measures=[A_DEVICE | {"aggregation": "sum", "expression": A_CASE}]),
        of_devices(rows_in=[WITH_ONE_TICKETED]),
        of_devices(rows_in=[OF_ITS_SERVICE | {"kept": [{"all_of": [EITHER]}]}]),
        of_devices({"any_of": [NO_SERVICE, {"thing_rows": WITH_ONE_TICKETED}]}),
    ],
    ids=["a case's", "a figure's of rows elsewhere", "those rows' own", "one within another"],
)
def test_no_place_a_thing_s_rows_are_asked_at_is_left_to_every_customer(spec):
    """Where the plan leaves the question to a later path, too: what is told of it is the same."""
    known = ours_on(OF_TICKETS)
    applied = with_default_filters(known, spec, "디바이스 수")
    [asked] = [r for r in things_asked(applied) if r.table == TICKETS]
    assert asked.filters == [OURS_THERE] and applied.defaulted == [OURS]
    assert with_default_filters(known, applied, "디바이스 수") == applied
    assert without_placed(known, applied) == spec


# The lines of orders: whose a line is its order alone says. Of c-001 are o1 (June, done) and o2
# (July, open), of c-002 o3 (June, done) and o4 (July, open); o1, o3 and o4 have a note.
ORDER, LINE, NOTE = "sales.orders", "sales.lines", "sales.notes"
THEIR_ORDERS = TermRef(table=ORDER, column="customer_id", values=["c-001"])
OUR_ORDER = {"table": ORDER, "column": "customer_id", "op": "=", "value": "c-001"}
ORDER_ROWS = {
    ORDER: [
        ("o1", "c-001", date(2026, 6, 1), "done", 10.0),
        ("o2", "c-001", date(2026, 7, 1), "open", 20.0),
        ("o3", "c-002", date(2026, 6, 2), "done", 30.0),
        ("o4", "c-002", date(2026, 7, 2), "open", 40.0),
    ],
    LINE: [
        ("l1", "o1", "o3", "p", 1.0, date(2026, 6, 4)),
        ("l2", "o1", "o3", "q", 2.0, date(2026, 6, 9)),
        ("l3", "o2", "o4", "p", 3.0, date(2026, 7, 3)),
        ("l4", "o3", "o1", "p", 4.0, date(2026, 6, 3)),
        ("l5", "o3", "o1", "q", 5.0, date(2026, 6, 9)),
        ("l6", "o4", "o2", "q", 6.0, date(2026, 7, 5)),
    ],
    NOTE: [
        ("n1", "o1", "c-001", date(2026, 6, 4)),
        ("n2", "o3", "c-002", date(2026, 6, 5)),
        ("n3", "o4", "c-002", date(2026, 8, 1)),
    ],
}


# Notes say whose they are themselves: c-001 has one on an order of c-002's too.
THEIR_NOTES = TermRef(table=NOTE, column="customer_id", values=["c-001"])
MORE_NOTED = [*ORDER_ROWS[NOTE], ("n4", "o3", "c-001", date(2026, 6, 6))]
# The relation by which a line names the order it was moved to, where the catalog knows two.
MOVED = f"{LINE}->{ORDER}=moved"


def orders_and_lines(
    *terms: TermKnowledge, twice: bool = False, label: str = "고객사"
) -> KnowledgeSnapshot:
    """`twice`: a line names an order by either of two relations."""
    whose = column("customer_id", "string", "identifier", label=label, values=["c-001", "c-002"])
    orders = [
        column("order_id", "string", "identifier"),
        whose,
        column("ordered_at", "date", "time"),
        column("status", "string", "code", values=["done", "open"]),
        column("amount", "double", "measure"),
    ]
    lines = [
        column("line_id", "string", "identifier"),
        column("order_id", "string", "identifier"),
        column("moved_to", "string", "identifier"),
        column("product", "string", "code"),
        column("qty", "double", "measure"),
        column("shipped_at", "date", "time"),
    ]
    notes = [
        column("note_id", "string", "identifier"),
        column("order_id", "string", "identifier"),
        column("customer_id", "string", "identifier", label=label),
        column("noted_at", "date", "time"),
    ]
    tables = [
        table(name, columns, key_columns=[columns[0].name], key_verified=True)
        for name, columns in ((ORDER, orders), (LINE, lines), (NOTE, notes))
    ]
    joins = [join(LINE, ORDER, ("order_id", "order_id")), join(NOTE, ORDER, ("order_id",) * 2)]
    if twice:
        moved = join(LINE, ORDER, ("moved_to", "order_id"))
        joins.append(moved.model_copy(update={"id": MOVED}))
    return snapshot(tables, joins, terms=list(terms) or [ours(refers=[THEIR_ORDERS])])


A_LINE = {"table": LINE, "aggregation": "count", "label": "n"}
OF_QTY = {"table": LINE, "aggregation": "sum", "column": "qty", "label": "q"}
ORDERED, SHIPPED = (
    {"table": ORDER, "column": "ordered_at"},
    {"table": LINE, "column": "shipped_at"},
)
ORDERED_IN_JUNE = {"start": "2026-06-01", "end": "2026-06-30", "column": ORDERED}
DAYS_OF_JUNE = [
    ORDERED | {"op": ">=", "value": "2026-06-01"},
    ORDERED | {"op": "<", "value": "2026-07-01"},
]
IS_DONE = {"table": ORDER, "column": "status", "op": "=", "value": "done"}
NOTED = {"table": NOTE, "subject": ORDER, "within": "ever"}
SOON_NOTED = {"table": NOTE, "date": "noted_at", "of": ORDERED, "start_days": 0, "end_days": 5}
SOON_SHIPPED = {"column": SHIPPED, "anchor": ORDERED, "end_days": 4}
JUST_ORDERED = {"column": ORDERED, "anchor": SHIPPED, "start_days": -3, "end_days": 1}
# Within days of the first note of its order: the order is said by its table alone.
FIRST_NOTE = {"table": NOTE, "column": "noted_at", "pick": "earliest", "per": ORDER}
SHIPPED_AS_NOTED = {
    "column": SHIPPED,
    "anchor": {"table": NOTE, "column": "noted_at"},
    "anchor_pick": "earliest",
    "per": ORDER,
    "end_days": 5,
}
A_PRODUCT = {"table": LINE, "column": "product", "label": "p"}
NO_PRODUCT = {"table": LINE, "column": "product", "op": "=", "value": "z"}
DAYS_TO_SHIP = {
    "table": LINE,
    "aggregation": "max",
    "label": "d",
    "between": {"start": ORDERED, "end": SHIPPED},
}


def lines_of(**said) -> QuerySpec:
    return QuerySpec.model_validate({"answerable": True, "measures": [A_LINE], **said})


def classed(when: dict) -> dict:
    labels = {"branches": [{"label": "with", "when": when}], "otherwise": "without"}
    return {"table": LINE, "label": "class", "labels": labels}


def each_product(**said) -> QuerySpec:
    """The quantity of each product, as `said`, and what they come to."""
    inner = {"measures": [OF_QTY], "dimensions": [A_PRODUCT], **said}
    return lines_of(over=inner, measures=[{**OF_QTY, "table": "over", "column": "m0"}])


NAMED_BY_A_LINE: dict[str, tuple[QuerySpec, list, list]] = {
    "the period's date": (lines_of(period=ORDERED_IN_JUNE), [(2,)], [(4,)]),
    "its days as conditions": (lines_of(filters=DAYS_OF_JUNE), [(2,)], [(4,)]),
    "a list's": (
        lines_of(
            measures=[],
            dimensions=[{"table": LINE, "column": "line_id", "label": "line"}],
            period=ORDERED_IN_JUNE,
        ),
        [("l1",), ("l2",)],
        [("l1",), ("l2",), ("l4",), ("l5",)],
    ),
    "a label's column": (
        lines_of(dimensions=[classed(IS_DONE)]),
        [("with", 2), ("without", 1)],
        [("with", 4), ("without", 2)],
    ),
    "whose rows elsewhere a label asks of": (
        lines_of(dimensions=[classed({"thing_rows": NOTED})]),
        [("with", 2), ("without", 1)],
        [("with", 5), ("without", 1)],
    ),
    "whose rows elsewhere are asked": (lines_of(rows_in=[NOTED]), [(2,)], [(5,)]),
    "whose rows elsewhere are none": (
        lines_of(rows_in=[NOTED | {"present": False}]),
        [(1,)],
        [(1,)],
    ),
    "whose rows elsewhere a condition asks of": (
        lines_of(filters=[{"any_of": [{"thing_rows": NOTED}, NO_PRODUCT]}]),
        [(2,)],
        [(5,)],
    ),
    "the date rows elsewhere are asked from": (lines_of(rows_in=[SOON_NOTED]), [(2,)], [(4,)]),
    "a breakdown's rows elsewhere": (
        lines_of(dimensions=[{"table": NOTE, "label": "noted", "rows_in": NOTED}]),
        [("없음", 1), ("있음", 2)],
        [("없음", 1), ("있음", 5)],
    ),
    "the date a window starts from": (lines_of(windows=[SOON_SHIPPED]), [(2,)], [(4,)]),
    "a window's own date": (lines_of(windows=[JUST_ORDERED]), [(2,)], [(4,)]),
    "whose rows a window starts from": (lines_of(windows=[SHIPPED_AS_NOTED]), [(1,)], [(2,)]),
    "the date a time is counted from": (lines_of(measures=[DAYS_TO_SHIP]), [(8.0,)], [(8.0,)]),
    "whose rows a time is counted from": (
        lines_of(
            measures=[
                DAYS_TO_SHIP
                | {"aggregation": "min", "between": {"start": FIRST_NOTE, "end": SHIPPED}}
            ]
        ),
        [(0,)],
        [(-27,)],
    ),
    "the date a time is counted to": (
        lines_of(measures=[DAYS_TO_SHIP | {"between": {"start": SHIPPED, "end": ORDERED}}]),
        [(-2,)],
        [(-1,)],
    ),
    "that time beside a count": (
        lines_of(measures=[A_LINE, DAYS_TO_SHIP | {"aggregation": "sum"}]),
        [(3, 13.0)],
        [(6, 24.0)],
    ),
    "a figure's own rows elsewhere": (
        lines_of(measures=[A_LINE | {"rows_in": [NOTED]}]),
        [(2,)],
        [(5,)],
    ),
    "a figure's own window": (
        lines_of(measures=[A_LINE | {"window": SOON_SHIPPED}]),
        [(2,)],
        [(4,)],
    ),
    "a figure's own window of that date": (
        lines_of(measures=[A_LINE | {"window": JUST_ORDERED}]),
        [(2,)],
        [(4,)],
    ),
    "a figure's own window from its rows": (
        lines_of(measures=[A_LINE | {"window": SHIPPED_AS_NOTED}]),
        [(1,)],
        [(2,)],
    ),
    "a figure's own condition's": (
        lines_of(measures=[A_LINE | {"filters": [{"none_of": [{"thing_rows": NOTED}]}]}]),
        [(1,)],
        [(1,)],
    ),
    "an inner query's by the period": (
        each_product().model_copy(update={"period": lines_of(period=ORDERED_IN_JUNE).period}),
        [(3.0,)],
        [(12.0,)],
    ),
    "an inner query's own period": (each_product(period=ORDERED_IN_JUNE), [(3.0,)], [(12.0,)]),
    "an inner query's window": (each_product(windows=[SOON_SHIPPED]), [(4.0,)], [(14.0,)]),
    "an inner query's window of that date": (
        each_product(windows=[JUST_ORDERED]),
        [(4.0,)],
        [(14.0,)],
    ),
    "an inner query's rows elsewhere": (each_product(rows_in=[NOTED]), [(3.0,)], [(18.0,)]),
}


@pytest.mark.parametrize("read", list(NAMED_BY_A_LINE))
def test_a_row_of_no_customer_is_the_asker_s_by_the_row_it_names_wherever_that_is_read(read):
    """The lines ordered in June were those of every customer's orders, and the answer said nothing
    of it (2026-12-29: of what reads a line's order, a column that filters the lines or breaks them
    down was a place, and a date, a label or whose notes are asked of was none)."""
    spec, of_ours, of_everyone = NAMED_BY_A_LINE[read]
    known, question = orders_and_lines(), "줄은 몇 개야?"
    applied = with_default_filters(known, spec, question)
    assert applied.defaulted == [OURS]
    assert counted(known, applied, ORDER_ROWS) == of_ours
    assert counted(known, spec, ORDER_ROWS) == of_everyone
    [said] = default_filter_notes(known, applied)
    assert (said.code, said.params["values"]) == ("scope.default_filter", "c-001")
    assert with_default_filters(known, applied, question) == applied
    assert without_placed(known, applied) == spec
    assert counted_without(known, spec) == {OURS}


def test_the_asker_s_scope_is_taken_off_wherever_among_the_conditions_it_stands():
    """An answer's condition written after the scope's: what is asked next is shown it alone."""
    known = orders_and_lines()
    of_product = Condition(table=LINE, column="product", op="=", value="p")
    spec = lines_of(filters=[OUR_ORDER, of_product], period=ORDERED_IN_JUNE, defaulted=[OURS])
    assert without_placed(known, spec) == lines_of(filters=[of_product], period=ORDERED_IN_JUNE)


def test_a_row_is_the_asker_s_by_the_one_it_names_on_the_relation_that_is_read():
    known = orders_and_lines(twice=True)
    moved_on = ORDERED | {"via": [MOVED]}
    moved = ORDERED_IN_JUNE | {"column": moved_on}
    applied = with_default_filters(known, lines_of(period=moved), "줄은 몇 개야?")
    assert [(c.table, c.via) for c in applied.filters] == [(ORDER, [MOVED])]
    # l4 and l5 were moved to c-001's order of June.
    assert counted(known, applied, ORDER_ROWS) == [(2,)]
    # A figure's own window by it holds that figure's rows by it, l5 a day past the window.
    soon = A_LINE | {"label": "soon", "window": SOON_SHIPPED | {"anchor": moved_on}}
    one = with_default_filters(known, lines_of(measures=[A_LINE, soon]), "줄은 몇 개야?")
    assert [(c.table, c.via) for c in one.measures[1].filters] == [(ORDER, [MOVED])]
    assert counted(known, one, ORDER_ROWS)[0][1] == 1
    # Read by both, it is theirs by both: l7 alone was theirs before it was moved to one of theirs.
    first = classed(IS_DONE | {"via": [f"{LINE}->{ORDER}"]})
    both = with_default_filters(known, lines_of(period=moved, dimensions=[first]), "줄은 몇 개야?")
    assert [c.via for c in both.filters] == [[MOVED], [f"{LINE}->{ORDER}"]]
    l7 = ("l7", "o2", "o1", "p", 7.0, date(2026, 7, 8))
    assert counted(known, both, ORDER_ROWS | {LINE: [*ORDER_ROWS[LINE], l7]}) == [("without", 1)]


def test_a_row_counted_while_another_of_its_thing_s_lasts_is_the_asker_s_by_that_thing():
    """Lines shipped on a day their order was noted on: whose the order is says whose they are."""
    on_the_day = {"table": NOTE, "start": "noted_at", "end": "noted_at", "per": ORDER}
    known, spec = orders_and_lines(), lines_of(during=on_the_day | {"column": SHIPPED})
    applied = with_default_filters(known, spec, "줄은 몇 개야?")
    assert [c.table for c in applied.filters] == [ORDER]
    again = ("n5", "o3", "c-002", date(2026, 6, 9))
    rows = ORDER_ROWS | {NOTE: [*ORDER_ROWS[NOTE], again]}
    assert counted(known, applied, rows) == [(1,)] and counted(known, spec, rows) == [(2,)]


def test_what_a_breakdown_by_memberships_counts_is_the_asker_s_by_the_thing_it_is_of():
    """Facts by the categories of the thing each is of: two of e1's, in both, and e2's in one."""
    of_e1 = TermRef(table=THINGS, column="alias", values=["alias-one"])
    known = with_memberships().model_copy(update={"terms": [ours(refers=[of_e1])]})
    applied = with_default_filters(known, by_memberships(), "분류별로 몇 건이야?")
    assert [(c.table, c.via) for c in applied.filters] == [
        (THINGS, by_memberships().dimensions[0].membership.entity.via)
    ]
    assert of_each(counted_by_memberships(known, applied)[1]) == {"a": 2, "b": 2}
    assert of_each(counted_by_memberships(known, by_memberships())[1]) == {"a": 3, "b": 2}


def test_a_funnel_s_rows_are_the_asker_s():
    """The orders noted, and noted again: o3 is by both customers, and by each once."""
    funnel = {"table": NOTE, "subject": "order_id", "time": "noted_at"}
    funnel["steps"] = [{"label": "noted"}, {"label": "again"}]
    known, spec = orders_and_lines(ours(refers=[THEIR_NOTES])), lines_of(measures=[], funnel=funnel)
    applied = with_default_filters(known, spec, "메모가 두 번 달린 주문은?")
    assert [c.table for c in applied.filters] == [NOTE]
    rows = ORDER_ROWS | {NOTE: MORE_NOTED}
    assert [n for _, _, n, _ in counted(known, applied, rows)] == [2, 0]
    assert [n for _, _, n, _ in counted(known, spec, rows)] == [3, 1]


def test_a_row_whose_own_table_says_whose_it_is_is_held_by_that_alone():
    """c-001's ticket on whatever device is its ticket, by the class of the device too."""
    of_svc_x = {"table": DEVICES, "column": "service", "op": "=", "value": "svc-x"}
    label = classed(of_svc_x) | {"table": TICKETS}
    a_ticket = A_DEVICE | {"table": TICKETS}
    applied = with_default_filters(
        knowing(), of_devices(measures=[a_ticket], dimensions=[label]), "티켓 수"
    )
    assert applied.filters == [OURS_THERE]
    # And in a figure's own window from its order's date.
    known = orders_and_lines(ours(refers=[THEIR_ORDERS, THEIR_NOTES]))
    soon = {"column": {"table": NOTE, "column": "noted_at"}, "anchor": ORDERED, "end_days": 5}
    spec = lines_of(measures=[A_LINE | {"table": NOTE, "window": soon}])
    applied = with_default_filters(known, spec, "메모는 몇 개야?")
    assert [c.table for c in applied.filters] == [NOTE] and applied.measures == spec.measures
    # Broken down by a row that is no one's, it is theirs by its own column alone still.
    tag = [column("note_id", "string", "identifier"), column("word", "string", "code")]
    tags = table("sales.tags", tag, key_columns=["note_id"], key_verified=True)
    tagged = {"tables": [*known.tables, tags]}
    tagged["joins"] = [*known.joins, join(NOTE, "sales.tags", ("note_id", "note_id"))]
    by_word = {"table": "sales.tags", "column": "word", "label": "word"}
    known, a_note = known.model_copy(update=tagged), A_LINE | {"table": NOTE}
    spec = lines_of(measures=[a_note], dimensions=[by_word], period=ORDERED_IN_JUNE)
    applied = with_default_filters(known, spec, "메모는 몇 개야?")
    assert [c.table for c in applied.filters] == [NOTE]
    rows = ORDER_ROWS | {NOTE: MORE_NOTED, "sales.tags": [("n1", "x"), ("n2", "x"), ("n4", "y")]}
    assert counted(known, applied, rows) == [("x", 1), ("y", 1)]


@pytest.mark.parametrize(("present", "of_ours"), [(True, 2), (False, 1)])
def test_a_row_is_whose_the_one_it_names_is_beside_rows_elsewhere_that_say_whose_they_are(
    present, of_ours
):
    """The lines of c-002's order are none of c-001's, whoever's the notes on it are."""
    known = orders_and_lines(ours(refers=[THEIR_ORDERS, THEIR_NOTES]))
    asked = lines_of(rows_in=[NOTED | {"present": present}])
    applied = with_default_filters(known, asked, "줄은 몇 개야?")
    assert [c.table for c in applied.filters] == [ORDER]
    assert [c.table for c in applied.rows_in[0].filters] == [NOTE]
    assert counted(known, applied, ORDER_ROWS | {NOTE: MORE_NOTED}) == [(of_ours,)]


def test_figures_of_rows_of_a_customer_and_of_none_are_each_the_asker_s_by_what_says_so():
    """Of the orders of June: the lines of c-001's order, and every note of c-001's."""
    known = orders_and_lines(ours(refers=[THEIR_ORDERS, THEIR_NOTES]))
    spec = lines_of(measures=[A_LINE, A_LINE | {"table": NOTE}], period=ORDERED_IN_JUNE)
    applied = with_default_filters(known, spec, "줄과 메모는 몇 개야?")
    assert [c.table for c in applied.filters] == [ORDER, NOTE]
    assert counted(known, applied, ORDER_ROWS | {NOTE: MORE_NOTED}) == [(2, 2)]
    assert counted(known, spec, ORDER_ROWS | {NOTE: MORE_NOTED}) == [(4, 3)]


@pytest.mark.parametrize(
    ("question", "scopes"),
    [
        ("c-002의 6월 줄 수", []),
        ("전체 고객사의 6월 줄 수", [every("고객사", "전체 고객사")]),
        ("lines ordered in June, of all customers", [every("customers", "all customers")]),
        ("우리 회사 제외 6월 줄 수", [left_out(OURS, "우리 회사 제외")]),
    ],
)
def test_a_row_of_no_customer_is_of_whom_the_question_says(question, scopes):
    known, spec = orders_and_lines(), lines_of(period=ORDERED_IN_JUNE, scopes=scopes)
    assert with_default_filters(known, spec, question) == spec
    [said] = lifted_notes(known, spec, question)
    assert said.code == "scope.default_filter_lifted"


# Homes near a store, as a person defines them (Near): each store is a customer's, no home is. Of
# c-001 is the one beside h1 alone, of c-002 those beside h2 and h3; h4 is near none, and where h5
# is nobody knows.
A_HOME = {"table": "re.homes", "aggregation": "count", "label": "n"}
DISTRICT = {"table": "re.homes", "column": "district", "label": "district"}
OF_STORES = TermRef(table="re.stores", column="customer_id", values=["c-001"])
OUR_STORES = Condition(table="re.stores", column="customer_id", op="=", value="c-001")
OF_E, OF_S = ({"table": "re.stores", "column": "brand", "op": "=", "value": b} for b in "ES")
PLACES = {
    "re.homes": [
        ("h1", 37.5, 127.0, "north"),
        ("h2", 37.6, 127.0, "north"),
        ("h3", 37.7, 127.0, "south"),
        ("h4", 38.9, 127.0, "south"),
        ("h5", None, 127.0, "south"),
    ],
    "re.stores": [
        ("e1", "E", 37.5, 127.001, "c-001"),
        ("e2", "E", 37.6, 127.001, "c-002"),
        ("s3", "S", 37.7, 127.001, "c-002"),
    ],
}


def homes_and_stores(*terms: TermKnowledge, label: str = "고객사") -> KnowledgeSnapshot:
    whose = column("customer_id", "string", "identifier", label=label, values=["c-001", "c-002"])
    homes = [*HOMES.columns, column("district", "string", "code", values=["north", "south"])]
    tables = [
        HOMES.model_copy(update={"columns": homes}),
        STORES.model_copy(update={"columns": [*STORES.columns, whose]}),
    ]
    is_a_store = ConceptBinding(table="re.stores", columns=["store_id"], identity=True)
    store = Concept(name="store", label="매장", bindings=[is_a_store])
    known = snapshot(tables, relation_types=[NEAR], terms=list(terms))
    return known.model_copy(update={"concepts": [store]})


def of_homes(*near: dict, **said) -> QuerySpec:
    close = [{"table": "re.homes", "target": "re.stores", "within_m": 500, **n} for n in near]
    return QuerySpec.model_validate(
        {"answerable": True, "measures": [A_HOME], "near": close, **said}
    )


@pytest.mark.parametrize(
    ("near", "of_ours", "of_everyone"),
    [
        ([{}], 1, 3),
        ([{"present": False}], 3, 1),
        ([{"filters": [OF_E]}], 1, 2),
        ([{"filters": [OF_S]}], 0, 1),
        ([{}, {"filters": [OF_S], "present": False}], 1, 2),
    ],
    ids=["near one", "near none", "of a brand", "of a brand none of ours is", "two at once"],
)
def test_what_the_counted_rows_are_near_is_the_asker_s(near, of_ours, of_everyone):
    """The homes near a store were those near any customer's, and the answer said nothing of it
    (2026-12-29: what the counted rows are near was no table the spec was held to read)."""
    known = homes_and_stores(ours(refers=[OF_STORES]))
    spec, question = of_homes(*near), "매장이 가까운 집 수"
    applied = with_default_filters(known, spec, question)
    assert applied.defaulted == [OURS]
    assert [n.filters[-1] for n in applied.near] == [OUR_STORES] * len(near)
    assert counted(known, applied, PLACES) == [(of_ours,)]
    assert counted(known, spec, PLACES) == [(of_everyone,)]
    [said] = default_filter_notes(known, applied)
    assert (said.code, said.params["values"]) == ("scope.default_filter", "c-001")
    # Placed once however often, and taken off as it was placed.
    assert with_default_filters(known, applied, question) == applied
    assert without_placed(known, applied) == spec


def test_what_the_counted_rows_are_near_is_the_asker_s_beside_their_own():
    """Each table's rows by its own column, once: what is near is none a thing has elsewhere."""
    near = of_devices(near=[{"table": DEVICES, "target": TICKETS, "within_m": 100}])
    applied = with_default_filters(knowing(), near, "디바이스 수")
    assert applied.filters == [OWN] and [n.filters for n in applied.near] == [[OURS_THERE]]
    # Of a default that names the counted rows' customer alone, only those are held.
    alone = with_default_filters(ours_on(ours().refers[0]), near, "디바이스 수")
    assert alone.filters == [OWN] and alone.near == near.near


@pytest.mark.parametrize(
    ("question", "scopes"),
    [
        ("c-002의 매장이 가까운 집 수", []),
        ("전체 고객사의 매장이 가까운 집 수", [every("고객사", "전체 고객사")]),
        ("homes near a store of any customer", [every("customer", "any customer")]),
        ("우리 회사 제외 매장이 가까운 집 수", [left_out(OURS, "우리 회사 제외")]),
    ],
)
def test_what_the_counted_rows_are_near_is_of_whom_the_question_says(question, scopes):
    known, spec = homes_and_stores(ours(refers=[OF_STORES])), of_homes({}, scopes=scopes)
    assert with_default_filters(known, spec, question) == spec
    [said] = lifted_notes(known, spec, question)
    assert said.code == "scope.default_filter_lifted"
    assert counted_without(known, spec) == {OURS}
    # A definition that names another's stores itself asks for theirs.
    theirs = OUR_STORES.model_copy(update={"value": "c-002"}).model_dump()
    of_theirs = of_homes({"filters": [theirs]})
    assert with_default_filters(known, of_theirs, "매장이 가까운 집 수") == of_theirs


UNSAID = {"value": None, "op": None}
OF_ANY = relation("store", "concept", **UNSAID)
OF_A_BRAND = relation("별마트", conditions=[brand("E")], **UNSAID)
ITS_CUSTOMER = DefinitionCondition(table="re.stores", column="customer_id", op="=", value="c-001")
OF_OURS = relation("우리 매장", conditions=[ITS_CUSTOMER], **UNSAID)
OUR_BRAND = ours(refers=[TermRef(table="re.stores", column="brand", values=["E"])])
OUR_BRAND.term = "우리 브랜드"


@pytest.mark.parametrize(
    ("near", "defaults"),
    [
        ([OF_ANY], [ours(refers=[OF_STORES])]),
        ([OF_A_BRAND], [ours(refers=[OF_STORES])]),
        ([OF_OURS], [ours(refers=[OF_STORES])]),
        ([OF_A_BRAND, OF_ANY], [ours(refers=[OF_STORES])]),
        ([OF_ANY], [ours(refers=[OF_STORES]), OUR_BRAND]),
    ],
    ids=["any store", "of a brand", "ours by the definition", "two distances", "two defaults"],
)
def test_a_distance_a_person_answered_is_not_asked_again_once_the_default_is_placed(near, defaults):
    """A definition that says no distance asks one, and an answer kept has the distance of what the
    definition names: a default the code placed there is none of the definition's."""
    known = homes_and_stores(*defaults, defined_by("역세권", *near))
    spec, question = of_homes(used_terms=["역세권"]), "역세권 집 수"
    metres = [120.0, 500.0][: len(near)]
    said = [
        {"term": f"역세권 · {r.target} 근처", "meaning": f"{m:g}m"}
        for r, m in zip(near, metres, strict=True)
    ]
    placed = with_definitions(known, spec, question, T, answered=said).spec
    assert [(n.within_m, n.answered) for n in placed.near] == [(m, True) for m in metres]
    kept = with_default_filters(known, placed, question)
    assert all(OUR_STORES in n.filters for n in kept.near)
    assert kept.defaulted == [t.term for t in defaults]
    again = with_definitions(known, kept, question, T)
    assert (again.asking, again.refused) == (None, None)
    assert again.spec.near == placed.near
    assert with_default_filters(known, again.spec, question) == kept


@pytest.mark.parametrize(
    ("question", "scopes"),
    [
        ("c-002의 티켓이 있는 디바이스 수", []),
        ("전체 고객사의 티켓이 있는 디바이스 수", [every("고객사", "전체 고객사")]),
        ("devices with a ticket, of all customers", [every("customers", "all customers")]),
        ("우리 회사 제외 티켓이 있는 디바이스 수", [left_out(OURS, "우리 회사 제외")]),
    ],
)
def test_what_a_thing_s_rows_come_to_is_of_whom_the_question_says(question, scopes):
    known, spec = knowing(), of_devices(EITHER, scopes=scopes)
    assert with_default_filters(known, spec, question) == spec
    lifted = lifted_notes(known, spec, question)
    elsewhere = of_devices(rows_in=[its_tickets()], scopes=scopes)
    assert lifted == lifted_notes(known, elsewhere, question)
    assert {n.code for n in lifted} == {"scope.default_filter_lifted"}
    # A definition that names another's rows itself asks for theirs.
    theirs = {"table": TICKETS, "column": "customer_id", "op": "=", "value": "c-002"}
    of_theirs = of_devices({"any_of": [{"thing_rows": its_tickets(filters=[theirs])}, NO_SERVICE]})
    assert with_default_filters(known, of_theirs, "티켓이 있는 디바이스 수") == of_theirs


def test_through_the_answer_the_spec_path_counts_the_default_and_says_so():
    from test_query import FakeModel

    from core.query.answer import answer

    written = devices().model_dump(mode="json", exclude={"defaulted", "combined"})
    ran: list[str] = []

    def run_sql(table_id, sql, *checked):
        ran.append(sql)
        return QueryResult(["n"], [["2"]], 0)

    given = answer(
        "svc-x 디바이스 수", knowing(), client=FakeModel(written), model_id="m",
        run_sql=run_sql, today=T,
    )  # fmt: skip
    assert given.status == "answered", given.message
    assert given.spec.defaulted == [OURS] and OWN in given.spec.filters
    assert "scope.default_filter" in [n.code for n in given.notes]
    assert "customer_id" in ran[-1]


def test_what_the_spec_path_is_about_to_compute_is_told_before_its_sql_runs():
    from test_query import FakeModel

    from core.query.answer import answer
    from core.query.spec_running import hearing_plans

    written = devices().model_dump(mode="json", exclude={"defaulted", "combined"})
    ran: list[str] = []
    heard: list[tuple[int, list[str], list[str]]] = []

    def run_sql(table_id, sql, *checked):
        ran.append(sql)
        return QueryResult(["n"], [["2"]], 0)

    def planned(spec, notes):
        terms = [str(n.params.get("term")) for n in notes if n.code == "scope.default_filter"]
        heard.append((len(ran), [m.metric or m.label for m in spec.measures], terms))

    with hearing_plans(planned):
        given = answer(
            "svc-x 디바이스 수", knowing(), client=FakeModel(written), model_id="m",
            run_sql=run_sql, today=T,
        )  # fmt: skip
    assert given.status == "answered", given.message
    # Heard once, its default filter's term with it, before any SQL ran.
    assert heard and heard[0][0] == 0 and heard[0][2] == [OURS] and heard[0][1]


def test_through_the_answer_a_breakdown_by_customer_is_counted_unscoped_and_says_so():
    from test_query import FakeModel

    from core.query.answer import answer

    written = devices(dimensions=[BY_CUSTOMER]).model_dump(
        mode="json", exclude={"defaulted", "combined"}
    )

    def run_sql(table_id, sql, *checked):
        return QueryResult(["d0", "n"], [["c-001", "2"], ["c-002", "2"]], 0)

    given = answer(
        "svc-x 디바이스 수", knowing(), client=FakeModel(written), model_id="m",
        run_sql=run_sql, today=T,
    )  # fmt: skip
    assert given.status == "answered", given.message
    assert given.spec.defaulted == [] and _codes(given) == ["scope.default_filter_lifted"]


def _taught(term: TermKnowledge) -> KnowledgeSnapshot:
    return apply_change(knowing(ours(marked=False)), TermAdd(term=term))


@pytest.mark.parametrize(
    ("refers", "code"),
    [
        ([], "term.default_filter_no_refers"),
        ([TermRef(table=DEVICES, column="customer_id")], "term.default_filter_ref"),
        ([TermRef(table=DEVICES, values=["c-001"])], "term.default_filter_ref"),
        ([TermRef(table="dw.nowhere", column="customer_id", values=["c-001"])], "_table"),
        ([TermRef(table=DEVICES, column="nothing", values=["c-001"])], "_column"),
    ],
)  # fmt: skip
def test_a_default_filter_must_name_a_table_a_column_and_values(refers, code):
    term = ours().model_copy(update={"refers": refers})
    with pytest.raises(EditError, match=code):
        _taught(term)


def test_a_column_holds_one_default_filter_and_a_family_default_is_kept_apart():
    known = _taught(ours())
    assert next(t for t in known.terms if t.term == OURS).default_filter
    twin = ours().model_copy(update={"term": "본사"})
    with pytest.raises(EditError, match=r"term\.default_filter_taken"):
        apply_change(known, TermAdd(term=twin))
    with pytest.raises(EditError, match=r"term\.default_filter_and_scope"):
        apply_change(known, TermUpdate(term=OURS, default_scope=True))


def test_a_person_marks_an_existing_term_with_the_update_and_unmarks_it_so():
    known = knowing(ours(marked=False))
    marked = apply_change(known, TermUpdate(term=OURS, default_filter=True))
    assert next(t for t in marked.terms if t.term == OURS).default_filter
    unmarked = apply_change(marked, TermUpdate(term=OURS, default_filter=False))
    assert not next(t for t in unmarked.terms if t.term == OURS).default_filter
    assert "default_filter" not in known.terms[0].model_dump()  # additive: unset not stored
    change = TermUpdate.model_validate(
        {"kind": "term.update", "term": OURS, "default_filter": True}
    )
    assert change.default_filter is True


def test_a_metric_holding_the_column_to_values_of_its_own_names_them():
    from core.analysis.interpret import Filter
    from core.knowledge.model import MetricKnowledge

    theirs = MetricKnowledge(
        id=f"{DEVICES}.partner_devices",
        name="partner_devices",
        label="협력사 디바이스 수",
        table=DEVICES,
        aggregation="count",
        target_column=None,
        time_column=None,
        filters=[Filter(column="customer_id", op="=", value="c-002")],
    )
    known = knowing().model_copy(update={"metrics": [theirs]})
    asked = QuerySpec(
        answerable=True, measures=[Measure(metric=theirs.id, label="n")], filters=[SVC_X]
    )
    assert with_default_filters(known, asked, "svc-x 협력사 디바이스 수") == asked


# The direct path (the model's SQL) and Ontop over the referred tables: SQL leaving the
# default out is written again with it required, or passed on; never silently unfiltered.
LOOSE = 'SELECT count(*) AS "n" FROM "dw"."devices" WHERE "service" = \'svc-x\''
HELD = LOOSE + " AND \"customer_id\" = 'c-001'"
SUMMED = (
    'SELECT (SELECT count(*) FROM "dw"."devices") + (SELECT count(*) FROM "dw"."tickets") AS "n"'
)


class Writing:
    """A model answering a spec it cannot say, then each SQL in turn (the direct path)."""

    def __init__(self, *sqls: str, scopes: list[StatedScope] = ()):
        self.sqls, self.calls = list(sqls), []
        self.scopes = [s.model_dump() for s in scopes]

    def converse(self, **request):
        self.calls.append(request)
        names = {t["toolSpec"]["name"] for t in request.get("toolConfig", {}).get("tools", [])}
        if any("sql" in n for n in names) and self.sqls:
            said = {"answerable": True, "sql": self.sqls.pop(0), "reason": ""}
        else:
            said = {"answerable": False, "unsupported": "재집계", "reason": "표현 못 함"}
            if self.scopes:
                said["scopes"] = self.scopes
        return {
            "output": {"message": {"content": [{"toolUse": {"input": said}}]}},
            "usage": {"inputTokens": 10, "outputTokens": 5},
        }


def _direct(
    question: str,
    *sqls: str,
    known=None,
    ontop: PathAnswer | None = None,
    scopes: list[StatedScope] = (),
):
    from core.query.answer import answer
    from core.query.direct import answer_directly
    from core.query.path import Path as LaterPath

    known = known or knowing()
    model, ran = Writing(*sqls, scopes=scopes), []

    def run_sql(table_id, sql, *checked):
        ran.append(sql)
        return QueryResult(["n"], [["2"]], 0)

    def direct(q, seen, periods):
        return answer_directly(q, seen, client=model, model_id="m", run_sql=run_sql, today=T)

    later = [LaterPath("direct", direct)]
    if ontop is not None:
        later.insert(0, LaterPath("ontop", lambda *_: ontop))
    given = answer(
        question, known, client=model, model_id="m", run_sql=run_sql, today=T, later=later
    )
    return given, model, ran


def _codes(given) -> list[str]:
    return [n.code for n in given.notes if n.code.startswith("scope.default_filter")]


def test_direct_sql_leaving_the_default_out_is_written_again_with_it_required():
    from test_query import told

    given, model, ran = _direct("svc-x 디바이스 수", LOOSE, HELD)
    assert (given.status, given.engine) == ("answered", "direct"), given.message
    assert ran == [HELD]  # the unfiltered SQL never ran
    sent = told(model.calls[-1])
    assert "scope.default_filter" in sent and "dw.devices.customer_id = 'c-001'" in sent
    assert _codes(given) == ["scope.default_filter"]


@pytest.mark.parametrize(
    "question", ["디바이스와 티켓 수 합계", "전체 지역 디바이스와 티켓 수 합계"]
)
def test_direct_sql_written_unfiltered_twice_is_never_run(question):
    # The live case: each table counted and added, no customer named; "every region" is
    # not every customer (all_scopes), the default still holds.
    given, _, ran = _direct(question, SUMMED, SUMMED)
    assert given.status == "not_answerable", given.message
    assert ran == [] and given.rows == []
    assert given.refusal.code == "scope.default_filter_unapplied"


@pytest.mark.parametrize(
    ("question", "scopes"),
    [
        ("c-002 고객사의 svc-x 디바이스 수", []),
        # The intent's reading of the question, kept for the paths after it.
        ("전체 고객사 svc-x 디바이스 수", [every("고객사", "전체 고객사")]),
    ],
)
def test_a_named_customer_or_all_customers_leaves_direct_sql_as_written(question, scopes):
    given, _, ran = _direct(question, LOOSE, HELD, scopes=scopes)
    assert given.status == "answered" and ran == [LOOSE], given.message
    assert _codes(given) == ["scope.default_filter_lifted"]


def test_a_join_on_the_column_is_no_condition_on_it():
    joined = (
        'SELECT count(*) FROM "dw"."tickets" t JOIN "dw"."devices" d '
        'ON t."customer_id" = d."customer_id" WHERE d."customer_id" IS NOT NULL'
    )
    [said] = unapplied_notes(knowing(), "티켓 수", {TICKETS}, joined)
    assert said.code == "scope.default_filter_unapplied"


def test_ontop_sql_leaving_the_default_out_passes_to_the_direct_path():
    from core.query.read import answer_read

    known = knowing()
    ontop = PathAnswer(
        status="answered", sql=LOOSE, columns=["n"], rows=[["4"]],
        read=answer_read(known, LOOSE, None),
    )  # fmt: skip
    given, _, ran = _direct("svc-x 디바이스 수", HELD, ontop=ontop)
    assert (given.engine, ran) == ("direct", [HELD])
    assert "scope.default_filter_unapplied" in [f.kind for f in given.fallthrough]
    assert _codes(given) == ["scope.default_filter"]
    # No path after it answers: the unfiltered result is never a fallback.
    given, _, _ = _direct("svc-x 디바이스 수", ontop=ontop)
    assert given.status == "not_answerable" and given.rows == []
    assert given.refusal.code == "scope.default_filter_unapplied"


# The reviewer (review.py) is told the asker's default scope, and a doubt of that scope
# alone is not one: a correct answer is never turned away for an "extra condition".
SCOPE_DOUBT = {
    "answers": False,
    "problem": "질문에 없는 고객 조건이 추가됨",
    "kind": "condition_extra",
    "column": "dw.devices.customer_id",
}


class Reviewed:
    """A model writing one spec, then reviewing with each verdict in turn."""

    def __init__(self, spec: QuerySpec, *verdicts: dict):
        self.spec = spec.model_dump(mode="json", exclude={"defaulted", "combined"})
        self.verdicts, self.reviews = list(verdicts), []

    def converse(self, **request):
        if request["toolConfig"]["tools"][0]["toolSpec"]["name"] == "record_review":
            self.reviews.append(request)
            said = self.verdicts.pop(0) if self.verdicts else {"answers": True}
        else:
            said = self.spec
        return {
            "output": {"message": {"content": [{"toolUse": {"input": said}}]}},
            "usage": {"inputTokens": 10, "outputTokens": 5},
        }


def _reviewed_answer(model: Reviewed, later=(), known: KnowledgeSnapshot | None = None):
    from core.query.answer import answer

    return answer(
        "svc-x 디바이스 수", known or knowing(), client=model, model_id="m",
        run_sql=lambda *_: QueryResult(["n"], [["2"]], 0), today=T,
        later=list(later), check=True,
    )  # fmt: skip


def test_the_reviewer_is_told_the_default_scope_and_a_doubt_of_it_alone_is_ignored():
    import json

    from core.query.review import system

    model = Reviewed(devices(), SCOPE_DOUBT, SCOPE_DOUBT)
    given = _reviewed_answer(model)
    assert (given.status, given.engine, given.fallthrough) == ("answered", "queryspec", [])
    [reviewed] = model.reviews  # one review, the doubt ignored: no reading again
    told = json.loads(reviewed["messages"][0]["content"][0]["text"])["read_as"]
    assert told["default_scope"] == [
        {"term": OURS, "column": "dw.devices.customer_id", "values": ["c-001"]}
    ]
    assert "defaulted" not in told and "default_scope" in system()
    # Its tail (the column alone, quoted as SQL writes it) is the same column.
    tail = SCOPE_DOUBT | {"column": '"customer_id"'}
    assert _reviewed_answer(Reviewed(devices(), tail)).fallthrough == []


def test_a_doubt_of_another_condition_still_counts_beside_the_default_scope():
    other = SCOPE_DOUBT | {"column": "dw.devices.state", "problem": "상태 조건이 추가됨"}
    model = Reviewed(devices(), other)
    given = _reviewed_answer(model)
    assert len(model.reviews) == 2  # doubted: read again, reviewed again
    assert given.status == "answered"
    # A reading counted with no default is told none.
    from core.query.review import read_of

    assert "default_scope" not in read_of(devices(), knowing())


def test_a_later_path_s_sql_holding_the_default_is_reviewed_with_it_too():
    import json

    from core.query.path import Path as LaterPath
    from core.query.read import answer_read

    known = knowing()
    held = PathAnswer(
        status="answered", sql=HELD, columns=["n"], rows=[["2"]],
        read=answer_read(known, HELD, None),
    )  # fmt: skip
    unplanned = QuerySpec(answerable=False, unsupported="재집계", reason="표현 못 함")
    model = Reviewed(unplanned, SCOPE_DOUBT)
    given = _reviewed_answer(model, [LaterPath("ontop", lambda *_: held)])
    assert (given.status, given.engine) == ("answered", "ontop"), given.message
    assert "doubted" not in [f.kind for f in given.fallthrough]
    [reviewed] = model.reviews
    told = json.loads(reviewed["messages"][0]["content"][0]["text"])["read_as"]
    assert told["default_scope"][0]["column"] == "dw.devices.customer_id"


# Tables the knowledge keeps by an id that is no name of their source's: the reviewer writes
# a column as the SQL does, by the source's name.
BY_ID = {name: "table_" + f"{i:032x}" for i, name in enumerate((DEVICES, TICKETS, SERVICES), 1)}


@pytest.mark.parametrize("path", ["queryspec", "ontop"])
def test_the_default_scope_of_a_table_kept_by_an_id_is_known_by_either_of_its_names(path):
    import json

    from core.knowledge.identifier_references import remap_references
    from core.query.path import Path as LaterPath
    from core.query.read import answer_read

    known = remap_references(knowing(), BY_ID)
    unplanned = QuerySpec(answerable=False, unsupported="재집계", reason="표현 못 함")
    held = PathAnswer(
        status="answered", sql=HELD, columns=["n"], rows=[["2"]],
        read=answer_read(known, HELD, None),
    )  # fmt: skip
    later = [LaterPath("ontop", lambda *_: held)] if path == "ontop" else []
    spec = remap_references(devices(), BY_ID) if path == "queryspec" else unplanned
    for said in ("dw.devices.customer_id", "customer_id", f"{BY_ID[DEVICES]}.customer_id"):
        model = Reviewed(spec, SCOPE_DOUBT | {"column": said}, SCOPE_DOUBT)
        given = _reviewed_answer(model, later, known)
        assert (given.status, given.engine) == ("answered", path), said
        assert "doubted" not in [f.kind for f in given.fallthrough], said
        [reviewed] = model.reviews  # one review, the doubt ignored: no reading again
        told = json.loads(reviewed["messages"][0]["content"][0]["text"])["read_as"]
        assert told["default_scope"] == [
            {
                "term": OURS,
                "column": f"{BY_ID[DEVICES]}.customer_id",
                "values": ["c-001"],
                "in_sql": "dw.devices.customer_id",
            }
        ]
    # The like-named column of a table it does not hold here is another: still doubted.
    other = SCOPE_DOUBT | {"column": "dw.tickets.customer_id"}
    given = _reviewed_answer(Reviewed(spec, other, other), later, known)
    assert "condition_extra" in [f.difference for f in given.fallthrough]


# One population split across tables (a region per table), each with its own customer
# column: the default refers each, and each table's figure is counted held to its own
# share (resolve._part_spec), never refused for a sibling's column, never unscoped.
#
# Hand computations (c-001 the default customer):
#     region a: a1 c-001 svc-x, a2 c-001 svc-y, a3 c-002 svc-x   -> 2 (all: 3)
#     region b: b1 c-001 svc-x, b2 c-002 svc-x, b3 c-001 svc-y, b4 c-001 svc-x -> 3 (all: 4)
#     by tier (svc-x gold, svc-y free): a gold 1, free 1; b gold 2, free 1
REGION_A, REGION_B = "dw.devices_a", "dw.devices_b"


def _region(id_: str):
    return table(
        id_,
        [
            column("device_id", "string", "identifier"),
            column("customer_id", "string", "identifier", label="고객사"),
            column("service", "string", "code", label="서비스"),
        ],
        role="dimension",
        key_columns=["device_id"],
        key_verified=True,
    )


def _regions(term: TermKnowledge | None = None) -> KnowledgeSnapshot:
    services = next(t for t in _tables() if t.id == SERVICES)
    return snapshot(
        [_region(REGION_A), _region(REGION_B), services],
        [
            join(REGION_A, SERVICES, ("service", "service")),
            join(REGION_B, SERVICES, ("service", "service")),
        ],
        terms=[term or ours(refers=[_refer(REGION_A), _refer(REGION_B)])],
    )


def _refer(id_: str) -> TermRef:
    return TermRef(table=id_, column="customer_id", values=["c-001"])


REGION_ROWS = {
    REGION_A: [("a1", "c-001", "svc-x"), ("a2", "c-001", "svc-y"), ("a3", "c-002", "svc-x")],
    REGION_B: [
        ("b1", "c-001", "svc-x"),
        ("b2", "c-002", "svc-x"),
        ("b3", "c-001", "svc-y"),
        ("b4", "c-001", "svc-x"),
    ],
    SERVICES: ROWS[SERVICES],
}
BY_TIER = Dimension(table=SERVICES, column="tier", label="등급")


def _each_region(*dimensions: Dimension) -> QuerySpec:
    return QuerySpec(
        answerable=True,
        measures=[
            Measure(table=REGION_A, aggregation="count", label="a"),
            Measure(table=REGION_B, aggregation="count", label="b"),
        ],
        dimensions=list(dimensions),
    )


def _region_counted(known: KnowledgeSnapshot, spec: QuerySpec) -> list[tuple]:
    compiled = compile_plan(known, spec, today_is=T)
    ran = [list(r) for r in _ran(loaded(known, REGION_ROWS), compiled.sql)]
    own, _ = answer_rows(compiled, ran)
    return sorted(tuple(_plain(v) for v in r) for r in own)


def _held(id_: str) -> Condition:
    return Condition(table=id_, column="customer_id", op="=", value="c-001")


def _alone(spec: QuerySpec, i: int) -> QuerySpec:
    """The spec's i-th region counted alone, its condition written by hand."""
    m = spec.measures[i]
    return spec.model_copy(update={"measures": [m], "filters": [_held(m.table or "")]})


@pytest.mark.parametrize(
    ("dimensions", "scoped", "unscoped"),
    [
        ((), [(2, 3)], [(3, 4)]),
        ((BY_TIER,), [("free", 1, 1), ("gold", 1, 2)], [("free", 1, 1), ("gold", 2, 3)]),
    ],
)
def test_each_table_of_a_split_population_is_held_to_its_own_default_by_hand(
    dimensions, scoped, unscoped
):
    known = _regions()
    asked = _each_region(*dimensions)
    applied = with_default_filters(known, asked, "지역별 디바이스 수")
    assert applied.defaulted == [OURS]
    assert [(c.table, c.value) for c in applied.filters] == [
        (REGION_A, "c-001"),
        (REGION_B, "c-001"),
    ]
    # Each part reads its own region's customer column: the hand computation, and each
    # region counted alone with its condition written by hand.
    assert _region_counted(known, applied) == scoped
    alone = [_region_counted(known, _alone(asked, i)) for i in (0, 1)]
    assert [(*a, b[-1]) for a, b in zip(*alone, strict=True)] == scoped
    assert _region_counted(known, asked) == unscoped


def test_a_part_that_names_its_customer_as_another_table_does_is_held_to_the_scope():
    # Region b's customer is a registered one, and a ticket's is too: the tickets counted are
    # those of the asker's, though they are of neither region. Region a's customer is related
    # to nothing, and says nothing of them.
    customers = table(
        "dw.customers",
        [column("customer_id", "string", "identifier"), column("name", "string", "attribute")],
        role="dimension",
        key_columns=["customer_id"],
        key_verified=True,
    )
    tickets = next(t for t in _tables() if t.id == TICKETS)
    by_id = ("customer_id", "customer_id")
    known = snapshot(
        [_region(REGION_A), _region(REGION_B), tickets, customers],
        [join(of, "dw.customers", by_id) for of in (REGION_B, TICKETS)],
        terms=[ours(refers=[_refer(REGION_A), _refer(REGION_B)])],
    )
    spec = _each_region()
    spec.measures.append(Measure(table=TICKETS, aggregation="count", label="t"))
    applied = with_default_filters(known, spec, "지역별 디바이스와 티켓 수")
    assert [c.table for c in applied.filters] == [REGION_A, REGION_B]
    rows = {
        REGION_A: [("a1", "c-001", "x"), ("a2", "c-002", "x")],
        REGION_B: [("b1", "c-001", "x"), ("b2", "c-001", "y"), ("b3", "c-002", "x")],
        TICKETS: [
            ("t1", "a1", "c-001"), ("t2", "b1", "c-001"), ("t3", "b2", "c-001"),
            ("t4", "b3", "c-002"),
        ],
        "dw.customers": [("c-001", "one"), ("c-002", "two")],
    }  # fmt: skip
    planned = compile_plan(known, applied, today_is=T)
    got, _ = answer_rows(planned, _ran(loaded(known, rows), planned.sql))
    assert [tuple(_plain(v) for v in r) for r in got] == [(1, 2, 3)]


def test_a_table_out_of_reach_of_the_default_is_still_refused_not_dropped():
    from core.query.plan import PlanRefusal

    # Only region a's customer is the default: region b holds no share of its own, so a
    # condition on a's column it cannot read is refused, as any condition out of reach.
    known = _regions(ours(refers=[_refer(REGION_A)]))
    applied = with_default_filters(known, _each_region(), "지역별 디바이스 수")
    assert [c.table for c in applied.filters] == [REGION_A]
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(known, applied, today_is=T)
    assert refused.value.code == "across.unreachable"
    # Written twice on a's column, neither is a share of b's.
    twice = [*applied.filters, applied.filters[0].model_copy()]
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(known, applied.model_copy(update={"filters": twice}), today_is=T)
    assert refused.value.code == "across.unreachable"
    # Region b's own condition of another kind is no share of the default: still refused.
    service = Condition(table=REGION_B, column="service", op="=", value="svc-x")
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(
            known, applied.model_copy(update={"filters": [*applied.filters, service]}), today_is=T
        )
    assert refused.value.code == "across.unreachable"
    # A condition a person wrote (not a default) on a sibling's column: refused as before.
    held = _each_region().model_copy(update={"filters": [_held(REGION_A), _held(REGION_B)]})
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(_regions(), held, today_is=T)
    assert refused.value.code == "across.unreachable"


def test_through_the_answer_a_figure_the_default_cannot_reach_is_never_answered_unscoped():
    from test_query import FakeModel

    from core.query.answer import answer

    known = _regions(ours(refers=[_refer(REGION_A)]))
    written = _each_region().model_dump(mode="json", exclude={"defaulted", "combined"})
    ran: list[str] = []

    def run_sql(table_id, sql, *checked):
        ran.append(sql)
        return QueryResult(["a", "b"], [["3", "4"]], 0)

    given = answer(
        "지역별 디바이스 수", known, client=FakeModel(written), model_id="m",
        run_sql=run_sql, today=T,
    )  # fmt: skip
    assert given.status != "answered" and ran == []  # the unscoped SQL never ran
    assert given.refusal is not None and given.refusal.code == "across.unreachable"
    [fell] = given.fallthrough
    assert (fell.kind, fell.code) == (DEFAULT_UNAPPLIED, "across.unreachable")
    assert _codes(given) == ["scope.default_filter_unreached"]
    assert OURS in given.message


def test_a_figure_the_default_cannot_reach_is_refused_in_the_question_s_language():
    from test_query import FakeModel

    from core.query.answer import answer
    from core.query.refusals import to_person

    known = _regions(ours(refers=[_refer(REGION_A)]))
    written = _each_region().model_dump(mode="json", exclude={"defaulted", "combined"})
    given = answer(
        "Devices by region", known, client=FakeModel(written), model_id="m",
        run_sql=lambda *_: QueryResult(["a", "b"], [["3", "4"]], 0), today=T,
    )  # fmt: skip
    assert given.refusal is not None and given.refusal.code == "across.unreachable"
    # The refusal as the English screen says it; the default it was refused by stays the
    # answer's note, said by its code.
    assert given.message == to_person("across.unreachable", given.refusal.params, "en")
    assert _codes(given) == ["scope.default_filter_unreached"]


def test_a_spec_refused_by_its_default_passes_to_a_later_path_that_holds_it():
    known = _regions(ours(refers=[_refer(REGION_A)]))
    written = _each_region().model_dump(mode="json", exclude={"defaulted", "combined"})
    loose = 'SELECT count(*) FROM "dw"."devices_a"'
    held = loose + " WHERE \"customer_id\" = 'c-001'"
    given, _, ran = _spec_then_direct(known, written, loose, held)
    assert (given.status, given.engine) == ("answered", "direct"), given.message
    assert ran == [held]
    assert given.fallthrough[0].kind == "scope.default_filter_unapplied"
    assert _codes(given) == ["scope.default_filter"]


def _spec_then_direct(known, written, *sqls, question="지역 a 디바이스 수", ontop=None):
    """The spec path given `written`, then the direct path writing each SQL in turn; `ontop`: the
    answer of the path between them."""
    from core.query.answer import answer
    from core.query.direct import answer_directly
    from core.query.path import Path as LaterPath

    model, ran = WritingAfter(written, *sqls), []

    def run_sql(table_id, sql, *checked):
        ran.append(sql)
        return QueryResult(["n"], [["2"]], 0)

    def direct(q, seen, periods):
        return answer_directly(q, seen, client=model, model_id="m", run_sql=run_sql, today=T)

    later = [LaterPath("direct", direct)]
    if ontop is not None:
        later.insert(0, LaterPath("ontop", lambda *_: ontop))
    given = answer(
        question, known, client=model, model_id="m", run_sql=run_sql, today=T, later=later
    )
    return given, model, ran


# Whose a ticket is may be said by its device alone: a service's tickets are those of its devices
# (RowsHaving.by). Both services have one, and of c-002's devices d4 of svc-x does.
BY_ITS_DEVICE = {
    "table": TICKETS,
    "subject": SERVICES,
    "within": "ever",
    "having": {
        "aggregation": "made",
        "figures": [{"aggregation": "count"}],
        "by": {"table": DEVICES, "column": "service"},
        **SOME,
    },
}
A_SERVICE = {"table": SERVICES, "aggregation": "count", "label": "services"}
ITS_CLASS = {"branches": [{"label": "with", "when": {"thing_rows": BY_ITS_DEVICE}}]}
EACH_SERVICE = {
    "measures": [A_SERVICE],
    "dimensions": [SERVICE | {"table": SERVICES}],
    "filters": [{"any_of": [{"thing_rows": BY_ITS_DEVICE}]}],
}
# Each as it is asked, how many there are and how many of c-002's.
BY_FORM: dict[str, tuple[dict, list, list]] = {
    "rows elsewhere": ({"rows_in": [BY_ITS_DEVICE]}, [(2,)], [(1,)]),
    "either": ({"filters": EACH_SERVICE["filters"]}, [(2,)], [(1,)]),
    "a label's": (
        {
            "dimensions": [
                {"table": SERVICES, "label": "class", "labels": ITS_CLASS | {"otherwise": "none"}}
            ]
        },
        [("with", 2)],
        [("none", 1), ("with", 1)],
    ),
    "an inner query's": (
        {
            "over": EACH_SERVICE,
            "measures": [{"table": "over", "aggregation": "count", "label": "n"}],
        },
        [(2,)],
        [(1,)],
    ),
}


def theirs_on(*tables: str, label: str = "고객사", more: Sequence[TermKnowledge] = ()):
    """The knowledge of a default c-002, on the customer column of those tables."""
    refers = [TermRef(table=t, column="customer_id", values=["c-002"]) for t in tables]
    joins = [
        join(TICKETS, DEVICES, ("device_id", "device_id")),
        join(DEVICES, SERVICES, ("service", "service")),
    ]
    known = snapshot(_tables(), joins, terms=[ours(refers=refers), *more])
    for t in known.tables:
        for c in t.columns:
            if c.name == "customer_id":
                c.label = label
    return known


@pytest.mark.parametrize("form", list(BY_FORM))
def test_rows_whose_parent_says_whose_they_are_are_the_asker_s_by_the_parent_s_default(form):
    """They were counted for every customer, and the answer said nothing of it."""
    said, of_everyone, of_theirs = BY_FORM[form]
    spec, question = of_devices(**({"measures": [A_SERVICE]} | said)), "티켓이 있는 서비스 수"
    known = theirs_on(DEVICES)
    applied = with_default_filters(known, spec, question)
    assert applied.defaulted == [OURS] and default_filter_notes(known, applied)
    # No plan holds the device's customer there, and it is not counted without it.
    with pytest.raises(ResolveError) as refused:
        compile_plan(known, applied, today_is=T)
    assert refused.value.code == "rows_in.filter_table"
    assert with_default_filters(known, applied, question) == applied
    assert without_placed(known, applied) == spec
    # Asked of every customer, of another or with no default, it is the plan's as it was.
    for asked, scopes in (
        ("전체 고객사의 티켓이 있는 서비스 수", [every("고객사", "전체 고객사")]),
        ("c-001의 티켓이 있는 서비스 수", []),
    ):
        wide = spec.model_copy(update={"scopes": scopes})
        assert with_default_filters(known, wide, asked) == wide
        assert {n.code for n in lifted_notes(known, wide, asked)} == {"scope.default_filter_lifted"}
    unmarked = known.model_copy(update={"terms": [ours(marked=False)]})
    assert with_default_filters(unmarked, spec, question) == spec
    assert counted(known, spec) == of_everyone
    # Another default on the tickets themselves says nothing of whose device they are of.
    desk = TermRef(table=TICKETS, column="ticket_id", values=["t3"])
    ours_too = ours(refers=[desk]).model_copy(update={"term": "우리 창구"})
    both = with_default_filters(theirs_on(DEVICES, more=[ours_too]), spec, question)
    assert both.defaulted == [OURS, "우리 창구"]
    of_tables = [[c.table for c in r.filters] for r in (*both.rows_in, *things_asked(both))]
    assert of_tables == [[DEVICES, TICKETS]]
    # Nor does one on the services: it holds which of them are counted.
    gold = ours(refers=[TermRef(table=SERVICES, column="tier", values=["gold"])])
    of_gold = with_default_filters(known.model_copy(update={"terms": [gold]}), spec, question)
    assert of_gold.defaulted == [OURS]
    assert [r.filters for r in (*of_gold.rows_in, *things_asked(of_gold))] == [[]]
    # Where the tickets say it themselves they are held by their own column, and answered.
    for tables in ((TICKETS,), (DEVICES, TICKETS)):
        known = theirs_on(*tables)
        applied = with_default_filters(known, spec, question)
        rows = [*applied.rows_in, *things_asked(applied)]
        assert [[(c.table, c.column) for c in r.filters] for r in rows] == [
            [(TICKETS, "customer_id")]
        ]
        assert counted(known, applied) == of_theirs


OF_TICKETED = {
    "ko": {
        "word": "문의된 서비스", "label": "고객사", "asked": "문의된 서비스는 몇 개야?",
        "wide": "모든 고객사의 문의된 서비스는 몇 개야?", "every": "모든 고객사",
    },
    "en": {
        "word": "ticketed service", "label": "customer",
        "asked": "How many ticketed services are there?",
        "wide": "How many ticketed services are there for all customers?", "every": "all customers",
    },
    "ja": {
        "word": "問い合わせのあったサービス", "label": "顧客",
        "asked": "問い合わせのあったサービスはいくつ?",
        "wide": "すべての顧客で問い合わせのあったサービスはいくつ?", "every": "すべての顧客",
    },
}  # fmt: skip
ITS_SERVICES = (
    'SELECT count(DISTINCT d."service") FROM "dw"."tickets" t '
    'JOIN "dw"."devices" d ON d."device_id" = t."device_id"'
)
THEIR_SERVICES = ITS_SERVICES + " WHERE d.\"customer_id\" = 'c-002'"


@pytest.mark.parametrize("language", list(OF_TICKETED))
def test_a_definition_told_by_the_parent_s_rows_is_left_to_a_path_that_holds_the_default(language):
    from core.query.read import answer_read

    said = OF_TICKETED[language]
    ticketed = HeldDefinition(
        id="doc:ticketed",
        kind="condition",
        term=said["word"],
        words=said["word"],
        table=SERVICES,
        whole=True,
        rows_in=[RowsIn.model_validate(BY_ITS_DEVICE)],
    )
    known = theirs_on(DEVICES, label=said["label"], more=[term(ticketed)])
    of_it = [{"definition": ticketed.id}]
    written = {"answerable": True, "measures": [A_SERVICE], "filters": of_it}

    def by_ontop(sql: str, services: str) -> PathAnswer:
        read = answer_read(known, sql, None)
        return PathAnswer(status="answered", sql=sql, columns=["n"], rows=[[services]], read=read)

    def left(given) -> list[str]:
        """Why the plan left it, and what the path after it says of the default."""
        assert given.status == "answered", given.message
        return [given.engine, given.fallthrough[0].kind, *_codes(given)]

    unapplied, kept = "scope.default_filter_unapplied", "scope.default_filter"
    ask = partial(_spec_then_direct, known, written, question=said["asked"])
    # SQL that counts every customer's is never run, nor an answer of it kept.
    given, _, ran = ask(ITS_SERVICES, THEIR_SERVICES)
    assert left(given) == ["direct", unapplied, kept] and ran == [THEIR_SERVICES]
    given, _, ran = ask(THEIR_SERVICES, ontop=by_ontop(ITS_SERVICES, "2"))
    assert left(given) == ["direct", unapplied, kept] and ran == [THEIR_SERVICES]
    given, _, ran = ask(ontop=by_ontop(THEIR_SERVICES, "1"))
    assert left(given) == ["ontop", unapplied, kept] and (given.rows, ran) == ([["1"]], [])
    # Asked of every customer the plan answers it, and says so.
    wide = written | {"scopes": [every(said["every"], said["every"]).model_dump()]}
    given, _, ran = _spec_then_direct(known, wide, question=said["wide"])
    assert (given.status, given.engine) == ("answered", "queryspec"), given.message
    assert given.fallthrough == [] and _codes(given) == ["scope.default_filter_lifted"]
    assert len(ran) == 1 and "customer_id" not in ran[0]


class WritingAfter(Writing):
    """Writing whose spec path is given a spec of its own."""

    def __init__(self, written: dict, *sqls: str):
        super().__init__(*sqls)
        self.written = written

    def converse(self, **request):
        names = {t["toolSpec"]["name"] for t in request.get("toolConfig", {}).get("tools", [])}
        if any("sql" in n for n in names):
            return super().converse(**request)
        self.calls.append(request)
        return {
            "output": {"message": {"content": [{"toolUse": {"input": self.written}}]}},
            "usage": {"inputTokens": 10, "outputTokens": 5},
        }


# Where a default is decided is where it is placed, a term is lifted whole, a negation
# turns only the words beside it, a null test is no value. Hand computations on ROWS
# (c-001 the default customer):
#     tickets of svc-x devices: t1 (d1, c-001), t3 (d4, c-002) -> all 2, c-001's 1
#     tickets by customer: c-001 2 (t1, t2), c-002 1 (t3)
#     devices not of svc-y: c-001 d1, d2; c-002 d4, d5 -> c-001's 2, all 4
#     svc-x devices with a customer: d1, d2 (c-001), d4, d5 -> c-001's 2, all 4


def test_a_default_decided_for_a_figure_s_own_condition_is_placed_there_and_said_so():
    from core.query.default_filter import placed_refs

    known = knowing(ours(refers=[TermRef(table=DEVICES, column="customer_id", values=["c-001"])]))
    tickets = Measure(table=TICKETS, aggregation="count", label="t", filters=[SVC_X])
    asked = QuerySpec(answerable=True, measures=[tickets])
    applied = with_default_filters(known, asked, "svc-x 디바이스의 티켓 수")
    assert applied.defaulted == [OURS]
    assert [(c.table, c.column) for c in applied.measures[0].filters] == [
        (DEVICES, "service"),
        (DEVICES, "customer_id"),
    ]
    assert counted(known, applied) == [(1,)]
    # Said scoped only as placed: every noted term holds its condition somewhere.
    assert [n.code for n in default_filter_notes(known, applied)] == ["scope.default_filter"]
    assert [r.table for _, r in placed_refs(known, applied)] == [DEVICES]


def test_a_term_noted_is_a_term_placed():
    from core.query.default_filter import placed_refs

    known = knowing()
    for question, spec in [
        ("svc-x 디바이스 수", devices()),
        (
            "티켓 수",
            QuerySpec(
                answerable=True, measures=[Measure(table=TICKETS, aggregation="count", label="t")]
            ),
        ),
        (
            "svc-x 디바이스의 티켓 수",
            QuerySpec(
                answerable=True,
                measures=[Measure(table=TICKETS, aggregation="count", label="t", filters=[SVC_X])],
            ),
        ),
    ]:
        applied = with_default_filters(known, spec, question)
        placed = {t.term for t, _ in placed_refs(known, applied)}
        assert set(applied.defaulted) == placed, question
        noted = {n.params["term"] for n in default_filter_notes(known, applied)}
        assert noted <= placed, question


@pytest.mark.parametrize("question", ["ticket count per customer", "ticket count by customer"])
def test_a_breakdown_by_one_table_s_customer_lifts_the_whole_term(question):
    known = knowing()
    by_customer = Dimension(table=DEVICES, column="customer_id", label="고객사")
    tickets = Measure(table=TICKETS, aggregation="count", label="tickets")
    asked = QuerySpec(answerable=True, measures=[tickets], dimensions=[by_customer])
    applied = with_default_filters(known, asked, question)
    assert applied.defaulted == [] and applied.filters == []
    assert counted(known, applied) == [("c-001", 2), ("c-002", 1)]
    assert len(lifted_notes(known, asked, question)) == 2  # both columns said lifted


def test_per_or_by_the_kind_asks_every_customer():
    known = knowing()
    for question, quote in [
        ("svc-x devices per customer", "per customer"),
        ("svc-x devices by customer", "by customer"),
    ]:
        applied = with_default_filters(known, devices(scopes=[every("customer", quote)]), question)
        assert applied.defaulted == [], question


@pytest.mark.parametrize(
    ("label", "of", "quote", "every_one"),
    [
        ("거래처", "거래처", "모든 거래처", True),
        ("client", "clients", "all clients", True),
        ("取引先", "取引先", "すべての取引先", True),
        ("取引先", "取引先", "取引先ごと", True),
        # Quoted with what says how many, which Japanese writes in one word with it.
        ("取引先", "すべての取引先", "すべての取引先", True),
        ("取引先", "全取引先", "全取引先", True),
        # The kind of a name that says what the column holds of it as well.
        ("거래처 ID", "거래처", "거래처별", True),
        ("client ID", "client", "per client", True),
        ("取引先ID", "取引先", "取引先別", True),
        # One of a single letter is said by itself: the whole country is not each of them.
        ("팀", "팀", "모든 팀", True),
        ("国", "国", "すべての国", True),
        ("国", "全国", "全国", False),
        # Every one of another kind is none of the default's.
        ("거래처", "상태", "모든 상태", False),
        ("client", "states", "all states", False),
        ("取引先", "状態", "すべての状態", False),
    ],
)
def test_every_one_of_the_column_s_kind_is_said_in_each_language(label, of, quote, every_one):
    """Every client's devices, asked in Japanese, were counted as the asker's own."""
    known = knowing()
    tables = [
        t.model_copy(
            update={
                "columns": [
                    c.model_copy(update={"label": label}) if c.name == "customer_id" else c
                    for c in t.columns
                ]
            }
        )
        for t in known.tables
    ]
    known = known.model_copy(update={"tables": tables})
    applied = with_default_filters(known, devices(scopes=[every(of, quote)]), f"{quote} svc-x?")
    assert (applied.defaulted == [], counted(known, applied)) == (
        every_one,
        [(4,)] if every_one else [(2,)],
    )


def test_another_customer_named_on_one_share_lifts_the_term_on_every_table():
    known = knowing()
    other = Condition(table=DEVICES, column="customer_id", op="=", value="c-002")
    figures = [
        Measure(table=DEVICES, aggregation="count", label="d"),
        Measure(table=TICKETS, aggregation="count", label="t"),
    ]
    asked = QuerySpec(answerable=True, measures=figures, filters=[other])
    applied = with_default_filters(known, asked, "c-002 고객사의 디바이스 수와 티켓 수")
    assert applied.defaulted == [] and applied.filters == [other]
    assert counted(known, applied) == [(2, 1)]


NOT_Y = Condition(table=DEVICES, column="service", op="!=", value="svc-y")


@pytest.mark.parametrize(
    "question",
    [
        "svc-y 제외한 우리 회사 디바이스 수",
        "우리 회사 디바이스 중 서비스가 svc-y가 아닌 디바이스 수",
        "our company's devices excluding svc-y",
    ],
)
def test_a_negation_of_another_column_leaves_the_default_held(question):
    known = knowing()
    asked = QuerySpec(
        answerable=True,
        measures=[Measure(table=DEVICES, aggregation="count", label="n")],
        filters=[NOT_Y],
    )
    applied = with_default_filters(known, asked, question)
    assert applied.defaulted == [OURS], question
    assert counted(known, applied) == [(2,)]
    assert lifted_notes(known, asked, question) == []


@pytest.mark.parametrize(
    ("question", "scopes"),
    [
        (
            "svc-y 제외 전체 고객사 디바이스 수",
            [left_out("svc-y", "svc-y 제외"), every("고객사", "전체 고객사")],
        ),
        (
            "devices across all customers excluding svc-y",
            [every("customers", "all customers"), left_out("svc-y", "excluding svc-y")],
        ),
    ],
)
def test_a_negation_of_another_column_does_not_block_all_customers(question, scopes):
    known = knowing()
    asked = QuerySpec(
        answerable=True,
        measures=[Measure(table=DEVICES, aggregation="count", label="n")],
        filters=[NOT_Y],
        scopes=scopes,
    )
    applied = with_default_filters(known, asked, question)
    assert applied.defaulted == [], question
    assert counted(known, applied) == [(4,)]


@pytest.mark.parametrize(
    ("question", "quote"),
    [
        ("우리 회사 제외 디바이스 수", "우리 회사 제외"),
        ("우리 회사가 아닌 고객사의 디바이스 수", "우리 회사가 아닌"),
    ],
)
def test_the_default_s_own_word_turned_away_still_lifts_it(question, quote):
    applied = with_default_filters(knowing(), devices(scopes=[left_out(OURS, quote)]), question)
    assert applied.defaulted == [], question
    # A quote the question does not hold states nothing: the default holds.
    misquoted = devices(scopes=[left_out(OURS, "우리 회사 말고")])
    assert with_default_filters(knowing(), misquoted, question).defaulted == [OURS]


@pytest.mark.parametrize("op", ["is not null", "is null"])
def test_a_null_test_on_the_default_s_column_neither_lifts_nor_holds_it(op):
    known = knowing()
    tested = Condition(table=DEVICES, column="customer_id", op=op)
    question = "고객사가 지정된 svc-x 디바이스 수"
    applied = with_default_filters(known, devices(tested), question)
    assert applied.defaulted == [OURS]
    assert lifted_notes(known, devices(tested), question) == []
    assert counted(known, applied) == ([(2,)] if op == "is not null" else [(0,)])


@pytest.mark.parametrize("read_metadata", [False, True])
@pytest.mark.parametrize("last", [False, True])
def test_unfiltered_result_never_returns_when_scoped_result_is_empty(read_metadata, last):
    from core.query.answer import answer
    from core.query.path import Path as LaterPath
    from core.query.read import answer_read

    known = knowing()
    unfiltered = PathAnswer(
        status="answered",
        sql=LOOSE,
        columns=["n"],
        rows=[["1428"]],
        read=answer_read(known, LOOSE, None) if read_metadata else None,
    )
    scoped_empty = PathAnswer(
        status="answered",
        sql=HELD,
        columns=["n"],
        rows=[[None]],
        read=answer_read(known, HELD, None),
    )
    paths = [LaterPath("ontop", lambda *_: unfiltered)]
    if not last:
        paths.append(LaterPath("direct", lambda *_: scoped_empty))
    counted: list[str] = []

    def run_sql(_table, sql, *_):
        # Only the scoped answer's own query, without the default, is counted.
        counted.append(sql)
        assert "c-001" not in sql and "svc-x" in sql
        return QueryResult(["n"], [["4"]], 0)

    result = answer(
        "svc-x 디바이스 수",
        known,
        client=Writing(),
        model_id="test",
        today=T,
        run_sql=run_sql,
        later=paths,
    )
    assert result.rows == [] and not result.sql and not result.columns
    if last:
        # No path held the default: refused, nothing counted.
        assert result.status == "not_answerable" and counted == []
        assert result.refusal.code == "scope.default_filter_unapplied"
        return
    # The direct path held it and found nothing, more outside it: asked back with each
    # reading's figure, the unfiltered 1428 never shown.
    assert result.status == "needs_clarification", result.message
    assert len(counted) == 1
    ours_, every = result.clarification.options
    assert "c-001" in ours_.label and every.label == "전체 고객사 기준"
    assert every.description.endswith("4") and "1428" not in result.clarification.question


# A default is held only where every row read passes it: a top-level AND of the WHERE,
# an inner join's ON, a derived table or CTE the rows come through, each UNION branch;
# never an equality under an OR, a NOT, a CASE or an outer join's ON (the OR case
# counted another customer's rows as ours).
_WHERE = 'SELECT count(*) FROM "dw"."devices" WHERE '
_BRANCH = 'SELECT count(*) AS n FROM "dw"."devices" WHERE "service" = \'svc-x\''
_ROWS = 'SELECT * FROM "dw"."devices" WHERE "service" = \'svc-x\''
_OURS = "\"customer_id\" = 'c-001'"
_SVC = "\"service\" = 'svc-x'"
_ON = "\"state\" = 'on'"
_HELD, _LIFTED = "scope.default_filter", "scope.default_filter_lifted"


@pytest.mark.parametrize(
    ("sql", "code"),
    [
        (f"{_WHERE}{_OURS} AND {_SVC}", _HELD),
        (f"{_WHERE}({_SVC} AND (\"customer_id\" IN ('c-001')))", _HELD),
        (f"{_WHERE}{_SVC} AND ({_OURS} OR {_ON})", DEFAULT_UNAPPLIED),
        (f"{_WHERE}({_OURS} AND {_SVC}) OR {_ON}", DEFAULT_UNAPPLIED),
        (f"{_WHERE}NOT ({_OURS} AND {_ON})", _LIFTED),
        (f"{_WHERE}{_OURS} OR \"customer_id\" = 'c-002'", _LIFTED),
        (f'SELECT sum(CASE WHEN {_OURS} THEN 1 END) FROM "dw"."devices"', DEFAULT_UNAPPLIED),
        (f'SELECT count(*) FROM (SELECT * FROM "dw"."devices" WHERE {_OURS}) d', _HELD),
        (
            f'WITH ours AS (SELECT * FROM "dw"."devices") SELECT count(*) FROM ours WHERE {_OURS}',
            _HELD,
        ),
        (
            'SELECT count(*) FROM "dw"."tickets" t LEFT JOIN "dw"."devices" d '
            f'ON t."device_id" = d."device_id" AND d.{_OURS}',
            DEFAULT_UNAPPLIED,
        ),
        (
            'SELECT count(*) FROM "dw"."devices" d JOIN "dw"."tickets" t '
            f'ON t."device_id" = d."device_id" AND d.{_OURS}',
            _HELD,
        ),
        # A subquery in a condition holds its own rows, not the ones counted.
        (
            f'{_WHERE}"device_id" IN (SELECT "device_id" FROM "dw"."devices" WHERE {_OURS})',
            DEFAULT_UNAPPLIED,
        ),
        (f"{_BRANCH} AND {_OURS} UNION ALL {_BRANCH} AND {_OURS}", _HELD),
        (f"{_BRANCH} AND {_OURS} UNION ALL {_BRANCH}", DEFAULT_UNAPPLIED),
        (f"SELECT count(*) FROM ({_ROWS} UNION ALL {_ROWS}) u WHERE {_OURS}", _HELD),
        # What asks only whether rows are there, or how many, names no customer.
        ('SELECT 1 WHERE EXISTS (SELECT "customer_id" FROM "dw"."devices")', DEFAULT_UNAPPLIED),
        (
            'SELECT "service" FROM "dw"."devices" GROUP BY 1 HAVING count("customer_id") > 1',
            DEFAULT_UNAPPLIED,
        ),
        (
            'SELECT "service" FROM "dw"."devices" GROUP BY 1 HAVING count(DISTINCT "customer_id") '
            "> 1",
            _LIFTED,
        ),
        ('SELECT 1 WHERE \'c-002\' IN (SELECT "customer_id" FROM "dw"."devices")', _LIFTED),
    ],
)
def test_a_default_is_held_only_where_every_row_read_passes_it(sql, code):
    assert [n.code for n in unapplied_notes(knowing(), "svc-x 디바이스 수", {DEVICES}, sql)] == [
        code
    ]


def test_direct_sql_holding_the_default_only_under_an_or_is_written_again():
    loose = LOOSE + " AND (\"customer_id\" = 'c-001' OR \"state\" = 'on')"
    given, _, ran = _direct("svc-x 디바이스 수", loose, HELD)
    assert (given.status, given.engine) == ("answered", "direct"), given.message
    assert ran == [HELD]  # the OR never ran
    assert _codes(given) == ["scope.default_filter"]


def test_the_scope_said_in_another_role_of_the_table_is_not_held_in_this_one_too():
    """Uploads hold the customer they are for (the default's column) and the
    customer whose person uploaded them; "우리 회사가 직접 업로드한" holds the uploader's,
    and the upload's own customer is not held to ours as well."""
    from core.knowledge.model import Concept, ConceptBinding

    uploads = table(
        "dw.uploads",
        [
            column("upload_id", "string", "identifier"),
            column("customer_id", "string", "identifier", values=["c-001", "c-002"]),
            column("uploader_customer_id", "string", "identifier", values=["c-001", "r-009"]),
        ],
        key_columns=["upload_id"],
        key_verified=True,
    )
    term = ours(refers=[TermRef(table="dw.uploads", column="customer_id", values=["c-001"])])
    known = snapshot([uploads], [], terms=[term]).model_copy(
        update={
            "concepts": [
                Concept(
                    name="customer",
                    label="고객사",
                    bindings=[
                        ConceptBinding(table="dw.uploads", columns=["customer_id"]),
                        ConceptBinding(table="dw.uploads", columns=["uploader_customer_id"]),
                    ],
                )
            ]
        }
    )
    count = Measure(table="dw.uploads", aggregation="count", label="n")
    plain = QuerySpec(answerable=True, measures=[count])
    assert with_default_filters(known, plain, "업로드 건수").defaulted == [OURS]
    direct = plain.model_copy(
        update={
            "filters": [
                Condition(table="dw.uploads", column="uploader_customer_id", op="=", value="c-001")
            ]
        }
    )
    held = with_default_filters(known, direct, "우리 회사가 직접 업로드한 건수")
    assert held.defaulted == []
    assert [(c.column, c.value) for c in held.filters] == [("uploader_customer_id", "c-001")]


# A number each row reads of another table (measure.expression): the price of what was sold.
SALES, LINES, STOCK, GOODS = "dw.sales", "dw.lines", "dw.stock", "dw.goods"
GIFT = f"{SALES}->{GOODS}=gift"
PRICED = {
    GOODS: [
        ("own", "c-001", 10.0),
        ("shared", "common", 100.0),
        ("nobody's", None, 1000.0),
        ("theirs", "c-002", 7.0),
    ],
    # Of c-001: its own thing, a shared one, one of nobody's and one no table lists.
    SALES: [
        ("s1", "own", "own", "c-001", 1.0),
        ("s2", "shared", "own", "c-001", 1.0),
        ("s3", "nobody's", "own", "c-001", 1.0),
        ("s4", "own", "shared", "c-002", 1.0),
        ("s5", "unlisted", "own", "c-001", 1.0),
    ],
    LINES: [("l1", "s1", "shared", 2.0), ("l2", "s4", "own", 1.0)],
    STOCK: [("k1", "own", 3.0), ("k2", "shared", 5.0), ("k3", "theirs", 2.0)],
}


def _priced(*held: str, gifts: bool = False) -> KnowledgeSnapshot:
    """Goods with a price and an owner, and what refers to them; the default on `held`."""

    def rows(id_: str, *names: str):
        texts = [column(n, "string", "identifier") for n in names]
        return table(
            id_, [*texts, column("qty", "double", "measure")], key_columns=[names[0]]
        ).model_copy(update={"key_verified": True})

    goods = table(
        GOODS,
        [
            column("sku", "string", "identifier"),
            column("customer_id", "string", "identifier", label="고객사"),
            column("price", "double", "measure"),
        ],
        role="dimension",
        key_columns=["sku"],
        key_verified=True,
    )
    joins = [join(t, GOODS, ("sku", "sku")) for t in (SALES, LINES, STOCK)]
    joins.append(join(LINES, SALES, ("sale_id", "sale_id")))
    if gifts:
        gift = join(SALES, GOODS, ("gift_sku", "sku"))
        joins.append(gift.model_copy(update={"id": GIFT}))
    return snapshot(
        [
            goods,
            rows(SALES, "sale_id", "sku", "gift_sku", "customer_id"),
            rows(LINES, "line_id", "sale_id", "sku"),
            rows(STOCK, "stock_id", "sku"),
        ],
        joins,
        terms=[
            ours(refers=[TermRef(table=t, column="customer_id", values=["c-001"]) for t in held])
        ],
        metrics=[_number(t) for t in (SALES, LINES)],
    )


def _number(of: str) -> MetricKnowledge:
    """How many rows of a table, as a metric."""
    return MetricKnowledge(
        id=f"{of}.n",
        name="n",
        label=f"number of {of}",
        table=of,
        aggregation="count",
        target_column=None,
        time_column=None,
    )


def _worth(of: str = SALES, via: str | None = None) -> Measure:
    price = ColumnRef(table=GOODS, column="price", via=[via] if via else [])
    number = Expression(
        op="*",
        left=Expression(column=ColumnRef(table=of, column="qty")),
        right=Expression(column=price),
    )
    return Measure(table=of, aggregation="sum", expression=number, label="amount")


def _count(of: str = SALES, over: str | None = None) -> Measure:
    """How many rows of a table, or that over how many of another (_number)."""
    below = f"{over}.n" if over else None
    return Measure(table=of, aggregation="count", label="n", divide_by=below)


def _asked(
    known: KnowledgeSnapshot, *measures: Measure, data=PRICED, **fields
) -> tuple[QuerySpec, list]:
    """The spec the asker's default makes of `measures`, and its rows."""
    spec = QuerySpec(answerable=True, measures=list(measures), **fields)
    held = with_default_filters(known, spec, "판매 금액은?")
    assert with_default_filters(known, held, "판매 금액은?") == held
    compiled = compile_plan(known, held, today_is=T)
    ran = [list(r) for r in _ran(loaded(known, data), compiled.sql)]
    own, _ = answer_rows(compiled, ran)
    return held, sorted(tuple(_plain(v) for v in r) for r in own)


def _told(known: KnowledgeSnapshot, spec: QuerySpec) -> list[str]:
    return [str(n.params["column"]).split(".")[0] for n in default_filter_notes(known, spec)]


@pytest.mark.parametrize("held", [(SALES, GOODS), (GOODS, SALES)])
def test_the_rows_held_are_the_same_whichever_table_the_default_names_first(held):
    known = _priced(*held)
    of_sales, rows = _asked(known, _count(), _worth())
    assert [c.table for c in of_sales.filters] == [SALES] and rows == [(4, 1110)]
    assert of_sales.measures == [_count(), _worth()]
    # The lines' worth beside how many there are for each sale: held by the sales, all of it.
    for_each = _count(LINES, SALES)
    worth = _worth(LINES, f"{LINES}->{GOODS}")
    of_lines, rows = _asked(known, worth, for_each)
    assert [c.table for c in of_lines.filters] == [SALES] and rows == [(200, 0.25)]
    assert of_lines.measures == [worth, for_each]


def test_rows_the_default_holds_are_all_counted_whoever_s_the_thing_they_name_is():
    """c-001's sales of a shared thing are its sales, and their price is what they sold for."""
    known = _priced(SALES, GOODS)
    held, rows = _asked(known, _worth())
    assert [(c.table, c.column) for c in held.filters] == [(SALES, "customer_id")]
    assert held.measures == [_worth()] and _told(known, held) == ["sales"]
    assert rows == [(1110,)]
    # The count is the one it is alone, beside the amount too: of the thing no table lists too.
    assert _asked(known, _count())[1] == [(4,)]
    assert _asked(known, _count(), _worth())[1] == [(4, 1110)]
    # Of two references to the goods, the one said: no condition of the code's own on them.
    both = _priced(SALES, GOODS, gifts=True)
    assert _asked(both, _count(), _worth(via=f"{SALES}->{GOODS}"))[1] == [(4, 1110)]
    assert _asked(both, _worth(via=GIFT))[1] == [(40,)]
    # The same for each sale of an inner query.
    each = InnerQuery(
        measures=[_worth()],
        dimensions=[Dimension(table=SALES, column="sale_id", label="sale")],
    )
    most = Measure(table="over", aggregation="max", column="m0", label="most")
    inner, rows = _asked(known, most, over=each)
    assert [c.table for c in inner.over.filters] == [SALES] and rows == [(1000,)]


def test_rows_held_by_another_table_of_the_default_s_are_held_so():
    # The lines of its sales, held by the sale each is of: a shared thing's line is counted.
    known = _priced(SALES, GOODS)
    direct = f"{LINES}->{GOODS}"
    by_sale = Dimension(table=SALES, column="sale_id", label="sale")
    held, rows = _asked(known, _worth(LINES, direct), dimensions=[by_sale])
    assert [c.table for c in held.filters] == [SALES] and rows == [("s1", 200)]


def test_rows_the_default_says_nothing_of_are_those_naming_a_thing_of_the_asker_s():
    """What is counted then is said, and is one count for an amount and what stands beside it:
    an amount of two sales over the count of five is no price of a sale."""
    known = _priced(GOODS)
    held, rows = _asked(known, _worth())
    assert [(c.table, c.column) for c in held.filters] == [(GOODS, "customer_id")]
    assert _told(known, held) == ["goods"] and rows == [(20,)]
    held, rows = _asked(known, _count(), _worth())
    assert _told(known, held) == ["goods"] and rows == [(2, 20)]
    each = Measure(label="each", derive=Derived(op="ratio", of=1, other=0))
    held, rows = _asked(known, _count(), _worth(), each)
    assert [c.table for c in held.filters] == [GOODS] and rows == [(2, 20, 10)]
    # The count alone reads no goods: every sale, as nothing says whose they are.
    held, rows = _asked(known, _count())
    assert (held.defaulted, held.filters, rows) == ([], [], [(5,)])


def test_the_default_is_held_on_the_path_the_number_is_read_on():
    known = _priced(GOODS, gifts=True)
    sold = _worth(via=f"{SALES}->{GOODS}")
    held, rows = _asked(known, _count(), sold)
    assert [c.via for c in held.filters] == [[f"{SALES}->{GOODS}"]] and rows == [(2, 20)]
    # Another default on the goods is held on that path too, whichever is placed first.
    line = ours(refers=[TermRef(table=GOODS, column="sku", values=["own"])]).model_copy(
        update={"term": "우리 제품"}
    )
    two = known.model_copy(update={"terms": [*known.terms, line]})
    held, rows = _asked(two, _count(), sold)
    assert [(c.column, c.via) for c in held.filters] == [
        ("customer_id", [f"{SALES}->{GOODS}"]),
        ("sku", [f"{SALES}->{GOODS}"]),
    ]
    assert rows == [(2, 20)]
    # Two numbers read on two paths: each of its own things, and the count of neither.
    given = _worth(via=GIFT)
    held, rows = _asked(known, _count(), sold, given)
    assert held.filters == [] and [len(m.filters) for m in held.measures] == [0, 1, 1]
    assert rows == [(5, 20, 40)] and _told(known, held) == ["goods"]
    # One number of both: a sale whose thing and gift are both the asker's.
    prices = [m.expression.right for m in (sold, given)]
    total = sold.model_copy(
        update={"expression": Expression(op="+", left=prices[0], right=prices[1])}
    )
    held, rows = _asked(known, total)
    assert [c.via for c in held.filters] == [[f"{SALES}->{GOODS}"], [GIFT]] and rows == [(20,)]


def test_other_rows_beside_them_are_counted_as_they_are_alone():
    """The worth of the asker's things in stock beside how many lines were sold: the lines
    read no price, and whose goods they are of is not asked of them."""
    known = _priced(GOODS)
    held, rows = _asked(known, _worth(STOCK), _count(LINES))
    assert held.filters == [] and [len(m.filters) for m in held.measures] == [1, 0]
    assert rows == [(30, 2)] and _told(known, held) == ["goods"]
    # Each figure of the stock's rows is of the same ones.
    held, rows = _asked(known, _count(STOCK), _worth(STOCK), _count(LINES))
    assert [[c.table for c in m.filters] for m in held.measures] == [[GOODS], [GOODS], []]
    assert rows == [(1, 30, 2)]
    # Nor is one left out that reads the goods by a condition of its own.
    dear = Condition(table=GOODS, column="price", op=">", value="5")
    lines = _count(LINES).model_copy(update={"filters": [dear.model_copy()]})
    lines.filters[0].via = [f"{LINES}->{GOODS}"]
    held, rows = _asked(known, _worth(STOCK), lines)
    assert [[c.column for c in m.filters] for m in held.measures] == [
        ["customer_id"],
        ["price", "customer_id"],
    ]
    assert rows == [(30, 1)]


OF_ONE = {"table": SALES, "column": "qty", "op": ">=", "value": "1"}
SOME_SOLD = {"aggregation": "made", **SOME}


OF_SOME = {"aggregation": "count", "filters": [OF_ONE]}
ITS_QTY = {"aggregation": "sum", "expression": {"column": {"table": SALES, "column": "qty"}}}
ITS_SALE = [f"{LINES}->{SALES}"]


@pytest.mark.parametrize(
    ("asked", "via"),
    [
        ({"having": SOME_SOLD | {"figures": [OF_SOME]}}, []),
        ({"having": SOME_SOLD | {"figures": [ITS_QTY]}}, []),
        ({"filters": [OF_ONE | {"via": ITS_SALE}]}, ITS_SALE),
        ({"kept": [{"any_of": [OF_ONE]}]}, []),
    ],
    ids=["a figure's condition", "a figure's number", "a condition", "one of several"],
)
def test_what_rows_elsewhere_read_of_the_row_each_is_of_is_not_left_to_every_customer(asked, via):
    """Goods with a line of a sale of one or more: whose the lines are their sales alone say. No
    plan holds a condition of a sale on them, so the question is a later path's to answer."""
    known = _priced(SALES)
    lines = {"table": LINES, "subject": GOODS, "within": "ever", **asked}
    a_good = {"table": GOODS, "aggregation": "count", "label": "n"}
    said = {"answerable": True, "measures": [a_good], "rows_in": [lines]}
    spec = QuerySpec.model_validate(said)
    held = with_default_filters(known, spec, "몇 가지야?")
    assert held.defaulted == [OURS] and held.filters == []
    placed = Condition(table=SALES, column="customer_id", op="=", value="c-001", via=via)
    assert held.rows_in[0].filters == [*spec.rows_in[0].filters, placed]
    with pytest.raises(ResolveError):
        compile_plan(known, held, today_is=T)
    assert without_placed(known, held) == spec


def test_rows_elsewhere_by_the_date_of_the_row_each_names_are_not_left_to_every_customer():
    """The products with a line ordered in June, by the date of the order the line is of."""
    known, products = orders_and_lines(), "sales.products"
    sold = [column("product", "string", "identifier"), column("kind", "string", "code")]
    sold = table(products, sold, key_columns=["product"], key_verified=True)
    names = join(LINE, products, ("product", "product"))
    known = known.model_copy(
        update={"tables": [*known.tables, sold], "joins": [*known.joins, names]}
    )
    lines = {"table": LINE, "subject": products, "period": ORDERED_IN_JUNE}
    spec = lines_of(measures=[A_LINE | {"table": products}], rows_in=[lines])
    held = with_default_filters(known, spec, "몇 가지야?")
    assert held.filters == [] and [c.table for c in held.rows_in[0].filters] == [ORDER]
    # No plan reads the lines by that date, everyone's or theirs: a later path answers.
    for asked in (spec, held):
        with pytest.raises(PlanRefusal):
            compile_plan(known, asked, today_is=T)


def test_a_line_of_a_sale_that_is_read_is_whose_that_is_whoever_s_the_thing_sold_is():
    """A class told by the sale says whose the line is, as a breakdown by the sale does: none is
    left out for the owner of the thing whose price it is multiplied by."""
    known = _priced(SALES, GOODS)
    label = Dimension.model_validate(classed(OF_ONE) | {"table": LINES})
    held, rows = _asked(known, _worth(LINES, f"{LINES}->{GOODS}"), dimensions=[label])
    assert [c.table for c in held.filters] == [SALES] and rows == [("with", 200)]


# The goods a line names, not those its sale does.
SOLD = f"{LINES}->{GOODS}"


def test_a_list_is_of_the_asker_s_lines_whatever_it_shows_of_what_they_name():
    """A list of lines that shows the goods alone: whose the lines are is asked of their sales."""
    goods = {"table": GOODS, "column": "sku", "label": "sku", "via": [SOLD]}
    of_sales = {"table": LINES, "subject": SALES, "within": "ever"}
    listed = {"records_from": {"table": LINES}, "dimensions": [goods], "rows_in": [of_sales]}
    spec = QuerySpec.model_validate({"answerable": True, **listed})
    held = with_default_filters(_priced(SALES, GOODS), spec, "줄 목록")
    assert [c.table for c in held.filters] == [SALES, GOODS]


def test_an_amount_s_own_condition_of_the_thing_sold_is_held_with_every_row_of_it():
    """Where all the lines are held by the thing sold, a figure's own condition of it is as it was:
    read on the relation it names, of two."""
    known = _priced(GOODS)
    dear = Condition(table=GOODS, column="price", op=">=", value="1", via=[SOLD])
    dear = _worth(LINES, SOLD).model_copy(update={"filters": [dear], "label": "dear"})
    held, rows = _asked(known, _count(LINES), _worth(LINES, SOLD), dear)
    assert [(c.table, c.via) for c in held.filters] == [(GOODS, [SOLD])]
    assert held.measures[2] == dear and rows == [(1, 10, 10)]


def test_what_a_thing_s_price_is_read_for_beside_sales_of_a_customer_s_is_left_as_it_is():
    """Sales say whose they are, stock does not: whose thing is in stock is no part of the amount
    where the asker's sales are counted beside it."""
    known = _priced(SALES, GOODS)
    asked = QuerySpec(answerable=True, measures=[_count(), _worth(STOCK)])
    held = with_default_filters(known, asked, "판매 건수와 재고 금액은?")
    assert [c.table for c in held.filters] == [SALES] and held.measures == asked.measures


def test_a_line_is_of_the_asker_s_sale_beside_a_condition_of_the_thing_sold():
    """Of the goods of a price or more, the lines of c-002's sales were c-001's by the goods."""
    known = _priced(SALES, GOODS)
    priced = Condition(table=GOODS, column="price", op=">=", value="1", via=[SOLD])
    label = Dimension.model_validate(classed(OF_ONE) | {"table": LINES})
    data = PRICED | {LINES: [*PRICED[LINES], ("l3", "s1", "own", 1.0)]}
    held, rows = _asked(known, _count(LINES), dimensions=[label], filters=[priced], data=data)
    assert [c.table for c in held.filters[1:]] == [SALES, GOODS] and rows == [("with", 1)]


BY_SALE = Dimension(table=SALES, column="sale_id", label="sale")


def _made(op: str, of: int = 0, other: int = 1) -> Measure:
    return Measure(label=op, derive=Derived(op=op, of=of, other=other))


@pytest.mark.parametrize("held", [(SALES, GOODS), (GOODS, SALES)])
def test_a_line_is_whose_its_sale_is_never_whose_the_thing_sold_is(held):
    """Each line is of a sale, whose own table says whose it is: c-002's sale of c-001's thing is
    not c-001's. A question reading no sale counts every line, and says of none that it is."""
    known = _priced(*held)
    worth = _worth(LINES, SOLD)
    alone, rows = _asked(known, worth)
    assert (alone.defaulted, alone.filters, rows) == ([], [], [(210,)])
    assert _asked(known, worth, _count(LINES))[1] == [(210, 2)]
    # Beside its sales, the lines of them.
    beside, rows = _asked(known, worth, _count())
    assert [c.table for c in beside.filters] == [SALES] and rows == [(200, 4)]
    # The stock is of no sale: only the goods say whose it is, beside the lines as alone.
    assert _asked(known, _worth(STOCK))[1] == [(30,)]
    assert _asked(known, _worth(STOCK), _count(LINES))[1] == [(30, 2)]
    assert _asked(known, _worth(STOCK), worth)[1] == [(30, 210)]


def test_whose_a_row_is_is_said_however_far_but_not_by_way_of_the_thing_priced():
    buyers = table(
        "dw.buyers",
        [column("customer_id", "string", "identifier")],
        role="dimension",
        key_columns=["customer_id"],
        key_verified=True,
    )
    known = _priced(buyers.id, GOODS)
    of = [join(t, buyers.id, ("customer_id", "customer_id")) for t in (SALES, GOODS)]
    known = known.model_copy(
        update={"tables": [*known.tables, buyers], "joins": [*known.joins, *of]}
    )
    # A line's sale names its buyer; the stock, only the one whose thing it is.
    assert _asked(known, _worth(LINES, SOLD))[1] == [(210,)]
    assert _asked(known, _worth(STOCK))[1] == [(30,)]


def _over(column: str, aggregation: str = "sum") -> Measure:
    return Measure(table="over", column=column, aggregation=aggregation, label=column)


def _inner(column: str) -> Expression:
    return Expression(column=ColumnRef(table="over", column=column))


# Each sale's lines' worth, and how many sales it is.
EACH = InnerQuery(measures=[_worth(LINES, SOLD), _count()], dimensions=[BY_SALE])


@pytest.mark.parametrize(
    "measures, fields, rows",
    [
        ([_worth(LINES, SOLD), _count(), _made("ratio")], {}, [(210, 5, 42)]),
        ([_worth(LINES, SOLD), _count(), _made("difference")], {}, [(210, 5, 205)]),
        # Another figure of the lines is of the same ones.
        ([_worth(LINES, SOLD), _count(), _made("ratio"), _count(LINES)], {}, [(210, 5, 42, 2)]),
        # A denominator's rows: of the sales, or every line where the stock is counted as well.
        ([_worth(LINES, SOLD), _count(LINES, SALES)], {}, [(210, 0.4)]),
        ([_worth(LINES, SOLD), _count(LINES, LINES), _count(STOCK)], {}, [(210, 1, 3)]),
        # The sales whose lines are worth more than so many.
        (
            [_worth(LINES, SOLD), _count()],
            {"dimensions": [BY_SALE], "compare": [MeasureCompare(measure=0, op=">", other=1)]},
            [("s1", 200, 1), ("s4", 10, 1)],
        ),
        # The same asked over an inner query: of its sums, of each of its rows, inside it.
        ([_over("m0"), _over("m1"), _made("ratio")], {"over": EACH}, [(210, 5, 42)]),
        (
            [
                Measure(
                    table="over",
                    aggregation="avg",
                    expression=Expression(op="/", left=_inner("m0"), right=_inner("m1")),
                    label="each",
                )
            ],
            {"over": EACH},
            [(42,)],
        ),
        (
            [Measure(table="over", aggregation="count", label="n")],
            {
                "over": EACH,
                "filters": [
                    ConditionTree(
                        compared=NumbersCompared(
                            expression=_inner("m0"), op=">", other=_inner("m1")
                        )
                    )
                ],
            },
            [(2,)],
        ),
        (
            [_over("m2", "avg")],
            {"over": EACH.model_copy(update={"measures": [*EACH.measures, _made("ratio")]})},
            [(42,)],
        ),
    ],
    ids=[
        "ratio",
        "difference",
        "beside",
        "of-sales",
        "of-lines",
        "compared",
        "over",
        "over-each",
        "over-compared",
        "inside",
    ],
)
def test_figures_read_one_against_another_are_of_one_scope(measures, fields, rows):
    """The worth of the lines selling c-001's things over the number of everyone's sales is no
    figure of either: both are counted whole, and nothing says otherwise."""
    held, found = _asked(_priced(GOODS), *measures, **fields)
    assert found == rows and held.defaulted == []


def test_an_inner_query_s_figures_are_held_all_alike_or_not_at_all():
    """Averaged over the sales, the worth of the lines of c-001's things is divided by every
    sale counted beside it: 10 over the five sales is no one's average."""
    known = _priced(GOODS)
    held, rows = _asked(known, _over("m0", "avg"), _over("m1", "avg"), over=EACH)
    assert held.defaulted == [] and rows == [(42, 1)]
    held, rows = _asked(
        known, _over("m0"), Measure(table="over", aggregation="count", label="n"), over=EACH
    )
    assert held.defaulted == [] and rows == [(210, 5)]
    # Alone, or beside the lines it is of, it is the asker's: so are the sales averaged over.
    alone = EACH.model_copy(update={"measures": EACH.measures[:1]})
    held, rows = _asked(known, _over("m0", "avg"), over=alone)
    assert _told(known, held) == ["goods"] and rows == [(10,)]
    lines = EACH.model_copy(update={"measures": [EACH.measures[0], _count(LINES)]})
    held, rows = _asked(known, _over("m0", "avg"), _over("m1", "avg"), over=lines)
    assert _told(known, held) == ["goods"] and rows == [(10, 1)]


def test_figures_of_the_asker_s_things_are_read_one_against_another_so():
    known = _priced(GOODS)
    worth = _worth(LINES, SOLD)
    each = [*(m.model_copy(update={"label": m.table}) for m in (worth, _worth(STOCK)))]
    assert _asked(known, *each, _made("ratio"))[1] == [(10, 30, 0.333333)]
    assert _asked(known, worth, _count(LINES), _made("ratio"))[1] == [(10, 1, 10)]
    # The count beside a table's worth is of the same rows, another table's worth beside both.
    assert _asked(known, worth, _count(LINES), _worth(STOCK))[1] == [(10, 1, 30)]
    # A denominator of the same rows, held with them.
    assert _asked(known, worth, _count(LINES, LINES))[1] == [(10, 1)]
    # One read against none keeps to them, beside two that are.
    held, rows = _asked(known, worth, _count(), _made("ratio"), _worth(STOCK))
    assert rows == [(210, 5, 42, 30)] and _told(known, held) == ["goods"]


def test_rows_kept_for_the_asker_s_elsewhere_are_not_held_by_the_price_s_too():
    """The stock of what c-001's sales sold, a shared thing's too."""
    known = _priced(SALES, GOODS)
    sold = RowsIn(table=SALES, within="ever")
    held, rows = _asked(known, _worth(STOCK), rows_in=[sold])
    assert held.filters == [] and [c.column for c in held.rows_in[0].filters] == ["customer_id"]
    assert rows == [(530,)] and _told(known, held) == ["sales"]
    # The same of a figure alone, the others of the stock being those the goods say; of one scope
    # where it is read against one of them.
    own = _worth(STOCK).model_copy(update={"rows_in": [sold], "label": "sold"})
    assert _asked(known, own)[1] == [(530,)]
    assert _asked(known, own, _worth(STOCK), _count(STOCK))[1] == [(530, 30, 1)]
    assert _asked(known, own, _worth(STOCK), _made("ratio"))[1] == [(530, 544, 0.974265)]
    # What they did not sell is not said to be anyone's: the goods say whose it is.
    unsold = sold.model_copy(update={"present": False})
    held, _ = _asked(known, _worth(STOCK), rows_in=[unsold])
    assert [c.table for c in held.filters] == [GOODS]


def test_rows_inside_the_asker_s_periods_are_not_held_by_the_price_s_too():
    """What was sold of a shared thing while c-001's offer of it lasted."""
    known = _priced("dw.offers", GOODS)
    sales = known.table(SALES)
    sales.columns.append(column("sold_on", "date", "time"))
    offers = table(
        "dw.offers",
        [
            *(column(n, "string", "identifier") for n in ("offer_id", "sku", "customer_id")),
            *(column(n, "date", "time") for n in ("from_on", "to_on")),
        ],
        key_columns=["offer_id"],
        key_verified=True,
    )
    known = known.model_copy(
        update={
            "tables": [*known.tables, offers],
            "joins": [*known.joins, join(offers.id, GOODS, ("sku", "sku"))],
        }
    )
    first, last = date(2026, 9, 1), date(2026, 9, 30)
    data = {
        **PRICED,
        SALES: [(*r, date(2026, 9, i)) for i, r in enumerate(PRICED[SALES], 1)],
        offers.id: [("f1", "shared", "c-001", first, last), ("f2", "own", "c-002", first, last)],
    }
    lasting = During(
        column=ColumnRef(table=SALES, column="sold_on"),
        table=offers.id,
        start="from_on",
        end="to_on",
    )
    held, rows = _asked(known, _worth(), data=data, during=lasting)
    assert held.filters == [] and [c.column for c in held.during.filters] == ["customer_id"]
    assert rows == [(100,)] and _told(known, held) == ["offers"]


# A follow-up keeps the scope of the answer it edits: one that asked for all of them, or broke the
# figures down by the column, was counted without the default, and so is what is asked of it next.
SHOP_SALES = "shop.sales"
SALE_ROWS = {
    SHOP_SALES: [
        ("s1", "seoul", "web", 100.0),
        ("s2", "seoul", "app", 50.0),
        ("s3", "busan", "web", 30.0),
        ("s4", "busan", "app", 7.0),
    ]
}
SAID_SO = {
    "ko": {
        "word": "우리 지역", "column": "지역", "every": "전체 지역",
        "all": "전체 지역의 매출은?", "sales": "매출은?",
        "by": "채널별로는?", "web": "web만", "regions": "지역별 매출은?", "sum": "그 합계는?",
        "ours": "우리 지역만 보면?", "wide": "전체 지역으로 보면?",
    },
    "en": {
        "word": "our region", "column": "region", "every": "all regions",
        "all": "What are the sales of all regions?",
        "sales": "What are the sales?", "by": "By channel?", "web": "Only web",
        "regions": "What are the sales by region?", "sum": "And their total?",
        "ours": "And for our region?", "wide": "And for all regions?",
    },
    "ja": {
        "word": "自社の地域", "column": "地域", "every": "すべての地域",
        "all": "すべての地域の売上は?", "sales": "売上は?",
        "by": "チャネル別では?", "web": "webだけ", "regions": "地域別の売上は?",
        "sum": "その合計は?", "ours": "自社の地域だけでは?", "wide": "すべての地域では?",
    },
}  # fmt: skip
SUM = {"table": SHOP_SALES, "aggregation": "sum", "column": "amount", "label": "sales"}
CHANNEL = {"table": SHOP_SALES, "column": "channel", "label": "channel"}
REGION = {"table": SHOP_SALES, "column": "region", "label": "region"}
WEB = {"table": SHOP_SALES, "column": "channel", "op": "=", "value": "web"}
SEOUL = {"table": SHOP_SALES, "column": "region", "op": "=", "value": "seoul"}


class _Anew(Edits):
    """A writer to whom the question is one of its own."""

    def author(self, request):
        return replace(super().author(request), edit=SpecEdit(edits_previous=False))


class _Talk:
    """A conversation over the sales of two regions, the asker's own being Seoul."""

    rows = SALE_ROWS

    def __init__(self, said: dict[str, str]):
        columns = [
            column("sale_id", "string", "identifier"),
            column("region", "string", "code", label=said["column"], values=["seoul", "busan"]),
            column("channel", "string", "code", values=["web", "app"]),
            column("amount", "double", "measure"),
        ]
        sales = table(SHOP_SALES, columns, key_columns=["sale_id"], key_verified=True)
        ours = TermKnowledge(
            term=said["word"],
            meaning="seoul",
            refers=[TermRef(table=SHOP_SALES, column="region", values=["seoul"])],
            default_filter=True,
            source="user",
            added_by="u",
            added_at=datetime(2026, 7, 1, tzinfo=UTC),
        )
        self.known = snapshot([sales]).model_copy(update={"terms": [ours]})
        self.column, self.every = said["column"], said["every"]
        self.previous: PreviousAnswer | None = None
        self.shown: dict = {}

    def ask(
        self,
        question: str,
        *changed: tuple[str, str],
        wide: bool = False,
        anew: bool = False,
        again: dict | None = None,
        **spec,
    ):
        """The rows, what is said of the default and how many times it was written; `again`: what
        its writer writes in place of the same, sent back."""
        given = {"answerable": True, "measures": [SUM], **spec}
        if wide:
            every = {"quote": self.every, "reading": "every", "of": self.column, "kind": "value"}
            given["scopes"] = [every]
        listed = [SpecChange(part=part, previous=previous) for part, previous in changed]
        writes = [(given, listed), *([(given | again, listed)] if again else [])]
        engine = (_Anew if anew else Edits)(writes)
        with following(self.previous):
            self.shown = payload("spec", snapshot=self.known)
            found = answer(
                question,
                self.known,
                client=NoModel(),
                model_id="m",
                engine=engine,
                run_sql=on_duck(self.known, self.rows),
                today=T,
                check=False,
            )
        self.previous = PreviousAnswer(
            question=question, engine="queryspec", sql=found.sql or "SELECT 1", spec=found.spec
        )
        told = [n.code for n in found.notes if n.code.startswith("scope.default_filter")]
        rows = [[*names, f"{float(sales):g}"] for *names, sales in found.rows]
        return sorted(rows), told, len(engine.asked)


LIFTED, KEPT = ["scope.default_filter_lifted"], ["scope.default_filter"]


def _then(talk: _Talk, said: dict[str, str]) -> None:
    """What is asked next of an answer of every region."""
    by_channel = [["app", "57"], ["web", "130"]]
    grain = ("grain", said["column"])
    assert talk.ask(said["by"], grain, dimensions=[CHANNEL]) == (by_channel, LIFTED, 1)
    web = talk.ask(said["web"], dimensions=[CHANNEL], filters=[WEB])
    assert web == ([["web", "130"]], LIFTED, 1)
    # Asked for by its own word, the default is back, and stays.
    ours = talk.ask(said["ours"], dimensions=[CHANNEL], filters=[WEB])
    assert ours == ([["web", "100"]], KEPT, 1)
    assert talk.ask(said["sales"], ("grain", ""), ("subject", "")) == ([["150"]], KEPT, 1)


@pytest.mark.parametrize("language", list(SAID_SO))
def test_a_question_that_edits_an_answer_of_each_of_them_is_of_all_of_them(language):
    said = SAID_SO[language]
    talk = _Talk(said)
    regions = [["busan", "37"], ["seoul", "150"]]
    assert talk.ask(said["regions"], dimensions=[REGION]) == (regions, LIFTED, 1)
    _then(talk, said)


@pytest.mark.parametrize("language", list(SAID_SO))
def test_a_question_that_edits_an_answer_of_all_of_them_is_of_all_of_them(language):
    said = SAID_SO[language]
    talk = _Talk(said)
    assert talk.ask(said["all"], wide=True) == ([["187"]], LIFTED, 1)
    _then(talk, said)
    assert talk.ask(said["wide"], wide=True) == ([["187"]], LIFTED, 1)


@pytest.mark.parametrize("language", list(SAID_SO))
def test_the_total_of_what_was_broken_down_by_the_column_is_of_every_one(language):
    said = SAID_SO[language]
    talk = _Talk(said)
    regions = [["busan", "37"], ["seoul", "150"]]
    assert talk.ask(said["regions"], dimensions=[REGION]) == (regions, LIFTED, 1)
    assert talk.ask(said["sum"], ("grain", said["column"])) == ([["187"]], LIFTED, 1)


@pytest.mark.parametrize("language", list(SAID_SO))
def test_a_condition_the_code_placed_is_not_shown_as_the_writer_s_own(language):
    said = SAID_SO[language]
    talk = _Talk(said)
    assert talk.ask(said["sales"]) == ([["150"]], KEPT, 1)
    # The spec that was counted holds it; the one shown does not, and so none is lost without it.
    assert talk.previous is not None and talk.previous.spec is not None
    assert [c.column for c in talk.previous.spec.filters if isinstance(c, Condition)] == ["region"]
    assert talk.ask(said["by"], dimensions=[CHANNEL])[2] == 1
    assert "filters" not in talk.shown["previous_answer"]["spec"]
    # What a figure is held to by a condition of its own is the writer's.
    share = SUM | {"label": "seoul", "filters": [SEOUL]}
    held = QuerySpec.model_validate(
        {"answerable": True, "measures": [share], "filters": [SEOUL], "defaulted": [said["word"]]}
    )
    assert without_placed(talk.known, held) == held


def test_a_question_of_its_own_is_the_asker_s_again():
    said = SAID_SO["en"]
    talk = _Talk(said)
    talk.ask(said["all"], wide=True)
    edits = talk.previous
    assert talk.ask(said["sales"], anew=True) == ([["150"]], KEPT, 1)
    assert edits is not None and edits.spec is not None
    assert counted_without(talk.known, edits.spec) == {said["word"]}
    # Asked anew, or by the term, whatever the answer before it was of.
    asked = QuerySpec.model_validate({"answerable": True, "measures": [SUM]})
    assert with_default_filters(talk.known, asked, said["by"]).defaulted == [said["word"]]
    widened = {said["word"]}
    assert not with_default_filters(talk.known, asked, said["by"], widened).defaulted
    by_term = asked.model_copy(update={"used_terms": [said["word"]]})
    assert with_default_filters(talk.known, by_term, said["by"], widened).defaulted
    of_seoul = asked.model_copy(update={"filters": [Condition.model_validate(SEOUL)]})
    assert with_default_filters(talk.known, of_seoul, said["by"], widened).defaulted
    assert with_default_filters(talk.known, asked, "And seoul?", widened).defaulted


# A document's definition by what a device's tickets come to, one of two that are enough: the code
# places what it asks of them among the conditions (ConditionTree.thing_rows), the default within.
OF_WATCHED = {
    "ko": {
        "word": "우리 고객사", "column": "고객사", "every": "모든 고객사", "term": "주의 기기",
        "first": "주의 기기는 몇 대야?", "by": "서비스별로는?", "wide": "모든 고객사로 보면?",
    },
    "en": {
        "word": "our customer", "column": "customer", "every": "all customers",
        "term": "watched device", "first": "How many watched devices are there?",
        "by": "By service?", "wide": "And for all customers?",
    },
    "ja": {
        "word": "自社の顧客", "column": "顧客", "every": "すべての顧客", "term": "要注意機器",
        "first": "要注意機器は何台?", "by": "サービス別では?", "wide": "すべての顧客では?",
    },
}  # fmt: skip


class _Watched(_Talk):
    """A conversation over the devices a document says to watch."""

    rows = ROWS

    def __init__(self, said: dict[str, str]):
        # The document names no days its tickets are of.
        of_it = {"thing_rows": {k: v for k, v in its_tickets().items() if k != "within"}}
        self.watched = HeldDefinition(
            id="doc:watched",
            kind="condition",
            term=said["term"],
            words=said["term"],
            table=DEVICES,
            whole=True,
            condition=ConditionTree.model_validate({"any_of": [of_it, NO_SERVICE]}),
        )
        its_word = ours(refers=[OF_TICKETS]).model_copy(update={"term": said["word"]})
        self.known = knowing(its_word, term(self.watched))
        [customer] = [c for c in self.known.table(TICKETS).columns if c.name == "customer_id"]
        customer.label = said["column"]
        self.column, self.every = said["column"], said["every"]
        self.previous: PreviousAnswer | None = None
        self.shown: dict = {}


@pytest.mark.parametrize("language", list(OF_WATCHED))
def test_a_definition_the_default_was_placed_in_is_the_document_s_still_when_read_again(language):
    said = OF_WATCHED[language]
    talk = _Watched(said)
    watched = {"measures": [A_DEVICE], "filters": [{"definition": talk.watched.id}]}
    assert talk.ask(said["first"], **watched) == ([["2"]], KEPT, 1)
    # What was counted holds the default among the document's own conditions...
    assert talk.previous is not None and talk.previous.spec is not None
    kept = talk.previous.spec
    [asked] = things_asked(kept)
    assert asked.filters == [OURS_THERE] and tagged(kept) == [talk.watched.tag()]
    # ...which are the document's when it is read as it was kept: none is said to have changed
    # since, or to be written otherwise, and the default is placed in them again.
    again = read_held(talk.known, kept, said["first"], may_send_back=True, replayed=True)
    assert (again.correction, again.refused, again.unplanned, again.notes) == (None, None, None, ())
    [asked] = things_asked(again.spec)
    assert asked.filters == [] and tagged(again.spec) == [talk.watched.tag()]
    assert with_default_filters(talk.known, again.spec, said["first"]) == kept
    # The writer of the question after it is shown the document's word alone.
    by_service = watched | {"dimensions": [SERVICE]}
    ours_by_service = [["svc-x", "1"], ["svc-y", "1"]]
    assert talk.ask(said["by"], **by_service) == (ours_by_service, KEPT, 1)
    shown = talk.shown["previous_answer"]["spec"]
    assert shown["filters"] == [{"definition": talk.watched.id}] and "defaulted" not in shown
    everyone_s = [["svc-x", "2"], ["svc-y", "1"]]
    assert talk.ask(said["wide"], wide=True, **by_service) == (everyone_s, LIFTED, 1)
    [asked] = things_asked(talk.previous.spec)
    assert asked.filters == [] and tagged(talk.previous.spec) == [talk.watched.tag()]


# A person's definition of the homes near a store, the default on the stores alone.
OF_NEARBY = {
    "ko": {
        "word": "우리 고객사", "column": "고객사", "every": "모든 고객사", "term": "매장 생활권",
        "first": "매장 생활권 집은 몇 채야?", "by": "지역별로는?", "wide": "모든 고객사로 보면?",
        "sum": "지역 구분 없이 합치면?",
    },
    "en": {
        "word": "our customer", "column": "customer", "every": "all customers",
        "term": "store catchment", "first": "How many homes are in the store catchment?",
        "by": "By district?", "wide": "And for all customers?",
        "sum": "And without the districts?",
    },
    "ja": {
        "word": "自社の顧客", "column": "顧客", "every": "すべての顧客", "term": "店舗生活圏",
        "first": "店舗生活圏の家は何軒?", "by": "地区別では?", "wide": "すべての顧客では?",
        "sum": "地区に分けずに合計すると?",
    },
}  # fmt: skip


class _Nearby(_Talk):
    """A conversation over the homes near a store, as a person defined them."""

    rows = PLACES

    def __init__(self, said: dict[str, str]):
        its_word = ours(refers=[OF_STORES]).model_copy(update={"term": said["word"]})
        nearby = defined_by(said["term"], relation("store", "concept"))
        self.known = homes_and_stores(its_word, nearby, label=said["column"])
        self.column, self.every = said["column"], said["every"]
        self.previous: PreviousAnswer | None = None
        self.shown: dict = {}


@pytest.mark.parametrize("language", list(OF_NEARBY))
def test_what_a_person_defines_by_what_is_near_is_the_asker_s_in_a_conversation(language):
    said = OF_NEARBY[language]
    talk = _Nearby(said)
    nearby = {"measures": [A_HOME], "used_terms": [said["term"]]}
    assert talk.ask(said["first"], **nearby) == ([["1"]], KEPT, 1)
    assert talk.previous is not None and talk.previous.spec is not None
    assert [n.filters for n in talk.previous.spec.near] == [[OUR_STORES]]
    by_district = nearby | {"dimensions": [DISTRICT]}
    assert talk.ask(said["by"], **by_district) == ([["north", "1"]], KEPT, 1)
    # Its writer is shown none of what the code placed.
    assert OUR_STORES.value not in str(talk.shown["previous_answer"]["spec"])
    assert "defaulted" not in talk.shown["previous_answer"]["spec"]
    of_everyone = [["north", "2"], ["south", "1"]]
    assert talk.ask(said["wide"], wide=True, **by_district) == (of_everyone, LIFTED, 1)
    # What is asked next of an answer of every customer is of them all still.
    assert talk.ask(said["sum"], ("grain", "district"), **nearby) == ([["3"]], LIFTED, 1)


# The lines of the orders of June, the customer on the orders alone.
OF_JUNE = {
    "ko": {
        "word": "우리 고객사", "column": "고객사", "every": "모든 고객사",
        "first": "2026년 6월에 주문된 줄은 몇 개야?", "by": "제품별로는?",
        "wide": "모든 고객사로 보면?", "sum": "제품 구분 없이 합치면?",
    },
    "en": {
        "word": "our customer", "column": "customer", "every": "all customers",
        "first": "How many lines were ordered in June 2026?", "by": "By product?",
        "wide": "And for all customers?", "sum": "And without the products?",
    },
    "ja": {
        "word": "自社の顧客", "column": "顧客", "every": "すべての顧客",
        "first": "2026年6月に注文された明細は何件?", "by": "製品別では?",
        "wide": "すべての顧客では?", "sum": "製品に分けずに合計すると?",
    },
}  # fmt: skip
JUNE_SAID = {"ko": "2026년 6월", "en": "June 2026", "ja": "2026年6月"}


class _Ordered(_Talk):
    """A conversation over the lines of orders, by the date each was ordered on."""

    rows = ORDER_ROWS

    def __init__(self, said: dict[str, str]):
        its_word = ours(refers=[THEIR_ORDERS]).model_copy(update={"term": said["word"]})
        self.known = orders_and_lines(its_word, label=said["column"])
        self.column, self.every = said["column"], said["every"]
        self.previous: PreviousAnswer | None = None
        self.shown: dict = {}


@pytest.mark.parametrize("language", list(OF_JUNE))
def test_lines_by_the_date_of_their_orders_are_the_asker_s_in_a_conversation(language):
    said = OF_JUNE[language]
    talk = _Ordered(said)
    june = {"measures": [A_LINE], "period": ORDERED_IN_JUNE | {"quote": JUNE_SAID[language]}}
    assert talk.ask(said["first"], **june) == ([["2"]], KEPT, 1)
    by_product = june | {"dimensions": [A_PRODUCT]}
    assert talk.ask(said["by"], **by_product) == ([["p", "1"], ["q", "1"]], KEPT, 1)
    # Its writer is shown none of what the code placed.
    assert "filters" not in talk.shown["previous_answer"]["spec"]
    assert "defaulted" not in talk.shown["previous_answer"]["spec"]
    of_everyone = [["p", "2"], ["q", "2"]]
    assert talk.ask(said["wide"], wide=True, **by_product) == (of_everyone, LIFTED, 1)
    # What is asked next of an answer of every customer is of them all still.
    assert talk.ask(said["sum"], ("grain", "product"), **june) == ([["4"]], LIFTED, 1)


# A default on a table the answer read only to break its figures down: a follow-up that asks for
# their total reads it no more, and the code places a default only on what a spec reads.
ORDERS, MEMBERS, GOODS_SOLD = "shop.orders", "shop.members", "shop.goods"
OF_MEMBERS = {
    "ko": {
        "word": "우리 회원", "column": "등급", "every": "모든 등급",
        "by": "국가별 주문 수는?", "web": "나누지 말고 web만",
        "wide": "나누지 말고 모든 등급의 web만",
        "channels": "채널별로는?", "goods": "상품은 몇 개야?",
    },
    "en": {
        "word": "our members", "column": "grade", "every": "all grades",
        "by": "How many orders by country?", "web": "Only web, in one total",
        "wide": "Only web, of all grades, in one total",
        "channels": "By channel?", "goods": "And how many goods are there?",
    },
    "ja": {
        "word": "自社の会員", "column": "等級", "every": "すべての等級",
        "by": "国別の注文数は?", "web": "分けずにwebだけ", "wide": "分けずにすべての等級のwebだけ",
        "channels": "チャネル別では?", "goods": "商品は何個?",
    },
}  # fmt: skip
OF_ORDERS = {"table": ORDERS, "aggregation": "count", "label": "orders"}
COUNTRY = {"table": MEMBERS, "column": "country", "label": "country"}
BY_WEB = {"table": ORDERS, "column": "channel", "op": "=", "value": "web"}
OWN_GRADES = {"table": MEMBERS, "column": "grade", "op": "in", "value": ["gold", "silver"]}
UNAPPLIED = [DEFAULT_UNAPPLIED]
MEMBER_ROWS = {
    MEMBERS: [("k1", "KR", "gold"), ("k2", "US", "silver"), ("k3", "KR", "bronze")],
    ORDERS: [
        ("o1", "k1", "web"),
        ("o2", "k1", "app"),
        ("o3", "k2", "web"),
        ("o4", "k3", "web"),
        ("o5", "k3", "web"),
        ("o6", "k2", "app"),
    ],
    GOODS_SOLD: [("g1",), ("g2",), ("g3",)],
}


class _Members(_Talk):
    """A conversation over the orders of members, the asker's own being the gold and the silver."""

    rows = MEMBER_ROWS

    def __init__(self, said: dict[str, str]):
        grades = ["gold", "silver", "bronze"]
        of_member = [
            column("member_id", "string", "identifier"),
            column("country", "string", "dimension"),
            column("grade", "string", "code", label=said["column"], values=grades),
        ]
        of_order = [
            column("order_id", "string", "identifier"),
            column("member_id", "string", "identifier"),
            column("channel", "string", "code", values=["web", "app"]),
        ]
        goods = [column("goods_id", "string", "identifier")]
        tables = [
            table(ORDERS, of_order, key_columns=["order_id"], key_verified=True),
            table(MEMBERS, of_member, key_columns=["member_id"], key_verified=True),
            table(GOODS_SOLD, goods, key_columns=["goods_id"], key_verified=True),
        ]
        ours = TermKnowledge(
            term=said["word"],
            meaning="gold, silver",
            refers=[TermRef(table=MEMBERS, column="grade", values=["gold", "silver"])],
            default_filter=True,
            source="user",
            added_by="u",
            added_at=datetime(2026, 7, 1, tzinfo=UTC),
        )
        joined = join(ORDERS, MEMBERS, ("member_id", "member_id"))
        self.known = snapshot(tables, [joined]).model_copy(update={"terms": [ours]})
        self.column, self.every = said["column"], said["every"]
        self.previous: PreviousAnswer | None = None
        self.shown: dict = {}

    def begun(self, said: dict[str, str]) -> _Members:
        """The orders of the asker's own, by country."""
        first = self.ask(said["by"], measures=[OF_ORDERS], dimensions=[COUNTRY])
        assert first == ([["KR", "2"], ["US", "2"]], KEPT, 1)
        return self


@pytest.mark.parametrize("language", list(OF_MEMBERS))
def test_the_default_of_a_table_read_no_more_is_kept_or_said(language):
    said = OF_MEMBERS[language]
    web = {"measures": [OF_ORDERS], "filters": [BY_WEB]}
    grain = ("grain", "country")
    ours = {"filters": [BY_WEB, OWN_GRADES]}
    # Told of what it leaves out, its writer holds the orders to those of the asker's own...
    talk = _Members(said).begun(said)
    assert "filters" not in str(talk.shown)
    assert talk.ask(said["web"], grain, again=ours, **web) == ([["2"]], KEPT, 2)
    # ...by a condition of its own, which the next one is shown, and keeps.
    channel = {"dimensions": [{"table": ORDERS, "column": "channel", "label": "channel"}]}
    by_channel = talk.ask(said["channels"], **(web | channel | ours))
    assert by_channel == ([["web", "2"]], KEPT, 1)
    assert OWN_GRADES in talk.shown["previous_answer"]["spec"]["filters"]
    # Left out all the same, or said to be left out, the answer says that it was not applied.
    talk = _Members(said).begun(said)
    assert talk.ask(said["web"], grain, **web) == ([["4"]], UNAPPLIED, 2)
    talk = _Members(said).begun(said)
    assert talk.ask(said["web"], grain, ("subject", "grade"), **web) == ([["4"]], UNAPPLIED, 1)


@pytest.mark.parametrize("language", list(OF_MEMBERS))
def test_the_default_of_a_table_read_no_more_is_not_asked_of_every_question(language):
    said = OF_MEMBERS[language]
    web = {"measures": [OF_ORDERS], "filters": [BY_WEB]}
    # Asked for every grade: lifted, and nothing is lost.
    talk = _Members(said).begun(said)
    assert talk.ask(said["wide"], ("grain", "country"), wide=True, **web) == ([["4"]], [], 1)
    # Rows that name no member are nobody's.
    talk = _Members(said).begun(said)
    goods = {"table": GOODS_SOLD, "aggregation": "count", "label": "goods"}
    left = (("measures", "orders"), ("grain", "country"))
    assert talk.ask(said["goods"], *left, measures=[goods]) == ([["3"]], [], 1)
    # A question of its own is the asker's as it reads.
    talk = _Members(said).begun(said)
    assert talk.ask(said["web"], anew=True, **web) == ([["4"]], [], 1)


def test_the_rows_of_an_inner_query_and_of_a_list_are_the_asker_s_too():
    said = OF_MEMBERS["en"]
    talk = _Members(said).begun(said)
    assert talk.previous is not None and talk.previous.spec is not None
    channel = {"table": ORDERS, "column": "channel", "label": "channel"}
    each = {"measures": [OF_ORDERS], "dimensions": [channel]}
    average = {"aggregation": "avg", "table": "over", "column": "m0", "label": "average"}
    listed = {"records_from": {"table": ORDERS}, "dimensions": [channel]}
    for given in ({"over": each, "measures": [average]}, listed):
        spec = QuerySpec.model_validate({"answerable": True, **given})
        behind = left_behind(talk.known, talk.previous.spec, spec, said["web"])
        assert [(term.term, ref.table) for term, ref in behind] == [(said["word"], MEMBERS)]
