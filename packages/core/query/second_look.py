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
answer; or that the data holds nothing of what the figure needs, each missing value named, where
no reply could make it computable. A table to come is said whole as its last point, what a row
is, the columns and the order, for the person to set right: of 134 wrong answers of that
benchmark (2026-12-28) 82 hung on something nobody was asked, the order, a label or how a value
is written among them. A question that edits what another path wrote is left to that path where
nothing of it is open (`aside`). The first question is asked as it was (`stands`) where the
second reading is none of these, or answers by its own reading of a word the first asked about:
what the person was to say is never taken as said.

The code asks questions of its own. An answer that rests on words its writer read in its own way
is not given: the words are asked back, in the code's sentence, which names them and nothing
else (assumed_words). Its writer is shown that question too, before the person is
(`guessed_back`), and writes in its place what it would ask them of the words, with what else is
open; or the answer again, saying of each word what settles it, copied between « and ». That is
taken only where every copy stands in what the writer was given to read the question by
(`Given`): the document's sentence, the catalog's own word, what the person said before. A word
as they wrote it settles nothing of itself. And only where it says so twice: asked once more, it
settles each word again and reads it as the same thing. Of 86 such questions of seven runs
(2026-12-28) 66 were asked anew, 46 of them with more to settle (an order, how a figure is taken,
a loose word), and 17 answered by what was given. Of 11 of these the runs kept what the person
had replied, and two read a word otherwise. Written once more neither was settled again; 12 of
the 17 were, and the 7 of them with a reply all read the words as the person had. Each word
settled so is shown with the answer as it was read, as any reading of the writer's own is.

A service or a relationship to choose is asked as it is. A look costs one more model call, two
where the code's question is answered, over what the first one left in the prompt cache, in a
turn that is about to wait for the person.
"""

import logging
import re
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from core.prompts import text
from core.query.computed_terms import asking_words, words_asked
from core.query.previous_answer import FOLLOWS_ELSEWHERE
from core.query.spec import AlsoAsked, Clarification, QuerySpec, left_for_its_shape

if TYPE_CHECKING:
    from core.query.answer import Answer
    from core.query.engines import Authored

log = logging.getLogger(__name__)


class LookAgain(str):
    """What a writer is told of a question back, or of a condition no row meets by the date it
    names (other_date): the result of the call that made it, no error of it
    (intent._sent_back)."""


@dataclass(frozen=True)
class Given:
    """What a writer was given to read a question by, its rules aside: the knowledge's own
    words (the catalog, the terms, what the documents say), and the conversation's."""

    knowledge: tuple[str, ...] = ()
    said: tuple[str, ...] = ()


@dataclass(frozen=True)
class Looked:
    """What came of a second look: the reading to take in place of the question back (None:
    it is asked as it was), the words of it that what was given settles, why the question is
    left to the path whose answer it edits (its writer found nothing of it open), and the
    tokens of each call made."""

    authored: Authored | None = None
    settled: frozenset[str] = frozenset()
    aside: str = ""
    tokens: tuple[Mapping[str, int], ...] = ()


def look_again() -> LookAgain:
    return LookAgain(text("query/intent/asked-back"))


def guessed_back(asking: Clarification) -> LookAgain:
    """What a writer is told of its answer when the code would ask back the words it read in
    its own way: the question as the person would have it, its choices with it."""
    question = asking.question.strip()
    if asking.options:
        question += "\nOptions: " + "; ".join(o.label for o in asking.options)
    return LookAgain(text("query/intent/guessed-back").format(question=question))


def looked(given: Answer, author: Callable[[], Authored], *, guessed: bool = False) -> Looked:
    """What the writer of a question back (`given`, as the person would be asked it), or of
    the answer the code asks one in place of (`guessed`), writes once it has seen it. The
    first stands where a call fails: a question that can be asked is never lost to it."""
    first, look = given.spec, Looked()
    seen: list[Authored] = []
    try:
        seen.append(author())
        look = _of_guesses(first, seen[0]) if guessed else _of_its_own(first, seen[0])
        if guessed and look.authored is not None and _asks_nothing(look.authored.spec):
            # Settled when it says so twice: a word it settles now and then is a guess of it.
            once, look = look, Looked()
            seen.append(author())
            look = _twice(first, once, _of_guesses(first, seen[1]))
    except Exception as error:
        if getattr(error, "code", "") == FOLLOWS_ELSEWHERE:
            log.info("clarify.looked outcome=aside")
            return Looked(aside=str(error))
        log.warning("clarify.look_failed error=%s calls=%d", type(error).__name__, len(seen) + 1)
    if seen:
        log.info(
            "clarify.looked outcome=%s calls=%d asked=%d again=%d%s",
            _outcome(look.authored),
            len(seen),
            len(_words(first)),
            len(_words(seen[-1].spec)),
            f" guessed=1 settled={len(look.settled)}" if guessed else "",
        )
    return replace(look, tokens=tuple(again.tokens for again in seen))


def _outcome(taken: Authored | None) -> str:
    if taken is None:
        return "kept"
    if taken.spec.answerable:
        return "answered"
    if left_for_its_shape(taken.spec):
        return "left"
    return "asked" if taken.spec.clarify is not None else "refused"


def _asks_nothing(spec: QuerySpec) -> bool:
    """Whether a reading needs nothing more of the person: it answers the question, or leaves the
    calculation to a later path for its shape alone."""
    return spec.answerable or left_for_its_shape(spec)


def _of_its_own(first: QuerySpec | None, again: Authored) -> Looked:
    return Looked() if first is None or stands(first, again.spec) else Looked(again)


def stands(first: QuerySpec, again: QuerySpec) -> bool:
    """Whether a writer's question back is asked as it was first written (module doc)."""
    if not again.answerable:
        return again.clarify is None and not (again.refused_for == "data" and again.lacks)
    asked = _words(first)
    return any(same_term(term.term, word.term) for term in again.assumed_terms for word in asked)


def _of_guesses(first: QuerySpec | None, again: Authored) -> Looked:
    """The reading to take in place of the code's question about its writer's guesses: an
    answer, or one left for its shape, once each word asked is settled; a question back with every
    word asked that is not, those it leaves out put in again; none of any other."""
    settled = _settled(again)
    left = [w for w in _words(first) if not any(same_term(w.term, s) for s in settled)]
    if _asks_nothing(again.spec):
        return Looked() if left or first is None else Looked(again, settled)
    asking = again.spec.clarify
    if asking is None:
        return Looked()
    named = words_asked(asking)
    left = [w for w in left if not any(same_term(w.term, n.term) for n in named)]
    if left and asking.reads_as == "mapping":
        return Looked()  # numbers to pick from, asked alone (computed_terms._together)
    if left:
        asked = again.spec.model_copy(update={"clarify": _with_words(asking, left)})
        again = replace(again, spec=asked)
    return Looked(again, settled)


def _twice(first: QuerySpec | None, once: Looked, again: Looked) -> Looked:
    """An answer in place of the code's question, its writer asked once more: that answer
    where the other settles each word too and reads it as the same thing; what the other asks
    where it asks; none otherwise."""
    one, other = once.authored, again.authored
    if one is None or other is None or not _asks_nothing(other.spec):
        return again
    alike = all(_read_alike(word.term, one.spec, other.spec) for word in _words(first))
    return once if alike else Looked()


def _read_alike(word: str, one: QuerySpec, other: QuerySpec) -> bool:
    """Whether two readings take a word for one thing: a column both name for it, of the same
    values of it; by their sentences alone where either names none."""
    first, second = _columns(word, one), _columns(word, other)
    return not (first and second) or bool(first & second)


def _columns(word: str, spec: QuerySpec) -> set[tuple[str | None, str | None, frozenset[str]]]:
    refs = (ref for g in spec.assumed_terms if same_term(g.term, word) for ref in g.refers)
    return {(ref.table, ref.column, frozenset(map(str, ref.values))) for ref in refs}


def _with_words(asking: Clarification, words: Sequence[AlsoAsked]) -> Clarification:
    """A question back asking these words too, beside its own: a question about words, as one
    to pick a value asks nothing else, each in the code's sentence where its text leaves it out."""
    said = _flat(asking.question)
    unsaid = [w for w in words if _flat(_ASIDE.sub(" ", w.term)) not in said]
    question = " ".join([asking.question.strip(), *asking_words(unsaid)])
    asked = {"kind": "term", "question": question, "also": [*asking.also, *words]}
    return asking.model_copy(update=asked)


# A quotation as the writer is told to make one, and where it leaves some of it out.
_QUOTED = re.compile("\u00ab([^\u00bb]*)\u00bb")
_CUT = re.compile(r"\u2026|\.\.\.")
# What a word's writer adds beside it in brackets, and what is no letter or figure.
_ASIDE = re.compile(r"[(\[\uff08][^)\]\uff09]*[)\]\uff09]")
_APART = re.compile(r"[\W_]+")


def _settled(again: Authored) -> frozenset[str]:
    """The words a reading reads in its own way of which it copies what settles them, every
    copy standing in what its writer was given."""
    guesses = [(g.term, _QUOTED.findall(g.meaning)) for g in again.spec.assumed_terms]
    knowledge, said = _flat(" ".join(again.given.knowledge)), _flat(" ".join(again.given.said))

    def stands_in(copy: str, word: str) -> bool:
        parts = [part for piece in _CUT.split(copy) if (part := _flat(piece))]
        # The word as the person wrote it says nothing of what it means.
        return bool(parts) and all(
            _holds(knowledge, part) or (part not in _flat(word) and _holds(said, part))
            for part in parts
        )

    return frozenset(
        word
        for word, copies in guesses
        if word.strip() and copies and all(stands_in(copy, word) for copy in copies)
    )


def _flat(words: str) -> str:
    """The letters and figures of some words, each run of anything else one space: how a copy
    is looked for, whatever became of its marks. A line's end written as JSON writes it is
    such a run too."""
    plain = words.replace("\\n", " ").replace("\\t", " ")
    return _APART.sub(" ", unicodedata.normalize("NFKC", plain).casefold()).strip()


def _holds(text_: str, part: str) -> bool:
    """Whether a flat text says a flat part of it, never as a piece of a longer word of the
    letters a language writes words apart in."""
    start, end = r"(?<![a-z0-9])", r"(?![a-z0-9])"
    return re.search(start + re.escape(part) + end, text_) is not None


def _words(spec: QuerySpec | None) -> list[AlsoAsked]:
    if spec is None or spec.clarify is None:
        return []
    return words_asked(spec.clarify)


def same_term(one: str, other: str) -> bool:
    """Whether two writings name one word of the question, more or less of it written."""
    a, b = (" ".join(w.casefold().split()) for w in (one, other))
    return bool(a and b) and (a in b or b in a)
