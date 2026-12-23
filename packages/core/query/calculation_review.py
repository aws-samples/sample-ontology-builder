"""Read-only questions about an incomplete document calculation.

A possible repeated link is a reason to ask the owner, never permission to
change the weighting. Only the existing two-reading path can bind a pair.
"""

from pydantic import ValidationError

from core.knowledge.document_definitions import DocumentDefinition
from core.knowledge.model import KnowledgeSnapshot
from core.query.document_held import document_id
from core.query.group_evidence import _mentions, verified_reference
from core.query.held import HeldDefinition
from core.query.spec import Measure
from core.query.subject_evidence import subject_names


def questions(view: KnowledgeSnapshot, d: DocumentDefinition) -> list[dict[str, str]]:
    read = d.calculation
    if not read or read.pair:
        return []
    if read.held is None:
        if read.why != "open":
            return []
        # Don't expose validation traces, raw SQL or an arbitrary diagnostic payload.
        asks = dict.fromkeys(lack.asks.strip() for lack in read.lacks if lack.asks.strip())
        return [{"kind": "missing", "ask": ask} for ask in asks if len(ask) <= 500][:8]
    if read.why or read.lacks or d.metrics or d.terms:
        return []
    try:
        held = HeldDefinition.model_validate(read.held)
    except ValidationError:
        return []
    if (
        held.id != document_id(d.document_id, d.word)
        or held.term != d.word
        or not held.whole
        or held.kind != "measures"
        or len(held.measures) != 1
    ):
        return []
    m = held.measures[0]
    if not m.column or m != Measure(
        table=held.table, column=m.column, aggregation="avg", label=m.label
    ):
        return []
    tables = {t.id: t for t in view.tables}
    if held.table not in tables or not any(
        c.name == m.column.split(".")[0] for c in tables[held.table].columns
    ):
        return []
    edges = {e.id: e for e in view.joins}
    choices = set()
    for link, ref in subject_names(view, held.table):
        child = tables[link]
        for concept in view.concepts:
            if not any(
                _mentions(d.word, name) and any(_mentions(q, name) for q in d.quotes)
                for name in [concept.name, concept.label, *concept.synonyms]
                if len(name.strip()) > 1
            ):
                continue
            for b in concept.bindings:
                if (
                    b.table != link
                    or b.identity
                    or not b.aligned
                    or not b.identity_scope
                    or not b.join
                ):
                    continue
                edge = edges.get(b.join)
                if not edge or edge.parent_table not in tables:
                    continue
                owner = tables[edge.parent_table]
                if not verified_reference(view, edge, owner, child):
                    continue
                group, key = edge.pairs[0]
                if (
                    group == ref
                    or b.columns != [group]
                    or not any(
                        i.identity
                        and i.aligned
                        and i.table == owner.id
                        and i.columns == [key]
                        and i.identity_scope == b.identity_scope
                        for i in concept.bindings
                    )
                ):
                    continue
                if (
                    child.key_verified
                    and child.key_columns
                    and set(child.key_columns) <= {ref, group}
                ):
                    continue
                columns = {c.name: c for c in child.columns}
                if columns[group].role != "identifier":
                    continue
                choices.add(
                    (link, ref, group, columns[ref].label or ref, columns[group].label or group)
                )
    if len(choices) != 1:
        return []
    _, _, _, subject, group_label = choices.pop()
    return [{"kind": "repeat_weight", "subject": subject, "group": group_label}]
