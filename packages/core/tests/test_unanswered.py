"""A question whose last path did not finish is told that, never that its calculation
cannot be expressed (the first path's words of its own form)."""

import re
from datetime import date

import pytest
from test_query import FakeModel
from test_refusal_routing import Later, _members

from core.analysis.athena import QueryResult
from core.query.answer import answer
from core.query.asked_words import READER, asked
from core.query.engines import ReplayEngine
from core.query.path import Fallthrough, Path, PathAnswer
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
