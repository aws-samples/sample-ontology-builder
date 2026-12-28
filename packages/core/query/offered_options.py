"""The options a question back offered, of an answer in words.

An option clicked is read as it was offered, by no model (terms.term_from_option). Answered in
words, what was offered reached nobody after: neither the model that reads the reply
(terms.term_from_text) nor those that answer with it knew what "the second one" was the second of,
and the question was asked again, or answered by a guess.

- The model that reads a reply is given each option as the person saw it (`shown`), and writes the
  one it took as it was offered: `taken` finds which that is.
- What a reply took is kept before the person's own words, by its place and what it means (`means`,
  told_parts.beside), as one clicked is kept: every path reads it as theirs, and its place is no
  number of theirs to compute with.
- Those who answer with a reply that took none are given what was offered (computed_terms).
- A reply that is the name of an option and no more is that option clicked (`named`).

Relationships are told by their names alone (chosen_relationship), and proposals of a number for
each value are this analysis's assumption once taken (proposals): of those two only what a reply
took is found here.
"""

import re
import unicodedata

from core.query.proposals import proposes
from core.query.spec import Clarification, Option

# How much of an option a question back shows: its name, and what is said of it.
_NAME, _SAID = 120, 300
# What may stand around a name typed as it is: quote marks, and a sentence's end.
_AROUND = "\"'\u201c\u201d\u2018\u2019\u300c\u300d\u300e\u300f\u00ab\u00bb.,!?\u3002\u3001"
_PLACE = re.compile(r"\d+")


def shown(asking: Clarification) -> list[str]:
    """Each option as the person saw it; none where they are relationships, or proposals."""
    return [_as_shown(option) for option in asking.options] if _ordinary(asking) else []


def named(asking: Clarification, words: str) -> int | None:
    """The one option whose name, or whole text, a reply is and no more; None where it says more,
    or two are called so."""
    said = _letters(words)
    like = [i for i, o in enumerate(asking.options) if said and said in _names(o)]
    return like[0] if _ordinary(asking) and len(like) == 1 else None


def taken(asking: Clarification, agreed: str) -> list[tuple[int, Option]]:
    """The options a reply took, each with its place (the first is 1), of what the model that
    read it wrote it did (`agreed`): each written as it was offered, with nothing besides but its
    place. None where anything else is written, which may be what the reply said in its stead."""
    left, found = _letters(agreed), set()
    names = {(name, i) for i, option in enumerate(asking.options, 1) for name in _names(option)}
    for name, i in sorted(names, key=lambda n: (-len(n[0]), n[1])):
        if name and i not in found and name in left:
            left = left.replace(name, " ", 1)
            found.add(i)
    left = _PLACE.sub(lambda m: "" if int(m[0]) in found else m[0], left)
    if any(c.isalnum() for c in left):
        return []
    return [(i, asking.options[i - 1]) for i in sorted(found)]


def means(option: Option) -> str:
    """What an option means once taken, as it was offered."""
    return option.meaning or " ".join(p for p in (option.label, option.description) if p)


def _ordinary(asking: Clarification) -> bool:
    return not proposes(asking) and all(o.join_path is None for o in asking.options)


def _as_shown(option: Option) -> str:
    """An option's name, and what is said of it where its name does not say as much."""
    name, said = option.label.strip()[:_NAME], option.description.strip()[:_SAID]
    return f"{name}: {said}" if name and _letters(said) not in _letters(name) else name or said


def _names(option: Option) -> set[str]:
    return {_letters(option.label), _letters(_as_shown(option))}


def _letters(words: str) -> str:
    """Words but for their case, spacing and what stands around them. Every sign inside is kept:
    two options may differ by one alone (at least 5, over 5)."""
    said = "".join(unicodedata.normalize("NFKC", words).casefold().split())
    return said.strip(_AROUND)
