"""The agent transcript's size budget: each tool result shortened where it is cut, older
results compacted when the transcript nears its bound, and what was gathered when it
cannot be brought back under it.

The bound (AgentLimits.context_bytes) is a wire size. A result is shortened by structure
(a list's tail, a long text's end) so that what the model still reads is valid data with
its ids, and every cut says where it is. Compaction replaces the oldest results first and
goes well below the trigger, so it happens rarely in a turn and a cached transcript prefix
is rewritten once from the oldest compacted result, not on every model call. A small data
answer keeps its rows through the first round (documents and large results go first): an
answer composed after compaction still reads the figures it fetched (a 2-row answer
compacted to its row count left the answer saying it could not see them). Only when that
is not enough are those rows dropped as well.
"""

import json
from collections.abc import Iterable, Iterator
from copy import deepcopy
from typing import Any

from mcp_contract.model_data import compact_split, model_data

from application.questions.agent_choices import grounds_of
from application.questions.agent_words import RESULT, tool_results, untrusted

# Compaction starts above this share of the bound and goes down to the lower share.
COMPACT_AT = 0.8
COMPACT_TO = 0.6
# The least room a new tool result is given; with less, the turn is asked to answer.
MIN_ROOM = 512
# Keys a shortened result never cuts: what it is, its resource and a person's choice.
KEPT_WHOLE = frozenset(
    {"status", "question_id", "uri", "tool_error", "clarification", "host_truncated"}
)
# Lists whose entries are answers of their own, a split question's parts: shortened inside
# an entry, never by leaving one out while anything else can be cut. Cut as the longest list
# they were, a part's 108 bytes of rows went with it while 4 KB of another's notes stayed, and
# the model asked for it again (2026-12-22).
KEPT_ENTRIES = frozenset({"part_results"})
# What explains an answer, beside its figures: cut first where that alone makes the room, so
# that rows are cut only when there are more of them than fit.
EXPLAINS = frozenset({"notes", "evidence", "sql", "reason"})
# What a compacted data answer keeps of its message: enough to answer from it.
KEPT_MESSAGE = 2000
# And of its reason, which says the definitions it was computed by: an answer asked for them
# said it had not been given any (2026-12-31).
KEPT_REASON = 600
# A data answer this small (its complete rows, with their columns) keeps its rows when
# compacted, until compacting everything else is not enough.
KEPT_ROWS = 20
KEPT_ROWS_BYTES = 2000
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


def model_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Project saved tool-result bodies for a model without rewriting the transcript."""
    shown = messages
    for index, message in enumerate(messages):
        if message.get("role") != "user":
            continue
        content = message.get("content", [])
        updated = content
        for block_index, block in enumerate(content):
            result = block.get("toolResult")
            if not isinstance(result, dict):
                continue
            parts = result.get("content", [])
            replaced = parts
            for part_index, part in enumerate(parts):
                matched = RESULT.match(str(part.get("text", "")))
                if matched:
                    try:
                        original = json.loads(matched.group(1))
                    except ValueError:
                        continue
                else:
                    original = part.get("json")
                if not isinstance(original, dict):
                    continue
                projected = model_data(original)
                if projected is original:
                    continue
                if replaced is parts:
                    replaced = list(parts)
                replaced[part_index] = {
                    **part,
                    **({"text": untrusted(projected)} if matched else {"json": projected}),
                }
            if replaced is parts:
                continue
            if updated is content:
                updated = list(content)
            updated[block_index] = {**block, "toolResult": {**result, "content": replaced}}
        if updated is not content:
            if shown is messages:
                shown = list(messages)
            shown[index] = {**message, "content": updated}
    return shown


def _explaining(value: dict[str, Any]) -> int:
    """The bytes of what explains `value` and each of its parts."""
    parts = [p for p in value.get("part_results") or [] if isinstance(p, dict)]
    return sum(size(value[k]) for k in EXPLAINS if k in value) + sum(map(_explaining, parts))


def _largest(
    value: Any, entries: frozenset[str], only: frozenset[str]
) -> tuple[Any, Any, str] | None:
    """The biggest list or text in `value` that can be cut, as (container, key, path): not
    a list of `entries`, but what is in it; of its `only` keys and its parts', when given."""
    best: tuple[int, Any, Any, str] | None = None

    def visit(container: Any, key: Any, item: Any, at: str) -> None:
        nonlocal best
        cuttable = (isinstance(item, str) and len(item) > 200) or (
            isinstance(item, list) and len(item) > 1 and key not in entries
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
            if only and key in KEPT_ENTRIES and isinstance(item, list):
                for index, part in enumerate(item):
                    for inner in sorted(only & set(part)) if isinstance(part, dict) else ():
                        visit(part, inner, part[inner], f"{key}[{index}].{inner}")
            elif not only or key in only:
                visit(value, key, item, str(key))
    return None if best is None else best[1:]


def model_result(value: dict[str, Any], maximum: int) -> dict[str, Any]:
    """A tool result within `maximum` bytes: lists keep their head and texts their start,
    each cut listed in `host_truncated` with its place and how much was kept."""
    value = model_data(value)
    if size(value) <= maximum:
        return value
    if _scoped_parts(value):
        value = compact_split(value)
        if size(value) <= maximum:
            return value
    # A part is left out only where the parts, however short, do not fit together.
    shown = _shortened(value, maximum, KEPT_ENTRIES) or _shortened(value, maximum, frozenset())
    if shown is not None:
        return shown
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


def _scoped_parts(value: dict[str, Any]) -> bool:
    return value.get("status") == "split" and any(
        isinstance(p, dict) and p.get("part_question") for p in value.get("part_results") or []
    )


def _shortened(
    value: dict[str, Any], maximum: int, entries: frozenset[str]
) -> dict[str, Any] | None:
    """`value` cut by structure to `maximum` bytes, no list of `entries` itself; None when
    that is not enough."""
    shown = deepcopy(value)
    cuts: list[dict[str, Any]] = []
    shown["host_truncated"] = {"note": SHORTENED, "cuts": cuts}
    scoped = _scoped_parts(value)
    # First keep the question and explanation together for each calculation.
    # Longer pairs can then give up their tails before we lose entire rows.
    only = EXPLAINS if size(shown) - maximum < _explaining(shown) else frozenset[str]()
    if scoped:
        only = EXPLAINS - {"reason"}
    for _ in range(200):
        over = size(shown) - maximum
        if over <= 0:
            return shown
        found = _largest(shown, entries, only)
        if found is None and only:
            only = (
                frozenset({"reason", "part_question"}) if scoped and "sql" in only else frozenset()
            )
            continue
        if found is None:
            return None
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
            if scoped and key in {"reason", "part_question"} and len(kept_text) < 120:
                kept_text = text[:120]
            keep = len(kept_text)
            container[key] = kept_text + "…"
            cut = next((c for c in cuts if c["at"] == at and "of_chars" in c), None)
            if cut is None:
                cuts.append({"at": at, "kept_chars": keep, "of_chars": len(text)})
            else:
                cut["kept_chars"] = keep
    return None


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


def small_rows(result: dict[str, Any]) -> dict[str, Any] | None:
    """The columns and rows of a data answer small enough to keep when compacted: all its
    rows (none cut), at most KEPT_ROWS of them in KEPT_ROWS_BYTES."""
    rows = result.get("rows")
    if result.get("status") != "answered" or not isinstance(rows, list) or not rows:
        return None
    if len(rows) > KEPT_ROWS or result.get("rows_available", len(rows)) != len(rows):
        return None
    if result.get("next_offset") is not None:
        return None
    shown = {"columns": result.get("columns") or [], "rows": rows}
    return shown if size(shown) <= KEPT_ROWS_BYTES else None


def _rows_dropped(result: dict[str, Any]) -> dict[str, Any]:
    """A compacted result without the rows and the reason it kept (in its parts too)."""
    dropped = ("columns", "rows", "column_schema", "reason")
    kept = {k: v for k, v in result.items() if k not in dropped}
    if isinstance(result.get("part_results"), list):
        kept["part_results"] = [
            _rows_dropped(part) if isinstance(part, dict) else part
            for part in result["part_results"]
        ]
    return kept


def _keeps_rows(result: dict[str, Any]) -> bool:
    """Whether a compacted result still holds what _rows_dropped takes."""
    return bool({"rows", "reason"} & set(result)) or any(
        isinstance(part, dict) and _keeps_rows(part) for part in result.get("part_results") or []
    )


def compacted(result: Any, *, keep_rows: bool = False) -> dict[str, Any]:
    """What an older tool result keeps once compacted: its status and resource, a data
    answer's message (with `keep_rows`, what it was computed by, and its rows when they are
    small), and the references an option of `clarify` may stand for."""
    if not isinstance(result, dict):
        return {"compacted_by_host": COMPACTED}
    result = model_data(result)
    if result.get("compacted_by_host"):
        return result if keep_rows else _rows_dropped(result)
    kept: dict[str, Any] = {"compacted_by_host": COMPACTED}
    # A result cut at its rows shown keeps how many there are (views.row_count_said).
    for key in (
        "status",
        "question_id",
        "uri",
        "tool_error",
        "total_rows",
        "rows_available",
        "data_truncated",
        "row_count",
        # Each numeric column's highest and lowest and each value's count, computed by code
        # (core.query.result_facts): kept so a later answer says them as computed, never
        # from memory of the rows.
        "column_extremes",
        "value_counts",
    ):
        if result.get(key) is not None:
            kept[key] = result[key]
    if isinstance(result.get("message"), str) and result["message"]:
        kept["message"] = result["message"][:KEPT_MESSAGE]
    if keep_rows and result.get("status") == "answered" and result.get("reason"):
        kept["reason"] = str(result["reason"])[:KEPT_REASON]
    if keep_rows and (rows := small_rows(result)):
        kept.update(rows)
    parts = [
        compacted(part, keep_rows=keep_rows)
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


def compact(
    messages: list[dict[str, Any]], over: int, *, keep_last: bool, needed: int | None = None
) -> int:
    """Compact tool results, oldest first, until `over` bytes are saved (or none is left):
    the latest batch of results stays whole when `keep_last`. Small data answers keep their
    rows; only while fewer than `needed` bytes (`over` when not given: what the transcript
    must lose to fit its bound) are saved are their rows dropped too, oldest first, in a
    second round. Returns the bytes saved."""
    batches = [
        i
        for i, message in enumerate(messages)
        if message.get("role") == "user"
        and any("toolResult" in block for block in message.get("content", []))
    ]
    if keep_last and batches and batches[-1] == len(messages) - 1:
        batches = batches[:-1]
    saved = 0
    for keep_rows, goal in ((True, over), (False, over if needed is None else needed)):
        for index in batches:
            for block in messages[index]["content"]:
                if saved >= goal:
                    break
                result = block.get("toolResult")
                if result:
                    saved += _compact_block(result, keep_rows=keep_rows)
    return saved


def _compact_block(result: dict[str, Any], *, keep_rows: bool) -> int:
    saved = 0
    for part in result.get("content", []):
        matched = RESULT.match(str(part.get("text", "")))
        if not matched:
            continue
        try:
            decoded = json.loads(matched.group(1))
        except ValueError:
            continue
        if (
            isinstance(decoded, dict)
            and decoded.get("compacted_by_host")
            and (keep_rows or not _keeps_rows(decoded))
        ):
            continue
        projected = model_data(decoded) if isinstance(decoded, dict) else decoded
        # Context limits count the model projection. Removing old metadata must not
        # masquerade as savings and stop compaction before enough visible data fits.
        before = len((untrusted(projected) if projected is not decoded else part["text"]).encode())
        part["text"] = untrusted(compacted(decoded, keep_rows=keep_rows))
        saved += before - len(part["text"].encode())
    return saved


def whole(messages: list[dict[str, Any]]) -> bool:
    """Whether the turn still holds every tool result as it read it: none is compacted."""
    return not any(
        isinstance(result, dict) and result.get("compacted_by_host")
        for result in tool_results(messages)
    )


def gathered(messages: list[dict[str, Any]]) -> list[str]:
    """The data answers the turn's tool results hold, in the order received: what a turn
    that cannot continue still answers from."""
    return list(dict.fromkeys(text for _, text in _answers(messages)))


def gathered_by_id(messages: list[dict[str, Any]]) -> dict[str, str]:
    """The same, each by the ID of the data question it answers."""
    return {id: text for id, text in _answers(messages) if id}


def _answers(messages: list[dict[str, Any]]) -> Iterator[tuple[str, str]]:
    def of(result: Any) -> Iterator[tuple[str, str]]:
        if not isinstance(result, dict):
            return
        if text := answered_text(result):
            yield str(result.get("question_id") or ""), text
        for part in result.get("part_results") or []:
            yield from of(part)

    for result in tool_results(messages):
        yield from of(result)


def answered_text(result: dict[str, Any]) -> str:
    """What an answered data result says: its message, else its rows (_rows_text: an
    answered ask's message is empty); "" for any other result."""
    if result.get("status") != "answered":
        return ""
    if str(result.get("message") or "").strip():
        return str(result["message"]).strip()
    return _rows_text(result) if result.get("rows") else ""


# Rows of a data answer said in the turn's text when it answers from what it gathered.
GATHERED_ROWS = 20


def _rows_text(result: dict[str, Any]) -> str:
    columns = [str(c) for c in result.get("columns") or []]
    rows = result.get("rows") or []
    lines = [
        ", ".join(f"{c}: {'' if v is None else v}" for c, v in zip(columns, row, strict=False))
        for row in rows[:GATHERED_ROWS]
    ]
    more = len(rows) - GATHERED_ROWS
    return "\n".join(f"- {line}" for line in lines) + (f"\n- … (+{more})" if more > 0 else "")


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
