"""Resolve an author's JSON-list claim against a person's explicit text request."""

import re

from core.query.requested_entity import current_display_words
from core.query.spec import QuerySpec

_TEXT = re.compile(r"\b(?:a |one )?(?:single )?comma[- ]separated (?:text|string)\b", re.I)
_CONFLICT = re.compile(
    r"\b(?:json|instead|except|do not|don't|never|example|no longer|rather than|"
    r"without spaces?|no spaces?|raw|exact separator|keep the original)\b",
    re.I,
)


def confirmed_text_spec(spec: QuerySpec, question: str) -> QuerySpec:
    if len(spec.outputs) != 1 or len(spec.measures) != 1 or spec.dimensions:
        return spec
    output = spec.outputs[0]
    measure = spec.measures[0]
    if (
        output.form != "list"
        or output.keys
        or output.needs
        or measure.aggregation != "list"
        or measure.separator not in (",", ", ")
        or not output.column
        or output.column != measure.label
    ):
        return spec
    words = current_display_words(question)
    if (
        not words
        or not _TEXT.search(words[0])
        or not _TEXT.search(output.asked)
        or any(_CONFLICT.search(w) for w in words)
        or any(
            re.search(r"\b(?:list|string|format|separator|array|comma)\b", w, re.I)
            for w in words[1:]
        )
    ):
        return spec
    return spec.model_copy(update={"outputs": [output.model_copy(update={"form": "value"})]})
