"""An agent's final words never say the rows shown of a result cut at them as its count.

A data result the host shows cut at its first rows (views: data_truncated) says how many
there are in all (total_rows, counted) or that there are more (row_count). The model
still wrote "단말이 1,000건입니다" of 14,181 rows cut at 1,000 (2026-10-28). Each section
citing that calculation, or the whole text when none is cited, is held to it
(result_claims.count_held): the shown number said as the count becomes the total, or "at
least" that number when it was not counted.
"""

from collections.abc import Iterable
from typing import Any

from application.questions.agent_words import tool_results
from core.query.result_claims import count_held

# A cut result's rows shown and its counted total (None: not counted), by question id.
Cuts = dict[str, tuple[int, int | None]]


def row_cuts(messages: Iterable[dict[str, Any]]) -> Cuts:
    """The data results in the transcript cut at their rows shown, by question id (a
    result's parts too)."""
    found: Cuts = {}

    def take(result: Any) -> None:
        if not isinstance(result, dict):
            return
        shown = result.get("rows_available")
        if result.get("data_truncated") and isinstance(shown, int) and shown > 0:
            total = result.get("total_rows")
            counted = total if isinstance(total, int) and total > shown else None
            found[str(result.get("question_id", ""))] = (shown, counted)
        for part in result.get("part_results") or []:
            take(part)

    for result in tool_results(messages):
        take(result)
    return found


def sections_held(sections: list[dict[str, Any]], cuts: Cuts) -> list[dict[str, Any]]:
    """Each composed section's text held to the cut results it cites."""
    held = []
    for section in sections:
        cited = [str(r.get("id", "")) for r in section.get("references") or []]
        mine = [cuts[c] for c in cited if c in cuts]
        text = str(section.get("text", ""))
        held.append({**section, "text": count_held(text, mine)} if mine else section)
    return held


def text_held(text: str, cuts: Cuts) -> str:
    """A final text citing no section held to every cut result the turn read."""
    return count_held(text, cuts.values())
