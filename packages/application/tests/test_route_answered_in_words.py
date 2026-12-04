"""A relationship asked back and answered in the person's own words, then refused by the
QuerySpec as a route it cannot write (path.invalid, path.ambiguous), is read by the model's
SQL alone with those words told (BIRD-Interact full1: "use the first option" ended "the
relationship specified is not valid"). A route picked from the options, or a refusal of
anything else, ends as before.

Synthetic tables only."""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from application.analysis.analysis import Stop
from application.artifacts import InMemoryArtifactStore
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository
from application.projects.source_store import InMemorySourceRepository
from application.questions.question_runner import QuestionRunner
from application.questions.question_store import InMemoryQuestionRepository, Question, TermAnswer
from application.questions.scoped_sql import Billed
from core.knowledge.model import TermKnowledge
from core.query.answer import Answer, Refusal
from core.query.firewall import EVERYTHING
from core.query.spec import Clarification, JoinPathChoice, Option

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_query_semantics import column, snapshot, table

QUESTION = "Count the parcels per depot region."
WORDS = "Use the first one: parcel to its route, then the route's depot."
KNOWN = snapshot(
    [
        table("dw.parcels", [column("parcel_id", "string", "identifier")]),
        table("dw.depots", [column("depot_id", "string", "identifier")]),
    ]
)
ROUTES = Clarification(
    kind="choice",
    term="depot region",
    question="Which relationship should be used for 'depot region'?",
    options=[
        Option(
            label=f"route {via}",
            join_path=JoinPathChoice(
                start="dw.parcels",
                table="dw.depots",
                field="dimensions.0",
                via=[via],
                signature=via,
            ),
        )
        for via in ("by_route", "by_sender")
    ],
)


def _refused(code: str) -> Answer:
    return Answer(
        question=QUESTION,
        status="not_answerable",
        message="The relationship specified is not valid.",
        refusal=Refusal(code=code, params={}),
        knowledge_version=KNOWN.version,
        tokens={"input": 3},
    )


ANSWERED = Answer(
    question=QUESTION,
    status="answered",
    engine="direct",
    sql="SELECT 1 AS n",
    columns=["n"],
    rows=[["1"]],
    knowledge_version=KNOWN.version,
    tokens={"input": 2},
)


def _run(monkeypatch, reply: TermAnswer, first: Answer, after_aside: Answer):
    now = datetime.now(UTC)
    before = Question(
        id="first",
        project_id="p",
        conversation_id="c",
        question=QUESTION,
        asked_by="member",
        asked_at=now,
        status="clarified",
        answer=Answer(
            question=QUESTION,
            status="needs_clarification",
            clarification=ROUTES,
            message=ROUTES.question,
            knowledge_version=KNOWN.version,
        ),
    )
    current = Question(
        id="reply",
        project_id="p",
        conversation_id="c",
        question=QUESTION,
        asked_by="member",
        asked_at=now + timedelta(seconds=1),
        status="running",
        term_answer=reply,
        response_language="en",
    )
    store = InMemoryQuestionRepository()
    store.put(before)
    store.put(current)
    runner = QuestionRunner(
        store,
        InMemoryKnowledgeRepository(),
        InMemoryArtifactStore(),
        InMemorySourceRepository(),
        "unused",
        model_client=lambda: None,
        query_factory=lambda *_: None,
        translate=lambda *_: {"sql": "SELECT 1"},
        direct=True,
    )
    term = TermKnowledge(
        term=ROUTES.term,
        meaning=reply.text or "route",
        source="conversation:c",
        added_by="member",
        added_at=now,
    )
    monkeypatch.setattr(runner, "snapshot", lambda *_: KNOWN)
    monkeypatch.setattr(runner, "relations", lambda *_: lambda name: name)
    monkeypatch.setattr(runner, "_learn", lambda _q, shot, _a: (shot, term, [term]))
    monkeypatch.setattr("application.questions.join_selection.selected_spec", lambda *_: None)
    calls = []

    def execute(_project, _text, _snapshot, *_args, **options):
        calls.append(options)
        return after_aside if options.get("spec_aside") else first

    monkeypatch.setattr(runner, "ask", execute)
    result = runner._answered(
        current, EVERYTHING, None, Stop("p", current.id, lambda: False), Billed()
    )
    return result, calls


@pytest.mark.parametrize("code", ["path.invalid", "path.ambiguous"])
def test_a_route_told_in_words_the_spec_cannot_write_is_read_by_the_model_s_sql(monkeypatch, code):
    reply = TermAnswer(question_id="first", text=WORDS)
    result, calls = _run(monkeypatch, reply, _refused(code), ANSWERED)
    assert [bool(c.get("spec_aside")) for c in calls] == [False, True]
    assert [p.engine for p in calls[1]["later"]] == ["direct"]
    assert result["status"] == "answered" and result["answer"].engine == "direct"
    assert result["answer"].tokens == {"input": 5}


def test_its_refusal_stands_when_the_model_s_sql_does_not_answer_either(monkeypatch):
    reply = TermAnswer(question_id="first", text=WORDS)
    result, calls = _run(monkeypatch, reply, _refused("path.invalid"), _refused("path.invalid"))
    assert len(calls) == 2
    assert result["status"] == "not_answerable"
    assert result["answer"].refusal.code == "path.invalid"


@pytest.mark.parametrize(
    "reply, code",
    [
        # A route picked from the options is the spec's own, replayed as chosen.
        (TermAnswer(question_id="first", option=0), "path.invalid"),
        # A refusal of anything but the route is the QuerySpec's answer as ever.
        (TermAnswer(question_id="first", text=WORDS), "column.unknown"),
    ],
)
def test_a_picked_route_or_another_refusal_ends_as_before(monkeypatch, reply, code):
    result, calls = _run(monkeypatch, reply, _refused(code), ANSWERED)
    assert len(calls) == 1
    assert result["status"] == "not_answerable"
