"""A named service constrains both the model's catalog and returned candidates."""

import json
from datetime import UTC, date, datetime

import duckdb
import pytest
from trino_duckdb import to_duckdb

from core.analysis.athena import QueryResult
from core.analysis.interpret import Filter
from core.knowledge.model import (
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    NameCollision,
    TableKnowledge,
    TermKnowledge,
    TermRef,
)
from core.query.answer import answer
from core.query.metric_choice import _within_picked
from core.query.requested_service import candidate_catalog, requested_service
from core.query.service_choice import asked_by_person
from core.query.spec import Clarification, Measure, Option, QuerySpec


def table(name):
    return TableKnowledge(
        id=f"d.{name}",
        database="d",
        name=name,
        source_id="s",
        role="event",
        key_columns=["id"],
        key_verified=True,
        columns=[
            ColumnKnowledge(name="id", type="string", role="identifier"),
            ColumnKnowledge(name="state", type="string", role="code"),
        ],
    )


def metrics(name):
    total = MetricKnowledge(
        id=f"d.{name}.total",
        table=f"d.{name}",
        name="total",
        label="완료 건수",
        aggregation="count",
        target_column=None,
        time_column=None,
        filters=[Filter(column="state", op="in", value=["Success", "Fail"])],
    )
    rate = MetricKnowledge(
        id=f"d.{name}.rate",
        table=f"d.{name}",
        name="rate",
        label="정책 성공률",
        aggregation="count",
        target_column=None,
        time_column=None,
        filters=[Filter(column="state", op="=", value="Success")],
        divide_by=total.id,
    )
    return total, rate


def known():
    terms = [
        TermKnowledge(
            term=name,
            meaning=f"{name} service",
            synonyms=[f"{name} service"],
            refers=[TermRef(table=f"d.{name.lower()}")],
            source="source-context:s:1",
            added_by="source",
            added_at=datetime(2026, 1, 1, tzinfo=UTC),
        )
        for name in ("Alpha", "Bravo")
    ]
    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        analysis_runs=[],
        joins=[],
        code_domains=[],
        concepts=[],
        tables=[table("alpha"), table("bravo"), table("shared")],
        metrics=[*metrics("alpha"), *metrics("bravo")],
        terms=terms,
        name_collisions=[
            NameCollision(word="정책 성공률", metrics=["d.alpha.rate", "d.bravo.rate"])
        ],
    )


def spec(service):
    return QuerySpec(
        answerable=True, measures=[Measure(metric=f"d.{service}.rate", label="정책 성공률")]
    )


def test_catalog_keeps_requested_service_candidates_only():
    snapshot = known()
    before = snapshot.model_dump()
    selected = candidate_catalog(snapshot, "Alpha service 정책 성공률은?")
    assert {m.id for m in selected.metrics} == {"d.alpha.total", "d.alpha.rate"}
    assert {t.id for t in selected.tables} == {"d.alpha"}
    assert snapshot.model_dump() == before
    assert candidate_catalog(snapshot, "정책 성공률은?") is snapshot
    assert candidate_catalog(snapshot, "Alphabet 정책 성공률은?") is snapshot
    assert {m.id for m in candidate_catalog(snapshot, "Alpha와 Bravo 정책 성공률").metrics} == {
        m.id for m in snapshot.metrics
    }


def test_join_context_and_published_denominator_are_not_reinterpreted_as_candidates():
    snapshot = known()
    rate = next(m for m in snapshot.metrics if m.id == "d.alpha.rate")
    rate.divide_by = "d.bravo.total"
    snapshot.joins = [
        JoinKnowledge(
            id="parent",
            child_table="d.alpha",
            parent_table="d.bravo",
            pairs=[("id", "id")],
            cardinality="N:1",
            inner_safe=True,
        )
    ]
    selected = candidate_catalog(snapshot, "Alpha 정책 성공률")
    assert "d.bravo" in {t.id for t in selected.tables}
    assert "d.bravo.total" in {m.id for m in selected.metrics}
    assert "d.bravo.rate" not in {m.id for m in selected.metrics}
    scope = requested_service(snapshot, "Alpha 정책 성공률")
    assert scope is not None and scope.mismatch(snapshot, spec("alpha")) is None
    assert scope.mismatch(snapshot, spec("bravo")) is not None


def test_original_person_scope_wins_and_agent_cannot_invent_a_service():
    snapshot = known()
    with asked_by_person("Alpha 정책 성공률은?"):
        scope = requested_service(snapshot, "Bravo 정책 성공률을 계산해줘")
        assert scope is not None and scope.tables == {"d.alpha"}
    with asked_by_person("정책 성공률은?"):
        assert requested_service(snapshot, "Alpha 정책 성공률") is None


def test_first_model_pick_is_not_kept_outside_explicit_scope():
    snapshot = known()
    members = [
        next(m for m in snapshot.metrics if m.id == f"d.{name}.rate") for name in ("bravo", "alpha")
    ]
    assert [m.id for m in _within_picked(snapshot, members, "Alpha 정책 성공률", ())] == [
        "d.alpha.rate"
    ]


class Model:
    def __init__(self, *specs):
        self.specs, self.calls = specs, []

    def converse(self, **request):
        self.calls.append(request)
        value = self.specs[min(len(self.calls) - 1, len(self.specs) - 1)]
        return {
            "output": {
                "message": {"content": [{"toolUse": {"input": value.model_dump(mode="json")}}]}
            },
            "usage": {},
        }


def run(model, question="Alpha 정책 성공률은?", chosen=()):
    executed = []
    with duckdb.connect() as db:
        db.execute(
            "CREATE SCHEMA d; CREATE TABLE d.alpha(id VARCHAR,state VARCHAR); "
            "CREATE TABLE d.bravo(id VARCHAR,state VARCHAR)"
        )
        db.execute(
            "INSERT INTO d.alpha VALUES ('a','Success'),('b','Success'),('c','Fail'); "
            "INSERT INTO d.bravo VALUES ('x','Fail')"
        )

        def sql(_table, text, *_args, **_kwargs):
            executed.append(text)
            result = db.execute(to_duckdb(text))
            return QueryResult(
                [c[0] for c in result.description],
                [[str(v) if v is not None else None for v in row] for row in result.fetchall()],
                0,
            )

        result = answer(
            question,
            known(),
            client=model,
            model_id="test",
            run_sql=sql,
            today=date(2026, 10, 27),
            chosen=chosen,
        )
    return result, executed


@pytest.mark.parametrize(
    "wrong",
    [
        spec("bravo"),
        QuerySpec(
            answerable=False,
            clarify=Clarification(
                term="정책 성공률",
                question="Which rate?",
                options=[
                    Option(label="Bravo", refers=[TermRef(table="d.bravo")]),
                    Option(label="Alpha", refers=[TermRef(table="d.alpha")]),
                ],
            ),
        ),
    ],
    ids=["wrong_metric", "wrong_clarification"],
)
def test_wrong_service_is_reread_before_it_can_be_answered_or_asked(wrong):
    model = Model(wrong, spec("alpha"))
    result, executed = run(model)
    assert result.status == "answered", result.message
    assert float(result.rows[0][0]) == pytest.approx(2 / 3)
    assert len(model.calls) == 2 and executed
    assert all('"bravo"' not in sql for sql in executed)
    for request in model.calls:
        system = str(request["system"])
        assert "d.alpha.rate" in system and "d.bravo.rate" not in system
    assert "explicitly selected" in str(model.calls[-1]["messages"])


def test_repeated_wrong_service_fails_without_query_or_foreign_choices():
    model = Model(spec("bravo"))
    result, executed = run(model)
    assert result.status == "not_answerable"
    assert result.refusal is not None and result.refusal.code == "service.scope_mismatch"
    assert result.clarification is None and executed == []
    assert len(model.calls) == 2


def test_valid_selected_service_is_not_reread():
    model = Model(spec("alpha"))
    result, executed = run(model)
    assert result.status == "answered" and executed
    assert len(model.calls) == 1
    payload = json.loads(model.calls[0]["messages"][0]["content"][0]["text"])
    assert payload["requested_services"]["names"] == ["Alpha"]


def test_unspecified_service_clarification_remains_a_real_choice():
    clarification = QuerySpec(
        answerable=False,
        clarify=Clarification(
            term="정책 성공률",
            question="Which service?",
            options=[
                Option(label=name, refers=[TermRef(table=f"d.{name.lower()}")])
                for name in ("Alpha", "Bravo")
            ],
        ),
    )
    model = Model(clarification)
    result, executed = run(model, "서비스별 정책 성공률은?")
    assert result.status == "needs_clarification"
    assert result.clarification is not None
    assert [o.label for o in result.clarification.options] == ["Alpha", "Bravo"]
    assert len(model.calls) == 1 and not executed


def test_same_service_definition_choices_are_not_silently_resolved():
    clarification = QuerySpec(
        answerable=False,
        clarify=Clarification(
            term="정책 성공률",
            question="Which denominator?",
            options=[
                Option(label=name, refers=[TermRef(table="d.alpha")])
                for name in ("All", "Completed")
            ],
        ),
    )
    model = Model(clarification)
    result, executed = run(model)
    assert result.status == "needs_clarification"
    assert result.clarification is not None and len(result.clarification.options) == 2
    assert len(model.calls) == 1 and not executed


def test_missing_metric_in_named_service_does_not_offer_another_service():
    snapshot = known()
    snapshot.metrics = [m for m in snapshot.metrics if m.table == "d.bravo"]
    selected = candidate_catalog(snapshot, "Alpha 정책 성공률")
    assert selected.metrics == []
    assert {t.id for t in selected.tables} == {"d.alpha"}


def test_shared_join_context_does_not_offer_unrelated_metrics():
    snapshot = known()
    shared = metrics("shared")[0]
    snapshot.metrics.append(shared)
    snapshot.joins = [
        JoinKnowledge(
            id="shared",
            child_table="d.alpha",
            parent_table="d.shared",
            pairs=[("id", "id")],
            cardinality="N:1",
            inner_safe=True,
        )
    ]
    selected = candidate_catalog(snapshot, "Alpha 정책 성공률")
    assert {t.id for t in selected.tables} == {"d.alpha", "d.shared"}
    assert shared.id not in {m.id for m in selected.metrics}
    next(m for m in snapshot.metrics if m.id == "d.alpha.rate").divide_by = shared.id
    assert shared.id in {m.id for m in candidate_catalog(snapshot, "Alpha 정책 성공률").metrics}


def test_unscoped_definition_choices_ask_for_service_without_carrying_metric_filters():
    clarification = QuerySpec(
        answerable=False,
        clarify=Clarification(
            term="정책 성공률",
            question="Which metric?",
            options=[
                Option(
                    label="Completed in Alpha",
                    refers=[TermRef(table="d.alpha", column="state", values=["Success"])],
                ),
                Option(
                    label="All in Bravo",
                    refers=[TermRef(table="d.bravo", column="state", values=["Success", "Fail"])],
                ),
            ],
        ),
    )
    model = Model(clarification)
    result, executed = run(model, "서비스별 정책 성공률은?")
    assert result.status == "needs_clarification" and result.clarification is not None
    assert result.clarification.kind == "choice"
    assert [o.label for o in result.clarification.options] == ["Alpha", "Bravo"]
    assert all(
        r.table and not r.column and not r.values
        for o in result.clarification.options
        for r in o.refers
    )
    assert "서비스" in result.clarification.question
    assert not executed and len(model.calls) == 1


@pytest.mark.parametrize("column", ["state", None])
def test_service_question_can_include_a_grounded_twin_omitted_by_the_model(column):
    from core.query.service_choice import service_before_definition

    snapshot = known()
    snapshot.tables.append(table("charlie"))
    snapshot.terms.append(
        snapshot.terms[0].model_copy(
            update={"term": "Charlie", "synonyms": [], "refers": [TermRef(table="d.charlie")]}
        )
    )
    clarification = Clarification(
        term="정책 성공률",
        question="Which rate?",
        options=[
            Option(label="Alpha rate", refers=[TermRef(table="d.alpha", column=column)]),
            Option(label="Bravo rate", refers=[TermRef(table="d.bravo", column=column)]),
        ],
    )
    asking = service_before_definition(snapshot, clarification, "정책 성공률은?")
    assert asking is not None
    assert {o.label for o in asking.options} == {"Alpha", "Bravo", "Charlie"}
    # An explicit service still uses the scope guard/re-read path, not another service question.
    assert service_before_definition(snapshot, clarification, "Alpha 정책 성공률은?") is None


def test_definition_to_service_choice_uses_the_same_complete_service_options():
    from core.query.service_choice import service_before_definition

    snapshot = known()
    snapshot.tables.append(table("charlie"))
    snapshot.terms.append(
        snapshot.terms[0].model_copy(
            update={"term": "Charlie", "synonyms": [], "refers": [TermRef(table="d.charlie")]}
        )
    )
    options = []
    for term, name in zip(snapshot.terms[:2], ("alpha", "bravo"), strict=True):
        # These definition tables have no cross-service counterpart. Their service's
        # event table does; asking for a service must not preselect the definition.
        special = table(f"{name}_special").model_copy(
            update={
                "columns": [
                    ColumnKnowledge(name="id", type="string", role="identifier"),
                    ColumnKnowledge(name=f"{name}_result", type="string", role="code"),
                ]
            }
        )
        snapshot.tables.append(special)
        term.refers.append(TermRef(table=special.id))
        options.append(
            Option(
                label=f"{name} result",
                refers=[TermRef(table=special.id, column=f"{name}_result", values=["Success"])],
            )
        )
    clarification = Clarification(term="policy rate", question="Which definition?", options=options)
    asking = service_before_definition(snapshot, clarification, "policy rate?")
    assert asking is not None
    assert {o.label for o in asking.options} == {"Alpha", "Bravo", "Charlie"}
    assert all(not r.column and not r.values for o in asking.options for r in o.refers)


def test_service_options_do_not_expand_through_one_services_unrelated_tables():
    from core.query.service_choice import service_before_definition

    snapshot = known()
    for name in ("alpha_accounts", "delta_accounts"):
        snapshot.tables.append(table(name).model_copy(update={"role": "dimension"}))
    snapshot.terms[0].refers.append(TermRef(table="d.alpha_accounts"))
    snapshot.terms.append(
        snapshot.terms[1].model_copy(
            update={
                "term": "Delta",
                "synonyms": [],
                "refers": [TermRef(table="d.delta_accounts")],
            }
        )
    )
    clarification = Clarification(
        term="policy rate",
        question="Which service?",
        options=[
            Option(
                label="Alpha",
                refers=[TermRef(table="d.alpha"), TermRef(table="d.alpha_accounts")],
            ),
            Option(label="Bravo", refers=[TermRef(table="d.bravo")]),
        ],
    )
    asking = service_before_definition(snapshot, clarification, "policy rate?")
    assert asking is not None
    assert {o.label for o in asking.options} == {"Alpha", "Bravo"}


def test_a_service_already_chosen_constrains_the_next_reading():
    model = Model(spec("bravo"), spec("alpha"))
    result, executed = run(model, "정책 성공률은?", chosen=("d.alpha",))
    assert result.status == "answered" and len(model.calls) == 2
    assert float(result.rows[0][0]) == pytest.approx(2 / 3)
    assert all('"bravo"' not in sql for sql in executed)
    assert "d.bravo.rate" not in str(model.calls[0]["system"])


def test_an_explicit_new_service_overrides_an_older_pick():
    scope = requested_service(known(), "Bravo 정책 성공률", ("d.alpha",))
    assert scope is not None and scope.tables == {"d.bravo"}


def test_mixed_ungrouped_definition_is_not_relabelled_as_a_service_choice():
    from core.query.service_choice import service_before_definition

    clarification = Clarification(
        term="rate",
        question="Which definition?",
        options=[
            Option(label="Alpha", refers=[TermRef(table="d.alpha", column="state")]),
            Option(
                label="Mixed",
                refers=[
                    TermRef(table="d.bravo", column="state"),
                    TermRef(table="d.shared", column="state"),
                ],
            ),
        ],
    )
    assert service_before_definition(known(), clarification, "rate?") is None


def test_a_service_question_does_not_drop_options_after_the_fourth():
    snapshot = known()
    for name in ("charlie", "delta", "echo", "foxtrot"):
        snapshot.tables.append(table(name))
        snapshot.terms.append(
            snapshot.terms[0].model_copy(
                update={
                    "term": name.title(),
                    "synonyms": [],
                    "refers": [TermRef(table=f"d.{name}")],
                }
            )
        )
    clarification = QuerySpec(
        answerable=False,
        clarify=Clarification(
            term="정책 성공률",
            question="Which definition?",
            options=[
                Option(label="Alpha rate", refers=[TermRef(table="d.alpha", column="state")]),
                Option(label="Bravo rate", refers=[TermRef(table="d.bravo", column="state")]),
            ],
        ),
    )
    model = Model(clarification)

    def no_sql(*args, **kwargs):
        raise AssertionError("Service choice must not execute SQL")

    result = answer(
        "정책 성공률은?",
        snapshot,
        client=model,
        model_id="test",
        run_sql=no_sql,
        today=date(2026, 10, 27),
    )
    assert result.clarification is not None
    assert {o.label for o in result.clarification.options} == {
        "Alpha",
        "Bravo",
        "Charlie",
        "Delta",
        "Echo",
        "Foxtrot",
    }


def test_a_part_can_narrow_to_one_of_the_services_the_person_requested():
    snapshot = known()
    with asked_by_person("Alpha와 Bravo 정책 성공률을 각각 알려줘"):
        scope = requested_service(snapshot, "Alpha 정책 성공률은?")
        assert scope is not None and scope.tables == {"d.alpha"}
        assert {m.table for m in candidate_catalog(snapshot, "Alpha 정책 성공률은?").metrics} == {
            "d.alpha"
        }
        # A part without a service still inherits the whole request.
        inherited = requested_service(snapshot, "정책 성공률은?")
        assert inherited is not None and inherited.tables == {"d.alpha", "d.bravo"}
        both = requested_service(snapshot, "Alpha와 Bravo 정책 성공률을 비교해줘")
        assert both is not None and both.tables == inherited.tables


def test_a_split_part_cannot_answer_from_another_requested_parts_service():
    model = Model(spec("bravo"), spec("alpha"))
    with asked_by_person("Alpha와 Bravo 정책 성공률을 각각 알려줘"):
        result, executed = run(model, "Alpha 정책 성공률은?")
    assert result.status == "answered", result.message
    assert float(result.rows[0][0]) == pytest.approx(2 / 3)
    assert len(model.calls) == 2
    assert executed and all('"bravo"' not in sql for sql in executed)


def test_early_definition_choices_follow_the_same_part_scope():
    from core.query.metric_choice import metric_asked

    snapshot = known()
    one = metrics("bravo")[1].model_copy(update={"label": "등록 기기", "synonyms": []})
    two = one.model_copy(
        update={"id": "d.bravo.other", "name": "other", "filters": [], "divide_by": None}
    )
    snapshot.metrics = [*metrics("alpha"), one, two]
    snapshot.name_collisions = [NameCollision(word="등록 기기", metrics=[one.id, two.id])]
    with asked_by_person("Alpha와 Bravo 등록 기기를 각각 알려줘"):
        assert metric_asked(snapshot, "Alpha 등록 기기는?") is None


def test_a_part_cannot_expand_the_original_multi_service_selection():
    snapshot = known()
    snapshot.tables.append(table("charlie"))
    snapshot.terms.append(
        snapshot.terms[0].model_copy(
            update={
                "term": "Charlie",
                "synonyms": [],
                "refers": [TermRef(table="d.charlie")],
            }
        )
    )
    with asked_by_person("Alpha와 Bravo 정책 성공률을 각각 알려줘"):
        scope = requested_service(snapshot, "Alpha와 Charlie 정책 성공률을 비교해줘")
        assert scope is not None and scope.tables == {"d.alpha", "d.bravo"}
        assert "d.charlie" in scope.outside


def test_a_part_can_narrow_a_previously_chosen_service_set():
    from core.query.alike_tables import EACH

    with asked_by_person("선택한 서비스의 정책 성공률을 알려줘"):
        scope = requested_service(known(), "Alpha 정책 성공률은?", (EACH + "d.alpha,d.bravo",))
        assert scope is not None and scope.tables == {"d.alpha"}


def test_a_documents_definition_of_a_word_is_no_service_scope():
    # A document defines a word as one table's rows with no condition: read in for the
    # question as a term naming that table alone. It says what the word means, not which
    # service the question asks of: the catalog stays whole, the other tables in it.
    from core.knowledge.document_definitions import DocumentDefinition
    from core.query.definition_choice import document_terms

    snapshot = known()
    snapshot.terms = []
    snapshot._document_definitions = [
        DocumentDefinition(
            word="등급",
            meaning="거래처 평가 등급",
            document_id="doc-1",
            usable=True,
            structure={"mapped": True, "table": "d.shared", "aggregation": "count"},
        )
    ]
    question = "등급이 낮은 거래처의 완료 건수는?"
    read = document_terms(snapshot, question)
    assert [(t.term, [(r.table, r.column) for r in t.refers]) for t in read] == [
        ("등급", [("d.shared", None)])
    ]
    asked = snapshot.model_copy(update={"terms": read})
    assert requested_service(asked, question) is None
    assert candidate_catalog(asked, question) is asked


def test_a_service_word_that_is_a_word_of_prose_too_names_it_only_as_a_name():
    """2026-10-28: "the shared device ledger" sent a question to every table of a
    service called "Shared". A service word of prose ("Alpha" here) names the service in
    its own case away from a sentence's start, before "service", or in Korean; never
    lowered inside an English sentence. Abbreviations keep matching in any case."""
    from core.query.service_choice import named_scopes

    snapshot = known()
    assert named_scopes(snapshot, "which records are in the alpha device ledger?") == {}
    assert named_scopes(snapshot, "Alpha devices are listed where?") == {}
    assert named_scopes(snapshot, "I am user-1. Alpha devices?") == {}
    assert set(named_scopes(snapshot, "which records are in Alpha?")) == {"Alpha"}
    assert set(named_scopes(snapshot, "records of the alpha service")) == {"Alpha"}
    assert set(named_scopes(snapshot, "alpha 단말의 정책 성공률")) == {"Alpha"}
    # One line of a conversation in Korean says nothing of another in English.
    assert named_scopes(snapshot, "the alpha ledger\n정책 성공률은?") == {}
    abbreviated = snapshot.model_copy(
        update={
            "terms": [
                t.model_copy(update={"term": "ALP", "synonyms": ["A-LP"]})
                if t.term == "Alpha"
                else t
                for t in snapshot.terms
            ]
        }
    )
    assert set(named_scopes(abbreviated, "which alp devices failed?")) == {"ALP"}
    assert set(named_scopes(abbreviated, "a-lp licenses in use")) == {"ALP"}


def test_a_linked_catalog_stays_linked_narrowed_to_the_service():
    """2026-10-28: a requested service unlinked the catalog (`_linked = None`), so the
    prompt was every table of the service in full, past the limit, where the linked one
    fitted. The service's catalog is linked as the whole one was: its tables a line
    each, in full those linked or the question's best within the service; no other
    service's table comes back through the line list."""
    from core.query.linking import Linked, linked, tier0

    snapshot = known()
    chosen = Linked(
        frozenset({"d.bravo", "d.shared"}),
        tier0(snapshot),
        8,
        {"input": 5},
        "Alpha service 정책 성공률은?",
        ranked=("d.bravo",),
    )
    selected = candidate_catalog(linked(snapshot, chosen), "Alpha service 정책 성공률은?")
    relinked = selected._linked
    assert relinked is not None
    assert {t.id for t in selected.tables} == {"d.alpha"}
    assert relinked.tables == {"d.alpha"}
    assert [row[0] for row in relinked.tier0] == ["d.alpha"]
    assert relinked.question == chosen.question and relinked.tokens == {}
    # Not linked before: not linked after.
    assert candidate_catalog(snapshot, "Alpha service 정책 성공률은?")._linked is None


@pytest.mark.parametrize(
    ("words", "named"),
    [
        ("AB 단말 수 상위 5개 모델", {"AB"}),
        ("ab 단말 최근 30일 미접속", {"AB"}),
        ("Top models of AB devices", {"AB"}),
        ("AXB 단말 수", {"AXB"}),
        ("ABC 단말 수", {"ABC"}),
        ("A-B 단말", set()),
        ("ABACUS 단말", set()),
        ("단말 수 상위 5개 모델", set()),
    ],
)
def test_a_two_letter_service_inside_another_s_name_scopes_to_itself(words, named):
    """2026-10-28 eval: a two-letter service beside services whose names hold its letters
    ("AXB": around them; "ABC": before them). Each names itself as a whole word only,
    never the other."""
    from core.query.service_choice import named_scopes

    def service(name):
        return TermKnowledge(
            term=name, meaning=f"{name} service", refers=[TermRef(table=f"d.{name.lower()}")],
            source="source-context:s:1", added_by="source",
            added_at=datetime(2026, 1, 1, tzinfo=UTC),
        )  # fmt: skip

    names = ("AB", "AXB", "ABC")
    snapshot = KnowledgeSnapshot(
        project_id="p", version=1, created_at=datetime(2026, 1, 1, tzinfo=UTC),
        analysis_runs=[], joins=[], code_domains=[], concepts=[], metrics=[],
        tables=[table(n.lower()) for n in names], terms=[service(n) for n in names],
    )  # fmt: skip
    assert set(named_scopes(snapshot, words)) == named
    scope = requested_service(snapshot, words)
    assert (set(scope.names) if scope else set()) == named
    if scope:
        assert scope.tables == {f"d.{n.lower()}" for n in named}
