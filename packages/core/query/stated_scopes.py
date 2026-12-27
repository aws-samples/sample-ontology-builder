"""What a question says of a whole kind of thing, as the intent model read it
(QuerySpec.scopes, StatedScope): every one of a kind at once ("전체 고객사", "서비스별",
"per customer"), one left out ("우리 회사 제외", "AB 말고", "other than ours"), or a service
named by its name. The code never reads these from the question's words by a list of them:
the model says each, with the words it read it from (`quote`), and the code checks them.

A scope states something of a text only where the text holds its quote (its spacing and case
aside) and the quote holds its `of`: a part of a question, the person's own words beside an
agent's calculation, or a question with its quoted values taken out each state the scopes
quoted from them, and no others.

A path writing its own SQL after the QuerySpec path (Ontop, the model's SQL) reads the
question as the intent read it: the scopes of the question being answered, held while it is
answered (`question_read`, query.answer) and set each time the intent writes a spec for it
(`read_as`). A question no intent read (it failed, or none ran) states none: the default
filter holds, and no service is picked or asked for every one.
"""

import re
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar

from core.knowledge.labels import name_words
from core.query.spec import QuerySpec, StatedScope

# A run of kana and ideographs: a script a name's words are not read in (name_words).
_UNREAD_RUN = re.compile(r"[\u3005-\u3007\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff]+")

# The scopes of the question being answered (the latest spec the intent wrote for it), in
# a holder shared with the threads its paths run in (copy_context).
_read: ContextVar[list[list[StatedScope]] | None] = ContextVar("stated_scopes", default=None)


@contextmanager
def question_read() -> Iterator[None]:
    """While a question is answered: the scopes its intent reads (read_as), for every path."""
    token = _read.set([[]])
    try:
        yield
    finally:
        _read.reset(token)


def read_as(spec: QuerySpec) -> None:
    """The intent wrote `spec` for the question being answered: its scopes are the question's."""
    holder = _read.get()
    if holder is not None:
        holder[0] = list(spec.scopes)


@contextmanager
def reading(scopes: Sequence[StatedScope]) -> Iterator[None]:
    """The question being answered read with these scopes (a caller holding no spec)."""
    token = _read.set([list(scopes)])
    try:
        yield
    finally:
        _read.reset(token)


@contextmanager
def read_with(spec: QuerySpec) -> Iterator[None]:
    """Words read for `spec` read its scopes (one stating none: those of the question being
    answered, as `stated` reads them)."""
    if not spec.scopes:
        yield
        return
    with reading(spec.scopes):
        yield


def _plain(text: str) -> str:
    return re.sub(r"\s+", "", text).casefold()


def stated(text: str, spec: QuerySpec | None = None) -> list[StatedScope]:
    """The scopes `text` states: the spec's (a spec the code built, stating none, reads
    those of the question being answered), each whose quote the text holds and whose `of`
    its quote holds."""
    scopes: Sequence[StatedScope] = spec.scopes if spec is not None else []
    if not scopes:
        holder = _read.get()
        scopes = holder[0] if holder is not None else []
    plain = _plain(text or "")
    return [
        s
        for s in scopes
        if (quote := _plain(s.quote)) and quote in plain and _plain(s.of) and _plain(s.of) in quote
    ]


def _names(of: str, name: str) -> bool:
    """Whether `of` (the model's words) is the name `name`, or holds it as a whole word."""
    plain = _plain(name)
    return bool(plain) and (_plain(of) == plain or name.strip().lower() in name_words(of))


def every_of(scopes: Sequence[StatedScope]) -> list[str]:
    """The kinds asked of every one (a column's values, not services nor parts): their words
    as the question writes them."""
    return [s.of for s in scopes if s.reading == "every" and s.kind == "value"]


def every_part(scopes: Sequence[StatedScope]) -> bool:
    """Whether every part of a population kept in tables apart is asked for at once ("전체
    지역", "all regions")."""
    return any(s.reading == "every" and s.kind == "part" for s in scopes)


def part_named(mark: str, scopes: Sequence[StatedScope]) -> bool:
    """Whether `mark` (a part's or a service's name or abbreviation: "us", "eu") is named."""
    return any(
        s.reading == "named" and s.kind in ("part", "service") and _names(s.of, mark)
        for s in scopes
    )


def every_service(scopes: Sequence[StatedScope]) -> bool:
    """Whether every service is asked for at once ("서비스별", "all services")."""
    return any(s.reading == "every" and s.kind == "service" for s in scopes)


def left_out(names: Sequence[str], scopes: Sequence[StatedScope]) -> bool:
    """Whether one of `names` (a term and its synonyms, a service) is left out."""
    return any(s.reading == "except" and _names(s.of, n) for s in scopes for n in names if n)


def service_named(name: str, scopes: Sequence[StatedScope]) -> bool:
    """Whether the service word `name` is named as a service."""
    return any(s.reading == "named" and s.kind == "service" and _names(s.of, name) for s in scopes)


def kind_words(name: str) -> list[str]:
    """The words a name says its kind of thing by, in every script: "地域" of "地域", as "region"
    is of "region", and "顧客" and "id" of "顧客ID"."""
    return [*name_words(name), *_UNREAD_RUN.findall(name)]


def kind_said(kinds: Sequence[str], of: str) -> bool:
    """Whether the words `of` say one of `kinds` (a word of it starting with the kind's word:
    "customers", "고객사들" say "customer", "고객사"). In kana and ideographs what says how many of
    it stands in one word with it: "すべての地域" and "全地域" end with "地域". A kind of a single
    letter ("国", "팀") is said by itself alone: "全国" is no "国"."""
    runs = _UNREAD_RUN.findall(of)
    return any(
        w == k or (len(k) > 1 and (w.startswith(k) or (w in runs and w.endswith(k))))
        for k in kinds
        for w in kind_words(of)
    )
