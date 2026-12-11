"""A pydantic ValidationError said by where and how each check failed, never by what was
written. Its own message quotes each failing input (`input_value=...`), and a validator's
words may quote it again: text the model or a person wrote (a term's synonyms, a concept's
name, an answer's section). Logs keep it so (adapters.execution.logs), as does a step that
says an error in its own message (analysis's publish.step_failed); the record_query retry
diagnostic names its fields by the same paths (core.query.intent)."""

import re

from pydantic import ValidationError


def field_path(location: tuple[str | int, ...]) -> str:
    # Validation paths are schema fields and list positions, not values. Do not echo
    # arbitrary text supplied as an object key or a union discriminator.
    return (
        ".".join(
            str(part)
            if isinstance(part, int) or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", part)
            else "<field>"
            for part in location[:16]
        )
        or "(root)"
    )


def failures(error: ValidationError) -> str:
    """How many checks failed and each one's field path and kind, its input and its words
    left out: `2 validation errors: synonyms [type=list_type]; meaning [type=missing]`."""
    issues = error.errors(include_url=False, include_context=False, include_input=False)
    count = f"{len(issues)} validation error{'' if len(issues) == 1 else 's'}"
    said = "; ".join(f"{field_path(issue['loc'])} [type={issue['type']}]" for issue in issues)
    return f"{count}: {said}" if said else count


def error_text(error: BaseException) -> str:
    """What an error says where it is logged: a ValidationError its `failures`, any other
    error its own message."""
    return failures(error) if isinstance(error, ValidationError) else str(error)
