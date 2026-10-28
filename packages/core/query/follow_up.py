"""Whether a turn of a conversation reads on from the turns before it.

An agent turn's calculation is read with the person's own words (service_choice:
person_words), the earlier turns' among them, so a service named before stays theirs in
a follow-up ("그럼 EU는?", "what about last month"). An unrelated later question names its
own scope: the earlier turns' services carried into it pick tables it never asked about
(2026-10-28: two earlier turns naming one service sent a question about another service's
devices to the first one's whole catalog).

A turn reads on when it refers back (a pronoun or demonstrative: "그 기기", "those",
"それ"), opens with a connective ("그럼", "and", "では"), or leaves out what it asks of
(an ellipsis: a short turn, "2024년 이전은?", "Alpha도"). Who the person says they are
and a bracketed label of theirs ("(test-07)") are no words of the question here.
"""

import re

from core.query.asker import _SAYING

# Words opening a turn that reads on from the one before.
_OPENING = re.compile(
    r"^\s*(?:그럼|그러면|그렇다면|그리고|그런데|근데|그중|그 중|이 중|그거|그건|그게|그것|"
    r"거기|거기서|여기서|또|또는|아까|방금|위에서|앞에서|"
    r"and|then|so|also|what about|how about|same|but|now|ok(?:ay)?|"
    r"では|じゃあ|それ|その|あと|また)(?![a-z])",
    re.IGNORECASE,
)
# Words anywhere in a turn that point at what was said before ("그 중" is not one: it
# points inside its own sentence as often, "가입 고객사 수와 그 중 활성 비율").
_BACK = re.compile(
    r"(?<![가-힣])(?:그|이|저|위|앞|해당)\s*(?:기기|단말|사용자|고객사|건|목록|결과|값|테넌트|"
    r"라이선스|서비스|것|거|들|때|번호|항목)|"
    r"(?<![가-힣])(?:방금|아까|앞서|위의|앞의|이전 답|같은 조건|같은 기간)|"
    r"\b(?:those|these|them|that one|the same|the above|aforementioned|as before|"
    r"(?:previous|last|earlier) (?:answer|result|question|list|ones?))\b|"
    r"(?:それ|その|先ほど|前の|同じ)",
    re.IGNORECASE,
)
# A bracketed label of the person's (a test case's), lower case with a digit: "(abc-test-07)".
TEST_LABEL = re.compile(r"[(\[]\s*(?=[a-z0-9_-]*\d)[a-z0-9]+(?:[-_][a-z0-9]+)+\s*[)\]]")
# A turn this short (letters and digits, the asker and labels aside) leaves out what it
# asks of: an ellipsis.
SHORT = 12


def own_words(text: str) -> str:
    """The turn's words of the question: who the person says they are and their
    bracketed labels left out."""
    for pattern in _SAYING:
        text = pattern.sub(" ", text)
    return TEST_LABEL.sub(" ", text).strip()


def refers_back(text: str) -> bool:
    """Whether the turn reads on from the turns before it (the module's rule)."""
    words = own_words(text)
    # Every sentence of the turn: an opening one ("I am …. 그럼 EU는?") counts for each.
    sentences = [s for s in re.split(r"(?<=[.!?。])\s+|\n", words) if s.strip()]
    if any(_OPENING.match(s) for s in sentences) or _BACK.search(words):
        return True
    return len(re.sub(r"[\W_]", "", words)) <= SHORT
