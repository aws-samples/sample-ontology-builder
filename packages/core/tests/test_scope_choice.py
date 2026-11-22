"""A question saying who asks, of a default filter that would decide whose rows it counts
(query/scope_choice.py): asked back, the default's reading against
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


def _asked(known, question: str, asked_as: str = AS, rows=ROWS, **language):
    db = loaded(known, rows)

    def run_sql(table_id, sql, *checked, **limits):
        rows = [[None if v is None else str(v) for v in r] for r in _ran(db, sql)]
        width = len(rows[0]) if rows else 1
        return QueryResult([f"c{i}" for i in range(width)], rows, 0)

    spec = devices().model_copy(update={"asked_as": asked_as})
    return answer(
        question, known, client=FakeModel(spec.model_dump(mode="json")), model_id="m",
        run_sql=run_sql, today=T, **language,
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


def test_whose_rows_are_asked_in_the_readers_language():
    known = knowing()
    asked = _asked(known, QUESTION, response_language="en")
    assert asked.status == "needs_clarification", asked.message
    ours, every = asked.clarification.options
    assert ours.label.endswith(" only") and "c-001" in ours.label
    assert every.label.startswith("All ")
    assert not [o for o in (ours, every) if "기준" in o.label]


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
    """A second default (active items only) stays on the rows when the person picks only
    every customer. By hand, svc-x and ACTIVE: c-001 2, every customer 4; with the
    inactive d6 (c-001) and d7 (c-002) unlifted: 6."""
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


def test_picking_every_customer_keeps_another_identifier_s_default():
    """With a branch default beside the customer's, picking every customer lifts the
    customer's alone (2 rows, not 4). By hand, svc-x ACTIVE devices of branch-1
    (d1, d3, d4; d3 is svc-y): c-001 d1 -> 1; every customer d1, d4 -> 2."""
    from core.knowledge.model import ColumnKnowledge

    known = knowing()
    known.table(DEVICES).columns.append(
        ColumnKnowledge(
            name="branch_id", type="string", role="identifier", label="담당 지점",
            values=["branch-1", "branch-2"],
        )
    )  # fmt: skip
    branch = TermKnowledge(
        term="우리 지점", meaning="기본 담당 지점 branch-1",
        refers=[TermRef(table=DEVICES, column="branch_id", values=["branch-1"])],
        default_filter=True, source="synthetic", added_by="review",
        added_at=datetime(2026, 10, 23, tzinfo=UTC),
    )  # fmt: skip
    known = apply_change(known, TermAdd(term=branch))
    rows = {
        **ROWS,
        DEVICES: [
            (*row, "branch-1" if row[0] in ("d1", "d3", "d4") else "branch-2")
            for row in ROWS[DEVICES]
        ],
    }
    asked = _asked(known, QUESTION, rows=rows)
    assert asked.status == "needs_clarification", asked.message
    ours_option, every = asked.clarification.options
    assert ours_option.description.endswith("1") and every.description.endswith("2")
    answered = _asked(_picked(known, asked, 1), QUESTION, rows=rows)
    assert answered.status == "answered" and answered.rows == [["2"]]
    assert "branch_id" in answered.sql


def test_a_question_naming_the_default_s_own_customer_is_not_asked_whose_rows():
    """The words "(관리자 계정 기준)" beside the default customer's own id says whose rows: answered
    within the default, not asked ours or every customer."""
    known = knowing()
    for question in (
        "(관리자 계정 기준) c-001 고객의 서비스 svc-x 디바이스 수",
        "c-001의 서비스 svc-x 디바이스 수 (관리자 계정으로)",
    ):
        said = _asked(known, question, asked_as="(관리자 계정 기준)" if "기준" in question else AS)
        assert said.status == "answered", (question, said.message)
        assert said.rows == [["2"]]


def test_rows_outside_the_default_are_not_asked_of_when_the_question_names_its_value():
    from core.query.outside_default import Outside, asks

    known = knowing()
    term = next(t for t in known.terms if t.default_filter)
    outside = Outside(term, term.refers[0], "고객사", "", lambda: 5)
    assert asks(known, outside, "서비스 svc-x의 디바이스 수")
    assert not asks(known, outside, "c-001 고객의 서비스 svc-x 디바이스 수 (관리자 계정 기준)")
