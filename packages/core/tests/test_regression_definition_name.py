import pytest
from test_query_semantics import snapshot

from core.query.definition_choice import definition_said_at


@pytest.mark.parametrize(
    "utterance, expected",
    [
        ("Return the regression slope of YLD versus TMP.", True),
        ("Return the regression slope of YLD on TMP.", True),
        ("Return the regression slope of TMP on YLD.", False),
        ("Return the regression slope of YLD on TMPX.", False),
        ("Return the regression slope of YLD.", False),
        ("Show the correlation of YLD versus TMP.", False),
    ],
)
def test_named_slope_preserves_dependent_and_independent_variables(utterance, expected):
    found = definition_said_at(snapshot([]), "YLD-TMP Regression Slope", utterance)
    assert (found is not None) == expected


def test_match_spans_use_the_same_coordinates_as_literal_names():
    utterance = "  Give   the   regression slope of YLD versus TMP."
    found = definition_said_at(snapshot([]), "YLD-TMP Regression Slope", utterance)
    normalized = " ".join(utterance.split()).casefold()
    assert found is not None
    assert normalized[slice(*found)] == "regression slope of yld versus tmp"
