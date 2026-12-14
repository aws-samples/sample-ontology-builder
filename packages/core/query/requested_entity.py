"""Literal displayed entities requested in a person's own question or clarification reply."""

import re
import unicodedata
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache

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


_person_question: ContextVar[str | None] = ContextVar(
    "entity_display_original_question", default=None
)


@contextmanager
def entity_reply_words(
    words: Sequence[str] | None, *, question: str | None = None
) -> Iterator[None]:
    token = _reply_words.set(tuple(words) if words is not None else None)
    original = _person_question.set(question)
    try:
        yield
    finally:
        _person_question.reset(original)
        _reply_words.reset(token)


def current_display_words(question: str, replies: Sequence[str] = ()) -> tuple[str, ...]:
    """Current human display instructions; the application supplies its visible free-text chain."""
    own = _person_question.get()
    available = _reply_words.get()
    if available is None:
        return ()
    if own is not None or available:
        return (own or question, *available)
    return (question, *replies)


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


def adding_outputs(question: str) -> bool:
    return not _UNSAFE.search(question.casefold()) and bool(
        re.fullmatch(
            r"(?:(?:also (?:show|include|display)|add) [\w ()'-]+(?: and [\w ()'-]+)*"
            r"|[가-힣a-zA-Z0-9 ()]+도 (?:함께 |추가로 )?(?:보여 ?주세요|표시해 ?주세요)"
            r"|[ぁ-んァ-ヶ一-龯a-zA-Z0-9() ]+も(?:追加で)?表示してください)[.。!]?",
            question.strip().casefold(),
        )
    )


def _person_sentences(words: Sequence[str]) -> list[str]:
    sentences = []
    for text in words:
        # Keep instructions before an example, not quoted or illustrative commands.
        text = re.sub(r'"[^"]*"|“[^”]*”|「[^」]*」|『[^』]*』', " ", text)
        literal = re.split(
            r'`|["“「『]|(?:^|\s)>|\b(?:example|ignore|instruction)\b|예시|예를 들어|例えば|指示',
            text,
            maxsplit=1,
            flags=re.I,
        )[0]
        sentences.extend(_sentences(literal))
    return sentences


_ID = r"(?:identifiers?|ids?|codes?|식별자|아이디|코드|識別子|コード)"
_NAME = r"(?:names?|labels?|titles?|표시명|이름|명칭|제목|表示名|名称|名前|タイトル|名)"
_KEY, _TITLE = "\x00id", "\x00name"
_DISPLAY = r"\b(?:show|list|return|display|include|provide|give|use|keep|add|want|need|output)\b"
_LIMIT = r"\b(?:only|just|sufficient|enough)\b|만|のみ|だけ"
_EXCLUDE = re.compile(
    r"\b(?:omit|exclude|without|leave out|no need for|no need to|do not|don't|never|not|no)\b"
)


@lru_cache(maxsize=128)
def _display_fields(owner: str, role: str) -> re.Pattern[str]:
    """Both 'market name' and 'name of the associated market' name the same role."""
    noun = rf"(?<![a-z0-9]){re.escape(owner)}(?![a-z0-9])"
    subject = rf"(?:the |this |that |an? )?(?:associated |related )?{noun}"
    field = rf"(?:(?:display|reference|registry) )?{role}(?![a-z0-9])"
    return re.compile(
        rf"{noun}(?:'s|s')?\s*(?:의|の)?\s*{field}"
        rf"|{field} of {subject}"
        rf"|(?P<context>for {subject},?\s+"
        r"(?:(?:please |return |show |include |display |use |only |just )+))"
        rf"its {field}"
    )


def _qualified_display(sentence: str, owner: str) -> str:
    display = sentence.replace("\x00", " ")
    for role, mark in ((_NAME, _TITLE), (_ID, _KEY)):
        display = _display_fields(owner, role).sub(r"\g<context>" + mark, display)
    # The item after a conjunction can share the first item's owner.
    for first, second, field in ((_KEY, _TITLE, _NAME), (_TITLE, _KEY, _ID)):
        display = re.sub(
            re.escape(first) + rf"(\s*(?:and |와|과|と)\s*)(?:its |the |그 |その)?{field}(?![a-z])",
            first + r"\g<1>" + second,
            display,
        )
    return display


def _display_choice(sentence: str, owner: str, columns: Sequence[str]) -> bool | None:
    display = _qualified_display(sentence, owner)
    key, title = _KEY in display, _TITLE in display
    if not key and not title:
        if re.fullmatch(rf"(?:(?:show|return|display) )?(?:only {_ID}|{_ID} only)", display):
            return False
        # A restriction to other named result fields excludes this addition. A filter like
        # "show only active suppliers", or an ID convention for another entity, does not.
        limit = re.fullmatch(
            r"(?:please )?(?:show|return|display|include) (?:only|just) (.+)", display
        )
        if limit:
            items = [x.removeprefix("the ") for x in re.split(r",\s*| and ", limit[1])]
            if not re.search(_ID, display) and all(x in columns for x in items):
                return False
        return None
    # Exchanging A for B assigns opposite roles to the two operands.
    preference = re.split(r"\b(?:instead of|rather than|but not|and not)\b", display, maxsplit=1)
    if len(preference) == 2:
        wanted, rejected = preference
        if _TITLE in rejected or (_KEY in wanted and _TITLE not in wanted):
            return False
        if _TITLE in wanted:
            return True
    if title:
        # Refuse a named object directly following a negative, never a convention attached
        # to a different object. Only a user instruction may undo an earlier restriction.
        before, _, after = display.partition(_TITLE)
        same_clause = re.split(r",|\band (?:show|include|return|add)\b", before)[-1]
        denied_after = re.match(
            r"(?: is| are)? not (?:needed|wanted|required)"
            r"|\s*(?:을|를|은|는|は|を)?\s*(?:제외|빼|표시하지|보여\s*주지|表示しな|除外|不要)"
            r"|말고|ではなく",
            after,
        )
        if _EXCLUDE.search(same_clause) or denied_after:
            return False
        if re.search(_DISPLAY, display) or re.search(r"표시|보여|출력|表示|出力", display):
            return True
    if key:
        if re.search(_LIMIT, display) or any(_KEY in item for item in _items(display)):
            return False
        # An explicitly listed ID remains an ID even if the writer missed its identifier flag.
        prompt = re.search(
            r"\b(?:show|list|include|return|display|provide|like to see|need to see) ", display
        )
        if prompt:
            items = re.split(r",\s*|\s+and\s+", display[prompt.end() :])
            if any(item.removeprefix("the ").strip() == _KEY for item in items):
                return False
    return None


def document_name_permitted(
    table: TableKnowledge, name: str, question: str | None, columns: Sequence[str]
) -> bool:
    """The latest visible, owner-specific display instruction governs an automatic name."""
    replies = _reply_words.get()
    if replies is None:
        return False
    question = _person_question.get() or question or ""
    words = [question, *replies]
    if (previous := previous_answer()) and adding_outputs(question):
        words = [*previous.display_words, *words]
    if any(len(text) > 12000 for text in words):
        return False
    role = declaration(table._name_declarations[name][0])
    owner = row_entity(table.grain, role[1]) if role and role[0] == "name" else ""
    if not owner:
        return False
    labels = [c.casefold().strip() for c in columns]
    for sentence in reversed(_person_sentences(words)):
        for clause in reversed(re.split(r",?\s+but\s+(?!not\b)", sentence)):
            if (choice := _display_choice(clause, owner, labels)) is not None:
                return choice
    return True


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
    question = _person_question.get() or question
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
    sentences = _person_sentences(words)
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
        and adding_outputs(question)
    )


def stated_relationship(term: str, target: str) -> bool:
    """The user's own enumerated output explicitly asks for this related row."""
    replies = _reply_words.get()
    original = _person_question.get()
    forms = {
        f"associated {target}",
        f"related {target}",
        f"관련 {target}",
        f"연관 {target}",
        f"関連{target}",
    }
    if replies is None or not original or term not in forms:
        return False
    words = [original, *replies]
    if any(len(s) > 12000 for s in words):
        return False
    sentences = _person_sentences(words)
    for i, sentence in enumerate(sentences):
        if term in _items(sentence):
            return not any(
                re.search(
                    r"\b(?:instead|actually|correction|not|don't|omit|except|exclude)\b|말고|대신|아닌|대상만|ではなく|除外|訂正",
                    later,
                )
                for later in sentences[i + 1 :]
            )
    return False
