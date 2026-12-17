"""A word of the question that reads as a figure computed from other values (a score, an
index, a rate) and that nothing in the knowledge defines: asked how it is computed, never
which column it is, and asked so once.

The intent model says what a word it asks about reads as (Clarification.reads_as); the
question back's form follows from it here, not from the model's wording. Asked "which
column should I use for [score]?", a person who meant a calculation answers "none of
those, it is calculated", and the word was then refused for want of a formula they were
never asked for (2026-12-04, BIRD-Interact lite: 29 first and 44 follow-up turns refused,
most after one such question). Each word the person answered is sent back with what they
were asked of it (`asked`): a computed word answered without its formula, never asked for
it, is asked once more; asked for it and still unsaid, it is refused, said so.
"""

from collections.abc import Iterable, Mapping, Sequence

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


def answered_word(term: TermKnowledge, formula_terms: set[str]) -> dict[str, str]:
    """A word the person answered, as the intent model reads it (`answered`): of an answer
    to Knoria's proposals, the one they agreed to (`assumption`, applied as this analysis's
    assumption), else the ones offered that they took none of (`offered`, not offered
    again)."""
    proposal = term.assumption
    return {
        "term": term.term,
        "meaning": term.meaning,
        "asked": ASKED_FORMULA if _key(term.term) in formula_terms else ASKED_MEANING,
        **({"assumption": proposal.agreed} if proposal and proposal.agreed else {}),
        **(
            {"offered": OFFERED_APART.join(proposal.offered)}
            if proposal and proposal.offered and not proposal.agreed
            else {}
        ),
    }


# The most words one question back asks about together: its term and the others.
ASKED_TOGETHER = 6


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


def as_asked(spec: QuerySpec, answered: Sequence[Mapping[str, str]] | None) -> QuerySpec:
    """The spec's question back in the form its words read as: a computed figure is asked
    how it is computed, with no options (columns offered for a calculation are none of
    them); asked so already in this question (`answered`), it is refused instead, its
    reason saying the formula is unsaid, never asked a third time. The other words it asks
    about together are kept to those still to ask (_together); several computed figures
    alone are asked their formulas in one sentence. Any other spec is returned as it is."""
    asking = spec.clarify
    if spec.answerable or asking is None:
        return spec
    asking = _together(asking, _given(answered))
    if word := formula_unsaid(asking, answered):
        return spec.model_copy(
            update={"clarify": None, "reason": asked("formula_unsaid", options="", word=word)}
        )
    words = words_asked(asking)
    if asking.also:
        if all(w.reads_as == "computed" for w in words):
            listed = quoted_words([w.term.strip() for w in words])
            asking = asking.model_copy(
                update={"question": asked("formulas", options="", words=listed)}
            )
        else:
            visible = " ".join(asking.question.casefold().split())
            missing = [
                word.term.strip()
                for word in asking.also
                if " ".join(word.term.casefold().split()) not in visible
            ]
            if missing:
                reminder = asked("also_clarify", options="", words=quoted_words(missing))
                asking = asking.model_copy(update={"question": f"{asking.question} {reminder}"})
        return spec.model_copy(update={"clarify": asking})
    if not asks_formula(asking):
        return spec if asking is spec.clarify else spec.model_copy(update={"clarify": asking})
    question = asked("formula", options="", word=asking.term.strip())
    return spec.model_copy(
        update={"clarify": asking.model_copy(update={"question": question, "options": []})}
    )
