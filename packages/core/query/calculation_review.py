"""Read-only questions about an incomplete document calculation.

A possible repeated link is a reason to ask the owner, never permission to
change the weighting. An owner choice is separate from what the document actually said.
"""

from pydantic import ValidationError

from core.knowledge.document_definitions import DocumentDefinition, WeightRoute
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
    candidate = grouping(view, d)
    if candidate is None:
        return []
    _, subject, group_label = candidate
    return [{"kind": "repeat_weight", "subject": subject, "group": group_label}]


def grouping(
    view: KnowledgeSnapshot, d: DocumentDefinition
) -> tuple[WeightRoute | None, str, str] | None:
    """Suggest one grouping. Offer a decision only if each link also has its own key."""
    read = d.calculation
    if not read or not read.held or read.pair:
        return None
    if read.why or read.lacks or d.metrics or d.terms:
        return None
    try:
        held = HeldDefinition.model_validate(read.held)
    except ValidationError:
        return None
    if (
        held.id != document_id(d.document_id, d.word)
        or held.term != d.word
        or not held.whole
        or held.kind != "measures"
        or len(held.measures) != 1
    ):
        return None
    m = held.measures[0]
    if not m.column or m != Measure(
        table=held.table, column=m.column, aggregation="avg", label=m.label
    ):
        return None
    tables = {t.id: t for t in view.tables}
    if held.table not in tables or not any(
        c.name == m.column.split(".")[0] for c in tables[held.table].columns
    ):
        return None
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
                    (
                        link,
                        ref,
                        group,
                        edge.id,
                        b.identity_scope,
                        columns[ref].label or ref,
                        columns[group].label or group,
                    )
                )
    if len(choices) != 1:
        return None
    link, ref, group, group_relation, scope, subject, group_label = choices.pop()
    child = tables[link]
    links = [
        e
        for e in view.joins
        if e.child_table == link
        and e.parent_table == held.table
        and len(e.pairs) == 1
        and e.pairs[0][0] == ref
    ]
    if (
        not child.key_verified
        or len(child.key_columns) != 1
        or len(links) != 1
        or not any(c.name == child.key_columns[0] and c.role == "identifier" for c in child.columns)
    ):
        return None, subject, group_label
    from core.query.document_pairs import definition_basis

    route = WeightRoute(
        project=view.project_id,
        version=view.version,
        candidate=d.candidate_id,
        basis=definition_basis(d),
        table=link,
        subject_reference=ref,
        subject_key=links[0].pairs[0][1],
        group_key=group,
        link_key=child.key_columns[0],
        relation=links[0].id,
        group_relation=group_relation,
        group_scope=scope,
    )
    return route, subject, group_label


def current_weight(view: KnowledgeSnapshot, d: DocumentDefinition) -> bool:
    weight = d._weight
    if (
        weight is None
        or weight.route.project != view.project_id
        or weight.route.version != view.version
    ):
        return False
    candidate = grouping(view, d)
    return candidate is not None and candidate[0] == weight.route
