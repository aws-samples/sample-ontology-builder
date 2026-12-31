"""The base of a logarithm a document's formula does not write, said in the answer (2026-12-08
audit, FORMULA-LOSS candidate 3): told "ARS = ... \\log(wordlen) ...", a writer picks a base the
document never named (the natural log, where the data's own SQL had the common one), and the
answer said nothing of it. Which base is right is not the code's to decide; that the answer
was computed with one the document leaves open is, so a person can read it.

A formula's log is unwritten in its base when it is `\\log` with no subscript, or a bare
`log(` (`\\ln`, `\\lg`, `\\log_{10}`, `\\log_2` name theirs). The bases its SQL computed with
are read from the SQL's functions (sqlglot: LN, LOG10, LOG2, LOG(b, x)), not from its text.

A calculation read of a document's words (core.query.document_calculation) is held to the
bases they write, too: `written_bases` of the words, `computed_bases` of what was read."""

import re
import unicodedata
from collections.abc import Sequence

import sqlglot
from sqlglot import exp

from core.query.notes import Note, note
from core.query.plan.expression import exact
from core.query.plan.held import _walk
from core.query.spec import Expression
from core.query.told_parts import Told
from core.sqltree import UNREAD

# `\log` with no base written after it, or `log(` written as a plain function.
_UNBASED = re.compile(r"\\log(?![A-Za-z])(?!\s*_)|(?<![\\\w])log\s*\(")
# The base of the natural log, as said.
E = "e"
# A logarithm written with its base: `\ln` and ln, `\lg`, `\log_{10}` and log10, LOG(10, x).
_BASED = re.compile(
    r"(?<![A-Za-z])(?:(?P<e>ln)|(?P<ten>lg))(?![A-Za-z])"
    r"|(?<![A-Za-z])log(?:\s*_\s*\{?\s*)?(?P<base>\d+(?:\.\d+)?|e(?![A-Za-z]))"
    r"|(?<![A-Za-z])log\s*\(\s*(?P<first>\d+(?:\.\d+)?)\s*,",
    re.I,
)
# The base of each logarithm a number of the row is put through (spec.RowFunction).
_BASES = {"ln": E, "log10": "10", "log2": "2"}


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
    except UNREAD:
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


def written_bases(words: str) -> set[str]:
    """The bases `words` write a logarithm with: "e" of ln, the number of log10 or log_{2}."""
    found = set()
    for m in _BASED.finditer(unicodedata.normalize("NFKC", words or "")):
        base = m["base"] or m["first"]
        found.add(E if m["e"] or base in (E, "E") else "10" if m["ten"] else base)
    return found


def computed_bases(*parts: object) -> set[str]:
    """The bases of the logarithms `parts` (a spec's structures) are made of. One divided by
    another of the same base is of none of its own: of a number's, it is the logarithm to
    that number."""
    nodes = [n for p in parts for _, n in _walk(p) if isinstance(n, Expression)]
    of_none: set[int] = set()
    found: set[str] = set()
    for n in nodes:
        above, below = (x.applied if x is not None else None for x in (n.left, n.right))
        if n.op != "/" or above is None or below is None or above.name != below.name:
            continue
        if above.name in _BASES:
            of_none |= {id(n.left), id(n.right)}
            found |= {f"{exact(below.of.number):f}"} if below.of.number is not None else set()
    named = (n.applied.name for n in nodes if n.applied is not None and id(n) not in of_none)
    return found | {_BASES[name] for name in named if name in _BASES}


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
