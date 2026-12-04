"""The model's words for a denominator the plan narrowed, made the plan's (D32
ratio.defined: a share of a compared measure divides by the rows that hold a value).

The spec's reason is written before the plan reads it: "도착 지연 운항 건수를 전체 운항 건수로
나눴습니다", while the SQL divides by the flights with an arrival delay. Shown beside the
ratio.defined_rows note, it says the opposite of what was counted. A sentence of the reason
naming the narrowed denominator says what it divided by: it goes, the note saying it instead;
an assumed term's meaning naming it is the note. What names the denominator is the
knowledge's name for it (its label and synonyms), the numerator's names set aside where they
hold it ("도착 지연 운항 건수" holds "운항 건수"); no word for a whole count is read
(2026-12-03, hardcoding audit B25).
"""

import re

from core.knowledge.model import KnowledgeSnapshot
from core.query.notes import Note
from core.query.spec import QuerySpec


def _names(snapshot: KnowledgeSnapshot, metric_id: str | None) -> list[str]:
    """A metric's names in the knowledge."""
    metric = next((m for m in snapshot.metrics if m.id == metric_id), None)
    return [] if metric is None else [n for n in [metric.label, *metric.synonyms] if n.strip()]


def defined_rows_unsaid(
    spec: QuerySpec, snapshot: KnowledgeSnapshot, notes: list[Note]
) -> QuerySpec:
    """`spec` with its words for each narrowed denominator left to the note (module
    docstring); as it was when no ratio.defined_rows note was said."""
    said = [n for n in notes if n.code == "ratio.defined_rows"]
    if not said:
        return spec
    metrics = {m.id: m for m in snapshot.metrics}
    over: set[str] = set()
    own: set[str] = set()
    for m in spec.measures:
        metric = metrics.get(m.metric or "")
        divided = m.divide_by or (metric.divide_by if metric is not None else None)
        if divided:
            over |= set(_names(snapshot, divided))
            own |= {m.label, *_names(snapshot, m.metric)}
    if not over:
        return spec
    # The longest first: a numerator's name holding another's is set aside whole.
    aside = sorted((n for n in own if n.strip() and n not in over), key=len, reverse=True)

    def names_it(text: str) -> bool:
        for name in aside:
            text = text.replace(name, " ")
        return any(name in text for name in over)

    parts = re.split(r"(?<=[.!?。])\s+", spec.reason)
    kept = [p for p in parts if p and not names_it(p)]
    assumed = [
        a.model_copy(update={"meaning": said[0].text}) if names_it(a.meaning) else a
        for a in spec.assumed_terms
    ]
    return spec.model_copy(update={"reason": " ".join(kept), "assumed_terms": assumed})
