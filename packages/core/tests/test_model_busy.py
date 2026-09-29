"""A model too busy to answer (throttled, unavailable, timed out, after the client's own
retries) is the path's refusal by its code (model.busy), recorded as a fall-through the
next path may pass; a question every path found it busy for fails saying so in Korean,
never with the raw AWS error. The question path's client waits a bounded time for each
call and retries adaptively."""

import sys
from datetime import date
from pathlib import Path as FilePath

import pytest
from botocore.exceptions import ClientError, ReadTimeoutError

from knoria_core import bedrock
from knoria_core.query.answer import answer
from knoria_core.query.context import ModelBusy, converse_within
from knoria_core.query.path import Path, PathAnswer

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
        ReadTimeoutError(endpoint_url="https://bedrock-runtime"),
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
    assert config.retries == {"mode": "adaptive", "max_attempts": 3}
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
