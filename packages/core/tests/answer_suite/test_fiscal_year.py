"""A fiscal year the writer read by a convention it knows is read again, then asked back;
never answered on its guessed days (fiscal_year.py)."""

import json
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime

from core.knowledge.model import TermKnowledge
from core.query.period_calendar import calendar_guessed
from core.query.spec import Period

from .builders import knowledge
from .fiscal_year import BY_COLUMN, DAYS, FISCAL_YEAR, GUESSED, QUOTE, SALES, TOTAL
from .runner import run_answer, same_table


class Sequence:
    """A scripted model giving each reading in turn, the last one again after."""

    def __init__(self, *readings):
        self.payloads = [r.spec.model_dump(mode="json") for r in readings]
        self.requests: list[dict] = []

    @property
    def calls(self):
        return len(self.requests)

    def converse(self, **request):
        self.requests.append(request)
        payload = self.payloads[min(len(self.requests), len(self.payloads)) - 1]
        return {
            "output": {"message": {"content": [{"toolUse": {"input": deepcopy(payload)}}]}},
            "usage": {"inputTokens": 0, "outputTokens": 0},
        }


def asked(snapshot, model, world, **options):
    found, executed, _ = run_answer(
        FISCAL_YEAR, world, None, model=model, snapshot=snapshot, **options
    )
    return found, executed


EDGES = FISCAL_YEAR.worlds[1]


def test_a_guessed_fiscal_year_is_read_again_and_answered_from_the_date_table():
    model = Sequence(GUESSED, BY_COLUMN)
    found, executed = asked(FISCAL_YEAR.snapshot, model, EDGES)
    assert found.status == "answered", found.message
    assert same_table(found.rows, EDGES.expected, FISCAL_YEAR.columns)
    assert model.calls == 2 and len(executed) >= 1
    assert "answer.retried_calendar" in [n.code for n in found.notes]
    # The writer is told which column defines the period, and to ask back without one.
    sent = json.dumps(model.requests[1]["messages"], ensure_ascii=False)
    assert "회계 연도" in sent and "clarify" in sent


def test_a_fiscal_year_guessed_twice_is_asked_back_never_run():
    found, executed = asked(FISCAL_YEAR.snapshot, Sequence(GUESSED), EDGES)
    assert found.status == "needs_clarification" and executed == []
    assert found.clarification is not None and found.clarification.term == QUOTE
    assert not found.rows


def test_a_fiscal_year_the_figure_cannot_reach_is_asked_back_naming_where_it_is():
    """The live shape: the sales table did not join the date table."""
    unjoined = knowledge([SALES, DAYS], [TOTAL])
    found, executed = asked(unjoined, Sequence(GUESSED), EDGES)
    assert found.status == "needs_clarification" and executed == []
    question = found.clarification.question
    assert QUOTE in question and "회계 연도" in question and "이어져 있지 않" in question


def test_the_days_the_person_said_are_answered_as_said():
    """Asked back and answered: their days are the person's, never asked again."""
    said = GUESSED.spec.model_copy(
        update={
            "period": Period(
                start=EDGES.rows[SALES.id][2][1], end=EDGES.rows[SALES.id][5][1], quote=QUOTE
            )
        }
    )
    model = Sequence(type(GUESSED)("said", said))
    found, _ = asked(
        FISCAL_YEAR.snapshot,
        model,
        EDGES,
        answered=[{"term": QUOTE, "meaning": "4월 1일에 시작해 3월 31일에 끝나는 해"}],
    )
    assert found.status == "answered" and model.calls == 1
    assert same_table(found.rows, EDGES.expected, FISCAL_YEAR.columns)


def test_a_civil_year_or_a_used_term_is_not_a_guessed_calendar():
    civil = GUESSED.spec.model_copy(
        update={
            "period": Period(start="2013-01-01", end="2013-12-31", quote="2013년"),
            "assumed_terms": [],
        }
    )
    assert calendar_guessed(FISCAL_YEAR.snapshot, civil) is None
    termed = GUESSED.spec.model_copy(update={"used_terms": ["회계연도"], "assumed_terms": []})
    assert calendar_guessed(_with_term("회계연도"), termed) is None
    # By a synonym the term holds, too.
    assert calendar_guessed(_with_term("회계 기간", "회계연도"), termed) is None
    # The writer's kind alone, with no assumed term pointing anywhere, is still a fiscal
    # year; its words are never read for it (2026-12-03, hardcoding audit A29).
    bare = GUESSED.spec.model_copy(update={"assumed_terms": []})
    assert calendar_guessed(FISCAL_YEAR.snapshot, bare)
    civil_read = bare.model_copy(
        update={"period": bare.period.model_copy(update={"calendar": "civil"})}
    )
    assert calendar_guessed(FISCAL_YEAR.snapshot, civil_read) is None
    # A reading through a column it does read is that column's.
    assert calendar_guessed(FISCAL_YEAR.snapshot, BY_COLUMN.spec) is None


def test_the_column_reading_is_answered_at_once():
    found, _, calls = run_answer(FISCAL_YEAR, EDGES, BY_COLUMN)
    assert found.status == "answered" and calls == 1


def _with_term(name: str, *synonyms: str):
    """The fiscal-year knowledge with a project term of that name defining the year."""
    term = TermKnowledge(
        term=name,
        meaning="4월 1일에 시작해 3월 31일에 끝나는 해",
        synonyms=list(synonyms),
        source="test",
        added_by="test",
        added_at=datetime(2026, 10, 1, tzinfo=UTC),
    )
    return FISCAL_YEAR.snapshot.model_copy(update={"terms": [term]})


def test_a_used_term_the_knowledge_does_not_hold_defines_no_period():
    """Listing "회계연도" as used, with no such term, never answers the guessed days (7 for
    60) at once: it is read again, then asked back, never run."""
    claimed = GUESSED.spec.model_copy(update={"used_terms": ["회계연도"], "assumed_terms": []})
    assert calendar_guessed(FISCAL_YEAR.snapshot, claimed)
    found, executed = asked(
        FISCAL_YEAR.snapshot, Sequence(type(GUESSED)("claimed", claimed)), EDGES
    )
    assert found.status == "needs_clarification" and executed == []


def test_days_the_question_writes_whole_define_the_fiscal_year():
    """The person wrote the days; quoting them with the year's words asked back what
    they had said."""
    question = "회계연도 2013년(2013-04-01~2014-03-31) 매출은?"
    for quote in ("회계연도 2013년(2013-04-01~2014-03-31)", "2013-04-01~2014-03-31"):
        spec = GUESSED.spec.model_copy(
            update={
                "period": Period(start="2013-04-01", end="2014-03-31", quote=quote),
                "assumed_terms": [],
            }
        )
        assert calendar_guessed(FISCAL_YEAR.snapshot, spec, question=question) is None
        found, _, calls = run_answer(
            replace(FISCAL_YEAR, question=question), EDGES, type(GUESSED)("said", spec)
        )
        assert found.status == "answered" and calls == 1, found.message
        assert same_table(found.rows, EDGES.expected, FISCAL_YEAR.columns)
    # Days the question does not write whole (the year alone, or one of the two) are not.
    guessed = GUESSED.spec.model_copy(update={"assumed_terms": []})
    for said in ("회계연도 2013년 매출은?", "회계연도 2013년(2013-04-01부터) 매출은?"):
        assert calendar_guessed(FISCAL_YEAR.snapshot, guessed, question=said)
