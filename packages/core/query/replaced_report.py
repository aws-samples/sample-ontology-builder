"""The separately named figure the person positively requests after withdrawing a whole report."""

import re

from core.knowledge.document_definitions import said_at
from core.knowledge.model import KnowledgeSnapshot
from core.query.spec import QuerySpec
from core.query.told_parts import current_replies

# Require a whole first-person sentence or an imperative, never a clause attributed to
# another speaker. Read the new figure only as its direct object.
_WITHDRAWN = re.compile(
    r"(?:my (?:earlier |original )?(?:request|question|wording) was (?:wrong|garbled)|"
    r"i got (?:my|that|the) (?:request|question) wrong"
    r"(?:,? so (?:please )?disregard the [\w -]{1,50} report)?|"
    r"(?:please )?(?:withdraw|cancel|disregard) (?:my |the )(?:[\w-]+ ){0,4}"
    r"(?:report|request|question)|"
    r"(?:이전|원래|앞선)\s*(?:요청|질문|보고서)(?:을|를)?\s*(?:취소|철회)(?:합니다|할게요)|"
    r"(?:先ほど|最初|前)の(?:依頼|質問|レポート)(?:を|は)(?:撤回します|取り消します))",
    re.I,
)
_REQUEST = re.compile(
    r"(?:(?:what i (?:actually |really )?(?:want|meant(?: to ask for)?) is|"
    r"i (?:now )?(?:want|need)|(?:instead,? )?(?:please )?(?:show|report|calculate))\s+"
    r"(?:(?:the|an?)\s+)?(?:(?:average|mean|total|sum|minimum|maximum)(?: of)?\s+)?"
    r"|(?:대신|새로|代わりに|改めて)\s*)",
    re.I,
)
# A conjunction, exception, quotation, second speaker or later reversal makes the
# complete request uncertain. The product can ask again with all its original evidence.
_QUALIFIED = re.compile(
    r"\b(?:if|unless|hypothetical|example|suppose|also|still|keep|retain|"
    r"as before|in addition|as well|alongside|together with|don't|do not|but|"
    r"instead of|exclude|omit|remove|without|scratch|never mind|revert|reinstate|"
    r"not only|not replaced|not withdrawn|not canceled|not cancelled|ignore this|"
    r"quoted|pretend|said|says|told me|according to)\b"
    r"|(?:예를 들|만약|취소하지|철회하지|취소할까|유지|그대로|추가로|빼고|제외|"
    r"例えば|仮に|取り消さない|撤回しな|維持|引き続き|も追加|除いて|は除外)"
    r"|[“”「」『』\x22`]|(?<!\w)'[^']*(?:\bI\b|cancel|withdraw|disregard)[^']*'",
    re.I,
)
_SENTENCE = re.compile(r"[.!?\u3002\uff01\uff1f\n]+(?:\s+|$)|[\u3002\uff01\uff1f]")
# What can follow the complete positive measure name. In English a prepositional
# population or unit is allowed; no past participles such as "removed" or "ignored".
_AFTER = re.compile(
    r"(?:\s*|\s+(?:for|across|among|per|in|of|by)\s+[\w\u2018\u2019' ()/,-]+|"
    r"(?:을|를)?\s*(?:보여\s*주세요|계산해\s*주세요)|を(?:表示|計算)してください)",
    re.I,
)


def replacement(snapshot: KnowledgeSnapshot, question: str, spec: QuerySpec | None) -> str:
    """The positive request, only when the latest actual reply covers the authored output."""
    if spec is None or not spec.answerable or not spec.measures:
        return ""
    speech = current_replies()
    if not speech:
        return ""
    clauses = [[c.strip() for c in _SENTENCE.split(w) if c.strip()] for w in speech]
    withdrawn = [
        (i, j)
        for i, reply in enumerate(clauses)
        for j, c in enumerate(reply)
        if _WITHDRAWN.fullmatch(c)
    ]
    if len(withdrawn) != 1:
        return ""
    start, skip = withdrawn[0]
    from core.query.definition_choice import word_forms

    shown = {o.column.strip() for o in spec.outputs if o.column}
    names = {
        m.label.strip(): tuple(
            name
            for name in word_forms(m.label.strip())
            if len(name) > 2 and not said_at(snapshot, name, question, exact=True)
        )
        for m in spec.measures
        if m.label and m.label.strip() in shown
    }
    if not names:
        return ""
    evidence = []
    for index, reply in enumerate(clauses[start:]):
        words = speech[start + index]
        if len(words) > 4000 or _QUALIFIED.search(words):
            return ""
        after = reply[skip + 1 :] if index == 0 else reply
        choices = [(i, m) for i, clause in enumerate(after) if (m := _REQUEST.match(clause))]
        if not choices:
            return ""
        i, match = choices[0]
        direct = after[i][match.end() :]
        names = {
            label: forms
            for label, forms in names.items()
            if any(
                (hit := said_at(snapshot, form, direct, exact=True)) is not None
                and hit[0] == 0
                and _AFTER.fullmatch(direct[hit[1] :])
                for form in forms
            )
            and all(
                any(said_at(snapshot, form, clause, exact=True) for form in forms)
                for clause in after[i + 1 :]
                if _REQUEST.match(clause)
            )
        }
        if not names:
            return ""
        evidence.append(". ".join(after[i:]))
    return "\n".join(evidence) if sum(map(len, evidence)) + len(evidence) <= 4000 else ""
