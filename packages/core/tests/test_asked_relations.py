"""A question of which relation a definition means, where the data leaves nothing to choose
(core.query.asked_relations): the reader writes the relations it asks between, and what it
computes is held where every row reaches one row by each. Where one row parts them, or nothing
was read of them, the question stands. Synthetic tables and definitions; the models are fakes."""

import json
import re

import pytest
from figure_sql import answered
from test_calculation_reading import definition
from test_query_semantics import column, run, snapshot, table
from test_same_rows import asked as warehouse
from test_same_rows import held_by_files, joined, measured

from core.analysis.athena import QueryFailed
from core.knowledge.document_definitions import CalculationLack, ReadCalculation
from core.knowledge.model import ValueLabel
from core.knowledge.same_rows import (
    CARRIED,
    MOST,
    VERSION,
    measure_same_rows,
    never_read,
    read_ways,
)
from core.query import asked_relations
from core.query import document_calculation as dc
from core.query.firewall import DataScope, visible
from core.query.held import HeldDefinition
from core.query.join_choice import nothing_to_choose
from core.query.plan.resolve_tables import relationships
from core.query.row_scope import RowScope

LOANS, COPIES, DESKS = "lib.loans", "lib.copies", "lib.desks"
FLOORS, BRANCHES, SLIPS = "lib.floors", "lib.branches", "lib.slips"
BY_COPY, BY_DESK = ["copy", "copy_branch"], ["desk", "desk_branch"]
BY_FLOOR = ["desk", "floor", "floor_branch"]


def ident(name):
    return column(name, "string", "identifier")


def number(name):
    return column(name, "double", "measure")


TABLES = [
    table(name, columns, key_columns=[columns[0].name])
    for name, columns in (
        (LOANS, [ident("loan_id"), ident("copy_id"), ident("desk_id"), number("days")]),
        (COPIES, [ident("copy_id"), ident("branch_id")]),
        (DESKS, [ident("desk_id"), ident("branch_id"), ident("floor_id")]),
        (FLOORS, [ident("floor_id"), ident("branch_id")]),
        (BRANCHES, [ident("branch_id"), number("rate")]),
        # The one slip each loan has: of the two, each is the other's.
        (SLIPS, [ident("slip_id"), ident("loan_id"), number("fee")]),
    )
]
JOINS = {
    "copy": joined("copy", LOANS, COPIES, ("copy_id", "copy_id")),
    "copy_branch": joined("copy_branch", COPIES, BRANCHES, ("branch_id", "branch_id")),
    "desk": joined("desk", LOANS, DESKS, ("desk_id", "desk_id")),
    "desk_branch": joined("desk_branch", DESKS, BRANCHES, ("branch_id", "branch_id")),
    "floor": joined("floor", DESKS, FLOORS, ("floor_id", "floor_id")),
    "floor_branch": joined("floor_branch", FLOORS, BRANCHES, ("branch_id", "branch_id")),
}
CHARGE = "loans.days * branches.rate"
SAID = {
    "en": (
        "The charge of a loan is its days times the daily rate of its branch.",
        "Is it the branch of the copy, or the branch of the desk?",
    ),
    "ko": (
        "대출 요금은 대출 일수에 그 지점의 하루 요금을 곱한 값이다.",
        "책이 속한 지점입니까, 창구가 속한 지점입니까?",
    ),
    "ja": (
        "貸出料金は貸出日数にその支店の日額を掛けた値である。",
        "本の支店ですか、窓口の支店ですか。",
    ),
}


def library(*without, **changed):
    joins = {**JOINS, **changed}
    return snapshot(TABLES, [j for name, j in joins.items() if name not in without])


def rows():
    """50 copies and as many desks, a floor each, in 25 branches; each loan of a copy and at a
    desk of one branch."""
    return {
        LOANS: [(f"l{i}", f"c{i % 50}", f"d{i % 50}", 2.0) for i in range(60)],
        COPIES: [(f"c{i}", f"b{i % 25}") for i in range(50)],
        DESKS: [(f"d{i}", f"b{i % 25}", f"f{i}") for i in range(50)],
        FLOORS: [(f"f{i}", f"b{i % 25}") for i in range(50)],
        BRANCHES: [(f"b{i}", float(i)) for i in range(25)],
        SLIPS: [(f"s{i}", f"l{i}", 1.0) for i in range(60)],
    }


def charge(lang="en"):
    return definition("Loan charge", SAID[lang][0])


def which(*ways, asks=SAID["en"][1], why="which_join"):
    lack = {"name": "the branch", "why": why, "asks": asks}
    return {**lack, "ways": list(ways)} if ways else lack


def asking(*missing, sql=CHARGE):
    return {"kind": "figure", "figure": sql, "missing": list(missing)}


def once(view, wrote, d=None, read=None):
    """One reading of a definition by a model that writes `wrote`, whatever it is told."""

    def ask(messages, _asked):
        return json.loads(json.dumps(answered({"messages": messages}, wrote)))

    found = dc._once(ask, view, d or charge(), [], [], {}, read_rows=read)
    assert isinstance(found, ReadCalculation)
    return found


@pytest.mark.parametrize("lang", SAID)
def test_a_question_between_relations_that_reach_one_row_holds_nothing_back(lang):
    known = measured(library(), held := rows())
    asked = SAID[lang][1]
    found = once(known, asking(which(BY_COPY, BY_DESK, asks=asked)), charge(lang))
    assert (found.why, found.lacks) == ("", [])
    # What it was asked, between which relations, stays with it, the one it is read by first.
    [question] = found.settled
    assert (question.name, question.asks) == ("the branch", asked)
    assert sorted(question.ways) == [BY_COPY, BY_DESK]
    kept = HeldDefinition.model_validate(found.held)
    read_by = dc._read_by(known, kept)
    assert read_by == {(LOANS, BRANCHES): {tuple(question.ways[0])}}
    # What the knowledge says of them is not read once more.
    again = once(known, asking(which(BY_COPY, BY_DESK, asks=asked)), charge(lang), unread)
    assert again == found and question.fact is None
    assert run(known, dc.alone(kept), held) == [(2 * sum(i % 25 for i in range(60)) / 60,)]


def test_a_question_between_relations_is_not_held_back_by_what_would_only_be_asked():
    """Which half of the day "before 9" is of was asked of no reading that only asks this."""
    lent = measured(library(), held := rows())
    loans, *others = lent.tables
    at = column("lent_at", "timestamp", "time")
    loans = loans.model_copy(update={"columns": [*loans.columns, at]})
    early = definition("Early charge", "The early charge is that of a loan lent before 9.")
    sum_ = "SUM(loans.days * branches.rate) FILTER (WHERE HOUR(loans.lent_at) < 9)"
    wrote = {
        "kind": "measures",
        "measures": [{"label": "Early charge", "sql": sum_}],
        "missing": [which(BY_COPY, BY_DESK)],
    }
    assert held
    found = once(lent.model_copy(update={"tables": [loans, *others]}), wrote, early)
    assert found.held is not None and len(found.settled) == 1, found


def unread(_chains):
    raise AssertionError("nothing is to be read")


def parted(kind):
    """The library's rows, one loan of which the two ways part at."""
    held = rows()
    if kind == "another":  # at a desk of another branch than its copy's
        held[LOANS][7] = ("l7", "c7", "d8", 2.0)
    elif kind == "none":  # at a desk of no branch
        held[DESKS][7] = ("d7", None, "f7")
    elif kind == "twice":  # its copy's number is two copies'
        held[COPIES].append(("c7", "b7"))
    return held


@pytest.mark.parametrize("kind", ["another", "none", "twice"])
def test_one_row_that_parts_them_leaves_the_question(kind):
    known = measured(library(), parted(kind))
    found = once(known, asking(which(BY_COPY, BY_DESK)))
    assert (found.held, found.why, found.settled) == (None, "open", [])
    [lack] = found.lacks
    assert (lack.why, lack.asks, lack.ways) == ("which_join", SAID["en"][1], [BY_COPY, BY_DESK])


def test_what_was_not_read_leaves_the_question():
    assert once(library(), asking(which(BY_COPY, BY_DESK))).why == "open"


@pytest.mark.parametrize(
    "missing",
    [
        # It says none of the relations it is between, or one alone, or one twice.
        [which()],
        [which(BY_COPY)],
        [which(BY_COPY, BY_COPY)],
        # One is no relation of the catalog, breaks off, or goes to another table.
        [which(BY_COPY, ["desk", "gone"])],
        [which(BY_COPY, ["desk", "copy_branch"])],
        [which(BY_COPY, ["desk"])],
        [which(BY_COPY, BY_DESK, [])],
        # One goes from a branch to the many desks of it.
        [which(BY_COPY, [*BY_COPY, "desk_branch"])],
        # The relations are of other tables than it reads by them.
        [which(["desk", "desk_branch"], ["desk", "floor", "floor_branch"][:2])],
        [which(["copy"], ["copy"])],
        # It asks another thing too, or another thing alone.
        [which(BY_COPY, BY_DESK), which(why="no_column")],
        [which(BY_COPY, BY_DESK), which(BY_COPY, BY_FLOOR)],
        [which(BY_COPY, BY_DESK, why="which_rows")],
        [which(BY_COPY, BY_DESK), which()],
    ],
)
def test_a_question_the_relations_do_not_answer_stands(missing):
    known = measured(library(), rows())
    found = once(known, asking(*missing))
    assert (found.held, found.why) == (None, "open")
    assert [x.asks for x in found.lacks] == [x["asks"] for x in missing]


def test_the_relation_it_is_read_by_is_one_of_those_it_is_between():
    """Named by the document's words, the calculation goes by the desk's floor, which no one has
    read beside the two it asks between."""
    known = measured(library(), rows())
    floor = "the branch its desk's floor is in"
    d = definition("Loan charge", f"The charge of a loan is its days times the rate of {floor}.")
    by = {"name": "own", "table": "branches", "via": BY_FLOOR, "said": floor}
    wrote = asking(which(BY_COPY, BY_DESK), sql="loans.days * own.rate") | {"through": [by]}
    assert once(known, wrote, d).why == "open"
    assert once(known, wrote | {"through": [by | {"via": BY_DESK}]}, d).held is not None
    # Two of as many joins, neither the nearest: the words name one, and no one has read that
    # the other is one with it.
    other = joined("floor_other", FLOORS, BRANCHES, ("floor_id", "branch_id"))
    view = library("desk_branch", floor_other=other)
    asks = {"missing": [which(BY_FLOOR, ["desk", "floor", "floor_other"])]}
    assert once(view, wrote | {"missing": []}, d).held is not None
    assert once(view, wrote | asks, d).why == "open"


def test_a_relation_the_plan_does_not_follow_is_none_that_was_read():
    """A desk's branch is found by a number that is several branches' now: what was read of it
    before, kept in the knowledge, says no more of which is meant."""
    known = measured(library(), rows())
    many = JOINS["desk_branch"].model_copy(update={"parent_unique": False})
    now = library(desk_branch=many).model_copy(update={"same_rows": known.same_rows})
    assert once(now, asking(which(BY_COPY, BY_DESK))).why == "open"
    d = charge()
    d.calculation = once(known, asking(which(BY_COPY, BY_DESK)))
    assert dc.as_read(known, d, [d]) is not None and dc.as_read(now, d, [d]) is None


def test_what_else_is_wrong_is_no_ones_to_hold():
    """The question stands beside a number no words write, and a kind that computes nothing."""
    known = measured(library(), rows())
    wrong = asking(which(BY_COPY, BY_DESK), sql=f"{CHARGE} * 3")
    none = {"kind": "none", "missing": [which(BY_COPY, BY_DESK)]}
    for wrote in (wrong, none):
        found = once(known, wrote)
        assert (found.held, found.why, len(found.lacks)) == (None, "open", 1)


def test_relations_written_in_another_form_say_nothing_and_are_no_fault():
    known = measured(library(), rows())
    for ways in (["copy", "copy_branch"], "copy, desk", [["copy", 1]], {"a": BY_COPY}, None):
        lack = {**which(), "ways": ways}
        found = once(known, asking(lack))
        assert (found.held, found.why, found.lacks[0].ways) == (None, "open", []), ways
    assert "ways" not in CalculationLack(name="n", why="other").model_dump()


def test_the_relations_are_the_same_ones_asked_from_the_other_table():
    """Each loan has one slip and each slip one loan: read on the slips, the branch of the loan
    is asked about from the branch's side as from the slip's."""
    back = {
        "slip": joined("slip", SLIPS, LOANS, ("loan_id", "loan_id")),
        "loan": joined("loan", LOANS, SLIPS, ("loan_id", "loan_id")),
        "charge": joined("charge", LOANS, SLIPS, ("copy_id", "slip_id")),
        "charged": joined("charged", SLIPS, LOANS, ("slip_id", "copy_id")),
    }
    held = rows()
    held[LOANS] = [(f"l{i}", f"s{i}", f"d{i % 50}", 2.0) for i in range(60)]
    known = measured(library("copy", **back), held)
    fee = definition("Fee per day", "The fee of a loan's slip over the days of the loan.")
    sql = "slips.fee / loans.days"
    one = once(known, asking(which(["slip"], ["charged"]), sql=sql), fee)
    other = once(known, asking(which(["loan"], ["charge"]), sql=sql), fee)
    assert one.held == other.held is not None
    assert sorted(one.settled[0].ways) == sorted(other.settled[0].ways)
    # There and back again is no relation of a slip and its loan, whatever its rows say.
    round_, sent = ["slip", "loan", "slip"], []
    read = by_rows(known, held, sent=sent)
    for ways in ((["slip"], round_), (["slip"], ["charged"], round_)):
        assert once(known, asking(which(*ways), sql=sql), fee, read).why == "open"
    assert sent == []
    # Of a relation the catalog has one way round alone, or of the rows of a condition alone,
    # there is no other end: the rest may be one, and what was asked is not.
    third = joined("third", LOANS, SLIPS, ("desk_id", "slip_id"))
    main = back["loan"].model_copy(update={"parent_conditions": [("slip_id", "s1")]})
    for more, ways in (
        ({"third": third}, (["loan"], ["third"])),
        ({"third": third}, (["loan"], ["charge"], ["third"])),
        ({"loan": main}, (["loan"], ["charge"])),
    ):
        view = measured(library("copy", **{**back, **more}), held)
        found = once(view, asking(which(*ways), sql=sql), fee, by_rows(view, held))
        assert (found.held, found.why) == (None, "open"), ways
        assert once(view, asking(which(["slip"], ["charged"]), sql=sql), fee).held is not None


FLOOR_DESK = joined("floor_desk", FLOORS, DESKS, ("floor_id", "floor_id"))
NEAR = joined("near", LOANS, BRANCHES, ("copy_id", "branch_id"))
SLIP = {
    "slip": joined("slip", SLIPS, LOANS, ("loan_id", "loan_id")),
    "loan": joined("loan", LOANS, SLIPS, ("loan_id", "loan_id")),
}


def test_one_relation_written_from_its_two_ends_leaves_nothing_to_choose():
    """A question whose two ways are the same columns joined, the one read from the desk and the
    other from its floor, is between nothing: whatever the rows say, and none are read."""
    known = library("copy", "desk_branch", floor_desk=FLOOR_DESK)
    read = by_rows(known, rows(), sent=(sent := []))
    two = which(BY_FLOOR, ["desk", "floor_desk", "floor_branch"])
    found = once(known, asking(two), read=read)
    assert (found.why, [q.ways for q in found.settled], sent) == ("", [[BY_FLOOR]], [])
    assert found.settled[0].fact is None
    # Of one step each, each from its own end.
    slips = library("copy", **SLIP)
    fee = definition("Fee per day", "The fee of a loan's slip over the days of the loan.")
    for ways in ((["slip"], ["loan"]), (["loan"], ["slip"])):
        found = once(slips, asking(which(*ways), sql="slips.fee / loans.days"), fee)
        assert [len(q.ways) for q in found.settled] == [1], ways
    # It stands while the calculation goes by it, and no longer once it goes by another.
    d = charge()
    d.calculation = once(known, asking(two))
    assert dc.as_read(known, d, [d]) is not None
    nearer = library("copy", "desk_branch", floor_desk=FLOOR_DESK, near=NEAR)
    assert dc.as_read(nearer, d, [d]) is None
    # One way written twice is one alone, and so is one given alone.
    for ways in ((BY_FLOOR, BY_FLOOR), (BY_FLOOR,)):
        assert once(known, asking(which(*ways)), read=read).why == "open", ways
    # Of three, the third is another relation: what its rows say is asked.
    three = library("desk_branch", floor_desk=FLOOR_DESK)
    asked = asking(which(BY_FLOOR, ["desk", "floor_desk", "floor_branch"], BY_COPY))
    assert once(three, asked).why == "open"
    found = once(three, asked, read=by_rows(three, rows(), sent=sent))
    assert found.settled[0].ways == [BY_COPY, BY_FLOOR] and len(sent) == 1


# A measure of the rows of one table alone, of the loans or of their branches.
LONGEST = "Longest loan", "The most days a loan of a branch was out.", "max(loans.days)"
DEAREST = "Dearest rate", "The highest daily rate of a member's loans.", "max(branches.rate)"


def alone(of, *missing):
    label, says, sql = of
    measures = [{"label": label, "sql": sql}]
    wrote = {"kind": "measures", "measures": measures, "missing": list(missing)}
    return definition(label, says), wrote


@pytest.mark.parametrize("of", [LONGEST, DEAREST])
def test_a_calculation_of_one_of_the_two_tables_is_held_where_the_ways_are_one(of):
    """The most days of a branch's loans is read on the loans alone, and the highest rate of a
    member's on the branches. By which the two are met is no part of either, and where every loan
    reaches one branch by each, it is nothing to choose."""
    known = measured(library(), held := rows())
    d, wrote = alone(of, which(BY_COPY, BY_DESK))
    d.calculation = once(known, wrote, d)
    assert [sorted(q.ways) for q in d.calculation.settled] == [[BY_COPY, BY_DESK]]
    assert dc._read_by(known, HeldDefinition.model_validate(d.calculation.held)) == {}
    # What parts them later brings the question back, and what no one has read since.
    assert dc.as_read(known, d, [d]) is not None
    apart = measured(library(), parted("another"))
    for later in (apart, library()):
        assert dc.as_read(later, d, [d]) is None
    # One of them is a relation no longer: the other is all there is. Neither is: it is another.
    assert dc.as_read(measured(library("copy"), held), d, [d]) is not None
    assert dc.as_read(measured(library("copy", "desk_branch"), held), d, [d]) is None
    # And it is not held where the rows part them now, or were not read.
    for view in (apart, library()):
        assert once(view, wrote, d).why == "open"
    d, wrote = alone(of, which(BY_COPY, BY_FLOOR))
    found = once(view := far(), wrote, d, by_rows(view, held))
    assert found.settled[0].ways == found.settled[0].fact.paths == [BY_COPY, BY_FLOOR]
    # One way alone does not say what it is asked against.
    d, wrote = alone(of, which(BY_COPY))
    assert once(known, wrote, d).why == "open"


def test_a_question_of_tables_the_calculation_does_not_meet_stands():
    """How a desk is met with its branch is no question of the loans' days alone, nor of a
    calculation that goes to each of the two from the loan."""
    held = rows()
    ways = which(["desk_branch"], ["floor", "floor_branch"])
    by_desk = joined("only", LOANS, BRANCHES, ("copy_id", "branch_id"))
    at_desk = "case when desks.floor_id is not null then loans.days * branches.rate end"
    for view, d, plain, asked in (
        (library(), *alone(LONGEST), alone(LONGEST, ways)[1]),
        (library("copy", only=by_desk), charge(), asking(sql=at_desk), asking(ways, sql=at_desk)),
    ):
        read = by_rows(view, held, sent=(sent := []))
        assert once(view, plain, d).held is not None
        assert once(view, asked, d, read).why == "open" and sent == []


def test_a_step_named_from_its_other_end_is_the_relation_it_is():
    """A desk has a floor of its own and a floor one desk: the catalog joins them both ways, and
    a way from a loan by its desk's floor may name the one from the floor to its desk."""
    known = measured(library("desk_branch", floor_desk=FLOOR_DESK), held := rows())
    named = ["desk", "floor_desk", "floor_branch"]
    [question] = once(known, asking(which(named, BY_COPY)), read=by_rows(known, held)).settled
    assert question.ways == [BY_COPY, BY_FLOOR]
    # The first of a way too, told by where the second goes on from.
    slips = measured(library("desk_branch", **SLIP), held)
    fee = definition("Slip charge", "The fee of a slip times the daily rate of its branch.")
    wrote = asking(which(["loan", *BY_FLOOR], ["slip", *BY_COPY]), sql="slips.fee * branches.rate")
    [question] = once(slips, wrote, fee, by_rows(slips, held)).settled
    assert question.ways == [["slip", *BY_COPY], ["slip", *BY_FLOOR]]


@pytest.mark.parametrize(
    ("changed", "named"),
    [
        # A floor of many desks: there is no way from it to one of them, nor from the desk
        # by another column, nor where it is one of the desks of a condition alone.
        ({"floor": None, "floor_desk": FLOOR_DESK}, "floor_desk"),
        ({"floor": ("floor_id", "branch_id"), "floor_desk": FLOOR_DESK}, "floor_desk"),
        (
            {
                "floor_desk": FLOOR_DESK.model_copy(
                    update={"parent_conditions": [("branch_id", "b1")]}
                )
            },
            "floor_desk",
        ),
        # A join of neither table the way has come to.
        ({"slip": SLIP["slip"], "loan": SLIP["loan"]}, "slip"),
    ],
)
def test_a_step_that_goes_nowhere_from_its_other_end_leaves_the_question(changed, named):
    joins = {
        name: joined(name, DESKS, FLOORS, join) if isinstance(join, tuple) else join
        for name, join in changed.items()
        if join is not None
    }
    gone = [name for name, join in changed.items() if join is None]
    known = library("desk_branch", *gone, **joins)
    sent = []
    read = by_rows(known, rows(), sent=sent)
    wrote = asking(which(["desk", named, "floor_branch"], BY_COPY))
    assert once(known, wrote, read=read).why == "open" and sent == []


def test_a_step_that_goes_nowhere_is_not_passed_over():
    """What is left of the way without it is another way, which no one asked about."""
    slip_floor = joined("slip_floor", SLIPS, FLOORS, ("slip_id", "floor_id"))
    known = library("desk_branch", slip_floor=slip_floor)
    read = by_rows(known, rows())
    wrote = asking(which(["desk", "floor", "slip_floor", "floor_branch"], BY_COPY))
    assert once(known, wrote, read=read).why == "open" and read.ended == []
    assert once(known, asking(which(BY_FLOOR, BY_COPY)), read=read).held is not None


def test_a_way_from_the_other_table_is_turned_whole_or_not_at_all():
    """A slip is read with its loan by the loan's number and by the desk it names. Asked from the
    loan's side, one of the ways goes by a desk that has many loans: what is left of it, turned,
    leads to the desk, and what that comes to says nothing of the loan."""
    slip_desk = joined("slip_desk", SLIPS, DESKS, ("slip_id", "desk_id"))
    desk_slip = joined("desk_slip", DESKS, SLIPS, ("desk_id", "slip_id"))
    held = rows()
    held[SLIPS] = [(f"d{i}", f"l{i}", 1.0) for i in range(50)]
    known = library("copy", "floor", **SLIP, slip_desk=slip_desk, desk_slip=desk_slip)
    fee = definition("Fee per day", "The fee of a loan's slip over the days of the loan.")
    wrote = asking(which(["loan"], ["desk", "desk_slip"]), sql="slips.fee / loans.days")
    read = by_rows(known, held)
    assert once(known, wrote, fee, read).why == "open" and read.ended == []
    # Turned, a way from the desk leads from the slip to its desk: no relation to the loan.
    wrote = asking(which(["slip"], ["desk_slip"]), sql="slips.fee / loans.days")
    assert once(known, wrote, fee, read).why == "open" and read.ended == []


class Model:
    """A model that writes one record after another."""

    def __init__(self, *records):
        self.records, self.calls = list(records), 0

    def converse(self, **request):
        self.calls += 1
        wrote = answered(request, self.records.pop(0))
        call = {"toolUseId": "t", "name": dc.TOOL, "input": wrote}
        return {
            "output": {"message": {"role": "assistant", "content": [{"toolUse": call}]}},
            "usage": {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2},
            "stopReason": "tool_use",
        }


def read(view, *records):
    model = Model(*records)
    return dc.read(model, "m", view, charge(), [], "the catalog"), model.calls


def test_what_one_reading_asked_stays_with_the_one_that_is_held():
    known = measured(library(), rows())
    whole, asks = asking(), asking(which(BY_COPY, BY_DESK))
    other_way = asking(which(BY_DESK, BY_COPY, asks="By which?"))
    for records in ((whole, asks), (asks, whole), (asks, other_way), (asks, asks)):
        found, calls = read(known, *records)
        assert found.held is not None and calls == 2, records
        assert [sorted(q.ways) for q in found.settled] == [[BY_COPY, BY_DESK]], records
    assert read(known, whole, whole)[0].settled == []
    # One that asks between relations a row parts is answered by no other reading.
    apart = measured(library(), parted("another"))
    for records in ((asks,), (asks, whole)):
        found, calls = read(apart, *records)
        assert (found.held, found.why, calls) == (None, "open", 1)


def test_what_it_was_asked_before_is_answered_beside_the_question():
    """A code called "daily", which the words say in passing: asked of it once, the reading that
    then asks by which relation as well is not asked of it again."""
    known = measured(library(), rows()).model_copy(deep=True)
    [copy_id] = [c for t in known.tables if t.id == LOANS for c in t.columns if c.name == "copy_id"]
    copy_id.value_labels = {"c1": ValueLabel(meaning="daily")}
    whole, asks = asking(), asking(which(BY_COPY, BY_DESK))
    found, calls = read(known, whole, asks, whole, asks)
    assert found.held is not None and calls == 4
    assert [sorted(q.ways) for q in found.settled] == [[BY_COPY, BY_DESK]]


def test_each_of_several_questions_is_to_stand():
    known = measured(library(), rows())
    [near] = known.same_rows
    far_, _ = read_ways(known, chains_of(known, BY_COPY, BY_FLOOR), warehouse(known, rows()), 10**9)
    both = known.model_copy(update={"same_rows": [near, far_]})
    d = charge()
    d.calculation = once(both, asking(which(BY_COPY, BY_DESK), which(BY_FLOOR, BY_COPY)))
    assert len(d.calculation.settled) == 2 and dc.as_read(both, d, [d]) is not None
    # The nearest are one still, and the floor's branch is another for a loan.
    assert dc.as_read(known, d, [d]) is None


def test_a_calculation_stands_while_its_relations_reach_one_row():
    known = measured(library(), rows())
    d = charge()
    d.calculation, _ = read(known, asking(which(BY_COPY, BY_DESK)), asking())

    def stands(view):
        return dc.as_read(view, d, [d]) is not None

    assert stands(known)
    # Kept and read back as it was.
    d.calculation = ReadCalculation.model_validate_json(d.calculation.model_dump_json())
    assert stands(known)
    # Rows that came later part them, or no one has read them since.
    assert not stands(measured(library(), parted("another"))) and not stands(library())
    # One of them is a relation no longer: what is left is the only one, whichever it is.
    for gone in ("copy", "desk"):
        assert stands(measured(library(gone), rows())), gone
    # Neither is, and what is known is of other tables: it goes by one no one asked about.
    [known_] = known.same_rows
    of_desks = known_.model_copy(update={"table": DESKS, "paths": [["floor"], ["desk"]]})
    neither = library("copy", "desk_branch")
    for facts in ([], [of_desks]):
        assert not stands(neither.model_copy(update={"same_rows": facts}))
    # One goes by other columns now, or the calculation by a relation that was not asked of.
    moved = joined("desk_branch", DESKS, BRANCHES, ("desk_id", "branch_id"))
    assert not stands(measured(library(desk_branch=moved), rows()))
    # What the rows say of it is asked of it as it is now, and never of what it was.
    moved, held = joined("desk_branch", DESKS, BRANCHES, ("floor_id", "branch_id")), rows()
    held[DESKS] = [(desk, branch, branch) for desk, branch, _ in held[DESKS]]
    now = measured(library(desk_branch=moved), held)
    assert stands(now) and not stands(now.model_copy(update={"same_rows": known.same_rows}))
    now = library(near=NEAR)
    assert not stands(measured(now, rows()))
    assert not stands(now.model_copy(update={"same_rows": known.same_rows}))


# ---- relations of more joins than another, read for the question (same_rows.read_ways) -----


def by_rows(known, held, budget=10**9, sent=None, **more):
    """Reads the relations asked about on these rows, the outcome of each read in `ended`."""
    ended = []

    def read(chains):
        fact, made = read_ways(known, chains, warehouse(known, held, sent), budget, **more)
        ended.append(made.outcome)
        return fact

    read.ended = ended
    return read


def far():
    """Of the two ways to a branch one is longer: by the floor of the desk."""
    return library("desk_branch")


@pytest.mark.parametrize("lang", SAID)
def test_a_longer_relation_is_read_beside_the_one_it_is_read_by(lang):
    known = measured(far(), held := rows())
    # The analysis compares the nearest alone, and one of them is.
    assert known.same_rows == []
    wrote = asking(which(BY_FLOOR, BY_COPY, asks=SAID[lang][1]))
    assert once(known, wrote, charge(lang)).why == "open"
    read = by_rows(known, held, sent=(sent := []))
    found = once(known, wrote, charge(lang), read)
    assert (found.why, read.ended) == ("", ["same"])
    [question] = found.settled
    assert question.ways == [BY_COPY, BY_FLOOR] == question.fact.paths
    assert (question.fact.table, question.fact.other_table) == (LOANS, BRANCHES)
    assert (question.fact.rows, question.fact.met, bool(question.fact.read_on)) == (60, 60, True)
    # The columns they are joined by, and no other, are read, in one query.
    [sql] = sent
    assert not {"days", "rate", "loan_id"} & set(re.findall(r"\w+", sql))
    kept = HeldDefinition.model_validate(found.held)
    assert run(known, dc.alone(kept), held) == [(2 * sum(i % 25 for i in range(60)) / 60,)]


def nearly(kind):
    """The library's rows, one of which leaves the longer way elsewhere than the shorter."""
    held = rows()
    if kind == "one row":  # the last loan alone is at a desk of another branch
        held[LOANS][59] = ("l59", "c9", "d10", 2.0)
    elif kind == "one side":  # a floor of no branch: the longer way finds none
        held[FLOORS][7] = ("f7", None)
    elif kind == "no key":  # a loan at no desk
        held[LOANS][7] = ("l7", "c7", None, 2.0)
    elif kind == "many":  # a floor's number is two floors', both of the branch
        held[FLOORS].append(("f7", "b7"))
    elif kind == "many of the last":  # a branch's number is two branches'
        held[BRANCHES].append(("b7", 7.0))
    elif kind == "few":  # both ways reach the same, and no more than a few branches
        held[COPIES] = [(f"c{i}", f"b{i % 19}") for i in range(50)]
        held[FLOORS] = [(f"f{i}", f"b{i % 19}") for i in range(50)]
    return held


@pytest.mark.parametrize(
    ("kind", "ended"),
    [
        ("one row", "apart"),
        ("one side", "apart"),
        ("no key", "apart"),
        ("many", "apart"),
        ("many of the last", "apart"),
        ("few", "same_rows.few"),
    ],
)
def test_a_longer_relation_that_parts_at_one_row_leaves_the_question(kind, ended):
    known = measured(far(), held := nearly(kind))
    read = by_rows(known, held)
    found = once(known, asking(which(BY_FLOOR, BY_COPY)), read=read)
    assert (found.held, found.why, found.settled, read.ended) == (None, "open", [], [ended])


def test_two_of_three_that_are_one_leave_the_question():
    known, held = library(), nearly("one side")
    read = by_rows(known, held)
    three = asking(which(BY_COPY, BY_DESK, BY_FLOOR))
    assert once(measured(known, held), three, read=read).why == "open"
    assert read.ended == ["apart"]
    # Of the two that are one it was not asked.
    assert once(measured(known, held), asking(which(BY_COPY, BY_DESK))).held is not None


def test_a_row_neither_reaches_by_is_no_difference():
    held = rows()
    held[LOANS] += [("l60", None, None, 2.0), ("l61", "gone", "gone", 2.0)]
    known = measured(far(), held)
    found = once(known, asking(which(BY_FLOOR, BY_COPY)), read=by_rows(known, held))
    assert (found.settled[0].fact.rows, found.settled[0].fact.met) == (62, 60)


def test_what_may_not_be_read_or_is_not_answered_leaves_the_question():
    known = measured(far(), held := rows())
    wrote = asking(which(BY_FLOOR, BY_COPY))

    def fails(_cap):
        def query(_sql):
            raise QueryFailed("stopped", scanned_bytes=7)

        return query

    def unanswered(chains):
        fact, read = read_ways(known, chains, fails, 10**9)
        assert (read.outcome, read.scanned_bytes) == ("same_rows.failed", 7)
        return fact

    late = by_rows(known, held, time_left=lambda: 0.0)
    spent = by_rows(known, held, budget=0)
    for read in (late, spent, unanswered):
        assert once(known, wrote, read=read).why == "open"
    assert (late.ended, spent.ended) == (["same_rows.over_time"], ["same_rows.over_budget"])
    # What it may scan is what the warehouse is told.
    caps = []

    def within(cap):
        caps.append(cap)
        return warehouse(known, held)(cap)

    fact, _ = read_ways(known, chains_of(known, BY_COPY, BY_FLOOR), within, 123)
    assert fact is not None and caps == [123]


def chains_of(view, *ways):
    joins = {j.id: j for j in view.joins}
    return [tuple(joins[i] for i in way) for way in ways]


@pytest.mark.parametrize(
    "changed",
    [
        # The parent holds the same key twice at times, or is met on the child's own day.
        {"parent_unique": False, "parent_repeats": 2},
        {"aligned_on": ("branch_id", "branch_id")},
        # It is the row of a key under a condition alone.
        {"parent_conditions": [("branch_id", "b1")]},
    ],
)
def test_relations_whose_columns_do_not_tell_the_row_alone_are_not_read(changed):
    floor = JOINS["floor_branch"].model_copy(update=changed)
    known = library("desk_branch", floor_branch=floor)
    sent = []
    chains = chains_of(known, BY_COPY, BY_FLOOR)
    fact, read = read_ways(known, chains, warehouse(known, rows(), sent), 10**9)
    assert (fact, read.outcome, sent) == (None, "same_rows.refused", [])


def test_codes_of_two_groups_are_no_one_row_though_they_are_written_alike():
    """A dictionary's code is one of a group's: the same letters of another are another row."""
    codes = table(
        "lib.codes",
        [ident("family"), ident("code"), column("name", "string", "attribute")],
        role="dictionary",
        key_columns=["family", "code"],
    )
    visits = table("lib.visits", [ident("id"), ident("why"), ident("how")], key_columns=["id"])

    def of(name, group):
        under = {"parent_conditions": [("family", group)]}
        return joined(name, "lib.visits", "lib.codes", (name, "code"), **under)

    held = {
        "lib.visits": [(f"v{i}", f"{i % 25}", f"{i % 25}") for i in range(50)],
        "lib.codes": [(group, f"{i}", "x") for i in range(25) for group in ("why", "how")],
    }
    for groups, ended in ((("why", "how"), "same_rows.refused"), (("why", "why"), "same")):
        joins = [of("why", groups[0]), of("how", groups[1])]
        known = snapshot([codes, visits], joins)
        chains = chains_of(known, ["why"], ["how"])
        fact, read = read_ways(known, chains, warehouse(known, held), 10**9)
        assert (read.outcome, fact is not None) == (ended, ended == "same")


def test_more_relations_than_a_question_offers_are_not_read():
    keys = [f"k{i}" for i in range(MOST + 1)]
    stays = table("lib.stays", [ident("id"), *map(ident, keys)], key_columns=["id"])
    joins = [joined(k, "lib.stays", BRANCHES, (k, "branch_id")) for k in keys]
    known = snapshot([stays, *(t for t in TABLES if t.id == BRANCHES)], joins)
    held = {
        "lib.stays": [(f"s{i}", *[f"b{i % 25}"] * len(keys)) for i in range(50)],
        BRANCHES: rows()[BRANCHES],
    }
    ways = [[key] for key in keys]
    fact, read = read_ways(known, chains_of(known, *ways), warehouse(known, held), 10**9)
    assert (fact, read.outcome) == (None, "same_rows.many")
    fact, read = read_ways(known, chains_of(known, *ways[1:]), warehouse(known, held), 10**9)
    assert (len(fact.paths), read.outcome) == (MOST, "same")


def test_what_was_read_for_a_question_holds_until_the_next_analysis():
    known = measured(far(), held := rows())
    known.analysis_runs = ["first", "second"]
    d = charge()
    model = Model(asking(which(BY_FLOOR, BY_COPY)), asking())
    d.calculation = dc.read(model, "m", known, d, [], "the catalog", read_rows=by_rows(known, held))
    d.calculation = ReadCalculation.model_validate_json(d.calculation.model_dump_json())
    [question] = d.calculation.settled
    assert question.analysis == "second" and question.fact is not None

    def stands(view):
        return dc.as_read(view, d, [d]) is not None

    assert stands(known) and stands(known.model_copy(update={"version": known.version + 1}))
    assert asked_relations.read_for(known, [d, charge()]) == [question.fact]
    # A later analysis read the rows anew; a person kept to some rows may miss one of a way.
    later = known.model_copy(update={"analysis_runs": ["first", "second", "third"]})
    theirs = known.model_copy()
    theirs._scoped = True
    for view in (later, theirs):
        assert not stands(view) and asked_relations.read_for(view, [d]) == []
    # The later one says it of them too, as part of its knowledge.
    told = later.model_copy(update={"same_rows": [question.fact]})
    assert stands(told)
    told._scoped = True
    assert stands(told)
    # One of their joins goes by other columns now.
    moved = joined("floor", DESKS, FLOORS, ("desk_id", "floor_id"))
    joins = [moved if j.id == "floor" else j for j in told.joins]
    assert not stands(told.model_copy(update={"joins": joins}))


# ---- kept in the knowledge by the next analysis (same_rows.measure_same_rows's `asked`) ----


def analysed(known, held, sent=None, *, source="s", **more):
    """The knowledge as the next analysis publishes it on these rows, and how each read ended."""
    fresh = known.model_copy(update={"analysis_runs": [*known.analysis_runs, "next"]})
    return measure_same_rows(fresh, warehouse(fresh, held, sent), 10**9, source_id=source, **more)


def asked_before(known, held):
    """A definition held by what was read for its question since the last analysis."""
    d = charge()
    model = Model(asking(which(BY_FLOOR, BY_COPY)), asking())
    d.calculation = dc.read(model, "m", known, d, [], "the catalog", read_rows=by_rows(known, held))
    assert d.calculation.settled[0].fact is not None
    return d


def of(known, *definitions):
    """What the next analysis is given of these definitions, beside the version before it."""
    return {
        "asked": asked_relations.ways_asked(definitions),
        "since": asked_relations.read_for(known, definitions),
        "previous": known,
    }


def test_the_next_analysis_reads_what_was_asked_and_it_is_knowledge_from_then_on():
    known = measured(far(), held := rows())
    d, sent = asked_before(known, held), []
    read, made = analysed(known, held, sent, **of(known, d))
    [fact] = read.same_rows
    assert (fact.paths, fact.rows, bool(fact.read_on)) == ([BY_COPY, BY_FLOOR], 60, True)
    assert ([r.outcome for r in made], len(sent)) == (["same"], 1)
    assert dc.as_read(read, d, [d]) is not None
    # Not asked about, it would be read no more, and the owner asked again.
    alone, made = analysed(known, held)
    assert (alone.same_rows, made, dc.as_read(alone, d, [d])) == ([], [], None)
    # The next definition that asks between them is held by the knowledge itself.
    [question] = once(read, asking(which(BY_FLOOR, BY_COPY))).settled
    assert question.fact is None
    # And that one asks for it at the analysis after.
    after, _ = analysed(read, held, asked=[question.ways], previous=read)
    assert [f.paths for f in after.same_rows] == [[BY_COPY, BY_FLOOR]]


@pytest.mark.parametrize(
    "kind", ["one row", "one side", "no key", "many", "many of the last", "few"]
)
def test_a_row_that_parts_them_since_brings_the_question_back(kind):
    known = measured(held_by_files(far()), rows())
    d = asked_before(known, rows())
    now = held_by_files(known, FLOORS)
    read, [made] = analysed(now, nearly(kind), **of(known, d))
    assert read.same_rows == [] and made.outcome in ("apart", "same_rows.few")
    assert dc.as_read(read, d, [d]) is None


def test_what_was_read_of_files_that_have_not_changed_is_not_read_again():
    known = measured(held_by_files(far()), held := rows())
    d, sent = asked_before(known, held), []
    [question] = d.calculation.settled
    read, [made] = analysed(known, held, sent, **of(known, d))
    assert (read.same_rows, made.reason, made.rows, sent) == ([question.fact], CARRIED, 60, [])
    # The version before holds it at the analysis after, which reads it no more either.
    later, [made] = analysed(read, held, sent, asked=[question.ways], previous=read)
    assert (later.same_rows, made.reason, sent) == ([question.fact], CARRIED, [])
    # Asked to read all again, it is; and it stands where that cannot be.
    again, [made] = analysed(read, held, sent, asked=[question.ways], previous=read, again=True)
    assert (made.reason, len(sent), len(again.same_rows)) == ("", 1, 1)
    late = {"asked": [question.ways], "previous": read, "time_left": lambda: 0.0}
    stood, [made] = analysed(read, held, sent, again=True, **late)
    assert (made.outcome, made.reason) == ("same_rows.over_time", CARRIED)
    assert (stood.same_rows, len(sent)) == ([question.fact], 1)
    # A table on the way holds other files: it is read again, or not known any more.
    now = held_by_files(read, FLOORS)
    fresh, [made] = analysed(now, held, sent, **of(known, d))
    assert (made.reason, len(sent), len(fresh.same_rows)) == ("", 2, 1)
    assert fresh.same_rows[0].held != question.fact.held
    gone, [made] = analysed(now, held, sent, **late)
    assert (gone.same_rows, made.outcome, made.reason) == ([], "same_rows.over_time", "")


def test_an_analysis_of_another_source_keeps_it_and_reads_nothing():
    known = measured(far(), held := rows())
    d, sent = asked_before(known, held), []
    [question] = d.calculation.settled
    read, made = analysed(known, held, sent, source="o", **of(known, d, d))
    assert (read.same_rows, made, sent) == ([question.fact], [], [])
    assert dc.as_read(read, d, [d]) is not None
    # Not known, they are no more read for being asked about: they are the other source's.
    read, made = analysed(known, held, sent, source="o", asked=[question.ways])
    assert (read.same_rows, made, sent) == ([], [], [])


def test_what_several_ask_is_read_once_and_nothing_the_rest_tells():
    sent = []
    odd = [[BY_COPY], [], [BY_COPY, []], [BY_COPY, ["gone"]], [BY_COPY, ["desk"]]]
    ways = [[BY_COPY, BY_FLOOR], [BY_FLOOR, BY_COPY], *odd]
    read, made = analysed(far(), rows(), sent, asked=ways)
    assert (len(sent), len(made), len(read.same_rows)) == (1, 1, 1)
    # Found apart for one, they are for the other; one for three ways, they are for two.
    sent.clear()
    read, made = analysed(far(), nearly("one row"), sent, asked=ways)
    assert ([r.outcome for r in made], len(sent), read.same_rows) == (["apart"], 1, [])
    sent.clear()
    three = [BY_DESK, BY_FLOOR, BY_COPY]
    read, made = analysed(library(), rows(), sent, asked=[three, *ways])
    assert [(r.paths, r.outcome) for r in made] == [(2, "same"), (3, "same")]
    assert (len(sent), [len(f.paths) for f in read.same_rows]) == (2, [2, 3])
    # The nearest are compared as they were, asked about or not, whatever comes of it.
    for held in (rows(), parted("another")):
        sent.clear()
        plain, made = analysed(library(), held, sent)
        beside, more = analysed(library(), held, sent, asked=[[BY_COPY, BY_DESK]])
        assert (beside.same_rows, more) == (plain.same_rows, made) and len(sent) == 2


def test_that_a_source_was_read_is_said_of_its_tables_whatever_is_asked():
    left = iter([1.0, 0.0])
    ways = [[BY_COPY, BY_FLOOR]]
    out, made = analysed(library(), rows(), asked=ways, time_left=lambda: next(left))
    assert [r.outcome for r in made] == ["same", "same_rows.over_time"]
    assert out.same_rows_read == {"s": VERSION} and never_read(out) == {}


def test_a_question_that_names_none_is_told_by_the_nearest_alone():
    """A longer way that is one with a nearest says nothing of the other nearest."""
    known, held = library(), parted("another")
    read, _ = analysed(known, held, asked=[[BY_COPY, BY_FLOOR]])
    # That loan's desk is on a floor of another branch too: take its floor to the copy's.
    assert read.same_rows == []
    held[FLOORS][8] = ("f8", "b7")
    held[LOANS] = [one for one in held[LOANS] if one[2] != "d8" or one[0] == "l7"]
    read, _ = analysed(known, held, asked=[[BY_COPY, BY_FLOOR]])
    [fact] = read.same_rows
    assert fact.paths == [BY_COPY, BY_FLOOR]
    assert len(relationships(read, LOANS, BRANCHES)) == 2 and nothing_to_choose(read) == {}
    # With each of the nearest in it there is nothing to choose, said once.
    [near] = measured(known, rows()).same_rows
    every, _ = read_ways(
        known, chains_of(known, BY_COPY, BY_DESK, BY_FLOOR), warehouse(known, rows()), 10**9
    )
    for facts in ([every], [near, every]):
        held_so = known.model_copy(update={"same_rows": facts})
        assert nothing_to_choose(held_so) == {LOANS: [BRANCHES]}
    # And where one is nearest there never was.
    assert nothing_to_choose(far().model_copy(update={"same_rows": [fact]})) == {}


def test_one_kept_from_rows_on_the_way_is_not_told_by_what_was_read_of_them():
    known = measured(far(), held := rows())
    d = asked_before(known, held)
    read, _ = analysed(known, held, **of(known, d))
    every = frozenset(t.id for t in read.tables)

    def seen(table_, column_):
        rule = RowScope(values=frozenset({"b1", "c1"}), table=table_, column=column_)
        return visible(read, DataScope(every, rows=(rule,)))

    assert dc.as_read(seen(FLOORS, "branch_id"), d, [d]) is None
    # A loan kept from them is kept whichever way it is read.
    assert dc.as_read(seen(LOANS, "copy_id"), d, [d]) is not None
    # One who is shown one of the two alone is answered by it, as whatever they ask is.
    alone = visible(read, DataScope(every, frozenset({f"{DESKS}.floor_id"})))
    assert alone.same_rows == [] and dc.as_read(alone, d, [d]) is not None
