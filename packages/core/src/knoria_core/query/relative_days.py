"""A period the question says relative to now ("지난주", "최근 2주", "올해") is found on the
calendar by code, never written by the model (BRIEF; e5, 2026-10-02: customer-004 and
-007 had their days written by the model, a week early and a day late). The model names
its kind (QuerySpec.period_relative); this resolves it, on the answer path before either
compiler, with plan.periods.relative_days (the definition table of §2.1), against the
clock its kind is found from (`clock_of`): a period by name on the asked day, one
anchored to now on the data clock. The spec the compilers read, and the one stored, says
its days; the answer says them with the words asked ("지난주(07-20~07-26) 기준입니다"),
and of a period by name the data does not wholly hold, the part it does.

Stated days are the question's own words naming a year (Period.quote, checked as the plan
checks it: plan.periods.check_quote). A spec writing days the question does not state so
(a relative phrase, a month or a day without its year, or no quote at all) is read once
more, asked to name the kind (`days_not_stated`); read so twice, the QuerySpec path does
not answer it (period.unstated): its days would be the model's.
"""

import re
from datetime import date

from knoria_core.knowledge.days import newest_day
from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.knowledge.sql import coverage
from knoria_core.query.notes import Note, note
from knoria_core.query.plan.errors import ResolveError
from knoria_core.query.plan.periods import check_quote, clock_from, relative_days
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


def days_not_stated(question: str, spec: QuerySpec) -> bool:
    """The spec writes days the question does not state: for a relative phrase, or with no
    quote of the question's words naming their year (2026-10-05: "7월" written as
    07-01..07-29, the data's days, not the question's)."""
    if stated_for_relative(question, spec):
        return True
    if not spec.answerable or spec.period is None or spec.period_relative is not None:
        return False
    if spec.period.quote is None:
        return True
    try:
        check_quote(spec.period.quote, question)
    except ResolveError:
        return True
    return False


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


# Periods by name: a month, a day, a range of days, said without their year.
NAMED = frozenset({"named", "named_range"})


def clock_of(r: RelativePeriod, snapshot: KnowledgeSnapshot, spec: QuerySpec, today: date) -> date:
    """The day a relative period's days are found from, by its kind (d5, 2026-10-05):

    | kind                                   | clock                                    |
    |----------------------------------------|------------------------------------------|
    | named, named_range (7월, 7월 3일,       | the asked day (`today`: the real day     |
    | 7월 1일~15일): a period by name         | live, the case's as_of in eval); the     |
    |                                        | data's newest day never narrows it, the  |
    |                                        | cover note says the part held (§2.1)     |
    | today, yesterday, this/last week,      | the data clock (data_clock: the newest   |
    | this/last month, this/last year,       | day of the measure's table, else today;  |
    | last_n_days, last_n_months: anchored   | 7b853377, 2026-10-03)                    |
    | to now                                 |                                          |

    One question, one meaning whichever compiler answers it: both read the days found here.
    """
    return today if r.relative in NAMED else data_clock(snapshot, spec, today)


def _asked(r: RelativePeriod) -> Note:
    said = _asked_now(r)
    if r.from_day is None:
        return said
    # 정의 표 period.from_day: said from the stated day, not today.
    return note("relative.from_day", day=str(r.from_day.start), asked=said)


def _asked_now(r: RelativePeriod) -> Note:
    if r.relative in ("last_n_days", "last_n_months"):
        return note(f"relative.{r.relative}", n=r.n or 0)
    if r.relative == "named":
        if r.day is None:
            return note("relative.named_month", month=r.month or 0)
        return note("relative.named_day", month=r.month or 0, day=r.day)
    if r.relative == "named_range":
        return note(
            "relative.named_range",
            month=r.month or 0,
            day=r.day or 0,
            to_month=r.to_month or 0,
            to_day=r.to_day or 0,
        )
    return note(f"relative.{r.relative}")


def resolved(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, today: date, question: str | None = None
) -> tuple[QuerySpec, list[Note]]:
    """The spec with its relative period as the days it is, and the note saying them. A
    period said from a stated day (정의 표 period.from_day) is found from that day, the
    question's words naming it (`question`) as a stated period's are."""
    r = spec.period_relative
    if r is None:
        return spec, []
    start, end = relative_days(r, clock_from(r, clock_of(r, snapshot, spec, today), question))
    said = [note("period.relative", asked=_asked(r), start=str(start), end=str(end))]
    if r.relative in NAMED and (covered := coverage(start, end, data_clock(snapshot, spec, today))):
        # A period by name past the data's newest day: the part it holds (the one cover
        # note, knowledge.sql.coverage), kept unless the compiler says its own (answer).
        said.append(note(covered[0], **covered[1]))
    period = Period(start=start, end=end, column=r.column)
    return spec.model_copy(update={"period": period, "period_relative": None}), said


def as_written(spec: QuerySpec, written: QuerySpec) -> QuerySpec:
    """`spec`, read on from the model's `written` (its period resolved to days), with its
    period as the model wrote it: the kind of a relative one, the days and quote of a
    stated one. A spec sent back is the model's call as made: echoed with the days code
    found and no quote, the model copied them, the copy read as days the question does not
    state, and the question went unanswered (period.unstated; 2026-10-08, r95 after the
    population unit: 9 to 20, each after a compile error's send-back on "어제", "최근 2주")."""
    return spec.model_copy(
        update={"period": written.period, "period_relative": written.period_relative}
    )
