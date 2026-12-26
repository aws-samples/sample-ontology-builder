"""What a reading of a document's definition leaves out, and whether it is still the whole
definition (knowledge/definition_structure.py: settled, read_definition). Asked for one yes or
no, the model said no of a definition whose every condition it had written, for the reason
beside them, and the structure was dropped (2026-12-24). Synthetic tables and documents."""

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, join, snapshot, table

from core.analysis.json_text import JsonField
from core.knowledge import definition_structure
from core.knowledge.definition_structure import (
    RecordedDefinition,
    StructuredDefinition,
    catalog_text,
    counts_a_part,
    described,
    read_definition,
    settled,
    structure_key,
    structured,
    tool_spec,
)
from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import ValueLabel
from core.query.definition_choice import _adopted_calculation, document_term

ROOMS, GUESTS = "stay.rooms", "stay.guests"
KNOWN = snapshot(
    [
        table(
            ROOMS,
            [
                column("room_id", "string", "identifier"),
                column("view", "string", "code", values=["Sea", "City", "No"]),
                column("floor", "string", "code", values=["Low", "Mid", "High"]),
                column("score", "double", "measure", description="Guests' score out of ten"),
                column("stays_a_year", "bigint", "measure"),
                column("stars", "double", "measure", values=["0.0", "1.0", "2.0", "3.0"]),
                column("extras", "string", "dimension").model_copy(
                    update={
                        "json_fields": [
                            JsonField(
                                path=["bed", "size"], kind="text", seen=2, values=["King", "Twin"]
                            ),
                            JsonField(path=["bed", "count"], kind="number", seen=2),
                        ]
                    }
                ),
            ],
            grain_columns=["room_id"],
        ).model_copy(update={"key_columns": ["room_id"]}),
        table(
            GUESTS,
            [
                column("room_id", "string", "identifier"),
                column("rank", "string", "code", values=["Gold", "Blue"]),
            ],
        ),
    ],
    joins=[join(GUESTS, ROOMS, ("room_id", "room_id"))],
)


def of(col, value, op="="):
    return {"table": ROOMS, "column": col, "op": op, "value": value}


def left(words, what, column=""):
    return {"words": words, "what": what, "of": column}


COUNTED = {"table": ROOMS, "aggregation": "count", "column": None}
SEA = {**COUNTED, "conditions": [of("view", "Sea")]}
LISTED = {
    "code_labels": [
        {"table": ROOMS, "column": "view", "value": "Sea", "label": "facing the sea"},
        {"table": ROOMS, "column": "view", "value": "City", "label": "facing the street"},
    ]
}


def whole(word, wrote):
    return settled(KNOWN, word, RecordedDefinition.model_validate(wrote))


@pytest.mark.parametrize(
    ("what", "stands"),
    [("remark", True), ("condition", False), ("other_class", False), ("computation", False)],
)
def test_a_definition_is_whole_where_no_part_left_out_tells_its_rows_apart(what, stands):
    read = whole("Sea view room", {**SEA, "left_out": [left("the ones guests ask for", what)]})
    assert read.mapped is stands
    # Whichever it is, it is kept as said, and what keeps the rest from being used is named.
    assert [(p.words, p.what) for p in read.left_out] == [("the ones guests ask for", what)]
    assert read.unmapped == ([] if stands else ["the ones guests ask for"])


def test_what_the_rows_of_a_value_are_usually_like_is_no_condition_of_the_word_that_names_it():
    usual = {"left_out": [left("usually above the tenth floor", "usual")]}
    assert whole("View: Sea", SEA | usual).mapped
    # The word names no value written: what "usually" says is all there is to tell them by.
    assert not whole("Quiet room", SEA | usual).mapped
    # A value inside another word is not that value.
    assert not whole("North wing", {**COUNTED, "conditions": [of("view", "No")]} | usual).mapped
    # Beside a list of codes, each is told by its code.
    assert whole("Room views", LISTED | usual).mapped


def test_a_words_code_is_named_as_the_catalog_calls_it():
    """What is said of the rows of a code its word names is what those are usually like."""
    [rooms, guests] = KNOWN.tables
    called = [
        c.model_copy(update={"value_labels": {"High": ValueLabel(meaning="Top floor")}})
        if c.name == "floor"
        else c
        for c in rooms.columns
    ]
    known = KNOWN.model_copy(
        update={"tables": [rooms.model_copy(update={"columns": called}), guests]}
    )
    wrote = COUNTED | {
        "conditions": [of("floor", "High")],
        "left_out": [left("they are quiet", "usual")],
    }
    read = RecordedDefinition.model_validate(wrote)
    assert settled(known, "Top floors", read).mapped
    for word, on in (("Top floors", KNOWN), ("Upper rooms", known), ("Stop floor", known)):
        assert not settled(on, word, read).mapped


def test_a_value_the_column_does_not_hold_keeps_the_others_names():
    absent = {"left_out": [left("Garden: facing the garden", "absent_value")]}
    read = whole("Room views", LISTED | absent)
    assert read.mapped and [c.value for c in read.code_labels] == ["Sea", "City"]
    # As a condition, a row of that value is one the definition asks for.
    assert not whole("Sea or garden room", SEA | absent).mapped


def test_a_period_is_counted_in_a_number_the_structure_reads_and_in_no_other():
    busy = {**COUNTED, "conditions": [of("stays_a_year", "20", ">")]}
    year = "in the past year"
    counted = {"left_out": [left(year, "counted_period", "stays_a_year")]}
    assert whole("Busy room", busy | counted).mapped
    named_whole = {"left_out": [left(year, "counted_period", f"{ROOMS}.stays_a_year")]}
    assert whole("Busy room", busy | named_whole).mapped
    summed = {"table": ROOMS, "aggregation": "sum", "column": "stays_a_year"}
    assert whole("Stays", summed | counted).mapped
    # Of a number it does not read, or a column that counts nothing, it is a condition left.
    score = {"left_out": [left(year, "counted_period", "score")]}
    assert not whole("Busy room", busy | score).mapped
    view = {"left_out": [left(year, "counted_period", "view")]}
    assert not whole("Sea view room", SEA | view).mapped


def test_a_figure_told_for_each_of_some_things_is_whole_where_a_column_tells_them_apart():
    mean = {"table": ROOMS, "aggregation": "avg", "column": "score"}
    for column_named, stands in [("room_id", True), (f"{ROOMS}.view", True), ("score", False)]:
        each = {"left_out": [left("for each room", "each_of", column_named)]}
        assert whole("Room score", mean | each).mapped is stands, column_named
    assert not whole("Room score", mean | {"left_out": [left("for each hotel", "each_of")]}).mapped


def of_kinds(values, labels=None, name="kind"):
    """The rooms, with one more column of these values."""
    [rooms, guests] = KNOWN.tables
    named = {v: ValueLabel(meaning=meaning) for v, meaning in (labels or {}).items()}
    kind = column(name, "string", "code", values=values).model_copy(update={"value_labels": named})
    rooms = rooms.model_copy(update={"columns": [*rooms.columns, kind]})
    return KNOWN.model_copy(update={"tables": [rooms, guests]})


@pytest.mark.parametrize(
    ("words", "column_named", "values", "labels", "stands"),
    [
        ("for rooms facing the Sea", "view", None, None, False),
        ("for rooms facing the Sea or the City", f"{ROOMS}.view", None, None, False),
        ("for each Low, Mid and High floor", "floor", None, None, True),
        ("for each view a room has", "view", None, None, True),
        # Called as the catalog calls it.
        ("for each room let to a guest", "kind", ["L", "S"], {"L": "let", "S": "sold"}, False),
        ("for each room, let or sold", "kind", ["L", "S"], {"L": "let", "S": "sold"}, True),
        # A value of one letter, or of digits, is said by many a word.
        ("for a room of each of the 2 halls", "kind", ["A", "B"], None, True),
        ("for each of the 20 rooms", "kind", ["10", "20"], None, True),
        ("회원 예약만 두고 센다", "kind", ["회원", "비회원"], None, False),
        ("비회원 예약만 두고 센다", "kind", ["회원", "비회원"], None, False),
        ("회원과 비회원 각각에 대해", "kind", ["회원", "비회원"], None, True),
        ("会員の予約だけについて", "kind", ["会員", "非会員"], None, False),
        ("会員と非会員それぞれについて", "kind", ["会員", "非会員"], None, True),
    ],
)
def test_what_is_told_for_some_of_a_columns_values_asks_for_those_rows(
    words, column_named, values, labels, stands
):
    """ "For rooms facing the Sea" was taken as a figure told for each view, and the Sea was
    left out of the figure without a word (2026-12-24)."""
    known = of_kinds(values, labels) if values else KNOWN
    mean = {"table": ROOMS, "aggregation": "avg", "column": "score"}
    wrote = mean | {"left_out": [left(words, "each_of", column_named)]}
    read = settled(known, "Room score", RecordedDefinition.model_validate(wrote))
    assert read.mapped is stands
    assert read.unmapped == ([] if stands else [words])


@pytest.mark.parametrize(
    ("word", "value", "stands"),
    [
        ("회원", "회원", True),
        ("우수회원", "회원", True),
        ("비회원", "비회원", True),
        ("비회원", "회원", False),
        ("비회원 예약", "회원", False),
    ],
)
def test_a_word_names_a_value_by_its_own_name_and_not_inside_anothers(word, value, stands):
    usual = {"left_out": [left("대개 한 해에 두 번 넘게 묵는다", "usual")]}
    wrote = RecordedDefinition.model_validate(COUNTED | {"conditions": [of("kind", value)]} | usual)
    assert settled(of_kinds(["회원", "비회원"]), word, wrote).mapped is stands
    coded = of_kinds(["M", "N"], {"M": "회원", "N": "비회원"})
    wrote.conditions[0].value = "M" if value == "회원" else "N"
    assert settled(coded, word, wrote).mapped is stands


def test_a_value_written_twice_in_other_capitals_is_named_by_either():
    usual = {"left_out": [left("they come twice a year", "usual")]}
    known = of_kinds(["Gold", "GOLD", "Blue"])
    for value in ("Gold", "GOLD"):
        wrote = COUNTED | {"conditions": [of("kind", value)]} | usual
        assert settled(known, "gold guests", RecordedDefinition.model_validate(wrote)).mapped


def test_an_amount_has_no_name_but_where_each_of_its_column_has_one():
    def rated(*values):
        codes = [
            {"table": ROOMS, "column": "stars", "value": v, "label": f"{v} of them"} for v in values
        ]
        return {"table": ROOMS, "column": "stars", "code_labels": codes}

    read = whole("Stars", rated("0.0", "3.0"))
    # "Many, as 3" is said of the amounts about 3 too: kept beside the column, no code's name.
    assert read.mapped and not read.code_labels
    assert [(p.words, p.what) for p in read.left_out] == [
        ("0.0: 0.0 of them", "remark"),
        ("3.0: 3.0 of them", "remark"),
    ]
    # A scale, each of its steps named, is a list of codes.
    assert len(whole("Stars", rated("0", "1", "2", "3")).code_labels) == 4
    assert len(whole("Room views", LISTED).code_labels) == 2


def test_conditions_one_of_which_is_enough_are_not_read_as_every_one_of_them():
    both = [of("view", "Sea"), of("floor", "High")]
    read = whole("Premium room", {**COUNTED, "conditions": both, "joined": "any"})
    assert not read.mapped and read.joined == "any" and read.unmapped
    assert whole("Premium room", {**COUNTED, "conditions": both}).mapped
    assert whole("Sea view room", SEA | {"joined": "any"}).mapped


def test_what_the_sizes_of_a_column_are_called_is_no_condition_on_its_rows():
    """2026-12-25: "the guests' score; 8 to 10 is a fine room" was held as the column of the rooms
    of 8 to 10 alone, and an average of the score left the others out."""
    score = {"table": ROOMS, "column": "score"}
    fine = [of("score", ["8", "10"], "between")]
    for limits in (fine, [of("score", "8", ">="), of("score", "10", "<=")]):
        read = whole("Guest score", {**score, "conditions": limits})
        assert not read.mapped and read.unmapped
        assert definition_structure.names_a_size(read)
    # The rows a word means, a figure of them, another column's limit, and a value it is.
    for wrote in (
        {**COUNTED, "conditions": fine},
        {**score, "aggregation": "avg", "conditions": fine},
        {"table": ROOMS, "conditions": fine},
        {**score, "conditions": [*fine, of("view", "Sea")]},
        {**score, "conditions": [of("stays_a_year", "5", ">=")]},
        {**score, "conditions": [of("score", "8")]},
        score,
    ):
        read = whole("Fine room", wrote)
        assert read.mapped, wrote
        assert not definition_structure.names_a_size(read)


@pytest.mark.parametrize(
    ("low", "high"),
    [
        ("0-4 plain", "8-10 fine"),
        ("4점까지는 평범", "8점부터는 훌륭"),
        ("4点までは普通", "8点からは良い"),
    ],
)
def test_what_the_sizes_of_a_column_are_called_names_no_code_of_another(low, high):
    """2026-12-26: "a score of 15 to 21 is severe" was held as what the level kept beside the
    score calls its Severe, which most of the rows of such a score are not."""
    score = {"table": ROOMS, "column": "score"}

    def levels(*labels, column="floor"):
        said = [{"table": ROOMS, "column": column, "value": v, "label": x} for v, x in labels]
        return {"code_labels": said}

    read = whole("Guest score", score | levels(("Low", low), ("High", high)))
    assert not read.mapped and not read.code_labels and read.column == "score"
    assert [(p.words, p.what) for p in read.left_out] == [(w, "other_class") for w in (low, high)]
    # A name with no size in it, one whose number is the code's own, and those of a word that is
    # no number, or the figure of some rows, are what the codes are called.
    for wrote in (
        score | levels(("Low", "plain"), ("High", "fine")),
        score | levels(("1", "1: plain"), ("2", "2점: 훌륭")),
        {"table": ROOMS, "column": "view"} | levels(("Low", low), ("High", high)),
        {"table": ROOMS} | levels(("Low", low), ("High", high)),
        score | {"aggregation": "avg"} | levels(("Low", low), ("High", high)),
        # Each step of a scale by a name of its own.
        {"table": ROOMS, "column": "stars"}
        | levels(*((f"{n}.0", f"{n} of 3") for n in range(4)), column="stars"),
    ):
        read = whole("Guest score", wrote)
        assert read.mapped and len(read.code_labels) == len(wrote["code_labels"]), wrote


def test_a_reading_that_says_nothing_is_not_whole():
    assert not whole("Room", {}).mapped


class Reader:
    """A model recording `answers`, one a call, the last again."""

    def __init__(self, *answers):
        self.answers, self.sent = list(answers), []

    def converse(self, **request):
        self.sent.append(request)
        wrote = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        use = {"toolUse": {"toolUseId": "1", "name": "record_definition", "input": wrote}}
        return {"output": {"message": {"content": [use]}}, "stopReason": "tool_use"}


REMARK = {"left_out": [left("the ones guests ask for", "remark")]}


def read(reader, word="Sea view room", known=KNOWN, tables=(ROOMS,)):
    return read_definition(reader, "m", known, list(tables), word, "as the document says it")


def test_a_part_left_out_as_no_condition_is_judged_by_two_readers():
    alike = Reader(SEA | REMARK)
    found = read(alike)
    assert found.mapped and len(alike.sent) == 2 and alike.sent[0] == alike.sent[1]
    assert structure_key(found) == structure_key(whole("Sea view room", SEA))
    # A second reader finding a condition in it, or other rows, or nothing: not read whole.
    loose = {"left_out": [left("the ones guests ask for", "condition")]}
    for second in (SEA | loose, {**COUNTED, "conditions": [of("floor", "High")]}, {}):
        doubted = read(Reader(SEA | REMARK, second))
        assert not doubted.mapped and doubted.unmapped and doubted.left_out
    # One whole with nothing left out, or not whole, is asked once.
    for once in (SEA, SEA | loose):
        reader = Reader(once)
        assert read(reader).mapped is (once is SEA) and len(reader.sent) == 1


def test_two_readings_of_the_same_rows_are_one_in_whatever_words():
    keyed = {**SEA, "aggregation": "count_distinct", "column": "room_id"}
    other = {"left_out": [left("guests ask for it", "remark")]}
    assert read(Reader(SEA | REMARK, keyed | other)).mapped
    # Another table's column written as a condition, or as a row that must be there.
    gold = {"table": GUESTS, "column": "rank", "op": "=", "value": "Gold"}
    joined = {**COUNTED, "conditions": [gold]}
    related = {**COUNTED, "related_rows": [{"table": GUESTS, "conditions": [gold]}]}
    assert read(Reader(joined | REMARK, related | other), "Gold room").mapped
    # None there, or one of the last days, is another condition.
    for more in ({"absent": True}, {"within_days": 30, "time_column": "room_id"}):
        apart = {**COUNTED, "related_rows": [{"table": GUESTS, "conditions": [gold], **more}]}
        assert not read(Reader(joined | REMARK, apart | other), "Gold room").mapped
    # A list of codes with a value the column does not hold is read once.
    absent = Reader(LISTED | {"left_out": [left("Garden", "absent_value")]})
    assert read(absent, "Room views").mapped and len(absent.sent) == 1
    # The name of the value a condition holds says no other row; that of another value does.
    sea, city = ({"code_labels": [label]} for label in LISTED["code_labels"])
    assert read(Reader(SEA | REMARK, SEA | sea)).mapped
    assert not read(Reader(SEA | REMARK, SEA | city)).mapped
    # A word that is one value: its rows by one reader, its name by the other.
    assert read(Reader(SEA | REMARK, sea)).mapped
    assert not read(Reader(SEA | REMARK, city)).mapped
    assert not read(Reader(SEA | REMARK, LISTED)).mapped


def test_the_figure_two_readings_of_the_same_rows_do_not_agree_on_is_left_undecided():
    """Rooms facing the sea counted by one reader and their scores averaged by the other, or
    counted of two tables: the rows are what the document says, and the first figure read was
    given as if it said that too (2026-12-24: four of 128 definitions so read)."""
    remarked = SEA | REMARK
    mean = {**SEA, "aggregation": "avg", "column": "score"}
    other = {"left_out": [left("guests ask for it", "remark")]}
    gold = {"table": GUESTS, "column": "rank", "op": "=", "value": "Gold"}
    of_rooms, of_guests = ({"table": t, "aggregation": "count"} for t in (ROOMS, GUESTS))
    for word, first, second in (
        ("Sea view room", remarked, mean | other),
        ("Sea view room", mean | REMARK, SEA | other),
        (
            "Gold guest",
            of_rooms | {"conditions": [gold]} | REMARK,
            of_guests | {"conditions": [gold]},
        ),
    ):
        found = read(Reader(first, second), word)
        assert found.mapped and found.table == first["table"] and found.conditions
        assert (found.aggregation, found.column) == (None, None)
        assert "수치는 정하지 않음" in described(KNOWN, found)
    # Counted either way, or said to be a class with no figure of its own, it is one.
    keyed = {**SEA, "aggregation": "count_distinct", "column": "room_id"}
    a_class = {"table": ROOMS, "conditions": SEA["conditions"]}
    a_value = {"code_labels": LISTED["code_labels"][:1]}
    for second in (keyed, a_class, a_value):
        assert read(Reader(remarked, second | other)).aggregation == "count"
    assert read(Reader(a_class | REMARK, SEA | other)).aggregation is None
    assert read(Reader(mean | REMARK, mean | other)).column == "score"


def test_the_class_a_rule_assigns_is_none_of_a_definitions_whose_word_it_is():
    named = {"assigns": "Sea view room"}
    found = read(Reader(SEA | REMARK | named, SEA | REMARK))
    assert found.mapped and found.assigns == ""
    # A rule of no word is one of a class only where both readers say it puts its rows in one.
    assert read(Reader(SEA | REMARK | named), word="").assigns == "Sea view room"
    assert not read(Reader(SEA | REMARK | named, SEA | REMARK), word="").mapped


def test_every_definition_is_read_on_one_catalog_kept_in_the_prompt_cache():
    reader = Reader(SEA)
    read(reader, tables=[ROOMS])
    read(reader, "Another word", tables=[GUESTS])
    first, second = (r["system"] for r in reader.sent)
    assert first == second and first[-1] == {"cachePoint": {"type": "default"}}
    shown = json.loads(first[-2]["text"])
    assert [t["table"] for t in shown["tables"]] == [ROOMS, GUESTS]
    columns = {c["name"]: c for c in shown["tables"][0]["columns"]}
    # What the catalog says of a column, and a JSON column's fields as columns of their own.
    assert columns["score"]["description"] == "Guests' score out of ten"
    assert columns["extras.bed.size"]["values"] == ["King", "Twin"]


def test_a_catalog_past_the_limit_is_shown_as_the_definitions_own_tables_and_not_cached(
    monkeypatch,
):
    monkeypatch.setattr(definition_structure, "WHOLE_CATALOG", 10)
    reader = Reader(SEA)
    assert read(reader).mapped
    system = reader.sent[0]["system"]
    assert not any("cachePoint" in block for block in system)
    assert [t["table"] for t in json.loads(system[-1]["text"])["tables"]] == [ROOMS]
    # Held to what it was shown: a table it was not is none it may read.
    assert not read(Reader(SEA), tables=[GUESTS]).mapped
    # Its words near no table of it, it is not read; in a catalog shown whole it is.
    reader = Reader(SEA)
    assert read(reader, tables=[]) is None and reader.sent == []
    monkeypatch.undo()
    assert read(reader, tables=[]).mapped


def test_a_table_is_shown_by_its_name_and_kept_by_its_id():
    renamed = KNOWN.model_copy(deep=True)
    renamed.tables[0].id, renamed.tables[1].id = "table_1", "table_2"
    renamed.joins[0].child_table, renamed.joins[0].parent_table = "table_2", "table_1"
    reader = Reader(SEA | {"related_rows": [{"table": GUESTS, "conditions": []}]})
    found = read(reader, known=renamed)
    shown = json.loads(reader.sent[0]["system"][-2]["text"])
    assert [t["table"] for t in shown["tables"]] == [ROOMS, GUESTS]
    assert (shown["joins"][0]["child"], shown["joins"][0]["parent"]) == (GUESTS, ROOMS)
    assert found.mapped and found.table == found.conditions[0].table == "table_1"
    assert found.related_rows[0].table == "table_2"
    # Two of one name are told apart by their ids alone.
    renamed.tables[1].name = "rooms"
    reader = Reader(
        {**SEA, "table": "table_1", "conditions": [of("view", "Sea") | {"table": "table_1"}]}
    )
    assert read(reader, known=renamed).mapped
    shown = json.loads(reader.sent[0]["system"][-2]["text"])
    assert [t["table"] for t in shown["tables"]] == ["table_1", "table_2"]


def test_a_definition_is_read_onto_a_field_of_a_json_column():
    king = {**COUNTED, "conditions": [of("extras.bed.size", "King")]}
    assert read(Reader(king)).mapped
    unknown = read(Reader({**COUNTED, "conditions": [of("extras.bed.colour", "Red")]}))
    assert not unknown.mapped and "extras.bed.colour" in unknown.unmapped[0]


def test_a_value_is_written_as_its_column_holds_it_in_small_letters_or_capitals():
    """A guide says a sea view is "sea" and a lamp is on where it is "True"; no row holds
    either. JSON keeps a flag as true or false."""
    known = of_kinds(["on", "off", "ON"], name="lamp")
    lit = JsonField(
        path=["lit"], kind="boolean", seen=2, values=["true", "false"], values_complete=True
    )
    flags = column("flags", "string", "dimension").model_copy(update={"json_fields": [lit]})
    known.tables[0].columns.append(flags)

    def held(wrote, word="Such a room"):
        return read(Reader(wrote), word, known=known)

    def values(name, *written, op="="):
        wrote = COUNTED | {"conditions": [of(name, v, op) for v in written]}
        return [c.value for c in held(wrote).conditions]

    assert values("flags.lit", "False") == ["false"]
    assert values("view", "sea", "CITY", "Sea") == ["Sea", "City", "Sea"]
    assert values("view", ["sea", "Garden"], op="in") == [["Sea", "Garden"]]
    # Two of the same letters, a value it does not hold, a column whose values are not listed.
    assert values("lamp", "On", "on", "ON") == ["On", "on", "ON"]
    assert values("floor", "top") == ["top"] and values("room_id", "r1") == ["r1"]
    blue = {"table": GUESTS, "column": "rank", "op": "=", "value": "BLUE"}
    related = held(COUNTED | {"related_rows": [{"table": GUESTS, "conditions": [blue]}]})
    assert related.related_rows[0].conditions[0].value == "Blue"
    named = held({"code_labels": [dict(LISTED["code_labels"][0], value="SEA")]}, "Room views")
    assert [(c.value, c.label) for c in named.code_labels] == [("Sea", "facing the sea")]


def test_a_column_defined_by_its_own_name_holds_whatever_is_said_of_it():
    """A data dictionary's "score: ..., of a cancelled stay the last one given" tells no rows
    apart, whatever a reader calls it; said of a word, it may."""
    said = {"left_out": [left("of a cancelled stay the last one given", "condition")]}
    held = {"table": ROOMS, "column": "score"}
    reader = Reader(held | said)
    assert read(reader, "Score").mapped and len(reader.sent) == 1
    assert read(reader, "Score").left_out
    assert not whole("Guest score", held | said).mapped
    for more in ({"aggregation": "sum"}, {"conditions": [of("floor", "High")]}):
        assert not whole("score", held | more | said).mapped
    # The classes its numbers are put in are not what it holds.
    assert not whole("score", held | {"left_out": [left("below 3 is poor", "other_class")]}).mapped


def test_what_a_columns_codes_are_called_is_shown_beside_them():
    """A person's sentence is read on the catalog as it was shown before."""
    [rooms, guests] = KNOWN.tables
    named = [
        c.model_copy(update={"value_labels": {"Blue": ValueLabel(meaning="Regular guest")}})
        if c.name == "rank"
        else c
        for c in guests.columns
    ]
    known = KNOWN.model_copy(
        update={"tables": [rooms, guests.model_copy(update={"columns": named})]}
    )
    reader = Reader(SEA)
    read(reader, known=known)
    shown = json.loads(reader.sent[0]["system"][2]["text"])
    [rank] = [c for t in shown["tables"] for c in t["columns"] if c["name"] == "rank"]
    assert rank["value_labels"] == {"Blue": "Regular guest"} and rank["values"] == ["Gold", "Blue"]
    assert sum("value_labels" in c for t in shown["tables"] for c in t["columns"]) == 1
    assert "value_labels" not in catalog_text(known, [ROOMS, GUESTS])


def test_a_persons_sentence_is_read_as_it_was():
    schema = json.dumps(tool_spec(named=True))
    assert "left_out" not in schema and "joined" not in schema and "unmapped" in schema
    assert "description" not in json.loads(catalog_text(KNOWN, [ROOMS]))["tables"][0]["columns"][3]
    said = SEA | {"mapped": True, "name": "Sea view room", "unmapped": []}
    reader = Reader(said)
    found = structured(reader, "m", KNOWN, [ROOMS], "Sea view room", "A room facing the sea")
    assert found.mapped and found.name == "Sea view room" and len(reader.sent) == 1
    assert reader.sent[0]["system"][-1] == {"cachePoint": {"type": "default"}}
    assert "left_out" not in found.model_dump() and "joined" not in found.model_dump()
    # The model's own yes or no there: what it says it could not map is not whole.
    unsaid = said | {"mapped": False, "unmapped": ["quiet"]}
    assert not structured(Reader(unsaid), "m", KNOWN, [ROOMS], "Quiet room", "quiet").mapped


def test_what_a_reading_left_out_is_said_to_who_writes_by_it():
    year = left("in the past year", "counted_period", "stays_a_year")
    busy = {**COUNTED, "conditions": [of("stays_a_year", "20", ">")]}
    said = described(KNOWN, whole("Busy room", busy | {"left_out": [year]}))
    assert "stays_a_year > 20" in said and "in the past year" in said
    # The reason beside a definition is no words of a condition: said with its meaning alone.
    assert "guests ask" not in described(KNOWN, whole("Sea view room", SEA | REMARK))


GOLD = {"table": GUESTS, "column": "rank", "op": "=", "value": "Gold"}


def test_each_condition_is_said_with_the_table_it_is_of():
    read_as = whole(
        "Gold sea room",
        {
            **COUNTED,
            "conditions": [of("view", "Sea"), GOLD],
            "related_rows": [
                {"table": GUESTS, "conditions": [GOLD | {"value": "Blue"}], "absent": True}
            ],
        },
    )
    said = described(KNOWN, read_as)
    assert "view = Sea" in said and f"{GUESTS}.rank = Gold" in said and f"{ROOMS}.view" not in said
    assert f"{GUESTS}의 행이 없음(rank = Blue)" in said
    d = DocumentDefinition(
        word="Gold sea room", meaning="As said.", document_id="guide", usable=True,
        structure=read_as.model_dump(mode="json"), formula="x = 1",
    )  # fmt: skip
    at = {"added_by": "kim", "at": datetime.now(UTC), "said": "채택"}
    now, earlier = (document_term(KNOWN, d, **at, earlier=e) for e in (False, True))
    assert [(r.table, r.column) for r in now.refers] == [(GUESTS, "rank"), (ROOMS, "view")]
    assert [(r.table, r.column) for r in earlier.refers] == [(ROOMS, "rank"), (ROOMS, "view")]
    # A term adopted in either wording is the document's still; one a person rewrote is not.
    known = KNOWN.model_copy()
    known._document_definitions = [d]
    for term in (now, earlier):
        adopted = term.model_copy(update={"document_definition": d.model_dump(mode="json")})
        assert _adopted_calculation(known, adopted, ["Gold sea room"], set()) == d
        edited = adopted.model_copy(update={"meaning": f"{term.meaning} And more."})
        assert _adopted_calculation(known, edited, ["Gold sea room"], set()) is None


# A figure whose formula the document writes, read as a count or a sum.
STAYS = "stay.stays"


def paid_stays(**labels):
    """Stays, their columns called so."""
    called = {"revenue": "Revenue", "price": "Price of a night (KRW)", "nights": "Nights"} | labels
    measures = [column(name, "double", "measure", label=label) for name, label in called.items()]
    return snapshot(
        [
            table(STAYS, [column("stay_id", "string", "identifier"), *measures], label="Stays"),
            table("stay.guests", [column("guest_id", "string", "identifier")], label="Guests"),
        ]
    )


def figure(aggregation, name=None, of=STAYS):
    return StructuredDefinition(mapped=True, table=of, aggregation=aggregation, column=name)


TIMES, OVER = "\u00d7", "\u00f7"
KOREAN = {"revenue": "객실 매출액", "price": "단가", "nights": "박수"}
JAPANESE = {"revenue": "客室売上", "price": "単価", "nights": "泊数"}


@pytest.mark.parametrize(
    ("word", "formula", "labels"),
    [
        ("Room revenue", "Room revenue = price * nights * (1 - discount)", {}),
        ("Room revenue", "Room revenue = \\text{price} \\times \\text{nights}", {}),
        ("Room revenue", f"Room revenue = price of a night {TIMES} nights", {}),
        ("객실 매출", f"객실 매출 = 단가 {TIMES} 박수", KOREAN),
        ("객실 매출", f"객실 매출 = 판매단가 {TIMES} 박수", KOREAN),
        ("客室売上", f"客室売上 = 単価 {TIMES} 泊数", JAPANESE),
    ],
)
def test_a_sum_is_a_part_of_a_product_only_where_it_adds_one_of_what_is_multiplied(
    word, formula, labels
):
    """The amount of a stay is kept on the stay: its sum is the figure the document computes
    from the price and the nights, and no part of it."""
    known = paid_stays(**labels)
    assert not counts_a_part(known, word, figure("sum", "revenue"), formula)
    for one in ("price", "nights"):
        assert counts_a_part(known, word, figure("sum", one), formula)


@pytest.mark.parametrize(
    ("word", "formula"),
    [
        # What is beside a dot or a stroke is listed: the figure is one sum.
        ("총 물동량", "총 물동량 = 입고·출고 수량의 합"),
        ("총매출", "총매출 = 카드/현금 결제 금액의 합"),
        ("Takings", "Takings = card/cash payments of the day"),
        ("総扱量", "総扱量 = 入庫·出庫の数量の合計"),
        # Bold and italics are no multiplying.
        ("Takings", "Takings = the total of **paid_amt**"),
        ("Takings", "Takings = the total of *paid_amt* and *tips*"),
    ],
)
def test_a_mark_between_words_is_no_operation(word, formula):
    known = paid_stays(revenue="결제 금액", price="수량", nights="payments")
    for name in ("revenue", "price", "nights"):
        assert not counts_a_part(known, word, figure("sum", name), formula)


@pytest.mark.parametrize(
    ("word", "formula", "labels"),
    [
        ("Rate", "Rate = revenue / nights", {}),
        ("Rate", "Rate = revenue/nights", {}),
        ("Rate", "Rate = revenue/nights * 100", {}),
        ("Rate", "Rate = (revenue - tax)/nights", {}),
        ("객단가", "객단가 = 객실 매출액/구매 고객 수", KOREAN),
        ("객단가", "객단가 = 매출액/구매 고객 수", {**KOREAN, "revenue": "매출액"}),
        ("성장률", "성장률 = 매출/전월 매출", KOREAN),
        # A stroke before one phrase may list words or divide: a column of the first of them
        # is a part of either.
        ("객단가", "객단가 = 매출액/구매 고객 수", KOREAN),
        ("총매출", "총매출 = 카드/현금 결제 금액의 합", {**KOREAN, "revenue": "카드 결제 금액"}),
    ],
)
def test_a_sum_is_a_part_of_whatever_divides(word, formula, labels):
    known = paid_stays(**labels)
    assert counts_a_part(known, word, figure("sum", "revenue"), formula)


def test_a_count_is_a_part_of_a_rate_a_weight_or_a_product_of_what_it_counts():
    known = paid_stays()
    stays, guests = figure("count"), figure("count_distinct", "guest_id", "stay.guests")
    for rate in (
        "Return rate = returning guests/all guests",
        "Return rate = returning/all guests of a year",
        "재방문율 = 재방문/전체 방문 고객",
        f"Return rate = returning guests {OVER} all guests {TIMES} 100",
    ):
        assert counts_a_part(known, "Return rate", guests, rate)
    # A number of rows is weighed by no 0.3, and is no product of itself.
    weighed = "Bond = 0.3 \\times points + 0.7 \\times nights"
    assert counts_a_part(known, "Bond", guests, weighed)
    assert counts_a_part(known, "Guest nights", guests, "Guest nights = guests * nights")
    # Each row may be one of what a product makes.
    assert not counts_a_part(known, "Stays", stays, "Stays = rooms * stays a room")
