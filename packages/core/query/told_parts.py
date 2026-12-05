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
  column's own, no value to compare with;
- every value it writes between quote marks (a label to put on rows, a value to keep rows
  by) is written by the SQL as it is told: a text literal of it, or an output or a column
  of that name (BIRD-Interact s2g: a told label written shorter, its last words alone);
- every column a document's definition names (its formula's or its structure's columns)
  is read by the SQL;
- every part the writer says it applied (ToldPart, quoted from the definition) holds its
  values, its output column and its columns in the SQL.

The SQL writer is sent back once, told exactly what is missing (direct.answer_directly;
the QuerySpec path, for a person's numbers the spec holds nowhere: answer._by_spec; the
SPARQL writer, for what the SQL Ontop made of it lacks: application/questions/paths.py). What
is still missing, and every part the writer said it did not apply and why, is said in the
answer's notes (said), never left out in silence.
"""

import json
import re
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Literal

import sqlglot
from pydantic import BaseModel, Field
from sqlglot import exp

from core.knowledge.model import KnowledgeSnapshot
from core.query.notes import Note, note
from core.query.spec import QuerySpec

# A number as a definition or a SQL writes it: digits, a decimal part, thousands grouped by
# commas ("1,000"), never part of a word or a name (t0, m2, x2). Its sign is not read: a
# SQL's -5 is a negation of the literal 5.
_NUMBER = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{3})+(?!\d)|\d+)(?:\.(\d+))?(?!\w)")
# Where one part of a definition ends: a sentence's end followed by space, a line.
_PIECE = re.compile(r"(?<=[.;!?。])\s+|\n+")
# A value a definition writes between quote marks, on one line: straight quotes opening
# and closing apart from a word (an apostrophe inside one, "customer's", opens none),
# typographic (U+201C/D, U+2018/9) and CJK quote pairs.
_QUOTED = re.compile(
    r"(?<!\w)'([^'\n]+?)'(?!\w)"
    r'|(?<!\w)"([^"\n]+?)"(?!\w)'
    "|\u201c([^\u201d\n]+)\u201d|\u2018([^\u2019\n]+)\u2019"
    r"|「([^」\n]+)」|『([^』\n]+)』"
)
# A string literal of a SQL that does not parse, read by its quote marks.
_SQL_TEXT = re.compile(r"'((?:[^']|'')*)'")
# A LIKE pattern's wildcard around the value it matches.
_WILDCARDS = "%"
# A person's own reply kept beside the reading of it (terms.with_words).
_OPEN, _CLOSE = "«", "»"
_SHOWN = 160
# A run of digits in a column's name (tempvar24h, q3_sales): what the name writes of a
# number, its letters around it no part of it.
_NAME_DIGITS = re.compile(r"\d+")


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
    """A definition in hand: its word, its words as given, the catalog columns it names."""

    term: str
    words: str
    columns: tuple[str, ...] = ()

    def payload(self) -> dict[str, str]:
        return {"term": self.term, "definition": self.words}


@dataclass(frozen=True)
class Unheld:
    """What a definition says that the SQL does not hold: a `number` it writes, a `value`
    it writes between quote marks, a `column` it names, a `part` said applied whose
    `missing` values, output or columns the SQL lacks, a part `declined` (said not
    applied, `why`), or a document's `formula` read as the `missing` like-named column in
    place of its own columns (`why`: those columns, query/like_named.py)."""

    kind: Literal["number", "value", "column", "part", "declined", "formula"]
    term: str
    words: str
    missing: str = ""
    why: str = ""

    def note(self) -> Note:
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
        if self.kind == "formula":
            return (
                f"질문이 말한 '{self.term}'은(는) 문서가 식으로 정의한 수치입니다: "
                f"'{self.words}'. SQL은 그 식의 컬럼({self.why}) 대신 이름이 비슷한 컬럼 "
                f"{self.missing}을(를) 읽었습니다. 정의대로 계산하세요"
            )
        return f"'{self.term}'의 '{self.words}': 적용했다고 했지만 {self.missing}이(가) 없음"


_answered: ContextVar[tuple[tuple[str, str], ...]] = ContextVar("told_answered", default=())


@contextmanager
def told_with(answered: Sequence[Mapping[str, str]] | None) -> Iterator[None]:
    """The person's answers to what this question asked back ({term, meaning}: the terms
    they became, query/terms), in hand on every path while it is answered."""
    token = _answered.set(
        tuple((str(a.get("term", "")), str(a.get("meaning", ""))) for a in answered or ())
    )
    try:
        yield
    finally:
        _answered.reset(token)


def beside(meaning: str, said: str) -> str:
    """A reading of a person's reply with their own words kept beside it (terms.with_words)."""
    return f"{meaning}\n{_OPEN}{said}{_CLOSE}" if meaning else said


def reply_of(meaning: str) -> str:
    """The person's own words a term's meaning holds beside its reading (beside), else the
    meaning: what they said, never the model's reading of it."""
    head, opened, rest = meaning.rpartition(f"\n{_OPEN}")
    if opened and head and rest.endswith(_CLOSE):
        return rest[: -len(_CLOSE)].strip()
    return meaning.strip()


def in_hand(snapshot: KnowledgeSnapshot, *, documents: bool = True) -> list[Told]:
    """The definitions this question is answered with: the person's answers (told_with),
    then (`documents`) the documents' definitions read in as its terms (definition_choice.
    document_terms: added by the document, of this question only), each in the document's
    own words. One said twice is one."""
    found: dict[str, Told] = {}
    for term, meaning in _answered.get():
        # Its columns are the writer's to list (ToldPart.columns): a reading's refers may
        # hold a column the person named only to say it is not the one meant.
        if words := reply_of(meaning):
            found.setdefault(_flat(words), Told(term, words))
    if documents:
        definitions = getattr(snapshot, "_document_definitions", None) or []
        for t in snapshot.terms:
            if t.added_by != "document" or not t.source.startswith("document:"):
                continue
            own = t.source.removeprefix("document:")
            words = next(
                (d.meaning for d in definitions if d.document_id == own and d.word == t.term),
                "",
            )
            if words.strip():
                columns = tuple(r.column for r in t.refers if r.column)
                found.setdefault(_flat(words), Told(t.term, words.strip(), columns))
    return list(found.values())


def _flat(text: str) -> str:
    return " ".join(text.casefold().split())


def _value(match: re.Match[str]) -> float:
    whole, part = match.group(1).replace(",", ""), match.group(2)
    return float(f"{whole}.{part}" if part else whole)


def numbers(text: str) -> list[float]:
    """The numbers `text` writes, in order, each once."""
    return list(dict.fromkeys(_value(m) for m in _NUMBER.finditer(text)))


@dataclass(frozen=True)
class _Read:
    """What a SQL holds: its literals' numbers and texts, the columns it reads, its
    outputs, the tables it reads (their names)."""

    numbers: frozenset[float]
    texts: frozenset[str]
    columns: frozenset[str]
    outputs: frozenset[str]
    tables: frozenset[str] = frozenset()


def _read(sql: str) -> _Read:
    try:
        tree = sqlglot.parse_one(sql, dialect="trino")
    except sqlglot.errors.ParseError:
        texts = frozenset(t.replace("''", "'") for t in _SQL_TEXT.findall(sql))
        return _Read(frozenset(numbers(sql)), texts, frozenset(), frozenset())
    found: set[float] = set()
    texts: set[str] = set()
    for literal in tree.find_all(exp.Literal):
        said = str(literal.this)
        if literal.is_string:
            texts.add(said)
        found.update(numbers(said))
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
    )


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
    """Whether the SQL writes `value` as it is told (its case and spacing aside): a text
    literal of it (a LIKE pattern of it too), an output named so, or a column (a JSON
    field) of that name it reads."""
    told = _flat(value)
    return (
        any(_flat(t.strip(_WILDCARDS)) == told for t in read.texts)
        or told in read.outputs
        or told in read.columns
    )


def _column_read(read: _Read, column: str) -> bool:
    """Whether the SQL reads `column` (database.table.column or its name): as a column, or
    as a JSON field read by its path (_read)."""
    return column.rsplit(".", 1)[-1].casefold() in read.columns


def _piece(text: str, number: float | str) -> str:
    """The part of `text` (a sentence, a line) its first `number` (or quoted value) is
    written in."""
    for piece in _PIECE.split(text):
        if number in (numbers(piece) if isinstance(number, float) else quoted(piece)):
            piece = " ".join(piece.split())
            return piece if len(piece) <= _SHOWN else piece[: _SHOWN - 1] + "…"
    return ""


def unheld(
    definitions: Sequence[Told],
    parts: Sequence[ToldPart],
    sql: str,
    snapshot: KnowledgeSnapshot | None = None,
) -> list[Unheld]:
    """What each definition in hand says that `sql` does not hold (module docstring), the
    writer's `parts` read against it: a part whose quote is no definition's words is none
    of theirs, and is not read. `snapshot`: the catalog whose columns' names and
    descriptions hold their own numbers (_named_numbers)."""
    if not definitions or not sql.strip():
        return []
    read = _read(sql)
    of_columns = _named_numbers(snapshot, read)
    found: list[Unheld] = []
    taken: set[int] = set()
    # A definition's word quoted (its own, another's in hand) names it, no value.
    words = {_flat(t.term) for t in definitions}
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
        for _, part in own:
            covered.update(numbers(part.quote))
            said.update(_flat(v) for v in quoted(part.quote))
            if not part.applied:
                declined |= {c.rsplit(".", 1)[-1].casefold() for c in part.columns}
                found.append(Unheld("declined", told.term, part.quote, why=part.why_not.strip()))
                continue
            values = part.values or [str(n) for n in numbers(part.quote)] + quoted(part.quote)
            missing = [v for v in values if not _holds(read, v) and not _writes(read, v)]
            if part.output and part.output.casefold() not in read.outputs:
                missing.append(part.output)
            missing += [c for c in part.columns if not _column_read(read, c)]
            if missing:
                found.append(Unheld("part", told.term, part.quote, ", ".join(missing)))
        # A number of the word itself ("Top 10 customers") is its name, no condition; so
        # is one of a column the SQL reads (_named_numbers).
        named = set(numbers(told.term)) | of_columns
        for n in numbers(told.words):
            if n not in covered and n not in named and n not in read.numbers:
                shown = f"{n:g}"
                found.append(Unheld("number", told.term, _piece(told.words, n), shown))
        # A value it writes between quote marks (a label to put on rows, a value to keep
        # rows by) is written by the SQL as it is told, never another of its own.
        for value in quoted(told.words):
            if _flat(value) in said or _flat(value) in words or _writes(read, value):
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


def repair(missing: Sequence[Unheld]) -> str:
    """What the writer is told when its SQL left out parts of a definition in hand."""
    return (
        TOLD_UNHELD
        + "받은 정의(told)의 다음 부분이 SQL에 없습니다:\n"
        + _missing(missing)
        + "\n각 부분을 정의대로 SQL에 적용하고 told_parts에 적으세요. 이 카탈로그로 정말 적용할 "
        "수 없는 부분이면 applied=false와 why_not에 그 이유를 적으세요."
    )


def sparql_repair(missing: Sequence[Unheld]) -> str:
    """What the SPARQL writer is told when the SQL Ontop made of its SPARQL left out parts
    of a definition in hand (application/questions/paths.py)."""
    return (
        TOLD_UNHELD
        + "받은 정의(told)의 다음 부분이 SPARQL(Ontop이 만든 SQL)에 없습니다:\n"
        + _missing(missing)
        + "\n각 부분을 정의대로 SPARQL에 적용하세요. 이 매핑으로 정말 적용할 수 없는 부분이면 "
        "answerable=false와 reason에 그 이유를 적으세요."
    )


def sql_unheld(snapshot: KnowledgeSnapshot, sql: str) -> list[Unheld]:
    """What the definitions in hand say that a SQL no writer listed parts for (Ontop's,
    the QuerySpec's) does not hold (unheld)."""
    return [u for u in unheld(in_hand(snapshot), (), sql, snapshot) if u.kind != "declined"]


def spec_repair(missing: Sequence[Unheld]) -> str:
    """What the spec writer is told when its spec holds a number of the person's answer
    nowhere (spec_unheld)."""
    return (
        "사람이 되물음에 답한 정의의 다음 숫자가 스펙 어디에도 없습니다:\n"
        + _missing(missing)
        + "\n각 조건을 그 값 그대로 filters, rows_in, 측정의 filters·window 등 알맞은 곳에 "
        "적으세요. 이 스펙으로 정말 적을 수 없는 조건이면 answerable=false로 그 이유를 적으세요."
    )


def said(snapshot: KnowledgeSnapshot, sql: str, parts: Sequence[ToldPart] = ()) -> list[Note]:
    """What an answer says of the definitions in hand its SQL does not hold (unheld)."""
    return [u.note() for u in unheld(in_hand(snapshot), parts, sql, snapshot)]


# Its words, and what it records the question asks to show (in the question's words).
_FREE_TEXT = {"reason", "said", "chat", "unsupported", "assumed_terms", "stated", "outputs"}


def spec_unheld(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[Unheld]:
    """The numbers of the person's answers in hand (in_hand, no document's: the code
    applies those a spec names, by their structure) that an answerable spec holds nowhere:
    in none of its fields but its free words, nor in a metric it names (which holds its own
    conditions)."""
    if not spec.answerable:
        return []
    definitions = in_hand(snapshot, documents=False)
    if not definitions:
        return []
    written: dict[str, Any] = spec.model_dump(mode="json", exclude=_FREE_TEXT)
    # A measure's places in the list of stated numbers are no numbers of its own.
    for measure in [*written["measures"], *((written["over"] or {}).get("measures") or [])]:
        measure.pop("stated", None)
    named = {
        m.metric for m in (*spec.measures, *(spec.over.measures if spec.over else ())) if m.metric
    }
    metrics = [m.model_dump(mode="json") for m in snapshot.metrics if m.id in named]
    held = set(numbers(json.dumps([written, metrics], ensure_ascii=False)))
    return [
        Unheld("number", told.term, _piece(told.words, n), f"{n:g}")
        for told in definitions
        for n in numbers(told.words)
        if n not in held and n not in numbers(told.term)
    ]
