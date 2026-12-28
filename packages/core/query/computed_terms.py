"""A word of the question that reads as a figure computed from other values (a score, an
index, a rate) and that nothing in the knowledge defines: asked how it is computed, never
which column it is, and asked so once.

The intent model says what a word it asks about reads as (Clarification.reads_as), and
asks it so in its own words. Asked "which column should I use for [score]?", a person who
meant a calculation answers "none of those, it is calculated", and the word was then
refused for want of a formula they were never asked for (2026-12-04, BIRD-Interact lite:
29 first and 44 follow-up turns refused, most after one such question): a computed figure
offered columns to choose from is asked in the code's sentence instead (as_asked). Every
other question back is asked as it was written, for it may ask more than its word (a
cut-off, an order, a day). Put in the code's sentence too, a run's 121 of them asked for one
formula each, though 91 were written as two questions or more, and what they went on to ask
was never heard (2026-12-26, BIRD-Interact lite). Each word the person answered is sent back
with what they were asked of it (`asked`): a computed word answered without its formula,
never asked for it, is asked once more; asked for it and still unsaid, it is refused, said
so.
"""

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from core.knowledge.model import TermKnowledge
from core.query.asked_words import asked, quoted_words
from core.query.spec import AlsoAsked, Clarification, QuerySpec

# What an answered word was asked (the `answered` entry's `asked`): how it is computed, or
# what it means (any other question back).
ASKED_FORMULA = "formula"
ASKED_MEANING = "meaning"
# How the proposals offered are written apart in an `answered` entry's `offered`.
OFFERED_APART = " | "


def _key(term: str) -> str:
    return term.strip().casefold()


def asks_formula(asking: Clarification) -> bool:
    """Whether a question back asks how its word is computed."""
    return asking.kind == "term" and asking.reads_as == "computed"


def words_asked(asking: Clarification) -> list[AlsoAsked]:
    """Every word a question back asks about: its `term`, then the others it asks with it
    (`also`, a question back of kind "term" only)."""
    own = AlsoAsked(term=asking.term, reads_as="computed" if asks_formula(asking) else "stored")
    return [own, *(asking.also if asking.kind == "term" else [])]


def formula_asked(asked_back: Iterable[Clarification]) -> set[str]:
    """The words (casefolded) the person was asked how to compute, of these questions back:
    each a question back asks about together counts (words_asked)."""
    return {_key(w.term) for a in asked_back for w in words_asked(a) if w.reads_as == "computed"}


def questions_of(asked_back: Iterable[Clarification]) -> dict[str, str]:
    """The words (casefolded) questions back asked first, each with what the person was asked
    of it, whole: every one of them, where a word was asked more than once."""
    found: dict[str, list[str]] = {}
    for asking in asked_back:
        found.setdefault(_key(asking.term), []).append(asking.question.strip())
    return {word: "\n".join(dict.fromkeys(q for q in told if q)) for word, told in found.items()}


def options_of(asked_back: Iterable[Clarification]) -> dict[str, list[str]]:
    """The words (casefolded) questions back asked first, each with the options it was offered,
    as the person saw them (offered_options.shown): the newest question's, of one asked twice."""
    from core.query.offered_options import shown

    return {_key(asking.term): shown(asking) for asking in asked_back}


def answered_word(
    term: TermKnowledge,
    formula_terms: set[str],
    questions: Mapping[str, str] | None = None,
    options: Mapping[str, Sequence[str]] | None = None,
) -> dict[str, Any]:
    """A word the person answered, as the intent model reads it (`answered`): of an answer
    to Knoria's proposals, the one they agreed to (`assumption`, applied as this analysis's
    assumption), else the ones offered that they took none of (`offered`, not offered
    again). `replies_to`: the question back it answers, whole (questions_of), beside the word
    it asked first: a reply is read by what it replies to ("yes", "the second one", "1) ...
    2) ..."), and one reading of several it proposed and the person let stand is theirs. Of any
    other question back a reply in words answers, `offered` is the `options` it took none of, a
    list: one it took is in its `meaning` (told_parts.Reply.took)."""
    from core.query.told_parts import newest_reply

    proposal = term.assumption
    question = (questions or {}).get(_key(term.term), "")
    left = [] if newest_reply(term.meaning).took else (options or {}).get(_key(term.term), ())
    return {
        "term": term.term,
        "meaning": term.meaning,
        "asked": ASKED_FORMULA if _key(term.term) in formula_terms else ASKED_MEANING,
        **({"replies_to": question} if question else {}),
        **({"assumption": proposal.agreed} if proposal and proposal.agreed else {}),
        **(
            {"offered": OFFERED_APART.join(proposal.offered)}
            if proposal and proposal.offered and not proposal.agreed
            else {"offered": list(left)}
            if left and proposal is None
            else {}
        ),
    }


# The most words one question back asks about together: its term and the others.
ASKED_TOGETHER = 8


def _given(answered: Sequence[Mapping[str, str]] | None) -> dict[str, str]:
    """What each answered word (casefolded) was asked: "formula" or "meaning"."""
    return {_key(g.get("term", "")): g.get("asked", ASKED_MEANING) for g in answered or ()}


def _together(asking: Clarification, given: Mapping[str, str]) -> Clarification:
    """The question back with the other words it asks kept to those still to ask: only of
    a question back of kind "term" asking no proposals (a choice, or numbers proposed for
    each value, is answered by picking one option, so it is asked alone); each word once,
    never its `term` again; a word already answered never again, unless it is a computed
    figure (asked once more for a formula never asked, or refused for one asked and still
    unsaid); at most ASKED_TOGETHER words in all. Asking several, it offers no options:
    an option answers one word, and the reply says each in words."""
    if not asking.also:
        return asking
    if asking.kind != "term" or asking.reads_as == "mapping":
        return asking.model_copy(update={"also": []})
    seen = {_key(asking.term)}
    kept: list[AlsoAsked] = []
    for word in asking.also:
        key = _key(word.term)
        if not key or key in seen or (key in given and word.reads_as != "computed"):
            continue
        seen.add(key)
        kept.append(word)
    kept = kept[: ASKED_TOGETHER - 1]
    return asking.model_copy(update={"also": kept, "options": [] if kept else asking.options})


def formula_unsaid(asking: Clarification, answered: Sequence[Mapping[str, str]] | None) -> str:
    """The first word of the question back read as a computed figure that the person was
    asked how to compute already in this question ("" none): its formula is not known."""
    given = _given(answered)
    for word in words_asked(asking):
        if word.reads_as == "computed" and given.get(_key(word.term)) == ASKED_FORMULA:
            return word.term.strip()
    return ""


def as_asked(
    spec: QuerySpec, answered: Sequence[Mapping[str, str]] | None, whole: bool = False
) -> QuerySpec:
    """The spec's question back as the person is asked it: in the writer's own words, which
    may ask more than its words (an order, a day, how many), then the words it asks with them
    (`also`, kept to those still to ask: _together) that its text leaves out. A computed
    figure offered options (columns, none of them the calculation) is asked in the code's
    words instead, with none; asked so already in this question (`answered`), it is refused,
    its reason saying the formula is unsaid, never asked a third time. `whole`: its writer
    wrote it told to ask all that is open (second_look), so its text stands as it is, but
    for the choices it offers that are not shown beside it, which are said after it: those of
    a question asking several words, never a computed figure's. Any other spec is returned as
    it is."""
    first = spec.clarify
    if spec.answerable or first is None:
        return spec
    asking = _together(first, _given(answered))
    if word := formula_unsaid(asking, answered):
        return spec.model_copy(
            update={"clarify": None, "reason": asked("formula_unsaid", options="", word=word)}
        )
    words = words_asked(asking)
    if whole and asking.question.strip():
        if asks_formula(asking) and asking.options:
            asking = asking.model_copy(update={"options": []})
        elif not asks_formula(asking) and (choices := _left_unsaid(first, asking)):
            said_too = f"{asking.question.strip()} {asked('choices', options=choices)}"
            asking = asking.model_copy(update={"question": said_too})
        return spec if asking is first else spec.model_copy(update={"clarify": asking})
    if asks_formula(asking) and (first.options or not first.question.strip()):
        asked_in = asking_words(words)
    else:
        said = _flat(asking.question)
        unsaid = [w for w in words[1:] if _flat(w.term) not in said]
        asked_in = [asking.question, *asking_words(unsaid)]
    question = " ".join(asked_in)
    if question != asking.question:
        options = [] if asks_formula(asking) else asking.options
        asking = asking.model_copy(update={"question": question, "options": options})
    return spec if asking is first else spec.model_copy(update={"clarify": asking})


def _left_unsaid(first: Clarification, asking: Clarification) -> str:
    """The choices a question back was written with that it no longer offers, where its text
    leaves any of them out."""
    labels = [] if asking.options else [o.label.strip() for o in first.options if o.label.strip()]
    said = _flat(asking.question)
    return "; ".join(labels) if any(_flat(label) not in said for label in labels) else ""


def _flat(words: str) -> str:
    return " ".join(words.casefold().split())


def asking_words(words: Sequence[AlsoAsked]) -> list[str]:
    """The code's sentences asking these words: how the computed figures of them are
    computed, and what the others mean."""
    figures = [w.term.strip() for w in words if w.reads_as == "computed"]
    others = [w.term.strip() for w in words if w.reads_as != "computed"]
    found = []
    if len(figures) == 1:
        found.append(asked("formula", options="", word=figures[0]))
    elif figures:
        found.append(asked("formulas", options="", words=quoted_words(figures)))
    if others:
        found.append(asked("also_clarify", options="", words=quoted_words(others)))
    return found
