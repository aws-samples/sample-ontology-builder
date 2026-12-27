"""A list of a spec that came as text with a bracket too many or too few is read as what it holds
where one way of writing it is the nearest (query/text_lists.py); else it is sent back as before,
and nothing but a bracket is ever added to it or left out."""

import json
import sys
from copy import deepcopy
from datetime import date
from pathlib import Path

import pytest

from core.query import text_lists
from core.query.execution_trace import Trace, tracing
from core.query.intent import IntentError, to_spec
from core.query.text_lists import read_as_lists

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, snapshot, table

TODAY = date(2026, 12, 27)

# A small tool: items, each of a size and with parts of a size, and one box as an item is.
PART = {"type": "object", "properties": {"name": {}, "size": {}, "of": {"$ref": "#/$defs/Part"}}}
ITEM = {
    "type": "object",
    "properties": {
        "label": {"type": "string"},
        "size": {"anyOf": [{"type": "number"}, {"type": "null"}]},
        "part": {"anyOf": [{"$ref": "#/$defs/Part"}, {"type": "null"}]},
        "parts": {"type": "array", "items": {"$ref": "#/$defs/Part"}},
    },
}
TOOL = {
    "$defs": {"Part": PART, "Item": ITEM},
    "type": "object",
    "properties": {
        "items": {"type": "array", "items": {"$ref": "#/$defs/Item"}},
        "box": {"anyOf": [{"$ref": "#/$defs/Item"}, {"type": "null"}]},
        "note": {"type": "string"},
    },
}
A, B, C = ({"label": x} for x in "abc")
OF_B = {"part": {"name": "b"}}


def held(given, taken=lambda answer: json.dumps(answer, sort_keys=True)):
    """What `given` is read as by the small tool."""
    return read_as_lists(given, TOOL, taken)


@pytest.mark.parametrize(
    "text, items",
    [
        # As it should be: a list its writer wrote as the text of one.
        ('[{"label": "a", "size": 1}]', [A | {"size": 1}]),
        ("[]", []),
        # At the end: one too few, one too many, one of the other kind, none.
        ('[{"label": "a", "part": {"name": "b"}]', [A | OF_B]),
        ('[{"label": "a", "part": {"name": "b"}}}]', [A | OF_B]),
        ('[{"label": "a", "part": {"name": "b"}}]]', [A | OF_B]),
        ('[{"label": "a"]}', [A]),
        ('[{"label": "a", "part": {"name": "b"', [A | OF_B]),
        # Before a name: the first thing around it that may have it, and has it not yet.
        ('[{"part": {"name": "b", "of": {"name": "c"}, "label": "a"}]',
         [{"part": {"name": "b", "of": {"name": "c"}}} | A]),
        ('[{"part": {"size": 2, "of": {"size": 3}, "size": 4}}]',
         [{"part": {"size": 2, "of": {"size": 3}}, "size": 4}]),
        ('[{"label": "a", "part": {"size": 2}}, "size": 4}]',
         [A | {"part": {"size": 2}, "size": 4}]),
        # Before an item: the list around it such an item may be of.
        ('[{"label": "a", "parts": [{"name": "b"}}, {"label": "c"}]',
         [A | {"parts": [{"name": "b"}]}, C]),
        ('[{"label": "a", "parts": [{"name": "b"}, {"label": "c"}]',
         [A | {"parts": [{"name": "b"}]}, C]),
        ('[{"label": "a", "parts": [{"name": "b"}, {"name": "c"}, {"label": "c"}]',
         [A | {"parts": [{"name": "b"}, {"name": "c"}]}, C]),
        # Brackets, commas and quotes said in a text are its own; so are lines and spaces.
        ("""[
             {"label": "a ]}, \\" b"
            }
         """, [{"label": 'a ]}, " b'}]),
    ],
)  # fmt: skip
def test_a_list_come_as_text_is_the_one_its_nearest_writing_holds(text, items):
    assert held({"items": text, "note": "[n"}) == {"items": items, "note": "[n"}


@pytest.mark.parametrize(
    "text",
    [
        # The size may be the part's or the item's: as near.
        '[{"part": {"name": "b", "size": 2}]',
        '[{"part": {"name": "b", "size": 2]',
        # Of the two innermost, though farther off it may be the item's alone.
        '[{"part": {"of": {"name": "b", "size": 2}}]',
        # A bracket of the other kind is one left out and one added: as near as both left out.
        '[{"parts": [{"name": "b"}}, "size": 1}}]',
        # A name said twice of one thing, or one nothing around it may have.
        '[{"part": {"size": 2, "of": {"size": 3, "size": 4}}}]',
        '[{"label": "a", "price": 1]',
        # A list where one thing may be, and one thing where a list may.
        '[{"label": "a", "part": [{"name": "b"}]]',
        '[{"label": "a", "parts": {"name": "b"}]',
        '[{"label": "a", "size": [1]]',
        '{"label": "a"',
        # A comma with nothing after it, a name with no value or no name to it, two values.
        '[{"label": "a"}, ]',
        '[{"label": "a", }',
        '[{"label": }',
        '[{"label" "a"}',
        '[{"label": "a" "b"}',
        '[{: "a"}',
        '[{"label": a}',
        '[{"label"',
        # More than three brackets short; and nothing of a list at all.
        '[{"part": {"of": {"name": "b"',
        "[",
        "]",
        "[}",
    ],
)
def test_text_of_no_one_nearest_list_is_left_as_it_came(text):
    given = {"items": text}
    assert held(given) is given


def test_only_what_the_tool_takes_as_a_list_or_an_object_is_read():
    # A text field's text is what it says, whatever it begins with; so is no text at all.
    for given in ({"note": "[{", "items": [A]}, {"note": "{}"}, {"box": None}, {"unknown": "[]"}):
        assert held(given) is given
    assert held({"box": '{"label": "a", "part": {"name": "b"}'}) == {"box": A | OF_B}
    # Two texts, and the brackets of both counted together.
    both = {"items": '[{"label": "a"', "box": '{"label": "b"'}
    assert held(both) == {"items": [A], "box": B}
    both["items"] = '[{"label": "a", "part": {"name": "b"'
    assert held(both) is both
    # One of them no list: neither is read.
    one = {"items": '[{"label": "a"}]', "box": '{"label": "b", "price": 1}'}
    assert held(one) is one


def test_the_nearest_the_tool_takes_is_read_and_two_as_near_are_none():
    # Of the two ways one bracket makes it a list, the one the tool takes.
    text = {"items": '[{"part": {"name": "b", "size": 2}]'}
    of_the_item = {"items": [{"part": {"name": "b"}, "size": 2}]}
    of_the_part = {"items": [{"part": {"name": "b", "size": 2}}]}

    def only(*ones):
        return lambda answer: answer if answer in ones else None

    assert held(text, only(of_the_item)) == of_the_item
    assert held(text, only(of_the_part)) == of_the_part
    assert held(text, only(of_the_item, of_the_part)) is text
    assert held(text, only()) is text
    # Two that are read as one and the same spec are no two.
    assert held(text, lambda _answer: "the same")["items"] in (
        of_the_item["items"],
        of_the_part["items"],
    )
    # None as near taken, the next nearest is.
    farther = {"items": [A, B]}
    assert held({"items": '[{"label": "a"}, {"label": "b"}}]'}, only(farther)) == farther
    text = {"items": '[{"label": "a", "parts": [{"name": "b"}], "size": 1}]'}
    tried = []
    held(text, lambda answer: tried.append(answer["items"]))
    assert tried[0] == [A | {"parts": [{"name": "b"}], "size": 1}] and len(tried) == len(
        {json.dumps(x, sort_keys=True) for x in tried}
    )


def test_a_text_too_long_to_look_at_is_left(monkeypatch):
    long = {"items": json.dumps([A | OF_B] * 200)[:-2] + "]"}
    assert held(long) == {"items": [A | OF_B] * 200}
    monkeypatch.setattr(text_lists, "_MOST_STEPS", 200)
    assert held(long) is long
    # The nearest ways are looked at first: a list written whole is read once, however many
    # other ways there are to write it.
    whole = {"items": json.dumps([A | OF_B] * 200)}
    monkeypatch.setattr(text_lists, "_MOST_STEPS", 1_500)
    assert held(whole) == {"items": [A | OF_B] * 200}
    # Beside one that is not whole they are not all looked at, and neither is read.
    both = whole | {"box": '{"label": "b"'}
    assert held(both) is both
    monkeypatch.undo()
    assert held(both) == {"items": [A | OF_B] * 200, "box": {"label": "b"}}
    # So is one that may be written more ways than are tried, though one tried is taken, or
    # the one it is taken as was not tried yet.
    ways = {"items": '[{"part": {"name": "b", "size": 2}]'}
    tried = []
    held(ways, lambda answer: tried.append(answer))
    assert held(ways, lambda answer: answer if answer == tried[1] else None) == tried[1]
    monkeypatch.setattr(text_lists, "_MOST_TRIED", 1)
    assert held(ways) is ways
    assert held(ways, lambda answer: answer if answer == tried[1] else None) is ways


# What a writer of a deep figure writes: the cost of a job, its paint half where none was mixed.
def cell(name):
    return {"column": {"table": "yard.jobs", "column": name}}


MIXED = {"when": {"table": "yard.jobs", "column": "mixed", "op": "=", "value": "Y"}}
HALF = {"left": cell("paint"), "op": "*", "right": {"number": 0.5}}
PAINT = {"case": {"branches": [MIXED | {"then": cell("paint")}], "otherwise": HALF}}
COST = {
    "left": {"left": PAINT, "op": "+", "right": cell("rig")},
    "op": "/",
    "right": cell("hours"),
}
MEASURES = [
    {"table": "yard.jobs", "aggregation": "avg", "expression": COST, "label": "Cost"},
    {"table": "yard.jobs", "aggregation": "count", "label": "Jobs"},
]
WRITTEN = {
    "answerable": True,
    "reason": "[each kind",
    "dimensions": [{"table": "yard.jobs", "column": "kind", "label": "Kind"}],
    "measures": MEASURES,
}
YARD = snapshot(
    [
        table(
            "yard.jobs",
            [
                *(column(n, "double", "measure") for n in ("paint", "rig", "hours")),
                column("kind", "string", "dimension"),
                column("mixed", "string", "code"),
            ],
        )
    ]
)


class Writer:
    """Writes `written` once and keeps what it was asked."""

    def __init__(self, written):
        self.written, self.asked = written, []

    def converse(self, **request):
        self.asked.append(request)
        block = {"toolUse": {"name": "record_query", "input": deepcopy(self.written)}}
        return {"output": {"message": {"content": [block]}}, "usage": {}}


def spec_of(written):
    return to_spec("The cost of a job by kind", YARD, Writer(written), "m", TODAY)[0]


def miswritten(text, brackets):
    """Every text one of `brackets` away: each left out, said twice, or of the other kind."""
    other = dict(zip("[]{}", "{}[]", strict=True))
    for i, one in enumerate(text):
        if one in brackets:
            yield text[:i] + text[i + 1 :]
            yield text[:i] + one + text[i:]
            yield text[:i] + other[one] + text[i + 1 :]


@pytest.mark.parametrize("brackets, read_of", [("]}", (60, 60)), ("[{", (0, 60))])
def test_a_spec_one_bracket_away_is_read_as_it_was_meant_or_sent_back(brackets, read_of):
    """Each one closing is read: what follows it says where it goes. None opening is: what
    stands in what is said by it alone."""
    meant, text = spec_of(WRITTEN), json.dumps(MEASURES)
    read = []
    for wrong in miswritten(text, brackets):
        try:
            spec = spec_of(WRITTEN | {"measures": wrong})
        except IntentError:
            read.append(False)
        else:
            read.append(True)
            assert spec == meant, wrong
    assert (sum(read), len(read)) == read_of


def test_the_text_read_is_said_in_the_trace_and_one_not_read_is_sent_back_as_it_was_written():
    text = json.dumps(MEASURES)
    with tracing(Trace({})) as trace:
        spec_of(WRITTEN | {"measures": text[:-2] + "}}]"})
    [said] = [s for s in trace.spans if s["kind"] == "text_lists.read"]
    assert (said["fields"], said["brackets"]) == (["measures"], 1)
    lost = WRITTEN | {"measures": text.replace('"label"', '"named"')}
    with pytest.raises(IntentError) as refused:
        spec_of(lost)
    assert json.loads(refused.value.raw) == lost
    assert "measures: list_type" in refused.value.retry.diagnostic


def test_it_is_read_with_what_else_is_read_past():
    """A record table its figures are computed on is dropped, "" is an empty list."""
    given = WRITTEN | {"records_from": {"table": "yard.jobs"}, "filters": ""}
    text = json.dumps(MEASURES)
    assert spec_of(given | {"measures": text[:-1] + "}]"}) == spec_of(WRITTEN)
