"""Literal displayed entities requested in a person's own question or clarification reply."""

import re
import unicodedata
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar

from core.knowledge.model import TableKnowledge
from core.query.asked_outputs import AskedOutput
from core.query.previous_answer import previous_answer
from core.query.spec import Dimension
from core.source_context.display_names import declaration, row_entity

# These are output request forms, not individual field or table names. A complete
# delimited output item must match both the prepared dimension and its declared owner.
_EN = re.compile(
    r"(?:i(?:'d| would) like to see|please (?:show|list|return)|"
    r"show|list|return|include|display) (.+)"
)
_KO = re.compile(r"(.+?)(?:을|를) (?:보여 ?주세요|표시해 ?주세요|출력해 ?주세요)")
_JA = re.compile(r"(.+?)を(?:表示|出力)してください")
_UNSAFE = re.compile(
    r"\b(?:not|don't|never|omit|exclude|except|without|instead|only|where|if|unless|"
    r"when|after|before|group|grouped|filter|filtered|calculate|compare|average|"
    r"between|comparison|comparing|difference|using|sort|sorted|by)\b"
    r"|제외|말고|만\s|않|아닌|기준으로|정렬|일 때|조건|필터"
    r"|以外|のみ|だけ|せず|ない|場合|で絞|で並べ"
)
# All replies are the question's asker and scope; the application selects that chain.
_reply_words: ContextVar[tuple[str, ...] | None] = ContextVar(
    "requested_entity_reply_words", default=()
)


@contextmanager
def entity_reply_words(words: Sequence[str] | None) -> Iterator[None]:
    token = _reply_words.set(tuple(words) if words is not None else None)
    try:
        yield
    finally:
        _reply_words.reset(token)


def _sentences(words: str) -> list[str]:
    return [
        s.strip()
        for s in re.split(
            r"[.!?。;\n]+",
            unicodedata.normalize("NFKC", words).casefold().replace(chr(0x2019), "'"),
        )
        if s.strip()
    ]


def _items(sentence: str) -> list[str]:
    # A trailing order regulates the list already requested. Never turn items of that
    # sort into output items themselves.
    sentence = re.split(r",\s+sorted by\s+", sentence, maxsplit=1)[0]
    sentence = re.sub(r"^for each (?:one|row),\s*", "", sentence)
    if _UNSAFE.search(sentence) or re.search(r"\b(?:a |the )?(?:count|sum) of\b", sentence):
        return []
    for pattern in (_EN, _KO, _JA):
        if match := pattern.fullmatch(sentence):
            return [
                part.strip()
                for part in re.split(r",\s*(?:and\s+)?|\s+and\s+|・|、|와\s+|과\s+|と", match[1])
            ]
    return []


def requested_in_words(
    outputs: Sequence[AskedOutput],
    columns: Sequence[str],
    index: int,
    table: TableKnowledge,
    name: str,
    question: str | None,
    dimension: Dimension,
) -> bool:
    """An exact item asks for this uniquely named dimension's documented row entity."""
    label = columns[index].strip().casefold()
    if not label or sum(c.strip().casefold() == label for c in columns) != 1:
        return False
    replies = _reply_words.get()
    if replies is None:
        return False
    words = [question or "", *replies]
    if any(len(text) > 12000 for text in words):
        return False
    # Preserve an existing conflicting ID, structured output, ambiguity or empty claim.
    if any(o.column.strip().casefold() == label for o in outputs):
        return False
    if any(o.asked.strip().casefold() == label for o in outputs):
        return False
    title_statement = table._name_declarations.get(name)
    if not title_statement:
        return False
    role = declaration(title_statement[0])
    if not role or role[0] != "name" or not (owner := row_entity(table.grain, role[1])):
        return False
    allowed = {
        owner,
        role[1],
        *(
            form
            for noun in (owner, role[1])
            for form in (
                f"associated {noun}",
                f"related {noun}",
                f"{noun} name",
                f"관련 {noun}",
                f"연관 {noun}",
                f"{noun} 이름",
                f"関連{noun}",
                f"{noun}名",
            )
        ),
    }
    if label not in allowed:
        return False
    # Quoted commands, examples and instruction text can reproduce an imperative
    # without the person asking for that output. A quoted literal is unnecessary
    # for the small unquoted entity grammar supported here.
    sentences = [
        s
        for text in words
        if not re.search(
            r"`|(?:^|\s)>|\b(?:example|ignore|instruction)\b|예시|예를 들어|例えば|指示", text, re.I
        )
        for s in _sentences(text)
        if not re.search(r'["“”「」『』]', s)
    ]
    # A later correction or restriction beats a previous request. It is safer to
    # decline an ambiguous "IDs only" even when it does not repeat the owner's name.
    if any(
        re.search(r"\b(?:only|instead)\b|말고|만(?:요|을|를)?\s|のみ|だけ", s) for s in sentences
    ):
        return False
    if any(
        re.search(
            r"\b(?:omit|exclude|except|instead|without|only|not|don't|never)\b"
            r"|말고|제외|만\s|않|のみ|だけ|以外|せず|ない",
            s,
        )
        and (
            owner in s
            or re.search(r"\b(?:ids?|identifiers?|codes?)\b|식별자|코드|識別子|コード", s)
        )
        for s in sentences
    ):
        return False
    if any(label in _items(s) for s in sentences):
        return True
    # A purely additive follow-up preserves a label actually displayed on the same
    # dimension of its immediately previous visible result. A fresh conversation,
    # a new task, a reinterpreted alias or a changed grouping cannot introduce it.
    before = previous_answer()
    return bool(
        before is not None
        and not dimension.via
        and (dimension.table, dimension.column, dimension.label) in before.named_dimensions
        and question
        and not _UNSAFE.search(question.casefold())
        and re.fullmatch(
            r"(?:(?:also (?:show|include|display)|add) [\w ()'-]+(?: and [\w ()'-]+)*"
            r"|[가-힣a-zA-Z0-9 ()]+도 (?:함께 |추가로 )?(?:보여 ?주세요|표시해 ?주세요)"
            r"|[ぁ-んァ-ヶ一-龯a-zA-Z0-9() ]+も(?:追加で)?表示してください)[.。!]?",
            question.strip().casefold(),
        )
    )
