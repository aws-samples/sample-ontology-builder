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


def _codes(text: str) -> set[str]:
    """Codes can adjoin another script. Keep all digits, including leading zeroes."""
    import re

    return {
        (name + digits).casefold()
        for name, digits in re.findall(
            r"(?<![A-Za-z0-9])([A-Za-z]{2,})[-\u2010\u2011\u2013_]?([0-9]+)(?![A-Za-z0-9])", text
        )
    }


def suggested_average(view: KnowledgeSnapshot, question: str) -> list[DocumentDefinition]:
    """Offer a reviewed average as a choice, never as a required formula.

    A short code must independently name one document title and the actual
    measure field. A competing definition, including a person's, takes priority.
    """
    docs = view._document_definitions
    if not any(d._weight for d in docs):
        return []
    codes = _codes(question)
    if len(codes) != 1:
        return []
    matches = [d for d in docs if codes & _codes(d.word)]
    reviewed = [d for d in matches if d._weight]
    if len(reviewed) != 1:
        return []
    d = reviewed[0]
    if (
        not d._weight
        or d.pending
        or d.equivalent
        or not d.calculation
        or not d.calculation.held
        or not d.read_as_words
        or not current_weight(view, d)
    ):
        return []
    if any(codes & _codes(name) for t in view.terms for name in [t.term, *t.synonyms]):
        return []
    if any(
        codes & _codes(name)
        for m in view.metrics
        if m.status == "valid"
        for name in [m.name, m.label, *m.synonyms]
    ):
        return []
    from core.knowledge.document_definitions import canonical
    from core.query.definition_choice import defined_words
    from core.query.document_calculation import as_read

    if canonical(view)(d.word) in defined_words(view):
        return []
    # The source score and its aggregate may share a code. Only a
    # recorded dependency, still matching its evidence, is not a rival.
    if any(o is not d and o.word not in d.calculation.written_with for o in matches):
        return []
    held = as_read(view, d, docs)
    if not held:
        return []
    field = (held.measures[0].column or "").rsplit(".", 1)[-1]
    if not codes & _codes(field):
        return []
    return [d]
