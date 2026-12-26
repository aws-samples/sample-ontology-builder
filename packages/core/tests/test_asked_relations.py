"""A question of which relation a definition means, where the data leaves nothing to choose
(core.query.asked_relations): the reader writes the relations it asks between, and what it
computes is held where every row reaches one row by each. Where one row parts them, or nothing
was read of them, the question stands. Synthetic tables and definitions; the models are fakes."""

import json

import pytest
from test_calculation_reading import definition
from test_query_semantics import column, run, snapshot, table
from test_same_rows import joined, measured

from core.knowledge.document_definitions import CalculationLack, ReadCalculation
from core.query import document_calculation as dc
from core.query.held import HeldDefinition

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


def once(view, wrote, d=None):
    """One reading of a definition by a model that writes `wrote`, whatever it is told."""
    found = dc._once(lambda _: json.loads(json.dumps(wrote)), view, d or charge(), [], [], {})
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
    assert run(known, dc.alone(kept), held) == [(2 * sum(i % 25 for i in range(60)) / 60,)]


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
    # There and back again is no relation of a slip and its loan.
    round_ = ["slip", "loan", "slip"]
    assert once(known, asking(which(["slip"], ["charged"], round_), sql=sql), fee).why == "open"
    # Of a relation the catalog has one way round alone there is no other end.
    known = measured(library("copy", **{k: v for k, v in back.items() if k != "charged"}), held)
    assert once(known, asking(which(["loan"], ["charge"]), sql=sql), fee).why == "open"


class Model:
    """A model that writes one record after another."""

    def __init__(self, *records):
        self.records, self.calls = list(records), 0

    def converse(self, **_):
        self.calls += 1
        call = {"toolUseId": "t", "name": dc.TOOL, "input": self.records.pop(0)}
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
    assert not stands(measured(library("copy", "desk_branch"), rows()))
    # One goes by other columns now, or the calculation by a relation that was not asked of.
    moved = joined("desk_branch", DESKS, BRANCHES, ("desk_id", "branch_id"))
    assert not stands(measured(library(desk_branch=moved), rows()))
    nearer = joined("near", LOANS, BRANCHES, ("copy_id", "branch_id"))
    assert not stands(measured(library(near=nearer), rows()))
