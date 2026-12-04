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
from core.query.spec import Condition, Measure, QuerySpec, StatedScope
from core.query.stated_scopes import reading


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
    holders = {"kc.devices": True, "kme.devices": False}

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
    holders["kc.devices"] = False
    # The data changed under the same knowledge: measured anew once the kept answers go
    # (PROBE_TTL_SECONDS; forgotten here).
    from core.query.value_probe import forget_measured

    forget_measured()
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
        for service in ("kc", "kme")
    ]  # fmt: skip
    data = snapshot([devices("kc"), devices("kme")]).model_copy(
        update={
            "terms": terms,
            "concepts": [
                Concept(
                    name="device", label="단말",
                    identifiers=["kc.devices.device_id", "kme.devices.device_id"],
                )
            ],
        }
    )  # fmt: skip
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="kc.devices", column="state", aggregation="count", label="상태")],
        filters=[Condition(table="kc.devices", column="device_id", op="=", value="dev-0042")],
    )
    return data, spec, None


def test_a_service_s_value_held_by_another_region_copy_is_that_service_s_not_none():
    """The service option names one region's copy, the value is in the other's: measured on the
    named copy alone it would be 'in none of them' and refused. A service holds what any member of
    its family holds; a table without the column is not measured by it."""
    from core.query.answer import _held_by
    from core.query.spec import Clarification, Option

    known = licences(["customerId-0001"], ["customerId-0003"], rows=1_000_000)
    kme = master("kr", columns(3)).model_copy(update={"id": "kme.devices", "name": "devices"})
    asking = Clarification(
        kind="choice", term="단말", question="어느 서비스?",
        options=[
            Option(label="KC", refers=[TermRef(table="dw.us_user_mst")]),
            Option(label="KME", refers=[TermRef(table="kme.devices")]),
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

    # The KME table has no such column: not measured, so the value decides nothing.
    no_column = known.model_copy(update={"tables": [*known.tables, kme]})
    assert _held_by(no_column, spec, asked, asking, probe) is None
    owned = kme.model_copy(
        update={"columns": [*kme.columns, ColumnKnowledge(name="customerid", type="string")]}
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
    with reading([ALL_CUSTOMERS]):  # the intent's reading of the question (stated_scopes)
        assert family_gate(known, "전체 고객사의 라이선스 수", {eu})[0] is not None


# The intent's reading of words asking every customer (stated_scopes).
ALL_CUSTOMERS = StatedScope(reading="every", of="고객사", quote="전체 고객사")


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
    """'전체 고객사' lifts the default customer: its value decides no region."""
    known = licences(["customerId-0001", "customerId-0002"], ["customerId-0003", "customerId-0004"])
    known.terms = [default_customer(known)]
    said = []
    every = asking("us").model_copy(update={"scopes": [ALL_CUSTOMERS]})
    _, asked = family_choice(known, every, "전체 고객사의 라이선스 수", said=said)
    assert asked is not None and said == []
    said = []
    moved, asked = family_choice(known, asking("us"), "라이선스 수", said=said)
    assert asked is None and moved.measures[0].metric == nru("eu").id


def test_each_service_is_measured_on_its_own_column_for_the_condition():
    """One service's profileinfo_name is another's profile_name (the same label): the value
    is looked for in each under its own name; a service with no column told for it is not
    known, so nothing is said absent."""
    from test_query_semantics import column, snapshot, table

    from core.query.answer import _held_by
    from core.query.spec import Clarification, Option

    def devices(service, name, label="프로파일 이름"):
        return table(
            f"{service}.devices",
            [
                column("device_id", "string", "identifier"),
                column(name, "string", "attribute", label=label),
            ],
            role="dimension",
            partition_bytes=1000,
        )

    asking = Clarification(
        kind="choice", term="단말", question="어느 서비스?",
        options=[
            Option(label="KC", refers=[TermRef(table="kc.devices")]),
            Option(label="KME", refers=[TermRef(table="kme.devices")]),
        ],
    )  # fmt: skip
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="kc.devices", aggregation="count", label="n")],
        filters=[
            Condition(table="kc.devices", column="profileinfo_name", op="=", value="Kiosk-01")
        ],
    )
    asked = "'Kiosk-01' 프로파일 단말 수"
    probed = []

    def probe(table, column, value):
        probed.append((table, column))
        return table == "kme.devices"

    known = snapshot([devices("kc", "profileinfo_name"), devices("kme", "profile_name")])
    assert _held_by(known, spec, asked, asking, probe) == (
        ["kme.devices"],
        "profileinfo_name",
        "Kiosk-01",
    )
    assert ("kme.devices", "profile_name") in probed
    # Measured absent in both: said so; a column not told (another label): not known.
    assert _held_by(known, spec, asked, asking, lambda *_: False) == (
        [],
        "profileinfo_name",
        "Kiosk-01",
    )
    unlabelled = snapshot([devices("kc", "profileinfo_name"), devices("kme", "pname", label="")])
    assert _held_by(unlabelled, spec, asked, asking, lambda *_: False) is None


def test_the_models_own_question_back_is_settled_by_a_value_one_option_holds():
    """The model asks which service; the id the question writes is in
    one service's table only (measured): read again in it, not asked."""
    from datetime import date

    from test_query import FakeModel, told

    from core.analysis.athena import QueryResult
    from core.query.answer import answer
    from core.query.spec import Clarification, Option

    snapshot, spec, _ = _two_services()
    # A sample lists the id in KC's table (no evidence the whole table holds it, nor the
    # other's not): its column, then measured in each.
    next(c for c in snapshot.table("kc.devices").columns if c.name == "device_id").values = [
        "dev-0042"
    ]
    asks = QuerySpec(
        answerable=False,
        clarify=Clarification(
            kind="choice", term="단말", question="어느 서비스?",
            options=[
                Option(label="KC", refers=[TermRef(table="kc.devices")]),
                Option(label="KME", refers=[TermRef(table="kme.devices")]),
            ],
        ),
    )  # fmt: skip
    by_id = Condition(table="kme.devices", column="device_id", op="=", value="dev-0042")
    counted = Measure(table="kme.devices", column="state", aggregation="count", label="상태")
    answered = spec.model_copy(update={"filters": [by_id], "measures": [counted]})

    class Model(FakeModel):
        def converse(self, **request):
            self.spec = (asks if not self.calls else answered).model_dump(mode="json")
            return super().converse(**request)

    def run(table, sql, *_):
        if "LIMIT 1" in sql:
            return QueryResult(["held"], [["1"]] if table == "kme.devices" else [], 0)
        return QueryResult(["m0"], [["7"]], 0)

    model = Model({})
    result = answer(
        "'dev-0042' 단말 상태 수",
        snapshot,
        client=model,
        model_id="m",
        run_sql=run,
        today=date(2026, 10, 22),
    )
    assert result.status == "answered", result.message
    assert len(model.calls) == 2 and '"held_by"' in told(model.calls[1])
    assert "KME" in told(model.calls[1]).split('"held_by"')[1].split("not_held_by")[0]


def test_an_ask_back_option_says_the_words_it_leaves_unread():
    """An option counting every pending order of a question naming
    its approver says so ("승인권자 구분 없음"); the model is told to, by a placeholder
    example ("[word] 구분 없음"), not that case's words."""
    from core.query.intent import system

    SYSTEM = system()

    assert "구분 없음" in SYSTEM and "승인권자" not in SYSTEM
    assert "still leaves a word of the question unread" in SYSTEM


def _three_services():
    """Three services' device tables, each with the customer column."""
    from test_query_semantics import column, snapshot, table

    def devices(service):
        return table(
            f"{service}.devices",
            [
                column("device_id", "string", "identifier"),
                column("customer_id", "string", "identifier", label="고객"),
            ],
            role="dimension",
            partition_bytes=1000,
        )

    return snapshot([devices("kc"), devices("kme"), devices("kai")])


def test_options_are_probed_lazily_in_parallel_and_stop_once_two_hold_it():
    import threading
    import time

    from core.query.value_probe import options_holding

    known = _three_services()
    asked: list[str] = []
    at_once, running = [0], [0]
    lock = threading.Lock()

    def probe(table, column, value):
        with lock:
            asked.append(table)
            running[0] += 1
            at_once[0] = max(at_once[0], running[0])
        time.sleep(0.05)
        with lock:
            running[0] -= 1
        return table != "kai.devices"

    options = {"KC": ["kc.devices"], "KME": ["kme.devices"], "KAI": ["kai.devices"]}
    # Two hold it of three, two enough: nothing decided, stopped.
    assert options_holding(known, options, "kc.devices", "customer_id", "c-1", probe) is None
    assert at_once[0] > 1  # in parallel
    # Every option asked for: each its answer, measured once.
    asked.clear()
    held = options_holding(known, options, "kc.devices", "customer_id", "c-2", probe, enough=3)
    assert held == {"KC": True, "KME": True, "KAI": False}
    assert sorted(asked) == ["kai.devices", "kc.devices", "kme.devices"]


def test_a_probe_answer_is_kept_across_questions_on_the_same_knowledge():
    from core.analysis.athena import QueryResult
    from core.query.value_probe import probing

    known = licences(["customerId-0001"], ["customerId-0003"], rows=1_000_000)
    ran: list[str] = []

    def run(table, sql):
        ran.append(sql)
        return QueryResult(["held"], [["1"]], 0)

    assert probing(known, run)("dw.eu_user_mst", "customerid", "x") is True
    # Another question (a new probe) on the same knowledge: not measured again.
    assert probing(known, run)("dw.eu_user_mst", "customerid", "x") is True and len(ran) == 1
    # Another version of the knowledge, or the table read at another day: measured.
    later = known.model_copy(update={"version": known.version + 1})
    assert probing(later, run)("dw.eu_user_mst", "customerid", "x") is True and len(ran) == 2


def test_the_models_ask_back_options_naming_a_column_are_settled_too():
    """The model's options name a table with its column and values (as
    every clarify does); the option's table is measured, its values are literals."""
    from core.query.spec import Clarification, Option
    from core.query.value_probe import resolved_by_value

    known = licences(["customerId-0001"], ["customerId-0003"])
    eu, us = "dw.eu_user_mst", "dw.us_user_mst"
    c = "customerId-0001"
    asks = QuerySpec(
        answerable=False,
        clarify=Clarification(
            kind="choice", term="지역", question="어느 지역?",
            options=[
                Option(label=label, refers=[TermRef(table=t, column="customerid", values=[c])])
                for label, t in (("EU", eu), ("US", us))
            ],
        ),
    )  # fmt: skip
    said = resolved_by_value(known, "customerId-0001 라이선스 수", asks, None)
    assert said is not None and '"option": "EU"' in said and '"not_held_by": ["US"]' in said


def test_a_default_filters_customer_decides_no_service():
    """Every service holds the asker's customer: its value is no probe among services; among
    a family's regions it still decides."""
    from core.query.spec import Clarification, Option
    from core.query.value_probe import resolved_by_value

    known = _three_services()
    known.terms = [
        TermKnowledge(
            term="우리 회사", meaning="c-1", default_filter=True,
            refers=[
                TermRef(table=t.id, column="customer_id", values=["c-1"]) for t in known.tables
            ],
            source="t", added_by="a", added_at=datetime.now(UTC),
        )
    ]  # fmt: skip
    asks = QuerySpec(
        answerable=False,
        clarify=Clarification(
            kind="choice",
            term="서비스",
            question="어느 서비스?",
            options=[Option(label=t.id, refers=[TermRef(table=t.id)]) for t in known.tables],
        ),
    )
    probed = []
    assert resolved_by_value(known, "단말 수", asks, lambda *a: probed.append(a) or True) is None
    assert probed == []
    regions = licences(["customerId-0001"], ["customerId-0003"])
    regions.terms = [default_customer(regions)]
    by_region = QuerySpec(
        answerable=False,
        clarify=Clarification(
            kind="choice",
            term="지역",
            question="어느 지역?",
            options=[Option(label=t.id, refers=[TermRef(table=t.id)]) for t in regions.tables],
        ),
    )
    assert resolved_by_value(regions, "라이선스 수", by_region, None) is not None


def test_a_question_its_spec_splits_probes_nothing_its_parts_do():
    """A spec splitting the question (its parts) and asking which service would measure the
    value in every option first (seconds of probes), then drop it with the split. Split
    first: no probe in the whole; each part probes for itself."""
    from datetime import date

    from test_query import FakeModel

    from core.analysis.athena import QueryResult
    from core.query.answer import answer
    from core.query.spec import Clarification, Option

    snapshot, _, _ = _two_services()
    splits = QuerySpec(
        answerable=False,
        parts=["'dev-0042' 단말 상태 수", "'dev-0042' 단말 등록일"],
        filters=[Condition(table="kc.devices", column="device_id", op="=", value="dev-0042")],
        clarify=Clarification(
            kind="choice", term="단말", question="어느 서비스?",
            options=[
                Option(label="KC", refers=[TermRef(table="kc.devices")]),
                Option(label="KME", refers=[TermRef(table="kme.devices")]),
            ],
        ),
    )  # fmt: skip
    probed: list[str] = []

    def run(table, sql, *_):
        probed.append(sql)
        return QueryResult(["held"], [["1"]] if table == "kme.devices" else [], 0)

    result = answer(
        "'dev-0042' 단말 상태 수와 등록일",
        snapshot,
        client=FakeModel(splits.model_dump(mode="json")),
        model_id="m",
        run_sql=run,
        today=date(2026, 10, 22),
        split=True,
    )
    # Run as its parts, each asking its own service: nothing probed here.
    assert result.status == "split" and result.parts == splits.parts
    assert probed == []
