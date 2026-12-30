"""A right table of an answer stays however its writer puts it, line by line (written_tables),
under a heading that says which of two results it is of (caption_scope)."""

from dataclasses import replace

import pytest

from core.query.said_figures import Results, Table
from core.query.written_tables import MOST_ROWS, NOTHING, read_back

SQL = (
    'SELECT t0."k" AS "d0", SUM(t0."x") AS "m0", COUNT(*) AS "m1" FROM "db"."cases" AS t0 '
    'WHERE t0."r" {sign} {bound} GROUP BY 1 ORDER BY 2 DESC LIMIT 1001'
)
# Each language's words: the columns, four names, the question, its two conditions, a unit, the
# headings a writer gives (n: its number among them, c: the condition, m: the measure).
WORDS = {
    "ko": {
        "columns": ["창고", "출고 금액", "출고 건수"],
        "names": ["북부 창고", "남부 창고", "동부 창고", "항만 창고"],
        "asked": "위험 점수가 {c}인 건에 대해 창고별 출고 금액 합계와 출고 건수를 구해 주세요",
        "said": "위험 점수 {c}",
        "bounds": ("50 미만", "80 이상"),
        "united": ("50점 미만", "80점 이상"),
        "numbered": "기준 {n}",
        "longer": "출고 금액 합계",
        "own": "실적",
        "rank": "순위",
        "total": "합계",
        "few": "{n}개 중 {k}개",
        "top": "상위 {k}개",
        "counted": "{v}건",
        "miscounted": "{v}명",
        "another": "지연 일수",
    },
    "ja": {
        "columns": ["倉庫", "出荷金額", "出荷件数"],
        "names": ["札幌倉庫", "仙台倉庫", "東京倉庫", "神戸倉庫"],
        "asked": "リスク点数が{c}の案件について、倉庫別の出荷金額の合計と出荷件数を出してください",
        "said": "リスク点数{c}",
        "bounds": ("50未満", "80以上"),
        "united": ("50点未満", "80点以上"),
        "numbered": "条件{n}",
        "longer": "出荷金額の合計",
        "own": "実績",
        "rank": "順位",
        "total": "合計",
        "few": "{n}件中{k}件",
        "top": "上位{k}件",
        "counted": "{v}件",
        "miscounted": "{v}名",
        "another": "遅延日数",
    },
    "en": {
        "columns": ["Depot", "Shipped value", "Shipments"],
        "names": ["Cedar", "Birch", "Willow", "Rowan"],
        "asked": "Show the total shipped value and Shipments by Depot where risk points are {c}",
        "said": "Risk points are {c}",
        "bounds": ("under 50", "at least 80"),
        "united": ("under 50 points", "at least 80 points"),
        "numbered": "Group {n}",
        "longer": "total shipped value",
        "own": "Outcome",
        "rank": "Rank",
        "total": "Total",
        "few": "{k} of {n}",
        "top": "Top {k}",
        "counted": "{v} shipments",
        "miscounted": "{v} people",
        "another": "Delay days",
    },
}
LOW = [("91234.56", "8"), ("45678.05", "31"), ("45678.05", "7"), ("-912.6", "12")]
HIGH = [("812.4", "5"), ("70123.45", "9"), ("-45.25", "44"), ("63999.99", "2")]


class Said:
    """Two results of one breakdown in one language, and tables written from the first."""

    def __init__(self, language: str):
        self.words = WORDS[language]
        self.columns, self.names = self.words["columns"], self.words["names"]
        low, high = self.words["bounds"]
        self.a = self.result("a", LOW, low, "<", 50)
        self.b = self.result("b", HIGH, high, ">=", 80)
        self.rows = [[n, f"{float(v):,.2f}", c] for n, (v, c) in zip(self.names, LOW, strict=True)]
        self.right = self.words["said"].format(c=low)
        self.other = self.words["said"].format(c=high)

    def result(self, reference, values, condition, sign, bound):
        return Table(
            self.columns,
            [[name, *each] for name, each in zip(self.names, values, strict=True)],
            reference=reference,
            question=self.words["asked"].format(c=condition),
            sql=SQL.format(sign=sign, bound=bound),
        )

    def numbered(self, text=None, n=1):
        return f"{self.words['numbered'].format(n=n)} - {text or self.right}"

    def ranked(self, places=("1", "2", "2", "4")):
        head = [self.words["rank"], *self.columns]
        return head, [[p, *row] for p, row in zip(places, self.rows, strict=True)]

    def doubted(self, title, rows, head=None, refs=("a",), tables=None, above="**{}**", asked=None):
        """The table's lines (their places) that are in doubt, under `above` with its title."""
        head = head or self.columns
        lines = [f"| {' | '.join(row)} |" for row in [head, ["---"] * len(head), *rows]]
        text = "\n".join([above.format(title), "", *lines])
        tables = tables or [self.a, self.b]
        results = Results(
            tables,
            asked=asked or " / ".join(t.question for t in tables),
            section_sources=(frozenset(refs),) * (text.count("\x1e") + 1),
        )
        starts, at = {}, len(text) - len("\n".join(lines[2:]))
        for n, line in enumerate(lines[2:]):
            starts[at] = n
            at += len(line) + 1
        return {starts[d.start] for d in results.doubts(text) if d.start in starts}


@pytest.fixture(params=WORDS)
def said(request):
    return Said(request.param)


def every(rows):
    return set(range(len(rows)))


def changed(rows, n, column, cell):
    return [[cell if k == column else c for k, c in enumerate(row)] if i == n else row
            for i, row in enumerate(rows)]  # fmt: skip


def titles(said):
    """The ways its first condition is said over a table."""
    sign = said.right.split("50")[0].removesuffix("under ").removesuffix("are ").strip()
    measure = said.columns[1]
    return [
        said.right,
        said.numbered(),
        f"\u2460 {said.right}",
        said.numbered(said.words["said"].format(c=said.words["united"][0])),
        f"{sign} < 50",
        said.numbered(f"{sign} < 50"),
        said.numbered(f"{said.right} \u2013 {said.words['longer']}"),
        said.numbered(f"{measure} ({said.right})"),
    ]


def test_a_right_table_stays_however_it_is_written(said):
    head, ranked = said.ranked()
    whole = [[n, f"{float(v):,.0f}", c] for n, (v, c) in zip(said.names, LOW, strict=True)]
    turned = [[*row[::2], row[1]] for row in said.rows]
    total = [said.words["total"], f"{sum(float(v) for v, _ in LOW):,.2f}", "58"]
    forms = {
        "turned round": (said.columns, said.rows[::-1]),
        "rounded": (said.columns, whole),
        "with a total": (said.columns, [*said.rows, [f"**{c}**" for c in total]]),
        "numbered by place": (head, ranked),
        "numbered and turned round": (head, ranked[::-1]),
        "a column left out": (said.columns[:2], [r[:2] for r in said.rows]),
        "columns turned": ([*said.columns[::2], said.columns[1]], turned),
        "heading longer": ([said.columns[0], said.words["longer"], said.columns[2]], said.rows),
        "names under another word": (["Site", *said.columns[1:]], said.rows),
        "in the counter's unit": (
            said.columns,
            [[*r[:2], said.words["counted"].format(v=r[2])] for r in said.rows],
        ),
    }  # fmt: skip
    for title in titles(said):
        for name, (heads, rows) in forms.items():
            for tables in ([said.a, said.b], [said.b, said.a]):
                assert not said.doubted(title, rows, heads, tables=tables), (title, name)


def test_only_the_line_that_is_wrong_is_doubted(said):
    head, ranked = said.ranked()
    for n, row in enumerate(said.rows):
        for column, cell in (
            (1, said.b.rows[n][1]),
            (1, row[1][:-1] + str((int(row[1][-1]) + 1) % 10)),
            (1, row[1].lstrip("-") if row[1].startswith("-") else "-" + row[1]),
            (1, row[1] + "%"),
            (1, "0" + row[1]),
            (1, row[1] + "1"),
            (2, row[2] + "0"),
            (2, said.words["miscounted"].format(v=row[2])),
        ):
            wrong = changed(said.rows, n, column, cell)
            assert said.doubted(said.numbered(), wrong[::-1]) == {3 - n}, cell
            wrong = [[r[0], *w] for r, w in zip(ranked, wrong, strict=True)]
            assert said.doubted(said.numbered(), wrong, head) == {n}, cell


def test_a_row_written_twice_or_under_another_name(said):
    title = said.numbered()
    twice = [*said.rows, said.rows[1]][::-1]
    assert said.doubted(title, twice) == {0, 3}
    # A row that is not there is not told of: the table would be taken for all of them.
    assert said.doubted(title, [said.rows[1], *said.rows[1:]]) == every(said.rows)
    # Its figures say which row a misspelt name stands for: that one is here, and wrong.
    assert said.doubted(title, changed(said.rows, 0, 0, "Nobody")) == set()
    assert said.doubted(title, [*said.rows[1:], ["Nobody", "1", "2"]]) == {0, 1, 2}


def test_rows_left_out_have_to_be_told_of(said):
    first, few = said.rows[:2], said.words["few"].format(n=4, k=2)
    # How many are shown is counted among this result's names, whatever another's are.
    others = replace(said.b, rows=[[f"{n} 2", *row] for n, *row in said.b.rows])
    title = said.numbered(f"{said.right} ({few})")
    assert not said.doubted(title, first[::-1], tables=[said.a, others])
    assert said.doubted(said.numbered(), first) == {0, 1}
    assert not said.doubted(said.numbered(f"{said.right} ({few})"), first)
    assert not said.doubted(said.numbered(f"{said.right} \u2013 {few}"), first[::-1])
    assert not said.doubted(said.numbered(), [*first, ["\u2026", "\u2026", "\u2026"]])
    assert not said.doubted(said.numbered(), [first[0], ["...", "", ""], said.rows[3]])
    for wrong in (
        said.words["few"].format(n=5, k=2),
        said.words["few"].format(n=4, k=3),
        said.words["top"].format(k=2),
        said.words["top"].format(k=3),
    ):
        assert said.doubted(said.numbered(f"{said.right} ({wrong})"), first) == {0, 1}, wrong
    # Nor which end of them these are, by a word nothing here reads.
    lowest = {"ko": "4개 중 하위 2개", "ja": "4件中下位2件", "en": "bottom 2 of 4"}
    for text in lowest.values():
        assert said.doubted(said.numbered(f"{said.right} ({text})"), first) == {0, 1}, text
    # Neither the first of the result nor the highest: which two of the four, it does not say.
    assert said.doubted(said.numbered(f"{said.right} ({few})"), [first[0], said.rows[3]]) == {0, 1}


@pytest.mark.parametrize(
    ("places", "doubted"),
    [
        (("1", "2", "2", "4"), set()),
        (("1", "2", "2", "3"), set()),
        (("1", "3", "2", "4"), set()),
        (("#1", "#2", "#3", "#4"), set()),
        (("1", "2", "3", "5"), {3}),
        (("1", "3", "3", "4"), {0, 1, 2, 3}),
        (("2", "1", "3", "4"), {0, 1, 2, 3}),
        (("2", "3", "4", "5"), {0, 1, 2, 3}),
        (("4", "3", "2", "1"), {0, 1, 2, 3}),
        (("1", "2", "2", "4 (1)"), {0, 1, 2, 3}),
        (("1.0", "2.0", "2.0", "4.0"), {0, 1, 2, 3}),
        (("A", "B", "C", "D"), {0, 1, 2, 3}),
    ],
)
def test_a_place_is_counted_again_among_every_row(places, doubted):
    said = Said("ko")
    head, rows = said.ranked(places)
    assert said.doubted(said.numbered(), rows, head) == doubted


def test_a_place_is_by_the_figure_the_result_is_ordered_by():
    said = Said("en")
    by_count = ("3", "1", "4", "2")
    head, rows = said.ranked(by_count)
    assert said.doubted(said.numbered(), rows, head) == every(rows)
    # With that figure alone beside it there is no other to take it for.
    alone = [[r[0], r[1], r[3]] for r in rows]
    assert not said.doubted(said.numbered(), alone, [head[0], head[1], head[3]])
    # Neither is the result's order: by which one the place is, nothing says.
    mixed = replace(said.a, rows=[said.a.rows[k] for k in (3, 0, 1, 2)])
    head, rows = said.ranked()
    assert said.doubted(said.numbered(), rows, head, tables=[mixed, said.b]) == every(rows)
    # In the result's own rising order the lowest is the first.
    rising = replace(said.a, rows=said.a.rows[::-1])
    head, rows = said.ranked(("4", "2", "2", "1"))
    assert not said.doubted(said.numbered(), rows, head, tables=[rising, said.b])
    assert said.doubted(said.numbered(), rows, head) == every(rows)
    # A row without the figure has no place by it.
    empty = replace(said.a, rows=[*said.a.rows[:3], [said.names[3], None, "12"]])
    head, rows = said.ranked()
    rows[3][2] = "-"
    assert said.doubted(said.numbered(), rows, head, tables=[empty, said.b]) == every(rows)
    assert not said.doubted(said.numbered(), [r[1:] for r in rows], tables=[empty, said.b])


@pytest.mark.parametrize(
    ("column", "stored", "cell", "right"),
    [
        ("Value", "1234.5", "$1,234.50", False),
        ("Value", "$1,234.50", "$1,234.50", True),
        ("Value", "$1,234.50", "1,234.5", True),
        ("Value", "$1,234.50", "$1,235", True),
        ("Value", "$1,234.50", "$1,234", False),
        ("Value", "$1,234.50", "1,235 USD", True),
        ("Value", "$1,234.50", "US$1,235", True),
        ("Value", "$1,234.50", "1,235 CAD", False),
        ("Value", "-$1,234.50", "-$1,234.50", True),
        ("Value", "-$1,234.50", "$-1,234.50", True),
        ("Value", "-$1,234.50", "$1,234.50", False),
        ("Value (USD)", "1234.5", "$1,234.50", True),
        ("Value (USD)", "1234.5", "\u20a91,234.50", False),
        ("Value (EUR)", "1234.5", "$1,234.50", False),
        ("Value (AUD)", "1234.5", "$1,234.50", True),
        ("Value (CAD)", "1234.5", "$1,234.50", True),
        ("Value (GBP)", "1234.5", "\u00a31,234.50", True),
        ("Value (CNY)", "1234.5", "\u00a51,234.50", True),
        ("Value (A$)", "1234.5", "A$1,234.50", True),
        ("Value (A$)", "1234.5", "$1,234.50", False),
        ("Value (A$)", "$1,234.50", "1,235 USD", False),
        ("Value (EUR)", "1234.5", "\u20ac1,234.50", True),
        ("금액(원)", "1234.5", "1,235원", True),
        ("금액(원)", "1234.5", "\u20a91,235", True),
        ("금액(원)", "1234.5", "1,235円", False),
        ("회원 수", "1234", "1,234원", False),
        ("金額(円)", "1234", "\u00a51,234", True),
        ("金額(円)", "1234", "1,234円", True),
        ("금액(원)", "12345678", "1,234.6만 원", True),
        ("금액(원)", "12345678", "1,234.5만 원", False),
        ("금액(원)", "12345678", "1,235만 원", True),
        ("금액(천원)", "1234", "1,234원", False),
        ("Rate (%)", "34.42", "34.42%", True),
        ("Rate (%)", "34.42", "34.4", True),
        ("Rate", "34.42%", "34.4%", True),
        ("Rate", "34.42%", "34.4", False),
        ("Rate", "0.3442", "34.42%", False),
        ("Delay days", "3", "3 days", True),
        ("Delay days", "3", "3 hours", False),
        ("#", "3", "3건", False),
        ("체류 시간", "3", "3시간", True),
        ("체류 시간(분)", "3", "3분", True),
        ("체류 시간(분)", "3", "3시간", False),
        ("Value", "0", "0", True),
        ("Value", "-0.3", "-0", True),
        ("Value", "-0.3", "0", False),
        ("Value", "0", "-0", False),
        ("Value", None, "-", True),
        ("Value", None, "0", False),
        ("Value", "12", "about 12", False),
        ("Value", "12", "12 (3)", False),
    ],
)
def test_a_unit_is_what_the_result_says_it_is(column, stored, cell, right):
    said = Said("en")
    head = ["Depot", column]
    rows = [
        [name, value] for name, value in zip(said.names, [stored, "71", "72", "73"], strict=True)
    ]
    a, b = (replace(t, columns=head) for t in (said.a, said.b))
    a, b = replace(a, rows=rows), replace(b, rows=[[r[0], "5"] for r in rows])
    written = [[said.names[0], cell], *([n, v] for n, v in rows[1:])][::-1]
    # A raw percentage without its sign is not the same share.
    expected = set() if right else {3}
    assert said.doubted(said.numbered(), written, head, tables=[a, b]) == expected


def test_a_heading_is_its_column_s_or_the_line_is_not_read(said):
    title, (name, value, count) = said.numbered(), said.columns
    everything = every(said.rows)
    # In words of the writer's own, or another column's.
    assert said.doubted(title, said.rows, [name, said.words["own"], count]) == everything
    assert said.doubted(title, said.rows, [name, count, value]) == everything
    assert said.doubted(title, said.rows, [name, value, value]) == everything
    # The unit is said of a result that does not say it, and of one that does.
    dollars = [name, f"{value}(USD)", count]
    assert said.doubted(title, said.rows, dollars) == everything
    usd = [[n, f"-${v[1:]}" if v[0] == "-" else f"${v}", c] for n, v, c in said.a.rows]
    kept = replace(said.a, rows=usd)
    assert not said.doubted(title, said.rows, dollars, tables=[kept, said.b])
    euros = [name, f"{value}(CAD)", count]
    assert said.doubted(title, said.rows, euros, tables=[kept, said.b]) == everything
    # Shorter: what is left out stands above, or in every cell, or the name is not the column's.
    longer = replace(said.a, columns=[name, f"{value}(USD)", count])
    signed = [[n, v.replace("-", "-$") if "-" in v else f"${v}", c] for n, v, c in said.rows]
    tables = [longer, replace(said.b, columns=longer.columns)]
    assert not said.doubted(title, signed, tables=tables)
    assert said.doubted(title, said.rows, tables=tables) == everything
    assert said.doubted(title, [signed[0], *said.rows[1:]], tables=tables) == everything


def test_a_shorter_heading_leaves_out_only_what_stands_above():
    said = Said("ko")
    title, short = said.numbered(), ["창고", "금액", "출고 건수"]
    assert said.doubted(title, said.rows, short) == every(said.rows)
    assert not said.doubted(said.numbered(f"{said.right} - 출고 금액"), said.rows, short)
    # Which of two columns it is, what stands above says, or nothing does.
    both = [replace(t, columns=["창고", "출고 금액", "반품 금액"]) for t in (said.a, said.b)]
    short = ["창고", "금액", "반품 금액"]
    assert said.doubted(said.numbered(), said.rows, short, tables=both) == every(said.rows)
    title = said.numbered(f"{said.right} - 출고 금액")
    assert not said.doubted(title, said.rows, short, tables=both)


def test_a_longer_heading_adds_nothing_another_column_is_known_by():
    said = Said("ko")
    asked = "위험 점수가 {c}인 건에 대해 창고별 출고 금액과 출고 금액 평균을 구해 주세요"
    a, b = (
        replace(t, columns=["창고", "출고 금액", "평균 금액"], question=asked.format(c=c))
        for t, c in zip((said.a, said.b), said.words["bounds"], strict=True)
    )
    head = ["창고", "출고 금액 평균", "평균 금액"]
    assert said.doubted(said.numbered(), said.rows, head, tables=[a, b]) == every(said.rows)
    assert not said.doubted(said.numbered(), said.rows[::-1], a.columns, tables=[a, b])


def test_a_name_several_rows_have_is_not_enough():
    months = ["2026-10", "2026-11"]
    rows = [[n, m, v] for n, v in (("Cedar", "10"), ("Birch", "20")) for m in months]
    rows = [[n, m, str(int(v) + k)] for k, (n, m, v) in enumerate(rows)]
    columns = ["Depot", "Month", "Value"]
    tables = [
        Table(columns, rows, reference="a", question="Value by Depot and Month, risk under 50"),
        Table(columns, [[n, m, "7"] for n, m, _ in rows], reference="b", question="risk over 80"),
    ]
    title = "Group 1 - risk under 50"
    assert not Said("en").doubted(title, rows[::-1], columns, tables=tables)
    # Which month's a line is, it does not say; nor when it says its value twice.
    assert not read_back(tables[0], ["Depot", "Value"], [r[::2] for r in rows], "", False).lines
    twice = [[n, v, v] for n, _, v in rows]
    assert read_back(tables[0], ["Depot", "Value", "Value"], twice, "", False) == NOTHING


def lines_read(columns, rows, headings, lines, caption="", counted=False, **of):
    """The lines (their places) read back from a result of these rows, and what is told."""
    return read_back(Table(columns, rows, **of), headings, lines, caption, counted)


DEPOT = [["Cedar", "50"], ["Birch", "90"], ["Willow", "10"], ["Rowan", "70"]]
VALUE = ["Depot", "Value"]


def test_nothing_is_read_where_the_table_or_the_result_is_out_of_shape():
    assert lines_read(VALUE, DEPOT, VALUE, DEPOT) == ({0, 1, 2, 3}, True)
    assert lines_read(VALUE, DEPOT, VALUE, DEPOT, whole=False) == NOTHING
    assert lines_read(VALUE, DEPOT, VALUE, [*DEPOT[:3], ["Rowan", "70", "1"]]) == NOTHING
    assert lines_read(VALUE, [*DEPOT, ["Alder"]], VALUE, DEPOT) == NOTHING
    assert not NOTHING.lines and not NOTHING.told
    # A column nobody has is not made right by the places the result itself holds.
    ranked = [[str(k), *row] for k, row in enumerate(DEPOT, 1)]
    own = [[*row[:2], "5"] for row in ranked]
    columns = ["Place", *VALUE]
    assert lines_read(columns, ranked, columns, ranked).lines == {0, 1, 2, 3}
    assert lines_read(columns, ranked, ["Place", "Depot", "Outcome"], own) == NOTHING


def test_rows_shown_are_the_first_or_the_highest():
    first, highest, others = DEPOT[:2], [DEPOT[1], DEPOT[3]], DEPOT[1:3]
    for lines, told in ((first, True), (highest, True), (others, False)):
        assert lines_read(VALUE, DEPOT, VALUE, lines, counted=True) == ({0, 1}, told)
        assert lines_read(VALUE, DEPOT, VALUE, lines) == ({0, 1}, False)
    # Of rows as high as each other, either is.
    even = [*DEPOT[:3], ["Rowan", "50"]]
    assert lines_read(VALUE, even, VALUE, [even[1], even[3]], counted=True) == ({0, 1}, True)
    # By one of its figures they are the highest, by the other they are not.
    both = [["Cedar", "5", "10"], ["Birch", "9", "80"], ["Willow", "7", "20"], ["Rowan", "8", "70"]]
    columns, lines = [*VALUE, "Count"], [both[1], both[3]]
    assert lines_read(columns, both, columns, lines, counted=True).told
    turned = [["Cedar", "5", "99"], *both[1:]]
    assert lines_read(columns, turned, columns, lines, counted=True).told
    # Whether a row without the figure is among the highest, nothing says.
    unknown = [["Alder", None], *DEPOT]
    assert not lines_read(VALUE, unknown, VALUE, highest, counted=True).told
    assert lines_read(VALUE, unknown, VALUE, [["Alder", "-"]], counted=True) == ({0}, True)


@pytest.mark.parametrize(
    ("line", "told"),
    [
        (["\u2026", "\u2026"], True),
        (["\u22ee", ""], True),
        (["", "\u22ef"], True),
        (["..", ""], True),
        ([" - ", " \u2026 "], True),
        (["\u2026", "-"], True),
        (["\u2026 :", ": \u22ee"], True),
        ([".", ""], False),
        (["-", "-"], False),
        (["", ""], False),
        (["\u2026 and two others", ""], False),
    ],
)
def test_a_line_of_dots_says_rows_are_left_out(line, told):
    lines = [DEPOT[1], line]
    assert lines_read(VALUE, DEPOT, VALUE, lines) == ({0}, told)


def test_a_line_under_no_name_is_looked_for_in_so_many_rows():
    for rows, read in ((MOST_ROWS, {0}), (MOST_ROWS + 1, set())):
        held = [[f"Depot {k}", str(k), str(2 * k)] for k in range(rows)]
        assert (
            lines_read(["Value", "Twice"], [r[1:] for r in held], ["Value"], [["7"]]).lines == set()
        )
        figures = [r[1:] for r in held]
        assert (
            lines_read(["Value", "Twice"], figures, ["Value", "Twice"], [["7", "14"]]).lines == read
        )
        # Under its name a row is found whatever there are.
        columns = ["Depot", "Value", "Twice"]
        assert lines_read(columns, held, columns, [held[7]]).lines == {0}


def test_a_column_of_names_is_known_by_more_than_half_of_them():
    head, title = ["Site", "Value"], ""
    lines = [*DEPOT[:3], ["Nobody", "70"]]
    assert lines_read(VALUE, DEPOT, head, lines, title).lines == {0, 1, 2}
    lines = [*DEPOT[:2], ["Nobody", "10"], ["None", "70"]]
    assert lines_read(VALUE, DEPOT, head, lines, title).lines == set()


SHARES = [["Cedar", "34.42%"], ["Birch", "5.10%"]]
AMOUNTS = [["Cedar", "$1,234.50"], ["Birch", "$80.00"], ["Willow", None]]


@pytest.mark.parametrize(
    ("columns", "rows", "heading", "cells", "caption", "question", "read"),
    [
        # Shorter by a unit that every cell, or the words above, are written with.
        ("Rate (%)", [["Cedar", "34.42"], ["Birch", "5.1"]], "Rate", ["34.42%", "5.1%"], "", "", 2),
        ("Rate (%)", [["Cedar", "34.42"], ["Birch", "5.1"]], "Rate", ["34.42", "5.1%"], "", "", 0),
        (
            "Rate (%)",
            [["Cedar", "34.42"], ["Birch", "5.1"]],
            "Rate",
            ["34.42", "5.1"],
            "In (%)",
            "",
            2,
        ),
        (
            "Rate (%)",
            [["Cedar", "34.42"], ["Birch", "5.1"]],
            "Rate",
            ["34.42", "5.1"],
            "Over 50%",
            "",
            0,
        ),
        (
            "Rate (%)",
            [["Cedar", "34.42"], ["Birch", "5.1"]],
            "Rate",
            ["34.42", "5.1"],
            "Over 50 %",
            "",
            0,
        ),
        ("시간(분)", [["Cedar", "12"], ["Birch", "9"]], "시간", ["12", "9"], "3분기 시간", "", 0),
        ("시간(분)", [["Cedar", "12"], ["Birch", "9"]], "시간", ["12", "9"], "시간, 분", "", 2),
        ("시간(평균)", [["Cedar", "12"], ["Birch", "9"]], "시간", ["12", "9"], "평균은", "", 2),
        ("시간(평균)", [["Cedar", "12"], ["Birch", "9"]], "시간", ["12", "9"], "그 평균은", "", 2),
        ("Value (net)", [["Cedar", "12"], ["Birch", "9"]], "Value", ["12", "9"], "Network", "", 0),
        (
            "Value (net)",
            [["Cedar", "12"], ["Birch", "9"]],
            "Value",
            ["12", "9"],
            "Net of tax",
            "",
            2,
        ),
        ("Value (USD)", [["Cedar", "12"], ["Birch", None]], "Value", ["$12", "-"], "", "", 2),
        ("Value (USD)", [["Cedar", "12"], ["Birch", None]], "Value", ["12", "-"], "In USD", "", 2),
        ("Value (USD)", [["Cedar", "12"], ["Birch", None]], "Value", ["\u20ac12", "-"], "", "", 0),
        ("Value (USD)", [["Cedar", "12"], ["Birch", "9"]], "Value", ["$12", "about $9"], "", "", 0),
        ("Value (USD 2026)", [["Cedar", "12"], ["Birch", "9"]], "Value", ["$12", "$9"], "", "", 0),
        (
            "Value (USD 2026)",
            [["Cedar", "12"], ["Birch", "9"]],
            "Value",
            ["$12", "$9"],
            "2026",
            "",
            2,
        ),
        ("Value (US$)", [["Cedar", "12"], ["Birch", None]], "Value", ["12 USD", "-"], "", "", 2),
        ("Value (kg)", [["Cedar", "12"], ["Birch", "9"]], "Value", ["12 kg", "9 kg"], "", "", 2),
        ("Value (kg)", [["Cedar", "12"], ["Birch", "9"]], "Value", ["12 kg", "9"], "", "", 0),
        (
            "Value (0.5)",
            [["Cedar", "12"], ["Birch", "9"]],
            "Value",
            ["12", "9"],
            "Of 0 to 5",
            "",
            0,
        ),
        ("Value (2026)", [["Cedar", "12"], ["Birch", "9"]], "Value", ["12", "9"], "In 2026", "", 2),
        ("Value (2026)", [["Cedar", "12"], ["Birch", "9"]], "Value", ["12", "9"], "In 2025", "", 0),
        # Longer by the unit the cells are kept in, whatever the question calls it.
        ("Rate", SHARES, "Rate (%)", ["34.42", "5.1"], "", "", 2),
        ("Rate", [["Cedar", "0.34"], ["Birch", "0.05"]], "Rate (%)", ["0.34", "0.05"], "", "", 0),
        (
            "Rate",
            [["Cedar", "0.34"], ["Birch", "0.05"]],
            "Rate %",
            ["0.34%", "0.05%"],
            "",
            "Rate %",
            0,
        ),
        ("Value", [["Cedar", "$12"], ["Birch", "9"]], "Value (USD)", ["12", "9"], "", "", 0),
        ("Value", AMOUNTS, "Value (USD)", ["1,234.50", "80", "-"], "", "", 3),
        ("Value", AMOUNTS, "Value ($)", ["1,234.50", "80", "-"], "", "", 3),
        ("Value", AMOUNTS, "Value (EUR)", ["1,234.50", "80", "-"], "", "", 0),
        ("Value", AMOUNTS, "Total Value (USD)", ["1,234.50", "80", "-"], "", "the total value", 3),
        ("Value", AMOUNTS, "Total Value (USD)", ["1,234.50", "80", "-"], "", "the value", 0),
        ("出荷金額", DEPOT[:2], "出荷金額の平均", ["50", "90"], "", "倉庫別の出荷金額の平均", 2),
        ("Value", DEPOT[:2], "Devalue", ["50", "90"], "", "the devalue", 0),
    ],
)
def test_a_heading_shorter_or_longer_than_its_column_s(
    columns, rows, heading, cells, caption, question, read
):
    lines = [[row[0], cell] for row, cell in zip(rows, cells, strict=True)]
    found = lines_read(
        ["Depot", columns], rows, ["Depot", heading], lines, caption, question=question
    )
    assert found.lines == set(range(read))


@pytest.mark.parametrize("mark", ["$", "\u20a9", "\u20ac", "\u00a3", "\u00a5", "A$", "%"])
def test_a_mark_left_out_of_a_heading_stands_in_every_cell(mark):
    columns = ["Depot", f"Value ({mark})"]
    for lines, read in (
        ([["Cedar", f"{mark}50"], ["Birch", f"{mark}90"]], {0, 1}),
        ([["Cedar", f"{mark}50"], ["Birch", "90"]], set()),
    ):
        lines = [[n, f"{c[1:]}%" if c[0] == "%" else c] for n, c in lines]
        assert lines_read(columns, DEPOT[:2], VALUE, lines).lines == read


def test_a_heading_is_the_column_s_that_has_its_name_before_one_that_has_more():
    columns = ["Depot", "Value", "Value total"]
    rows = [["Cedar", "5", "50"], ["Birch", "9", "90"]]
    lines = [r[:2] for r in rows]
    named = ["depot_name", "shipped_value", "Value total"]
    assert lines_read(named, rows, ["Depot name", "Shipped Value"], lines).lines == {0, 1}
    assert lines_read(columns, rows, VALUE, lines, "Value total by Depot").lines == {0, 1}
    # What is added to a name is not another column's word, in any script.
    for name, other, longer, read in (
        ("Value", "Mean weight", "mean value", set()),
        ("Value", "Merchants", "mean value", {0, 1}),
        ("出荷金額", "平均運賃", "出荷金額の平均", set()),
        ("出荷金額", "運賃", "出荷金額の平均", {0, 1}),
        ("출고 금액", "총 건수", "총 출고 금액", set()),
        ("출고 금액", "순 건수", "총 출고 금액", {0, 1}),
        ("출고 금액", "세균 건수", "출고 금액 평균", {0, 1}),
        ("출고 금액", "평일 건수", "출고 금액 평균", {0, 1}),
    ):
        columns = ["Depot", name, other]
        found = lines_read(columns, rows, ["Depot", longer], lines, question=longer)
        assert found.lines == read, (longer, columns)


@pytest.mark.parametrize(
    ("places", "read"),
    [
        (("3", "1", "4", "2"), {0, 1, 2, 3}),
        (("3위", "1위", "4위", "2위"), {0, 1, 2, 3}),
        (("第3位", "第1位", "第4位", "第2位"), {0, 1, 2, 3}),
        (("3", "1", "4", "#2"), set()),
        (("3위", "1위", "4위", "2"), set()),
        (("0-3", "0-1", "0-4", "0-2"), set()),
        (("3", "1", "4", ""), set()),
        (("-", "-", "-", "-"), set()),
        (("0", "1", "4", "2"), {1, 2, 3}),
    ],
)
def test_a_place_is_one_number_written_alike(places, read):
    lines = [[place, *row] for place, row in zip(places, DEPOT, strict=True)]
    assert lines_read(VALUE, DEPOT, ["#", *VALUE], lines).lines == read
    # Beside a name alone it is a place by nothing.
    assert not lines_read(VALUE, DEPOT, ["#", "Depot"], [line[:2] for line in lines]).lines


@pytest.mark.parametrize(
    ("figures", "places", "read"),
    [
        # The result's order is the first figure's, which another one half agrees with.
        ([(90, 9), (80, 8), (70, 7), (20, 1), (10, 5)], "12345", {0, 1, 2, 3, 4}),
        ([(90, 9), (80, 8), (70, 7), (20, 1), (10, 5)], "12354", {0, 1, 2}),
        # It is in the order of both, and they do not share the same places.
        ([(90, 9), (90, 8), (70, 7), (20, 5), (10, 1)], "11345", {0, 2, 3, 4}),
        # The highest of one is the lowest of the other: by the one it falls in, or neither.
        ([(90, 1), (80, 2), (70, 4), (20, 5), (10, 9)], "12345", {0, 1, 2, 3, 4}),
        ([(90, 1), (80, 2), (70, 4), (20, 5), (10, 9)], "54321", set()),
        ([(1, 90), (2, 80), (4, 70), (5, 20), (9, 10)], "54321", set()),
        # Equal values of the one share a place that no two of the other do.
        ([(90, 1), (90, 2), (90, 4), (90, 5), (10, 9)], "11115", {0, 1, 2, 3, 4}),
        # It is in the lowest's order of both, or one of them has the same value in every row.
        ([(10, 1), (20, 2), (70, 4), (80, 5), (90, 9)], "54321", {0, 1, 2, 3, 4}),
        ([(5, 1), (5, 2), (5, 4), (5, 5), (5, 9)], "54312", {0, 1, 2}),
        # It is in the order of neither, and both say the same place, or do not.
        ([(20, 5), (90, 9), (80, 8), (10, 1), (70, 7)], "41253", {0, 1, 2, 3, 4}),
        ([(20, 1), (90, 9), (80, 8), (10, 5), (70, 7)], "41253", {1, 2, 4}),
        ([(20, 9), (90, 7), (80, 5), (10, 8), (70, 1)], "41253", set()),
    ],
)
def test_a_place_beside_two_figures(figures, places, read):
    columns = ["Depot", "Value", "Count"]
    rows = [[f"Depot {chr(65 + k)}", *map(str, pair)] for k, pair in enumerate(figures)]
    lines = [[place, *row] for place, row in zip(places, rows, strict=True)]
    assert lines_read(columns, rows, ["#", *columns], lines).lines == read


def wrong_titles(said):
    """Headings over the first result's rows that are not its."""
    low, high = said.words["bounds"]
    sign = said.right.split("50")[0].removesuffix("under ").removesuffix("are ").strip()
    another = said.words["another"]
    return [
        said.numbered(said.other, 2),
        said.numbered(said.right.replace("50", "80")),
        said.numbered(said.words["said"].format(c=high.replace("80", "50"))),
        said.numbered(said.right.replace("50", "50%")),
        said.numbered(said.right.replace("50", "50\ub9cc")),
        said.numbered(f"{sign} > 50"),
        said.numbered(f"{sign} <= 50"),
        said.numbered(f"{sign} < 80"),
        said.numbered(f"{sign} < 50%"),
        said.numbered(f"{another} < 50"),
        said.numbered(f"{another} {low}"),
        said.numbered(f"{said.right} ({another} 4)"),
        said.numbered(f"{said.right} \u2013 {another}"),
        said.numbered(f"{said.right}, {another} {low.replace('50', '3')}"),
        said.numbered("50"),
        said.words["numbered"].format(n=50),
    ]


def test_a_heading_that_is_not_the_result_s_leaves_every_line_in_doubt(said):
    for title in wrong_titles(said):
        assert said.doubted(title, said.rows[::-1]) == every(said.rows), title


def test_a_table_of_one_row_is_read_as_well(said):
    alone = [
        replace(t, rows=[row]) for t, row in ((said.a, said.a.rows[0]), (said.b, said.b.rows[0]))
    ]
    head = ["Site", *said.columns[1:]]
    title = said.numbered(said.words["said"].format(c=said.words["united"][0]))
    assert not said.doubted(title, said.rows[:1], head, tables=alone)


def test_the_section_has_to_cite_the_result_its_heading_names(said):
    for refs in (("a",), ("a", "b"), ("a", "a document"), ()):
        assert not said.doubted(said.numbered(), said.rows[::-1], refs=refs), refs
    for refs in (("b",), ("a document",)):
        assert said.doubted(said.numbered(), said.rows[::-1], refs=refs) == every(said.rows)
    # What a section cites is known by the results' references, where any has one.
    unnamed = [replace(said.a, reference=""), replace(said.b, reference="")]
    assert not said.doubted(said.numbered(), said.rows[::-1], refs=("a",), tables=unnamed)
    half = [said.a, unnamed[1]]
    assert said.doubted(said.numbered(), said.rows[::-1], refs=("c",), tables=half) == every(
        said.rows
    )
    # One reference two results share tells neither from the other.
    shared = [said.a, replace(said.b, reference="a")]
    assert said.doubted(said.numbered(), said.rows[::-1], tables=shared) == every(said.rows)
    # Nor does a question both have.
    alike = [said.a, replace(said.b, question=said.a.question)]
    assert said.doubted(said.numbered(), said.rows[::-1], tables=alike) == every(said.rows)


def test_a_heading_in_the_question_s_own_words_is_not_taken_apart():
    said = Said("en")
    asked = "Shipped value by Depot with risk points {c} (daily mean)"
    tables = [
        replace(t, question=asked.format(c=c), sql="")
        for t, c in ((said.a, "< 50"), (said.b, ">= 80"))
    ]
    for daily, doubted in (("daily mean", set()), ("weekly mean", every(said.rows))):
        title = said.numbered(f"Risk points < 50 ({daily})")
        assert said.doubted(title, said.rows[::-1], tables=tables) == doubted, daily


def test_a_condition_may_be_left_out_when_every_question_has_it():
    said = Said("ko")
    asked = (
        "2026년 11월에 위험 점수가 {c}이고 지연 일수가 {d}인 건의 창고별 출고 금액을 구해 주세요"
    )

    def tables(first, second):
        return [
            replace(t, question=asked.format(c=c, d=d))
            for t, c, d in zip((said.a, said.b), said.words["bounds"], (first, second), strict=True)
        ]

    rows, both = said.rows[::-1], said.numbered(f"{said.right}, 지연 일수 7일 이상")
    assert not said.doubted(said.numbered(), rows, tables=tables("7 이상", "7 이상"))
    assert not said.doubted(both, rows, tables=tables("7 이상", "7 이상"))
    for second in ("9 이상", "7 미만"):
        assert said.doubted(said.numbered(), rows, tables=tables("7 이상", second)) == {0, 1, 2, 3}
    dated = said.numbered(f"2026년 11월, {both.partition(' - ')[2]}")
    assert not said.doubted(dated, rows, tables=tables("7 이상", "9 이상"))
    assert said.doubted(dated.replace("11월", "10월"), rows, tables=tables("7 이상", "9 이상"))


def test_a_sign_is_read_only_against_the_comparison_of_the_sql():
    said = Said("ko")
    title, rows = said.numbered("위험 점수 < 50"), said.rows[::-1]
    assert not said.doubted(title, rows)
    for sql in (
        "",
        "not a query (",
        said.a.sql.replace("< 50", ">= 50"),
        said.a.sql.replace('t0."r" < 50', 'NOT (t0."r" < 50)'),
        said.a.sql.replace("< 50", '< 50 OR t0."s" > 1'),
        said.a.sql.replace("< 50", '< 50 AND t0."s" > 50'),
    ):
        tables = [replace(said.a, sql=sql), said.b]
        assert said.doubted(title, rows, tables=tables) == every(rows), sql
    # The number has to be this field's in the question too.
    asked = "위험 점수 합계를 지연 50 미만인 건에 대해 창고별로 구해 주세요"
    tables = [replace(said.a, question=asked), said.b]
    assert said.doubted(title, rows, tables=tables) == every(rows)


DEPOTS = [[f"Depot {chr(65 + k)}", str(9000 - 7 * k)] for k in range(14)]
ONLY = Table(
    ["Depot", "Value"], DEPOTS, reference="a", question="Value by Depot, risk under 50 in 2026"
)


def beyond_ten(title, which, table=ONLY, cells=None):
    """The lines in doubt of the only result's rows `which`, each after its place."""
    rows = [[str(k + 1), *DEPOTS[k]] for k in which]
    for n, cell in (cells or {}).items():
        rows[n][0] = cell
    return Said("en").doubted(title, rows, ["Rank", "Depot", "Value"], tables=[table])


@pytest.mark.parametrize(
    "title",
    [
        "Value by Depot",
        "Value, risk under 50",
        "2. Value, risk under 50",
        "Value in 2026",
        "14 depots",
        "All 14 depots",
        "Depots: 14 of 14",
        "Highest first",
    ],
)
def test_a_place_past_the_tenth_stays_in_the_only_result_there_is(title):
    assert not beyond_ten(title, range(14))
    assert beyond_ten(title, range(14), cells={11: "13"}) == {11}
    # Of a result cut short no row's place is known.
    assert beyond_ten(title, range(14), replace(ONLY, whole=False)) == {10, 11, 12}


@pytest.mark.parametrize(
    "title",
    [
        "Value, risk under 80",
        "Value, risk over 50",
        "Value, delay under 50",
        "Value, risk under 50%",
        "Value in 2025",
        "Top 12",
        "risk under 14",
        "Value 14",
        "Group 2 - risk under 50",
        "Zone 1 - Value",
    ],
)
def test_a_number_above_them_that_is_not_the_result_s_leaves_them_as_they_were(title):
    assert beyond_ten(title, range(14)) == {10, 11, 12}


def test_the_result_a_table_is_of_is_the_one_cited_or_the_only_one():
    said, title = Said("en"), "Value by Depot"
    head, rows = ["Rank", "Depot", "Value"], [[str(k + 1), *row] for k, row in enumerate(DEPOTS)]
    another = Table(
        ["Region", "Count"], [["North", "3"]], reference="b", question="Count by Region"
    )
    assert not said.doubted(title, rows, head, tables=[ONLY, another])
    both = dict(tables=[ONLY, another], refs=("a", "b"))
    assert not said.doubted(title, rows, head, **both)
    assert said.doubted("As asked", rows, head, **both) == {10, 11, 12}
    assert not said.doubted(title, rows, head, tables=[ONLY], refs=())
    # Two results have what it says word for word; it leaves out what tells them apart, or not.
    asked = "Value by Depot, risk {r}, delay over {d}"
    for late, doubted in (("9", {10, 11, 12}), ("7", set())):
        a = replace(ONLY, question=asked.format(r="under 50", d="7"))
        b = replace(ONLY, question=asked.format(r="over 80", d=late), reference="b")
        assert said.doubted("Risk under 50", rows, head, tables=[a, b]) == doubted


def test_lines_without_a_table_s_rule_are_not_read():
    said = Said("en")
    head, rows = said.ranked()
    lines = [f"| {' | '.join(row)} |" for row in [head, *rows, ["\u2026"] * 4]]
    text = "\n".join([f"**{said.numbered()}**", "", *lines])
    tables = [said.a, said.b]
    results = Results(tables, asked=said.a.question, section_sources=(frozenset({"a"}),))
    assert {text.index(line) for line in lines[1:-1]} <= {d.start for d in results.doubts(text)}
    ruled = text.replace(lines[0], f"{lines[0]}\n|---|---|---|---|")
    assert not results.doubts(ruled)


def test_why_a_row_is_named_is_asked_of_one_read_back_as_well():
    dots = ["\u2026"] * 3
    lines = [["6", *DEPOTS[5]], dots]
    head = ["Rank", "Depot", "Value"]
    assert Said("en").doubted("Value by Depot", lines, head, tables=[ONLY]) == {0}


def test_the_first_of_the_only_result_are_said_to_be_so():
    for title in ("12 of 14", "Value: 12 of 14", "Value by Depot (12 of 14 depots)"):
        assert not beyond_ten(title, range(12)), title
        # The last of them are not the first twelve.
        assert beyond_ten(title, range(2, 14)) == {8, 10}, title
    # Which twelve they are is not the count's to say, nor how it says it read here.
    wrong = ("Bottom 12", "Bottom 12 of 14", "Lowest by value (12 of 14)")
    for title in (*wrong, "Top 12", "Value by Depot", "Value: 12 of 15", "delay at least 12"):
        assert beyond_ten(title, range(12)) == {10}, title


@pytest.mark.parametrize("heading", ["11월 순위", "Rank 2", "\u2461", "2026"])
def test_a_heading_that_is_no_column_s_name_says_no_number(heading):
    lines = [[str(k), *DEPOT[r]] for k, r in enumerate((1, 3, 0, 2), 1)]
    assert lines_read(VALUE, DEPOT, ["Rank", *VALUE], lines).lines == {0, 1, 2, 3}
    assert lines_read(VALUE, DEPOT, [heading, *VALUE], lines) == NOTHING
    # Nor over the names, which are known by themselves under any other word.
    assert lines_read(VALUE, DEPOT, ["Site", "Value"], DEPOT).lines == {0, 1, 2, 3}
    assert lines_read(VALUE, DEPOT, [heading, "Value"], DEPOT) == NOTHING


def by_month(asked, *when):
    """The depots' result of each period asked about, no two alike."""
    return [
        Table(
            ["Depot", "Value"],
            [[name, str(int(value) - 100 * n)] for name, value in DEPOTS],
            reference="ab"[n],
            question=asked.format(w=w),
        )
        for n, w in enumerate(when)
    ]


@pytest.mark.parametrize(
    ("asked", "when", "right", "wrong"),
    [
        (
            "{w}의 Depot별 Value",
            ("2026년 10월", "2026년 11월"),
            ("10월", "2026년 10월", "기준 1 - 10월", "10월 Depot별 Value", "10월 (14개 Depot)"),
            ("11월", "2026년 11월", "기준 2 - 11월", "2025년 10월", "1월", "지난달", "11월 순위"),
        ),
        (
            "{w}のDepot別のValue",
            ("2026年10月", "2026年11月"),
            ("10月", "2026年10月", "条件1 - 10月", "10月のDepot別のValue"),
            ("11月", "2026年11月", "条件2 - 11月", "2025年10月", "先月"),
        ),
        (
            "Value by Depot for {w}",
            ("October 2026", "November 2026"),
            ("October", "October 2026", "Group 1 - October 2026", "Value by Depot, October"),
            ("November", "November 2026", "Group 2 - November", "October 2025", "Last month"),
        ),
        (
            "Value by Depot from {w}",
            ("2026-10-01 to 2026-10-31", "2026-11-01 to 2026-11-30"),
            ("2026-10-01 to 2026-10-31",),
            ("November", "Value by Depot, November", "2026-11-01 to 2026-11-30", "Q4: Value"),
        ),
    ],
)
def test_the_rows_of_a_month_stay_under_it_and_never_under_another(asked, when, right, wrong):
    tables = by_month(asked, *when)
    rows = [[str(k), *row] for k, row in enumerate(tables[0].rows, 1)]
    head, said = ["Rank", "Depot", "Value"], Said("en")
    for title in right:
        assert not said.doubted(title, rows, head, tables=tables), title
        assert said.doubted(title, changed(rows, 9, 2, "8,837"), head, tables=tables) == {9}
    # By which month they are, or by none: what was doubted of them before is so still.
    for title in wrong:
        assert said.doubted(title, rows, head, tables=tables) >= {10, 11, 12}, title
    # Farther above, a month is said of what stands under it, until another heading is.
    mine, others = right[0], wrong[0]
    for above, held in (
        (f"## {others}\n\n**{{}}**", False),
        (f"## {others}\n\n### Value\n\n**{{}}**", False),
        (f"## {others}\n\nNone.\n\n### {{}}", False),
        (f"## {others}\n\nNone.\n\n## {{}}", True),
        (f"### {others}\n\nNone.\n\n## {{}}", True),
        (f"**{others}**\n\nNone.\n\n**{{}}**", True),
        (f"## {mine}\n\n**{{}}**", True),
        ("## 1. Results\n\n**{}**", True),
        (f"{others}: none.\n\n**{{}}**", True),
    ):
        doubted = said.doubted(mine, rows, head, tables=tables, above=above)
        assert (not doubted) if held else (doubted >= {10, 11, 12}), above
    # The place may stand under the month as well, and over the rows of the other.
    for heading in (f"Rank, {right[0]}", f"Rank, {wrong[0]}"):
        assert said.doubted("", rows, [heading, *head[1:]], tables=tables) >= {10, 11, 12}


@pytest.mark.parametrize(
    ("above", "held"),
    [
        ("### Paris\n\n{}", True),
        ("### Lyon\n\n{}", False),
        ("### Lyon and Paris\n\n{}", False),
        ("**Lyon**\n\n{}", False),
        ("**Lyon**:\n\nIn all:\n\n{}", False),
        ("# Paris\n\n### Lyon\n\n{}", False),
        ("# Lyon\n\n### Paris\n\n{}", False),
        ("## Lyon\n\nNone.\n\n# Paris\n\n### In all\n\n{}", True),
        ("###### Lyon\n\n**Paris**\n\n{}", False),
        ("#Lyon\n\n{}", True),
        ("**Lyon** has none.\n\n{}", True),
        ("### Lyon\n\nNone.\n\n### Paris\n\n{}", True),
        ("### Lyon\n\nNone.\n\x1e\n{}", True),
        ("### Rows\n\n{}", True),
        ("There are none of **Lyon**.\n\n{}", True),
        ("{}", True),
    ],
)
def test_the_only_result_is_under_no_heading_of_what_else_was_asked_for(above, held):
    table = replace(ONLY, question="Value by Depot in Paris")
    rows = [[str(k), *row] for k, row in enumerate(DEPOTS, 1)]
    head, asked = ["Rank", "Depot", "Value"], "Compare the value by Depot of Paris with Lyon"
    # A table before it stands under the same heading, and is none itself.
    before = "\n".join(["| Depot | Value |", "|---|---|", *(f"| {a} | {b} |" for a, b in DEPOTS)])
    for over in (above, above.replace("{}", f"{before}\n\n{{}}")):
        found = Said("en").doubted(
            "Highest first.", rows, head, tables=[table], above=over, asked=asked
        )
        assert found == (set() if held else {10, 11, 12}), over


def test_only_what_stands_above_a_table_is_over_it():
    """A count over the rows says nothing of the person's number; nor does what is below."""
    table = replace(ONLY, question="Value by Depot in Paris")
    asked = "Compare the value by Depot of Paris with the 14 of Lyon"
    head, *rows = [["Rank", "Depot", "Value"], *([str(k), *r] for k, r in enumerate(DEPOTS, 1))]
    lines = [f"| {' | '.join(row)} |" for row in [head, ["---"] * 3, *rows]]
    given = Results([table], asked=asked, section_sources=(frozenset({"a"}),))
    for before, after in (
        ("**14 Depots**\n\n", ""),
        ("### 14 Depots\n\n", ""),
        ("### Paris\n\n", "\n\n## Lyon\n\nNone."),
        ("", "\n\n## Lyon\n\nNone."),
    ):
        assert not given.doubts(before + "\n".join(lines) + after), before


POINTS = Table(
    ["지점", "앞", "뒤", "증감"],
    [["북부", "73.33%", "50%", "-23.33 pp"], ["남부", "70%", "69%", "-1 pp"]],
)


@pytest.mark.parametrize(
    ("heading", "cell", "right"),
    [
        *(
            ("증감", cell, True)
            for cell in (
                "-23.33 pp",
                "-23.33pp",
                "-23.33%p",
                "-23.33 %p",
                "\u221223.3%p",
                "-23.33포인트",
                "-23.33%포인트",
                "-23.33퍼센트포인트",
                "-23.33ポイント",
                "-23.3 points",
                "-23.3 percentage points",
            )
        ),
        # The heading says so for every cell under it, and nothing says so of a bare number.
        *(
            ("증감(" + unit + ")", "-23.33", True)
            for unit in ("%p", "%포인트", "pp", "퍼센트포인트")
        ),
        ("증감(%p)", "-23.33%p", True),
        ("증감", "-23.33", False),
        ("증감(%)", "-23.33", False),
        # Another amount, another sign, or a share of something.
        ("증감", "-13.33%p", False),
        ("증감", "23.33%p", False),
        ("증감", "-23.33%", False),
        ("증감", "-23.33원", False),
        ("증감(%p)", "-23.33%", False),
        ("증감", "-23.33%pq", False),
    ],
)
def test_a_gap_of_two_percentages_is_read_back_in_points(heading, cell, right):
    """2026-12-31: a result that keeps one stopped the check of a table written from it."""
    other = cell.replace("23.33", "1").replace("23.3", "1").replace("13.33", "1")
    lines = [["북부", "73.33%", "50%", cell], ["남부", "70%", "69%", other]]
    back = read_back(POINTS, ["지점", "앞", "뒤", heading], lines, "", False)
    assert (0 in back.lines) is right


def test_points_are_no_unit_of_a_share_and_other_points_are_their_own():
    shares = Table(["지점", "전환율"], [["북부", "23.33%"], ["남부", "1%"]])
    lines = [["북부", "23.33%p"], ["남부", "1%"]]
    assert read_back(shares, ["지점", "전환율"], lines, "", False).lines == {1}
    # The points of a card, a hundred of which are no percentage of anything.
    card = Table(["회원", "적립 포인트"], [["가", "1200"], ["나", "35"]])
    lines = [["가", "1,200포인트"], ["나", "35"]]
    assert read_back(card, ["회원", "적립 포인트"], lines, "", False).lines == {0, 1}
    # A column that says it is in points and keeps its numbers alone.
    named = Table(["지점", "증감(%p)"], [["북부", "-23.33"], ["남부", "-1"]])
    lines = [["북부", "-23.33%p"], ["남부", "-1%"]]
    assert read_back(named, ["지점", "증감(%p)"], lines, "", False).lines == {0}
