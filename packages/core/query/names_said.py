"""Where a text says any of many names, at one pass of it however many they are: what a text
tells a person kept to some rows of the others (row_values), and the longer names of the
knowledge it says there instead.

A name in Latin letters is said as a word of its own, in any letters ("west", in no "Lowest");
one of another alphabet wherever it is written, for its particles and compounds are written
onto it ("제주점은"), its spacing aside when it is SPACED letters or more (linking.said). A
code, a value as a column stores it, is a name too, but one of three Latin letters or fewer
only as it is written, small or capital ("IN", in no sentence's "in")."""

import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable
from functools import cached_property, lru_cache
from os.path import commonprefix

# A word of other letters this long is said however it is spaced: Korean is written
# both ways ("주요국가", "주요 국가"); a shorter one only as written ("가입" is in no
# "추가 입력").
SPACED = 4

# Korean particles attached to a word, also used in grounding._spans.
KOREAN_PARTICLE = r"(?:은|는|이|가|을|를|의|에서|에|으로|로|와|과|도|만)"
_SHORT_CODE = 3
# Hiragana between Japanese names serves as a word boundary. Adjacent ideographs
# and katakana can still be part of a longer name.
_JAPANESE_NAME = re.compile(r"[々ァ-ヺー\u3400-\u9fff\uf900-\ufaff]")


def explicit_code(value: str, text: str) -> bool:
    """A stored value the reader wrote. Unlike Names (used to hide possible mentions),
    this cannot accept parts of a longer name or changes in spacing or punctuation.
    Keep identifiers and short codes case sensitive, even beside a particle."""
    if not value.strip():
        return False
    literal = re.escape(value)
    if value.isascii() and len(value) > _SHORT_CODE and value.isalpha():
        literal = f"(?ai:{literal})"
    before, after = r"(?<![\w.-])", r"(?![\w.-])"
    if _JAPANESE_NAME.fullmatch(value[0]):
        before = rf"(?:{before}|(?<=[ぁ-ゖ]))"
    if _JAPANESE_NAME.fullmatch(value[-1]):
        after = rf"(?:{after}|(?=[ぁ-ゖ]))"
    return re.search(rf"{before}{literal}{KOREAN_PARTICLE}?{after}", text) is not None


# Latin letters, with their marks, and digits.
_LATIN = r"A-Za-z0-9\u00c0-\u00d6\u00d8-\u00f6\u00f8-\u024f\u1e00-\u1eff"
_IN_LATIN = re.compile(rf"(?:[{_LATIN}]|[\W_])+")
# The words looked through at once for those that say a name (Names.said_in).
_AT_ONCE = 200


def in_latin(word: str) -> bool:
    return _IN_LATIN.fullmatch(word) is not None


def _any_of(words: Iterable[str], deep: int = 16) -> str:
    """A pattern of any of the words, the longest first, what they begin with alike written
    once (as deep as `deep` beginnings within one another); a space, any spacing."""
    alike: dict[str, list[str]] = defaultdict(list)
    for word in sorted(words, reverse=True):
        alike[word[:1]].append(word)
    found = []
    for these in alike.values():
        if len(these) == 1 or not deep:
            found += [_written(word) for word in these]
            continue
        begun = commonprefix(these)
        found.append(_written(begun) + _any_of([w[len(begun) :] for w in these], deep - 1))
    return f"(?:{'|'.join(found)})"


def _written(part: str) -> str:
    return re.escape(part).replace(r"\ ", r"\s+")


class Names:
    """Names looked for in texts: whether one says any (`said`), and where (`places`)."""

    def __init__(self, names: Iterable[str], codes: Iterable[str] = ()) -> None:
        short, latin, other, spaced = set[str](), set[str](), set[str](), set[str]()
        longer = []
        for code in codes:
            code = " ".join(code.split())
            if code and in_latin(code) and len(code) <= _SHORT_CODE:
                short.add(code)
            else:
                longer.append(code)
        for given in (*names, *longer):
            name = " ".join(given.lower().split())
            if not name:
                continue
            if in_latin(name):
                latin.add(name)
                continue
            other.add(name)
            if len(plain := name.replace(" ", "")) >= SPACED:
                spaced.add(plain)
        alone = (rf"(?<![{_LATIN}])", rf"(?![{_LATIN}])")
        self._of = {
            kind: _any_of(some).join(alone if kind in ("short", "latin") else ("", ""))
            for kind, some in (
                ("short", short), ("latin", latin), ("other", other), ("spaced", spaced),
            )
            if some
        }  # fmt: skip

    @cached_property
    def _searched(self) -> dict[str, re.Pattern[str]]:
        return {kind: re.compile(pattern) for kind, pattern in self._of.items()}

    @cached_property
    def _placed(self) -> dict[str, re.Pattern[str]]:
        # Looked ahead for, so that one is found at every letter it begins at.
        return {kind: re.compile(f"(?=({pattern}))") for kind, pattern in self._of.items()}

    def said(self, text: str) -> bool:
        """Whether the text says any of them."""
        low = text.lower()
        for kind, pattern in self._searched.items():
            of = text if kind == "short" else "".join(low.split()) if kind == "spaced" else low
            if pattern.search(of):
                return True
        return False

    def said_in(self, words: Iterable[str]) -> frozenset[str]:
        """Those of the words that say any of them."""
        given, found = list(words), set[str]()
        for i in range(0, len(given), _AT_ONCE):
            some = given[i : i + _AT_ONCE]
            if self.said("\0".join(some)):
                found |= {word for word in some if self.said(word)}
        return frozenset(found)

    def places(self, text: str) -> list[tuple[int, int]]:
        """Where the text says one: from which letter to which, the longest from each."""
        low = text.lower()
        if len(low) != len(text):  # a letter whose small one is two: left as it is written
            low = "".join(c.lower() if len(c.lower()) == 1 else c for c in text)
        found = []
        for kind, pattern in self._placed.items():
            if kind != "spaced":
                found += [m.span(1) for m in pattern.finditer(text if kind == "short" else low)]
                continue
            at = [i for i, c in enumerate(low) if not c.isspace()]
            plain = "".join(low[i] for i in at)
            found += [(at[m.start(1)], at[m.end(1) - 1] + 1) for m in pattern.finditer(plain)]
        return found

    def named(self, text: str) -> bool:
        """Whether the text is one of them and nothing more."""
        text = text.strip()
        return bool(text) and (0, len(text)) in self.places(text)

    def joined(self, word: str) -> bool:
        """Whether a word that says one says it only as a part of a longer word, written onto
        more letters ("영업일", not "영업 부서"): never one in Latin letters."""
        return all(
            not in_latin(word[a:b]) and (word[a - 1 : a].isalpha() or word[b : b + 1].isalpha())
            for a, b in self.places(word)
        )


def said_at(word: str, text: str) -> list[tuple[int, int]]:
    """Where a text says one word of another alphabet (Names.places, of one looked for once)."""
    word, low, found = " ".join(word.lower().split()), text.lower(), []
    at = range(len(low))
    if len(plain := word.replace(" ", "")) >= SPACED:
        at = [i for i, c in enumerate(low) if not c.isspace()]
        word, low = plain, "".join(low[i] for i in at)
    start = low.find(word) if word and len(text.lower()) == len(text) else -1
    while start >= 0:
        found.append((at[start], at[start + len(word) - 1] + 1))
        start = low.find(word, start + 1)
    return found


@lru_cache(maxsize=64)
def names_said(names: frozenset[str], codes: frozenset[str] = frozenset()) -> Names:
    return Names(names, codes)


# Between two letters a hyphen is how a name is spelt, as a space is (written-off, written off).
_HYPHEN = re.compile(r"(?<=[^\W\d_])[-\u2010\u2011](?=[^\W\d_])")


def _spelt(text: str) -> str:
    return " ".join(_HYPHEN.sub(" ", unicodedata.normalize("NFKC", text)).casefold().split())


def _forms(name: str) -> list[str]:
    """A name as a text may write it: in Latin letters, one of many ("write-offs") too."""
    name = _spelt(name)
    return [name + end for end in ("", "s", "es")] if in_latin(name) else [name]


def spellings(name: str) -> set[str]:
    """A name as `said_alone` tells it from another: its case, width, hyphens and spacing aside."""
    return {form.replace(" ", "") for form in _forms(name)}


def said_alone(names: Iterable[str], text: str) -> set[str]:
    """What a text says of the names, each as `spellings` has it: not one that it writes only
    within a longer one of them ("처리" of "손실처리한", "off" of "written-off"), which is another
    name."""
    forms = {form for name in names for form in (*_forms(name), *spellings(name))}
    text = _spelt(text)
    places = {*names_said(frozenset(forms)).places(text)}
    return {
        text[a:b].replace(" ", "")
        for a, b in places
        if not any(c <= a and b <= d and (c, d) != (a, b) for c, d in places)
    }
