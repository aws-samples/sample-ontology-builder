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
from core.query.spec import Condition, Measure, QuerySpec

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
    assert (
        service_choice(knowing(), patched, "Bravo 패치", person="서비스별 패치 이전 단말")[2]
        is None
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
