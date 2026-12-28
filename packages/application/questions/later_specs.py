"""What a later release stored in a shape this one does not know.

A release put back reads what the one after it kept. An answer is stored with its
specification, and a later release writes specifications this one has no words for: the
question is one record, so it would not be read at all, nor the conversation, the list or
the confirmed answers it is one of. It is read without that specification. Its words, its
SQL and its rows are whole, and a follow-up is answered from its SQL. What was left out
stays with the record and is written back as it was: the later release finds it again."""

import json
import logging
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ValidationError

log = logging.getLogger(__name__)

# The fields that hold a specification, or a record around one (Answer, VerifiedQuery,
# CaseResult).
SPECIFICATIONS = ("spec", "written", "plan_crash")

# What a record was read without, each by where it stands in the stored one.
type Unread = dict[tuple[int | str, ...], Any]


def _specification(at: tuple[int | str, ...]) -> tuple[int | str, ...] | None:
    """Where the specification that an unread field belongs to stands; None: none's."""
    first = next((i for i, name in enumerate(at) if name in SPECIFICATIONS), None)
    return at[: first + 1] if first is not None else None


def read[M: BaseModel](validated: Callable[[str], M], body: str) -> tuple[M, Unread]:
    """The stored record as `validated` reads it, and each specification it is read without.
    A record that cannot be read for anything else is refused as before."""
    unread: Unread = {}
    try:
        return validated(body), unread
    except ValidationError as error:
        data = json.loads(body)
        for problem in error.errors(include_url=False, include_context=False, include_input=False):
            at = _specification(problem["loc"])
            if at is None:
                raise
            if at not in unread:
                holder = data
                for name in at[:-1]:
                    holder = holder[name]
                unread[at] = holder.pop(at[-1])
                if at[-1] == "spec" and holder.get("written") is not None:
                    # As its writer wrote it, without what the code settled in it: read
                    # alone, it would be shown for what was computed.
                    unread[(*at[:-1], "written")] = holder.pop("written")
    found = validated(json.dumps(data, ensure_ascii=False))
    log.warning(
        "stored.specification_unread %s",
        json.dumps({"record": type(found).__name__, "fields": [str(at[-1]) for at in unread]}),
    )
    return found, unread
