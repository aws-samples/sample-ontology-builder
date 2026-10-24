"""The model's words for a denominator the plan narrowed, made the plan's (D25
ratio.defined: a share of a compared measure divides by the rows that hold a value).

The spec's reason is written before the plan reads it: "도착 지연 운항 건수를 전체 운항
건수로 나눴습니다", while the SQL divides by the flights with an arrival delay (2026-10-24
flights v4). Shown beside the ratio.defined_rows note, it says the opposite of what was
counted. As a bare "최근" rewrites the lengths it contradicts (relative_days._lengths_
unsaid): a phrase naming the whole denominator ("전체 운항 건수", "all flights") says the
rows counted instead; a sentence that still says the whole count as the denominator goes;
an assumed term's meaning saying it is the note.
"""

import re

from core.knowledge.model import KnowledgeSnapshot
from core.query.notes import Note
from core.query.spec import QuerySpec

_WHOLE_KO = r"(?:전체|모든|총|전부의?)"
_WHOLE_EN = r"(?:all(?:\s+the)?|every|total|the\s+whole(?:\s+of)?)"
_DIVIDED = re.compile(
    r"나눴|나누|나눈|분모|대비|기준으로|divid|denominator|over\s+all|out\s+of", re.I
)
_WHOLE_SAID = re.compile(rf"{_WHOLE_KO}\s*\S+|\b{_WHOLE_EN}\b", re.I)


def defined_rows_unsaid(
    spec: QuerySpec, snapshot: KnowledgeSnapshot, notes: list[Note]
) -> QuerySpec:
    """`spec` with its words for each narrowed denominator saying the rows counted (module
    docstring); as it was when no ratio.defined_rows note was said."""
    said = [n for n in notes if n.code == "ratio.defined_rows"]
    if not said:
        return spec
    labels = {m.id: m.label for m in snapshot.metrics}
    over = [
        labels[i]
        for m in spec.measures
        for i in [
            m.divide_by or next((x.divide_by for x in snapshot.metrics if x.id == m.metric), None)
        ]
        if i and i in labels
    ]
    columns = ", ".join(dict.fromkeys(str(n.params.get("columns", "")) for n in said))

    def rewritten(sentence: str) -> str | None:
        for label in over:
            name = re.escape(label)
            sentence = re.sub(rf"{_WHOLE_KO}\s*{name}", f"{columns} 값이 있는 {label}", sentence)
            sentence = re.sub(
                rf"\b{_WHOLE_EN}\s+{name}", f"{label} with a {columns} value", sentence, flags=re.I
            )
        if _DIVIDED.search(sentence) and _WHOLE_SAID.search(sentence) and columns not in sentence:
            return None  # still says the whole count as what it divided by
        return sentence

    parts = re.split(r"(?<=[.!?。])\s+", spec.reason)
    kept = [p for p in (rewritten(p) for p in parts) if p]
    assumed = [
        a.model_copy(update={"meaning": said[0].text})
        if any(re.search(rf"{_WHOLE_KO}\s*{re.escape(label)}", a.meaning) for label in over)
        else a
        for a in spec.assumed_terms
    ]
    return spec.model_copy(update={"reason": " ".join(kept), "assumed_terms": assumed})
