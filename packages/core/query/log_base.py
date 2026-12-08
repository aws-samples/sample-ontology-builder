"""The base of a logarithm a document's formula does not write, said in the answer (2026-12-08
audit, FORMULA-LOSS candidate 3): told "ARS = ... \\log(wordlen) ...", a writer picks a base the
document never named (the natural log, where the data's own SQL had the common one), and the
answer said nothing of it. Which base is right is not the code's to decide; that the answer
was computed with one the document leaves open is, so a person can read it.

A formula's log is unwritten in its base when it is `\\log` with no subscript, or a bare
`log(` (`\\ln`, `\\lg`, `\\log_{10}`, `\\log_2` name theirs). The bases its SQL computed with
are read from the SQL's functions (sqlglot: LN, LOG10, LOG2, LOG(b, x)), not from its text."""

import re
from collections.abc import Sequence

import sqlglot
from sqlglot import exp

from core.query.notes import Note, note
from core.query.told_parts import Told

# `\log` with no base written after it, or `log(` written as a plain function.
_UNBASED = re.compile(r"\\log(?![A-Za-z])(?!\s*_)|(?<![\\\w])log\s*\(")
# The base of the natural log, as said.
E = "e"


def unbased_log(formula: str) -> bool:
    """`formula` writes a logarithm whose base it does not write."""
    return bool(_UNBASED.search(formula or ""))


def sql_bases(sql: str) -> list[str]:
    """The bases of the logarithms `sql` computes, in order of first use: "e" for LN, the
    number written for LOG10, LOG2 and LOG(b, x). A LOG of one argument is not said: its
    base is the engine's (Trino has none, DuckDB's is 10), and a base guessed is the
    silence this module ends."""
    try:
        tree = sqlglot.parse_one(sql, dialect="trino")
    except sqlglot.errors.ParseError:
        return []
    found: list[str] = []
    for f in tree.find_all(exp.Ln, exp.Log):
        if isinstance(f, exp.Ln):
            base = E
        elif f.args.get("expression") is None:
            continue
        else:
            b = f.this
            base = b.name if isinstance(b, exp.Literal) else b.sql(dialect="trino")
        if base not in found:
            found.append(base)
    return found


def base_notes(told: Sequence[Told], sql: str) -> list[Note]:
    """What an answer says of a log its definition in hand leaves without a base: one note
    per base its SQL computed with, none when no definition in hand writes such a log or
    the SQL computes none."""
    if not any(unbased_log(d.formula) for d in told):
        return []
    return [
        note("answer.log_base_e") if base == E else note("answer.log_base", base=base)
        for base in sql_bases(sql)
    ]
