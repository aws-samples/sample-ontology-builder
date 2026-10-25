"""A reason's words held to the SQL that ran: a sentence saying a step was not taken (no
filter, no unit conversion, no join) when the SQL takes it is dropped (Chinook,
2026-10-25: "Nancy에게 보고하는 직원" listed the three who report to her, the reason
saying "ID를 추측해 필터링하지 않았습니다"; "트랙 평균 길이(분)" read 6.56 minutes, the reason
saying it could compute milliseconds only). What the SQL does is read from it, never
from the model's prose; a sentence claiming nothing the SQL contradicts stays.
"""

import re
from collections.abc import Callable

import sqlglot
from sqlglot import exp

from core.query.notes import Note, note

# Words saying a step was not taken or cannot be, in the languages questions are asked in.
_DENIED = re.compile(
    r"않았|않습니다|않고|않아|않음|없습니다|없어|없고|없으|없음|못했|못합|못하|불가|할 수 없|"
    r"뿐|만 계산|로만|"
    r"\bnot\b|\bno\b|\bnever\b|\bcannot\b|can't|couldn't|\bonly\b|without|"
    r"ない|できない|できません|せず|しません|のみ",
    re.IGNORECASE,
)

# Each step a reason may deny, by its words, and whether the SQL takes it.
_STEPS: dict[str, re.Pattern[str]] = {
    # Said in so many words: "조건" alone is also the period's ("기간 조건이 없어"), a
    # filter of its own is named by its value (filtered_values).
    "filter": re.compile(r"필터|거르|걸러|filter|絞り込", re.IGNORECASE),
    "convert": re.compile(
        r"변환|환산|단위|나누|나눠|나눈|convert|conversion|\bunits?\b|divid|換算|変換|単位|割",
        re.IGNORECASE,
    ),
    "join": re.compile(
        r"조인|연결|결합|자기 참조|join|self-reference|結合|自己参照", re.IGNORECASE
    ),
}

_SENTENCE = re.compile(r"(?<=[.!?。])\s+")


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
    """The numbers the SQL scales a value by (/ 60000, * 100), as plain digits."""
    try:
        tree = sqlglot.parse_one(sql, dialect="trino")
    except Exception:
        return set()
    found = set()
    for node in tree.find_all(exp.Div, exp.Mul):
        for side in (node.left, node.right):
            literal = side if isinstance(side, exp.Literal) else side.find(exp.Literal)
            if (
                isinstance(side, (exp.Literal, exp.Cast))
                and literal is not None
                and not literal.is_string
            ):
                found.add(_digits(literal.this))
    return found - {""}


def _digits(number: str) -> str:
    """A number as plain digits: 60,000 and 60000.0 are 60000."""
    plain = number.replace(",", "")
    return plain[:-2] if plain.endswith(".0") else plain


# The units a scale factor converts between, by the words a reason names them with: a
# denial of a conversion is contradicted only when it names the one the SQL made (review
# of d035bb96e, 4: "원화로 환산하지 않았습니다" beside a SQL turning cents into dollars by
# / 100 is true).
_UNITS: dict[str, re.Pattern[str]] = {
    "60000": re.compile(r"(?<![가-힣])분|밀리초|minutes?|millisec|\bms\b|分|ミリ秒", re.I),
    "60": re.compile(
        r"(?<![가-힣])분|(?<![가-힣])초|시간|minutes?|seconds?|hours?|分|秒|時間", re.I
    ),
    "1000": re.compile(
        r"(?<![가-힣])초|밀리초|seconds?|millisec|\bms\b|秒|ミリ秒|천|thousand", re.I
    ),
    "3600": re.compile(r"시간|(?<![가-힣])초|hours?|seconds?|時間|秒", re.I),
    "100": re.compile(
        r"센트|달러|퍼센트|백분율|%|cents?|dollars?|percent|セント|ドル|パーセント", re.I
    ),
    "1024": re.compile(r"바이트|[KMGT]i?B|bytes?|バイト", re.I),
}
# Words naming another unit or currency than a scale factor's.
_OTHER_UNITS = re.compile(
    r"원화|환율|(?<![가-힣])원 단위|KRW|USD|EUR|JPY|엔화|유로|currency|exchange rate|為替|円",
    re.IGNORECASE,
)
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _names_scale(sentence: str, factors: set[str]) -> bool:
    """Whether a sentence denies the conversion the SQL made: it names a factor the SQL
    scales by or the units it converts, or names no unit at all ("단위 환산은 하지
    않았습니다"). One naming another unit only ("원화로 환산하지 않았습니다") does not."""
    said = {_digits(n) for n in _NUMBER.findall(sentence)}
    if said & factors:
        return True
    # A unit no factor of the SQL converts (원화, 환율 beside the cents' / 100: "달러를
    # 원화로 환산하지 않았습니다", 4b350ef47 review 2) makes it another conversion's: kept.
    if _OTHER_UNITS.search(sentence):
        return False
    if any(f in _UNITS and _UNITS[f].search(sentence) for f in factors):
        return True
    return not any(u.search(sentence) for u in _UNITS.values())


def _self_joins(sql: str) -> bool:
    """Whether the SQL reads one table twice (a table's join to itself)."""
    try:
        tree = sqlglot.parse_one(sql, dialect="trino")
    except Exception:
        return False
    names = [t.name for t in tree.find_all(exp.Table)]
    return len(names) != len(set(names))


_SELF = re.compile(r"자기 참조|self-reference|自己参照", re.IGNORECASE)


def held_to_sql(text: str, sql: str) -> str:
    """`text` without its sentences that deny a step the SQL takes, the very one: a filter
    by a value it names, a conversion by the factor or the units it names, a join (a join
    to itself, for one it calls so). A denial of another step (another conversion, a
    filter the SQL does not hold) is true and stays (module docstring)."""
    if not text.strip() or not sql.strip():
        return text
    taken = steps_taken(sql)
    if not taken:
        return text
    values = filtered_values(sql) if "filter" in taken else set()
    factors = scale_factors(sql) if "convert" in taken else set()
    self_joined = _self_joins(sql)

    def denies(sentence: str) -> bool:
        if not _DENIED.search(sentence):
            return False
        # A denial naming a value the SQL keeps rows by ("Nancy ... 필터링하지 않았습니다").
        if any(len(v) > 1 and v in sentence for v in values):
            return True
        if (
            "convert" in taken
            and _STEPS["convert"].search(sentence)
            and _names_scale(sentence, factors)
        ):
            return True
        if "join" in taken and _STEPS["join"].search(sentence):
            return self_joined or not _SELF.search(sentence)
        return False

    return " ".join(s for s in _SENTENCE.split(text.strip()) if not denies(s))


# The words an earlier attempt shows beside a later path's answer when its own words
# denied a step that answer's SQL takes (Chinook, 2026-10-25, fea20f125 follow-up).
OTHER_PATH = "fallthrough.other_path"


def attempt_shown(reason: str, sql: str) -> Note | None:
    """The note an earlier attempt is shown by beside an answer whose SQL is `sql`, when
    its reason denies a step that SQL takes; None when it denies none (shown as it is)."""
    if held_to_sql(reason, sql) == reason.strip() or not reason.strip():
        return None
    return note(OTHER_PATH)


def held_spec_reason(reason: str, sql: str) -> str:
    """A failed attempt's reason, carried on a later path's answer, held to that answer's
    SQL: its denials of a step the SQL takes give way to the neutral attempt words."""
    held = held_to_sql(reason, sql)
    if held == reason.strip():
        return reason
    from core.query.notes import KO

    return " ".join(p for p in (held, KO[OTHER_PATH]) if p)


def held_note(said: Note, sql: str) -> Note | None:
    """A `text` note (a path's own words) held to the SQL it explains; None when nothing
    of it is left. Any other note is code's, as it is."""
    if said.code != "text":
        return said
    text = held_to_sql(str(said.params.get("text", "")), sql)
    return note("text", text=text) if text.strip() else None
