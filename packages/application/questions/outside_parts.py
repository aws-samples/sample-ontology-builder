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
which no lookup settles: its word is no value another result read). Found is read by a
value: one the other result's SQL compares a column with (not the default's own) that the
asked word writes, the value looked up or, none told apart, the asked question naming it
(2026-10-29 eval AF: a license looked up by its name, a column of no identifier role,
was asked of by the whole part's question).
"""

import re
from typing import Any

from core.query.asked_words import asked
from core.query.outside_default import outside_asked, read_values


def found_values(results: list[dict[str, Any]]) -> set[str]:
    """The texts the answered results (and their parts) that came back with rows compare
    a column with in their SQL: what each found was read by."""
    found: set[str] = set()
    for result in results:
        if not isinstance(result, dict):
            continue
        if result.get("status") == "answered" and result.get("rows"):
            found |= read_values(str(result.get("sql", "")))
        found |= found_values(result.get("part_results") or [])
    return found


def _language(text: str) -> str:
    # These host questions may quote Korean source labels in an English/Japanese
    # sentence. The quoted label must not select the follow-up's language.
    if text.startswith("Within the default filter"):
        return "en"
    if text.startswith("既定のフィルター"):
        return "ja"
    if re.search(r"[가-힣]", text):
        return "ko"
    if re.search(r"[぀-ヿ]", text):
        return "ja"
    return "en"


def outside_ask(result: dict[str, Any]) -> tuple[str, list[str]]:
    """The asked word and the default's values of a result asking back rows outside its
    default (core outside_default.outside_asked), else ("", [])."""
    if result.get("status") != "needs_clarification":
        return "", []
    clarification = result.get("clarification") or {}
    return outside_asked([str(o.get("meaning", "")) for o in clarification.get("options") or []])


def settled_against(result: dict[str, Any], found: set[str]) -> dict[str, Any]:
    """`result`, its question back of rows outside the default answered instead when one
    of the values another result `found` rows by (found_values: not the default's own) is
    one the asked word writes: nothing here, said so; else as it is."""
    word, defaults = outside_ask(result)
    asked_word = word.casefold()
    if not word or not any(v.casefold() in asked_word for v in found if v not in defaults):
        return result
    clarification = result.get("clarification") or {}
    said = asked(
        "outside_found_elsewhere",
        options="",
        word=word,
        language=_language(str(clarification.get("question", ""))),
    )
    kept = {
        k: v
        for k, v in result.items()
        if k not in {"clarification", "next_action", "column_schema"}
    }
    return kept | {"status": "answered", "message": said, "rows": [], "columns": []}


def settled_by(result: dict[str, Any], others: list[dict[str, Any]]) -> dict[str, Any]:
    """`result` settled by the values `others` found rows by (settled_against)."""
    return settled_against(result, found_values([o for o in others if o is not result]))


def settled(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each of `results` (one question's parts) settled by the others (settled_by)."""
    return [settled_by(r, results) if isinstance(r, dict) else r for r in results]
