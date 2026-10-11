"""What a question's conversation holds for it: the turns before it, said
as the model reads them, and the members of a family the person already chose.
"""

from application.questions.question_store import Question
from core.query.alike_tables import EACH


def history_of(turns: list[Question], question: Question) -> list[dict[str, str]]:
    """The conversation's turns before `question` it is read in the light of, the last
    four answered, clarified or chatted: a turn that says nothing is left out, since the
    model refuses a request holding an empty text block."""
    internal = {part for q in turns if q.status == "chat" and q.parts for part in q.parts}
    return [
        turn
        for q in turns
        if q.asked_at < question.asked_at
        and q.status in {"answered", "clarified", "chat"}
        and not q.agent_turn_id
        and q.id not in internal
        for turn in [{"question": q.question, "summary": _summary(q)}]
        if turn["summary"].strip() and turn["question"].strip()
    ][-4:]


def chosen_of(turns: list[Question], question: Question) -> list[str]:
    """The tables the person picked, oldest first, answering a choice asked back earlier in
    this conversation (an option referring to one table): a later question naming no
    member of that family is answered from it (alike_tables.family_choice), said so.
    Conversation state, never knowledge; and only a table of the view the question is
    read with is ever taken (the snapshot is the person's)."""
    asked = {q.id: q for q in turns}
    found: list[str] = []
    for q in sorted(turns, key=lambda t: t.asked_at):
        reply = q.term_answer
        if q.asked_at > question.asked_at or reply is None or reply.option is None:
            continue
        before = asked.get(reply.question_id)
        clarification = before.answer.clarification if before and before.answer else None
        if clarification is None or clarification.kind != "choice":
            continue
        if not 0 <= reply.option < len(clarification.options):
            continue
        tables = [r.table for r in clarification.options[reply.option].refers if r.table]
        if len(tables) == 1:
            found.append(tables[0])
        elif tables:
            # "범위마다 따로 보기": every member apart (alike_tables.EACH).
            found.append(EACH + ",".join(sorted(tables)))
    return found


def _summary(question: Question) -> str:
    """What an earlier turn answered, for reading the next question in its light."""
    found = question.answer
    if question.status == "chat":
        # A reply in words: what it said, never the spec it was written in.
        return found.message.strip() if found else ""
    if found is None or found.spec is None:
        # A turn with no spec (a later path's answer, a clarified one): its words, else what
        # it showed; "" when it said nothing, and the turn is left out (_earlier).
        said = (found.message if found else question.error).strip()
        if said or found is None:
            return said
        shown = (
            f"답: 컬럼 {', '.join(found.columns)} / {len(found.rows)}행" if found.columns else ""
        )
        return shown
    spec = found.spec
    parts = [
        "측정: " + ", ".join(m.label for m in spec.measures),
        *(["기준: " + ", ".join(d.label for d in spec.dimensions)] if spec.dimensions else []),
        *([f"기간: {spec.period.start}~{spec.period.end}"] if spec.period else []),
        *([f"가정: {spec.reason}"] if spec.reason else []),
    ]
    return " / ".join(parts)
