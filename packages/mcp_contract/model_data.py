"""Answer metadata omitted from model inputs, without changing stored/API values.

Only known answer envelopes are projected. Cells, documents and ordinary text are
opaque: a customer's JSON may itself contain a key named ``column_schema``.
"""

from typing import Any

# The lists of an answer whose entries are notes: a code, its values and the words that say
# them (core.query.notes).
NOTE_LISTS = ("notes", "data_coverage")


def compact_split(value: dict[str, Any]) -> dict[str, Any]:
    """Make room for a split's rows and scope before shortening any content.

    Omit transport and job details, empty optional fields and false flags.
    Keep explicit counts (including zero), empty rows, paging and cut signals.
    """
    metadata = {
        "model_id",
        "stage",
        "step",
        "finished_at",
        "elapsed_ms",
        "billed_bytes",
    }
    optional = {
        "message",
        "column_readings",
        "column_extremes",
        "row_offset",
        "sql_truncated",
        "cancel_requested",
        "notes_truncated",
        "preview_clipped",
        "evidence_truncated",
        "period",
        "partitions_read",
        "data_coverage",
        "notes",
        "evidence",
        "sql",
        "reason",
    }

    def lean(item: dict[str, Any]) -> dict[str, Any]:
        return {
            k: v
            for k, v in item.items()
            if k not in metadata
            and (k not in optional or v)
            and not (
                item is not value and k in {"project_id", "conversation_id"} and v == value.get(k)
            )
        }

    return {
        **lean(value),
        "part_results": [
            lean(part) if isinstance(part, dict) and part.get("part_question") else part
            for part in value["part_results"]
        ],
    }


def _worded(notes: list[Any]) -> list[Any]:
    """`notes` without the values a note's own words already say: those are for a screen to
    say it again in another language, and half of what the notes take."""
    if not any(isinstance(n, dict) and n.get("text") and "params" in n for n in notes):
        return notes
    return [
        {k: v for k, v in n.items() if k != "params"}
        if isinstance(n, dict) and n.get("text")
        else n
        for n in notes
    ]


def model_data(value: dict[str, Any], *, answer: bool = False) -> dict[str, Any]:
    """Copy only changed envelopes; leave caller-owned data and every cell untouched."""
    is_answer = answer or (
        "status" in value and any(key in value for key in ("columns", "rows", "compacted_by_host"))
    )
    is_question = "answer" in value and any(key in value for key in ("id", "question_id", "status"))
    shown = value

    def replace(key: str, item: Any) -> None:
        nonlocal shown
        if shown is value:
            shown = dict(value)
        shown[key] = item

    if is_answer and "column_schema" in value:
        shown = {key: item for key, item in value.items() if key != "column_schema"}
    if is_answer:
        for key in NOTE_LISTS:
            if isinstance(notes := value.get(key), list) and (worded := _worded(notes)) != notes:
                replace(key, worded)
        # The same address twice (views.answer_view): the model reads the first.
        if "uri" in value and value.get("detail_resource") == value["uri"]:
            shown = {key: item for key, item in shown.items() if key != "detail_resource"}
    if is_question:
        for key in ("answer", "ontop"):
            if isinstance(original := value.get(key), dict):
                projected = model_data(original, answer=True)
                if projected is not original:
                    replace(key, projected)
    # A running question carries its checked answer in this preview envelope.
    if isinstance(preview := value.get("calculation_preview"), dict) and isinstance(
        original := preview.get("answer"), dict
    ):
        projected = model_data(original, answer=True)
        if projected is not original:
            replace("calculation_preview", {**preview, "answer": projected})
    # Conversation resources and combined data-tool results contain known envelopes.
    for key in ("questions", "part_results"):
        if isinstance(originals := value.get(key), list):
            projected_items = [
                model_data(item) if isinstance(item, dict) else item for item in originals
            ]
            if any(
                after is not before
                for before, after in zip(originals, projected_items, strict=True)
            ):
                replace(key, projected_items)
    return shown
