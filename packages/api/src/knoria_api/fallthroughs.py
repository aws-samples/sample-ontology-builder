"""The questions the QuerySpec passed on, gathered by why: what it should learn next.

A question passed on names the shape it could not say, or the kind of failure; the
report counts each, says which later path answered them (or none did) and keeps a few
of the questions themselves.
"""

from collections.abc import Callable

from pydantic import BaseModel

from knoria_api.question_store import Question

# How many of a group's questions the report keeps.
EXAMPLES = 5


class Example(BaseModel):
    question_id: str
    question: str
    asked_at: str
    # The later path that answered it, or "" when none did.
    engine: str
    reason: str


class Group(BaseModel):
    # The shape's name when the spec could not say the question, else "".
    name: str
    kind: str
    count: int
    # queryspec's successors that answered: ontop, direct, or "" for none.
    answered_by: dict[str, int]
    examples: list[Example]


class FallthroughReport(BaseModel):
    asked: int
    passed_on: int
    groups: list[Group]


def report(
    questions: list[Question], merge: Callable[[list[str]], dict[str, str]] | None = None
) -> FallthroughReport:
    """`questions` newest first; `merge` gathers shape names that mean one shape."""
    passed = [
        q
        for q in questions
        if q.answer and q.answer.fallthrough and q.answer.fallthrough[0].engine == "queryspec"
    ]
    shapes = sorted({q.answer.fallthrough[0].shape.strip() for q in passed} - {""})
    named = merge(shapes) if merge and shapes else {s: s for s in shapes}
    groups: dict[tuple[str, str], Group] = {}
    for q in passed:
        first = q.answer.fallthrough[0]
        name = named.get(first.shape.strip(), "") if first.kind == "shape" else ""
        group = groups.setdefault(
            (first.kind, name),
            Group(name=name, kind=first.kind, count=0, answered_by={}, examples=[]),
        )
        engine = (
            q.answer.engine if q.status == "answered" and q.answer.engine != "queryspec" else ""
        )
        group.count += 1
        group.answered_by[engine] = group.answered_by.get(engine, 0) + 1
        if len(group.examples) < EXAMPLES:
            group.examples.append(
                Example(
                    question_id=q.id,
                    question=q.question,
                    asked_at=q.asked_at.isoformat(),
                    engine=engine,
                    reason=first.reason[:300],
                )
            )
    return FallthroughReport(
        asked=len(questions),
        passed_on=len(passed),
        groups=sorted(groups.values(), key=lambda g: (-g.count, g.kind, g.name)),
    )
