"""A linked catalog retry cannot discard a relationship already chosen in the spec. A
relationship still unwritten, with no route to ask, goes on to the later paths once
(2026-12-05 ruling); none answering, the QuerySpec's refusal is the answer. The one way
there is between two tables is no choice (2026-12-26): a query over it that fails to run
goes on as any does."""

from datetime import UTC, date, datetime

import pytest

import application.questions.question_runner as runner_module
from application.questions.question_runner import QuestionRunner
from core.analysis.athena import QueryFailed
from core.knowledge.model import (
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    TableKnowledge,
)
from core.query.answer import Answer, Refusal
from core.query.linking import Linked
from core.query.path import Path as AnswerPath
from core.query.path import PathAnswer
from core.query.spec import Dimension, Measure, QuerySpec

TODAY = date(2026, 11, 5)


class Model:
    def __init__(self, *responses: QuerySpec):
        self.responses = iter(responses)
        self.calls = []

    def converse(self, **request):
        self.calls.append(request)
        return {
            "output": {
                "message": {
                    "content": [
                        {"toolUse": {"input": next(self.responses).model_dump(mode="json")}}
                    ]
                }
            },
            "usage": {"inputTokens": 10, "outputTokens": 5},
        }


def column(name, type_, role, **extra):
    return ColumnKnowledge(name=name, type=type_, role=role, **extra)


def table(identifier, columns, role="event", **extra):
    database, name = identifier.split(".")
    return TableKnowledge(
        id=identifier,
        source_id="s",
        database=database,
        name=name,
        columns=columns,
        role=role,
        **extra,
    )


def unique():
    flights = table(
        "d.flights",
        [
            column("id", "string", "identifier"),
            column("origin", "string", "identifier", label="출발 공항"),
            column("destination", "string", "identifier", label="도착 공항"),
        ],
        role="event",
        key_columns=["id"],
        key_verified=True,
    )
    airports = table(
        "d.airports",
        [column("id", "string", "identifier"), column("state", "string", "attribute")],
        role="dimension",
        key_columns=["id"],
        key_verified=True,
    )
    known = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime(2026, 11, 5, tzinfo=UTC),
        analysis_runs=[],
        tables=[flights, airports],
        joins=[
            JoinKnowledge(
                id="origin",
                child_table=flights.id,
                parent_table=airports.id,
                pairs=[("origin", "id")],
                cardinality="N:1",
                inner_safe=True,
                coverage=0.9991,
            )
        ],
        code_domains=[],
        concepts=[],
        metrics=[],
    )
    invalid = QuerySpec(
        answerable=True,
        measures=[Measure(table=flights.id, aggregation="count", label="항공편")],
        dimensions=[
            Dimension(table=airports.id, column="state", label="주", via=["invalid-origin"])
        ],
    )
    fixed = invalid.model_copy(
        update={"dimensions": [invalid.dimensions[0].model_copy(update={"via": ["origin"]})]}
    )
    return known, invalid, fixed


def two_ways(known):
    """The same knowledge with the flight's destination an airport too: a relationship chosen."""
    [origin] = known.joins
    other = origin.model_copy(update={"id": "destination", "pairs": [("destination", "id")]})
    return known.model_copy(update={"joins": [origin, other]})


@pytest.fixture
def large_world():
    known, invalid, fixed = unique()
    fillers = [
        table(
            f"unrelated.table_{i}",
            [
                column(
                    f"field_{j}",
                    "string",
                    "attribute",
                    label=f"관계 없는 합성 필드 {i} {j} " + "카탈로그 확장용 설명 " * 12,
                )
                for j in range(40)
            ],
        )
        for i in range(32)
    ]
    known = known.model_copy(update={"tables": [*known.tables, *fillers]})
    # Exercise the real size decision, not an injected linking.needed=True.
    assert runner_module.linking.needed(known)
    return known, invalid, fixed


def prepared(monkeypatch, model, execute):
    runner = QuestionRunner(
        questions=None,
        knowledge=None,
        artifacts=None,
        sources=None,
        model_id="scripted",
        model_client=lambda: model,
        query_factory=lambda *_args, **_kwargs: None,
        review=False,
    )
    monkeypatch.setattr(runner, "_kept_newest", lambda *_: {})
    monkeypatch.setattr(runner, "_measure_on_demand", lambda *_: None)
    monkeypatch.setattr(runner, "sql_runner", lambda *_: execute)
    searches = []

    def link(question, _known, *_args, **_kwargs):
        searches.append(question)
        return Linked(
            frozenset({"d.flights", "d.airports"}),
            [],
            8,
            tokens={"input": 7},
            question=question,
        )

    monkeypatch.setattr(runner_module.linking, "link", link)
    return runner, searches


@pytest.mark.parametrize("failure", ["empty_via", "changed_measure"])
def test_failed_selected_via_cannot_start_another_linked_authoring_episode(
    monkeypatch, large_world, failure
):
    known, invalid, fixed = large_world
    if failure == "empty_via":
        candidate = fixed.model_copy(
            update={"dimensions": [fixed.dimensions[0].model_copy(update={"via": []})]}
        )
    else:
        candidate = fixed.model_copy(
            update={"measures": [fixed.measures[0].model_copy(update={"table": "d.airports"})]}
        )
    model = Model(invalid, candidate)
    later = []

    def execute(*_args):
        pytest.fail("a rejected repair must execute no SQL")

    def alternate(*_args, **_kwargs):
        later.append(True)
        return PathAnswer(status="not_answerable", notes=["no answer"])

    runner, searches = prepared(monkeypatch, model, execute)
    found = runner.ask(
        "p",
        "출발 주별 항공편 수",
        known,
        today=TODAY,
        later=[AnswerPath("ontop", alternate), AnswerPath("direct", alternate)],
    )
    assert len(searches) == 1
    assert len(model.calls) == 2
    assert later == [True, True]  # a route it could not write goes on
    assert found.status == "not_answerable"
    assert not found.rows and not found.sql
    assert found.spec == invalid
    assert found.refusal.code == "path.invalid"
    assert found.refusal.params["field"] == "dimensions.0"
    assert found.tokens["input"] == 27  # one linker call and two authoring calls


def test_a_query_over_a_chosen_relationship_that_fails_to_run_is_the_plans(
    monkeypatch, large_world
):
    """One of two ways written: neither a later path nor a wider catalog is asked, as neither
    would know which was chosen."""
    known, _invalid, fixed = large_world
    model, executed, later = Model(fixed), [], []

    def execute(*_args):
        executed.append(True)
        raise QueryFailed("synthetic execution failure")

    def alternate(*_args, **_kwargs):
        later.append(True)
        return PathAnswer(status="not_answerable", notes=["no answer"])

    runner, searches = prepared(monkeypatch, model, execute)
    found = runner.ask(
        "p",
        "출발 주별 항공편 수",
        two_ways(known),
        today=TODAY,
        later=[AnswerPath("ontop", alternate), AnswerPath("direct", alternate)],
    )
    assert executed == [True] and later == []
    assert len(searches) == len(model.calls) == 1
    assert found.status == "not_answerable" and not found.rows
    assert found.spec == fixed
    assert [f.held_by for f in found.fallthrough] == ["join.via"]


def test_a_query_over_the_only_relationship_that_fails_to_run_goes_on_as_any_does(
    monkeypatch, large_world
):
    """The way written is the one there is: nothing was chosen for a later path to lose."""
    known, _invalid, fixed = large_world
    model, executed, later = Model(fixed, fixed), [], []

    def execute(*_args):
        executed.append(True)
        raise QueryFailed("synthetic execution failure")

    def direct(*_args, **_kwargs):
        later.append(True)
        return PathAnswer(
            status="answered", sql="SELECT 1", columns=["주", "수"], rows=[["CA", "3"]]
        )

    runner, searches = prepared(monkeypatch, model, execute)
    found = runner.ask(
        "p", "출발 주별 항공편 수", known, today=TODAY, later=[AnswerPath("direct", direct)]
    )
    assert later == [True]
    assert found.status == "answered" and found.engine == "direct"
    assert found.rows == [["CA", "3"]]
    assert [f.kind for f in found.fallthrough] == ["run"]
    assert executed and len(searches) == 1


def test_role_free_scope_failure_keeps_its_existing_linked_retry(monkeypatch, large_world):
    known, invalid, _fixed = large_world
    plain = invalid.model_copy(
        update={"dimensions": [invalid.dimensions[0].model_copy(update={"via": []})]}
    )
    attempts = []

    def answered(question, snapshot, **_options):
        attempts.append(snapshot)
        if len(attempts) == 1:
            return Answer(
                question=question,
                knowledge_version=snapshot.version,
                status="not_answerable",
                spec=plain,
                refusal=Refusal(code="scope.already"),
            )
        return Answer(
            question=question,
            knowledge_version=snapshot.version,
            status="answered",
            spec=plain,
        )

    monkeypatch.setattr(runner_module, "answer", answered)
    runner, searches = prepared(monkeypatch, None, None)
    found = runner.ask("p", "출발 주별 항공편 수", known, today=TODAY)
    assert found.status == "answered"
    assert len(attempts) == 2
    assert len(searches) == 1  # structural widening reuses the original table ranking
