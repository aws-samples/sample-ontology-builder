"""An age or a tenure the question asks of a period's subjects ("65세 이상 환자의 2025년
진료", "가입 3년 이상 회원의 7월 주문") is held on the day the period ends, unless the
question or the project's knowledge says its day. The model writes such a condition as a
bound on a date column (birthdate <= a day N years back), and the day it counts back
from was its own pick: one run counted from today (2026-10-23, so 1961-10-23), another
from the period's last day (1960-12-31), and the same question gave two figures. The
day is code's (as a relative period's is: relative_days), the bound moved onto it, and
the answer says it (condition.age_reference). A day the customer must choose (the
visit's own day, not one shared day) stays the ask-back's (ambiguous-definition ruling).
"""

import re
from datetime import date, timedelta

from core.knowledge.labels import labelled
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.semantics import _norm
from core.query.notes import Note, note
from core.query.relative_days import stated_bound
from core.query.spec import Condition, QuerySpec

# "65세 이상", "만 65세", "65살", "가입 3년 이상", "aged 65", "65 years old", "65歳".
_YEARS = re.compile(
    r"(?<![\d.])(\d{1,3})\s*(?:세(?!대)|살|년\s*(?:이상|이하|미만|초과|넘|차|째|된|이\s*지난)|"
    r"years?\s*(?:old|or\s+(?:older|more|less)|and\s+(?:older|over)|of\s+(?:age|tenure|service))|"
    r"歳|年以上|年未満)|\baged\s+(\d{1,3})",
    re.IGNORECASE,
)
# Words saying the day an age or tenure is held on: the question's own, never replaced.
_DAY_SAID = re.compile(
    r"기준일|기준으로|시점|당시|현재|오늘|as of|at the time|時点|現在|時の", re.IGNORECASE
)
_ORDER = (">", ">=", "<", "<=", "between")
# Most an age or a tenure said in years is.
MOST_YEARS = 120


# The lower end of a range of ages ("65~74세").
_RANGE_LOW = re.compile(r"(?<![\d.])(\d{1,3})\s*[~\-\u2013〜]\s*(?=\d{1,3}\s*(?:세|살|歳|years?))")


def _years(question: str) -> set[int]:
    found = [int(m.group(1) or m.group(2)) for m in _YEARS.finditer(question)]
    found += [int(m.group(1)) for m in _RANGE_LOW.finditer(question)]
    return {n for n in found if 0 < n <= MOST_YEARS}


def _back(day: date, years: int) -> date:
    """The day `years` years before `day` (29 February to the 28th)."""
    try:
        return day.replace(year=day.year - years)
    except ValueError:
        return day.replace(year=day.year - years, day=28)


def _day(value: str) -> date | None:
    try:
        return date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None


def _defined(snapshot: KnowledgeSnapshot, spec: QuerySpec, c: Condition, said: str) -> bool:
    """Whether a term the question says (or the spec used) refers to the condition's column:
    the project's knowledge defines that age or tenure, its day too."""
    used = set(spec.used_terms)
    for term in snapshot.terms:
        if term.term not in used and not any(
            w.strip() and _norm(w) in said for w in [term.term, *term.synonyms]
        ):
            continue
        if any(r.table == c.table and r.column in (c.column, None, "") for r in term.refers):
            return True
    return False


def _moved(value: str, op: str, years: set[int], start: date, end: date, today: date) -> str | None:
    """The bound held on the period's last day, when it is a day N years back (N one of
    `years` or one more: an upper age said inclusive, "74세까지", is born after 75 years
    back) from a day the model picked between the period's first day and today; None
    when it is no such bound or is that day already. The N whose day lies nearest the
    period's ends or today is the one counted. An inclusive bound (<=, >; between's
    upper end) is the day N years back, an exclusive one (<, >=; between's lower end)
    the day after: born on or before, born before the day after, are one bound."""
    day = _day(value)
    if day is None:
        return None
    found: tuple[int, int] | None = None
    for n in sorted(years | {n + 1 for n in years}):
        held = _back(day, -n)  # the day the model counted back from
        if not start - timedelta(days=1) <= held <= today + timedelta(days=1):
            continue
        apart = min(abs((held - d).days) for d in (end, start, today))
        if found is None or apart < found[0]:
            found = (apart, n)
    if found is None:
        return None
    moved = _back(end, found[1]) + timedelta(days=1 if op in ("<", ">=") else 0)
    return None if moved == day else moved.isoformat()


def age_reference(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str | None, today: date
) -> tuple[QuerySpec, list[Note]]:
    """`spec` with an age or tenure bound (a date column held to a day N years back, N
    said in the question as years) counted back from its period's last day, and the
    note saying so; as it was when it has no period, the question says the day, or a
    term defines it (module docstring)."""
    if not question or spec.period is None or _DAY_SAID.search(question):
        return spec, []
    years = _years(question)
    if not years:
        return spec, []
    said = _norm(question)
    start, end = spec.period.start, spec.period.end
    period_on = spec.period.column
    notes: list[Note] = []
    written: list[str] = []

    def held(conditions: list[Condition]) -> list[Condition]:
        """`conditions` with each age or tenure bound moved (its note said)."""
        moved: list[Condition] = []
        for c in conditions:
            if c.op not in _ORDER or (
                period_on is not None and (c.table, c.column) == (period_on.table, period_on.column)
            ):
                moved.append(c)
                continue
            values = c.value if isinstance(c.value, list) else [c.value]
            ops = [">=", "<="] if c.op == "between" else [c.op] * len(values)
            new = [
                None if stated_bound(v, op, question) else _moved(v, op, years, start, end, today)
                for v, op in zip(values, ops, strict=False)
            ]
            if all(v is None for v in new) or _defined(snapshot, spec, c, said):
                moved.append(c)
                continue
            written.extend(old for old, v in zip(values, new, strict=True) if v is not None)
            kept = [v if n is None else n for v, n in zip(values, new, strict=True)]
            moved.append(
                c.model_copy(update={"value": kept if isinstance(c.value, list) else kept[0]})
            )
            notes.append(
                note(
                    "condition.age_reference",
                    column=labelled(snapshot, c.table, c.column),
                    day=end.isoformat(),
                )
            )
        return moved

    # The spec's own conditions, and each measure's: a bound one figure alone is held to
    # ("전체 방문 수와 65세 이상 환자의 방문 수") is the same bound (363ff596b review 2).
    filters = held(list(spec.filters))
    measures = [m.model_copy(update={"filters": held(list(m.filters))}) for m in spec.measures]
    if not notes:
        return spec, []
    notes = list({n.text: n for n in notes}.values())
    # The model's own words for the day it picked no longer hold: its sentences naming a
    # bound moved go, and so do its assumed terms' meanings naming one.
    reason = " ".join(
        s for s in re.split(r"(?<=[.!?。])\s+", spec.reason) if not any(w in s for w in written)
    )
    assumed = [
        a.model_copy(update={"meaning": notes[0].text})
        if any(w in a.meaning for w in written)
        else a
        for a in spec.assumed_terms
    ]
    return spec.model_copy(
        update={
            "filters": filters,
            "measures": measures,
            "reason": reason,
            "assumed_terms": assumed,
        }
    ), notes
