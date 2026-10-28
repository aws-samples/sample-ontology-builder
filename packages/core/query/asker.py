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

Only words that name someone are taken: an identifier (a letter and a digit in one
word: "user-0042", "admin01", an e-mail) or a role word ("admin", "관리자"); "I am
looking for" and "저는 궁금한데" name no one.
"""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_asker: ContextVar[str] = ContextVar("asker", default="")

# Words naming a role an asker may say they are.
ROLES = (
    "admin",
    "administrator",
    "super admin",
    "superadmin",
    "operator",
    "manager",
    "owner",
    "관리자",
    "슈퍼 관리자",
    "운영자",
    "담당자",
    "매니저",
    "管理者",
    "運用者",
    "担当者",
)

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
    if any(plain == r or plain.replace(" ", "") == r.replace(" ", "") for r in ROLES):
        return True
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
