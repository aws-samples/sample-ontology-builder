"""A term matched as a word of a text: at a word boundary (the text's start or end, or a character
that is neither a letter nor a digit of any script), whatever its letters' case. "diabetes" is a
word of "Type 2 diabetes mellitus" and not of "Prediabetes": counting the second as the first
inflates "당뇨병 환자" several times over. A script written without spaces between words (Hangul,
kana, Han) has no such boundary: there a term is matched as contained. One rule for the compiler's
SQL, the SQL other paths wrote and the answer's check of what was matched."""

import re

# Scripts written without spaces between words: their terms are contained, not bounded.
_SPACELESS = re.compile(r"[ᄀ-ᇿ぀-ヿ㄰-㆏㐀-鿿가-힯]")
# A LIKE pattern of one term contained: %term%, no other wildcard in it.
_CONTAINED = re.compile(r"^%([^%_]+)%$")
# The characters a regular expression (Trino's and RE2's alike) reads as syntax.
_SYNTAX = re.compile(r"([\\.^$|?*+()\[\]{}])")
_EDGE = "[^\\p{L}\\p{N}]"


def contained_term(pattern: str) -> str | None:
    """The term a LIKE pattern looks for as contained (%term%), lower case and stripped;
    None for any other pattern (a prefix, a wildcard inside)."""
    found = _CONTAINED.match(pattern)
    term = found.group(1).strip().lower() if found else ""
    return term or None


def bounded(term: str) -> bool:
    """Whether `term` is matched at word boundaries (not in a script without spaces)."""
    return not _SPACELESS.search(term)


def word_pattern(term: str) -> str:
    """The regular expression of `term` as a word of a lower-cased text."""
    escaped = _SYNTAX.sub(r"\\\1", term.lower())
    return f"(^|{_EDGE}){escaped}({_EDGE}|$)"


def is_word_of(term: str, text: str) -> bool:
    """Whether `term` is a word of `text` (contained, in a script without spaces)."""
    term, text = term.lower(), text.lower()
    if not bounded(term):
        return term in text
    for found in re.finditer(re.escape(term), text):
        before = text[found.start() - 1] if found.start() else ""
        after = text[found.end()] if found.end() < len(text) else ""
        if not (before.isalnum() and before) and not (after.isalnum() and after):
            return True
    return False
