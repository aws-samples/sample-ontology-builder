"""A question of which relation a definition means, where the data leaves nothing to choose
(core.query.asked_relations): the reader writes the relations it asks between, and what it
computes is held where every row reaches one row by each. Where one row parts them, or nothing
was read of them, the question stands. Synthetic tables and definitions; the models are fakes."""

import json
import re

import pytest
from test_calculation_reading import definition
from test_query_semantics import column, run, snapshot, table
from test_same_rows import asked as warehouse
from test_same_rows import joined, measured

from core.analysis.athena import QueryFailed
from core.knowledge.document_definitions import CalculationLack, ReadCalculation
from core.knowledge.same_rows import MOST, read_ways
from core.query import asked_relations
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


def once(view, wrote, d=None, read=None):
    """One reading of a definition by a model that writes `wrote`, whatever it is told."""

    def ask(_messages):
        return json.loads(json.dumps(wrote))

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
