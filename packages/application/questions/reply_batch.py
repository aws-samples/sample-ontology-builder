"""Validate reviewed per-question choices; never infer a shared customer scope."""

from __future__ import annotations

from typing import TYPE_CHECKING

from application.questions.question_store import Question
from application.refusals import Refused
from core.query.scope_selection import selected_parts

if TYPE_CHECKING:
    from application.questions.agent_models import ClarificationBatchItem


def validate_batch_item(
    question: Question,
    item: ClarificationBatchItem,
    *,
    allow_clarified: bool = False,
) -> None:
    if question.withheld:
        raise Refused(403, "현재 권한으로 확인 질문에 답할 수 없습니다.")
    allowed = {"needs_clarification", "clarified"} if allow_clarified else {"needs_clarification"}
    answer = question.answer
    if question.id != item.question_id or question.status not in allowed or answer is None:
        raise Refused(409, "확인 질문의 상태가 바뀌었습니다. 다시 확인해 주세요.")
    if (
        answer.knowledge_version != item.knowledge_version
        or answer.clarification != item.clarification
        or answer.scope_selection != item.scope_selection
    ):
        raise Refused(409, "선택지가 바뀌었습니다. 내용을 다시 확인해 주세요.")
    reply = item.reply
    if reply.scope_selection_id is not None:
        if answer.scope_selection is None:
            raise Refused(422, "이 확인 질문에는 조회 항목 선택이 없습니다.")
        try:
            selected_parts(
                answer.scope_selection, reply.scope_selection_id, reply.selected_parts or []
            )
        except ValueError as error:
            raise Refused(422, "제시된 조회 항목 중에서 선택해 주세요.") from error
        return
    if (reply.option is not None) == bool(reply.text):
        raise Refused(422, "선택지 또는 직접 입력 중 하나로 답해 주세요.")
    if reply.option is not None and not 0 <= reply.option < len(item.clarification.options):
        raise Refused(422, "없는 선택지입니다.")
    if reply.remember and item.clarification.kind != "term":
        raise Refused(422, "조회 범위 선택은 용어로 기억할 수 없습니다.")
