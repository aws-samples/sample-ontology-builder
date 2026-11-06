"""What the model's retry is told beside an unknown metric id: the real ids it may have
meant to copy.

Metric ids are long random hex. The model sometimes writes one whose start is one real
metric's and whose end is another's (2026-11-06, an AdventureWorks catalog: the start of
the internet sales metric joined to the end of another metric's id, in 2 of 13 answers).
Its retry was told only "[metric.unknown] 없는 지표 <id>", and wrote a blend again. The
retry is now also shown the real metrics whose id shares a start or an end with what it
wrote, by id and label, and picks again itself. The server picks none: an unknown id
is still refused, and nothing is matched to a metric on the server's own guess.
"""

from core.knowledge.model import KnowledgeSnapshot

# A shared run this long is not chance: 8 hex characters are 1 in 4 billion.
SHARED = 8
MOST = 6
_PREFIX = "metric_"


def _hex(metric_id: str) -> str:
    return metric_id[len(_PREFIX) :] if metric_id.startswith(_PREFIX) else metric_id


def _shared(a: str, b: str) -> int:
    """The longer of the common start and the common end of two ids."""
    start = 0
    while start < min(len(a), len(b)) and a[start] == b[start]:
        start += 1
    end = 0
    while end < min(len(a), len(b)) and a[-1 - end] == b[-1 - end]:
        end += 1
    return max(start, end)


def near(snapshot: KnowledgeSnapshot, written: str) -> str:
    """Lines naming the snapshot's metrics an unknown `written` id overlaps, most shared
    first; empty when none shares SHARED characters at its start or end."""
    asked = _hex(written)
    found = sorted(
        (
            (shared, metric.id, metric.label or metric.name)
            for metric in snapshot.metrics
            if (shared := _shared(asked, _hex(metric.id))) >= SHARED
        ),
        key=lambda found: (-found[0], found[1]),
    )[:MOST]
    if not found:
        return ""
    lines = "\n".join(f"- {metric_id}: {label}" for _, metric_id, label in found)
    return (
        "The id above is not a metric. These metric ids share its start or end; "
        "copy the one you meant exactly, or use another metric of the catalog:\n" + lines
    )
