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


@pytest.mark.parametrize(
    "text",
    [
        LINES + "\n- 차이 " + CHANGE,
        LINES + "\nOnly qualifying rows count.\nChange " + CHANGE,
        "差額 " + CHANGE + "\n" + LINES,
    ],
)
def test_same_two_figures_can_be_compared_across_lines(text):
    assert CHANGE not in doubts(text, one_row())
    wrong = text.replace(CHANGE, "58,690,685.73")
    assert "58,690,685.73" in doubts(wrong, one_row())


@pytest.mark.parametrize("suffix", ["건", "kg", "%"])
def test_difference_does_not_support_another_unit(suffix):
    assert doubts("Change " + CHANGE + suffix, one_row())


def test_a_difference_stands_alone_only_if_a_cell_supports_it():
    for source in (pair(), one_row()):
        assert doubts("Increase **" + CHANGE + "**.", source)
        assert doubts("Increase \u2212" + CHANGE, source)
    assert not doubts("Increase **" + CHANGE + "**.", total("change", "Change", "58690685.72"))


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


def test_comparing_an_amount_does_not_allow_conversion_between_lines():
    text = "141,433,202.99 USD\n200,123,888.71 EUR\nChange " + CHANGE + " USD"
    assert CHANGE in doubts(text, one_row())
    assert not doubts(text.replace("EUR", "USD"), one_row())


TURNED = "- 40: 200,123,888.71\n- 30: 141,433,202.99"
IN_DOLLARS = LINES.replace("\n", " USD\n") + " USD"


@pytest.mark.parametrize(
    ("lines", "change", "said", "right"),
    [
        (LINES, "차이는 약 {}입니다.", "5,869만", True),
        (LINES, "차이는 약 {} 원입니다.", "5,870만", True),
        (LINES, "The change is {}.", "58.7 million", True),
        ("- 30: 약 1억 4,143만\n- 40: 약 2억 12만", "차이는 약 {}입니다.", "5,869만", True),
        (LINES, "차이는 약 {}입니다.", "5,896만", False),
        (LINES, "차이는 약 {}입니다.", "5,840만", False),
        (LINES, "The change is {}.", "58.9 million", False),
        # Of the later one from the earlier: a fall says so, and a rise is none.
        (TURNED, "차이는 -{}입니다.", "5,869만", True),
        (TURNED, "차이는 {}입니다.", "5,869만", False),
        (LINES, "차이는 -{}입니다.", "5,869만", False),
        # Of what is counted or weighed, or in another currency.
        (LINES, "차이는 {} 건입니다.", "5,869만", False),
        (LINES, "차이는 {} kg입니다.", "5,869만", False),
        (IN_DOLLARS, "차이는 {} 원입니다.", "5,869만", False),
    ],
)
def test_a_difference_said_with_a_scale_is_held_to_its_digits(lines, change, said, right):
    text = f"{lines}\n기간 조건은 없습니다.\n{change.format(said)}"
    assert (said in doubts(text, one_row())) is not right
    # Two results that are not one comparison give none, with a scale or without.
    assert said in doubts(text, *pair()["part_results"])


def test_one_amount_rounded_to_both_does_not_show_the_two():
    data = one_row()
    data["rows"] = [["141433202.99", "142133202.99"]]
    assert "70만" in doubts("둘 다 약 1억 4,000만입니다.\n차이는 약 70만입니다.", data)
    apart = "- 30: 약 1억 4,143만\n- 40: 약 1억 4,213만\n차이는 약 70만입니다."
    assert "70만" not in doubts(apart, data)


def test_a_scale_the_amounts_do_not_have_is_no_part_of_their_difference():
    data = one_row()
    data["rows"] = [["14143.20", "20012.39"]]
    text = "- 30: 14,143.20\n- 40: 20,012.39\n기간 조건은 없습니다.\n차이는 {}입니다."
    assert "5,869.19" not in doubts(text.format("5,869.19"), data)
    assert "5,869만" in doubts(text.format("5,869만"), data)
