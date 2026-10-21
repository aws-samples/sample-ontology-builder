"""What makes a metric's meaning wrong though its SQL runs: checked on the interpretation.

- A rate mixing operations: its numerator and denominator name the outcome values of more
  than one operation of a column (outcomes.operations), one operation's success over
  another's failure.
- A condition left out: a metric made computable by dropping a condition its meaning
  needs (two columns compared, a date difference) is no figure. The model says so in
  `unexpressed_conditions`, or in words among its unknowns (DROPPED, ko/en/ja).
- A use forbidden: a description of a column the metric reads, or the metric's own words,
  saying it must not be used for something (FORBIDDING, ko/en/ja) the metric is about (a
  word of the forbidden use in its name, label or synonyms; any metric, when the warning
  names no use).

Each is a problem of the metric (interpret.check): published invalid, never valid. The
phrase lists are small on purpose: a warning they miss is a metric not flagged, as
before; one they read too widely needs a word of the metric's own besides.
"""

import re
import unicodedata
from collections.abc import Iterable

from core.analysis.outcomes import Operation

# Words saying a condition the metric needs was not written as one.
DROPPED = re.compile(
    "|".join(
        (
            r"표현(?:하지\s*못|할\s*수\s*없|이\s*안\s*되|되지\s*않|이\s*불가)",
            r"(?:조건|필터)(?:을|를|은|는)?\s*(?:비웠|비워|뺐|빼고|생략|없앴|걸지\s*못|적용하지\s*못|넣지\s*못)",
            r"\b(?:can\s*not|cannot|could\s*not|couldn't|unable\s+to)\s+(?:be\s+)?express",
            r"\bnot\s+expressible",
            r"\b(?:condition|filter)s?\s+(?:(?:was|were|is|are|has\s+been|have\s+been)\s+)?"
            r"(?:dropped|removed|omitted|left\s+out)",
            r"表現でき(?:ない|ず|ません)",
            r"(?:条件|フィルタ)を(?:外し|省略|省い|削除)",
        )
    ),
    re.IGNORECASE,
)

# A use forbidden, the words before (Korean, Japanese) or after (English) naming the use.
_USE_BEFORE = r"(?P<before>[^.。\n,;:、]{0,40}?)"
_USE_AFTER = r"(?P<after>[^.。\n,;:]{0,60})"
FORBIDDING = [
    re.compile(p, re.IGNORECASE)
    for p in (
        _USE_BEFORE
        + r"\s*(?:에|에는|에서|로|으로|용도로)?\s*"
        + r"(?:쓰|써|사용하|사용해|사용되|사용돼|이용하|이용해|활용하|활용해)"
        + r"(?:면\s*안|서는\s*안|선\s*안|지\s*말|지\s*마)",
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
    *("count", "counts", "number", "total", "rate", "ratio", "share"),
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


def _words(text: str) -> set[str]:
    """`text`'s words, casefolded, Korean particles off, words naming no use left out."""
    spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", unicodedata.normalize("NFKC", text))
    words = set()
    for word in _LETTERS.findall(spaced.casefold()):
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
    """Whether a forbidden use is what the metric is about: a word of either within one of
    the other (Japanese and Chinese are written without spaces)."""
    used = use.split()
    if not used:
        return True
    return any(u in m or m in u for u in used for m in metric_words if min(len(u), len(m)) > 1)


def forbidding(texts: Iterable[str], metric_words: set[str]) -> str | None:
    """The first of `texts` forbidding a use the metric is about, if one does."""
    for text in texts:
        if any(_about(use, metric_words) for use in forbidden_uses(text)):
            return text
    return None


def metric_words(name: str, label: str, synonyms: Iterable[str]) -> set[str]:
    """The words a metric is named by: its name's, its label's, its synonyms'."""
    return _words(" ".join([name.replace("_", " "), label, *synonyms]))


def mixed_operations(
    filtered: Iterable[str], found: list[Operation], unknown: list[str]
) -> list[str]:
    """The operations (names) the outcome values in `filtered` are of, when more than one:
    one figure counting the outcomes of different operations. An outcome value of no known
    operation counts as one of its own."""
    filtered = list(filtered)
    of = {v: i for i, o in enumerate(found) for v in [*o.success, *o.failure]}
    named = [found[i].name or "?" for i in sorted({of[v] for v in filtered if v in of})]
    if any(v in unknown for v in filtered):
        named.append("알 수 없는 동작")
    return named if len(named) > 1 else []
