"""A column that no result has is no figure of its rows, however small its numbers are: a
discount nobody gave runs 1, 2, 3 beside sorted rows as their places do (said_figures,
written_tables)."""

from collections import Counter
from dataclasses import replace
from itertools import pairwise

import pytest

from core.query.said_figures import Results, Table
from core.query.text_figures import numbers
from core.query.written_tables import place, read_back, says_places

SAY = {
    "ko": {
        "regions": ("북부", "남부"),
        "columns": ["창고", "출고 금액", "출고 건수"],
        "depot": "{}창고",
        "asked": "{} 창고별 출고 금액과 출고 건수",
        "places": ("순위", "랭킹", "번호", "#", "", "No.", "출고 금액 순위", "순위 (출고 금액)",
                   "출고 금액 기준 순위"),
        "written": ("{}", "{}.", "({})", "#{}", "{}위", "제{}위", "{}번"),
        "nobody's": ("할인율", "요금", "고객"),
        "points": "{}점",
        "tied": "공동 {}위",
        "total": "합계",
    },
    "en": {
        "regions": ("North", "South"),
        "columns": ["Depot", "Shipped value", "Shipments"],
        "depot": "{} Depot",
        "asked": "{} Shipped value and Shipments by Depot",
        "places": ("Rank", "ranking", "No.", "Position", "#", "", "Shipped value rank",
                   "Rank by shipped value", "Rank (Shipped value)"),
        "written": ("{}", "{}.", "({})", "#{}", "th", "No. {}", "TOP {}"),
        "nobody's": ("Discount", "Fee", "Customers"),
        "points": "{} pts",
        "tied": "{} (tie)",
        "total": "Total",
    },
    "ja": {
        "regions": ("北部", "南部"),
        "columns": ["倉庫", "出荷金額", "出荷件数"],
        "depot": "{}倉庫",
        "asked": "{}の倉庫別の出荷金額と出荷件数",
        "places": ("順位", "ランキング", "番号", "#", "", "出荷金額順位", "順位(出荷金額)",
                   "\uff03", "順位\uff08出荷金額\uff09"),
        "written": ("{}", "{}.", "{}位", "第{}位", "#{}", "{}番目", "\uff08{}\uff09"),
        "nobody's": ("割引率", "料金", "顧客"),
        "points": "{}点",
        "tied": "同率{}位",
        "total": "合計",
    },
}  # fmt: skip
# How a figure is written, and no place is: with a sign, a unit, or behind letters.
FIGURES = ("-{}", "\u2212{}", "\u2013{}", "+{}", "\u2191{}", "{}%", "${}", "\u20a9{}", "USD {}",
           "USD{}", "{} kg", "{}.0", "A{}")  # fmt: skip


def ordinal(k):
    return f"{k}{'th' if 10 < k < 14 else {1: 'st', 2: 'nd', 3: 'rd'}.get(k % 10, 'th')}"


def markdown(rows):
    return ["| " + " | ".join(row) + " |" for row in rows]


def doubted(head, rows, tables, title="", asked="", **results):
    """The lines (their places) of a table that are in doubt."""
    lines = markdown([head, ["---"] * len(head), *rows])
    text = "\n".join([title, "", *lines])
    starts, at = {}, len(text) - len("\n".join(lines[2:]))
    for n, line in enumerate(lines[2:]):
        starts[at] = n
        at += len(line) + 1
    read = Results(tables, asked=asked or tables[0].question, **results)
    return {starts[d.start] for d in read.doubts(text) if d.start in starts}


class Regions:
    """The depots of two regions, the highest value first, and tables of the first's."""

    def __init__(self, language, many):
        self.words, self.many = SAY[language], many
        self.columns, (self.region, self.other) = self.words["columns"], self.words["regions"]
        self.names = [self.words["depot"].format(chr(65 + k)) for k in range(many)]
        self.tables = [self.result(self.region, "a", 0), self.result(self.other, "b", 500_000)]
        self.rows = [[n, f"{float(v):,.2f}", c] for n, v, c in self.tables[0].rows]

    def result(self, region, reference, more):
        rows = [
            [n, f"{120_010.37 - 2_000 * k + more:.2f}", str(43 - 2 * k)]
            for k, n in enumerate(self.names)
        ]
        asked = self.words["asked"].format(region)
        sql = f"SELECT d, SUM(v), COUNT(*) FROM t WHERE r = '{region}' GROUP BY 1 ORDER BY 2 DESC"
        return Table(self.columns, rows, reference=reference, question=asked, sql=sql)

    def written(self, heading, form, at=0, first=1):
        """The rows with one column more: `heading`, and 1, 2, 3 written as `form` has it."""
        cells = [
            ordinal(k) if form == "th" else form.format(k) for k in range(first, self.many + first)
        ]
        rows = [[*r[:at], c, *r[at:]] for r, c in zip(self.rows, cells, strict=True)]
        return [*self.columns[:at], heading, *self.columns[at:]], rows

    def doubted(self, head, rows, tables=None, cites=("a",), title=None):
        title = f"**{self.region if title is None else title}**"
        sources = (frozenset(cites),)
        return doubted(head, rows, tables or self.tables, title, section_sources=sources)


@pytest.fixture(params=[(language, many) for language in SAY for many in (4, 14)])
def said(request):
    return Regions(*request.param)


def every(rows):
    return set(range(len(rows)))


def test_the_places_of_the_rows_stay_however_they_are_called_and_written(said):
    for tables in (said.tables, said.tables[:1]):
        for heading in said.words["places"]:
            for form in said.words["written"]:
                for at in (0, 3):
                    head, rows = said.written(heading, form, at)
                    assert not said.doubted(head, rows, tables), (heading, form, at)
    # Not beside the place of another row, nor written another way than the rest.
    head, rows = said.written(said.words["places"][0], "{}")
    for cell in ("3", "33", "2%"):
        assert said.doubted(head, [rows[0], [cell, *rows[1][1:]], *rows[2:]]) >= {1}
    assert not said.doubted(head, rows)


def test_a_column_nobody_gave_is_doubted_in_every_line(said):
    for heading in said.words["nobody's"]:
        for form in ("{}", said.words["points"], *FIGURES):
            for at in (0, 1, 3):
                head, rows = said.written(heading, form, at)
                for tables in (said.tables, said.tables[:1]):
                    assert said.doubted(head, rows, tables) == every(rows), (heading, form, at)
                    # Nor do such numbers have to run from one.
                    head, more = said.written(heading, form, at, first=2)
                    assert said.doubted(head, more, tables) == every(more), (heading, form, at)


def test_a_place_with_a_sign_or_a_unit_is_no_place(said):
    for heading in said.words["places"]:
        for form in (said.words["points"], *FIGURES):
            for at in (0, 3):
                head, rows = said.written(heading, form, at)
                assert said.doubted(head, rows) == every(rows), (heading, form, at)


def test_a_heading_that_says_more_than_places_proves_none(said):
    """What was left alone before stays: a place in the order given, up to the tenth."""
    rank = said.words["places"][0]
    for heading in (f"{said.other} {rank}", f"{rank} \u25b2", f"{rank} %", f"2 {rank}"):
        head, rows = said.written(heading, "{}")
        assert said.doubted(head, rows, said.tables[:1]) == set(range(10, said.many - 1)), heading


VALUES = [["Cedar", "90", "3"], ["Birch", "70", "9"], ["Willow", "50", "1"], ["Rowan", "10", "5"]]


@pytest.mark.parametrize(
    ("heading", "places", "read"),
    [
        ("Rank", "1234", {0, 1, 2, 3}),
        ("Value rank", "1234", {0, 1, 2, 3}),
        ("Rank by value", "1234", {0, 1, 2, 3}),
        ("Rank (Value)", "1234", {0, 1, 2, 3}),
        ("Visits rank", "1234", set()),
        ("Visits rank", "3142", {0, 1, 2, 3}),
        ("Rank by visits", "3142", {0, 1, 2, 3}),
        ("Rank", "3142", set()),
        ("Value rank", "3142", set()),
        ("Previous rank", "1234", set()),
        ("Rank change", "1234", set()),
        ("Frank", "1234", set()),
        ("Value", "1234", set()),
        ("Store no", "1234", set()),
        ("October rank", "1234", {0, 1, 2, 3}),
        ("October rank", "3142", set()),
        ("November rank", "1234", set()),
        ("Rank, 2026-10", "1234", {0, 1, 2, 3}),
        ("Rank, 2026-11", "1234", set()),
        ("Rank before October", "1234", set()),
        ("Returns rank", "1234", set()),
        ("Rank \u25b2", "1234", set()),
        ("Value rank \u25b2", "1234", set()),
        ("Rank %", "1234", set()),
        ("RANK (value, $)", "1234", set()),
    ],
)
def test_places_go_by_the_figure_their_heading_names(heading, places, read):
    columns = ["Depot", "Value", "Visits"]
    asked = "Value, Visits and Returns by Depot in October (2026-10)"
    table = Table(columns, VALUES, question=asked)
    lines = [[place, *row] for place, row in zip(places, VALUES, strict=True)]
    assert read_back(table, [heading, *columns], lines, "", False).lines == read
    # At the end of the line as well, and with the figure itself left out.
    turned = [[*row, place] for place, row in zip(places, VALUES, strict=True)]
    assert read_back(table, [*columns, heading], turned, "", False).lines == read
    if "isits" in heading:
        short = [[row[0], row[1], place] for place, row in zip(places, VALUES, strict=True)]
        assert read_back(table, ["Depot", "Value", heading], short, "", False).lines == read
    # Two columns that are nobody's are read as neither.
    both = [[place, *row, place] for place, row in zip(places, VALUES, strict=True)]
    assert not read_back(table, [heading, *columns, "Rank"], both, "", False).lines


@pytest.mark.parametrize(
    "heading",
    ["순위", "랭킹", "등수", "석차", "Rank", "ranking", "順位", "ランキング", "ランク", "번호",
     "순번", "연번", "순서", "No", "PLACE", "Position", "Index", "番号", "連番", "順番", "項番"],
)  # fmt: skip
def test_what_a_column_of_places_is_called(heading):
    columns = ["Depot", "Value", "Visits"]
    table = Table(columns, VALUES[::-1], question="Value and Visits by Depot")
    lines = [[f"{k}.", *row] for k, row in enumerate(VALUES, 1)]
    assert read_back(table, [heading, *columns], lines, "", False).lines == {0, 1, 2, 3}
    for more in (f"{heading}s", f"{heading}2", f"{heading} %"):
        assert not read_back(table, [more, *columns], lines, "", False).lines, more


@pytest.mark.parametrize(
    ("cell", "number"),
    [
        *((cell, 1) for cell in ("1", "1.", "(1)", "#1", "# 1", "No. 1", "no 1", "NO.1")),
        *((cell, 1) for cell in ("TOP 1", "top1", "1위", "1 위", "제1위", "제 1 위", "1등", "1번")),
        *((cell, 1) for cell in ("1번째", "1位", "第1位", "1番", "1番目", "1st", "\uff11\u4f4d")),
        *((cell, 2) for cell in ("2nd", "공동 2위", "동률 2위", "2위 동점", "同率2位", "2位タイ")),
        *((cell, 2) for cell in ("2 (tie)", "2 (tied)", "Tied 2nd", "\U0001f948 2", "02")),
        ("\U0001f947 1위", 1),
        ("\U0001f949 3", 3),
        ("123456", 123_456),
        *(
            (cell, None)
            for cell in ("1234567", "-1", "+1", "1%", "$1", "1.0", "1,000", "A1", "1건")
        ),
        *(
            (cell, None)
            for cell in ("1 (untied)", "1 ties", "\U0001f949 33", "\U0001f947", "", "-")
        ),
    ],
)
def test_what_a_place_is_written_as(cell, number):
    found = place(cell)
    assert (found and found.number) == number
    if number == 2:
        assert found.shared == (cell not in {"2nd", "\U0001f948 2", "02"})


def test_what_a_heading_of_places_may_have_beside_its_name():
    for heading in (
        "",
        " ",
        "#",
        "No.",
        "no:",
        "(No.)",
        "# 순위",
        "순위:",
        "(Rank)",
        "Rank  (#)",
        "10월 순위",
    ):
        assert says_places(heading), heading
    for heading in ("할인율", "-", "%", "Franking", "Ranked", "Store no", "No. of orders"):
        assert not says_places(heading), heading


@pytest.mark.parametrize(
    "name",
    ["Value ($)", "Value (\u20a9)", "Value (\u20ac)", "Value (\u00a3)", "Value (\u00a5)",
     "Damage (%)", "Avg. value", "Value, net", "Value: net", "Net-value"],
)  # fmt: skip
def test_places_go_by_a_figure_whatever_signs_its_name_has(name):
    table = Table(["Depot", name, "Visits"], VALUES, question=f"{name} and Visits by Depot")
    for heading in (f"{name} rank", f"Rank by {name}"):
        for places, read in (("1234", {0, 1, 2, 3}), ("3142", set())):
            lines = [[at, *row] for at, row in zip(places, VALUES, strict=True)]
            assert read_back(table, [heading, *table.columns], lines, "", False).lines == read


def test_a_medal_before_its_own_number_is_a_part_of_the_place():
    head = ["Rank", "Depot", "Value", "Visits"]
    table = Table(head[1:], VALUES)
    medals = ["\U0001f947 1", "\U0001f948 2", "\U0001f949 3", "4"]
    lines = [[place, *row] for place, row in zip(medals, VALUES, strict=True)]
    assert read_back(table, head, lines, "", False).lines == {0, 1, 2, 3}
    assert not doubted(head, lines, [table])
    for wrong in ("\U0001f948 1", "\U0001f947 11", "\U0001f947 1%"):
        assert not read_back(table, head, [[wrong, *VALUES[0]], *lines[1:]], "", False).lines
        assert doubted(head, [[wrong, *VALUES[0]], *lines[1:]], [table]) == {0}, wrong


def test_two_figures_a_heading_may_mean_are_neither():
    columns = ["Depot", "Net value", "Gross value"]
    table = Table(columns, VALUES)
    lines = [[str(k), *row] for k, row in enumerate(VALUES, 1)]
    for heading, read in (("Value rank", set()), ("Net value rank", {0, 1, 2, 3})):
        assert read_back(table, [heading, *columns], lines, "", False).lines == read
    exact = Table(["Depot", "Value", "Gross value"], VALUES)
    assert read_back(exact, ["Value rank", *exact.columns], lines, "", False).lines == every(lines)
    # A shorter name is the one figure's that has it.
    only = Table(["Depot", "Net value", "Visits"], VALUES)
    for heading, places, read in (
        ("Value rank", "1234", {0, 1, 2, 3}),
        ("Value rank", "3142", set()),
        ("Visit rank", "3142", set()),
    ):
        lines = [[place, *row] for place, row in zip(places, VALUES, strict=True)]
        assert read_back(only, [heading, *only.columns], lines, "", False).lines == read
    # A month that two figures are of says neither.
    asked = "October value and October visits by Depot"
    of_one = Table(["Depot", "October value", "October visits"], VALUES, question=asked)
    lines = [[str(k), *row] for k, row in enumerate(VALUES, 1)]
    assert not read_back(of_one, ["October rank", *of_one.columns], lines, "", False).lines


@pytest.mark.parametrize("language", SAY)
def test_a_shared_place_is_one_that_equal_values_share(language):
    words = SAY[language]
    values = ("90", "70", "70", "10")
    rows = [[words["depot"].format(n), v] for n, v in zip("ABCD", values, strict=True)]
    table = Table(words["columns"][:2], rows)
    one, tied = words["written"][0 if language == "en" else -2], words["tied"]
    if language == "ko":
        one = "{}위"
    if language == "ja":
        one = "{}位"
    head = [words["places"][0], *table.columns]

    def left(*places):
        lines = [[p, *row] for p, row in zip(places, rows, strict=True)]
        return read_back(table, head, lines, "", False).lines

    first, second, third, last = (one.format(k) for k in (1, 2, 3, 4))
    assert left(first, tied.format(2), tied.format(2), last) == {0, 1, 2, 3}
    assert left(first, second, second, last) == {0, 1, 2, 3}
    assert left(first, tied.format(2), tied.format(2), third) == {0, 1, 2, 3}
    # One that no other value shares is not said to be shared.
    assert left(tied.format(1), second, second, last) == {1, 2, 3}
    lines = [[p, *row] for p, row in zip((first, second, second, last), rows, strict=True)]
    assert not doubted(head, lines, [table])


def test_a_line_that_sums_does_not_keep_the_number_nobody_gave(said):
    sums = [
        said.words["total"],
        f"{sum(float(r[1].replace(',', '')) for r in said.rows):,.2f}",
        str(sum(int(r[2]) for r in said.rows)),
    ]
    for heading in said.words["nobody's"]:
        for cell in ("7", "9", "7%"):
            head, rows = said.written(heading, "{}%" if "%" in cell else "{}")
            assert said.doubted(head, [*rows, [cell, *sums]]) == every(rows) | {len(rows)}
        assert said.doubted(head, [*rows, ["", *sums]]) == every(rows)
    head, rows = said.written(said.words["places"][0], "{}")
    assert not said.doubted(head, [*rows, ["", *sums]])


# --- Rows that are known by a number, not by a name ---------------------------------------


ORDERS = Table(
    ["Order", "Value", "Items"],
    [["1001", "940", "40"], ["1009", "815", "37"], ["1013", "702", "31"], ["1022", "655", "29"],
     ["1024", "533", "26"], ["1037", "419", "18"], ["1050", "388", "15"]],
    question="Value and Items by Order",
)  # fmt: skip


def beside(heading, cells, table=ORDERS, **results):
    rows = [[*row, str(cell)] for row, cell in zip(table.rows, cells, strict=True)]
    return doubted([*table.columns, heading], rows, [table], **results)


def test_numbers_beside_ids_are_nobody_s_unless_arithmetic_gives_most_of_them_one_way():
    small = [6, 3, 9, 4, 10, 7, 8]
    for form in ("{}", "{} pts", "{}%", "{}.0", "+{}", "${}", "P{}", "\u2191{}"):
        assert beside("Discount", [form.format(k) for k in small]) == every(small), form
    assert not beside("Rank", range(1, 8))
    assert not beside("Rank", [1, 2, "3%", 4, 5, 6, 7])
    assert beside("Rank", [f"{k}%" for k in range(1, 8)]) == every(small)
    assert beside("Rank", [1, 2, 3, "4%", "5%", "6%", "-"]) == every(small[:6])
    assert not beside("Rank", [1, 2, 3, *"----"])
    ranked = [[*row, str(k)] for k, row in enumerate(ORDERS.rows, 1)]
    assert not doubted([*ORDERS.columns, "Rank"], [*ranked, ["All", "4,452", "196", "-"]], [ORDERS])
    # Under a heading in other words a figure is the result's own.
    assert not beside("Pieces", [row[2] for row in ORDERS.rows])
    both = ((9, 1), (7, 0), (12, 2), (5, 1), (8, 0), (6, 3), (11, 2))
    pairs = [[row[0], *map(str, each)] for row, each in zip(ORDERS.rows, both, strict=True)]
    counts = Table(["Order", "Sent", "Returned"], pairs, question="Sent and Returned by Order")
    sent, returned = ([int(row[k]) for row in pairs] for k in (1, 2))
    kept = [s - r for s, r in zip(sent, returned, strict=True)]
    assert not beside("Kept", kept, counts)
    assert not beside("Change", ["-", *(f"{b - a:+d}" for a, b in pairwise(sent))], counts)
    assert not beside("So far", [sum(returned[: k + 1]) for k in range(len(returned))], counts)
    # One that is not what the rest are goes, though two others near it would give it.
    for n, wrong in ((4, 10), (4, 5), (1, 6)):
        assert beside("Kept", [*kept[:n], wrong, *kept[n + 1 :]], counts) == {n}, wrong
    # One in six at most: of fewer rows it is as likely that chance gives all the others.
    six, five = (replace(counts, rows=counts.rows[:many]) for many in (6, 5))
    assert beside("Kept", [*kept[:4], 10, kept[5]], six) == {4}
    assert not beside("Kept", kept[:5], five)
    assert beside("Kept", [*kept[:4], 10], five) == every(five.rows)


def test_a_share_and_a_change_beside_ids_are_worked_out_in_every_line():
    values, items = ([float(row[k]) for row in ORDERS.rows] for k in (1, 2))
    ratio = [f"{a / b:.1f}" for a, b in zip(values, items, strict=True)]
    assert not beside("Each", ratio)
    change = ["-", *(f"{(b / a - 1) * 100:+.1f}%" for a, b in pairwise(values))]
    assert not beside("Change", change)
    # The share of a sum is not said near it, but by the line that sums.
    share = [f"{a / sum(values) * 100:.1f}%" for a in values]
    head = [*ORDERS.columns, "Part"]
    rows = [[*row, part] for row, part in zip(ORDERS.rows, share, strict=True)]
    sums = ["All", f"{sum(values):.0f}", f"{sum(items):.0f}", "100%"]
    assert len(rows) not in doubted(head, [*rows, sums], [ORDERS])
    assert len(rows) in doubted(head, [*rows, [*sums[:3], "90%"]], [ORDERS])


SENT = [745, 747, 746, 647, 745, 747, 846, 648, 646, 746, 748, 646, 546, 797]
KEPT = [332, 332, 452, 452, 512, 511, 392, 391, 392, 452, 451, 452, 332, 547]
SHIPPED = Table(
    ["Order", "Sent", "Kept", "Lost"],
    [
        [str(1001 + 7 * k), *map(str, row), "0"]
        for k, row in enumerate(zip(SENT, KEPT, strict=True))
    ],
    question="Sent, Kept and Lost by Order",
)


def test_a_share_of_a_column_s_sum_may_leave_its_sign_to_the_heading():
    def share(values, whole):
        return [f"{value / whole * 100:.0f}" for value in values]

    sent, kept = share(SENT, 10_000), share(KEPT, 6_000)
    assert not beside("Part (%)", sent, SHIPPED)
    assert not beside("Part (%)", kept, SHIPPED)
    # Of a result cut short it is no share of the whole.
    assert beside("Part (%)", sent, replace(SHIPPED, whole=False)) == every(sent)
    # Nor is a column shares when half of it is, and the other half those of something else.
    for others in (kept, share(KEPT, 10_000), share(SENT, 6_000)):
        assert beside("Part (%)", [*sent[:7], *others[7:]], SHIPPED) == every(sent), others


def test_a_run_of_a_line_s_own_numbers_is_their_sum():
    months = ((1, 0, 2), (2, 2, 1), (0, 3, 1), (4, 1, 1), (2, 0, 5), (3, 3, 3), (1, 1, 0))
    rows = [[row[0], *map(str, each)] for row, each in zip(ORDERS.rows, months, strict=True)]
    table = Table(["Order", "January", "February", "March"], rows, question="Items by month")
    assert not beside("All", [sum(map(int, row[1:])) for row in rows], table)
    assert beside("All", [6, 9, 8, 10, 1, 2, 7], table) == every(rows)
    # Of the first three, the fourth is none of it.
    more = [[*row, str(k)] for k, row in enumerate(rows, 1)]
    table = Table([*table.columns, "April"], more, question="Items by month")
    assert not beside("First three", [sum(map(int, row[1:4])) for row in more], table)


@pytest.mark.parametrize(
    ("figures", "cells"),
    [
        # A sum that grows downwards, by the one and then by the other.
        ("02 12 01 20 20 01 01 12", (0, 1, 1, 3, 3, 4, 5, 7)),
        # All four of a line, and then the last three; the first three, and then all four.
        ("1210 3110 1111 3010 2110 3332 2122 3311", (4, 5, 4, 4, 2, 8, 5, 5)),
        ("2322 0031 1022 1021 0021 1121 1203 0121", (7, 3, 3, 3, 3, 5, 6, 4)),
        # What a line and the second below it, or above it, differ by.
        ("4 6 7 3 4 1 2 3", (3, 3, 3, 2, 2, 2, "-", "-")),
        ("4 9 4 7 1 8 8 8", ("-", "-", 0, 2, 3, 1, 7, 0)),
    ],
)
def test_numbers_worked_out_in_two_ways_are_nobody_s(figures, cells):
    """Each way gives half of them, or it is none that is looked for: it may be chance."""
    ids = (1001, 1009, 1013, 1022, 1024, 1037, 1050, 1063)
    rows = [[str(one), *each] for one, each in zip(ids, figures.split(), strict=True)]
    columns = ["Order", *"ABCD"[: len(rows[0]) - 1]]
    table = Table(columns, rows, question="The counts by Order")
    assert beside("Of them", cells, table) == {k for k, cell in enumerate(cells) if cell != "-"}


def test_two_columns_worked_out_and_one_from_another():
    sent, back = (9, 7, 8, 5, 8, 6, 9), (1, 2, 3, 1, 4, 3, 2)
    rows = [[row[0], str(a), str(b)] for row, a, b in zip(ORDERS.rows, sent, back, strict=True)]
    table = Table(["Order", "Sent", "Returned"], rows, question="Sent and Returned by Order")
    kept = [str(a - b) for a, b in zip(sent, back, strict=True)]
    later = [*(str(a - b) for a, b in pairwise(sent)), "-"]  # the newest first
    head = [*table.columns, "Kept", "Change"]
    lines = [[*row, a, b] for row, a, b in zip(rows, kept, later, strict=True)]
    assert not doubted(head, lines, [table])
    # A figure nobody gave, and what it makes of the row's: neither is known by the other.
    extra = [2, 5, 7, 4, 1, 7, 1]
    lines = [[*row, str(k), str(int(row[1]) + k)] for row, k in zip(rows, extra, strict=True)]
    text = "\n".join(markdown([[*table.columns, "Extra", "All"], ["---"] * 5, *lines]))
    said = [d.said for d in Results([table], asked=table.question).doubts(text)]
    assert said == [cell for line in lines for cell in line[3:]]


def test_a_line_that_sums_may_work_out_what_the_rows_do():
    rows = [[*row, str(int(row[1]) - int(row[2]))] for row in VALUES]
    table = Table(["Depot", "Value", "Visits"], VALUES, question="Value and Visits by Depot")
    head = [*table.columns, "Less"]
    assert 4 not in doubted(head, [*rows, ["All", "220", "18", "202"]], [table])
    assert 4 in doubted(head, [*rows, ["All", "220", "18", "9"]], [table])


def test_a_small_number_the_person_gave_is_known_by_its_heading():
    goal = [5] * len(ORDERS.rows)
    assert beside("Goal", goal) == every(goal)
    asked = "Value and Items by Order against a goal of 5 each"
    assert not beside("Goal", goal, asked=asked)
    assert not beside("Goal", goal, told="The goal is 5.")
    assert not beside("Goal", goal, asked="Value by Order: is 5 the goal of each?")
    assert not beside("Goal", ["80%"] * 7, asked="Value and Items by Order against a goal of 80%")
    assert beside("Goal", goal, asked=asked.replace("goal", "plan")) == every(goal)
    assert beside("Goal", goal, asked=asked.replace("5", "55")) == every(goal)
    assert beside("Goal", goal, asked=asked.replace("goal of 5", "goal for every order of 5"))
    # At the very start of what was said, and one of the two times that it was.
    assert not beside("Goal", goal, asked="5 is the goal of Value by Order")
    assert not beside("Goal", [12] * 7, asked="12 is the goal of Value by Order")
    assert not beside("Goal (each)", goal, asked="Value by Order. Goal (each): 5")
    # Not where another number is nearer, or more is said between them.
    for asked in (
        "Value by Order: 5 late, 8 the goal",
        "Value by Order: 5 of the late ones, the goal",
    ):
        assert beside("Goal", goal, asked=asked) == every(goal), asked
    for each in (4, 5):
        told = "The goal was 4 in the whole of the year before. The goal is 5."
        assert not beside("Goal", [each] * 7, told=told)
    # A heading that says nothing has no number of its own.
    parts = [f"{k}%" for k in (6, 3, 9, 4, 10, 7, 8)]
    told = "Of these, 6%, 3%, 9%, 4%, 10%, 7% and 8%."
    assert beside("", parts, told=told) == every(parts)
    assert not beside("Of these", parts[:1] * 7, told=told)


MONTHS = Table(
    ["month start", "Depot", "Value"],
    [
        [f"2026-{k + 4:02}-01", name, str(9000 - 37 * k * k)]
        for k, name in enumerate(("Cedar", "Birch", "Willow", "Rowan", "Alder", "Hazel"))
    ],
    question="The best Depot of each month and its Value",
)


@pytest.mark.parametrize(
    ("heading", "doubts"),
    [
        *((each, False) for each in ("월", "연도", "분기", "주차", "일", "月", "週目", "四半期")),
        *((each, False) for each in ("년", "년도", "시", "年", "年度", "日", "時", "週", "월차")),
        *((each, False) for each in ("Month", "week", "Quarter", "Year", "DAY", "hour")),
        *((each, True) for each in ("개월", "월세", "Months", "Weekly", "Fee", "Holiday")),
    ],
)
def test_a_number_under_what_dates_are_counted_in_is_a_date(heading, doubts):
    """Beside a name it is left alone, as before, where it runs with the rows."""
    rows = [[str(k), *row[1:]] for k, row in enumerate(MONTHS.rows, 1)]
    assert bool(doubted([heading, "Depot", "Value"], rows, [MONTHS])) is doubts
    small = [str(k) for k in (6, 3, 9, 4, 10, 7, 8)]
    assert bool(beside(heading, small)) is doubts
    assert not beside(heading, ["2026"] * len(small))


def test_a_date_taken_apart_is_in_the_row_s_own_text():
    head = ["Started in", "Value"]
    table = Table(["month start", "Value"], [[row[0], row[2]] for row in MONTHS.rows])
    rows = [[str(k), row[2]] for k, row in enumerate(MONTHS.rows, 4)]
    assert not doubted(head, rows, [table])
    assert doubted(head, [[str(int(k) + 3), v] for k, v in rows], [table]) >= {0, 1, 2, 3}
    # A row cut short has no text.
    turned = [row[::-1] for row in table.rows]
    ragged = replace(table, columns=table.columns[::-1], rows=[*turned[:-1], turned[-1][:1]])
    assert not doubted(head, [*rows[:-1], ["-", rows[-1][1]]], [ragged])
    # A number of the text, not one of its digits.
    lots = [[f"lot-{k}2", row[2]] for k, row in zip((1, 3, 4, 5, 7, 8), MONTHS.rows, strict=True)]
    table = Table(["Lot", "Value"], lots, question="Value by Lot")
    for digit in (0, 1):
        cells = [[lot[4:][digit], v] for lot, v in lots]
        assert doubted(["Which", "Value"], cells, [table]) == every(lots), digit
    # Nor is what stands after a figure's point in the text.
    parts = zip(ORDERS.rows, (6, 3, 9, 4, 1, 7, 8), strict=True)
    fees = [[row[0], f"{row[1]}.{k}", str(k)] for row, k in parts]
    table = Table(["Order", "Value"], [row[:2] for row in fees], question="Value by Order")
    assert doubted(["Order", "Value", "Fee"], fees, [table]) == every(fees)


def test_a_heading_that_is_a_part_of_a_column_s_name_is_that_column_s():
    table = Table(["Order no", "Gross value"], [row[:2] for row in ORDERS.rows])
    small = [str(k) for k in (6, 3, 9, 4, 10, 7, 8)]
    rows = [[*row, k] for row, k in zip(table.rows, small, strict=True)]
    assert not doubted(["Order no", "Gross value", "Gross"], rows, [table])
    assert doubted(["Order no", "Gross value", "Gros"], rows, [table]) == every(rows)


def test_two_results_of_the_same_ids_are_set_side_by_side():
    more = Table(
        ["Order", "Items"],
        [[row[0], str(2 + 3 * k)] for k, row in enumerate(ORDERS.rows)],
        question="Items by Order in the month before",
    )
    head = ["Order", "Items", "Before"]
    rows = [[a[0], a[2], b[1]] for a, b in zip(ORDERS.rows, more.rows, strict=True)]
    assert not doubted(head, rows, [ORDERS, more])
    # Under any other row's number it is nobody's.
    turned = [[*row[:2], other[2]] for row, other in zip(rows, [*rows[3:], *rows[:3]], strict=True)]
    assert doubted(head, turned, [ORDERS, more]) == every(rows)


def test_a_figure_is_looked_for_in_the_rows_its_line_is_of():
    """By what the words name, by the most of the other figures, or anywhere."""
    items = [("Cedar", 3), ("Birch", 5), ("Cedar", 7), ("Willow", 2), ("Birch", 9),
             ("Willow", 8), ("Cedar", 1), ("Willow", 6), ("Rowan", 4)]  # fmt: skip
    rows = [[f"P{k:03}", depot, str(many)] for k, (depot, many) in enumerate(items)]
    parts = Table(["Part", "Depot", "Items"], rows, question="Items of each Part and its Depot")
    more = Table(
        ["Order", "Items"],
        [[row[0], str(k)] for row, k in zip(ORDERS.rows, range(4, 11), strict=True)],
    )
    names = ["Cedar", "Birch", "Willow", "Rowan"]
    for tables in ([parts], [parts, more], [more, parts]):
        for head in (["Depot", "Most"], ["Site", "Most"]):
            most = [[name, str(k)] for name, k in zip(names, (7, 9, 8, 4), strict=True)]
            assert not doubted(head, most, tables)
            # (Seven is how many orders there are, which are nobody's here.)
            others = [[name, str(k)] for name, k in zip(names, (9, 8, 7, 2), strict=True)]
            assert doubted(head, others, tables) == {0, 1, 2, 3}
    # The first two have the same value: the items are the other's.
    twice = [["1001", "940", "4"], ["1009", "940", "7"], ["1013", "702", "3"],
             ["1022", "702", "9"], ["1024", "533", "8"], ["1037", "533", "5"]]  # fmt: skip
    table = Table(ORDERS.columns, twice, question=ORDERS.question)
    head = ["Order", "Value", "Pieces"]
    assert not doubted(head, twice, [table])
    turned = [[*row[:2], twice[k + 1 - 2 * (k % 2)][2]] for k, row in enumerate(twice)]
    assert doubted(head, turned, [table]) == every(turned)
    # Neither a name nor another figure of the result's.
    notes = Table(["Note", "Items"], [[f"note {c}", str(k)] for k, c in enumerate("abcdefg", 2)])
    lines = [[f"about {c}", str(k)] for k, c in enumerate("gfedcba", 2)]
    assert not doubted(["Note", "How many"], lines, [notes], asked="Items by Note")


def test_a_column_that_is_a_result_s_is_left_as_it_was():
    small = (6, 3, 9, 4, 10, 7, 8)
    # Small numbers under its own name, wrong as they are.
    lines = [[*row[:2], str(k), "-"] for row, k in zip(ORDERS.rows, small, strict=True)]
    assert not doubted([*ORDERS.columns, "Remark"], lines, [ORDERS])
    # Under another one, unless most of them are the rows'.
    assert not beside("Pieces", [40, 37, 31, 29, *small[:3]])
    assert beside("Pieces", [40, 37, 31, *small[:4]]) == every(small)
    # Orders of a state, one of them set beside the other: most have none of it.
    held = [("1001", "Open", 4), ("1001", "Late", 2), ("1009", "Open", 7), ("1013", "Open", 5),
            ("1022", "Open", 6), ("1024", "Open", 3)]  # fmt: skip
    states = Table(["Order", "State", "Lines"], [[*map(str, row)] for row in held])
    lines = [["1001", "4", "2"], ["1009", "7", "0"], ["1013", "5", "0"], ["1022", "6", "0"]]
    for tables in ([states], [states, ORDERS], [ORDERS, states]):
        assert not doubted(["Order", "Open", "Late"], lines, tables, asked="Lines by Order, State")
        assert doubted(["Order", "Open", "Lost"], lines, tables, asked="Lines by Order, State")
    # Rows of which one is cut short are read all the same.
    ragged = replace(ORDERS, rows=[*ORDERS.rows[:-1], ORDERS.rows[-1][:2]])
    lines = [[*row, str(k)] for row, k in zip(ORDERS.rows, small, strict=True)]
    assert doubted(["Order", "Value", "Items of it", "Fee"], lines, [ragged]) == every(lines)


PLACED = Table(
    ["Order", "Depot", "Value"],
    [
        [f"N{k:03}", name, str(900 - 11 * k)]
        for k, name in enumerate(
            ["Cedar"] * 3 + ["Birch"] * 5 + ["Willow"] * 2 + ["Rowan"] * 4,
        )
    ],
    question="Orders with their Depot and Value",
)


def test_how_many_rows_a_name_has_is_known():
    head = ["Depot", "Orders placed"]
    rows = [["Cedar", "3"], ["Birch", "5"], ["Willow", "2"], ["Rowan", "4"]]
    assert not doubted(head, rows, [PLACED])
    assert not doubted(head, [*rows, ["All", "14"]], [PLACED])
    assert doubted(head, [["Cedar", "4"], *rows[1:]], [PLACED]) == {0}
    # Of a result cut short nobody knows.
    assert doubted(head, rows, [replace(PLACED, whole=False)]) == {0, 1, 2, 3}
    # Whatever else the lines say, or a row holds: the same number, or none.
    beside_value = [
        [name, value, k]
        for (name, k), value in zip(rows, ("900", "867", "812", "790"), strict=True)
    ]
    assert not doubted(["Depot", "Value", "Orders placed"], beside_value, [PLACED])
    for value in ("14", None):
        table = replace(PLACED, rows=[*PLACED.rows[:-1], ["N013", "Rowan", value]])
        assert not doubted(head, [*rows, ["All", "14"]], [table]), value
    # Seven orders are counted where a line sums, not beside one of them.
    for columns in ((0,), (0, 1, 2), (1, 2)):
        lines = [[*(row[i] for i in columns), "7"] for row in ORDERS.rows]
        assert doubted([*(ORDERS.columns[i] for i in columns), "Fee"], lines, [ORDERS]) == every(
            lines
        )
    # Its other figure may be some row's by chance, or two of them may be two rows'.
    few = [("Cedar", 1), ("Cedar", 9), ("Birch", 2), ("Birch", 5), ("Birch", 7)]
    records = [[f"N{k}", name, str(value)] for k, (name, value) in enumerate(few)]
    table = Table(PLACED.columns, records, question=PLACED.question)
    lines = [["Cedar", "9", "2"], ["Birch", "7", "3"], ["All", "9", "5"]]
    assert not doubted(["Depot", "Value", "Orders placed"], lines, [table])
    for many, left in (("7", set()), ("6", {0})):
        ends = [["All", ORDERS.rows[0][1], ORDERS.rows[-1][2], many]]
        assert doubted(["Which", "Value", "Items", "How many"], ends, [ORDERS]) == left
    # (A sum that no result has is asked about, as it was.)
    sums = [["Cedar", "2,667"], ["Birch", "4,225"], ["Willow", "1,615"], ["Rowan", "3,094"]]
    assert doubted(["Depot", "Together"], sums, [PLACED]) == {0, 1, 2, 3}


def test_what_the_rows_of_a_name_come_to_is_known_where_they_are_counted():
    names = {name: [int(r[2]) for r in PLACED.rows if r[1] == name] for *_, name, _ in PLACED.rows}
    counts = [{"column": "Depot", "counts": {name: len(each) for name, each in names.items()}}]
    table = replace(PLACED, counts=counts)
    rows = [
        [name, str(len(each)), f"{len(each) / 14 * 100:.0f}%", f"{sum(each):,}",
         f"{sum(each) / len(each):.1f}"]
        for name, each in names.items()
    ]  # fmt: skip
    head = ["Depot", "Orders placed", "Part", "Together", "Each"]
    every_value = [int(row[2]) for row in PLACED.rows]
    total = ["All", "14", "100%", f"{sum(every_value):,}", f"{sum(every_value) / 14:.1f}"]
    assert not doubted(head, [*rows, total], [table])
    for column in range(1, 5):
        wrong = [row[:] for row in rows]
        wrong[0][column] = rows[1][column]
        assert doubted(head, [*wrong, total], [table]) == {0}, head[column]


CASES_HELD = [
    ("Cedar", "Late", 40), ("Cedar", "Open", 90), ("Cedar", "Open", 45), ("Birch", "Late", 77),
    ("Birch", "Late", 31), ("Birch", "Open", 66), ("Birch", "Open", 15), ("Birch", "Open", 28),
    ("Willow", "Open", 39), ("Willow", "Open", 50), ("Willow", "Held", 61),
]  # fmt: skip


def test_a_heading_that_names_a_kind_counts_the_rows_of_it():
    rows = [[f"C{k:03}", *map(str, case)] for k, case in enumerate(CASES_HELD)]
    counts = [
        {"column": name, "counts": dict(Counter(case[at] for case in CASES_HELD))}
        for at, name in enumerate(("Depot", "State"))
    ]
    columns, asked = ["Case", "Depot", "State", "Pieces"], "Each Case with its Depot"
    table = Table(columns, rows, question=asked, counts=counts)
    other = Table(["Month", "Pieces"], [[f"2026-{k:02}", str(k)] for k in range(1, 8)])

    def pieces(depot, state):
        return [n for d, s, n in CASES_HELD if depot in (None, d) and state in (None, s)]

    depots = ["Cedar", "Birch", "Willow", None]  # the last line sums
    for tables in ([table], [other, table]):
        for kinds in (["Late"], ["Open"], ["Late", "Open"], ["Open", "Held", "Late"]):
            head = ["Depot", "All cases", *(f"{kind} cases" for kind in kinds)]
            lines = [
                [d or "All", *(str(len(pieces(d, kind))) for kind in (None, *kinds))]
                for d in depots
            ]
            assert not doubted(head, lines, tables), kinds
            # The numbers of the first two exchanged.
            turned = [[a[0], *b[1:]] for a, b in zip(lines, [lines[1], lines[0]], strict=False)]
            assert doubted(head, [*turned, *lines[2:]], tables) == {0, 1}
        part = [
            [d or "All", f"{len(pieces(d, 'Late')) / len(pieces(d, None)) * 100:.0f}%"]
            for d in depots
        ]
        assert not doubted(["Depot", "Late share"], part, tables)
        # What part of all of them they are is another one's: all of a depot is no share.
        assert doubted(["Depot", "Share"], part, tables) == {0, 1, 2, 3}
        whole = [[d, "100%"] for d in depots[:3]]
        assert doubted(["Depot", "Share"], whole, tables) == {0, 1, 2}
        assert 0 not in doubted(["Depot", "Late of all"], [["Cedar", f"{1 / 11:.0%}"]], tables)
        # Two depots have no case together.
        assert doubted(["Depot", "Late share"], [["Cedar, Birch", "40%"]], tables) == {0}
        sums = [[d, f"{sum(pieces(d, 'Open')):,}"] for d in depots[:3]]
        assert doubted(["Depot", "Open ones"], sums, tables) == {0, 1, 2}  # as they were


# --- Results of one row, a line each ------------------------------------------------------

CASES = {
    "ko": ("위험 점수가 {} 미만인 건의 출고 금액 합계", "출고 금액 합계", "기준", "조건",
           ("{} 미만", "{}점 미만", "< {}", "{}점대"), "기준 {}", "차이"),
    "en": ("Total shipped value of cases with a risk score under {}", "Total shipped value",
           "Group", "Condition", ("under {}", "< {}", "{} pts"), "Group {}", "Difference"),
    "ja": ("リスク点数が{}未満の案件の出荷金額の合計", "出荷金額の合計", "区分", "条件",
           ("{}未満", "{}点未満", "< {}"), "条件{}", "差"),
}  # fmt: skip


@pytest.mark.parametrize("language", CASES)
@pytest.mark.parametrize("bounds", [(50, 60, 80), (3, 5, 9)])
def test_a_result_of_one_row_goes_by_what_is_before_its_figures(language, bounds):
    asked, measure, group, condition, forms, numbered, less = CASES[language]
    values = ("2547134.10", "3194475.81", "4120034.55")
    tables = [
        Table([measure], [[value]], reference=f"r{k}", question=asked.format(bound))
        for k, (bound, value) in enumerate(zip(bounds, values, strict=True))
    ]
    whole = " / ".join(table.question for table in tables)

    def left(head, lines):
        return not doubted(head, lines, tables, asked=whole)

    for form in (*forms, numbered, "{}"):
        said = [form.format(k if form == numbered else b) for k, b in enumerate(bounds, 1)]
        lines = [[cell, value] for cell, value in zip(said, values, strict=True)]
        assert left([group, measure], lines), said
        assert left(["No.", group, measure], [[str(k), *row] for k, row in enumerate(lines, 1)])
        # (What two of them differ by is asked about, as it was.)
        lines_and_less = [*lines, [less, "647,341.71"]]
        assert doubted([group, measure], lines_and_less, tables, asked=whole) == {3}
        # What nobody gave stays nobody's after the figures.
        more = [[*row, str(k)] for row, k in zip(lines, (4, 2, 7), strict=True)]
        assert doubted([group, measure, "Fee"], more, tables, asked=whole) == {0, 1, 2}
    # What a result was asked for may stand after them as well.
    lines = [[value, forms[0].format(b)] for b, value in zip(bounds, values, strict=True)]
    assert left([measure, condition], lines)


def test_a_line_goes_by_its_first_column_where_its_figure_is_the_result_s():
    said = "under a score of 50, and all of them"
    table = Table(["Total value"], [["2547134.10"]], question=f"Total value of cases {said}")
    more = Table(["Depot", "Total value"], [["Cedar", "90"], ["Birch", "70"]], question="By Depot")
    head = ["Group", "Total value"]
    for tables in ([table], [table, more], [more, table]):
        assert not doubted(head, [["Set 3", "2547134.10"]], tables)
        read = Results(tables, asked=said)
        # A figure of no result has none, nor its question.
        for bound in ("3", "50"):
            lines = [head, ["---"] * 2, [f"Set {bound}", "99"], [f"Set {bound}", "98"]]
            said_of = [d.said for d in read.doubts("\n".join(markdown(lines)))]
            assert said_of == [bound, "99", bound, "98"]
    # Nor has a number between its figures: it says nothing of which result they are.
    table = Table(["Orders", "Total value"], [["120", "2547134.10"]], question="Orders and value")
    text = "\n".join(
        markdown([["Orders", "Fee", "Total value"], ["---"] * 3, ["120", "3", "2547134.10"]])
    )
    (doubt,) = Results([table], asked=table.question).doubts(text)
    assert (doubt.kind, doubt.said, doubt.facts) == ("unfounded", "3", {"number": "3"})


def test_a_condition_said_in_so_many_words_is_not_nobody_s():
    grades = [["단골", "12"], ["일반", "31"], ["신규", "17"]]
    table = Table(["등급", "고객 수"], grades, question="등급별 고객 수")
    lines = [["5회 이상", "12"], ["2회 이상", "31"], ["1회뿐", "17"]]
    told = "단골은 방문이 5회 이상, 일반은 2회 이상이면서 5회 미만, 신규는 1회뿐인 고객이다."
    assert not doubted(["방문", "고객 수"], lines, [table], told=told)
    assert doubted(["방문", "고객 수"], lines, [table]) == {0, 1, 2}
    assert doubted(["방문", "고객 수"], lines, [table], told=told.replace("회", "번")) == {0, 1, 2}
    # A number alone is not said by one that is said of something else.
    bare = [[row[0][0], row[1]] for row in lines]
    assert doubted(["방문", "고객 수"], bare, [table], told=told) == {0, 1, 2}


def test_what_a_result_was_asked_for_is_not_nobody_s():
    of_small = replace(ORDERS, question="Value and Items of the orders with < 5 items late")
    assert not beside("Late", ["< 5"] * 7, of_small, asked="Which orders have few items late?")
    assert beside("Late", ["< 6"] * 7, of_small, asked="Which?") == every(ORDERS.rows)
    # A line of no result has no question.
    none = [["Order 7", "11", "5"], ["Order 8", "12", "5"], ["Order 9", "13", "5"]]
    head = ["Which", "Value", "Late"]
    assert doubted(head, none, [of_small], asked="Which?") == {0, 1, 2}


# --- What is no figure of a column's own --------------------------------------------------


def test_a_number_beside_a_name_or_a_figure_is_read_as_before(said):
    """A list's number before a name, a place after a figure: neither is a column."""
    head = [said.words["places"][0], *said.columns[1:]]
    named = [[f"{k}. {row[0]}", *row[1:]] for k, row in enumerate(said.rows, 1)]
    beyond = set(range(10, said.many - 1))
    assert said.doubted(["Site", *said.columns[1:]], named) == beyond
    rank, one = said.words["places"][0], said.words["written"][4]
    for heading, left in (
        (f"{said.columns[1]} ({rank})", beyond),
        (f"{said.columns[1]} ({said.words["nobody's"][0]})", every(named)),
    ):
        placed = [
            [row[0], f"{row[1]} ({ordinal(k) if one == 'th' else one.format(k)})", row[2]]
            for k, row in enumerate(said.rows, 1)
        ]
        head = [said.columns[0], heading, said.columns[2]]
        assert said.doubted(head, placed) == left, heading
        unit = [[row[0], f"{row[1]} ({k}%)", row[2]] for k, row in enumerate(said.rows, 1)]
        assert said.doubted(head, unit) == every(unit), heading


PLACES = range(1, 5)
HELD = Table(["Depot", "Value", "Visits"], VALUES, question="Value and Visits by Depot")


@pytest.mark.parametrize(
    ("head", "cells", "doubts"),
    [
        (["Rank", *HELD.columns], ("{k}", "{0}", "{1}", "{2}"), False),
        (["Fee", *HELD.columns], ("{k}", "{0}", "{1}", "{2}"), True),
        (["Fee", *HELD.columns], ("USD{k}", "{0}", "{1}", "{2}"), True),
        ([*HELD.columns, "Fee"], ("{0}", "{1}", "{2}", "USD{k}"), True),
        # Beside a figure or a name, the nearest on each side.
        (["Depot", "Value (Rank)", "Visits"], ("{0}", "{1}({k})", "{2}"), False),
        (["Depot", "Value (Fee)", "Visits"], ("{0}", "{1}({k})", "{2}"), True),
        (["Depot", "Value\uff08Rank\uff09", "Visits"], ("{0}", "{1}\uff08{k}\uff09", "{2}"), False),
        (["Depot", "Value\uff08Fee\uff09", "Visits"], ("{0}", "{1}\uff08{k}\uff09", "{2}"), True),
        (["Depot (Rank)", "Value", "Visits"], ("{0} ({k})", "{1}", "{2}"), False),
        (["Depot (Fee)", "Value", "Visits"], ("{0} ({k})", "{1}", "{2}"), True),
        (["Depot", "Value (USD) (Rank)", "Visits"], ("{0}", "{1} ({k})", "{2}"), False),
        (["Depot", "Value\uff08Rank\uff09\uff08USD\uff09", "Visits"],
         ("{0}", "{1}\uff08{k}\uff09", "{2}"), True),
        (["Depot, Value (Rank)", "Visits"], ("{0} {1} ({k})", "{2}"), False),
        (["Depot, Value (Rank)", "Visits"], ("{k}) {0} {1}", "{2}"), False),
        (["Value, Depot (Rank)", "Visits"], ("{1}: {k}. {0}", "{2}"), False),
        *(
            (["Depot", "Value / Rank", "Visits"], ("{0}", form, "{2}"), form.endswith("%"))
            for form in (
                "{1} / {k}", "{1}, #{k}", "{1}: {k}\uc704", "{1}\u3001{k}\u4f4d", "{1} / {k}%"
            )
        ),
        # One place a line: the second says what nobody gave, though its heading is a rank's.
        (["Rank", *HELD.columns, "Previous rank"], ("{k}", "{0}", "{1}", "{2}", "{k}"), True),
    ],
)  # fmt: skip
def test_cells_are_read_however_they_are_set_apart(head, cells, doubts):
    lines = [[c.format(*row, k=k) for c in cells] for k, row in zip(PLACES, VALUES, strict=True)]
    for form in ("| {} |", "|{}|", "{}"):
        for between in (" | ", "|"):
            shown = [form.format(between.join(r)) for r in (head, ["---"] * len(head), *lines)]
            text = "\n".join(shown)
            found = {text.count("\n", 0, d.start) - 2 for d in Results([HELD]).doubts(text)}
            assert found == (every(lines) if doubts else set()), shown[2]


def test_a_place_may_touch_a_name():
    values = [[f"{side} 창고", *row[1:]] for side, row in zip("동서남북", VALUES, strict=True)]
    table = Table(["창고", "금액", "건수"], values, question="창고별 금액과 건수")
    for form in ("{name}{k}위", "{k}{name}"):
        for word, left in (("순위", set()), ("요금", {0, 1, 2, 3})):
            lines = [[form.format(name=r[0], k=k), *r[1:]] for k, r in enumerate(values, 1)]
            assert doubted([f"창고 ({word})", "금액", "건수"], lines, [table]) == left, form


def test_a_line_with_other_cells_than_the_headings_is_left_as_it_was():
    head = ["Order", "Fee", "Value"]
    lines = [[row[0], str(k), row[1]] for k, row in enumerate(ORDERS.rows, 1)]
    assert doubted(head, lines, [ORDERS]) == every(lines)
    assert not doubted(head, [[*line, "-"] for line in lines], [ORDERS])


def test_a_table_without_headings_has_its_places():
    lines = [[str(k), *row] for k, row in zip(PLACES, VALUES, strict=True)]
    text = "\n".join(markdown(lines))
    assert not Results([HELD]).doubts(text)
    twice = "\n".join(markdown([[*line, line[0]] for line in lines]))
    assert [d.said for d in Results([HELD]).doubts(twice)] == [str(k) for k in PLACES]
    assert len(Results([HELD]).doubts(text.replace("| 2 |", "| 7 |"))) == 1


@pytest.mark.parametrize("language", SAY)
def test_a_place_that_is_the_number_beside_it_too(language):
    words = SAY[language]
    names = [words["depot"].format(chr(65 + k)) for k in range(4)]
    counts = ["9", "2", "2", "1"]
    asked = words["asked"].format(words["regions"][0])
    table = Table(words["columns"][::2], list(zip(names, counts, strict=True)), question=asked)
    head = [words["places"][0], words["columns"][0], "Outcome"]  # a heading of the writer's own
    rows = [[f"{k}", *row] for k, row in enumerate(zip(names, counts, strict=True), 1)]
    for order in ((0, 1, 2), (1, 2, 0), (1, 0, 2)):
        turned = [[row[i] for i in order] for row in rows]
        assert not doubted([head[i] for i in order], turned, [table])
        # The number is there once: the other one is not the row's.
        wrong = [[*row] for row in turned]
        wrong[1][order.index(2)] = "7"
        assert doubted([head[i] for i in order], wrong, [table]) == {1}


def test_the_figures_of_a_line_are_matched_by_name_and_then_the_more_exact_first():
    rows = [["Cedar", "12.3", "11.8"], ["Birch", "9.4", "9.2"], ["Willow", "7.3", "6.9"]]
    table = Table(["Depot", "Value", "Visits"], rows, question="Value and Visits by Depot")
    # 12 may be either of them, 12.3 only the one.
    turned = [["Cedar", "12", "12.3"], ["Birch", "9", "9.4"], ["Willow", "7", "7.3"]]
    assert not doubted(["Depot", "Outcome", "Result"], turned, [table])
    named = [["Cedar", "12", "12"], ["Birch", "9", "9"], ["Willow", "7", "7"]]
    assert not doubted(["Depot", "Outcome", "Value"], named, [table])


def test_the_values_of_a_column_set_side_by_side_are_the_result_s():
    counts = {
        ("Cedar", "Open"): 4, ("Cedar", "Late"): 2, ("Cedar", "Held"): 9,
        ("Birch", "Open"): 7, ("Birch", "Held"): 5, ("Willow", "Open"): 6, ("Willow", "Late"): 8,
    }  # fmt: skip
    table = Table(
        ["Depot", "State", "Orders"],
        [[*key, str(n)] for key, n in counts.items()],
        question="Orders by Depot and State",
    )
    rows = [["Cedar", "4", "2"], ["Birch", "7", "0"], ["Willow", "6", "8"]]
    # None of a kind is a nought, which no row says.
    assert not doubted(["Depot", "Open", "Late"], rows, [table])
    rows = [["Cedar", "4", "10"], ["Birch", "7", "0"], ["Willow", "6", "10"]]
    assert doubted(["Depot", "Open", "Returned"], rows, [table]) == {0, 1, 2}


def test_a_remark_beside_an_id_is_no_figure():
    cells = ["2 more than before", "3 new ones", "-", "checked 4 times", "-", "-", "1 late, 2 due"]
    assert not beside("Remark", cells)
    # Two numbers of a cell are no figure either; a unit of a few letters is a part of one.
    small = (6, 3, 9, 4, 10, 7, 8)
    assert not beside("Remark", [f"{k} / 10" for k in small])
    assert not beside("Remark", [f"{k} boxes" for k in small])
    for unit in ("days", "a day", "\uac1c"):
        assert beside("Remark", [f"{k} {unit}" for k in small]) == every(small), unit
    assert beside("Remark", [f"+{k}" for k in (6, 3, 9, 4, 10, 7, 8)]) == every(cells)


def test_a_table_that_is_of_no_result_is_left_as_it_was():
    rows = [["Depots late", "3"], ["Depots due", "4"], ["Orders", "7"]]
    assert not doubted(["What", "How many"], rows, [ORDERS])
    # Once a column of it is the result's, its other column is asked about (seven there are).
    assert doubted(["Order", "How many"], rows, [ORDERS]) == {0, 1}


def lettered(cells, heading="Fee", whole=True, **results):
    names = ["Cedar", "Birch", "Willow", "Rowan", "Alder"][: len(cells)]
    rows = [[name, str(900 - 70 * k), str(31 + k)] for k, name in enumerate(names)]
    asked = "Value and Bay by Depot"
    table = Table(["Depot", "Value", "Bay"], rows, question=asked, whole=whole)
    lines = [[*row[:2], cell] for row, cell in zip(rows, cells, strict=True)]
    return doubted(["Depot", "Value", heading], lines, [table], **results)


def test_a_number_behind_the_same_letters_in_every_line_is_said_of_the_rows():
    assert lettered(["USD3", "USD4", "USD9", "USD2", "USD5"]) == {0, 1, 2, 3, 4}
    assert lettered(["Q3", "Q4", "Q5", "Q6", "Q7"]) == {0, 1, 2, 3, 4}
    assert lettered(["A1-x", "A2-x", "A3-x", "A3-x", "A4-x"]) == {0, 1, 2, 3, 4}
    # One the result does have is its row's, whatever stands in the other lines.
    assert lettered(["B31", "B32", "B33", "B34", "B36"], "Dock") == {4}
    for whole in (True, False):
        assert lettered(["5", "32", "7", "8", "9"], "Dock", whole) == {0, 2, 3, 4}
    assert lettered(["USD3", "USD4", "-"]) == {0, 1}
    # A quarter is a date, letters that differ or a number that does not are a word's.
    assert not lettered(["Q1", "Q2", "Q3", "Q4"])
    assert not lettered(["W1", "W2", "W3", "W14"])
    assert not lettered(["H1", "H2", "H1", "H2"])
    # A code of two numbers is a word.
    assert not lettered(["A1B2", "A2B3", "A3B1", "A4B9", "A5B7"])
    assert not lettered(["A1", "B2", "C3", "D4", "E5"])
    assert not lettered(["B2B", "B2B", "B2B", "B2B", "B2B"])
    assert not lettered(["A1", "-", "-", "A2", "-"])
    assert not lettered(["A1", "A2", "-", "-"])
    assert not lettered(["A1", "A2", "B3", "B4", "B6"])
    assert not lettered(["A1-x", "A2-y", "A3-x", "A4-y", "A5-x"])
    # An amount is one as it is written, and Q12 no quarter.
    for cells in (
        ["USD1,200", "USD2,200", "USD900", "USD1,150", "USD3,000"],
        ["USD1.50", "USD2.25", "USD0.75", "USD1.10", "USD3.00"],
        ["Q11", "Q12", "Q13", "Q14", "Q15"],
        ["H1", "H2", "H3", "H4", "H5"],
        ["usd3", "usd4", "usd9", "usd2", "usd5"],
        ["no_3", "no_4", "no_9", "no_2", "no_5"],
    ):
        assert lettered(cells) == {0, 1, 2, 3, 4}, cells
    # Nor is one the person or a definition says.
    zones = ["Z1", "Z2", "Z3", "Z4", "Z5"]
    assert lettered(zones, "Zone") == {0, 1, 2, 3, 4}
    assert not lettered(zones, "Zone", told="Zones: z1, z2, z3, z4 and z5.")
    assert lettered(zones, "Zone", told="Zones: Z1, Z2, Z33, Z4 and AZ5.") == {2, 4}


@pytest.mark.parametrize("form", ["| {} |", "| {}", "{} |", "{}"])
def test_an_amount_behind_letters_is_in_its_own_cell(form):
    """The one before it may be written the same, in a column that a result has."""
    held = [["1001", "3"], ["1009", "4"], ["1013", "9"]]
    table = Table(["Order", "Value"], held, question="Value by Order")
    lines = [[row[0], *[f"USD{k}"] * 2] for row, k in zip(held, (5, 7, 2), strict=True)]
    text = "\n".join(
        form.format(" | ".join(row)) for row in (["Order", "Value", "Fee"], ["---"] * 3, *lines)
    )
    assert [d.said for d in Results([table]).doubts(text)] == ["USD5", "USD7", "USD2"]


def test_a_word_a_result_holds_is_its_own():
    rows = [["Cedar", "90", "Z1, north"], ["Birch", "70", "Z2, south"]]
    lines = [["Cedar", "90", "Z1"], ["Birch", "70", "Z2"]]
    held = Table(["Depot", "Value", "Zone"], rows, question="Value and Zone by Depot")
    assert not doubted(["Depot", "Value", "Area"], lines, [held])
    without = Table(["Depot", "Value"], [row[:2] for row in rows], question="Value by Depot")
    assert doubted(["Depot", "Value", "Area"], lines, [without]) == {0, 1}


def test_a_line_still_being_written_does_not_change_what_the_others_are():
    said = Regions("en", 4)
    for heading, form in (("Discount", "{}%"), ("Customers", "{}"), ("Rank", "{}")):
        head, rows = said.written(heading, form, at=3)
        lines = markdown([head, ["---"] * 4, *rows])
        text = "\n".join(lines)
        starts = [text.index(line) for line in lines[2:]]
        results = Results(said.tables[:1], asked=said.tables[0].question)
        for cut in range(starts[0], len(text) + 1):
            done = {
                start
                for start, line in zip(starts, lines[2:], strict=True)
                if start + len(line) <= cut
            }
            found = {d.start for d in results.doubts(text[:cut])}
            assert found & done == (set() if heading == "Rank" else done), text[:cut]


# --- The heading above, held to the rows below --------------------------------------------


@pytest.mark.parametrize("language", SAY)
def test_a_heading_that_names_other_rows_of_the_only_result_proves_none(language):
    words = SAY[language]
    (north, south), (depot, value, _) = words["regions"], words["columns"]
    rows = [
        [(north, south)[k % 2], words["depot"].format(chr(65 + k)), str(90_000 - 700 * k)]
        for k in range(28)
    ]
    region = {"ko": "지역", "en": "Region", "ja": "地域"}[language]
    table = Table([region, depot, value], rows, question=f"{region}, {depot}, {value}")
    head = [words["places"][0], depot, value]
    whole = [[str(k), row[1], f"{int(row[2]):,}"] for k, row in enumerate(rows, 1)]
    dots = ["\u2026"] * 3
    mine, beyond = [*whole[::2], dots], set(range(5, 14))

    def left(title, lines):
        return doubted(head, lines, [table], title)

    assert not left(f"**{north}**", mine)
    assert not left(f"**{north} \u00b7 {south}**", mine)
    assert not left(f"**{rows[0][1]}**", mine)
    assert not left(f"## {north}\n\n**{value}**", mine)
    # The other region's name, above the lines or farther above them.
    assert left(f"**{south}**", mine) == beyond
    assert left(f"## {south}\n\n**{value}**", mine) == beyond
    # (With the one the heading names there are fifteen, and 15 says so.)
    assert left(f"**{rows[1][1]}**", mine) == beyond - {7}
    # A row of the other region among them; of a table with every row a name is one of them.
    mixed = [*mine[:-2], whole[27], dots]
    assert left(f"**{north}**", mixed) == set(range(5, 13))
    assert left(f"**{north}: {rows[0][1]}**", mixed) == set(range(5, 13))
    assert not left(f"**{rows[0][1]}**", mixed)
    assert not left(f"**{south}**", whole)
    # Two rows are a region's as well.
    few = [[south if k < 2 else north, *row[1:]] for k, row in enumerate(rows)]
    table = replace(table, rows=few)
    assert left(f"**{south}**", [*whole[:14], dots]) == set(range(10, 13))
    assert not left(f"**{north} \u00b7 {south}**", [*whole[:14], dots])


def test_numbers_are_read_as_they_were():
    """What stands behind letters is no number of the words themselves."""
    assert [n.value for n in numbers("USD1, Q2, TR81713, 5")] == [5.0]
