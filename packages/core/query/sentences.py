"""Where the sentences of a text are.

A model's explanation is held to what was counted a sentence at a time: one that names a word of
the spec, or a day that was not read, goes, and the others stay. Japanese and Chinese put no
space after the mark that ends a sentence, so a text read by its spaces was one sentence, and
went or stayed whole.
"""

import re
from collections.abc import Callable, Iterable

# After its mark: with a space where the script writes one (a point is also a number's, and a
# name's), with none after an ideographic full stop and after the Korean ending that takes one.
# Not where the mark is within a quotation that goes on, nor between two marks.
_END = re.compile(
    r"(?<=[.!?])\s+"
    r"|(?<=[\u3002\uff01\uff1f])(?![\u3002\uff01\uff1f!?\u300d\u300f\uff09)\]\u3011\u201d\u2019])\s*"
    r"|(?<=\ub2e4\.)(?![.\d)\]\u201d\u2019\"'])\s*"
    r"|\s*\n\s*"
)


def sentences(text: str) -> list[tuple[int, int]]:
    """Where each sentence of the text starts and ends, its mark with it and the space between
    two of them with neither."""
    found, at = [], len(text) - len(text.lstrip())
    for end in _END.finditer(text):
        if end.start() >= at and text[at : end.start()].strip():
            found.append((at, end.start()))
        at = max(at, end.end())
    if text[at:].strip():
        found.append((at, at + len(text[at:].rstrip())))
    return found


def of(text: str, kept: Iterable[tuple[int, int]]) -> str:
    """The sentences of the text that are `kept`, one after another: a space before each that had
    any before it, and none before one that had none."""
    said = ""
    for start, end in kept:
        apart = " " if said and text[start - 1].isspace() else ""
        said += apart + text[start:end]
    return said


def without(text: str, gone: Callable[[str], bool]) -> str:
    """The text without each of its sentences that is `gone`."""
    return of(text, ((a, b) for a, b in sentences(text) if not gone(text[a:b])))
