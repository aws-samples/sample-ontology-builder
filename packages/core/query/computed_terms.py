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
from core.query.asked_words import asked
from core.query.spec import Clarification, QuerySpec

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


def formula_asked(asked_back: Iterable[Clarification]) -> set[str]:
    """The words (casefolded) the person was asked how to compute, of these questions back."""
    return {_key(a.term) for a in asked_back if asks_formula(a)}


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


def as_asked(spec: QuerySpec, answered: Sequence[Mapping[str, str]] | None) -> QuerySpec:
    """The spec's question back in the form its word reads as: a computed figure is asked
    how it is computed, with no options (columns offered for a calculation are none of
    them); asked so already in this question (`answered`), it is refused instead, its
    reason saying the formula is unsaid, never asked a third time. Any other spec is
    returned as it is."""
    asking = spec.clarify
    if spec.answerable or asking is None or not asks_formula(asking):
        return spec
    word = asking.term.strip()
    if any(
        _key(given.get("term", "")) == _key(word) and given.get("asked") == ASKED_FORMULA
        for given in answered or ()
    ):
        return spec.model_copy(
            update={"clarify": None, "reason": asked("formula_unsaid", options="", word=word)}
        )
    question = asked("formula", options="", word=word)
    return spec.model_copy(
        update={"clarify": asking.model_copy(update={"question": question, "options": []})}
    )
