"""The conditions a question states by a number and a comparison ("35레벨 이상", "5만 개
이상", "14일 이상 미접속") that a spec holds nowhere: sent back once, as a spec that does
not compile is.

A number said with one of these words is a condition the person set; a spec reading the
question holds it somewhere (a filter, a row set, a window, a bucket, a threshold), as
a number. One it holds nowhere was dropped, and its figure is another population's
(2026-11-28: a returning user's 14 days absent read as the metric's own definition).
Numbers said otherwise (dates, periods, top N) are not read here: their own checks see
them. Only said, never inferred: a condition worded without a number is not looked for.
"""

import json
import re

from core.query.spec import QuerySpec

_UNITS = {"만": 10_000, "천": 1_000, "억": 100_000_000}

# A number, its Korean unit, a counter word, and the comparison it is said with.
_CONDITION = re.compile(
    r"(?<![\d.])(\d[\d,]*(?:\.\d+)?)\s*(만|천|억)?\s*"
    r"(?:개|레벨|원|명|회|건|일|시간|분|%|퍼센트)?\s*"
    r"(이상|이하|미만|초과|넘게|넘는|넘은)"
)

_NUMBER = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?!\w)")


def stated(question: str) -> list[tuple[str, float]]:
    """Each condition the question states by a number: its words and its value."""
    return [
        (
            match.group(0),
            float(match.group(1).replace(",", "")) * _UNITS.get(match.group(2) or "", 1),
        )
        for match in _CONDITION.finditer(question)
    ]


def dropped(question: str, spec: QuerySpec) -> list[str]:
    """The stated conditions whose value the spec holds nowhere (as any number in it)."""
    conditions = stated(question)
    if not conditions or not spec.answerable:
        return []
    held = {
        float(found)
        for found in _NUMBER.findall(json.dumps(spec.model_dump(mode="json"), ensure_ascii=False))
    }
    return [words for words, value in conditions if value not in held]


def repair(missing: list[str]) -> str:
    """What the model is told when the spec lost a condition the question stated."""
    return (
        "질문이 숫자로 말한 조건이 스펙 어디에도 없습니다: "
        + ", ".join(f"'{words}'" for words in missing)
        + ". 이 조건을 그 값 그대로 filters, rows_in, 측정의 filters·window 등 알맞은 곳에 "
        "적으세요. 정말 적을 수 없는 조건이면 answerable=false로 그 이유를 적으세요."
    )
