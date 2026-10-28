"""A question back of rows outside a default (core outside_default) among the results of
one question: settled by the others before the person is asked.

Each part of a split question (one region's copy of a table each, or a figure each) is
answered on its own, and so is each data question an agent asks for one turn. A part that
looked an entity up and found nothing within the person's default asks whether to read
every customer's rows, though another part found that entity within the default
(2026-10-29: a license found in one region's table, 잔여 236, was asked back of the
other region's, "0건 / 1건"). The entity was found as the person may read it: that part's
nothing is its answer, said so, and no question is asked. Asked only when no result found
it within the default (or when the question back is of who the person said they are,
which no lookup settles: its word is no value another result read).
"""

import re
from typing import Any

from core.query.asked_words import asked
from core.query.outside_default import outside_word


def _found(result: dict[str, Any], word: str) -> bool:
    """Whether a result answered rows read by the looked-up value (its SQL holds it)."""
    return (
        result.get("status") == "answered"
        and bool(result.get("rows"))
        and word.casefold() in str(result.get("sql", "")).casefold()
    )


def _language(text: str) -> str:
    if re.search(r"[가-힣]", text):
        return "ko"
    if re.search(r"[぀-ヿ]", text):
        return "ja"
    return "en"


def outside_asked(result: dict[str, Any]) -> str:
    """The looked-up word of a result asking back rows outside its default, else ""."""
    if result.get("status") != "needs_clarification":
        return ""
    clarification = result.get("clarification") or {}
    meanings = [str(o.get("meaning", "")) for o in clarification.get("options") or []]
    return outside_word(meanings)


def settled_by(result: dict[str, Any], others: list[dict[str, Any]]) -> dict[str, Any]:
    """`result`, its question back of rows outside the default answered instead when one
    of `others` found the looked-up entity within it: nothing here, said so; else as it
    is."""
    word = outside_asked(result)
    if not word or not any(_found(o, word) for o in others if o is not result):
        return result
    clarification = result.get("clarification") or {}
    said = asked(
        "outside_found_elsewhere",
        options="",
        word=word,
        language=_language(str(clarification.get("question", ""))),
    )
    kept = {k: v for k, v in result.items() if k not in {"clarification", "next_action"}}
    return kept | {"status": "answered", "message": said, "rows": [], "columns": []}


def settled(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each of `results` (one question's parts) settled by the others (settled_by)."""
    return [settled_by(r, results) if isinstance(r, dict) else r for r in results]
