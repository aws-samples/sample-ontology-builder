"""A question that holds a row to two things where a document says its rows have one, on the
answer path (core/query/route_rules.held_to_two, answer._told_of_two): the staff's store 1 and
the copy's store 2, which no row meets as of one store. It asks of the two, or its writer kept
the condition of the question before beside its own ("지점 1의 대여 건수", then "지점 2는?"). The
writer is told so once, in the words of two values asked of one column: what it leaves out then
was not meant, and what it writes again is of two things.

The rentals are test_route_rules' own: 60 at store 1 by the staff, 50 of them of copies of store
2, and 10 at store 2."""

import pytest
from test_query_semantics import TODAY, _plain, _ran, column
from test_restated_rows import NoModel, Writes, codes, concept
from test_route_rules import (
    BY_COPY,
    BY_STAFF,
    BY_THE_STAFF,
    CITY_1,
    COPYS,
    COUNT,
    OF_COPY,
    OF_STAFF,
    STAFFS,
    TO_STORE,
    TWO_THINGS,
    by_store,
    by_the_store,
    of,
    of_the_store,
    rented,
    ruled,
)

from core.analysis.athena import QueryResult
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import Concept, ConceptBinding
from core.query.answer import _told_of_two, answer
from core.query.engines import ReplayEngine
from core.query.previous_answer import PreviousAnswer, following
from core.query.refusals import KO
from core.query.spec import Condition, ConditionTree
from core.query.spec_attempt import AttemptState
from core.query.spec_edit import SpecEdit

CODE = "spec.contradiction"
FACT = pytest.mark.parametrize("fact", [True, False], ids=["read as one", "parted"])
RULE = pytest.mark.parametrize("rule", BY_THE_STAFF)


def known_by(rule, fact, *others, **structure):
    """The knowledge with the document's rule (and what `others` say): as the analysis read the
    relations as one, or found them two."""
    told, parted, _ = rented()
    known = ruled(told if fact else parted, BY_THE_STAFF[rule], *others, **structure)
    said = "대여의 지점은 처리한 직원의 소속 매장으로 본다."
    known._document_definitions = [
        DocumentDefinition(word="대여의 지점", meaning=said, **vars(d))
        for d in known._document_definitions
    ]
    return known


def asked(known, question, *specs, before=None, engine=None):
    """The answer of a writer giving `specs` in turn, the last again, each an edit of the answer
    `before` where one is given; and what the writer was asked."""
    tables = rented()[2]

    def run_sql(_table, sql, *_checked):
        rows = [[None if v is None else str(_plain(v)) for v in row] for row in _ran(tables, sql)]
        return QueryResult(columns=[], rows=rows, scanned_bytes=0)

    edit = SpecEdit(edits_previous=True) if before else None
    writer = engine or Writes(list(specs), edit)
    shown = PreviousAnswer(question="?", engine="queryspec", sql="SELECT 1", spec=before)
    with following(shown if before else None):
        found = answer(
            question,
            known,
            client=NoModel(),
            model_id="m",
            engine=writer,
            run_sql=run_sql,
            today=TODAY,
            check=False,
        )
    return found, getattr(writer, "asked", [])


def counts(found):
    return sorted(tuple(map(int, row)) for row in found.rows)


def held(store, copys):
    """The rentals of the staff's store, and of copies of another."""
    return by_store(filters=[of(OF_STAFF, store), of(OF_COPY, copys)])


def its_column(rule, named=True):
    """The rule's own column, the one its writer is told of: by the rule's relation, or by none it
    names."""
    said = BY_THE_STAFF[rule]
    return {"table": said["table"], "column": "store_id", "via": said["via"] if named else []}


def rentals_of(*each):
    """The rentals counted of each of these conditions."""
    return [COUNT.model_copy(update={"label": f"n{i}", "filters": f}) for i, f in enumerate(each)]


def alone(before, keep):
    """Store 2 asked of after `before`, whose condition is kept, or left out."""
    kept = before.filters if keep else []
    return before.model_copy(update={"filters": [*kept, of(OF_COPY, 2)]})


def beside(before, keep):
    """Store 2 asked of beside what `before` counts, whose condition is kept of both, or is that
    figure's alone."""
    [counted] = before.measures
    kept, own = (before.filters, []) if keep else ([], before.filters)
    figures = [
        counted.model_copy(update={"label": "지점 1", "filters": own}),
        counted.model_copy(update={"label": "지점 2", "filters": [of(OF_COPY, 2)]}),
    ]
    return before.model_copy(update={"filters": kept, "measures": figures})


# A question after "지점 1의 대여 건수": as its writer says it, what it counts without the
# condition of the one before, and of the two stores.
THEN = {"지점 2는?": (alone, (10,), (50,)), "지점 2의 것도 함께": (beside, (60, 10), (60, 50))}


@FACT
@RULE
@pytest.mark.parametrize("then", THEN)
def test_a_condition_kept_of_the_question_before_is_told_of_once(then, rule, fact):
    """2026-12-26: the 50 rentals of store 2's copies by the staff of store 1 were the answer to
    "지점 2는?", where store 2 has 10."""
    known = known_by(rule, fact)
    first, _ = asked(known, "지점 1의 대여 건수", by_store(filters=[of(OF_COPY, 1)]))
    assert counts(first) == [(60,)]
    writes, without, of_two = THEN[then]
    kept, left = writes(first.spec, True), writes(first.spec, False)

    found, sent = asked(known, then, kept, left, before=first.spec)
    assert (counts(found), len(sent)) == ([without], 2)
    again, sent_again = asked(known, then, kept, before=first.spec)
    assert (counts(again), len(sent_again)) == ([of_two], 2)
    assert "answer.retried_compile" in codes(found) and "answer.retried_compile" in codes(again)

    # In the words the compiler refuses two values of one column in, beside what it wrote itself.
    column = "{table}.{column}".format(**its_column(rule))
    for shown, said in (sent[1].failed, sent_again[1].failed):
        assert (shown, said) == (kept, f"[{CODE}] {KO[CODE].format(column=column)}")


@FACT
@RULE
@pytest.mark.parametrize("named", [(True, True), (False, True), (False, False)], ids=str)
def test_the_two_said_again_by_the_column_it_was_told_of_are_the_two(named, rule, fact):
    """2026-12-26: written again as they were then shown to it, by the rule's own column, they were
    refused, and failed inside where only one of them named the relation."""
    known = known_by(rule, fact)
    ones, twos = (of(its_column(rule, n), store) for store, n in zip((1, 2), named, strict=True))
    for first in (held(1, 2), by_store(filters=OTHERWISE[0])):
        for again in ([ones, twos], [twos, ones], [ConditionTree(all_of=[ones, twos])]):
            found, sent = asked(known, "?", first, by_store(filters=again))
            assert (counts(found), len(sent)) == ([(50,)], 2)
    # Beside the rentals of store 1, which are the rule's however it writes them.
    each = ((of(OF_STAFF, 1), held(1, 2).filters), (ones, [ones, twos]))
    beside_it = [by_store(filters=[], measures=rentals_of([one], two)) for one, two in each]
    found, sent = asked(known, "?", *beside_it)
    assert (counts(found), len(sent)) == ([(60, 50)], 2)


@FACT
@RULE
def test_the_figures_beside_the_one_of_two_are_of_one(rule, fact):
    """Of store 1, of those the ones of copies of store 2, and of store 2. 2026-12-26: 10, 50 and
    60, each by the copy's for the second's sake, where it was told of the second alone."""
    known = known_by(rule, fact)
    each = rentals_of([of(OF_COPY, 1)], held(1, 2).filters, [of(OF_COPY, 2)])
    for figures, count in ((each, (60, 50, 10)), (each[:2], (60, 50))):
        spec = by_store(filters=[], measures=figures)
        found, sent = asked(known, "?", spec)
        assert (counts(found), len(sent)) == ([count], 2)
        again, _ = asked(known, "?", engine=ReplayEngine(found.spec))
        assert counts(again) == [count]


@FACT
def test_a_figure_of_other_rows_beside_the_two_said_again_is_as_it_is(fact):
    """The staff of store 2, who are no rentals: the rule says nothing of whose store theirs is."""
    known, column = known_by("the staff's", fact), its_column("the staff's")
    staff = COUNT.model_copy(update={"table": "dw.staff", "filters": [of(OF_STAFF, 2)]})
    two, again = held(1, 2).filters, [of(column, 1), of(column, 2)]
    each = [by_store(filters=[], measures=[*rentals_of(f), staff]) for f in (two, again)]
    found, sent = asked(known, "?", *each)
    assert (counts(found), len(sent)) == ([(50, 1)], 2)


@FACT
@RULE
def test_one_of_the_two_or_another_by_that_column_is_what_it_says(rule, fact):
    known, column = known_by(rule, fact), its_column(rule)
    for store, count in ((1, 60), (2, 10)):
        found, sent = asked(known, "?", held(1, 2), by_store(filters=[of(column, store)]))
        assert (counts(found), len(sent)) == ([(count,)], 2)
    # Beside those of a copy's store, it is the staff's: two figures, each of its own.
    each = rentals_of([of(column, 2)], [of(OF_COPY, 2)])
    found, _ = asked(known, "?", held(1, 2), by_store(filters=[], measures=each))
    assert counts(found) == [(10, 60)]
    # Two it was not told of, and two rows of which it does not say whose is which.
    both = [of(column, 1), of(column, 2)]
    crossed = by_store(filters=[], measures=rentals_of(held(1, 2).filters, held(2, 1).filters))
    for first, again in (
        (held(1, 2), by_store(filters=[of(column, 1), of(column, 3)])),
        (crossed, by_store(filters=[], measures=rentals_of(both, both))),
    ):
        found, _ = asked(known, "?", first, again)
        assert (found.status, found.refusal.code) == ("failed", CODE)


def test_it_is_shown_what_it_wrote_and_not_what_a_word_of_it_was_read_as():
    """ "본점" is a word of the business for the staff's store 1: that condition is the code's."""
    known = known_by("the staff's", False)
    main = concept("본점", {**OF_STAFF, "op": "=", "value": "1"}, on="dw.staff")
    known.terms = [*known.terms, main]
    written = by_store(filters=[of(OF_COPY, 2)], used_terms=["본점"])
    found, sent = asked(known, "본점의 대여 가운데 사본의 지점이 2인 것", written)
    assert (counts(found), len(sent), sent[1].failed[0]) == ([(50,)], 2, written)


@RULE
@pytest.mark.parametrize("two", TWO_THINGS)
def test_two_things_a_question_tells_apart_are_not_asked_about(two, rule):
    """By both, a figure of each, the two compared: they can be of two alone. One row held to two
    may be of one, said wrong."""
    spec, expected = TWO_THINGS[two]
    for fact in (True, False):
        found, sent = asked(known_by(rule, fact), "?", spec)
        told = [r.failed[1] for r in sent[1:] if CODE in r.failed[1]]
        assert (counts(found), len(told)) == (expected, two.startswith("one "))


@FACT
@RULE
def test_a_question_kept_is_given_again_as_it_was_with_no_one_to_tell(rule, fact):
    known = known_by(rule, fact)
    kept, _ = asked(known, "직원의 지점이 1이고 사본의 지점이 2인 대여", held(1, 2))
    found, _ = asked(known, "?", engine=ReplayEngine(kept.spec))
    assert counts(kept) == counts(found) == [(50,)]
    assert "answer.retried_compile" not in codes(found)


@FACT
@RULE
def test_two_stores_are_nothing_to_tell_of_where_no_rule_says_they_are_one(rule, fact):
    """No document, one of some of the rentals, or two that disagree: each is as it is written."""
    known = known_by(rule, fact)
    none = known.model_copy()
    none._document_definitions = []
    some = known_by(rule, fact, unmapped=["온라인 대여"])
    for view in (none, some, known_by(rule, fact, COPYS)):
        found, sent = asked(view, "?", held(1, 2))
        assert (counts(found), len(sent)) == ([(50,)], 1)


@FACT
@RULE
def test_two_relations_named_to_the_rules_own_column_are_two_things_said(rule, fact):
    """The store of the staff and the store of the copy, each by its name: no rule reads the second
    otherwise where it is of the store's own column, and there is nothing to ask."""
    named = [
        of_the_store(*way).model_copy(update={"value": str(store)})
        for store, way in ((1, TO_STORE), (2, BY_COPY))
    ]
    known, turns = known_by(rule, fact), 1 if rule == "the store's" else 2
    found, sent = asked(known, "?", by_store(filters=named))
    assert (counts(found), len(sent)) == ([(50,)], turns)
    # Named in one figure, the copy's is what that one calls the store, and it says 2 of it twice.
    each = rentals_of([of(OF_COPY, 1)], [*named, of(OF_COPY, 2)])
    found, sent = asked(known, "?", by_store(filters=[], measures=each))
    assert (counts(found), len(sent)) == ([(60, 50)], turns)


def test_a_store_that_names_no_relation_is_asked_about_and_nothing_is_told_of():
    """Which it is by is the person's to say, before what no row meets is known."""
    known = known_by("the store's", fact=False)
    ones = of_the_store().model_copy(update={"value": "1"})
    found, sent = asked(known, "?", by_store(filters=[ones, of(OF_COPY, 2)]))
    assert (found.status, found.clarification is not None) == ("needs_clarification", True)
    assert len(sent) == 1


def test_of_two_rules_each_is_told_of_in_turn():
    """A document says whose store a rental's is, and whose city: no row meets, as of one, what is
    said of either."""
    by_city = {"table": "dw.store", "column": "city", "via": TO_STORE, "concept": "city"}
    known = known_by("the staff's", True, STAFFS | by_city)
    held_in = [ConceptBinding(table=t, columns=["city"]) for t in ("dw.store", "dw.inventory")]
    known.concepts = [*known.concepts, Concept(name="city", label="도시", bindings=held_in)]
    known.tables = [
        t.model_copy(update={"columns": [*t.columns, column("city", "string", "dimension")]})
        if t.id == "dw.inventory"
        else t
        for t in known.tables
    ]
    cities = [
        CITY_1.model_copy(update={"via": TO_STORE}),
        Condition(table="dw.inventory", column="city", op="=", value="city 2"),
    ]
    spec = by_store(filters=[*held(1, 2).filters, *cities])
    state, told = AttemptState(known, written=spec), []
    for attempt in range(3):  # one more than there are rules: each is told of once
        if (state := _told_of_two(state, spec, attempt)) is None:
            break
        told.append(state.last_refusal.params["column"])
    assert told == ["dw.staff.store_id", "dw.store.city"]


# The two stores as another reading may write them: each through the store, or as a list.
OTHERWISE = [
    [of_the_store(*TO_STORE).model_copy(update={"value": "1"}), of(OF_COPY, 2)],
    [Condition(**OF_STAFF, op="=", value="1"), Condition(**OF_COPY, op="=", value="2")],
    [ConditionTree(all_of=[of(OF_COPY, 2)]), of(OF_STAFF, 1)],
]


@FACT
@RULE
@pytest.mark.parametrize("otherwise", OTHERWISE, ids=["the store's", "one value", "a tree"])
def test_the_same_two_written_another_way_are_what_it_was_told_of(otherwise, rule, fact):
    known, again = known_by(rule, fact), by_store(filters=otherwise)
    for specs in ((held(1, 2), again), (again, held(1, 2))):
        found, sent = asked(known, "?", *specs)
        assert (counts(found), len(sent)) == ([(50,)], 2)


@FACT
@RULE
def test_others_it_writes_are_told_of_in_the_turns_left_then_refused(rule, fact):
    """The last of them, that no row meets, as the compiler refuses two values of one column."""
    known, column = known_by(rule, fact), its_column(rule)
    for last, count in ((3, 0), (2, 50)):  # each it was told of already
        by_the_rule = by_store(filters=[of(column, 1), of(column, last)])
        for again in (held(1, last), by_the_rule):
            found, sent = asked(known, "?", held(1, 2), held(1, 3), again)
            assert (counts(found), len(sent)) == ([(count,)], 3)
    found, sent = asked(known, "?", *(held(1, copys) for copys in range(2, 9)))
    refused, _ = asked(known, "?", by_store(filters=[of(column, store) for store in (1, 2)]))
    assert len(sent) == 3 and refused.refusal.code == CODE
    for said in ("status", "refusal", "message", "fallthrough", "rows"):
        assert getattr(found, said) == getattr(refused, said)


@FACT
@RULE
def test_the_turn_it_is_told_in_is_no_other_mistakes(rule, fact):
    known = known_by(rule, fact)
    wrong = by_store(filters=[Condition(table="dw.staff", column="shop", op="=", value="1")])
    for specs in ((held(1, 2), wrong, held(1, 2)), (wrong, held(1, 2), held(1, 2))):
        found, sent = asked(known, "?", *specs)
        assert (counts(found), len(sent)) == ([(50,)], 3)


def test_a_relation_repaired_is_answered_as_it_was_repaired():
    """The one relation a writer is asked to write again (via_repair) is all it may: of the two
    stores the breakdown it was in tells apart no more, nothing is left to ask."""
    known = known_by("the store's", fact=True)

    def by_both(*via):
        return held(1, 2).model_copy(update={"dimensions": [by_the_store(*via), BY_STAFF]})

    found, sent = asked(known, "?", by_both("no relation"), by_both(*TO_STORE))
    assert (counts(found), len(sent)) == ([(1, 1, 50)], 2)
