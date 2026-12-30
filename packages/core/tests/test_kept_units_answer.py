"""An answer gives its figures in the unit a document gives them in, says so and by which document,
whatever language asks and whoever wrote its spec (core.query.kept_units in answer._spec_path); and
what looks for the question's own numbers in a spec finds them in the unit a column is kept in. The
made-up shop of test_kept_units, whose till file is in cents."""

import json
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_document_units import CENTS, DOLLARS
from test_held_answer import Writes
from test_kept_units import (
    BY_STORE,
    CENT_ROWS,
    IN_CENTS,
    MONEY,
    TAKEN,
    TILL,
    TIPS,
    TOLD,
    asked,
    col,
    count,
    known,
    made,
    num,
    on,
    op,
    unit,
)
from test_repeated_rows import by
from test_repeated_rows_answer import LANGUAGES, told
from test_spec_edit import Edits

from core.documents.evidence import GivenRule
from core.knowledge.model import KnowledgeSnapshot
from core.query.condition_coverage import dropped
from core.query.document_uncounted import Counted, RowsOut, Uncounted
from core.query.engines import ReplayEngine
from core.query.intent import catalog, system_for
from core.query.kept_units import as_written, numbers_given, with_units
from core.query.previous_answer import PreviousAnswer, following
from core.query.said import Said
from core.query.spec import (
    AssumedTerm,
    Condition,
    MeasureCompare,
    QuerySpec,
    Restricting,
    Stated,
    TermRef,
    Top,
)
from core.query.uncounted_rows import LeftOut

ASKED = {
    "en": "How much was taken?",
    "ko": "매출이 얼마야?",
    "ja": "売上はいくらですか",
}
OVER = {
    "en": ("How many sales were over 500 dollars?", "over 500 dollars"),
    "ko": ("500달러 넘는 판매가 몇 건이야?", "500달러 넘는"),
    "ja": ("500ドルを超える販売は何件ですか", "500ドルを超える"),
}
TURNED, COMPARED, KEPT = (f"document.unit_{x}" for x in ("given", "compared", "kept"))
HAND = made(op("/", col("taken"), num(100)), label="sum taken")


def answer_of(
    spec: QuerySpec, question: str = ASKED["en"], view: KnowledgeSnapshot = TOLD, **more: Any
) -> tuple[Any, Any]:
    return told(spec, view, CENT_ROWS, question=question, **more)


def of_it(found: Any) -> list[str]:
    """The notes an answer says of the units its documents say."""
    return [n.code for n in found.notes if n.code.startswith("document.unit_")]


def over(language: str, value: str, **more: Any) -> QuerySpec:
    """How many were over so much, its writer listing the question's own words."""
    [_, quote] = OVER[language]
    stated = Stated(kind="number", quote=quote, value=500, op=">")
    return asked(count(TILL), filters=[on("taken", ">", value)], stated=[stated], **more)


# ---- given in the unit a reader is given it in -----------------------------------------------


@LANGUAGES
def test_a_sum_of_cents_is_answered_in_dollars_whatever_language_asks(language: str):
    """Its writer summed the column as it is, as it is told to; or turned it itself, as one of
    three languages did of one question: the one figure in each."""
    found, engine = answer_of(asked(TAKEN), ASKED[language], language=language)
    assert (found.status, found.engine, found.rows) == ("answered", "queryspec", [["2277.48"]])
    [note] = [n for n in found.notes if n.code == TURNED]
    assert note.params == {
        "columns": "Taken",
        "document": "book.md",
        "kept": CENTS[language],
        "given": DOLLARS[language],
        "by": "\u00f7 100",
    }
    assert of_it(found) == [TURNED] and len(engine.asked) == 1
    assert found.spec.measures[0].given_in
    by_hand, _ = answer_of(asked(HAND), ASKED[language], language=language)
    assert (float(by_hand.rows[0][0]), of_it(by_hand)) == (2277.48, [])
    assert by_hand.spec == asked(HAND)
    # With no such document, it is what it was.
    plain, _ = answer_of(asked(TAKEN), ASKED[language], IN_CENTS, language=language)
    assert (plain.rows, of_it(plain)) == ([["227748"]], [])
    assert plain.spec == as_written(found.spec) != found.spec


@LANGUAGES
def test_a_question_of_the_cents_themselves_is_answered_in_cents_and_says_so(language: str):
    found, _ = answer_of(asked(TAKEN, excluded_terms=[MONEY.id]), language=language)
    assert (found.engine, found.rows, of_it(found)) == ("queryspec", [["227748"]], [KEPT])
    [note] = [n for n in found.notes if n.code == KEPT]
    assert (note.params["figures"], note.params["kept"]) == ("sum taken", CENTS[language])


def test_words_that_say_it_was_not_converted_are_not_said_of_one_that_is():
    """Its writer was not to say so; where it does, the SQL that ran is what is believed."""
    said = "The sum of the takings, not converted to dollars."
    spec = asked(
        TAKEN,
        reason=f"It adds up every sale. {said}",
        said=[Said(kind="not_converted", value="100", quote="not converted to dollars")],
    )
    found, _ = answer_of(spec)
    assert found.rows == [["2277.48"]] and "not converted" not in json.dumps(
        [n.model_dump() for n in found.notes]
    )
    assert "adds up every sale" in found.reason_shown
    plain, _ = answer_of(spec, view=IN_CENTS)
    assert said in plain.reason_shown


# ---- the question's own numbers --------------------------------------------------------------


@LANGUAGES
@pytest.mark.parametrize("wrote", ["500", "50000"])
def test_a_number_of_the_question_is_compared_in_cents_and_is_no_lost_condition(
    language: str, wrote: str
):
    """Written as the column keeps it, its writer is not told that it lost the 500 the question
    says; written as the question says it, code turns it and says so."""
    question, _ = OVER[language]
    found, engine = answer_of(over(language, wrote), question, language=language)
    assert (found.engine, found.rows, len(engine.asked)) == ("queryspec", [["1"]], 1)
    [kept] = found.spec.filters
    assert isinstance(kept, Condition) and kept.value == "50000"
    assert of_it(found) == ([COMPARED] if wrote == "500" else [])
    # One no column compares is lost in either, and its writer is told of it.
    lost = asked(count(TILL), stated=over(language, wrote).stated)
    _, engine = answer_of(lost, question, language=language)
    assert len(engine.asked) == 2


def test_a_condition_is_looked_for_in_the_unit_its_column_is_kept_in():
    spec, question = over("en", "50000"), OVER["en"][0]
    assert dropped(question, spec) == ["over 500 dollars"]
    assert dropped(question, spec, numbers_given(TOLD, spec)) == []
    assert dropped(question, spec, numbers_given(IN_CENTS, spec)) == ["over 500 dollars"]


@pytest.mark.parametrize("wrote", ["500", "50000"])
def test_the_words_that_keep_rows_by_it_are_kept_by_no_number_of_the_writers_own(wrote: str):
    """What the question says of the amount is what is compared with it, in either unit."""
    records = [Restricting(words="over 500 dollars", by=["till.taken"])]
    spec = over("en", wrote, restricting=records)
    found, engine = answer_of(spec, OVER["en"][0])
    assert (found.rows, len(engine.asked)) == ([["1"]], 1)
    # A number nothing says is its writer's in both.
    _, engine = answer_of(over("en", "70000", restricting=records), OVER["en"][0])
    assert len(engine.asked) == 2


def test_a_limit_the_question_gives_a_word_in_dollars_is_not_the_writers_own():
    from core.query.assumed_words import by_own_limits
    from core.query.untold_values import given

    large = AssumedTerm(
        term="large sales",
        meaning="sales of 500 dollars or more",
        needs_rule=False,
        refers=[TermRef(table=TILL, column="taken")],
    )

    def limits(question: str, value: str, view: KnowledgeSnapshot = TOLD) -> frozenset[str]:
        filters = [on("taken", ">=", value)]
        spec = asked(count(TILL), filters=filters, assumed_terms=[large])
        return by_own_limits(view, question, spec, lambda: given(view, question))

    said, unsaid = "How many large sales of 500 dollars or more?", "How many large sales?"
    assert not limits(said, "50000") and limits(said, "50000", IN_CENTS)
    assert limits(unsaid, "50000") and limits(said, "70000")
    # Said in words: its writer lists the number.
    stated = [Stated(kind="number", quote="five hundred dollars", value=500, op=">=")]
    question = "How many large sales of five hundred dollars or more?"
    spec = asked(
        count(TILL), filters=[on("taken", ">=", "50000")], assumed_terms=[large], stated=stated
    )
    assert not by_own_limits(TOLD, question, spec, lambda: given(TOLD, question))
    assert by_own_limits(
        TOLD, question, spec.model_copy(update={"stated": []}), lambda: given(TOLD, question)
    )


def test_a_persons_own_limit_of_a_defined_word_is_theirs_in_the_unit_it_is_kept_in():
    """The document says 700, the question 500 dollars: 50000 of the column is what it says."""
    from core.query.document_held import document_id
    from core.query.held import HeldDefinition
    from core.query.own_limits import own_limits

    big = HeldDefinition(
        id=document_id("book", "big sale"),
        term="big sale",
        kind="condition",
        table=TILL,
        condition=on("taken", ">=", "70000"),
        words="A big sale is one of 700 dollars or more.",
        whole=True,
    )
    question = "If a big sale is one of 500 dollars or more, how many are there?"

    def own(value: str, view: KnowledgeSnapshot = TOLD) -> bool:
        spec = asked(count(TILL), filters=[on("taken", ">=", value)])
        return big.id in own_limits(view, question, spec, {big.id: big})

    assert own("50000") and own("500")
    assert not own("50000", IN_CENTS) and not own("60000") and not own("70000")


def test_a_number_a_definition_states_is_held_in_the_unit_its_column_is_kept_in():
    from core.query.told_parts import spec_holds, spec_lacks

    says = "A large sale is one of over 500 dollars."
    for wrote, view, lacks in (
        ("50000", TOLD, []),
        ("500", TOLD, []),
        ("50000", IN_CENTS, [500.0]),
        ("700", TOLD, [500.0]),
    ):
        spec = asked(count(TILL), filters=[on("taken", ">", wrote)])
        assert spec_lacks(view, spec, says) == lacks
        assert spec_holds(view, spec, says) is not bool(lacks)
    assert spec_holds(TOLD, spec, "A large sale is a good one.") is None


def test_a_number_told_in_reply_is_held_in_either_unit():
    replied = [{"term": "large sales", "meaning": "sales of over 500 dollars"}]
    for wrote in ("500", "50000"):
        spec = asked(count(TILL), filters=[on("taken", ">", wrote)])
        found, engine = answer_of(spec, "How many large sales?", answered=replied)
        assert (found.rows, len(engine.asked)) == ([["1"]], 1), wrote
        assert of_it(found) == ([COMPARED] if wrote == "500" else [])
    lost = asked(count(TILL), filters=[on("taken", ">", "70000")])
    _, engine = answer_of(lost, "How many large sales?", answered=replied)
    assert len(engine.asked) == 2


def test_what_code_turns_a_unit_by_is_no_number_of_the_questions():
    """A hundred cents to the dollar hold nothing a question says of a hundred."""
    from core.query.metric_choice import _rows_shown
    from core.query.told_parts import spec_lacks, spec_unheld, told_with

    hundred = Stated(kind="number", quote="over 100 dollars", value=100, op=">")
    written = asked(TAKEN, stated=[hundred], **BY_STORE)
    spec = with_units(TOLD, written, []).spec
    assert [g.by for g in spec.measures[0].given_in] == [100]
    says = "How much was taken in sales over 100 dollars?"
    assert dropped(says, spec) == ["over 100 dollars"]
    assert spec_lacks(TOLD, spec, "A large sale is one of over 100 dollars.") == [100.0]
    with told_with([{"term": "large sales", "meaning": "sales of over 100 dollars"}]):
        assert [u.missing for u in spec_unheld(TOLD, spec)] == ["100"]
    # Nor is it a count of rows read by another field too: the first hundred stay that alone.
    first = spec.model_copy(update={"top": Top(n=100), "stated": []})
    assert _rows_shown(first, "the top 100 stores by what was taken") == {100}


# ---- where it cannot be --------------------------------------------------------------------------


@LANGUAGES
def test_a_unit_code_turns_is_no_reason_to_hand_a_question_on(language: str):
    """Its writer lists the rule all the same as what its spec does not hold."""
    said = MONEY.unit.kept.quote
    found, _ = answer_of(asked(TAKEN, rules_unheld=[said]), language=language)
    assert (found.engine, found.rows, of_it(found)) == ("queryspec", [["2277.48"]], [TURNED])
    other = asked(TAKEN, rules_unheld=[said, "Sales of the closed stores are not counted."])
    found, _ = answer_of(other, language=language)
    assert (found.engine, found.rows) == ("direct", [["7"]])


def test_a_figure_no_plan_gives_so_is_never_answered_as_it_is_kept(monkeypatch):
    from core.query import plan as module
    from core.query.plan import PlanRefusal

    whole = module.compile_plan

    def compile_plan(snapshot: Any, spec: QuerySpec, *args: Any, **more: Any) -> Any:
        if spec.measures[0].given_in:
            raise PlanRefusal("plan.unplanned", stage="lower", reason="x")
        return whole(snapshot, spec, *args, **more)

    monkeypatch.setattr(module, "compile_plan", compile_plan)
    found, _ = answer_of(asked(TAKEN))
    assert (found.engine, found.rows) == ("direct", [["7"]])
    [fell] = [f for f in found.fallthrough if f.code == "document.rule_unheld"]
    assert fell.kind == "shape"
    # With no path after it, it says which rule it could not hold and shows no number.
    alone, _ = answer_of(asked(TAKEN), later=[])
    assert alone.status == "not_answerable" and alone.rows == []
    assert MONEY.unit.kept.quote in alone.message
    # One that reads none of those columns is answered.
    items, _ = answer_of(asked(count(TILL)))
    assert (items.engine, items.rows) == ("queryspec", [["7"]]) and of_it(items) == []


# ---- beside the other rules a document says -----------------------------------------------------


def test_the_rows_a_rule_leaves_out_are_told_by_what_the_column_keeps():
    """Sales of less than ten dollars are in no figure: the rule's 1000 is so many cents, whatever
    the question says of a thousand dollars."""
    small = LeftOut(
        document_id="book",
        document="book.md",
        rule=Uncounted(
            statement="s3",
            quote="Sales of less than ten dollars are in no figure.",
            out=on("taken", "<", "1000"),
            by=["Takings", "Sales"],
            tables=[Counted(table=TILL)],
            data=RowsOut(rows=7, out=2),
        ),
    )
    view = known(MONEY)
    rule = GivenRule({"document": "book.md", "kind": "rule", "says": small.rule.quote})
    rule.uncounted = [small]
    view._document_rules.append(rule)
    question = "What were the tips of sales of 1000 items or less?"
    spec = asked(TIPS, count(TILL), filters=[on("items", "<=", "1000")])
    found, _ = answer_of(spec, question, view, engine=Writes([spec.model_dump(mode="json")] * 2))
    assert (found.engine, found.rows) == ("queryspec", [["17.5", "5"]])
    [items, left_out] = found.spec.filters
    assert items.value == "1000" and left_out.none_of[0].value == "1000"
    assert of_it(found) == [TURNED]
    assert "document.rows_left_out" in [n.code for n in found.notes]
    # Given again, and copied by the writer of the question after it, it is as it was.
    again, _ = answer_of(found.spec, question, view, engine=ReplayEngine(found.spec))
    assert (again.rows, again.spec) == (found.rows, found.spec) and of_it(again) == [TURNED]
    copied = as_written(found.spec).model_copy(update={"counted_once": []})
    for one in (copied, found.spec):
        assert with_units(view, one, [question]).compared == ()


# ---- a spec given again, and the question after it ----------------------------------------------


def test_a_spec_computed_again_is_given_as_the_documents_given_now_say():
    first, _ = answer_of(asked(TAKEN))
    before, _ = answer_of(asked(TAKEN), view=IN_CENTS)
    for spec in (first.spec, before.spec):
        again, _ = answer_of(spec, engine=ReplayEngine(spec))
        assert (again.rows, again.sql, of_it(again)) == (first.rows, first.sql, [TURNED])
    # What a writer who was told nothing of units wrote beside it is left as it was, and said.
    ranges = asked(TAKEN, compare=[MeasureCompare(measure=0, op=">", value=600)], **BY_STORE)
    again, _ = answer_of(ranges, engine=ReplayEngine(ranges))
    assert (sorted(again.rows), of_it(again)) == ([["1", "177048"], ["2", "50700"]], [KEPT])
    # One that asked back, and is answered now for the first time, was told of them.
    resumed, _ = answer_of(ranges, engine=ReplayEngine(ranges, resumed=True))
    assert (resumed.rows, of_it(resumed)) == ([["1", "1770.48"]], [TURNED])
    # Its document taken out of the project, what was turned by it stays so, as the spec says.
    without, _ = answer_of(first.spec, view=IN_CENTS, engine=ReplayEngine(first.spec))
    assert (without.rows, of_it(without)) == ([["2277.48"]], [])


@LANGUAGES
def test_the_question_after_it_keeps_what_it_edits_and_is_given_so_itself(language: str):
    question, _ = OVER[language]
    first, _ = answer_of(over(language, "500"), question, language=language)
    then_asked = {"en": "By store?", "ko": "매장별로는?", "ja": "店舗別では"}[language]
    before = PreviousAnswer(
        question=question, engine="queryspec", sql=first.sql, spec=as_written(first.spec)
    )
    # By store: the condition as it was shown it, in cents.
    spec = asked(count(TILL), TIPS, filters=first.spec.filters, dimensions=[by(TILL, "store_id")])
    with following(before):
        then, engine = answer_of(
            spec,
            then_asked,
            engine=Edits([(spec.model_dump(mode="json"), [])]),
            language=language,
        )
    assert (then.rows, len(engine.asked)) == ([["1", "1", "5.0"]], 1)
    assert of_it(then) == [TURNED]


@pytest.mark.parametrize("says", ["Amounts are displayed in US dollars to two decimal places."])
def test_cents_are_shown_as_no_dollars(says: str):
    """The document gives money in dollars: an amount shown as it is kept is not so many of them,
    and one that is turned is what it is without the sign."""
    from core.query.kept_units import Units
    from core.query.money_display import usd_columns
    from core.query.plan import compile_plan

    dollar = GivenRule({"document": "book.md", "kind": "rule", "says": says})
    till = IN_CENTS.table(TILL)
    named = [
        c.model_copy(update={"label": "Payment amount"}) if c.name == "taken" else c
        for c in till.columns
    ]
    tables = [till.model_copy(update={"columns": named})]
    tables += [t for t in IN_CENTS.tables if t.id != TILL]
    shop = IN_CENTS.model_copy(update={"tables": tables})
    spec = asked(TAKEN, count(TILL))

    def signed(view: KnowledgeSnapshot, one: Units | None = None) -> set[int]:
        view._document_rules.append(dollar)
        sql = compile_plan(view, one.spec if one is not None else spec).sql
        return usd_columns(view, sql, ["taken", "sales"])

    assert signed(known(view=shop)) == {0}  # as it was: every amount is taken for dollars
    assert signed(known(MONEY, view=shop)) == set()
    turned = with_units(known(MONEY, view=shop), spec, ())
    assert turned.turned and signed(known(MONEY, view=shop), turned) == set()


# ---- what its writer reads ----------------------------------------------------------------------


def test_a_writer_is_told_of_the_units_code_turns_and_of_nothing_where_there_are_none():
    """The request of a project no such rule is given is the one it was, to the letter."""
    from core.prompts import text

    piece = text("query/intent/given-units")
    unmarked = IN_CENTS.model_copy()
    unmarked._document_rules = [{**x} for x in TOLD._document_rules]  # type: ignore[misc]
    of_itself = known(unit("taken", given=None))
    for view in (IN_CENTS, unmarked, of_itself, known()):
        assert piece not in system_for(view) and "given_by_code" not in str(catalog(view))
    assert system_for(TOLD) == system_for(unmarked) + piece
    assert catalog(of_itself) == catalog(unmarked)
    first, money = catalog(TOLD)["document_rules"]
    assert first == unmarked._document_rules[0] and [*money] == [
        "document",
        "kind",
        "given_by_code",
        "columns",
        "kept_in",
        "given_in",
        "turned_by",
        "says",
    ]
    assert catalog(TOLD) == catalog(unmarked) | {"document_rules": [first, money]}
    # The names it is told by are those of the rule beside it.
    assert all(f"`{key}`" in piece for key in [*money][2:7])
