"""A person's question, and their own words answering one asked back, take one limit
(core/query/question_limit): at it they are kept whole, past it refused, never cut. The
screen reads the same file (apps/web/src/lib/question-limit.ts), and its test checks the
API's schema says the same number."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from application.knowledge.evaluation_models import ReferenceInput
from application.knowledge.evaluation_validation import validate_reference
from application.questions.agent_models import TurnInput
from application.questions.question_intake import ClarificationReply, QuestionInput
from application.questions.verified_reference import reference_of
from core.query.question_limit import QUESTION_CHARACTERS
from core.query.scope_selection import PART_CHARACTERS

WEB = Path(__file__).parents[2] / "apps/web/src/lib/question-limit.ts"


def test_the_limit_is_ten_thousand_characters_from_the_file_the_screen_reads():
    assert QUESTION_CHARACTERS == 10_000
    assert "core/query/question_limit.json'" in WEB.read_text("utf-8")
    json_file = Path(__file__).parents[2] / "core/query/question_limit.json"
    assert json.loads(json_file.read_text("utf-8")) == {"characters": QUESTION_CHARACTERS}


@pytest.mark.parametrize("words", ["가" * QUESTION_CHARACTERS, "😀" * QUESTION_CHARACTERS])
def test_a_question_and_own_words_at_the_limit_are_kept_whole(words):
    assert QuestionInput(question=f"  {words}\n").question == words
    assert ClarificationReply(text=words).text == words
    turn = TurnInput(request_id="r" * 16, question=words, reply=ClarificationReply(text=words))
    assert turn.question == words and turn.reply and turn.reply.text == words


def test_past_the_limit_a_question_or_own_words_are_refused_not_cut():
    over = "가" * (QUESTION_CHARACTERS + 1)
    for make in (
        lambda: QuestionInput(question=over),
        lambda: ClarificationReply(text=over),
        lambda: TurnInput(request_id="r" * 16, question=over),
    ):
        with pytest.raises(ValidationError, match="at most 10000 characters"):
            make()


def test_what_a_question_becomes_holds_it_whole():
    """A part of a split question is asked as a question; a confirmed answer's question is
    kept as its reference case: each within the same limit."""
    from packages.application.tests.test_verified_reference import question

    assert PART_CHARACTERS == QUESTION_CHARACTERS
    whole = "가" * QUESTION_CHARACTERS
    confirmed = question().model_copy(update={"question": whole})
    case = validate_reference(reference_of(confirmed))
    assert case.question == whole
    assert ReferenceInput.model_fields["question"].metadata[-1].max_length == QUESTION_CHARACTERS
