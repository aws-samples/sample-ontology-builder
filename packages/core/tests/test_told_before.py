"""What the person told of one question, in the review of the next (query/review.py): an answer
given about the question before is marked so, and the follow-up's rule says SQL may leave it
where this question's own words ask otherwise. Told of this question, or of no question before
one that was answered, the review is asked as it always was. Synthetic."""

import json
from datetime import date

import pytest
from test_found_none import COUNTED, UNSAID, YES, Model
from test_review_with_documents import RULE, direct, given, read, sent

from core.analysis.athena import QueryResult
from core.prompts import text
from core.query.answer import answer
from core.query.path import Path
from core.query.previous_answer import PreviousAnswer, UnansweredRequest, following
from core.query.previous_answer import payload as previous_payload
from core.query.review import TOLD_OF
from core.query.told_parts import told_before, told_with

# "What does busy mean?" and "by which day?", asked of the first question; "what is large?" of
# the one after it.
APART = {"term": "busy", "meaning": "Three orders or more, and keep each store apart."}
DAY = {"term": "day", "meaning": "The day the order was placed."}
LARGE = {"term": "large", "meaning": "Above 500."}
BEFORE = PreviousAnswer(
    question="Which stores were busy, by day?",
    engine="direct",
    sql="SELECT store_id FROM shop.orders GROUP BY store_id HAVING COUNT(*) >= 3",
    columns=("store",),
)
SAID = text("query/follow-up/told-before")
DOUBT = {"answers": False, "kind": "figure", "problem": "It totals what was to be kept apart."}


def reviewed(told, *, earlier=(), previous=BEFORE, unanswered=None, model=None, **more):
    """What each reading of the review was sent."""
    model = model or Model(UNSAID, YES)
    with told_with(told, earlier=earlier), following(previous, unanswered=unanswered):
        read(model, told=told, **more)
    return [sent(request) for request in model.reviewed]


def test_an_answer_told_of_the_question_before_is_marked_and_said_what_it_holds():
    [asked] = reviewed([APART, LARGE], earlier=["busy"])
    assert asked["told"] == [APART | TOLD_OF, LARGE]
    with following(BEFORE):
        rule = previous_payload("review")["previous_answer"]["rule"]
    assert asked["previous_answer"]["rule"] == f"{rule} {SAID}"
    # Nothing else of what is sent changes.
    [plain] = reviewed([APART, LARGE])
    assert plain["previous_answer"]["rule"] == rule and plain["told"] == [APART, LARGE]
    plain["previous_answer"]["rule"], plain["told"] = f"{rule} {SAID}", asked["told"]
    assert json.dumps(plain) == json.dumps(asked)


def test_each_answer_told_before_is_marked():
    [asked] = reviewed([APART, DAY], earlier=["day", "busy"])
    assert asked["told"] == [APART | TOLD_OF, DAY | TOLD_OF]


@pytest.mark.parametrize(
    ("told", "earlier", "before"),
    [
        ([LARGE], [], {}),  # told of this question alone
        ([LARGE], ["busy"], {}),  # what was told before is no longer in hand
        (None, ["busy"], {}),  # nothing told
        ([APART], ["busy"], {"previous": None}),  # no question before it was answered
        # The one before was given no answer: what was told of it is this one's too.
        ([APART], ["busy"], {"previous": None, "unanswered": UnansweredRequest("q", ())}),
    ],
    ids=["this question's", "not in hand", "none", "first", "unanswered before"],
)
def test_with_none_told_of_an_answered_question_the_review_is_asked_as_it_was(
    told, earlier, before
):
    [asked] = reviewed(told, earlier=earlier, **before)
    [plain] = reviewed(told, **before)
    assert json.dumps(asked) == json.dumps(plain)
    assert SAID not in json.dumps(asked) and "told_of" not in json.dumps(asked)


def test_a_doubt_read_again_with_the_documents_is_told_the_same():
    first, again = reviewed(
        [APART], earlier=["busy"], model=Model(UNSAID, DOUBT, YES), documents=[RULE]
    )
    assert first["told"] == [APART | TOLD_OF]
    assert again == first | {
        "document_rules": [RULE],
        "doubt": {k: v for k, v in DOUBT.items() if k != "answers"},
    }


def test_the_words_told_before_are_known_only_while_the_question_is_answered():
    assert told_before() == frozenset()
    with told_with([APART, LARGE], earlier=["busy", "gone"]):
        assert told_before() == {"busy"}
    assert told_before() == frozenset()


class Heard(Model):
    """Keeps what its writer was sent as well."""

    def __init__(self, *given):
        super().__init__(*given)
        self.written = []

    def converse(self, **request):
        if request["toolConfig"]["tools"][0]["toolSpec"]["name"] == "record_query":
            self.written.append(request)
        return super().converse(**request)


@pytest.mark.parametrize("path", ["queryspec", "direct"])
def test_whichever_path_answers_a_follow_up_its_review_is_told_so(path):
    spec = COUNTED if path == "queryspec" else UNSAID
    large = "SELECT DISTINCT o.store_id FROM shop.orders AS o WHERE o.amount > 500"

    def asked(**more):
        model = Heard(spec, YES)
        with following(BEFORE):
            found = answer(
                "Which stores took large orders?", given(), client=model, model_id="m",
                run_sql=lambda *_: QueryResult(["store", "orders"], [["1", "3"]], 0),
                today=date(2026, 4, 1), later=[Path("direct", lambda *_: direct(large, [["1"]]))],
                check=True, answered=[APART, LARGE], **more,
            )  # fmt: skip
        assert (found.status, found.engine) == ("answered", path), found.message
        [review] = model.reviewed
        return sent(review), model.written

    marked, written = asked(told_earlier=["busy"])
    told = {t["term"]: t for t in marked["told"]}
    assert told["busy"]["told_of"] == TOLD_OF["told_of"] and "told_of" not in told["large"]
    assert marked["previous_answer"]["rule"].endswith(SAID)
    # Its writer is sent what it always was.
    _, plain = asked()
    assert [r["messages"] for r in written] == [r["messages"] for r in plain]
