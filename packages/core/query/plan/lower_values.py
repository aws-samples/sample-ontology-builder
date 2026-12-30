"""Values and days as SQL (part of lower, query-compiler.md): a literal of a
column's type, a date or time column as a DATE or a TIMESTAMP however its form writes days,
the rows of a period, a time bucket, a predicate as §2.3 reads it: the complements
(`!=`, `not in`, `not like`) keep NULL rows, and a number computed on each row.
"""

import re
from collections.abc import Callable, Sequence
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from sqlglot import exp

from core.query.plan.bound import (
    BoundApplied,
    BoundCase,
    BoundColumn,
    BoundCondition,
    BoundDay,
    BoundElapsed,
    BoundExpression,
    BoundFigure,
    BoundMapped,
    BoundMoment,
    BoundNumber,
    BoundPredicate,
    BoundRounded,
    BoundSquareRoot,
    FigureOperand,
)
from core.query.plan.errors import PlanBug, Unsupported
from core.query.plan.expression import (
    ROUNDED_DIGITS,
    ROUNDED_PLACES,
    case_kind,
    functions_of,
    kind_of,
    numbers_kind,
    scale_of,
)
from core.query.plan.moments import moment_text, names_times, names_zone
from core.query.spec import COUNTED_BY_DATE
from core.sqltree import (
    cast,
    compact_day,
    compact_instant,
    fragment,
    iso_day,
    iso_instant,
    number,
    string,
    text_day,
)
from core.sqltree import column as col

_NUMERIC = ("tinyint", "smallint", "int", "integer", "bigint", "float", "real", "double", "decimal")

_POSITIVE = {"!=": "=", "not in": "in", "not like": "like"}


def _decimal_literal(kind: str, text: str) -> exp.Expr:
    """Exact fixed-point literals within the comparison's supported decimal range."""
    declared = re.fullmatch(r"decimal(?:\s*\(\s*(\d+)\s*(?:,\s*(\d+)\s*)?\))?", kind)
    if declared is None:
        return number(text)
    try:
        value = Decimal(text)
    except InvalidOperation:
        return number(text)
    if not value.is_finite():
        return number(text)
    if value.is_zero():
        zero = number(0)
        return exp.Neg(this=zero) if value.is_signed() else zero
    sign, digits, exponent = value.as_tuple()
    assert isinstance(exponent, int)
    # normalize()/abs() use the decimal context; strip only trailing zeroes instead.
    end = len(digits)
    while digits[end - 1] == 0:
        end -= 1
    exponent += len(digits) - end
    digits = digits[:end]
    whole, scale = max(0, len(digits) + exponent), max(0, -exponent)
    column_precision, column_scale = int(declared[1] or 38), int(declared[2] or 0)
    precision = max(column_precision - column_scale, whole) + max(column_scale, scale)
    if precision > 38:
        # Keep the existing literal semantics outside DECIMAL's common range.
        # In particular, never expand an arbitrarily large positive/negative exponent.
        return number(text)
    magnitude = Decimal((0, digits, exponent))
    literal = number(format(magnitude, "f"))
    return exp.Neg(this=literal) if sign else literal


def typed(kind: str, value: str) -> exp.Expr:
    """`value` as a literal of the column's type (resolve checked that it is one)."""
    kind = kind.lower()
    if kind.startswith(_NUMERIC):
        text = value.strip()
        if kind.startswith("decimal"):
            return _decimal_literal(kind, text)
        return number(text)
    if kind.startswith("boolean"):
        return exp.Boolean(this=value.lower() == "true")
    if kind.startswith("date"):
        return cast(string(value), "DATE")
    if kind.startswith("timestamp"):
        return _instant_literal(kind, value)
    return string(value)


def as_day(column: BoundColumn, ref: exp.Expr) -> exp.Expr:
    """A date or time column as a DATE, however its form writes days."""
    kind = column.type.lower()
    if kind.startswith("date"):
        return ref.copy()
    if kind.startswith("timestamp"):
        return cast(ref, "DATE")
    if column.form in ("iso_date", "iso_time"):
        return iso_day(ref)
    if column.form in ("compact_date", "compact_time"):
        return compact_day(ref)
    if column.form == "iso_or_compact":
        return text_day(ref)
    raise PlanBug("bug.date_form", column=column.name, use="day")


def _compact(column: BoundColumn, day: date) -> exp.Expr:
    """A day as a compact column holds it, in the column's own type: a partition of int or
    bigint (20260731) compared with a text is a statement Trino refuses."""
    return typed(column.type, day.strftime("%Y%m%d"))


def in_period(column: BoundColumn, ref: exp.Expr, start: date, end: date) -> exp.Expr:
    """The rows whose day falls in [start, end]; a text date is compared as it writes days,
    so that a period on a dated partition prunes it."""
    kind = column.type.lower()
    if kind.startswith("date"):
        return exp.Between(
            this=ref, low=cast(string(str(start)), "DATE"), high=cast(string(str(end)), "DATE")
        )
    if kind.startswith("timestamp"):
        # Half-open, the end the next day's midnight as a literal: an end written as the
        # last day's midnight plus a day was read (the answer's read, a person) as an end
        # before the last day (asked of "2024년"). Through the last day a date holds, no end.
        low = exp.GTE(this=ref.copy(), expression=cast(string(f"{start} 00:00:00"), "TIMESTAMP"))
        if end >= date.max:
            return low
        high = cast(string(f"{end + timedelta(days=1)} 00:00:00"), "TIMESTAMP")
        return exp.and_(low, exp.LT(this=ref.copy(), expression=high))
    if column.form == "iso_date":
        return exp.Between(this=ref, low=string(str(start)), high=string(str(end)))
    if column.form == "compact_date":
        return exp.Between(this=ref, low=_compact(column, start), high=_compact(column, end))
    return exp.Between(
        this=as_day(column, ref),
        low=cast(string(str(start)), "DATE"),
        high=cast(string(str(end)), "DATE"),
    )


def bucket(grain: str, day: exp.Expr) -> exp.Expr:
    return fragment("date_trunc(:g, :d)", g=string(grain), d=day)


def compare(p: BoundPredicate, ref: exp.Expr) -> exp.Expr:
    """§2.3: `=`, `in`, `like` and comparisons as SQL (a NULL row is out); their
    complements keep the NULL rows; is null as is."""
    if p.op == "is null":
        return exp.Is(this=ref.copy(), expression=exp.Null())
    if p.op == "is not null":
        return exp.not_(exp.Is(this=ref.copy(), expression=exp.Null()))
    if p.op in _POSITIVE:
        of = BoundPredicate(p.column, _POSITIVE[p.op], p.values)
        # A text that writes no day, or no time, is a row of no value, as one of none is.
        read = _text_days(of, ref)
        if read is None:
            read = _text_instants(of, ref)
        none = ref if read is None else read.this
        positive = compare(of, ref)
        return exp.paren(
            exp.or_(exp.Is(this=none.copy(), expression=exp.Null()), exp.not_(exp.paren(positive)))
        )
    kind = p.column.type
    if (whole := _whole_days(p, ref)) is not None:
        return whole
    if (written := _text_days(p, ref)) is not None:
        return written
    if (instants := _text_instants(p, ref)) is not None:
        return instants
    if p.op == "between":
        low, high = (typed(kind, v) for v in p.values)
        return exp.Between(this=ref.copy(), low=low, high=high)
    if p.op == "like":
        # A text's containment whatever its letters' case: '%Diabetes%' read "... type 2
        # diabetes mellitus" too. One term contained (%term%) is that term as
        # a word (query/words.py): not "Prediabetes". An exact value (=, in) stays exact.
        from core.query.words import by_pattern, contained_term, word_pattern

        text = exp.Lower(this=cast(ref, "VARCHAR"))
        term = contained_term(p.values[0])
        if term is not None and by_pattern(term):
            return exp.RegexpLike(this=text, expression=string(word_pattern(term)))
        return exp.Like(this=text, expression=exp.Lower(this=string(p.values[0])))
    if p.op == "in" or (p.op == "=" and len(p.values) > 1):
        return exp.In(this=ref.copy(), expressions=[typed(kind, v) for v in p.values])
    ops = {"=": exp.EQ, ">": exp.GT, ">=": exp.GTE, "<": exp.LT, "<=": exp.LTE}
    return ops[p.op](this=ref.copy(), expression=typed(kind, p.values[0]))


_INSTANTS = ("timestamp", "datetime")


def _whole_days(p: BoundPredicate, ref: exp.Expr) -> exp.Expr | None:
    """§2.3: a condition of days (YYYY-MM-DD) on a time-of-day column reads whole days,
    as a period does (in_period): `= d` is [d, d+1), `between a and b` [a, b+1), `<= d`
    before d+1, `> d` from d+1; `<` and `>=` are at d's midnight already. A day as an
    instant (its 00:00) left the last day's rows out. None: not such a condition (a value
    with a time of day is the instant it says)."""
    if not p.column.type.lower().startswith(_INSTANTS) or p.op not in _DAY_OPS:
        return None
    if not p.values or not all(_DAY.fullmatch(v) for v in p.values):
        return None
    try:
        days = [date.fromisoformat(v) for v in p.values]
    except ValueError:
        return None

    def at(day: date) -> exp.Expr:
        return cast(string(f"{day} 00:00:00"), "TIMESTAMP")

    def within(start: date, end: date) -> exp.Expr:
        return exp.and_(
            exp.GTE(this=ref.copy(), expression=at(start)),
            exp.LT(this=ref.copy(), expression=at(end + timedelta(days=1))),
        )

    if p.op == "between":
        return exp.paren(within(days[0], days[1]))
    if p.op in ("=", "in"):
        return exp.paren(exp.or_(*(exp.paren(within(d, d)) for d in days)))
    if p.op == "<=":
        return exp.LT(this=ref.copy(), expression=at(days[0] + timedelta(days=1)))
    return exp.GTE(this=ref.copy(), expression=at(days[0] + timedelta(days=1)))  # ">"


# Text forms a day is read off as a DATE (as_day); an ISO day's text compares as its day.
_READ_AS_DAY = ("iso_time", "compact_time", "iso_or_compact")
_TEXT_DAY_OPS = ("between", "=", "in", "<", "<=", ">", ">=")


def _text_days(p: BoundPredicate, ref: exp.Expr) -> exp.Expr | None:
    """§2.3: a condition of days (YYYY-MM-DD) on a text time column reads each row's day
    as its form writes it (date_form, by the profile): a time of day's text
    ("2026-07-31 04:58:44", "20260731045844", either when not measured) as its DATE; a
    compact day's text with the days written compact, as text, so a partition prunes. An
    ISO day's text compares as written already. Compared as text, BETWEEN '2026-07-31'
    AND '2026-07-31' left that day's rows out. None: not such a condition."""
    form = p.column.form
    if form not in (*_READ_AS_DAY, "compact_date") or p.op not in _TEXT_DAY_OPS:
        return None
    if not p.values or not all(_DAY.fullmatch(v) for v in p.values):
        return None
    try:
        days = [date.fromisoformat(v) for v in p.values]
    except ValueError:
        return None
    literals: list[exp.Expr]
    if form == "compact_date":
        this, literals = ref.copy(), [_compact(p.column, d) for d in days]
    else:
        this, literals = as_day(p.column, ref), [_day_literal(d) for d in days]
    if p.op == "between":
        return exp.Between(this=this, low=literals[0], high=literals[1])
    if p.op == "in" or (p.op == "=" and len(literals) > 1):
        return exp.In(this=this, expressions=literals)
    ops = {"=": exp.EQ, ">": exp.GT, ">=": exp.GTE, "<": exp.LT, "<=": exp.LTE}
    return ops[p.op](this=this, expression=literals[0])


# How a text of each form that writes a time is read as the moment it says.
_AS_INSTANT = {"iso_time": iso_instant, "compact_time": compact_instant}


def _text_instants(p: BoundPredicate, ref: exp.Expr) -> exp.Expr | None:
    """Definition table cond.moment: a condition of times of day on a text time column compares
    moments, both sides read as TIMESTAMPs, never as text: '2026-07-31 00:00:30' against
    2026-07-31T00:00:10Z as strings compares ' ' with 'T', and against 20260731000010 '-' with
    '0', before every time of its year. A bound is kept to its second (a range read as its whole
    day counted 5, not 3). None: not such a condition (a rule's value on a text of no one form is
    the text the column holds)."""
    read = _AS_INSTANT.get(p.column.form or "")
    if read is None or not names_times(p.op, p.values):
        return None
    this, literals = read(ref), [_instant_literal("timestamp", v) for v in p.values]
    if p.op == "between":
        return exp.Between(this=this, low=literals[0], high=literals[1])
    if p.op == "in" or (p.op == "=" and len(literals) > 1):
        return exp.In(this=this, expressions=literals)
    ops = {"=": exp.EQ, ">": exp.GT, ">=": exp.GTE, "<": exp.LT, "<=": exp.LTE}
    return ops[p.op](this=this, expression=literals[0])


def _instant_literal(kind: str, value: str) -> exp.Expr:
    """A day or a time as a literal of a TIMESTAMP (moments.moment_text): to the microsecond where
    it says one (to the millisecond, 23:59:59.999999 is the next day's midnight), and at UTC where
    both it and the column's type say a zone."""
    try:
        text = moment_text(value)
    except ValueError:
        text = value  # a rule's, as the knowledge holds it
    to = "TIMESTAMP(6)" if len(text.partition(".")[2]) > 3 else "TIMESTAMP"
    if "zone" in kind and names_zone(value):
        return cast(string(f"{text} UTC"), f"{to} WITH TIME ZONE")
    return cast(string(text), to)


_DAY_OPS = ("between", "=", "in", "<=", ">")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_UNIT_SECONDS = {"day": 86400, "hour": 3600, "minute": 60, "second": 1}


def _moment(column: BoundColumn, ref: exp.Expr) -> exp.Expr:
    """A date or time column as a TIMESTAMP (a day at its midnight)."""
    kind = column.type.lower()
    if kind.startswith("timestamp"):
        return ref.copy()
    if column.form in ("iso_time", "compact_time"):
        raise Unsupported("plan.unplanned", field="time.text_form")
    return cast(as_day(column, ref), "TIMESTAMP")


def _day_literal(day: date) -> exp.Expr:
    return cast(string(str(day)), "DATE")


def _exact_literal(value: Decimal, scale: int) -> exp.Expr:
    """A number as an exact literal: an integer as one, any other a DECIMAL of `scale` digits
    after the point and as many before it as it needs (never a DOUBLE: Athena reads a
    literal with a point as one)."""
    if scale == 0:
        whole = format(value.quantize(Decimal(1)), "f")
        return exp.Neg(this=number(whole[1:])) if whole.startswith("-") else number(whole)
    written = value.quantize(Decimal(1).scaleb(-scale))
    digits = len(str(abs(int(written))))  # a fraction's whole part is one 0
    return cast(string(format(written, "f")), f"DECIMAL({digits + scale},{scale})")


def _moment_sql(ref: Callable[[BoundColumn], exp.Expr], m: BoundMoment, by_day: bool) -> exp.Expr:
    """A moment of the row (definition table expression.elapsed) as its DATE, or as the
    TIMESTAMP it is stored as (`by_day` False: only a time's column is bound so)."""
    if isinstance(m, BoundDay):
        return _day_literal(m.day)
    if isinstance(m, BoundColumn):
        return as_day(m, ref(m)) if by_day else ref(m)
    first, *rest = (_moment_sql(ref, x, by_day) for x in m.among)
    if m.kind == "first_of":
        return exp.Coalesce(this=first, expressions=rest)
    # Trino's GREATEST and LEAST are NULL where one of theirs is, as the definition says.
    chosen = exp.Greatest if m.kind == "latest_of" else exp.Least
    return chosen(this=first, expressions=rest, ignore_nulls=False)


def _elapsed_sql(ref: Callable[[BoundColumn], exp.Expr], e: BoundElapsed) -> exp.Expr:
    """Definition table expression.elapsed: the days, or the whole months or years, between two
    dates, or the hours, minutes or seconds between two times, with the part of one left over
    or toward zero."""
    by_day = e.unit in COUNTED_BY_DATE
    start, end = _moment_sql(ref, e.start, by_day), _moment_sql(ref, e.end, by_day)
    if by_day:
        # (Of two dates it counts a month or a year once it is over, as the definition does.)
        return fragment(f"date_diff('{e.unit}', :s, :e)", s=start, e=end)
    if not e.whole:
        return fragment(
            "CAST(date_diff('millisecond', :s, :e) AS DOUBLE) / :u",
            s=start,
            e=end,
            u=number(1_000 * _UNIT_SECONDS[e.unit]),
        )
    if e.unit == "second":
        return fragment("date_diff('second', :s, :e)", s=start, e=end)
    return fragment(
        "CAST(truncate(CAST(date_diff('second', :s, :e) AS DOUBLE) / :u) AS BIGINT)",
        s=start,
        e=end,
        u=number(_UNIT_SECONDS[e.unit]),
    )


def _rounded_sql(value: exp.Expr, e: BoundRounded) -> exp.Expr:
    """Definition table expression.rounded: `value` brought to a multiple of the unit, a
    DECIMAL of the unit's places. It is read as the decimal it stands for first, a DOUBLE by
    its 15 significant digits (0.1 * 570 is 56.99999999999999 and down 57), and no quotient is
    taken of it: a unit that is a power of ten cuts its digits, of any other the remainder is
    taken off. A number of more digits than a DECIMAL holds, or none, has no value."""
    of = f"DECIMAL({ROUNDED_DIGITS}, {ROUNDED_PLACES})"
    in_double = kind_of(e.value, "")[0] == "double"
    read = fragment(
        f"TRY_CAST(format('%.14e', :v) AS {of})" if in_double else f"TRY_CAST(:v AS {of})",
        v=value,
    )
    if e.unit.normalize().as_tuple().digits == (1,):
        places = -e.unit.adjusted()
        cut = "round(:x, :n)" if e.way == "nearest" else "truncate(:x, :n)"
        made = fragment(
            cut,
            x=_past(read, e) if e.way == "up" else read,
            n=number(places) if places >= 0 else exp.Neg(this=number(-places)),
        )
    else:
        past = read if e.way == "down" else exp.paren(_past(read, e), copy=False)
        made = fragment(":x - :x % :u", x=past, u=_exact_literal(e.unit, scale_of(e.unit)))
    return cast(made, f"DECIMAL({ROUNDED_DIGITS}, {scale_of(e.unit)})")


def _past(read: exp.Expr, e: BoundRounded) -> exp.Expr:
    """A number as far on from zero as makes cutting it to a multiple of the unit bring it to
    the one above (all of a unit but the least it is read to), or to the nearer (half of one)."""
    far = e.unit / 2 if e.way == "nearest" else e.unit - Decimal(1).scaleb(-ROUNDED_PLACES)
    return fragment(":x + sign(:x) * :far", x=read, far=_exact_literal(far, scale_of(far)))


def _applied_sql(e: BoundApplied, of: Sequence[exp.Expr]) -> exp.Expr:
    """Definition table expression.applied: the function of a row's numbers (`of`), each read as
    a DOUBLE. Trino's come to NaN or to an infinity where there is no value (the logarithm of 0
    or below, a root of a number below 0, 0 to a power below 0, a number past every DOUBLE):
    there is none here. A number without its sign (ABS) is one wherever it is."""
    if e.name == "abs":
        return exp.Abs(this=of[0].copy())
    first, *by = map(_double_sql, e.numbers(), of, strict=True)
    made: exp.Expr
    if e.name == "power":
        made = exp.Pow(this=first, expression=by[0])
    elif e.name == "log10":
        # By its name: sqlglot writes a LOG10 as LOG(10, x), which Trino divides two natural
        # logarithms for (2.9999999999999996 of 1000).
        made = exp.Anonymous(this="LOG10", expressions=[first])
    else:
        made = fragment(f"{e.name}(:v)", v=first)
    if not any(functions_of(x) for x in e.numbers()):
        return fragment("IF(is_finite(:v), :v)", v=made)
    # Of a function of another the value is written once, whatever number of them there is:
    # Athena compares NaN unequal to itself, so each of the three is told by the engine's own
    # spelling of it (a finite DOUBLE comes back from its text as it was).
    text: exp.Expr = cast(made, "VARCHAR")
    for none in ("NaN", "Infinity", "-Infinity"):
        text = fragment(f"NULLIF(:v, CAST(CAST('{none}' AS DOUBLE) AS VARCHAR))", v=text)
    return cast(text, "DOUBLE")


def _double_sql(e: BoundExpression, value: exp.Expr) -> exp.Expr:
    """A row's number (`value`, its SQL) as the DOUBLE a function takes."""
    if isinstance(e, BoundNumber):
        written = repr(abs(float(e.value)))
        literal = number(written if "e" in written else f"{written}E0")
        return exp.Neg(this=literal) if e.value < 0 else literal
    return value if kind_of(e, "")[0] == "double" else cast(value, "DOUBLE")


def expression_sql(
    ref: Callable[[BoundColumn], exp.Expr],
    e: BoundExpression,
    condition: Callable[[BoundCondition], exp.Expr],
) -> exp.Expr:
    """Definition table measure.expression on a row: its columns as `ref` reads them (an
    integer one a BIGINT, a REAL one a DOUBLE: never narrower than the figure), numbers
    exact, a mapped column's values each its number (any other value, or none, `otherwise`,
    else NULL), + - * as Trino computes exact numbers, and a quotient of DOUBLE operands,
    NULL where the divisor is 0 (the plan divides in DOUBLE: an integer quotient is never
    cut to its whole part, a decimal one never to its operands' scale). A case
    (expression.case) is a CASE WHEN of its conditions as `condition` writes them, each
    COALESCEd to FALSE: a choice of the row's number, never a figure's own condition on its
    rows (contradiction.py reads those), and its numbers each cast to the type they have
    together (expression.case_kind), a decimal never a DOUBLE. The time between two moments
    (expression.elapsed) is a whole number of its unit, or a DOUBLE with a part of one. A
    number brought to a multiple of a unit (expression.rounded) is a DECIMAL (_rounded_sql), a
    function of one (expression.applied) a DOUBLE (_applied_sql)."""
    if isinstance(e, BoundColumn):
        value = ref(e)
        kind = e.type.lower()
        if kind.startswith(("tinyint", "smallint", "int")):
            return cast(value, "BIGINT")
        if kind.startswith(("float", "real")):
            return cast(value, "DOUBLE")
        return value
    if isinstance(e, BoundNumber):
        return _exact_literal(e.value, numbers_kind([e.value])[1])
    if isinstance(e, BoundElapsed):
        return _elapsed_sql(ref, e)
    if isinstance(e, BoundRounded):
        return _rounded_sql(expression_sql(ref, e.value, condition), e)
    if isinstance(e, BoundApplied):
        return _applied_sql(e, [expression_sql(ref, x, condition) for x in e.numbers()])
    if isinstance(e, BoundMapped):
        numbers = [n for _, n in e.numbers] + ([e.otherwise] if e.otherwise is not None else [])
        scale = numbers_kind(numbers)[1]
        # CASE column WHEN value THEN number: a value read, never a condition on the rows
        # (a figure's own CASE WHEN, contradiction.py), and a NULL meets no value.
        ifs = [
            exp.If(this=typed(e.column.type, value), true=_exact_literal(n, scale))
            for value, n in e.numbers
        ]
        default = _exact_literal(e.otherwise, scale) if e.otherwise is not None else None
        return exp.Case(this=ref(e.column), ifs=ifs, default=default)
    if isinstance(e, BoundCase):
        kind, scale = case_kind(e, "")
        as_type = {"integer": None, "decimal": f"DECIMAL(38,{scale})", "double": "DOUBLE"}[kind]

        def number_of(x: BoundExpression) -> exp.Expr:
            value = expression_sql(ref, x, condition)
            return cast(value, as_type) if as_type is not None else value

        return exp.Case(
            ifs=[
                exp.If(this=exp.func("coalesce", condition(when), exp.false()), true=number_of(x))
                for when, x in e.branches
            ],
            default=number_of(e.otherwise) if e.otherwise is not None else None,
        )
    if isinstance(e, BoundSquareRoot):
        # A nested root propagates an invalid operand through every outer root.
        # Keep the actual sequence of SQRT operations and guard its result once.
        operand = e.value
        levels = 1
        while isinstance(operand, BoundSquareRoot):
            levels += 1
            operand = operand.value
        value = cast(expression_sql(ref, operand, condition), "DOUBLE")
        if isinstance(operand, BoundColumn | BoundNumber):
            value = fragment("IF(:v BETWEEN 0E0 AND CAST('Infinity' AS DOUBLE), :v)", v=value)
            for _ in range(levels):
                value = fragment("SQRT(:v)", v=value)
            return value
        value = fragment("TRY(SQRT(:v))", v=value)
        for _ in range(levels - 1):
            value = fragment("SQRT(:v)", v=value)
        # Athena compares NaN unequal to itself. Use the engine's own spelling;
        # finite DOUBLEs round-trip through VARCHAR, including subnormal values.
        return fragment(
            "CAST(NULLIF(CAST(:v AS VARCHAR), CAST(CAST('NaN' AS DOUBLE) AS VARCHAR)) AS DOUBLE)",
            v=value,
        )
    left = expression_sql(ref, e.left, condition)
    right = expression_sql(ref, e.right, condition)
    if e.op == "/":
        return fragment("CAST(:a AS DOUBLE) / nullif(CAST(:b AS DOUBLE), 0)", a=left, b=right)
    made = {"+": exp.Add, "-": exp.Sub, "*": exp.Mul}[e.op]
    return exp.paren(made(this=left, expression=right), copy=False)


def formula_sql(e: FigureOperand, of: str | None = None) -> exp.Expr:
    """Definition table derive.formula on a group (its figures the columns of `of`, where that is
    named): each figure and each number a DOUBLE, + - * and / of them, a quotient NULL where its
    divisor is 0, and no value where a figure the formula reads has none (every operation of a
    NULL is one)."""
    if isinstance(e, BoundFigure):
        return cast(col(of, f"m{e.measure}"), "DOUBLE")
    if isinstance(e, BoundNumber):
        return cast(_exact_literal(e.value, numbers_kind([e.value])[1]), "DOUBLE")
    left, right = formula_sql(e.left, of), formula_sql(e.right, of)
    if e.op == "/":
        return exp.paren(fragment(":a / nullif(:b, 0)", a=left, b=right), copy=False)
    made = {"+": exp.Add, "-": exp.Sub, "*": exp.Mul}[e.op]
    return exp.paren(made(this=left, expression=right), copy=False)


def labelled[C](
    branches: Sequence[tuple[C, str]], otherwise: str | None, condition: Callable[[C], exp.Expr]
) -> exp.Expr:
    """Labels chosen by ordered branches (definition table dim.labels, measure.labels): CASE
    WHEN of each branch's condition as `condition` writes it, COALESCEd to FALSE (a branch
    whose condition is unknown on a row or a group is not its label), then its label; none,
    `otherwise` (else NULL). The labels are the question's words, written as text literals."""
    return exp.Case(
        ifs=[
            exp.If(this=exp.func("coalesce", condition(c), exp.false()), true=string(label))
            for c, label in branches
        ],
        default=string(otherwise) if otherwise is not None else None,
    )
