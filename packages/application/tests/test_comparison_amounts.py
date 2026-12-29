"""A difference in prose needs two amounts from one comparison."""

from copy import deepcopy

import pytest

from application.questions.agent_figures import results_read
from packages.application.tests.test_agent_figures import transcript


def total(key, label, amount):
    return dict(
        project_id="p",
        conversation_id="c",
        knowledge_version=3,
        question_id=key,
        status="answered",
        engine="queryspec",
        rows=[[amount]],
        columns=[label],
        column_types=["decimal(38,2)"],
        total_rows=1,
        rows_available=1,
    )


def pair():
    return dict(
        project_id="p",
        conversation_id="c",
        knowledge_version=3,
        question_id="pair",
        status="split",
        parts=["l", "r"],
        part_results=[total("l", "Amount", "141433202.99"), total("r", "Amount", "200123888.71")],
        sum_comparison=dict(base_part=1, alternative_part=2, alternative_minus_base="58690685.72"),
    )


def one_row():
    data = total("both", "Amount under 30", "141433202.99")
    data["columns"].append("Amount under 40")
    data["column_types"] *= 2
    data["rows"][0].append("200123888.71")
    return data


def doubts(text, *given):
    before = deepcopy(given)
    results, _ = results_read(transcript(*given), "Compare the payments")
    assert before == given
    return [d.said for d in results.doubts(text)]


LINES = "- 30: 141,433,202.99\n- 40: 200,123,888.71"
CHANGE = "58,690,685.72"


@pytest.mark.parametrize("source", [pair, one_row])
@pytest.mark.parametrize(
    "text",
    [
        LINES + "\n- 차이 " + CHANGE,
        LINES + "\nOnly qualifying rows count.\nChange " + CHANGE,
        "差額 " + CHANGE + "\n" + LINES,
    ],
)
def test_same_two_figures_can_be_compared_across_lines(source, text):
    assert CHANGE not in doubts(text, source())
    wrong = text.replace(CHANGE, "58,690,685.73")
    assert "58,690,685.73" in doubts(wrong, source())


@pytest.mark.parametrize("suffix", ["건", "kg", "%"])
def test_difference_does_not_support_another_unit(suffix):
    assert doubts("Change " + CHANGE + suffix, pair())


def test_a_recomputed_declared_amount_can_lead_without_repeating_the_totals():
    assert not doubts("Increase **" + CHANGE + "**.", pair())
    assert doubts("Increase \u2212" + CHANGE, pair())
    assert doubts("Increase " + CHANGE, one_row())


@pytest.mark.parametrize(
    "field,value",
    [
        ("project_id", "other"),
        ("conversation_id", "other"),
        ("knowledge_version", 4),
        ("question_id", "l"),
        ("status", "running"),
        ("withheld", True),
        ("unconfirmed", True),
        ("period", {"start": "2001-01-01"}),
        ("truncated", True),
        ("rows_available", 2),
        ("column_types", ["double"]),
        ("columns", ["Tax"]),
        ("column_readings", ["percent"]),
        ("rows", [["200123888.70"]]),
        ("rows", [["200123888.71"], ["0"]]),
    ],
)
def test_invalid_evidence_cannot_prove_a_standalone_delta(field, value):
    source = pair()
    source["part_results"][1][field] = value
    assert doubts("Increase " + CHANGE, source)


def test_forged_difference_or_inverted_role_gives_no_new_evidence():
    source = pair()
    source["sum_comparison"]["alternative_minus_base"] = "58888888.99"
    assert doubts("Increase 58,888,888.99", source)
    assert doubts("Increase " + CHANGE, source)
    source["sum_comparison"].update(base_part=2, alternative_minus_base="58690685.72")
    assert doubts("Increase " + CHANGE, source)


def test_no_cross_turn_or_section_or_column_arithmetic():
    assert doubts(LINES + "\nChange " + CHANGE, *pair()["part_results"])
    assert doubts(LINES + "\n\x1e\nChange " + CHANGE, one_row())
    source = one_row()
    source["columns"][1] = "Other under 40"
    assert doubts(LINES + "\nChange " + CHANGE, source)


@pytest.mark.parametrize(
    "bad",
    [
        "200,123,888.71 \u2212 141,433,202.99 = 58,690,685.73",
        "200,123,888.71 \u2212 141,433,202.99 = -58,690,685.72",
        "141,433,202.99 \u2212 200,123,888.71 = 58,690,685.72",
    ],
)
def test_false_subtraction_is_not_evidence(bad):
    assert doubts(bad, one_row())


def test_calculated_amounts_never_supply_an_exchange_rate():
    mixed = "200,123,888.71 USD less 141,433,202.99 KRW gives 58,690,685.72 USD."
    assert doubts(mixed, pair())
    assert not doubts(mixed.replace("KRW", "USD"), pair())


def test_shown_decimal_rejects_a_cent_even_on_large_totals():
    amount = total("d", "Difference", "58690685.72")
    assert doubts("58,690,685.73", amount)
    assert not doubts("58,690,685.72", amount)
    assert not doubts("58,690,685.7", amount)


def test_exact_subtraction_with_negative_result_and_unrelated_chained_arithmetic():
    data = one_row()
    assert not doubts("141,433,202.99 - 200,123,888.71 = -58,690,685.72", data)
    assert not doubts("200,123,888.71 - 141,433,202.99 = 58,690,685.72", data)


def test_only_the_two_operands_need_to_share_a_currency():
    data = one_row()
    text = (
        "200,123,888.71 USD less 141,433,202.99 USD gives "
        "58,690,685.72 USD and 900원 stays the same."
    )
    assert not doubts(text, data, total("tax", "Tax", "900"))
    assert CHANGE not in doubts(LINES + "\nChange " + CHANGE + "USD", data)
    for suffix in [" kg", " 건"]:
        assert CHANGE in doubts(LINES + "\nChange " + CHANGE + suffix, data)
    assert doubts("141,433,202.99원\n200,123,888.71 USD\nChange " + CHANGE + " USD", data)


def test_hidden_parent_cannot_grant_a_comparison():
    result = dict(status="split", withheld=True, part_results=[one_row()])
    assert CHANGE in doubts(LINES + "\nChange " + CHANGE, result)


def test_named_result_does_not_allow_conversion_between_lines():
    text = "141,433,202.99 USD\n200,123,888.71 EUR\nChange " + CHANGE + " USD"
    assert CHANGE in doubts(text, pair())
    assert not doubts(text.replace("EUR", "USD"), pair())
