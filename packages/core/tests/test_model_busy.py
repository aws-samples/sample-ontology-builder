"""A model too busy to answer (throttled, unavailable, not reached, after the client's own
retries) is the path's refusal by its code (model.busy), recorded as a fall-through the
next path may pass; a question every path found it busy for fails saying so in Korean,
never with the raw AWS error. The question path's client waits a bounded time for each
call and retries adaptively (one still writing then: model.timeout, test_call_ended)."""

import sys
from datetime import date
from pathlib import Path as FilePath

import pytest
from botocore.exceptions import ClientError, ConnectTimeoutError

from adapters.models import bedrock
from core.query.answer import answer
from core.query.context import ModelBusy, converse_within
from core.query.path import Path, PathAnswer

sys.path.insert(0, str(FilePath(__file__).parent))
from test_query import SNAPSHOT, FakeModel, result_rows


def refusal(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "Too many requests"}}, "Converse")


class Busy(FakeModel):
    def __init__(self, error: Exception):
        super().__init__({})
        self.error = error

    def converse(self, **request):
        self.calls.append(request)
        raise self.error


def ask(model, later):
    return answer(
        "매출",
        SNAPSHOT,
        client=model,
        model_id="m",
        run_sql=lambda *_: result_rows(),
        today=date(2026, 9, 30),
        later=later,
    )


ANSWERED = PathAnswer(status="answered", columns=["n"], rows=[["3"]])


@pytest.mark.parametrize(
    "error",
    [
        refusal("ThrottlingException"),
        refusal("ServiceUnavailableException"),
        refusal("ModelNotReadyException"),
        refusal("InternalServerException"),
        ConnectTimeoutError(endpoint_url="https://bedrock-runtime"),
    ],
)
def test_a_busy_model_is_the_path_s_refusal_by_its_code(error, caplog):
    with pytest.raises(ModelBusy) as raised:
        converse_within(Busy(error), "intent", system=[], messages=[])

    assert raised.value.code == "model.busy"
    assert "잠시 뒤" in str(raised.value)
    assert "model.busy path=intent" in caplog.text


def test_a_request_the_model_refuses_for_itself_is_not_busy():
    with pytest.raises(ClientError):
        converse_within(Busy(refusal("AccessDeniedException")), "intent", system=[], messages=[])


def test_a_question_the_model_was_busy_for_goes_to_the_next_path():
    got = ask(Busy(refusal("ThrottlingException")), [Path("direct", lambda *_: ANSWERED)])

    assert (got.status, got.engine) == ("answered", "direct")
    assert [(f.engine, f.kind) for f in got.fallthrough] == [("queryspec", "model.busy")]


def test_a_question_every_path_found_busy_fails_saying_so_not_raw():
    def busy(*_):
        raise ModelBusy("direct")

    got = ask(Busy(refusal("ThrottlingException")), [Path("direct", busy)])

    assert got.status == "failed"
    assert [(f.engine, f.kind) for f in got.fallthrough] == [
        ("queryspec", "model.busy"),
        ("direct", "model.busy"),
    ]
    assert "model.busy" in got.message and "Throttling" not in got.message


def test_the_question_path_s_client_waits_a_bounded_time_and_retries_adaptively(monkeypatch):
    made = {}
    monkeypatch.setattr(bedrock, "model_client", lambda config=None: made.update(c=config))
    bedrock.question_client.cache_clear()

    bedrock.question_client()

    config = made["c"]
    assert config.read_timeout <= 120 and config.connect_timeout <= 10
    assert config.retries == {"mode": "adaptive", "total_max_attempts": 3}
    bedrock.question_client.cache_clear()


def test_a_later_path_is_not_started_once_the_question_s_time_is_spent():
    import time

    ran = []
    got = answer(
        "매출",
        SNAPSHOT,
        client=Busy(refusal("ThrottlingException")),
        model_id="m",
        run_sql=lambda *_: result_rows(),
        today=date(2026, 9, 30),
        later=[Path("direct", lambda *_: ran.append(1) or ANSWERED)],
        start_by=time.monotonic() - 1,
    )

    assert ran == []
    assert [(f.engine, f.kind) for f in got.fallthrough] == [
        ("queryspec", "model.busy"),
        ("direct", "question.out_of_time"),
    ]


def test_the_refusal_is_said_in_the_reader_s_language_after_its_code():
    """An API or MCP reader of an English question reads the refusal in English; the code
    before it is the one the web says it by, whatever the language."""
    import string

    from core.query.asked_words import READER
    from core.query.context import SAID, ContextTooLarge, EmptyBlock

    reading = READER.set("en")
    try:
        busy, large = ModelBusy("intent"), ContextTooLarge("direct", 210_000, 200_000)
        empty = EmptyBlock("intent", "user", 0)
    finally:
        READER.reset(reading)
    assert str(busy) == (
        "[model.busy] intent: the model is too busy to answer right now. "
        "Please ask again in a moment."
    )
    assert str(large) == (
        "[context.too_large] direct: the knowledge sent with the question, about 210,000 "
        "tokens, is past the limit of 200,000 tokens, so this path was not asked."
    )
    assert (
        str(empty) == "[model.empty_block] intent: message 1 (user) was empty, so it was not asked."
    )
    # Every language says each code with the same values.
    fields = string.Formatter()
    for code, texts in SAID.items():
        named = [{n for _, n, _, _ in fields.parse(text) if n} for text in texts.values()]
        assert set(texts) == {"ko", "en", "ja"} and all(n == named[0] for n in named), code
