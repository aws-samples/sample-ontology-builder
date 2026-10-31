"""A native who-scope choice applies to later lookups of the same exact default."""

import asyncio
import sys
from pathlib import Path

import pytest

from core.analysis.athena import QueryResult
from core.knowledge.edit import TermAdd, apply_change
from core.knowledge.model import TermRef
from core.query.answer import answer
from core.query.asker import asked_as_person
from core.query.default_filter import with_default_filters
from core.query.default_reading import applied, meanings
from core.query.engines import ReplayEngine
from core.query.outside_default import Outside, asks, lifting, selections
from core.query.scope_choice import picked, scope_choice
from core.query.service_choice import asked_by_person
from core.query.spec import Clarification, Condition, Dimension, Option, QuerySpec
from core.query.terms import term_from_option

sys.path.insert(0, str(Path(__file__).parent))
from test_default_filter import DEVICES, ROWS, TICKETS, T, knowing, ours
from test_query_semantics import _ran, loaded

ACTOR = "reader-001"
AS = f"I am {ACTOR}"


def prepared(kind):
    known = knowing()
    tickets = known.table(TICKETS)
    tickets.columns = [
        column.model_copy(update={"name": "owner_id", "label": "소유"})
        if column.name == "customer_id"
        else column
        for column in tickets.columns
    ]
    term = ours(
        refers=[
            TermRef(table=DEVICES, column="customer_id", values=["c-001"]),
            TermRef(table=TICKETS, column="owner_id", values=["c-001"]),
        ]
    )
    known.terms = [term]
    table, column, lookup = (
        (DEVICES, "device_id", "device-") if kind == "고객사" else (TICKETS, "ticket_id", "ticket-")
    )
    question = f"식별자가 {lookup}로 시작하는 기록의 상태를 보여줘."
    spec = QuerySpec(
        answerable=True,
        asked_as=AS,
        dimensions=[Dimension(table=table, column=column, label="Record")],
        filters=[Condition(table=table, column=column, op="like", value=lookup + "%")],
    )
    meaning = meanings(AS, term, kind, "criteria")["ours"]
    clarification = Clarification(
        kind="choice",
        term=AS,
        question="Whose records?",
        options=[Option(label="Own", meaning=meaning)],
    )
    taught = term_from_option(
        clarification, clarification.options[0], source="conversation:scope", added_by="reader"
    )
    known = apply_change(known, TermAdd(term=taught))
    held = with_default_filters(known, spec, question)
    ref = next(ref for ref in term.refers if ref.table == table)
    return known, term, ref, spec, held, question


def accept(known, held, spec, question, *, remember=True):
    return scope_choice(
        known,
        held,
        spec,
        [question, AS + ". " + question],
        None,
        question,
        remember=remember,
    )


@pytest.mark.parametrize("kind", ["고객사", "소유"])
def test_approved_identity_scope_is_not_reasked_for_a_lookup_of_the_same_reference(kind):
    known, term, ref, spec, held, question = prepared(kind)
    outside = Outside(term, ref, kind, "different-lookup-token", lambda: 10)
    with asked_as_person(ACTOR), asked_by_person(AS + ". " + question), lifting(known, question):
        assert (
            selections(known, question) == {}
        )  # Mixed customer/owner defaults cannot globally bridge.
        assert picked(known, held) == "ours"
        assert asks(known, outside, question)
        assert accept(known, held, spec, question, remember=False) is None
        assert applied().approved == () and asks(known, outside, question)
        assert accept(known, held, spec, question) is None
        assert not asks(known, outside, question)
    assert applied() is None


@pytest.mark.parametrize(
    "difference", ["reference", "kind", "values", "term", "actor", "question", "version"]
)
def test_acknowledgement_never_crosses_its_exact_default_actor_or_execution(difference):
    known, term, ref, spec, held, question = prepared("고객사")
    with asked_as_person(ACTOR), asked_by_person(AS + ". " + question), lifting(known, question):
        accept(known, held, spec, question)
        if difference == "reference":
            ref = term.refers[1]
        elif difference == "values":
            ref = ref.model_copy(update={"values": ["different-customer"]})
        elif difference == "term":
            term = term.model_copy(update={"term": "Other default"})
        elif difference == "question":
            question += " This is another requested question."
        elif difference == "version":
            known = known.model_copy(update={"version": known.version + 1})
        kind = "소유" if difference == "kind" else "고객사"
        outside = Outside(term, ref, kind, "lookup", lambda: 10)
        with asked_as_person("other-reader-002" if difference == "actor" else ACTOR):
            assert asks(known, outside, question)
    with asked_as_person(ACTOR), lifting(known, question):
        assert asks(known, outside, question)


def test_unmatched_or_edited_native_choice_does_not_create_an_acknowledgement():
    known, term, ref, spec, held, question = prepared("고객사")
    known.terms[-1].meaning += " and every other owner"
    with asked_as_person(ACTOR), asked_by_person(AS + ". " + question), lifting(known, question):
        assert accept(known, held, spec, question) is not None
        assert applied().approved == ()
        assert asks(known, Outside(term, ref, "고객사", "lookup", lambda: 10), question)


def test_a_copied_task_context_cannot_mutate_its_parents_approvals():
    known, term, ref, spec, held, question = prepared("고객사")
    outside = Outside(term, ref, "고객사", "lookup", lambda: 10)

    async def child():
        accept(known, held, spec, question)
        return not asks(known, outside, question)

    async def run():
        with (
            asked_as_person(ACTOR),
            asked_by_person(AS + ". " + question),
            lifting(known, question),
        ):
            assert await asyncio.create_task(child())
            assert applied().approved == ()
            assert asks(known, outside, question)

    asyncio.run(run())


@pytest.mark.parametrize("kind", ["고객사", "소유"])
def test_complete_answer_executes_approved_rows_without_a_second_scope_question(kind):
    known, _term, _ref, spec, _held, question = prepared(kind)
    rows = {**ROWS}
    rows[DEVICES] = [("device-" + row[0], *row[1:]) for row in ROWS[DEVICES]]
    rows[TICKETS] = [("ticket-" + row[0], *row[1:]) for row in ROWS[TICKETS]]
    db = loaded(known, rows)
    calls = []

    def sql(_table, text, *_checked, **_limits):
        calls.append(text)
        found = [
            [str(value) if value is not None else None for value in row] for row in _ran(db, text)
        ]
        return QueryResult(["Record"], found, 0)

    try:
        with asked_as_person(ACTOR), asked_by_person(AS + ". " + question):
            result = answer(
                question,
                known,
                engine=ReplayEngine(spec),
                client=None,
                model_id="fake",
                run_sql=sql,
                today=T,
                fresh=lambda snapshot: snapshot,
            )
        assert result.status == "answered", result.message
        assert len(result.rows) == (3 if kind == "고객사" else 2)
        assert len(calls) == 1
        assert "c-001" in calls[0]
        assert result.clarification is None
    finally:
        db.close()
