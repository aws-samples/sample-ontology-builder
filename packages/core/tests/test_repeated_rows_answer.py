"""An answer counts the rows a document says are one thing written again once, says so and by
which document, and hands on what it is not certain of (core.query.repeated_rows in answer._spec_
path). The made-up survey of test_repeated_rows, some of whose sheets were read in twice."""

import sys
from datetime import date
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_held_answer import NoModel, Writes
from test_query_semantics import on_duck
from test_repeated_rows import (
    AGAIN_ROWS,
    COPIES,
    MARKED,
    MARKS,
    NOTES,
    ONCE,
    PAGES,
    QUERIES,
    SHEETS,
    SURVEY,
    TOLD,
    asked,
    by,
    count,
    held,
    known,
    measured,
    rule,
)
from test_spec_edit import Edits

from core.knowledge.model import KnowledgeSnapshot
from core.query.answer import answer
from core.query.engines import ReplayEngine
from core.query.path import Path as LaterPath
from core.query.path import PathAnswer
from core.query.previous_answer import PreviousAnswer, following, payload
from core.query.shown_values import NO_VALUE
from core.query.spec import ConditionTree, QuerySpec

T = date(2031, 7, 1)
ASKED = {
    "en": "How many sheets are there?",
    "ko": "설문지는 몇 장이야?",
    "ja": "調査票は何枚ですか",
}
LANGUAGES = pytest.mark.parametrize("language", list(ASKED))


def direct(_question: str, _seen: Any, _periods: Any) -> PathAnswer:
    return PathAnswer(status="answered", sql="SELECT 7 AS n", columns=["n"], rows=[["7"]])


def told(
    spec: QuerySpec,
    view: KnowledgeSnapshot = TOLD,
    rows: dict[str, list[tuple]] = AGAIN_ROWS,
    language: str = "en",
    engine: Any = None,
    question: str = "",
    **more: Any,
) -> tuple[Any, Any]:
    """The answer, and the engine that wrote its spec."""
    engine = engine or Writes([spec.model_dump(mode="json")])
    found = answer(
        question or ASKED[language],
        view,
        client=NoModel(),
        model_id="m",
        engine=engine,
        run_sql=on_duck(view, rows),
        today=T,
        check=False,
        response_language=language,
        **{"later": [LaterPath("direct", direct)], **more},
    )
    return found, engine


def of_it(found: Any) -> list[str]:
    """The notes an answer says of rows written twice."""
    codes = ("document.rows_once", "document.copies_out", "document.rows_every")
    return [n.code for n in found.notes if n.code in codes]


@LANGUAGES
def test_the_sheets_read_in_twice_are_counted_once_whatever_language_asks(language: str):
    """Its writer wrote a plain count, as it is told to: the same answer in each language."""
    found, engine = told(asked(count()), language=language)
    assert (found.status, found.engine, found.rows) == ("answered", "queryspec", [["6"]])
    assert found.spec.counted_once == [rule().id] and of_it(found) == ["document.rows_once"]
    [said] = [n for n in found.notes if n.code == "document.rows_once"]
    assert said.params == {"table": "Sheets", "document": "book.md", "each": "Form number"}
    # The rule itself is what its writer reads; with none given, every row is counted.
    assert engine.asked[0].snapshot._document_rules == TOLD._document_rules
    plain, _ = told(asked(count()), SURVEY, language=language)
    assert (plain.rows, of_it(plain), plain.spec.counted_once) == ([["9"]], [], [])


@LANGUAGES
def test_a_rule_code_holds_is_no_reason_to_hand_a_question_on(language: str):
    """Its writer lists it all the same as what its spec does not hold."""
    spec = asked(count(), rules_unheld=["Two of one number are one answer"])
    view = known(rule())
    view._document_rules[1].repeats[0].repeats.quote = "Two of one number are one answer"
    found, _ = told(spec, view, language=language)
    assert (found.engine, found.rows, of_it(found)) == (
        "queryspec",
        [["6"]],
        ["document.rows_once"],
    )
    # What else it lists is another's to hold.
    other = asked(count(), rules_unheld=["Sheets of the closed desks are not counted."])
    found, _ = told(other, view, language=language)
    assert (found.engine, found.rows) == ("direct", [["7"]])


@pytest.mark.parametrize(
    ("spec", "view"),
    [
        # Rows of rows written again; a page more on one of the two; what the plan refuses.
        (asked(count(NOTES)), TOLD),
        (
            asked(PAGES),
            known(rule(measured(AGAIN_ROWS | {SHEETS: [
                *AGAIN_ROWS[SHEETS][:-1], (10, "b", "d1", date(2031, 5, 2), "X", 6),
                (8, "c", "d2", date(2031, 5, 3), "D", 11),
            ]}))),
        ),
    ],
)  # fmt: skip
def test_what_is_not_certain_is_a_later_path_s_to_answer(spec: QuerySpec, view: KnowledgeSnapshot):
    found, _ = told(spec, view)
    assert (found.status, found.engine, found.rows) == ("answered", "direct", [["7"]])
    [fell] = [f for f in found.fallthrough if f.code == "document.rule_unheld"]
    assert (fell.kind, fell.shape) == ("shape", "a document's rule")
    # With no path after it, it says which rule it could not hold and shows no number.
    alone, _ = told(spec, view, later=[])
    assert alone.status == "not_answerable" and "are one answer" in alone.message
    assert alone.rows == []


def test_a_plan_that_cannot_hold_the_rule_is_never_answered_without_it(monkeypatch):
    from core.query import plan as module
    from core.query.plan import PlanRefusal

    whole = module.compile_plan

    def compile_plan(snapshot: Any, spec: QuerySpec, *args: Any, **more: Any) -> Any:
        if spec.counted_once:
            raise PlanRefusal("plan.unplanned", stage="lower", reason="x")
        return whole(snapshot, spec, *args, **more)

    monkeypatch.setattr(module, "compile_plan", compile_plan)
    found, _ = told(asked(count()))
    assert (found.engine, found.rows) == ("direct", [["7"]])
    assert "document.rule_unheld" in [f.code for f in found.fallthrough]


@LANGUAGES
def test_a_question_about_the_rows_themselves_counts_every_one_and_says_so(language: str):
    spec = asked(count(), excluded_terms=[rule().id])
    found, _ = told(spec, language=language)
    assert (found.engine, found.rows) == ("queryspec", [["9"]])
    assert of_it(found) == ["document.rows_every"] and found.spec.counted_once == []
    by_number, _ = told(asked(count(), dimensions=[by(SHEETS, "form_ref")]), language=language)
    assert sorted(by_number.rows) == [
        [NO_VALUE, "2"], ["a", "2"], ["b", "1"], ["c", "3"], ["d", "1"],
    ]  # fmt: skip
    assert of_it(by_number) == ["document.rows_every"]


def test_a_question_that_counts_none_of_the_rows_says_nothing_of_them():
    found, _ = told(asked(count(QUERIES)))
    assert (found.engine, found.rows, of_it(found)) == ("queryspec", [["4"]], [])
    assert found.spec.counted_once == []


def test_rows_that_say_they_repeat_another_are_left_out_and_it_is_said():
    found, _ = told(asked(count()), MARKED, ONCE)
    assert (found.rows, of_it(found)) == ([["5"]], ["document.copies_out"])
    of_them, _ = told(asked(count(), filters=[held("state", "X")]), MARKED, ONCE)
    assert (of_them.rows, of_it(of_them)) == ([["1"]], ["document.rows_every"])
    assert found.spec.counted_once == [COPIES.id]
    assert not {"filter.tree", "filter.tree_null"} & {n.code for n in found.notes}


@LANGUAGES
def test_the_question_after_it_reads_the_spec_as_its_writer_wrote_it(language: str):
    first, _ = told(asked(count()), language=language)
    before = PreviousAnswer(
        question=ASKED[language], engine="queryspec", sql=first.sql, spec=first.spec
    )
    with following(before):
        shown = payload("spec", snapshot=TOLD)["previous_answer"]["spec"]
        assert "filters" not in shown and "counted_once" not in shown
        # It writes what it is asked besides, and the rule is held of that too.
        spec = asked(count(), dimensions=[by(SHEETS, "desk_id")])
        then, _ = told(spec, language=language)
    assert sorted(then.rows) == [["d1", "3"], ["d2", "3"]]
    assert of_it(then) == ["document.rows_once"]


def test_an_edit_of_an_answer_counted_by_a_rule_is_asked_for_no_condition_of_the_code_s():
    """Its writer keeps all it was shown and adds a breakdown: it is not sent back for the
    condition it never saw, and nothing is said to be left out."""
    drawn = [held("state", "D")]
    first, _ = told(asked(count(), filters=drawn))
    before = PreviousAnswer(
        question=ASKED["en"], engine="queryspec", sql=first.sql, spec=first.spec
    )
    spec = asked(count(), filters=drawn, dimensions=[by(SHEETS, "desk_id")])
    engine = Edits([(spec.model_dump(mode="json"), [])])
    with following(before):
        then, _ = told(spec, engine=engine)
    assert len(engine.asked) == 1 and sorted(then.rows) == [["d1", "2"], ["d2", "3"]]
    assert [n.code for n in then.notes] == ["document.rows_once"]
    # What it does drop of what it was shown is still asked for.
    dropped = asked(count(), dimensions=[by(SHEETS, "desk_id")])
    engine = Edits([(dropped.model_dump(mode="json"), []), (spec.model_dump(mode="json"), [])])
    with following(before):
        told(spec, engine=engine)
    assert len(engine.asked) == 2


def test_a_spec_computed_again_is_counted_as_the_rules_given_now_say():
    first, _ = told(asked(count()))
    again, _ = told(first.spec, engine=ReplayEngine(first.spec))
    assert (again.rows, again.sql, of_it(again)) == (first.rows, first.sql, ["document.rows_once"])
    # Its document taken out of the project: what was counted by it stays so, and nothing says
    # it is by a rule that is not there.
    without, _ = told(first.spec, SURVEY, engine=ReplayEngine(first.spec))
    assert (without.rows, of_it(without)) == ([["6"]], [])


def test_the_lines_written_again_with_their_sheets_are_counted_once():
    for spec, rows in (
        (asked(count(MARKS), count()), [["7", "6"]]),
        (asked(count(MARKS)), [["7"]]),
    ):
        found, _ = told(spec)
        # Said once, in the document's words and never as the condition code wrote for it.
        assert found.rows == rows and of_it(found) == ["document.rows_once"]
        assert not {"filter.tree", "join.selected"} & {n.code for n in found.notes}


def test_what_a_plan_says_of_the_question_s_own_conditions_is_still_said():
    own = ConditionTree(none_of=[held("state", "X")])
    found, _ = told(asked(count(), filters=[own]))
    assert found.rows == [["5"]]
    codes = [n.code for n in found.notes]
    assert sorted(codes) == ["document.rows_once", "filter.tree", "filter.tree_null"]
    [tree] = [n for n in found.notes if n.code == "filter.tree"]
    assert "sheet_id" not in tree.text
