"""What makes a metric's meaning wrong though its SQL runs: checked on the interpretation.

- A rate mixing operations: its numerator and denominator name the outcome values of more
  than one operation of a column (as the model read them: interpret.Outcomes), one
  operation's success over another's failure.
- A condition left out: a metric made computable by dropping a condition its meaning
  needs (two columns compared, a date difference) is no figure. The model says so in
  `unexpressed_conditions`: only that field is read, not the words of its unknowns (an
  assumption "KST로 가정했다" said beside "표현되지 않아" is no condition dropped).
- A use forbidden: the model quotes (Metric.forbidden_by) the sentence of a description
  of a column the metric reads, or of the metric's unknowns, saying the metric's use is
  not allowed; the quote is held to those texts (quoted). Not its own description: what
  a metric says it leaves out ("refund rows are not for revenue") is its definition.

- A ratio counting apart: a count of one key over a count of another (counted_apart).

Each is a problem of the metric (interpret.check): published invalid, never valid.
"""

import unicodedata
from collections.abc import Callable, Iterable, Sequence
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from core.analysis.interpret import Outcomes


def _spaced(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text or "").split())


def quoted(quote: str, texts: Iterable[str]) -> str | None:
    """The first of `texts` holding `quote` (spaces and width as NFKC reads them), if one
    does: a forbidden use the model quoted is one only where its words are written."""
    wanted = _spaced(quote)
    if not wanted:
        return None
    return next((t for t in texts if wanted in _spaced(t)), None)


def mixed_operations(filtered: Iterable[str], found: Sequence[Outcomes]) -> list[str]:
    """The operations (names) the outcome values in `filtered` are of, when more than one:
    one figure counting the outcomes of different operations. A value of no operation
    says none: it makes no mix."""
    filtered = list(filtered)
    of = {v: i for i, o in enumerate(found) for v in [*o.success, *o.failure]}
    named = [found[i].operation or "?" for i in sorted({of[v] for v in filtered if v in of})]
    return named if len(named) > 1 else []


_COUNTS = frozenset({"count", "count_distinct"})


def counted_apart(
    numerator: tuple[str, str | None],
    denominator: tuple[str, str | None],
    grain: list[str],
    same_entity: Callable[[str, str], bool],
    numerator_filters: Sequence[Any] = (),
    denominator_filters: Sequence[Any] = (),
) -> tuple[str, str] | None:
    """What a share of two counts counts on each side, when not the same thing: some of
    the devices by `id` over all of them by a second identifier is no share of either.
    Each side is (aggregation, column), with its conditions. Only a share
    is read so: the numerator's rows some of the denominator's (its conditions those
    narrowed). A figure per entity (rows, or one key's count, over another key's count:
    roles per user, users per customer) counts two things by design, and is none (151
    of 153 so flagged on one project were these). A row count is the count of the
    table's key when that key is one column; two keys of one entity (`same_entity`) count
    it alike. None: not a share, they count the same, or one is not a count."""
    if not _narrows(numerator_filters, denominator_filters):
        return None
    (n_agg, n_col), (d_agg, d_col) = numerator, denominator
    if n_agg not in _COUNTS or d_agg not in _COUNTS:
        return None

    def key(aggregation: str, column: str | None) -> str:
        if aggregation == "count" or column is None:
            return grain[0] if len(grain) == 1 else "*"
        return column

    a, b = key(n_agg, n_col), key(d_agg, d_col)
    if a == b or ("*" not in (a, b) and same_entity(a, b)):
        return None
    return a, b


# One condition however it is spelled: an equality is a list of one value (as
# interpret.condition_key, which imports this module).
_AS_LIST = {"=": "in", "!=": "not in"}


def _condition(f: Any) -> tuple[str, str, tuple[str, ...] | frozenset[str]]:
    """`state = 'active'` and `state IN ('active')` alike: a list's values as a set, any
    other operator's (between's bounds) in their order."""
    said = [str(v) for v in (f.value if isinstance(f.value, list) else [f.value])]
    op = _AS_LIST.get(f.op, f.op)
    return (f.column, op, frozenset(said) if op in ("in", "not in") else tuple(said))


def _narrows(numerator: Sequence[Any], denominator: Sequence[Any]) -> bool:
    """Whether the numerator's conditions are the denominator's narrowed, and not the
    same: each of the denominator's held (an equality or a list as one of its own values
    or fewer), at least one more or narrower. Compared as conditions, not as spelled:
    `= 'active'` on one side and `IN ('active')` on the other is one population."""
    said = {_condition(g) for g in numerator}
    for wanted in map(_condition, denominator):
        column, op, values = wanted
        if op == "in":
            same = [v for c, o, v in said if c == column and o == "in"]
            if not same or not all(v <= values for v in same):
                return False
        elif wanted not in said:
            return False
    return said != {_condition(f) for f in denominator}
