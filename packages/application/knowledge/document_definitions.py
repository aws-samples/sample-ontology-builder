"""A published document's definitions as knowledge candidates, and the decision a
definition the data defines otherwise needs (core/knowledge/document_definitions.py).

Each distinct definition a document states (a statement of kind definition or metric,
with its word) is registered once as a term candidate of the registry, with its
citations: the source knowledge any reader can find and adopt, never a review task of
its own (REGISTRATION_CLASS source). Each is compared with the metrics its word names,
and those of its subject a question may answer it with (definition_structure: read onto
the catalog by the model, then compared by structure, measured where two structures
may agree). Only a confirmed difference (a metric defined otherwise; or a person's term
of another meaning) is a decision: its case is classified so, and its DECISION_CONTEXT
carries the need (the decision box's card) with both definitions and the document's
citations. One case per word: a second document's definition of it is another
alternative of the same card, not a second card. A definition whose comparison is
pending (it does not map onto the catalog whole) is kept apart (PENDING): no card, a
note beside an answer.

Questions read the definitions still undecided (pending): a whole-data reader is asked
which definition a word means until the card is decided (query/definition_choice.py).
Additive records only: a release before this reads the case as it read any registry
case, and the context's need as any analysis decision's.
"""

import json
import logging
from collections import Counter
from collections.abc import Callable, Collection, Container, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from application.knowledge.expansion_models import Candidate, ReviewCase
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import (
    ExpansionConflict,
    ExpansionRepository,
    every,
)
from application.knowledge.kept_definitions import kept, with_basis
from core.analysis.athena import QueryResult
from core.documents.listed_values import of_their_lists
from core.documents.model import Document, DocumentAnalysis, DocumentStatement
from core.documents.resolve import normalized
from core.knowledge.codes_told import places_read, places_told
from core.knowledge.columns_told import columns_told
from core.knowledge.concepts import entity_iri
from core.knowledge.date_parts import own_places
from core.knowledge.definition_structure import (
    MOST_TABLES,
    CodeLabel,
    DefinedCondition,
    LeftOut,
    StructuredDefinition,
    as_metric,
    catalog_slice,
    compare,
    counts_a_part,
    lacking,
    measurable,
    measured,
    measurement,
    names_a_size,
    one_is_enough,
    rivals,
    said_among,
    says,
    structure_key,
    tables_for,
    tables_holding,
    whole_but_for_one,
)
from core.knowledge.definitions import WHOLE_ROWS
from core.knowledge.document_definitions import (
    Canon,
    DocumentDefinition,
    ReadCalculation,
    canonical,
    defined_by,
    figured,
    first_passage,
    formulas,
    metrics_named,
    read_by,
    rebased,
    rules_beside,
    shares_head,
    still_held,
    terms_against,
    terms_named,
    unread,
    with_document_labels,
    with_names_read,
)
from core.knowledge.document_definitions import named as same_name
from core.knowledge.edit import TermAdd
from core.knowledge.figures_named import built_on
from core.knowledge.forms import basis
from core.knowledge.json_columns import with_field_columns
from core.knowledge.model import STORED, KnowledgeSnapshot, MetricKnowledge, TermKnowledge, TextForm
from core.knowledge.proposal_identity import fingerprint, prose, source_family, word
from core.knowledge.registration import DecisionNeed, classify
from core.query.metric_choice import metric_conditions
from core.query.plan.held import written_numbers
from core.query.scan_estimate import upper_bound

if TYPE_CHECKING:
    from application.documents.collection_store import VisibleDocuments

log = logging.getLogger(__name__)

EXTRACTOR = "document-definitions-v1"
CANDIDATE = "CANDIDATE#"
CONTEXT = "DECISION_CONTEXT#"
# A definition whose comparison with its metrics is pending: by document, then candidate.
PENDING = "DOCUMENT_DEFINITION_PENDING#"
CLASS = "REGISTRATION_CLASS#"
# What a definition's measuring query may scan at most, by default (a question's limit is
# 20 GiB; a measurement is two figures over whole tables, read once per definition).
MEASURE_SCAN_BYTES = 2 * 1024**3
# The distinct definitions one document's analysis registers at most: each is one
# registry transaction. The rest stay in the document's source knowledge (logged).
MOST_DEFINITIONS = 100
# The rules of no word a document's are read for what they assign, at most: of those it calls
# by a name, and of the others. Beside the definitions of a word, never in their room, nor
# those in theirs.
MOST_RULES = 40
# The definitions of one document compared at once (each its own model call).
COMPARED_AT_ONCE = 4
_UNDECIDED = {"open", "prepared", "deferred"}
# What of a definition is no part of what was observed of it (register).
_NOT_OBSERVED: dict[str, Any] = {
    "i18n": True,
    "also_called": True,
    "formula": True,
    "calculation": True,
    "partial": True,
    "structure": {"left_out"},
    "read_from": True,
    "read_anew": True,
    "example_apart": True,
}


def definitions_of(document: Document, analysis: DocumentAnalysis) -> list[DocumentDefinition]:
    """The document's distinct definitions (word and meaning), each with every place it
    is said, in the order the analysis first states them. A rule ("총액이 5만 달러 이상이면
    구매본부장이 승인한다", "Long stay: from the 14th night a stay is ...") is one of no word
    yet: what it is called is kept beside it (_ruled), and it is read for the class or assignee
    it assigns by its conditions (_of_rule), kept only so. One said as a definition too is
    that definition, and so is one that says what its word is by what it lists
    (_lists_its_word)."""
    found: dict[tuple[bool, str, str], DocumentDefinition] = {}
    entities = {e.id: e for e in analysis.entities}
    for s in analysis.statements:
        rule = s.kind == "rule" and not _lists_its_word(s)
        if not s.text.strip() or not (
            rule or (s.kind in {"definition", "metric", "rule"} and s.term.strip())
        ):
            continue
        written = " ".join(s.term.split())  # one word however it is spaced
        key = (rule, word(written), prose(s.text))
        held = found.get(key)
        if held is None:
            held = found[key] = DocumentDefinition(
                word="" if rule else written,
                meaning=s.text.strip(),
                kind="definition" if s.kind == "rule" else s.kind,  # type: ignore[arg-type]
                document_id=document.id,
                document_name=document.name,
                i18n=_statement_forms(s, written),
                formula=s.formula,
                **_shaped(s),
            )
            held._ruled = written if rule else ""
        elif held.negated is not None and (s.shape is None or s.shape.negated):
            # The same words said again: turned around, or of no shape read, if either is.
            held.negated = None if s.shape is None else True
        if not held.formula:
            held.formula = s.formula
        held.example_apart = held.example_apart or s.example_apart
        if s.shape is not None:
            names = [*held.also_called, *s.shape.synonyms]
            held.also_called = list(dict.fromkeys(names))
        for concept in (entities[e].concept for e in s.entities if e in entities):
            if concept not in held.concepts:
                held.concepts.append(concept)
        cited = f"document:{document.id}#analysis-{analysis.version}/segment-{s.evidence.segment}"
        if cited not in held.citations:
            held.citations.append(cited)
        if s.evidence.quote not in held.quotes and len(held.quotes) < 3:
            held.quotes.append(s.evidence.quote[:300])
    return [d for (rule, *said), d in found.items() if not rule or (False, *said) not in found]


def _lists_its_word(s: DocumentStatement) -> bool:
    """Whether a statement says what its word is by two or more things it lists, whatever kind
    it was read as: the levels of a priority, each by its days. The reading model answers the
    list apart from the kind, and says so where what is listed is left out or not done (its
    shape). A rule puts its rows in one class, and what makes several was kept by nothing
    (2026-12-26)."""
    shape = s.shape
    return bool(s.term.strip()) and shape is not None and not shape.negated and len(shape.items) > 1


def _shaped(statement: DocumentStatement) -> dict[str, Any]:
    """A definition's shape fields from the statement it is read from (StatementShape):
    none read (negated None) when its reading said no shape."""
    shape = statement.shape
    if shape is None:
        return {}
    return {
        "negated": shape.negated,
        "items": shape.items,
        "complement_of": shape.complement_of,
        "also_called": shape.synonyms,
    }


def own_key(snapshot: KnowledgeSnapshot, concept: str, iri: str) -> tuple[str, str, str] | None:
    """(table, column, value) of the instance `iri` names by its concept's own key (the
    binding whose rows are the instances), or None: of another key space, or none."""
    from urllib.parse import unquote

    found = next((c for c in snapshot.concepts if c.name == concept), None)
    for binding in found.bindings if found else ():
        if not (binding.identity and binding.aligned and len(binding.columns) == 1):
            continue
        prefix = entity_iri(snapshot.project_id, concept, [], scope=binding.identity_scope)
        if iri.startswith(prefix) and iri[len(prefix) :]:
            return binding.table, binding.columns[0], unquote(iri[len(prefix) :])
    return None


def by_instances(
    snapshot: KnowledgeSnapshot, analysis: DocumentAnalysis, definition: DocumentDefinition
) -> DocumentDefinition:
    """`definition` read by the instances it lists, where nothing read it whole (no
    structure, nor a metric or term it is held against): a statement defining its word by
    naming instances of one concept, each tied by that concept's own key (주요 장르: the
    categories Action, Comedy, Drama, Family) defines the word as those instances, its
    key IN their values. One that turns around (its reading says it negated: 제외,
    except), one of no shape read, or one naming any instance not so tied, is left as it
    was: the document's words, not a structure."""
    if definition.structure or definition.metrics or definition.terms or not definition.word:
        return definition
    entities = {e.id: e for e in analysis.entities}
    keys: list[tuple[str, str, str]] = []
    for statement in analysis.statements:
        if word(" ".join(statement.term.split())) != word(definition.word) or prose(
            statement.text
        ) != prose(definition.meaning):
            continue
        if statement.shape is None or statement.shape.negated:
            return definition
        for id in statement.entities:
            entity = entities.get(id)
            link = entity.link if entity else None
            if (
                entity is None
                or link is None
                or link.by not in {"key", "code"}
                or link.model_read
                or not link.iri
            ):
                return definition
            key = own_key(snapshot, entity.concept, link.iri)
            if key is None:
                return definition
            keys.append(key)
    places = {(table, column) for table, column, _ in keys}
    if len(keys) < 2 or len(places) != 1:
        return definition
    [(table, column)] = places
    values = list(dict.fromkeys(value for *_, value in keys))
    return definition.model_copy(
        update={
            "usable": True,
            "structure": StructuredDefinition(
                mapped=True,
                table=table,
                conditions=[DefinedCondition(table=table, column=column, op="in", value=values)],
            ).model_dump(mode="json"),
        }
    )


def by_members(
    snapshot: KnowledgeSnapshot,
    definition: DocumentDefinition,
    siblings: Sequence[DocumentDefinition],
) -> DocumentDefinition:
    """`definition` read as the figures it lists, where nothing read it whole: a word the
    document defines by naming two or more figures (핵심 지표는 매출, 대여 건수, 미반납
    건수이다), each the one valid metric of its name or a definition of it the document
    reads whole (`siblings`: 미반납 건수, the rentals whose return date is empty). A question
    saying the word asks for each. The items are those its reading listed (items); one
    that turns around (negated: 제외), of no shape read, or listing a word naming no figure
    or several, is left as it was."""
    if (
        definition.structure
        or definition.metrics
        or definition.terms
        or definition.usable
        or not definition.word
        or definition.negated is not False
    ):
        return definition
    items = definition.items
    if len(items) < 2:
        return definition
    canon = canonical(snapshot)
    defined = {
        canon(d.word): d
        for d in siblings
        if d.word and d.usable and d.structure and d is not definition
    }
    members = []
    for item in items:
        named = [m for m in metrics_named(snapshot, item) if m.status == "valid"]
        if len(named) == 1:
            members.append({"word": item, "metric": named[0].id})
        elif not named and (own := defined.get(canon(item))) is not None:
            members.append({"word": item, "definition": own.word})
        else:
            return definition
    return definition.model_copy(update={"usable": True, "members": members})


_OPPOSITE = {"in": "not in", "=": "!=", "not in": "in", "!=": "="}


def by_complement(
    snapshot: KnowledgeSnapshot,
    definition: DocumentDefinition,
    siblings: Sequence[DocumentDefinition],
) -> DocumentDefinition:
    """`definition` read as the rest of another of the document's definitions, where
    nothing read it whole: a word its reading says is the rest of another
    (complement_of: 기타 장르, 주요 장르를 제외한 나머지 장르) that the document reads as
    one condition (주요 장르 the categories IN Action, Comedy, Drama, Family), read as that
    condition turned (NOT IN). One naming no such definition, or several, is left as it
    was."""
    # Read so before any structure the model gave it: its reading says which definition it
    # is the rest of, and the model's structure of it differs between analyses (2026-12-02:
    # one analysis kept no 기타 장르, and the question counted a category named 기타).
    if definition.metrics or definition.terms or not definition.word:
        return definition
    if not definition.complement_of:
        return definition
    canon = canonical(snapshot)
    rest = canon(definition.complement_of)
    named = [
        d
        for d in siblings
        if d is not definition and d.word and d.usable and d.structure and canon(d.word) == rest
    ]
    if len(named) != 1:
        return definition
    structure = StructuredDefinition.model_validate(named[0].structure)
    if (
        structure.table is None
        or len(structure.conditions) != 1
        or structure.comparisons
        or structure.related_rows
        or structure.conditions[0].op not in _OPPOSITE
    ):
        return definition
    [condition] = structure.conditions
    turned = condition.model_copy(update={"op": _OPPOSITE[condition.op]})
    return definition.model_copy(
        update={
            "usable": True,
            "structure": structure.model_copy(update={"conditions": [turned]}).model_dump(
                mode="json"
            ),
        }
    )


def named_instances(
    snapshot: KnowledgeSnapshot, document: Document, analysis: DocumentAnalysis
) -> list[DocumentDefinition]:
    """The instances the document calls by a name of its own, each a definition of that
    name: an entity tied, by the knowledge as it is now (resolve.link), to one value of
    its concept's own key (강남점: the store whose store_id is 1). Its structure labels the
    value (code_labels), so an answer reads the name where the data has the code, and a
    question saying the name finds the value: the document's, not approved. A name
    that is the value itself, or an entity tied by the model's words, is none."""
    from core.documents.resolve import instance_names, link, own_keys

    names, own = instance_names(snapshot), own_keys(snapshot)
    concepts = {c.name: c for c in snapshot.concepts}
    found: dict[str, DocumentDefinition] = {}
    for entity in analysis.entities:
        tied = link(entity, snapshot.project_id, names, document.id, own)
        concept = concepts.get(entity.concept)
        if tied.by not in {"key", "code"} or tied.model_read or concept is None:
            continue
        # Its name a value the data holds for it: the data names it so already.
        if any(iri == tied.iri for iri, _ in names[concept.name].get(normalized(entity.name), ())):
            continue
        keyed = own_key(snapshot, concept.name, tied.iri or "")
        if keyed is None:
            continue
        table, column, value = keyed
        name = " ".join(entity.name.split())
        if not value or not name or normalized(name) == normalized(value):
            continue
        key = word(name)
        if key in found:
            continue
        aliases = list(
            {
                normalized(a): " ".join(a.split())
                for a in entity.aliases
                if normalized(a) not in {normalized(value), normalized(name), ""}
            }.values()
        )
        said = f"{name}({', '.join(aliases)})" if aliases else name
        found[key] = DocumentDefinition(
            word=name,
            meaning=f"{said}: {concept.label or concept.name} {column} {value}",
            document_id=document.id,
            document_name=document.name,
            concepts=[concept.name],
            citations=list(
                dict.fromkeys(
                    f"document:{document.id}#analysis-{analysis.version}/segment-{m.segment}"
                    for m in entity.mentions
                )
            ),
            quotes=[m.quote[:300] for m in entity.mentions[:3]],
            usable=True,
            structure=StructuredDefinition(
                mapped=True,
                code_labels=[
                    CodeLabel(table=table, column=column, value=value, label=name, aliases=aliases)
                ],
            ).model_dump(mode="json"),
        )
    return list(found.values())


def _statement_forms(statement: DocumentStatement, written: str) -> dict[str, TextForm]:
    """The statement's forms (its words prepared with the analysis) that fit its words, as
    the definition read from it holds them: for its word as written and its meaning."""
    said = basis(statement.term, statement.text, ())
    now = basis(written, statement.text.strip(), ())
    return {
        lang: form.model_copy(update={"basis": now})
        for lang, form in statement.i18n.items()
        if form.basis == said
    }


# The document's definitions with their calculations read (application/documents/
# calculation_readings).
type Calculations = Callable[
    [KnowledgeSnapshot, list[DocumentDefinition], ExpansionRepository], list[DocumentDefinition]
]


class OutOfTime(Exception):
    """A document's definitions could not all be read in the time the invocation has: none is
    left for one, or the model was too busy to answer one. None is registered (register writes
    once every one is read) and what was registered before stays: kept by its words alone, a
    definition would lose the table and the conditions it was read onto, and its observation,
    made once, would refuse the reading made later."""


class Superseded(Exception):
    """Another analysis of the document was published while this one's definitions were read,
    or the document is gone. This one registers nothing and takes nothing for gone: the
    later one's definitions, registered since, would be what its own do not hold."""


@dataclass
class Comparer:
    """How a definition is compared, as the document worker assembles it: `structure`
    reads it onto the catalog of some tables (definition_structure.structured, one model
    call; OutOfTime: there is no time for one, or it was not answered), `measure` counts two
    figures over the same rows (None: nothing measured)."""

    structure: Callable[[KnowledgeSnapshot, list[str], str, str], StructuredDefinition | None]
    # (the source's id, the SQL, the most it may scan): its result.
    measure: Callable[[str, str, int], QueryResult] | None = None
    # What one measuring query may scan at most: one whose bound (scan_estimate.
    # upper_bound) is past it, or not known, is not run; the comparison stays pending.
    scan_limit_bytes: int = MEASURE_SCAN_BYTES
    calculations: Calculations | None = None
    # The definitions of the analysis before, each calculation that another release read as one that
    # this one holds, where it does (calculation_readings.by_now). None: each as it was read.
    by_now: Calculations | None = None
    # The words of a segment of the analysis read: where the quotes of an earlier reading are
    # looked for (kept_definitions). None: no earlier reading is kept.
    text: Callable[[int], str | None] | None = None
    # Whether the analysis read is still the document's: asked once all is read, before any
    # of it is written, and again before anything is taken for gone (None: never asked).
    current: Callable[[], bool] | None = None


def compared(
    snapshot: KnowledgeSnapshot, definition: DocumentDefinition, comparer: Comparer | None
) -> DocumentDefinition:
    """`definition` with the metrics it conflicts with, is equivalent to and is pending
    of, each with why. Without a comparer, every metric its word names is pending."""
    if not definition.word:
        return _of_rule(snapshot, definition, comparer)
    named = metrics_named(snapshot, definition.word)
    terms = terms_against(snapshot, definition.word, definition.meaning)
    if not named:
        return _of_no_metric(snapshot, definition, comparer, terms)
    structure = None
    if comparer is not None:
        try:
            structure = comparer.structure(
                snapshot, catalog_slice(snapshot, named), definition.word, definition.meaning
            )
        except OutOfTime:
            raise
        except Exception:
            log.exception("document.definition_unread", extra={"word": definition.word})
    if structure is None:
        return definition.model_copy(
            update={
                "terms": terms,
                "pending": [m.id for m in named],
                "reasons": {m.id: "비교 보류: 정의를 구조로 읽지 못함" for m in named},
            }
        )
    return _against(
        snapshot,
        definition.model_copy(update={"terms": terms}),
        _as_defined(snapshot, definition, structure),
        named,
        comparer,
    )


def _as_defined(
    snapshot: KnowledgeSnapshot, definition: DocumentDefinition, read: StructuredDefinition
) -> StructuredDefinition:
    """`read` as far as it is the definition's: not the whole of it where it only counts a
    part of the figure the document's own formula makes, nor where it counts every row of its
    table for a class the definition says more of, whatever its reading calls the rest."""
    if read.mapped and counts_a_part(snapshot, definition.word, read, definition.formula):
        return lacking(read, LeftOut(words=definition.formula, what="computation"))
    if read.mapped and definition.kind == "definition" and _every_row(snapshot, read):
        return read.model_copy(
            update={"mapped": False, "unmapped": [p.words for p in read.left_out]}
        )
    return read


def _against(
    snapshot: KnowledgeSnapshot,
    definition: DocumentDefinition,
    structure: StructuredDefinition,
    named: Sequence[MetricKnowledge],
    comparer: Comparer | None,
) -> DocumentDefinition:
    """A definition of a word that metrics are `named` by, as what it was read to: each
    compared with it. Where none of them is about what it says (each of a table no relation
    ties to its own), it is one of a word no metric names."""
    outcomes = {}
    # Beside the metrics the word names, those of the same table, function and
    # conditions whose names read as the same word (its head): never just another
    # column of that table (a tax or a freight sum is no reading of 구매 금액).
    readings = [
        m
        for m in rivals(snapshot, structure, [n.id for n in named])
        if shares_head(snapshot, definition.word, m)
    ]
    for m in [*named, *readings]:
        found = compare(structure, m, snapshot)
        if found.outcome == "measure":
            figures, why = _measured(snapshot, structure, m, comparer)
            found = measured(found, figures)
            if figures is None:
                found = found.model_copy(update={"reason": f"{found.reason}: {why}"})
        outcomes[m.id] = found
    if not definition.terms and {c.outcome for c in outcomes.values()} == {"unrelated"}:
        return _read_as(snapshot, definition, structure)
    return definition.model_copy(
        update={
            "metrics": [i for i, c in outcomes.items() if c.outcome == "different"],
            "equivalent": [i for i, c in outcomes.items() if c.outcome == "equivalent"],
            "pending": [i for i, c in outcomes.items() if c.outcome == "pending"],
            "reasons": {i: c.reason for i, c in outcomes.items()},
            "structure": structure.model_dump(mode="json"),
        }
    )


def _of_no_metric(
    snapshot: KnowledgeSnapshot,
    definition: DocumentDefinition,
    comparer: Comparer | None,
    terms: list[str],
) -> DocumentDefinition:
    """A definition of a word no metric names (a classification: "a line is a quality
    issue when …"): read onto the tables the linker ranks for it; read whole, a question
    saying the word may use it (usable), as the document's, not approved. Read in part,
    what was read of it is kept beside its words (partial), with what it leaves out."""
    definition = definition.model_copy(update={"terms": terms})
    if comparer is None or terms or definition.kind not in {"definition", "metric"}:
        return definition
    tables = list(
        dict.fromkeys(
            [
                *tables_for(snapshot, f"{definition.word} {definition.meaning}"),
                *tables_holding(snapshot, definition.items),
            ]
        )
    )[:MOST_TABLES]
    try:
        structure = comparer.structure(snapshot, tables, definition.word, definition.meaning)
    except OutOfTime:
        raise
    except Exception:
        log.exception("document.definition_unread", extra={"word": definition.word})
        return definition
    if structure is None:
        return definition
    return _read_as(snapshot, definition, _as_defined(snapshot, definition, structure))


def _read_as(
    snapshot: KnowledgeSnapshot, definition: DocumentDefinition, structure: StructuredDefinition
) -> DocumentDefinition:
    """A definition of a word no metric names, as what it was read to: used by a question
    saying the word where that is the whole of it, else its words, with what was read of it
    beside them (partial)."""
    if not structure.mapped or (structure.table is None and not structure.code_labels):
        return definition.model_copy(
            update={
                "usable": False,
                "structure": None,
                "partial": _in_part(structure),
                "metrics": [],
                "equivalent": [],
                "reasons": {},
            }
        )
    outcomes = {m.id: compare(structure, m, snapshot) for m in _same_figure(snapshot, structure)}
    # The same figure under another name (결제 총액 read as 총 결제 금액 is) is said so.
    # One a condition apart is another figure by default (미반납 건수 of 대여 건수, 주요 장르
    # 대여 건수): two names and two structures say nothing of one meaning, and held as a
    # conflict, a question saying the metric's own name was asked back (2026-12-02, the
    # dev box's e52090780 before this). A conflict under another name needs the words said
    # to be one first (a synonym, an alias the document states): metrics_named reads them.
    equivalent = [i for i, c in outcomes.items() if c.outcome == "equivalent"]
    different: list[str] = []
    shown = {*equivalent, *different}
    return definition.model_copy(
        update={
            "usable": True,
            "structure": structure.model_dump(mode="json"),
            "partial": None,
            "metrics": different,
            "equivalent": equivalent,
            "reasons": {i: c.reason for i, c in outcomes.items() if i in shown},
        }
    )


def _every_row(snapshot: KnowledgeSnapshot, structure: StructuredDefinition) -> bool:
    """Whether the structure counts every row of its table though the definition says more
    than that: a class of rows with no condition of it written, whatever its reading calls
    the rest. One that says which column holds the word counts nothing."""
    from core.knowledge.definition_structure import _counts_rows

    narrowed = (
        structure.conditions
        or structure.comparisons
        or structure.related_rows
        or structure.code_labels
        or structure.reads
    )
    if not structure.table or not structure.left_out or narrowed:
        return False
    figure = structure.aggregation
    if figure is None:
        return structure.column is None
    return _counts_rows(snapshot, structure.table, figure, structure.column)


def _in_part(structure: StructuredDefinition) -> dict[str, Any] | None:
    """A structure not read whole, as it is kept beside the definition's words (partial):
    none where it says nothing and nothing of what it leaves out."""
    read = structure.model_dump(mode="json")
    said = ("table", "code_labels", "conditions", "comparisons", "related_rows", "reads")
    return read if any(read.get(k) for k in (*said, "unmapped", "left_out")) else None


def _same_figure(
    snapshot: KnowledgeSnapshot, structure: StructuredDefinition
) -> list[MetricKnowledge]:
    """The valid metrics counting or adding up what the definition does, whatever their
    name: its table, function and column (or both counting its rows: compare's same row
    count), none divided by another. Their conditions are compared, never their words."""
    from core.knowledge.definition_structure import _counts_rows

    if (
        structure.table is None
        or structure.aggregation is None
        or structure.related_rows
        or structure.comparisons
    ):
        return []
    rows = _counts_rows(snapshot, structure.table, structure.aggregation, structure.column)
    return [
        m
        for m in snapshot.metrics
        if m.status == "valid"
        and m.table == structure.table
        and m.divide_by is None
        and (
            _counts_rows(snapshot, m.table, m.aggregation, m.target_column)
            if rows
            else (m.aggregation, m.target_column) == (structure.aggregation, structure.column)
        )
    ]


def _of_rule(
    snapshot: KnowledgeSnapshot,
    definition: DocumentDefinition,
    comparer: Comparer | None,
    context: Sequence[str] = (),
    taken: Collection[str] = (),
) -> DocumentDefinition:
    """A rule read for what it assigns: the class or assignee (assigns) of the rows its
    conditions hold, read whole onto the catalog, is a usable definition of that word
    (구매본부장 승인: total_due >= 50000). Where one of its conditions is enough and all else of it
    was read, it defines that word too, by the calculation read of its words (computed). One the
    document calls by that class's name (_is_named) defines the name, and where it is not read
    whole its words do, as any definition's; not a name `taken` (_taken), whose rule is read as
    one of no name. One that assigns nothing but
    says what codes mean names them (_of_codes). Any other (a procedure, a schedule) stays
    wordless and is not kept (register)."""
    if comparer is None:
        return definition
    name = definition._ruled
    said = f"{name}: {definition.meaning}" if name else definition.meaning
    known = {t.id for t in snapshot.tables}
    tables = list(
        dict.fromkeys([*(t for t in context if t in known), *tables_for(snapshot, said)])
    )[:MOST_TABLES]
    try:
        structure = comparer.structure(snapshot, tables, "", said)
    except OutOfTime:
        raise
    except Exception:
        log.exception("document.rule_unread", extra={"rule": definition.meaning[:80]})
        return definition
    if structure is None:
        return definition
    if structure.mapped and structure.reads and not structure.assigns:
        return _of_reads(snapshot, definition, structure)
    assigned = " ".join(structure.assigns.split())
    if not assigned:
        return _of_codes(snapshot, definition, structure)
    if name in taken or not _is_named(definition, assigned, canonical(snapshot)):
        name = ""
    word = name or assigned
    either = whole_but_for_one(structure)
    if (
        not (structure.mapped or either)
        or structure.table is None
        or not (structure.conditions or structure.comparisons or structure.related_rows)
    ):
        # One of no name is no definition: what it says of the class it puts rows in is kept
        # until the document's other rules of that class are held to it (_with_figures).
        return definition.model_copy(update={"word": name, "partial": _in_part(structure)})
    named = metrics_named(snapshot, word)
    terms = terms_against(snapshot, word, definition.meaning)
    if named or terms:
        # A word the data names already: compared as its definition (a card or pending).
        return compared(snapshot, definition.model_copy(update={"word": word}), comparer)
    if either:
        return definition.model_copy(update={"word": word, "partial": _in_part(structure)})
    return definition.model_copy(
        update={"word": word, "usable": True, "structure": structure.model_dump(mode="json")}
    )


def _is_named(rule: DocumentDefinition, assigned: str, canon: Canon) -> bool:
    """Whether what its document calls a rule is the class it puts rows in: that class's name,
    or one ending in it, narrower by words the rule says itself ("Cabin Habitability Standard",
    of a cabin that meets "Habitability Standards"). Any other heading is what the rule is
    about, and no name of the rows it reads: "No-show fee" over what a no-show is charged,
    "Cancellations" over what the late ones are."""
    words = rule._ruled.split()
    return any(
        same_name(" ".join(words[at:]), assigned, canon)
        and all(says(rule.meaning, w) for w in words[:at])
        for at in range(len(words))
    )


def _taken(
    snapshot: KnowledgeSnapshot,
    rules: Sequence[DocumentDefinition],
    defined: Sequence[DocumentDefinition],
) -> set[str]:
    """The names of rules that are no one rule's word: a heading over several ("Approval": over
    50,000 by one, over 100,000 by another), a word the document itself defines, by whatever
    reading, or one the data has already, a metric's name or a term people keep (none adopted
    of this very rule): what a rule says of it is no other meaning of it."""
    canon = canonical(snapshot)
    heads = Counter(canon(d._ruled) for d in rules if d._ruled)
    by = defined_by(((d.word, d.document_id) for d in defined), canon)

    def kept(d: DocumentDefinition) -> bool:
        terms = terms_named(snapshot, d._ruled, canon)
        return bool(metrics_named(snapshot, d._ruled, canon)) or any(
            prose(d.meaning) not in prose(t.meaning) for t in terms
        )

    return {
        d._ruled
        for d in rules
        if d._ruled and (heads[canon(d._ruled)] > 1 or by(d._ruled) or kept(d))
    }


def _by_code_names(
    snapshot: KnowledgeSnapshot,
    asked: Sequence[DocumentDefinition],
    read: Sequence[DocumentDefinition],
    comparer: Comparer | None,
) -> list[DocumentDefinition]:
    """`read` (of `asked`, in their order, then the rules'), each definition that found no
    column for a condition read once more on the catalog with the names the document gives its
    codes: "a room is Closed while it is painted" is of no column of N, P and C until the
    document's own list of them is beside it. Only one read of a table with a column named so,
    and taken only where it is read to codes so named, one of which its words call by its name
    or by which it is called: what was read first stands otherwise."""
    if comparer is None:
        return list(read)
    named = snapshot.model_copy()
    named._document_definitions = [d for d in read if (d.structure or {}).get("code_labels")]
    known = with_document_labels(named)
    # Never the code itself: "a late payer" says no A, "3 months" no 3.
    codes = {
        (t.id, c.name): {
            v: {n for n in (x.meaning, x.display) if n and word(n) != word(v)}
            for v, x in c.value_labels.items()
        }
        for t in with_field_columns(known).tables
        for c in t.columns
        if f"{t.id}.{c.name}" in known._document_labels
    }
    tables = {table for table, _ in codes}

    def lacks(d: DocumentDefinition) -> bool:
        part = d.partial or d.structure
        if d.usable or part is None or part["mapped"] or part["table"] not in tables:
            return False
        return any(p["what"] in ("condition", "absent_value") for p in part.get("left_out", []))

    def by_a_code(d: DocumentDefinition) -> bool:
        whole = StructuredDefinition.model_validate(d.structure) if d.structure else None
        if whole is None or not whole.mapped:
            return False
        each = [*whole.conditions, *(c for r in whole.related_rows for c in r.conditions)]
        said = [
            (c.table, c.column, [c.value] if isinstance(c.value, str) else c.value) for c in each
        ]
        said += [(c.table, c.column, [c.value]) for c in whole.code_labels]
        read_to = [(codes[t, c], values) for t, c, values in said if (t, c) in codes]
        if not all(set(values) <= held.keys() for held, values in read_to):
            return False
        own = {name for held, values in read_to for v in values for name in held[v]}
        every = {name for held, _ in read_to for names in held.values() for name in names}
        # A code called the very word is that one, before any whose name holds it.
        by_it = {n for n in every if word(n) == word(d.word)} or {
            n for n in every if says(n, d.word)
        }
        return not own.isdisjoint(by_it | said_among(f"{d.word}\n{d.meaning}", every))

    def again(d: DocumentDefinition, first: DocumentDefinition) -> DocumentDefinition:
        if not lacks(first):
            return first
        second = compared(known, d, comparer)
        return second if by_a_code(second) else first

    with ThreadPoolExecutor(COMPARED_AT_ONCE) as pool:
        defined = list(pool.map(again, asked, read))
    return [*defined, *read[len(asked) :]]


def _of_codes(
    snapshot: KnowledgeSnapshot, definition: DocumentDefinition, structure: StructuredDefinition
) -> DocumentDefinition:
    """A rule that assigns no class but says what a column's codes mean ("rooms of view 7 face
    the sea"): those codes' names, as a list of codes' are, under the codes themselves: what
    the rule is called is its subject. One that only names the codes themselves (to weigh
    each) says no meaning, nor does what a reading calls a condition ("suites must be cleaned
    twice a day")."""
    columns = {(t.id, c.name): c for t in with_field_columns(snapshot).tables for c in t.columns}
    said = [
        c
        for c in structure.code_labels
        if word(c.label) != word(c.value)
        and not any(word(part) and word(part) in word(c.label) for part in structure.unmapped)
    ]
    codes: dict[tuple[str, str], list[str]] = {}
    for c in said:
        codes.setdefault((c.table, c.column), []).append(c.value)
    if not codes or not codes.keys() <= columns.keys():
        return definition
    called = "; ".join(
        f"{columns[place].label or place[1]}: {', '.join(dict.fromkeys(values))}"
        for place, values in codes.items()
    )
    named = StructuredDefinition(mapped=True, code_labels=said, left_out=structure.left_out)
    return definition.model_copy(
        update={
            "word": called,
            "usable": True,
            "structure": named.model_dump(mode="json"),
        }
    )


def _of_reads(
    snapshot: KnowledgeSnapshot, definition: DocumentDefinition, structure: Any
) -> DocumentDefinition:
    """A rule saying through which relation an attribute of some rows is read (대여의 지점은
    처리한 직원의 소속 매장): each read with the one relation from its rows to the column's
    table, and the concept that column is of (route_rules applies them). Of several
    relations, the one the rule names: the table it passes through ranked by the rule's
    words well ahead of the others' (처리한 직원: the staff table, not the inventory's;
    _named_path). Those that reach one row today are several still (plan/same_rows.py): the
    rule is kept past the day their rows part. A read with no such
    relation, or several still, or a column of no concept, is left out; a rule of no read
    left is unkept."""
    from core.query.linking import index_for
    from core.query.plan.resolve_tables import relationships

    bound = {
        (b.table, b.columns[0]): c.name
        for c in snapshot.concepts
        for b in c.bindings
        if b.aligned and len(b.columns) == 1
    }
    named = {t: score for t, score in index_for(snapshot).rank(definition.meaning) if score > 0}
    joins = {j.id: j for j in snapshot.joins}
    reads = []
    for read in structure.reads:
        concept = bound.get((read.table, read.column))
        paths = tuple(
            tuple(j.id for j in chain)
            for group in relationships(snapshot, read.rows, read.table)
            for chain in group
        )
        if len(paths) > 1:
            paths = _named_path(paths, joins, named, read.rows, read.table)
        if concept is None or len(paths) != 1:
            continue
        reads.append({**read.model_dump(mode="json"), "via": list(paths[0]), "concept": concept})
    names = list(dict.fromkeys(" ".join(r["name"].split()) for r in reads if r["name"].strip()))
    if not reads or not names:
        return definition
    body = structure.model_dump(mode="json")
    body["reads"] = reads
    return definition.model_copy(
        update={"word": ", ".join(names), "usable": True, "structure": body}
    )


# How far ahead of the next the relation a rule's words name must be to be the one it means.
NAMED_AHEAD = 1.5


def _named_path(
    paths: Sequence[tuple[str, ...]],
    joins: dict[str, Any],
    named: dict[str, float],
    start: str,
    goal: str,
) -> tuple[tuple[str, ...], ...]:
    """Of several relations, the one the rule's words name: each scored by the least its
    words rank a table it passes through (`named`), kept when NAMED_AHEAD of the next."""
    scored = sorted(
        (
            (min((named.get(t, 0.0) for t in through), default=0.0), p)
            for p in paths
            if (through := _through(joins, p, start, goal))
        ),
        key=lambda x: -x[0],
    )
    if not scored or scored[0][0] <= 0:
        return ()
    if len(scored) > 1 and scored[0][0] < NAMED_AHEAD * scored[1][0]:
        return ()
    return (scored[0][1],)


def _through(joins: dict[str, Any], path: Sequence[str], start: str, goal: str) -> set[str]:
    """The tables a relation passes through between its rows and the column's table."""
    tables = {
        t for j in path if (join := joins.get(j)) for t in (join.child_table, join.parent_table)
    }
    return tables - {start, goal}


def one_per_structure(
    snapshot: KnowledgeSnapshot, found: list[DocumentDefinition]
) -> list[DocumentDefinition]:
    """A document's definitions of one word read as one structure, as one: the same
    definition said twice in other words ("집계한다", "집계합니다") is one alternative,
    cited where each is said, not two. One not read as a structure stays as it is."""
    canon = canonical(snapshot)
    kept: list[DocumentDefinition] = []
    by_key: dict[tuple[str, str], int] = {}
    for d in found:
        if d.structure is None:
            kept.append(d)
            continue
        # The same structure as it means (50000 and 50000.00 one number: structure_key).
        key = (canon(d.word), structure_key(StructuredDefinition.model_validate(d.structure)))
        if key not in by_key:
            by_key[key] = len(kept)
            kept.append(d)
            continue
        first = kept[by_key[key]]
        kept[by_key[key]] = first.model_copy(
            update={
                "citations": list(dict.fromkeys([*first.citations, *d.citations])),
                "quotes": list(dict.fromkeys([*first.quotes, *d.quotes]))[:3],
                "also_called": list(dict.fromkeys([*first.also_called, *d.also_called])),
            }
        )
    return kept


def _of_their_lists(
    snapshot: KnowledgeSnapshot, analysis: DocumentAnalysis, found: list[DocumentDefinition]
) -> list[DocumentDefinition]:
    """The definitions of the values a list of the document names, each read on the column its
    list is of (core.documents.listed_values)."""
    read = of_their_lists(snapshot, analysis, found)
    return [_read_as(snapshot, d, read[i]) if i in read else d for i, d in enumerate(found)]


def _with_figures(
    snapshot: KnowledgeSnapshot, found: list[DocumentDefinition], comparer: Comparer | None
) -> list[DocumentDefinition]:
    """The definitions with those that list the document's figures read as them (by_members),
    none read whole that is built on another no column holds: what it was read to is another
    figure's (built_on). One held no more may be what a third is built on."""
    while True:
        figures = [by_members(snapshot, d, found) for d in found]
        built = built_on(snapshot, figures)
        if not built:
            return figures
        for i, names in built.items():
            d = found[i]
            read = lacking(
                StructuredDefinition.model_validate(d.structure),
                *(LeftOut(words=name, what="condition") for name in names),
            )
            named = metrics_named(snapshot, d.word)
            found[i] = (
                _against(snapshot, d, read, named, comparer)
                if named
                else _read_as(snapshot, d, read)
            )


def _measured(
    snapshot: KnowledgeSnapshot,
    structure: StructuredDefinition,
    metric: MetricKnowledge,
    comparer: Comparer | None,
) -> tuple[tuple[float, float] | None, str]:
    """The two figures over the same rows, or none and why not."""
    if comparer is None or comparer.measure is None:
        return None, "측정 수단 없음"
    tables = {t.id: t for t in snapshot.tables}
    ours, theirs = tables.get(structure.table or ""), tables.get(metric.table)
    # Counted whole (every row each reads): only tables of one source, each small
    # enough to read whole (definitions.WHOLE_ROWS), as a definition pair is.
    if ours is None or theirs is None or ours.source_id != theirs.source_id:
        return None, "다른 소스의 테이블"
    if any(t.rows is None or t.rows > WHOLE_ROWS for t in (ours, theirs)):
        return None, "행 수를 모르거나 큰 테이블"
    if not measurable(structure):
        return None, "다른 테이블의 조건이 있어 같은 조건으로 셀 수 없음"
    query = measurement(snapshot, as_metric(structure, metric), metric)
    if query is None:
        return None, "계산할 수 없는 정의"
    sql, read = query
    bound = upper_bound(snapshot, sql)
    if bound is None:
        return None, "읽을 양을 미리 알 수 없음"
    if bound > comparer.scan_limit_bytes:
        return None, f"읽을 양이 한도를 넘음 ({bound:,} > {comparer.scan_limit_bytes:,} bytes)"
    try:
        return read(comparer.measure(ours.source_id, sql, comparer.scan_limit_bytes).rows), ""
    except Exception:
        log.exception("document.definition_unmeasured", extra={"metric": metric.id})
        return None, "측정 실패"


def _need(
    snapshot: KnowledgeSnapshot, held: list[DocumentDefinition], metrics: list[str]
) -> DecisionNeed:
    """The card: which definition the word is, the document's and the data's, cited."""
    by_id = {m.id: m for m in snapshot.metrics}
    shown = [by_id[i] for i in metrics if i in by_id]
    written = held[0].word
    documents = [f"문서 '{d.document_name or d.document_id}': {d.meaning}" for d in held]
    why = {i: r for d in held for i, r in d.reasons.items()}
    data = [
        f"데이터 지표 '{m.label}': {metric_conditions(snapshot, m) or '조건 없음'}"
        + (f" ({why[m.id]})" if m.id in why else "")
        for m in shown
    ]
    terms = sorted({t for d in held for t in d.terms})
    known = [
        f"프로젝트 용어 '{t.term}': {t.meaning}" for t in snapshot.terms if t.term in set(terms)
    ]
    return DecisionNeed(
        question=f"'{written}'을(를) 어떤 정의로 볼까요?",
        reason=(
            "문서의 정의와 프로젝트에서 사용 중인 정의가 다릅니다. 결정 전까지 이 말을 쓰는 "
            "질문은 어느 정의로 볼지 되묻습니다. " + " / ".join([*documents, *data, *known])
        )[:1800],
        alternatives=[*documents, *data, *known][:12],
        affected=[f"definition:metric:{i}" for i in metrics]
        + [f"definition:term:{t}" for t in terms],
        members=list(
            dict.fromkeys([*(m.table for m in shown), *(f"document:{d.document_id}" for d in held)])
        ),
        impact="unknown",
    )


def _context(
    snapshot: KnowledgeSnapshot, case_id: str, held: list[DocumentDefinition]
) -> dict[str, Any]:
    metrics = list(dict.fromkeys(i for d in held for i in d.metrics))
    need = _need(snapshot, held, metrics)
    registration = classify(grounded=True, need=need)
    diagnostics = _unheld(held)
    return {
        **({"calculation_diagnostics": diagnostics} if diagnostics else {}),
        **registration.model_dump(mode="json"),
        "decision_key": fingerprint(
            [
                snapshot.project_id,
                "document-definition",
                case_id,
                need.model_dump(mode="json"),
                sorted((d.candidate_id, d.document_id) for d in held),
            ]
        ),
        # What a question reads while it is undecided (pending), beside the need.
        "definition": {
            "word": held[0].word,
            "alternatives": [d.model_dump(mode="json") for d in held],
        },
    }


def _unheld(held: list[DocumentDefinition]) -> dict[str, Any]:
    """What a card keeps of the calculations read and not held, beside its alternatives (a
    release before reads a calculation there as one that is)."""
    return {
        fingerprint([d.document_id, d.candidate_id, d.word]): d.calculation.model_dump(mode="json")
        for d in held
        if d.calculation is not None and d.calculation.held is None
    }


def _held(row_data: dict[str, Any] | None) -> list[DocumentDefinition]:
    found = ((row_data or {}).get("definition") or {}).get("alternatives", [])
    definitions = [DocumentDefinition.model_validate(d, context=STORED) for d in found]
    diagnostics = (row_data or {}).get("calculation_diagnostics")
    if isinstance(diagnostics, dict):
        for d in definitions:
            key = fingerprint([d.document_id, d.candidate_id, d.word])
            if d.calculation is not None or key not in diagnostics:
                continue
            try:
                reading = ReadCalculation.model_validate(diagnostics[key])
            except ValueError:
                continue
            if reading.held is None:
                d.calculation = reading
    return definitions


def _classify(records: ExpansionRepository, project: str, case_id: str, disposition: str) -> None:
    """The case's class: a decision stays one; source is written only to a case without."""
    key = CLASS + case_id
    for _ in range(4):
        row = records.get(project, key)
        if row is not None and (disposition == "source" or row.data["disposition"] == disposition):
            return
        body = {
            "disposition": disposition,
            "reason": "use.requires_choice"
            if disposition == "decision"
            else "source.available_without_canonical_adoption",
            "policy": EXTRACTOR,
        }
        try:
            records.transact(project, {key: row.revision if row else None}, {key: body})
            return
        except ExpansionConflict:
            continue


def _hold(
    records: ExpansionRepository,
    snapshot: KnowledgeSnapshot,
    definition: DocumentDefinition,
) -> None:
    """The case's card, with this definition among its alternatives (one per candidate
    and document), written when it changes: an unchanged re-analysis moves only its
    citations to the analysis now published, its decision (decision_key) the same."""
    key = CONTEXT + definition.case_id
    for _ in range(6):
        row = records.get(snapshot.project_id, key)
        held = [
            d
            for d in _held(row.data if row else None)
            if (d.candidate_id, d.document_id) != (definition.candidate_id, definition.document_id)
        ]
        held.append(definition)
        context = _context(snapshot, definition.case_id, held)
        if row is not None and row.data == context:
            return
        try:
            records.transact(
                snapshot.project_id, {key: row.revision if row else None}, {key: context}
            )
            return
        except ExpansionConflict:
            continue
    raise ExpansionConflict("The definition's decision is being written; retry")


def registered_first(
    found: list[DocumentDefinition],
) -> tuple[list[DocumentDefinition], list[tuple[DocumentDefinition, str]]]:
    """The definitions of a document registered, at most MOST_DEFINITIONS of a word and, of
    the rules of none, MOST_RULES it calls by a name and MOST_RULES others, and those left with
    why (2026-12-08 audit: a glossary of 197 had its formulas after the hundredth).
    A word another definition says by its short form ("MCR" beside "Mesh Complexity Ratio
    (MCR)") with the same formula or words is that one's alias: the longer is read by
    both forms (word_forms). Formulas first, then metrics, then the lists of what a word may
    be (a code table's: each names every code of one column), then the other words, then the
    rules of no word, each in the analysis's order. The rules are counted apart: a handbook's
    163 took the room of the code table on its last page, and every question of a state was
    asked back; counted after the words, none was read of a glossary of a hundred. So are
    those with a name: in nine documents they took the room of 26 others (2026-12-24)."""
    from core.query.definition_choice import word_forms

    shorts: dict[str, list[DocumentDefinition]] = {}
    for d in found:
        for form in word_forms(d.word)[1:] if d.word else []:
            shorts.setdefault(word(form), []).append(d)
    left: list[tuple[DocumentDefinition, str]] = []
    distinct: list[DocumentDefinition] = []
    for d in found:
        longer = [
            e
            for e in shorts.get(word(d.word), [])
            if e is not d
            and ((d.formula and d.formula == e.formula) or prose(d.meaning) == prose(e.meaning))
        ]
        if longer:
            left.append((d, f"alias_of:{longer[0].word}"))
        else:
            distinct.append(d)
    worded = sorted((d for d in distinct if d.word), key=_registered_before)
    # A rule the document names first: the name is one a question may say.
    named = [d for d in distinct if not d.word and d._ruled]
    others = [d for d in distinct if not d.word and not d._ruled]
    rooms = [(worded, MOST_DEFINITIONS), (named, MOST_RULES), (others, MOST_RULES)]
    left += [(d, "capped") for each, most in rooms for d in each[most:]]
    return [d for each, most in rooms for d in each[:most]], left


def _registered_before(d: DocumentDefinition) -> int:
    if d.formula:
        return 0
    if d.kind == "metric":
        return 1
    return 2 if len(d.items) > 1 else 3


def registration_run(
    document: Document, analysis: DocumentAnalysis, read_on: int | None = None
) -> str:
    """The run a document analysis's definitions are observed in: the analysis's own, or,
    registered again on a knowledge version `read_on` published since (its document
    analysed before any table's knowledge was: documents_before_tables), one of its own."""
    run = f"document:{document.id}:analysis:{analysis.version}"
    return run if read_on is None else f"{run}:knowledge:{read_on}"


def register(
    registry: ExpansionRegistry,
    document: Document,
    analysis: DocumentAnalysis,
    current: KnowledgeSnapshot | None,
    comparer: Comparer | None = None,
    *,
    again: bool = False,
) -> list[str]:
    """Each distinct definition of the document as a term candidate with its citations;
    a decision card where it conflicts with `current` (the active knowledge, as stored:
    its metric ids are those questions read), compared by `comparer`; one pending of
    its comparison kept apart. The candidates' ids. `again`: registered again on
    `current`, published since the analysis registered them with no knowledge to read
    them on (application/documents/documents_before_tables): the observations a run of
    their own, of the version read on (registration_run), the analysis's own left as they
    were (an observation is made once: the same one read otherwise is a conflict).

    Every definition is read before any is written: OutOfTime, raised where the comparer has
    no time for one, and Superseded, where the document has another analysis by then, leave
    all as it was."""
    read_on = current.version if again and current is not None else None
    found, left = registered_first(definitions_of(document, analysis))
    if left:
        log.warning(
            "document.definitions_left",
            extra={
                "document": document.id,
                "definitions": len(found) + len(left),
                "left": [{"word": d.word, "why": why} for d, why in left],
            },
        )
    ids = []
    carded: set[str] = set()
    kept: set[str] = set()
    if current is not None:
        # Each its own model call (and a measure, when it reads as a metric's figure): read
        # COMPARED_AT_ONCE at a time, in their order. One after another, a glossary page's
        # fifteen took 40 s of its 88 s analysis (2026-11-30).
        with ThreadPoolExecutor(COMPARED_AT_ONCE) as pool:
            read = list(
                pool.map(lambda d: compared(current, d, comparer), [d for d in found if d.word])
            )
        # A rule is read on the tables the document's own definitions are read on, beside
        # those its words rank (its words alone rank another table's "총액" first).
        own = [
            t
            for d in read
            if d.structure
            for t in [
                d.structure.get("table"),
                *(c["table"] for c in d.structure.get("code_labels", [])),
            ]
            if t
        ]
        with ThreadPoolExecutor(COMPARED_AT_ONCE) as pool:
            rules = [d for d in found if not d.word]
            taken = _taken(current, rules, read)
            read += pool.map(lambda d: _of_rule(current, d, comparer, own, taken), rules)
        read = _by_code_names(current, [d for d in found if d.word], read, comparer)
        read = _of_their_lists(current, analysis, read)
        found = one_per_structure(current, read)
        # A definition read by no structure, read by the instances it lists.
        found = [by_instances(current, analysis, d) for d in found]
        # One read by neither, read as the figures it lists (the document's own beside).
        found = _with_figures(current, found, comparer)
        # One saying it is the rest of another (기타 장르), read as that one turned.
        found = [by_complement(current, d, found) for d in found]
        # What was read of one in part stands beside its words alone.
        found = [
            d.model_copy(update={"partial": None}) if d.structure or d.members else d for d in found
        ]
        # One read by none of them, naming the catalog's columns: the document's words.
        found = [formulas(current, d) for d in found]
        # The instances it names (by no definition of their own): their values labelled.
        canon = canonical(current)
        said = {canon(d.word) for d in found if d.word}
        found += [
            d for d in named_instances(current, document, analysis) if canon(d.word) not in said
        ]
    # A rule read for no class or assignee (or with no knowledge to read it on) is no
    # definition of any word.
    found = [d for d in found if d.word]
    if current is not None and comparer is not None and comparer.calculations is not None:
        try:
            found = comparer.calculations(current, found, registry.records)
        except Exception as error:
            log.warning("document.calculations_skipped error=%s", type(error).__name__)
    if current is not None and comparer is not None and comparer.text is not None:
        found = _with_kept(registry.records, current, document, analysis, found, comparer)
        found = with_basis(current, document, found)
    _still_current(document, comparer)
    for definition in found:
        definition = rebased(definition)
        metrics, terms = definition.metrics, definition.terms
        change = TermAdd(
            term=TermKnowledge(
                term=definition.word,
                meaning=definition.meaning,
                source=f"document:{document.id}",
                added_by=document.uploaded_by,
                added_at=analysis.created_at,
            )
        )
        candidate: Candidate = registry.observe(
            document.project_id,
            change,
            source_kind="document",
            source_id=document.id,
            content_version=document.file_version
            or document.sha256
            or f"analysis:{analysis.version}",
            locator="definition:" + fingerprint([word(definition.word), prose(definition.meaning)]),
            extractor=EXTRACTOR,
            run_id=registration_run(document, analysis, read_on),
            knowledge_version=(analysis.knowledge_version or 0) if read_on is None else read_on,
            references=definition.citations,
            # Its words in other languages are no part of what was observed: kept apart
            # (candidate_texts), so preparing them makes no candidate and moves no case.
            # Nor its formula as written: kept with what it is held as (_keep_pending), so an
            # analysis before it observed the same definition. Nor what a reading of it leaves
            # out, in the reader's own words: read again, it is the same definition.
            original={"statement": definition.model_dump(mode="json", exclude=_NOT_OBSERVED)},
            original_family=source_family(document.sha256),
        )
        ids.append(candidate.id)
        _keep_texts(registry.records, document.project_id, candidate, definition)
        held = definition.model_copy(
            update={"case_id": candidate.case_id, "candidate_id": candidate.id}
        )
        if current is None or not (metrics or terms):
            _classify(registry.records, document.project_id, candidate.case_id, "source")
            # One with no knowledge to read it on (its document analysed before any table's
            # knowledge was published) is kept all the same, unread: read on the project's
            # whole knowledge when a question is asked (core.knowledge.document_definitions.
            # read_unread), then held to the asker's view as every other.
            if current is None or held.pending or held.usable or held.named or held.read_as_words:
                _keep_pending(registry.records, document.project_id, held)
                kept.add(candidate.id)
            continue
        _classify(registry.records, document.project_id, candidate.case_id, "decision")
        carded.add(candidate.id)
        _hold(registry.records, current, held)
    # One published while these were written registers its own: what it holds stays.
    _still_current(document, comparer)
    _prune(registry.records, document, carded, current)
    _prune_pending(registry.records, document, kept)
    return ids


def _with_kept(
    records: ExpansionRepository,
    snapshot: KnowledgeSnapshot,
    document: Document,
    analysis: DocumentAnalysis,
    found: list[DocumentDefinition],
    comparer: Comparer,
) -> list[DocumentDefinition]:
    """`found` with what the document's analysis before read that stands (kept_definitions),
    each compared with the metrics of now as one read now is. One a person decided against is
    none of them, one adopted is."""
    assert comparer.text is not None
    project = document.project_id
    decided = {
        row.key.removeprefix(CANDIDATE): row.data.get("status")
        for row in every(records, project, CANDIDATE)
    }
    every_one = [d for _, those in _rows(records, project, PENDING) for d in those]
    before = [
        d
        for d in every_one
        if d.document_id == document.id and decided.get(d.candidate_id) in ("open", "adopted")
    ]
    if not before:
        return found
    others = [
        d
        for d in every_one
        if d.document_id != document.id and decided.get(d.candidate_id) == "open"
    ]
    if comparer.by_now is not None:
        before = comparer.by_now(snapshot, before, records)
    adopted = {candidate for candidate, status in decided.items() if status == "adopted"}
    stand, read = kept(snapshot, document, analysis, found, before, others, comparer.text, adopted)
    if stand:
        log.info(
            "document.definitions_kept %s",
            json.dumps(
                {
                    "document": document.id,
                    "kept": sorted({d.word for d in stand}),
                    "read_anew": sorted({d.word for d in stand if d.read_anew}),
                },
                ensure_ascii=False,
            ),
        )
    return [*read, *(_compared_now(snapshot, d, comparer) for d in stand)]


def _compared_now(
    snapshot: KnowledgeSnapshot, d: DocumentDefinition, comparer: Comparer
) -> DocumentDefinition:
    """A definition read before beside the metrics and terms its word names now."""
    named = metrics_named(snapshot, d.word)
    terms = terms_against(snapshot, d.word, d.meaning)
    plain = d.model_copy(
        update={"terms": terms, "metrics": [], "equivalent": [], "pending": [], "reasons": {}}
    )
    if not named:
        return plain
    if d.structure is None:
        why = dict.fromkeys((m.id for m in named), "비교 보류: 정의를 구조로 읽지 못함")
        return plain.model_copy(update={"pending": [m.id for m in named], "reasons": why})
    structure = StructuredDefinition.model_validate(d.structure)
    return _against(snapshot, plain, structure, named, comparer)


def _still_current(document: Document, comparer: Comparer | None) -> None:
    if comparer is not None and comparer.current is not None and not comparer.current():
        raise Superseded(document.id)


def _keep_texts(
    records: ExpansionRepository,
    project: str,
    candidate: Candidate,
    definition: DocumentDefinition,
    *,
    strict: bool = False,
) -> None:
    """The definition's words in other languages kept beside its candidate (its word and
    meaning) and its case (its word): what the review list and detail show. A failure to
    keep them is said, never the registration's; `strict` (with_texts, a retry): raised,
    so the step stays due."""
    from application.knowledge import candidate_texts

    if not definition.i18n:
        return
    words = basis(definition.word, definition.meaning, ())
    target = basis(candidate.target, "", ())
    labels = {
        lang: TextForm(label=f.label, origin="generated", basis=target)
        for lang, f in definition.i18n.items()
        if f.label
    }
    try:
        candidate_texts.put(records, project, candidate.id, words, definition.i18n)
        if labels:
            candidate_texts.put(records, project, candidate.case_id, target, labels)
    except Exception:
        if strict:
            raise
        log.warning("document.definition_texts_unkept", exc_info=True)


def _pending_key(document_id: str, candidate_id: str) -> str:
    return f"{PENDING}{document_id}#{candidate_id}"


def _keep_pending(records: ExpansionRepository, project: str, held: DocumentDefinition) -> None:
    """A definition pending of its comparison, kept apart from the cards."""
    key = _pending_key(held.document_id, held.candidate_id)
    body = {"definition": held.model_dump(mode="json")}
    if held.calculation is not None and held.calculation.held is None:
        body["calculation_diagnostic"] = held.calculation.model_dump(mode="json")
    for _ in range(4):
        row = records.get(project, key)
        if row and row.data == body:
            return
        try:
            records.transact(project, {key: row.revision if row else None}, {key: body})
            return
        except ExpansionConflict:
            continue


def _prune_pending(records: ExpansionRepository, document: Document, kept: set[str]) -> None:
    """This document's pending definitions its analysis now does not hold."""
    prefix = f"{PENDING}{document.id}#"
    after = ""
    while True:
        rows, following = records.page(document.project_id, prefix, 100, after)
        for row in rows:
            if row.key.removeprefix(prefix) in kept:
                continue
            try:
                records.transact(document.project_id, {row.key: row.revision}, {}, {row.key})
            except ExpansionConflict:
                log.warning("document.pending_definition_unpruned", extra={"key": row.key})
        if following is None:
            return
        after = following


def _prune(
    records: ExpansionRepository,
    document: Document,
    carded: set[str],
    current: KnowledgeSnapshot | None,
) -> None:
    """This document's alternatives its analysis now does not hold against the data (the
    statement gone, or no longer in conflict) taken off their cards; a card left with
    none is no decision any more: its case is source knowledge again."""
    after = ""
    while True:
        rows, following = records.page(document.project_id, CONTEXT, 100, after)
        for row in rows:
            held = _held(row.data)
            kept = [d for d in held if d.document_id != document.id or d.candidate_id in carded]
            if not held or len(kept) == len(held):
                continue
            case_id = row.key.removeprefix(CONTEXT)
            klass = records.get(document.project_id, CLASS + case_id)
            try:
                if kept and current is not None:
                    records.transact(
                        document.project_id,
                        {row.key: row.revision},
                        {row.key: _context(current, case_id, kept)},
                    )
                elif kept:
                    continue  # no knowledge to say the card again with: left as it is
                else:
                    records.transact(
                        document.project_id,
                        {row.key: row.revision, CLASS + case_id: klass.revision if klass else None},
                        {
                            CLASS + case_id: {
                                "disposition": "source",
                                "reason": "source.available_without_canonical_adoption",
                                "policy": EXTRACTOR,
                            }
                        },
                        {row.key},
                    )
            except ExpansionConflict:
                log.warning("document.definition_card_unpruned", extra={"case": case_id})
        if following is None:
            return
        after = following


# Which of these documents of a project are still there, by id (usable_documents).
type Usable = Callable[[str, Collection[str]], Container[str]]


def pending(
    records: ExpansionRepository,
    project: str,
    *,
    with_decisions: bool = False,
    usable: Usable = lambda _project, documents: documents,
) -> list[DocumentDefinition]:
    """The documents' definitions whose card is not decided yet: its case open, prepared
    or deferred, its candidate open (not adopted, rejected or kept apart), its document
    still `usable` (not deleted, replaced or blocked); and those pending of their comparison (no
    card: said beside an answer, never asked), whose candidate is open. `with_decisions`:
    what owners decided of their averages listed with them, those adopted as terms among
    them (weight_reviews.decided: a question's list, document_definitions.for_questions).

    One computed by what another document says too is computed so while that one is there: with
    the memo gone that said which rows a figure leaves out, nobody says it any more, and the
    figure was counted without them from then on (2026-12-27). It is its document's words then,
    until it is read again (read_with_one_gone).

    Listed as the documents say them, by name, each in the order of its passages: a candidate's
    id is drawn anew at each registration, and in the order of the ids the same documents gave
    a question one sentence of a word here and another there (2026-12-24: 13 of 779 words)."""
    from application.knowledge.weight_reviews import decided

    # Each with what was read of its calculation, held or not.
    stated: list[tuple[DocumentDefinition, ReadCalculation | None]] = []
    # Read a page of rows at a time, and each document looked up once: read one definition
    # at a time they were cut short past two hundred, in the order of the documents' ids, and
    # no question was given what the others define (2026-12-24).
    undecided = {
        row.key.removeprefix(CANDIDATE)
        for row in every(records, project, CANDIDATE)
        if row.data.get("status") == "open"
    }
    for row in every(records, project, PENDING):
        d = DocumentDefinition.model_validate(row.data["definition"], context=STORED)
        if d.candidate_id not in undecided:
            continue
        # A structure is less than what its document says where no calculation of all of it
        # could be held (definition_meaning.short_of_rules); one of words alone is its words.
        [read] = _of_row(row.key, row.data)
        if not d.structure:
            d._beside = rules_beside(read)
        stated.append((read if d.structure else d, read.calculation))
    for row in every(records, project, CONTEXT):
        if not (alternatives := _held(row.data)):
            continue
        case = records.get(project, "CASE#" + row.key.removeprefix(CONTEXT))
        if case is None or ReviewCase.model_validate(case.data).state not in _UNDECIDED:
            continue
        stated += [(d, d.calculation) for d in alternatives if d.candidate_id in undecided]
    found = with_names_read(stated)
    ruling = {id(d): [at for of in rules_beside(d) for rule in of for at in rule.of] for d in found}
    each = ((d.document_id, *_stands_on(d), *ruling[id(d)]) for d in found)
    there = usable(project, dict.fromkeys(at for of in each for at in of).keys())
    found = [_while_there(d, there) for d in found if d.document_id in there]
    found.sort(key=as_written)
    return [*(decided(records, project) if with_decisions else []), *found]


def _stands_on(d: DocumentDefinition) -> list[str]:
    """The documents what is computed of a definition is taken from."""
    return d.calculation.stands_on if d.calculation is not None else []


def _while_there(d: DocumentDefinition, there: Container[str]) -> DocumentDefinition:
    """`d`, what is computed of it kept only while all it is taken from is `there`. What that was
    stays: who may not read one of them is given it as before any rule was read (scoped), whether
    that one is there or gone. So are the rules told beside it that one still there says."""
    read, said = d.calculation, rules_beside(d)
    still = said.only(lambda rule: all(at in there for at in rule.of))
    if read is None:
        if still != said:
            d = d.model_copy()
            d._beside = still
        return d
    if all(at in there for at in _stands_on(d)):
        if still == said:
            return d
        return d.model_copy(update={"calculation": read.model_copy(update=still._asdict())})
    of_none = ReadCalculation(
        why="rules_unread",
        rules_of=read.rules_of,
        taken_from=read.taken_from,
        words_from=read.words_from,
        **still._asdict(),
    )
    return d.model_copy(update={"calculation": of_none})


def read_with_one_gone(records: ExpansionRepository, project: str, usable: Usable) -> list[str]:
    """The documents with a definition computed by what one says that is there no more, by id:
    its calculations are to be read again (application/documents/documents_gone). Not for a word
    whose meaning alone that one gave and a person adopted as a term: a question is given it."""
    all_ = listed(records, project)
    held = [(d, read) for d in all_ if (read := d.calculation) is not None and read.comes_from]
    asked = dict.fromkeys(at for d, read in held for at in (d.document_id, *read.comes_from))
    there = usable(project, asked.keys())
    if all(at in there for at in asked):
        return []
    adopted = {
        row.key.removeprefix(CANDIDATE)
        for row in every(records, project, CANDIDATE)
        if row.data.get("status") == "adopted"
    }
    terms = {(d.document_id, d.word) for d in all_ if d.candidate_id in adopted}

    def gone(read: ReadCalculation) -> bool:
        words = [
            at
            for at in read.words_from
            if not any((at, word) in terms for word in read.written_with)
        ]
        return any(at not in there for at in (*read.stands_on, *words))

    return sorted({d.document_id for d, read in held if d.document_id in there and gone(read)})


def as_written(d: DocumentDefinition) -> tuple[Any, ...]:
    """Where a definition stands among those of its project's documents: nothing drawn at
    random tells two apart but where all they say is alike."""
    said = d.document_name, first_passage(d), d.word, d.meaning, d.kind, d.formula
    return *said, d.document_id, d.candidate_id


def set_aside(
    records: ExpansionRepository,
    project: str,
    document: str,
    undecided: Iterable[DocumentDefinition],
) -> set[tuple[str, str]]:
    """What a document states that is not among the `undecided` (pending): each statement
    someone decided of, by its word and its meaning (an analysis after reads it again)."""
    listed = {
        (d.word, d.meaning)
        for _, found in _rows(records, project, f"{PENDING}{document}#")
        for d in found
        if d.document_id == document
    }
    return listed - {(d.word, d.meaning) for d in undecided if d.document_id == document}


def listed(records: ExpansionRepository, project: str) -> list[DocumentDefinition]:
    """Every definition registered of the documents, whatever was decided of it, each with
    what was read of its calculation, held or not."""
    return [d for _, found in _rows(records, project, PENDING) for d in found]


def pending_revision(records: ExpansionRepository, knowledge: Any) -> Callable[[str], object]:
    """What moves whenever `pending` may read otherwise, read as it is now in any process
    (QuestionRunner.definitions_revision): the registry's revision (each write of its rows:
    a definition registered, rewritten or pruned, a card or candidate decided, an extraction
    blocked) and the evidence's (`knowledge.source_revision`: a document withdrawn, as it
    is deleted). A document's analysis begun again is neither until it registers what it
    reads: its definitions are those it registered last until then."""
    return lambda project: (records.revision(project), knowledge.source_revision(project))


def unread_documents(records: ExpansionRepository, project: str) -> list[str]:
    """The documents, by id, holding a definition kept unread (register: no knowledge was
    there to read it on, its document analysed before any table's knowledge was
    published): those to register again on the knowledge published since (application/
    documents/documents_before_tables)."""
    found: set[str] = set()
    after = ""
    while True:
        rows, following = records.page(project, PENDING, 100, after)
        for row in rows:
            held = DocumentDefinition.model_validate(row.data["definition"], context=STORED)
            if unread(held):
                found.add(held.document_id)
        if following is None:
            return sorted(found)
        after = following


def held_of(
    records: ExpansionRepository, project: str, candidate: Candidate
) -> DocumentDefinition | None:
    """The document's definition a candidate is held as (its card's alternative, or kept
    apart: PENDING), with the structure it was read as and the names its document gives it; None
    when neither holds it."""
    row = records.get(project, CONTEXT + candidate.case_id)
    for d in _held(row.data if row else None):
        if d.candidate_id == candidate.id:
            return with_names_read([(d, d.calculation)])[0]
    after = ""
    while True:
        rows, following = records.page(project, PENDING, 100, after)
        for r in rows:
            if r.key.endswith("#" + candidate.id):
                d = DocumentDefinition.model_validate(r.data["definition"], context=STORED)
                [read] = _of_row(r.key, r.data)
                return with_names_read([(d, read.calculation)])[0]
        if following is None:
            return None
        after = following


def adopted_term(
    snapshot: KnowledgeSnapshot, held: DocumentDefinition, term: TermKnowledge
) -> TermKnowledge:
    """The term a person adopts a document's definition as: its meaning and refers as a
    question read it before (definition_choice.document_term), said as adopted, and the
    definition kept with it (document_definition) so its code labels and route rules hold
    as they did. Who and when stay the candidate's. One read by no structure is the term
    as it was observed (its words)."""
    from core.query.definition_choice import document_term

    if not held.structure or not held.structure.get("mapped"):
        if (
            (held.formula or (held.calculation and held.calculation.held))
            and term.term == held.word
            and term.meaning == held.meaning
            and term.source == f"document:{held.document_id}"
            and not term.refers
        ):
            kept = held.model_dump(mode="json", exclude={"partial"})
            return term.model_copy(update={"document_definition": kept})
        return term
    read = document_term(snapshot, held, added_by=term.added_by, at=term.added_at, said="채택")
    kept = held.model_dump(
        mode="json",
        include={
            "word",
            "meaning",
            "kind",
            "document_id",
            "document_name",
            "citations",
            "structure",
            "formula",
            "named",
            "calculation",
            "also_called",
        },
    )
    return term.model_copy(
        update={"meaning": read.meaning, "refers": read.refers, "document_definition": kept}
    )


def _review_questions(
    records: ExpansionRepository,
    snapshot: KnowledgeSnapshot,
    original: DocumentDefinition,
    candidate_id: str,
    case_id: str,
    pending_rows: dict[str, dict[str, Any]],
    *,
    published: bool = False,
) -> list[dict[str, str]]:
    """Read only this candidate's current document evidence, never other alternatives."""
    from core.query.calculation_review import questions

    project = snapshot.project_id
    try:
        if original.metrics or original.terms:
            context = records.get(project, CONTEXT + case_id)
            items = _held(context.data if context else None)
        else:
            row = pending_rows.get(_pending_key(original.document_id, candidate_id))
            if not row:
                return []
            d = DocumentDefinition.model_validate(row.get("definition"), context=STORED)
            if not d.calculation and row.get("calculation_diagnostic"):
                read = ReadCalculation.model_validate(row["calculation_diagnostic"])
                if read.held is None:
                    d.calculation = read
            items = [d]
    except ValueError:
        return []
    matched = [
        d
        for d in items
        if d.candidate_id == candidate_id
        and d.document_id == original.document_id
        and d.word == original.word
        and d.meaning == original.meaning
        and d.quotes == original.quotes
        and d.citations == original.citations
    ]
    if len(matched) != 1:
        return []
    result = questions(snapshot, matched[0])
    if result and result[0]["kind"] == "repeat_weight":
        from application.knowledge.weight_reviews import offer

        if _pending_key(original.document_id, candidate_id) in pending_rows:
            result[0].update(offer(records, snapshot, matched[0], published=published))
    if published and not (result and result[0].get("token")):
        return []
    return result


def compared_in(
    registry: ExpansionRegistry, document: Document, *, review: KnowledgeSnapshot | None = None
) -> list[dict[str, Any]]:
    """The document's definitions as its published analysis registered them (or, its
    document analysed before any table's knowledge was, as registered again on the newest
    version since: registration_run), each with what it was found against the data then
    (metrics defined otherwise, equivalent, or pending of their comparison, and why:
    `compared`) and where its candidate stands now (open, adopted, rejected, separate)
    with its case's state. Read off the registry's observations of the document (no model
    call): a document analysed before registration or of no definition has none."""
    from application.knowledge import candidate_texts

    project, run = (
        document.project_id,
        f"document:{document.id}:analysis:{document.analysis_version}",
    )
    prefix = f"SOURCE#{fingerprint(['document', document.id])}#"
    found: dict[str, dict[str, Any]] = {}
    # Of one definition registered again on knowledge published since (registration_run),
    # as read again, on the newest version: the analysis's own registration had none to
    # read it on.
    read_on: dict[str, tuple[bool, int]] = {}
    case_ids: dict[str, str] = {}
    after = ""
    while True:
        rows, following = registry.records.page(project, prefix, 100, after)
        for row in rows:
            observed = registry.records.get(project, "OBSERVATION#" + row.data["observation_id"])
            if observed is None:
                continue
            observation = observed.data["observation"]
            of = str(observation.get("run_id", ""))
            if observation.get("extractor") != EXTRACTOR or not (
                of == run or of.startswith(f"{run}:knowledge:")
            ):
                continue
            rank = (of != run, int(observation.get("knowledge_version") or 0))
            if read_on.get(row.data["candidate_id"], (False, -1)) > rank:
                continue
            try:
                original = json.loads(registry.artifacts.get_json(observation["original_key"]))
                definition = DocumentDefinition.model_validate(
                    original["statement"], context=STORED
                )
            except Exception:
                log.warning("document.definition_unread", extra={"document": document.id})
                continue
            candidate = registry.records.get(project, "CANDIDATE#" + row.data["candidate_id"])
            case = (
                registry.records.get(project, "CASE#" + candidate.data["case_id"])
                if candidate
                else None
            )
            case_ids[row.data["candidate_id"]] = candidate.data["case_id"] if candidate else ""
            read_on[row.data["candidate_id"]] = rank
            found[row.data["candidate_id"]] = {
                "definition": definition,
                "status": candidate.data.get("status", "open") if candidate else "open",
                "case_state": case.data.get("state", "") if case else "",
            }
        if following is None or len(found) >= MOST_DEFINITIONS + 2 * MOST_RULES:
            break
        after = following
    if review is not None and review.project_id == project:
        pending_rows: dict[str, dict[str, Any]] = {}
        after = ""
        while found:
            rows, following = registry.records.page(project, f"{PENDING}{document.id}#", 100, after)
            pending_rows.update((r.key, r.data) for r in rows)
            if following is None:
                break
            after = following
        for candidate_id, item in found.items():
            published = item["status"] == "adopted" and item["case_state"] == "resolved"
            if not published and (item["status"] != "open" or item["case_state"] not in _UNDECIDED):
                continue
            if read_on[candidate_id][1] > review.version:
                continue  # read on knowledge this review does not hold yet
            # What is missing of the definition as it is held, whatever was published since
            # it was read: another version's figures answer none of it.
            if missing := _review_questions(
                registry.records,
                review,
                item["definition"],
                candidate_id,
                case_ids[candidate_id],
                pending_rows,
                published=published,
            ):
                item["questions"] = missing
    # Observations deliberately omit translations. A later translation/backfill
    # stores them beside the candidate without changing the observation's identity.
    for candidate_id, stored in candidate_texts.read(registry.records, project, found).items():
        definition = found[candidate_id]["definition"]
        words = basis(definition.word, definition.meaning, ())
        if stored.basis == words:
            forms = {lang: form for lang, form in stored.forms.items() if form.basis == words}
            found[candidate_id]["definition"] = definition.model_copy(
                update={"i18n": {**definition.i18n, **forms}}
            )
    return list(found.values())


def usable_documents(documents: VisibleDocuments, records: ExpansionRepository) -> Usable:
    """Which documents are still there: shown to the project's people (collection_store.
    VisibleDocuments), analyzed, and their derived knowledge not blocked (source_knowledge.
    usable_claim_documents: a rejected extraction is not offered). Asked of the view and never of
    the store itself: a page a later import replaced or left out is stored all the same, read as
    analyzed, and nobody is shown it to delete it."""
    from application.documents.source_knowledge import usable_claim_documents

    def usable(project: str, asked: Collection[str]) -> Container[str]:
        there = [d for d in documents.among(project, asked) if d.status == "analyzed"]
        return {d.id for d in usable_claim_documents(records, project, there)} if there else set()

    return usable


def card_view(
    snapshot: KnowledgeSnapshot | None,
    context: dict[str, Any],
    languages: Sequence[str] = (),
) -> dict[str, Any] | None:
    """What a card shows of its definitions beside its need: each document's, cited, with
    its words in `languages` (the project's, its base first) as they were prepared and
    which are still preparing (candidate_texts.view), and each metric's of the data as the
    active knowledge defines it now; None for a card of another kind."""
    from application.knowledge import candidate_texts
    from application.knowledge.review_sections import terms_shown

    # A card is of a conflict: one whose conflicting metrics and terms are gone (deleted,
    # edited to the document's) is shown no more, whatever it is pending of.
    held = [d for d in still_held(snapshot, _held(context)) if d.metrics or d.terms]
    if not held:
        return None
    metrics = {m.id: m for m in snapshot.metrics} if snapshot else {}
    ids = list(dict.fromkeys(i for d in held for i in d.metrics))
    return {
        "word": held[0].word,
        "documents": [
            {
                **d.model_dump(
                    mode="json",
                    include={"document_id", "document_name", "meaning", "citations", "quotes"},
                ),
                "texts": candidate_texts.view(
                    candidate_texts.StoredTexts(basis=basis(d.word, d.meaning, ()), forms=d.i18n),
                    (d.word, d.meaning, ()),
                    languages,
                ),
            }
            for d in held
        ],
        "data": [
            {
                "metric": i,
                "label": metrics[i].label,
                "conditions": metric_conditions(snapshot, metrics[i]) if snapshot else "",
            }
            for i in ids
            if i in metrics
        ],
        # The terms it conflicts with, and whose words they are (review_sections).
        "terms": terms_shown(snapshot, held),
    }


def decided_by_term(snapshot: KnowledgeSnapshot | None, context: dict[str, Any]) -> bool:
    """Whether a card was settled through the knowledge edits: a term of its word, kept
    for everyone (a conversation's pick applied, or a person's edit), now defines it. A
    card that held a term against the document from the start is not settled by it."""
    held = _held(context)
    if snapshot is None or not held or any(d.terms for d in held):
        return False
    return bool(terms_named(snapshot, held[0].word))


def with_texts(records: ExpansionRepository, document: Document, analysis: DocumentAnalysis) -> int:
    """The words `analysis` (the document's published one) has prepared since its
    definitions were registered, carried onto them: each card's and pending note's
    alternative of this document takes the forms of the statement it was read from (its
    word and meaning the same: rebased), and its candidate's and case's kept texts are
    written (candidate_texts). Nothing else of a card changes: its need, its decision's
    key and premises stay, no candidate is made. How many rows were written."""
    by_words: dict[tuple[str, str], dict[str, TextForm]] = {}
    for s in analysis.statements:
        written = " ".join(s.term.split())
        if forms := _statement_forms(s, written):
            by_words.setdefault((word(written), prose(s.text)), forms)

    def worded(d: DocumentDefinition) -> DocumentDefinition:
        forms = by_words.get((word(d.word), prose(d.meaning))) or by_words.get(
            ("", prose(d.meaning))
        )
        if d.document_id != document.id or not forms:
            return d
        return rebased(d.model_copy(update={"i18n": {**forms, **d.i18n}}))

    count = 0
    for prefix in (CONTEXT, f"{PENDING}{document.id}#"):
        after = ""
        while True:
            rows, following = records.page(document.project_id, prefix, 100, after)
            for row in rows:
                count += _with_texts(records, document, row.key, worded)
            if following is None:
                break
            after = following
    return count


def with_formulas(
    records: ExpansionRepository,
    document: Document,
    statements: Sequence[DocumentStatement],
    current: KnowledgeSnapshot | None,
    *,
    apply: bool = True,
) -> int:
    """The formulas the document's published analysis writes (its `statements`, each with
    the formula its segment writes: core.documents.extract.with_written_formulas), carried
    onto its definitions registered before they were kept (knoria_ops formulas-backfill):
    each card's and pending note's alternative of this document, of the same word and
    meaning, takes its statement's formula; one read as the document's words is read again
    on `current` (formulas) for the columns the formula names. Nothing else of a card
    changes: no candidate is made, nothing observed (the formula is no part of what was).
    How many rows were written; without `apply`, how many would be (nothing written)."""
    by_words: dict[tuple[str, str], str] = {}
    for s in statements:
        if s.formula:
            by_words.setdefault((word(" ".join(s.term.split())), prose(s.text)), s.formula)

    def formulated(d: DocumentDefinition) -> DocumentDefinition:
        found = by_words.get((word(d.word), prose(d.meaning)))
        if d.document_id != document.id or not found or d.formula == found:
            return d
        # This reading was checked against the previous source text.
        now = d.model_copy(update={"formula": found, "calculation": None})
        if current is not None and now.read_as_words:
            now = formulas(current, now.model_copy(update={"named": [], "read_as_words": False}))
        return now

    count = 0
    for prefix in (CONTEXT, f"{PENDING}{document.id}#"):
        after = ""
        while True:
            rows, following = records.page(document.project_id, prefix, 100, after)
            for row in rows:
                if apply:
                    count += _with_texts(records, document, row.key, formulated)
                elif row.key.startswith(CONTEXT):
                    held = _held(row.data)
                    count += [formulated(d) for d in held] != held
                else:
                    before = DocumentDefinition.model_validate(
                        row.data["definition"], context=STORED
                    )
                    count += formulated(before) != before
            if following is None:
                break
            after = following
    return count


def with_calculations(
    records: ExpansionRepository,
    document: Document,
    current: KnowledgeSnapshot,
    calculations: Calculations,
) -> int:
    """The calculations of the document's definitions read on `current` once they are
    registered (what its rules bear on is read after: application/documents/
    document_pipeline), carried onto them: each card's and pending note's alternative of
    this document takes its own, unless it says something else by now. Nothing else of a
    card changes. How many rows were written."""
    project = document.project_id
    rows = _rows(records, project, f"{PENDING}{document.id}#")
    # One said on two cards is read once.
    held = {_said(d): d for _, found in rows for d in found if d.document_id == document.id}
    read = {
        said: d.calculation
        for said, d in zip(held, calculations(current, list(held.values()), records), strict=True)
        if d.calculation is not None
    }

    def calculated(d: DocumentDefinition) -> DocumentDefinition:
        found = read.get(_said(d)) if d.document_id == document.id else None
        if found is None:
            return d
        [based] = with_basis(current, document, [d.model_copy(update={"calculation": found})])
        return based

    count = 0
    for key, found in rows:
        if [calculated(d) for d in found] != found:
            count += _with_calculations(records, project, key, calculated)
    return count


def counted_with(
    records: ExpansionRepository,
    document: Document,
    current: KnowledgeSnapshot,
    place: Callable[[list[DocumentDefinition]], object],
    rules: Collection[str] = (),
    usable: Usable = lambda _project, documents: documents,
) -> list[str]:
    """The other documents whose figures this one may change: each with a definition its
    words compute whose word this one's definitions or `rules` (what its rules say) say, or
    that names a word they say, or asks of one, or reads a code they say the meaning of. Such a
    figure is read with the rules of both (application/documents/calculation_readings), and one
    read before this document was published no longer is. Where this one says what columns are
    by their names, so is each that reads one of them, and each nothing is held of: what a
    column is may be all that it asks. `place`: gives definitions the passages they are read in
    (application/documents/passages), asked for those whose quotes name none. `usable`: a page a
    later import replaced has its definitions still, and is read no more."""
    from core.query.definition_choice import definitions_said
    from core.query.document_calculation import own_words

    every = listed(records, document.project_id)
    there = usable(document.project_id, dict.fromkeys(d.document_id for d in every).keys())
    every = [d for d in every if d.document_id in there or d.document_id == document.id]
    ours = [f"{d.word}\n{own_words(d)}" for d in every if d.document_id == document.id]
    aside = built_on(current, every)
    figures = [
        d
        for i, d in enumerate(every)
        if d.document_id != document.id and (computed(d) or d.calculation or i in aside)
    ]
    if not (ours or rules) or not figures:
        return []
    said = definitions_said(current, [d.word for d in every])
    told = dict.fromkeys(word for text in ours for word in said(text))
    ruled = definitions_said(current, [d.word for d in every if counted(d)])
    of_rules = dict.fromkeys(word for text in rules for word in ruled(text))
    names = definitions_said(current, told | of_rules)
    codes = {
        at
        for d in every
        for at in places_told(d)
        if d.document_id == document.id or (d.word in of_rules and len(at) > 1)
    }

    columns = {
        at
        for at, those in columns_told(current, every).items()
        if any(said.document_id == document.id for said in those)
    }

    def reads(d: DocumentDefinition) -> bool:
        held = d.calculation and d.calculation.held
        read = ((table, column) for table, column, _ in read_by(held) if column)
        if columns and (held is None or columns & own_places(current, read)):
            return True
        return not codes.isdisjoint(places_read([d.structure, d.partial, held]))

    def changed(of: list[DocumentDefinition]) -> dict[str, None]:
        return dict.fromkeys(
            d.document_id for d in of if names(f"{d.word}\n{own_words(d)}\n{_asks(d)}") or reads(d)
        )

    by_quotes = changed(figures)
    rest = [d for d in figures if d.document_id not in by_quotes]
    place(rest)
    return [*by_quotes, *changed(rest)]


def _asks(d: DocumentDefinition) -> str:
    """What a definition was read to leave open: another document may say it (application/
    documents/open_questions)."""
    if (read := d.calculation) is None:
        return ""
    asked = [*(read.lacks if read.why == "open" else []), *read.still_asks]
    return "\n".join(f"{lack.name}\n{lack.asks}" for lack in asked)


# What a structure holds that says how a number is made or which rows are meant.
COUNTS = ("aggregation", "conditions", "comparisons", "related_rows", "code_labels")


def computed(d: DocumentDefinition) -> bool:
    """Whether a definition's words say what a calculation is read from: a number (figured), or
    rows its structure does not hold whole (partial, or held against a metric so), by another
    definition's figure, by one of several conditions that is enough, as one of several
    classes, or as rows its two readings part on (read_definition). Said of a column alone, as
    a whole or in part, what it says of the column's numbers ("below 3 is poor") is classes
    too, and so are the numbers of its passage that nothing read of it says. Not where all a
    reading left out is a remark and it holds no rows apart: it computes nothing."""
    if figured(d):
        return True
    if not d.word or d.members:
        return False
    read = d.structure or {}
    if part := d.partial or (read if read.get("mapped") is False else None):
        told = StructuredDefinition.model_validate({"mapped": False, **part})
        if one_is_enough(told) or names_a_size(told):
            return True
        if any(p.what != "remark" for p in told.left_out):
            return True
        if told.unmapped and (told.conditions or told.comparisons or told.related_rows):
            return True
        read = part
    if any(read.get(key) for key in COUNTS):
        return False
    said = written_numbers("\n".join([*d.quotes, d.meaning]))
    if written_numbers(d._passage or "") - said:
        return True
    return bool(said and read.get("column"))


def counted(d: DocumentDefinition) -> bool:
    """Whether a definition says how a number is made, or which rows its word means: what is
    ruled of the word changes what is counted by it. Not one that says what a thing is, or in
    which column it stands, and no more."""
    read = d.structure or d.partial or {}
    return computed(d) or any(read.get(key) for key in COUNTS)


def _rows(
    records: ExpansionRepository, project: str, pending: str
) -> list[tuple[str, list[DocumentDefinition]]]:
    """The rows of the cards and of the notes under `pending`, by key, with the definitions
    each holds."""
    rows: list[tuple[str, list[DocumentDefinition]]] = []
    for prefix in (CONTEXT, pending):
        after = ""
        while True:
            page, following = records.page(project, prefix, 100, after)
            rows += [(row.key, _of_row(row.key, row.data)) for row in page]
            if following is None:
                break
            after = following
    return rows


def _said(d: DocumentDefinition) -> str:
    """A definition by what a calculation of it is read from."""
    return fingerprint([d.candidate_id, d.word, d.meaning, d.formula, d.quotes, d.citations])


def _of_row(key: str, data: dict[str, Any]) -> list[DocumentDefinition]:
    """The definitions a card's or a pending note's row holds, each with what was read of its
    calculation, held or not."""
    if key.startswith(CONTEXT):
        return _held(data)
    d = DocumentDefinition.model_validate(data["definition"], context=STORED)
    if d.calculation is None and data.get("calculation_diagnostic"):
        d.calculation = ReadCalculation.model_validate(data["calculation_diagnostic"])
    return [d]


def _with_calculations(
    records: ExpansionRepository,
    project: str,
    key: str,
    calculated: Callable[[DocumentDefinition], DocumentDefinition],
) -> int:
    for _ in range(4):
        row = records.get(project, key)
        if row is None:
            return 0
        before = _of_row(key, row.data)
        now = [calculated(d) for d in before]
        if now == before:
            return 0
        written = [d.model_dump(mode="json") for d in now]
        apart = _unheld(now)
        if key.startswith(CONTEXT):
            definition = {**row.data["definition"], "alternatives": written}
            name, kept = "calculation_diagnostics", apart
        else:
            definition = written[0]
            name, kept = "calculation_diagnostic", next(iter(apart.values()), {})
        body = {k: v for k, v in row.data.items() if k != name} | {"definition": definition}
        try:
            records.transact(
                project, {key: row.revision}, {key: body | ({name: kept} if kept else {})}
            )
            return 1
        except ExpansionConflict:
            continue
    log.warning("document.calculation_unkept key=%s", key)
    return 0


def _with_texts(
    records: ExpansionRepository,
    document: Document,
    key: str,
    worded: Callable[[DocumentDefinition], DocumentDefinition],
) -> int:
    """One card's or note's alternatives of this document given their words, written when
    they change; and each one's kept texts (candidate and case) written while they are
    missing, whether the row changed now or a run before wrote it and failed after: a
    retry writes what is left, nothing twice (candidate_texts.put). A failure is raised,
    so the step stays due."""
    for _ in range(4):
        row = records.get(document.project_id, key)
        if row is None:
            return 0
        if key.startswith(CONTEXT):
            held = _held(row.data)
            now = [worded(d) for d in held]
            definition = dict(row.data["definition"]) if now != held else {}
            if definition:
                definition["alternatives"] = [d.model_dump(mode="json") for d in now]
            body = {**row.data, "definition": definition} if definition else None
            if body and "calculation_diagnostics" in body:
                diagnostics = dict(body["calculation_diagnostics"])
                for old, new in zip(held, now, strict=True):
                    if old.formula != new.formula:
                        diagnostics.pop(
                            fingerprint([old.document_id, old.candidate_id, old.word]), None
                        )
                body["calculation_diagnostics"] = diagnostics
        else:
            before = DocumentDefinition.model_validate(row.data["definition"], context=STORED)
            now = [worded(before)]
            body = (
                {**row.data, "definition": now[0].model_dump(mode="json")}
                if now[0] != before
                else None
            )
            if body and before.formula != now[0].formula:
                body.pop("calculation_diagnostic", None)
        written = 0
        if body is not None:
            try:
                records.transact(document.project_id, {key: row.revision}, {key: body})
            except ExpansionConflict:
                continue
            written = 1
        for d in now:
            stored = records.get(document.project_id, "CANDIDATE#" + d.candidate_id)
            if d.document_id == document.id and d.i18n and stored is not None:
                candidate = Candidate.model_validate(stored.data)
                if _texts_missing(records, document.project_id, candidate, d):
                    _keep_texts(records, document.project_id, candidate, d, strict=True)
                    written += 1
        return written
    raise ExpansionConflict(f"The definition's words could not be written ({key}); retry")


def _texts_missing(
    records: ExpansionRepository, project: str, candidate: Candidate, d: DocumentDefinition
) -> bool:
    """Whether the candidate's or its case's kept texts lack a form the definition has."""
    from application.knowledge import candidate_texts

    held = candidate_texts.read(records, project, [candidate.id, candidate.case_id])
    words = held.get(candidate.id)
    if words is None or words.basis != basis(d.word, d.meaning, ()):
        return True
    if any(lang not in words.forms for lang in d.i18n):
        return True
    labels = [lang for lang, f in d.i18n.items() if f.label]
    case = held.get(candidate.case_id)
    if not labels:
        return False
    if case is None or case.basis != basis(candidate.target, "", ()):
        return True
    return any(lang not in case.forms for lang in labels)
