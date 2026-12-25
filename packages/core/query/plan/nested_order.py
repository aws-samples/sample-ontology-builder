"""Outer aggregation and ordering supported for an inner numeric CASE."""

import re

from core.query.requested_entity import current_display_words
from core.query.service_choice import person_words
from core.query.spec import QuerySpec

_SORT = r"(?:sort(?:ed)?|order(?:ed)?|rank(?:ed)?)"
_DOWN = r"(?:desc(?:ending)?|(?:from )?(?:highest to lowest|largest to smallest))"
_UP = r"(?:asc(?:ending)?|(?:from )?(?:lowest to highest|smallest to largest))"
_CAP = (
    r"(?:show(?:ing)? (?:up to )?|limit(?: (?:the )?(?:output|results?))? to )([1-9][0-9]*) rows?"
)
_UNSPECIFIED = re.compile(
    rf"(?:please )?(?:{_SORT} (?:the )?(?:results?|rows?|output)|"
    r"(?:show|list|return) (?:the )?top (?:results?|rows?|output))"
)
_ORDER_WORD = re.compile(
    rf"\b(?:{_SORT}|top|bottom|first|last|limit(?:ed)?|alphabet\w*|asc(?:ending)?|desc(?:ending)?|"
    r"highest|lowest|largest|smallest|reverse|alphabetically|chronologically|"
    r"descendingly|ascendingly|tie(?:s)?|a to z|z to a)\b",
)


def supported(spec: QuerySpec, question: str | None) -> bool:
    """A scalar, or a flat grouped aggregate with the exact order requested by the reader."""
    if not spec.measures or any(
        m.aggregation not in {"avg", "sum", "min", "max", "count", "count_distinct"}
        or m.metric
        or m.derive
        or m.labels
        or m.expression
        for m in spec.measures
    ):
        return False
    if not spec.dimensions:
        return not (spec.windows or spec.funnel or spec.during or spec.top_share)
    if spec.sort and (spec.sort.measure is None or spec.sort.then):
        return False
    order = spec.sort or spec.top
    if order is None or order.measure is None or not 0 <= order.measure < len(spec.measures):
        return False
    if spec.top and (spec.top.lowest != order.lowest or spec.top.measure != order.measure):
        return False
    if spec.top_per_group or spec.top_share or spec.windows or spec.during or spec.funnel:
        return False
    label = " ".join(spec.measures[order.measure].label.casefold().split())
    if not label or sum(" ".join(m.label.casefold().split()) == label for m in spec.measures) != 1:
        return False
    if any(" ".join(d.label.casefold().split()) == label for d in spec.dimensions):
        return False
    aggregate = spec.measures[order.measure].aggregation
    names = {
        "avg": ("average", "avg", "mean"),
        "sum": ("total", "sum"),
        "min": ("minimum", "min"),
        "max": ("maximum", "max"),
        "count": ("count", "number"),
        "count_distinct": ("distinct", "unique"),
    }
    if aggregate is None or not set(label.split()).intersection(names[aggregate]):
        return False
    direction = _UP if order.lowest else _DOWN
    measure = re.escape(label)
    chosen = re.compile(
        rf"(?:please )?{_SORT} (?:the (?:results?|rows?) )?by {measure},? {direction}"
    )
    bounded = False
    seen = False
    words = current_display_words(question or "")
    own = person_words()
    if own is not None:
        words = (own,)
    for passage in words:
        # The requested spelling of a sort key can be established here only for
        # these English instructions. A later multilingual ordering instruction
        # must never be silently ignored.
        if any(c.isalpha() and not c.isascii() for c in passage):
            return False
        for clause in re.split(r"[.!?;\n]", passage.casefold()):
            clause = " ".join(clause.split()).strip(" ,")
            if spec.top is None and re.search(
                r"\b(?:only|up to|limit(?:ed)?(?: to)?) [1-9][0-9]* (?:rows?|groups?|results?)\b",
                clause,
            ):
                return False
            if not _ORDER_WORD.search(clause):
                continue
            for text in re.split(r",?\s+and\s+|,\s*(?=(?:sort|order|rank)(?:ed)? by)", clause):
                if chosen.fullmatch(text):
                    seen = True
                elif (cap := re.fullmatch(_CAP, text)) and spec.top and int(cap[1]) == spec.top.n:
                    bounded = True
                elif _UNSPECIFIED.fullmatch(text):
                    continue
                else:
                    return False
    return seen and (spec.top is None or bounded)
