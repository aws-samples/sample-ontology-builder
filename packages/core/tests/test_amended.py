"""A reading sent back says what changes in it alone, and the rest stands as it was written
(query/amended.py): what is kept, what a call says of itself alone, and what the writer is shown as
its own call."""

import json
from typing import Any

import pytest
from test_period_coverage import MEMBERS, ORDERS, ROWS, SNAPSHOT, TODAY
from test_query import FakeModel
from test_query_semantics import on_duck

from core.query.amended import as_called, how, laid_over
from core.query.answer import Answer, answer
from core.query.intent import _sent_back, written
from core.query.previous_answer import PreviousAnswer, following
from core.query.second_look import LookAgain
from core.query.spec import QuerySpec
from core.query.spec_attempt import AttemptState
from core.query.spec_edit import SpecChange, SpecEdit

MARCH = {"start": "2026-03-01", "end": "2026-03-31", "quote": "3월"}
COUNT = {"aggregation": "count", "table": ORDERS, "label": "orders"}
CALL: dict[str, Any] = {
    "answerable": True,
    "reason": "Orders in March.",
    "measures": [COUNT],
    "filters": [{"table": ORDERS, "column": "amount", "op": ">", "value": "1"}],
    "period": MARCH,
}


def test_what_an_edit_leaves_out_stays_as_it_was_and_what_it_writes_is_whole():
    april = MARCH | {"start": "2026-04-01", "end": "2026-04-30"}
    assert laid_over(CALL, {"answerable": True, "period": april}) == CALL | {"period": april}
    # A list is written whole, and a field emptied is written so: null, [] or "" of a list.
    of_members = [{"aggregation": "count", "table": MEMBERS, "label": "members"}]
    found = laid_over(CALL, {"answerable": True, "measures": of_members, "period": None})
    assert (found["measures"], found["period"], found["filters"]) == (
        of_members,
        None,
        CALL["filters"],
    )
    for none in ([], ""):
        assert laid_over(CALL, {"answerable": True, "filters": none})["filters"] == []
    # Nothing of it changes; the one field always written may be left out too.
    assert laid_over(CALL, {"answerable": True}) == laid_over(CALL, {"reason": "x"}) | {
        "reason": CALL["reason"]
    }


def test_why_a_call_does_not_answer_is_said_by_that_call_alone():
    asks = {"term": "busy", "question": "Which are busy?"}
    asked = {"answerable": False, "reason": "'busy' is not defined.", "clarify": asks}
    refused = {"answerable": False, "refused_for": "data", "lacks": ["members.floor"]}
    answers = {"answerable": True, "measures": [COUNT]}
    # One that answers asks nothing, and gives no reason why it did not.
    assert laid_over(asked | {"period": MARCH}, answers) == answers | {"period": MARCH}
    assert laid_over(refused, answers) == answers
    # One that still does not says so again: its question found settled is not asked for it.
    assert laid_over(asked, {"answerable": False}) == {
        "answerable": False,
        "reason": asked["reason"],
    }
    # A reading that asks, or refuses, in place of an answer keeps no reason of that one.
    assert laid_over(CALL, {"answerable": False, "clarify": asks}) == {
        **{name: value for name, value in CALL.items() if name != "reason"},
        "answerable": False,
        "clarify": asks,
    }


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("clarify", {"term": "busy", "question": "Which are busy?"}),
        ("chat", "Good morning."),
        ("unsupported", "A forecast."),
        ("refused_for", "data"),
        ("lacks", ["members.floor"]),
        ("parts", ["How many orders?", "How many members?"]),
    ],
)
def test_no_reason_for_not_answering_stays_for_the_call_after_it(name: str, value: Any):
    before = {"answerable": False, name: value, "measures": [COUNT]}
    assert laid_over(before, {"answerable": True}) == {"answerable": True, "measures": [COUNT]}


def test_a_period_is_said_in_days_or_by_its_kind_and_the_one_written_stands():
    month = {"relative": "last_month"}
    assert laid_over(CALL, {"answerable": True, "period_relative": month}) == {
        **{name: value for name, value in CALL.items() if name != "period"},
        "period_relative": month,
    }
    kind = {name: value for name, value in CALL.items() if name != "period"}
    kind["period_relative"] = month
    assert laid_over(kind, {"answerable": True, "period": MARCH}) == CALL


def test_a_period_written_anew_is_the_inner_query_s_too():
    """A question's rows are of one period, said by it or by its inner query."""
    month = {"relative": "last_month"}
    inner = {"measures": [COUNT], "period": MARCH}
    call = {"answerable": True, "measures": [{"table": "over", "label": "most"}], "over": inner}
    left = {name: value for name, value in inner.items() if name != "period"}
    for said in ({"period_relative": month}, {"period": MARCH}):
        assert laid_over(call, {"answerable": True, **said}) == call | said | {"over": left}
    # One emptied, or said with the inner query written again, is as its writer wrote it.
    assert laid_over(call, {"answerable": True, "period": None})["over"] == inner
    both = {"answerable": True, "period_relative": month, "over": inner}
    assert laid_over(call, both)["over"] == inner


def test_what_is_no_edit_of_a_spec_is_as_it_was_written():
    template = {"$PARAMETER_NAME": "answerable"}
    assert laid_over(CALL, template) == template
    apart = {"answerable": False, "parts": ["How many orders?", "How many members?"]}
    assert laid_over(CALL, apart) == apart


def test_a_call_is_shown_by_what_it_says_with_its_record_of_the_answer_it_edits():
    spec = QuerySpec.model_validate(CALL)
    shown = as_called(spec)
    assert shown == CALL and QuerySpec.model_validate(shown) == spec
    change = SpecChange(part="period", previous="February", now="March")
    edit = SpecEdit(edits_previous=True, changed=[change])
    assert as_called(spec, edit) == CALL | {
        "edits_previous": True,
        "changed": [change.model_dump()],
    }
    # Of no edit, what it lists as changed is no part of the call either.
    assert as_called(spec, SpecEdit()) == as_called(spec, SpecEdit(changed=[change])) == CALL
    # An edit of it that says nothing of the answer before is of that answer still.
    again = laid_over(as_called(spec, edit), {"answerable": True, "period": None})
    assert again["edits_previous"] is True and again["changed"]


def test_an_asked_output_is_named_by_the_label_its_column_has():
    """The outputs again with the label told from memory, or the figures alone by other labels."""
    rate = COUNT | {"label": "rate (%)"}
    asked = {"asked": "what percent", "column": "rate (%)"}
    call = {"answerable": True, "measures": [rate], "outputs": [asked]}
    from_memory = {"answerable": True, "outputs": [asked | {"column": "rate"}]}
    assert laid_over(call, from_memory) == call
    renamed = {"answerable": True, "measures": [rate | {"label": "share"}]}
    assert laid_over(call, renamed)["outputs"] == [asked | {"column": "share"}]
    # One no column is left for, or that names none, is as its writer wrote it.
    apart = {"asked": "how many", "column": "orders"}
    for output in (apart, apart | {"column": ""}):
        assert laid_over(call, {"answerable": True, "outputs": [output]})["outputs"] == [output]
    two = {"answerable": True, "measures": [rate | {"label": "a"}, rate | {"label": "b"}]}
    assert laid_over(call, two)["outputs"] == [asked]
    # One that names a column there is means it, whatever it named before.
    both = {**two, "outputs": [asked | {"column": "b"}]}
    assert laid_over(call | {"outputs": [asked | {"column": "a"}]}, both) == call | both


def test_an_asked_output_is_named_by_the_label_what_the_figures_are_of_has():
    grade = {"table": MEMBERS, "column": "grade", "label": "grade"}
    asked = {"asked": "by grade", "column": "grade"}
    call = {"answerable": True, "measures": [COUNT], "dimensions": [grade], "outputs": [asked]}
    by_level = {"answerable": True, "dimensions": [grade | {"label": "level"}]}
    assert laid_over(call, by_level)["outputs"] == [asked | {"column": "level"}]


def test_outputs_and_figures_of_another_shape_are_as_they_were_written():
    """What does not read is told of with the rest: laying it over is no place to fail."""
    asked = {"asked": "how many", "column": "orders"}
    for outputs in (["orders", asked], "orders", None):
        written_so = {"answerable": True, "outputs": outputs}
        assert laid_over(CALL | {"outputs": [asked]}, written_so)["outputs"] == outputs
    for measures in (["count"], [{"aggregation": "count", "table": ORDERS}]):
        found = laid_over(CALL | {"outputs": [asked]}, {"answerable": True, "measures": measures})
        assert (found["measures"], found["outputs"]) == (measures, [asked])
    # Its first outputs, of a call that named none.
    assert laid_over(CALL, {"answerable": True, "outputs": [asked]})["outputs"] == [asked]


@pytest.mark.parametrize("looked", [False, True])
def test_a_writer_is_told_why_again_and_whose_value_stays_only_where_it_matters(looked: bool):
    told = how({"answerable": True}, looked=looked)
    asked = how({"answerable": False}, looked=looked)
    edits = how({"answerable": True, "edits_previous": True}, looked=looked)
    assert asked.startswith(told) and "clarify" in asked and "clarify" not in told
    assert edits.startswith(told) and "previous_answer" in edits and "previous_answer" not in told


def _told(turns: list[dict[str, Any]]) -> tuple[str, str]:
    """What the writer is told of its call, and whether as an error of it."""
    [block] = turns[-1]["content"]
    [said] = block["toolResult"]["content"]
    return said["text"], block["toolResult"]["status"]


def test_a_spec_sent_back_is_told_to_write_what_changes_and_nothing_else_is():
    spec = QuerySpec.model_validate(CALL)
    said, status = _told(_sent_back(spec, "no such column"))
    assert status == "error" and "no such column" in said and said.endswith(how(CALL))
    said, status = _told(_sent_back(spec, LookAgain("Which date?")))
    assert (said, status) == ("Which date?" + how(CALL, looked=True), "success")
    assert how(CALL) != how(CALL, looked=True)
    # What held no spec is no call to change: it is written whole.
    said, status = _told(_sent_back(None, json.dumps({"measures": "all"})))
    assert status == "error" and how(CALL).split()[0] not in said


def test_a_reading_is_sent_back_as_its_writer_called_it():
    """What the code made of it since is in what failed: it is shown the call where one is kept,
    else what it wrote, else what failed."""
    called = QuerySpec.model_validate(CALL)
    wrote = called.model_copy(update={"reason": "As it was written."})
    ran = called.model_copy(update={"reason": "As the code made it."})
    state = AttemptState(SNAPSHOT, failed=(ran, "why"), written=wrote, call=called)
    assert state.correction() == (called, "why")
    [of_wrote, why] = AttemptState(SNAPSHOT, failed=(ran, "why"), written=wrote).correction() or []
    assert why == "why" and QuerySpec.model_validate(CALL | {"reason": ran.reason}) == of_wrote
    assert AttemptState(SNAPSHOT, failed=(ran, "why")).correction() == (ran, "why")
    # Of no spec, or nothing failed, there is none to show.
    assert AttemptState(SNAPSHOT, failed=(None, "raw"), call=called).correction() == (None, "raw")
    assert AttemptState(SNAPSHOT, call=called).correction() is None


class Writer(FakeModel):
    """A writer that makes each call in turn, the last of them from then on."""

    def __init__(self, *made: dict[str, Any]) -> None:
        super().__init__(made[0])
        self.made = made

    def converse(self, **request: Any) -> dict[str, Any]:
        self.spec = self.made[min(len(self.calls), len(self.made) - 1)]
        return super().converse(**request)

    def shown(self) -> dict[str, Any]:
        """The call it is shown as its own, the last time it was asked."""
        [call] = self.calls[-1]["messages"][-2]["content"]
        return call["toolUse"]["input"]


def _asked(question: str, *made: dict[str, Any]) -> tuple[Answer, Writer]:
    writer, run = Writer(*made), on_duck(SNAPSHOT, ROWS)
    given: dict[str, Any] = {"client": writer, "model_id": "m", "run_sql": run, "today": TODAY}
    return answer(question, SNAPSHOT, **given), writer


JOINED = {"aggregation": "count", "table": MEMBERS, "label": "가입자"}
ON_SIGNUP = MARCH | {"column": {"table": MEMBERS, "column": "signup_on"}}


def test_a_date_told_of_is_written_alone_and_the_answer_is_that_of_the_whole():
    """Two dates of a member could be the month's: its writer is told, and says which."""
    first = {
        "answerable": True,
        "measures": [JOINED],
        "dimensions": [{"table": MEMBERS, "column": "grade", "label": "등급"}],
        "stated": [{"kind": "period", "quote": "3월"}],
        "time_sense": "period",
        "period": MARCH,
    }
    question = "3월에 가입한 회원은 등급별로 몇 명?"
    whole, _ = _asked(question, first | {"period": ON_SIGNUP})
    found, writer = _asked(question, first, {"answerable": True, "period": ON_SIGNUP})
    assert found.status == "answered" and len(writer.calls) == 2
    assert (found.columns, found.rows, found.sql) == (whole.columns, whole.rows, whole.sql)
    assert writer.shown() == first


def test_a_follow_up_that_says_what_changes_edits_the_answer_before_it_still():
    before = QuerySpec.model_validate(CALL)
    previous = PreviousAnswer(question="q", engine="queryspec", sql="SELECT 1", spec=before)
    edit = SpecEdit(edits_previous=True, changed=[SpecChange(part="period", now="April")])
    april = MARCH | {"start": "2026-04-01", "end": "2026-04-30", "quote": "4월"}
    writer = Writer({"answerable": True, "period": april})
    told = {"failed": (before, "told"), "failed_edit": edit}
    with following(previous):
        found, _, again, _ = written("4월은?", SNAPSHOT, writer, "m", TODAY, **told)
    assert again == edit and writer.shown() == as_called(before, edit)
    assert found == QuerySpec.model_validate(CALL | {"period": april})


def test_an_edit_that_is_no_spec_with_the_rest_is_sent_back_whole():
    """What does not read is shown with the rest it is laid over, to be written whole."""
    first = {"answerable": True, "measures": [JOINED], "period": MARCH, "time_sense": "period"}
    wrong = {"answerable": True, "period": {"from": "March"}}
    right = first | {"period": ON_SIGNUP}
    found, writer = _asked("3월에 가입한 회원은 몇 명?", first, wrong, right)
    assert found.status == "answered" and len(writer.calls) == 3
    assert writer.shown() == first | wrong
