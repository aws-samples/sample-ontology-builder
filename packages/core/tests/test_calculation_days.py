"""A state a table holds day by day, added up over its days by a document's calculation
(core.query.document_days). Made-up tanks, whose water is read every morning: the total of all
those readings counts the same water once for each of them. In the three languages; what is held
is computed on rows and compared with numbers counted by hand."""

from datetime import date

import pytest
from figure_sql import held_to_words
from test_calculation_things import Writes, concept
from test_query_semantics import column, join, run, snapshot, table

from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation
from core.knowledge.model import KnowledgeSnapshot, ValueLabel
from core.query import document_calculation as dc
from core.query.document_days import days_of
from core.query.held import HeldDefinition

LEVELS, TANKS, POURS, LOOKS = "works.levels", "works.tanks", "works.pours", "works.looks"
STATE = {"E": ValueLabel(meaning="empty"), "L": ValueLabel(meaning="leaking")}


def day_by_day(id_: str, *more, **extra):
    """A table of each tank's state on each day."""
    said = {"role": "snapshot", "grain_columns": ["read_on", "tank_id"]}
    return table(
        id_,
        [
            column("tank_id", "string", "identifier"),
            column("read_on", "date", "time", label="Day"),
            column("litres", "bigint", "measure", label="Litres"),
            column("room", "bigint", "measure", label="Room"),
            column("state", "string", "code", values=["E", "L"], value_labels=STATE),
            *more,
        ],
        **said | {"time_character": "periodic", "key_verified": True} | extra,
    )


WORKS = snapshot(
    [
        day_by_day(LEVELS, label="Levels", key_columns=["tank_id", "read_on"]),
        # Looked at several times a day: what a tank is like on a day is what its last look says.
        day_by_day(
            LOOKS,
            column("look_id", "bigint", "identifier"),
            column("looked_at", "timestamp", "time", label="Time of look"),
            label="Looks",
            key_columns=["look_id"],
        ),
        table(
            TANKS,
            [
                column("tank_id", "string", "identifier"),
                column("weight", "bigint", "measure", label="Weight"),
                column("opened_on", "date", "time", label="Day it was opened"),
            ],
            role="dimension",
            label="Tanks",
            key_columns=["tank_id"],
            key_verified=True,
        ),
        table(
            POURS,
            [
                column("pour_id", "bigint", "identifier"),
                column("tank_id", "string", "identifier"),
                column("poured_on", "date", "time", label="Day of pouring"),
                column("poured", "bigint", "measure", label="Litres poured"),
            ],
            label="Pours",
            key_columns=["pour_id"],
            key_verified=True,
        ),
    ],
    [
        j.model_copy(update={"parent_unique": True, "coverage": 1.0})
        for j in (join(of, TANKS, ("tank_id", "tank_id")) for of in (LEVELS, POURS, LOOKS))
    ],
).model_copy(
    update={
        "concepts": [
            concept(
                "Tank",
                "수조",
                "水槽",
                "works.tanks.tank_id",
                *(f"{t}.tank_id" for t in (LEVELS, LOOKS)),
            ),
        ]
    }
)
FOURTH, FIFTH, SIXTH = (date(2031, 5, n) for n in (4, 5, 6))
ROWS = {
    LEVELS: [
        ("a", FOURTH, 10, 20, None),
        ("a", FIFTH, 12, 20, "L"),
        ("a", SIXTH, 12, 20, "L"),
        ("b", FOURTH, 5, 10, None),
        ("b", FIFTH, 5, 10, None),
        ("b", SIXTH, 7, 10, "L"),
    ],
    TANKS: [("a", 3, FOURTH), ("b", 4, FIFTH)],
    POURS: [(1, "a", FIFTH, 2), (2, "b", SIXTH, 2)],
    LOOKS: [
        ("a", FOURTH, 1, 20, None, 1, "2031-05-04 08:00:00"),
        ("a", FOURTH, 2, 20, None, 2, "2031-05-04 09:00:00"),
        ("a", FIFTH, 3, 20, None, 3, "2031-05-05 08:00:00"),
    ],
}
WATER = {
    "en": ("Water", "The litres in all the tanks, added up."),
    "ko": ("저수량", "모든 수조에 든 물의 양을 더한 것이다."),
    "ja": ("貯水量", "すべての水槽に入っている水の量を足したものである。"),
}
DAILY = {
    "en": "What stands in a tank on one day is added to what stands there on the next.",
    "ko": "하루에 든 양에 다음 날 든 양을 더하고, 날마다 그렇게 더해 간다.",
    "ja": "ある日に入っている量に翌日に入っている量を足し、毎日そうして足していく。",
}
EACH_LANGUAGE = pytest.mark.parametrize("language", WATER)
TOTAL = "SUM(levels.litres)"


def defined(word: str, *said: str) -> DocumentDefinition:
    return DocumentDefinition(
        word=word, meaning=said[0], document_id="d1", quotes=list(said), formula=""
    )


def water(*said: str, language: str = "en") -> DocumentDefinition:
    word, meaning = WATER[language]
    return defined(word, " ".join([meaning, *said]))


def made(*sql: str, **more) -> dict:
    written = [{"label": f"n{i}", "sql": s} for i, s in enumerate(sql)]
    named = [{"table": LEVELS, "column": "state", "value": "L", "words": "leaking"}]
    codes = named if any("'L'" in s for s in sql) else []
    return {"kind": "measures", "measures": written, "codes": codes, **more}


def read_as(d: DocumentDefinition, wrote: dict, view: KnowledgeSnapshot = WORKS):
    return held_to_words(view, d, [], wrote, ())


def told(d: DocumentDefinition, wrote: dict, view: KnowledgeSnapshot = WORKS) -> list[str]:
    """What a reading is told of the days, and of nothing else."""
    found = read_as(d, wrote, view)
    if isinstance(found, ReadCalculation):
        assert found.held, found
        return []
    assert {f.code for f in found} == {"days_added"}, found
    return [f.said for f in found]


def counted(d: DocumentDefinition, wrote: dict, view: KnowledgeSnapshot = WORKS):
    found = read_as(d, wrote, view)
    assert isinstance(found, ReadCalculation) and found.held, found
    [measures] = run(view, dc.alone(HeldDefinition.model_validate(found.held)), ROWS)
    return measures[-1]


@EACH_LANGUAGE
def test_a_state_added_up_over_its_days_is_told_back(language):
    [said] = told(water(language=language), made(TOTAL))
    assert "adds up levels.litres over every levels.read_on" in said
    assert "MAX_BY(levels.litres, levels.read_on)" in said and "`missing`" in said


@EACH_LANGUAGE
def test_the_days_are_added_up_where_the_words_quoted_say_so(language):
    word = water(DAILY[language], language=language)
    assert counted(word, made(TOTAL, days_added=DAILY[language])) == 10 + 12 + 12 + 5 + 5 + 7
    # Said by the words and not found by the reading, or said by it and by no words.
    assert len(told(word, made(TOTAL))) == 1
    adds, quotes = told(water(language=language), made(TOTAL, days_added=DAILY[language]))
    assert "`days_added` quotes what neither the words nor the catalog say" in quotes
    assert quotes not in adds
    assert len(told(word, made(TOTAL, days_added="  "))) == 1


TWO_DAYS = {
    "en": "What stands there on the 4th of a month is added to what stands there on the 6th.",
    "ko": "매달 4일에 든 양에 6일에 든 양을 더한다.",
    "ja": "毎月4日に入っている量に、6日に入っている量を足す。",
}


@EACH_LANGUAGE
def test_the_days_told_by_their_number_in_a_month_are_added_up_where_the_words_say_so(language):
    """Two days of a month are two states, and as many of every month: which days they are says
    nothing of whether one is added to the other."""
    word, said = WATER[language][0], TWO_DAYS[language]
    total = f"{TOTAL} FILTER (WHERE DAY(levels.read_on) IN (4, 6))"
    assert counted(defined(word, said), made(total, days_added=said)) == 10 + 12 + 5 + 7
    [adds] = told(defined(word, said), made(total))
    assert "adds up levels.litres over every levels.read_on" in adds


@EACH_LANGUAGE
def test_the_state_of_the_last_day_is_one_number_of_each_thing(language):
    last = "SUM(EACH(levels.tank_id, MAX_BY(levels.litres, levels.read_on)))"
    assert counted(water(language=language), made(last)) == 12 + 7


ON_A_DAY = {
    "= DATE '2031-05-05'": (12 + 5, "It is read on 5 May 2031."),
    "= '2031-05-05'": (12 + 5, "It is read on 5 May 2031."),
    "BETWEEN DATE '2031-05-05' AND DATE '2031-05-05'": (12 + 5, "It is read on 5 May 2031."),
    "IN (DATE '2031-05-04', DATE '2031-05-06')": (
        15 + 19,
        "It is read on 4 May 2031 and on 6 May 2031.",
    ),
}


@pytest.mark.parametrize("on", ON_A_DAY)
def test_the_days_a_condition_names_are_added_up(on):
    number, said = ON_A_DAY[on]
    assert counted(water(said), made(f"{TOTAL} FILTER (WHERE levels.read_on {on})")) == number


@pytest.mark.parametrize(
    "rows",
    [
        "levels.read_on = DATE '2031-05-04' OR levels.read_on = DATE '2031-05-06'",
        "levels.room IS NOT NULL AND levels.read_on IN (DATE '2031-05-04', DATE '2031-05-06')",
    ],
)
def test_the_days_named_are_so_whatever_stands_beside_them(rows):
    word = water("It is read on 4 May 2031 and on 6 May 2031.")
    assert counted(word, made(f"{TOTAL} FILTER (WHERE {rows})")) == 15 + 19
    case = f"SUM(CASE WHEN {rows} THEN levels.litres ELSE 0 END)"
    assert counted(word, made(case)) == 15 + 19


@pytest.mark.parametrize(
    "rows",
    [
        "levels.read_on >= DATE '2031-05-04' AND levels.read_on < DATE '2031-05-06'",
        "levels.read_on <> DATE '2031-05-04' AND levels.read_on <> DATE '2031-05-06'",
        "levels.read_on NOT IN (DATE '2031-05-04', DATE '2031-05-06')",
        "levels.read_on BETWEEN DATE '2031-05-04' AND DATE '2031-05-06'",
        "levels.read_on = DATE '2031-05-04' OR levels.read_on >= DATE '2031-05-06'",
        "NOT (levels.read_on = DATE '2031-05-04' OR levels.read_on = DATE '2031-05-06')",
        "tanks.opened_on = DATE '2031-05-04' OR tanks.opened_on = DATE '2031-05-06'",
    ],
)
def test_the_rows_of_many_days_are_not_of_the_days_named(rows):
    word = water("It is read on 4 May 2031 and on 6 May 2031.")
    assert told(word, made(f"{TOTAL} FILTER (WHERE {rows})"))
    assert told(word, made(f"SUM(CASE WHEN {rows} THEN levels.litres ELSE 0 END)"))


def test_a_day_that_is_another_of_the_row_is_picked_by_it():
    """The state of the day a column of the row says, or of so many days from it."""
    view = WORKS.model_copy(
        update={
            "tables": [
                day_by_day(
                    LEVELS,
                    column("filled_on", "date", "time", label="Day it was filled"),
                    label="Levels",
                    key_columns=["tank_id", "read_on"],
                ),
                *(t for t in WORKS.tables if t.id != LEVELS),
            ]
        }
    )
    filled, later = "It is read on the day it was filled.", "It is read 1 day after it was filled."
    for said, rows, adds in (
        (filled, "levels.read_on = levels.filled_on", 0),
        (filled, "levels.filled_on = levels.read_on", 0),
        (later, "DATE_DIFF('day', levels.filled_on, levels.read_on) = 1", 0),
        (filled, "levels.read_on >= levels.filled_on", 1),
        (later, "DATE_DIFF('day', levels.filled_on, levels.read_on) >= 1", 1),
        (filled, "levels.filled_on = tanks.opened_on", 1),
    ):
        assert len(told(water(said), made(f"{TOTAL} FILTER (WHERE {rows})"), view)) == adds, rows


NOT_ADDED = {
    "AVG(levels.litres)": (51 / 6, "The average of the litres in the tanks."),
    "MAX(levels.litres)": (12, "The most litres in a tank."),
    "MIN(levels.litres)": (5, "The least litres in a tank."),
    "SUM(levels.litres) / COUNT(levels.*)": (51 / 6, "The litres in the tanks for each reading."),
    "SUM(levels.litres) / COUNT(DISTINCT levels.read_on)": (17, "The litres in the tanks a day."),
    "SUM(levels.litres) / SUM(levels.room)": (51 / 90, "How full the tanks are: litres to room."),
    "SUM(levels.litres) FILTER (WHERE levels.state = 'L') / SUM(levels.litres)": (
        31 / 51,
        "The share of the litres that is in leaking tanks.",
    ),
    "MAX(EACH(levels.tank_id, AVG(levels.litres)))": (
        34 / 3,
        "The most litres on average in a tank.",
    ),
    "COUNT(levels.*) FILTER (WHERE levels.state = 'L')": (3, "On how many days a tank is leaking."),
    "SUM(CASE WHEN levels.state = 'L' THEN 1 ELSE 0 END)": (3, "How often a tank is leaking."),
    "SUM(CASE levels.state WHEN 'L' THEN 2 END)": (6, "A day a tank is leaking counts 2."),
    "SUM(pours.poured)": (4, "The litres poured into the tanks."),
}


@pytest.mark.parametrize("sql", NOT_ADDED)
def test_what_means_something_over_many_days_is_not_told_back(sql):
    number, said = NOT_ADDED[sql]
    assert counted(defined("Measure of the works", said), made(sql)) == pytest.approx(number)


ADDED = {
    "SUM(levels.litres) / COUNT(DISTINCT levels.tank_id)": "The litres in the tanks a tank.",
    "SUM(levels.litres) + SUM(pours.poured)": "The litres in the tanks and those poured in.",
    "SUM(pours.poured) + SUM(levels.litres)": "The litres in the tanks and those poured in.",
    "SUM(pours.poured) / SUM(levels.litres)": "The litres poured in to those in the tanks.",
    "SUM(levels.litres) / COUNT(pours.*)": "The litres in the tanks for each pouring.",
    "COUNT(DISTINCT levels.tank_id) * SUM(levels.litres)": "The tanks times their litres.",
    "SUM(levels.litres) / COUNT(levels.*) * COUNT(DISTINCT levels.read_on)": "Litres by day.",
    "COUNT(DISTINCT levels.read_on) * SUM(levels.litres)": "The days times the litres.",
    "SUM(levels.room - levels.litres)": "The litres that are still free in the tanks.",
    "SUM(CASE WHEN levels.state = 'L' THEN levels.litres ELSE 0 END)": "Litres in leaking tanks.",
    "SUM(CASE WHEN levels.state = 'L' THEN 2 ELSE levels.litres END)": "Litres, 2 where leaking.",
    "SUM(tanks.weight + levels.litres)": "The weight of the tanks with the litres in them.",
    "AVG(EACH(levels.tank_id, SUM(levels.litres)))": "The average of the litres of each tank.",
    "SUM(EACH(levels.tank_id, SUM(levels.litres)))": "The litres of each tank, added up.",
}


@pytest.mark.parametrize("sql", ADDED)
def test_what_grows_with_the_days_is_told_back_however_it_is_made(sql):
    word = defined("Measure of the works", ADDED[sql])
    [said] = told(word, made(sql))
    assert "over every levels.read_on" in said
    assert told(word, made(sql, days_added=ADDED[sql])) == []


def test_every_state_added_up_is_named():
    [said] = told(water("Its room is added to them."), made("SUM(levels.litres + levels.room)"))
    assert "adds up levels.litres, levels.room over every levels.read_on" in said


def test_what_things_are_kept_by_adds_no_days_up():
    wet = defined("Wet tank", "A tank with more than 30 litres in it.")
    kept = {"kind": "condition", "condition": "EACH(levels.tank_id, SUM(levels.litres)) > 30"}
    assert told(wet, kept)
    most = {"kind": "condition", "condition": "EACH(levels.tank_id, MAX(levels.litres)) > 30"}
    assert told(wet, most) == []
    # A day is no thing that rows are gathered by: that alone is told, and nothing of its total.
    day = defined("Wet day", "A day with more than 30 litres in the tanks.")
    of_a_day = {"kind": "condition", "condition": "EACH(levels.read_on, SUM(levels.litres)) > 30"}
    assert [f.code for f in read_as(day, of_a_day)] == ["thing_unknown"]


def test_the_one_row_of_each_thing_is_of_one_day_and_that_of_each_day_is_not():
    newest = "Of the readings of a tank the newest one counts."
    row = {"quote": newest, "each": ["levels.tank_id"], "order": ["levels.read_on DESC"]}
    assert counted(water(newest), made(TOTAL, one_row=row)) == 12 + 7
    last = "Of the looks at a tank on one day the last one counts."
    row = {
        "quote": last,
        "each": ["looks.tank_id", "looks.read_on"],
        "order": ["looks.looked_at DESC"],
    }
    total = "SUM(looks.litres)"
    assert told(water(last), made(total, one_row=row))
    said = f"{last} {DAILY['en']}"
    assert counted(water(said), made(total, one_row=row, days_added=DAILY["en"])) == 2 + 3
    # The one row told of another table's rows picks none of these.
    poured = "Of the pourings into a tank on one day the last one counts."
    row = {"quote": poured, "each": ["pours.tank_id", "pours.poured_on"], "order": []}
    both = made("SUM(levels.litres) + SUM(pours.poured)", one_row=row)
    assert told(water(poured), both)


@pytest.mark.parametrize("character", [None, "current_state", "event"])
def test_a_table_that_holds_no_state_of_each_day_is_added_up(character):
    other = day_by_day(
        LEVELS, label="Levels", key_columns=["tank_id", "read_on"], time_character=character
    )
    view = WORKS.model_copy(
        update={"tables": [other, *(t for t in WORKS.tables if t.id != LEVELS)]}
    )
    assert days_of(other) == frozenset()
    assert counted(water(), made(TOTAL), view) == 51


def test_a_dated_partition_is_the_day_of_its_rows():
    kept = table(
        LEVELS,
        [
            column("tank_id", "string", "identifier"),
            column("litres", "bigint", "measure", label="Litres"),
            column("filled_on", "date", "time", label="Day it was filled"),
            column("dt", "string", "time", partition_key=True, label="Date"),
        ],
        role="snapshot",
        grain_columns=["tank_id"],
        time_character="periodic",
        temporal_partition_keys=["dt"],
        latest_partition={"dt": "20310506"},
        key_columns=["tank_id", "dt"],
        key_verified=True,
        label="Levels",
    )
    view = WORKS.model_copy(update={"tables": [kept, *(t for t in WORKS.tables if t.id != LEVELS)]})
    assert days_of(kept) == {"dt"}
    [said] = told(water(), made(TOTAL), view)
    assert "over every levels.dt" in said
    word = water("It is read on 20310505.")
    assert told(word, made(f"{TOTAL} FILTER (WHERE levels.dt = '20310505')"), view) == []
    word = water("It is read on 5 May 2031.")
    assert told(word, made(f"{TOTAL} FILTER (WHERE levels.filled_on = '2031-05-05')"), view)


# What a shop sold and took back, a row of each shop for each day, as the source says of it.
SHOPS = "town.daily"
SALES = {
    "en": (
        ("Net sales", "Net sales are what was sold less what was taken back."),
        ("Sold", "What the shop sold on that day, in coins."),
        ("Taken back", "What the shop took back on that day, in coins."),
    ),
    "ko": (
        ("순매출", "순매출은 판매액에서 반품액을 뺀 것이다."),
        ("판매액", "그날 하루 동안 가게가 판 금액."),
        ("반품액", "그날 하루 동안 가게가 돌려받은 금액."),
    ),
    "ja": (
        ("純売上", "純売上は販売額から返品額を引いたものである。"),
        ("販売額", "その日一日に店が売った金額。"),
        ("返品額", "その日一日に店が返品を受けた金額。"),
    ),
}
SOLD = [("n", FOURTH, 9, 1), ("n", FIFTH, 7, 2), ("s", FIFTH, 4, 0)]
NET = "SUM(daily.sold - daily.taken_back)"


def town(language: str, **said: str) -> KnowledgeSnapshot:
    """The shops' days in a language; `said`: what else is known of the column `sold`."""
    _, sold, back = SALES[language]
    numbers = [
        column("sold", "bigint", "measure", label=sold[0], source_description=sold[1]),
        column("taken_back", "bigint", "measure", label=back[0], source_description=back[1]),
    ]
    numbers[0] = numbers[0].model_copy(update=said)
    days = table(
        SHOPS,
        [
            column("shop_id", "string", "identifier"),
            column("sold_on", "date", "time", label="Day"),
            *numbers,
        ],
        role="snapshot",
        grain_columns=["sold_on", "shop_id"],
        time_character="periodic",
        key_columns=["shop_id", "sold_on"],
        key_verified=True,
        label="Shops by day",
    )
    return snapshot([days])


def sales(language: str) -> DocumentDefinition:
    return defined(*SALES[language][0])


@EACH_LANGUAGE
def test_what_came_about_on_each_day_is_added_up_as_its_column_says(language):
    view, word = town(language), sales(language)
    said = SALES[language][1][1]
    # Told once, and held as the source's own words of one of its two columns say.
    total, quoted = made(NET), made(NET, days_added=said)
    [adds] = told(word, total, view)
    assert "adds up daily.sold, daily.taken_back over every daily.sold_on" in adds
    writes = Writes(total, quoted, quoted)
    found = dc.read(writes, "m", view, word, [word], "the catalog")
    assert found.held is not None and writes.records == []
    [measures] = run(view, dc.alone(HeldDefinition.model_validate(found.held)), {SHOPS: SOLD})
    assert measures[-1] == 9 - 1 + 7 - 2 + 4
    # The words are the catalog's: whoever reviews it is shown which column's.
    assert found.grounds == [f"daily.sold: {said}"]


@EACH_LANGUAGE
def test_a_reading_that_quotes_them_at_once_is_told_nothing(language):
    for view, word, quote in (
        (town(language), sales(language), SALES[language][2][1]),
        (WORKS, water(DAILY[language], language=language), DAILY[language]),
    ):
        quoted = made(NET if word.word == SALES[language][0][0] else TOTAL, days_added=quote)
        writes = Writes(quoted, quoted)
        found = dc.read(writes, "m", view, word, [word], "the catalog")
        assert found.held is not None and writes.records == []
        assert bool(found.grounds) is (view is not WORKS)


@EACH_LANGUAGE
def test_a_stock_nothing_is_quoted_of_is_not_held(language):
    word = water(language=language)
    writes = Writes(*[made(TOTAL)] * 4)
    found = dc.read(writes, "m", WORKS, word, [word], "the catalog")
    assert (found.held, found.why) == (None, "days_added")


def test_only_the_words_shown_of_a_column_it_adds_up_are_its_own():
    label = "Takings of the day"
    word, view = sales("en"), town("en", label=label, description="Sales of one day.")
    (_, source), (_, back) = SALES["en"][1:]
    alone = "SUM(daily.sold)"
    # Its label and what its source says; what the analysis says of it is not shown.
    assert told(word, made(alone, days_added=label), view) == []
    found = read_as(word, made(alone, days_added=f"  {source} "), view)
    assert isinstance(found, ReadCalculation) and found.grounds == [f"daily.sold: {source}"]
    # The document's own where it says the same.
    said = defined("Net sales", f"{word.meaning} {source}")
    found = read_as(said, made(alone, days_added=source), view)
    assert isinstance(found, ReadCalculation) and found.held and found.grounds == []
    assert len(told(word, made(alone, days_added="Sales of one day."), view)) == 2
    shown = view.model_copy(update={"source_context": {view.tables[0].source_id: "v1"}})
    assert told(word, made(alone, days_added="Sales of one day."), shown) == []
    # Another column's are another number's, unless the total is made of both.
    assert len(told(word, made(alone, days_added=back), view)) == 2
    assert told(word, made(NET, days_added=back), view) == []
    # Nor do those of a column of another table tell of a day: its row is the same on each.
    load = defined("Load", "What the tanks come to with the litres in them.")
    both = "SUM(tanks.weight + levels.litres)"
    [adds, _] = told(load, made(both, days_added="Weight"))
    assert "levels.litres, tanks.weight" in adds


def test_a_reading_told_so_once_holds_with_the_clause_and_not_without():
    word = water(DAILY["en"])
    total, quoted = made(TOTAL), made(TOTAL, days_added=DAILY["en"])
    found = dc.read(Writes(total, quoted, quoted), "m", WORKS, word, [word], "the catalog")
    assert found.held is not None and found.grounds == []
    found = dc.read(Writes(total, total, total, total), "m", WORKS, word, [word], "the catalog")
    assert (found.held, found.why) == (None, "days_added")
    # What the words leave open is asked, once it is told.
    lack = {"name": "the day of the litres", "why": "operation", "asks": "Of which day are they?"}
    asks = {"kind": "none", "missing": [lack]}
    found = dc.read(Writes(total, asks), "m", WORKS, water(), [water()], "the catalog")
    assert (found.held, found.why) == (None, "open")
    assert [x.asks for x in found.lacks] == ["Of which day are they?"]
