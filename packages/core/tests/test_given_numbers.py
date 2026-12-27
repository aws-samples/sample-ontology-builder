"""The request that reads the texts given for the numbers they say in words, and what an answer
to it gives (query/given_numbers.py). What the paths do with it: test_value_mappings,
application's test_told_parts_ontop. Synthetic; the model is a fake."""

import json

from test_query_semantics import column, snapshot, table

from core.bedrock import SHORT_ANSWER_TOKENS
from core.query import given_numbers as module
from core.query.given_numbers import given_in, reader, request
from core.query.value_mappings import Mapping, Unsourced
from core.untrusted import BLOCK

KNOWN = snapshot([table("shop.reviews", [column("grade", "string", "code")])])
GRADE = Unsourced(Mapping("grade", "", (("A", 2.0), ("B", 1.0))), (2.0, 1.0))
TEXTS = ["매장별 평균 등급은?", "A counts double, B as it is."]


class Model:
    """A fake model: what it was sent, one answer to all of it."""

    def __init__(self, *given: dict) -> None:
        self.sent: list[dict] = []
        self.given = list(given)

    def converse(self, **sent):
        self.sent.append(sent)
        use = {"name": "record_given", "input": {"given": self.given}}
        return {"output": {"message": {"content": [{"toolUse": use}]}}}

    def asked(self) -> dict:
        return json.loads(self.sent[-1]["messages"][0]["content"][0]["text"])


def said(words: str, *numbers: float, id_: str = "N0", text: str = "T1") -> dict:
    return {"id": id_, "text": text, "words": words, "numbers": [*numbers]}


def read(model: Model, unsourced, texts):
    return reader(model, "m", None, lambda used: None)(unsourced, texts)


def test_the_model_is_asked_of_each_reading_the_text_the_words_and_their_number():
    readings = [{"column": "grade", "value": "A", "as": 2.0}]
    sent = request(readings, TEXTS, "m")
    [turn] = sent.pop("messages")
    [asked] = turn["content"]
    assert turn["role"] == "user" and TEXTS[0] in asked["text"]
    assert json.loads(asked["text"]) == {
        "readings": [{"id": "N0", **readings[0]}],
        "texts": [["T0", TEXTS[0]], ["T1", TEXTS[1]]],
    }
    fields = {
        "id": {"type": "string", "description": "The reading's id"},
        "text": {
            "type": "string",
            "description": 'The id of the text that gives it a number, or ""',
        },
        "words": {
            "type": "string",
            "description": 'The words of that text which do, as written, or ""',
        },
        "numbers": {
            "type": "array",
            "items": {"type": "number"},
            "description": "The number those words give the value, or each of several",
        },
    }
    given = {"type": "object", "properties": fields, "required": [*fields]}
    schema = {
        "type": "object",
        "properties": {"given": {"type": "array", "items": given}},
        "required": ["given"],
    }
    says = "What number the texts give each reading, in what words."
    tool = {"name": "record_given", "description": says, "inputSchema": {"json": schema}}
    assert sent == {
        "modelId": "m",
        "system": [{"text": module.system()}, BLOCK],
        "toolConfig": {
            "tools": [{"toolSpec": tool}],
            "toolChoice": {"tool": {"name": "record_given"}},
        },
        "inferenceConfig": {"maxTokens": SHORT_ANSWER_TOKENS},
    }


def test_a_reading_is_of_its_column_by_the_names_it_has():
    """Its name alone where the catalog calls it nothing else; a list's values are of none."""

    def column_of(mapping: Mapping) -> str | None:
        model = Model()
        reader(model, "m", KNOWN, lambda used: None)([Unsourced(mapping, (2.0,))], TEXTS)
        [reading] = model.asked()["readings"]
        assert (reading["value"], reading["as"]) == ("A", 2.0)
        return reading.get("column")

    assert column_of(Mapping("grade", "", (("A", 2.0),))) == "grade"
    assert column_of(Mapping("", "", (("A", 2.0),))) is None


def test_the_texts_are_read_once_each_in_their_order_up_to_the_most(monkeypatch):
    monkeypatch.setattr(module, "MOST_CHARACTERS", 12)
    model = Model()
    read(model, [GRADE], ["the  first", " ", "the first", "one past what is left", "two"])
    assert model.asked()["texts"] == [["T0", "the first"], ["T1", "two"]]


def test_nothing_is_asked_of_no_text_or_of_no_number():
    model = Model(said("double", 2.0))
    none = {("grade", "A", 2.0): False, ("grade", "B", 1.0): False}
    assert read(model, [GRADE], ["", " "]) == none
    assert read(model, [], TEXTS) == {} and model.sent == []
    assert read(model, [GRADE], TEXTS) == none | {("grade", "A", 2.0): True}


def test_an_answer_of_another_shape_gives_nothing():
    held = said("double", 2.0)

    def found(content, texts=TEXTS) -> set[int]:
        return given_in({"output": {"message": {"content": content}}}, [2.0], texts)

    def used(body) -> list:
        return [{"toolUse": {"name": "record_given", "input": body}}]

    assert found(used({"given": [held]})) == {0}
    # Beside what it says in words, its record is read; two of them are none.
    assert found([{"text": "Reading."}, "x", *used({"given": [held]})]) == {0}
    assert found(used({"given": [held]}) * 2) == set()
    for content in ([{"toolUse": "x"}], used("x"), used({"given": held}), used({"given": ["x"]})):
        assert found(content) == set(), content
    # A yes is no 1.
    assert (
        given_in(
            {"output": {"message": {"content": used({"given": [said("double", True)]})}}},
            [1.0],
            TEXTS,
        )
        == set()
    )
    # Words it does not give are none, whatever the text holds.
    assert found(used({"given": [{"id": "N0", "text": "T0", "numbers": [2.0]}]}), ["xx"]) == set()
    # Nor is a reading whose words give it no number, one told as no list being the one it is.
    assert found(used({"given": [said("double")]})) == set()
    assert found(used({"given": [held | {"numbers": 2.0}]})) == {0}
    assert found(used({"given": [held | {"numbers": None}]})) == set()


def test_a_value_a_text_gives_several_numbers_is_given_each_of_them():
    """A flag that counts as 1 and multiplies by 1.5 has both numbers, and no other."""
    texts = ["On counts as 1 and off as 0. So one with it is multiplied by 1.5, one without by 1."]
    on = said("On counts as 1", 1.0, 1.5, text="T0")

    def given(number: float, one: dict = on) -> bool:
        body = {"toolUse": {"name": "record_given", "input": {"given": [one]}}}
        return given_in({"output": {"message": {"content": [body]}}}, [number], texts) == {0}

    assert [given(n) for n in (1.0, 1.5, 0.0, 2.0)] == [True, True, False, False]
    assert not given(1.5, on | {"numbers": [1.0, True, "1.5", None]})


def test_a_number_read_is_the_query_s_by_its_share_of_it_however_small_it_is():
    """A gram counted as 0.001 in a total asked in tonnes is no number its units give, though
    the two are less than a hundredth apart; a third is one however many digits it has."""
    texts = ["How many tonnes were moved?"]

    def given(number: float, read: float) -> bool:
        one = said("how many tonnes", read, text="T0")
        body = {"toolUse": {"name": "record_given", "input": {"given": [one]}}}
        return given_in({"output": {"message": {"content": [body]}}}, [number], texts) == {0}

    assert not given(0.001, 0.000001) and not given(0.001, 0.01) and not given(0.0, 0.001)
    assert given(0.000001, 0.000001) and given(0.3333, 0.33) and given(0.0, 0.0)
    assert given(-1.0, -1.0) and not given(-1.0, 1.0)
