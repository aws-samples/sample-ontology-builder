"""A family member (a region's table) or a service's table picked by a value the
question names that it alone holds: known whole, or measured by one bounded probe
(query/value_probe.py). Synthetic."""

import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_table_families import asking, columns, knowing, master, nru

from core.knowledge.model import ColumnKnowledge, TermKnowledge, TermRef
from core.query.alike_tables import family_asked, family_choice
from core.query.spec import Condition, Measure, QuerySpec


def licences(eu_values, us_values, rows=15):
    def member(region, values):
        cols = [
            *columns(20),
            ColumnKnowledge(name="customerid", type="string", role="identifier", values=values),
        ]
        return master(region, cols).model_copy(
            update={"label": "licences", "rows": rows, "partition_bytes": 1000}
        )

    return knowing(tables=[member("eu", eu_values), member("us", us_values)]).model_copy(
        update={"metrics": [nru("eu"), nru("us")]}
    )


QUESTION = "customerId-0001 고객의 라이선스 수"


def test_a_value_one_member_holds_whole_picks_it_and_says_why():
    known = licences(["customerId-0001", "customerId-0002"], ["customerId-0003"])
    said = []
    moved, asked = family_choice(known, asking("us"), QUESTION, said=said)
    assert asked is None and moved.measures[0].metric == nru("eu").id
    assert [n.code for n in said] == ["table.picked_by_value"]
    assert "customerId-0001" in said[0].text
    # Before any spec, the region is not asked either.
    assert family_asked(known, "licences 몇 개? " + QUESTION) is None


def test_the_default_filters_customer_picks_the_member_too():
    known = licences(["customerId-0001"], ["customerId-0003"]).model_copy(
        update={
            "terms": [
                TermKnowledge(
                    term="우리 회사", meaning="customerId-0001", default_filter=True,
                    refers=[TermRef(table="dw.eu_user_mst", column="customerid",
                                    values=["customerId-0001"])],
                    source="t", added_by="a", added_at=datetime.now(UTC),
                )
            ]
        }
    )  # fmt: skip
    moved, asked = family_choice(known, asking("us"), "라이선스 수")
    assert asked is None and moved.measures[0].metric == nru("eu").id


def test_a_sampled_list_is_no_evidence_a_probe_measures_it():
    known = licences(["customerId-0001"], ["customerId-0003"], rows=1_000_000)
    _, asked = family_choice(known, asking("us"), QUESTION)
    assert asked is not None  # a sample: not told
    probed = []

    def probe(table, column, value):
        probed.append(table)
        return table == "dw.eu_user_mst"

    moved, asked = family_choice(known, asking("us"), QUESTION, probe=probe)
    assert asked is None and moved.measures[0].metric == nru("eu").id
    assert sorted(probed) == ["dw.eu_user_mst", "dw.us_user_mst"]
    # Held by both: asked as before.
    _, asked = family_choice(known, asking("us"), QUESTION, probe=lambda *a: True)
    assert asked is not None


def test_a_probe_is_bounded_before_it_runs_and_asked_once():
    from core.analysis.athena import QueryResult
    from core.query.value_probe import PROBE_BYTES, probing

    known = licences([], [])
    ran = []

    def run(table, sql):
        ran.append(sql)
        return QueryResult(["held"], [["1"]], 0)

    probe = probing(known, run)
    assert probe("dw.eu_user_mst", "customerid", "c'1") is True
    assert probe("dw.eu_user_mst", "customerid", "c'1") is True and len(ran) == 1
    assert "LIMIT 1" in ran[0] and "'c''1'" in ran[0]
    big = known.model_copy(deep=True)
    big.tables[0].partition_bytes = PROBE_BYTES + 1
    assert probing(big, run)("dw.eu_user_mst", "customerid", "x") is None


def test_a_quoted_value_one_service_holds_is_answered_from_it_and_none_is_said():
    from core.analysis.athena import QueryResult
    from core.query import answer as answering

    snapshot, spec, ask_back = _two_services()
    holders = {"jc.devices": True, "jme.devices": False}

    def run(table, sql):
        if "LIMIT 1" in sql:
            return QueryResult(["held"], [["1"]] if holders[table] else [], 0)
        return QueryResult(["m0"], [["7"]], 0)

    result = answering.Answer(question="q", status="answered", knowledge_version=1)
    # Without a probe: asked which service, as before.
    _, ended, _ = answering._service_asks(result, spec, snapshot, "'dev-0042' 단말의 상태", [])
    assert ended is not None and ended[0].status == "needs_clarification"
    probe = answering.probing(snapshot, run)
    _, ended, said = answering._service_asks(
        result, spec, snapshot, "'dev-0042' 단말의 상태", [], probe
    )
    assert ended is None and said is not None and said.code == "table.picked_by_value"
    holders["jc.devices"] = False
    probe = answering.probing(snapshot, run)
    _, ended, _ = answering._service_asks(
        result, spec, snapshot, "'dev-0042' 단말의 상태", [], probe
    )
    assert ended is not None and ended[0].status == "not_answerable"
    assert "dev-0042" in ended[0].message
    del ask_back


def _two_services():
    """Two services' device tables, twins, a question naming neither."""
    from test_query_semantics import column, snapshot, table

    from core.knowledge.model import Concept

    def devices(service):
        return table(
            f"{service}.devices",
            [column("device_id", "string", "identifier"), column("state", "string", "code")],
            role="dimension",
            label="단말",
            partition_bytes=1000,
        )

    terms = [
        TermKnowledge(
            term=service.upper(), meaning=f"{service} 서비스",
            refers=[TermRef(table=f"{service}.devices")],
            source="t", added_by="a", added_at=datetime.now(UTC),
        )
        for service in ("jc", "jme")
    ]  # fmt: skip
    data = snapshot([devices("jc"), devices("jme")]).model_copy(
        update={
            "terms": terms,
            "concepts": [
                Concept(
                    name="device", label="단말",
                    identifiers=["jc.devices.device_id", "jme.devices.device_id"],
                )
            ],
        }
    )  # fmt: skip
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="jc.devices", column="state", aggregation="count", label="상태")],
        filters=[Condition(table="jc.devices", column="device_id", op="=", value="dev-0042")],
    )
    return data, spec, None


def test_a_service_s_value_held_by_another_region_copy_is_that_service_s_not_none():
    """Eval J 2026-10-21: the service option named one region's copy, the value was in the
    other's; measured on the named copy alone it was 'in none of them' and refused. A
    service holds what any member of its family holds; a table without the column is
    not measured by it."""
    from core.query.answer import _held_by
    from core.query.spec import Clarification, Option

    known = licences(["customerId-0001"], ["customerId-0003"], rows=1_000_000)
    jme = master("kr", columns(3)).model_copy(update={"id": "jme.devices", "name": "devices"})
    asking = Clarification(
        kind="choice", term="단말", question="어느 서비스?",
        options=[
            Option(label="JC", refers=[TermRef(table="dw.us_user_mst")]),
            Option(label="JME", refers=[TermRef(table="jme.devices")]),
        ],
    )  # fmt: skip
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(metric=nru("us").id, label="n")],
        filters=[
            Condition(table="dw.us_user_mst", column="customerid", op="=", value="customerId-0001")
        ],
    )
    asked = "'customerId-0001' 단말 수"

    def probe(table, column, value):
        return table == "dw.eu_user_mst"

    # The JME table has no such column: not measured, so the value decides nothing.
    no_column = known.model_copy(update={"tables": [*known.tables, jme]})
    assert _held_by(no_column, spec, asked, asking, probe) is None
    owned = jme.model_copy(
        update={"columns": [*jme.columns, ColumnKnowledge(name="customerid", type="string")]}
    )
    with_column = known.model_copy(update={"tables": [*known.tables, owned]})
    assert _held_by(with_column, spec, asked, asking, probe) == (
        ["dw.us_user_mst"],
        "customerid",
        "customerId-0001",
    )


def test_the_gate_after_the_answer_keeps_the_member_a_value_picked():
    """family_gate decides as family_choice did: a member picked by a value (the
    question's, its spec's condition, the default filter it keeps) is not asked again
    once the answer read it; another member read for it is still asked."""
    from core.query.alike_tables import family_gate

    known = licences(["customerId-0001", "customerId-0002"], ["customerId-0003"])
    eu, us = "dw.eu_user_mst", "dw.us_user_mst"
    asked, _ = family_gate(known, QUESTION, {eu})
    assert asked is None
    assert family_gate(known, QUESTION, {us})[0] is not None
    # The value in the spec's condition only (the question says the customer by name).
    spec = asking("eu").model_copy(
        update={
            "filters": [Condition(table=eu, column="customerid", op="=", value="customerId-0001")]
        }
    )
    assert family_gate(known, "Red 고객의 라이선스 수", {eu})[0] is not None
    assert family_gate(known, "Red 고객의 라이선스 수", {eu}, spec=spec)[0] is None
    # The default filter's customer, kept: decided; lifted ("전체 고객사"): asked.
    known.terms = [default_customer(known)]
    assert family_gate(known, "라이선스 수", {eu})[0] is None
    assert family_gate(known, "전체 고객사의 라이선스 수", {eu})[0] is not None


def default_customer(known):
    for table in known.tables:
        for column in table.columns:
            if column.name == "customerid":
                column.label, column.synonyms = "고객", ["고객사", "customer"]
    return TermKnowledge(
        term="우리 회사",
        meaning="customerId-0001",
        default_filter=True,
        refers=[
            TermRef(table=t.id, column="customerid", values=["customerId-0001"])
            for t in known.tables
        ],
        source="synthetic",
        added_by="test",
        added_at=datetime(2026, 10, 22, tzinfo=UTC),
    )


def test_a_default_the_question_lifts_picks_no_member():
    """'전체 고객사' lifts the default customer: its value decides no region (R4)."""
    known = licences(["customerId-0001", "customerId-0002"], ["customerId-0003", "customerId-0004"])
    known.terms = [default_customer(known)]
    said = []
    _, asked = family_choice(known, asking("us"), "전체 고객사의 라이선스 수", said=said)
    assert asked is not None and said == []
    said = []
    moved, asked = family_choice(known, asking("us"), "라이선스 수", said=said)
    assert asked is None and moved.measures[0].metric == nru("eu").id
