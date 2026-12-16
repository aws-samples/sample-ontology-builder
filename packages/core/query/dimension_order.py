"""A displayed dimension explicitly named in a person's ordering instruction."""

import re

from core.query.requested_entity import current_display_words
from core.query.spec import DimensionOrder, QuerySpec

_ORDER = re.compile(
    r"(?:please )?(?:sort(?:ed)?|order(?:ed)?)"
    r"(?: (?:the )?(?:results|rows|groups|output|report|them))?"
    r" by (?:the )?(?P<label>[\w -]+?)(?: (?:from |in )?"
    r"(?P<direction>lowest to highest|highest to lowest|(?:ascending|descending)(?: order)?))?",
    re.IGNORECASE,
)


_LOCAL_ORDER = re.compile(
    r"(?P<label>[\w -]+?)(?:\s*기준으로|\s*기준|을|를|의|の|を)?\s*"
    r"(?P<direction>오름차순|내림차순|昇順|降順)"
    r"(?:으로|で)?\s*(?:정렬(?:해\s*주(?:세요|십시오)|해줘|하세요)?|並べ替え(?:てください|る)?)?"
)
_MENTIONS_ORDER = re.compile(
    r"\b(?:sort|order|sorted|ordered|sorting|ordering)\b|정렬|오름차순|내림차순|昇順|降順|並べ替え",
    re.I,
)


def requested_dimension_order(
    question: str, spec: QuerySpec, previous: QuerySpec | None = None
) -> DimensionOrder | None:
    if (
        spec.newest_period_first
        or not spec.dimensions
        or not spec.answerable
        or spec.top_per_group
        or spec.top_share
        or spec.funnel
    ):
        return None
    words = current_display_words(question)
    if not words:
        return None
    for turn in reversed(words):
        clauses = re.split(r"[.!?;。\uff01\uff1f\n]", turn)
        for clause in reversed(clauses):
            if not _MENTIONS_ORDER.search(clause):
                continue
            # A current instruction can replace an earlier order. Where its target
            # or direction is ambiguous, leave the authored order alone.
            parts = re.split(r",\s*and\s+|\s+and\s+(?=sort\b|order\b)", clause.strip(), flags=re.I)
            final = parts[-1].strip()
            # A trailing participial phrase can specify how the returned rows are sorted.
            if re.match(r"^(?:return|show|list|display)\b", final, re.I):
                final = re.split(r",\s*(?=(?:sorted|ordered) by )", final, maxsplit=1, flags=re.I)[
                    -1
                ]
            found = _ORDER.fullmatch(final) or _LOCAL_ORDER.fullmatch(final)
            if found is None or re.search(
                r'["“”]|\b(?:if|suppose|example|instead of|never|not|unless)\b', clause, re.I
            ):
                return None
            label = found["label"].strip().casefold()
            indexes = [i for i, d in enumerate(spec.dimensions) if d.label.casefold() == label]
            if len(indexes) == 1 and not any(m.label.casefold() == label for m in spec.measures):
                return DimensionOrder(
                    dimension=indexes[0],
                    descending=(found["direction"] or "ascending")
                    .lower()
                    .startswith(("highest", "descending", "내림차순", "降順")),
                )
            return None
    if previous is None or previous.dimension_order is None or spec.sort:
        return None
    saved = previous.dimension_order
    if saved.dimension >= len(previous.dimensions):
        return None
    earlier = previous.dimensions[saved.dimension]
    matches = [i for i, member in enumerate(spec.dimensions) if member == earlier]
    return saved.model_copy(update={"dimension": matches[0]}) if len(matches) == 1 else None
