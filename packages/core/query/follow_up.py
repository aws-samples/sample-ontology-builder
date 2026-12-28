"""Whether a turn of a conversation reads on from the turns before it.

An agent turn's calculation is read with the person's own words (service_choice:
person_words), the earlier turns' among them, so a service named before stays theirs in
a follow-up ("그럼 EU는?", "what about last month"). An unrelated later question names its
own scope: the earlier turns' services carried into it pick tables it never asked about
(two earlier turns naming one service would send a question about another service's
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
# An explicit withdrawal of the whole report takes precedence over the reference
# to that report. A withdrawal of just one field still extends it.
_DISMISS_REPORT = re.compile(
    r"(?:^|[.!?。;]\s*|\n)\s*(?:(?:no,\s*)?(?:please )?(?:ignore|forget|disregard|withdraw|"
    r"cancel|discard|do not use|don't use) (?:my |the |that )?(?:previous|prior|last|"
    r"earlier|original) (?:request|question|report)"
    r'(?:\s+(?:(?:named|titled)\s+)?(?:“[^”\n]+”|"[^"\n]+"))?'
    r"(?=\s*(?:[.!?。;,:]|$|and\b))|"
    r"(?:이전|앞선|원래)\s*(?:요청|질문|보고서)(?:은|는|을|를)?\s*(?:무시|취소|철회)"
    r"(?:해(?:\s*주(?:세요|십시오))?|하고|합니다|할게요)(?=[.!?。;,\s]|$)|"
    r"(?:先ほど|最初|前)の(?:依頼|質問|レポート)(?:を|は)"
    r"(?:(?:撤回|無視)(?:します|してください|する)|取り消(?:します|してください|す))(?=[。.!?、,\s]|$))",
    re.IGNORECASE,
)


# These phrases explicitly refer to an earlier output even when they name it by
# its kind ("the groups you just listed") rather than with a demonstrative.
_EARLIER_OUTPUT = re.compile(
    r"\s*(?:(?:from|for|of|among|in) (?:each |the )?(?:[\w-]+ ){0,3}"
    r"(?:results?|rows?|groups?|reports?|checks?|lists?|analysis) (?:that )?"
    r"you just (?:ran|listed|produced|showed|returned)\b"
    r"|additionally,?\s+(?:include|show|display|add)\b"
    r"[^.!?;\n]*\b(?:in|to) the (?:(?:JSON|CSV|printed) )?(?:output|report|results?|list)"
    r"(?=\s*(?:[,;.!?]|$)))",
    re.IGNORECASE,
)


def dismisses(text: str) -> bool:
    """Whether the turn takes the whole request before it back."""
    return _DISMISS_REPORT.search(own_words(text)) is not None


def continues_unanswered(text: str) -> bool:
    """Whether to send a failed report when the current question refers to it."""
    return not dismisses(text) and (
        refers_back(text) or bool(_EARLIER_OUTPUT.match(own_words(text)))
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
