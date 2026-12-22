"""A question its linked tables did not answer, where the later paths are asked for less
(settings.lean_paths, core/query/lean.py): asked of every path again only when one of them
lacked a table; where the computation is what none could say, of the QuerySpec alone, in
case a wider table says it simply. Off, every path is asked again, as before."""

import sys
from pathlib import Path

import pytest

import application.questions.question_runner as running
from application.settings import Settings
from core.query import linking
from core.query.answer import Answer
from core.query.path import Fallthrough, PathAnswer
from core.query.path import Path as AnswerPath
from core.query.read import Read, ReadTable

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
sys.path.insert(0, str(Path(__file__).parent))
from test_query import SNAPSHOT
from test_spend_on_any_exit import world

FIRST = SNAPSHOT.tables[0].id
EVERY = [t.id for t in SNAPSHOT.tables]
LATER = [AnswerPath("ontop", lambda *_: PathAnswer(status="failed"))]
TOKENS = {"input": 10}

SHAPE = {"engine": "queryspec", "kind": "shape"}
NOT_SPARQL = {"engine": "ontop", "kind": "not_answerable", "refused_for": "shape"}
DID_NOT_RUN = {"engine": "direct", "kind": "failed", "code": "direct.run_failed"}
LACKING = {"engine": "direct", "kind": "not_answerable", "refused_for": "data"}


def refused(*failures):
    return Answer(
        question="q",
        status="not_answerable",
        message="계산할 수 없음",
        knowledge_version=1,
        tokens=TOKENS,
        fallthrough=[Fallthrough(reason="", **f) for f in failures],
    )


def answered(*tables):
    return Answer(
        question="q",
        status="answered",
        engine="queryspec",
        sql="SELECT 1",
        knowledge_version=1,
        tokens=TOKENS,
        read=Read(knowledge_version=1, tables=[ReadTable(id=t, label=t) for t in tables]),
    )


def asking(monkeypatch, *answers, lean=True, wider=EVERY, spec_aside=False, **fields):
    """The answer of a runner whose first linking picks one table and its next `wider`,
    each attempt answered by `answers` in turn: with what each attempt was asked of."""
    runner, *_ = world(lambda *_a, **_k: None)
    runner.select_always, runner.lean_paths = True, lean
    for name, value in fields.items():
        setattr(runner, name, value)
    links, asked, given = [], [], iter(answers)

    def link(text, known, *_a, **_k):
        links.append([FIRST] if not links else wider)
        return linking.Linked(frozenset(links[-1]), linking.tier0(known), 8, question=text)

    def answer(_text, known, **options):
        paths = ["queryspec", *(p.engine for p in options["later"])]
        asked.append((paths, sorted(known._linked.tables), options["lean"]))
        return next(given)

    monkeypatch.setattr(linking, "link", link)
    monkeypatch.setattr(running, "answer", answer)
    return runner.ask("p", "q", SNAPSHOT, later=LATER, spec_aside=spec_aside), asked


ALL_PATHS = ["queryspec", "ontop"]
HARD = refused(SHAPE, NOT_SPARQL, DID_NOT_RUN)


def test_a_simpler_way_a_wider_table_gives_is_the_queryspecs_alone_to_say(monkeypatch):
    got, asked = asking(monkeypatch, HARD, answered(FIRST, EVERY[1]))
    assert got.status == "answered"
    assert [paths for paths, *_ in asked] == [ALL_PATHS, ["queryspec"]]
    assert asked[1][1] == sorted(EVERY)
    assert got.tokens["input"] == 20  # both attempts, as every question's


@pytest.mark.parametrize(
    "again",
    [
        refused(SHAPE),
        # Read over what it was shown before, where it said it could not say it.
        answered(FIRST),
        # A question back, of a computation it said it could not say.
        Answer(question="q", status="needs_clarification", knowledge_version=1, tokens=TOKENS),
    ],
)
def test_with_none_the_first_answer_stands_and_says_it_was_looked_for(monkeypatch, again):
    got, asked = asking(monkeypatch, HARD, again)
    assert (got.status, got.message, len(asked)) == ("not_answerable", "계산할 수 없음", 2)
    assert [f.engine for f in got.fallthrough] == ["queryspec", "ontop", "direct", "linking"]
    last = got.fallthrough[-1]
    assert last.kind == "linking.no_simpler_way" and f"{len(EVERY)} tables" in last.reason
    assert got.tokens["input"] == 20


def test_a_spec_that_never_said_it_could_not_is_taken_as_it_answers(monkeypatch):
    malformed = {"engine": "queryspec", "kind": "intent"}
    first = refused(malformed, NOT_SPARQL, DID_NOT_RUN)
    got, _ = asking(monkeypatch, first, answered(FIRST))
    assert got.status == "answered"


def test_the_same_tables_are_not_asked_again(monkeypatch):
    got, asked = asking(monkeypatch, HARD, wider=[FIRST])
    assert len(asked) == 1 and got.fallthrough == HARD.fallthrough


def test_a_table_missing_has_every_path_asked_again(monkeypatch):
    first = refused(SHAPE, NOT_SPARQL, LACKING)
    got, asked = asking(monkeypatch, first, answered(EVERY[1]))
    assert got.status == "answered"
    assert [paths for paths, *_ in asked] == [ALL_PATHS, ALL_PATHS]


@pytest.mark.parametrize(
    ("again", "kind"),
    [
        (refused(SHAPE, LACKING), "linking.miss"),
        (
            refused(SHAPE, {"engine": "queryspec", "kind": "compile", "code": "column.unknown"}),
            "linking.miss",
        ),
        # The tables were there: its SQL did not run, no SQL was written, or none could say it.
        (refused(SHAPE, NOT_SPARQL, DID_NOT_RUN), "linking.retry_failed"),
        (
            refused(
                SHAPE, {"engine": "direct", "kind": "failed", "code": "direct.unwritten_length"}
            ),
            "linking.retry_failed",
        ),
    ],
)
def test_a_retry_says_data_is_missing_only_when_a_path_said_so(monkeypatch, again, kind):
    got, asked = asking(monkeypatch, refused(SHAPE, NOT_SPARQL, LACKING), again)
    assert len(asked) == 2 and got.fallthrough[-1].kind == kind


def test_a_writer_that_could_open_every_table_ends_the_question(monkeypatch):
    first = refused(SHAPE, NOT_SPARQL, LACKING)
    got, asked = asking(monkeypatch, first, explore=running.Limits())
    assert len(asked) == 1 and got.message == "계산할 수 없음"


def test_a_question_the_queryspec_is_not_asked_is_not_asked_again_of_it(monkeypatch):
    aside = refused({"engine": "queryspec", "kind": "spec.aside"}, NOT_SPARQL, DID_NOT_RUN)
    got, asked = asking(monkeypatch, aside, spec_aside=True)
    assert len(asked) == 1 and got.fallthrough == aside.fallthrough


def test_off_every_path_is_asked_again_as_before(monkeypatch):
    got, asked = asking(monkeypatch, HARD, refused(SHAPE), lean=False)
    assert [(paths, lean) for paths, _, lean in asked] == [(ALL_PATHS, False)] * 2
    # Its tables were enough, the calculation was not said: the retry failed, nothing missed.
    assert got.fallthrough[-1].kind == "linking.retry_failed"


def test_it_is_off_unless_the_deployment_turns_it_on(monkeypatch):
    monkeypatch.delenv("KNORIA_LEAN_PATHS", raising=False)
    assert Settings(auth_mode="dev").lean_paths is False
    monkeypatch.setenv("KNORIA_LEAN_PATHS", "1")
    assert Settings(auth_mode="dev").lean_paths is True
