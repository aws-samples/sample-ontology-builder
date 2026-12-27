"""The other names a document gives a word it defines, as the readings of its words find them.

"The full rate is the rate with every supplement on it. At the desk it goes by the rack rate." A
question about the rack rate is about that definition, and was given nothing of it. What the
analysis reads beside a statement (StatementShape.synonyms) holds few such names: of 404
definitions of eight businesses, 12 (2026-12-28). So whoever reads how a definition is computed,
its whole paragraph at hand, writes down what else those words call it.

A wrong name does more harm than a missing one: it gives the definition to every question that
says that word. So the clause that gives the name is quoted, code holds the name to the clause and
the clause to the words, and the reader says of each name whether the words give it to what they
define or name it to tell the two apart ("not to be mixed up with the day rate"). What is made of
them is how many of the readings found each (core.knowledge.document_definitions.with_names_read).
"""

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Sequence
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

# How long a name is, in letters: one of a single letter is found everywhere, and one of more than
# these is a description.
_SHORTEST, _LONGEST = 2, 60


def letters(words: str) -> str:
    """The letters and digits of words, without case: a clause copied with another mark, space
    or bracket is that clause."""
    return re.sub(r"[\W_]", "", unicodedata.normalize("NFKC", words)).casefold()


class OtherName(BaseModel):
    """A name the words write beside that of what they define."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(description="that name and no more, copied exactly")
    quote: str = Field(description="the clause that says so, copied exactly from `definition`")
    of: Literal["the_same", "another"] = Field(
        description="the_same: the words call what they define by it. another: they name it to "
        "say that it is something else"
    )


def well_formed(written: Any) -> list[OtherName]:
    """Of what is written as names, those of their form: another fails nothing of what is
    computed beside it."""
    found = []
    for each in written if isinstance(written, list) else []:
        try:
            found.append(OtherName.model_validate(each))
        except ValidationError:
            continue
    return found


def names_found(word: str, words: str, readings: Iterable[Sequence[OtherName]]) -> dict[str, int]:
    """Each other name that the `words` of a definition give its `word`, as it was written first,
    by how many of the `readings` found it: 0 where one of them says that it is another thing's."""
    from core.query.definition_choice import word_forms

    own, stated = {letters(form) for form in word_forms(word)}, letters(words)
    written: dict[str, str] = {}
    found: Counter[str] = Counter()
    apart: set[str] = set()
    for reading in readings:
        its: set[str] = set()
        for said in reading:
            name, clause = letters(said.name), letters(said.quote)
            if name in own or name.isdigit() or not _SHORTEST <= len(name) <= _LONGEST:
                continue
            if name not in clause or name == clause or clause not in stated:
                continue
            written.setdefault(name, said.name.strip())
            (its if said.of == "the_same" else apart).add(name)
        found.update(its)
    return {n: 0 if name in apart else found[name] for name, n in written.items()}
