"""Read-only questions about an incomplete document calculation.

A possible repeated link is a reason to ask the owner, never permission to
change the weighting. An owner choice is separate from what the document actually said.
"""

from collections.abc import Iterable

from pydantic import ValidationError

from core.knowledge.document_definitions import DocumentDefinition, ReviewedWeight, WeightRoute
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot
from core.knowledge.proposal_identity import fingerprint
from core.query.document_held import document_id
from core.query.group_evidence import mentions, verified_reference
from core.query.held import HeldDefinition
from core.query.spec import Measure
from core.query.subject_evidence import subject_names

# What of a definition its owner is asked, and the most characters of one question: what its
# words leave open, and two statements of it against each other, both shown as written.
_ASKED = {"open": 500, "statements_apart": 3000}


def questions(view: KnowledgeSnapshot, d: DocumentDefinition) -> list[dict[str, str]]:
    if (two := d.example_apart) is not None:
        # Before all else of it: nothing is read of it while its document says two things.
        return [{"kind": "example_apart", "by_rule": two.by_rule, "written": two.written}]
    read = d.calculation
    if not read or read.pair:
        return []
    if read.held is None:
        # Don't expose validation traces, raw SQL or an arbitrary diagnostic payload.
        if (most := _ASKED.get(read.why)) is None:
            return []
        return _missing((lack.asks for lack in read.lacks), most)
    # Held all the same: the limit of its other classes, and what it asked before it was told which
    # rows a rule leaves out, are still its owner's to say.
    asks = [c["asks"] or c["says"] for c in read.held.get("open_classes") or []]
    missing = _missing([*asks, *(lack.asks for lack in read.still_asks)], _ASKED["open"])
    if asks or (candidate := grouping(view, d)) is None:
        return missing
    _, subject, group_label = candidate
    return [{"kind": "repeat_weight", "subject": subject, "group": group_label}, *missing]


def _missing(asks: Iterable[str], most: int) -> list[dict[str, str]]:
    each = dict.fromkeys(ask.strip() for ask in asks if ask.strip())
    return [{"kind": "missing", "ask": ask} for ask in each if len(ask) <= most][:8]


def grouping(
    view: KnowledgeSnapshot, d: DocumentDefinition
) -> tuple[WeightRoute | None, str, str] | None:
    """The one grouping its owner is asked about, with what it calls the subject and the
    group: none when the document's words name several (groupings). No route where a link
    has no key of its own: asked about, never decided."""
    found = groupings(view, d)
    return found[0] if len(found) == 1 else None


def groupings(
    view: KnowledgeSnapshot, d: DocumentDefinition
) -> list[tuple[WeightRoute | None, str, str]]:
    """Every grouping the document's words name in which its average's subject may repeat:
    the rows of a table linking subjects to groups, by verified references alone."""
    read = d.calculation
    if not read or not read.held or read.pair:
        return []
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
        or held.since is not None
        or len(held.measures) != 1
    ):
        return []
    m = held.measures[0]
    if not m.column or m != Measure(
        table=held.table, column=m.column, aggregation="avg", label=m.label
    ):
        return []
    tables = {t.id: t for t in view.tables}
    if held.table not in tables:
        return []
    from core.knowledge.json_columns import field_column, field_columns

    source = tables[held.table]
    value = next((c for c in source.columns if c.name == m.column), None)
    if value is None:
        field = field_columns(source).get(m.column)
        if field:
            value = field_column(*field)
    if value is None:
        return []
    edges = {e.id: e for e in view.joins}
    choices: dict[tuple[str, str, str, str, str], tuple[str, str]] = {}
    for link, ref in subject_names(view, held.table):
        child = tables[link]
        columns = {c.name: c for c in child.columns}
        for concept in view.concepts:
            if not any(
                mentions(d.word, name) and any(mentions(q, name) for q in d.quotes)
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
                if columns[group].role != "identifier":
                    continue
                choices[link, ref, group, edge.id, b.identity_scope] = (
                    columns[ref].label or ref,
                    columns[group].label or group,
                )
    return [
        (_route(view, held, value, choice), subject, group)
        for choice, (subject, group) in sorted(choices.items())
    ]


def _route(
    view: KnowledgeSnapshot,
    held: HeldDefinition,
    value: ColumnKnowledge,
    choice: tuple[str, str, str, str, str],
) -> WeightRoute | None:
    """The grouping as a decision names it: only when each link is told from every other by
    a verified key of its own, and one reference reaches the subject."""
    link, ref, group, group_relation, scope = choice
    tables = {t.id: t for t in view.tables}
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
        return None
    column = held.measures[0].column or ""
    owner_edge = next(e for e in view.joins if e.id == group_relation)
    # Bind to the physical endpoints and types as well as to the ids, which can be reused.
    evidence = fingerprint(
        [
            [
                t.id,
                t.source_id,
                t.database,
                t.name,
                t.key_columns,
                value.type if t.id == held.table else None,
                sorted((c.name, c.type) for c in t.columns if c.name in names),
            ]
            for t, names in (
                (tables[held.table], {links[0].pairs[0][1], column.split(".")[0]}),
                (child, {ref, group, child.key_columns[0]}),
                (tables[owner_edge.parent_table], {owner_edge.pairs[0][1]}),
            )
        ]
    )
    return WeightRoute(
        project=view.project_id,
        average=fingerprint([held.table, column, "avg"]),
        table=link,
        subject_reference=ref,
        subject_key=links[0].pairs[0][1],
        group_key=group,
        link_key=child.key_columns[0],
        relation=links[0].id,
        group_relation=group_relation,
        group_scope=scope,
        evidence=evidence,
    )


def wordings(d: DocumentDefinition) -> list[str]:
    """What the document says of the word, as a decision remembers it: its meaning and its
    quoted sentences, each apart. A document analysed again is often told in other words
    while the sentences it quotes are the same, or cut otherwise while its meaning is: the
    decision holds while one of the two stands, and is asked again once neither does."""

    def told(kind: str, texts: list[str]) -> list[str]:
        said = sorted({" ".join(t.split()).casefold() for t in texts} - {""})
        return [fingerprint([kind, *said])] if said else []

    return [*told("meaning", [d.meaning]), *told("quotes", d.quotes)]


def same_grouping(one: WeightRoute | None, other: WeightRoute | None) -> bool:
    """Whether two name one grouping: the same average over the same tables by the same keys.
    Which concept binds the group (`group_scope`, by its name) is no part of it: merged into
    another, or named otherwise, it groups the same rows."""
    if one is None or other is None:
        return False
    named = {"group_scope": ""}
    return one.model_copy(update=named) == other.model_copy(update=named)


def decides(view: KnowledgeSnapshot, d: DocumentDefinition, choice: ReviewedWeight) -> bool:
    """Whether an owner's decision is one about this definition as `view` holds it: the
    same average, the same grouping by the same tables, and words the document still says.
    Neither a new version of the knowledge nor a new analysis of the document undoes it."""
    return bool(set(choice.wordings) & set(wordings(d))) and any(
        same_grouping(route, choice.route) for route, _, _ in groupings(view, d)
    )


def weighed(
    view: KnowledgeSnapshot, d: DocumentDefinition, choice: ReviewedWeight | None
) -> DocumentDefinition:
    """`d` with its owner's decision where it holds of it (decides); `d` itself otherwise:
    a decision about other words, or about tables this reader is not shown, is none."""
    if choice is None or not decides(view, d, choice):
        return d
    found = d.model_copy()
    found._weight = choice
    return found


def published_copy(view: KnowledgeSnapshot, d: DocumentDefinition) -> DocumentDefinition | None:
    """The definition as a person adopted it: the project's one term of its word, saying
    what the document does, unedited since."""
    matches = [t for t in view.terms if t.term == d.word]
    if len(matches) != 1:
        return None
    term = matches[0]
    if term.meaning != d.meaning or term.refers or term.source != f"document:{d.document_id}":
        return None
    try:
        copy = DocumentDefinition.model_validate(term.document_definition)
    except ValueError:
        return None
    if copy.candidate_id != d.candidate_id or _computed(copy) != _computed(d):
        return None
    return copy


def _computed(d: DocumentDefinition) -> object:
    read = d.calculation.decided_on() if d.calculation else None
    return d.document_id, d.word, d.meaning, d.formula, d.quotes, read


def current_weight(view: KnowledgeSnapshot, d: DocumentDefinition) -> bool:
    """Whether the decision `d` carries still holds of it on `view` (a view is narrowed,
    edited or read again between the question and its answer)."""
    return d._weight is not None and decides(view, d, d._weight)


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
    published = published_copy(view, d) is not None
    if any(
        codes & _codes(name)
        for t in view.terms
        if not (published and t.term == d.word)
        for name in [t.term, *t.synonyms]
    ):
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
    from core.query.document_calculation import as_read, one_word

    if not published and canonical(view)(d.word) in defined_words(view):
        return []
    # The source score and its aggregate may share a code. Only a
    # recorded dependency, still matching its evidence, is not a rival.
    if any(not one_word(o, d) and o.word not in d.calculation.written_with for o in matches):
        return []
    held = as_read(view, d, docs)
    if not held:
        return []
    field = (held.measures[0].column or "").rsplit(".", 1)[-1]
    if not codes & _codes(field):
        return []
    return [d]
