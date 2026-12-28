"""Whether a column that holds another table's keys is named for one of that table's things, read
by itself and twice before its table is interpreted (core.analysis.held_names). Synthetic: a
school's classes, the rooms they were held in and the level they were of."""

import json

import pytest
from test_keys_held import profiled

from core.analysis import held_names
from core.analysis.held_names import TOOL, named_things, request
from core.analysis.interpret import interpret_table
from core.analysis.keys_held import HeldKeys
from core.sources.catalog import Column, Table

CLASS = Table(
    database="d", name="cls", description="Classes held",
    columns=[
        Column(name="cl_no", type="bigint"),
        Column(name="rm", type="string"),
        Column(name="lv", type="string", description="level"),
        Column(name="memo", type="string"),
    ],
    partition_keys=[Column(name="ymd", type="string")],
)  # fmt: skip
PROFILE = profiled(
    "cls",
    ("cl_no", 60, ["9001"]),
    ("rm", 5, [f"R{n}" for n in range(1, 12)]),
    ("lv", 3, ["R1", "R2", "R3"]),
    ("memo", 9, ["a word", "y" * 60]),
)


def held(column, table="d.room", key="rm_cd"):
    return HeldKeys(
        column=column, table=table, key=key, found=0.97, keys=6, values=5,
        shown={key: ["R1", "R2"], "rm_nm": ["Garden room", "Loft"]},
    )  # fmt: skip


HELD = [held("rm"), held("lv")]


class Model:
    """Gives each answer in turn: the table (T0, or "") by the column's id; or raises it."""

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def converse(self, **asked):
        self.asked.append(asked)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        name, body = TOOL, answer
        if isinstance(answer, tuple):
            name, body = answer
        elif isinstance(answer, list):
            body = {
                "names": [
                    {"id": i, "name_is": "room", "lists": "a room", "table": of} for i, of in answer
                ]
            }
        return {
            "output": {"message": {"content": [{"toolUse": {"name": name, "input": body}}]}},
            "usage": {"inputTokens": 10, "outputTokens": 2},
        }

    def payload(self, i=0):
        return json.loads(self.asked[i]["messages"][0]["content"][0]["text"])


def named(*answers, of=HELD):
    model = Model(*answers)
    read = named_things(CLASS, PROFILE, of, model, "m")
    return [h.column for h in read.held], len(model.asked), read.tokens


ROOM_ALONE = [("C0", "T0"), ("C1", "")]


def test_a_column_is_named_for_a_table_s_things_where_two_readings_say_so():
    said, asked, tokens = named(ROOM_ALONE, ROOM_ALONE)
    assert (said, asked) == (["rm"], 2)
    assert (tokens["input"], tokens["output"]) == (20, 4)


def test_what_the_two_do_not_say_alike_is_not():
    assert named([("C0", "T0"), ("C1", "T0")], ROOM_ALONE)[0] == ["rm"]
    assert named(ROOM_ALONE, [("C0", ""), ("C1", "T0")])[0] == []


def test_the_second_is_not_asked_for_where_the_first_names_none():
    said, asked, tokens = named([("C0", ""), ("C1", "")])
    assert (said, asked, tokens["input"]) == ([], 1, 10)


def test_with_no_such_column_nothing_is_asked():
    assert named(of=[]) == ([], 0, {})


@pytest.mark.parametrize(
    "answer",
    [
        RuntimeError("the model is away"),
        # what was asked for, given by the name of another tool
        ("another_tool", {"names": [{"id": "C0", "table": "T0"}, {"id": "C1", "table": ""}]}),
        {"names": "none"},
        {"names": [{"id": "C9", "table": "T0"}, "C0", {"table": "T0"}]},
        [("C0", "T7"), ("C1", "")],  # a table it was not asked about
        [("C0", "T0"), ("C0", "")],  # said both ways
    ],
)
def test_an_answer_that_cannot_be_read_names_nothing(answer):
    assert named(answer, answer)[0] == []
    assert named(ROOM_ALONE, answer)[0] == []


def test_of_several_tables_the_one_both_name_is_kept():
    both = [held("rm"), held("rm", "d.region", "rg_cd"), held("lv")]
    model = Model([("C0", "T1"), ("C1", "")], [("C0", "T1"), ("C1", "")])
    [one] = named_things(CLASS, PROFILE, both, model, "m").held
    assert (one.column, one.table) == ("rm", "d.region")
    assert [t["table"] for t in model.payload()["asked"][0]["tables"]] == ["room", "region"]
    assert named([("C0", "T0")], [("C0", "T1")], of=both)[0] == []


def test_the_name_is_read_beside_the_row_it_stands_in_before_the_other_table():
    asked = request(CLASS, PROFILE, HELD, "m")
    given = json.loads(asked["messages"][0]["content"][0]["text"])
    assert given["table"] == {"name": "cls", "comment": "Classes held"}
    assert [c["name"] for c in given["columns"]] == ["cl_no", "rm", "lv", "memo", "ymd"]
    # A source's own words for a column, a few of its values, and the long ones left out.
    assert given["columns"][2]["comment"] == "level"
    assert given["columns"][3] == {"name": "memo", "type": "string", "values": ["a word"]}
    assert len(given["columns"][1]["values"]) == held_names.VALUES_SHOWN
    room, _ = given["asked"]
    assert (room["id"], room["column"]["name"], room["different_values"]) == ("C0", "rm", 5)
    assert len(room["column"]["values"]) == held_names.VALUES_ASKED
    assert room["tables"] == [
        {
            "id": "T0", "table": "room", "key": "rm_cd", "keys_there_are": 6, "rows_found": 0.97,
            "shown": {"rm_cd": ["R1", "R2"], "rm_nm": ["Garden room", "Loft"]},
        }
    ]  # fmt: skip
    # What the name is short for is written before what it is held against.
    [tool] = asked["toolConfig"]["tools"]
    item = tool["toolSpec"]["inputSchema"]["json"]["properties"]["names"]["items"]
    assert list(item["properties"]) == ["id", "name_is", "lists", "table"] == item["required"]


def test_a_column_the_catalog_does_not_hold_is_asked_about_by_its_name():
    given = json.loads(
        request(CLASS, PROFILE, [held("gone")], "m")["messages"][0]["content"][0]["text"]
    )
    assert given["asked"][0]["column"] == {"name": "gone"}


class Interpreter(Model):
    """The names read as `answers`, and every table interpreted as one of no words."""

    def converse(self, **asked):
        [tool] = asked["toolConfig"]["tools"]
        if tool["toolSpec"]["name"] == TOOL:
            return super().converse(**asked)
        self.asked.append(asked)
        answer = {
            "label": "Class", "description": "", "role": "event", "grain": "a class",
            "grain_columns": ["cl_no"], "concepts": [], "columns": [], "metrics": [],
        }  # fmt: skip
        use = {"toolUse": {"name": "record_table", "input": answer}}
        return {
            "output": {"message": {"content": [use]}}, "stopReason": "tool_use",
            "usage": {"inputTokens": 100, "outputTokens": 50},
        }  # fmt: skip


def interpreted(*answers, of=HELD):
    model = Interpreter(*answers)
    made = interpret_table(CLASS, PROFILE, [], {}, model, "m", language="en", held=of)
    assert made.status == "interpreted"
    return model, made


def test_the_interpreter_is_told_of_the_columns_so_named_and_of_no_other():
    model, made = interpreted(ROOM_ALONE, ROOM_ALONE)
    assert [c["column"] for c in model.payload(-1)["keys_held"]["columns"]] == ["rm"]
    # What reading the names took is the table's.
    assert (made.input_tokens, made.output_tokens) == (120, 54)


def test_a_table_of_none_so_named_is_asked_for_as_though_nothing_had_been_shown():
    alone, _ = interpreted(of=[])
    model, made = interpreted([("C0", ""), ("C1", "")])
    assert model.asked[-1] == alone.asked[-1]
    assert "keys_held" not in model.payload(-1)
    assert (made.input_tokens, made.output_tokens) == (110, 52)
    away, _ = interpreted(RuntimeError("the model is away"))
    assert away.asked[-1] == alone.asked[-1]
