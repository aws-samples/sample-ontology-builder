"""What says that a definition is computed (core.query.document_calculation): the clause that
tells how its number is made, or which rows it means, is quoted and is in the words. A thing, a
piece of work or another figure said in passing has none, in whatever language it is written.
Synthetic tables and definitions; the models are fakes."""

import json
import re

import pytest
from figure_sql import as_written
from test_calculation_reading import PLANT, READ_STRAIN, STRAIN, Writes, definition, figure
from test_calculation_rules import HOTEL, over, quoted, uses, where
from test_query_semantics import column, run, snapshot, table

from core.documents.definition_rules import Rule
from core.knowledge.document_definitions import ReadCalculation
from core.query import document_calculation as dc
from core.query.held import HeldDefinition

HOT = definition("Hot check", "A check is hot where its heat is over 80.")
OVER = {"kind": "condition", "condition": "checks.heat > 80"}
EVERY = {"kind": "measures", "measures": [{"label": "Checks", "sql": "COUNT(checks.*)"}]}


def codes_of(found) -> list[str]:
    return [] if isinstance(found, ReadCalculation) and found.held else [f.code for f in found]


def read_as(d, wrote, *rules, view=PLANT, named=()):
    return dc.held_to_words(view, d, named, wrote, rules)


# A piece of work, a thing, and a figure told only so that it is not taken for this one.
NONE = {
    "work": {
        "en": ("Oiling", "Oiling is going round the machines at night with a can of oil."),
        "ko": ("기름칠", "기름칠은 밤마다 기계를 돌며 기름을 바르는 일입니다."),
        "ja": ("給油", "給油とは、夜ごとに機械を回って油をさす仕事のことです。"),
    },
    "another": {
        "en": ("Turning", "What the fitters call turning is how hard a belt runs, not its strain."),
        "ko": ("돌림", "기사들이 말하는 돌림은 벨트가 얼마나 세게 도는지이고 부하와는 다릅니다."),
        "ja": ("回り", "整備士の言う回りはベルトの勢いのことで、負荷とは別です。"),
    },
}


@pytest.mark.parametrize("language", ["en", "ko", "ja"])
@pytest.mark.parametrize("what", NONE)
def test_words_that_say_no_calculation_hold_none(what, language):
    word, said = NONE[what][language]
    d = definition(word, said)
    assert codes_of(read_as(d, EVERY)) == ["how_unsaid"]
    assert codes_of(read_as(d, EVERY | {"says_how": word})) == ["how_unsaid"]
    aside = {"left_out": [{"quote": said, "why": "note"}]}
    assert codes_of(read_as(d, EVERY | aside | {"says_how": said[:12]})) == ["how_left_out"]
    assert codes_of(read_as(d, EVERY | {"says_how": "the number of checks"})) == ["how_misquoted"]


def test_it_is_told_once_and_what_is_then_said_to_be_open_is_asked():
    word, said = NONE["work"]["en"]
    lack = {"name": word, "why": "other", "asks": "What is counted of the oiling?"}
    none = {"kind": "none", "missing": [lack]}
    # Written as a model does: the fakes of other tests quote the words for theirs.
    model = Writes()
    model.records = [EVERY | {"says_how": None}, none]
    found = dc.read(model, "m", PLANT, definition(word, said), [], "the catalog")
    assert (found.held, found.why) == (None, "open")
    assert [x.asks for x in found.lacks] == ["What is counted of the oiling?"]
    [told] = model.asked[1][2]["content"]
    assert "says_how" in told["toolResult"]["content"][0]["text"]


@pytest.mark.parametrize(
    "clause",
    [
        "A check is hot where its heat is over 80.",
        "its heat is over 80",
        "Its  heat is OVER \u201c80\u201d",
        "A check is hot ... over 80",
        "A check is hot \u2026 is over 80.",
    ],
)
def test_a_clause_is_the_words_whatever_marks_and_spaces_it_is_copied_with(clause):
    assert codes_of(read_as(HOT, OVER | {"says_how": clause})) == []


@pytest.mark.parametrize(
    "clause", ["its heat was over 80", "A check is cold ... over 80", "...", ""]
)
def test_a_clause_no_words_write_is_none(clause):
    code = "how_misquoted" if any(map(str.isalpha, clause)) else "how_unsaid"
    assert codes_of(read_as(HOT, OVER | {"says_how": clause})) == [code]


def test_a_rule_says_it_where_it_is_carried_out():
    hot = definition("Hot check", "What the round looks at first.")
    rule = Rule("A check whose heat is over 80 is hot.")
    wrote = OVER | {"says_how": rule.says}
    assert codes_of(read_as(hot, wrote | {"rules": uses("computed")}, rule)) == []
    found = read_as(hot, wrote | {"rules": uses("unchanged")}, rule)
    assert "how_misquoted" in codes_of(found)
    # Another definition its words name says it as well.
    named = definition("Hot", "Hot is a heat over 80.")
    assert codes_of(read_as(hot, OVER | {"says_how": named.meaning}, named=[named])) == []


def test_a_formula_and_the_names_of_classes_say_it_themselves():
    d = definition("Strain", "How worn a machine is.", formula="Strain = heat + 0.5 noise")
    assert (
        codes_of(read_as(d, {"kind": "figure", "figure": "checks.heat + 0.5 * checks.noise"})) == []
    )
    bands = [
        {"name": "low", "condition": "checks.heat < 3"},
        {"name": "high", "condition": "checks.heat >= 3"},
    ]
    named = definition("Heat", "Heat below 3 is low, 3 and more is high.")
    assert codes_of(read_as(named, {"kind": "classes", "classes": bands})) == []
    # Said by nothing, a figure is held to it as well.
    bare = figure(READ_STRAIN, left_out=[{"quote": "Above 40 is worn.", "why": "note"}])
    assert codes_of(read_as(STRAIN, as_written(bare))) == ["how_unsaid"]


def test_a_word_the_catalog_calls_a_code_says_which_rows_it_means():
    off = definition("called off", "The guest never came.")
    said = as_written({"kind": "measures", "measures": [over("count", "n", where("=", "X"))]}) | {
        "codes": [quoted("X", "called off")],
        "says_how": "Called off",
    }
    named = definition("Stay states", "Called off is a state of a stay.")
    assert codes_of(read_as(off, said, view=HOTEL, named=[named])) == []
    # Of a calculation that reads no such code, the word alone says nothing.
    other = as_written({"kind": "measures", "measures": [over("count", "n")]})
    found = read_as(off, other | {"says_how": "Called off"}, view=HOTEL, named=[named])
    assert codes_of(found) == ["how_unsaid"]


# ---- a column by itself ------------------------------------------------------------------


HIVES = table(
    "yard.hives",
    [
        column("hive_id", "string", "identifier"),
        column("moved_on", "date", "attribute"),
        column("queen_mark", "string", "attribute"),
        column("tasted_on", "date", "attribute"),
        column("taster", "string", "attribute"),
        column("note", "string", "attribute"),
        column("lid_no", "string", "attribute"),
        column("honey_on", "date", "attribute"),
    ],
    key_columns=["hive_id"],
)
YARD = snapshot([HIVES], [])
# Which hives are meant: those of which something is recorded.
ROWS = {
    "moved": {
        "en": ("Moved hive", "A moved hive is one with a moving day written down."),
        "ko": ("옮긴 벌통", "옮긴 벌통은 옮긴 날이 적혀 있는 벌통이다."),
        "ja": ("移した巣箱", "移した巣箱とは、移した日が記録されている巣箱をいう。"),
    },
    "queen": {
        "en": ("Marked queen", "A hive has a marked queen where the colour of her mark is noted."),
        "ko": (
            "표시한 여왕벌",
            "여왕벌의 표시 색이 기록된 벌통을 표시한 여왕벌이 있는 벌통으로 본다.",
        ),
        "ja": ("印付きの女王", "女王の印の色が書かれている巣箱を、印付きの女王がいる巣箱とする。"),
    },
    "tasted": {
        "en": ("Tasted hive", "Tasted means both the tasting day and the taster are filled in."),
        "ko": ("맛본 벌통", "맛본 날과 맛본 사람이 모두 채워진 벌통이 맛본 벌통이다."),
        "ja": ("味見済み", "味見の日と味見をした人の両方が記入された巣箱が味見済みである。"),
    },
}
# What a value is, what it is called or what it is for: no hives are meant by it.
VALUES = {
    "note": {
        "en": ("Hive note", "The hive note is what the keeper writes down about a hive."),
        "ko": ("벌통 메모", "벌통 메모는 돌보는 사람이 벌통마다 적어 두는 말이다."),
        "ja": ("巣箱メモ", "巣箱メモとは、世話をする人が巣箱について書いておく言葉である。"),
    },
    "lid": {
        "en": ("Lid number", "The lid number is painted on the lid and is called out on a round."),
        "ko": ("뚜껑 번호", "뚜껑 번호는 뚜껑에 칠해 두고 돌 때 부르는 번호이다."),
        "ja": ("ふた番号", "ふた番号は、ふたに塗ってあり、見回りのときに呼ぶ番号のことである。"),
    },
    "honey": {
        "en": ("Honey day", "The honey day is the day on which the honey is taken out."),
        "ko": ("꿀 뜨는 날", "꿀 뜨는 날은 벌통에서 꿀을 떠내는 날을 말한다."),
        "ja": ("採蜜日", "採蜜日とは、巣箱から蜜を取り出す日のことをいう。"),
    },
}
FILLED = {
    "moved": "hives.moved_on IS NOT NULL",
    "queen": "hives.queen_mark IS NOT NULL AND hives.queen_mark <> ''",
    "tasted": "hives.tasted_on IS NOT NULL AND hives.taster IS NOT NULL",
    "note": "hives.note IS NOT NULL",
    "lid": "NOT (hives.lid_no IS NULL)",
    "honey": "hives.honey_on IS NOT NULL",
}


def filled(what: str, said: str, says: str | None) -> dict:
    wrote = {"kind": "condition", "condition": FILLED[what], "says_how": said}
    return wrote | ({"filled": says} if says else {})


@pytest.mark.parametrize("language", ["en", "ko", "ja"])
@pytest.mark.parametrize("what", ROWS)
def test_rows_the_words_tell_by_what_is_recorded_of_them_are_held(what, language):
    word, said = ROWS[what][language]
    d = definition(word, said)
    told = filled(what, said, "which_rows")
    assert codes_of(read_as(d, told, view=YARD)) == []
    # Unsaid, code does not take it for granted: it is told, and the reading says it.
    assert codes_of(read_as(d, filled(what, said, None), view=YARD)) == ["filled_unsaid"]
    model = Writes()
    model.records = [filled(what, said, None), told, told]
    found = dc.read(model, "m", YARD, d, [], "the catalog")
    kept = HeldDefinition.model_validate(found.held)
    rows = {
        "yard.hives": [
            ("h1", "2026-04-02", "blue", "2026-05-01", "Ann", "calm", "7", "2026-07-01"),
            ("h2", None, None, "2026-05-02", None, "cross", "8", None),
        ]
    }
    assert run(YARD, dc.alone(kept), rows) == [(1,)]


@pytest.mark.parametrize("language", ["en", "ko", "ja"])
@pytest.mark.parametrize("what", VALUES)
def test_what_a_value_is_means_no_rows_though_it_is_recorded_of_some(what, language):
    word, said = VALUES[what][language]
    d = definition(word, said)
    assert codes_of(read_as(d, filled(what, said, "what_it_is"), view=YARD)) == ["only_filled"]
    assert codes_of(read_as(d, filled(what, said, None), view=YARD)) == ["filled_unsaid"]
    none = {"kind": "none", "missing": [{"name": word, "why": "other", "asks": f"{word}?"}]}
    model = Writes()
    model.records = [filled(what, said, "what_it_is"), none]
    found = dc.read(model, "m", YARD, d, [], "the catalog")
    assert (found.held, found.why, [x.asks for x in found.lacks]) == (None, "open", [f"{word}?"])


def test_rows_told_by_what_is_recorded_are_held_where_every_reading_says_they_are():
    word, said = ROWS["moved"]["en"]
    d = definition(word, said)
    rows, value = (filled("moved", said, x) for x in ("which_rows", "what_it_is"))
    none = {"kind": "none", "missing": [{"name": word, "why": "other", "asks": "Which?"}]}

    def read(*records: dict):
        model = Writes()
        model.records = list(records)
        found = dc.read(model, "m", YARD, d, [], "the catalog")
        return bool(found.held), found.why, len(model.records)

    assert read(rows, rows) == (True, "", 0)
    # One that finds no rows meant is not outvoted by a third, whichever way it says so.
    assert read(rows, none, rows) == (False, "open", 1)
    assert read(rows, value, none, rows) == (False, "open", 1)
    assert read(rows, value, value, rows) == (False, "only_filled", 1)
    # Nor does it say otherwise for having been told.
    assert read(value, rows, rows) == (False, "only_filled", 1)
    # What it writes in place of it is read as any other is.
    other = {"kind": "condition", "condition": "hives.moved_on IS NULL", "says_how": said}
    assert read(value, other, other) == (True, "", 0)


@pytest.mark.parametrize(
    ("condition", "alone"),
    [
        ("checks.machine_id IS NOT NULL", True),
        ("checks.machine_id IS NOT NULL OR checks.noise IS NOT NULL", True),
        ("NOT (checks.machine_id IS NULL OR checks.machine_id = '')", True),
        ("checks.machine_id IS NULL", False),
        ("NOT (checks.machine_id IS NOT NULL)", False),
        ("checks.machine_id <> 'm1'", False),
        ("checks.machine_id IS NOT NULL AND checks.heat > 80", False),
        ("checks.machine_id IS NOT NULL AND checks.noise > checks.heat", False),
        ("checks.heat > 80", False),
    ],
)
def test_only_what_says_no_more_than_that_a_column_is_filled_is_asked_of(condition, alone):
    said = "What the fitters check on machine m1: its heat over 80, or nothing yet."
    wrote = {"kind": "condition", "condition": condition, "says_how": "What the fitters check"}
    wrote["left_out"] = [{"quote": "its heat over 80", "why": "note"}] * ("80" not in condition)
    found = codes_of(read_as(definition("Round", said), wrote))
    assert found == (["filled_unsaid"] if alone else [])


def test_a_number_of_each_thing_held_to_a_limit_is_no_filled_column():
    d = definition("Tried machine", "A machine checked at least once.")
    wrote = {
        "kind": "condition",
        "condition": "machines.machine_id IS NOT NULL "
        "AND EACH(checks.machine_id, COUNT(checks.*)) >= 1",
        "says_how": "checked at least once",
    }
    assert "filled_unsaid" not in codes_of(read_as(d, wrote))


@pytest.mark.parametrize(
    ("then", "alone"),
    [
        ("checks.noise END", True),
        ("checks.noise WHEN checks.heat > 90 THEN checks.noise END", True),
        ("checks.noise WHEN checks.heat > 90 THEN checks.heat END", False),
        ("checks.noise ELSE checks.heat END", False),
        ("checks.noise + checks.heat END", False),
        ("80 END", False),
    ],
)
def test_one_column_of_the_rows_a_rule_leaves_in_is_that_column_alone(then, alone):
    sql = f"CASE WHEN checks.heat > 80 THEN {then}"
    said = "The noise is what the fitter hears at a heat over 80, and what is heard over 90."
    wrote = {"kind": "figure", "figure": sql, "says_how": "what the fitter hears"}
    if "90" not in sql:
        wrote["left_out"] = [{"quote": "what is heard over 90", "why": "note"}]
    assert codes_of(read_as(definition("Noise", said), wrote)) == (["column"] if alone else [])
    # A figure of a document is one, whatever it reads.
    metric = definition("Noise", said, kind="metric")
    assert codes_of(read_as(metric, wrote)) == []


# ---- numbers written in letters ----------------------------------------------------------

LETTERS = {
    "en": ("A check is hot where its heat is over twelve.", "twelve"),
    "ko": ("열이 열두 도를 넘는 점검이 뜨거운 점검이다.", "열두"),
    "ja": ("熱が十二度を超える点検を熱い点検という。", "十二"),
}


def over_n(said: str, n: float, *numbers: tuple[str, float]) -> dict:
    told = [{"words": letters, "value": value} for letters, value in numbers]
    return {
        "kind": "condition",
        "condition": f"checks.heat > {n}",
        "says_how": said,
        "numbers": told,
    }


@pytest.mark.parametrize("language", LETTERS)
def test_a_number_written_in_letters_is_told_with_them(language):
    said, letters = LETTERS[language]
    d = definition("Hot check", said)
    assert codes_of(read_as(d, over_n(said, 12))) == ["number_invented"]
    found = read_as(d, over_n(said, 12, (letters, 12)))
    assert found.held and found.in_letters == {letters: 12}
    # What it comes to is what is written, and only of the letters the words write.
    for n, told in ((12, (letters, 13)), (13, (letters, 12)), (12, ("fifteen", 12))):
        assert codes_of(read_as(d, over_n(said, n, told))) == ["number_invented"]
    # Two numbers of the same letters are none of either.
    twice = over_n(said, 12, (letters, 12), (letters.upper(), 13))
    assert codes_of(read_as(d, twice)) == ["number_invented"]


def test_digits_and_a_part_of_a_word_are_no_letters_of_a_number():
    said = "A check is hot where its heat is over 80, and hottest over fourteen hundred."
    d = definition("Hot check", said)
    for letters in ("80", "four", "teen"):
        found = codes_of(read_as(d, over_n("its heat is over 80", 12, (letters, 12))))
        assert "number_invented" in found


@pytest.mark.parametrize(
    ("said", "letters", "stand"),
    [
        ("over twelve degrees", "twelve", True),
        ("over Twelve, or", "twelve", True),
        ("a twelve-degree limit", "twelve", True),
        ("over one\nhundred and five", "one hundred and five", True),
        ("over twenty-five", "five", False),
        ("over fourteen", "four", False),
        ("the weight of it", "eight", False),
        ("over 5 or five5", "five", False),
        ("五分以内に着く", "五", True),
        ("ランクB五点以上", "五", True),
        ("上限はtwelve度", "twelve", True),
        ("その三パーセントを足す", "三パーセント", True),
        ("十五分以内", "五", False),
        ("五十分以内", "五", False),
        ("세시간 안에", "세", True),
        ("약 오퍼센트를 더한다", "오퍼센트", True),
        ("마흔다섯 건", "다섯", False),
    ],
)
def test_letters_are_a_word_of_the_words_and_no_part_of_one(said, letters, stand):
    assert dc._stands(letters, said) is stand


UNITS = {
    "en": ("The hum of a machine is kept in hertz, and its load is told in kilohertz.", "kilo"),
    "ko": ("기계의 소리는 헤르츠로 적고, 부하는 킬로헤르츠로 말한다.", "킬로"),
    "ja": ("機械の音はヘルツで記録し、負荷はキロヘルツで表す。", "キロ"),
}


@pytest.mark.parametrize("language", UNITS)
def test_how_many_of_one_unit_another_is_is_said_by_its_name(language):
    said, letters = UNITS[language]
    d = definition("Load", said, kind="metric")
    wrote = {"kind": "figure", "figure": "checks.noise / 1000", "says_how": said}
    assert codes_of(read_as(d, wrote)) == ["number_invented"]
    found = read_as(d, wrote | {"numbers": [{"words": letters, "value": 1000}]})
    assert found.held and found.in_letters == {letters: 1000}


@pytest.mark.parametrize(
    ("said", "letters", "n", "stand"),
    [
        ("kept in hertz, told in Kilohertz", "kilo", 1000, True),
        ("told in kilohertz, kept in Hertz", "kilo", 1000, True),
        ("kept in g and told in kg", "k", 1000, True),
        ("kept in metres and told in centimetres", "centi", 0.01, True),
        # The words say no unit it could be so many of.
        ("told in kilohertz", "kilo", 1000, False),
        ("kept in megahertz, told in kilohertz", "kilo", 1000, False),
        # No unit is another two, four or twelve times over by its name.
        ("a teen is over fourteen", "four", 4, False),
        ("some lets of twelve, and twelvelets", "twelvelets", 12, True),
        ("lets of twelvelets", "twelve", 12, False),
    ],
)
def test_letters_joined_to_a_unit_stand_where_the_words_say_the_unit_too(said, letters, n, stand):
    d = definition("Load", said)
    [told] = [dc.NumberSaid(words=letters, value=n)]
    reading = dc.Reading(dc.Record(kind="none", numbers=[told]), None, None, None)
    assert bool(dc._spelled(reading, d.meaning)) is stand


# A number of each row that only some rows have, as each language says it; that the others have 0;
# and the letters that say it is.
OF_SOME = {
    "en": ("The din of a check hotter than 10 is twice (2) its noise.", "Else it is 0."),
    "ko": ("열이 10을 넘는 점검의 소란은 소음의 2배이다.", "그 밖의 점검은 0이다."),
    "ja": ("熱が10を超える点検の喧騒は、騒音の2倍である。", "ほかの点検は0とする。"),
}


@pytest.mark.parametrize("language", OF_SOME)
def test_a_row_the_words_give_no_number_has_none_where_a_reading_writes_0(language):
    """It adds up to the same, and an average of it was one of the rows it says nothing of."""
    said, none = OF_SOME[language]
    of_those = "CASE WHEN checks.heat > 10 THEN 2 * checks.noise"
    rows = {"plant.checks": [("c1", "m1", 30, 10), ("c2", "m1", 50, 20), ("c3", "m1", 5, 9)]}

    def read(words: str, sql: str, *numbers: dict):
        wrote = {"kind": "figure", "figure": sql, "says_how": said, "numbers": [*numbers]}
        return read_as(definition("Din", words, kind="metric"), wrote)

    def average(found) -> float:
        kept = HeldDefinition.model_validate(found.held)
        [(value,)] = run(PLANT, dc.alone(kept), rows)
        return value

    assert average(read(said, f"{of_those} END")) == 30
    assert average(read(said, f"{of_those} ELSE 0 END")) == 30
    # Theirs is the 0 that they write, in digits or in letters.
    assert average(read(f"{said} {none}", f"{of_those} ELSE 0 END")) == 20
    nil = {"words": "nil", "value": 0}
    assert average(read(f"{said} (nil)", f"{of_those} ELSE 0 END", nil)) == 20
    assert average(read(said, f"{of_those} ELSE 0 END", nil)) == 30


@pytest.mark.parametrize(
    ("sql", "stays"),
    [
        # Whether something is so is 1 or 0, and an addend a row does not have is 0 of the sum.
        ("CASE WHEN checks.heat > 10 THEN 1 ELSE 0 END", True),
        ("checks.noise + CASE WHEN checks.heat > 10 THEN checks.noise ELSE 0 END", True),
        # What a missing number is taken for, and one that is never below 0.
        ("COALESCE(checks.noise, 0)", True),
        ("COALESCE(checks.noise / checks.heat, 0)", True),
        ("CASE WHEN checks.noise > checks.heat THEN checks.noise - checks.heat ELSE 0 END", True),
        ("CASE WHEN checks.heat > 10 THEN checks.noise ELSE 0 END", False),
    ],
)
def test_a_0_that_is_a_part_of_the_number_stays(sql, stays):
    said = "The load is told by the noise of a check, its heat over 10 or not."
    d = definition("Load", said, kind="metric")
    aside = [] if "10" in sql else [{"quote": "its heat over 10 or not", "why": "note"}]
    wrote = {"kind": "figure", "figure": sql, "says_how": "the noise of a check"}
    found = read_as(d, wrote | {"left_out": aside})
    assert ("'number': 0.0" in str(found.held["figure"])) is stays


# A limit told in another unit than its column is kept in, the letters of that unit right after
# the number or a space on: how many of the column's one is, and what the limit is in those.
OTHER_UNITS = {
    "en": ("A check is loud where it hums at 20kHz or more.", "kHz", 1000, 20000),
    "en, apart": ("A loud check hums at 20 kilohertz or more.", "kilohertz", 1000, 20000),
    "ko": ("20킬로헤르츠 이상으로 울린 점검은 시끄러운 점검이다.", "킬로헤르츠", 1000, 20000),
    "ja": ("20キロヘルツ以上で鳴った点検をうるさい点検という。", "キロヘルツ", 1000, 20000),
    "en, hours": ("A check is loud where it hums for 1.5 hours or more.", "hours", 60, 90),
    "ko, hours": ("1.5시간 이상 울린 점검은 시끄러운 점검이다.", "시간", 60, 90),
    "ja, hours": ("1.5時間以上鳴った点検をうるさい点検という。", "時間", 60, 90),
    "en, a part": ("A check is loud where it hums for 90min or more.", "min", 1 / 60, 1.5),
}  # fmt: skip


@pytest.mark.parametrize("told", OTHER_UNITS)
def test_a_limit_in_another_unit_is_written_in_the_column_s(told):
    said, letters, many, limit = OTHER_UNITS[told]
    d, of = definition("Loud check", said), {"words": letters, "value": many}

    def read(sql: str, *numbers: dict):
        wrote = {"kind": "condition", "condition": f"checks.noise >= {sql}", "says_how": said}
        return read_as(d, wrote | {"numbers": [*numbers]})

    [number] = re.findall(r"[\d.]*\d", said)
    worked_out, as_said = read(limit, of), read(f"{number} * {many}", of)
    assert worked_out.held and worked_out.in_letters == as_said.in_letters == {letters: many}
    assert dc.alike(PLANT, *(HeldDefinition.model_validate(r.held) for r in (worked_out, as_said)))
    # Told by nothing, as another many, or of letters the words do not write, it is no number of
    # theirs.
    for numbers in ([], [of | {"value": many * 2}], [of | {"words": letters[:-1] + "x"}]):
        assert "number_invented" in codes_of(read(limit, *numbers))


def test_the_letters_of_a_unit_are_those_after_the_number():
    said = "A check is loud where it hums 20 times. How loud is told in kHz."
    wrote = {"kind": "condition", "condition": "checks.noise >= 20000", "says_how": said[:39]}
    found = read_as(definition("Loud check", said), wrote | {"numbers": [KILO]})
    assert codes_of(found) == ["number_invented", "number_unused"]


KILO = {"words": "kHz", "value": 1000}


def plant(unit: str | None):
    checks = next(t for t in PLANT.tables if t.id == "plant.checks")
    kept = [c.model_copy(update={"unit": unit}) if c.name == "noise" else c for c in checks.columns]
    others = [t for t in PLANT.tables if t.id != "plant.checks"]
    return PLANT.model_copy(
        update={"tables": [*others, checks.model_copy(update={"columns": kept})]}
    )


@pytest.mark.parametrize(("unit", "held"), [("Hz", True), ("dB", False), (None, False)])
def test_how_many_of_a_unit_another_is_stands_by_the_unit_the_catalog_keeps(unit, held):
    """The `k` of 20kHz is said to be a thousand where the column is of Hz."""
    said = "A check is loud where it hums at 20kHz or more."
    wrote = {"kind": "condition", "condition": "checks.noise >= 20 * 1000", "says_how": said}
    k = {"words": "k", "value": 1000}
    found = read_as(definition("Loud check", said), wrote | {"numbers": [k]}, view=plant(unit))
    assert bool(codes_of(found)) is not held


@pytest.mark.parametrize(
    ("said", "unit", "limit", "codes"),
    [
        ("A check is loud where its noise is 80% or more.", "%", 80, []),
        ("A check is loud where its noise is 80% or more.", "%", 0.8, ["off_its_unit"]),
        ("소음이 80% 이상인 점검은 시끄러운 점검이다.", "%", 0.8, ["off_its_unit"]),
        ("소음이 80퍼센트 이상인 점검은 시끄러운 점검이다.", "퍼센트", 0.8, ["off_its_unit"]),
        ("騒音が80%以上の点検をうるさい点検という。", "\uff05", 0.8, ["off_its_unit"]),
        ("騒音が80パーセント以上の点検をうるさい点検という。", "パーセント", 80, []),
        # Of a column of no unit, or of another, it is the part that it is.
        ("A check is loud where its noise is 80% or more.", None, 0.8, []),
        ("A check is loud where its noise is 80% or more.", "ratio", 0.8, []),
        # As it is where the words write that number too.
        ("A check is loud where its noise is 80% or more, that is 0.8.", "%", 0.8, []),
    ],
)  # fmt: skip
def test_a_limit_in_the_very_unit_of_the_column_is_the_number_written(said, unit, limit, codes):
    wrote = {"kind": "condition", "condition": f"checks.noise >= {limit}", "says_how": said}
    assert codes_of(read_as(definition("Loud check", said), wrote, view=plant(unit))) == codes


@pytest.mark.parametrize(
    ("said", "letters"),
    [
        ("A hot check is one of those whose heat is over the limit.", "one"),
        ("A hot check is one that was too warm for a second.", "a second"),
        ("뜨거운 점검은 그런 점검 가운데 하나이다.", "하나"),
        ("熱い点検はその一つである。", "一"),
    ],
)
def test_a_thing_of_no_number_is_not_one(said, letters):
    d = definition("Hot check", said)
    assert codes_of(read_as(d, over_n(said, 1, (letters, 1)))) == ["number_invented"]


@pytest.mark.parametrize(
    ("said", "number", "sql", "held"),
    [
        ("with three per cent on top", ("three per cent", 0.03), "* 0.03", True),
        ("with three per cent on top", ("three per cent", 0.03), "* 1.03", True),
        ("with three per cent on top", ("three per cent", 0.03), "* (1 + 0.03)", True),
        ("less three per cent", ("three per cent", 0.03), "* (1 - 0.03)", True),
        # What is left of the whole is a share the words do not write.
        ("less three per cent", ("three per cent", 0.03), "* 0.97", False),
        ("with three per cent on top", ("three", 3), "* 0.03", True),
        ("with three per cent on top", ("three", 3), "* 1.03", False),
        ("with three per cent on top", ("three per cent", 0.03), "* 3 / 100", False),
        ("with 3% on top", None, "* 1.03", True),
        ("less 3%", None, "* 0.97", False),
        ("with 3% on top", None, "* 1.04", False),
        # A number of days is no share of anything.
        ("with 3 days on top", None, "* 1.03", False),
        ("with three days on top", ("three", 3), "* 1.03", False),
    ],
)
def test_a_share_is_the_part_it_is_and_the_whole_with_it_put_on(said, number, sql, held):
    words = f"The wear is the heat {said}."
    wrote = {"kind": "figure", "figure": f"checks.heat {sql}", "says_how": words}
    wrote["numbers"] = [{"words": number[0], "value": number[1]}] if number else []
    found = codes_of(read_as(definition("Wear", words, kind="metric"), wrote))
    assert found == [] if held else "number_invented" in found


def test_a_number_beside_the_same_digits_put_on_the_whole_is_still_left_unsaid():
    """1.05 is written itself: the 5 of 5 days is no share of 5% put on."""
    words = "The wear is 1.05 of the heat, looked at for 5 days."
    wrote = {"kind": "figure", "figure": "checks.heat * 1.05", "says_how": words}
    wear = definition("Wear", words, kind="metric")
    assert codes_of(read_as(wear, wrote)) == ["number_unused"]
    share = definition("Wear", "The wear is 1.05 of the heat, 5% on top of it.", kind="metric")
    assert codes_of(read_as(share, wrote | {"says_how": share.meaning})) == []


def test_a_number_of_another_word_s_rule_is_that_word_s_in_letters_too():
    d = definition("Hot check", "A check is hot where its heat is over twelve.")
    says = "Look at a hot check of a heat over fifteen."
    look = Rule(says, of="Memo.pdf", about="Looks", defines=True)
    wrote = over_n(d.meaning, 12, ("twelve", 12), ("fifteen", 15)) | {"rules": uses("computed")}
    assert codes_of(read_as(d, wrote, look)) == []
    more = wrote | {"condition": "checks.heat > 12 OR checks.heat > 15"}
    assert codes_of(read_as(d, more, look)) == ["rule_of_another"]
    assert codes_of(read_as(d, more, look._replace(defines=False))) == []
    assert codes_of(read_as(d, more, look._replace(about=""))) == []


def test_two_readings_take_the_same_letters_for_one_number():
    said = "A check is hot where its heat is over twelve and its noise over four."
    d = definition("Hot check", said)

    def reading(twelve: float, four: float) -> dict:
        wrote = over_n(said, 12, ("twelve", twelve), ("four", four))
        return wrote | {"condition": "checks.heat > 12 AND checks.noise > 4"}

    def read(*records: dict):
        model = Writes()
        model.records = list(records)
        return dc.read(model, "m", PLANT, d, [], "the catalog"), len(model.records)

    right, wrong = reading(12, 4), reading(4, 12)
    found, left = read(right, right)
    assert found.held and left == 0 and found.in_letters == {"twelve": 12, "four": 4}
    # One that writes the same for other letters read them otherwise: a third tells.
    found, left = read(right, wrong, right)
    assert found.held and left == 0 and found.in_letters == {"twelve": 12, "four": 4}
    # A number told and not written says nothing of the calculation.
    idle = right | {"numbers": [*right["numbers"], {"words": "is", "value": 7}]}
    found, left = read(idle, right)
    assert found.held and "is" not in found.in_letters


# ---- a day a rule says --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("says", "own", "day", "clause"),
    [
        (
            "Edition 6 (6 January 2025) brought in the limit of 80.",
            "limit of 80 brought in",
            "6 January 2025",
            "limit of 80 brought in",
        ),
        (
            "6판(2025년 1월 6일)에서 한도 80을 두었다.",
            "한도 80을 둠",
            "2025년 1월 6",
            "한도 80을 둠",
        ),
        (
            "第6版(2025年1月6日)で上限80を設けた。",
            "上限80を新設",
            "2025年1月6",
            "上限80を新設",
        ),
        (
            "第6版(平成37年1月6日)で上限80を設けた。",
            "上限80を新設",
            "平成37年1月6",
            "上限80を新設",
        ),
    ],
)
def test_a_rule_s_day_is_put_aside_with_the_clause_the_document_says_it_in(says, own, day, clause):
    rule = Rule(says, own)
    wrote = OVER | {"says_how": HOT.meaning, "rules": uses("unchanged")}
    [fault] = read_as(HOT, wrote, rule)
    assert fault.code == "rule_undated" and f"by 1 ({day}) of `rules`" in fault.said
    aside = {"left_out": [{"quote": clause, "why": "note"}]}
    # Of the document's words of it alone; the day itself does as well.
    assert codes_of(read_as(HOT, wrote | aside, rule)) == []
    half = {"left_out": [{"quote": own[: len(own) // 2], "why": "note"}]}
    assert "rule_undated" in codes_of(read_as(HOT, wrote | half, rule))
    dated = {"left_out": [{"quote": says, "why": "note"}]}
    assert codes_of(read_as(HOT, wrote | dated, rule)) == []


def test_what_is_asked_first_is_the_clause():
    fields = dc.tool_spec()["toolSpec"]["inputSchema"]["json"]["properties"]
    assert next(iter(fields)) == "says_how"
    assert json.dumps(fields["says_how"]).count("null") >= 1
