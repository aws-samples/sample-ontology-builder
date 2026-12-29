"""A column that no result has is no figure of its rows, however small its numbers are: a
discount nobody gave runs 1, 2, 3 beside sorted rows as their places do (said_figures,
written_tables)."""

from dataclasses import replace
from itertools import pairwise

import pytest

from core.query.said_figures import Results, Table
from core.query.text_figures import numbers
from core.query.written_tables import read_back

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
        "written": ("{}", "{}.", "({})", "#{}", "th", "No. {}"),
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
        ("Rank \u25b2", "1234", set()),
        ("Value rank \u25b2", "1234", set()),
        ("Rank %", "1234", set()),
        ("RANK (value, $)", "1234", set()),
    ],
)
def test_places_go_by_the_figure_their_heading_names(heading, places, read):
    columns = ["Depot", "Value", "Visits"]
    asked = "Value and Visits by Depot in October (2026-10)"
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


def test_a_run_of_a_line_s_own_numbers_is_their_sum():
    months = ((1, 0, 2), (2, 2, 1), (0, 3, 1), (4, 1, 1), (2, 0, 5), (3, 3, 3), (1, 1, 0))
    rows = [[row[0], *map(str, each)] for row, each in zip(ORDERS.rows, months, strict=True)]
    table = Table(["Order", "January", "February", "March"], rows, question="Items by month")
    assert not beside("All", [sum(map(int, row[1:])) for row in rows], table)
    assert beside("All", [6, 9, 8, 10, 1, 2, 7], table) == every(rows)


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
    assert beside("Remark", [f"+{k}" for k in (6, 3, 9, 4, 10, 7, 8)]) == every(cells)


def test_a_table_that_is_of_no_result_is_left_as_it_was():
    rows = [["Depots late", "3"], ["Depots due", "4"], ["Orders", "7"]]
    assert not doubted(["What", "How many"], rows, [ORDERS])
    # Once a column of it is the result's, its other column is asked about (seven there are).
    assert doubted(["Order", "How many"], rows, [ORDERS]) == {0, 1}


def lettered(cells, heading="Fee", **results):
    names = ["Cedar", "Birch", "Willow", "Rowan", "Alder"][: len(cells)]
    rows = [[name, str(900 - 70 * k), str(31 + k)] for k, name in enumerate(names)]
    table = Table(["Depot", "Value", "Bay"], rows, question="Value and Bay by Depot")
    lines = [[*row[:2], cell] for row, cell in zip(rows, cells, strict=True)]
    return doubted(["Depot", "Value", heading], lines, [table], **results)


def test_a_number_behind_the_same_letters_in_every_line_is_said_of_the_rows():
    assert lettered(["USD3", "USD4", "USD9", "USD2", "USD5"]) == {0, 1, 2, 3, 4}
    assert lettered(["Q3", "Q4", "Q5", "Q6", "Q7"]) == {0, 1, 2, 3, 4}
    assert lettered(["A1-x", "A2-x", "A3-x", "A3-x", "A4-x"]) == {0, 1, 2, 3, 4}
    # One the result does have is its row's.
    assert lettered(["B31", "B32", "B33", "B34", "B36"], "Dock") == {4}
    # A quarter is a date, letters that differ or a number that does not are a word's.
    assert not lettered(["Q1", "Q2", "Q3", "Q4"])
    assert not lettered(["W1", "W2", "W3", "W14"])
    assert not lettered(["A1", "B2", "C3", "D4", "E5"])
    assert not lettered(["B2B", "B2B", "B2B", "B2B", "B2B"])
    assert not lettered(["A1", "-", "-", "A2", "-"])
    # Nor is one the person or a definition says.
    zones = ["Z1", "Z2", "Z3", "Z4", "Z5"]
    assert lettered(zones, "Zone") == {0, 1, 2, 3, 4}
    assert not lettered(zones, "Zone", told="Zones: z1, z2, z3, z4 and z5.")
    assert lettered(zones, "Zone", told="Zones: Z1, Z2, Z33, Z4 and AZ5.") == {2, 4}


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
    assert not left(f"**{rows[0][1]}**", mixed)
    assert not left(f"**{south}**", whole)


def test_numbers_are_read_as_they_were():
    """What stands behind letters is no number of the words themselves."""
    assert [n.value for n in numbers("USD1, Q2, TR81713, 5")] == [5.0]
