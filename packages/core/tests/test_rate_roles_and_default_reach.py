"""Synthetic: rates of one name on a result column
checked against the role's success and failure values (a disagreeing one is a definition
pair for a person); a ratio a spec writes counting two different columns refused; a
default filter's reach measured, and a table it does not reach said beside an answer."""

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_default_filter import DEVICES, TICKETS, ours
from test_default_filter import knowing as customers
from test_name_collisions import REGISTRY, known, metric
from test_query import FakeModel

from core.analysis.athena import QueryResult
from core.analysis.interpret import Filter
from core.knowledge.definitions import role_rate_pairs
from core.knowledge.model import Concept, ConceptBinding, RoleBinding, TermRef
from core.query.answer import answer
from core.query.default_filter import uncovered, uncovered_reads, uncovered_tables
from core.query.ratio_keys import counted_apart_ratio
from core.query.spec import Condition, Derived, Measure, Near, QuerySpec, StatedScope
from core.query.stated_scopes import reading

# --- Rates against the role's outcomes -------------------------------------------------

OK, BAD, LOCKED = "on", "off", "locked"


def _rate(name, label, counted, among, synonyms=("구성 성공률",)):
    over = metric(
        "d.gadget", f"{name}_over", f"{label} 분모",
        filters=[Filter(column="state", op="in", value=among)] if among else [],
    )  # fmt: skip
    rate = metric(
        "d.gadget", name, label, synonyms=list(synonyms),
        filters=[Filter(column="state", op="in", value=counted)],
    ).model_copy(update={"divide_by": over.id})  # fmt: skip
    return [rate, over]


WITHIN = _rate("within", "구성 성공률(결과 확정 기준)", [OK], [OK, BAD])
# "locked" is neither a success nor a failure: counted as both.
LOCKED_IN = _rate("locked_in", "구성 성공률(완료 기준)", [OK, LOCKED], [OK, LOCKED, BAD])
OVER_ALL = _rate("over_all", "구성 성공률(전체 기준)", [OK], [])
ROLE = RoleBinding(table="d.gadget", column="state", service="", success=[OK], failure=[BAD])


def _roles(*metrics):
    data = known(*metrics)
    state = Concept(name="state", label="결과 상태", role_bindings=[ROLE])
    return data.model_copy(update={"concepts": [*data.concepts, state]})


def test_a_rate_counting_another_value_as_an_outcome_is_paired_with_one_within_the_role():
    data = _roles(*WITHIN, *LOCKED_IN, *OVER_ALL)
    pairs = [(a.id, b.id) for a, b in role_rate_pairs(data)]
    # The one counting "locked" beside the one within the role, over a denominator of
    # its kind (held on the column): one pair, for a person to rule on.
    assert pairs == [(WITHIN[0].id, LOCKED_IN[0].id)]
    # Every rate within the role: nothing to rule on.
    assert role_rate_pairs(_roles(*WITHIN, *OVER_ALL)) == []
    # No role values known: nothing judged.
    plain = known(*WITHIN, *LOCKED_IN)
    assert role_rate_pairs(plain) == []
    # Of another name: not one figure, no pair.
    other = _rate("other", "잠금 포함 비율", [OK, LOCKED], [OK, LOCKED, BAD], synonyms=())
    assert role_rate_pairs(_roles(*WITHIN, *other)) == []


# --- A ratio of the spec's own counting two columns ------------------------------------


def _counts(gadget_unique: bool):
    data = known(*WITHIN)
    table = data.table(REGISTRY.id)
    serial = table.columns[0].model_copy(update={"name": "serial"})
    table = table.model_copy(
        update={
            "columns": [*table.columns, serial],
            "key_columns": ["gadget_id"],
            "key_verified": True,
            "unique_sets": [["serial"]] if gadget_unique else [],
        }
    )
    return data.model_copy(update={"tables": [table, *data.tables[1:]]})


def _apart_spec() -> QuerySpec:
    return QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table="d.gadget", aggregation="count_distinct", column="serial", label="성공",
                filters=[{"table": "d.gadget", "column": "state", "op": "=", "value": OK}],
            ),
            Measure(
                table="d.gadget", aggregation="count_distinct", column="gadget_id", label="전체"
            ),
            Measure(label="성공률", derive=Derived(op="ratio", of=0, other=1)),
        ],
    )  # fmt: skip


def test_a_spec_ratio_counting_two_columns_is_refused_unless_both_are_unique_keys():
    refused = counted_apart_ratio(_counts(gadget_unique=False), _apart_spec())
    assert refused is not None and refused[0] == "ratio.counted_apart"
    assert {refused[1]["numerator"], refused[1]["denominator"]} == {"serial", "gadget_id"}
    # Both counted unique (one row each): the same devices, a share.
    assert counted_apart_ratio(_counts(gadget_unique=True), _apart_spec()) is None
    # The same column on both sides: a share.
    same = _apart_spec()
    same.measures[0] = same.measures[0].model_copy(update={"column": "gadget_id"})
    assert counted_apart_ratio(_counts(gadget_unique=False), same) is None
    # Through the answer: refused, its code said, never answered.
    got = answer(
        "성공률 알려줘", _counts(gadget_unique=False),
        client=FakeModel(_apart_spec().model_dump(mode="json")), model_id="m",
        run_sql=lambda *a: QueryResult(["m0"], [["0.5"]], 0), today=date(2026, 7, 30),
    )  # fmt: skip
    assert got.status != "answered"
    assert got.refusal is not None and got.refusal.code == "ratio.counted_apart"


# --- A default filter's reach ----------------------------------------------------------


def _customer_concept(data):
    customer = Concept(
        name="customer", label="고객사",
        bindings=[
            ConceptBinding(table=DEVICES, columns=["customer_id"]),
            ConceptBinding(table=TICKETS, columns=["customer_id"]),
        ],
    )  # fmt: skip
    return data.model_copy(update={"concepts": [customer]})


def test_a_default_filter_s_unreached_column_is_asked_before_anything_is_counted():
    """A table the asker's default filter does not reach is no table to count
    every customer's rows of: which column is theirs there is asked first."""
    from core.query.scope_choice import uncovered_choice

    term = ours(refers=[TermRef(table=DEVICES, column="customer_id", values=["c-001"])])
    data = _customer_concept(customers(term))
    [missing] = uncovered(data, data.terms[0])
    assert (missing.table, missing.column, missing.values) == (TICKETS, "customer_id", ["c-001"])
    # A spec reading the tickets for a question naming no customer: their scope is unknown.
    tickets = QuerySpec(
        answerable=True, measures=[Measure(table=TICKETS, aggregation="count", label="n")]
    )
    [(found, ref)] = uncovered_reads(data, tickets, "티켓 수")
    asked = uncovered_choice(data, [(found, ref)])
    assert asked.kind == "choice" and asked.term == term.term
    assert [[(r.table, r.column, r.values) for r in o.refers] for o in asked.options] == [
        [(TICKETS, "customer_id", ["c-001"])]
    ]
    assert not any("전체" in o.label for o in asked.options)
    # The spec already holds that table to the term's values,
    # on its own column or through a table it is joined to: counted with it, nothing asked.
    held = tickets.model_copy(
        update={"filters": [Condition(table=TICKETS, column="customer_id", op="=", value="c-001")]}
    )
    assert uncovered_reads(data, held, "티켓 수") == []
    joined = tickets.model_copy(
        update={
            "filters": [Condition(table=DEVICES, column="customer_id", op="in", value=["c-001"])]
        }
    )
    assert uncovered_reads(data, joined, "티켓 수") == []
    # Nor is it known which of them what is counted is near (Near.target).
    of_devices = Measure(table=DEVICES, aggregation="count", label="n")
    near = Near(table=DEVICES, target=TICKETS, within_m=100)
    close = QuerySpec(answerable=True, measures=[of_devices], near=[near])
    assert uncovered_reads(data, close, "디바이스 수") == [(found, ref)]
    by_hand = near.model_copy(update={"filters": held.filters})
    assert uncovered_reads(data, close.model_copy(update={"near": [by_hand]}), "디바이스 수") == []
    # A condition on another column holds nothing of it: still unknown.
    other = tickets.model_copy(
        update={"filters": [Condition(table=TICKETS, column="ticket_id", op="=", value="c-001")]}
    )
    assert len(uncovered_reads(data, other, "티켓 수")) == 1
    # A question naming all customers lifts the default: nothing to ask.
    every = StatedScope(reading="every", of="고객사", quote="전체 고객사")  # the intent's reading
    every_ticket = tickets.model_copy(update={"scopes": [every]})
    assert uncovered_reads(data, every_ticket, "전체 고객사 티켓 수") == []
    # SQL a path wrote over the tickets is not kept for a question keeping the default.
    assert len(uncovered_tables(data, "티켓 수", {TICKETS})) == 1
    with reading([every]):
        assert uncovered_tables(data, "전체 고객사 티켓 수", {TICKETS}) == []
    # Reached once the person adds it: nothing missing.
    both = _customer_concept(customers(ours()))
    assert uncovered(both, both.terms[0]) == []
    # Not marked a default filter: never read.
    unmarked = _customer_concept(customers(ours(marked=False, refers=term.refers)))
    assert uncovered(unmarked, unmarked.terms[0]) == []
