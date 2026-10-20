"""The agent transcript's size budget: each tool result shortened where it is cut, older
results compacted when the transcript nears its bound, and what was gathered when it
cannot be brought back under it.

The bound (AgentLimits.context_bytes) is a wire size. A result is shortened by structure
(a list's tail, a long text's end) so that what the model still reads is valid data with
its ids, and every cut says where it is. Compaction replaces the oldest results first and
goes well below the trigger, so it happens rarely in a turn and a cached transcript prefix
is rewritten once from the oldest compacted result, not on every model call.
"""

import json
from collections.abc import Iterable
from copy import deepcopy
from typing import Any

from application.questions.agent_choices import grounds_of
from application.questions.agent_words import RESULT, tool_results, untrusted

# Compaction starts above this share of the bound and goes down to the lower share.
COMPACT_AT = 0.8
COMPACT_TO = 0.6
# Keys a shortened result never cuts: what it is, its resource and a person's choice.
KEPT_WHOLE = frozenset(
    {"status", "question_id", "uri", "tool_error", "clarification", "host_truncated"}
)
# What a compacted data answer keeps of its message: enough to answer from it.
KEPT_MESSAGE = 2000
SHORTENED = (
    "Shortened by the host to fit the context. Each cut says where it is and how much "
    "was kept; the uri, when present, holds the complete result."
)
COMPACTED = (
    "An earlier tool result, compacted by the host to save context. Its references are "
    "kept; call the tool again if its details are needed."
)


def size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False).encode())


def _largest(value: Any, path: str) -> tuple[Any, Any, str] | None:
    """The biggest list or text in `value` that can be cut, as (container, key, path)."""
    best: tuple[int, Any, Any, str] | None = None

    def visit(container: Any, key: Any, item: Any, at: str) -> None:
        nonlocal best
        cuttable = (isinstance(item, str) and len(item) > 200) or (
            isinstance(item, list) and len(item) > 1
        )
        found = size(item) if cuttable else 0
        if found and (best is None or found > best[0]):
            best = (found, container, key, at)
        if isinstance(item, dict):
            for inner, child in item.items():
                visit(item, inner, child, f"{at}.{inner}" if at else str(inner))
        elif isinstance(item, list):
            for index, child in enumerate(item):
                visit(item, index, child, f"{at}[{index}]")

    if isinstance(value, dict):
        for key, item in value.items():
            if key in KEPT_WHOLE:
                continue
            visit(value, key, item, f"{path}{key}")
    return None if best is None else best[1:]


def model_result(value: dict[str, Any], maximum: int) -> dict[str, Any]:
    """A tool result within `maximum` bytes: lists keep their head and texts their start,
    each cut listed in `host_truncated` with its place and how much was kept."""
    if size(value) <= maximum:
        return value
    shown = deepcopy(value)
    cuts: list[dict[str, Any]] = []
    shown["host_truncated"] = {"note": SHORTENED, "cuts": cuts}
    for _ in range(200):
        over = size(shown) - maximum
        if over <= 0:
            return shown
        found = _largest(shown, "")
        if found is None:
            break
        container, key, at = found
        item = container[key]
        if isinstance(item, list):
            room = size(item) - over - 2
            kept: list[Any] = []
            for entry in item[:-1]:
                room -= size(entry) + 1
                if room < 0:
                    break
                kept.append(entry)
            # At least one entry is dropped, so every round shrinks the result.
            container[key] = kept
            cut = next((c for c in cuts if c["at"] == at and "of" in c), None)
            if cut is None:
                cuts.append({"at": at, "kept": len(kept), "of": len(item)})
            else:
                cut["kept"] = len(kept)
        else:
            text = str(item)
            # Escaped JSON can take more bytes than the text; the next round cuts again.
            encoded = text.encode()
            kept_text = encoded[: max(0, len(encoded) - max(over, 16))].decode(errors="ignore")
            keep = len(kept_text)
            container[key] = kept_text + "…"
            cut = next((c for c in cuts if c["at"] == at and "of_chars" in c), None)
            if cut is None:
                cuts.append({"at": at, "kept_chars": keep, "of_chars": len(text)})
            else:
                cut["kept_chars"] = keep
    # Nothing left to cut by structure: the start of the encoded result, said as such.
    encoded = json.dumps(value, ensure_ascii=False).encode()
    preview = encoded[: max(0, maximum - 1000)].decode("utf-8", errors="ignore")
    return {
        "status": value.get("status", "completed"),
        "question_id": value.get("question_id"),
        "uri": value.get("uri"),
        "preview": preview,
        "preview_clipped": True,
        "host_truncated": {
            "note": SHORTENED,
            "cuts": [{"at": "", "kept_bytes": len(preview.encode()), "of_bytes": len(encoded)}],
        },
        "coverage": "partial; the resource contains the complete stored result",
    }


def _labels(value: Any, out: dict[str, str]) -> None:
    if isinstance(value, dict):
        refs = ("id", "document_id", "term", "name")
        ref = next((value[k] for k in refs if isinstance(value.get(k), str)), None)
        label = next(
            (value[k] for k in ("label", "title", "name", "document_name") if value.get(k)), None
        )
        if ref and label and ref not in out:
            out[ref] = str(label)[:180]
        for item in value.values():
            _labels(item, out)
    elif isinstance(value, list):
        for item in value:
            _labels(item, out)


def compacted(result: Any) -> dict[str, Any]:
    """What an older tool result keeps once compacted: its status and resource, a data
    answer's message, and the references an option of `clarify` may stand for."""
    if not isinstance(result, dict) or result.get("compacted_by_host"):
        return result if isinstance(result, dict) else {"compacted_by_host": COMPACTED}
    kept: dict[str, Any] = {"compacted_by_host": COMPACTED}
    for key in ("status", "question_id", "uri", "tool_error", "total_rows", "rows_available"):
        if result.get(key) is not None:
            kept[key] = result[key]
    if isinstance(result.get("message"), str) and result["message"]:
        kept["message"] = result["message"][:KEPT_MESSAGE]
    parts = [
        compacted(part)
        for part in result.get("part_results") or []
        if isinstance(part, dict) and part.get("status") == "answered"
    ]
    if parts:
        kept["part_results"] = parts
    labels: dict[str, str] = {}
    _labels(result, labels)
    refs = [
        {**ground.model_dump(exclude_defaults=True), "label": labels.get(ref, "")}
        for ref, ground in grounds_of(result).items()
    ]
    if refs:
        kept["kept_refs"] = refs[:60]
    return kept


def compact(messages: list[dict[str, Any]], over: int, *, keep_last: bool) -> int:
    """Compact tool results, oldest first, until `over` bytes are saved (or none is left):
    the latest batch of results stays whole when `keep_last`. Returns the bytes saved."""
    batches = [
        i
        for i, message in enumerate(messages)
        if message.get("role") == "user"
        and any("toolResult" in block for block in message.get("content", []))
    ]
    if keep_last and batches and batches[-1] == len(messages) - 1:
        batches = batches[:-1]
    saved = 0
    for index in batches:
        for block in messages[index]["content"]:
            if saved >= over:
                return saved
            result = block.get("toolResult")
            if not result:
                continue
            for part in result.get("content", []):
                matched = RESULT.match(str(part.get("text", "")))
                if not matched:
                    continue
                try:
                    decoded = json.loads(matched.group(1))
                except ValueError:
                    continue
                if isinstance(decoded, dict) and decoded.get("compacted_by_host"):
                    continue
                before = len(part["text"].encode())
                part["text"] = untrusted(compacted(decoded))
                saved += before - len(part["text"].encode())
    return saved


def gathered(messages: list[dict[str, Any]]) -> list[str]:
    """The data answers the turn's tool results hold, in the order received: what a turn
    that cannot continue still answers from."""
    found: list[str] = []

    def take(result: Any) -> None:
        if not isinstance(result, dict):
            return
        if result.get("status") == "answered" and str(result.get("message") or "").strip():
            found.append(str(result["message"]).strip())
        for part in result.get("part_results") or []:
            take(part)

    for result in tool_results(messages):
        take(result)
    return list(dict.fromkeys(found))


def read_anything(messages: list[dict[str, Any]]) -> bool:
    """Whether the turn's tool results hold anything to answer from: a result that is
    not an error (a document, a search, a definition or a data answer)."""
    return any(
        isinstance(result, dict)
        and not result.get("tool_error")
        and result.get("status") not in {"failed", "cancelled"}
        for result in tool_results(messages)
    )


def sources_read(messages: list[dict[str, Any]], ids: Iterable[str]) -> list[str]:
    """The names, as tool results gave them, of the documents `ids` the turn read."""
    labels: dict[str, str] = {}
    for result in tool_results(messages):
        _labels(result, labels)
    return list(dict.fromkeys(labels[id] for id in ids if labels.get(id)))
