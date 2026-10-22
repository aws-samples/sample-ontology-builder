"""What makes a metric's meaning wrong though its SQL runs: checked on the interpretation.

- A rate mixing operations: its numerator and denominator name the outcome values of more
  than one operation of a column (outcomes.operations), one operation's success over
  another's failure.
- A condition left out: a metric made computable by dropping a condition its meaning
  needs (two columns compared, a date difference) is no figure. The model says so in
  `unexpressed_conditions`: only that field is read, not the words of its unknowns (an
  assumption "KST로 가정했다" said beside "표현되지 않아" is no condition dropped).
- A use forbidden: a description of a column the metric reads, or the metric's unknowns,
  saying it must not be used for something (FORBIDDING, ko/en/ja) the metric is about (a
  whole word of the forbidden use among its name's, label's or synonyms'; any metric,
  when the warning names no use). Not its own description: what a metric says it leaves
  out ("refund rows are not for revenue") is its definition, not a warning on it.

- A ratio counting apart: a count of one key over a count of another (counted_apart).

Each is a problem of the metric (interpret.check): published invalid, never valid. The
phrase lists are small on purpose: a warning they miss is a metric not flagged, as
before; one they read too widely needs a word of the metric's own besides.
"""

import re
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from typing import Any

from core.analysis.outcomes import Operation

# A use forbidden, the words before (Korean, Japanese) or after (English) naming the use.
_USE_BEFORE = r"(?P<before>[^.。\n,;:、]{0,40}?)"
_USE_AFTER = r"(?P<after>[^.。\n,;:]{0,60})"
FORBIDDING = [
    re.compile(p, re.IGNORECASE)
    for p in (
        _USE_BEFORE
        + r"\s*(?:에|에는|에서|로|으로|용도로)?\s*"
        + r"(?:쓰|써|사용하|사용해|사용되|사용돼|이용하|이용해|활용하|활용해)"
        # Not a clause naming what is meant ("매출로 사용하면 안 되는 환불 건은 제외").
        + r"(?:(?:면\s*안|서는\s*안|선\s*안)(?!\s*되는)|지\s*말|지\s*마)",
        _USE_BEFORE + r"\s*(?:에|에는|로|으로)?\s*(?:사용\s*금지|적합하지\s*않|부적합)",
        r"\b(?:do\s+not|don't|must\s+not|should\s+not|shouldn't|never|cannot|can't)\s+"
        r"(?:be\s+)?use[ds]?\s+(?:(?:it|this|this\s+\w+)\s+)?(?:for|to|as|in)\b" + _USE_AFTER,
        r"\bnot\s+(?:to\s+be\s+used\s+|intended\s+|meant\s+|suitable\s+|usable\s+)for\b"
        + _USE_AFTER,
        r"\bnot\s+for\b" + _USE_AFTER,
        _USE_BEFORE
        + r"\s*(?:に|には|として)?\s*"
        + r"(?:使っては|使わない|使えない|使用しては|使用しない|使用禁止"
        + r"|用いては|用いない|利用しては|利用しない)",
    )
]
# Words of a forbidden use that name no particular use.
_GENERIC = {
    *("판단", "여부", "사용", "용도", "계산", "집계", "경우", "기준", "목적", "데이터", "컬럼"),
    *("지표", "값", "이", "그", "것", "이것", "이값", "이컬럼"),
    *("it", "this", "that", "the", "a", "an", "any", "of", "or", "and", "to", "for", "use"),
    *("used", "column", "field", "value", "values", "data", "metric", "metrics", "purpose"),
    *("purposes", "judging", "deciding", "determining", "calculating", "computing"),
    *("count", "counts", "number", "total", "rate", "ratio", "share", "per", "by", "each"),
    *("across", "all", "every"),
    *("判断", "判定", "使用", "用途", "計算", "集計", "列", "値", "データ", "指標"),
}
_PARTICLES = (
    "에서는",
    "에서",
    "에는",
    "으로",
    "로는",
    "에",
    "의",
    "을",
    "를",
    "은",
    "는",
    "이",
    "가",
    "와",
    "과",
)
_LETTERS = re.compile(r"[^\W_]+")
# Japanese particles: its words are written without spaces between them.
_JAPANESE_PARTICLES = re.compile(r"[のにはをがでとへもや]+")
_KANA_KANJI = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")


def _words(text: str) -> set[str]:
    """`text`'s words, casefolded, Korean particles off, words naming no use left out."""
    spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", unicodedata.normalize("NFKC", text))
    words = set()
    found = []
    for word in _LETTERS.findall(spaced.casefold()):
        found += _JAPANESE_PARTICLES.split(word) if _KANA_KANJI.search(word) else [word]
    for word in found:
        for particle in _PARTICLES:
            if not word.isascii() and word.endswith(particle) and len(word) > len(particle) + 1:
                word = word[: -len(particle)]
                break
        if word not in _GENERIC and len(word) > 1:
            words.add(word)
    return words


def forbidden_uses(text: str) -> list[str]:
    """The uses `text` says it must not be put to ("" when it names none)."""
    uses = []
    for pattern in FORBIDDING:
        for found in pattern.finditer(text or ""):
            said = found.groupdict()
            uses.append(" ".join(sorted(_words(said.get("before") or said.get("after") or ""))))
    return uses


def _about(use: str, metric_words: set[str]) -> bool:
    """Whether a forbidden use is what the metric is about: a whole word of the use among
    the metric's ("games" is no "game")."""
    used = set(use.split())
    return not used or bool(used & metric_words)


def forbidding(texts: Iterable[str], metric_words: set[str]) -> str | None:
    """The first of `texts` forbidding a use the metric is about, if one does."""
    for text in texts:
        if any(_about(use, metric_words) for use in forbidden_uses(text)):
            return text
    return None


def metric_words(name: str, label: str, synonyms: Iterable[str]) -> set[str]:
    """The words a metric is named by: its name's, its label's, its synonyms'."""
    return _words(" ".join([name.replace("_", " "), label, *synonyms]))


def mixed_operations(filtered: Iterable[str], found: list[Operation]) -> list[str]:
    """The operations (names) the outcome values in `filtered` are of, when more than one:
    one figure counting the outcomes of different operations. A value of no operation (a
    failure reason when the column has several) says none: it makes no mix."""
    filtered = list(filtered)
    of = {v: i for i, o in enumerate(found) for v in [*o.success, *o.failure]}
    named = [found[i].name or "?" for i in sorted({of[v] for v in filtered if v in of})]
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
    the devices by `id` over all of them by `koid` is no share of either (2026-10-22 N
    review, No 6). Each side is (aggregation, column), with its conditions. Only a share
    is read so: the numerator's rows some of the denominator's (its conditions those
    narrowed). A figure per entity (rows, or one key's count, over another key's count:
    roles per user, users per customer) counts two things by design, and is none
    (2026-10-22, v80: 151 of 153 so flagged were these). A row count is the count of the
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
    `= 'active'` on one side and `IN ('active')` on the other is one population
    (c550633f2 review, 2026-10-22)."""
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
