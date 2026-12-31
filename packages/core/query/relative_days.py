"""A period the question says relative to now ("지난주", "최근 2주", "올해") is found on the
calendar by code, never written by the model (days the model wrote came out a week early or a day
late). The model names its kind (QuerySpec.period_relative); this resolves it, on the answer path
before either compiler, with plan.periods.relative_days (the definition table of §2.1), against the
calendar day the question was asked, except that last month uses the newest measured month
of the report (`clock_of`). Availability never changes what "yesterday" means.
The spec the compilers read, and the one stored, says its days; the answer says them with the words
asked ("지난주(07-20~07-26) 기준입니다"), and of a period by name the data does not wholly hold, the
part it does.

Stated days are the question's own words naming their year in its number (Period.quote,
checked as the plan checks it: plan.periods.check_quote), or those of the answer the question
follows (`carried`; and `_kept`, where the question has words of its own for them: "that month").
They are the question's, or its inner query's where that counts the rows (`_asked_days`).
A spec writing days the question does not state so (a relative phrase, a
month or a day without its year, or no quote at all), or beside a period of no number the writer
listed as the question's (QuerySpec.stated) that they do not hold, is read once more, asked to
name the kind (`days_not_stated`); read so twice, the QuerySpec path does not answer it
(period.unstated): its days would be the model's. A period beside them that writes a number may be
a condition's, or a figure's moved to it, and is looked for there (`others_said`, period_coverage).
No word of the question is read here as saying a period: what it says is the writer's structure,
checked against its words.
"""

import calendar
import re
from collections.abc import Sequence
from datetime import date, timedelta
from typing import TYPE_CHECKING

from core.documents.evidence import of_tables
from core.knowledge.days import newest_day
from core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from core.knowledge.sql import coverage
from core.query.asked_words import READER
from core.query.asked_words import asked as asked_sentence
from core.query.counted_days import day_written as _day
from core.query.notes import Note, note
from core.query.plan.errors import ResolveError
from core.query.plan.periods import check_quote, clock_from, month_end, relative_days, said_in
from core.query.sentences import without
from core.query.spec import (
    Clarification,
    Condition,
    Measure,
    Option,
    Period,
    QuerySpec,
    RelativePeriod,
    column_leaves,
)

if TYPE_CHECKING:
    from core.query.spec_edit import SpecEdit

# How a year is said beside its number, by language.
_YEAR_SAID = {"ko": "년", "ja": "年"}


# What may stand between two words of the question saying one period: "어제(2026-07-31)",
# "2026-07-31, 어제", "yesterday (July 31, 2026)", "昨日" with full-width brackets.
_BESIDE = re.compile(r"[\s()\[\]\uff08\uff09【】,\uff0c:=/~-]{0,3}")


def _quoted_at(quote: str, question: str) -> re.Match[str] | None:
    """Where the question says `quote`, its spacing aside (as check_quote reads it)."""
    letters = [re.escape(c) for c in quote if not c.isspace()]
    return re.search(r"\s*".join(letters), question) if letters else None


def _asked_days(spec: QuerySpec) -> list[Period]:
    """The stated days the rows of a spec are counted in: the question's, or its inner query's."""
    inner = spec.over.period if spec.over is not None else None
    return [p for p in (spec.period, inner) if p is not None]


def _held_quotes(spec: QuerySpec) -> list[str]:
    """The words of the stated days the spec holds: its period's, an inner query's, and each
    population's own (rows_in.period), of either."""
    periods = _asked_days(spec)
    for query in (spec, spec.over):
        if query is not None:
            populations = (
                *query.rows_in,
                *(r for m in query.measures for r in m.rows_in),
                *(d.rows_in for d in query.dimensions if d.rows_in is not None),
            )
            periods += [r.period for r in populations if r.period is not None]
    return [p.quote for p in periods if p.quote]


def _one_period(held: str, stated: str, question: str) -> bool:
    """Whether two words of the question say one period: one within the other, or side by
    side with nothing but spacing, brackets or punctuation between them."""
    a, b = re.sub(r"\s+", "", held), re.sub(r"\s+", "", stated)
    if a in b or b in a:
        return True
    x, y = _quoted_at(held, question), _quoted_at(stated, question)
    if x is None or y is None:
        return False
    first, last = sorted((x, y), key=lambda m: m.start())
    return first.end() > last.start() or bool(
        _BESIDE.fullmatch(question[first.end() : last.start()])
    )


def unheld_periods(question: str, spec: QuerySpec) -> list[str]:
    """The periods the writer listed as the question's (QuerySpec.stated, kind period, its
    words the question's) that the spec writing stated days holds nowhere: "어제(2026-07-31)와
    지난주" written as 07-31 alone left 지난주 unread. None when the spec writes no stated
    days (a relative period is the kind's, found by code)."""
    if not spec.answerable or not _asked_days(spec) or spec.period_relative is not None:
        return []
    held = _held_quotes(spec)
    return [
        s.quote
        for s in spec.stated
        if s.kind == "period"
        and _quoted_at(s.quote, question) is not None
        and not any(_one_period(h, s.quote, question) for h in held)
    ]


def others_said(question: str, spec: QuerySpec) -> list[str]:
    """Those of them (unheld_periods) that write a number, of a spec whose own days are said: the
    days of a condition, or of a figure moved to the period before, may be one, and are looked at
    for it (period_coverage.unheld). Of an agent's question, those the person's words say too."""
    asked = _asked_in(question)
    if not any(_days_said(words, spec) for words in asked):
        return []
    found = [unheld_periods(words, spec) for words in asked]
    return [quote for quote in found[0] if _numbered(quote) and all(quote in of for of in found)]


def periods_asked(question: str, spec: QuerySpec) -> list[str]:
    """The periods a spec lists as the question's, each in all the words it is asked in
    (_asked_in): of one whose own days code finds (period_relative), one may be another
    (period_coverage.unheld), as those beside stated days are (others_said)."""
    listed, asked = [s.quote for s in spec.stated if s.kind == "period"], _asked_in(question)
    return [quote for quote in listed if all(_quoted_at(quote, words) for words in asked)]


# A date the model wrote beside a word it quoted ("어제(2026-07-28)"): the word, then the date.
_WITH_ITS_DATE = re.compile(r"^(?P<word>.+?)\s*[(\[\uff08][^)\]\uff09]*[)\]\uff09]\s*$")

# The relative kinds a word alone says, with no number or day of its own.
_PLAIN_KINDS = (
    "today", "yesterday", "this_week", "last_week",
    "this_month", "last_month", "this_year", "last_year",
)  # fmt: skip


def as_said(question: str, spec: QuerySpec, today: date) -> QuerySpec:
    """`spec` with a period the model wrote as the days of the question's words, quoting the
    words and its own reading of them ("어제(2026-07-28)", the question saying "어제"), read as
    those words: a relative period of the kind whose days, found from `today`, are exactly
    those days. Words writing no number name no day of their own: the days beside them are
    the model's reading. Any other is as it was: days of the model's own the code does not
    find for the words are sent back (days_not_stated), never taken."""
    period = spec.period
    if not spec.answerable or period is None or spec.period_relative is not None:
        return spec
    found = _WITH_ITS_DATE.match(period.quote or "")
    word = found["word"].strip() if found else ""
    if not word or any(c.isdigit() for c in word) or _quoted_at(word, question) is None:
        return spec
    for kind in _PLAIN_KINDS:
        relative = RelativePeriod(relative=kind, column=period.column)  # type: ignore[arg-type]
        if relative_days(relative, today) == (period.start, period.end):
            return spec.model_copy(update={"period": None, "period_relative": relative})
    return spec


def days_not_stated(question: str, spec: QuerySpec, edit: SpecEdit | None = None) -> bool:
    """The spec writes days the question does not state: with no quote of the question's words
    naming their year ("7월" written as 07-01..07-29, the data's days, not the question's), or
    beside a period of the question it does not hold (unheld_periods): one of no number, that the
    writer's record of its `edit` does not say is the last answer's (_kept), and more of them than
    there are periods before its own that a figure is counted in ("전월", Measure.period_shift).

    An agent's calculation (its question its own rewording) states the days the person's
    words state: "어제(2026-07-31)" asked by the agent as "어제" is the person's 07-31,
    not a relative day to find."""
    return all(_days_not_stated(words, spec, edit) for words in _asked_in(question))


def _asked_in(question: str) -> list[str]:
    """The words a question is asked in: its own, and the person's where an agent reworded them."""
    from core.query.service_choice import person_words

    person = person_words()
    if person is None or person.strip() in ("", question.strip()):
        return [question]
    return [question, person]


def _days_not_stated(question: str, spec: QuerySpec, edit: SpecEdit | None) -> bool:
    if not spec.answerable or spec.period_relative is not None:
        return False
    unheld = {q for q in unheld_periods(question, spec) if not _numbered(q)}
    before = {m.moved for m in (spec.over or spec).measures if m.moved is not None}
    if len(unheld) > len(before) and not _kept(spec, edit):
        return True
    return not _days_said(question, spec)


def _days_said(question: str, spec: QuerySpec) -> bool:
    """Whether the days a spec's rows are counted in are each said: by some words, naming their
    year, or by the answer shown before them."""
    return all(_said_with_year(p, question) or _before(p) for p in _asked_days(spec))


# A month's name says its number: July is the 7 of 7월 and 7月.
_MONTH_NAMED = re.compile(
    rf"\b(?:{'|'.join([*calendar.month_name[1:], *calendar.month_abbr[1:]])})\b", re.IGNORECASE
)


def _numbered(words: str) -> bool:
    """Whether words write a number: the 四 of 四半期, a quarter, is the word's own."""
    if _MONTH_NAMED.search(words):
        return True
    return any(c.isnumeric() for c in words.replace("四半期", ""))


def _kept(spec: QuerySpec, edit: SpecEdit | None) -> bool:
    """Whether a question that edits the last answer keeps its days: the spec is of the same
    ones, and its writer, listing what it changed of that answer, lists no period. The words it
    lists as the question's own for a period ("in that month") then name those days (2026-12-27:
    of 171 follow-ups of business questions 10 were read again for such words, a call of the
    model each; the 6 whose answers may be looked at were right as first written)."""
    if edit is None or not edit.edits_previous or any(c.part == "period" for c in edit.changed):
        return False
    return any(_of_the_answer_before(p) for p in _asked_days(spec))


def _of_the_answer_before(period: Period) -> bool:
    """Whether some days are those the answer shown before this question counts its rows in."""
    from core.query.previous_answer import previous_answer

    before = previous_answer()
    if before is None or before.spec is None:
        return False
    return any((p.start, p.end) == (period.start, period.end) for p in _asked_days(before.spec))


def _said_with_year(period: Period, words: str) -> bool:
    """Whether `words` say the period in days of their own, naming their year."""
    if period.quote is None:
        return False
    try:
        check_quote(period, words)
    except ResolveError:
        return False
    return True


def says_its_days(question: str, spec: QuerySpec) -> bool:
    """Whether the question says the days `spec` is asked of itself, naming their year."""
    asked = _asked_days(spec)
    return bool(asked) and all(_said_with_year(p, question) for p in asked)


def carried(spec: QuerySpec) -> bool:
    """Whether the days `spec` is asked of are those of the answer shown before this
    question: the days its spec holds, or days its question says with their year. "That
    month" after an answer of April 2026 names no year, and a question asking who most of
    March's were says no period at all: the days are the conversation's, not the model's
    (2026-12-25: such a period, written right, was sent back, written so again, and the
    question refused)."""
    asked = _asked_days(spec)
    return bool(asked) and all(map(_before, asked))


def _before(period: Period) -> bool:
    """Whether some days are the answer's shown before this question, or its question's, or those
    a request since then said that got no answer."""
    from core.query.previous_answer import previous_answer, unanswered_words

    before = previous_answer()
    said = [*([before.question] if before is not None else []), *unanswered_words()]
    return _of_the_answer_before(period) or any(_said_with_year(period, w) for w in said)


def carried_said(question: str, spec: QuerySpec) -> list[Note]:
    """The days of the answer before that a question is counted in without saying them, said with
    its answer: asked "and July?" of an answer of August, one written of August again was given
    as July's (2026-12-27)."""
    held = [p for p in _asked_days(spec) if _before(p) and not _said_with_year(p, question)]
    days = dict.fromkeys((str(p.start), str(p.end)) for p in held)
    return [note("period.range", start=start, end=end) for start, end in days]


def as_carried(question: str, spec: QuerySpec) -> QuerySpec:
    """`spec` with days carried from the answer before it (`carried`) as days no words of this
    question are checked for: the plan holds a quote to the question's own words, an inner
    query's too (2026-12-27: of a score counted within the question, asked of "that quarter"
    after an answer of it, the days quoted that answer's question, and the plan refused them)."""

    def plain(period: Period | None) -> Period | None:
        if period is None or period.quote is None or _said_with_year(period, question):
            return period
        return period.model_copy(update={"quote": None}) if _before(period) else period

    own, inner = plain(spec.period), spec.over
    if inner is not None and (within := plain(inner.period)) is not inner.period:
        inner = inner.model_copy(update={"period": within})
    if own is spec.period and inner is spec.over:
        return spec
    return spec.model_copy(update={"period": own, "over": inner})


def _dated_tables(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[TableKnowledge]:
    """The tables whose data says which days of the spec's period there are: those its figures
    count, in their order; for a period named on another table's date (that of the row each
    counted row belongs to, the definition table's period.parent), the table of that date."""
    metrics = {m.id: m for m in snapshot.metrics}
    counted = [metrics[m.metric].table if m.metric in metrics else m.table for m in spec.measures]
    named = spec.period or spec.period_relative
    on = named.column if named is not None else None
    if on is not None and on.table not in counted:
        counted = [on.table]
    tables = {t.id: t for t in snapshot.tables}
    return [tables[t] for t in counted if t is not None and t in tables]


def data_clock(snapshot: KnowledgeSnapshot, spec: QuerySpec, today: date) -> date:
    """The newest day of the data its period is bounded by, for availability notes only."""
    newest = (newest_day(table) for table in _dated_tables(snapshot, spec))
    return next((day for day in newest if day is not None), today)


_TODAY_REFERENCE = re.compile(
    r"\b(?:as of|from|relative to|based on|anchored (?:at|to)) "
    r"(?:today(?:'s date)?|the current date)\b"
    r"|(?:오늘|현재일|지금)\s*(?:날짜?\s*)?(?:을|를)?\s*기준|(?:今日|本日)(?:の日付)?を基準",
    re.I,
)


def current_month_anchor(question: str, snapshot: KnowledgeSnapshot) -> bool:
    if _TODAY_REFERENCE.search(question):
        return True
    if re.search(r"\b(?:latest|newest) data|데이터\s*최신|最新データ", question, re.I):
        return False
    return any(
        _TODAY_REFERENCE.search(rule.get("says", ""))
        and re.search(
            r"\b(?:last|previous) (?:calendar )?month\b|지난달|지난 달|先月",
            rule.get("says", ""),
            re.I,
        )
        for rule in filter(of_tables, snapshot._document_rules)
    )


def clock_of(
    r: RelativePeriod,
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    today: date,
    question: str | None = None,
) -> date:
    """Use the measured report's latest month for an unqualified previous month.

    Other relative periods keep the request's reference day. An explicit from_day
    is validated and applied separately by clock_from.
    """
    if (
        r.relative == "last_month"
        and r.from_day is None
        and not current_month_anchor(question or "", snapshot)
    ):
        if r.column is not None:
            table = next((t for t in snapshot.tables if t.id == r.column.table), None)
            return (
                newest_day(table) if table is not None and not table._month_clock_hidden else None
            ) or today
        source = spec.over if spec.over is not None else spec
        metrics = {m.id: m for m in snapshot.metrics}
        owners = {
            metrics[m.metric].table if m.metric in metrics else m.table for m in source.measures
        }
        if spec.over is None and spec.records_from:
            owners.add(spec.records_from.table)
        if not any(owners):
            owners = {d.table for d in source.dimensions}
        # Use one period across facts. An unrelated lookup table's refresh cannot
        # move it, and an unknown clock gives no evidence for a different month.
        counted = [table for table in snapshot.tables if table.id in owners]
        if any(table._month_clock_hidden for table in counted):
            return today
        measured = [day for table in counted if (day := newest_day(table))]
        if measured:
            return max(measured)
    return today


def _asked(r: RelativePeriod) -> Note:
    said = _asked_now(r)
    if r.from_day is None:
        return said
    # The definition table's period.from_day: said from the stated day, not today.
    return note("relative.from_day", day=str(r.from_day.start), asked=said)


def _asked_now(r: RelativePeriod) -> Note:
    if r.relative in ("last_n_days", "last_n_months"):
        return note(f"relative.{r.relative}", n=r.n or 0)
    if r.relative == "named":
        if r.day is None:
            return note("relative.named_month", month=r.month or 0)
        return note("relative.named_day", month=r.month or 0, day=r.day)
    if r.relative == "month_last_week":
        return note("relative.month_last_week", month=r.month or 0)
    if r.relative == "named_range":
        return note(
            "relative.named_range",
            month=r.month or 0,
            day=r.day or 0,
            to_month=r.to_month or 0,
            to_day=r.to_day or 0,
        )
    return note(f"relative.{r.relative}")


# "최근" said with no length (최근 주문, recent orders): one reading, the last RECENT_DAYS
# days, said in a note, so that runs do not read it as 7 days one time and 30 the next.
# A length is the question's when the writer quotes its words (RelativePeriod.length):
# none, or words the question does not say, is no length said.
RECENT_DAYS = 30


def _length_said(r: RelativePeriod, question: str | None, edits: bool) -> bool:
    """Whether the relative period's length is the question's: its n with the question's
    words for it, or the person's when it was asked back of them (_length_told), with none
    quoted (a spec stored before they were asked, as written), or, of a question going on from
    what came before it (`edits`), the length of the answer it changes (_carried) or of the
    request since that got none (_length_since)."""
    if r.n is None:
        return False
    return (
        r.length is None
        or said_in(r.length, question)
        or _length_told(r.length)
        or (edits and (_carried(r) or _length_since(r.length)))
    )


def _length_since(words: str) -> bool:
    """Whether the person said this length in the request before this question that got no answer
    ("the last 14 days", refused, then "by channel?")."""
    from core.query.previous_answer import unanswered_words

    return any(said_in(words, text) for text in unanswered_words())


def _length_told(words: str) -> bool:
    """Whether the person told this length of a question asked back (told_parts.told_here):
    its number whole (7일 is not 27일's, nor 1년 2021년's), and no day of a date (7월 7일)."""
    from core.query.told_parts import told_here, unnumbered

    said = _saying(words)
    # A numbered reply ("1. 90일") writes no date.
    lengths = (_DATED.sub(" / ", unnumbered(told)) for told in told_here())
    return any(said.search(re.sub(r"\s+", "", told)) for told in lengths)


def _saying(words: str) -> re.Pattern[str]:
    """The words of a length in a text whose spacing is taken out: one starting with its
    number is no other number's tail (7일 is not 17일's)."""
    length = re.escape(re.sub(r"\s+", "", words))
    return re.compile(rf"(?<!\d){length}" if words.strip()[:1].isdigit() else length)


def _carried(r: RelativePeriod) -> bool:
    """Whether the answer shown before this question was over the same length of days: a
    question changing that answer keeps its period, whose words another question said."""
    from core.query.previous_answer import previous_answer

    before = previous_answer()
    kept = before.spec.period if before is not None and before.spec is not None else None
    if kept is None or kept.end == date.max:
        return False
    # A length back from today ends the day before it.
    return relative_days(r, kept.end + timedelta(days=1)) == (kept.start, kept.end)


def _bare(spec: QuerySpec, question: str | None, edits: bool) -> RelativePeriod | None:
    """The spec's relative period when it is of the last days or months and the question says
    no length of it (_length_said): a "recently" alone."""
    r = spec.period_relative
    if r is None or r.relative not in ("last_n_days", "last_n_months"):
        return None
    return None if _length_said(r, question, edits) else r


def bare_recent(
    spec: QuerySpec, question: str | None, edits: bool = False
) -> tuple[QuerySpec, list[Note]]:
    """`spec` with a "recently" alone (_bare) read as the last RECENT_DAYS days, and the note
    saying so; as it was otherwise. Where no one can be asked how far back it goes (a spec run
    again): a person's question is asked (recent_days)."""
    r = _bare(spec, question, edits)
    if r is None:
        return spec, []
    fixed = r.model_copy(update={"relative": "last_n_days", "n": RECENT_DAYS, "length": None})
    said = note("period.recent_default", days=str(RECENT_DAYS))
    spec = _lengths_unsaid(spec, r.length, said)
    return spec.model_copy(update={"period_relative": fixed}), [said]


# How far back a "recently" alone may go, in days, offered when it is asked back.
_RECENT_LENGTHS = (7, 30, 90)
_A_DAY = timedelta(days=1)

# The days the person picked for one (conversation_state.chosen_of).
DAYS_PICKED = "days:"


def picked_days(option: Option) -> str | None:
    """The mark of the days an option of a "recently" asked back stands for (Option.days),
    carried as the conversation's."""
    return f"{DAYS_PICKED}{option.days[0]}~{option.days[1]}" if option.days is not None else None


def _recent_clock(snapshot: KnowledgeSnapshot, spec: QuerySpec, today: date) -> date:
    """The day a "recently" is counted back from: today, or the day after the data's newest where
    the shortest length offered for it would hold none of the data."""
    after = data_clock(snapshot, spec, today) + _A_DAY
    return after if after <= today - timedelta(days=min(_RECENT_LENGTHS)) else today


def _back_from(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    r: RelativePeriod,
    today: date,
    question: str | None,
) -> date:
    """The day the last days or months of `r` are counted back from. Today, for a length the
    question says itself, or the request before it that got no answer, whatever the data holds.
    One the person replied when asked how far back it goes is counted as those offered them were
    (_recent_clock), and that of the answer before it from the data's end where that answer was."""
    if r.from_day is not None or not r.length or said_in(r.length, question):
        return today
    if _length_told(r.length):
        return _recent_clock(snapshot, spec, today)
    if _length_since(r.length):
        return today
    after, kept = data_clock(snapshot, spec, today) + _A_DAY, _shown_before()
    return after if kept is not None and kept.end + _A_DAY == after < today else today


def recent_days(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    question: str | None,
    today: date,
    chosen: Sequence[str] = (),
    *,
    edits: bool = False,
    asks: bool = False,
) -> tuple[QuerySpec, list[Note]] | None:
    """`spec` with a "recently" that says no length (_bare) as the days it is, and their note;
    None when it holds none. In a question changing the answer before it that says no period
    itself, that answer's days; else those the person picked in this conversation. With neither,
    `asks` has them asked back (PeriodAsked): how far back it goes is theirs to say (2026-12-28:
    read as a month back from today over data that had ended five months before, it counted no
    row, and the questions after it were asked of the same empty days)."""
    r = _bare(spec, question, edits)
    if r is None:
        return None
    if edits and not _says_a_period(spec, question) and (kept := _shown_before()) is not None:
        period = Period(start=kept.start, end=kept.end, column=r.column or kept.column)
        said = note("period.range", start=str(kept.start), end=str(kept.end))
        return _on_days(spec, r, period, said), [said]
    picks = [c.removeprefix(DAYS_PICKED).split("~") for c in chosen if c.startswith(DAYS_PICKED)]
    if picks:
        start, end = (date.fromisoformat(day) for day in picks[-1])
        length = note("relative.last_n_days", n=(end - start).days + 1)
        said = note("period.relative", asked=length, start=str(start), end=str(end))
        return _on_days(spec, r, Period(start=start, end=end, column=r.column), said), [said]
    if asks and (spec.answerable or spec.unsupported):
        raise PeriodAsked(_how_far_back(snapshot, spec, question, today))
    return None


def _on_days(spec: QuerySpec, r: RelativePeriod, period: Period, said: Note) -> QuerySpec:
    spec = _lengths_unsaid(spec, r.length, said)
    return spec.model_copy(update={"period": period, "period_relative": None})


def _says_a_period(spec: QuerySpec, question: str | None) -> bool:
    """Whether the question itself says one of the periods its writer listed as asked."""
    return any(
        s.kind == "period" and _quoted_at(s.quote, question or "") is not None for s in spec.stated
    )


def _shown_before() -> Period | None:
    """The days of the answer shown before this question, where its spec holds them."""
    from core.query.previous_answer import previous_answer

    before = previous_answer()
    days = _asked_days(before.spec) if before is not None and before.spec is not None else []
    return next((p for p in days if p.end != date.max), None)


def _how_far_back(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str | None, today: date
) -> Clarification:
    """The question back of a "recently" alone: a few lengths, each with its days, counted back
    from today or, where the data ended before the last of them began, from its newest day, which
    is said (_recent_clock)."""
    words = [s.quote for s in spec.stated if s.kind == "period"]
    word = next((w for w in words if _quoted_at(w, question or "") is not None), None)
    word = word or asked_sentence("recent_word", options="")
    clock = _recent_clock(snapshot, spec, today)
    options = []
    for n in _RECENT_LENGTHS:
        start, end = clock - timedelta(days=n), clock - _A_DAY
        label = asked_sentence("recent_option", options="", days=str(n))
        options.append(
            Option(
                label=label,
                description=f"{start}~{end}",
                meaning=f"{label} ({start}~{end})",
                days=(start, end),
            )
        )
    return Clarification(
        kind="choice",
        term=word,
        question=asked_sentence(
            "recent" if clock == today else "recent_to",
            word=word,
            newest=str(clock - _A_DAY),
            options=", ".join(f"{o.label} ({o.description})" for o in options),
        ),
        options=options,
    )


def _lengths_unsaid(spec: QuerySpec, words: str | None, said: Note) -> QuerySpec:
    """`spec` without the writer's words for a length the code did not read ("최근 7일로 가정"
    shown beside the code's 30 days): its reason's sentences saying the length it wrote
    (`words`, RelativePeriod.length, spacing aside) go, and an assumed term's meaning
    saying it is the note."""
    if not words:
        return spec
    told = _saying(words)

    def other(text: str) -> bool:
        return bool(told.search(re.sub(r"\s+", "", text)))

    reason = without(spec.reason, other)
    assumed = [
        a.model_copy(update={"meaning": said.text}) if other(a.meaning) else a
        for a in spec.assumed_terms
    ]
    return spec.model_copy(update={"reason": reason, "assumed_terms": assumed})


def _year_said(year: int, question: str | None) -> bool:
    """Whether the question (or the person's words an agent rewords, or their answer to a
    question asked back) writes the year."""
    from core.query.service_choice import person_words
    from core.query.told_parts import told_here

    asked = [w for w in (question, person_words()) if w is not None]
    said = (*asked, *told_here())
    return not asked or any(re.search(rf"(?<!\d){year}(?!\d)", w) for w in said)


def month_last_weeks(spec: QuerySpec | None, today: date) -> list[Note]:
    """The notes saying the Monday-to-Sunday week holding the last day of the month the
    spec's period names (RelativePeriod month_last_week, plan.periods: of the year it
    states, else the latest year that week has begun by `today`), and the week before it
    when the question says it (week_before); none when it names no month's last week, or
    names one wrongly. Every path is told these days (path.stated_periods), not only the
    QuerySpec's: a spec not answerable that names one too."""
    r = spec.period_relative if spec is not None else None
    if r is None or r.relative != "month_last_week":
        return []
    try:
        start, end = relative_days(r, today)
    except ResolveError:
        return []
    said = [note("period.month_last_week", month=str(r.month), start=str(start), end=str(end))]
    if r.week_before:
        before = start - timedelta(days=7)
        said.append(
            note("period.week_before", start=str(before), end=str(before + timedelta(days=6)))
        )
    return said


def month_last_week(
    spec: QuerySpec,
    question: str | None,
    today: date,
    snapshot: KnowledgeSnapshot | None = None,
) -> tuple[QuerySpec, list[Note]]:
    """`spec` with its period the week month_last_weeks finds, and its notes; as it was otherwise. A
    measure's own range of days (the model's weeks written as its filters: 09-24~30 and 09-17~23
    kept beside the period, ANDed, the week before always 0) moves with it: the latest range's
    measures read the period, the one before's the week before it (period_shift previous). Ranges
    that map onto no such pair (more than two, two without the week before said, two beside a time
    breakdown) keep the spec as it was: the period is never laid over them. Only ranges on a column
    the period is read on move (_period_columns); a condition on any other date column is the
    person's own and stays (a signup-date bound is not dropped). A year it states is the
    question's number (period.quote_not_asked otherwise)."""
    r = spec.period_relative
    if r is None or r.relative != "month_last_week":
        return spec, []
    if r.year is not None and not _year_said(r.year, question):
        raise ResolveError("period.quote_not_asked", quote=str(r.year))
    start, end = relative_days(r, today)  # its fields as asked, or the error saying which
    said = month_last_weeks(spec, today)
    if not spec.answerable:
        # Nothing to compile: the weeks are told the later paths all the same.
        period = Period(start=start, end=end, column=r.column)
        return spec.model_copy(update={"period": period, "period_relative": None}), said
    # A range on that column the question states ("9월 29일부터") is the person's own
    # restriction within the week: kept, read with the period.
    measures = _ranges_moved(
        spec, start, _period_columns(spec, snapshot), question or "", before=len(said) > 1
    )
    if measures is None:
        # The writer's own ranges, read as it wrote them: the week is never laid over them.
        return spec.model_copy(update={"period_relative": None}), []
    weeks: dict[str | None, tuple[date, date]] = {None: (start, end)}
    if len(said) > 1:
        weeks["previous"] = (start - timedelta(days=7), start - timedelta(days=1))
    measures = [_relabelled(m, weeks) for m in measures]
    period = Period(start=start, end=end, column=r.column)
    return spec.model_copy(
        update={"period": period, "period_relative": None, "measures": measures}
    ), said


# A range of days a measure's label writes ("(9/24~9/30)", "09-17~09-23", "9월 24일~30일").
_LABEL_DAY = r"(?:\d{4}\s*[-./]\s*)?\d{1,2}\s*[-./]\s*\d{1,2}|\d{1,2}\s*월\s*\d{1,2}\s*일?"
_LABEL_RANGE = re.compile(
    rf"(?<![\d/.\-])(?:{_LABEL_DAY})\s*[~\uff5e\u2013-]\s*(?:{_LABEL_DAY}|\d{{1,2}}\s*일)(?![\d/.\-])"
)
# A day written as a date, its year in words before it too: its number is no length.
_DATED = re.compile(rf"(?<![\d/.\-])(?:\d{{4}}\s*년\s*)?(?:{_LABEL_DAY})(?![\d/.\-])")


def _relabelled(measure: Measure, weeks: dict[str | None, tuple[date, date]]) -> Measure:
    """The measure with the one range of days its label writes said as the week it reads
    (`weeks`, by its period_shift): the model's own days, moved to the calendar week, were
    left in the label, and its column said 9/24~9/30 over 9/28~10/4's figure (eval V).
    A label writing no range, or several (a comparison's), a measure reading no week of
    them, or one keeping days of its own (the person's, _ranges_moved), is as it was."""
    week = weeks.get(measure.moved)
    if (
        week is None
        or measure.derive is not None
        or measure.labels is not None
        or not measure.label
    ):
        return measure
    if any(_is_range(c) for c in column_leaves(measure.filters)):
        return measure
    found = _LABEL_RANGE.findall(measure.label)
    if len(found) != 1:
        return measure
    first, last = week
    label = _LABEL_RANGE.sub(f"{first.month}/{first.day}~{last.month}/{last.day}", measure.label)
    return measure.model_copy(update={"label": label})


def _whole_day(day: date) -> list[str]:
    """The forms writing a day whole, its year with it (2023-06-01, 2023.6.1, 2023년 6월 1일)."""
    y, m, d = day.year, day.month, day.day
    return [
        rf"(?<!\d){y}\s*[-./]\s*0?{m}\s*[-./]\s*0?{d}(?!\d)",
        rf"(?<!\d){y}\s*년\s*0?{m}\s*월\s*0?{d}\s*일",
    ]


def wrote_days(start: date, end: date, text: str) -> bool:
    """Whether the text writes both days whole, each with its year: a period a person
    stated as days, not one a reading of its words made (period_calendar)."""
    return all(any(re.search(f, text) for f in _whole_day(day)) for day in (start, end))


def _said_day(day: date, question: str) -> bool:
    """Whether the question writes the day (2023-06-01, 2023.6.1, 2023년 6월 1일, 6월 1일,
    6/1; its month or year alone when it is the month's or the year's first)."""
    y, m, d = day.year, day.month, day.day
    forms = [
        *_whole_day(day),
        rf"(?<!\d)0?{m}\s*월\s*0?{d}\s*일",
        rf"(?<![\d/.\-])0?{m}/0?{d}(?![\d/])",
    ]
    if d == 1:
        forms += [rf"{y}\s*년\s*0?{m}\s*월", rf"{y}\s*[-./]\s*0?{m}(?![\d.\-/])"]
    if d == 1 and m == 1:
        forms.append(rf"{y}\s*년")
    return any(re.search(f, question) for f in forms)


def stated_bound(value: str, op: str, question: str) -> bool:
    """Whether a date bound is the question's own: the day it writes, in any form a bound
    takes for it (on or before it, before the day after it, after the day before it:
    "6월 1일까지" written < 06-02). A day the person stated is their condition, never one
    a rewrite moves or drops."""
    from datetime import timedelta

    day = _day(value)
    if day is None:
        return False
    if value.strip() in question or _said_day(day, question):
        return True
    if op == "<":
        return _said_day(day - timedelta(days=1), question)
    if op == ">":
        return _said_day(day + timedelta(days=1), question)
    return False


def _stated_condition(c: Condition, question: str) -> bool:
    values = c.value if isinstance(c.value, list) else [c.value]
    ops = [">=", "<="] if c.op == "between" else [c.op] * len(values)
    return any(stated_bound(v, op, question) for v, op in zip(values, ops, strict=False))


def _is_range(c: Condition) -> bool:
    """Whether a condition bounds its column by calendar days (between, or a comparison
    with a day)."""
    if c.op == "between":
        return isinstance(c.value, list) and len(c.value) == 2 and all(_day(v) for v in c.value)
    return c.op in (">", ">=", "<", "<=") and isinstance(c.value, str) and _day(c.value) is not None


def _range_start(conditions: list[Condition]) -> date | None:
    """The earliest day a measure's day bounds start from (None: no lower bound)."""
    starts = [
        _day(c.value[0] if isinstance(c.value, list) else c.value)
        for c in conditions
        if c.op in ("between", ">", ">=")
    ]
    found = [d for d in starts if d is not None]
    return min(found) if found else None


# A measure's range of days is one of the weeks asked when its first day lies this near
# the week found: farther, it is a condition of its own (signed up since January).
WEEK_NEAR = 21


def _near(c: Condition, start: date) -> bool:
    first = _day(c.value[0] if isinstance(c.value, list) else c.value)
    return first is not None and abs((first - start).days) <= WEEK_NEAR


def _period_columns(spec: QuerySpec, snapshot: KnowledgeSnapshot | None) -> set[tuple[str, str]]:
    """The (table, column) pairs the spec's period is read on: the column it names, else
    each measure's metric's time column; with the date partition keys of those tables
    (the period prunes them). Without the knowledge, only a column the period names."""
    named = spec.period or spec.period_relative
    on = named.column if named is not None else None
    found: set[tuple[str, str]] = {(on.table, on.column)} if on is not None else set()
    if snapshot is None:
        return found
    metrics = {m.id: m for m in snapshot.metrics}
    tables = {t.id: t for t in snapshot.tables}
    if on is None:
        for m in spec.measures:
            metric = metrics.get(m.metric or "")
            if metric is not None and metric.time_column:
                found.add((metric.table, metric.time_column))
    for table_id in (
        {t for t, _ in found}
        | {metrics[m.metric].table for m in spec.measures if m.metric in metrics}
        | {m.table for m in spec.measures if m.table}
    ):
        table = tables.get(table_id or "")
        if table is None:
            continue
        keys = set(table.temporal_partition_keys) | {
            c.name for c in table.columns if c.partition_key and c.role == "time"
        }
        found |= {(table.id, k) for k in keys}
    return found


def _ranges_moved(
    spec: QuerySpec,
    start: date,
    columns: set[tuple[str, str]],
    question: str,
    *,
    before: bool,
) -> list[Measure] | None:
    """The spec's measures with their own day ranges near the week found (`start`, its
    Monday) on a column the period is read on (`columns`) taken off, the latest range's
    read on the period and the one before's on the week before it; None when they map
    onto no such pair (month_last_week)."""
    ranged = {
        i: [
            c
            for c in m.filters
            if isinstance(c, Condition)
            and _is_range(c)
            and _near(c, start)
            and (c.table, c.column) in columns
            and not _stated_condition(c, question)
        ]
        for i, m in enumerate(spec.measures)
    }
    ranged = {i: cs for i, cs in ranged.items() if cs}
    if not ranged:
        return list(spec.measures)
    starts = {i: _range_start(cs) for i, cs in ranged.items()}
    if any(s is None for s in starts.values()):
        return None
    latest_first = sorted({s for s in starts.values() if s is not None}, reverse=True)
    if len(latest_first) > (2 if before else 1):
        return None
    if len(latest_first) == 2 and any(d.time_grain for d in spec.dimensions):
        return None  # period_shift is not read beside a time breakdown
    measures = list(spec.measures)
    for i, conditions in ranged.items():
        m = measures[i]
        shift = "previous" if starts[i] != latest_first[0] else m.period_shift
        if m.opening or (shift is not None and m.period_shift not in (None, shift)):
            return None
        measures[i] = m.model_copy(
            update={
                "filters": [c for c in m.filters if c not in conditions],
                "period_shift": shift,
            }
        )
    return measures


def resolved(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    today: date,
    question: str | None = None,
    chosen: Sequence[str] = (),
    *,
    edits: bool = False,
    asks: bool = False,
) -> tuple[QuerySpec, list[Note]]:
    """The spec with its relative period as the days it is, and the note saying them. A period said
    from a stated day (the definition table's period.from_day) is found from that day, the
    question's words naming it (`question`) as a stated period's are. `edits`: the question
    changes the answer before it, whose length its period may keep (_carried). `asks`: a person
    is there to say how far back a "recently" alone goes (recent_days)."""
    spec, weeks = month_last_week(spec, question, today, snapshot)
    if weeks:
        return spec, weeks
    found = recent_days(snapshot, spec, question, today, chosen, edits=edits, asks=asks)
    if found is not None:
        return found
    spec, recent = bare_recent(spec, question, edits)
    r = spec.period_relative
    if r is None:
        return spec, []
    clock = clock_of(r, snapshot, spec, today, question)
    newest = clock
    if r.relative in ("last_n_days", "last_n_months"):
        clock = _back_from(snapshot, spec, r, today, question)
        newest = clock - _A_DAY
    start, end = relative_days(r, clock_from(r, clock, question))
    held = _in_data_year(snapshot, spec, r, start, chosen)
    if held is not None:
        start, end, year_said = held
        recent = [*recent, year_said]
    asked = _asked(r)
    if clock != today:
        asked = note("relative.data_month", asked=asked, day=str(newest))
    # Words of its length the question does not say and a reply does: what the answer read of
    # that reply (told_lengths).
    told = r.length if r.length and not said_in(r.length, question) else None
    read = {"told": told} if told and _length_told(told) else {}
    said = [*recent, note("period.relative", asked=asked, start=str(start), end=str(end), **read)]
    if covered := coverage(start, end, data_clock(snapshot, spec, today)):
        # A requested period past the data's newest day: the part it holds (the one cover
        # note, knowledge.sql.coverage), kept unless the compiler says its own (answer).
        said.append(note(covered[0], **covered[1]))
    period = Period(start=start, end=end, column=r.column)
    return spec.model_copy(update={"period": period, "period_relative": None}), said


def in_days(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    today: date,
    question: str,
    chosen: Sequence[str] = (),
) -> QuerySpec:
    """`spec`, a follow-up's edit, with the period it says relative to now, or without its year,
    as the days it is counted by (resolved): what says the same days is of one period, however its
    writer said them. As it was where its days are the person's to say, or are none."""
    if spec.period_relative is None:
        return spec
    try:
        return resolved(snapshot, spec, today, question, chosen, edits=True)[0]
    except PeriodAsked, ResolveError:
        return spec


def told_lengths(notes: Sequence[Note]) -> list[str]:
    """The words of the person's replies an answer's period was read from (resolved)."""
    return [
        str(n.params["told"]) for n in notes if n.code == "period.relative" and "told" in n.params
    ]


# A month said by itself, with no year and nothing else: 5월, 5月, May, in May.
_MONTH_ALONE = re.compile(
    rf"(?:0?(?P<number>\d{{1,2}})\s*[월月]"
    rf"|(?:(?:in|for|of|during)\s+)?(?P<name>{'|'.join(calendar.month_name[1:])}))",
    re.IGNORECASE,
)
# A quarter of the year said so: 1분기, 第1四半期, Q1, the first quarter.
_NTH = ("first", "second", "third", "fourth")
_QUARTER_ALONE = re.compile(
    r"(?:(?:in|for|of|during)\s+)?(?:the\s+)?(?:[제第]?\s*(?P<number>[1-4])\s*(?:분기|四半期)"
    rf"|Q(?P<q>[1-4])|(?P<name>{'|'.join(_NTH)})\s+quarter)",
    re.IGNORECASE,
)


def _months_alone(words: str) -> set[int]:
    """The months of a year some words are and say nothing else of: one of them, or a quarter's
    three. None of any other words: "the first week of June" is no month."""
    if said := _MONTH_ALONE.fullmatch(words.strip()):
        names = [name.casefold() for name in calendar.month_name]
        return {int(said["number"]) if said["number"] else names.index(said["name"].casefold())}
    if said := _QUARTER_ALONE.fullmatch(words.strip()):
        number = said["number"] or said["q"]
        nth = int(number) if number else _NTH.index(said["name"].casefold()) + 1
        return {3 * nth - 2, 3 * nth - 1, 3 * nth}
    return set()


def as_named(
    snapshot: KnowledgeSnapshot,
    question: str,
    spec: QuerySpec,
    today: date,
    chosen: Sequence[str] = (),
) -> QuerySpec:
    """`spec` with the months the question says without their year ("May", "5월", "May and June",
    "the first quarter"), written as the days of its rows or of its inner query's, read as those
    months where they are the very days code finds for them: its writer read the year code does, and
    naming them again would change nothing of the answer (2026-12-31: of the turns of the open
    business questions, one waited 37 seconds for it). Any other is as it was, and is sent back:
    another year, days that are not whole months or are of more of them than are said, months whose
    year is the person's to say, those beside another period of the question, and a calendar the
    data defines (period_calendar)."""
    asked = _asked_days(spec)
    if len(asked) != 1 or spec.period_relative is not None or asked[0].calendar == "defined":
        return spec
    [period] = asked
    if period.quote and _quoted_at(period.quote, question) is None:
        return spec
    words = [*([period.quote] if period.quote else []), *unheld_periods(question, spec)]
    said = [_months_alone(w) for w in words]
    first, last = period.start.month, period.end.month
    whole = period.start.day == 1 and period.end == month_end(period.end)
    if not whole or not all(said) or set().union(*said) != {*range(first, last + 1)}:
        return spec
    named = RelativePeriod(relative="named", month=first, column=period.column)
    if first != last:
        ends = {"day": 1, "to_month": last, "to_day": period.end.day}
        named = named.model_copy(update={"relative": "named_range", **ends})
    over = spec.over and spec.over.model_copy(update={"period": None})
    read = spec.model_copy(update={"period": None, "period_relative": named, "over": over})
    try:
        found = resolved(snapshot, read, today, question, chosen)[0].period
    except PeriodAsked:
        return spec
    same = found is not None and (found.start, found.end) == (period.start, period.end)
    return read if same else spec


def said_once(spec: QuerySpec) -> QuerySpec:
    """`spec` with days both it and its inner query say, by one date or by none named, said once:
    its own, which are those the inner rows are of (definition table over.period). Its writer, told
    that the days are code's to find, names the period beside the days it wrote before."""
    own, inner = spec.period, spec.over.period if spec.over is not None else None
    if own is None or inner is None or (own.start, own.end) != (inner.start, inner.end):
        return spec
    if own.column is not None and inner.column is not None and own.column != inner.column:
        return spec
    own = own.model_copy(update={"column": own.column or inner.column})
    assert spec.over is not None
    return spec.model_copy(
        update={"period": own, "over": spec.over.model_copy(update={"period": None})}
    )


def data_span(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> tuple[date | None, date] | None:
    """The first and newest days the tables its period is bounded by hold (the first unknown:
    None), measured; None when no newest day is known."""
    from core.knowledge.days import earliest_day

    firsts: list[date] = []
    newests: list[date] = []
    for table in _dated_tables(snapshot, spec):
        if (newest := newest_day(table)) is not None:
            newests.append(newest)
            if (first := earliest_day(table)) is not None:
                firsts.append(first)
    if not newests:
        return None
    return (min(firsts) if len(firsts) == len(newests) else None), max(newests)


def _named_in(r: RelativePeriod, year: int) -> tuple[date, date] | None:
    """The named period (a month, a day, a range of days said without a year) in `year`;
    None when that year has no such day (29 February)."""
    try:
        if r.relative == "named" and r.day is None and r.month:
            start = date(year, r.month, 1)
            return start, month_end(start)
        if r.relative == "named" and r.month and r.day:
            day = date(year, r.month, r.day)
            return day, day
        if r.relative == "named_range" and r.month and r.day and r.to_month and r.to_day:
            first, last = (r.month, r.day), (r.to_month, r.to_day)
            return date(year, *first), date(year + (last < first), *last)
    except ValueError:
        return None
    return None


# A year the person picked for a period said without one (conversation_state.chosen_of).
YEAR_PICKED = "year:"
# An option's meaning for a year asked back (the pick itself is carried: Option.year).
_YEAR_MEANING = "연도 없이 말한 {asked}은(는) {year}년의 {asked}입니다."


class PeriodAsked(Exception):
    """A period said without a year that the data holds in several years: which year is
    the person's to say (answer asks it back)."""

    def __init__(self, asking: Clarification) -> None:
        super().__init__(asking.question)
        self.asking = asking


def picked_year(option: Option) -> int | None:
    """The year an option of a year asked back stands for (carried on it, Option.year)."""
    return option.year


def _named_label(period: RelativePeriod) -> str:
    """The named days on a choice card; its stable meaning keeps the original note."""
    language = READER.get()
    if language == "ko":
        return _asked(period).text
    months = (
        "",
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
    )

    def day(month: int | None, date: int | None) -> str:
        if language == "ja":
            return f"{month}月" + (f"{date}日" if date else "")
        return months[month or 0] + (f" {date}" if date else "")

    start = day(period.month, period.day)
    return (
        f"{start}–{day(period.to_month, period.to_day)}"  # noqa: RUF001
        if period.relative == "named_range"
        else start
    )


def _in_data_year(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    r: RelativePeriod,
    start: date,
    chosen: Sequence[str] = (),
) -> tuple[date, date, Note] | None:
    """A month, a day or a range of days said without a year, read in a year the data holds when the
    calendar's year (the latest begun by today) lies outside the data's years altogether ("7월 평균
    도착 지연" over nycflights13, data of 2013 alone, read as July 2026 is not answerable). Held in
    one year, that year is read and said (period.data_year); in several, the year the person picked
    earlier in the conversation (`chosen`, YEAR_PICKED), else asked back (PeriodAsked: a concrete
    either-or ask on a real ambiguity). None when the calendar's year is a year of the data, the
    data's span is not measured, or no year of it holds the days (the coverage note says so
    then)."""
    if r.relative not in ("named", "named_range") or r.from_day is not None:
        return None
    span = data_span(snapshot, spec)
    if span is None:
        return None
    first, newest = span
    if (first or newest).year <= start.year <= newest.year:
        return None
    years: dict[int, tuple[date, date]] = {}
    for year in range(newest.year, (first or newest).year - 1, -1):
        found = _named_in(r, year)
        if found is not None and found[0] <= newest and (first is None or found[1] >= first):
            years[year] = found
    if not years:
        return None
    asked = _asked(r).text
    picks = [int(c.removeprefix(YEAR_PICKED)) for c in chosen if c.startswith(YEAR_PICKED)]
    held = [y for y in reversed(picks) if y in years]
    if len(years) > 1 and not held:
        label = _named_label(r)
        options = [
            Option(
                label=asked_sentence("year_option", options="", word=label, year=str(year)),
                description=f"{begin}~{end}",
                meaning=_YEAR_MEANING.format(asked=asked, year=year),
                year=year,
            )
            for year, (begin, end) in years.items()
        ]
        raise PeriodAsked(
            Clarification(
                kind="choice",
                term=asked,
                question=asked_sentence(
                    "year",
                    word=label,
                    options=", ".join(f"{y}{_YEAR_SAID.get(READER.get(), '')}" for y in years),
                ),
                options=options,
            )
        )
    year = held[0] if held else next(iter(years))
    begin, end = years[year]
    return begin, end, note("period.data_year", asked=_asked(r), year=str(year))


def as_written(spec: QuerySpec, written: QuerySpec) -> QuerySpec:
    """`spec`, read on from the model's `written` (its period resolved to days), with its
    period as the model wrote it: the kind of a relative one, the days and quote of a
    stated one. A spec sent back is the model's call as made: echoed with the days code
    found and no quote, the model copied them, the copy read as days the question does not
    state, and the question went unanswered (period.unstated, after a compile error's
    send-back on "어제", "최근 2주")."""
    return spec.model_copy(
        update={"period": written.period, "period_relative": written.period_relative}
    )
