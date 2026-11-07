"""Answer metadata omitted from model inputs, without changing stored/API values.

Only known answer envelopes are projected. Cells, documents and ordinary text are
opaque: a customer's JSON may itself contain a key named ``column_schema``.
"""

from typing import Any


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
