"""The conditions a question states by a number and a comparison ("35레벨 이상", "5만 개
이상", "14일 이상 미접속") that a spec holds nowhere: sent back once, as a spec that does
not compile is.

A number said with a comparison is a condition the person set; a spec reading the question
holds it somewhere (a filter, a row set, a window, a bucket, a threshold), as a number. One
it holds nowhere was dropped, and its figure is another population's (2026-11-28: a
returning user's 14 days absent read as the metric's own definition). Which words are such
a condition, and the number they compare, are the writer's to list (QuerySpec.stated, kind
number: its words, and its value with its units multiplied out); each is checked to be the
question's words, and its value is looked for in the rest of the spec, or is a measure's
own (Measure.stated: the number its metric's reading is picked at). A length of time since a
day ("not logged in for 90 days") is held by the day a condition compares with, counted from
the day asked (counted_days). No word of the question is read here as a number, a unit or a
comparison (dates, periods and a top N are not listed so: their own checks see them). Only
said, never inferred: a condition worded without a number is not looked for.
"""

import json
import re
from collections import Counter
from collections.abc import Collection

from core.query.counted_days import counted_by, days_kept_by
from core.query.kept_units import as_written
from core.query.plan.periods import said_in
from core.query.spec import QuerySpec, Stated

_NUMBER = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?!\w)")


def numbers(question: str, spec: QuerySpec) -> dict[int, Stated]:
    """The conditions the writer listed as stated by a number in the question (QuerySpec.stated,
    kind number, a value written), by their places in the list: those whose words are the
    question's (said_in). The one check of a number's quote; every reader of a stated number
    reads these (a measure's threshold by its places, metric_choice.said_quantities)."""
    return {
        place: s
        for place, s in enumerate(spec.stated)
        if s.kind == "number" and s.value is not None and said_in(s.quote, question)
    }


def dropped(question: str, spec: QuerySpec, in_units: Collection[float] = ()) -> list[str]:
    """The stated conditions whose value the spec holds nowhere (as any number in it, its
    list of what the question states and its measures' places in that list aside). A number
    a measure compares its own column with (Measure.stated) is that measure's: its reading
    holds it (metric_choice.threshold_choice). One only a day of its conditions holds
    (counted_days) is held once: said of two things, one of them may be no length of time.
    `in_units`: those it holds in the unit a column is kept in, as the question's words would
    give them (kept_units.numbers_given: 500, of a column of cents compared with 50000)."""
    conditions = numbers(question, spec)
    if not conditions or not spec.answerable:
        return []
    # What it lists of the question's words (stated, outputs), or of a document's rule it
    # does not hold (rules_unheld), holds none of its numbers; nor does what code turns a unit
    # by (kept_units).
    aside = {"stated", "outputs", "rules_unheld"}
    written = as_written(spec).model_dump(mode="json", exclude=aside)
    measures = [*written["measures"], *((written["over"] or {}).get("measures") or [])]
    for measure in measures:
        del measure["stated"]
    held = {float(found) for found in _NUMBER.findall(json.dumps(written, ensure_ascii=False))}
    held.update(in_units)
    of_measures = {
        place
        for m in (*spec.measures, *(spec.over.measures if spec.over else ()))
        for place in m.stated
    }
    missing = [
        s for place, s in conditions.items() if place not in of_measures and s.value not in held
    ]
    if not missing:
        return []
    days = days_kept_by(spec)
    times = Counter(s.value for s in conditions.values())
    return [
        s.quote
        for s in missing
        if s.value is None or times[s.value] > 1 or not counted_by(s.value, days)
    ]


def repair(missing: list[str]) -> str:
    """What the model is told when the spec lost a condition the question stated."""
    return (
        "질문이 숫자로 말한 조건이 스펙 어디에도 없습니다: "
        + ", ".join(f"'{words}'" for words in missing)
        + ". 이 조건을 그 값 그대로 filters, rows_in, 측정의 filters·window 등 알맞은 곳에 "
        "적으세요. 정말 적을 수 없는 조건이면 answerable=false로 그 이유를 적으세요."
    )
