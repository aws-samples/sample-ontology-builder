"""A project's default filter its asker may not read (query/withheld_defaults.py). A person set it
for everyone who asks; what it says is a document's, or of a column kept from the asker. Their
question is counted as anyone's is, whichever path answers it, and they are told that it was and
nothing it says: neither they nor a model that writes for them.

Synthetic: test_default_filter's devices and tickets of two customers, c-001 the default. Beside
them, what SQL counts is held to the same SQL over data that holds the default's rows alone."""

import json
import sys
from dataclasses import fields, replace
from datetime import date
from pathlib import Path

import pytest

from core.analysis.athena import QueryResult
from core.knowledge.impact import Asked, reread
from core.knowledge.model import Concept, ConceptBinding, TermRef
from core.knowledge.sql import hidden_rule_reads
from core.query import withheld_defaults
from core.query.answer import _later_counter, _later_outside, answer
from core.query.asked_words import asked as asked_words
from core.query.default_filter import default_filter_notes, with_default_filters
from core.query.direct import answer_directly
from core.query.explore import Explore, held_now
from core.query.explored import Premise
from core.query.firewall import DataScope, guard_sql, source_columns, visible
from core.query.notes import note
from core.query.path import Path as LaterPath
from core.query.path import PathAnswer
from core.query.plan import PlanCompiled, PlanRefusal, PointCheck, answer_rows, compile_plan
from core.query.plan.errors import ResolveError
from core.query.previous_answer import PreviousAnswer, following, payload
from core.query.read import answer_read
from core.query.refusals import to_person
from core.query.spec import (
    Condition,
    Dimension,
    InnerQuery,
    Measure,
    QuerySpec,
    RelativePeriod,
    RowsIn,
)
from core.query.spec_attempt import read_scope
from core.query.withheld_defaults import Unreached, held_sql, names, unheld_in

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parents[2] / "application" / "tests"))
from test_chosen_relationship import SENDER, again, took
from test_default_filter import (
    BY_CUSTOMER,
    DEVICES,
    IS_DONE,
    MOVED,
    NAMED_BY_A_LINE,
    ORDER,
    ORDER_ROWS,
    ORDERED,
    ORDERED_IN_JUNE,
    OWN,
    REGION_A,
    ROWS,
    SERVICES,
    SVC_X,
    THEIR_ORDERS,
    TICKETS,
    T,
    Writing,
    WritingAfter,
    _each_region,
    _refer,
    _regions,
    classed,
    devices,
    every,
    knowing,
    left_out,
    lines_of,
    orders_and_lines,
    ours,
)
from test_default_filter import OURS as OUR_COMPANY
from test_explore import Writer, look, record, results
from test_join_choices import CLIENTS, of_gold, post
from test_join_choices import answered as by_relationship
from test_other_date import HELD, asks
from test_other_date import KNOWN as LESSONS
from test_other_date import LISTED as PUT_UP
from test_other_date import _ask as of_lessons
from test_query_semantics import _plain, _ran, column, join, loaded, snapshot, table
from test_scope_choice import QUESTION as WHOSE
from test_scope_choice import _asked as asked_whose
from test_scope_choice import _picked as picked_of

POLICY = "document:policy"
APPLIED, UNREACHED = "scope.default_withheld", "scope.default_withheld_unreached"
UNAPPLIED = "scope.default_withheld_unapplied"
PLAIN = "svc-x 디바이스 수"
# What the default says, none of which its asker may be told: words no prompt has of its own.
WORD, MEANING = "쟈랑구역", "쟈랑구역은 우리가 맡은 고객사"
SAID = (WORD, "c-001")


def of_policy(known):
    """The knowledge with its default filters said by a document, in its words."""
    said = {"source": f"{POLICY}#1", "term": WORD, "meaning": MEANING}
    terms = [t.model_copy(update=said) if t.default_filter else t for t in known.terms]
    return known.model_copy(update={"terms": terms})


def seen_by(known, *, reads=False, denied=()):
    """What a person of every table sees: one who may read the document, or may not."""
    documents = frozenset({POLICY}) if reads else frozenset()
    tables = frozenset(t.id for t in known.tables)
    scope = DataScope(tables=tables, documents=documents, denied_columns=frozenset(denied))
    return visible(known, scope)


KNOWN = of_policy(knowing())
READER, ASKER = seen_by(KNOWN, reads=True), seen_by(KNOWN)


def read(view, spec, question=PLAIN, edits=None):
    """The spec as the answer path reads it within the asker's scope, and what it says of it."""
    kept = []
    found = read_scope(view, spec, question, lambda _: None, [], kept.append, edits)
    assert found.asking is None
    # What is kept of the reading, should it fail after this, is counted by all that its answer is.
    assert sorted(kept[-1].defaulted) == sorted(found.spec.defaulted)
    return found.spec, [*default_filter_notes(view, found.spec), *found.notes]


def counted(view, spec, rows=ROWS):
    compiled = compile_plan(view, spec, today_is=T)
    own, _ = answer_rows(compiled, [list(r) for r in _ran(loaded(KNOWN, rows), compiled.sql)])
    return sorted(tuple(_plain(v) for v in r) for r in own)


def codes(notes):
    return [n.code for n in notes if n.code.startswith("scope.default")]


def told(*parts) -> str:
    return json.dumps(
        [p.model_dump(mode="json") if hasattr(p, "model_dump") else p for p in parts],
        ensure_ascii=False,
        default=str,
    )


def says_none(*parts, but=()):
    said = told(*parts)
    return not [w for w in SAID if w not in but and w in said]


TICKETS_COUNTED = QuerySpec(
    answerable=True, measures=[Measure(table=TICKETS, aggregation="count", label="n")]
)
INNER = QuerySpec(
    answerable=True,
    over=InnerQuery(
        measures=[Measure(table=TICKETS, aggregation="count", label="t")],
        dimensions=[Dimension(table=TICKETS, column="device_id", label="d")],
    ),
    measures=[Measure(table="over", aggregation="sum", column="m0", label="n")],
)
LISTED = QuerySpec(
    answerable=True,
    dimensions=[Dimension(table=DEVICES, column="device_id", label="디바이스"), BY_CUSTOMER],
    filters=[SVC_X],
)


@pytest.mark.parametrize(
    ("question", "spec"),
    [
        (PLAIN, devices()),
        ("티켓 수", TICKETS_COUNTED),
        ("디바이스마다 센 티켓 수의 합", INNER),
        ("svc-x 디바이스 목록", LISTED),
        ("티켓이 있는 svc-x 디바이스 수", devices(rows_in=[RowsIn(table=TICKETS, within="ever")])),
        ("c-001의 svc-x 디바이스 수", devices()),
    ],
)
def test_who_may_not_read_it_is_counted_as_who_may_and_is_told_only_that_it_was(question, spec):
    read_by, said = read(READER, spec, question)
    asked, noted = read(ASKER, spec, question)
    assert {*codes(said)} == {"scope.default_filter"} and codes(noted) == [APPLIED]
    theirs, plan = compile_plan(READER, read_by, today_is=T), compile_plan(ASKER, asked, today_is=T)
    assert plan.sql == theirs.sql
    assert counted(ASKER, asked) == counted(READER, read_by) != counted(ASKER, spec)
    # What is shown is the question as they asked it: the same query without the default.
    assert plan.checked_sql == compile_plan(ASKER, spec, today_is=T).sql
    assert says_none(asked, noted, plan.checked_sql, plan.explain, plan.explain_json)
    # Nor is it in what they see of the knowledge, whatever is made of that.
    assert says_none(ASKER.model_dump(mode="json", exclude={"tables"}))
    assert withheld_defaults.names(read_by) == [] and len(names(asked)) == 1


@pytest.mark.parametrize(
    ("question", "spec"),
    [
        ("c-002의 svc-x 디바이스 수", devices()),
        ("svc-x 디바이스 수", devices(OWN.model_copy(update={"value": "c-002"}))),
        ("전체 고객사의 svc-x 디바이스 수", devices(scopes=[every("고객사", "전체 고객사")])),
        ("svc-x 디바이스 수", devices(dimensions=[BY_CUSTOMER])),
    ],
)
def test_a_question_of_other_rows_is_counted_as_it_asks_and_nothing_is_said_of_it(question, spec):
    asked, noted = read(ASKER, spec, question)
    assert codes(noted) == [] and names(asked) == []
    read_by, _ = read(READER, spec, question)
    assert (
        compile_plan(ASKER, asked, today_is=T).sql == compile_plan(READER, read_by, today_is=T).sql
    )


def test_one_its_own_condition_holds_already_hides_nothing():
    own = devices(OWN)
    asked, noted = read(ASKER, own, "c-001의 svc-x 디바이스 수")
    assert asked == own and codes(noted) == []


def test_a_default_every_asker_may_read_is_said_as_it_was():
    known = knowing()
    for view in (known, seen_by(known), READER):
        asked, noted = read(view, devices())
        assert asked == with_default_filters(view, devices(), PLAIN)
        assert codes(noted) == ["scope.default_filter"] and not view._withheld_defaults


# What decides it is what they see: no answer tells which words are the default's.


@pytest.mark.parametrize("word", [WORD, "뷁뷁"])
def test_its_own_word_is_read_as_a_word_that_is_nobody_s(word):
    asked, noted = read(
        ASKER, devices(scopes=[left_out(word, f"{word} 제외")]), f"{word} 제외 svc-x 디바이스 수"
    )
    assert codes(noted) == [APPLIED] and counted(ASKER, asked) == [(2,)]


CUSTOMER = (f"{DEVICES}.customer_id", f"{TICKETS}.customer_id")
KEPT = seen_by(KNOWN, reads=True, denied=CUSTOMER)


def test_one_of_a_column_kept_from_them_is_read_for_the_count_alone():
    # They may read the document, and not the column it is of: the default is theirs no more.
    asked, noted = read(KEPT, devices())
    plan = compile_plan(KEPT, asked, today_is=T)
    assert codes(noted) == [APPLIED] and counted(KEPT, asked) == [(2,)]
    assert "customer_id" in plan.sql and "customer_id" not in told(plan.checked_sql, asked, noted)
    assert says_none(asked, noted, plan.checked_sql, plan.explain)
    # What runs reads the column for that alone; what they ask does not.
    assert hidden_rule_reads(KEPT)[DEVICES] == ("s", {"customer_id"})
    guard_sql(plan.checked_sql, source_columns(KEPT, "s"))
    # No SQL another path writes can be given it.
    loose = "SELECT count(*) AS n FROM dw.devices"
    with pytest.raises(Unreached) as unreached:
        held_sql(KEPT, PLAIN, {DEVICES}, loose)
    assert unreached.value.however and unheld_in(KEPT, PLAIN, {DEVICES}, loose)
    assert not unheld_in(READER, PLAIN, {DEVICES}, loose)  # said by what says it of any default


@pytest.mark.parametrize("scopes", [[every("고객사", "전체 고객사")], [every("뷁뷁", "전체 뷁뷁")]])
def test_the_name_and_the_values_of_a_column_kept_from_them_decide_nothing(scopes):
    for value in ("c-002", "c-999"):
        question = f"{scopes[0].quote} {value} svc-x 디바이스 수"
        asked, noted = read(KEPT, devices(scopes=scopes), question)
        assert codes(noted) == [APPLIED] and counted(KEPT, asked) == [(2,)]


def test_a_part_of_it_they_see_is_said_by_its_words_and_the_whole_is_held():
    # The tickets' customer is theirs to read, the devices' is not.
    [term] = KNOWN.terms
    known = knowing(term.model_copy(update={"synonyms": ["우리쪽"]}))
    reader, part = seen_by(known, reads=True), seen_by(known, reads=True, denied=CUSTOMER[:1])
    both = devices(rows_in=[RowsIn(table=TICKETS, within="ever")])
    for question in ("티켓이 있는 svc-x 디바이스 수", f"{WORD}의 티켓이 있는 svc-x 디바이스 수"):
        asked, noted = read(part, both, question)
        assert {*codes(noted)} == {"scope.default_filter", APPLIED}
        theirs, _ = read(reader, both, question)
        assert counted(part, asked) == counted(reader, theirs) == [(1,)]
    # Of what they see alone, all of it is said, and left to what says so of any default.
    asked, noted = read(part, TICKETS_COUNTED, "티켓 수")
    assert codes(noted) == ["scope.default_filter"] and names(asked) == []
    loose = "SELECT count(*) AS n FROM dw.tickets"
    assert held_sql(part, "티켓 수", {TICKETS}, loose) == loose
    # Its words are those they see: turned away, they lift it for them as for anyone.
    for word in (WORD, "우리쪽"):
        turned = both.model_copy(update={"scopes": [left_out(word, f"{word} 제외")]})
        asked, noted = read(part, turned, f"{word} 제외 티켓이 있는 svc-x 디바이스 수")
        assert codes(noted) == ["scope.default_filter_lifted"] and names(asked) == []


def test_another_word_they_see_for_a_value_of_its_column_asks_for_that():
    second = ours(
        marked=False, refers=[TermRef(table=DEVICES, column="customer_id", values=["c-002"])]
    )
    second.term = "둘째 고객"
    view = seen_by(of_policy(knowing(ours(), second)))
    asked, noted = read(view, devices(), "둘째 고객의 svc-x 디바이스 수")
    assert codes(noted) == [] and names(asked) == []
    loose = "SELECT count(*) AS n FROM dw.devices"
    assert held_sql(view, "둘째 고객의 디바이스 수", {DEVICES}, loose) == loose
    assert held_sql(view, "디바이스 수", {DEVICES}, loose) != loose


def test_of_two_columns_of_a_table_kept_from_them_it_is_held_by_both():
    of_active = [
        TermRef(table=DEVICES, column="customer_id", values=["c-001"]),
        TermRef(table=DEVICES, column="state", values=["ACTIVE"]),
    ]
    denied = (f"{DEVICES}.customer_id", f"{DEVICES}.state")
    view = seen_by(of_policy(knowing(ours(refers=of_active))), denied=denied)
    asked, _ = read(view, devices())
    more = [("d6", "c-001", "svc-x", "INACTIVE"), ("d7", "c-002", "svc-x", "INACTIVE")]
    assert counted(view, asked, ROWS | {DEVICES: [*ROWS[DEVICES], *more]}) == [(2,)]


def test_of_a_table_kept_from_them_too_it_is_held_on_those_they_read():
    scope = DataScope(tables=frozenset({DEVICES, SERVICES}), documents=frozenset())
    view = visible(KNOWN, scope)
    asked, noted = read(view, devices())
    assert codes(noted) == [APPLIED] and counted(view, asked) == [(2,)]
    # Of none they read, it says nothing of what they ask.
    of_tickets = ours(refers=[TermRef(table=TICKETS, column="customer_id", values=["c-001"])])
    elsewhere = visible(of_policy(knowing(of_tickets)), scope)
    asked, noted = read(elsewhere, devices())
    assert asked == devices() and codes(noted) == []


def test_its_name_is_of_all_that_it_is_so_no_part_of_it_is_enough_to_make_it_again():
    [term] = KNOWN.terms
    first, *more = term.refers
    others = [
        ("other", term),
        *(
            ("p", term.model_copy(update=said))
            for said in (
                {"term": "뷁뷁"},
                {"source": "document:other#1"},
                {"documents": ["other"]},
                {"refers": [first]},
                {"refers": [first.model_copy(update={"values": ["c-002"]}), *more]},
                {"refers": [first.model_copy(update={"column": "service"}), *more]},
                {"refers": [first.model_copy(update={"table": SERVICES}), *more]},
            )
        ),
    ]
    named = {withheld_defaults.name_of(*of) for of in [("p", term), *others]}
    assert len(named) == len(others) + 1 and says_none(sorted(named))
    turned = term.model_copy(update={"refers": term.refers[::-1]})
    assert withheld_defaults.name_of("p", turned) == withheld_defaults.name_of("p", term)


# Beside a default they may read, of the same orders: those done, and (theirs to read or not) those
# of our customer.
DONE = ours(refers=[TermRef(table=ORDER, column="status", values=["done"])])
DONE.term = "끝난 주문"
OURS_ALONE = ours(refers=[THEIR_ORDERS]).model_copy(
    update={"term": WORD, "meaning": MEANING, "source": f"{POLICY}#1"}
)
BY_MOVED = ORDERED_IN_JUNE | {"column": ORDERED | {"via": [MOVED]}}


@pytest.mark.parametrize(
    ("spec", "twice"),
    [
        *(
            (NAMED_BY_A_LINE[read][0], False)
            for read in (
                "the period's date",
                "a label's column",
                "that time beside a count",
                "a figure's own condition's",
                "an inner query's own period",
            )
        ),
        # Of two orders a line names, by the one that is read.
        (lines_of(period=BY_MOVED), True),
        (lines_of(dimensions=[classed(IS_DONE | {"via": [MOVED]})]), True),
    ],
)
def test_beside_one_they_may_read_it_is_held_where_it_is_for_who_reads_both(spec, twice):
    known = orders_and_lines(DONE, OURS_ALONE, twice=twice)
    given = []
    for view in (seen_by(known, reads=True), seen_by(known)):
        asked, noted = read(view, spec, "줄은 몇 개야?")
        plan = compile_plan(view, asked, today_is=T)
        given.append((plan.sql, _ran(loaded(known, ORDER_ROWS), plan.sql), codes(noted)))
    (theirs, rows, said), (sql, own, noted) = given
    assert (sql, own) == (theirs, rows)
    assert said == ["scope.default_filter"] * 2 and noted == ["scope.default_filter", APPLIED]
    # What is shown holds the one they may read.
    assert "'done'" in plan.checked_sql and "c-001" not in plan.checked_sql


def test_a_condition_of_the_question_s_own_that_another_says_too_is_read_as_its_own():
    """The done orders' lines, asked for: that a default says so too takes nothing from where the
    order is read."""
    known = orders_and_lines(DONE, OURS_ALONE)
    for view in (seen_by(known, reads=True), seen_by(known)):
        asked, noted = read(view, lines_of(filters=[IS_DONE]), "끝난 주문의 줄은?")
        plan = compile_plan(view, asked, today_is=T)
        assert _ran(loaded(known, ORDER_ROWS), plan.sql) == [(2,)]
    assert codes(noted) == ["scope.default_filter", APPLIED]


# The question after it.


def test_a_question_that_edits_an_answer_keeps_what_that_was_counted_by():
    first, _ = read(ASKER, devices())
    by_service = devices(dimensions=[Dimension(table=DEVICES, column="service", label="s")])
    asked, noted = read(ASKER, by_service, "서비스별로는?", edits=first)
    assert names(asked) == names(first) and codes(noted) == [APPLIED]
    assert with_default_filters(ASKER, asked, "서비스별로는?").defaulted == asked.defaulted
    # Counted of every customer before, it still is, and that is said: this question asks for none.
    every_one, _ = read(ASKER, devices(scopes=[every("고객사", "전체 고객사")]), "전체 고객사의 수")
    asked, noted = read(ASKER, by_service, "서비스별로는?", edits=every_one)
    assert names(asked) == [] and codes(noted) == [UNAPPLIED]
    assert says_none(noted, asked)
    # One that says the default's own value is counted by it again.
    asked, noted = read(ASKER, by_service, "c-001의 서비스별로는?", edits=every_one)
    assert codes(noted) == [APPLIED] and names(asked) == names(first)
    # One that asks for all of them itself is told nothing of it.
    asked, noted = read(ASKER, devices(dimensions=[BY_CUSTOMER]), "고객사별로는?", edits=every_one)
    assert names(asked) == [] and codes(noted) == []
    # Asking it again is no edit's: held.
    asked, noted = read(ASKER, by_service, "서비스별로는?")
    assert codes(noted) == [APPLIED]


def test_of_two_one_lifted_before_is_said_beside_one_that_is_held_still():
    in_use = ours(refers=[TermRef(table=DEVICES, column="state", values=["ACTIVE"])])
    in_use = in_use.model_copy(update={"term": "쟈랑기기", "source": f"{POLICY}#2"})
    view = seen_by(KNOWN.model_copy(update={"terms": [*KNOWN.terms, in_use]}))
    both, noted = read(view, devices())
    assert len(names(both)) == 2 and codes(noted) == [APPLIED]
    # Of every customer: whose they are holds no more, that they are in use does.
    every_one, noted = read(
        view, devices(scopes=[every("고객사", "전체 고객사")]), "전체 고객사의 수"
    )
    assert len(names(every_one)) == 1 and codes(noted) == [APPLIED]
    by_service = devices(dimensions=[Dimension(table=DEVICES, column="service", label="s")])
    asked, noted = read(view, by_service, "서비스별로는?", edits=every_one)
    assert names(asked) == names(every_one) and codes(noted) == [APPLIED, UNAPPLIED]
    assert says_none(noted, asked) and "쟈랑기기" not in told(noted, asked)


def test_an_edit_that_reads_its_table_no_more_says_that_it_is_not_held():
    """Whose the devices are is said, and nothing of whose the tickets are that name one."""
    of_devices = ours(refers=[TermRef(table=DEVICES, column="customer_id", values=["c-001"])])
    known = of_policy(knowing(of_devices))
    for view, said in (
        (seen_by(known, reads=True), "scope.default_filter_unapplied"),
        (seen_by(known), UNAPPLIED),
    ):
        first, _ = read(view, devices())
        asked, noted = read(view, TICKETS_COUNTED, "티켓은?", edits=first)
        assert codes(noted) == [said] and asked.filters == [] and names(asked) == []
        # Another's tickets asked for, nothing is left unsaid.
        _, noted = read(view, TICKETS_COUNTED, "c-002의 티켓은?", edits=first)
        assert codes(noted) == []
    # One they may read that is left behind is said by its name alone, beside one still held.
    active = ours(refers=[TermRef(table=DEVICES, column="state", values=["ACTIVE"])])
    active.term = "쓰는 기기"
    view = seen_by(knowing(active, *KNOWN.terms))
    first, _ = read(view, devices())
    assert first.defaulted == [active.term, *names(first)] and len(names(first)) == 1
    asked, noted = read(view, TICKETS_COUNTED, "티켓은?", edits=first)
    assert asked.defaulted == names(first)
    assert codes(noted) == [APPLIED, "scope.default_filter_unapplied"]


def answered(view, spec, question=PLAIN, figure=lambda _sql: "2", **options):
    """The question answered by the spec path alone, and each SQL it ran."""
    ran = []

    def run_sql(_table, sql, *_checked, **_options):
        ran.append(sql)
        return QueryResult(["m0"], [[figure(sql)]], 0)

    given = answer(
        question,
        view,
        client=WritingAfter(spec.model_dump(mode="json", exclude={"defaulted", "combined"})),
        model_id="m",
        run_sql=run_sql,
        check=False,
        **{"today": T} | options,
    )
    assert given.status == "answered", given.message
    return given, ran


def test_an_answer_keeps_that_it_was_counted_so_for_the_question_after_it():
    given, ran = answered(ASKER, devices())
    assert len(ran) == 1 and "'c-001'" in ran[0]
    assert codes(given.notes) == [APPLIED] and says_none(given)
    by_service = devices(dimensions=[Dimension(table=DEVICES, column="service", label="s")])
    asked, noted = read(ASKER, by_service, "서비스별로는?", edits=given.spec)
    assert names(asked) == names(given.spec) != [] and codes(noted) == [APPLIED]
    # Counted of every customer before, it says nothing of it, and neither does its spec.
    every_one = devices(scopes=[every("고객사", "전체 고객사")])
    given, ran = answered(ASKER, every_one, "전체 고객사의 svc-x 디바이스 수")
    assert "'c-001'" not in ran[0] and names(given.spec) == [] and codes(given.notes) == []


def test_what_each_choice_of_a_question_back_counts_is_of_the_same_rows():
    """Asked whose devices by a default they read (our customer's, or every one's), each choice
    beside its figure: both of active devices alone, which a document they may not read says are
    counted. By hand, svc-x: ours d1, d2 (d6 is not active), every one's d1, d2, d4, d5 (nor d7)."""
    active = ours(refers=[TermRef(table=DEVICES, column="state", values=["ACTIVE"])])
    active = active.model_copy(update={"term": WORD, "meaning": MEANING, "source": f"{POLICY}#1"})
    more = [("d6", "c-001", "svc-x", "INACTIVE"), ("d7", "c-002", "svc-x", "INACTIVE")]
    rows = {**ROWS, DEVICES: [*ROWS[DEVICES], *more]}
    known = knowing(ours(), active)
    asked = asked_whose(seen_by(known), WHOSE, rows=rows)
    assert asked.status == "needs_clarification", asked.message
    assert [o.description.split(": ")[-1] for o in asked.clarification.options] == ["2", "4"]
    assert says_none(asked, but=("c-001",)) and "ACTIVE" not in told(asked)
    # Every one's picked, the other still holds.
    given = asked_whose(seen_by(picked_of(known, asked, 1)), WHOSE, rows=rows)
    assert given.rows == [["4"]] and "ACTIVE" not in given.sql
    assert codes(given.notes) == [APPLIED, "scope.default_filter_picked_all"]


def test_a_relationship_its_person_chose_is_the_one_it_is_read_by_too():
    """Parcels have a sender and a receiver: by whose country was asked, and the person said. By
    hand, of gold senders alone: a (KR) 2, c (US) 1, d (JP) 1."""
    gold = ours(refers=[TermRef(table=CLIENTS, column="grade", values=["gold"])])
    known = of_policy(post().model_copy(update={"terms": [gold]}))
    by_country = of_gold(filters=[])
    for view in (seen_by(known, reads=True), seen_by(known)):
        asked = by_relationship(by_country, known=view)
        assert asked.status == "needs_clarification", asked.message
        given, _ = again([took(asked, SENDER)], by_country, known=view)
        assert given.status == "answered", given.message
        assert given.rows == [["KR", "2"], ["JP", "1"], ["US", "1"]]
    assert codes(given.notes) == [APPLIED] and "gold" not in given.sql


def test_days_counted_again_to_the_data_s_newest_are_of_the_same_rows():
    orders = table(
        "shop.sales",
        [
            column("order_id", "string", "identifier"),
            column("region", "string", "code"),
            column("order_date", "date", "time"),
        ],
        newest_date="2025-09-21",
        earliest_date="2011-04-16",
    )
    said = ours(refers=[TermRef(table="shop.sales", column="region", values=["N"])])
    view = seen_by(of_policy(snapshot([orders]).model_copy(update={"terms": [said]})))
    sold = Measure(table="shop.sales", aggregation="count", label="n")
    asked = QuerySpec(
        answerable=True,
        measures=[sold],
        period_relative=RelativePeriod(relative="last_n_months", n=6),
    )
    # Days the data does not hold; counted again over as many days of those it does.
    given, ran = answered(
        view,
        asked,
        "최근 6개월 판매 건수",
        figure=lambda sql: "79" if "2025-" in sql else None,
        today=date(2026, 10, 22),
        count_to_the_data=True,
    )
    assert given.rows == [["79"]]
    assert "period.counted_to_data" in {n.code for n in given.notes}
    assert len(ran) == 2 and "2025-09-21" in ran[1] and given.ran == ran[1]
    assert all("'N'" in sql for sql in ran)
    assert codes(given.notes) == [APPLIED] and "'N'" not in told(given)


def test_what_another_date_of_a_table_would_keep_is_counted_of_the_same_rows():
    of_club = ours(refers=[TermRef(table="pool.lessons", column="club", values=["ours"])])
    view = seen_by(of_policy(LESSONS.model_copy(update={"terms": [of_club]})))
    given, engine, ran = of_lessons(asks(PUT_UP), asks(HELD), known=view)
    assert given.rows == [["2"]]  # of three held on a Thursday
    assert len(ran) == 2 and all("'ours'" in sql for sql in ran)
    # The writer that is told of both dates' numbers is told those of our lessons.
    [_, again] = engine.asked
    assert "2" in str(again.failed[1]) and "3" not in str(again.failed[1])
    assert codes(given.notes) == [APPLIED] and "'ours'" not in told(given)


def test_the_rows_a_name_is_shared_by_are_those_that_were_counted():
    lists = table(
        "dw.lists",
        [
            column("list_id", "string", "identifier"),
            column("name", "string", "attribute"),
            column("customer_id", "string", "identifier"),
        ],
        role="dimension",
        key_columns=["list_id"],
        key_verified=True,
        names={"list_id": "name"},
    )
    said = ours(refers=[TermRef(table="dw.lists", column="customer_id", values=["c-001"])])
    known = of_policy(snapshot([lists]).model_copy(update={"terms": [said]}))
    named = Condition(table="dw.lists", column="name", op="=", value="Music")
    counts = Measure(table="dw.lists", aggregation="count", label="n")
    asked = QuerySpec(answerable=True, measures=[counts], filters=[named])
    given = [
        answered(v, asked, "Music 목록 수") for v in (seen_by(known, reads=True), seen_by(known))
    ]
    # What is read of the name beside the count is read with it too, and the same for both.
    (_, theirs), (_, ran) = given
    assert ran == theirs and len(ran) > 1 and all("'c-001'" in sql for sql in ran)


def test_leave_to_read_it_given_or_taken_between_two_questions_changes_what_is_said_alone():
    first, _ = read(ASKER, devices())
    by_service = devices(dimensions=[Dimension(table=DEVICES, column="service", label="s")])
    asked, noted = read(READER, by_service, "서비스별로는?", edits=first)
    assert codes(noted) == ["scope.default_filter"] and counted(READER, asked) == [("svc-x", 2)]
    # Another that answer was counted without is left out still.
    active = ours(refers=[TermRef(table=DEVICES, column="state", values=["ACTIVE"])])
    active.term = "쓰는 기기"
    [of_ours] = KNOWN.terms
    known = knowing(active, of_ours)
    unused = Condition(table=DEVICES, column="state", op="=", value="INACTIVE")
    first, _ = read(seen_by(known), devices(unused))
    assert first.defaulted == names(first) != []
    asked, noted = read(seen_by(known, reads=True), by_service, "서비스별로는?", edits=first)
    assert asked.defaulted == [WORD]
    assert codes(noted) == ["scope.default_filter", "scope.default_filter_lifted"]
    # One it was counted with that is another by now: held as it is now.
    changed = ours(refers=[TermRef(table=DEVICES, column="customer_id", values=["c-002"])])
    now = seen_by(of_policy(knowing(changed)))
    asked, noted = read(now, by_service, "서비스별로는?", edits=first)
    assert codes(noted) == [APPLIED] and names(asked) != names(first)


def test_a_change_of_it_is_weighed_on_the_answers_counted_with_it():
    asked, _ = read(ASKER, devices())
    of = [Asked("q", PLAIN, asked)]
    other = ours(refers=[TermRef(table=DEVICES, column="customer_id", values=["c-002"])])
    [moved] = reread(KNOWN, of_policy(knowing(other)), of)
    assert moved.how == "changes" and not moved.error
    assert "'c-001'" in moved.before_sql and "'c-002'" in moved.after_sql
    # Said by another document, it counts the same rows; no default any more, every one.
    said = [t.model_copy(update={"source": "document:other#1"}) for t in KNOWN.terms]
    [same] = reread(KNOWN, KNOWN.model_copy(update={"terms": said}), of)
    assert same.how == "same" and "'c-001'" in same.after_sql
    plain = [t.model_copy(update={"default_filter": False}) for t in KNOWN.terms]
    [gone] = reread(KNOWN, KNOWN.model_copy(update={"terms": plain}), of)
    assert gone.how == "changes" and "'c-001'" not in gone.after_sql
    none = KNOWN.model_copy(update={"terms": plain})
    assert withheld_defaults.carried(asked, KNOWN, none).defaulted == []
    # Any other it was counted with stays as it is called.
    more = asked.model_copy(update={"defaulted": ["쓰는 기기", *asked.defaulted]})
    assert withheld_defaults.carried(more, KNOWN, KNOWN) == more


def test_the_model_is_shown_the_answer_before_without_a_word_of_it():
    first, _ = read(ASKER, devices())
    before = PreviousAnswer(
        question=PLAIN, engine="queryspec", sql="SELECT 1", spec=first, columns=("n",)
    )
    with following(before):
        for view in (None, ASKER):
            said = payload("spec", snapshot=view)["previous_answer"]
            assert "defaulted" not in said["spec"] and says_none(said)
            assert "withheld-default" not in json.dumps(said)


# A question it cannot be held on.


def test_one_that_cannot_be_held_is_refused_and_not_said():
    known = of_policy(_regions(ours(refers=[_refer(REGION_A)])))
    view = seen_by(known)
    asked, noted = read(view, _each_region(), "지역별 디바이스 수")
    assert codes(noted) == [APPLIED]
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(view, asked, today_is=T)
    assert refused.value.code == UNREACHED and refused.value.params == {}
    assert says_none(refused.value.text, refused.value.params)
    for language in ("en", "ja"):
        assert to_person(UNREACHED, {}, language)


@pytest.mark.parametrize(
    ("why", "said"),
    [
        (ResolveError("path.none", start=WORD, goal=WORD), UNREACHED),
        (ValueError(WORD), UNREACHED),
        # Measured of what the tables they read hold: true of the question however it is counted.
        (
            ResolveError("data.join_unmet", start_label="티켓", goal_label="디바이스", joins="j"),
            "data.join_unmet",
        ),
    ],
)
def test_why_it_cannot_be_held_is_said_only_where_that_is_nothing_of_it(monkeypatch, why, said):
    def cannot(*_):
        raise why

    asked, _ = read(ASKER, devices())
    monkeypatch.setattr(withheld_defaults, "with_conditions", cannot)
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(ASKER, asked, today_is=T)
    assert refused.value.code == said and says_none(refused.value.params)


def test_named_by_a_spec_that_reads_none_of_its_tables_it_is_not_taken_as_held():
    asked, _ = read(ASKER, devices())
    count = Measure(table=SERVICES, aggregation="count", label="n")
    of_services = QuerySpec(answerable=True, measures=[count], defaulted=asked.defaulted)
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(ASKER, of_services, today_is=T)
    assert refused.value.code == UNREACHED


# What of a plan may differ by the default's condition: what runs, and what is said of the run.
MAY_DIFFER = {"sql", "checked_sql", "reads", "explain", "explain_json", "plan", "bound"}
SAID_OF_IT = {"head", "notes", "basis"}


@pytest.mark.parametrize("name", sorted({f.name for f in fields(PlanCompiled)} - MAY_DIFFER))
def test_an_answer_laid_out_otherwise_with_it_is_not_given(name):
    """The rows that ran are read by the plan that is shown: each column where that says it is."""
    plan = compile_plan(READER, devices(), today_is=T)
    assert withheld_defaults.as_run(plan, plan).sql == plan.sql
    was = getattr(plan, name)
    other = replace(plan, **{name: (*was, was) if isinstance(was, tuple) else f"other {was}"})
    if name in SAID_OF_IT:
        assert getattr(withheld_defaults.as_run(plan, other), name) == was
        return
    with pytest.raises(Unreached):
        withheld_defaults.as_run(plan, other)


def test_a_check_beside_an_answer_runs_with_it_and_is_read_as_the_answer_is():
    """What is run is not shown, nor held to what they may read: what is shown is."""
    plan, said = compile_plan(READER, devices(), today_is=T), note("point.none_any")
    shown, held = (
        replace(plan, points=(PointCheck(DEVICES, sql, said, checked),))
        for sql, checked in (("SELECT 1", ""), ("SELECT 2", "SELECT 3"))
    )
    [point] = withheld_defaults.as_run(shown, held).points
    assert (point.sql, point.checked_sql) == ("SELECT 2", "SELECT 1")
    [point] = withheld_defaults.as_run(held, shown).points
    assert (point.sql, point.checked_sql) == ("SELECT 1", "SELECT 3")


def refused_then(*sqls, ontop=None, view=None):
    """The spec path refused by the default; then a path writing each SQL in turn."""
    view = view or seen_by(of_policy(_regions(ours(refers=[_refer(REGION_A)]))))
    written = _each_region().model_dump(mode="json", exclude={"defaulted", "combined"})
    model, ran = WritingAfter(written, *sqls), []

    def run_sql(_table, sql, *_checked, **_options):
        ran.append(sql)
        return QueryResult(["n"], [["2"]], 0)

    def direct(q, seen, _periods):
        return answer_directly(q, seen, client=model, model_id="m", run_sql=run_sql, today=T)

    later = [LaterPath("direct", direct)] if sqls else []
    if ontop is not None:
        later.insert(0, LaterPath("ontop", lambda *_: ontop))
    given = answer(
        "지역 a 디바이스 수",
        view,
        client=model,
        model_id="m",
        run_sql=run_sql,
        today=T,
        later=later,
    )
    return given, model, ran


def test_through_the_answer_the_spec_path_s_refusal_says_none_of_it():
    given, model, ran = refused_then()
    assert given.status != "answered" and ran == []
    assert given.refusal is not None and given.refusal.code == UNREACHED
    assert says_none(given) and codes(given.notes) == []
    # The one request is that of a project with no default at all.
    none = seen_by(_regions().model_copy(update={"terms": []}))
    _, other, _ = refused_then(view=none)
    assert told(*model.calls) == told(*other.calls)


def test_a_later_path_s_sql_runs_with_it_and_neither_its_writer_nor_its_reader_is_told():
    loose = 'SELECT count(*) AS n FROM "dw"."devices_a"'
    given, model, ran = refused_then(loose)
    assert (given.status, given.engine) == ("answered", "direct"), given.message
    assert len(ran) == 1 and "'c-001'" in ran[0]
    assert "c-001" not in given.sql and "c-001" in given.ran
    assert codes(given.notes) == [APPLIED] and says_none(given)
    # The column's own values are theirs to read; which of them is the default's is not.
    assert says_none(*model.calls, but=("c-001",)) and "= 'c-001'" not in told(*model.calls)
    # Written once: nothing was wrong with it.
    assert len(model.calls) == 2


def test_an_answer_that_did_not_run_with_it_is_never_given():
    # A path that ran its SQL as it wrote it (`ran`: the SQL whose rows these are).
    ontop = PathAnswer(
        status="answered",
        sql='SELECT count(*) AS n FROM "dw"."devices_a"',
        columns=["n"],
        rows=[["4"]],
    )
    given, _, _ = refused_then(ontop=ontop)
    assert given.status != "answered" and given.rows == []
    [_, fell] = given.fallthrough
    assert (fell.engine, fell.kind) == ("ontop", "scope.default_filter_unapplied")
    assert given.refusal is not None and given.refusal.code == "scope.default_filter_unapplied"
    assert given.message == asked_words("default_scope_failed", options="") and says_none(given)


def test_what_is_counted_beside_a_later_path_s_answer_is_of_the_rows_that_ran():
    first = ours(refers=[TermRef(table=ORDERS, column="store_id", values=["1"])])
    first.term = "첫 매장"
    region = ours(refers=shop_refers(ORDERS)).model_copy(
        update={"source": f"{POLICY}#1", "term": WORD}
    )
    view = seen_by(SHOP.model_copy(update={"terms": [first, region]}))
    sql, ran = "SELECT id FROM shop.orders WHERE store_id = 1", []

    def run_sql(_table, asked, *_checked, **_options):
        ran.append(asked)
        return QueryResult(["n"], [["1"]], 0)

    got = PathAnswer(status="answered", sql=sql, columns=["id"], rows=[["1"]])
    got.read = answer_read(view, sql, None, source_id="s")
    # Counted beside it without the one they may read, unless its SQL is not all that ran.
    assert _later_outside(view, "매출은?", got, [], run_sql) is not None
    got._ran = held_sql(view, "매출은?", {ORDERS}, sql)
    assert _later_outside(view, "매출은?", got, [], run_sql) is None
    count = _later_counter(run_sql, got)
    assert count is not None and count() == 1 and "'N'" in ran[0]
    # An answer whose SQL was taken back ran none.
    given, _ = answered(ASKER, devices())
    assert "'c-001'" in given.ran and given.model_copy(update={"sql": ""}).ran == ""


# SQL another path wrote.

STORES, ORDERS, ITEMS, GOODS = "shop.stores", "shop.orders", "shop.items", "shop.goods"
SHOP = snapshot(
    [
        table(
            STORES,
            [column("id", "bigint", "identifier"), column("region", "varchar", "code")],
            role="dimension",
            key_columns=["id"],
            key_verified=True,
        ),
        table(
            ORDERS,
            [
                column("id", "bigint", "identifier"),
                column("store_id", "bigint", "identifier"),
                column("region", "varchar", "code"),
                column("amount", "bigint", "measure"),
            ],
            key_columns=["id"],
            key_verified=True,
        ),
        table(
            ITEMS,
            [
                column("order_id", "bigint", "identifier"),
                column("good_id", "bigint", "identifier"),
                column("qty", "bigint", "measure"),
            ],
        ),
        table(GOODS, [column("id", "bigint", "identifier")], key_columns=["id"]),
    ],
    [
        join(ORDERS, STORES, ("store_id", "id")),
        join(ITEMS, ORDERS, ("order_id", "id")),
        join(ITEMS, GOODS, ("good_id", "id")),
    ],
)
SOLD = {
    STORES: [(1, "N"), (2, "S"), (3, "N"), (4, None)],
    ORDERS: [
        (1, 1, "N", 10),
        (2, 1, "S", 20),
        (3, 2, "N", 30),
        (4, 2, "S", 40),
        (5, 3, "N", None),
        (6, 9, "S", 60),
        (7, None, None, 70),
    ],
    ITEMS: [(1, 1, 1), (2, 1, 2), (3, 2, 3), (4, 2, 4), (6, 3, 5), (None, 1, 6)],
    GOODS: [(1,), (2,), (3,), (4,)],
}


def shop_refers(*of):
    return [TermRef(table=t, column="region", values=["N"]) for t in of]


def shop(*of):
    return seen_by(of_policy(SHOP.model_copy(update={"terms": [ours(refers=shop_refers(*of))]})))


def only_theirs(*of):
    """The data with the default's rows of its tables alone."""
    at = {STORES: 1, ORDERS: 2}
    return {t: [r for r in rows if t not in of or r[at[t]] == "N"] for t, rows in SOLD.items()}


def reads(sql):
    return {t for t in (STORES, ORDERS, ITEMS, GOODS) if t in sql}


OF_ORDERS = [
    "SELECT count(*) AS n, sum(amount) AS s FROM shop.orders",
    "SELECT o.store_id AS k, sum(o.amount) AS s FROM shop.orders o WHERE o.amount > 5 GROUP BY 1",
    # An alternative of its own is none of the default's.
    "SELECT count(*) AS n FROM shop.orders WHERE amount > 50 OR store_id = 1",
    "SELECT count(*) AS n FROM shop.orders o JOIN shop.stores s ON s.id = o.store_id",
    # A column of its name in another table, held to a value, lifts nothing.
    "SELECT sum(o.amount) AS s FROM shop.orders o JOIN shop.stores s ON s.id = o.store_id "
    "WHERE s.region = 'S'",
    # Every store beside its sales: what a store with none of the default's shows is none.
    "SELECT s.id AS k, count(o.id) AS n FROM shop.stores s LEFT JOIN shop.orders o "
    "ON o.store_id = s.id GROUP BY s.id",
    "SELECT s.id AS k, sum(o.amount) AS m FROM shop.orders o RIGHT JOIN shop.stores s "
    "ON o.store_id = s.id GROUP BY s.id",
    "WITH w AS (SELECT store_id, amount AS a FROM shop.orders) SELECT s.id AS k, sum(w.a) AS m "
    "FROM shop.stores s LEFT JOIN w ON w.store_id = s.id GROUP BY s.id",
    "SELECT count(*) AS n FROM shop.stores s WHERE NOT EXISTS (SELECT 1 FROM shop.orders o "
    "WHERE o.store_id = s.id)",
    "SELECT count(*) AS n FROM shop.stores WHERE id IN (SELECT store_id FROM shop.orders)",
    "SELECT (SELECT max(amount) FROM shop.orders) AS m, count(*) AS n FROM shop.goods",
    "SELECT count(*) AS n FROM (SELECT id FROM shop.orders UNION ALL SELECT id FROM shop.goods) u",
    # Read twice and held once by its writer, each read is held.
    "SELECT count(*) AS n FROM shop.orders a JOIN shop.orders b ON b.store_id = a.store_id "
    "WHERE a.region = 'N'",
    "SELECT o.id AS k, sum(i.qty) AS q FROM shop.items i JOIN shop.orders o ON o.id = i.order_id "
    "GROUP BY o.id",
    # Held for a figure alone, or for some of the rows, it is not held.
    "SELECT sum(CASE WHEN region = 'N' THEN amount END) AS s, count(*) AS n FROM shop.orders",
    "SELECT count(*) AS n FROM shop.orders WHERE region = 'N' OR amount > 5",
    "SELECT count(*) AS n FROM shop.orders WHERE region IS NOT NULL AND amount > 5",
    # A column a query makes and calls by its name is none of the table's.
    "SELECT count(*) AS n FROM (SELECT 'S' AS region, id FROM shop.orders) w WHERE w.region = 'S'",
    "SELECT count(*) AS n FROM (SELECT s.region, o.id FROM shop.orders o JOIN shop.stores s "
    "ON s.id = o.store_id) w WHERE w.region = 'S'",
    "SELECT count(*) AS n FROM (SELECT v.region, v.id FROM (SELECT s.region, o.id FROM shop.orders "
    "o JOIN shop.stores s ON s.id = o.store_id) v) w WHERE w.region = 'S'",
    "WITH v AS (SELECT s.region, o.amount FROM shop.orders o JOIN shop.stores s ON s.id = "
    "o.store_id), w AS (SELECT v.region AS of, v.amount FROM v), x AS (SELECT * FROM w) "
    "SELECT x.of AS k, sum(x.amount) AS m FROM x GROUP BY x.of",
    "SELECT count(*) AS n FROM shop.orders o CROSS JOIN UNNEST(ARRAY['S', 'N']) AS u(region) "
    "WHERE u.region = 'S'",
    "SELECT count(*) AS n FROM shop.orders o JOIN (VALUES (1, 'S'), (2, 'N')) AS v(id, region) "
    "ON v.id = o.store_id WHERE v.region = 'S'",
    # Beside rows that name none of its own, whatever is joined to those, or to its own.
    "SELECT g.id AS k, count(x.good_id) AS n FROM shop.goods g LEFT JOIN (SELECT i.good_id FROM "
    "shop.items i JOIN shop.orders o ON o.id = i.order_id) x ON x.good_id = g.id GROUP BY g.id",
    "WITH w AS (SELECT id FROM shop.orders) SELECT count(*) AS n, count(g.id) AS m FROM w JOIN "
    "shop.items i ON i.order_id = w.id LEFT JOIN shop.goods g ON g.id = i.good_id",
    "SELECT count(*) AS n FROM (shop.stores s LEFT JOIN shop.orders o ON o.store_id = s.id)",
    "SELECT (SELECT max(amount) FROM shop.orders) AS m, count(*) AS n FROM shop.goods g FULL JOIN "
    "shop.items i ON i.good_id = g.id",
    "SELECT count(*) AS n FROM shop.stores s LEFT SEMI JOIN shop.orders o ON o.store_id = s.id",
    "WITH RECURSIVE r(n) AS (SELECT id FROM shop.orders WHERE id < 5 UNION ALL SELECT n + 1 FROM r "
    "WHERE n < 6) SELECT count(*) AS n FROM r",
    # Another's column of its name, asked of in a query inside the one that reads that.
    "SELECT count(*) AS n FROM shop.stores s WHERE EXISTS (SELECT 1 FROM shop.orders o WHERE "
    "o.store_id = s.id AND s.region = 'S')",
    # Every store beside its sales, and every sale beside its store.
    "SELECT s.id AS k, count(o.id) AS n FROM shop.orders o FULL JOIN shop.stores s "
    "ON s.id = o.store_id GROUP BY s.id",
    # What is kept beside other rows is none of its table's.
    "SELECT count(*) AS n, count(g.id) AS m FROM shop.goods g RIGHT JOIN shop.items i "
    "ON i.good_id = g.id JOIN shop.orders o ON o.id = i.order_id",
    "WITH w AS (SELECT id FROM shop.orders), v AS (SELECT id FROM shop.goods) SELECT count(*) AS "
    "n, count(v.id) AS m FROM shop.items i JOIN w ON w.id = i.order_id LEFT JOIN v "
    "ON v.id = i.good_id",
    # Read by a name that is a word of SQL's own.
    'SELECT s.id AS k, count("order".id) AS n FROM shop.stores s LEFT JOIN shop.orders "order" '
    'ON "order".store_id = s.id GROUP BY s.id',
    # Beside a query that reads itself again, as any part of it is.
    "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r WHERE n < 4) SELECT r.n AS k, "
    "count(o.id) AS c FROM r LEFT JOIN shop.orders o ON o.id = r.n GROUP BY r.n",
    # Alike in two reads of it, it is held to nothing.
    "SELECT count(*) AS n FROM shop.orders a JOIN shop.orders b ON b.store_id = a.store_id "
    "WHERE a.region = b.region",
    # Whether a store has a sale, and how many, whatever is shown of it or counted to ask that:
    # its column stands beneath a comparison and none of its values is compared.
    *(
        f"SELECT count(*) AS n FROM shop.stores s WHERE {has}"
        for has in (
            "EXISTS (SELECT o.region FROM shop.orders o WHERE o.store_id = s.id)",
            "NOT EXISTS (SELECT o.region FROM shop.orders o WHERE o.store_id = s.id)",
            "EXISTS (SELECT CASE WHEN o.region = 'S' THEN 1 END FROM shop.orders o "
            "WHERE o.store_id = s.id)",
            "EXISTS (SELECT o.region FROM shop.orders o WHERE o.store_id = s.id UNION ALL "
            "SELECT o.region FROM shop.orders o WHERE o.id = s.id)",
            "EXISTS (SELECT w.store_id FROM (SELECT o.region, o.store_id FROM shop.orders o) w "
            "WHERE w.store_id = s.id)",
            "s.id IN (SELECT w.store_id FROM (SELECT o.region, o.store_id FROM shop.orders o) w)",
            "0 < (SELECT count(o.region) FROM shop.orders o WHERE o.store_id = s.id)",
            "0 = (SELECT count(o.region) FROM shop.orders o WHERE o.store_id = s.id)",
            "1 < (SELECT count(o.region) FILTER (WHERE o.amount > 5) FROM shop.orders o "
            "WHERE o.store_id = s.id)",
            "s.id IN (SELECT o.store_id FROM shop.orders o GROUP BY o.store_id "
            "HAVING count(o.region) > 0)",
            "s.id IN (SELECT o.store_id FROM shop.orders o WHERE o.region IS NOT NULL)",
            "s.id IN (SELECT o.store_id FROM shop.orders o WHERE o.region <> '')",
            "(SELECT max(o.region) FROM shop.orders o WHERE o.store_id = s.id) IS NOT NULL",
            "s.id = (SELECT o.store_id FROM shop.orders o ORDER BY o.region DESC, o.id LIMIT 1)",
            # The rows of another table are matched by it, as by any key.
            "s.region IN (SELECT o.region FROM shop.orders o)",
            "s.region = ANY (SELECT o.region FROM shop.orders o)",
            "s.region = (SELECT max(o.region) FROM shop.orders o WHERE o.store_id = s.id)",
        )
    ),
    "SELECT count(*) AS n FROM shop.orders o JOIN shop.stores s ON o.region IS NOT DISTINCT FROM "
    "s.region",
    "SELECT count(*) AS n FROM shop.orders o JOIN shop.stores s ON lower(o.region) = "
    "lower(s.region)",
    "SELECT count(*) AS n FROM shop.orders o WHERE o.region IN (SELECT s.region FROM "
    "shop.stores s)",
]


@pytest.mark.parametrize("sql", OF_ORDERS)
def test_sql_another_path_wrote_counts_the_default_s_rows_of_its_table_alone(sql):
    view = shop(ORDERS)
    runs = held_sql(view, "매출은?", reads(sql), sql)
    guard_sql(runs, source_columns(view, "s"))
    want = _ran(loaded(SHOP, only_theirs(ORDERS)), sql)
    assert sorted(map(str, _ran(loaded(SHOP, SOLD), runs))) == sorted(map(str, want))
    assert not unheld_in(view, "매출은?", reads(sql), runs)
    assert unheld_in(view, "매출은?", reads(sql), sql)
    # Held already, it is as it was.
    assert held_sql(view, "매출은?", reads(sql), runs) == runs


@pytest.mark.parametrize(
    "sql",
    [
        # Every sale is counted, whoever's the store it names is.
        "SELECT s.id AS k, sum(o.amount) AS m FROM shop.orders o LEFT JOIN shop.stores s "
        "ON s.id = o.store_id GROUP BY s.id",
        "SELECT sum(o.amount) AS m FROM shop.stores s RIGHT JOIN shop.orders o "
        "ON s.id = o.store_id",
        "SELECT sum(o.amount) AS m FROM shop.orders o LEFT JOIN (SELECT id FROM shop.stores) s "
        "ON s.id = o.store_id",
        "WITH w AS (SELECT id FROM shop.stores) SELECT sum(i.qty) AS q FROM shop.items i "
        "JOIN shop.orders o ON o.id = i.order_id FULL JOIN w ON w.id = o.store_id",
        "SELECT sum(o.amount) AS m FROM shop.orders o LEFT JOIN (SELECT id FROM shop.goods UNION "
        "SELECT id FROM shop.stores UNION SELECT id FROM shop.goods) s ON s.id = o.store_id",
        "WITH w AS (SELECT store_id, amount FROM shop.orders) SELECT sum(w.amount) AS m FROM w "
        "LEFT JOIN shop.stores s ON s.id = w.store_id",
        "WITH w AS (SELECT store_id, amount FROM shop.orders), g AS (SELECT id FROM shop.goods) "
        "SELECT sum(x.amount) AS m FROM (SELECT w.store_id, w.amount FROM w CROSS JOIN g) x "
        "LEFT JOIN shop.stores s ON s.id = x.store_id",
        # Read twice by a query of its own, and once beside every sale.
        "WITH w AS (SELECT id FROM shop.stores), v AS (SELECT max(w.id) AS top FROM w) "
        "SELECT sum(o.amount) AS m FROM shop.orders o LEFT JOIN w ON w.id = o.store_id "
        "CROSS JOIN v",
        "WITH w AS (SELECT id FROM shop.stores), v AS (SELECT o.amount FROM shop.orders o "
        "LEFT JOIN w ON w.id = o.store_id) SELECT (SELECT sum(amount) FROM v) AS m, count(*) AS n "
        "FROM w",
    ],
)
def test_sql_that_counts_rows_whoever_s_they_are_does_not_run(sql):
    view = shop(STORES)
    with pytest.raises(Unreached) as unreached:
        held_sql(view, "매출은?", reads(sql), sql)
    assert not unreached.value.however  # its writer is told how to read the table
    said = withheld_defaults.to_writer(view, reads(sql))
    assert STORES in said and ORDERS not in said and "region" not in said and "'N'" not in said
    # The sales a default says whose they are by a column of their own are held by it.
    both = shop(STORES, ORDERS)
    if ITEMS not in sql:
        runs = held_sql(both, "매출은?", reads(sql), sql)
        want = _ran(loaded(SHOP, only_theirs(STORES, ORDERS)), sql)
        assert sorted(map(str, _ran(loaded(SHOP, SOLD), runs))) == sorted(map(str, want))


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT sum(amount) AS s FROM shop.orders WHERE region = 'S'",
        "SELECT region, sum(amount) AS s FROM shop.orders GROUP BY region",
        "SELECT sum(amount) AS s FROM shop.orders WHERE NOT region = 'N'",
        # Called something else on the way, it is the table's own still.
        "SELECT sum(w.a) AS s FROM (SELECT region AS r, amount AS a FROM shop.orders) w "
        "WHERE w.r = 'S'",
        "SELECT w.r, count(*) AS n FROM (SELECT 'x' AS r, id AS i FROM shop.goods UNION ALL "
        "SELECT region, id FROM shop.orders) w GROUP BY w.r",
        # Asked of it in a query inside the one that reads it, too.
        "SELECT count(*) AS n FROM shop.orders o WHERE EXISTS (SELECT 1 FROM shop.stores s WHERE "
        "s.id = o.store_id AND o.region = 'S')",
        # One of its values compared, wherever the comparison stands; how many of them there are.
        *(
            f"SELECT count(*) AS n FROM shop.stores s WHERE {has}"
            for has in (
                "'S' IN (SELECT o.region FROM shop.orders o WHERE o.store_id = s.id)",
                "'S' = ANY (SELECT o.region FROM shop.orders o WHERE o.store_id = s.id)",
                "'S' = (SELECT max(o.region) FROM shop.orders o WHERE o.store_id = s.id)",
                "0 < (SELECT count_if(o.region = 'S') FROM shop.orders o WHERE o.store_id = s.id)",
                "1 < (SELECT count(DISTINCT o.region) FROM shop.orders o WHERE o.store_id = s.id)",
                "1 < (SELECT approx_distinct(o.region) FROM shop.orders o WHERE o.store_id = s.id)",
                "s.id IN (SELECT o.store_id FROM shop.orders o WHERE o.region <> 'N')",
                "s.id IN (SELECT o.store_id FROM shop.orders o WHERE o.region > 'N')",
                "s.id IN (SELECT o.store_id FROM shop.orders o WHERE o.region = '')",
            )
        ),
        # Those another table has, chosen there by something else, and those it has none of.
        "SELECT count(*) AS n FROM shop.orders o WHERE o.region IN (SELECT s.region FROM "
        "shop.stores s WHERE s.id > 1)",
        "SELECT count(*) AS n FROM shop.orders o WHERE o.region = (SELECT max(s.region) FROM "
        "shop.stores s HAVING count(*) > 1)",
        "SELECT count(*) AS n FROM shop.orders o WHERE o.region NOT IN (SELECT s.region FROM "
        "shop.stores s)",
    ],
)
def test_sql_that_reads_other_values_of_its_column_is_as_its_writer_wrote_it(sql):
    view = shop(ORDERS)
    assert held_sql(view, "매출은?", reads(sql), sql) == sql
    assert not unheld_in(view, "매출은?", reads(sql), sql)


@pytest.mark.parametrize(
    ("question", "sql"),
    [
        ("c-002의 디바이스 수", "SELECT count(*) AS n FROM dw.devices"),
        (
            "c-002의 디바이스와 티켓 수",
            "SELECT (SELECT count(*) FROM dw.devices) AS d, (SELECT count(*) FROM dw.tickets) AS t",
        ),
        # Asked of one of its tables, it is of every one.
        (
            "디바이스 수",
            "SELECT count(*) AS n FROM dw.devices d JOIN dw.tickets t ON t.device_id = d.device_id "
            "WHERE t.customer_id = 'c-002'",
        ),
    ],
)
def test_sql_of_a_question_that_asks_for_others_is_as_its_writer_wrote_it(question, sql):
    assert held_sql(ASKER, question, {DEVICES, TICKETS}, sql) == sql
    assert not unheld_in(ASKER, question, {DEVICES, TICKETS}, sql)


def test_its_table_is_known_by_its_whole_name_too():
    runs = held_sql(
        shop(ORDERS), "매출은?", {ORDERS}, "SELECT count(*) AS n FROM awsdatacatalog.shop.orders"
    )
    assert "'N'" in runs and "awsdatacatalog.shop.orders" in runs


def test_one_of_several_values_holds_each_of_them():
    refers = [TermRef(table=ORDERS, column="region", values=["S", "N"])]
    view = seen_by(of_policy(SHOP.model_copy(update={"terms": [ours(refers=refers)]})))
    count = "SELECT count(*) AS n, sum(amount) AS s FROM shop.orders"
    runs = held_sql(view, "매출은?", {ORDERS}, count)
    assert _ran(loaded(SHOP, SOLD), runs) == [(6, 160)]  # all but the one of no region
    for own in ("region IN ('N', 'S')", "region IN ('S', 'N') AND amount > 5"):
        assert held_sql(view, "매출은?", {ORDERS}, f"{count} WHERE {own}") == f"{count} WHERE {own}"


def test_a_column_is_called_as_it_must_be_in_sql():
    named = table(
        "shop.lots",
        [column("id", "bigint", "identifier"), column("group", "varchar", "code")],
        key_columns=["id"],
    )
    refers = [TermRef(table="shop.lots", column="group", values=["N"])]
    known = of_policy(snapshot([named]).model_copy(update={"terms": [ours(refers=refers)]}))
    count = "SELECT count(*) AS n FROM shop.lots"
    runs = held_sql(seen_by(known), "몇 개?", {"shop.lots"}, count)
    assert _ran(loaded(known, {"shop.lots": [(1, "N"), (2, "S"), (3, "N")]}), runs) == [(2,)]
    other = f"{count} WHERE \"group\" = 'S'"
    assert held_sql(seen_by(known), "몇 개?", {"shop.lots"}, other) == other


def test_each_of_two_is_held_by_the_tables_it_is_of_itself():
    """Whose the sales are, one says by a column of their own; the other says it of the stores
    alone, so every sale beside its store is counted whoever's by that one."""
    region = ours(
        refers=[TermRef(table=t, column="region", values=["N"]) for t in (STORES, ORDERS)]
    )
    first = ours(refers=[TermRef(table=STORES, column="id", values=["1"])])
    first.term = "첫 매장"
    kept = (
        "SELECT sum(o.amount) AS m FROM shop.orders o LEFT JOIN shop.stores s ON s.id = o.store_id"
    )
    both = {STORES, ORDERS}
    for terms in ([region, first], [first, region]):
        said = [t.model_copy(update={"source": f"{POLICY}#1"}) for t in terms]
        view = seen_by(SHOP.model_copy(update={"terms": said}))
        with pytest.raises(Unreached):
            held_sql(view, "매출은?", both, kept)
        runs = held_sql(view, "매출은?", both, kept.replace("LEFT JOIN", "JOIN"))
        assert _ran(loaded(SHOP, SOLD), runs) == [(10,)]


def test_each_of_two_of_one_column_name_is_told_through_what_is_read_of_the_other():
    """Held by the first, the SQL reads the rows of the second apart: a column of that name is each
    table's own as it was written, however deep it is read."""
    view, of = shop(STORES, ORDERS), {STORES, ORDERS}
    sql = (
        "SELECT count(x.region) AS n, sum(x.amount) AS m FROM (SELECT w.region, w.amount FROM "
        "(SELECT o.region, o.amount FROM shop.orders o RIGHT JOIN shop.stores s ON s.id = "
        "o.store_id WHERE s.id < 9) w LEFT JOIN shop.goods g ON g.id = w.amount) x"
    )
    runs = held_sql(view, "매출은?", of, sql)
    want = _ran(loaded(SHOP, only_theirs(STORES, ORDERS)), sql)
    assert _ran(loaded(SHOP, SOLD), runs) == want != _ran(loaded(SHOP, SOLD), sql)


def test_one_they_may_read_is_left_to_what_says_so_where_sql_leaves_it_out():
    """What they see of a default is held, or said not to be, as it is for anyone."""
    amount = ours(refers=[TermRef(table=ORDERS, column="store_id", values=["1"])])
    amount.term = "첫 매장"
    region = ours(refers=[TermRef(table=ORDERS, column="region", values=["N"])])
    said = [amount, region.model_copy(update={"source": f"{POLICY}#1", "term": WORD})]
    view = seen_by(SHOP.model_copy(update={"terms": said}))
    runs = held_sql(view, "매출은?", {ORDERS}, "SELECT sum(amount) AS s FROM shop.orders")
    assert _ran(loaded(SHOP, SOLD), runs) == [(40,)]  # of N in every store


@pytest.mark.parametrize(
    "held", ["'N' = region", "region IN ('N')", "(region = 'N') AND amount > 5", "o.region = 'N'"]
)
def test_sql_its_writer_held_to_it_is_as_it_was(held):
    sql = f"SELECT sum(amount) AS s FROM shop.orders o WHERE {held}"
    assert held_sql(shop(ORDERS), "매출은?", {ORDERS}, sql) == sql
    assert not unheld_in(shop(ORDERS), "매출은?", {ORDERS}, sql)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT count(*) AS n FROM shop.orders WHERE",
        "SELECT sum(nothing_of_it) AS n FROM shop.orders",
        "SELECT count(*) AS n FROM shop.orders TABLESAMPLE BERNOULLI (50)",
        # Whose the column of such a query is is not told.
        "SELECT count(*) AS n FROM shop.orders o CROSS JOIN LATERAL (SELECT o.region AS r) l "
        "WHERE l.r = 'S'",
    ],
)
def test_sql_it_cannot_be_read_in_does_not_run(sql):
    with pytest.raises(Unreached) as unreached:
        held_sql(shop(ORDERS), "매출은?", {ORDERS}, sql)
    assert not unreached.value.however and unheld_in(shop(ORDERS), "매출은?", {ORDERS}, sql)


def test_sql_it_was_not_added_to_does_not_run(monkeypatch):
    monkeypatch.setattr(withheld_defaults, "_hold", lambda *_: None)
    with pytest.raises(Unreached):
        held_sql(shop(ORDERS), "매출은?", {ORDERS}, "SELECT count(*) AS n FROM shop.orders")


def test_the_rules_of_its_table_s_rows_stay_where_it_is_read_apart():
    tested = SHOP.model_copy(deep=True)
    amount = next(c for c in tested.table(ORDERS).columns if c.name == "amount")
    amount.excludes_rows_when = "60"
    refers = [TermRef(table=ORDERS, column="region", values=["S"])]
    known = of_policy(tested.model_copy(update={"terms": [ours(refers=refers)]}))
    view = seen_by(known)
    sql = (
        "SELECT s.id AS k, count(o.id) AS n FROM shop.stores s LEFT JOIN (SELECT id, store_id, "
        "amount FROM shop.orders WHERE amount IS NULL OR amount <> 60) o ON o.store_id = s.id "
        "GROUP BY s.id"
    )
    from core.query.row_policy import protect_row_policies, require_row_policies

    runs = held_sql(view, "매출은?", {STORES, ORDERS}, protect_row_policies(view, sql))
    require_row_policies(view, runs, "s")
    assert sorted(_ran(loaded(SHOP, SOLD), runs)) == [(1, 1), (2, 1), (3, 0), (4, 0)]
    # One that is kept from them is shown no more than the default is.
    denied = seen_by(known, reads=False, denied=(f"{ORDERS}.amount",))
    count = QuerySpec(
        answerable=True, measures=[Measure(table=ORDERS, aggregation="count", label="n")]
    )
    asked, _ = read(denied, count, "매출 건수")
    plan = compile_plan(denied, asked, today_is=T)
    assert _ran(loaded(SHOP, SOLD), plan.sql) == [(2,)]
    assert '"amount"' in plan.sql and "'S'" in plan.sql
    assert "amount" not in plan.checked_sql and "'S'" not in plan.checked_sql


# Stores hold the default's kind of column, and it says nothing of them.
KINDS = Concept(
    name="region",
    label="지역",
    source="test",
    bindings=[ConceptBinding(table=t, columns=["region"]) for t in (ORDERS, STORES)],
)
OF_THE_ORDERS = f"{ORDERS}.region"
OF_THE_STORES = f"{STORES}.region"
STORES_COUNTED = QuerySpec(
    answerable=True, measures=[Measure(table=STORES, aggregation="count", label="n")]
)
SOLD_BY_STORE = QuerySpec(
    answerable=True,
    measures=[Measure(table=ORDERS, aggregation="sum", column="amount", label="매출")],
    dimensions=[Dimension(table=STORES, column="id", label="매장")],
)
BY_SQL = "SELECT s.id AS k, sum(o.amount) AS m FROM shop.orders o JOIN shop.stores s ON "


@pytest.mark.parametrize("reads_document", [False, True])
@pytest.mark.parametrize(
    "denied", [(), (OF_THE_STORES,), (OF_THE_ORDERS,), (OF_THE_ORDERS, OF_THE_STORES)]
)
def test_a_table_it_does_not_reach_is_counted_for_nobody_before_whose_it_is_is_known(
    reads_document, denied
):
    """Who sees it all is asked whose the stores are; who does not cannot be, and is not given
    every one's: neither the figure nor why, more than that the project's default is not held."""
    known = SHOP.model_copy(
        update={"terms": [ours(refers=shop_refers(ORDERS))], "concepts": [KINDS]}
    )
    view = seen_by(of_policy(known), reads=reads_document, denied=denied)
    for question, spec, sql in (
        ("매장 수", STORES_COUNTED, "SELECT count(*) AS n FROM shop.stores"),
        ("매장별 매출", SOLD_BY_STORE, f"{BY_SQL}s.id = o.store_id GROUP BY s.id"),
    ):
        if reads_document and not denied:
            found = read_scope(view, spec, question, lambda _: None, [], lambda _: None)
            assert found.asking is not None and not view._withheld_defaults
            continue
        asked, _ = read(view, spec, question)
        with pytest.raises(PlanRefusal) as refused:
            compile_plan(view, asked, today_is=T)
        assert refused.value.code == UNREACHED and refused.value.params == {}
        with pytest.raises(Unreached) as unreached:
            held_sql(view, question, reads(sql), sql)
        assert unreached.value.however
    # Whose they are said by the asker, they are counted: by a column that they see.
    if OF_THE_STORES not in denied:
        north = Condition(table=STORES, column="region", op="=", value="N")
        spec = STORES_COUNTED.model_copy(update={"filters": [north]})
        asked, _ = read(view, spec, "지역이 N인 매장 수")
        plan = compile_plan(view, asked, today_is=T)
        assert _ran(loaded(SHOP, SOLD), plan.sql) == [(2,)]
    if OF_THE_ORDERS not in denied:
        said = STORES_COUNTED.model_copy(update={"scopes": [every("region", "every region")]})
        asked, _ = read(view, said, "stores of every region")
        plan = compile_plan(view, asked, today_is=T)
        assert _ran(loaded(SHOP, SOLD), plan.sql) == [(4,)]


def test_one_they_may_read_is_held_and_said_as_it_was_on_the_tables_it_reaches():
    """That the stores have its kind of column is kept from them; what the default says is not."""
    known = SHOP.model_copy(
        update={"terms": [ours(refers=shop_refers(ORDERS))], "concepts": [KINDS]}
    )
    view = seen_by(known, denied=(OF_THE_STORES,))
    assert view._withheld_defaults and [t.term for t in view.terms] == [OUR_COMPANY]
    sold = SOLD_BY_STORE.model_copy(update={"dimensions": []})
    asked, noted = read(view, sold, "매출은?")
    assert codes(noted) == ["scope.default_filter"] and asked.defaulted == [OUR_COMPANY]
    assert asked == with_default_filters(seen_by(known), sold, "매출은?")
    # SQL another path writes without it is refused by what they are told of it, as anyone's is.
    for loose in ("SELECT sum(amount) AS s FROM shop.orders", "SELECT sum(x) FROM shop.orders"):
        assert held_sql(view, "매출은?", {ORDERS}, loose) == loose
    assert ORDERS not in withheld_defaults.to_writer(view, {ORDERS, STORES})


@pytest.mark.parametrize("reads_document", [False, True])
def test_rows_of_a_table_it_does_not_reach_are_counted_where_the_question_says_whose(
    reads_document,
):
    """By the row they name (the sales of a store of N), or by another column of its kind."""
    sold = SOLD_BY_STORE.model_copy(update={"dimensions": []})
    of_n = Condition(table=STORES, column="region", op="=", value="N")
    known = {"terms": [ours(refers=shop_refers(STORES))], "concepts": [KINDS]}
    view = seen_by(of_policy(SHOP.model_copy(update=known)), reads=reads_document)
    asked, _ = read(view, sold.model_copy(update={"filters": [of_n]}), "지역이 N인 매장의 매출")
    assert _ran(loaded(SHOP, SOLD), compile_plan(view, asked, today_is=T).sql) == [(30,)]
    kinds = KINDS.model_copy(
        update={"bindings": [*KINDS.bindings, ConceptBinding(table=STORES, columns=["id"])]}
    )
    first = Condition(table=STORES, column="id", op="=", value="1")
    known = {"terms": [ours(refers=shop_refers(ORDERS))], "concepts": [kinds]}
    view = seen_by(of_policy(SHOP.model_copy(update=known)), reads=reads_document)
    asked, _ = read(view, STORES_COUNTED.model_copy(update={"filters": [first]}), "1번 매장 수")
    assert _ran(loaded(SHOP, SOLD), compile_plan(view, asked, today_is=T).sql) == [(1,)]


def test_another_they_may_read_that_does_not_reach_a_table_is_asked_of_as_it_was():
    """What is kept of one says nothing of another: whose the stores are is asked by the one that
    does not reach them, and the other is held."""
    region = ours(refers=shop_refers(ORDERS))
    first = ours(refers=[TermRef(table=STORES, column="id", values=["1"])])
    hidden = first.model_copy(update={"term": WORD, "source": f"{POLICY}#1"})
    view = seen_by(SHOP.model_copy(update={"terms": [region, hidden], "concepts": [KINDS]}))
    found = read_scope(view, STORES_COUNTED, "매장 수", lambda _: None, [], lambda _: None)
    assert found.asking is not None and says_none(found.asking)
    count = "SELECT count(*) AS n FROM shop.stores"
    assert _ran(loaded(SHOP, SOLD), held_sql(view, "매장 수", {STORES}, count)) == [(1,)]


# A writer that looks at the data, and one told to write again.


class Rows:
    """The shop on DuckDB, each query kept."""

    def __init__(self):
        self.asked, self.db = [], loaded(SHOP, SOLD)

    def __call__(self, _table, sql, *_checked, **_options):
        self.asked.append(sql)
        found = _ran(self.db, sql)
        rows = [[None if v is None else str(v) for v in r] for r in found]
        return QueryResult(["c"] * len(rows[0]) if rows else [], rows, 10)


def test_what_a_writer_looks_at_is_of_the_rows_its_sql_counts():
    view, engine = shop(ORDERS), Rows()
    writer = Writer(
        [look("SELECT count(*) AS c FROM shop.orders")],
        [record("SELECT sum(amount) AS c FROM shop.orders")],
    )
    got = answer_directly(
        "매출은?",
        view,
        client=writer,
        model_id="m",
        run_sql=engine,
        today=date(2026, 1, 1),
        explore=Explore(),
    )
    assert got.status == "answered" and got.rows == [["40"]], got.message
    [(_, failed, said)] = results(writer.sent[1])
    assert not failed and json.loads(said)["rows"] == [["3"]]
    assert all("'N'" in sql for sql in engine.asked)
    assert "'N'" not in told(got, got.explored) and "'N'" not in told(writer.sent)
    assert "'N'" in got.ran and "'N'" not in got.sql
    # So is what its SQL rests on.
    three = Premise(said="세 건", check="SELECT count(*) = 3 AS c FROM shop.orders")
    [held], _ = held_now([three], view, "매출은?", engine)
    assert held.holds is True and "'N'" not in held.check


def test_a_writer_whose_sql_cannot_hold_it_is_told_how_to_read_the_table_and_no_more():
    view, engine = shop(STORES), Rows()
    kept = (
        "SELECT sum(o.amount) AS c FROM shop.orders o LEFT JOIN shop.stores s ON s.id = o.store_id"
    )
    writer = Writer([record(kept)], [record(kept.replace("LEFT JOIN", "JOIN"))])
    got = answer_directly(
        "매장 매출은?", view, client=writer, model_id="m", run_sql=engine, today=date(2026, 1, 1)
    )
    assert got.status == "answered" and got.rows == [["30"]], got.message
    assert len(engine.asked) == 1
    again = told(writer.sent[1])
    assert UNREACHED in again and STORES in again and "'N'" not in again and WORD not in again


def test_a_column_kept_from_them_ends_the_path_at_once():
    writer = Writing("SELECT count(*) AS n FROM dw.devices", "SELECT 1")
    got = answer_directly(
        PLAIN, KEPT, client=writer, model_id="m", run_sql=lambda *_: None, today=T
    )
    assert got.status == "not_answerable" and got.failure_code == "scope.default_filter_unapplied"
    assert says_none(got) and "customer_id" not in told(got) and got.sql == ""


# What is counted beside an answer.


def test_what_an_answer_says_of_the_rows_it_left_out_is_of_the_rows_it_counted():
    from test_query import FakeModel

    each = Condition(table=ORDERS, column="store_id", op="is not null", value="")
    spec = {
        "answerable": True,
        "measures": [
            {
                "table": ORDERS,
                "aggregation": "sum",
                "label": "합",
                "expression": {
                    "op": "+",
                    "left": {"column": {"table": ORDERS, "column": "amount"}},
                    "right": {"column": {"table": ORDERS, "column": "store_id"}},
                },
            }
        ],
        "filters": [each.model_dump(mode="json")],
    }

    def given(view):
        db = loaded(SHOP, SOLD)
        ran = []

        def run_sql(_table, sql, *_checked, **_options):
            ran.append(sql)
            rows = [[None if v is None else str(v) for v in r] for r in _ran(db, sql)]
            return QueryResult(["c"], rows, 0)

        found = answer(
            "매출과 매장 번호의 합",
            view,
            client=FakeModel(spec),
            model_id="m",
            run_sql=run_sql,
            today=T,
        )
        return found, ran

    refers = [TermRef(table=ORDERS, column="region", values=["N"])]
    known = of_policy(SHOP.model_copy(update={"terms": [ours(refers=refers)]}))
    reader, asker = given(seen_by(known, reads=True)), given(seen_by(known))
    assert reader[0].status == asker[0].status == "answered", asker[0].message
    assert reader[0].rows == asker[0].rows
    assert reader[1] == asker[1]

    def left(found):
        return [n for n in found.notes if n.code == "figure.rows_left_out"]

    assert left(reader[0]) == left(asker[0]) != []
    assert says_none(asker[0], but=("c-001",)) and "'N'" not in told(asker[0])


def test_another_copy_of_a_looked_up_table_is_shown_without_it_and_read_with_it():
    from test_outside_parts import named_known

    from core.query.engines import ReplayEngine

    eu, us = "dw.named_eu", "dw.named_us"
    known = named_known()
    area = column("area", "string", "code")
    tables = [t.model_copy(update={"columns": [*t.columns, area]}) for t in known.tables]
    of_area = ours(refers=[TermRef(table=t, column="area", values=["nine"]) for t in (us, eu)])
    said = of_area.model_copy(update={"source": f"{POLICY}#1", "term": WORD})
    known = known.model_copy(update={"tables": tables, "terms": [*known.terms, said]})
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table=us, aggregation="sum", column="remaining", label="잔여 수량")],
        dimensions=[Dimension(table=us, column="doc_id", label="문서 ID")],
        filters=[Condition(table=us, column="name", op="=", value="license-name-0002")],
    )
    ran = []

    def run(at, sql, *_checked, **_limits):
        ran.append((at, sql))
        if at == us:
            return QueryResult(["doc_id", "remaining"], [], 0)
        if "COUNT(" in sql:
            return QueryResult(["count"], [["1"]], 0)
        return QueryResult(["doc_id", "remaining"], [["doc-1", "236"]], 0)

    given = answer(
        "라이선스 US(named_us)의 license-name-0002 잔여 수량",
        seen_by(known),
        engine=ReplayEngine(spec),
        client=None,
        model_id="replay",
        run_sql=run,
        today=T,
        check=False,
    )
    assert given.rows == [["doc-1", "236"]] and [at for at, _ in ran] == [us, eu, eu]
    assert all("'nine'" in sql for _, sql in ran)
    assert "nine" not in told(given) and "area" not in given.sql and "'nine'" in given.ran
    assert codes(given.notes).count(APPLIED) == 1
