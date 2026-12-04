"""A question back the knowledge alone decides is asked before any model call
(answer.early_choice): a family named by its own name with none of its members
(alike_tables.family_asked), a word naming metrics apart with nothing telling them apart
(metric_choice.metric_asked). Anything a spec decides is left to the checks after it.
Synthetic tables only; the model is a fake that counts its calls."""

from datetime import UTC, date, datetime

import pytest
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
from core.query.answer import answer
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
    assert [o.refers[0].table for o in asked.options] == [EU, US, EU]
    # Every member apart is an option: whether it asks all of them ("전체 지역") is the
    # spec's reading (stated_scopes), not known before one is written.
    assert [r.table for r in asked.options[-1].refers] == [EU, US]
    every = family_asked(knowing(), "전체 지역 JC 라이선스 잔여 수량")
    assert every is not None and [r.table for r in every.options[-1].refers] == [EU, US]
    # Its name said apart in the sentence still names it.
    assert family_asked(knowing(), "JC에서 우리가 가진 라이선스는 몇 개야") is not None


def test_a_member_named_all_of_them_or_another_table_named_is_left_to_the_spec():
    for question in (
        "JC 라이선스(EU) 잔여 수량",  # a member's mark
        "EU JC 라이선스 잔여 수량",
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
    assert [o.refers[0].table for o in given.clarification.options] == [EU, US, EU]  # and each
    assert model.calls == []
    # The late check asks the same of a question naming the family otherwise: one call.
    given, model = _asked(knowing(), "잔여 좌석 수 알려줘")
    assert given.status == "needs_clarification" and len(model.calls) == 1
    assert {o.refers[0].table for o in given.clarification.options} >= {EU, US}
    # A member named: answered, as before.
    given, model = _asked(knowing(), "JC 라이선스(EU) 잔여 수량 알려줘")
    assert given.status == "answered" and len(model.calls) == 1


@pytest.mark.parametrize("cache", ["baseline", "detail", "stable"])
@pytest.mark.parametrize("ttl", ["5m", "1h"])
def test_cache_experiments_keep_an_early_choice_without_a_model_call(cache, ttl):
    with using_policy(ExecutionPolicy(cache=cache, ttl=ttl)):
        given, model = _asked(knowing(), "JC 라이선스 잔여 수량 알려줘")
    assert given.status == "needs_clarification" and given.sql == ""
    assert [o.refers[0].table for o in given.clarification.options] == [EU, US, EU]  # and each
    assert model.calls == []


def test_metrics_apart_by_their_service_alone_are_asked_as_a_service_without_the_unable():
    """One word names a metric in each service's table: which service is asked, after
    the spec, among those whose table holds the spec's breakdown; one left is
    answered."""
    from core.knowledge.model import ColumnKnowledge, NameCollision
    from core.query.metric_choice import metric_choice
    from core.query.spec import Dimension

    def table(name: str, *cols: str) -> TableKnowledge:
        return TableKnowledge(
            id=f"dw.{name}", source_id="s", database="dw", name=name, role="dimension",
            label=name,
            columns=[ColumnKnowledge(name=c, type="string", role="attribute") for c in cols],
        )  # fmt: skip

    def metric(name: str) -> MetricKnowledge:
        return MetricKnowledge(
            id=f"dw.{name}.registered", name="registered", label="등록 단말 수",
            table=f"dw.{name}", aggregation="count", target_column=None, filters=[],
            time_column=None,
        )  # fmt: skip

    def service(word: str, name: str) -> TermKnowledge:
        return TermKnowledge(
            term=word, meaning=f"자료가 컬렉션을 묶은 서비스 이름: {word}",
            refers=[TermRef(table=f"dw.{name}")], source="source-context:s:1", added_by="c",
            added_at=datetime.now(UTC),
        )  # fmt: skip

    names = ("a_devices", "b_devices", "c_logs")
    known = KnowledgeSnapshot(
        project_id="p", version=1, created_at=datetime.now(UTC), analysis_runs=[],
        tables=[table("a_devices", "country"), table("b_devices", "country"), table("c_logs", "x")],
        joins=[], code_domains=[], concepts=[], metrics=[metric(n) for n in names],
        terms=[
            service("Alpha", "a_devices"), service("Bravo", "b_devices"),
            service("Charlie", "c_logs"),
        ],
        name_collisions=[NameCollision(word="등록 단말 수", metrics=[metric(n).id for n in names])],
    )  # fmt: skip
    by_country = QuerySpec(
        answerable=True,
        measures=[Measure(metric=metric("a_devices").id, label="등록 단말 수")],
        dimensions=[Dimension(table="dw.a_devices", column="country", label="국가")],
    )
    _, asked = metric_choice(known, by_country, "국가별 등록 단말 수")
    assert asked is not None and asked.question.startswith("어느 서비스")
    assert [o.label for o in asked.options] == ["Alpha", "Bravo"]  # no country in c_logs
    # Before any spec: not asked as metrics, the spec decides.
    assert metric_asked(known, "국가별 등록 단말 수") is None
    # Only the one read can give it: answered.
    lone = known.model_copy(
        update={
            "tables": [table("a_devices", "country"), table("b_devices", "y"), table("c_logs", "x")]
        }
    )
    assert metric_choice(lone, by_country, "국가별 등록 단말 수") == (by_country, None)


def test_a_question_naming_a_member_s_condition_tells_it_apart():
    """A part saying the column and value of one member's condition ("단말 상태(state)"
    and its value) is not asked which "등록 단말 수" it means."""
    from core.query.metric_choice import metric_choice

    known = collided(ON, ALL)
    for question in ("state가 on인 등록 기기 몇 대야?", "등록 기기 중 state on 몇 대야?"):
        assert metric_asked(known, question) is None, question
        spec = QuerySpec(answerable=True, measures=[Measure(metric=ON.id, label="등록 기기")])
        assert metric_choice(known, spec, question)[1] is None, question
    # The column alone, or the value alone, tells nothing apart.
    assert metric_asked(known, "state별 등록 기기 몇 대야?") is not None
    assert metric_asked(known, "on 등록 기기 몇 대야?") is not None
