"""What a description says of its results is held to them (core.query.said_figures).

The case it is made for: 81 rows, right to the last digit, whose second highest was called
the highest (2026-12-03). The rows here are made up; nothing of them is in the product."""

import random
from dataclasses import replace

import pytest

from core.query.result_facts import column_extremes, value_counts
from core.query.said_figures import Results, Table

COLUMNS = ["seller", "orders", "return_rate", "against_average"]


def table(columns, rows, *, whole=True) -> Table:
    if not whole:
        return Table(columns, rows, whole=False)
    return Table(columns, rows, column_extremes(columns, rows), value_counts(columns, rows))


def sellers() -> list[list[str]]:
    """81 sellers in no order of theirs: SP0452 is first (0.654), SP0817 second (0.6071),
    SP0943 third (0.5656), and SP0276 and SP0301 share the least (0.0056)."""
    draw = random.Random(81)
    rates = [0.654, 0.6071, 0.5656, 0.0056, 0.0056]
    names = ["SP0452", "SP0817", "SP0943", "SP0276", "SP0301"]
    while len(rates) < 81:
        rates.append(round(draw.uniform(0.0101, 0.5599), 4))
        names.append(f"SP1{len(names):03}")
    rows = [
        [name, str(draw.randint(11, 97)), str(rate), "above" if rate > 0.3003 else "below"]
        for name, rate in zip(names, rates, strict=True)
    ]
    draw.shuffle(rows)
    return rows


ROWS = sellers()
SELLERS = table(COLUMNS, ROWS)
ABOVE = sum(1 for row in ROWS if row[3] == "above")
BELOW = 81 - ABOVE


def kinds(text: str, results: Results | None = None) -> list[tuple[str, str]]:
    found = (results or Results([SELLERS])).doubts(text)
    return [(d.kind, d.said) for d in found]


@pytest.mark.parametrize(
    "wrong",
    [
        "가장 높은 반품률은 SP0817의 0.6071입니다.",
        "The highest return rate is SP0817's, at 0.6071.",
        "返品率が最も高いのはSP0817の0.6071です。",
        "- **SP0817**: 0.6071 (최고)",
    ],
)
def test_the_second_highest_called_the_highest_is_a_doubt_in_any_language(wrong):
    (doubt,) = Results([SELLERS]).doubts(f"판매자는 모두 81명입니다.\n{wrong}")
    assert (doubt.kind, doubt.said) == ("chosen", "SP0817")
    # What its writer is told is the results' own: where it stands and who stands first.
    place = next(c for c in doubt.facts["columns"] if c["column"] == "return_rate")
    assert (place["place"], place["highest_row"], place["highest"]) == (2, "SP0452", "0.654")
    assert doubt.facts["of"] == 81


@pytest.mark.parametrize(
    "right",
    [
        "가장 높은 반품률은 SP0452의 0.654입니다.",
        # The second is said beside the first, and a third beside both.
        "반품률은 SP0452(0.654)가 가장 높고 SP0817(0.6071)이 그다음입니다.",
        "1. SP0452: 65.4%\n2. SP0817: 60.71%\n3. SP0943: 56.56%",
        "판매자 81명 중 SP0452가 0.65로 1위입니다.",
        "Both SP0276 and SP0301 have the lowest rate, 0.0056.",
        "",
        "반품률은 판매자마다 다릅니다.",
    ],
)
def test_what_the_result_bears_out_is_no_doubt(right):
    assert kinds(right) == []


def test_the_first_rows_of_each_mark_are_its_examples():
    above = [row for row in ROWS if row[3] == "above"]
    below = [row for row in ROWS if row[3] == "below"]

    def named(*rows):
        return ", ".join(f"{row[0]} ({row[2]})" for row in rows)

    assert kinds(f"e.g. {named(*above[:3])} are above, {named(below[0])} is below.") == []
    # One further down needs those before it, whichever mark it has.
    said = f"e.g. {named(above[0], above[5])} are above, {named(below[0])} is below."
    assert kinds(said) == [("chosen", above[5][0])]
    # A mark excuses its first rows alone: the second highest is still not the highest.
    assert ("chosen", "SP0817") in kinds(f"{named(below[0])} is below; SP0817 (0.6071) is highest.")


@pytest.mark.parametrize("places", [2, 5, 10])
def test_the_first_row_of_one_mark_alone_is_no_example_of_it(places):
    """In a table by region, sorted by its rate, the second highest is most often the first
    of its region: called the highest, it is doubted as in any other table."""
    columns = ["seller", "region", "return_rate"]
    ranked = sorted(ROWS, key=lambda row: -float(row[2]))
    region = [f"Region {k % places}" for k in range(len(ranked))]
    held = table(columns, [[r[0], at, r[2]] for r, at in zip(ranked, region, strict=True)])
    results = Results([held])
    for wrong in (
        "The highest return rate is SP0817's, at 0.6071.",
        "SP0817 (Region 1) has the lowest return rate.",
        "가장 높은 반품률은 Region 1의 SP0817(0.6071)입니다.",
    ):
        assert ("chosen", "SP0817") in kinds(wrong, results), (places, wrong)
    # The first of every region, each beside its own, is an example of each.
    firsts = ", ".join(f"{ranked[k][0]} ({region[k]})" for k in range(places))
    assert kinds(f"e.g. {firsts}.", results) == []


def test_a_column_marking_some_rows_alone_makes_no_example_of_them():
    # One value and blanks: the only marked rows are named as such, not as the highest.
    columns = ["seller", "watch", "return_rate"]
    rows = [[r[0], "watch" if k in (7, 9, 30) else "", r[2]] for k, r in enumerate(ROWS)]
    text = f"The highest return rate is {rows[7][0]}'s."
    assert kinds(text, Results([table(columns, rows)])) == [("chosen", rows[7][0])]


def test_a_row_the_person_named_is_theirs_to_ask_about():
    text = "SP0817의 반품률은 0.6071입니다."
    assert kinds(text) == [("chosen", "SP0817")]
    assert kinds(text, Results([SELLERS], asked="SP0817은 어때?")) == []


def test_one_of_several_holding_the_same_value_is_said_with_the_rest():
    assert kinds("The lowest rate is SP0276's, 0.0056.") == [("tied", "SP0276")]


def test_a_number_that_is_another_row_s():
    text = "반품률은 SP0452(0.6071)가 가장 높고 SP0817(0.654)이 그다음입니다."
    assert kinds(text) == [("paired", "0.6071"), ("paired", "0.654")]
    (doubt, _) = Results([SELLERS]).doubts(text)
    assert doubt.facts["of"]["seller"] == "SP0452" and doubt.facts["is_of"] == ["SP0817"]
    # A row written out in a table holds only its own cells.
    orders = {row[0]: row[1] for row in ROWS}
    row = f"| SP0452 | {orders['SP0452']} | 0.654 |"
    assert kinds(row) == []
    wrong = row.replace(orders["SP0452"], str(int(orders["SP0452"]) + 1))
    assert [kind for kind, _ in kinds(wrong)] == ["paired"]


def test_a_count_that_is_another_value_s():
    assert ABOVE != BELOW
    assert kinds(f"above {ABOVE}명, below {BELOW}명입니다.") == []
    assert kinds(f"above {BELOW}명, below {ABOVE}명입니다.") == [("counted", str(BELOW))]
    assert kinds(f"{ABOVE} sellers are above the average.") == []
    (doubt,) = Results([SELLERS]).doubts(f"{BELOW} sellers are above the average.")
    assert doubt.kind == "counted"
    assert doubt.facts["rows_by_value"] == {"above": ABOVE, "below": BELOW}


def test_a_number_nothing_holds_is_a_doubt_and_one_step_of_arithmetic_is_not():
    sales = table(["region", "sales"], [["North", "400"], ["South", "250"], ["West", "350"]])
    held = Results([sales], asked="목표 1,200은 달성했어?", told="원화 기준, 배송비 37 제외")

    def said(text: str) -> list[tuple[str, str]]:
        return kinds(text, held)

    assert said("매출은 모두 1,000이고 North가 40%입니다.") == []  # a total, and a share of it
    assert said("North 400은 South 250보다 150 많은 1.6배입니다.") == []
    assert said("목표 1,200에 200 모자란 1,000입니다. 배송비 37은 뺐습니다.") == []
    assert said("세 지역의 매출은 모두 1,340입니다.") == [("unfounded", "1,340")]
    assert said("전년보다 12.5% 늘었습니다.") == [("unfounded", "12.5%")]
    # Its writer may show the calculation: of numbers it has, that gives what it says.
    assert held.worked_out("47.5%", "(400 + 75) / 1000 * 100") is False
    assert held.worked_out("65%", "(400 + 250) / 1000 * 100") is True
    assert held.worked_out("66%", "(400 + 250) / 1000 * 100") is False


def test_of_a_result_cut_short_no_row_shown_is_the_highest_of_all():
    first = sorted(ROWS, key=lambda row: -float(row[2]))[:20]
    cut = Results([table(COLUMNS, first, whole=False)])
    # Its first rows in the order given are its first rows; any other is one of those seen.
    assert kinds("앞의 두 판매자는 SP0452, SP0817입니다.", cut) == []
    (doubt,) = cut.doubts("SP0943의 반품률이 눈에 띕니다.")
    assert doubt.kind == "chosen" and doubt.facts["rows_missing"] is True
    # The highest of those shown is not the highest there is, however it looks beside them.
    shown = [row for row in ROWS if row[0] != "SP0452"][:20]
    most = max(shown, key=lambda row: float(row[2]))[0]
    assert shown[0][0] != most
    part = table(COLUMNS, shown, whole=False)
    said = f"반품률이 가장 높은 판매자는 {most}입니다."
    assert kinds(said, Results([part])) == [("chosen", most)]
    # What is computed over every row may be said, wherever its row is among those shown.
    known = replace(part, rows=[*shown, first[0]], extremes=SELLERS.extremes)
    assert kinds("반품률이 가장 높은 판매자는 SP0452입니다.", Results([known])) == []
    assert kinds(said, Results([known])) == [("chosen", most)]


def test_rows_without_the_value_are_counted_and_may_be_named_together():
    rates = table(
        ["store", "rate"], [["Harbor", "0.4"], ["Mill", None], ["Quay", None], ["Ash", "0.1"]]
    )
    held = Results([rates])
    assert kinds("Mill and Quay have no rate; 2 stores have one.", held) == []
    assert kinds("Mill has no rate.", held) == [("chosen", "Mill")]


def test_of_periods_the_one_where_a_figure_turned_most_has_a_reason():
    months = [
        ["2024-01", "100"],
        ["2024-02", "104"],
        ["2024-03", "190"],
        ["2024-04", "180"],
        ["2024-05", "185"],
    ]
    held = Results([table(["month", "orders"], months)])
    assert kinds("2024-02의 104건에서 2024-03의 190건으로 가장 크게 늘었습니다.", held) == []


def test_the_rows_of_each_result_are_read_as_their_own():
    """A seller first in one result and eighth in another is named with a reason once."""
    late = table(["seller", "late"], [[f"SP{i:04}", str(i)] for i in range(100, 130)])
    other = table(["seller", "late"], [["SP0110", "9"], ["SP0111", "3"], ["SP0112", "2"]])
    assert kinds("SP0110이 눈에 띕니다.", Results([late])) == [("chosen", "SP0110")]
    assert kinds("SP0110이 눈에 띕니다.", Results([late, other])) == []


def test_words_with_no_result_beside_them_are_not_held_to_one():
    assert Results([]).doubts("The highest is 0.6071.") == []
    assert Results([Table(["n"], [])]).doubts("The highest is 0.6071.") == []
