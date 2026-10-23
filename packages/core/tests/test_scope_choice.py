"""A question saying who asks, of a default filter that would decide whose rows it counts
(query/scope_choice.py; user ruling 2026-10-23): asked back, the default's reading against
every customer's, each with its figure; a plain question keeps the default; the person's
pick is the conversation's. Synthetic: the devices of test_default_filter, by hand:
svc-x devices of c-001: 2; of every customer: 4."""

import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_default_filter import DEVICES, OURS, ROWS, T, devices, knowing, ours
from test_query import FakeModel
from test_query_semantics import _ran, loaded

from core.analysis.athena import QueryResult
from core.knowledge.edit import TermAdd, apply_change
from core.knowledge.model import TermKnowledge, TermRef
from core.query.answer import answer
from core.query.terms import term_from_option

QUESTION = "(관리자 계정으로) 서비스 svc-x의 디바이스 수"
AS = "(관리자 계정으로)"


def _asked(known, question: str, asked_as: str = AS, rows=ROWS):
    db = loaded(known, rows)

    def run_sql(table_id, sql, *checked, **limits):
        rows = [[None if v is None else str(v) for v in r] for r in _ran(db, sql)]
        width = len(rows[0]) if rows else 1
        return QueryResult([f"c{i}" for i in range(width)], rows, 0)

    spec = devices().model_copy(update={"asked_as": asked_as})
    return answer(
        question, known, client=FakeModel(spec.model_dump(mode="json")), model_id="m",
        run_sql=run_sql, today=T,
    )  # fmt: skip


def _picked(known, asked, index: int):
    term = term_from_option(
        asked.clarification, asked.clarification.options[index],
        source="conversation:c1", added_by="alice",
    )  # fmt: skip
    return apply_change(
        known, TermAdd(term=term.model_copy(update={"added_at": datetime.now(UTC)}))
    )


def test_a_question_asked_as_someone_asks_whose_rows_with_each_figure():
    known = knowing()
    asked = _asked(known, QUESTION)
    assert asked.status == "needs_clarification", asked.message
    ours, every = asked.clarification.options
    assert OURS in ours.label and "c-001" in ours.label and ours.description.endswith("2")
    assert every.label.startswith("전체") and every.description.endswith("4")


def test_a_plain_question_keeps_the_default():
    known = knowing()
    plain = _asked(known, "서비스 svc-x의 디바이스 수", asked_as="")
    assert plain.status == "answered", (plain.message, plain.fallthrough)
    assert plain.rows == [["2"]]
    assert "scope.default_filter" in [n.code for n in plain.notes]
    # Words the model wrote that the person never said: no ask, the default kept.
    unsaid = _asked(known, "서비스 svc-x의 디바이스 수")
    assert unsaid.status == "answered" and unsaid.rows == [["2"]]


def test_the_person_s_pick_is_carried_in_the_conversation():
    known = knowing()
    asked = _asked(known, QUESTION)
    every = _asked(_picked(known, asked, 1), QUESTION)
    assert every.status == "answered" and every.rows == [["4"]]
    assert "scope.default_filter_picked_all" in [n.code for n in every.notes]
    ours = _asked(_picked(known, asked, 0), QUESTION)
    assert ours.status == "answered" and ours.rows == [["2"]]


def test_picking_every_customer_lifts_only_that_default_every_other_kept():
    """Review b94768e6c (the draft): a second default (active items only) stayed on the
    rows though the person picked only every customer. By hand, svc-x and ACTIVE: c-001 2,
    every customer 4; with the inactive d6 (c-001) and d7 (c-002) unlifted: 6."""
    active = TermKnowledge(
        term="활성 항목만", meaning="기본 집계는 활성 상태인 항목만 포함한다.",
        refers=[TermRef(table=DEVICES, column="state", values=["ACTIVE"])],
        default_filter=True, source="synthetic", added_by="review",
        added_at=datetime(2026, 10, 23, tzinfo=UTC),
    )  # fmt: skip
    known = knowing(ours(), active)
    rows = {**ROWS, DEVICES: [*ROWS[DEVICES], ("d6", "c-001", "svc-x", "INACTIVE"),
                              ("d7", "c-002", "svc-x", "INACTIVE")]}  # fmt: skip
    asked = _asked(known, QUESTION, rows=rows)
    assert asked.status == "needs_clarification", asked.message
    ours_option, every = asked.clarification.options
    assert ours_option.description.endswith("2") and every.description.endswith("4")
    assert "활성 항목만" not in every.meaning and OURS in every.meaning
    answered = _asked(_picked(known, asked, 1), QUESTION, rows=rows)
    assert answered.status == "answered" and answered.rows == [["4"]]
    assert "ACTIVE" in answered.sql
