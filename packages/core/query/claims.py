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


def held_to_sql(text: str, sql: str) -> str:
    """`text` without its sentences that deny a step the SQL takes (module docstring)."""
    if not text.strip() or not sql.strip():
        return text
    taken = steps_taken(sql)
    if not taken:
        return text
    values = filtered_values(sql) if "filter" in taken else set()

    def denies(sentence: str) -> bool:
        if not _DENIED.search(sentence):
            return False
        if any(_STEPS[step].search(sentence) for step in taken):
            return True
        # A denial naming a value the SQL keeps rows by ("Nancy ... 찾지 못했습니다").
        return any(len(v) > 1 and v in sentence for v in values)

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
