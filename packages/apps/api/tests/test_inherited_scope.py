"""A regional child keeps the customer scope picked for that branch, without a new call."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from application.questions.answer_scope import within_scope
from application.questions.question_store import (
    AnsweredScope,
    KnowledgeAdded,
    Question,
    TermAnswer,
)
from application.questions.scoped_sql import Billed
from core.knowledge.model import TermKnowledge, TermRef
from core.query.answer import Answer, _split
from core.query.asker import asked_as_person
from core.query.default_filter import with_default_filters
from core.query.default_reading import meanings
from core.query.firewall import EVERYTHING, DataScope
from core.query.outside_default import lifting, picks
from core.query.scope_choice import scope_choice
from core.query.service_choice import asked_by_person, person_words
from core.query.spec import Clarification, Option
from packages.core.tests.test_default_filter import DEVICES, OURS, devices, knowing

WHO = "I am userId-0764"
PARENT_TEXT = "B 서비스 단말(EU, US) 기록과 상태"
REGION_TEXTS = ["B 서비스 EU 기록 (EU 해시 목록 기준)", "B 서비스 US 기록 (US 해시 기준)"]


def question(id, text, **fields):
    return Question(
        id=id,
        project_id="inherit-project",
        conversation_id="inherit-conversation",
        question=text,
        asked_by="alice",
        asked_at=datetime(2026, 11, 1, tzinfo=UTC),
        person_words=f"{WHO}. {text}",
        asked_as=WHO,
        answered_within=AnsweredScope.of(EVERYTHING),
        **fields,
    )


def scope_question(known):
    default = next(t for t in known.terms if t.term == OURS)
    values = meanings(WHO, default, "고객사", "criteria")
    return Clarification(
        term=WHO,
        kind="choice",
        question="어느 고객사 범위인가요?",
        options=[
            Option(label="우리 회사", meaning=values["ours"]),
            Option(label="전체 고객사", meaning=values["all"]),
        ],
    )


@pytest.fixture
def branch(app, monkeypatch):
    runner = app.state.question_runner
    known = knowing()
    active = TermKnowledge(
        term="활성 항목만",
        meaning="활성 상태만 포함",
        refers=[TermRef(table=DEVICES, column="state", values=["ACTIVE"])],
        default_filter=True,
        source="test",
        added_by="tester",
        added_at=datetime(2026, 11, 1, tzinfo=UTC),
    )
    known = known.model_copy(
        update={"project_id": "inherit-project", "terms": [*known.terms, active]}
    )
    monkeypatch.setattr(runner, "snapshot", lambda *_: known)
    monkeypatch.setattr(runner, "relations", lambda *_: lambda relation: relation)
    monkeypatch.setattr(runner, "later", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(runner, "model_client", lambda: pytest.fail("unexpected model call"))

    def build(option=1, *, text=False):
        root = question(
            "root",
            "원장과 서비스 기록",
            status="split",
            parts=["bravo", "alpha"],
            answer=Answer(
                question="원장과 서비스 기록",
                status="split",
                knowledge_version=known.version,
                parts=[PARENT_TEXT, "A 서비스 단말 기록"],
            ),
        )
        bravo = question(
            "bravo",
            PARENT_TEXT,
            status="clarified",
            parent_id=root.id,
            answer=Answer(
                question=PARENT_TEXT,
                status="needs_clarification",
                knowledge_version=known.version,
                clarification=scope_question(known),
            ),
        )
        alpha = question("alpha", "A 서비스 단말 기록", status="running", parent_id=root.id)
        # A saved selection as one is still offered (a part splitting again): the
        # history this test reads, whatever runs its parts at once today.
        asked = _split(
            Answer(question=PARENT_TEXT, status="running", knowledge_version=known.version),
            REGION_TEXTS,
            True,
            part=True,
        )
        chosen = bravo.answer.clarification.options[option].meaning
        scoped = question(
            "scoped",
            PARENT_TEXT,
            status="clarified",
            answer=asked,
            term_answer=TermAnswer(
                question_id=bravo.id, **({"text": "전체 고객사"} if text else {"option": option})
            ),
            applied_answer=KnowledgeAdded(term=WHO, meaning=chosen),
        )
        selected = question(
            "selected",
            PARENT_TEXT,
            status="split",
            parts=["eu", "us"],
            term_answer=TermAnswer(
                question_id=scoped.id,
                selected_parts=[0, 1],
                scope_selection_id=asked.scope_selection.id,
            ),
            answer=Answer(
                question=PARENT_TEXT,
                status="split",
                parts=REGION_TEXTS,
                knowledge_version=known.version,
            ),
        )
        eu, us = [
            question(id, words, status="running", parent_id=selected.id)
            for id, words in zip(("eu", "us"), REGION_TEXTS, strict=True)
        ]
        turns = [root, bravo, alpha, scoped, selected, eu, us]
        for turn in turns:
            runner.questions.put(turn)
        return SimpleNamespace(
            runner=runner,
            known=known,
            turns=turns,
            root=root,
            bravo=bravo,
            alpha=alpha,
            scoped=scoped,
            selected=selected,
            eu=eu,
            us=us,
        )

    return build


def inherited(b, q, turns=None):
    return b.runner._inherited_terms(q, b.known, b.turns if turns is None else turns)


def reading(known, q):
    with asked_by_person(q.person_words), asked_as_person(q.asked_as):
        return picks(known, q.question)


@pytest.mark.parametrize("option, expected", [(0, "ours"), (1, "all")])
def test_regional_children_keep_the_parent_choice_without_changing_saved_texts(
    branch, option, expected
):
    b = branch(option)
    for child in (b.eu, b.us):
        known, answers = inherited(b, child)
        assert reading(known, child) == {OURS: expected}
        assert [t.term for t in answers] == [WHO]
        assert child.question == REGION_TEXTS[b.selected.parts.index(child.id)]
    assert not any(t.source.startswith("conversation:") for t in b.known.terms)
    assert b.selected.term_answer.selected_parts == [0, 1]


def test_a_choice_never_leaks_to_an_unselected_sibling_or_independent_question(branch):
    b = branch()
    for q in (b.alpha, question("unrelated", "다음 질문", status="running")):
        known, answers = inherited(b, q)
        assert answers == [] and reading(known, q) == {}


def test_an_old_free_text_choice_uses_its_saved_interpretation_without_a_model_call(branch):
    b = branch(text=True)
    known, answers = inherited(b, b.eu)
    assert reading(known, b.eu) == {OURS: "all"}
    assert [t.meaning for t in answers] == [b.scoped.applied_answer.meaning]


@pytest.mark.parametrize("broken", ["option", "saved_term"])
def test_corrupted_saved_replies_are_not_replayed(branch, broken):
    b = branch(text=broken == "saved_term")
    if broken == "option":
        b.scoped.term_answer.option = 99
    else:
        b.scoped.applied_answer.term = "another identity"
    known, answers = inherited(b, b.eu)
    assert answers == [] and reading(known, b.eu) == {}


def test_a_new_direct_reply_overrides_the_inherited_scope(branch):
    b = branch()
    b.eu.status = "clarified"
    b.eu.answer = Answer(
        question=b.eu.question,
        status="needs_clarification",
        knowledge_version=b.known.version,
        clarification=scope_question(b.known),
    )
    b.runner.questions.put(b.eu)
    latest = question(
        "latest",
        b.eu.question,
        status="running",
        term_answer=TermAnswer(question_id=b.eu.id, option=0),
    )
    known, prior = inherited(b, latest, [*b.turns, latest])
    assert reading(known, latest) == {OURS: "all"}
    known, direct, answers = b.runner._learn(latest, known, prior)
    assert reading(known, latest) == {OURS: "ours"}
    assert direct.meaning == scope_question(b.known).options[0].meaning
    assert answers[0].meaning.endswith(direct.meaning)


def test_explicit_current_company_words_take_precedence_over_the_inherited_all_scope(branch):
    b = branch()
    known, _ = inherited(b, b.eu)
    current = b.eu.model_copy(update={"question": "우리 회사의 B 서비스 EU 기록"})
    assert reading(known, current) == {}
    spec = with_default_filters(known, devices(), current.question)
    assert any(c.column == "customer_id" and c.value == "c-001" for c in spec.filters)


@pytest.mark.parametrize(
    "broken",
    [
        "owner",
        "conversation",
        "text",
        "child",
        "cycle",
        "missing",
        "withheld",
        "cancelled",
        "cancelling",
    ],
)
def test_inheritance_rejects_broken_or_protected_ancestry(branch, broken):
    b = branch()
    turns = list(b.turns)
    if broken == "owner":
        b.scoped.asked_by = "bob"
    elif broken == "conversation":
        b.scoped.conversation_id = "another"
    elif broken == "text":
        b.selected.answer.parts[0] = "a different query"
    elif broken == "child":
        b.selected.parts = ["another-child", "us"]
    elif broken == "cycle":
        b.root.parent_id = b.selected.id
    elif broken == "missing":
        turns.remove(b.scoped)
    elif broken == "cancelled":
        b.scoped.status = "cancelled"
    elif broken == "cancelling":
        b.scoped.cancel_requested = True
    else:
        narrowed = DataScope(tables=frozenset({DEVICES}))
        turns = [within_scope(q, narrowed, lambda relation: relation) for q in turns]
        assert any(q.withheld for q in turns)
    known, answers = inherited(b, b.eu, turns)
    assert answers == [] and reading(known, b.eu) == {}


@pytest.mark.parametrize("option, expected", [(0, "ours"), (1, "all")])
def test_child_runner_gives_the_saved_scope_to_planning_and_keeps_other_defaults(
    branch, monkeypatch, option, expected
):
    b = branch(option)
    planned = []

    def ask(_project, text, known, *_args, **kwargs):
        # Each answered word says what it was asked (computed_terms): its meaning here.
        assert kwargs["answered"] == [
            {"term": WHO, "meaning": b.scoped.applied_answer.meaning, "asked": "meaning"}
        ]
        assert reading(known, b.eu) == {OURS: expected}
        with lifting(known, text) as (prepared, _notes):
            spec = devices(asked_as=WHO)
            held = with_default_filters(prepared, spec, text)
            asked = scope_choice(prepared, held, spec, [text, person_words() or ""], question=text)
            assert asked is None
            assert any(c.column == "state" and c.value == "ACTIVE" for c in held.filters)
            assert any(c.column == "customer_id" for c in held.filters) == (expected == "ours")
        planned.append(text)
        return Answer(question=text, status="answered", knowledge_version=known.version)

    monkeypatch.setattr(b.runner, "ask", ask)
    found = b.runner._answered(
        b.eu, EVERYTHING, None, SimpleNamespace(requested=lambda: False), Billed()
    )
    assert found["status"] == "answered" and planned == [b.eu.question]
    assert found["applied_answer"] is None and found["knowledge_added"] is None
