"""A reply to a question back is read into its term whatever the model's draft of it
(terms._draft), and the question is answered with the person's words in hand. As recorded
(BIRD-Interact museum_4, dviab1, 2026-12-11): a reply in words to a document's definition
offered, its draft's synonyms written as one text, ended the run with no answer
(question_runner._answered, question_terms._learn, terms.term_from_text: "1 validation
error for TermDraft synonyms Input should be a valid list"). The ask and the reply are the
recorded words, the ask cut where the record cut it; of the draft only its synonyms are as
recorded, the log holding the field that failed alone."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_follow_up_base import Learning, snapshot, turn

from application.questions.question_store import TermAnswer
from application.questions.question_terms import answered_words
from core.query.answer import Answer
from core.query.spec import Clarification, Option
from core.query.told_parts import reply_of

ASKED = (
    "The document 'museum.txt' defines 'Conservation Budget Crisis': A conservation budget "
    "crisis occurs when CBE is below 0.5 and at least one artifact has ConserveStatus "
    "'Critical' and BudgetAllocStatus 'Insufficient'. Is that what 'Budget Crisis' means in "
    "your question? If not: Two terms here aren't defined in the catalog, so I need them "
    "from you. (1) What are the criteria for a dynasty to count as a 'Budget Crisis'? For "
    "example, a cut-off on the insufficient-funding count, on its share of artifacts, or on "
    "the budget efficiency value. (2) How is the 'budget efficiency value' computed, and "
    "from which values and combined how?"
)
DOCUMENT = "'Conservation Budget Crisis' in the document 'museum.txt'"
REPLY = (
    "Yes, 'Budget Crisis' means the Conservation Budget Crisis from that document. A dynasty "
    "is in Budget Crisis when its budget efficiency (CBE) is below 0.5 and at least one of "
    "its artifacts has conservation status 'Critical' with insufficient budget allocation. "
    "Otherwise it is 'Within Budget'.\n\nThe budget efficiency value is the Conservation "
    "Budget Efficiency (CBE). For each artifact, multiply its conservation priority index "
    "(CPI) by its budget ratio, which is the share of that artifact's budget records that "
    "are adequately funded. Add those up across the dynasty's artifacts and divide by the "
    "number of artifacts.\n\nThe 'total priority score' is the sum of the Conservation "
    "Priority Index (CPI) over the dynasty's artifacts. CPI is (historical significance "
    "rating + research value rating + cultural score) \u00d7 (10 \u2212 conservation status "
    "number) ÷ 30. The status numbers are Excellent=1, Good=3, Fair=5, Poor=7, Critical=10."
)


class Recorded:
    """A model client writing `draft` as every term's, each request kept."""

    def __init__(self, draft: dict) -> None:
        self.draft, self.calls = draft, []

    def converse(self, **request):
        self.calls.append(request)
        return {
            "output": {"message": {"content": [{"toolUse": {"input": self.draft}}]}},
            "usage": {"inputTokens": 1, "outputTokens": 1},
        }


def test_a_reply_whose_draft_writes_its_synonyms_as_one_text_is_learned_and_answered_with():
    clarification = Clarification(
        term="Budget Crisis", question=ASKED, options=[Option(label=DOCUMENT)]
    )
    asked = turn(
        1,
        status="clarified",
        answer=Answer(
            question="question 1",
            status="needs_clarification",
            clarification=clarification,
            knowledge_version=1,
        ),
    )
    reply = turn(2, question="question 1", term_answer=TermAnswer(question_id="q1", text=REPLY))
    model = Recorded(
        {
            "meaning": "A dynasty whose budget efficiency is below 0.5 with a critical artifact",
            "synonyms": "Conservation Budget Crisis",
        }
    )
    learning = Learning([asked, reply])
    learning.model_client = lambda: model  # type: ignore[method-assign]
    learning.model_id = "m"
    _, found, words = learning._learn(reply, snapshot())
    # Asked its structure too, as recorded (the reply writes numbers: HeldDraft).
    schema = model.calls[0]["toolConfig"]["tools"][0]["toolSpec"]["inputSchema"]["json"]
    assert "condition" in schema["properties"]
    assert (found.term, found.synonyms) == ("Budget Crisis", ["Conservation Budget Crisis"])
    (word,) = answered_words(words, learning._replies(reply))
    assert reply_of(word["meaning"]) == " ".join(REPLY.split())
