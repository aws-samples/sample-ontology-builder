"""A period the question says relative to now ("지난주", "최근 2주", "올해") is found on the
calendar by code, never written by the model (BRIEF; e5, 2026-10-02: customer-004 and
-007 had their days written by the model, a week early and a day late). The model names
its kind (QuerySpec.period_relative); this resolves it, on the answer path before either
compiler, with plan.periods.relative_days (the definition table of §2.1), against the
data clock: the newest day the knowledge holds of the measure's table, else today. The
spec the compilers read, and the one stored, says its days; the answer says them with
the words asked ("지난주(07-20~07-26) 기준입니다").

A question that says a relative period and a spec that writes its days instead is read
once more, asked to name the kind (`stated_for_relative`).
"""

import re
from datetime import date

from knoria_core.knowledge.days import newest_day
from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query.notes import Note, note
from knoria_core.query.plan.periods import relative_days
from knoria_core.query.spec import Period, QuerySpec, RelativePeriod

# Words that say a period relative to now, in the languages questions are asked in.
_RELATIVE = re.compile(
    r"오늘|어제|그제|이번\s*(주|달|월|해)|지난\s*(주|달|월|해)|저번\s*(주|달)|금주|전주|전월|"
    r"올해|금년|작년|지난해|최근\s*\d+\s*(일|주|개월|달)|지난\s*\d+\s*(일|주|개월|달)|"
    r"\btoday\b|\byesterday\b|\b(this|last)\s+(week|month|year)\b|"
    r"\b(past|last)\s+\d+\s+(days?|weeks?|months?)\b|今日|昨日|先週|今週|先月|今月|今年|去年|直近",
    re.IGNORECASE,
)


def says_relative(question: str) -> bool:
    return bool(_RELATIVE.search(question))


def stated_for_relative(question: str, spec: QuerySpec) -> bool:
    """The question says a relative period, and the spec writes days instead of its kind."""
    return (
        spec.answerable
        and spec.period is not None
        and spec.period_relative is None
        and says_relative(question)
    )


def data_clock(snapshot: KnowledgeSnapshot, spec: QuerySpec, today: date) -> date:
    """The day a relative period is said from: the newest the knowledge holds of the first
    measure's table (its metric's), else today."""
    metrics = {m.id: m for m in snapshot.metrics}
    for m in spec.measures:
        table_id = metrics[m.metric].table if m.metric in metrics else m.table
        table = next((t for t in snapshot.tables if t.id == table_id), None)
        newest = newest_day(table) if table is not None else None
        if newest is not None:
            return newest
    return today


def _asked(r: RelativePeriod) -> Note:
    if r.relative in ("last_n_days", "last_n_months"):
        return note(f"relative.{r.relative}", n=r.n or 0)
    if r.relative == "named":
        if r.day is None:
            return note("relative.named_month", month=r.month or 0)
        return note("relative.named_day", month=r.month or 0, day=r.day)
    return note(f"relative.{r.relative}")


def resolved(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, today: date
) -> tuple[QuerySpec, list[Note]]:
    """The spec with its relative period as the days it is, and the note saying them."""
    r = spec.period_relative
    if r is None:
        return spec, []
    start, end = relative_days(r, data_clock(snapshot, spec, today))
    said = note("period.relative", asked=_asked(r), start=str(start), end=str(end))
    period = Period(start=start, end=end, column=r.column)
    return spec.model_copy(update={"period": period, "period_relative": None}), [said]
