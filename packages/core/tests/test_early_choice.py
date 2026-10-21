"""A question back the knowledge alone decides is asked before any model call
(answer.early_choice): a family named by its own name with none of its members
(alike_tables.family_asked), a word naming metrics apart with nothing telling them apart
(metric_choice.metric_asked). Anything a spec decides is left to the checks after it.
Synthetic tables only; the model is a fake that counts its calls."""

from datetime import UTC, date, datetime

from test_name_collisions import ALL, ON, SIGNED
from test_name_collisions import known as collided
from test_query import FakeModel
from test_table_families import columns

from core.analysis.athena import QueryResult
from core.knowledge.model import (
    FamilyPartition,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    TermKnowledge,
    TermRef,
)
from core.query.alike_tables import EACH, family_asked
from core.query.answer import answer, early_choice
from core.query.execution_policy import ExecutionPolicy, using_policy
from core.query.metric_choice import metric_asked
from core.query.spec import Measure, QuerySpec

EU, US = "dw.lic_eu", "dw.lic_us"


def licence(region: str) -> TableKnowledge:
    return TableKnowledge(
        id=f"dw.lic_{region}", source_id="s", database="dw", name=f"lic_{region}",
        role="snapshot", label=f"JC 라이선스({region.upper()})", columns=columns(20),
    )  # fmt: skip


HISTORY = TableKnowledge(
    id="dw.lic_history", source_id="s", database="dw", name="lic_history", role="event",
    label="JC 라이선스 이력", columns=columns(4),
)  # fmt: skip


def seats(region: str) -> MetricKnowledge:
    return MetricKnowledge(
        id=f"dw.lic_{region}.seats", name="seats", label="잔여 좌석 수", table=f"dw.lic_{region}",
        aggregation="count", target_column=None, filters=[], time_column=None,
    )  # fmt: skip


def knowing(*terms: TermKnowledge, **extra) -> KnowledgeSnapshot:
    return KnowledgeSnapshot(
        project_id="p", version=1, created_at=datetime.now(UTC), analysis_runs=[],
        tables=[licence("eu"), licence("us"), HISTORY], joins=[], code_domains=[],
        concepts=[], metrics=[seats("eu"), seats("us")], terms=list(terms), **extra,
    )  # fmt: skip


def test_a_family_named_with_none_of_its_members_is_asked_before_any_spec():
    asked = family_asked(knowing(), "JC 라이선스 잔여 수량 알려줘")
    assert asked is not None and asked.kind == "choice"
    assert [o.refers[0].table for o in asked.options] == [EU, US]
    # Its name said apart in the sentence still names it.
    assert family_asked(knowing(), "JC에서 우리가 가진 라이선스는 몇 개야") is not None


def test_a_member_named_all_of_them_or_another_table_named_is_left_to_the_spec():
    for question in (
        "JC 라이선스(EU) 잔여 수량",  # a member's mark
        "EU JC 라이선스 잔여 수량",
        "전체 지역 JC 라이선스 잔여 수량",  # all of them (all_scopes)
        "JC 라이선스 이력 보여줘",  # a table whose label holds the family's name and more
        "라이선스 잔여 수량",  # not the family's whole name
        "",
    ):
        assert family_asked(knowing(), question) is None, question


def test_a_default_a_population_in_parts_or_an_earlier_pick_decides_without_asking():
    default = TermKnowledge(
        term="기본 지역", meaning="지역을 말하지 않으면 EU", refers=[TermRef(table=EU)],
        source="test", added_by="u", added_at=datetime.now(UTC), default_scope=True,
    )  # fmt: skip
    assert family_asked(knowing(default), "JC 라이선스 잔여 수량") is None
    parts = FamilyPartition(members=[EU, US], key="c00", shared=0)
    assert family_asked(knowing(partitioned_families=[parts]), "JC 라이선스 잔여 수량") is None
    assert family_asked(knowing(), "JC 라이선스 잔여 수량", chosen=[US]) is None
    assert family_asked(knowing(), "JC 라이선스 잔여 수량", chosen=[EACH + f"{EU},{US}"]) is None


def test_a_word_naming_metrics_apart_is_asked_before_any_spec():
    asked = metric_asked(collided(ON, ALL), "지난주 등록 기기 몇 대야?")
    assert asked is not None and asked.term == "등록 기기"
    assert {o.refers[0].table for o in asked.options} == {"d.gadget"}
    # A name only one of them has, a term defining the word: decided, not asked.
    assert metric_asked(collided(ON, ALL), "지난주 켜진 기기 수 몇 대야?") is None
    term = TermKnowledge(
        term="등록 기기", meaning="켜진 기기", refers=[TermRef(table="d.gadget")],
        source="test", added_by="u", added_at=datetime.now(UTC),
    )  # fmt: skip
    assert metric_asked(collided(ON, ALL, terms=[term]), "지난주 등록 기기 몇 대야?") is None


def test_a_word_naming_a_metric_outside_the_collision_too_is_left_to_the_spec():
    # The word names ON and ALL apart, and a figure of another subject too: which one
    # the question means is the spec's to say, metric_choice after it.
    other = SIGNED.model_copy(update={"id": "d.other.signed", "table": "d.other"})
    knowledge = collided(ON, ALL)
    knowledge = knowledge.model_copy(update={"metrics": [*knowledge.metrics, other]})
    assert metric_asked(knowledge, "지난주 등록 기기 몇 대야?") is None


def _asked(known: KnowledgeSnapshot, question: str):
    spec = QuerySpec(answerable=True, measures=[Measure(metric=seats("eu").id, label="잔여")])
    model = FakeModel(spec.model_dump(mode="json"))
    given = answer(
        question, known, client=model, model_id="m",
        run_sql=lambda *a: QueryResult(["m0"], [["7"]], 0), today=date(2026, 10, 1),
    )  # fmt: skip
    return given, model


def test_through_the_answer_the_question_back_costs_no_model_call():
    given, model = _asked(knowing(), "JC 라이선스 잔여 수량 알려줘")
    assert given.status == "needs_clarification" and given.sql == ""
    assert [o.refers[0].table for o in given.clarification.options] == [EU, US]
    assert model.calls == []
    # The late check asks the same of a question naming the family otherwise: one call.
    given, model = _asked(knowing(), "잔여 좌석 수 알려줘")
    assert given.status == "needs_clarification" and len(model.calls) == 1
    assert {o.refers[0].table for o in given.clarification.options} >= {EU, US}
    # A member named: answered, as before.
    given, model = _asked(knowing(), "JC 라이선스(EU) 잔여 수량 알려줘")
    assert given.status == "answered" and len(model.calls) == 1


def test_the_flow_switch_off_keeps_every_check_after_the_spec():
    with using_policy(ExecutionPolicy(flow=False)):
        assert early_choice(knowing(), "JC 라이선스 잔여 수량 알려줘") is None
