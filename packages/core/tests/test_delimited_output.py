import pytest

from core.query.delimited_output import confirmed_text_spec
from core.query.requested_entity import entity_reply_words
from core.query.spec import QuerySpec

ASK = "Show the supplier names as a single comma-separated string."


def made(asked=ASK, separator=", ", form="list", **output):
    return QuerySpec.model_validate(
        dict(
            answerable=True,
            measures=[
                dict(
                    table="over",
                    aggregation="list",
                    column="d0",
                    label="Suppliers",
                    separator=separator,
                )
            ],
            outputs=[dict(asked=asked, column="Suppliers", form=form, **output)],
        )
    )


def read(q, words=ASK, replies=()):
    with entity_reply_words(list(replies), question=words):
        return confirmed_text_spec(q, words)


def test_delimited_text_is_a_scalar_and_the_calculation_is_preserved():
    q = made()
    r = read(q)
    assert r.outputs[0].form == "value"
    assert r.measures == q.measures
    assert q.outputs[0].form == "list"


@pytest.mark.parametrize(
    "spec,words,replies",
    [
        (made(), "Show a JSON array of supplier names.", ()),
        (made(), ASK, ("Actually, use a JSON array.",)),
        (made(), ASK, ("Change the separator to a semicolon.",)),
        (made(separator=";"), ASK, ()),
        (made(keys=["id"]), ASK, ()),
        (made(form="object"), ASK, ()),
        (made(asked="supplier names"), ASK, ()),
        (made(), "Do not show supplier names as a single comma-separated string.", ()),
    ],
)
def test_conflicts_and_unproven_shapes_stay_with_normal_validation(spec, words, replies):
    assert read(spec, words, replies) is spec
