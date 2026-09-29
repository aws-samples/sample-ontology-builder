"""A prompt past the context budget is not sent: the path is refused by its code
(context.too_large) before the model is asked, recorded as a fall-through, and the next
path tries. One the model refuses as too long all the same is the same refusal, never a
raw model error out of the cascade."""

import sys
from datetime import date
from pathlib import Path as FilePath

import pytest
from botocore.exceptions import ClientError

from knoria_core.query import context
from knoria_core.query.answer import answer
from knoria_core.query.context import ContextTooLarge, converse_within, estimated_tokens
from knoria_core.query.path import Path, PathAnswer

sys.path.insert(0, str(FilePath(__file__).parent))
from test_query import SNAPSHOT, FakeModel, result_rows

TOO_LONG = ClientError(
    {"Error": {"Code": "ValidationException", "Message": "Input is too long for requested model."}},
    "Converse",
)


class Refusing(FakeModel):
    """A model that refuses every prompt as past its window."""

    def converse(self, **request):
        self.calls.append(request)
        raise TOO_LONG


def ask(model, later):
    return answer(
        "매출",
        SNAPSHOT,
        client=model,
        model_id="m",
        run_sql=lambda *_: result_rows(),
        today=date(2026, 9, 29),
        later=later,
    )


ANSWERED = PathAnswer(status="answered", columns=["n"], rows=[["3"]])


def test_the_estimate_counts_hangul_apart_from_the_rest():
    assert estimated_tokens("") == 0
    assert estimated_tokens("a" * 318) == 100
    assert estimated_tokens("매출" * 50) == 268


def test_a_prompt_past_the_budget_is_not_sent(monkeypatch, caplog):
    monkeypatch.setattr(context, "CONTEXT_BUDGET", 10)
    model = FakeModel({})

    with pytest.raises(ContextTooLarge) as raised:
        converse_within(model, "intent", system=[{"text": "x" * 100}], messages=[])

    assert model.calls == [] and raised.value.code == "context.too_large"
    assert "context.too_large path=intent" in caplog.text


def test_a_prompt_the_model_refuses_as_too_long_is_the_same_refusal():
    with pytest.raises(ContextTooLarge):
        converse_within(Refusing({}), "sparql", system=[], messages=[])
    other = ClientError({"Error": {"Code": "ValidationException", "Message": "bad"}}, "Converse")

    class Failing(FakeModel):
        def converse(self, **request):
            raise other

    with pytest.raises(ClientError):
        converse_within(Failing({}), "sparql", system=[], messages=[])


def test_a_question_whose_knowledge_is_past_the_budget_goes_to_the_next_path(monkeypatch):
    monkeypatch.setattr(context, "CONTEXT_BUDGET", 10)
    model = FakeModel({})

    got = ask(model, [Path("direct", lambda *_: ANSWERED)])

    assert model.calls == []  # the QuerySpec path asked nothing
    assert (got.status, got.engine) == ("answered", "direct")
    assert [(f.engine, f.kind) for f in got.fallthrough] == [("queryspec", "context.too_large")]


def test_a_question_the_model_refuses_as_too_long_goes_on_classified_not_raised():
    def refused(*_):
        raise ContextTooLarge("direct", 900_000, 800_000)

    got = ask(Refusing({}), [Path("direct", refused), Path("ontop", lambda *_: ANSWERED)])

    assert got.engine == "ontop"
    assert [(f.engine, f.kind) for f in got.fallthrough] == [
        ("queryspec", "context.too_large"),
        ("direct", "context.too_large"),
    ]


def test_a_question_every_path_is_too_large_for_fails_saying_so(monkeypatch):
    monkeypatch.setattr(context, "CONTEXT_BUDGET", 10)

    def refused(*_):
        raise ContextTooLarge("direct", 900_000, 10)

    got = ask(FakeModel({}), [Path("direct", refused)])

    assert got.status == "failed"
    assert all(f.kind == "context.too_large" for f in got.fallthrough)
    assert "context.too_large" in got.message
