"""A stored relationship choice resumes its exact spec without another model guess.

One answered by its own name is chosen as one clicked is: no more is said than which. Any other
words are read, and the question written again with them (question_terms._term), the relationship
they take kept by the code (core.query.chosen_relationship).
"""

from collections.abc import Sequence

from application.questions.question_store import Question
from application.refusals import Refused
from core.knowledge.model import KnowledgeSnapshot
from core.query.chosen_relationship import named
from core.query.join_choice import apply
from core.query.plan.errors import PlanRefusal
from core.query.spec import QuerySpec


def selected_spec(
    question: Question, turns: Sequence[Question], snapshot: KnowledgeSnapshot
) -> QuerySpec | None:
    reply = question.term_answer
    if reply is None:
        return None
    previous = next((turn for turn in turns if turn.id == reply.question_id), None)
    if previous is None or previous.withheld or previous.answer is None:
        return None
    asking = previous.answer.clarification
    if asking is None or not any(option.join_path for option in asking.options):
        return None
    option = reply.option
    if option is None and reply.text and (option := named(asking, reply.text)) is None:
        # Answered in words, not by a pick (none of the routes, perhaps): the question is
        # read again with them, as a word asked back is (question_terms._term).
        return None
    if (
        previous.project_id != question.project_id
        or previous.conversation_id != question.conversation_id
        or previous.asked_by != question.asked_by
        or previous.question != question.question
        or previous.answer.spec is None
        or option is None
        or not 0 <= option < len(asking.options)
    ):
        raise Refused(422, "없는 선택지입니다.")
    choice = asking.options[option].join_path
    if choice is None:
        raise Refused(422, "없는 선택지입니다.")
    try:
        return apply(snapshot, previous.answer.spec, choice)
    except KeyError, ValueError, PlanRefusal:
        if reply.option is None:
            return None  # What it says still reads the question again.
        # A stale choice must never pick a different relationship automatically.
        raise Refused(409, "조회 범위 선택지가 바뀌었습니다. 다시 확인해 주세요.") from None
