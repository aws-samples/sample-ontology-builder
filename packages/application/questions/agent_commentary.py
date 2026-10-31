"""A first-party tool's short public action note, separate from its MCP arguments."""

import re
import unicodedata
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from application.questions.agent_models import AgentTurn

FIELD = "commentary"
MAX_CHARACTERS = 400
DESCRIPTION = (
    "Brief public next-action sentence as directed by the system. Preserve the user's "
    "period words; do not resolve dates, add criteria, or state results."
)


def schema() -> dict[str, Any]:
    return {
        "type": "string",
        "minLength": 1,
        "maxLength": MAX_CHARACTERS,
        "pattern": r"^(?=.*\S)[^\r\n]+$",
        "description": DESCRIPTION,
    }


def offered(schemas: list[dict[str, Any]], name: str) -> bool:
    return any(
        tool.get("toolSpec", {}).get("name") == name
        and FIELD in tool["toolSpec"].get("inputSchema", {}).get("json", {}).get("properties", {})
        for tool in schemas
    )


def spoken(turn: AgentTurn) -> bool:
    return any(
        line.source == "agent" and line.kind == "preface" and line.text.strip()
        for line in turn.narration
    )


def valid(value: object) -> bool:
    return (
        isinstance(value, str)
        and bool(value.strip())
        and len(value) <= MAX_CHARACTERS
        and not any(ord(character) < 32 or ord(character) == 127 for character in value)
    )


_NUMBER = re.compile(r"\d+(?:[,\.]\d+)*")
_CALENDAR = re.compile(
    r"(?<!\d)\d{4}\s*(?:[-/.]\s*\d{1,2}(?:\s*[-/.]\s*\d{1,2})?|"
    r"[년年](?:\s*\d{1,2}\s*[월月](?:\s*\d{1,2}\s*[일日])?)?)(?!\d)|"
    r"(?<!\d)\d{1,2}\s*[월月](?:\s*\d{1,2}\s*[일日])?|"
    r"\b(?:January|February|March|April|May|June|July|August|September|October|November|"
    r"December|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|Q[1-4])\b|"
    r"[월화수목금토일]요일|[月火水木金土日]曜日",
    re.IGNORECASE,
)


def grounded(value: object, question: str) -> bool:
    """An action note may repeat explicit literals, never invent numeric/calendar ones.

    This is a narrow pre-research guard, not a semantic interpretation of the sentence.
    Calendar resolution belongs to the data engine; an omitted note is repaired, not
    rewritten into a new sentence by the host. User-provided IDs/counts remain allowed.
    """
    if not valid(value):
        return False
    assert isinstance(value, str)
    text = unicodedata.normalize("NFKC", value)
    original = unicodedata.normalize("NFKC", question)

    def numbers(words: str) -> set[str]:
        return {found.replace(",", "") for found in _NUMBER.findall(words)}

    if not numbers(text) <= numbers(original):
        return False

    def calendars(words: str, *, note: bool) -> set[str]:
        return {
            re.sub(r"\s+", "", found).casefold()
            for found in _CALENDAR.findall(words)
            # Lowercase 'may' is commonly a modal verb, not a month literal.
            if not (note and found == "may")
        }

    return calendars(text, note=True) <= calendars(original, note=False)


def execution_schema(source: dict[str, Any]) -> dict[str, Any]:
    """Strip only the private note; the shared tool's original argument contract stays."""
    return {
        **source,
        "properties": {
            key: value for key, value in source.get("properties", {}).items() if key != FIELD
        },
        "required": [key for key in source.get("required", []) if key != FIELD],
    }
