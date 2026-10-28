"""Who the person says they are ("I am <user>", "저는 <user>입니다"), as data beside the
question: the asker's own words of the conversation. On every path an answer held to
the asker's default is asked back of the rows outside it when they said who they are
(query/outside_default.py), as a value looked up is.

A self-declared identity never grants access: what the asker may see is the session's
(firewall), and the words neither widen nor narrow it. They state a view the default
filter may not be (another user's customer, an administrator's every customer), and that
is the person's to say: asked back, never read silently either way (user ruling
2026-10-23, No 16: "always ask, never widen permissions silently"). An agent turn often
drops the words from the calculation it writes ("the host fixes identity"); the
conversation keeps them (agent_intake), so they reach the scope question all the same.

Only a first-person statement naming someone by an identifier is taken (a letter and a
digit in one word: "user-0042", "admin01"; an e-mail). A role or a view ("I'm an admin",
"저는 관리자인데", "(관리자 계정 기준)", "as an admin") is no identity: the intent writes it
as the spec's asked_as and scope_choice reads it as before (2026-10-28: a role phrase
read as an asker asked every answer of its scope). "I am looking for" names no one.
"""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_asker: ContextVar[str] = ContextVar("asker", default="")

_WORD = r"[^\s,;:!?()\[\]\"'\u201c\u201d\u2018\u2019。、]+"
_SAYING = (
    # English: "I am X", "I'm X", "I am an X", "I am logged in as X", "this is X speaking".
    re.compile(
        rf"\b(?:i\s*am|i['\u2019]m)\s+(?:logged\s+in\s+as\s+|signed\s+in\s+as\s+)?"
        rf"(?:an?\s+|the\s+)?(?P<who>(?:super\s+)?{_WORD})",
        re.IGNORECASE,
    ),
    # Korean: "저는 X(입니다|이에요|예요|인데|이고)", "나는 X", "제가 X인데".
    re.compile(
        rf"(?:저는|나는|제가)\s*(?P<who>(?:슈퍼\s*)?{_WORD}?)"
        r"(?=(?:입니다|이에요|예요|이고|인데|이며|이다|이야|야|고|임)?(?:[\s,.!?]|$))"
    ),
    # Japanese: "私は X です".
    re.compile(rf"(?:私は|わたしは)\s*(?P<who>{_WORD}?)(?=\s*(?:です|だ|で|。|、|\s|$))"),
)


def _names_someone(who: str) -> bool:
    plain = who.strip().lower()
    if not plain:
        return False
    # An identifier: a letter and a digit in one word, or an e-mail.
    return ("@" in plain and "." in plain) or (
        re.search(r"[^\W\d_]", plain) is not None and re.search(r"\d", plain) is not None
    )


def stated_asker(text: str) -> str:
    """The last identity the text has the person say they are; "": none."""
    found: list[tuple[int, str]] = []
    for pattern in _SAYING:
        for match in pattern.finditer(text or ""):
            who = match["who"].rstrip(".")
            who = re.sub(r"(?:입니다|이에요|예요|이고|인데|이며|이다|이야|です)$", "", who)
            if _names_someone(who):
                found.append((match.start(), who.strip()))
    return max(found)[1] if found else ""


@contextmanager
def asked_as_person(words: str) -> Iterator[None]:
    """The identity the person stated in the conversation (stated_asker), while its
    question is answered; "": none stated."""
    token = _asker.set((words or "").strip())
    try:
        yield
    finally:
        _asker.reset(token)


def asker() -> str:
    """The identity the person stated, "" when none: words of the conversation, no grant."""
    return _asker.get()
