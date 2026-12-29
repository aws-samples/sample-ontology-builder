"""Whether one text was written from another: corrected, added to, said again elsewhere, or
put by a program in a name it made. What is compared is what the texts say letter by letter,
never what they mean: the same thing said in other words is another's text."""

import math
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Mapping
from difflib import SequenceMatcher
from functools import lru_cache
from types import MappingProxyType
from typing import NamedTuple

# The shortest run of letters two texts share that says one was written from the other.
_RUN = 3
# How much of two names is the same where one is the other with a letter or two corrected.
_NAME_ALIKE = 0.8
# How much of two sentences of different items is the same, what many sentences share counted
# for little, where one was written from the other. Of the definitions of eighteen databases
# and the documents of six invented businesses, in three languages: one with a word changed is
# found 97 times of 100, one with a fifth of its words changed 89, and a sentence of its own
# taken for another's 16 times of 1,000 beside some 300 of a business's documents (66 among
# definitions written on one pattern, "a data flow where ...").
_RESTATED = 0.6
# The letters a sentence has, at least, to be told from another by them.
_SENTENCE = 10
# How much of a sentence a longer text says, in its order, where it quotes it; and what there
# is of one, at least, to be told there, in bytes: a syllable or a character of a script that
# writes them says what some three letters do. Of the same texts, each one quoted is found, 96
# of 100 with a word changed where it is a sentence by itself and 58 within another, and three
# sentences of one's own are taken for one that none of them is once in 1,000.
_QUOTED = 0.9
_QUOTE = 24
# Where a sentence of a text ends.
_END = re.compile(r"(?<=[.!?;:])\s+|(?<=[\u3002\uff01\uff1f\uff1b])|\n+")
# Two measures no further apart than this are one, summed in another order.
_SAME = 1e-9


def plain(text: str) -> str:
    """A text's letters and digits, one way each: what a change of its spacing, case or
    punctuation leaves as it was."""
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


@lru_cache(maxsize=8192)
def _runs(letters: str) -> frozenset[str]:
    return frozenset(letters[i : i + _RUN] for i in range(len(letters) - _RUN + 1))


def _shared(one: str, other: str) -> int:
    """How many of a text's letters are in runs the other has too, in whatever order: no
    fewer than the runs the two have in one order, and told far sooner."""
    runs = _runs(other)
    found = end = 0
    for at in range(len(one) - _RUN + 1):
        if one[at : at + _RUN] in runs:
            found += at + _RUN - max(at, end)
            end = at + _RUN
    return found


def keeps(document: str, written: str) -> bool:
    """Whether what was written in a sentence's place still says what it did in its words:
    half of the shorter of the two, or more, is runs of the other. A word corrected, a clause
    added or a number changed keeps them; the same thing said anew does not."""
    one, other = plain(document), plain(written)
    if not one or not other:
        return False
    shorter = min(len(one), len(other))
    run = min(_RUN, shorter)
    if run == _RUN and 2 * _shared(*sorted((one, other), key=len)) < shorter:
        return False
    blocks = SequenceMatcher(None, one, other, autojunk=False).get_matching_blocks()
    return 2 * sum(b.size for b in blocks if b.size >= run) >= shorter


def taken_from(text: str, written: str) -> bool:
    """Whether what was written says a text's own words: half of it, or more, is runs of the
    text's letters, in the text's order."""
    one, other = plain(text), plain(written)
    run = min(_RUN, len(other))
    blocks = SequenceMatcher(None, one, other, autojunk=False).get_matching_blocks()
    return bool(other) and 2 * sum(b.size for b in blocks if b.size >= run) >= len(other)


def names_alike(document: str, written: str) -> bool:
    """Whether a name written in the place of a document's is that name still: more or less of
    it said, or a letter or two corrected. Names of like things share their nouns ("active
    vendors", "our vendors"), and neither is the other for that."""
    one, other = plain(document), plain(written)
    if not one or not other:
        return False
    if one in other or other in one:
        return True
    return SequenceMatcher(None, one, other, autojunk=False).ratio() >= _NAME_ALIKE


def _folded(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _parted(letter: str) -> bool:
    """A letter of a script that parts its words by spaces: one of a name's first beside
    another is in the middle of a word."""
    return letter.isalnum() and not (
        "\u3040" <= letter <= "\u30ff" or "\u3400" <= letter <= "\u9fff"
    )


def _said_at(name: str, text: str, at: int) -> bool:
    """Whether `text` says `name` (both folded) at a place, as a word or the start of one: a
    language that writes its particles on goes on after it."""
    if not text.startswith(name, at):
        return False
    before, after = text[at - 1 : at] if at else "", text[at + len(name) :][:1]
    if before and _parted(before) and _parted(name[0]):
        return False
    return not (name[-1].isascii() and after.isascii() and after.isalnum() and name[-1].isalnum())


def says_name(name: str, text: str) -> bool:
    """Whether a text a program made says a name it was made of, as the name is written: "{name}
    (to date)", "{name} success rate". Never within a word of another ("rate" in "separate")."""
    one, other = _folded(name), _folded(text)
    return bool(one) and any(_said_at(one, other, at) for at in range(len(other)))


class Names[Whose]:
    """Names, each with whose it is, to find those a text a program made says (says_name)."""

    def __init__(self) -> None:
        self._from: dict[str, list[tuple[str, Whose]]] = defaultdict(list)

    def add(self, name: str, whose: Whose) -> None:
        if plain(name):
            folded = _folded(name)
            self._from[folded[:2]].append((folded, whose))

    def said_in(self, text: str) -> Iterator[tuple[str, Whose]]:
        """Each name the text says, as it is compared, with whose it is."""
        other = _folded(text)
        for at in range(len(other)):
            for start in dict.fromkeys((other[at : at + 1], other[at : at + 2])):
                for name, whose in self._from.get(start, ()):
                    if _said_at(name, other, at):
                        yield name, whose


def _apart(text: str) -> list[str]:
    """What a text says, sentence by sentence."""
    return [part for part in _END.split(text) if part]


def _told_apart(letters: str) -> bool:
    """Whether there is enough of a sentence to tell it by where it is not all that is said."""
    return len(letters.encode()) >= _QUOTE


def _in_order(one: str, other: str) -> int:
    """How many of a text's letters another says in its order, run by run."""
    blocks = SequenceMatcher(None, one, other, autojunk=False).get_matching_blocks()
    return sum(b.size for b in blocks if b.size >= _RUN)


class Again[Whose](NamedTuple):
    """What of somebody's a text says again: each sentence of it by whose that is, several
    where it says each as closely. `among`: it says them among what is its own, and `said`
    is each by its letters, as it was and as it is said here, with whose it is."""

    whose: list[list[Whose]]
    among: bool = False
    said: Mapping[str, list[Whose]] = MappingProxyType({})


class Sentences[Whose]:
    """Sentences, each with whose it is or nobody's, to find those another text says again: all
    of it or a sentence of it, a little otherwise, or one quoted anywhere in it. What two share
    says one is the other's by how few others say it: a project writes its definitions on one
    pattern ("a data flow where ...")."""

    def __init__(self) -> None:
        self._as_it_is: dict[str, list[Whose]] = defaultdict(list)
        # Each that is somebody's, once, by its letters; whose it is; and where each run is said.
        self._said: list[str] = []
        self._whose: list[list[Whose]] = []
        self._place: dict[str, int] = {}
        self._at: dict[str, list[int]] = defaultdict(list)
        # How many say each run, of all there are: one said many times is one.
        self._in: Counter[str] = Counter()
        self._counted: set[str] = set()
        # Each that may be quoted, by so many of its rarest runs that a quote has one of them.
        self._told_by: dict[str, list[int]] = defaultdict(list)
        self._ready = 0

    def add(self, text: str, whose: Whose | None = None, *, name: bool = False) -> None:
        """`whose` None: nobody's to ask about, counted for what sentences share. `name`: no
        sentence of theirs, found where one says it and nothing else."""
        if whose is not None and (letters := plain(text)):
            self._as_it_is[letters].append(whose)
        if name:
            return
        parts = [plain(part) for part in _apart(text)]
        for letters in dict.fromkeys(p for p in parts if len(p) >= _SENTENCE):
            if letters not in self._counted:
                self._counted.add(letters)
                self._in.update(_runs(letters))
        if whose is None:
            return
        for letters in dict.fromkeys(p for p in (plain(text), *parts) if len(p) >= _SENTENCE):
            if letters in self._place:
                self._whose[self._place[letters]].append(whose)
                continue
            at = self._place[letters] = len(self._said)
            self._said.append(letters)
            self._whose.append([whose])
            for run in _runs(letters):
                self._at[run].append(at)

    def restated(self, written: str, beside: Iterable[str] = ()) -> Again[Whose]:
        """What of somebody's was written again. None where it says nobody's, or one `beside`
        it (what it may have been written from as well) as closely. One too short to be told
        from another by its letters says the one it is letter by letter."""
        whole = plain(written)
        same = [list(whose)] if (whose := self._as_it_is.get(whole)) else []
        # The sentences in one that is somebody's by itself alone (`name`) are told beside it.
        if (same and whole in self._place) or len(whole) < _SENTENCE or not self._said:
            return Again(same)
        others = [text for text in map(plain, beside) if text]
        around = [*others, *(plain(part) for text in beside for part in _apart(text))]
        parts = [plain(part) for part in _apart(written)]
        each = {part: self._most_alike(part, around) for part in parts if _told_apart(part)}
        found = [self._most_alike(whole, around), *each.values()]
        known = {at for alike in found for at in alike}
        found += [[at] for at in self._quoted(whole, others) if at not in known]
        said_by = dict.fromkeys(tuple(alike) for alike in found if alike)
        same += [[whose for at in alike for whose in self._whose[at]] for alike in said_by]
        those = list(dict.fromkeys(at for alike in said_by for at in alike))
        # A sentence of one's own is, however little it says ("Ask the buyers first.").
        taken = {part: self._taken_from(those, part) for part in parts if len(part) >= _RUN}
        if not those or all(taken.values()):
            return Again(same)
        said = {self._said[at]: self._whose[at] for at in those}
        for part, of in taken.items():
            if of and part in each:
                said.setdefault(part, [whose for at in of for whose in self._whose[at]])
        return Again(same, among=True, said=said)

    def _taken_from(self, those: list[int], written: str) -> list[int]:
        """Those a sentence says and, but for what is too little to be told, nothing besides."""
        again = {at: _shared(written, self._said[at]) for at in those}
        most, letters = max(again.values(), default=0), len(written)
        if 2 * most < letters or len(written.encode()) * (letters - most) >= _QUOTE * letters:
            return []
        return [at for at, shared in again.items() if shared == most]

    def _most_alike(self, written: str, beside: list[str]) -> list[int]:
        """Those one sentence says again, by their letters as what is `beside` it is."""
        if (at := self._place.get(written)) is not None:
            return [] if written in beside else [at]
        runs = _runs(written)
        # What nobody's says there already is not said by another for that.
        itself = written in self._counted
        count = max(1, len(self._counted) - itself)

        def weight(run: str) -> float:
            return math.log(1 + count / max(1, self._in[run] - (itself and run in runs)))

        def weighed(those: Iterable[str]) -> float:
            return sum(map(weight, those))

        whole = weighed(runs)
        # What two share is no more than either says, so that one alike says at least this much
        # of what was written: one of its rarest runs, before those left are less than it.
        least = whole * _RESTATED / (2 - _RESTATED)
        left = whole
        shared: dict[int, float] = {}
        for run in sorted(runs, key=weight, reverse=True):
            said_by, more = self._at.get(run, ()), weight(run)
            if left >= least:
                shared |= {at: shared.get(at, 0.0) + more for at in said_by}
            elif len(shared) < len(said_by):
                shared |= {at: s + more for at, s in shared.items() if run in _runs(self._said[at])}
            else:
                shared |= {at: shared[at] + more for at in said_by if at in shared}
            left -= more
        likely = {at: s for at, s in shared.items() if 2 * s >= _RESTATED * whole}
        alike = {at: 2 * s / (whole + weighed(_runs(self._said[at]))) for at, s in likely.items()}
        most = max(alike.values(), default=0.0)
        if most < _RESTATED:
            return []
        for other in map(_runs, beside):
            if other and 2 * weighed(runs & other) / (whole + weighed(other)) >= most - _SAME:
                return []
        return [at for at, how in alike.items() if how >= most - _SAME]

    def _quoted(self, written: str, beside: list[str]) -> list[int]:
        """Those a text says nearly as they are, among whatever else it says, and none of what
        is beside it does."""
        for at in range(self._ready, len(self._said)):
            if _told_apart(self._said[at]):
                runs = sorted(_runs(self._said[at]), key=lambda run: (self._in[run], run))
                for run in runs[: len(runs) - math.ceil(_QUOTED * len(runs)) + 1]:
                    self._told_by[run].append(at)
        self._ready = len(self._said)

        def quotes(text: str, said: str) -> bool:
            runs = _runs(said)
            if len(runs & _runs(text)) < _QUOTED * len(runs):
                return False
            return _in_order(said, text) >= _QUOTED * len(said)

        likely = {at for run in _runs(written) for at in self._told_by.get(run, ())}
        return [
            at
            for at in sorted(likely)
            if quotes(written, self._said[at])
            and not any(quotes(text, self._said[at]) for text in beside)
        ]
