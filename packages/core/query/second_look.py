"""A question back read once more by its writer, before the person is asked it.

A question back costs the person a turn, and what it leaves out is decided without them. The
writer's rules say so, and it still leaves things out: of the 195 first questions of
BIRD-Interact lite (2026-12-27) 182 were asked back, and of the 19 whose answer hung on
something nobody had said 18 had been. A formula was asked for, and by what the rows are sorted,
which of two ids is shown or whether a figure is taken of each record or of each thing was not.
And it asks what needs no asking: some 15 of 39 wrong answers to business questions were to one
that a document or the question itself settled, or to the one after it.

So once, before the person sees it, its writer is given its own question back as the call's
result (`look_again`) and writes it again: with what is settled left out and what else it would
decide on its own put in, each as a reading a yes settles; or, with nothing of it open, the
answer. The first question is asked as it was (`stands`) where the second reading is neither, or
answers by its own reading of a word the first asked about: what the person was to say is never
taken as said.

The code's own questions back are not looked at again (a word read by a guess, a service, a
relationship). It costs one more model call, over what the first one left in the prompt cache,
in a turn that is about to wait for the person.
"""

import logging
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING

from core.prompts import text
from core.query.computed_terms import words_asked
from core.query.spec import QuerySpec

if TYPE_CHECKING:
    from core.query.answer import Answer
    from core.query.engines import Authored

log = logging.getLogger(__name__)


class LookAgain(str):
    """What a writer is told of its own question back: the result of the call that asked it,
    no error of it (intent._sent_back)."""


def look_again() -> LookAgain:
    return LookAgain(text("query/intent/asked-back"))


def looked(
    given: Answer, author: Callable[[], Authored]
) -> tuple[Authored | None, Mapping[str, int]]:
    """The reading the writer of a question back (`given`, as the person would be asked it)
    gives once it has looked at it again, and the tokens spent; none where the first stands,
    the call failing among them: a question that can be asked is never lost to it."""
    try:
        again = author()
    except Exception as error:
        log.warning("clarify.look_failed error=%s", type(error).__name__)
        return None, {}
    first = given.spec
    kept = first is None or stands(first, again.spec)
    log.info(
        "clarify.looked outcome=%s asked=%d again=%d",
        "kept" if kept else "answered" if again.spec.answerable else "asked",
        len(_words(first)),
        len(_words(again.spec)),
    )
    return None if kept else again, again.tokens


def stands(first: QuerySpec, again: QuerySpec) -> bool:
    """Whether a question back is asked as it was first written (module doc)."""
    if not again.answerable:
        return again.clarify is None
    asked = _words(first)
    return any(_same(term.term, word) for term in again.assumed_terms for word in asked)


def _words(spec: QuerySpec | None) -> list[str]:
    if spec is None or spec.clarify is None:
        return []
    return [w.term for w in words_asked(spec.clarify)]


def _same(one: str, other: str) -> bool:
    """Whether two writings name one word of the question, more or less of it written."""
    a, b = (" ".join(w.casefold().split()) for w in (one, other))
    return bool(a and b) and (a in b or b in a)
