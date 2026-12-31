"""What a definition in hand says that the answer's SQL must hold.

A question answered with a definition in hand (a person's own answer to what was asked
back; a document's definition of a word the question says) is answered with all of it:
each condition, threshold, cut-off, formula term and value mapping it states, and each
figure it asks to be shown (BIRD-Interact 2026-12-04: a told `> 5` missing from the WHERE,
four named columns summed as eleven, told cut-offs never grouped by, two asked averages
never shown). What can be checked of it is checked by code, never by reading its words:

- every number it writes (a structure of digits, in any language) is held by the SQL as a
  literal, or by a part the writer listed for it (its values as the SQL writes them: 5%
  of a fraction column is 0.05), or by a column the SQL reads whose name or description
  writes it: the "24" of "24-hour variation" read as a column `tempvar24h` is the
  column's own, no value to compare with; or by a day the SQL compares the part's column
  with, counted from the day asked by it: "logged in within the last 7 days" written as the
  day 7 days back (_counted_part), never by the day the question's own period begins on;
- every value it writes between quote marks (a label to put on rows, a value to keep rows
  by) is written by the SQL as it is told: a text literal of it, or an output or a column
  of that name (BIRD-Interact s2g: a told label written shorter, its last words alone),
  a sentence's stop closing it inside its quote marks ("cost efficiency.") aside; words the
  person's own questions write outside quote marks, quoted back to say what they mean, name
  them and are no value (spoken; as the QuerySpec's: spec_quotes_unheld);
- every column a document's definition names (its formula's or its structure's columns)
  is read by the SQL;
- every part the writer says it applied (ToldPart, quoted from the definition) holds its
  values, its output column and its columns in the SQL; a value of it that is an order as
  an ORDER BY writes it (the DESC of "from highest to lowest") is held by the order the
  SQL writes for the part's output, read from its parsed orders (_ordered), never by the
  word: a value of a row that spells it ('DESC' a status) is held as written (BIRD-Interact
  polar_3: a sort listed as DESC was sent back beside its ORDER BY lssr DESC). A piece of
  SQL listed for it (LEFT JOIN, MAX(x), '$.a.b') is held where the SQL writes the same
  tokens (_coded); one it does not write, and no words of the definition's own, says
  nothing: what the quote itself states is held to the SQL instead.

A definition told in a turn before this question is this question's where it says its word,
or where the writer lists a part of it as applied: a follow-up is never sent back to write
an earlier turn's thresholds it does not ask for (as the QuerySpec's: spec_unheld).

The SQL writer is sent back once, told exactly what is missing (direct.answer_directly;
the SPARQL writer, for what the SQL Ontop made of it lacks: application/questions/paths.py;
the QuerySpec writer, answer._by_spec, for a person's number its spec holds nowhere
(spec_unheld) and, its spec writing labels on rows or groups, a value they quoted that none
of its own texts writes as told (spec_quotes_unheld; BIRD-Interact s2v: a reply's 'Public
Health Emergency' written as the question's 'Health Crisis')). What is still missing, and
every part the writer said it did not apply and why, is said in the answer's notes (said),
never left out in silence.
"""

import json
import re
from collections import Counter
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, replace
from datetime import date
from itertools import chain, pairwise
from typing import Any, Literal

import sqlglot
from pydantic import BaseModel, Field
from sqlglot import exp
from sqlglot.tokenizer_core import TokenType

from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.labels import labelled
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge, TermKnowledge
from core.knowledge.written_formula import _TIMES, checked, formula_said, numbers_of
from core.query import value_mappings
from core.query.counted_days import counted_by, day_written, days_kept_by
from core.query.given_numbers import Reader
from core.query.notes import Note, note
from core.query.spec import Condition, ConditionTree, QuerySpec
from core.sqltree import UNREAD

# A number as a definition or a SQL writes it: digits, a decimal part, thousands grouped by
# commas ("1,000"), never part of a word or a name (t0, m2, x2). Its sign is not read: a
# SQL's -5 is a negation of the literal 5.
# A unit, particle or word of any other script beside the digits ("10점", "0.3을", "2倍",
# "金額が500以上", which writes no spaces) is no part of the number; a Latin letter or digit
# beside them makes a name (q3, x2), no number.
_NUMBER = re.compile(
    r"(?<![A-Za-z0-9_.])(\d{1,3}(?:,\d{3})+(?!\d)|\d+)(?:\.(\d+))?(?![A-Za-z0-9_])"
)
# A day as a question back writes one.
_DAY_WRITTEN = re.compile(r"(?<![A-Za-z0-9_.-])\d{4}-\d{2}-\d{2}(?![A-Za-z0-9_-])")
# Where one part of a definition ends: a sentence's end followed by space, a line.
_PIECE = re.compile(r"(?<=[.;!?。])\s+|\n+")
# A value a definition writes between quote marks, on one line: straight quotes opening
# and closing apart from a word (an apostrophe inside one, "customer's", opens none; a
# particle of another script right after one closes it, '바쁨'으로, as it ends a number:
# _NUMBER), typographic (U+201C/D, U+2018/9) and CJK quote pairs.
_QUOTED = re.compile(
    r"(?<!\w)'([^'\n]+?)'(?![A-Za-z0-9_])"
    r'|(?<!\w)"([^"\n]+?)"(?![A-Za-z0-9_])'
    "|\u201c([^\u201d\n]+)\u201d|\u2018([^\u2019\n]+)\u2019"
    r"|「([^」\n]+)」|『([^』\n]+)』"
)
# A string literal of a SQL that does not parse, read by its quote marks.
_SQL_TEXT = re.compile(r"'((?:[^']|'')*)'")
# A LIKE pattern's wildcard around the value it matches.
_WILDCARDS = "%"
# A sentence's own stop closing a quoted value inside its quote marks ("cost efficiency.",
# "Candidates,"): no part of the value, which is held with it or without it.
_TRAILING = ".,;:!?\u3002\u3001\uff0c"
# A person's own reply kept beside the reading of it (terms.with_words).
_OPEN, _CLOSE = "«", "»"
# Each of them a meaning holds: a word answered twice joins its meanings in order (" · ",
# application question_terms).
_BESIDE = re.compile(rf"\n{_OPEN}(.+?){_CLOSE}(?= · |\Z)", re.S)
# An option of the question back that a reply took, kept on a line before it (beside): its place,
# a circled number (1 to 50), which reads as no figure of anyone's, and what it means
# (offered_options.means).
_CIRCLED = (range(0x2460, 0x2474), range(0x3251, 0x3260), range(0x32B1, 0x32C0))
_PLACES = "".join(chr(c) for run in _CIRCLED for c in run)
_TOOK = re.compile(rf"\n\[([{_PLACES}]) ((?:(?!\n\[[{_PLACES}] ).)+)\]\Z", re.S)
_SHOWN = 160
# What a percentage is a share times, as a number unheld is said.
_HUNDRED = "100"
# A multiplication sign (an asterisk of an emphasis, "**100**", is none).
_TIMES_SIGN = "|".join(
    [*(re.escape(t) for t in _TIMES if t != "*"), r"(?<!\*)\*(?!\*)", r"(?<=\s)[xX](?=\s)"]
)
_TIMES_BEFORE = re.compile(rf"(?:{_TIMES_SIGN})\s*$")
_TIMES_AFTER = re.compile(rf"\s*(?:{_TIMES_SIGN})")
# What else a number written beside it is a part of: a comparison or another operation, by its
# sign ("> 100", "100 - x", "\geq 100"; a range's dash is none, "0-100"), or a list of numbers.
_PART_BEFORE = re.compile(
    r"(?:[<>=\u2264\u2265\u2260+/\u00f7\u2212]|\\[A-Za-z]+|(?<![\d%\s])\s*[-\u2013]|\d[,\u3001])\s*$"
)
_PART_AFTER = re.compile(
    r"\s*(?:[<>=\u2264\u2265\u2260+/\u00f7\u2212\u2013-]|\\[A-Za-z]|[,\u3001]?\s*\d)"
)
# A number a verb takes as it is ("100을 곱한 값", "100を掛けた値"), and one of something: a word
# after it on its line ("100 sales", "100건 이상").
_TAKEN_AS_IT_IS = re.compile("[을를を]")
_OF_SOMETHING = re.compile(r"[^\S\n]*[^\W\d_]")
# What stands between a month's number and its day's: signs, and one letter at most, the month's
# own ("6월 30일", "6月30日", "6/30"); and the word written next to a number ("June 30").
_NEXT_TO = re.compile(r"[\W_]*[^\W\d_]?[\W_]*")
_WORD_BEFORE = re.compile(r"([A-Za-z]+)[\W_]*$")
_WORD_AFTER = re.compile(r"[\W_]*([A-Za-z]+)")
# A run of digits in a column's name (tempvar24h, q3_sales): what the name writes of a
# number, its letters around it no part of it.
_NAME_DIGITS = re.compile(r"\d+")
# A JSON path, or the end of one, its leading "$." aside: names and places ("items[3]").
_PATH = re.compile(r"[\w\[\]]+(?:\.[\w\[\]]+)*")
# A number marking an item of a list the words make: at a line's start or a sentence's,
# alone in parentheses or closed by one or a stop, then a space ("(1) Sensitive means …",
# "2) Use …", "3. Flag …"). It numbers the words after it, as a person numbers their
# answers to what they were asked (BIRD-Interact museum_8: "(2) Use the Light Exposure
# Thresholds." sent back as a number the spec held nowhere), no value they state.
# A dot between digits cannot open another item in the middle of a decimal.
_ITEM_NUMBER = r"(?:\(\d{1,2}\)|(?<!\d\.)\d{1,2}[.)])"
_ITEM_MARK = re.compile(rf"(?m)(?:^|(?<=[.;!?。]))[ \t]*{_ITEM_NUMBER}(?=[ \t])")
# A bold list marker or a numbered bold heading ("**(1) Usage:**", "**(1) Usage.**").
# Require the closing delimiter on the same line, a heading's stop before it. Keep
# emphasized values in prose and mathematical products.
_BOLD_ITEM = re.compile(
    rf"(?m)(?:^|(?<=[.;!?。]))[ \t]*(?P<bold>\*\*|__){_ITEM_NUMBER}"
    rf"(?=(?:[ \t][^\n*_]+[:\uff1a.?!。])?(?P=bold)(?:[ \t]|$))"
)
# A number a parenthesis no other opened closes, wherever in a line it is: a list's mark
# ("2) and 3) are the same"), never a term of arithmetic, whose parentheses pair.
_CLOSED = re.compile(r"(?<![A-Za-z0-9_.])\d{1,2}(?=\)[ \t])")
# A number alone in parentheses, wherever a question back writes it ("Also: (1) I would read ...").
_ALONE = re.compile(r"(?<=\()\d{1,2}(?=\))")
# How a reply names points of the question back by their numbers, one or several together: after a
# noun or a sign for one ("your points 1, 3 and 4", "#2"), before the counter of a list's items
# ("1번부터 3번까지는", "3番"; 번 counts times too: "3번 이상", "3번째", "3번 산"), or as the
# mark of an answer to one wherever a line begins or would ("- **3.** Yes", "Yes. - (2) No").
_POINTS = (
    r"(?<![A-Za-z0-9_.,])\d{1,2}(?:[번番]?\s*"
    r"(?:[,\u3001\u30fb\u00b7&~\u301c\uff5e\u2013-]|and\b|or\b|to\b|[과와및]|부터|에서|と|から)"
    r"\s*\d{1,2})*(?![\d%]|[.,]\d)"
)
_POINT_NAMED = re.compile(
    rf"(?:\b(?:points?|questions?|answers?(?:\s+to)?|items?|readings?|no\.)|#)\s*[*(]*{_POINTS}"
    rf"|{_POINTS}\s?(?:번(?=[가-힣,.:;)]|\s*$)(?!째|씩|이상|이하|이내|미만|초과|넘)|番(?!目の))"
    r"|(?:(?<!\S)[-*\u2022]\s+|[.:;!?]\s+)[*_]*(?:\(\d{1,2}\)|(?<=[*_])\d{1,2}[.)])[*_]*(?=\s)"
    r"|:\s+\d{1,2}[.)](?=\s)",
    re.IGNORECASE,
)
# Answers in the order of the points, each opening its clause ("1번 네, 2번 아니요"): two or more.
_POINT_BY_POINT = re.compile(r"(?:^|(?<=[,.;:\n]))\s*\d{1,2}번(?=\s)")
# Only two directly contrasted numbers: one set in place of the other. A bare "not N"
# can be a real exclusion, and comparing "N and M" still requires both values.
_SETTING = r"(?<![A-Za-z0-9_.])[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?%?"
_END_SETTING = r"(?![\w%]|[.,/]\d|[-\u2013]\d)"
_SUPERSEDED = re.compile(
    rf"(?:{_SETTING}\s*\(?\s*(?:instead of|rather than)\s+"
    rf"(?:(?:the )?(?:usual|old|previous|former)\s+)?(?P<after>{_SETTING}){_END_SETTING}"
    rf"(?=\s*(?:\)|$|[.;!?](?:\s|$)))"
    rf"|\bnot\s+(?P<before>{_SETTING}){_END_SETTING}\s*,?\s+but\s+{_SETTING}{_END_SETTING}"
    rf"(?=\s*(?:\)|$|[.;!?](?:\s|$))))",
    re.I,
)
# An order as an ORDER BY writes it after its key: ASC or DESC, where its nulls go (NULLS
# FIRST, NULLS LAST), or both. SQL's own words for how a key is ordered, no value of a row;
# one between quote marks ('DESC') is a text, and no order.
_DIRECTION = re.compile(
    r"(?i)\s*(?:(ASC|DESC)(?:\s+NULLS\s+(FIRST|LAST))?|NULLS\s+(FIRST|LAST))\s*"
)
# The same with its key before it, as an ORDER BY writes one ("ORDER BY tss DESC",
# "alerttime DESC"): the key, and the order.
_KEYED_DIRECTION = re.compile(
    r"(?is)\s*(?:ORDER\s+BY\s+)?(?P<key>[^,;'\n]+?)\s+"
    r"(?P<way>(?:ASC|DESC)(?:\s+NULLS\s+(?:FIRST|LAST))?)\s*"
)


class ToldPart(BaseModel):
    """One checkable part of a definition in hand, as the SQL writer applied it (or not)."""

    quote: str = Field(
        min_length=1,
        description="told의 정의 하나에서 이 부분(조건, 기준값, 구간, 식의 항, 값 대응, 보이라고 "
        "한 수치)을 말한 말 그대로",
    )
    applied: bool = Field(description="SQL에 적용했으면 true")
    values: list[str] = Field(
        default=[],
        description="이 부분의 숫자·값을 SQL이 쓴 그대로 (5와 'High'; 비율 컬럼의 5%는 0.05)",
    )
    output: str = Field(
        default="", description="이 부분이 보이라고 한 수치면, 그것을 보이는 SQL 출력 컬럼 이름"
    )
    columns: list[str] = Field(default=[], description="이 부분이 읽는 카탈로그 컬럼 이름")
    why_not: str = Field(
        default="", description="applied=false면 왜 적용할 수 없는지, 질문의 언어로"
    )


@dataclass(frozen=True)
class Told:
    """A definition in hand: its word, its words as given, the catalog columns it names;
    of a person's answer to a proposal of Knoria's (knowledge.model.Assumption), the one
    they agreed to (`assumption`: this analysis's assumption, said in its answer) and the
    ones offered (`offered`: not offered again)."""

    term: str
    words: str
    columns: tuple[str, ...] = ()
    assumption: str = ""
    offered: tuple[str, ...] = ()
    # A document's definition's formula as its segment writes it, and its order
    # (written_formula.formula_said): shown beside its words, never read for what the SQL
    # must hold (a LaTeX 10^3 is no 10 and 3 to write).
    formula: str = ""
    # Told in a turn before this question (told_with's `earlier`).
    earlier: bool = False
    # The question back it answers (computed_terms.questions_of): "yes" is read by it.
    replies_to: str = ""
    # A document's definition, no person's answer.
    document: bool = False
    # The 100 its words write says a share in percent: every one of them multiplies.
    percent: bool = False
    # Its words with what is no value of theirs left blank, each in its own place: a day of a
    # document's that the person said tells no rows apart (in_force.to_hold), the number of an
    # option a reply took (Reply.held_to, chosen_relationship.without_place), of a point of the
    # question back it names (_without_places), a document's name (_without_names). What of them
    # the SQL holds.
    held_to: str = ""
    # The options of the question back it answers, of a reply that took none of them
    # (offered_options.shown): what "none of these" is said of. No proposal of Knoria's.
    options: tuple[str, ...] = ()

    def asks(self, part: ToldPart) -> ToldPart:
        """A part with what of its quote the SQL holds."""
        if not self.held_to:
            return part
        quote = r"\s+".join(map(re.escape, part.quote.split()))
        at = re.search(quote, self.words, re.IGNORECASE)
        kept = self.held_to[slice(*at.span())] if at is not None else part.quote
        return part.model_copy(update={"quote": kept})

    def payload(self) -> dict[str, Any]:
        offered = [*self.offered, *self.options]
        return {
            "term": self.term,
            "definition": self.words,
            **({"replies_to": self.replies_to} if self.replies_to else {}),
            **({"formula": self.formula} if self.formula else {}),
            **({"assumption": self.assumption} if self.assumption else {}),
            **({"offered": offered} if offered and not self.assumption else {}),
        }


@dataclass(frozen=True)
class Unheld:
    """What a definition says that the SQL does not hold: a `number` it writes, a `value`
    it writes between quote marks, a `column` it names, a `part` said applied whose
    `missing` values, output or columns the SQL lacks, a part `declined` (said not
    applied, `why`), or a document's `formula` read as the `missing` like-named column in
    place of its own columns (`why`: those columns, query/like_named.py). Or the other
    way: a `mapping` the SQL holds that nothing given says, a column's values (`term`)
    read as numbers (`words`) of which the `missing` ones no one gave (_unsourced)."""

    kind: Literal["number", "value", "column", "part", "declined", "formula", "mapping"]
    term: str
    words: str
    missing: str = ""
    why: str = ""

    def note(self) -> Note:
        if self.kind == "mapping":
            return note(
                "told.mapping_unsourced", column=self.term, mapping=self.words, numbers=self.missing
            )
        if self.kind == "number":
            return note("told.number_unheld", term=self.term, number=self.missing, words=self.words)
        if self.kind == "value":
            return note("told.value_unheld", term=self.term, value=self.missing, words=self.words)
        if self.kind == "column":
            return note("told.column_unread", term=self.term, column=self.missing)
        if self.kind == "formula":
            return note("told.column_unread", term=self.term, column=self.why)
        if self.kind == "part":
            return note("told.part_unheld", term=self.term, words=self.words, missing=self.missing)
        return note("told.declined", term=self.term, words=self.words, why=self.why)

    def told(self) -> str:
        """What the writer is told of it, one line of a list of what is missing (repair)."""
        if self.kind == "number":
            return f"'{self.term}'의 정의가 말한 {self.missing}: '{self.words}'"
        if self.kind == "value":
            return (
                f"'{self.term}'의 정의가 따옴표로 말한 값 '{self.missing}' (SQL에 그대로 "
                f"쓰지 않음): '{self.words}'"
            )
        if self.kind == "column":
            return f"'{self.term}'의 정의가 가리키는 컬럼 {self.missing}"
        if self.kind == "mapping":
            return (
                f"{self.term}의 값을 수로 읽었습니다({self.words}). 그중 {self.missing}은(는) "
                "질문, 사용자의 답, 문서, 용어, 지표 어디에서도 받지 않은 수입니다"
            )
        if self.kind == "formula":
            return (
                f"질문이 말한 '{self.term}'은(는) 문서가 식으로 정의한 수치입니다: "
                f"'{self.words}'. SQL은 그 식의 컬럼({self.why}) 대신 이름이 비슷한 컬럼 "
                f"{self.missing}을(를) 읽었습니다. 정의대로 계산하세요"
            )
        return f"'{self.term}'의 '{self.words}': 적용했다고 했지만 {self.missing}이(가) 없음"


@dataclass(frozen=True)
class _Answered:
    """A person's answer as the question is answered with it (computed_terms.answered_word)."""

    term: str
    meaning: str
    assumption: str = ""
    offered: tuple[str, ...] = ()
    # What they were asked of it (computed_terms.ASKED_FORMULA: how it is computed).
    asked: str = ""
    # Told in a turn before this question (told_with's `earlier`), not in reply to what
    # this question asked back.
    earlier: bool = False
    # The question back they answered with it (computed_terms.questions_of).
    replies_to: str = ""
    # The options of it they took none of (Told.options).
    options: tuple[str, ...] = ()


_answered: ContextVar[tuple[_Answered, ...]] = ContextVar("told_answered", default=())
# The person's own words this question is asked with: it, and the questions before it in
# its conversation. What a number a query reads a value as may be said by (_unsourced).
_asked: ContextVar[tuple[str, ...]] = ContextVar("told_asked", default=())
# The numbers a query of this question reads values as that a model read the texts given for
# (given_numbers), and whether one gives it: each read once, on whichever path, and one found
# given by none a second time before a query written again with it is refused (_no_ones).
_numbers_read: ContextVar[dict[value_mappings.NumberRead, bool] | None] = ContextVar(
    "told_numbers", default=None
)
_read_twice: ContextVar[set[value_mappings.NumberRead] | None] = ContextVar(
    "told_numbers_twice", default=None
)


def _offered(given: Mapping[str, Any]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The proposals of Knoria's an answer took none of, and the options of any other question
    back it took none of: the first written apart in one text, the others a list."""
    from core.query.computed_terms import OFFERED_APART

    offered = given.get("offered") or ""
    if not isinstance(offered, str):
        return (), tuple(map(str, offered))
    return tuple(o for o in offered.split(OFFERED_APART) if o.strip()), ()


@contextmanager
def told_with(
    answered: Sequence[Mapping[str, Any]] | None,
    asked: Sequence[str] = (),
    *,
    earlier: Collection[str] = (),
) -> Iterator[None]:
    """The person's answers to what this question asked back ({term, meaning}: the terms
    they became, query/terms; `assumption` and `offered`, of an answer to a proposal), in
    hand on every path while it is answered; `asked`, their own words of the question and
    of those before it in the conversation. `earlier`: the terms among them told in the
    turns before it (the conversation's, read as told), not in reply to it."""
    before = set(earlier)
    token = _answered.set(
        tuple(
            _Answered(
                str(a.get("term", "")),
                str(a.get("meaning", "")),
                str(a.get("assumption", "") or ""),
                proposals,
                str(a.get("asked", "") or ""),
                str(a.get("term", "")) in before,
                str(a.get("replies_to", "") or ""),
                options,
            )
            for a in answered or ()
            for proposals, options in [_offered(a)]
        )
    )
    said = _asked.set(tuple(a for a in asked if a.strip()))
    numbers_read, read_twice = _numbers_read.set({}), _read_twice.set(set())
    try:
        yield
    finally:
        _read_twice.reset(read_twice)
        _numbers_read.reset(numbers_read)
        _asked.reset(said)
        _answered.reset(token)


def asked_words() -> tuple[str, ...]:
    """The person's own words this question is asked with: it, then the questions before it
    in its conversation (told_with's `asked`)."""
    return _asked.get()


def formulas_asked() -> list[str]:
    """The words the person was asked how to compute in this conversation's replies (an
    answer whose `asked` is computed_terms.ASKED_FORMULA), as they were asked."""
    from core.query.computed_terms import ASKED_FORMULA

    return [a.term for a in _answered.get() if a.asked == ASKED_FORMULA and a.term.strip()]


@dataclass(frozen=True)
class Reply:
    """One reply a term's meaning keeps (beside): what the person said, and each option of the
    question back they took by it, by its place (the first is 1) and what it means."""

    said: str
    took: tuple[tuple[int, str], ...] = ()

    @property
    def words(self) -> str:
        """What they said, the options they took said out."""
        return "\n".join([*(option for _, option in self.took), self.said])

    @property
    def held_to(self) -> str:
        """The same words with what is no value of theirs left blank: the place of an option they
        took ("number 2 please"), and the numbers of the option where they gave one of their own,
        which may stand in its stead ("the second one, but from 8")."""
        said, options = self.said, [option for _, option in self.took]
        for place, _ in self.took:
            said = without_number(said, place)
        if stated(said):
            options = [_NUMBER.sub(lambda m: " " * len(m[0]), option) for option in options]
        return "\n".join([*options, said])


def beside(meaning: str, said: str, took: Sequence[tuple[int, str]] = ()) -> str:
    """A reading of a person's reply with their own words kept beside it (terms.with_words), after
    the options they took by them (Reply.took)."""
    options = "".join(f"\n[{_PLACES[at - 1]} {option}]" for at, option in took if _PLACES[at - 1 :])
    return f"{meaning}{options}\n{_OPEN}{said}{_CLOSE}" if meaning else said


def newest_reply(meaning: str) -> Reply:
    """The reply a term's meaning holds beside its reading (beside), the newest of them, else the
    meaning."""
    head, opened, rest = meaning.rpartition(f"\n{_OPEN}")
    if opened and head and rest.endswith(_CLOSE):
        return Reply(rest[: -len(_CLOSE)].strip(), _took(head))
    return Reply(meaning.strip())


def _took(head: str) -> tuple[tuple[int, str], ...]:
    """The options said last in what stands before a reply."""
    found: list[tuple[int, str]] = []
    while (option := _TOOK.search(head)) is not None:
        found.insert(0, (_PLACES.index(option[1]) + 1, option[2]))
        head = head[: option.start()]
    return tuple(found)


def reply_of(meaning: str) -> str:
    """The person's own words a term's meaning holds beside its reading (beside), with the options
    they took by them, else the meaning: what they said, never the model's reading of it."""
    return newest_reply(meaning).words


def replies_of(meaning: str) -> tuple[str, ...]:
    """Each of the person's replies a term's meaning holds, in their own words, the oldest
    first (reply_of: the newest). A word answered twice keeps both: how far back "recently"
    goes, then the date it is counted on."""
    found, at = [], 0
    for said in _BESIDE.finditer(meaning):
        found.append(Reply(said[1].strip(), _took(meaning[at : said.start()])).words)
        at = said.end()
    return tuple(found) or (meaning.strip(),)


def current_replies() -> tuple[str, ...]:
    """This question's replies in the person's own words, excluding selected proposals."""
    current = [a for a in _answered.get() if not a.earlier and a.meaning]
    if any(a.offered or a.assumption for a in current):
        return ()
    return tuple(dict.fromkeys(reply_of(a.meaning) for a in current))


def told_before() -> frozenset[str]:
    """The words the person defined in the turns before this question (told_with's
    `earlier`), as they were asked: said of another question, whose words this one may
    replace."""
    return frozenset(a.term for a in _answered.get() if a.earlier)


def took_in_words() -> bool:
    """Whether a reply to this question took an option in words (Reply.took), which may say more
    than one clicked does."""
    return any(newest_reply(a.meaning).took for a in _answered.get() if not a.earlier)


def told_here() -> tuple[str, ...]:
    """What the person told of this question, in their own words (replies_of): in reply to what
    it asked back, or in a turn before it of a word it says. A question is recorded as first
    asked: a period given in a reply is in these alone ("how far back is recently?", "the
    past year"), or in the question they answered ("the last 90 days, counted from the newest
    day: is that right?", "yes"). A model's reading of a reply is none of theirs."""
    asked = _asked.get()
    return tuple(
        dict.fromkeys(
            words
            for a in _answered.get()
            if not a.earlier or (asked and _asks_for(a.term, asked[0]))
            for words in (*replies_of(a.meaning), a.replies_to)
            if words
        )
    )


def in_hand(
    snapshot: KnowledgeSnapshot, *, documents: bool = True, earlier: bool = True
) -> list[Told]:
    """The definitions this question is answered with: the person's answers (told_with;
    `earlier`, those told in the turns before it too), then (`documents`) the documents'
    definitions read in as its terms (definition_choice.document_terms: added by the
    document, of this question only), each in the document's own words. One said twice is
    one."""
    from core.query.chosen_relationship import without_place
    from core.query.held import held_of
    from core.query.in_force import to_hold

    found: dict[str, Told] = {}
    read = _numbers_of_readings()
    for given in _answered.get():
        if given.earlier and not earlier:
            continue
        # Its columns are the writer's to list (ToldPart.columns): a reading's refers may
        # hold a column the person named only to say it is not the one meant.
        reply = newest_reply(given.meaning)
        words, left = reply.words, without_place(reply.held_to)
        if given.replies_to and reply.said:
            taken, said = left[: -len(reply.said)], left[-len(reply.said) :]
            left = taken + _without_places(said, given.replies_to, read[reply.said])
        if given.assumption and _flat(given.assumption) not in _flat(words):
            # Agreed to in other words than the proposal's ("your example works"): the
            # proposal is what they agreed to, its numbers held to the SQL as theirs.
            words, left = (f"{given.assumption}\n{w}".strip() for w in (words, left))
        if words:
            left = _without_names(snapshot, left)
            told = Told(
                given.term,
                words,
                (),
                given.assumption,
                given.offered,
                earlier=given.earlier,
                replies_to=given.replies_to,
                held_to=left if left != words else "",
                options=given.options,
            )
            same = _flat(words)
            asked = found[same].replies_to if same in found else ""
            if asked and given.replies_to and asked != given.replies_to:
                # "Yes" to one question is no "yes" to another.
                same = f"{same}\n{_flat(given.replies_to)}"
            kept = found.setdefault(same, told)
            if kept.earlier and not given.earlier:
                # Said again now: this question's own.
                found[same] = replace(kept, earlier=False)
    if documents:
        definitions = getattr(snapshot, "_document_definitions", None) or []
        for t in snapshot.terms:
            if t.added_by != "document" or not t.source.startswith("document:"):
                continue
            own = t.source.removeprefix("document:")
            d = next((d for d in definitions if d.document_id == own and d.word == t.term), None)
            if d is not None and d.meaning.strip():
                words, held = d.meaning.strip(), held_of(t)
                left = to_hold(snapshot, held, words) if held is not None else words
                told = Told(
                    t.term,
                    words,
                    tuple(r.column for r in t.refers if r.column),
                    formula=formula_said(d.formula),
                    document=True,
                    percent=_in_percent(d),
                    held_to=left if left != words else "",
                )
                found.setdefault(_flat(d.meaning), told)
    return list(found.values())


def _document_names(snapshot: KnowledgeSnapshot | None) -> set[str]:
    """What the documents whose definitions are in hand are called: said of a definition a person
    took ("the one in Glossary 2026.pdf"), a name says whose it is, and is no value of theirs."""
    definitions = getattr(snapshot, "_document_definitions", None) or []
    return {name for d in definitions if (name := (d.document_name or d.document_id).strip())}


def _without_names(snapshot: KnowledgeSnapshot, words: str) -> str:
    """The words with each document's name (_document_names) left blank."""
    for name in _document_names(snapshot):
        words = re.sub(re.escape(name), " " * len(name), words, flags=re.IGNORECASE)
    return words


def _in_percent(d: DocumentDefinition) -> bool:
    """Whether each 100 a definition's words write is what it multiplies a share by. One beside
    a multiplication sign is. One standing alone ("multiplied by 100.", "from 0 to 100.") is
    where nothing else can be meant: the formula its words restate, or the calculation they were
    read as, multiplies by as many, and compares with none. One of something ("at least 100
    sales"), or not known to be, is a value the SQL holds or lacks: said, whatever its formula
    multiplies by."""
    words, signed, alone = d.meaning, 0, 0
    for m in _NUMBER.finditer(words):
        if _value(m) != float(_HUNDRED):
            continue
        before, after = words[: m.start()], words[m.end() :]
        emphasized = before.endswith("*") and after.startswith("*")
        if not emphasized and (_TIMES_BEFORE.search(before) or _TIMES_AFTER.match(after)):
            signed += 1
            continue
        after = re.sub(r"^(?:\*+|\\?%)+", "", after)
        taken = _TAKEN_AS_IT_IS.match(after)
        if not taken and (_OF_SOMETHING.match(after) or _PART_AFTER.match(after)):
            return False
        if _PART_BEFORE.search(before):
            return False
        alone += 1
    if not alone:
        return signed > 0
    if not numbers_of(d.formula) <= set(numbers(words)):
        return False  # its words are not the formula said again
    formula, _ = checked(d.formula) if d.formula else (None, "")
    read = d.calculation
    held = read.held if read is not None else None
    if read is not None and any(float(_HUNDRED) in numbers(c) for c in read.left_out):
        return False
    times = max(_multiplied(asdict(formula) if formula else None), _multiplied(held))
    return alone + signed <= times and _hundreds(held) == _multiplied(held)


def _hundreds(x: Any) -> int:
    """How many 100s a calculation's tree holds, a condition's written as a text among them."""
    if isinstance(x, dict):
        return sum(map(_hundreds, x.values()))
    if isinstance(x, list):
        return sum(map(_hundreds, x))
    if isinstance(x, str):
        return int(re.fullmatch(rf"\s*{_HUNDRED}(?:\.0+)?\s*", x) is not None)
    return int(not isinstance(x, bool) and x == float(_HUNDRED))


def _multiplied(x: Any) -> int:
    """How many times a calculation's tree multiplies by 100."""
    if isinstance(x, list):
        return sum(map(_multiplied, x))
    if not isinstance(x, dict):
        return 0
    sides = [x.get("left") or {}, x.get("right") or {}] if x.get("op") == "*" else []
    own = any(side.get("number") == float(_HUNDRED) for side in sides)
    return own + sum(map(_multiplied, x.values()))


def _flat(text: str) -> str:
    return " ".join(text.casefold().split())


def _unspaced(text: str) -> str:
    return "".join(text.casefold().split())


def _forms(value: str) -> set[str]:
    """A quoted value as it is held (_flat): with a sentence's stop closing it inside its
    quote marks, and without it (_TRAILING)."""
    return {_flat(value), _flat(value.rstrip(_TRAILING))} - {""}


def _value(match: re.Match[str]) -> float:
    whole, part = match.group(1).replace(",", ""), match.group(2)
    return float(f"{whole}.{part}" if part else whole)


def numbers(text: str) -> list[float]:
    """The numbers `text` writes, in order, each once."""
    return list(dict.fromkeys(_value(m) for m in _NUMBER.finditer(text)))


def compact_reply(words: str) -> str:
    """Keep the line start that distinguishes an item marker from a required value."""
    flat = " ".join(words.split())
    if "\n" not in words and "\r" not in words:
        return flat
    parts: list[str] = []
    for line in words.splitlines():
        line = " ".join(line.split())
        if not line:
            continue
        if parts:
            marker = _ITEM_MARK.match(line) or _BOLD_ITEM.match(line)
            parts.append("\n" if marker else " ")
        parts.append(line)
    marked = "".join(parts)
    # Coverage checks require each distinct value. Avoid changing stored words
    # when a repeated marker only shifts the first occurrence of a real value.
    return marked if marked != flat and set(stated(marked)) != set(stated(flat)) else flat


def _opened(words: str, at: int) -> bool:
    """Whether a parenthesis opened before `at` on its line is still open there."""
    before = words[words.rfind("\n", 0, at) + 1 : at]
    return before.count("(") > before.count(")")


def unnumbered(words: str) -> str:
    """The words with each number marking an item of a list they make left blank: it numbers
    the words after it, and is no value of theirs."""
    active = _CLOSED.sub(lambda m: m[0] if _opened(words, m.start()) else " " * len(m[0]), words)
    active = _ITEM_MARK.sub(lambda m: " " * len(m[0]), active)
    return _BOLD_ITEM.sub(lambda m: " " * len(m[0]), active)


def without_number(words: str, number: float) -> str:
    """The words with the first `number` they write left blank."""
    first = next((m for m in _NUMBER.finditer(words) if _value(m) == number), None)
    if first is None:
        return words
    return words[: first.start()] + " " * len(first[0]) + words[first.end() :]


def _numbers_of_readings() -> dict[str, frozenset[float]]:
    """The numbers the readings of each reply in hand write, by the person's own words. What they
    agreed to is what a reply that agrees was read as."""
    found: dict[str, frozenset[float]] = {}
    for given in _answered.get():
        said = newest_reply(given.meaning).said
        read = given.meaning.rpartition(f"\n{_OPEN}{said}{_CLOSE}")[0].rpartition(f"{_CLOSE} · ")[2]
        read = f"{read} {given.assumption}"
        found[said] = found.get(said, frozenset()) | set(numbers(read))
    return found


def _blanked(what: re.Pattern[str], words: str) -> str:
    """Words with what a pattern reads of them left blank, each in its own place."""
    return what.sub(lambda m: " " * len(m[0]), words)


def _without_places(said: str, asked: str, read: frozenset[float]) -> str:
    """A reply with each number left blank that it writes as the place of a point of the question
    back it answers (`asked`): "your point 3 is right". The question wrote it to number a point and
    never as a value, and nothing the reply was read as (`read`) has it. Written any other way it is
    theirs, the question's own number said again too: "500 or more" takes one of "300, 500 or 700?",
    "not 500" turns it down, and which it is no code can tell. A day is one value, in either."""
    text = _blanked(_DAY_WRITTEN, asked)
    points = set(numbers(text)) - set(numbers(_blanked(_ALONE, unnumbered(text)))) - read
    if not points:
        return said

    def left(m: re.Match[str]) -> str:
        return _NUMBER.sub(lambda n: " " * len(n[0]) if _value(n) in points else n[0], m[0])

    by_point = [m[0] for m in _POINT_BY_POINT.finditer(said)]
    if len(set(by_point)) > 1:
        said = _POINT_BY_POINT.sub(left, said)
    return _POINT_NAMED.sub(left, said)


def stated(words: str) -> list[float]:
    """Numbers the definition requires, apart from list markers and replaced settings."""
    active = unnumbered(words)
    if not (edits := list(_SUPERSEDED.finditer(active))):
        return numbers(active)
    # A quoted example or command remains evidence as written. A change only removes
    # the old occurrence; the same number required by another clause is still checked.
    quotes = [m.span() for m in _QUOTED.finditer(active)]
    keep = list(active)
    for edit in edits:
        if any(start < edit.end() and edit.start() < end for start, end in quotes):
            continue
        start, end = edit.span("after" if edit["after"] else "before")
        keep[start:end] = " " * (end - start)
    return numbers("".join(keep))


def _counted_in(words: str, days: Collection[date]) -> frozenset[float]:
    """The numbers of a definition's `words` that `days`, the days a query keeps rows by, hold:
    each is as far from the day asked as one of them (counted_days). One written twice is left
    to be written itself, as only one of its places may say a length of time ("90 orders within
    90 days"); so is one the person's questions say too, whose day may be their own period's."""
    if not days:
        return frozenset()
    times = Counter(_value(m) for m in _NUMBER.finditer(unnumbered(words)))
    theirs = {n for asked in _asked.get() for n in numbers(asked)}
    return frozenset(
        n for n in stated(words) if times[n] == 1 and n not in theirs and counted_by(n, days)
    )


# An hour as a clock of twelve says it (밤 9시, 午後6時, 9 pm, 9:30 p.m., 오후 9:00), with the half
# of the day where the clock says one, and the minutes of one on the hour (21:00).
_HOUR_OF_TWELVE = re.compile(
    r"(?:(?P<early>오전|午前)|(?P<late>오후|午後))?\s*"
    # The hour a range begins at, its half of the day said once ("2 to 4 pm", "오후 2~4시").
    r"(?<![A-Za-z0-9_.:])(?:(?P<first>1[0-2]|0?[1-9])(?::\d{2})?\s*"
    r"(?:[-\u2013~\u301c\uff5e]|to\b|and\b)\s*)?"
    r"(?P<hour>1[0-2]|0?[1-9])(?::\d{2})?\s*"
    r"(?:시(?!간)|時(?!間)|(?P<am>a\.?m\b)|(?P<pm>p\.?m\b)|o'clock\b|(?<=:\d{2}))",
    re.IGNORECASE,
)
_ON_THE_HOUR = re.compile(r"(?<![A-Za-z0-9_.:])(\d{1,2}):00(?!\d)")


def _clock_in(words: str, held: Collection[float]) -> frozenset[float]:
    """The numbers of a definition's `words` that say an hour `held` has as one of the day's
    twenty-four: "밤 9시" and "9 pm" are 21, "밤 12시" is 0, "오전 9시" 9 alone. The 00 of "21:00"
    is no number of its own."""
    found = set()
    hours = [(m, m[g]) for m in _HOUR_OF_TWELVE.finditer(words) for g in ("first", "hour") if m[g]]
    for m, said in hours:
        hour = int(said)
        late = m["late"] or m["pm"]
        meant = {
            *(() if late else (hour % 12,)),
            *(() if m["early"] or m["am"] else (hour % 12 + 12,)),
            *((24,) if hour == 12 and not late else ()),
        }
        if meant & set(held):
            found.add(float(hour))
    if any(float(m[1]) in {*held, *found} for m in _ON_THE_HOUR.finditer(words)):
        found.add(0.0)
    return frozenset(found)


def _dated_in(words: str, spec: QuerySpec) -> frozenset[float]:
    """The numbers of a definition's `words` that write a day a spec keeps rows by, whose SQL may
    write the day after it ("May and June": before the first of July): the year and the month of
    an end of its period, or of a day its conditions compare with, and the day beside its month
    ("6/30", "June 30"). One written twice is left to be written itself, as only one of its places
    may say the day ("in 5 and 6, over 6 orders"); so is one the person's questions say too, whose
    day may be their own period's (_counted_in)."""
    from core.query.period_coverage import _in_month

    period = spec.period
    days = {*days_kept_by(spec), *((period.start, period.end) if period is not None else ())}
    active = unnumbered(words)
    places = list(_NUMBER.finditer(active))
    times = Counter(map(_value, places))
    found = {float(n) for day in days for n in (day.year, day.month)}
    for i, place in enumerate(places):
        before = active[places[i - 1].end() if i else 0 : place.start()]
        after = active[place.end() :]
        month = _value(places[i - 1]) if i and _NEXT_TO.fullmatch(before) else None
        names = [m[1] for m in (_WORD_BEFORE.search(before), _WORD_AFTER.match(after)) if m]
        if any(
            day.day == _value(place)
            and (day.month == month or any(_in_month(name, day) for name in names))
            for day in days
        ):
            found.add(_value(place))
    theirs = {n for asked in _asked.get() for n in numbers(asked)}
    return frozenset(n for n in found if times[n] == 1 and n not in theirs)


def _names(item: TermKnowledge | MetricKnowledge) -> list[str]:
    """Every name a term or a metric goes by, in each language of its knowledge."""
    own = [item.term] if isinstance(item, TermKnowledge) else [item.name, item.label]
    others = [w for form in item.i18n.values() for w in (form.label, *form.synonyms)]
    return [name for name in (*own, *item.synonyms, *others) if name.strip()]


def defining_numbers(snapshot: KnowledgeSnapshot, words: str) -> set[float]:
    """The numbers written by what defines `words`, a question's own: the answers and the
    documents' definitions in hand, the terms and the metrics whose name says them or is said
    by them ("active" and "active customer")."""

    def named(names: Sequence[str]) -> bool:
        return any(_asks_for(name, words) or spoken(words, [name]) for name in names)

    said = [t.words for t in in_hand(snapshot) if named([t.term])]
    said += [t.meaning for t in snapshot.terms if named(_names(t))]
    said += [m.description for m in snapshot.metrics if named(_names(m))]
    return {n for text in said for n in stated(text)}


@dataclass(frozen=True)
class _Ordering:
    """An order a SQL writes that decides what its answer shows or holds (_orderings): the
    outputs its key is (_flat names), whether it orders rows (a query's ORDER BY) or the
    figure of the output it is written in (a window's, an aggregate's), descending or not,
    its nulls first or not (where the engine puts them when the SQL does not say: Trino puts
    them last, whichever the direction)."""

    outputs: frozenset[str]
    rows: bool
    desc: bool
    nulls_first: bool
    # The names its key reads (columns, an inner query's outputs), casefolded.
    keys: frozenset[str] = frozenset()


@dataclass(frozen=True)
class _Read:
    """What a SQL holds: its literals' numbers and texts, the columns it reads, its
    outputs, the tables it reads (their names), the orders it writes (_orderings), its
    tokens (_tokens), the days it compares a column with (_days_compared)."""

    numbers: frozenset[float]
    texts: frozenset[str]
    columns: frozenset[str]
    outputs: frozenset[str]
    tables: frozenset[str] = frozenset()
    orderings: tuple[_Ordering, ...] = ()
    tokens: tuple[tuple[str, str], ...] = ()
    days: frozenset[tuple[str, date]] = frozenset()


# How a SQL compares a column with a day.
_COMPARISONS = (exp.EQ, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.Between, exp.In)


def _days_compared(tree: exp.Expr) -> frozenset[tuple[str, date]]:
    """Each day `tree` compares a column with, by the column's name: a date however it is
    written (DATE '2026-09-24', date_parse('20260924', '%Y%m%d')), or a day's number
    (20260924). A comparison holding a query of its own is read by that query's."""
    found: set[tuple[str, date]] = set()
    for part in tree.find_all(*_COMPARISONS):
        if part.find(exp.Query) is not None:
            continue
        days = {day_written(str(v.this)) for v in part.find_all(exp.Literal)}
        columns = {c.name.casefold() for c in part.find_all(exp.Column) if c.name}
        found |= {(column, day) for column in columns for day in days if day is not None}
    return frozenset(found)


# A function numbering rows by their order: the first is 1, which its SQL need not write.
_RANKS = (exp.Rank, exp.DenseRank, exp.RowNumber)


def _tokens(sql: str) -> tuple[tuple[str, str], ...]:
    """`sql` token by token as two pieces of SQL are compared (_coded): a text by its
    letters; a name or a keyword whatever its case and quote marks, read by no table alias
    ("t.amt" as "amt"); != as <>. () for what does not read as SQL's tokens."""
    try:
        tokens = sqlglot.tokenize(sql, read="trino")
    except sqlglot.errors.SqlglotError:
        return ()
    found: list[tuple[str, str]] = []
    for i, token in enumerate(tokens):
        after = tokens[i + 1].token_type if i + 1 < len(tokens) else None
        if token.token_type is TokenType.STRING:
            found.append(("text", token.text))
        elif token.token_type is TokenType.NEQ:
            found.append(("", "<>"))
        elif token.token_type is not TokenType.DOT and after is not TokenType.DOT:
            found.append(("", token.text.casefold()))
    return tuple(found)


def _read(sql: str) -> _Read:
    try:
        tree = sqlglot.parse_one(sql, dialect="trino")
    except UNREAD:
        quoted_texts = frozenset(t.replace("''", "'") for t in _SQL_TEXT.findall(sql))
        return _Read(frozenset(numbers(sql)), quoted_texts, frozenset(), frozenset())
    found: set[float] = set()
    texts: set[str] = set()
    for literal in tree.find_all(exp.Literal):
        said = str(literal.this)
        if literal.is_string:
            texts.add(said)
        found.update(numbers(said))
    tokens = _tokens(sql)
    # Every text it writes: one the parser reads into a part of its own (a JSON path, the
    # unit a DATE_TRUNC cuts by) is a text of the SQL too.
    texts |= {said for kind, said in tokens if kind == "text"}
    # What it computes with and writes as no literal: the base a function's name says
    # (LOG10), the 1 its ranks begin at.
    for (kind, said), (_, after) in pairwise(tokens):
        if kind != "text" and after == "(":
            found.update(float(d) for d in _NAME_DIGITS.findall(said))
    if tree.find(*_RANKS) is not None:
        found.add(1.0)
    columns = {c.name.casefold() for c in tree.find_all(exp.Column) if c.name}
    # A JSON field read by its path ('$.engagement') is the field of its column it reads.
    columns |= {str(k.this).casefold() for k in tree.find_all(exp.JSONPathKey)}
    outputs = {n.casefold() for n in tree.named_selects} if isinstance(tree, exp.Query) else set()
    tables = {t.name.casefold() for t in tree.find_all(exp.Table) if t.name}
    return _Read(
        frozenset(found),
        frozenset(texts),
        frozenset(columns),
        frozenset(outputs),
        frozenset(tables),
        _orderings(tree),
        tokens,
        _days_compared(tree),
    )


def _orderings(tree: exp.Expr) -> tuple[_Ordering, ...]:
    """Each order `tree` writes that decides what its answer shows or holds: the outermost
    query's ORDER BY (a set operation's too), the order its rows are shown in; a subquery's
    that cuts its rows (LIMIT, FETCH FIRST, OFFSET), the order the rows it keeps are chosen
    by; a window's or an aggregate's (ARRAY_AGG(x ORDER BY y), WITHIN GROUP), the order the
    figure of the output it is written in is computed in (a rank, a running total, a list),
    no order of the answer's rows. A subquery's ORDER BY that cuts none orders nothing the
    answer keeps (Trino drops it), and is none."""
    found: list[_Ordering] = []
    for ordered in tree.find_all(exp.Ordered):
        order = ordered.parent
        holder = order.parent if isinstance(order, exp.Order) else order
        if isinstance(holder, exp.Query):
            if holder is not tree and not (holder.args.get("limit") or holder.args.get("offset")):
                continue
            outputs, rows = _keyed(ordered.this, holder), True
        else:
            outputs, rows = _figure(ordered), False
        desc, nulls_first = bool(ordered.args.get("desc")), bool(ordered.args.get("nulls_first"))
        keys = frozenset(c.name.casefold() for c in ordered.this.find_all(exp.Column))
        found.append(_Ordering(outputs, rows, desc, nulls_first, keys))
    return tuple(found)


def _keyed(key: exp.Expr, query: exp.Query) -> frozenset[str]:
    """The outputs of `query` (_flat names) its ORDER BY `key` is: the one at its position
    (ORDER BY 2); the one it names (an output's name, or one SELECT * passes on); each whose
    expression it writes (ORDER BY MAX(x) of MAX(x) AS top), case, quote marks and table
    aliases aside (_shape), or that shows nothing but the key (ROUND(MAX(x), 3): _of_key)."""
    shown = query.selects
    if isinstance(key, exp.Literal) and key.is_int:
        at = int(key.name)
        return frozenset({_flat(shown[at - 1].alias_or_name)} if 1 <= at <= len(shown) else ())
    named = {_flat(key.name)} if isinstance(key, exp.Column) and not key.table else set()
    shape = _shape(key)
    return frozenset(
        named
        | {
            _flat(s.alias_or_name)
            for s in shown
            if (own := _shape(s)) == shape or _of_key(own, shape)
        }
    )


def _of_key(shown: exp.Expr, key: exp.Expr) -> bool:
    """Whether an output's expression `shown` is computed of an ORDER BY's `key` alone
    (both _shape): it reads the key's own columns and none outside the key's expression
    (ROUND(MAX(x) / 2, 3) of MAX(x) / 2), or both read one column, aggregated alike."""
    own = {c.name for c in shown.find_all(exp.Column)}
    if not own or own != {c.name for c in key.find_all(exp.Column)}:
        return False
    if len(own) == 1:
        return [type(a) for a in shown.find_all(exp.AggFunc)][:1] == [
            type(a) for a in key.find_all(exp.AggFunc)
        ][:1]

    def within(node: exp.Expr | None) -> bool:
        while node is not None:
            if node == key:
                return True
            node = node.parent
        return False

    return all(within(c) for c in shown.find_all(exp.Column))


def _figure(ordered: exp.Expr) -> frozenset[str]:
    """The output (its _flat name) an order inside an expression (a window's, an aggregate's)
    computes: the projection of the query it is written in; none, one written elsewhere (a
    window in a WHERE, in an ORDER BY)."""
    node = ordered
    while node.parent is not None and not isinstance(node.parent, exp.Query):
        node = node.parent
    return frozenset({_flat(node.alias_or_name)} if node.arg_key == "expressions" else ())


def _shape(node: exp.Expr) -> exp.Expr:
    """`node` as an ORDER BY key and an output's expression are compared (_keyed): under its
    alias and parentheses, each name whatever its case or quote marks (Trino's names are
    either), a column whatever table alias it is read by."""
    while isinstance(node, exp.Alias | exp.Paren):
        node = node.this

    def bare(n: exp.Expr) -> exp.Expr:
        if isinstance(n, exp.Column):
            return exp.column(n.name.casefold())
        if isinstance(n, exp.Identifier):
            return exp.to_identifier(n.name.casefold())
        return n

    return node.transform(bare)


def column_names_read(sql: str) -> tuple[frozenset[str], frozenset[str]]:
    """The columns `sql` reads (their names, a JSON field's too) and the tables it reads
    (their names), casefolded: none of a SQL that does not parse."""
    read = _read(sql)
    return read.columns, read.tables


def _named_numbers(snapshot: KnowledgeSnapshot | None, read: _Read) -> set[float]:
    """The numbers the catalog writes of the columns the SQL reads, in the tables it reads:
    each run of digits of a column's name, each number of its descriptions. A definition's
    number one of them writes ("24-hour variation", read as `tempvar24h`) names the column
    it is said of, no value the SQL compares with."""
    if snapshot is None or not read.columns or not read.tables:
        return set()
    found: set[float] = set()
    for table in snapshot.tables:
        if table.name.casefold() not in read.tables:
            continue
        for column in table.columns:
            if column.name.casefold() not in read.columns:
                continue
            found.update(float(d) for d in _NAME_DIGITS.findall(column.name))
            found.update(numbers(f"{column.description}\n{column.source_description}"))
    return found


def _holds(read: _Read, value: str) -> bool:
    """Whether the SQL writes `value`: as a text literal (quoted or not), else each number
    it writes as a literal (5, 0.05, 5%, INTERVAL '30' DAY)."""
    bare = value.strip().strip("'\"")
    if bare.casefold() in {t.casefold() for t in read.texts}:
        return True
    said = numbers(bare)
    return bool(said) and all(n in read.numbers for n in said)


def quoted(text: str) -> list[str]:
    """The values `text` writes between quote marks (_QUOTED), in order, each once: those
    with a letter (a number quoted is read as a number)."""
    found = (next(g for g in m.groups() if g is not None).strip() for m in _QUOTED.finditer(text))
    return list(dict.fromkeys(v for v in found if any(c.isalpha() for c in v)))


def _writes(read: _Read, value: str) -> bool:
    """Whether the SQL writes `value` as it is told (its case and spacing aside, a stop
    closing it inside its quote marks too: _forms): a text literal of it (a LIKE pattern
    of it too), an output named so, or a column (a JSON field) of that name it reads."""
    told = _forms(value)
    return (
        any(_flat(t.strip(_WILDCARDS)) in told for t in read.texts)
        or bool(told & read.outputs)
        or bool(told & read.columns)
    )


def _direction(value: str) -> tuple[bool | None, bool | None] | None:
    """The order a part's `value` says, written as an ORDER BY writes it (_DIRECTION):
    descending or not, its nulls first or not, each None where it says none; None for any
    other value (one between quote marks among them)."""
    said = _DIRECTION.fullmatch(value)
    if said is None:
        return None
    way, nulls = said[1], said[2] or said[3]
    return (way.upper() == "DESC" if way else None, nulls.upper() == "FIRST" if nulls else None)


def _ordered(read: _Read, value: str, output: str) -> bool:
    """Whether the SQL orders as `value` says (an order: _direction) what its part names: its
    `output`, by an order of it (the rows by it, or the figure it is); naming none, the rows
    (a query's ORDER BY). An order said with no place for the nulls holds wherever the SQL
    puts them; one said with it, only where they go so as the SQL runs."""
    told = _direction(value)
    if told is None:
        return False
    desc, nulls_first = told
    name = _flat(output)
    return any(
        (name in o.outputs if name else o.rows)
        and (desc is None or desc == o.desc)
        and (nulls_first is None or nulls_first == o.nulls_first)
        for o in read.orderings
    )


def _ordered_by_key(read: _Read, value: str, output: str) -> bool:
    """Whether the SQL writes the order `value` says with its key ("alerttime DESC"): an
    order of that direction by a key reading that name; its key no name of the SQL's (a
    figure's word: "IRS DESC"), the order of the part's `output`, or of the rows."""
    said = _KEYED_DIRECTION.fullmatch(value)
    if said is None:
        return False
    key = said["key"].strip().strip('"').rsplit(".", 1)[-1].casefold()
    desc, nulls_first = _direction(said["way"]) or (None, None)
    named = [o for o in read.orderings if key in o.keys or key in o.outputs]
    if named:
        return any(
            desc == o.desc and (nulls_first is None or nulls_first == o.nulls_first) for o in named
        )
    known = key in read.columns | read.outputs or any(key == token for _, token in read.tokens)
    return not known and _ordered(read, said["way"], output)


def _coded(read: _Read, value: str) -> bool:
    """Whether the SQL writes the piece of SQL `value` is (LEFT JOIN, LOG10, MAX(x), a
    <> b): its tokens one after another among the SQL's (_tokens); or, `value` a JSON
    path or the end of one ("position.size"), a path the SQL reads that ends in it."""
    piece = _tokens(value)
    if piece and any(
        read.tokens[i : i + len(piece)] == piece for i in range(len(read.tokens) - len(piece) + 1)
    ):
        return True
    path = value.strip().removeprefix("$").removeprefix(".").casefold()
    return bool(_PATH.fullmatch(path)) and any(
        text.startswith("$") and text.casefold().endswith(f".{path}") for text in read.texts
    )


def _written(read: _Read, value: str, texts: Collection[str], output: str) -> bool:
    """Whether the SQL writes `value`, listed by its writer for a part: as a number, a
    text, an output or a column; or, unless the part's quote writes it between quote marks
    (`texts`: a value of a row, held as written, 'DESC' a status), as the order or the
    piece of SQL it is."""
    if _holds(read, value) or _writes(read, value):
        return True
    if _flat(value) in texts:
        return False
    if _direction(value) is not None:
        return _ordered(read, value, output)
    return _ordered_by_key(read, value, output) or _coded(read, value)


def _column_read(read: _Read, column: str) -> bool:
    """Whether the SQL reads `column` (database.table.column or its name): as a column, or
    as a JSON field read by its path (_read)."""
    return column.rsplit(".", 1)[-1].casefold() in read.columns


# A word as a text is read for the words it says.
_WORD = re.compile(r"\w+")
# Scripts that write no space between a word and what attaches to it (a Hangul particle,
# kana): a word ends where they go on.
_ATTACHING = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
_PLURALS = ("s", "es")
# How many of a text's words words quoted from it may leave out among them, at most
# ("signs of hardship" of "signs of financial hardship").
_LEFT_OUT = 2


def _one_word(a: str, b: str) -> bool:
    """Whether two words are one: a plural of it, or what a script attaches to it, aside."""
    short, long = sorted((a, b), key=len)
    if not long.startswith(short):
        return False
    rest = long[len(short) :]
    return not rest or rest in _PLURALS or (len(short) > 1 and bool(_ATTACHING.match(short[-1])))


def spoken(words: str, texts: Collection[str]) -> bool:
    """Whether one of `texts` says `words` in its own: each of them in order (_one_word),
    at most _LEFT_OUT others among them."""
    wanted = _WORD.findall(words.casefold())
    if not wanted:
        return False
    for text in texts:
        said = _WORD.findall(text.casefold())
        for i, first in enumerate(said):
            if not _one_word(wanted[0], first):
                continue
            at, left = i, _LEFT_OUT
            for word in wanted[1:]:
                here = said[at + 1 : at + 2 + left]
                step = next((k for k, w in enumerate(here, 1) if _one_word(word, w)), 0)
                if not step:
                    break
                at, left = at + step, left - step + 1
            else:
                return True
    return False


def _stored(snapshot: KnowledgeSnapshot | None, value: str) -> bool:
    """Whether a column of the catalog holds `value` as one of its rows' values."""
    flat = _flat(value)
    return snapshot is not None and any(
        flat == _flat(v) for t in snapshot.tables for c in t.columns for v in c.values
    )


def _names_only(
    value: str, asked: Sequence[str], terms: Sequence[str], snapshot: KnowledgeSnapshot | None
) -> bool:
    """Whether a value written between quote marks only names something ("By 'risky' I
    mean ..."), no value to write: words the person's questions (`asked`) say outside quote
    marks of their own, one alone not a value the catalog's rows hold ('High'); or several
    words of a definition's word in hand (`terms`)."""
    bare = value.rstrip(_TRAILING)
    several = len(_WORD.findall(bare)) > 1
    if several and spoken(bare, terms):
        return True
    said = [_QUOTED.sub(" ", a) for a in asked]
    return spoken(bare, said) and (several or not _stored(snapshot, bare))


def _counted_part(read: _Read, told: Told, part: ToldPart) -> frozenset[float]:
    """The numbers of an applied part a day of the SQL holds, counted from the day asked: the
    day it compares one of the part's own columns with. A part listing no column is read by any
    day the SQL compares with, held as a whole definition is (_counted_in)."""
    columns = {c.rsplit(".", 1)[-1].casefold() for c in part.columns}
    if not columns:
        return _counted_in(told.words, {day for _, day in read.days})
    days = {day for column, day in read.days if column in columns}
    return frozenset(n for n in stated(part.quote) if counted_by(n, days))


def _of_a_turn_before(told: Told) -> bool:
    """A document's definition in hand for a word that the turns before this question said (the
    answer it follows, the request since that got none), and no reply to it does."""
    from core.query.previous_answer import previous_answer, unanswered_words

    if not told.document:
        return False
    before = previous_answer()
    then = [*([before.question] if before is not None else []), *unanswered_words()]
    replies = [newest_reply(a.meaning).words for a in _answered.get() if not a.earlier]
    return any(_asks_for(told.term, words) for words in then) and not any(
        _asks_for(told.term, words) for words in replies
    )


def _asks_for(term: str, question: str) -> bool:
    """Whether the question says a definition's word, in any form it goes by."""
    from core.query.definition_choice import word_forms

    return any(spoken(form, [question]) for form in word_forms(term))


# A value a writer lists that is one number and nothing else ("-5", "5%", "0.05").
_FIGURE = re.compile(r"\s*['\"]?[-+]?\s*[\d.,]+\s*%?['\"]?\s*")


def _states(quote: str, value: str) -> bool:
    """Whether a part's quote states what a value listed for it stands for: an order, in
    any words (DESC of "from highest to lowest"); some number, `value` being one (0.05 of
    5% of a fraction column); else its own words."""
    if _direction(value) is not None or _KEYED_DIRECTION.fullmatch(value):
        return True
    if _FIGURE.fullmatch(value):
        return bool(stated(quote))
    return _written_in(_flat(quote), _flat(value.strip().strip("'\"")))


def _unwritten(
    read: _Read, part: ToldPart, named: set[float], names_only: Callable[[str], bool]
) -> list[str]:
    """What an applied part says that the SQL does not write: a value its writer listed
    that its quote states (_states: another it listed is its own account of the SQL, and
    says nothing of the definition); where it listed no value of the part's, none or
    pieces of SQL alone, its quote's own: its numbers (`named`, a name's or a column's,
    aside) and the values it quotes (`names_only`: a quote naming something is none); an
    output, a column."""
    texts = {f for v in quoted(part.quote) for f in _forms(v)}
    found: list[str] = []
    listed = False
    for value in part.values:
        if _holds(read, value) or _writes(read, value):
            listed = True
        elif not _written(read, value, texts, part.output) and _states(part.quote, value):
            listed = True
            found.append(value)
    if not listed:
        found += [f"{n:g}" for n in stated(part.quote) if n not in named and n not in read.numbers]
        found += [
            v
            for v in quoted(part.quote)
            if not (names_only(v) or _holds(read, v) or _writes(read, v))
        ]
    if part.output and not _shows(read, part.output):
        found.append(part.output)
    return [*found, *(c for c in part.columns if not _column_read(read, c))]


def _shows(read: _Read, output: str) -> bool:
    """Whether the SQL shows `output`: a column of that name, or each of those it lists."""
    return output.casefold() in read.outputs or all(
        name.strip().casefold() in read.outputs for name in output.split(",")
    )


def _piece(text: str, number: float | str, held_to: str = "") -> str:
    """The part of `text` (a sentence, a line) its first `number` (or quoted value) is
    written in, and not left blank there (Told.held_to)."""
    ends = [m.span() for m in _PIECE.finditer(text)]
    for start, end in pairwise([0, *chain.from_iterable(ends), len(text)]):
        piece = (held_to or text)[start:end]
        if number in (numbers(piece) if isinstance(number, float) else quoted(piece)):
            piece = " ".join(text[start:end].split())
            return piece if len(piece) <= _SHOWN else piece[: _SHOWN - 1] + "…"
    return ""


def unheld(
    definitions: Sequence[Told],
    parts: Sequence[ToldPart],
    sql: str,
    snapshot: KnowledgeSnapshot | None = None,
    shown: Sequence[str] = (),
    days: Collection[date] = (),
    numbers_reader: Reader | None = None,
) -> list[Unheld]:
    """What each definition in hand says that `sql` does not hold (module docstring), the
    writer's `parts` read against it: a part whose quote is no definition's words is none
    of theirs, and is not read; and each value mapping it holds that nothing given says
    (unsourced, with no definition in hand too). `snapshot`: the catalog whose columns'
    names and descriptions hold their own numbers (_named_numbers). `shown`: the columns
    the answer shows by names its SQL does not write (a QuerySpec's labels, its SQL's
    outputs d0, m0), outputs of its own. `days`: the days the conditions of the spec it was
    compiled from compare with, which may hold a length a definition says (_counted_in).
    `numbers_reader`: what reads the texts given for a number no one is found to give."""
    if not sql.strip():
        return []
    return [
        *_unheld(definitions, parts, sql, snapshot, shown, days),
        *unsourced(definitions, sql, snapshot, numbers_reader),
    ]


def _unheld(
    definitions: Sequence[Told],
    parts: Sequence[ToldPart],
    sql: str,
    snapshot: KnowledgeSnapshot | None,
    shown_columns: Sequence[str] = (),
    days: Collection[date] = (),
) -> list[Unheld]:
    if not definitions:
        return []
    read = _read(sql)
    if shown_columns:
        read = replace(read, outputs=read.outputs | {_flat(c) for c in shown_columns})
    of_columns = _named_numbers(snapshot, read)
    found: list[Unheld] = []
    taken: set[int] = set()
    # A definition's word quoted (its own, another's in hand) names it, no value; so does the
    # document it is of.
    terms = [t.term for t in definitions]
    words = {_flat(t) for t in (*terms, *_document_names(snapshot))}
    asked = _asked.get()

    def names_only(value: str) -> bool:
        return bool(_forms(value) & words) or _names_only(value, asked, terms, snapshot)

    for told in definitions:
        flat = _flat(told.words)
        own = [
            (i, p)
            for i, p in enumerate(parts)
            if i not in taken and _flat(p.quote) and _flat(p.quote) in flat
        ]
        taken |= {i for i, _ in own}
        covered: set[float] = set()
        said: set[str] = set()
        declined: set[str] = set()
        # A number of the word itself ("Top 10 customers") is its name, no condition; so
        # is one of a column the SQL reads (_named_numbers), and each of a document's words
        # describing such a column (its scale: "a rating of 0 to 10").
        named = set(numbers(told.term)) | of_columns
        if told.document and _flat(told.term) in read.columns:
            named |= set(numbers(told.words))
        for _, part in own:
            asks = told.asks(part)
            covered.update(numbers(asks.quote))
            said |= {f for v in quoted(part.quote) for f in _forms(v)}
            if not part.applied:
                declined |= {c.rsplit(".", 1)[-1].casefold() for c in part.columns}
                found.append(Unheld("declined", told.term, part.quote, why=part.why_not.strip()))
                continue
            held = replace(read, numbers=read.numbers | _counted_part(read, told, part))
            if missing := _unwritten(held, asks, named, names_only):
                found.append(Unheld("part", told.term, part.quote, ", ".join(missing)))
        before = told.earlier or _of_a_turn_before(told)
        if before and asked and not _asks_for(told.term, asked[0]):
            # Told in a turn before it, of a word this question does not say: what its
            # writer applies of it is checked above, the rest is no part of this question.
            continue
        written = read.numbers | _counted_in(told.words, days)
        written |= _clock_in(told.words, read.numbers)
        for n in stated(told.held_to or told.words):
            if n not in covered and n not in named and n not in written:
                shown, said_in = f"{n:g}", _piece(told.words, n, told.held_to)
                found.append(Unheld("number", told.term, said_in, shown))
        # A value it writes between quote marks (a label to put on rows, a value to keep
        # rows by) is written by the SQL as it is told, never another of its own.
        for value in quoted(told.words):
            if _forms(value) & said or names_only(value) or _writes(read, value):
                continue
            found.append(Unheld("value", told.term, _piece(told.words, value), value))
        for column in dict.fromkeys(told.columns):
            name = column.casefold()
            if name not in declined and not _column_read(read, column):
                found.append(Unheld("column", told.term, "", column))
    return found


# What marks a writer's retry as one for parts left out of a definition in hand (repair):
# its SQL was not run, and is not said to have failed.
TOLD_UNHELD = "[told.unheld] "


def _missing(missing: Sequence[Unheld]) -> str:
    return "\n".join(f"- {u.told()}" for u in missing)


# What the writer is told of a value mapping no one gave (value_mappings), `ask` how its
# path asks back with proposals.
_MAPPING_SAID = (
    "값마다의 수는 지어내지 않습니다: 값의 순서만으로는 그 사이의 간격을 알 수 없습니다. "
    "질문, 사용자의 답(사용자가 고르거나 동의한 제안 포함), 문서, 정의가 준 대응이 아니면 "
    "쓰지 마세요. 아직 제안하지 않았으면 answerable=false로 두고 {ask} 값마다 수를 빠짐없이 "
    "적은 구체적인 대응 2~3개를 제안해 되물으세요. 이미 제안했는데 사용자가 고르지 "
    "않았으면(offered) 다시 묻지 말고, 그 수치는 빼고 outputs에 column을 비우고 needs에 "
    "필요한 것을 적어 나머지 수치를 답하세요."
)
ASK_MAPPING = "undefined에 kind mapping으로"
SPEC_ASK_MAPPING = "clarify(kind term, reads_as mapping)로"


def _told_back(missing: Sequence[Unheld], head: str, tail: str, ask: str) -> str:
    parts = [u for u in missing if u.kind != "mapping"]
    mappings = [u for u in missing if u.kind == "mapping"]
    said = [f"{head}\n{_missing(parts)}\n{tail}"] if parts else []
    if mappings:
        said.append(
            "쿼리가 다음 값을 수로 읽었는데 그 수를 받은 적이 없습니다:\n"
            + _missing(mappings)
            + "\n"
            + _MAPPING_SAID.format(ask=ask)
        )
    return TOLD_UNHELD + "\n".join(said)


def repair(missing: Sequence[Unheld]) -> str:
    """What the writer is told when its SQL left out parts of a definition in hand, or
    read values as numbers no one gave."""
    return _told_back(
        missing,
        "받은 정의(told)의 다음 부분이 SQL에 없습니다:",
        "각 부분을 정의대로 SQL에 적용하고 told_parts에 적으세요. 이 카탈로그로 정말 적용할 "
        "수 없는 부분이면 applied=false와 why_not에 그 이유를 적으세요.",
        ASK_MAPPING,
    )


def sparql_repair(missing: Sequence[Unheld]) -> str:
    """What the SPARQL writer is told when the SQL Ontop made of its SPARQL left out parts
    of a definition in hand, or read values as numbers no one gave
    (application/questions/paths.py)."""
    return _told_back(
        missing,
        "받은 정의(told)의 다음 부분이 SPARQL(Ontop이 만든 SQL)에 없습니다:",
        "각 부분을 정의대로 SPARQL에 적용하세요. 이 매핑으로 정말 적용할 수 없는 부분이면 "
        "answerable=false와 reason에 그 이유를 적으세요.",
        ASK_MAPPING,
    )


def spec_mapping_repair(missing: Sequence[Unheld]) -> str:
    """What the spec writer is told when its spec reads values as numbers no one gave
    (spec_unsourced)."""
    return _told_back(missing, "", "", SPEC_ASK_MAPPING).removeprefix(TOLD_UNHELD)


def mapping_sent(unsourced_: Unheld) -> Note:
    """The answer's note of a mapping no one gave that its first writing was sent back for."""
    return note("sent_back.mapping_unsourced", column=unsourced_.term, mapping=unsourced_.words)


def column_said(mapping: Unheld, snapshot: KnowledgeSnapshot) -> str:
    """The column of a mapping no one gave, as the person asked about it is told it: its label,
    where the catalog's columns of that name have one between them, never a table's id."""
    table, _, column = mapping.term.rpartition(".")
    called = {
        labelled(snapshot, t.id, c.name)
        for t in snapshot.tables
        if table in ("", t.id)
        for c in t.columns
        if c.name.casefold() == column.casefold()
    }
    return called.pop() if len(called) == 1 else column


def _unsourced_held(found: Sequence[value_mappings.Unsourced]) -> list[Unheld]:
    return [
        Unheld(
            "mapping",
            u.mapping.named(),
            u.mapping.written(),
            u.said(),
        )
        for u in found
    ]


def _given(definitions: Sequence[Told], snapshot: KnowledgeSnapshot | None) -> list[str]:
    """What a value mapping's numbers may be said by: the person's own words (this question,
    those before it, their answers and the proposals they agreed to), the definitions in
    hand, the documents' statements its writer was given, the documents' definitions, the
    terms' meanings (a value's own number said with the value: value_gaps), the metrics'
    descriptions."""
    from core.query.value_gaps import said_of_values

    texts = [*_asked.get(), *(d.words for d in definitions), *(d.assumption for d in definitions)]
    if snapshot is not None:
        texts += [str(rule.get("says", "")) for rule in snapshot._document_rules]
        texts += [str(getattr(d, "meaning", "")) for d in snapshot._document_definitions]
        texts += [t.meaning for t in snapshot.terms] + said_of_values(snapshot.terms)
        texts += [m.description for m in snapshot.metrics]
    return [t for t in texts if t]


def read_in_words(mapping: value_mappings.Mapping) -> bool:
    """Whether a number of a mapping was read out of the words of the texts given of this
    question, no text writing it as a figure (_no_ones' reader)."""
    known = _numbers_read.get() or {}
    return any(known.get(r, False) for n in mapping.numbers() for r in mapping.readings(n))


def _no_ones(
    mappings: Sequence[value_mappings.Mapping],
    definitions: Sequence[Told],
    snapshot: KnowledgeSnapshot | None,
    reader: Reader | None,
    again: bool = False,
) -> list[Unheld]:
    """Each of `mappings` whose numbers nothing given says: in figures (value_mappings), nor
    in words, as `reader` reads the texts for those not read yet of this question (one a
    text pairs with another number is that text's to say, not read). `again`: of a query
    written once more by a writer told that no one gives them, whose answer ends here. One
    reading of the texts misses a number they do give now and then (that a bill is due after
    30 days, beside the 60 a club has), and the person was asked what every value counts as:
    so those found given by none are read a second time, once."""
    if not mappings:
        return []
    given = _given(definitions, snapshot)
    own = [*_asked.get(), *(d.words for d in definitions if not d.document)]
    remembered, second = _numbers_read.get(), _read_twice.get()
    known = remembered if remembered is not None else {}
    twice = second if second is not None else set()

    def lacking() -> list[value_mappings.Unsourced]:
        said = {reading for reading, is_given in known.items() if is_given}
        return value_mappings.unsourced(mappings, given, snapshot, said, own)

    def unread(reading: value_mappings.NumberRead) -> bool:
        return reading not in known or (again and reading not in twice)

    found = lacking()
    asked = [
        u
        for u in found
        if not u.moved and any(unread(r) for n in u.missing for r in u.mapping.readings(n))
    ]
    if reader is not None and asked:
        for reading, is_given in reader(asked, given).items():
            if reading in known:
                twice.add(reading)
            known[reading] = is_given or known.get(reading, False)
        found = lacking()
    return _unsourced_held(found)


def unsourced(
    definitions: Sequence[Told],
    sql: str,
    snapshot: KnowledgeSnapshot | None = None,
    reader: Reader | None = None,
    again: bool = False,
) -> list[Unheld]:
    """Each value mapping `sql` holds whose numbers nothing given says (_no_ones)."""
    return _no_ones(value_mappings.sql_mappings(sql), definitions, snapshot, reader, again)


def spec_unsourced(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, reader: Reader | None = None, again: bool = False
) -> list[Unheld]:
    """Each value mapping an answerable spec reads whose numbers nothing given says (_no_ones)."""
    mappings = value_mappings.spec_mappings(spec) if spec.answerable else []
    return _no_ones(mappings, in_hand(snapshot), snapshot, reader, again) if mappings else []


def sql_unheld(snapshot: KnowledgeSnapshot, sql: str, reader: Reader | None = None) -> list[Unheld]:
    """What the definitions in hand say that a SQL no writer listed parts for (Ontop's,
    the QuerySpec's) does not hold (unheld)."""
    held = unheld(in_hand(snapshot), (), sql, snapshot, numbers_reader=reader)
    return [u for u in held if u.kind != "declined"]


# What the spec writer is told of the values a person quoted that its spec does not write
# as told (spec_repair): their words, the later of theirs where two name one thing apart,
# and a way out for a quote that names something (a word they meant), no label or value.
_QUOTED_SAID = (
    "이름표와 조건의 값은 사람이 따옴표로 준 말 그대로 씁니다: 번역하거나 줄이거나 다른 "
    "말로 바꾸지 않습니다. 되물음에 답한 말은 질문 다음에 한 말이니, 질문과 답이 같은 것을 "
    "다른 말로 불렀으면 답의 말을 씁니다. 그 값이 이름표나 조건의 값이 아니라 무엇을 "
    "부르는 이름일 뿐이면 스펙을 그대로 두세요."
)


def spec_repair(missing: Sequence[Unheld], spec: QuerySpec | None = None) -> str:
    """What the spec writer is told when its spec holds a number of the person's answer
    nowhere (spec_unheld): to write each condition it states where it belongs, and to
    leave one the spec has no place for as it is, never a condition or a term made up to
    hold it (the answer then says it was not applied: said); or a value they gave in quote
    marks that `spec`, writing labels, does not write as told (spec_quotes_unheld): its
    labels named beside them."""
    said: list[str] = []
    if figures := [u for u in missing if u.kind != "value"]:
        said.append(
            "사람이 되물음에 답한 정의의 다음 숫자가 스펙 어디에도 없습니다:\n"
            + _missing(figures)
            + "\n숫자가 말하는 조건(행을 거르는 기준, 수치의 기준값, 식의 항)은 그 값 그대로 "
            "filters, rows_in, 측정의 filters·window·expression 등 알맞은 곳에 적으세요. 수치를 "
            "소수 몇째 자리까지 보이라는 숫자는 그 수치를 보이는 측정의 decimals에만 적으세요: "
            "조건·이름표·순위의 식에는 반올림을 넣지 않고, 그 수치를 답에 보이지 않으면 적을 곳이 "
            "없으니 스펙을 그대로 두세요(보이려고 측정을 더하거나 바꾸지 마세요). 이 "
            "스펙의 어느 필드로도 적을 수 없는 숫자(결과를 보이는 방식처럼 조건이 아닌 것)는 "
            "그것을 담으려고 조건이나 식을 지어내지 말고 스펙의 나머지를 그대로 두세요: 답이 그 "
            "숫자를 적용하지 못했다고 말합니다. 질문 전체를 이 스펙으로 답할 수 없을 때만 "
            "answerable=false로 그 이유를 적으세요."
        )
        selector = (
            spec is not None
            and any(u.kind == "number" and u.missing == "1" for u in figures)
            and any(
                m.aggregation in {"first", "last"} and m.by
                for level in (spec, spec.over)
                if level is not None
                for m in level.measures
            )
        )
        if selector:
            said.append(
                "숫자 1이 뜻하는 바를 확인하세요. first·last는 안쪽 질의(over)에서도 그룹마다 "
                "by 기준으로 한 행을 선택합니다. 사람이 말한 1이 그 한 행을 뜻하고 그룹과 "
                "정렬 기준이 맞으면 기존 스펙을 그대로 다시 제출하세요. 1을 적기 위해 "
                "차원이나 순위, top_per_group을 추가하면 집계 대상이 달라질 수 있습니다. "
                "별도의 임계값, 필터, 수식에 쓰인 1은 해당 조건이나 식에 명시해야 합니다."
            )
    if values := [u for u in missing if u.kind == "value"]:
        labels = ", ".join(f"'{label}'" for label in _labels(spec)) if spec is not None else ""
        said.append(
            "사람이 되물음에 답하며 따옴표로 준 다음 값을 스펙이 그 말 그대로 쓰지 않았습니다:\n"
            + "\n".join(f"- '{u.term}'의 답이 준 '{u.missing}': '{u.words}'" for u in values)
            + (f"\n이 스펙이 쓴 이름표(labels): {labels}" if labels else "")
            + "\n"
            + _QUOTED_SAID
        )
    return "\n".join(said)


def said(
    snapshot: KnowledgeSnapshot,
    sql: str,
    parts: Sequence[ToldPart] = (),
    *,
    mappings: bool = True,
    shown: Sequence[str] = (),
    spec: QuerySpec | None = None,
    lengths: Sequence[str] = (),
    percentages: bool = False,
) -> list[Note]:
    """What an answer says of the definitions in hand its SQL does not hold (unheld), and
    each assumption of this analysis it computed with (assumed). `mappings` false: a SQL
    the code compiled from a spec, whose own mappings were held as the spec's
    (spec_unsourced), its other CASEs the code's own (an order, a bucket), no one's.
    `shown`: the answer's columns, by the names it shows them (unheld). `spec`: the spec it
    was compiled from, whose SQL writes numbers of the code's own (an ordinal, a precision,
    a row cap): a number of the person's answer the spec holds nowhere (spec_unheld) is
    said unheld whatever the SQL writes besides, unless it is a column's own
    (_named_numbers): a number told that no field of the spec could write, left as it was,
    is said not applied, never silently. `lengths`: the person's words its period's length
    was read from (relative_days.told_lengths): their number is held by the period, whose
    days are what the SQL writes. So are those that write a day of the spec's (_dated_in).
    `percentages`: it shows a share as its percentage
    (readings.py): the 100 a document's definition multiplies it by (_in_percent) is held by
    that."""
    definitions = in_hand(snapshot)
    days = days_kept_by(spec) if spec is not None else frozenset()
    found = [
        u
        for u in unheld(definitions, parts, sql, snapshot, shown, days)
        if mappings or u.kind != "mapping"
    ]
    if spec is not None and sql.strip():
        named = _named_numbers(snapshot, _read(sql))
        found += [
            u
            for u in spec_unheld(snapshot, spec)
            if u not in found and float(u.missing) not in named
        ]
    of_period = {
        (d.term, f"{n:g}")
        for words in lengths
        for d in definitions
        if _unspaced(words) in _unspaced(d.words)
        for n in numbers(words)
        # Told of something else as well ("the last 90 days, over 90 orders"), it is not
        # the period's alone.
        if n not in stated(_without(words, d.words))
    }
    if spec is not None:
        of_period |= {(d.term, f"{n:g}") for d in definitions for n in _dated_in(d.words, spec)}
    if percentages:
        of_period |= {(d.term, _HUNDRED) for d in definitions if d.percent}
    found = [u for u in found if u.kind != "number" or (u.term, u.missing) not in of_period]
    if spec is not None:
        by_code = _put_in_classes(snapshot, spec)
        found = [u for u in found if u.kind != "number" or u.term not in by_code]
        found = [
            u
            for u in found
            if u.kind != "value" or not _kept_out(snapshot, spec, u.missing, u.words)
        ]
    return [*(u.note() for u in found), *assumed(definitions, sql, parts, days)]


def _put_in_classes(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> set[str]:
    """The words of the definitions whose classes a spec refers to by id. The code writes the
    rows of each: an answer of one lacks the limit of another as it should, and the value a
    class with no limit is about (core.query.open_classes)."""
    from core.query.held import definition_of, held_in
    from core.query.plan.held import referenced

    held = held_in(snapshot)
    named = (held.get(definition_of(i)) for i in referenced(spec))
    return {d.term for d in named if d is not None and d.labels is not None}


def _without(words: str, told: str) -> str:
    """What was told besides `words`, their spacing aside."""
    return re.sub(r"\s*".join(map(re.escape, _unspaced(words))), " ", told, flags=re.I)


def assumed(
    definitions: Sequence[Told],
    sql: str,
    parts: Sequence[ToldPart] = (),
    days: Collection[date] = (),
) -> list[Note]:
    """Each proposal the person agreed to that `sql` computes with (every number it writes
    held by the SQL, or by a day of it as unheld reads one; one writing none, always), said
    as this analysis's assumption: of this conversation only, never kept in the knowledge."""
    read = _read(sql) if sql.strip() else None

    def held(told: Told) -> set[float]:
        if read is None:
            return set()
        flat = _flat(told.words)
        own = [p for p in parts if p.applied and _flat(p.quote) in flat]
        counted = (_counted_part(read, told, part) for part in own)
        return {*read.numbers, *_counted_in(told.words, days), *chain.from_iterable(counted)}

    return [
        note("told.assumed", term=d.term, assumption=d.assumption)
        for d in definitions
        if d.assumption and set(numbers(d.assumption)) <= held(d)
    ]


# Its words, what it records the question asks to show (in the question's words), and the
# documents' rules it says it does not hold (in theirs).
_FREE_TEXT = {
    "reason",
    "said",
    "chat",
    "unsupported",
    "assumed_terms",
    "stated",
    "outputs",
    "rules_unheld",
}
# Beside them, the question's words it lists: what narrows its rows, what it says of whole
# kinds, who asks, what it asks back, its parts, what the catalog lacks. A value one of them
# repeats is no text the spec writes; nor is a period's quote of the question.
_WORDS = _FREE_TEXT | {"restricting", "scopes", "asked_as", "clarify", "parts", "lacks"}
_QUOTES = {"quote", "year_said"}
# What a spec calls a figure or a group it shows, and the terms it says it used.
_NAMES = _QUOTES | {"label", "used_terms", "excluded_terms"}


def _held_to(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, *, earlier: bool = True
) -> tuple[list[Told], dict[str, Any], list[dict[str, Any]]] | None:
    """The person's answers in hand an answerable spec is held to (in_hand, no document's:
    the code applies those a spec names, by their structure; `earlier` false, none told in a
    turn before this question), its fields as dumped (its free words aside, and a measure's
    places in the stated numbers) and the metrics it names (each holding its own
    conditions). None for a refusal, or no answer in hand."""
    if not spec.answerable:
        return None
    definitions = in_hand(snapshot, documents=False, earlier=earlier)
    if not definitions:
        return None
    from core.query.kept_units import as_written

    # (What code turns a unit by is no number of the spec's.)
    written: dict[str, Any] = as_written(spec).model_dump(mode="json", exclude=_FREE_TEXT)
    # A measure's places in the list of stated numbers are no numbers of its own.
    for measure in [*written["measures"], *((written["over"] or {}).get("measures") or [])]:
        measure.pop("stated", None)
    named = {
        m.metric for m in (*spec.measures, *(spec.over.measures if spec.over else ())) if m.metric
    }
    metrics = [m.model_dump(mode="json") for m in snapshot.metrics if m.id in named]
    return definitions, written, metrics


def spec_unheld(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[Unheld]:
    """The numbers of the person's answers to what this question asked back that an
    answerable spec holds nowhere (_held_to: none told in a turn before it, which this
    question may well not apply: a follow-up is never sent back to write an earlier turn's
    thresholds, BIRD-Interact s2u polar_2): in none of its fields but its free words, nor in
    a metric it names (which holds its own conditions), nor as the length of time a day of its
    conditions is counted by (_counted_in)."""
    held_to = _held_to(snapshot, spec, earlier=False)
    if held_to is None:
        return []
    definitions, written, metrics = held_to
    held = set(numbers(json.dumps([written, metrics], ensure_ascii=False)))
    days = days_kept_by(spec)
    from core.query.kept_units import numbers_given
    from core.query.log_base import E, computed_bases
    from core.query.measurement_windows import held_windows, numerical_operand
    from core.query.percent_conditions import holds_percentage

    held |= numbers_given(snapshot, spec)
    # The base of a logarithm is the name of its function (log10), no number of the spec's.
    held |= {float(base) for base in computed_bases(spec) if base != E}
    missing = []
    for told in definitions:
        said = told.held_to or told.words
        required, durations = held_windows(snapshot, spec, said)
        counted = _counted_in(said, days) | _clock_in(said, held)
        for n in stated(required):
            if n in durations:
                satisfied = numerical_operand([written, metrics], n, required, spec)
            else:
                satisfied = n in held or n in counted or n in numbers(told.term)
            if not satisfied:
                clause = _piece(told.words, n, told.held_to)
                if not holds_percentage(snapshot, spec, clause, n):
                    missing.append(Unheld("number", told.term, clause, f"{n:g}"))
    return missing


def spec_holds(snapshot: KnowledgeSnapshot, spec: QuerySpec, words: str) -> bool | None:
    """Whether a spec holds a number a definition's `words` state (spec_lacks). None: they
    state none."""
    said = stated(words)
    return len(spec_lacks(snapshot, spec, words)) < len(said) if said else None


def spec_lacks(snapshot: KnowledgeSnapshot, spec: QuerySpec, words: str) -> list[float]:
    """The numbers a definition's `words` state that a spec holds nowhere: in no field of it
    but those that are someone's words or a name it shows (label), nor as the length of time
    a day of its conditions is counted by (_counted_in), nor in the unit a column it compares
    is kept in (kept_units.numbers_given)."""
    from core.query.kept_units import as_written, numbers_given

    def unnamed(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: unnamed(v) for k, v in value.items() if k not in _NAMES}
        return [unnamed(v) for v in value] if isinstance(value, list) else value

    fields = as_written(spec).model_dump(mode="json", exclude=_WORDS, exclude_none=True)
    written = unnamed(fields)
    held = {
        *numbers(json.dumps(written, ensure_ascii=False)),
        *_counted_in(words, days_kept_by(spec)),
        *numbers_given(snapshot, spec),
    }
    return [n for n in stated(words) if n not in held]


def spec_quotes_unheld(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[Unheld]:
    """Of an answerable spec writing labels on its rows or groups (dim.labels,
    measure.labels: the person's words shown as values), each value the person's answers in
    hand write between quote marks that none of its own texts writes as told (_held_to; its
    words aside, _WORDS): no label, no condition's value, no column, no output's name, nor
    a metric's it names (BIRD-Interact s2v: a reply's 'Public Health Emergency' and
    'Standard Health Status' written as the question's 'Health Crisis' and 'Normal Health
    Status'). A quote naming a word, no value, is none: a definition's word in hand, a
    document's name, or words the person's questions write ("by 'risky' I mean ..."; told_with
    `asked`). Nor is a value its rows are kept from, and said to be (_kept_out). A spec
    writing no labels shows none of their words as values: what its SQL leaves out of them
    is said (said), never sent back (a quote naming a kind the conditions compute, "the
    'Investment Focused' type", is no value the spec writes)."""
    if not _labels(spec) or (held_to := _held_to(snapshot, spec)) is None:
        return []
    definitions, written, metrics = held_to
    own = {k: v for k, v in written.items() if k not in _WORDS}
    texts = {f for t in _texts([own, metrics]) for f in _forms(t.strip(_WILDCARDS))}
    named = (*(d.term for d in definitions), *_document_names(snapshot))
    names = {f for name in named for f in _forms(name)}
    asked = _flat("\n".join(_asked.get()))
    found: list[Unheld] = []
    for told in definitions:
        for value in quoted(told.words):
            forms = _forms(value)
            if forms & (texts | names) or any(_written_in(asked, f) for f in forms):
                continue
            piece = _piece(told.words, value)
            if _kept_out(snapshot, spec, value, piece):
                continue
            # One value quoted by two answers is one.
            names |= forms
            found.append(Unheld("value", told.term, piece, value))
    return found


def _kept_out(snapshot: KnowledgeSnapshot, spec: QuerySpec, value: str, piece: str) -> bool:
    """Whether a value a person quotes (`piece`: what they said it in) is one a spec keeps its
    rows from, and says so: a condition of all its rows keeps a column that holds the value to
    others of its values, one of them named in the same words ("'Truck' only, not 'Van'"), and
    its reason, which its answer is read with, names the value too. Left out so, it is applied:
    sent back for it, a reading wrote the condition twice and turned the order it was asked for.
    One its reason does not name may have been missed ("'Truck' and 'Van'"), and is told."""
    from core.query.shown_values import column_labels

    forms, reason, said_so = _forms(value), _flat(spec.reason), _flat(piece)
    if not any(_written_in(reason, f) for f in forms):
        return False
    for c in _of_all_rows([*spec.filters, *(spec.over.filters if spec.over else ())]):
        if c.op not in ("=", "in"):
            continue
        held = next(
            (
                x
                for t in snapshot.tables
                if t.id == c.table
                for x in t.columns
                if x.name == c.column
            ),
            None,
        )
        if held is None:
            continue
        labels = column_labels(snapshot, c.table, c.column)
        values = [c.value] if isinstance(c.value, str) else c.value
        kept = {f for v in values for f in _forms(v) | _forms(labels.get(v, ""))}
        others = {
            f
            for v in (*held.values, *labels)
            if not _forms(v) & kept
            for f in _forms(v) | _forms(labels.get(v, ""))
        }
        if forms & (others - kept) and any(_written_in(said_so, f) for f in kept):
            return True
    return False


def _of_all_rows(conditions: Sequence[Condition | ConditionTree]) -> Iterator[Condition]:
    """The conditions on a column that every row has to meet."""
    for c in conditions:
        if isinstance(c, Condition):
            yield c
        else:
            yield from _of_all_rows(c.all_of)


def _labels(spec: QuerySpec) -> list[str]:
    """The labels a spec writes on its rows or groups (dim.labels, measure.labels, an inner
    query's too), in order, each once."""
    inner = spec.over
    found: list[str] = []
    for kept in (
        *spec.dimensions,
        *spec.measures,
        *(inner.dimensions if inner else ()),
        *(inner.measures if inner else ()),
    ):
        if kept.labels is not None:
            found += [b.label for b in kept.labels.branches]
            found += [kept.labels.otherwise] if kept.labels.otherwise else []
    return list(dict.fromkeys(found))


def _texts(value: Any) -> Iterator[str]:
    """Each text of a spec's (a metric's) fields as dumped, at any depth: a period's quote
    of the question aside (_QUOTES)."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from _texts(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            if key not in _QUOTES:
                yield from _texts(item)


def _written_in(text: str, words: str) -> bool:
    """Whether `text` writes `words` (both _flat) whole: never as a part of a longer word."""
    return re.search(rf"(?<!\w){re.escape(words)}(?!\w)", text) is not None
