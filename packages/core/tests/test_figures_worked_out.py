"""A figure right by the row it is said of, or by the figures it stands with, is no doubt, and
the same words with it wrong still are (core.query.said_figures, 2026-12-31).

Each doubt about right words costs a model call and may lose the sentence. The farms, the
stalls and their figures are made up; nothing of them is in the product."""

import pytest

from core.query.result_facts import column_extremes, value_counts
from core.query.said_figures import Results, Table


def table(columns, rows) -> Table:
    return Table(columns, rows, column_extremes(columns, rows), value_counts(columns, rows))


# In the order of this year's harvest. 참나래밭 has three times what it had, and is third by
# nothing; 달무리밭 was first last year and 은가람밭 second.
FARMS = table(
    ["밭", "수확량", "지난해 수확량", "수확 순위", "지난해 순위"],
    [
        ["솔바람밭", "481.2", "160.4", "1", "3"],
        ["해오름밭", "300.3", "151.7", "2", "4"],
        ["달무리밭", "275.0", "310.7", "3", "1"],
        ["은가람밭", "198.4", "199.9", "4", "2"],
        ["참나래밭", "132.3", "44.1", "5", "6"],
        ["온누리밭", "96.6", "101.2", "6", "5"],
    ],
)
STALLS = table(
    ["매대", "들른 사람", "산 사람"],
    [["가온매대", "120", "85"], ["나온매대", "35", "20"], ["다온매대", "64", "51"]],
)


def said(text: str, *tables: Table, asked: str = "") -> list[str]:
    """What is doubted of the figures; why a row is named is not asked here."""
    found = Results(tables or (FARMS,), asked).doubts(text)
    return [d.said for d in found if d.kind not in {"chosen", "tied"}]


# --- Two cells of the row itself -----------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "right", "wrong"),
    [
        ("참나래밭의 수확량은 지난해의 {}배입니다.", "3", "4"),
        ("참나래밭 harvested {} times what it did.", "3", "4"),
        ("참나래밭の収穫量は昨年の{}倍です。", "3", "4"),
        ("참나래밭은 지난해의 {}배를 거뒀습니다.", "3.0", "3.2"),
        ("참나래밭은 132.3으로 지난해보다 {} 늘었습니다.", "200%", "202%"),
        ("은가람밭은 지난해보다 {} 줄었습니다.", "0.8%", "0.6%"),
        ("달무리밭은 지난해보다 {} 적습니다.", "35.7", "36.7"),
        ("달무리밭의 수확량은 지난해의 {}입니다.", "88.5%", "86.5%"),
    ],
)
def test_one_step_over_two_cells_of_the_row_named_gives_a_figure_of_it(text, right, wrong):
    assert said(text.format(right)) == []
    assert said(text.format(wrong)) == [wrong]


def test_another_row_s_figure_is_still_another_s():
    # Nothing of 달무리밭 gives these, and its ratios are no places.
    assert said("달무리밭의 수확량은 198.4입니다.") == ["198.4"]
    assert said("달무리밭은 275.0으로 지난해 151.7보다 많습니다.") == ["151.7"]
    # Three times is not third, however the place is written.
    for place in ("참나래밭은 3위입니다.", "참나래밭 is 3rd.", "참나래밭은 #3입니다."):
        assert said(place) == ["3"]
    # Nor is it three of anything that is counted, or an amount.
    for of_what in ("3건", "3 cases", "3원"):
        assert said(f"참나래밭은 {of_what}입니다.") == ["3"]


# 아랫말, in the middle by every column, has 4.3 times what it had, and 윗말 2.03.
VILLAGES = table(
    ["동네", "올해", "지난해", "사람", "빈집"],
    [
        ["윗말", "90.1", "44.4", "9", "1"],
        ["샛말", "70.3", "40.4", "7", "4"],
        ["아랫말", "43.0", "10.0", "6", "6"],
        ["끝말", "30.2", "9.1", "3", "7"],
        ["먼말", "20.1", "8.2", "2", "8"],
    ],
)


def test_a_whole_ratio_is_met_to_a_twentieth():
    assert said("윗말은 지난해의 2배입니다.", VILLAGES) == []
    assert said("아랫말은 지난해의 4배입니다.", VILLAGES) == ["4"]
    # Two cells alike make it once of nothing.
    assert said("아랫말의 빈집은 1곳입니다.", VILLAGES) == ["1"]


def test_a_whole_gap_or_share_is_taken_beside_one_of_its_two_cells():
    assert said("가온매대는 120명 가운데 35명이 그냥 갔습니다.", STALLS) == []
    assert said("가온매대는 120명 가운데 71%가 샀습니다.", STALLS) == []
    # Alone it is 나온매대's, or nobody's: two cells of a row give many a whole number.
    assert said("가온매대에는 35명이 들렀습니다.", STALLS) == ["35"]
    assert said("가온매대는 71%입니다.", STALLS) == ["71%"]
    assert said("가온매대는 120명 가운데 64명이 그냥 갔습니다.", STALLS) == ["64"]
    # A whole number is the gap of two whole ones: 35.7 is not 36.
    assert said("달무리밭은 275.0으로 지난해보다 36 적습니다.") == ["36"]


def test_a_gap_that_is_nearly_one_of_the_two_is_that_one_miswritten():
    # 481.2 less the place in the row, 1 or 3.
    assert said("솔바람밭의 수확량은 480.2입니다.") == ["480.2"]
    assert said("솔바람밭의 수확량은 478.2입니다.") == ["478.2"]


def test_a_gap_of_few_digits_is_taken_beside_one_of_its_two_cells():
    sums = table(
        ["달", "번 돈", "쓴 돈"],
        [["첫달", "251000000", "130400000"], ["둘째달", "121300000", "98000000"]],
    )
    assert said("첫달은 2.5억을 벌어 1.2억이 남았습니다.", sums) == []
    assert said("첫달은 1.2억을 벌었습니다.", sums) == ["1.2억"]
    assert said("첫달은 1억 2,060만이 남았습니다.", sums) == []
    assert said("첫달은 1억 2,130만이 남았습니다.", sums) == ["1억 2,130만"]


def test_a_share_is_of_amounts_and_a_gap_of_two_alike():
    rates = table(
        ["동네", "늦음", "반품", "짐"],
        [["윗말", "40.5%", "8.1%", "13.5"], ["아랫말", "20.0%", "5.0%", "77.7"]],
    )
    # 8.1% is a fifth of 40.5%, which makes it no 20% of anything; they are 32.4 points apart.
    assert said("윗말은 20.0%입니다.", rates) == ["20.0%"]
    assert said("윗말은 두 비율이 32.4%p 다릅니다.", rates) == []
    assert said("윗말은 두 비율이 31.4%p 다릅니다.", rates) == ["31.4%"]
    # Nor is a share three times an amount, or a change of one so many points.
    assert said("윗말은 3.0배입니다.", rates) == ["3.0"]
    assert said("참나래밭은 132.3으로 200%p 늘었습니다.") == ["200%"]


# --- Several rows at once ------------------------------------------------------------------

EACH = "수확량이 {}인 달무리밭과 {}인 은가람밭은 지난해 수확량이 각각 {}과 {}였습니다."


def test_figures_said_in_the_order_of_the_names_are_each_name_s():
    assert said(EACH.format("275.0", "198.4", "310.7", "199.9")) == []
    # Either pair the other way round, and one that is a third row's.
    assert said(EACH.format("275.0", "198.4", "199.9", "310.7")) == ["310.7"]
    assert said(EACH.format("198.4", "275.0", "310.7", "199.9")) == ["198.4", "275.0"]
    assert said(EACH.format("275.0", "198.4", "310.7", "101.2")) == ["310.7", "101.2"]
    assert said(EACH.format("275.0", "300.3", "310.7", "199.9")) == ["300.3"]


@pytest.mark.parametrize(
    "text",
    [
        "3위 달무리밭과 4위 은가람밭은 각각 275.0과 310.7, 198.4와 199.9입니다.",
        "3rd-placed 달무리밭 and 4th-placed 은가람밭 had 310.7 and 199.9 last year.",
        "1st-placed 솔바람밭 and 5th-placed 참나래밭 had 160.4 and 44.1 last year.",
        "275.0の달무리밭と198.4の은가람밭は、昨年はそれぞれ310.7と199.9でした。",
        "1위인 솔바람밭, 3위인 달무리밭, 5위인 참나래밭은 지난해 160.4, 310.7, 44.1이었습니다.",
    ],
)
def test_of_three_rows_or_two_columns_or_in_another_language_too(text):
    assert said(text) == []
    # The same names in another order.
    a = "달무리밭" if "달무리밭" in text else "솔바람밭"
    b = "은가람밭" if "은가람밭" in text else "참나래밭"
    assert said(text.replace(a, "?").replace(b, a).replace("?", b))


def test_a_figure_before_one_name_alone_is_not_taken_from_the_name_before():
    # "3곳" is no figure of the farm it stands before: the words between are not the same.
    assert said("3곳 가운데 달무리밭은 198.4이고 은가람밭은 199.9입니다.") == ["198.4"]
    # Nor are they words where only a mark parts the figures from the names.
    assert said("2 / 달무리밭 275.0 / 은가람밭 198.4") == []
    # What was said of both already is not said of them in turn once more.
    assert said("달무리밭은 275.0이고 은가람밭은 275.0에서 198.4로 줄었습니다.") == ["275.0"]


# --- A rounded number, and the end of a run of dates ---------------------------------------

SALES = table(
    ["달", "매출"],
    [["첫달", "73284113"], ["둘째달", "51847020"], ["셋째달", "28460377"], ["넷째달", "118946250"]],
)


@pytest.mark.parametrize(
    ("right", "wrong"),
    [
        ("약 5,180만~7,330만 수준입니다.", "약 5,130만~7,330만 수준입니다."),
        ("약 2,800만까지 줄었습니다.", "약 2,900만까지 줄었습니다."),
        ("7,300만 안팎입니다.", "7,400만 안팎입니다."),
        ("1억 1,900만입니다.", "1억 1,800만입니다."),
        ("1억 2,000만에 가깝습니다.", "1억 3,000만에 가깝습니다."),
        ("It came to 73,300K.", "It came to 73,400K."),
        ("約5,180万です。", "約5,230万です。"),
        ("둘째달은 약 5,180만입니다.", "둘째달은 약 7,330만입니다."),
    ],
)
def test_the_noughts_of_a_number_said_with_its_scale_are_rounding(right, wrong):
    assert said(right, SALES) == []
    assert len(said(wrong, SALES)) == 1


def test_a_number_written_out_or_in_a_table_is_meant_to_its_last_digit():
    people = table(["모임", "사람"], [["아침반", "104"], ["저녁반", "2310"]])
    assert said("약 100명입니다.", people) == ["100"]
    assert said("약 2,300명입니다.", people) == ["2,300"]
    # A nought after the point is a digit.
    assert said("1.19억입니다.", SALES) == [] and said("1.20억입니다.", SALES) == ["1.20억"]
    # Two digits are digits whatever they are: 70만 is not 74만.
    small = table(["모임", "낸 돈"], [["아침반", "743000"], ["저녁반", "128000"]])
    assert said("약 70만입니다.", small) == ["70만"] and said("약 74만입니다.", small) == []
    # The cells of a column are written to the same digit.
    head = "| 달 | 매출 |\n|---|---|\n"
    assert said(head + "| 첫달 | 7,328만 |", SALES) == []
    assert said(head + "| 첫달 | 7,330만 |", SALES)


def test_a_run_of_months_or_days_ends_in_a_date():
    months = table(["달", "건수"], [[f"2031-{n:02}-01", str(40 + n)] for n in range(8, 13)])
    for run in (
        "2031-10~12에 늘었습니다.",
        "2031-10-11~18에 늘었습니다.",
        "2031-10\u201311, 다시 줄었습니다.",
    ):
        assert said(run, months) == []
    # Backwards, past the last month or day, or with a unit of its own it is a figure.
    for run, figure in (
        ("2031-10-21~18에 늘었습니다.", "18"),
        ("2031-10~89건입니다.", "89"),
        ("2031-10~12% 늘었습니다.", "12%"),
        ("2031-10~12.5로 늘었습니다.", "12.5"),
    ):
        assert said(run, months) == [figure]


# --- Two cells of one row, said a few lines away -------------------------------------------

SEASONS = table(["봄 합계", "가을 합계"], [["812.40", "1015.50"]])
GROWN = table(["봄 합계", "가을 합계", "늘어난 양"], [["812.40", "1015.50", "203.10"]])
LINES = "- 봄: 812.40\n- 가을: 1,015.50\n"


@pytest.mark.parametrize(
    "line",
    [
        "기간 조건은 없습니다.\n증가율은 {}%입니다.",
        "두 계절만 봤습니다.\n지난봄의 비율로는 {}% 늘었습니다.",
        "No period was given.\nThat is a rise of {}%.",
        "期間の条件はありません。\n増加率は{}%です。",
    ],
)
def test_a_change_is_worked_out_of_two_figures_said_in_the_lines_before(line):
    for right in ("25.0", "25"):
        assert said(LINES + line.format(right), SEASONS) == []
    # A slip, and what it is of the later one: said in this order the change is of the first.
    for wrong in ("25.4", "26", "20.0", "20"):
        assert said(LINES + line.format(wrong), SEASONS) == [f"{wrong}%"]


def test_a_change_stands_beside_the_difference_a_result_also_has():
    assert said(LINES + "- 늘어난 양: 203.10 (약 25.0% 증가)", GROWN) == []
    assert said(LINES + "- 늘어난 양: 203.10 (약 27.0% 증가)", GROWN) == ["27.0%"]
    assert said("25.0% 늘었습니다.\n" + LINES, SEASONS) == []
    assert said(LINES + "기간 조건은 없습니다.\n가을은 봄의 1.25배입니다.", SEASONS) == []
    assert said(LINES + "기간 조건은 없습니다.\n가을은 봄의 1.35배입니다.", SEASONS) == ["1.35"]
    assert said(LINES + "기간 조건은 없습니다.\n1.25 kg입니다.", SEASONS) == ["1.25"]


def test_figures_apart_or_not_of_one_row_give_no_change():
    line = "기간 조건은 없습니다.\n증가율은 25.0%입니다."
    other_way = "- 가을: 1,015.50\n- 봄: 812.40\n"
    assert said(other_way + line, SEASONS) == ["25.0%"]
    assert said(other_way + line.replace("25.0", "20.0"), SEASONS) == []
    # Another section, too many lines between, two currencies, and two results.
    assert said(LINES + "\x1e\n" + line, SEASONS) == ["25.0%"]
    assert said(LINES + "비가 잦았습니다.\n" + line, SEASONS) == ["25.0%"]
    assert said(LINES + line, SEASONS) == []
    money = "- 봄: 812.40 USD\n- 가을: 1,015.50 EUR\n"
    assert said(money + line, SEASONS) == ["25.0%"]
    assert said(money.replace("EUR", "USD") + line, SEASONS) == []
    spring, autumn = table(["봄 합계"], [["812.40"]]), table(["가을 합계"], [["1015.50"]])
    assert said(LINES + line, spring, autumn) == ["25.0%"]
    # A written table is held line by line.
    written = "| 철 | 합계 |\n|---|---|\n| 봄 | 812.40 |\n| 가을 | 1,015.50 |\n\n"
    assert "25.0%" in said(written + line, SEASONS)


def test_a_change_after_a_row_is_named_is_not_of_the_one_before():
    grown = "해오름밭은 151.7에서 300.3으로, 달무리밭은 310.7에서 275.0으로 바뀌었습니다.\n"
    assert said(grown + "밭마다 다릅니다.\n98.0% 늘었습니다.") == ["98.0%"]
    # 참나래밭 is fifth and was sixth, but these are numbers of anything.
    counts = "5곳은 물이 적습니다.\n6곳은 물이 많습니다.\n밭마다 다릅니다.\n20.0% 늘었습니다."
    assert said(counts) == ["20.0%"]


# --- What a sentence left out leaves behind ------------------------------------------------

# Last year's places; this year's are the order here.
LAST_YEAR = {
    "가람밭": 11, "나래밭": 13, "다솜밭": 1, "라온밭": 4, "마루밭": 2, "바다밭": 3, "새봄밭": 5,
    "아라밭": 6, "자람밭": 7, "차담밭": 8, "하늘밭": 9, "해솔밭": 10, "이슬밭": 12, "단비밭": 14,
}  # fmt: skip
PLACES = table(
    ["밭", "올해 순위", "지난해 순위"],
    [[name, str(n), str(last)] for n, (name, last) in enumerate(LAST_YEAR.items(), 1)],
)


def left(text: str, *gone: str, results: Table = PLACES) -> list[str]:
    """What goes with the sentences `gone` of `text`."""
    spans = {(text.index(each), text.index(each) + len(each)) for each in gone}
    return [text[a:b] for a, b in Results([results]).left_hanging(text, spans)]


def test_a_sentence_left_with_nobody_to_be_said_of_goes_with_the_one_that_named_them():
    first = "가람밭과 나래밭은 물이 많습니다."
    after = "올해는 1위와 2위지만 지난해에는 11위와 13위였습니다."
    assert left(f"- {first} {after} 전체는 14곳입니다.", first) == [after]
    alone = "지난해에는 13위였습니다."
    assert left(f"{first} {alone} {after}", first) == [alone, after]
    # It names a row, tells another's figures, a count or a small number, or none.
    for stays in (
        "하늘밭은 올해 11위입니다.",
        "지난해에는 12위와 14위였습니다.",
        "전체는 14곳입니다.",
        "올해는 1위와 2위입니다.",
        "비가 자주 왔습니다.",
    ):
        assert left(f"{first} {stays} {after}", first) == []
    # On the next line it is about something else.
    assert left(f"{first}\n{after}", first) == []


def test_it_may_be_said_of_the_rows_of_two_sentences_or_of_places_no_column_has():
    first, second = "가람밭은 물이 많습니다.", "나래밭도 그렇습니다."
    after = "지난해에는 11위와 13위였습니다."
    assert left(f"{first} {second} {after}", first, second) == [after]
    assert left(f"{first} {second} {after}", second) == []
    top = "솔바람밭과 해오름밭은 물이 많습니다."
    by_place = "1번째와 2번째로, 481.2와 300.3을 거뒀습니다."
    harvest = table(["밭", "수확량"], [row[:2] for row in FARMS.rows])
    assert left(f"{top} {by_place}", top, results=harvest) == [by_place]
    assert left(f"{top} {by_place.replace('2번째', '4번째')}", top, results=harvest) == []


# --- One thing in two results ---------------------------------------------------------------

# The heaviest crates, called by who packed them; and where crates stand by weight and by price,
# called by their own number, which is what an answer calls them by. The answer cites both.
HEAVIEST = table(
    ["담은 사람", "상자 번호", "무게"],
    [["가온", "BX-71", "58.4"], ["나온", "BX-20", "57.9"], ["다온", "BX-35", "55.2"]],
)
PLACES = table(
    ["상자 번호", "값", "값 순위", "무게 순위"],
    [
        ["BX-71", "912.5", "1", "1"],
        ["BX-46", "870.1", "2", "17"],
        ["BX-13", "850.6", "3", "24"],
        ["BX-20", "340.2", "31", "2"],
        ["BX-35", "275.8", "44", "3"],
    ],
)


@pytest.mark.parametrize("results", [(HEAVIEST, PLACES), (PLACES, HEAVIEST)])
def test_a_figure_is_of_a_thing_when_either_result_that_the_same_words_name_holds_it(results):
    """The four lines of the crates that both results hold were left out of an answer that
    said "all nine": the first result calls them by another name (2026-12-31)."""
    for line in ("BX-20: 31위 → 2위", "BX-35: 44위 → 3위", "BX-35는 값이 275.8입니다."):
        assert said(f"- {line}", *results) == []
    # Another crate's place or price, of neither row of it.
    assert said("- BX-20: 44위 → 2위", *results) == ["44"]
    assert said("- BX-35는 값이 340.2입니다.", *results) == ["340.2"]
    # Who packed another crate of the same price has no part in it.
    assert said("- 가온은 912.5입니다.", HEAVIEST, PLACES) == ["912.5"]


def test_the_things_a_line_names_are_read_by_the_result_that_holds_them():
    """Read by the result that holds one of the three named, all it says was of that one."""
    line = "BX-71을 빼면 BX-46과 BX-13은 무게로는 17위와 24위지만 값이 850.6~870.1입니다."
    assert said(line, HEAVIEST, PLACES) == []
    assert said("BX-71은 912.5, BX-46은 850.6입니다.", HEAVIEST, PLACES) == ["850.6"]


def test_what_the_figures_of_several_rows_come_to_is_not_the_last_one_s():
    people = table(["전체"], [["219"]])
    line = "가온매대 120명, 다온매대 64명, 나온매대 35명입니다(모두 {}명)."
    assert said(line.format(219), STALLS, people) == []
    # A figure of a result that they do not come to is said of the last of them.
    other = table(["전체"], [["218"]])
    assert said(line.format(218), STALLS, other) == ["218"]
    # Nor is one that they come to only with the first of them left out.
    assert said(line.format(99), STALLS, table(["전체"], [["99"]])) == ["99"]
