"""What has become of the questions a definition asked before it was told the rows of a rule
(core/documents/asked_before.py): what the call is shown, and what of its answer stands."""

import json
from typing import Any

import pytest

from core.documents import asked_before as module
from core.documents.asked_before import Became, RuleTold, open_still, read, request
from core.documents.open_answers import Question

# Of each language: a rule with its rows, the question they answer and one they do not, and that
# one asked again in other words.
TOLD = {
    "en": ("A cart on trial is in none of our figures.", ("carts on trial", "Which are they?"),
           ("carts lent out", "Are they counted?"), ("lent carts", "Does a lent cart count?")),
    "ko": ("시험 중인 수레는 어느 집계에도 넣지 않는다.", ("시험 중인 수레", "어느 것입니까?"),
           ("빌려준 수레", "집계에 넣습니까?"), ("대여", "빌려준 수레도 셉니까?")),
    "ja": ("試験中の荷車は、どの集計にも入れない。", ("試験中の荷車", "どれですか。"),
           ("貸した荷車", "集計に入れますか。"), ("貸出", "貸した荷車も数えますか。")),
}  # fmt: skip
ROWS = "cart.trial = true"


def became(*each: dict[str, Any]) -> Became:
    return Became.model_validate({"questions": [*each]})


def by(quote: str, n: int = 1) -> dict[str, Any]:
    return {"n": n, "quote": quote}


@pytest.mark.parametrize("lang", TOLD)
def test_the_rules_with_their_rows_are_shown_beside_what_was_asked_and_is(lang: str):
    says, first, second, later = TOLD[lang]
    rules = [RuleTold(says, "", ROWS), RuleTold("Lent: none.", "2. Lent: none.", "cart.lent = 1")]
    about = {"word": "Load", "definition": "Load: the metres.", "document": "Guide.pdf"}
    sent = request(
        about, rules, [Question(*first), Question(second[0], "")], [Question(*later)], "synthetic"
    )
    [message] = sent["messages"]
    assert json.loads(message["content"][0]["text"]) == about | {
        "rules": [
            {"n": 1, "says": says, "rows": ROWS},
            {"n": 2, "says": "Lent: none.", "quote": "2. Lent: none.", "rows": "cart.lent = 1"},
        ],
        "before": [
            {"n": 1, "about": first[0], "asks": first[1]},
            {"n": 2, "about": second[0]},
        ],
        "now": [{"n": 1, "about": later[0], "asks": later[1]}],
    }
    assert sent["toolConfig"]["toolChoice"] == {"tool": {"name": module.TOOL}}
    assert says in message["content"][0]["text"]  # as it is written, not by its code points


@pytest.mark.parametrize("lang", TOLD)
def test_what_a_rule_s_own_words_or_rows_answer_is_open_no_more(lang: str):
    says, *_ = TOLD[lang]
    rules = [RuleTold("Another.", "", "cart.old = 1"), RuleTold(says, f"4) {says}", ROWS)]
    for words in (says, ROWS, "CART.trial  = TRUE", f"4) {says[:9]}"):
        said = became({"question": 1, "by": [by(words, 2)]}, {"question": 2})
        assert open_still(said, rules, 2, 0) == [1], words


@pytest.mark.parametrize(
    "one",
    [
        {},  # it is open, the model says
        {"by": [by("cart.lent = 1")]},  # words that are no rule's
        {"by": [by(ROWS), by("cart.lent = 1")]},  # one of two
        {"by": [by(ROWS, 2)]},  # those of another rule
        {"by": [by(ROWS, 3)]},
        {"by": [by("cart.old = 1", 0)]},
        {"by": [by("")]},
        {"same_as": 2},  # none that is asked now
        {"same_as": -1},
    ],
)
def test_what_nothing_shown_answers_or_asks_again_is_open(one: dict[str, Any]):
    rules = [RuleTold(TOLD["en"][0], "", ROWS), RuleTold("Another.", "", "cart.old = 1")]
    assert open_still(became({"question": 1} | one), rules, 1, 1) == [0]


def test_one_that_is_asked_again_is_open_no_more_and_one_not_told_of_is():
    rules = [RuleTold(TOLD["en"][0], "", ROWS)]
    said = became({"question": 2, "same_as": 1}, {"question": 7, "by": [by(ROWS)]})
    assert open_still(said, rules, 3, 1) == [0, 2]
    # Told of twice, it is open unless both say what has become of it.
    twice = [{"question": 1, "same_as": 1}, {"question": 1, "by": [by(ROWS)]}, {"question": 1}]
    assert open_still(became(*twice[:2]), rules, 1, 1) == []
    assert open_still(became(*twice), rules, 1, 1) == [0]
    assert open_still(became(), [], 2, 0) == [0, 1]


class Model:
    def __init__(self, content: dict[str, Any]):
        self.content = content

    def converse(self, **_: Any) -> dict[str, Any]:
        return {"output": {"message": {"content": [self.content]}}}


def test_a_model_that_does_not_say_has_said_nothing():
    asked = request({"word": "Load"}, [], [Question("carts", "")], [], "synthetic")
    said = {"questions": [{"question": 1, "same_as": 1}]}
    use = {"toolUse": {"name": module.TOOL, "input": said}}
    assert read(Model(use), asked) == became({"question": 1, "same_as": 1})
    assert read(Model({"text": "Both are open."}), asked) is None
    assert read(Model({"toolUse": {"name": module.TOOL, "input": {"all": "open"}}}), asked) is None
