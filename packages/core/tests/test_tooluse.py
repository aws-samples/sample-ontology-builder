"""A tool's input read by what its schema declares: what is no text and was written as JSON
text is read as JSON, and whatever may be a text stays as written."""

import pytest
from pydantic import BaseModel

from core.query.tooluse import as_declared


class Piece(BaseModel):
    text: str
    references: list[str]


class Composed(BaseModel):
    sections: list[Piece]
    procedure_asked: bool = False
    note: str = ""
    limit: int | None = None
    first: Piece | None = None


SCHEMA = Composed.model_json_schema()
SECTIONS = [{"text": "[1] 좌석은 3개입니다.", "references": ["question-1"]}]


def test_a_list_and_a_flag_written_as_text_are_read_as_declared():
    written = {
        "sections": '[{"references": ["question-1"], "text": "[1] 좌석은 3개입니다."}]',
        "procedure_asked": "false",
    }
    assert as_declared(written, SCHEMA) == {"sections": SECTIONS, "procedure_asked": False}
    assert written["procedure_asked"] == "false"  # what was written is not changed


def test_a_field_inside_a_list_or_an_object_is_read_too():
    piece = {"text": "좌석은 3개입니다.", "references": '["question-1"]'}
    read = {**piece, "references": ["question-1"]}
    assert as_declared({"sections": [piece], "first": piece}, SCHEMA) == {
        "sections": [read],
        "first": read,
    }


@pytest.mark.parametrize(("written", "read"), [("5", 5), ("null", None), (5, 5), (None, None)])
def test_one_of_several_types_is_read_when_none_of_them_is_a_text(written, read):
    assert as_declared({"limit": written}, SCHEMA) == {"limit": read}


@pytest.mark.parametrize("text", ["false", "[1, 2]", '{"a": 1}', "12", "null", ""])
def test_what_may_be_a_text_stays_as_written(text):
    given = {"note": text, "sections": [{"text": text, "references": [text]}]}
    assert as_declared(given, SCHEMA) == given
    # A field the schema does not name, a schema that says no type, and no schema at all.
    assert as_declared({"other": text}, SCHEMA) == {"other": text}
    assert as_declared(text, {"description": "anything"}) == text
    assert as_declared(text, {"anyOf": [{"type": "string"}, {"type": "integer"}]}) == text
    assert as_declared({"note": text}, {}) == {"note": text}


@pytest.mark.parametrize(
    "written",
    [
        {"sections": "좌석은 3개입니다."},  # no JSON
        {"sections": '{"text": "좌석"}'},  # JSON, and not a list
        {"procedure_asked": "no"},
        {"procedure_asked": "0"},
        {"limit": "1.5"},
        {"limit": "true"},
    ],
)
def test_a_text_that_is_not_what_was_declared_is_left_for_the_callers_check(written):
    assert as_declared(written, SCHEMA) == written
