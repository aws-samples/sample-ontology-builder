"""A writer's call that gave no SQL is said by how it ended (cut at its limit, refused by
the provider, called in no readable form, ended with no call), never all as "the model did
not write SQL": each has its own remedy, and what it spent is counted all the same. So is a
reading of the question (a QuerySpec) cut short: it is none, whole as its form may be."""

import sys
from datetime import date
from pathlib import Path as FilePath

import pytest
from botocore.exceptions import ConnectTimeoutError, ReadTimeoutError

from core.analysis.athena import QueryFailed, ScanStopped
from core.query.answer import answer
from core.query.asked_words import asked as asked_sentence
from core.query.context import ModelBusy, ModelTimeout, converse_within
from core.query.direct import answer_directly
from core.query.execution_trace import Trace, span, tracing
from core.query.path import Path, PathAnswer

sys.path.insert(0, str(FilePath(__file__).parent))
from test_query import SNAPSHOT, FakeModel, by_country, result_rows

TODAY = date(2026, 9, 30)
USAGE = {"inputTokens": 100, "outputTokens": 8000, "cacheReadInputTokens": 40}


class Ends(FakeModel):
    """A writer whose call ends as told: its blocks and stop reason."""

    def __init__(self, *responses):
        super().__init__({})
        self.responses = list(responses)

    def converse(self, **request):
        self.calls.append(request)
        content, stop = self.responses.pop(0)
        return {
            "output": {"message": {"role": "assistant", "content": content}},
            "stopReason": stop,
            "usage": USAGE,
        }


def call(**given):
    return {"toolUse": {"toolUseId": "t", "name": "record_sql", "input": given}}


def directly(model, run_sql=lambda *_: result_rows()):
    return answer_directly(
        "매출", SNAPSHOT, client=model, model_id="m", run_sql=run_sql, today=TODAY
    )


@pytest.mark.parametrize(
    ("content", "stop", "code"),
    [
        ([], "max_tokens", "direct.cut_off"),
        # Structured output cut in the middle comes back as the text it is.
        ([{"text": '{"answerable": true, "sql": "SELECT'}], "max_tokens", "direct.cut_off"),
        # A call cut in the middle can still hold its form, its SQL cut with it.
        ([call(answerable=True, sql="SELECT 1 FROM")], "max_tokens", "direct.cut_off"),
        ([], "refusal", "direct.refused"),
        ([], "content_filtered", "direct.refused"),
        ([], "guardrail_intervened", "direct.refused"),
        ([], "model_context_window_exceeded", "direct.context_full"),
        ([], "malformed_tool_use", "direct.malformed"),
        ([call(sql="SELECT 1")], "tool_use", "direct.malformed"),
        ([{"text": '{"answerable": tru'}], "end_turn", "direct.malformed"),
        ([{"text": "I would rather explain."}], "end_turn", "direct.no_call"),
        ([], "end_turn", "direct.no_call"),
    ],
)
def test_a_call_with_no_sql_says_how_it_ended(content, stop, code):
    trace = Trace({})
    with tracing(trace), span("path", path="direct"):
        got = directly(Ends((content, stop)))

    assert (got.status, got.failure_code) == ("failed", code)
    # Billed though it answered nothing.
    assert (got.tokens["input"], got.tokens["output"], got.tokens["cached"]) == (100, 8000, 40)
    path = next(s for s in trace.spans if s["kind"] == "path")
    assert path["unanswered"] == code.removeprefix("direct.")
    assert (path["stop"], path["output_tokens"]) == (stop, 8000)
    assert path["called"] is any("toolUse" in b for b in content)


def test_the_spend_of_a_call_before_it_is_counted_with_its_own():
    unknown = call(answerable=True, sql="SELECT count(*) FROM elsewhere.t")
    got = directly(Ends(([unknown], "tool_use"), ([], "max_tokens")))

    assert got.failure_code == "direct.cut_off"
    assert got.tokens["output"] == 16000


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (QueryFailed("SYNTAX_ERROR: line 1"), "direct.run_failed"),
        (ScanStopped("쿼리가 스캔 상한(20GB)을 넘어 멈췄습니다.", 7), "direct.scan_stopped"),
    ],
)
def test_sql_that_ran_and_failed_is_not_sql_never_written(error, code):
    def fails(*_):
        raise error

    table = SNAPSHOT.tables[0]
    sql = f'SELECT count(*) AS "n" FROM {table.database}.{table.name} ORDER BY 1'
    wrote = ([call(answerable=True, sql=sql)], "tool_use")
    got = directly(Ends(wrote, wrote), fails)

    assert (got.status, got.failure_code) == ("failed", code)
    assert got.sql


def test_sql_over_a_table_the_knowledge_does_not_hold_is_never_run():
    wrote = ([call(answerable=True, sql="SELECT count(*) FROM elsewhere.t")], "tool_use")
    got = directly(Ends(wrote, wrote), lambda *_: pytest.fail("ran"))

    assert got.failure_code == "direct.not_allowed"


class Raises(FakeModel):
    def __init__(self, error):
        super().__init__({})
        self.error = error

    def converse(self, **request):
        raise self.error


def test_an_answer_not_written_in_time_is_told_apart_from_a_busy_model():
    late = ReadTimeoutError(endpoint_url="https://bedrock-runtime")
    with pytest.raises(ModelTimeout) as raised:
        converse_within(Raises(late), "direct", system=[], messages=[])
    assert raised.value.code == "model.timeout"
    assert isinstance(raised.value, ModelBusy)  # whoever passes a busy model on, passes this

    unreached = ConnectTimeoutError(endpoint_url="https://bedrock-runtime")
    with pytest.raises(ModelBusy) as busy:
        converse_within(Raises(unreached), "direct", system=[], messages=[])
    assert busy.value.code == "model.busy"


def test_the_question_keeps_how_each_path_s_call_ended():
    def direct(question, snapshot, periods):
        return directly(Ends(([], "max_tokens")))

    late = ReadTimeoutError(endpoint_url="https://bedrock-runtime")
    got = answer(
        "매출",
        SNAPSHOT,
        client=Raises(late),
        model_id="m",
        run_sql=lambda *_: result_rows(),
        today=TODAY,
        later=[Path("direct", direct)],
    )

    assert [(f.engine, f.kind, f.code) for f in got.fallthrough] == [
        ("queryspec", "model.timeout", ""),
        ("direct", "failed", "direct.cut_off"),
    ]


def reading(**given):
    return {"toolUse": {"toolUseId": "t", "name": "record_query", "input": given}}


WHOLE = by_country().model_dump(mode="json")
# What was cut off was its figures: read, it would be a list of records of no table.
NO_FIGURES = {"answerable": True, "dimensions": WHOLE["dimensions"]}


NOT_READ = "모델이 질문을 해석하지 못했습니다."
CAUSE = {
    "intent.cut_off": "모델의 답이 출력 한도에서 잘렸습니다.",
    "intent.context_full": NOT_READ,
    "intent.refused": NOT_READ,
}


def asked(model, *later, **more):
    given = {"client": model, "model_id": "m", "run_sql": lambda *_: result_rows()}
    given |= {"today": TODAY, "later": [Path("direct", path) for path in later]}
    return answer("매출", SNAPSHOT, **given | more)


@pytest.mark.parametrize(
    ("content", "stop", "code"),
    [
        ([], "max_tokens", "intent.cut_off"),
        # Cut in the middle, a reading can still hold its form: it is read as none, for
        # nothing in it says what was to follow.
        ([reading(**WHOLE)], "max_tokens", "intent.cut_off"),
        ([reading(**NO_FIGURES)], "max_tokens", "intent.cut_off"),
        ([reading(answerable=True, measures="[{")], "max_tokens", "intent.cut_off"),
        ([reading(**WHOLE)], "model_context_window_exceeded", "intent.context_full"),
        ([], "refusal", "intent.refused"),
        ([reading(**WHOLE)], "guardrail_intervened", "intent.refused"),
    ],
)
def test_a_reading_cut_short_is_none_and_the_question_goes_to_the_next_path(content, stop, code):
    given = []

    def direct(question, snapshot, periods):
        given.append(question)
        return PathAnswer(status="answered", sql="SELECT 1", columns=["매출"], rows=[["7"]])

    model, trace = Ends((content, stop)), Trace({})
    with tracing(trace):
        got = asked(model, direct)

    assert (got.status, got.engine, got.rows) == ("answered", "direct", [["7"]])
    # Asked again under the same limit it would be cut again: one call, then the next path.
    assert len(model.calls) == 1 and given == ["매출"]
    assert [(f.engine, f.kind, f.reason) for f in got.fallthrough] == [
        ("queryspec", code, CAUSE[code])
    ]
    read = next(s for s in trace.spans if s["kind"] == "intent")
    assert read["unanswered"] == code.removeprefix("intent.")
    assert (read["stop"], read["output_tokens"]) == (stop, 8000)


def test_a_reading_cut_short_once_sent_back_is_none_too():
    # The first is out of shape, and sent back once; the second is cut.
    broken = ([reading(answerable=True, measures="[{")], "tool_use")
    model = Ends(broken, ([reading(**NO_FIGURES)], "max_tokens"))
    got = asked(model, lambda *_: PathAnswer(status="answered", sql="SELECT 1", rows=[["7"]]))

    assert (got.status, got.engine, len(model.calls)) == ("answered", "direct", 2)
    assert [f.kind for f in got.fallthrough] == ["intent.cut_off"]


@pytest.mark.parametrize("language", ["ko", "en", "ja"])
def test_cut_short_with_no_path_after_it_is_a_failure_in_the_reader_s_language(language):
    got = asked(Ends(([reading(**WHOLE)], "max_tokens")), response_language=language)

    assert (got.status, got.rows) == ("failed", [])
    assert got.message == asked_sentence("path_failed", options="", language=language)
    # Why it ended is the record's, not the reader's words.
    assert [f.kind for f in got.fallthrough] == ["intent.cut_off"]
