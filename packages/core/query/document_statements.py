"""What a document's statement the writer was given (KnowledgeSnapshot._document_rules) says of
a column: a value its rows are kept by, or the number a word of the question is cut off at.

A page of rules has every common word and small number somewhere. "An inspection is passed to
the next shift within 3 days" says neither check_status = 'Passed' nor a cut-off of 3: read as
given wherever it stood, a condition no one asked for passed on such a sentence (an independent
review, 2026-12-24). Read as given nowhere, the codes a document lists were sent back of 10 of
36 answers written as it says. So a statement says a value of a column where it is about that
column, by what it writes:

- the value and the column's name ("those of status A are left out");
- the value and another of the column's, each as a code is written: the list of its codes
  ("G (wrong goods), Q (wrong count)");
- the value alone, set apart as a code is ("a slip marked X (void)"), or as no word is written
  ("PAID", "LIC-0002");
- what the value is called (its label, its code list's name of it) and the column's name.

What any sentence may hold by chance is a value only in one its document was read to decide
something by (Statement.decides): a definition, or a rule read to bear on a figure
(documents/bearings). There these say one too: its table's name or the word its own ends in
beside a value that is a word ("Cancelled orders are not counted", never "Stores are open on
weekdays"), two such values ("open and closed"), what the value is called alone, and the name
of a flag, whose two values no text writes ("test specimens are left out" of qc_yn = 'N', never
"the fire alarm test is on Monday"): the whole of it, or the words its own name and what it is
called share, for the rest says that it is a flag ("flows declared void" of void_yn, the "Void
flag").

A number cuts a word of the question off where its statement is of that word (what it defines
or bears on), or, in one that decides something, says it or names a column the condition reads
("a large store is one of 100 or more", never "large stores are inspected every 100 days").
Which way a rule points (kept, or left out) is the writer's to read, and no check's.
"""

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from core.documents.evidence import of_question, prepared
from core.documents.given_rules import DEFINES
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge


def folded(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


# Scripts that write no space between a word and what attaches to it (Hangul particles,
# kana, ideographs): a word ending in one is whole where the next letters begin.
UNSPACED = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af\uf900-\ufaff]")


def written(value: str) -> re.Pattern[str] | None:
    """Where a folded text writes the value, as a whole (not inside a longer word: 'Y' is not
    said by 'Yes'); an edge in a script written without spaces needs no boundary ('통과' is said
    by '통과한'). None for an empty one."""
    wanted = folded(value).strip()
    if not wanted:
        return None
    # A letter of those scripts beside it is what attaches to it ('LIC-0002의'): only a
    # letter of a spaced script continues a word ('Low' is not said by 'Lower').
    spaced = r"[^\W" + UNSPACED.pattern[1:-1] + "]"
    before = "" if UNSPACED.match(wanted[0]) else rf"(?<!{spaced})"
    after = "" if UNSPACED.match(wanted[-1]) else rf"(?!{spaced})"
    return re.compile(before + re.escape(wanted) + after)


def said(value: str, texts: Iterable[str]) -> bool:
    """Whether the value is written in one of the texts (written)."""
    pattern = written(value)
    return pattern is None or any(pattern.search(folded(t)) for t in texts)


def said_any(names: Iterable[str], text: str) -> bool:
    return any(name.strip() and said(name, [text]) for name in names)


@dataclass(frozen=True)
class Statement:
    """A document's statement as its writer was given it (core.documents.given_rules)."""

    says: str
    # What it is given as being of: what it defines or is about, and what it bears on.
    of: str = ""
    # Known to be of the question's tables, or what the question comes to (evidence.of_question).
    here: bool = True
    # Read to decide something: it defines a word, or bears on what one is computed by.
    decides: bool = True
    # What it says in the project's other languages, as they were prepared.
    prepared: str = ""

    @property
    def whole(self) -> str:
        return f"{self.of}\n{self.says}"


def statements(snapshot: KnowledgeSnapshot) -> tuple[Statement, ...]:
    """The documents' statements the writer of a question on `snapshot` was given."""
    return tuple(
        Statement(
            rule["says"],
            "\n".join(of for key in ("about", "bears_on") if (of := rule.get(key))),
            of_question(rule),
            rule.get("kind") in DEFINES or bool(rule.get("bears_on")),
            prepared(rule),
        )
        for rule in snapshot._document_rules
    )


# What sets a code apart from the words around it: a quote, a bracket, "=" or ":".
_OPENS, _CLOSES = "\"'(\\[=:\u201c\u2018\u300c\u300e", "\"')\\]=:\u201d\u2019\u300d\u300f"
# What a code is followed by where the statement says what it means: "3 (cancelled)", "3 = ...".
_MEANS = re.compile(r"\s*(?:[=:]\s*|\(\s*)[^\W\d_]")
# Where a sentence begins.
_BEGINS = re.compile(r"(?:^|[.!?\u3002\n])\s*$")
# A code as one is written: a letter or two, or a word no text writes as its own.
_CODE = re.compile(r"(?<![A-Za-z0-9_-])[A-Za-z0-9][A-Za-z0-9_-]*(?![A-Za-z0-9_])")


def _plain(value: str) -> str:
    return unicodedata.normalize("NFKC", value).strip()


def _short(value: str) -> bool:
    """A code of one or two letters, or a number of up to three digits: every page has it."""
    return len(value) <= (3 if value.isdecimal() else 2) and value.isascii()


def _own_look(value: str) -> bool:
    """Whether it is written as no word of a text is: a digit or a "_" in it, or three
    capitals and more ("PAID", "LIC-0002")."""
    return any(c.isdigit() or c == "_" for c in value) or (len(value) > 2 and value.isupper())


def _found(value: str, text: str) -> Iterable[tuple[str, str]]:
    """What is before and after each place `text` writes the value in its own case."""
    for at in re.finditer(rf"(?<![A-Za-z0-9_]){re.escape(value)}(?![A-Za-z0-9_])", text):
        yield text[: at.start()], text[at.end() :]


def _set_apart(value: str, text: str) -> bool:
    return any(
        (re.search(rf"[{_OPENS}]\s*$", before) and re.match(rf"\s*[{_CLOSES}]", after))
        or _MEANS.match(after)
        for before, after in _found(value, text)
    )


def writes(value: str, statement: str) -> bool:
    """Whether a statement writes the value as the data holds it. A code of one or two letters
    is written in its own case and never as the word a sentence begins with ('A' by "A
    (settled)", never by "A missing day counts"); a short number only where it is set apart as
    a code is ("3 (cancelled)", "'3'", never "3 working days"). Any other value is said as the
    question says one (said)."""
    wanted, text = _plain(value), _plain(statement)
    if not _short(wanted):
        return said(value, [statement])
    if wanted.isdecimal():
        return _set_apart(wanted, text)
    return any(
        not (_BEGINS.search(before) and re.match(r"\s+[^\W\d_]", after))
        for before, after in _found(wanted, text)
    )


def _alone(value: str, text: str) -> bool:
    """Whether the value is the only code the statement sets apart."""
    codes = {c for c in _CODE.findall(text) if _short(c) or _own_look(c)}
    return {c for c in codes if _set_apart(c, text)} == {value}


def _names(item: ColumnKnowledge | TableKnowledge) -> list[str]:
    """What a column or a table is called: its label and synonyms, in each language of its
    knowledge, without what a bracket adds, and its own name as words."""
    names = [item.label, *(item.synonyms if isinstance(item, ColumnKnowledge) else ())]
    names += [w for form in item.i18n.values() for w in (form.label, *form.synonyms)]
    names = [re.sub(r"\s*[(\[].*$", "", _plain(name)) for name in names]
    names.append(" ".join(re.findall(r"[^\W_]+", item.name)))
    return [name for name in dict.fromkeys(names) if len(name) > 1]


def _called(names: Sequence[str], statement: Statement) -> bool:
    """Whether the statement, or what it is given as being of, says one of the names."""
    from core.query.told_parts import spoken

    return any(said(n, [statement.whole]) or spoken(n, [statement.whole]) for n in names)


def names_column(statement: Statement, column: ColumnKnowledge) -> bool:
    """Whether the statement says the column, by any name it is called or as its source writes
    it."""
    return said(column.name, [statement.says]) or _called(_names(column), statement)


def _heads(names: Sequence[str]) -> list[str]:
    """The word each name of several ends in: what the column is ("status" of "check
    status")."""
    last = [words[-1] for name in names if len(words := name.split()) > 1]
    return [word for word in dict.fromkeys(last) if len(word) > 1]


def _marks(column: ColumnKnowledge) -> list[str]:
    """What a flag marks its rows as: the words its own name shares with each thing it is
    called, as that says them ("void" of void_yn, the "Void flag")."""
    own = set(re.findall(r"[^\W_]+", folded(column.name)))
    found = [" ".join(w for w in folded(name).split() if w in own) for name in _names(column)]
    return [mark for mark in dict.fromkeys(found) if mark and not _short(mark)]


def _known(column: ColumnKnowledge) -> set[str]:
    return {*column.values, *column.value_labels}


def _flag(column: ColumnKnowledge) -> bool:
    """A column of two values no text writes: Y and N, 1 and 0, true and false."""
    known = _known(column)
    of_two = 0 < len(known) <= 2 and all(_short(_plain(v)) for v in known)
    return of_two or column.type.lower().startswith("boolean") or known == {"true", "false"}


def gives_value(
    given: Statement,
    column: ColumnKnowledge,
    value: str,
    called: Sequence[str] = (),
    table: TableKnowledge | None = None,
) -> bool:
    """Whether the statement says this value of this column (module docstring); `called`, what
    the value goes by (its label, its code list's name of it)."""
    names, text, wanted = _names(column), _plain(given.says), _plain(value)
    named = _called(names, given)
    if said_any(called, given.says) and (named or (given.here and given.decides)):
        return True
    marked = named or (given.here and said_any(_marks(column), given.whole))
    if _flag(column) and given.decides and marked:
        return True
    if not writes(value, given.says):
        return False
    known, own = _known(column), _own_look(wanted)
    listed = any(writes(other, given.says) for other in known if _plain(other) != wanted)
    if listed and (named or own or _short(wanted) or given.decides):
        return True
    if _short(wanted):
        return named or (_alone(wanted, text) if known else _set_apart(wanted, text))
    if (own and any(_found(wanted, text))) or _set_apart(wanted, text):
        return True
    of = [*_heads(names), *(_names(table) if table else ())]
    return named or (given.decides and _called(of, given))


def gives_number(
    given: Statement, number: float, words: str, columns: Iterable[ColumnKnowledge]
) -> bool:
    """Whether the statement writes `number` of what the question's `words` mean, or of one of
    the `columns` its condition reads (module docstring)."""
    from core.query.told_parts import _asks_for, numbers, spoken

    if number not in numbers(given.says):
        return False
    of = [name for name in re.split(r"[\n;/]", given.of) if name.strip()]
    if any(_asks_for(name, words) for name in of):
        return True
    return given.decides and (
        spoken(words, [given.whole]) or any(_called(_names(column), given) for column in columns)
    )
