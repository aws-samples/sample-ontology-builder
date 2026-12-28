"""What the writer of a question is shown of the record it fills in, to the letter. A reply is
stored by the request it answers, the tool's schema a part of it: a field only the code writes must
leave every letter as it was, or no stored reply is read again and no two runs are compared. A
change that is meant changes a digest here, with the words beside the schema in one batch."""

import hashlib
import json

import pytest
from pydantic import ValidationError

from core.query import intent
from core.query.spec import QuerySpec

# The writer's tool as it is offered: alone, with the choice of a membership, with every option.
SHOWN = {
    "plain": (intent.tool_spec, "acd965aa3d31b6c81e334e2ce6fe803e566625bda7cf664d329801fae4da914d"),
    "membership": (
        lambda: intent.tool_spec(membership=True),
        "dded634e10de1ffa56ab316945499fb35dff461358a09e52715806f1ca094aeb",
    ),
    "options": (
        lambda: intent.tool_spec(square_root=True, period_order=True),
        "26628fba06ea66460a5767aead929e55cf204a726bb7bd43f677be416e7b3fbb",
    ),
}


@pytest.mark.parametrize("offered", SHOWN)
def test_the_writers_schema_is_what_it_was_to_the_letter(offered):
    shown, digest = SHOWN[offered]
    text = json.dumps(shown(), ensure_ascii=False)
    assert hashlib.sha256(text.encode()).hexdigest() == digest


THINGS = {"thing_rows": {"table": "a.b", "within": "ever"}}


def test_the_writer_writes_no_field_it_is_not_shown():
    """What a thing's rows come to, as a condition, is the code's: refused of the writer, and read
    of a spec the code wrote and stored."""
    written = {"answerable": True, "filters": [{"any_of": [THINGS]}]}
    with pytest.raises(ValidationError, match="server-issued"):
        QuerySpec.model_validate(written, context={"model": True})
    assert QuerySpec.model_validate(written).filters[0].any_of[0].thing_rows.table == "a.b"


def test_a_tree_the_writer_got_wrong_is_told_as_it_was():
    """The places a wrong tree is told by name the model's own checks: none is added."""
    with pytest.raises(ValidationError) as told:
        QuerySpec.model_validate(
            {"answerable": True, "filters": [{"any_of": [], "none_of": []}]},
            context={"model": True},
        )
    places = {str(part) for error in told.value.errors() for part in error["loc"]}
    assert places == {"filters", "0", "Condition", "function-after[_one_node(), ConditionTree]"} | {
        "table",
        "column",
        "op",
    }
