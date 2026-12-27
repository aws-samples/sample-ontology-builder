"""A list or an object of a tool's input that came as text: its brackets miscounted.

A writer of a deep figure now and then closes one bracket too many or too few ("otherwise":
{"number": 0}}}}), and the field that was to be a list comes as text no reader of JSON takes
(2026-12-27: 40 of 2,222 recorded readings of a question; every field that came as text was
miscounted so). Sent back for it, the whole spec was written again, 13 s at the median.

What such text holds the rest of it says. Each name stands in an object the tool's schema gives
that name to, once, and a run of brackets ends where what follows can come: a name in an object,
a value in a list, nothing at the end. Of the ways to write it so that the tool takes, the one
with the fewest brackets added or left out is what was written. Two as near are, or none: the
text is what it was, and is sent back as before. Nothing but a bracket is ever added or left
out: no name, no value, no order of them.
"""

import heapq
import itertools
import json
import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, replace
from typing import Any

from core.query.execution_trace import mark

# The most brackets added or left out, over all the text of one answer.
MOST_BRACKETS = 3
# The most steps taken reading a text, and answers tried of what the texts may hold: past
# either they are what they were (_TooMany).
_MOST_STEPS = 60_000
_MOST_TRIED = 400

_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|[\[\]{},:]|[^\s"\[\]{},:]+', re.DOTALL)
_CLOSES = {"{": "}", "[": "]"}
_KINDS = {"{": "object", "[": "array"}

type _Shapes = tuple[Mapping[str, Any], ...]


class _TooMany(Exception):
    """There are more ways to write a text than are looked at."""


def read_as_lists[Read](
    given: dict[str, Any], schema: Mapping[str, Any], taken: Callable[[dict[str, Any]], Read | None]
) -> dict[str, Any]:
    """`given` with each field `schema` takes as a list or an object that holds text of one
    read as what the text holds, by the one way of writing them with the fewest brackets added
    or left out that is `taken` (what the tool reads of an input, None for one it does not
    take); else `given` as it is."""
    shapes = _Schema(schema)
    texts: dict[str, _Text] = {}
    for name, value in given.items():
        kind = _KINDS.get(value.lstrip()[:1]) if isinstance(value, str) else None
        held = shapes.named(shapes.whole, name) if kind else ()
        if any(one.get("type") == kind for one in held):
            texts[name] = _Text(value, held, shapes)
    try:
        return _nearest(given, texts, taken) if texts else given
    except _TooMany:
        return given


def _nearest[Read](
    given: dict[str, Any],
    texts: Mapping[str, _Text],
    taken: Callable[[dict[str, Any]], Read | None],
) -> dict[str, Any]:
    """`given` with its texts as the one nearest writing of them that is `taken` holds them."""
    tried = 0
    for brackets in range(MOST_BRACKETS + 1):
        found: list[tuple[Read, dict[str, Any]]] = []
        for shares in _shares(brackets, len(texts)):
            each = [text.by(share) for text, share in zip(texts.values(), shares, strict=True)]
            for together in itertools.product(*each):
                tried += 1
                if tried > _MOST_TRIED:
                    raise _TooMany
                candidate = {**given, **dict(zip(texts, together, strict=True))}
                read = taken(candidate)
                if read is not None and all(read != other for other, _ in found):
                    found.append((read, candidate))
        if len(found) == 1:
            mark("text_lists.read", fields=sorted(texts), brackets=brackets)
            return found[0][1]
        if found:
            return given
    return given


def _shares(brackets: int, texts: int) -> Iterator[tuple[int, ...]]:
    """Each way `texts` texts have `brackets` brackets between them."""
    for shares in itertools.product(range(brackets + 1), repeat=texts):
        if sum(shares) == brackets:
            yield shares


class _Schema:
    """What each part of a tool's input may be."""

    def __init__(self, schema: Mapping[str, Any]) -> None:
        self._parts: Mapping[str, Any] = schema.get("$defs", {})
        self.whole: _Shapes = tuple(self._each(schema))

    def _each(self, shape: Mapping[str, Any]) -> Iterator[Mapping[str, Any]]:
        if (of := shape.get("$ref")) is not None:
            yield from self._each(self._parts[of.rsplit("/", 1)[-1]])
        elif several := shape.get("anyOf") or shape.get("oneOf") or shape.get("allOf"):
            for one in several:
                yield from self._each(one)
        else:
            yield shape

    def named(self, objects: _Shapes, name: str) -> _Shapes:
        """What the value of `name` may be, in an object of one of these shapes."""
        fields = (one.get("properties", {}).get(name) for one in objects)
        return tuple(x for field in fields if field is not None for x in self._each(field))

    def listed(self, lists: _Shapes) -> _Shapes:
        """What an item may be, of a list of one of these shapes."""
        return tuple(x for one in lists for x in self._each(one.get("items", {})))


@dataclass(frozen=True, slots=True)
class _Open:
    """An object or a list not closed yet: what it may be, the names it holds so far, and
    what it stands in."""

    bracket: str
    shapes: _Shapes
    within: _Open | None
    names: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class _At:
    """How far a text is read: the token to read next, what is open there, and each run of
    brackets before it as it is read (its first token, the one after it, what it closes)."""

    token: int
    open: _Open | None = None
    runs: tuple[tuple[int, int, str], ...] = ()


class _Text:
    """The ways to write one text, by how many brackets each adds or leaves out."""

    def __init__(self, text: str, shapes: _Shapes, schema: _Schema) -> None:
        self._tokens: list[str] = _TOKEN.findall(text)
        self._shapes, self._schema = shapes, schema
        self._order = itertools.count()
        self._todo: list[tuple[int, int, _At]] = [(0, next(self._order), _At(0))]
        self._found: dict[int, dict[str, Any]] = {}
        self._steps = 0
        # Of brackets alone it says nothing: "[" is no list of nothing, but one not written.
        self._says = any(token not in "[]{},:" for token in self._tokens)

    def by(self, brackets: int) -> list[Any]:
        """What it holds, by each way to write it with `brackets` brackets added or left out."""
        if brackets and not self._says:
            return []
        while self._todo and self._todo[0][0] <= brackets:
            if self._steps > _MOST_STEPS:
                raise _TooMany
            so_far, _, at = heapq.heappop(self._todo)
            here = self._to_a_run(at)
            if here is not None:
                self._close(here, so_far)
        return list(self._found.get(brackets, {}).values())

    def _close(self, here: _At, so_far: int) -> None:
        """Goes on from a run of brackets (or none, where one may be left out) by each number
        of what is open that it may close."""
        end = here.token
        while end < len(self._tokens) and self._tokens[end] in "]}":
            end += 1
        run = "".join(self._tokens[here.token : end])
        opened, closed = here.open, ""
        while True:
            brackets = so_far + _apart(run, closed)
            read = replace(
                here, token=end, open=opened, runs=(*here.runs, (here.token, end, closed))
            )
            if end == len(self._tokens):
                if opened is None and (value := self._written(read)) is not None:
                    held = self._found.setdefault(brackets, {})
                    held.setdefault(json.dumps(value, sort_keys=True), value)
            elif self._tokens[end] == "," and opened is not None and brackets <= MOST_BRACKETS:
                following = replace(read, token=end + 1)
                heapq.heappush(self._todo, (brackets, next(self._order), following))
            if opened is None:
                return
            closed += _CLOSES[opened.bracket]
            opened = opened.within

    def _to_a_run(self, at: _At) -> _At | None:
        """`at` read on to where something may be closed: a bracket closing, the comma before
        the next name or value, the end; None where what is written cannot stand there."""
        tokens, i, opened = self._tokens, at.token, at.open
        listing = opened is not None and opened.bracket == "["
        value = (
            self._shapes
            if opened is None
            else self._schema.listed(opened.shapes)
            if listing
            else ()
        )
        while i < len(tokens) and tokens[i] not in "]},":
            self._steps += 1
            token = tokens[i]
            if opened is not None and opened.bracket == "{" and not value:
                # A name of it, and what stands beside the name.
                name = _said(token)
                kept = tuple(one for one in opened.shapes if name in one.get("properties", {}))
                if tokens[i + 1 : i + 2] != [":"] or not kept or name in opened.names:
                    return None
                opened = replace(opened, shapes=kept, names=opened.names | {name})
                value, i = self._schema.named(kept, name), i + 2
            elif token in _KINDS:
                shapes = tuple(one for one in value if one.get("type") == _KINDS[token])
                if not shapes:
                    return None
                opened, i = _Open(token, shapes, opened), i + 1
                value = self._schema.listed(shapes) if token == "[" else ()
            else:
                i += 1
        return replace(at, token=i, open=opened)

    def _written(self, read: _At) -> Any:
        """What the text holds with each run of brackets written as it is read; None for no
        JSON of an object or a list."""
        out: list[str] = []
        done = 0
        for start, end, closed in read.runs:
            out += [*self._tokens[done:start], closed]
            done = end
        try:
            return json.loads(" ".join([*out, *self._tokens[done:]]))
        except ValueError:
            return None


def _said(token: str) -> Any:
    """What a token that is no bracket writes; None for one that is no JSON."""
    try:
        return json.loads(token)
    except ValueError:
        return None


def _apart(run: str, closed: str) -> int:
    """How many brackets are added to a run or left out of it to write `closed`."""
    before = list(range(len(closed) + 1))
    for i, one in enumerate(run, 1):
        now = [i]
        for j, other in enumerate(closed, 1):
            same = before[j - 1] if one == other else len(run) + len(closed)
            now.append(min(before[j] + 1, now[j - 1] + 1, same))
        before = now
    return before[-1]
