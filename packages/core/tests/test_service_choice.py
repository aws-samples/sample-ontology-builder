"""A question naming no service is never answered from one service's twin picked silently
(query/service_choice.py): three services, each holding its own devices (one concept,
three populations, no shared structure). Synthetic tables only; the model is a fake."""

import sys
from datetime import UTC, date, datetime
from pathlib import Path as FilePath

import pytest

from core.analysis.athena import QueryResult
from core.knowledge.model import (
    ColumnKnowledge,
    Concept,
    ConceptBinding,
    KnowledgeSnapshot,
    TableKnowledge,
    TermKnowledge,
    TermRef,
)
from core.query.answer import answer
from core.query.path import Path, PathAnswer
from core.query.service_choice import asked_by_person, service_choice, service_gate
from core.query.spec import Condition, Dimension, InnerQuery, Measure, QuerySpec, StatedScope
from core.query.stated_scopes import reading

sys.path.insert(0, str(FilePath(__file__).parent))
from test_query import FakeModel

SERVICES = ("alpha", "bravo", "charlie")


def devices(service: str, own: int) -> TableKnowledge:
    """A service's device list: `id`, a patch date, and columns of its own (no family)."""
    return TableKnowledge(
        id=f"dw.{service}_devices", source_id="s", database="dw", name=f"{service}_devices",
        role="dimension", label=f"{service.title()} 단말",
        columns=[
            ColumnKnowledge(name="id", type="string", role="identifier"),
            ColumnKnowledge(name="patch_date", type="date", role="attribute"),
            *(
                ColumnKnowledge(name=f"{service[0]}{i:02d}", type="string", role="other")
                for i in range(own)
            ),
        ],
    )  # fmt: skip


CAMPAIGNS = TableKnowledge(
    id="dw.alpha_campaigns", source_id="s", database="dw", name="alpha_campaigns",
    role="event", label="Alpha 캠페인",
    columns=[ColumnKnowledge(name="campaign_id", type="string", role="identifier")],
)  # fmt: skip


def service(name: str, *tables: str) -> TermKnowledge:
    return TermKnowledge(
        term=name.title(), meaning=f"자료가 컬렉션을 묶은 서비스 이름: {name.title()}",
        refers=[TermRef(table=t) for t in tables], source="source-context:s:1",
        added_by="ctx", added_at=datetime.now(UTC),
    )  # fmt: skip


def knowing(*terms: TermKnowledge) -> KnowledgeSnapshot:
    tables = [devices(s, 3 + 2 * i) for i, s in enumerate(SERVICES)]
    return KnowledgeSnapshot(
        project_id="p", version=1, created_at=datetime.now(UTC), analysis_runs=[],
        tables=[*tables, CAMPAIGNS], joins=[], code_domains=[],
        concepts=[
            Concept(
                name="device", label="단말",
                bindings=[
                    ConceptBinding(table=t.id, columns=["id"], identity=True) for t in tables
                ],
            )
        ],
        metrics=[],
        terms=[
            service("alpha", "dw.alpha_devices", "dw.alpha_campaigns"),
            service("bravo", "dw.bravo_devices"),
            service("charlie", "dw.charlie_devices"),
            *terms,
        ],
    )  # fmt: skip


def counting(of: str, *, patched_before: str | None = None) -> QuerySpec:
    table = f"dw.{of}_devices"
    return QuerySpec(
        answerable=True,
        measures=[Measure(table=table, aggregation="count", label="단말 수")],
        filters=[Condition(table=table, column="patch_date", op="<", value=patched_before)]
        if patched_before
        else [],
    )


OLD = "2024-01-01"


def every_service(quote: str) -> StatedScope:
    """The intent's reading of words asking every service at once (stated_scopes)."""
    return StatedScope(reading="every", of="서비스", kind="service", quote=quote)


def left_out(service: str, quote: str) -> StatedScope:
    """The intent's reading of words leaving a service out (stated_scopes)."""
    return StatedScope(reading="except", of=service, kind="service", quote=quote)


def test_no_service_named_asks_back_one_option_per_service():
    spec, asked, said = service_choice(
        knowing(), counting("bravo", patched_before=OLD), "보안 패치 2024년 이전 단말 수"
    )
    assert said is None and asked is not None and asked.kind == "choice"
    assert [o.label for o in asked.options] == ["Bravo", "Alpha", "Charlie"]
    assert [[r.table for r in o.refers] for o in asked.options] == [
        ["dw.bravo_devices"],
        ["dw.alpha_devices"],
        ["dw.charlie_devices"],
    ]
    assert spec == counting("bravo", patched_before=OLD)


def test_a_simple_count_of_every_service_is_answered_side_by_side_never_summed():
    spec, asked, said = service_choice(knowing(), counting("bravo"), "단말 수 알려줘")
    assert asked is None and said is not None and said.code == "service.each"
    assert [m.table for m in spec.measures] == [
        f"dw.{s}_devices" for s in ("bravo", "alpha", "charlie")
    ]
    assert [m.label for m in spec.measures] == [
        "단말 수 (Bravo)",
        "단말 수 (Alpha)",
        "단말 수 (Charlie)",
    ]


def test_a_named_service_or_a_term_or_default_picking_one_is_answered():
    patched = counting("bravo", patched_before=OLD)
    assert service_choice(knowing(), patched, "Bravo 보안 패치 2024년 이전 단말 수") == (
        patched,
        None,
        None,
    )
    assert service_choice(knowing(), patched, "bravo_devices 패치 이전 단말") == (
        patched,
        None,
        None,
    )
    # A term the question says, referring to one service's column.
    patch = TermKnowledge(
        term="보안 패치", meaning="Bravo 단말의 패치 일자",
        refers=[TermRef(table="dw.bravo_devices", column="patch_date")],
        source="person", added_by="alice", added_at=datetime.now(UTC),
    )  # fmt: skip
    assert service_choice(knowing(patch), patched, "보안 패치 2024년 이전 단말 수")[1] is None
    # A person's default (their own scope) set on one service's table.
    own = TermKnowledge(
        term="우리 회사", meaning="우리 테넌트", default_filter=True,
        refers=[TermRef(table="dw.bravo_devices", column="b00", values=["t1"])],
        source="person", added_by="alice", added_at=datetime.now(UTC),
    )  # fmt: skip
    assert service_choice(knowing(own), patched, "패치 2024년 이전 단말 수")[1] is None
    # An earlier pick in the conversation.
    assert service_choice(knowing(), patched, "패치 이전 단말", ["dw.bravo_devices"])[1] is None
    # A table read beside it that only that service has.
    beside = patched.model_copy(
        update={
            "measures": [Measure(table="dw.alpha_devices", aggregation="count", label="단말 수")],
            "filters": [
                Condition(table="dw.alpha_campaigns", column="campaign_id", op="=", value="c")
            ],
        }
    )
    assert service_choice(knowing(), beside, "캠페인 c 단말 수")[1] is None


def test_another_service_named_than_the_one_read_asks_among_the_named():
    _, asked, _ = service_choice(
        knowing(), counting("bravo", patched_before=OLD), "Alpha와 Charlie 패치 이전 단말"
    )
    assert asked is not None and [o.label for o in asked.options] == ["Alpha", "Charlie"]


def test_services_read_on_purpose_or_no_service_terms_leave_the_spec_as_it_is():
    both = counting("alpha").model_copy(
        update={"measures": [*counting("alpha").measures, *counting("bravo").measures]}
    )
    assert service_choice(knowing(), both, "단말 수") == (both, None, None)
    bare = knowing().model_copy(update={"terms": []})
    assert service_choice(bare, counting("bravo"), "단말 수") == (counting("bravo"), None, None)


def test_an_agent_s_own_pick_of_a_service_is_said_for_the_turn_to_finish():
    patched = counting("bravo", patched_before=OLD)
    _, asked, said = service_choice(
        knowing(),
        patched,
        "Bravo 보안 패치 2024년 이전 단말 수",
        person="보안 패치 이전 단말 몇 대야",
    )
    assert asked is None and said is not None and said.code == "service.assumed"
    assert said.params["others"] == "Alpha, Charlie"
    # The person named it, or asked for every service: nothing said.
    assert (
        service_choice(knowing(), patched, "Bravo 패치", person="Bravo 패치 이전 단말")[2] is None
    )
    # The intent read the person's words (person_said) as asking every service.
    each = patched.model_copy(update={"scopes": [every_service("서비스별")]})
    assert (
        service_choice(knowing(), each, "Bravo 패치", person="서비스별 패치 이전 단말")[2] is None
    )


def _later(sql: str, question: str, known: KnowledgeSnapshot, engine: str = "direct"):
    cannot = {"answerable": False, "unsupported": "재집계", "reason": "표현 못 함"}
    path = Path(
        engine=engine,
        run=lambda q, s, p: PathAnswer(status="answered", sql=sql, columns=["n"], rows=[["7"]]),
    )
    return answer(
        question, known, client=FakeModel(cannot), model_id="m",
        run_sql=lambda *a: QueryResult(["n"], [["7"]], 0), today=date(2026, 7, 30), later=[path],
    )  # fmt: skip


@pytest.mark.parametrize("engine", ["ontop", "direct"])
def test_every_path_s_answer_from_one_service_not_picked_is_asked_back(engine):
    sql = 'SELECT count(*) AS "n" FROM "dw"."bravo_devices" WHERE patch_date < DATE \'2024-01-01\''
    asked = _later(sql, "보안 패치 2024년 이전 단말 수", knowing(), engine)
    assert asked.status == "needs_clarification" and asked.rows == [] and asked.sql == ""
    assert [o.label for o in asked.clarification.options] == ["Bravo", "Alpha", "Charlie"]
    assert asked.fallthrough[-1].kind == "service.unpicked"
    named = _later(sql, "Bravo 보안 패치 2024년 이전 단말 수", knowing(), engine)
    assert named.status == "answered" and named.rows == [["7"]]
    # An agent's calculation naming the service the person never said: answered, said.
    with asked_by_person("보안 패치 2024년 이전 단말 수"):
        assumed = _later(sql, "Bravo 보안 패치 2024년 이전 단말 수", knowing(), engine)
    assert assumed.status == "answered"
    assert "service.assumed" in {n.code for n in assumed.notes}


def test_through_the_spec_path_ask_back_side_by_side_and_named():
    def asked(question: str, spec: QuerySpec, rows: list[list[str]]):
        return answer(
            question, knowing(), client=FakeModel(spec.model_dump(mode="json")), model_id="m",
            run_sql=lambda *a: QueryResult([f"m{i}" for i in range(len(rows[0]))], rows, 0),
            today=date(2026, 7, 30),
        )  # fmt: skip

    back = asked("보안 패치 2024년 이전 단말 수", counting("bravo", patched_before=OLD), [["1"]])
    assert back.status == "needs_clarification" and len(back.clarification.options) == 3
    each = asked("단말 수 알려줘", counting("bravo"), [["1", "2", "3"]])
    assert each.status == "answered" and len(each.columns) == 3
    assert "service.each" in {n.code for n in each.notes}
    named = asked("Bravo 단말 수", counting("bravo"), [["4"]])
    assert named.status == "answered" and "bravo_devices" in named.sql
    assert not {"service.each", "service.assumed"} & {n.code for n in named.notes}


def test_the_gate_reads_tables_alone():
    asked, said = service_gate(knowing(), "단말 수", {"dw.charlie_devices"})
    assert said is None and asked is not None and asked.options[0].label == "Charlie"
    assert service_gate(knowing(), "Charlie 단말 수", {"dw.charlie_devices"}) == (None, None)
    assert service_gate(knowing(), "단말 수", {"dw.alpha_devices", "dw.bravo_devices"}) == (
        None,
        None,
    )


def _with(*more: TableKnowledge) -> KnowledgeSnapshot:
    """The three services and more, each a service of its own holding devices."""
    known = knowing()
    [device] = known.concepts
    bound = [ConceptBinding(table=t.id, columns=["id"], identity=True) for t in more]
    return known.model_copy(
        update={
            "tables": [*known.tables, *more],
            "concepts": [device.model_copy(update={"bindings": [*device.bindings, *bound]})],
            "terms": [*known.terms, *(service(t.name.split("_")[0], t.id) for t in more)],
        }
    )


def _bare(name: str, *cols: ColumnKnowledge) -> TableKnowledge:
    """A service's device list without a patch date unless given."""
    return devices(name, 4).model_copy(
        update={
            "columns": [
                ColumnKnowledge(name="id", type="string", role="identifier"),
                *cols,
                ColumnKnowledge(name=f"{name}_x", type="string", role="other"),
            ]
        }
    )


def test_only_services_holding_the_columns_read_are_options():
    labelled = ColumnKnowledge(name="spl", type="date", role="attribute", label="패치 일자")
    known = _with(_bare("delta"), _bare("echo", labelled))
    # The read table's patch column is labelled like echo's (other name, same label).
    bravo = known.table("dw.bravo_devices")
    marked = bravo.model_copy(
        update={
            "columns": [
                c.model_copy(update={"label": "패치 일자"}) if c.name == "patch_date" else c
                for c in bravo.columns
            ]
        }
    )
    known = known.model_copy(
        update={"tables": [marked if t.id == bravo.id else t for t in known.tables]}
    )
    _, asked, _ = service_choice(known, counting("bravo", patched_before=OLD), "패치 이전 단말 수")
    assert asked is not None
    assert [o.label for o in asked.options] == ["Bravo", "Alpha", "Charlie", "Echo"]  # no Delta
    # A plain count reads no column of it: every service can answer it.
    _, _, said = service_choice(known, counting("bravo"), "단말 수")
    assert said is not None and said.code == "service.each"
    # A service the question names is a button even without the data.
    _, named, _ = service_choice(
        known, counting("bravo", patched_before=OLD), "Delta와 Alpha 패치 이전"
    )
    assert named is not None and [o.label for o in named.options] == ["Alpha", "Delta"]


def test_one_service_alone_holding_the_data_is_answered_and_says_the_others_lack_it():
    known = _with(_bare("delta"))
    lone = known.model_copy(
        update={
            "tables": [
                _bare(t.name.split("_")[0])
                if t.name.endswith("_devices") and t.name != "bravo_devices"
                else t
                for t in known.tables
            ]
        }
    )
    spec, asked, said = service_choice(
        lone, counting("bravo", patched_before=OLD), "패치 이전 단말"
    )
    assert asked is None and spec == counting("bravo", patched_before=OLD)
    assert said is not None and said.code == "service.only"
    assert said.params["others"] == "Alpha, Charlie, Delta"
    sql = 'SELECT count(*) AS "n" FROM "dw"."bravo_devices" WHERE patch_date < DATE \'2024-01-01\''
    found = _later(sql, "패치 이전 단말", lone)
    assert found.status == "answered" and "service.only" in {n.code for n in found.notes}


def test_more_than_four_services_are_all_offered():
    known = _with(
        *(
            _bare(n, ColumnKnowledge(name="patch_date", type="date", role="attribute"))
            for n in ("delta", "echo", "foxtrot")
        )
    )
    sql = 'SELECT count(*) AS "n" FROM "dw"."bravo_devices" WHERE patch_date < DATE \'2024-01-01\''
    asked = _later(sql, "패치 이전 단말 수", known)
    assert asked.status == "needs_clarification"
    labels = [o.label for o in asked.clarification.options]
    assert labels == ["Bravo", "Alpha", "Charlie", "Delta", "Echo", "Foxtrot"]
    spec_asked = answer(
        "패치 이전 단말 수", known,
        client=FakeModel(counting("bravo", patched_before=OLD).model_dump(mode="json")),
        model_id="m", run_sql=lambda *a: QueryResult(["m0"], [["1"]], 0), today=date(2026, 7, 30),
    )  # fmt: skip
    assert len(spec_asked.clarification.options) == 6


def test_a_field_another_schema_names_another_way_is_the_same_by_its_name_s_stem():
    from core.query.service_choice import _carries

    def holding(name: str, *cols: ColumnKnowledge) -> TableKnowledge:
        return _bare(name, *cols)

    level = ColumnKnowledge(name="deviceinfo_securitypatchlevel", type="date", role="attribute")
    known = _with(
        holding("delta", level),
        holding("echo", level.model_copy(update={"name": "devinfo_securitypatchdate"})),
        holding("foxtrot", level.model_copy(update={"name": "devinfo_secure", "type": "date"})),
        holding("golf", level.model_copy(update={"name": "x_securitypatchdate", "type": "string"})),
    )
    col = "deviceinfo_securitypatchlevel"
    assert _carries(known, "dw.delta_devices", col, "dw.echo_devices")
    assert not _carries(known, "dw.delta_devices", col, "dw.foxtrot_devices")  # too short
    assert not _carries(known, "dw.delta_devices", col, "dw.golf_devices")  # another type


def _registry_and_services() -> KnowledgeSnapshot:
    """A registry of every service's devices (its own group) beside each service's device
    list, whose columns another schema names and labels its own way: the asked service is
    among the options."""

    def table(name: str, label: str, cols: list[tuple[str, str]]) -> TableKnowledge:
        return TableKnowledge(
            id=f"dw.{name}", source_id="s", database="dw", name=name, role="dimension",
            label=label,
            columns=[
                ColumnKnowledge(name="id", type="string", role="identifier"),
                *(ColumnKnowledge(name=n, type="string", role="attribute", label=lab)
                  for n, lab in cols),
            ],
        )  # fmt: skip

    registry = table(
        "hub_devices", "기기 등록 현황", [("customerid", "고객사 ID"), ("modelname", "모델명")]
    )
    echo = table(
        "efm_devices", "EFM 단말",
        [
            ("customerinformation_customerid", "소유 고객사 ID"),
            ("deviceinformation_model", "단말 모델명"),
        ],
    )  # fmt: skip
    kilo = table(
        "kilo_devices", "KILO 단말 현황", [("customerid", "고객사 ID"), ("model", "모델명")]
    )
    tables = [registry, echo, kilo]
    return KnowledgeSnapshot(
        project_id="p", version=1, created_at=datetime.now(UTC), analysis_runs=[],
        tables=tables, joins=[], code_domains=[], metrics=[],
        concepts=[
            Concept(
                name="device", label="단말",
                bindings=[
                    ConceptBinding(table=t.id, columns=["id"], identity=True) for t in tables
                ],
            )
        ],
        terms=[
            service("hub", "dw.hub_devices"),
            service("echo", "dw.efm_devices").model_copy(
                update={"term": "KE", "synonyms": ["E-SYNC"]}
            ),
            service("kilo", "dw.kilo_devices").model_copy(update={"term": "kilo-be"}),
        ],
    )  # fmt: skip


def test_services_named_as_people_say_them_and_every_service_holding_the_data_offered():
    known = _registry_and_services()
    read = {"dw.hub_devices": {"customerid", "modelname"}}
    question = "customerId-0001 고객의 단말이 가장 많은 모델 상위 5개"
    asked, _ = service_gate(known, question, {"dw.hub_devices"}, columns=read)
    # The registry read is an option, and so is every service holding customer and model.
    assert asked is not None and [o.label for o in asked.options] == ["Hub", "KE", "kilo-be"]
    # Named by the service term with a particle, a synonym, or its label's own word.
    for said in ("KE의 단말 모델 상위 5개", "E-SYNC 단말 모델 상위 5개"):
        assert service_gate(known, said, {"dw.efm_devices"}, columns={}) == (None, None), said
    assert service_gate(known, "KILO 단말 모델 상위 5개", {"dw.kilo_devices"}) == (None, None)
    # A word only starting with the name names nothing.
    asked, _ = service_gate(known, "KEY 단말 모델 상위 5개", {"dw.efm_devices"})
    assert asked is not None


def _only_bravo_patched() -> KnowledgeSnapshot:
    known = _with(_bare("delta"))
    return known.model_copy(
        update={
            "tables": [
                _bare(t.name.split("_")[0])
                if t.name.endswith("_devices") and t.name != "bravo_devices"
                else t
                for t in known.tables
            ]
        }
    )


def test_a_spec_answer_one_service_alone_can_give_survives_the_final_gate():
    """The gate after every path reads the spec's own columns (a measure's too)."""
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table="dw.bravo_devices", aggregation="count_distinct", column="patch_date",
                label="패치 일자 수",
            )
        ],
    )  # fmt: skip
    found = answer(
        "패치 일자 종류 수", _only_bravo_patched(), client=FakeModel(spec.model_dump(mode="json")),
        model_id="m", run_sql=lambda *a: QueryResult(["m0"], [["5"]], 0), today=date(2026, 7, 30),
    )  # fmt: skip
    assert found.status == "answered" and "service.only" in {n.code for n in found.notes}
    # A later path's SQL: the columns it names, measured or kept by.
    sql = 'SELECT count(DISTINCT patch_date) AS "n" FROM "dw"."bravo_devices"'
    later = _later(sql, "패치 일자 종류 수", _only_bravo_patched())
    assert later.status == "answered" and "service.only" in {n.code for n in later.notes}


def _renamed(**names: str) -> KnowledgeSnapshot:
    known = knowing()
    return known.model_copy(
        update={
            "terms": [t.model_copy(update={"term": names.get(t.term, t.term)}) for t in known.terms]
        }
    )


def test_the_longest_service_name_said_wins_over_a_prefix_of_it():
    """A service name holding another's as its prefix ("X Manage" beside "X") names that
    service, not also the shorter one."""
    known = _renamed(Alpha="Zeno", Bravo="Zeno Manage")
    patched = counting("bravo", patched_before=OLD)
    assert service_choice(known, patched, "Zeno Manage 패치 이전 단말 수") == (patched, None, None)
    _, asked, _ = service_choice(known, patched, "Zeno 패치 이전 단말 수")
    assert asked is not None and [o.label for o in asked.options] == ["Zeno", "Zeno Manage"]


def _term(word: str, table: str, **extra) -> TermKnowledge:
    return TermKnowledge(
        term=word, meaning=word, refers=[TermRef(table=table, column="patch_date")],
        source="person", added_by="a", added_at=datetime.now(UTC), **extra,
    )  # fmt: skip


def test_terms_of_two_services_ask_whatever_their_order_and_never_one_option():
    """Every term hit counts; a conflict is asked among them, in any order."""
    patched = counting("bravo", patched_before=OLD)
    for terms in (
        (_term("보안패치", "dw.alpha_devices"), _term("패치레벨", "dw.bravo_devices")),
        (_term("보안패치", "dw.bravo_devices"), _term("패치레벨", "dw.alpha_devices")),
    ):
        _, asked, _ = service_choice(knowing(*terms), patched, "보안패치 와 패치레벨 이전 단말")
        assert asked is not None and {o.label for o in asked.options} == {"Alpha", "Bravo"}
    # One other service named, the one read not: both are the choice, never one alone.
    _, asked, _ = service_choice(knowing(), patched, "Alpha 패치 이전 단말")
    assert asked is not None and [o.label for o in asked.options] == ["Alpha", "Bravo"]


def test_a_default_term_confirms_the_service_read_and_moves_no_other():
    """A default on one service's table is no pick for a question reading another."""
    own = TermKnowledge(
        term="테스트 제외", meaning="테스트 단말 제외", default_filter=True,
        refers=[TermRef(table="dw.bravo_devices", column="b00", values=["t1"])],
        source="person", added_by="alice", added_at=datetime.now(UTC),
    )  # fmt: skip
    _, asked, _ = service_choice(knowing(own), counting("alpha", patched_before=OLD), "패치 이전")
    assert asked is not None and len(asked.options) == 3
    assert (
        service_choice(knowing(own), counting("bravo", patched_before=OLD), "패치 이전")[1] is None
    )


def _events(service: str) -> TableKnowledge:
    return TableKnowledge(
        id=f"dw.{service}_events", source_id="s", database="dw", name=f"{service}_events",
        role="event", label=f"{service} 이벤트",
        columns=[
            ColumnKnowledge(name="device_id", type="string", role="identifier"),
            ColumnKnowledge(name="kind", type="string", role="attribute"),
        ],
    )  # fmt: skip


def _with_events() -> KnowledgeSnapshot:
    known = knowing()
    return known.model_copy(
        update={
            "tables": [*known.tables, *(_events(s) for s in SERVICES)],
            "terms": [
                t.model_copy(
                    update={"refers": [*t.refers, TermRef(table=f"dw.{t.term.lower()}_events")]}
                )
                for t in known.terms
            ],
        }
    )


def test_event_tables_alike_in_structure_are_twins_and_decide_no_service():
    """An event log with no identity concept has twins by role and structure; a table
    read beside a twin decides its service only where no other service has its role."""
    asked, _ = service_gate(_with_events(), "wipe 이벤트 수", {"dw.alpha_events"})
    assert asked is not None and len(asked.options) == 3
    beside = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.alpha_devices", aggregation="count", label="단말 수")],
        filters=[Condition(table="dw.alpha_events", column="kind", op="=", value="wipe")],
    )
    _, asked, said = service_choice(_with_events(), beside, "wipe 이벤트가 있는 단말 수")
    assert asked is not None and said is None  # never summed side by side across them


def test_every_service_asked_with_a_condition_is_answered_for_each():
    """The words "서비스별" with a condition on the table: each service's figure, held to it."""
    read = counting("bravo", patched_before=OLD).model_copy(
        update={"scopes": [every_service("서비스별")]}
    )
    spec, asked, said = service_choice(knowing(), read, "서비스별 패치 2024년 이전 단말 수")
    assert asked is None and said is not None and said.code == "service.each"
    assert spec.filters == []
    assert [(m.table, [f.table for f in m.filters]) for m in spec.measures] == [
        (f"dw.{s}_devices", [f"dw.{s}_devices"]) for s in ("bravo", "alpha", "charlie")
    ]


def test_every_table_read_is_decided_before_anything_is_said():
    """A note for the first table read does not let a later unpicked one through."""
    events = _with_events()
    known = events.model_copy(
        update={
            "tables": [
                _bare(t.name.split("_")[0])
                if t.name.endswith("_devices") and t.name != "alpha_devices"
                else t
                for t in events.tables
            ]
        }
    )
    both = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="dw.alpha_devices", aggregation="count", label="단말 수"),
            Measure(table="dw.alpha_events", aggregation="count", label="이벤트 수"),
        ],
        filters=[Condition(table="dw.alpha_devices", column="patch_date", op="<", value=OLD)],
    )
    # alpha_devices alone holds patch_date (service.only), but alpha_events is unpicked.
    _, asked, _ = service_choice(known, both, "패치 이전 단말 수와 이벤트 수")
    assert asked is not None


def test_a_registry_of_every_service_is_the_answer_for_a_question_naming_none():
    """A table every service's twin joins one to one, all its rows found there, holds every
    service's rows: read for a question naming none it is answered, said; beside one
    service's own table it is no option."""
    from core.knowledge.model import JoinKnowledge

    known = _registry_and_services()

    def joined(child: str, coverage: float) -> JoinKnowledge:
        return JoinKnowledge(
            id=f"j-{child}", child_table=child, parent_table="dw.hub_devices",
            pairs=[("id", "id")], cardinality="1:1", inner_safe=True, coverage=coverage,
        )  # fmt: skip

    hub = known.model_copy(
        update={"joins": [joined("dw.efm_devices", 1.0), joined("dw.kilo_devices", 0.99)]}
    )
    read = {"dw.hub_devices": {"customerid", "modelname"}}
    question = "customerId-0001 고객의 단말이 가장 많은 모델 상위 5개"
    asked, said = service_gate(hub, question, {"dw.hub_devices"}, columns=read)
    assert asked is None and said is not None and said.code == "service.registry"
    asked, _ = service_gate(hub, question, {"dw.efm_devices"})
    assert asked is not None and [o.label for o in asked.options] == ["KE", "kilo-be"]
    # Not every service's rows found in it: one service's own table, a choice.
    part = known.model_copy(
        update={"joins": [joined("dw.efm_devices", 1.0), joined("dw.kilo_devices", 0.6)]}
    )
    asked, _ = service_gate(part, question, {"dw.hub_devices"}, columns=read)
    assert asked is not None and [o.label for o in asked.options] == ["Hub", "KE", "kilo-be"]


def test_a_default_filter_term_said_names_no_service():
    """The words "우리 회사", a default filter on every service's table, said in the
    question, is the asker's scope, not a pick of every service: a registry read for it
    is still the every-service answer, not asked back."""
    from core.knowledge.model import JoinKnowledge

    known = _registry_and_services()
    ours = TermKnowledge(
        term="우리 회사", meaning="우리 고객사", default_filter=True,
        refers=[
            TermRef(table=t.id, column=t.columns[1].name, values=["c1"]) for t in known.tables
        ],
        source="person", added_by="alice", added_at=datetime.now(UTC),
    )  # fmt: skip
    joins = [
        JoinKnowledge(
            id=f"j-{child}", child_table=child, parent_table="dw.hub_devices",
            pairs=[("id", "id")], cardinality="1:1", inner_safe=True, coverage=1.0,
        )
        for child in ("dw.efm_devices", "dw.kilo_devices")
    ]  # fmt: skip
    hub = known.model_copy(update={"terms": [*known.terms, ours], "joins": joins})
    asked, said = service_gate(hub, "우리 회사 단말 수", {"dw.hub_devices"})
    assert asked is None and said is not None and said.code == "service.registry"


def test_the_person_s_words_pick_the_service_a_part_of_their_question_dropped():
    """An agent asks a part of the question apart and its words lose the
    service; the person's words name it, and pick it."""
    patched = counting("bravo", patched_before=OLD)
    picked = service_choice(
        knowing(), patched, "패치 이전 단말 수", person="Bravo 등록 성공률과 패치 이전 단말 수"
    )
    assert picked == (patched, None, None)
    # Their words naming another service than the one read: asked between them.
    _, asked, _ = service_choice(
        knowing(), patched, "패치 이전 단말 수", person="Alpha 패치 이전 단말 수"
    )
    assert asked is not None and [o.label for o in asked.options] == ["Alpha", "Bravo"]


def test_a_column_s_synonym_and_an_instant_of_another_type_are_the_same_field():
    """Another service holding the field under a synonym, as a timestamp
    where the read one is a date, can answer too: never "only this service has it"."""
    pinged = ColumnKnowledge(
        name="serverpingtime", type="date", role="attribute", label="서버 접속 시각",
        synonyms=["마지막 접속"],
    )  # fmt: skip
    beat = ColumnKnowledge(
        name="statusinformation_lastheartbeattime", type="timestamp", role="attribute",
        synonyms=["마지막 접속"],
    )  # fmt: skip
    from core.query.service_choice import _carries

    known = _with(_bare("delta", pinged), _bare("echo", beat))
    assert _carries(known, "dw.delta_devices", "serverpingtime", "dw.echo_devices")
    stamp = beat.model_copy(update={"name": "lastseen", "synonyms": [], "label": "서버 접속 시각"})
    known = _with(_bare("delta", pinged), _bare("echo", stamp))
    assert _carries(known, "dw.delta_devices", "serverpingtime", "dw.echo_devices")


def test_an_id_several_services_hold_is_counted_for_each_or_asked_among_them():
    """The spec counts a cross-service table by an upload id the question
    writes; two services' device lists hold it: each service's count side by side, or,
    with a breakdown no count of theirs has, which of them."""
    upload = "up-0001"

    def holding(table: TableKnowledge, values: list[str]) -> TableKnowledge:
        held = ColumnKnowledge(
            name="uploadinformation_uploadid", type="string", role="identifier", values=values
        )
        return table.model_copy(update={"columns": [*table.columns, held], "rows": 50})

    base = knowing()
    tables = {
        "dw.alpha_devices": [upload, "up-0002"], "dw.bravo_devices": [upload],
        "dw.charlie_devices": ["up-0003"],
    }  # fmt: skip
    uploads = TableKnowledge(
        id="dw.hub_uploads", source_id="s", database="dw", name="hub_uploads", role="event",
        label="업로드",
        columns=[
            ColumnKnowledge(name="uploadid", type="string", role="identifier"),
            ColumnKnowledge(name="status", type="string", role="dimension"),
        ],
    )  # fmt: skip
    known = base.model_copy(
        update={
            "tables": [
                *(holding(t, tables[t.id]) if t.id in tables else t for t in base.tables),
                uploads,
            ],
            "terms": [*base.terms, service("hub", "dw.hub_uploads")],
        }
    )
    counted = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.hub_uploads", aggregation="count", label="단말 수")],
        filters=[Condition(table="dw.hub_uploads", column="uploadid", op="=", value=upload)],
    )
    question = f"업로드 {upload}로 등록된 단말 수"
    found = answer(
        question, known, client=FakeModel(counted.model_dump(mode="json")), model_id="m",
        run_sql=lambda *a: QueryResult(["m0", "m1"], [["78", "78"]], 0), today=date(2026, 7, 30),
    )  # fmt: skip
    assert found.status == "answered" and "service.each" in {n.code for n in found.notes}
    assert [m.label for m in found.spec.measures] == ["단말 수 (Alpha)", "단말 수 (Bravo)"]
    assert "charlie" not in found.sql
    by_status = counted.model_copy(
        update={"dimensions": [Dimension(table="dw.hub_uploads", column="status", label="상태")]}
    )
    asked = answer(
        question, known, client=FakeModel(by_status.model_dump(mode="json")), model_id="m",
        run_sql=lambda *a: QueryResult(["d0", "m0"], [["x", "1"]], 0), today=date(2026, 7, 30),
    )  # fmt: skip
    assert asked.status == "needs_clarification"
    assert [o.label for o in asked.clarification.options] == ["Alpha", "Bravo"]


def test_an_id_several_services_hold_is_measured_for_every_service_in_parallel():
    """held_apart on options_holding: each service's device list measured on its own
    column, at once, all of them (each holder is needed), the answers kept for the next
    question on the same knowledge."""
    import threading
    import time

    from core.query.service_choice import held_apart

    upload = "up-0001"

    def holding(table: TableKnowledge) -> TableKnowledge:
        held = ColumnKnowledge(name="uploadinformation_uploadid", type="string", role="identifier")
        return table.model_copy(
            update={"columns": [*table.columns, held], "rows": 10**6, "partition_bytes": 1000}
        )

    base = knowing()
    uploads = TableKnowledge(
        id="dw.hub_uploads", source_id="s", database="dw", name="hub_uploads", role="event",
        label="업로드",
        columns=[ColumnKnowledge(name="uploadid", type="string", role="identifier")],
    )  # fmt: skip
    known = base.model_copy(
        update={
            "tables": [
                *(holding(t) if t.id.endswith("_devices") else t for t in base.tables),
                uploads,
            ],
            "terms": [*base.terms, service("hub", "dw.hub_uploads")],
        }
    )
    counted = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.hub_uploads", aggregation="count", label="단말 수")],
        filters=[Condition(table="dw.hub_uploads", column="uploadid", op="=", value=upload)],
    )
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
        return table != "dw.charlie_devices"

    question = f"업로드 {upload}로 등록된 단말 수"
    _, _, said = held_apart(known, counted, question, probe)
    assert said is not None and said.code == "service.each"
    assert sorted(asked) == ["dw.alpha_devices", "dw.bravo_devices", "dw.charlie_devices"]
    assert at_once[0] > 1


def _uploads_known(upload: str = "up-0001") -> KnowledgeSnapshot:
    def holding(table: TableKnowledge, values: list[str]) -> TableKnowledge:
        held = ColumnKnowledge(
            name="uploadinformation_uploadid", type="string", role="identifier", values=values
        )
        return table.model_copy(update={"columns": [*table.columns, held], "rows": 50})

    base = knowing()
    tables = {
        "dw.alpha_devices": [upload, "up-0002"], "dw.bravo_devices": [upload],
        "dw.charlie_devices": [upload],
    }  # fmt: skip
    uploads = TableKnowledge(
        id="dw.hub_uploads", source_id="s", database="dw", name="hub_uploads", role="event",
        label="업로드",
        columns=[ColumnKnowledge(name="uploadid", type="string", role="identifier")],
    )  # fmt: skip
    return base.model_copy(
        update={
            "tables": [
                *(holding(t, tables[t.id]) if t.id in tables else t for t in base.tables),
                uploads,
            ],
            "terms": [*base.terms, service("hub", "dw.hub_uploads")],
        }
    )


def _counted_by(table: str, column: str, value: str) -> QuerySpec:
    return QuerySpec(
        answerable=True,
        measures=[Measure(table=table, aggregation="count", label="단말 수")],
        filters=[Condition(table=table, column=column, op="=", value=value)],
    )


def test_an_id_held_apart_never_overrides_a_named_service_its_default_or_its_own_table():
    """An id held in several services is looked for only where the
    question leaves it open: a named service, a default filter's value, a service's own
    table read, a service left out, several read on purpose: never asked among all."""
    from core.query.service_choice import held_apart

    known = _uploads_known()
    hub = _counted_by("dw.hub_uploads", "uploadid", "up-0001")
    # Open: every holder apart.
    assert held_apart(known, hub, "업로드 up-0001 단말 수")[2] is not None
    # Named: only that service's tables are looked in, one holder: nothing to do.
    assert held_apart(known, hub, "Alpha 업로드 up-0001 단말 수") == (None, None, None)
    with asked_by_person("Bravo 업로드 up-0001 단말 수"):
        assert held_apart(known, hub, "업로드 up-0001 단말 수") == (None, None, None)
    # Left out: the rest.
    left = hub.model_copy(update={"scopes": [left_out("Charlie", "Charlie 제외")]})
    _, _, said = held_apart(known, left, "Charlie 제외 업로드 up-0001 단말 수")
    assert said is not None and said.params["services"] == "Alpha, Bravo"
    # A default filter's value, written in the question too: no id it asks by.
    ours = TermKnowledge(
        term="우리 업로드", meaning="우리 업로드", default_filter=True,
        refers=[TermRef(table="dw.hub_uploads", column="uploadid", values=["up-0001"])],
        source="person", added_by="alice", added_at=datetime.now(UTC),
    )  # fmt: skip
    with_default = known.model_copy(update={"terms": [*known.terms, ours]})
    assert held_apart(with_default, hub, "업로드 up-0001 단말 수") == (None, None, None)
    # A service's own table, the service named: answered from it, never asked.
    own = _counted_by("dw.alpha_devices", "uploadinformation_uploadid", "up-0001")
    found = answer(
        "Alpha 업로드 up-0001 단말 수", known, client=FakeModel(own.model_dump(mode="json")),
        model_id="m", run_sql=lambda *a: QueryResult(["m0"], [["9"]], 0),
        today=date(2026, 7, 30),
    )  # fmt: skip
    assert found.status == "answered" and "alpha_devices" in found.sql
    # Several services read on purpose, each held to the value ("서비스별 비교").
    each = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table=f"dw.{s}_devices", aggregation="count", label=f"{s} 단말 수",
                filters=[
                    Condition(table=f"dw.{s}_devices", column="uploadinformation_uploadid",
                              op="=", value="up-0001")
                ],
            )
            for s in SERVICES
        ],
    )  # fmt: skip
    assert held_apart(known, each, "up-0001 업로드 단말이 서비스별로 몇 대인지 비교") == (
        None, None, None,
    )  # fmt: skip
    compared = answer(
        "up-0001 업로드 단말이 서비스별로 몇 대인지 비교", known,
        client=FakeModel(each.model_dump(mode="json")), model_id="m",
        run_sql=lambda *a: QueryResult(["m0", "m1", "m2"], [["1", "2", "3"]], 0),
        today=date(2026, 7, 30),
    )  # fmt: skip
    assert compared.status == "answered"


def test_a_term_assumed_of_another_service_is_no_service_read():
    """A term the spec assumed, referring to another service's table, does
    not make one service's read "several on purpose": it is asked as before."""
    from core.query.spec import AssumedTerm

    assumed = AssumedTerm(
        term="단말", meaning="두 서비스의 단말",
        refers=[TermRef(table="dw.alpha_devices"), TermRef(table="dw.bravo_devices")],
    )  # fmt: skip
    spec = counting("bravo", patched_before=OLD).model_copy(update={"assumed_terms": [assumed]})
    _, asked, _ = service_choice(knowing(), spec, "패치 이전 단말 수")
    assert asked is not None and len(asked.options) == 3


def test_ids_held_apart_keep_every_id_in_every_part_and_say_who_held_which():
    """`IN (up-0001, up-0002, up-0009)` split by service keeps the
    whole condition in each part; which ids each service had, and which none had, is said."""
    from core.query.service_choice import held_apart

    known = _uploads_known()
    ids = ["up-0001", "up-0002", "up-0009"]
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table="dw.hub_uploads", aggregation="count", label="단말 수")],
        filters=[Condition(table="dw.hub_uploads", column="uploadid", op="in", value=ids)],
    )
    moved, asked, said = held_apart(
        known, spec, "업로드 up-0001, up-0002, up-0009로 등록된 단말 수"
    )
    assert asked is None and moved is not None and said is not None
    assert all([(f.op, f.value) for f in m.filters] == [("in", ids)] for m in moved.measures)
    assert said.code == "service.each_ids"
    assert said.params["held"] == "Alpha: up-0001, up-0002; Bravo: up-0001; Charlie: up-0001"
    assert said.params["unheld"] == "up-0009"


@pytest.mark.parametrize("sense", ["day_state", "period"])
def test_a_sense_of_time_is_refused_only_after_the_service_question_back(sense):
    """A stated sense no figure has a time for is not refused before the service gate: the
    allowed question back is asked."""
    spec = counting("bravo", patched_before=OLD).model_copy(update={"time_sense": sense})
    back = answer(
        "현재 보안 패치 2024년 이전 단말 수", knowing(),
        client=FakeModel(spec.model_dump(mode="json")), model_id="m",
        run_sql=lambda *a: QueryResult(["m0"], [["1"]], 0), today=date(2026, 7, 30),
    )  # fmt: skip
    assert back.status == "needs_clarification" and len(back.clarification.options) == 3


def test_a_day_s_state_of_a_table_of_no_time_is_its_current_rows():
    spec = counting("bravo").model_copy(update={"time_sense": "day_state"})
    found = answer(
        "Bravo 현재 단말 수", knowing(), client=FakeModel(spec.model_dump(mode="json")),
        model_id="m", run_sql=lambda *a: QueryResult(["m0"], [["4"]], 0),
        today=date(2026, 7, 30),
    )  # fmt: skip
    assert found.status == "answered" and found.rows == [["4"]]
    assert "sense.current_rows" in {n.code for n in found.notes}
    # Over a period it stays refused: all of it would be answered as what happened then.
    over = spec.model_copy(update={"time_sense": "period"})
    refused = answer(
        "Bravo 이번 기간 단말 수", knowing(), client=FakeModel(over.model_dump(mode="json")),
        model_id="m", run_sql=lambda *a: QueryResult(["m0"], [["4"]], 0),
        today=date(2026, 7, 30),
    )  # fmt: skip
    assert refused.status == "not_answerable" and "기간을 읽을 시간이 없습니다" in refused.message


def test_a_day_s_state_of_inner_rows_of_no_time_is_their_current_rows():
    """The sense settled on the inner figures is the question's: left on the outer one, nothing
    of the plan read it and the question ended there (bug.unconsumed time_sense)."""
    counted = counting("bravo")
    spec = QuerySpec(
        answerable=True,
        over=InnerQuery(
            measures=counted.measures,
            dimensions=[Dimension(table="dw.bravo_devices", column="id", label="단말")],
        ),
        measures=[Measure(table="over", column="m0", aggregation="sum", label="단말 수")],
        time_sense="day_state",
    )
    found = answer(
        "Bravo 현재 단말 수", knowing(), client=FakeModel(spec.model_dump(mode="json")),
        model_id="m", run_sql=lambda *a: QueryResult(["m0"], [["4"]], 0),
        today=date(2026, 7, 30),
    )  # fmt: skip
    assert (found.status, found.engine, found.rows) == ("answered", "queryspec", [["4"]])
    assert "sense.current_rows" in {n.code for n in found.notes}


def test_a_service_the_id_could_not_be_checked_in_is_said_or_asked():
    """A service not checked is never dropped from the answer unsaid. One with no column for
    the id: the others answered, it named (service.each_unchecked); one that has the column
    but could not be measured may hold it: asked among them."""
    from core.query.service_choice import held_apart

    known = _uploads_known()
    for table in known.tables:
        if table.id.endswith("_devices"):
            table.rows = 1_000_000
            next(c for c in table.columns if c.name == "uploadinformation_uploadid").values = []
    hub = _counted_by("dw.hub_uploads", "uploadid", "up-0001")
    question = "업로드 up-0001 단말이 각 서비스에 몇 대인지 비교해줘"

    def unmeasured(table, column, value):
        return None if table == "dw.charlie_devices" else True

    moved, asked, said = held_apart(known, hub, question, unmeasured)
    assert moved is None and said is None and asked is not None
    assert sorted(o.label for o in asked.options) == ["Alpha", "Bravo", "Charlie"]

    # Charlie's device list has no column for the upload id: answered without it, said.
    columnless = known.model_copy(
        update={
            "tables": [
                t.model_copy(
                    update={
                        "columns": [c for c in t.columns if c.name != "uploadinformation_uploadid"]
                    }
                )
                if t.id == "dw.charlie_devices"
                else t
                for t in known.tables
            ]
        }
    )
    moved, asked, said = held_apart(columnless, hub, question, lambda *a: True)
    assert asked is None and said is not None and said.code == "service.each_unchecked"
    assert said.params["services"] == "Alpha, Bravo" and said.params["unchecked"] == "Charlie"
    assert [m.table for m in moved.measures] == ["dw.alpha_devices", "dw.bravo_devices"]


def _regional(name: str, region: str) -> TableKnowledge:
    """One service's device list kept in one region (an EU and a US copy of one schema)."""
    return TableKnowledge(
        id=f"dw.{name}_devices_{region.lower()}", source_id="s", database="dw",
        name=f"{name}_devices_{region.lower()}", role="dimension",
        label=f"{name.title()} 단말({region})",
        columns=[
            ColumnKnowledge(name="id", type="string", role="identifier"),
            ColumnKnowledge(name="patch_date", type="date", role="attribute"),
            ColumnKnowledge(name="os_version", type="string", role="attribute"),
            ColumnKnowledge(name=f"{name}_x", type="string", role="other"),
        ],
    )  # fmt: skip


def _with_regions() -> KnowledgeSnapshot:
    """The three services, and two more whose device lists are each an EU and a US copy:
    twin services both of whose labels say the regions."""
    known = knowing()
    [device] = known.concepts
    more = [_regional(s, r) for s in ("delta", "echo") for r in ("EU", "US")]
    bound = [ConceptBinding(table=t.id, columns=["id"], identity=True) for t in more]
    return known.model_copy(
        update={
            "tables": [*known.tables, *more],
            "concepts": [device.model_copy(update={"bindings": [*device.bindings, *bound]})],
            "terms": [
                *known.terms,
                service("delta", "dw.delta_devices_eu", "dw.delta_devices_us"),
                service("echo", "dw.echo_devices_eu", "dw.echo_devices_us"),
            ],
        }
    )


REGIONAL_PARTS = [
    "Alpha 단말 중 OS 버전별 단말 수를 알려주세요.",
    "Delta 단말(EU와 US 모두) 중 OS 버전별 단말 수를 알려주세요.",
    "Echo 단말(EU와 US 모두) 중 OS 버전별 단말 수를 알려주세요.",
]


def test_a_part_scoped_to_one_service_is_never_asked_between_it_and_its_twin():
    """A split's part over one service's EU and US copies asked between it and
    the twin service whose labels say "EU" too: a region word names no service."""
    known = _with_regions()
    delta = {"dw.delta_devices_eu", "dw.delta_devices_us"}
    echo = {"dw.echo_devices_eu", "dw.echo_devices_us"}
    for part, tables in ((REGIONAL_PARTS[1], delta), (REGIONAL_PARTS[2], echo)):
        assert service_gate(known, part, tables) == (None, None)
        assert service_gate(known, part, {sorted(tables)[1]}) == (None, None)
        # The person's own words named none: said for the turn, never asked.
        person = "OS 버전별 단말 수를 알려주세요."
        with asked_by_person(person):
            asked, said = service_gate(known, part, tables, person=person)
        assert asked is None and said is not None and said.code == "service.assumed"
    # A question naming no service, reading one copy, is still asked: every service.
    asked, _ = service_gate(known, "EU와 US 단말 수", {"dw.delta_devices_us"})
    assert asked is not None
    assert {o.label for o in asked.options} >= {"Delta", "Echo", "Alpha"}


def test_a_question_naming_no_service_split_by_service_asks_once_with_every_service():
    """Split a part per service where the model's split would leave one service holding the
    breakdown out: asked which service instead, each holding the devices an option."""
    from core.query.service_choice import service_split

    known = _with_regions()
    question = "OS 버전별 단말 수를 알려주세요."
    asked = service_split(known, question, REGIONAL_PARTS)
    assert asked is not None and asked.kind == "choice"
    labels = [o.label for o in asked.options]
    assert sorted(labels) == ["Alpha", "Bravo", "Charlie", "Delta", "Echo"]
    refers = {o.label: {r.table for r in o.refers} for o in asked.options}
    assert refers["Delta"] == {"dw.delta_devices_eu", "dw.delta_devices_us"}
    assert refers["Echo"] == {"dw.echo_devices_eu", "dw.echo_devices_us"}
    # The person's words are the question's when an agent wrote it.
    with asked_by_person(question):
        assert service_split(known, "단말 OS 분포", REGIONAL_PARTS) is not None
    # A question naming services, asking for each, an earlier pick, or parts that are no
    # split by service: split as the spec splits it.
    assert service_split(known, "Alpha, Delta, Echo 단말 OS 버전별 수", REGIONAL_PARTS) is None
    with reading([every_service("서비스별")]):  # the intent's reading of the question
        assert service_split(known, "서비스별 OS 버전별 단말 수", REGIONAL_PARTS) is None
    assert service_split(known, question, REGIONAL_PARTS, ["dw.bravo_devices"]) is None
    assert service_split(known, question, ["단말 수", "OS 버전별 단말 수"]) is None
    assert service_split(known, question, [REGIONAL_PARTS[1], REGIONAL_PARTS[1]]) is None

    split = {"answerable": False, "reason": "서비스마다 따로 셉니다", "parts": REGIONAL_PARTS}
    result = answer(
        question, known, client=FakeModel(split), model_id="m",
        run_sql=lambda *a: QueryResult(["n"], [["1"]], 0), today=date(2026, 7, 30),
    )  # fmt: skip
    assert result.status == "needs_clarification" and result.parts == []
    assert sorted(o.label for o in result.clarification.options) == sorted(labels)
    named = answer(
        "Alpha, Delta, Echo 각각 OS 버전별 단말 수", known, client=FakeModel(split),
        model_id="m", run_sql=lambda *a: QueryResult(["n"], [["1"]], 0),
        today=date(2026, 7, 30), split=True,
    )  # fmt: skip
    # The services named: run as each of them, nothing asked (answer._split).
    assert named.status == "split" and named.parts == REGIONAL_PARTS


def test_a_table_s_twins_are_the_other_services_tables_of_its_concept():
    from core.query.service_choice import service_twins

    known = knowing()
    assert service_twins(known, {"dw.bravo_devices"}) == {"dw.alpha_devices", "dw.charlie_devices"}
    # A table of no concept another service holds has none, and the ones asked are not theirs.
    assert service_twins(known, {"dw.alpha_campaigns"}) == set()
    assert service_twins(known, {"dw.alpha_devices", "dw.bravo_devices"}) == {"dw.charlie_devices"}


def test_lean_linking_sends_the_picked_table_s_twins_by_their_keys(monkeypatch):
    from core.query import linking

    known = knowing()
    monkeypatch.setattr(linking, "pick_tables", lambda *a, **k: (["dw.bravo_devices"], {}))
    lean = linking.link("단말 수", known, client=None, model_id="m", lean=True)
    assert {"dw.alpha_devices", "dw.charlie_devices"} <= lean.tables
    assert lean.whole == {"dw.bravo_devices"}


def test_a_service_is_named_by_the_broadest_term_telling_it_apart_a_person_s_first():
    """A metric's service is called by the broadest term holding its table and none of the
    others' (a grouping holding both tells nothing apart), a person's or a document's name
    before one the source's grouping made."""
    from core.query.service_choice import service_names

    both = service("retail", "dw.alpha_devices", "dw.bravo_devices", "dw.charlie_devices")
    known = knowing(both)
    assert service_names(known, ["dw.alpha_devices", "dw.bravo_devices"]) == ["Alpha", "Bravo"]
    person = TermKnowledge(
        term="Main", meaning="알파 서비스의 다른 이름",
        refers=[TermRef(table="dw.alpha_devices"), TermRef(table="dw.alpha_campaigns")],
        source="person", added_by="u", added_at=datetime.now(UTC),
    )  # fmt: skip
    named = service_names(knowing(person), ["dw.alpha_devices", "dw.bravo_devices"])
    assert named == ["Main", "Bravo"]
    # A person's name holding both says what each is of.
    family = person.model_copy(
        update={"term": "Suite", "refers": [TermRef(table=f"dw.{s}_devices") for s in SERVICES]}
    )
    named = service_names(knowing(family), ["dw.alpha_devices", "dw.bravo_devices"])
    assert named == ["Suite · Alpha", "Suite · Bravo"]
    assert service_names(knowing(), ["dw.alpha_devices", "dw.nowhere"]) is None


def test_a_question_back_calls_its_services_as_people_do_and_still_matches_their_own_words():
    from core.query.service_choice import Service, _called

    person = TermKnowledge(
        term="Main", meaning="알파 서비스의 다른 이름",
        refers=[TermRef(table="dw.alpha_devices"), TermRef(table="dw.alpha_campaigns")],
        source="person", added_by="u", added_at=datetime.now(UTC),
    )  # fmt: skip
    services = [
        Service("Alpha", ("Alpha",), frozenset({"dw.alpha_devices"})),
        Service("Bravo", ("Bravo",), frozenset({"dw.bravo_devices"})),
    ]
    found = _called(knowing(person), services)
    assert [(s.name, s.words) for s in found] == [
        ("Main", ("Main", "Alpha")),
        ("Bravo", ("Bravo",)),
    ]


def test_an_option_names_its_first_tables_and_counts_the_rest():
    from core.query.asked_words import listed

    names = [f"JC 표 {i}" for i in range(46)]
    assert listed(names) == "JC 표 0, JC 표 1, JC 표 2 외 43개"
    assert listed(names, language="en") == "JC 표 0, JC 표 1, JC 표 2 and 43 more"
    assert listed(["a", "b", "a"]) == "a, b"
