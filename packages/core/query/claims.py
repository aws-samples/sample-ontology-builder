"""A reason's words held to the SQL that ran: a sentence saying a step was not taken (no filter, no
unit conversion, no join) when the SQL takes it is dropped ("Nancy에게 보고하는 직원" listing the
three who report to her, the reason saying "ID를 추측해 필터링하지 않았습니다"; "트랙 평균 길이(분)"
read in minutes, the reason saying it could compute milliseconds only). Which sentence denies
which step is what the model that wrote it says (said.Said: not_filtered, not_converted, …, each
quoting its words); what the SQL does is read from the SQL. The prose is never scanned for
words: a sentence no item quotes, or one claiming nothing the SQL contradicts, stays.
"""

from collections.abc import Callable, Sequence
from fractions import Fraction

import sqlglot
from sqlglot import exp

from core.query.notes import Note, note
from core.query.said import Said, held, quoted

# The kinds of claim a reason's words deny a step by (said.Said).
_DENIALS = frozenset({"not_filtered", "not_converted", "not_joined", "not_self_joined"})


def _filters(tree: exp.Expression) -> bool:
    """Whether the SQL keeps rows by a value: a comparison of a column with a literal."""
    kinds = (exp.EQ, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.Like, exp.ILike, exp.In)
    for node in tree.find_all(*kinds):
        literals = [n for n in node.find_all(exp.Literal) if not isinstance(n.parent, exp.Cast)]
        if literals and any(isinstance(n, exp.Column) for n in node.find_all(exp.Column)):
            return True
    return False


def _converts(tree: exp.Expression) -> bool:
    """Whether the SQL scales a value by a number (a unit's conversion: / 60000, * 100)."""
    for node in tree.find_all(exp.Div, exp.Mul):
        if any(isinstance(side, (exp.Literal, exp.Cast)) and side.find(exp.Literal)
               for side in (node.left, node.right)):  # fmt: skip
            return True
    return False


def _joins(tree: exp.Expression) -> bool:
    """Whether the SQL reads two row sources together (a JOIN, or two sources of one FROM,
    as Ontop writes them: sqlglot reads either as a join)."""
    return any(True for _ in tree.find_all(exp.Join))


def filtered_values(sql: str) -> set[str]:
    """The string values the SQL keeps rows by (`'Nancy' = first_name`)."""
    try:
        tree = sqlglot.parse_one(sql, dialect="trino")
    except Exception:
        return set()
    kinds = (exp.EQ, exp.NEQ, exp.Like, exp.ILike, exp.In)
    return {
        lit.this
        for node in tree.find_all(*kinds)
        for lit in node.find_all(exp.Literal)
        if lit.is_string and lit.this.strip() and any(node.find_all(exp.Column))
    }


_TAKEN: dict[str, Callable[[exp.Expression], bool]] = {
    "filter": _filters,
    "convert": _converts,
    "join": _joins,
}


def steps_taken(sql: str) -> set[str]:
    """The steps the SQL takes (filter, convert, join); none when it does not parse."""
    try:
        tree = sqlglot.parse_one(sql, dialect="trino")
    except Exception:
        return set()
    return {step for step, taken in _TAKEN.items() if taken(tree)}


def scale_factors(sql: str) -> set[str]:
    """The numbers the SQL scales a value by (/ 60000, * 100), as plain digits: of one it
    multiplies by a part of one (* 0.01) what it divides by, too."""
    try:
        tree = sqlglot.parse_one(sql, dialect="trino")
    except Exception:
        return set()
    found = set()
    for node in tree.find_all(exp.Div, exp.Mul):
        for side in (node.left, node.right):
            if not isinstance(side, (exp.Literal, exp.Cast)):
                continue
            literal = side if isinstance(side, exp.Literal) else side.find(exp.Literal)
            if literal is not None and (not literal.is_string or _written(side, literal)):
                found.add(_digits(literal.this))
    return (found | {_over(n) for n in found}) - {""}


def _written(cast: exp.Expression, literal: exp.Literal) -> bool:
    """Whether a text is a number a plan writes exactly: CAST('0.01' AS DECIMAL(3, 2))."""
    return cast.this is literal and cast.is_type(*exp.DataType.NUMERIC_TYPES)


def _over(number: str) -> str:
    """What a value is divided by that is multiplied by a part of one: 100, by 0.01."""
    try:
        part = Fraction(number)
    except ValueError:
        return ""
    return str(part.denominator) if part < 1 and part.numerator == 1 else ""


def _digits(number: str) -> str:
    """A number as plain digits: 60,000 and 60000.0 are 60000."""
    plain = number.replace(",", "")
    return plain[:-2] if plain.endswith(".0") else plain


def _self_joins(sql: str) -> bool:
    """Whether the SQL reads one table twice (a table's join to itself)."""
    try:
        tree = sqlglot.parse_one(sql, dialect="trino")
    except Exception:
        return False
    names = [t.name for t in tree.find_all(exp.Table)]
    return len(names) != len(set(names))


def held_to_sql(text: str, said: Sequence[Said], sql: str) -> str:
    """`text` without its sentences that deny a step the SQL takes, the very one, as the
    model that wrote them said they do (`said`, each quoting its words): a filter by the
    value it names, a conversion by the factor it names (or any conversion, when it names
    none), a join (a join to itself, for one it calls so). A denial of another step
    (another conversion, a filter by a value the SQL does not hold) is true and stays, as
    do words no item quotes (module docstring)."""
    if not text.strip() or not sql.strip():
        return text
    denials = [s for s in quoted(text, said) if s.kind in _DENIALS]
    taken = steps_taken(sql) if denials else set()
    if not taken:
        return text
    values = {v.casefold() for v in filtered_values(sql)} if "filter" in taken else set()
    factors = scale_factors(sql) if "convert" in taken else set()
    self_joined = "join" in taken and _self_joins(sql)

    def contradicted(item: Said) -> bool:
        value = item.value.strip()
        if item.kind == "not_filtered":
            # A filter by a value the quote names: one naming none is of another filter.
            return bool(value) and value in item.quote and value.casefold() in values
        if item.kind == "not_converted":
            return "convert" in taken and (not value or _digits(value) in factors)
        if item.kind == "not_joined":
            return "join" in taken
        return self_joined  # not_self_joined

    return held(text, denials, contradicted, by="sentence")


# The words an earlier attempt shows beside a later path's answer when its own words
# denied a step that answer's SQL takes.
OTHER_PATH = "fallthrough.other_path"


def attempt_shown(reason: str, said: Sequence[Said], sql: str) -> Note | None:
    """The note an earlier attempt is shown by beside an answer whose SQL is `sql`, when
    its reason denies a step that SQL takes; None when it denies none (shown as it is)."""
    if not reason.strip() or held_to_sql(reason, said, sql) == reason:
        return None
    return note(OTHER_PATH)


def held_spec_reason(reason: str, said: Sequence[Said], sql: str) -> str:
    """A failed attempt's reason, carried on a later path's answer, held to that answer's
    SQL: its denials of a step the SQL takes give way to the neutral attempt words."""
    kept = held_to_sql(reason, said, sql)
    if kept == reason:
        return reason
    from core.query.asked_words import asked

    # In the reader's language, as the reason around it is written.
    return " ".join(p for p in (kept, asked("other_path", options="")) if p)


def held_note(written: Note, said: Sequence[Said], sql: str) -> Note | None:
    """A `text` note (a path's own words) held to the SQL it explains; None when nothing
    of it is left. Any other note is code's, as it is."""
    if written.code != "text":
        return written
    text = held_to_sql(str(written.params.get("text", "")), said, sql)
    return note("text", text=text) if text.strip() else None
