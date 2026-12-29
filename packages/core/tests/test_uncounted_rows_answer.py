"""An answer leaves out the rows a document says are in no figure, says so and by which document,
and asks its writer once, before it does, whether the question is of those rows themselves
(core.query.uncounted_rows in answer._spec_path). The made-up survey of test_uncounted_rows, some of
whose sheets are blank or were tried."""

import json
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_held_answer import Writes
from test_repeated_rows import by, count
from test_repeated_rows import rule as repeated
from test_repeated_rows_answer import ASKED, LANGUAGES, told
from test_spec_edit import Edits
from test_uncounted_rows import (
    AGAIN,
    ALL,
    BUSY,
    DESKS,
    LATEST,
    MANY,
    MARKS,
    NOT_X,
    PAGES,
    PAIRS,
    QUERIES,
    QUOTE,
    RULE,
    SHEETS,
    SURVEY,
    TO_DESK,
    TOLD,
    TWICE,
    UNSEEN,
    X,
    asked,
    holding,
    known,
    left_out,
    said,
)
from test_whole_list import Model

from core.query.engines import Authored, ReplayEngine
from core.query.intent import IntentError
from core.query.previous_answer import PreviousAnswer, following, payload
from core.query.second_look import LookAgain
from core.query.spec import ConditionTree, OneRow, QuerySpec, RecordSource, RowsIn
from core.query.spec_edit import SpecChange

PLAIN = asked(count())
OF_THEM = asked(count(), excluded_terms=[RULE.id])
NO_ANSWER = QuerySpec(answerable=False, reason="It is not known which are meant.")
BY_DESK = asked(count(), dimensions=[by(SHEETS, "desk_id")])
# Questions that name what tells those rows, as their document says it.
OF_STATE = {
    "en": "How many sheets are there of state X or T?",
    "ko": "상태가 X나 T인 설문지는 몇 장이야?",
    "ja": "状態がXかTの調査票は何枚ですか",
}
NAMED = {"question": OF_STATE["en"]}


def writes(*specs: QuerySpec) -> Writes:
    return Writes([spec.model_dump(mode="json") for spec in specs])


def edits(*specs: tuple[QuerySpec, list[SpecChange]]) -> Edits:
    return Edits([(spec.model_dump(mode="json"), changed) for spec, changed in specs])


def found_of(*specs: QuerySpec, **more: Any) -> tuple[Any, Any]:
    """The answer of a question whose writer writes these in turn, and that writer."""
    given = {"view": TOLD, "rows": ALL, "engine": writes(*specs)} | more
    return told(PLAIN, **given)


def of_it(found: Any) -> list[str]:
    """The notes an answer says of the rows its documents leave out of every figure."""
    return [n.code for n in found.notes if n.code.startswith("document.rows_left")]


def sent_back(engine: Any) -> list[Any]:
    """What each request but the first told its writer of the spec it wrote."""
    return [request.failed[1] for request in engine.asked[1:]]


# ---- asked once, and left out by code -----------------------------------------------------------


@LANGUAGES
def test_what_a_document_leaves_out_of_every_figure_is_left_out_whatever_language_asks(
    language: str,
):
    """Its writer wrote a plain count, and again when it was asked: code leaves them out."""
    found, engine = found_of(PLAIN, language=language)
    assert (found.status, found.engine, found.rows) == ("answered", "queryspec", [["4"]])
    assert found.spec.counted_once == [RULE.id] and of_it(found) == ["document.rows_left_out"]
    [note] = [n for n in found.notes if n.code == "document.rows_left_out"]
    assert (note.params["table"], note.params["document"]) == ("Sheets", "book.md")
    # Its first request says nothing of a rule that code holds; the second, what it is asked of.
    assert [request.failed is None for request in engine.asked] == [True, False]
    [told_of] = sent_back(engine)
    assert isinstance(told_of, LookAgain) and RULE.id in told_of and QUOTE in told_of
    assert engine.asked[1].failed[0] == PLAIN
    # The code's condition is said by the rule's own note, and nothing of it by the plan's; nor is
    # a question answered as it was first read said to have been read again.
    assert {n.code for n in found.notes} == {"document.rows_left_out"}
    plain, _ = found_of(PLAIN, view=SURVEY, language=language)
    assert (plain.rows, of_it(plain), plain.spec.counted_once) == ([["7"]], [], [])


@LANGUAGES
def test_a_question_its_writer_says_is_of_those_rows_counts_every_one_and_says_so(language: str):
    """What else it wrote when it was asked is not taken: the first is the question as read."""
    again = asked(PAGES, dimensions=[by(SHEETS, "desk_id")], excluded_terms=[RULE.id])
    found, engine = found_of(PLAIN, again, language=language)
    assert (found.engine, found.rows) == ("queryspec", [["7"]])
    assert of_it(found) == ["document.rows_left_in"] and len(engine.asked) == 2
    assert found.spec == OF_THEM


@LANGUAGES
def test_a_question_written_of_those_rows_by_itself_is_answered_so_and_asked_of_nothing(
    language: str,
):
    question = OF_STATE[language]
    found, engine = found_of(asked(count(), filters=[X]), language=language, question=question)
    assert (found.rows, of_it(found), len(engine.asked)) == ([["2"]], [], 1)
    # And one that leaves them out itself.
    found, engine = found_of(asked(count(), filters=[NOT_X]), language=language, question=question)
    assert (found.rows, of_it(found), len(engine.asked)) == ([["4"]], [], 1)


def test_one_written_of_those_rows_by_itself_when_asked_is_read_in_the_place_of_the_first():
    again = asked(count(), PAGES, filters=[X])
    found, engine = found_of(PLAIN, again, **NAMED)
    assert (found.rows, of_it(found), len(engine.asked)) == ([["2", "16"]], [], 2)
    assert found.spec.filters == again.filters and len(found.spec.measures) == 2


@pytest.mark.parametrize(
    "again",
    [
        asked(PAGES, filters=[said("state", "=", "D")]),
        # It names the rule, and leaves its rows out all the same: it is of none of them.
        asked(count(), filters=[NOT_X], excluded_terms=[RULE.id]),
        asked(PAGES),
        NO_ANSWER,
    ],
)
def test_the_first_is_answered_whatever_else_its_writer_writes_when_asked(again: QuerySpec):
    found, engine = found_of(PLAIN, again)
    assert (found.rows, found.spec.counted_once) == ([["4"]], [RULE.id])
    assert (len(engine.asked), of_it(found)) == (2, ["document.rows_left_out"])


@LANGUAGES
def test_a_question_that_can_be_answered_is_not_lost_to_one_that_cannot_be_asked(language: str):
    class Once(Writes):
        def author(self, request: Any) -> Authored:
            if self.asked:
                self.asked.append(request)
                raise IntentError("busy")
            return super().author(request)

    engine = Once([PLAIN.model_dump(mode="json")])
    found, _ = found_of(engine=engine, language=language)
    assert (found.rows, len(engine.asked)) == ([["4"]], 2)
    assert of_it(found) == ["document.rows_left_out"]


def test_what_the_call_took_is_the_answers():
    """Its tokens and its time, beside those of the first."""
    model = Model(PLAIN)
    found, _ = told(PLAIN, TOLD, ALL, client=model)
    alone, _ = told(PLAIN, SURVEY, ALL, client=Model(PLAIN))
    assert (len(model.wrote), found.rows, alone.rows) == (2, [["4"]], [["7"]])
    assert found.tokens["input"] == 2 * alone.tokens["input"] > 0
    # What it is told is the result of its call, of its own spec: no failure of it, and nothing in
    # the first request says that code holds the rule.
    first = json.dumps(model.wrote[0], ensure_ascii=False, default=str)
    assert "kept_by_code" not in first and RULE.id not in first
    [result] = [
        block["toolResult"]
        for m in model.wrote[1]["messages"]
        for block in m["content"]
        if "toolResult" in block
    ]
    assert result["status"] == "success" and RULE.id in json.dumps(result)
    [call] = [
        block["toolUse"]["input"]
        for m in model.wrote[1]["messages"]
        for block in m["content"]
        if "toolUse" in block
    ]
    assert "none_of" not in json.dumps(call) and "counted_once" not in call


# ---- beside what else a reading is sent back for ------------------------------------------------


def test_what_else_a_reading_is_sent_back_for_comes_first():
    """A column that is not there is told of first; what is then written is asked of the rule."""
    wrong = asked(count(), dimensions=[by(SHEETS, "colour")])
    found, engine = found_of(wrong, BY_DESK, BY_DESK)
    assert sorted(found.rows) == [["d1", "2"], ["d2", "2"]]
    first, second = sent_back(engine)
    assert not isinstance(first, LookAgain) and isinstance(second, LookAgain)
    assert len(engine.asked) == 3 and of_it(found) == ["document.rows_left_out"]


def test_one_read_in_the_place_of_the_first_is_sent_back_as_the_first_would_be():
    """It takes no other check's turn: what does not compile of it is told once."""
    of_them = asked(count(), filters=[X])
    wrong = asked(count(), filters=[X], dimensions=[by(SHEETS, "colour")])
    found, engine = found_of(PLAIN, wrong, of_them, **NAMED)
    assert (found.engine, found.rows, len(engine.asked)) == ("queryspec", [["2"]], 3)
    first, second = sent_back(engine)
    assert isinstance(first, LookAgain) and not isinstance(second, LookAgain)


def test_one_read_in_the_place_of_the_first_is_held_to_the_questions_words():
    """A value no one said is told of, though it is not the first that was written."""
    of_them = asked(count(), filters=[X])
    guessed = asked(count(), filters=[X, said("kind", "=", "A")])
    found, engine = found_of(PLAIN, guessed, of_them, **NAMED)
    assert (found.rows, len(engine.asked)) == ([["2"]], 3)
    assert "kind" in sent_back(engine)[1]


def test_one_read_in_the_place_of_the_first_is_told_what_a_first_one_is():
    """Each once, as if nothing had been asked before it: a list of rows that says of none what they
    are the rows of, and a definition that is held nowhere."""
    having_marks = RowsIn(table=MARKS, within="ever", having=MANY)
    listed = QuerySpec(
        answerable=True, dimensions=[by(SHEETS, "form_ref")], filters=[X], rows_in=[having_marks]
    )
    of_sheets = listed.model_copy(update={"records_from": RecordSource(table=SHEETS)})
    first = listed.model_copy(update={"filters": [], "records_from": of_sheets.records_from})
    found, engine = found_of(first, listed, of_sheets, **NAMED)
    assert (found.engine, found.spec, len(engine.asked)) == ("queryspec", of_sheets, 3)

    of_them = asked(count(), filters=[X])
    nowhere = asked(count(), filters=[X, ConditionTree(definition="doc:cccccccc")])
    view = known(view=holding(BUSY))
    found, engine = found_of(PLAIN, nowhere, of_them, view=view, **NAMED)
    assert (found.engine, found.rows, len(engine.asked)) == ("queryspec", [["2"]], 3)
    assert "doc:cccccccc" in sent_back(engine)[1]


def test_one_of_another_table_is_read_in_its_place_where_no_relationship_was_chosen():
    first = asked(count(), dimensions=[by(DESKS, "area")])
    found, engine = found_of(first, asked(count(), filters=[X]), **NAMED)
    assert (found.rows, len(engine.asked)) == ([["2"]], 2)


def test_one_whose_relationship_was_mended_is_asked_nothing_more():
    """Only the way to a table is written again of it: code leaves the rows out, and says so."""
    wrong, right = (
        asked(count(), dimensions=[by(DESKS, "area", via=[way])]) for way in ("nowhere", TO_DESK)
    )
    found, engine = found_of(wrong, right)
    assert sorted(found.rows) == [["north", "2"], ["south", "2"]]
    assert (len(engine.asked), of_it(found)) == (2, ["document.rows_left_out"])


def doubted(problem: str = "the sheets are of all desks") -> dict[str, Any]:
    return {"answers": False, "problem": problem, "kind": "figure"}


@pytest.mark.parametrize(
    ("again", "rows", "says"),
    [
        (PLAIN, [["d1", "2"], ["d2", "2"]], "document.rows_left_out"),
        (OF_THEM, [["d1", "3"], ["d2", "3"], ["d3", "1"]], "document.rows_left_in"),
    ],
)
def test_a_reading_after_it_is_asked_nothing_more_and_is_held_to_what_was_said(
    again: QuerySpec, rows: list[list[str]], says: str
):
    """The answer is doubted, and its writer writes another, told nothing of the rule in it: the
    rows are left out of that one, or counted where it said the question is of them."""
    model = Model(PLAIN, again, BY_DESK, reviews=[doubted(), doubted()])
    found, _ = told(PLAIN, TOLD, ALL, client=model, check=True)
    assert (len(model.wrote), sorted(found.rows), of_it(found)) == (3, rows, [says])
    # The spec it is shown is as it wrote it, its first with the rule it named and no condition.
    sent = json.dumps(model.wrote[2]["messages"], ensure_ascii=False)
    assert "none_of" not in sent and "counted_once" not in sent


# ---- what the code cannot hold ------------------------------------------------------------------


@LANGUAGES
def test_what_is_not_certain_is_a_later_paths_to_answer(language: str):
    """The last sheet of each desk may be a blank one: which is taken then, no one says."""
    spec = asked(count(), filters=[LATEST])
    found, engine = found_of(spec, language=language)
    assert (found.engine, found.rows, len(engine.asked)) == ("direct", [["7"]], 2)
    [fell] = [f for f in found.fallthrough if f.code == "document.rule_unheld"]
    assert (fell.kind, fell.shape) == ("shape", "a document's rule")
    # With no path after it, it says which rule it could not hold and shows no number.
    alone, _ = found_of(spec, language=language, later=[])
    assert alone.status == "not_answerable" and QUOTE in alone.message and alone.rows == []


@LANGUAGES
def test_a_column_that_is_not_the_persons_to_see_is_named_to_no_one(language: str):
    """The rule's words are a later path's to answer by; no writer is asked of the column."""
    found, engine = found_of(PLAIN, language=language, view=known(UNSEEN))
    assert (found.engine, found.rows, len(engine.asked)) == ("direct", [["7"]], 1)
    assert "document.rule_unheld" in [f.code for f in found.fallthrough]
    alone, _ = found_of(PLAIN, language=language, view=known(UNSEEN), later=[])
    assert alone.status == "not_answerable" and QUOTE in alone.message
    assert "void" not in alone.model_dump_json(exclude={"spec"})
    # A question of those rows, computed again since the column went: every row, and no word of it.
    again = asked(count(), excluded_terms=[UNSEEN.id])
    found, _ = told(again, known(UNSEEN), ALL, language=language, engine=ReplayEngine(again))
    assert (found.engine, found.rows, of_it(found)) == ("queryspec", [["7"]], [])


def test_one_that_holds_what_the_code_cannot_is_read_in_the_place_of_the_first():
    latest = LATEST.one_row.model_copy(update={"among": [NOT_X]})
    held = asked(count(), filters=[NOT_X, LATEST.model_copy(update={"one_row": latest})])
    found, engine = found_of(asked(count(), filters=[LATEST]), held, **NAMED)
    assert (found.engine, found.rows, len(engine.asked)) == ("queryspec", [["2"]], 2)
    assert of_it(found) == [] and found.spec == held


def test_a_plan_that_cannot_hold_the_rule_is_never_answered_without_it(monkeypatch):
    from core.query import plan as module
    from core.query.plan import PlanRefusal

    whole = module.compile_plan

    def compile_plan(snapshot: Any, spec: QuerySpec, *args: Any, **more: Any) -> Any:
        if spec.counted_once:
            raise PlanRefusal("plan.unplanned", stage="lower", reason="x")
        return whole(snapshot, spec, *args, **more)

    monkeypatch.setattr(module, "compile_plan", compile_plan)
    found, _ = found_of(PLAIN)
    assert (found.engine, found.rows) == ("direct", [["7"]])
    assert "document.rule_unheld" in [f.code for f in found.fallthrough]


@LANGUAGES
def test_a_rule_code_holds_is_no_reason_to_hand_a_question_on(language: str):
    """Its writer lists it all the same as what its spec does not hold."""
    found, _ = found_of(asked(count(), rules_unheld=[QUOTE]), language=language)
    assert (found.engine, found.rows, of_it(found)) == (
        "queryspec",
        [["4"]],
        ["document.rows_left_out"],
    )
    other = asked(count(), rules_unheld=["Sheets of the closed desks are not counted."])
    found, _ = found_of(other, language=language)
    assert (found.engine, found.rows) == ("direct", [["7"]])


def test_a_question_whose_relationship_was_chosen_is_not_answered_by_another():
    """Of each pair the first sheet, as its writer wrote: what it writes when asked names the
    second, and is not read."""
    first = asked(count(PAIRS), dimensions=[by(SHEETS, "desk_id", via=["first"])])
    of_them = [said("state", "=", "X", ("second",))]
    other = asked(count(PAIRS), dimensions=[by(SHEETS, "desk_id", via=["second"])], filters=of_them)
    found, engine = found_of(first, other)
    assert len(engine.asked) == 2 and found.spec.counted_once == [RULE.id]
    assert sorted(found.rows) == [["d1", "3"]]


def test_a_question_that_counts_none_of_those_rows_is_asked_nothing_of_them():
    found, engine = found_of(asked(count(QUERIES)))
    assert (found.rows, of_it(found), len(engine.asked)) == ([["3"]], [], 1)
    # Nor one of a rule that no calculation or no row bears out.
    for one in (left_out(by=["Answers"]), left_out(data={"counted": 1})):
        found, engine = found_of(PLAIN, view=known(one))
        assert (found.rows, of_it(found), len(engine.asked)) == ([["7"]], [], 1)


# ---- a spec given again, and the question after it ----------------------------------------------


def test_a_spec_computed_again_is_counted_as_the_rules_given_now_say():
    """No writer is there to be asked: code leaves them out."""
    given: list[Any] = []

    class Given(ReplayEngine):
        def author(self, request: Any) -> Authored:
            given.append(request)
            return super().author(request)

    again, _ = told(PLAIN, TOLD, ALL, engine=Given(PLAIN))
    assert len(given) == 1
    first, _ = found_of(PLAIN)
    assert (again.rows, again.sql, of_it(again)) == ([["4"]], first.sql, of_it(first))
    kept, _ = told(PLAIN, TOLD, ALL, engine=ReplayEngine(first.spec))
    assert (kept.rows, kept.sql, kept.spec) == (first.rows, first.sql, first.spec)
    assert [n.code for n in kept.notes] == ["document.rows_left_out"]
    # Its document taken out of the project, what was left out by it stays so, by a condition as
    # any other.
    without, _ = told(PLAIN, SURVEY, ALL, engine=ReplayEngine(first.spec))
    assert (without.rows, of_it(without)) == ([["4"]], [])


def before_it(found: Any, language: str = "en") -> PreviousAnswer:
    return PreviousAnswer(
        question=ASKED[language], engine="queryspec", sql=found.sql, spec=found.spec
    )


@LANGUAGES
def test_the_question_after_it_is_shown_what_was_left_out_and_by_no_rule(language: str):
    first, _ = found_of(PLAIN, language=language)
    with following(before_it(first, language)):
        shown = payload("spec", snapshot=TOLD)["previous_answer"]["spec"]
        assert "counted_once" not in shown and RULE.id not in json.dumps(shown)
        assert [list(f) for f in shown["filters"]] == [["none_of"]]
        # Kept as it was shown: it is asked nothing, and told of as the answer before was.
        kept = BY_DESK.model_copy(update={"filters": first.spec.filters})
        then, engine = found_of(engine=edits((kept, [])), language=language)
    assert sorted(then.rows) == [["d1", "2"], ["d2", "2"]] and len(engine.asked) == 1
    assert [n.code for n in then.notes] == ["document.rows_left_out"]
    assert then.spec.counted_once == [RULE.id]


@LANGUAGES
def test_a_question_that_takes_out_what_the_code_put_there_is_asked_what_it_is_of(language: str):
    """ "With the blank ones too": its writer takes the condition out, and says so when asked."""
    first, _ = found_of(PLAIN, language=language)
    changed = [SpecChange(part="subject", previous="state X, T")]
    with following(before_it(first, language)):
        then, engine = found_of(
            engine=edits((PLAIN, changed), (OF_THEM, changed)), language=language
        )
        assert (then.rows, of_it(then)) == ([["7"]], ["document.rows_left_in"])
        assert len(engine.asked) == 2
        # What it took out was no condition of the question before: nothing else is said of it.
        assert {n.code for n in then.notes} == {"document.rows_left_in"}
        # Left out unsaid, it is no fault of an edit: code puts it back.
        then, engine = found_of(engine=edits((BY_DESK, [])), language=language)
    assert (sorted(then.rows), len(engine.asked)) == ([["d1", "2"], ["d2", "2"]], 2)
    assert {n.code for n in then.notes} == {"document.rows_left_out"}
    assert isinstance(sent_back(engine)[0], LookAgain)


@LANGUAGES
def test_the_question_after_one_of_those_rows_is_of_them_too(language: str):
    first, _ = found_of(PLAIN, OF_THEM, language=language)
    with following(before_it(first, language)):
        then, engine = found_of(engine=edits((BY_DESK, [])), language=language)
        assert sorted(then.rows) == [["d1", "3"], ["d2", "3"], ["d3", "1"]]
        assert (of_it(then), len(engine.asked)) == (["document.rows_left_in"], 1)
        assert then.spec.excluded_terms == [RULE.id]
        # Unless its writer says that it changed that: it is asked, and code leaves them out.
        changed = [SpecChange(part="subject", previous=f"excluded_terms: {RULE.id}")]
        then, engine = found_of(engine=edits((BY_DESK, changed)), language=language)
    assert (sorted(then.rows), len(engine.asked)) == ([["d1", "2"], ["d2", "2"]], 2)
    # A question of its own that goes on from no answer is asked too.
    alone, engine = found_of(BY_DESK, language=language)
    assert (of_it(alone), len(engine.asked)) == (["document.rows_left_out"], 2)


def test_rows_of_no_figure_and_rows_written_again_are_each_said_by_their_rule():
    once = repeated(AGAIN, row=OneRow(table=SHEETS, each=["form_ref"]), statements=["s2"])
    view, rows = known(RULE, repeats=[once]), {**ALL, SHEETS: TWICE}
    found, _ = found_of(asked(count(), count(MARKS)), view=view, rows=rows)
    assert found.spec.counted_once == [RULE.id, once.id]
    codes = [n.code for n in found.notes if n.code.startswith(("document.", "filter."))]
    assert codes == ["document.rows_left_out", "document.rows_once"]
    assert found.rows == [["4", "5"]]


def test_a_rule_told_by_what_its_rows_do_not_hold_is_said_by_its_own_note_alone():
    of_others = left_out(said("state", "not in", ["D", "P"]))
    found, _ = found_of(PLAIN, view=known(of_others))
    assert (found.rows, [n.code for n in found.notes]) == ([["4"]], ["document.rows_left_out"])


def test_the_plans_words_of_the_questions_own_conditions_stay():
    """Of a figure alone, and of every one: those of the code's condition are not said, and the
    question's own are."""

    def conditions_said(spec: QuerySpec, rows: list[list[str]]) -> list[str]:
        found, _ = found_of(spec, question="How many sheets have no remark of late?")
        assert (found.rows, of_it(found)) == (rows, ["document.rows_left_out"])
        return [n.code for n in found.notes if n.code.startswith(("filter.", "measure."))]

    own = said("remark", "!=", "late")
    both = asked(count(filters=[own]), count(QUERIES))
    assert conditions_said(both, [["3", "3"]]) == ["filter.null_kept"]
    assert conditions_said(asked(count(), count(QUERIES)), [["4", "3"]]) == []
    either = ConditionTree(any_of=[own, said("kind", "=", "B")])
    every = asked(count(filters=[either]), count(QUERIES))
    assert conditions_said(every, [["4", "3"]]) == ["measure.filter_tree", "filter.null_kept"]
