"""Times of day written in a condition (definition table cond.moment), compared as the moments they
say and never as text.

What is written. `2026-07-31 09:00`, a blank or a T before the time, to the minute, the second or
below, is the time the column's own clock shows; a Z after it says UTC's, as which a time of no
zone is read. One with an offset from UTC is another clock's: compared where the column's times say
their zone, both at UTC, and sent back where they say none, for no one can tell how far apart the
two are. An hour 24 is the next day's midnight. A day and a time may be written without marks, as
some columns write theirs (20260731090000). A day beside a time in a range is a whole one, as it is
alone: a range starts at its midnight, or ends with its last moment.

What the column holds. A TIMESTAMP is compared as it is. A text is read in the one form its values
were seen to be written in, a day and a time with nothing after them but a Z (sqltree.iso_instant,
compact_instant); a row's text that is none is a row of no value. Where every end of a range is its
day's first or last moment the condition is one of whole days, asked as those are of every text,
one of a day alone too. Any other is no value of a column that writes days alone, and is left to
another path where the column's form was not seen, or is several."""

import re
from datetime import UTC, datetime, time

from core.knowledge.date_parts import says_zone
from core.knowledge.model import ColumnKnowledge, TableKnowledge
from core.knowledge.sql import is_time
from core.query.plan.bound import BoundColumn
from core.query.plan.errors import ResolveError, Unsupported
from core.sqltree import COMPACT_INSTANT, ISO_INSTANT

_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_TIMED = re.compile(
    r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(Z|[+-]\d{2}(?::?\d{2})?)?"
)
_UNMARKED = re.compile(r"(\d{4})(\d{2})(\d{2})(?:(\d{2})(\d{2})(\d{2}))?")
# A day's last second, or what of it is written in nines.
_LAST = re.compile(r".{10}[ T]23:59:59(?:\.9+)?(?:Z|[+-]00(?::?00)?)?")
# What the engine reads in a literal of a TIMESTAMP as it is written.
_AS_WRITTEN = re.compile(r"\d{4}-\d{2}-\d{2}( ([01]\d|2[0-3]):\d{2}(:\d{2}(\.\d{1,6})?)?)?")

_COMPLEMENT_OF = {"!=": "=", "not in": "in"}
_OPS = ("=", "in", "between", "<", "<=", ">", ">=")
# Whether each end of a range of whole days is its day's first moment, or its last.
_FROM_FIRST = {"between": (True, False), ">=": (True,), "<": (True,), ">": (False,), "<=": (False,)}
# The texts of each form that write a time, whole.
_WHOLE = {"iso_time": ISO_INSTANT, "compact_time": COMPACT_INSTANT}


def names_times(op: str, values: tuple[str, ...]) -> bool:
    """Whether a condition compares with times of day: a value of it at least is one, and any other
    a day (its midnight)."""
    return (
        op in _OPS
        and any(map(_TIMED.fullmatch, values))
        and all(_TIMED.fullmatch(v) or _DAY.fullmatch(v) for v in values)
    )


def names_zone(value: str) -> bool:
    """Whether a time is written with the zone it is of."""
    return (m := _TIMED.fullmatch(value)) is not None and m.group(1) is not None


def moment_text(value: str) -> str:
    """A day, or a day and a time, as the engine reads it in a literal of a TIMESTAMP: with a blank
    between and no zone (one of an offset, at UTC), what is below the microsecond cut (rounded,
    23:59:59.9999999 is the next day's midnight). ValueError where no calendar or clock has it."""
    moment = _moment(value)
    return value if _AS_WRITTEN.fullmatch(value) else moment.isoformat(sep=" ")


def asked(
    column: BoundColumn, known: ColumnKnowledge | None, op: str, values: tuple[str, ...]
) -> tuple[str, ...]:
    """The values of a condition as a column of times is asked them: with marks, and whole days of
    a text as days. What it can not be asked is refused, or left to another path."""
    timestamp = column.type.lower().startswith("timestamp")
    if not timestamp and (known is None or not column.text or not is_time(known)):
        return values
    op, table = _COMPLEMENT_OF.get(op, op), column.table.knowledge
    written = tuple(map(_marked, values))
    if not timestamp and not names_times(op, written):
        # Days alone are read of every text (§2.3); as a column of theirs writes them, as text.
        own = column.form in (None, "compact_date") or not all(map(_a_day, written))
        return values if own else written
    zoned = "zone" in column.type.lower() if known is None else says_zone(table, known)
    for value, said in zip(values, written, strict=True):
        try:
            if not (_DAY.fullmatch(said) or _TIMED.fullmatch(said)):
                raise ValueError(value)
            _moment(said)
        except ValueError as error:
            raise ResolveError(
                "filter.value_type", value=value, column=column.name, type=column.type
            ) from error
        if _offset(said) and not zoned:
            raise ResolveError("filter.value_zone", value=value, column=column.name)
    if op == "in" and names_times(op, written) and any(map(_DAY.fullmatch, written)):
        raise Unsupported("plan.unplanned", field="time.days_among_times")
    if timestamp or known is None:
        return _to_its_end(op, written)
    if (days := _whole_days(op, written)) is not None:
        return days
    if column.form in ("iso_date", "compact_date"):
        timed = next(v for v, said in zip(values, written, strict=True) if _TIMED.fullmatch(said))
        raise ResolveError("filter.value_type", value=timed, column=column.name, type="YYYY-MM-DD")
    if not _seen_whole(table, known, column.form):
        raise Unsupported("plan.unplanned", field="time.text_form")
    return _to_its_end(op, written)


def _to_its_end(op: str, values: tuple[str, ...]) -> tuple[str, ...]:
    """A range from a time to a day, to that day's last moment (§2.3: `<= d` is through d)."""
    if op != "between" or not names_times(op, values) or not _DAY.fullmatch(values[1]):
        return values
    return values[0], f"{values[1]} 23:59:59.999999"


def _whole_days(op: str, values: tuple[str, ...]) -> tuple[str, ...] | None:
    """The days a range is of whose every end is its day's first or last moment: from 2026-07-01
    00:00:00 to 2026-07-31 23:59:59 is 07-01 to 07-31. None: any other condition."""
    if (firsts := _FROM_FIRST.get(op)) is None:
        return None
    days = [_day_met(v, first=first) for v, first in zip(values, firsts, strict=True)]
    return None if None in days else tuple(d for d in days if d is not None)


def _day_met(value: str, *, first: bool) -> str | None:
    """The day a time is the first moment of, or the last; a day alone, itself."""
    if _DAY.fullmatch(value):
        return value
    if _offset(value):
        return None  # another clock's
    if not first:
        return value[:10] if _LAST.fullmatch(value) else None
    moment = _moment(value)
    return moment.date().isoformat() if moment.time() == time.min else None


def _seen_whole(table: TableKnowledge, column: ColumnKnowledge, form: str | None) -> bool:
    """Whether every value a column was seen to hold is one its form's times are read from."""
    newest = table.latest_partition.get(column.name)
    seen = [newest] if newest else [v for v in column.values if v]
    return form in _WHOLE and all(re.search(_WHOLE[form], v) for v in seen)


def _a_day(value: str) -> bool:
    try:
        return _DAY.fullmatch(value) is not None and bool(datetime.fromisoformat(value))
    except ValueError:
        return False


def _marked(value: str) -> str:
    """A day or a time written without marks, with them."""
    if (m := _UNMARKED.fullmatch(value)) is None:
        return value
    day = "-".join(m.group(1, 2, 3))
    return day if m.group(4) is None else f"{day} {':'.join(m.group(4, 5, 6))}"


def _offset(value: str) -> bool:
    """Whether a time is of another clock than UTC's."""
    return bool(datetime.fromisoformat(value).utcoffset())


def _moment(value: str) -> datetime:
    """The moment a day (its midnight) or a day and a time say, at UTC where it gives an offset."""
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        return moment
    try:
        return moment.astimezone(UTC).replace(tzinfo=None)
    except OverflowError as error:
        raise ValueError(value) from error
