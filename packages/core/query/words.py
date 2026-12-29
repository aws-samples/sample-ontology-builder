"""A term matched as a word of a text: at a word boundary (the text's start or end, or a character
that is neither a letter nor a digit of any script), whatever its letters' case. "diabetes" is a
word of "Type 2 diabetes mellitus" and not of "Prediabetes": counting the second as the first
inflates "당뇨병 환자" several times over. A script written without spaces between words (Hangul,
kana, Han) has no such boundary: there a term is matched as contained. Nor does it leave a space
beside a number or a word of another script: 2 is a word of "동측 2호", LED of "LED조명". Bounded
by its letters as by any others, "bay 2" was found in no bay of a depot that calls it 2호, and
none of its boxes were counted (2026-12-30). A number is never some digits of a longer one, in any
script: neither 2 nor 2호 is in "동측 12호". One rule for the compiler's SQL, the SQL other paths
wrote and the answer's check of what was matched."""

import re

# Scripts written without spaces between words: their terms are contained, not bounded.
_LETTERS = "[ᄀ-ᇿ぀-ヿ㄰-㆏㐀-鿿가-힯]"
_SPACELESS = re.compile(_LETTERS)
# A LIKE pattern of one term contained: %term%, no other wildcard in it.
_CONTAINED = re.compile(r"^%([^%_]+)%$")
# The characters a regular expression (Trino's and RE2's alike) reads as syntax.
_SYNTAX = re.compile(r"([\\.^$|?*+()\[\]{}])")
_EDGE = f"[^\\p{{L}}\\p{{N}}]|{_LETTERS}"
_NO_DIGIT = "[^\\p{N}]"


def contained_term(pattern: str) -> str | None:
    """The term a LIKE pattern looks for as contained (%term%), lower case and stripped;
    None for any other pattern (a prefix, a wildcard inside)."""
    found = _CONTAINED.match(pattern)
    term = found.group(1).strip().lower() if found else ""
    return term or None


def bounded(term: str) -> bool:
    """Whether `term` is matched at word boundaries (not in a script without spaces)."""
    return not _SPACELESS.search(term)


def by_pattern(term: str) -> bool:
    """Whether SQL reads `term` by a pattern of what may stand beside it (word_pattern), and
    not as contained alone: a word at its boundaries, or a number that is not part of one."""
    return bounded(term) or term[0].isdigit() or term[-1].isdigit()


def word_pattern(term: str) -> str:
    """The regular expression of `term` as a word of a lower-cased text."""
    escaped = _SYNTAX.sub(r"\\\1", term.lower())
    if bounded(term):
        return f"(^|{_EDGE}){escaped}({_EDGE}|$)"
    before = f"(^|{_NO_DIGIT})" if term[0].isdigit() else ""
    after = f"({_NO_DIGIT}|$)" if term[-1].isdigit() else ""
    return f"{before}{escaped}{after}"


def _beside(term: str, text: str) -> list[tuple[str, str]]:
    """The characters before and after each place `text` holds `term` at ("" at its ends)."""
    places = [m.start() for m in re.finditer(f"(?={re.escape(term)})", text)]
    ends = [(at, at + len(term)) for at in places]
    return [(text[:at][-1:], text[end : end + 1]) for at, end in ends]


def in_another_number(term: str, text: str) -> bool:
    """Whether `text` holds `term` only as some digits of longer numbers: 2 in "동측 12호"."""
    beside = _beside(term.lower(), text.lower())
    return bool(beside) and all(
        (term[0].isdigit() and before.isdigit()) or (term[-1].isdigit() and after.isdigit())
        for before, after in beside
    )


def is_word_of(term: str, text: str) -> bool:
    """Whether `term` is a word of `text` (contained, in a script without spaces)."""
    term, text = term.lower(), text.lower()
    if not bounded(term):
        return term in text and not in_another_number(term, text)
    return any(
        not any(c.isalnum() and not _SPACELESS.match(c) for c in beside)
        for beside in _beside(term, text)
    )
