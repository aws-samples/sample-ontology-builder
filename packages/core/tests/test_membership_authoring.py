"""The optional writer cannot turn historical membership into a current answer."""

import json
from datetime import date

import duckdb  # noqa: F401 — load native extensions before transitive test fixtures
import pytest
from test_plan_membership import J_BC, J_BE, TODAY, B, C, E, F, asked, membership, world

from core.analysis.athena import QueryResult
from core.query.answer import answer
from core.query.engines import Authored, ReplayEngine, SpecRequest, spec_engine
from core.query.intent import IntentError, catalog, fitted_catalog, to_spec, tool_spec
from core.query.membership_authoring import annotate
from core.query.membership_intent import historical, protected, requested_time
from core.query.path import Path
from core.query.plan_only import plan_only
from core.query.spec import ColumnRef, Condition, Period, QuerySpec


class Model:
    def __init__(self, spec):
        self.spec = spec
        self.calls = []

    def converse(self, **request):
        self.calls.append(request)
        return {
            "output": {
                "message": {"content": [{"toolUse": {"input": self.spec.model_dump(mode="json")}}]}
            }
        }


def test_membership_writer_is_opt_in_and_default_request_does_not_gain_key_hints():
    known = world()
    ordinary = QuerySpec(answerable=False, chat="Hello")
    old = Model(ordinary)
    opt = Model(ordinary)
    spec_engine("llm", client=old, model_id="test").author(SpecRequest("Hello", known, TODAY))
    spec_engine("llm_membership", client=opt, model_id="test").author(
        SpecRequest("Hello", known, TODAY)
    )
    assert "Membership" not in json.dumps(old.calls)
    assert "membership_key" not in json.dumps(old.calls)
    assert "MEMBERSHIP CLASSIFICATION" not in json.dumps(old.calls)
    assert "MEMBERSHIP CLASSIFICATION" in json.dumps(opt.calls)
    assert "membership_key" in json.dumps(opt.calls)
    assert old.calls[0]["inferenceConfig"] == opt.calls[0]["inferenceConfig"]
    assert old.calls[0]["messages"] == opt.calls[0]["messages"]


def test_membership_writer_requests_and_retains_the_stated_fact_date_and_current_basis():
    spec = asked(
        time_sense="period",
        period=Period(
            start=date(2026, 7, 1),
            end=date(2026, 7, 31),
            column=ColumnRef(table=F, column="occurred"),
            quote="2026-07-01 through 2026-07-31",
        ),
    )
    model = Model(spec)
    written = spec_engine("llm_membership", client=model, model_id="test").author(
        SpecRequest(
            "Count distinct facts whose occurred is 2026-07-01 through 2026-07-31 "
            "by current category membership.",
            world(),
            TODAY,
        )
    )
    rules = next(
        block["text"]
        for block in model.calls[0]["system"]
        if block.get("text", "").startswith("MEMBERSHIP CLASSIFICATION")
    )
    assert 'time_sense="period"' in rules
    assert "period.column" in rules and "even when it is the only date column" in rules
    assert "fact-event period and the membership time basis are independent" in rules
    assert written.spec == spec
    assert written.spec.dimensions[0].membership.time_basis == "current"
    assert len(model.calls) == 1


def test_declared_missing_membership_refusal_uses_the_opt_in_rule_and_stops_before_fallback():
    spec = QuerySpec(answerable=False, unsupported="membership.unsupported")
    model = Model(spec)
    result = answer(
        "등록되지 않은 팀 소속으로 거래 고유 건수를 분류해 줘. 카테고리 소속으로 대신하지 마.",
        world(),
        engine=spec_engine("llm_membership", client=model, model_id="test"),
        client=model,
        model_id="test",
        today=TODAY,
        fresh=lambda *_: pytest.fail("an unavailable membership is not repaired by a refresh"),
        check=False,
        run_sql=lambda *_: pytest.fail("a missing relationship cannot execute"),
        later=[Path("direct", lambda *_: pytest.fail("do not substitute another relationship"))],
    )
    blocks = [block.get("text", "") for block in model.calls[0]["system"]]
    rules = next(block for block in blocks if block.startswith("MEMBERSHIP CLASSIFICATION"))
    assert "explicitly requests an unregistered or unverified membership" in rules
    assert "forbids substituting another supplied membership relationship" in rules
    assert "takes precedence over the general" in rules
    assert blocks.index(rules) > next(
        index for index, block in enumerate(blocks) if "is asked back, not refused" in block
    )
    assert result.status == "not_answerable"
    assert result.refusal.code == "membership.unsupported"
    assert protected(result.spec)
    assert len(model.calls) == 1


@pytest.mark.parametrize(
    "unknown_word", [False, True], ids=["verified-role-choice", "unknown-word"]
)
def test_membership_writer_keeps_clarification_outside_the_explicit_refusal_case(unknown_word):
    known = world()
    if unknown_word:
        question = "주요 거래의 고유 건수를 세어 줘."
        term, message = "주요", "'주요' 거래의 기준을 알려 주세요."
    else:
        # Both relationships exist with the same retained verification; the question
        # leaves their role open rather than requesting an unavailable relationship.
        other = known.joins[-1].model_copy(update={"id": "other_bridge_category"})
        known = known.model_copy(update={"joins": [*known.joins, other]})
        question = "두 검증된 카테고리 소속 관계 중 어느 것으로 거래를 분류할지 정해 줘."
        term, message = "카테고리 소속 관계", "두 검증된 소속 관계 중 어느 것을 사용할까요?"
    spec = QuerySpec.model_validate(
        {"answerable": False, "clarify": {"kind": "term", "term": term, "question": message}}
    )
    model = Model(spec)
    result = answer(
        question,
        known,
        engine=spec_engine("llm_membership", client=model, model_id="test"),
        client=model,
        model_id="test",
        today=TODAY,
        check=False,
        run_sql=lambda *_: pytest.fail("clarification must wait for the user"),
        later=[Path("direct", lambda *_: pytest.fail("clarification must not fall through"))],
    )
    assert result.status == "needs_clarification"
    assert result.refusal is None
    assert result.spec.unsupported == ""
    assert not protected(result.spec)
    assert result.clarification.term == term
    assert len(model.calls) == 1


def test_writer_schema_is_closed_and_requires_each_membership_policy():
    plain = tool_spec()["toolSpec"]["inputSchema"]["json"]
    schema = tool_spec(membership=True)["toolSpec"]["inputSchema"]["json"]
    assert "membership" not in plain["$defs"]["Dimension"]["properties"]
    dim = schema["$defs"]["MembershipDimension"]
    assert dim["additionalProperties"] is False
    field = schema["$defs"]["Membership"]
    assert field["additionalProperties"] is False
    assert {"version", "entity", "bridge", "time_basis", "null_policy"} <= set(field["required"])


def test_default_writer_rejects_membership_even_when_the_model_invents_the_field():
    with pytest.raises(IntentError) as caught:
        to_spec("facts by category", world(), Model(asked()), "test", TODAY)
    assert "membership_forbidden" in caught.value.retry.diagnostic
    spec, _ = to_spec("facts by category", world(), Model(asked()), "test", TODAY, membership=True)
    assert spec == asked()


def test_enabled_catalog_never_discloses_a_key_column_removed_from_the_scope():
    known = world()
    visible = catalog(known)
    fact = next(item for item in visible["tables"] if item["id"] == F)
    fact["columns"] = [column for column in fact["columns"] if column["name"] != "fact_id"]
    shown = annotate(visible, known)
    assert next(item for item in shown["tables"] if item["id"] == F)["membership_key"] is None
    assert "membership_key" not in fact  # no mutation of a shared cache value
    assert next(item for item in shown["tables"] if item["id"] == E)["membership_key"] == {
        "columns": ["entity_id"],
        "verified": True,
    }
    assert list(fitted_catalog(known).blocks()) != list(
        fitted_catalog(known, membership=True).blocks()
    )


def test_partition_metadata_still_marks_an_input_when_no_partition_column_is_visible():
    known = world()
    changed = known.table(F).model_copy(update={"latest_partition": {"internal_partition": "1"}})
    known = known.model_copy(
        update={"tables": [changed if table.id == F else table for table in known.tables]}
    )
    before = catalog(known)
    shown = annotate(before, known)
    assert next(item for item in shown["tables"] if item["id"] == F)["partitioned"] is True
    assert "partitioned" not in next(item for item in before["tables"] if item["id"] == F)


@pytest.mark.parametrize(
    "question",
    [
        "거래 당시 소속별 건수",
        "그때 소속으로 분류해 줘",
        "지난달 거래를 당시 카테고리로 세어 줘",
        "Count by membership at the time of each rental",
        "Count by historical category",
        "当時の所属ごとの件数",
        "取引時のカテゴリ別件数",
        "현재 분류와 당시 소속을 비교해 줘",
    ],
)
def test_historical_request_remains_explicit_instead_of_becoming_current(question):
    before = asked()
    result = requested_time(question, before)
    assert historical(result)
    assert result.dimensions[0].membership.time_basis == "event_time"
    assert before.dimensions[0].membership.time_basis == "current"
    assert plan_only(result) == "membership"


@pytest.mark.parametrize(
    "question",
    [
        "지난달 거래를 현재 소속별로 세어 줘",
        "당시 거래를 지금 카테고리로 분류해 줘",
        "Count last year's facts by current membership",
        "当時の取引を現在の所属で分類して",
        "카테고리별 건수",
    ],
)
def test_fact_period_does_not_change_current_membership(question):
    spec = asked()
    assert requested_time(question, spec) is spec


@pytest.mark.parametrize(
    "question",
    [
        "2026년 7월 당시 발생한 사건의 고유 건수",
        "Count the distinct events that occurred at that time",
        "2026年7月当時に発生した事象の件数",
    ],
)
def test_an_ordinary_fact_period_does_not_invent_a_historical_membership_request(question):
    ordinary = QuerySpec(answerable=True, measures=asked().measures)
    assert requested_time(question, ordinary, membership_writer=True) == ordinary


def test_an_ambiguous_past_basis_on_an_actual_membership_still_refuses_current():
    marked = requested_time("당시 건수", asked(), membership_writer=True)
    assert historical(marked) and protected(marked)
    assert marked.dimensions[0].membership.time_basis == "event_time"


def test_a_quoted_filter_value_is_not_a_membership_time_instruction():
    spec = asked(filters=[Condition(table=F, column="eligible", op="=", value="당시")])
    assert requested_time("'당시' 값인 거래를 카테고리별로 세어 줘", spec) is spec


@pytest.mark.parametrize(
    "question",
    ["당시 소속별 건수", "Count by historical membership", "当時の所属別件数"],
)
def test_historical_question_cannot_fall_through_when_the_writer_omits_the_operation(question):
    ordinary = QuerySpec(answerable=False, chat="No data")
    marked = requested_time(question, ordinary, membership_writer=True)
    assert historical(marked) and protected(marked)
    assert plan_only(marked) == "membership"
    assert requested_time(question, ordinary) is ordinary


@pytest.mark.parametrize(
    "spec,question",
    [
        (asked(), "당시 소속별 건수"),
        (asked(member=membership(time_basis="event_time")), "category counts"),
        (
            QuerySpec(
                answerable=False,
                chat="The current number is 12",
                unsupported="membership.event_time",
            ),
            "historical category counts",
        ),
    ],
)
def test_historical_refusal_precedes_refresh_execution_retry_and_later_paths(spec, question):
    class Once:
        name = "llm_membership"
        calls = 0

        def author(self, request):
            self.calls += 1
            assert self.calls == 1
            return Authored(spec, {})

    engine = Once()
    result = answer(
        question,
        world(),
        engine=engine,
        client=None,
        model_id="test",
        today=TODAY,
        fresh=lambda *_: pytest.fail("history must not be replaced by a refresh"),
        check=False,
        run_sql=lambda *_: pytest.fail("historical membership cannot execute"),
        later=[Path("direct", lambda *_: pytest.fail("historical membership cannot fall back"))],
    )
    assert result.status == "not_answerable"
    assert result.refusal.code == "membership.time"
    # Said in the question's language (refusals.SAID): the English questions in English.
    assert ("이력이 없어" if question.startswith("당시") else "history is unavailable") in (
        result.message
    )
    assert "The current number is 12" not in result.message
    assert engine.calls == 1


def test_invalid_current_membership_cannot_be_erased_by_a_rewrite_or_later_path():
    spec = asked(
        member=membership(bridge={"table": B, "entity_join": "missing", "category_join": "missing"})
    )
    result = answer(
        "category counts",
        world(),
        engine=ReplayEngine(spec),
        client=None,
        model_id="test",
        today=date(2026, 7, 31),
        check=False,
        run_sql=lambda *_: pytest.fail("invalid membership cannot execute"),
        later=[Path("direct", lambda *_: pytest.fail("membership cannot fall back"))],
    )
    assert result.status == "not_answerable"
    assert protected(result.spec)
    assert result.spec.dimensions[0].table == C


def test_one_the_compiler_refuses_is_written_again_its_membership_kept():
    """The membership is no reason to leave another part of the reading as it is; written again
    without it, or into another, it is not run, and no later path is asked."""
    unknown = Condition(table=F, column="tolls", op="=", value="1")
    first = asked().model_copy(update={"filters": [unknown]})
    swapped = {"table": B, "entity_join": J_BC, "category_join": J_BE}
    other = asked(member=membership(bridge=swapped))

    def found(again):
        written, ran = [first, again], []

        class Writer(Model):
            def converse(self, **request):
                self.spec = written[min(len(self.calls), 1)]
                return super().converse(**request)

        model = Writer(first)
        counted = QueryResult(columns=["d0", "m0"], rows=[["A", "2"]], scanned_bytes=0)
        result = answer(
            "category counts",
            world(),
            client=model,
            model_id="test",
            engine=spec_engine("llm_membership", client=model, model_id="test"),
            today=TODAY,
            check=False,
            run_sql=lambda *a: ran.append(a[1]) or counted,
            later=[Path("direct", lambda *_: pytest.fail("membership cannot fall back"))],
        )
        assert len(model.calls) == 2 and "tolls" in str(model.calls[1]["messages"])
        return result, ran

    mended, ran = found(asked())
    assert mended.status == "answered" and len(ran) == 1 and "tolls" not in ran[0]
    for again in (asked().model_copy(update={"dimensions": []}), other, first):
        refused, ran = found(again)
        assert refused.status == "not_answerable" and not ran and protected(refused.spec)


@pytest.mark.parametrize("question", ["category counts", "당시 소속별 건수"])
@pytest.mark.parametrize(
    "malformed", ["version", "unrelated_extra", "aggregation", "record_source"]
)
def test_unparseable_membership_does_not_retry_without_the_operation(question, malformed):
    raw = asked().model_dump(mode="json")
    if malformed == "version":
        raw["dimensions"][0]["membership"]["version"] = 2
    elif malformed == "unrelated_extra":
        raw["unexpected"] = True
    elif malformed == "aggregation":
        raw["measures"][0]["aggregation"] = "not-an-aggregate"
    else:
        raw["measures"] = []

    class Malformed:
        calls = 0

        def converse(self, **request):
            self.calls += 1
            assert self.calls == 1
            return {"output": {"message": {"content": [{"toolUse": {"input": raw}}]}}}

    model = Malformed()
    result = answer(
        question,
        world(),
        engine=spec_engine("llm_membership", client=model, model_id="test"),
        client=model,
        model_id="test",
        today=TODAY,
        check=False,
        run_sql=lambda *_: pytest.fail("unparseable membership cannot execute"),
        later=[Path("direct", lambda *_: pytest.fail("a failed parse cannot drop membership"))],
    )
    assert result.status == "not_answerable"
    assert result.refusal.code == (
        "membership.time" if question.startswith("당시") else "membership.unsupported"
    )
    assert protected(result.spec)
    assert model.calls == 1


@pytest.mark.parametrize("marker", ["membership.event_time", ["membership.event_time"]])
def test_invalid_model_declared_history_cannot_retry_into_current_membership(marker):
    class InvalidHistory:
        calls = 0

        def converse(self, **request):
            self.calls += 1
            assert self.calls == 1
            return {
                "output": {
                    "message": {
                        "content": [
                            {
                                "toolUse": {
                                    "input": {
                                        "answerable": False,
                                        "unsupported": marker,
                                        "unexpected": True,
                                    }
                                }
                            }
                        ]
                    }
                }
            }

    model = InvalidHistory()
    result = answer(
        "소속 이력에 따라 분류해 줘",  # recognized by the model, outside the lexical guard
        world(),
        engine=spec_engine("llm_membership", client=model, model_id="test"),
        client=model,
        model_id="test",
        today=TODAY,
        check=False,
        run_sql=lambda *_: pytest.fail("declared history cannot execute as current"),
        later=[Path("direct", lambda *_: pytest.fail("declared history cannot fall back"))],
    )
    assert result.status == "not_answerable"
    assert result.refusal.code == "membership.time"
    assert historical(result.spec)
    assert model.calls == 1


def test_a_declared_unsupported_membership_is_refused_before_chat_or_another_engine():
    spec = QuerySpec(
        answerable=False,
        unsupported="membership.unsupported",
        chat="A different total is 12",
    )
    result = answer(
        "소속별로 금액을 합쳐 줘",
        world(),
        engine=ReplayEngine(spec),
        client=None,
        model_id="test",
        today=TODAY,
        fresh=lambda *_: pytest.fail("an unsupported operation needs no data refresh"),
        check=False,
        run_sql=lambda *_: pytest.fail("unsupported membership cannot execute"),
        later=[Path("direct", lambda *_: pytest.fail("do not replace the declared operation"))],
    )
    assert result.status == "not_answerable"
    assert result.refusal.code == "membership.unsupported"
    assert "12" not in result.message
    assert protected(result.spec)


@pytest.mark.parametrize(
    "code", ["membership.time", "membership.unsupported", "membership.unverified"]
)
def test_membership_verification_diagnostics_do_not_disclose_private_rule_references(
    monkeypatch, code
):
    from core.query.answer import _compiled, plan_compiler
    from core.query.plan.errors import ResolveError

    private = "private-policy-relation-not-in-the-visible-catalog"

    def failed(*args, **kwargs):
        raise ResolveError(code, table=private, reason=private, detail=private)

    monkeypatch.setattr(plan_compiler, "compile_plan", failed)
    compiled = _compiled(world(), asked(), "category counts", TODAY)
    assert compiled.refusal.code == code
    assert private not in compiled.refusal.model_dump_json()
    assert private not in compiled.said
    assert private not in compiled.told
