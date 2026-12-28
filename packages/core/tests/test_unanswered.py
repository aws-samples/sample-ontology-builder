"""A question whose last path did not finish is told that, never that its calculation
cannot be expressed (the first path's words of its own form). And one whose first path failed
of itself, where the last read it over the data and refused it, is refused for that reason,
never said to have failed."""

import re
from datetime import date

import pytest
from botocore.exceptions import ClientError
from test_previous_answer import BEFORE
from test_previous_answer import Model as Editing
from test_previous_answer import snapshot as orders
from test_query import FakeModel
from test_refusal_routing import Later, _members

from core.analysis.athena import QueryFailed, QueryResult
from core.query import answer as answering
from core.query.answer import answer
from core.query.asked_words import READER, asked
from core.query.engines import ReplayEngine
from core.query.path import Fallthrough, Path, PathAnswer
from core.query.previous_answer import FOLLOWS_ELSEWHERE, following
from core.query.said import Said
from core.query.spec import QuerySpec
from core.query.unanswered import _ENDED, ended_words

SHAPE = QuerySpec(answerable=False, refused_for="shape", unsupported="a running maximum")
CANNOT_BE_SAID = "cannot be expressed yet"


def _asked(ontop: PathAnswer, direct: PathAnswer):
    token = READER.set("en")
    try:
        return answer(
            "The running maximum per member?",
            _members(json_profile=False),
            client=FakeModel({}),
            model_id="m",
            run_sql=lambda *a: QueryResult(["n"], [["1"]], 0),
            today=date(2026, 12, 23),
            engine=ReplayEngine(SHAPE),
            later=[Path("ontop", Later(ontop)), Path("direct", Later(direct))],
        )
    finally:
        READER.reset(token)


def _failed(code: str) -> PathAnswer:
    return PathAnswer(status="failed", message="its own words", failure_code=code)


REFUSED_FORM = PathAnswer(
    status="not_answerable", message="SPARQL has no running maximum.", refused_for="shape"
)


@pytest.mark.parametrize(
    ("code", "said"),
    [
        ("direct.cut_off", "length limit"),
        ("direct.context_full", "length limit"),
        ("context.too_large", "length limit"),
        ("model.timeout", "not finished in time"),
        ("model.busy", "too busy"),
        ("direct.no_call", "gave no SQL"),
        ("direct.malformed", "gave no SQL"),
        ("direct.refused", "gave no SQL"),
        ("direct.looks_spent", "gave no SQL"),
        ("direct.run_failed", "did not run"),
        ("direct.not_allowed", "did not run"),
        ("direct.scan_stopped", "the data it may read"),
        ("direct.premise_unmet", "could not be confirmed"),
    ],
)
def test_each_way_the_sql_path_ends_is_said_as_what_it_was(code, said):
    found = _asked(REFUSED_FORM, _failed(code))
    assert found.status == "not_answerable"
    assert said in found.message and CANNOT_BE_SAID not in found.message
    assert [f.code for f in found.fallthrough] == ["", "", code]


def test_what_the_data_lacks_is_said_before_what_did_not_finish():
    lacking = PathAnswer(
        status="not_answerable", message="No column holds a member's level.", refused_for="data"
    )
    assert _asked(lacking, _failed("direct.cut_off")).message == "No column holds a member's level."


def test_a_calculation_every_path_refused_is_still_one_that_cannot_be_expressed():
    assert _asked(REFUSED_FORM, REFUSED_FORM).message == "SPARQL has no running maximum."
    unsaid = PathAnswer(status="failed", message="", failure_code="sparql.repair_failed")
    assert CANNOT_BE_SAID in _asked(unsaid, _failed("")).message


def test_only_the_path_that_writes_sql_ends_the_question_so():
    assert (
        ended_words(Fallthrough(engine="ontop", kind="failed", reason="", code="model.timeout"))
        == ""
    )
    refused = Fallthrough(
        engine="direct", kind="not_answerable", reason="", code="direct.run_failed"
    )
    assert ended_words(refused) == ""


@pytest.mark.parametrize("key", sorted(set(_ENDED.values())))
def test_each_is_said_in_every_reader_s_language_with_no_code_in_it(key):
    words = {language: asked(key, options="", language=language) for language in ("ko", "en", "ja")}
    assert len(set(words.values())) == 3
    assert not any(re.search(r"\[|direct\.|model\.", said) for said in words.values())


# A question, and what the path that read the data says it lacks.
LACKING = {
    "ko": ("최상위 등급 회원은 몇 명인가요?", "회원의 등급을 적은 컬럼이 없습니다."),
    "en": ("How many members hold the top level?", "No column holds a member's level."),
    "ja": ("最上位ランクの会員は何人ですか?", "会員のランクを記録した列がありません。"),
}
COUNT = {
    "answerable": True,
    "reason": "Counts the members.",
    "measures": [{"table": "dw.members", "aggregation": "count", "label": "n"}],
}
OF_NO_COLUMN = {"filters": [{"table": "dw.members", "column": "level", "op": "=", "value": "a"}]}


class Ends(FakeModel):
    """A writer whose every call ends so: with these blocks for this reason, or an error."""

    def __init__(self, end):
        super().__init__({})
        self.end = end

    def converse(self, **request):
        self.calls.append(request)
        if isinstance(self.end, Exception):
            raise self.end
        content, stop = self.end
        said = {"message": {"role": "assistant", "content": content}}
        return {"output": said, "stopReason": stop, "usage": {}}


def _error(code: str, message: str = "") -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": message}}, "Converse")


def _one_row(*_a, **_k):
    return QueryResult(["n"], [["1"]], 0)


def _not_run(*_a, **_k):
    raise QueryFailed("SYNTAX_ERROR: line 1:8")


# Each way the first path fails of itself: its writer, what runs its SQL, how it is recorded.
OF_ITSELF = {
    "in words alone": (Ends(([{"text": "None is kept."}], "end_turn")), _one_row, "intent", ""),
    "cut short": (Ends(([], "max_tokens")), _one_row, "intent.cut_off", ""),
    "out of shape": (FakeModel({"measures": "[{"}), _one_row, "intent", ""),
    "busy": (Ends(_error("ThrottlingException")), _one_row, "model.busy", ""),
    "too long": (
        Ends(_error("ValidationException", "Input is too long for requested model.")),
        _one_row,
        "context.too_large",
        "",
    ),
    "not compiled": (FakeModel(COUNT | OF_NO_COLUMN), _one_row, "compile", "column.unknown"),
    "not run": (FakeModel(COUNT), _not_run, "run", ""),
}


def _told(language, model, run_sql, *later, narrow=False, **more):
    return answer(
        LACKING[language][0],
        _members(json_profile=narrow),
        client=model,
        model_id="m",
        run_sql=run_sql,
        today=date(2026, 12, 23),
        later=[Path(e, Later(p)) for e, p in zip(("ontop", "direct"), later, strict=False)],
        **more,
    )


def _refused(language: str, **more) -> PathAnswer:
    said = {"message": LACKING[language][1], "refused_for": "data", "lacks": ["level"]} | more
    return PathAnswer(status="not_answerable", **said)


def _is_refused(found, words: str) -> bool:
    """Refused in these words, with nothing the first path wrote beside them."""
    beside = (found.refusal, found.sql, found.sql_pretty, found.reason_shown, found.notes)
    return (found.status, found.message) == ("not_answerable", words) and not any(beside)


@pytest.mark.parametrize("language", ["ko", "en", "ja"])
@pytest.mark.parametrize("how", list(OF_ITSELF))
def test_what_the_last_path_refused_is_refused_though_the_first_failed_of_itself(how, language):
    # An error to ask again hid what two paths had found: that the data keeps no such thing.
    model, run_sql, kind, code = OF_ITSELF[how]
    unread = PathAnswer(status="failed", message="its own words", failure_code="ontop.error")
    for before in (_refused(language, message="Not in the graph."), unread):
        found = _told(language, model, run_sql, before, _refused(language, tokens={"written": 7}))
        assert _is_refused(found, LACKING[language][1]), found
        # Why each path ended is kept as it was, and what each spent.
        first = found.fallthrough[0]
        assert (first.engine, first.kind, first.code) == ("queryspec", kind, code)
        assert [f.engine for f in found.fallthrough] == ["queryspec", "ontop", "direct"]
        assert found.tokens["written"] == 7 and "direct" in found.elapsed_ms
    # Answered by the last, the question is answered.
    rows = PathAnswer(status="answered", sql="SELECT 1 AS n", columns=["n"], rows=[["1"]])
    assert _told(language, model, run_sql, unread, rows).status == "answered"


@pytest.mark.parametrize("language", ["ko", "en", "ja"])
def test_so_is_one_whose_first_path_crashed(monkeypatch, language):
    def crashed(*_a, **_k):
        raise RuntimeError("its own")

    for where, name, ended in (
        (answering.plan_compiler, "compile_plan", ("compile", "plan.crash")),
        (answering, "_spec_path", ("crash", "")),
    ):
        with monkeypatch.context() as patched:
            patched.setattr(where, name, crashed)
            found = _told(language, FakeModel(COUNT), _one_row, _refused(language))
        assert _is_refused(found, LACKING[language][1]), found
        assert (found.fallthrough[0].kind, found.fallthrough[0].code) == ended


@pytest.mark.parametrize("language", ["ko", "en", "ja"])
def test_so_is_a_follow_up_the_path_that_wrote_the_answer_before_refused(language):
    question, words = LACKING[language]
    with following(BEFORE):
        found = answer(
            question,
            orders(),
            client=Editing({"answerable": False, "edits_previous": True}),
            model_id="m",
            run_sql=_one_row,
            today=date(2026, 12, 23),
            later=[Path("direct", Later(_refused(language)))],
        )
    assert _is_refused(found, words), found
    assert found.fallthrough[0].kind == FOLLOWS_ELSEWHERE


@pytest.mark.parametrize("language", ["ko", "en", "ja"])
@pytest.mark.parametrize(
    "last",
    [
        # Refused by the product, of what the path wrote; or of its query language alone.
        {"failure_code": "result.time_axis_unproved"},
        {"refused_for": "shape"},
        # It did not finish, or said nothing.
        {"status": "failed", "failure_code": "direct.cut_off"},
        {"status": "failed"},
        {"message": " "},
    ],
)
def test_where_the_last_path_did_not_refuse_it_for_the_data_the_failure_is_said(last, language):
    model, run_sql, *_ = OF_ITSELF["in words alone"]
    ended = PathAnswer(**(_refused(language).model_dump() | last))
    found = _told(language, model, run_sql, _refused(language), ended)
    assert found.status == "failed"
    assert found.message == asked("path_failed", options="", language=language)
    # So is one the last path was not asked in time, and one with no path after the first.
    for later, more in (((_refused(language),) * 2, {"start_by": 0.0}), ((), {})):
        found = _told(language, model, run_sql, *later, **more)
        assert found.status == "failed"
        assert found.message == asked("path_failed", options="", language=language)


@pytest.mark.parametrize("language", ["ko", "en", "ja"])
def test_a_first_path_that_refused_it_too_is_said_in_its_own_words(language):
    # Refused over less than a later path reads, it went on, and the last found no more.
    words = LACKING[language][1]
    own = {"answerable": False, "reason": words, "refused_for": "data", "lacks": ["x.level"]}
    ended = _refused(language, message="Not there either.")
    found = _told(language, FakeModel(own), _one_row, ended, narrow=True)
    assert (found.status, found.message) == ("not_answerable", words)
    assert [f.kind for f in found.fallthrough] == ["not_answerable", "not_answerable"]


NEWEST = {
    "ko": "데이터는 2020-01-31까지만 있습니다.",
    "en": "The data ends on 2020-01-31.",
    "ja": "データは2020-01-31までです。",
}


@pytest.mark.parametrize("language", ["ko", "en", "ja"])
def test_a_day_the_last_path_takes_for_the_data_s_newest_is_held_to_the_measured(language):
    words = LACKING[language][1]
    ends = Said(kind="data_end", value="2020-01-31", quote=NEWEST[language])
    model, run_sql, *_ = OF_ITSELF["in words alone"]
    ended = _refused(language, message=f"{words} {NEWEST[language]}", said=[ends])
    assert _is_refused(_told(language, model, run_sql, ended), words)
