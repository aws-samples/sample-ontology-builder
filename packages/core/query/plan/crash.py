"""What the answer path keeps of the plan's own mistake on a spec, in digests and spec
paths only: no value of the customer's data, no table or column name reaches a log."""

import hashlib
import json
import re
from typing import Any


def digest(value: Any) -> str:
    """A short digest of a value (text, or anything JSON can say)."""
    text = value if isinstance(value, str) else json.dumps(value, default=str, ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


# A refusal's field when it names a place in the spec or a node type (never a value).
_FIELD = re.compile(r"[A-Za-z_]+(\[\d+\])?(\.[A-Za-z_]+(\[\d+\])?)*")


def unplanned_field(field: object) -> str:
    """The field a plan names as not planned yet, when it is a spec path or a node type;
    its digest otherwise, so that a name of the customer's data never reaches the log."""
    text = str(field)
    return text if _FIELD.fullmatch(text) else f"digest:{digest(text)}"
