"""The conditions a question states by a number and a comparison ("35레벨 이상", "5만 개
이상", "14일 이상 미접속") that a spec holds nowhere: sent back once, as a spec that does
not compile is.

A number said with a comparison is a condition the person set; a spec reading the question
holds it somewhere (a filter, a row set, a window, a bucket, a threshold), as a number. One
it holds nowhere was dropped, and its figure is another population's (2026-11-28: a
returning user's 14 days absent read as the metric's own definition). Which words are such
a condition, and the number they compare, are the writer's to list (QuerySpec.stated, kind
number: its words, and its value with its units multiplied out); each is checked to be the
question's words, and its value is looked for in the rest of the spec. No word of the
question is read here as a number, a unit or a comparison (dates, periods and a top N are
not listed so: their own checks see them). Only said, never inferred: a condition worded
without a number is not looked for.
"""

import json
import re

from core.query.plan.periods import said_in
from core.query.spec import QuerySpec

_NUMBER = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?!\w)")


def stated(question: str, spec: QuerySpec) -> list[tuple[str, float]]:
    """Each condition the writer listed as stated by a number in the question (its words
    the question's): its words and its value."""
    return [
        (s.quote, s.value)
        for s in spec.stated
        if s.kind == "number" and s.value is not None and said_in(s.quote, question)
    ]


def dropped(question: str, spec: QuerySpec) -> list[str]:
    """The stated conditions whose value the spec holds nowhere (as any number in it, its
    list of what the question states aside)."""
    conditions = stated(question, spec)
    if not conditions or not spec.answerable:
        return []
    written = spec.model_dump(mode="json", exclude={"stated"})
    held = {float(found) for found in _NUMBER.findall(json.dumps(written, ensure_ascii=False))}
    return [words for words, value in conditions if value not in held]


def repair(missing: list[str]) -> str:
    """What the model is told when the spec lost a condition the question stated."""
    return (
        "질문이 숫자로 말한 조건이 스펙 어디에도 없습니다: "
        + ", ".join(f"'{words}'" for words in missing)
        + ". 이 조건을 그 값 그대로 filters, rows_in, 측정의 filters·window 등 알맞은 곳에 "
        "적으세요. 정말 적을 수 없는 조건이면 answerable=false로 그 이유를 적으세요."
    )
