"""What an agent's final words should not say: the knowledge's internal names.

The model reads ids, table and column names and formulas in its tool results, and needs
them for its next calls. A person reads labels and descriptions. The system prompt asks
for that; this check counts what slipped through, so a prompt change can be measured.
It flags, it never rewrites: a false alarm costs a log line, not an answer.
"""

import json
import re
from collections.abc import Iterable, Iterator
from typing import Any

# snake_case tokens are identifiers in any prose a person would write; a file's name, which
# a document is cited by, is not one.
SNAKE = re.compile(
    r"(?<![\w.])[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+(?![\w])"
    r"(?!\.(?:pdf|txt|md|csv|html?|docx?|xlsx?|pptx?|hwpx?)\b)",
    re.ASCII | re.IGNORECASE,
)
# An aggregate written as a call: count_distinct(id), sum(amount).
FORMULA = re.compile(
    r"\b(?:sum|count|count_distinct|avg|min|max|median|p9[059])\s*\(", re.ASCII | re.IGNORECASE
)
# The knowledge's version number, which says nothing to a reader.
VERSION = re.compile(r"(?:지식|knowledge)\s*(?:버전|version)\s*v?\d+", re.IGNORECASE)
# Keys whose values in a tool result are internal names, wherever they nest.
NAME_KEYS = frozenset(
    {"id", "table", "target_column", "time_column", "column", "divide_by", "from", "to", "name"}
)
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.$-]+", re.ASCII)
RESULT = re.compile(r"^<untrusted_tool_result>\n(.*)\n</untrusted_tool_result>$", re.DOTALL)


def untrusted(value: object) -> str:
    """A tool result as the model reads it, decoded again by `tool_results`."""
    # Escaping prevents a document from closing this boundary by spelling the delimiter.
    text = json.dumps(value, ensure_ascii=False, allow_nan=False)
    text = text.replace("<", "\\u003c").replace(">", "\\u003e")
    return f"<untrusted_tool_result>\n{text}\n</untrusted_tool_result>"


def _names(value: Any, out: set[str]) -> None:
    if isinstance(value, dict):
        # A document's name is what a person calls it, and what the answer cites.
        document = "media_type" in value
        for key, item in value.items():
            if key in NAME_KEYS and isinstance(item, str) and not (document and key == "name"):
                out.add(item)
            _names(item, out)
    elif isinstance(value, list):
        for item in value:
            _names(item, out)


def tool_results(messages: Iterable[dict[str, Any]]) -> Iterator[Any]:
    """Each tool result the turn's transcript holds, decoded from its untrusted block."""
    for message in messages:
        if message.get("role") != "user":
            continue
        for block in message.get("content", []):
            for part in (block.get("toolResult") or {}).get("content", []):
                matched = RESULT.match(str(part.get("text", "")))
                if not matched:
                    continue
                try:
                    yield json.loads(matched.group(1))
                except ValueError:
                    continue


def names_read(messages: Iterable[dict[str, Any]]) -> set[str]:
    """The internal names the turn's tool results carried. Only ones shaped like
    identifiers (a dot or an underscore in them) count: a plain word such as a column
    named 'day' is also a word a person may say."""
    found: set[str] = set()
    for result in tool_results(messages):
        _names(result, found)
    return {n for n in found if IDENTIFIER.fullmatch(n) and ("." in n or "_" in n)}


def leaks(text: str, names: Iterable[str] = ()) -> list[str]:
    """The internal names, formulas and version numbers the text says, each once."""
    said: list[str] = []
    for name in sorted(set(names), key=len, reverse=True):
        if re.search(rf"(?<![A-Za-z0-9_.]){re.escape(name)}(?![A-Za-z0-9_])", text) and not any(
            name in s for s in said
        ):
            said.append(name)
    said += [m for m in SNAKE.findall(text) if not any(m in s for s in said)]
    said += [m.group(0) for m in FORMULA.finditer(text) if m.group(0).rstrip("( ") not in said]
    said += [m.group(0) for m in VERSION.finditer(text)]
    return list(dict.fromkeys(said))
