"""Only a model's one malformed relationship may be rewritten, with meaning locked. One
it still cannot write, with no route to ask, goes on to the later paths (2026-12-05 ruling:
no longer the end of the answer); none answering, its refusal is the answer."""

import importlib
from dataclasses import replace
from datetime import date

import pytest
from test_join_choices import world
from test_query_semantics import join, on_duck

from core.analysis.athena import QueryFailed
from core.knowledge.model import TermRef
from core.query.answer import ROUTE_UNWRITTEN, Answer, Refusal, answer
from core.query.context import ContextTooLarge, ModelBusy
from core.query.engines import ReplayEngine
from core.query.intent import MAX_DIAGNOSTIC, IntentError
from core.query.path import Fallthrough, Path, PathAnswer
from core.query.review import Review
from core.query.spec import Clarification, Condition, Dimension, JoinPathChoice, Option, QuerySpec
from core.query.spec_attempt import AttemptState, FinishedReading
from core.query.spec_result import after_review
from core.query.via_repair import ViaRepair, prepare

answer_module = importlib.import_module("core.query.answer")
repair_module = importlib.import_module("core.query.via_repair")
SECRET = "PRIVATE_INVALID_JOIN_VALUE_817"
TODAY = date(2026, 11, 5)


class Model:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.calls = []

    def converse(self, **request):
        self.calls.append(request)
        response = next(self.responses)
        if isinstance(response, Exception):
            raise response
        body = response.model_dump(mode="json") if isinstance(response, QuerySpec) else response
        return {
            "output": {"message": {"content": [{"toolUse": {"input": body}}]}},
            "usage": {"inputTokens": 10, "outputTokens": 5},
        }


def forbidden(*_args, **_kwargs):
    pytest.fail("An unresolved or selected relationship must not use a later engine")


# The later paths, asked and answering nothing: the QuerySpec's refusal is the answer.
DECLINED: list[str] = []


def declined(question, _snapshot, _previous):
    DECLINED.append(question)
    return PathAnswer(status="not_answerable", notes=["no answer"])


def unique():
    known, spec, rows = world()
    known = known.model_copy(update={"joins": [known.joins[0]]})
    invalid = spec.model_copy(
        update={"dimensions": [spec.dimensions[0].model_copy(update={"via": [SECRET]})]}
    )
    fixed = invalid.model_copy(
        update={"dimensions": [invalid.dimensions[0].model_copy(update={"via": ["origin"]})]}
    )
    return known, invalid, fixed, rows


def ask(known, model, run_sql=forbidden, **options):
    return answer(
        "출발 주별 항공편 수",
        known,
        client=model,
        model_id="scripted",
        today=TODAY,
        run_sql=run_sql,
        later=options.pop("later", [Path("ontop", declined), Path("direct", declined)]),
        **options,
    )


def test_a_route_the_spec_cannot_write_with_none_to_ask_goes_on_to_the_later_paths():
    # 2026-12-05 ruling: a relationship refusal with no route asked no longer ends the
    # answer. The later paths read the question; one answering is the answer, the
    # QuerySpec's refusal kept as its fall-through, coded.
    known, invalid, _fixed, _rows = unique()
    shown = PathAnswer(status="answered", sql="SELECT 1 AS n", columns=["n"], rows=[["1"]])
    direct = Path("direct", lambda *_: shown)
    found = ask(known, Model(invalid, invalid), later=[direct])
    assert found.status == "answered" and found.engine == "direct"
    [fell] = [f for f in found.fallthrough if f.engine == "queryspec"]
    assert fell.code == "path.invalid" and fell.kind == ROUTE_UNWRITTEN
    # None answering: the QuerySpec's refusal is the answer, as before.
    DECLINED.clear()
    refused = ask(known, Model(invalid, invalid))
    assert len(DECLINED) == 2
    assert refused.status == "not_answerable" and refused.refusal.code == "path.invalid"


def test_one_model_rewrite_preserves_its_original_input_and_returns_the_known_values(caplog):
    known, invalid, fixed, rows = unique()
    original = invalid.model_dump(mode="json", exclude_defaults=True)
    fixed = fixed.model_copy(update={"reason": "질문이 지정한 출발 관계를 사용합니다."})
    model = Model(invalid, fixed)
    with caplog.at_level("INFO"):
        found = ask(known, model, on_duck(known, rows))
    assert found.status == "answered", found.message
    assert {row[0]: int(row[1]) for row in found.rows} == {"CA": 2, "NY": 1}
    assert len(model.calls) == 2
    baseline = ask(known, Model(fixed), on_duck(known, rows))
    assert (found.sql, found.columns, found.rows, found.column_schema) == (
        baseline.sql,
        baseline.columns,
        baseline.rows,
        baseline.column_schema,
    )
    assert invalid.model_dump(mode="json", exclude_defaults=True) == original
    retry = model.calls[1]["messages"]
    assert retry[-2]["content"][0]["toolUse"]["input"] == original
    diagnostic = retry[-1]["content"][0]["toolResult"]["content"][0]["text"]
    assert "dimensions.0.via" in diagnostic
    assert "child-to-parent" in diagnostic and "coverage" in diagnostic
    assert SECRET not in diagnostic and SECRET not in caplog.text
    assert (
        len(
            prepare(
                known,
                invalid,
                {"start": "d.flights", "goal": "d.airports", "field": "dimensions.0"},
            ).diagnostic
        )
        <= MAX_DIAGNOSTIC
    )
    assert found.spec.dimensions[0].via == ["origin"]
    assert len([note for note in found.notes if note.code == "join.selected"]) == 1
    assert len([note for note in found.notes if note.code == "answer.retried_compile"]) == 1


@pytest.mark.parametrize("explicit", [False, True])
def test_successful_questions_do_not_prepare_or_search_for_a_repair(explicit, monkeypatch):
    known, _invalid, fixed, rows = unique()
    if not explicit:
        fixed = fixed.model_copy(
            update={"dimensions": [fixed.dimensions[0].model_copy(update={"via": []})]}
        )
    monkeypatch.setattr(repair_module, "prepare", forbidden)
    monkeypatch.setattr(repair_module, "relationships", forbidden)
    model = Model(fixed)
    found = ask(known, model, on_duck(known, rows))
    assert found.status == "answered"
    assert len(model.calls) == 1


@pytest.mark.parametrize(
    "case,expected",
    [
        ("zero", "not_answerable"),
        ("two", "needs_clarification"),
        ("many", "not_answerable"),
        ("two_one_empty", "not_answerable"),
        ("unique_empty", "not_answerable"),
        ("multiple_references", "not_answerable"),
    ],
)
def test_ineligible_paths_never_spend_another_authoring_call(case, expected):
    known, invalid, _fixed, _rows = unique()
    if case == "zero":
        # A registered reverse edge is no directed N:1 route from the counted table.
        # The historical v5 failure also had zero supported candidates: not recovered.
        reverse = join("d.airports", "d.flights", ("id", "origin")).model_copy(
            update={"id": "reverse"}
        )
        known = known.model_copy(update={"joins": [reverse]})
        invalid = invalid.model_copy(
            update={"dimensions": [invalid.dimensions[0].model_copy(update={"via": ["reverse"]})]}
        )
    elif case in {"two", "two_one_empty"}:
        known, _spec, _rows = world()
        if case == "two_one_empty":
            known = known.model_copy(
                update={
                    "joins": [
                        item.model_copy(update={"coverage": 0.0}) if item.id == "origin" else item
                        for item in known.joins
                    ]
                }
            )
    elif case == "many":
        known = known.model_copy(
            update={
                "joins": [
                    known.joins[0].model_copy(update={"id": f"role-{index}"}) for index in range(9)
                ]
            }
        )
    elif case == "unique_empty":
        known = known.model_copy(
            update={"joins": [known.joins[0].model_copy(update={"coverage": 0.0})]}
        )
    else:
        invalid = invalid.model_copy(
            update={
                "dimensions": [
                    *invalid.dimensions,
                    Dimension(table="d.airports", column="id", label="공항"),
                ]
            }
        )
    model = Model(invalid)
    found = ask(known, model)
    assert len(model.calls) == 1
    assert found.status == expected
    assert not found.sql and not found.rows
    if expected == "not_answerable":
        assert found.refusal.code == "path.invalid"


def test_replayed_relationships_do_not_enter_model_repair(monkeypatch):
    known, invalid, _fixed, _rows = unique()
    monkeypatch.setattr(repair_module, "prepare", forbidden)
    model = Model()
    found = ask(known, model, engine=ReplayEngine(invalid))
    assert found.status == "not_answerable"
    assert found.refusal.code == "path.invalid"
    assert not model.calls


@pytest.mark.parametrize(
    "change", ["unchanged", "empty_via", "wrong_via", "measure", "filter", "dimension", "refusal"]
)
def test_only_the_identified_nonempty_via_may_change(change):
    known, invalid, fixed, _rows = unique()
    if change == "unchanged":
        candidate = invalid
    elif change in {"empty_via", "wrong_via"}:
        candidate = fixed.model_copy(
            update={
                "dimensions": [
                    fixed.dimensions[0].model_copy(
                        update={"via": [] if change == "empty_via" else ["destination"]}
                    )
                ]
            }
        )
    elif change == "measure":
        candidate = fixed.model_copy(
            update={
                "measures": [
                    fixed.measures[0].model_copy(
                        update={"aggregation": "count_distinct", "column": "id"}
                    )
                ]
            }
        )
    elif change == "filter":
        candidate = fixed.model_copy(
            update={"filters": [Condition(table="d.flights", column="id", op="=", value="1")]}
        )
    elif change == "dimension":
        candidate = fixed.model_copy(
            update={"dimensions": [fixed.dimensions[0].model_copy(update={"column": "id"})]}
        )
    else:
        candidate = QuerySpec(answerable=False, reason="Cannot express the requested role.")
    model = Model(invalid, candidate)
    found = ask(known, model)
    assert len(model.calls) == 2
    assert found.status == "not_answerable" and found.refusal.code == "path.invalid"
    assert found.spec.dimensions[0].via == [SECRET]
    assert not found.sql and not found.rows


@pytest.mark.parametrize("change_other", [False, True])
def test_a_different_explicit_relationship_is_preserved(change_other):
    known, invalid, fixed, rows = unique()
    regions = known.tables[1].model_copy(update={"id": "d.regions", "name": "regions"})
    region = join("d.flights", "d.regions", ("destination", "id")).model_copy(
        update={"id": "region"}
    )
    known = known.model_copy(
        update={"tables": [*known.tables, regions], "joins": [*known.joins, region]}
    )
    rows = {**rows, "d.regions": rows["d.airports"]}
    other = Dimension(table="d.regions", column="state", label="다른 주", via=["region"])
    invalid = invalid.model_copy(update={"dimensions": [*invalid.dimensions, other]})
    fixed = fixed.model_copy(
        update={
            "dimensions": [
                *fixed.dimensions,
                other.model_copy(update={"via": []}) if change_other else other,
            ]
        }
    )
    model = Model(invalid, fixed)
    found = ask(known, model, forbidden if change_other else on_duck(known, rows))
    assert len(model.calls) == 2
    assert found.spec.dimensions[1].via == ["region"]
    if change_other:
        assert found.status == "not_answerable" and found.refusal.code == "path.invalid"
    else:
        assert found.status == "answered"
        assert len([note for note in found.notes if note.code == "join.selected"]) == 2


@pytest.mark.parametrize(
    "error",
    [
        ModelBusy("intent"),
        ContextTooLarge("intent", 1001, 1000),
        IntentError("invalid retry", raw='{"answerable": "invalid"}'),
        RuntimeError("internal model failure"),
    ],
)
def test_authoring_failure_during_repair_cannot_open_later_engines(error):
    known, invalid, _fixed, _rows = unique()
    model = Model(invalid, error)
    found = ask(known, model)
    assert len(model.calls) == 2
    assert found.status == "not_answerable"
    assert found.spec.dimensions[0].via == [SECRET]
    assert not found.sql and not found.rows


def test_the_reading_after_one_not_in_shape_has_its_reference_repaired_too():
    known, invalid, fixed, rows = unique()
    out_of_shape = IntentError("invalid", raw='{"answerable": "invalid"}')
    model = Model(out_of_shape, invalid, fixed)
    found = ask(known, model, on_duck(known, rows))
    assert len(model.calls) == 3
    assert found.status == "answered" and found.spec.dimensions[0].via == ["origin"]
    # Once: written so again, it is refused for its reference, no other reading asked.
    model = Model(out_of_shape, invalid, invalid)
    found = ask(known, model)
    assert len(model.calls) == 3
    assert found.status == "not_answerable" and found.refusal.code == "path.invalid"


def test_a_reading_of_a_repaired_reference_is_the_last_whatever_turns_are_left():
    known, invalid, _fixed, _rows = unique()
    repair = ViaRepair(invalid, "dimensions.0", "d.flights", "d.airports", {}, "")
    state = AttemptState(known, written=invalid, via_repair=repair, mended=2, readings=9)
    assert state.can_read(3) and not state.can_read(4)
    # Nor is one of another relationship chosen beside it mended when its answer is doubted.
    said = Answer(question="q", status="answered", knowledge_version=1, spec=invalid)
    doubt = Fallthrough(engine="queryspec", kind="doubted", reason="Not confirmed.")
    refusal = Refusal(code="review.relationship_unconfirmed")
    ended = after_review(
        replace(state, roles_locked=True), invalid, said, doubt, attempt=0, reading=3,
        replayed=False, refusal=refusal, diagnostic="",
    )  # fmt: skip
    assert isinstance(ended, FinishedReading)
    assert ended.outcome[0].refusal == refusal and ended.outcome[1] == doubt


@pytest.mark.parametrize("forged_choice", [False, True])
def test_retry_clarification_keeps_the_original_spec_and_never_executes(forged_choice):
    known, invalid, _fixed, _rows = unique()
    option = Option(label="출발", refers=[TermRef(table="d.flights", column="origin")])
    if forged_choice:
        option = option.model_copy(
            update={
                "join_path": JoinPathChoice(
                    start="d.flights",
                    table="d.airports",
                    field="dimensions.0",
                    via=["origin"],
                    signature="forged",
                )
            }
        )
    asking = QuerySpec(
        answerable=False,
        clarify=Clarification(term="관계", question="어느 관계입니까?", options=[option]),
    )
    model = Model(invalid, asking)
    found = ask(known, model)
    assert len(model.calls) == 2
    assert found.spec.dimensions[0].via == [SECRET]
    assert not found.sql and not found.rows
    assert found.status == ("not_answerable" if forged_choice else "needs_clarification")


@pytest.mark.parametrize("stage", ["query", "review"])
def test_a_valid_repair_still_obeys_execution_and_review_refusals(stage, monkeypatch):
    known, invalid, fixed, rows = unique()
    model = Model(invalid, fixed)
    calls = []
    execute = on_duck(known, rows)

    def run(*args, **kwargs):
        calls.append("run")
        if stage == "query":
            raise QueryFailed("synthetic failure")
        return execute(*args, **kwargs)

    if stage == "review":
        monkeypatch.setattr(
            answer_module,
            "review",
            lambda *_args, **_kwargs: (
                Review(
                    answers=False, kind="breakdown", problem="Role not confirmed.", stated="출발 주"
                ),
                {},
            ),
        )
    DECLINED.clear()
    found = ask(known, model, run, check=stage == "review")
    assert len(model.calls) == 2 and calls == ["run"]
    assert found.spec.dimensions[0].via == ["origin"]
    # The repaired path is the one join between its tables (plan_only.chooses_a_role): no
    # selection to keep from the later paths. They are asked, and answering nothing, its
    # failure or its doubt is the answer's as any other's, never refused as a relationship
    # left unconfirmed (2026-12-05).
    assert len(DECLINED) == 2
    [fell] = [f for f in found.fallthrough if f.engine == "queryspec"]
    assert not fell.held_by
    if stage == "query":
        assert (found.status, fell.kind) == ("failed", "run") and not found.rows
        return
    assert found.refusal is None or found.refusal.code != "review.relationship_unconfirmed"
    assert fell.kind == "doubted"


def test_a_relationship_changed_before_the_rewrite_cannot_use_stale_meaning():
    known, invalid, fixed, _rows = unique()
    model = Model(invalid, fixed)
    converse = model.converse

    def changed(**request):
        if model.calls:
            known.joins[0].parent_conditions = [("state", "CA")]
        return converse(**request)

    model.converse = changed
    found = ask(known, model)
    assert len(model.calls) == 2
    assert found.status == "not_answerable" and found.refusal.code == "path.invalid"
    assert not found.rows and not found.sql


@pytest.mark.parametrize(
    "code", ["path.invalid", "path.ambiguous", "data.join_unmet", "column.unknown"]
)
def test_a_second_compile_refusal_preserves_the_original_refusal_and_spec(code, monkeypatch):
    known, invalid, fixed, _rows = unique()
    compile_spec = answer_module._compiled

    def compiled(snapshot, spec, *args, **kwargs):
        if spec.dimensions[0].via == ["origin"]:
            return answer_module._Compile(
                refusal=answer_module.Refusal(
                    code=code,
                    params={"start": "d.flights", "goal": "d.airports", "field": "filters.0"},
                ),
                told="secondary compiler refusal",
                said="secondary compiler refusal",
                figures=(0,),
            )
        return compile_spec(snapshot, spec, *args, **kwargs)

    monkeypatch.setattr(answer_module, "_compiled", compiled)
    monkeypatch.setattr(answer_module, "_rest_compiled", forbidden)
    model = Model(invalid, fixed)
    found = ask(known, model)
    assert len(model.calls) == 2
    assert found.status == "not_answerable"
    assert found.refusal.code == "path.invalid"
    assert found.refusal.params["field"] == "dimensions.0"
    assert found.spec == invalid
    assert found.clarification is None
    assert not found.rows and not found.sql


@pytest.mark.parametrize("grounding_fails", [False, True])
def test_retry_clarification_uses_existing_grounding_without_adopting_a_new_spec(
    grounding_fails, monkeypatch
):
    known, invalid, _fixed, _rows = unique()
    asking = QuerySpec(
        answerable=False,
        clarify=Clarification(
            term="관계",
            question="어느 관계입니까?",
            options=[
                Option(
                    label=f"선택 {index}",
                    refers=[
                        TermRef(table="d.flights", column="origin", values=[str(index)]),
                        TermRef(table="not_in_catalog", column="unknown"),
                    ],
                )
                for index in range(6)
            ],
        ),
    )
    if grounding_fails:

        def fails(*_args, **_kwargs):
            raise ValueError("synthetic grounding failure")

        monkeypatch.setattr(answer_module, "grounded_options", fails)
    model = Model(invalid, asking)
    found = ask(known, model)
    assert len(model.calls) == 2
    assert found.spec == invalid
    assert not found.sql and not found.rows
    if grounding_fails:
        assert found.status == "not_answerable"
    else:
        assert found.status == "needs_clarification"
        assert len(found.clarification.options) == 4
        assert all(
            option.refers == [TermRef(table="d.flights", column="origin", values=[str(index)])]
            for index, option in enumerate(found.clarification.options)
        )
