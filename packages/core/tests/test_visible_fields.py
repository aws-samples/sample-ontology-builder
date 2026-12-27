"""Each text of the knowledge is followed to whose it is, or is none a document's words are in.

A document's words reach whatever a change can write (core.knowledge.edit), and what a member
kept from the document is shown is decided field by field (core.query.firewall.visible). So each
text a change writes, and each the knowledge holds, is either one whose document is kept beside
it (core.knowledge.wording) or is named here among those that are no words of a document's. A
field added to either is one or the other before anybody is shown it. Synthetic throughout."""

import sys
import types
import typing
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated, Any, Literal, Union, get_args, get_origin

import pytest
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).parent))
from worded_knowledge import GUIDE, MARK, TABLES, WITH_IT, theirs, worded_knowledge

from core.knowledge import wording
from core.knowledge.edit import Change
from core.knowledge.model import KnowledgeSnapshot
from core.query.firewall import EVERYTHING, DataScope, visible

# What a change says that is no word of its own, each by its place in the change: the items,
# tables and columns it is of, values of the data, who made it and when it was measured.
NO_WORDS = {
    "table.update": "table",
    "column.update": "table column no_value_marker declined_no_value_marker no_value_basis "
    "value_decision.project_id value_decision.value value_decision.basis value_decision.rule_id "
    # Shown where the data's own source says it (visible).
    "value_decision.members value_decision.evidence",
    "exclusion.set": "table column value",
    "exclusion.reject": "table column",
    "metric.update": "metric",
    "metric.add": "table name",
    "metric.remove": "metric",
    "proposal.accept": "metric",
    "proposal.reject": "metric",
    # A term is its name; what is kept beside it goes with the document it is of (visible).
    "term.add": "term.term term.source term.added_by term.i18n.basis term.meaning_id "
    "term.structure.relations.target term.document_definition{} term.document_definition "
    "term.documents "
    # A conversation's alone, never of the knowledge.
    "term.assumption.offered term.assumption.agreed term.held{} term.held",
    "term.update": "term",
    "term.remove": "term",
    "join.remove": "join",
    "join.add": "child_table parent_table pairs",
    "concept.update": "concept",
    "concept.add": "name source",
    "concept.remove": "concept",
    "concept.merge": "concept into",
    "concept.bind": "concept table columns",
    "concept.unbind": "concept table columns",
    "relation_type.add": "relation.name relation.domain relation.range relation.source "
    "relation.i18n.basis relation.realizations.domain_table relation.realizations.range_table",
    "relation_type.remove": "name",
    "relation.realize": "relation realization.domain_table realization.range_table",
    "relation.unrealize": "relation domain_table range_table",
    "individual.add": "individual.name individual.i18n.basis individual.source individual.added_by",
    "individual.remove": "name",
    "code_set.attach": "code_set column",
    "code_set.detach": "code_set column",
    "row_identity.add": "table column marker instead",
    "row_identity.remove": "table column",
    "definition.decide": "metrics metric",
    "definition.undecide": "metrics",
    "family.partitioned": "members measured.members measured.key measured.held{} measured.run "
    "measured.whole{} measured.whole measured.ranges{} measured.ranges measured.ranged_by",
    "form.set": "id",
    # The digests of the definitions it was decided on (MeaningDecision.definitions).
    "meaning.link": "meaning broader metrics terms concepts decided_by definitions{} definitions",
    "meaning.unlink": "meaning metrics terms concepts",
}

# And of each model of the knowledge, beside what `wording` follows: names of tables, columns
# and items, what was measured of the data or read of its source, what publishing makes again
# of the names a person sees (a code's label, a role's, a relation's), and people.
NOT_FOLLOWED = {
    "Assumption": "offered agreed",
    "CodeDomain": "id table code_column label_column conditions values",
    "CodeSet": "id name table code_column key valid codes columns",
    "ColumnKnowledge": "name type source_description unit source_value_meanings no_value_marker "
    "proposed_no_value_marker proposed_no_value_marker_by declined_no_value_markers "
    "no_value_groups code_domain excludes_rows_when proposed_exclusion proposed_exclusion_by "
    "declined_exclusions proposed_exclusion_scope_reason proposed_exclusion_scope_by values "
    "value_labels value_dynamics value_fills i18n",
    "Concept": "name source identifiers problems i18n unknown_forms meaning_id",
    "ConceptBinding": "table columns join identity_scope",
    "ConceptRelation": "id subject object table columns join object_scope i18n",
    "DefinitionCondition": "table column op value",
    "DefinitionDay": "day",
    "DefinitionPair": "metrics smaller decided",
    "DefinitionRelated": "table time_column",
    "DefinitionRelation": "relation target",
    "DefinitionStructure": "table unmapped uses broader",
    "EmptyMeaning": "rows count_label",
    "FamilyPartition": "members key held run whole ranges ranged_by",
    "Filter": "column value",
    "FloorSample": "sql_digest kind seen layout",
    "GeoColumns": "lat lng",
    "Individual": "name i18n source added_by",
    "JoinKnowledge": "id child_table parent_table pairs parent_conditions aligned_on "
    "scope_coverage",
    "JoinVerification": "project_id source_id contract signature child_scope parent_scope "
    "parent_partition child_types parent_types aligned_days",
    "JsonField": "path values",
    "KnowledgeSnapshot": "identity_scopes identifier_manifest table_aliases project_id "
    "base_language analysis_runs same_rows_read source_context edits",
    "Meaning": "id broader",
    "MeaningDecision": "decided_by evidence definitions",
    "MetricComputation": "target_column time_column divide_by",
    "MetricKnowledge": "id name table unknowns problems unverified proposed_by i18n "
    "unknown_forms meaning_id",
    "NameCollision": "word metrics",
    "Outcomes": "operation success failure",
    "PartitionLag": "first last",
    "ReferenceReview": "concept table source_id columns basis scope by reason",
    "RelationParameter": "name unit",
    "RelationRealization": "domain_table range_table",
    "RelationType": "name domain range source i18n",
    "RoleBinding": "table column service success failure",
    "RowIdentity": "column marker instead groups",
    "SameRows": "table other_table paths read held",
    "ScanFloorProposal": "shapes run",
    "ScopeValue": "table column value",
    "SharedAxis": "id table column other_table other_column",
    "SummaryMatch": "column",
    "TableKnowledge": "id source_id source_name database name grain grain_columns "
    "temporal_partition_keys latest_partition earliest_partition storage_format column_bytes "
    "file_layout files_digest newest_date earliest_date key_columns unique_sets "
    "counted_not_unique names repeated_names partition_lag unverified i18n",
    "TermKnowledge": "term source added_by i18n meaning_id document_definition held documents",
    "TermRef": "table column values",
    "TextForm": "label description synonyms basis",
    "UnconfirmedPair": "id table column other_table other_column reason",
    "ValueClaim": "text",
    "ValueDecision": "project_id value basis rule_id members evidence",
    "ValueFill": "always_empty never_empty",
    "ValueLabel": "meaning display category term",
    "ValueObservation": "value",
    "ValueResolution": "value rule_id basis substitute_identifier",
}
KIND_OF = {
    "TableKnowledge": "table",
    "ColumnKnowledge": "column",
    "MetricKnowledge": "metric",
    "Concept": "concept",
    "ConceptRelation": "relation",
    "RelationType": "relation_type",
    "TermKnowledge": "term",
    "Individual": "individual",
    "Meaning": "meaning",
}


def _bare(tp: Any) -> Any:
    while isinstance(tp, typing.TypeAliasType) or get_origin(tp) is Annotated:
        tp = tp.__value__ if isinstance(tp, typing.TypeAliasType) else get_args(tp)[0]
    return tp


def _filled(tp: Any, at: str, texts: dict[str, str]) -> Any:
    """What a field may hold, as JSON, with a text of its own in each place that takes one."""
    tp = _bare(tp)
    origin = get_origin(tp)
    if origin in (Union, types.UnionType):
        # Several values say what one does.
        some = sorted(get_args(tp), key=lambda a: (a is type(None), get_origin(a) is not list))
        return _filled(some[0], at, texts)
    if origin is Literal:
        return get_args(tp)[0]
    if tp is str or tp is Any:
        texts[at] = f"zq{len(texts)}x"
        return texts[at]
    if origin in (list, tuple):
        return [_filled(get_args(tp)[0], at, texts)]
    if origin is dict:
        key, value = get_args(tp)
        return {_filled(key, f"{at}{{}}", texts): _filled(value, at, texts)}
    if isinstance(tp, type) and issubclass(tp, BaseModel):
        return {
            name: _filled(field.annotation, f"{at}.{name}".strip("."), texts)
            for name, field in tp.model_fields.items()
        }
    return {bool: False, int: 1, float: 1.0}.get(tp, "2026-12-24T00:00:00Z")


CHANGES = {get_args(c.model_fields["kind"].annotation)[0]: c for c in get_args(_bare(Change))}


@pytest.mark.parametrize("kind", CHANGES)
def test_each_text_a_change_writes_is_followed_or_is_none_of_a_documents_words(kind):
    texts: dict[str, str] = {}
    told = wording.written(_filled(CHANGES[kind], "", texts))
    said = str(told[1]) if told else ""
    left = {place for place, text in texts.items() if text not in said and "i18n{}" not in place}
    assert left == set(NO_WORDS[kind].split())
    assert set(NO_WORDS) == set(CHANGES)


def _models() -> Iterator[tuple[type[BaseModel], str]]:
    """Each model of the knowledge with each of its fields that holds a text itself."""

    def leaves(tp: Any) -> Iterator[Any]:
        tp = _bare(tp)
        if get_origin(tp) is None:
            yield tp
        elif get_origin(tp) is not Literal:
            for part in get_args(tp):
                yield from leaves(part)

    seen: set[type] = set()
    todo: list[type[BaseModel]] = [KnowledgeSnapshot]
    while todo:
        model = todo.pop()
        if model in seen:
            continue
        seen.add(model)
        for name, field in model.model_fields.items():
            held = list(leaves(field.annotation))
            todo += [h for h in held if isinstance(h, type) and issubclass(h, BaseModel)]
            if str in held or Any in held:
                yield model, name


def test_each_text_of_the_knowledge_is_followed_or_is_none_of_a_documents_words():
    left: dict[str, set[str]] = {}
    for model, name in _models():
        kind = KIND_OF.get(model.__name__)
        if kind is None or name not in wording.FIELDS[kind]:
            left.setdefault(model.__name__, set()).add(name)
    assert left == {name: set(fields.split()) for name, fields in NOT_FOLLOWED.items()}


def test_every_text_followed_is_one_the_view_is_held_to():
    """`worded_knowledge` has an item for each text `wording` follows, that text alone in a
    document's words: what the tests of the view, the routes and the prompts are read on."""
    known, words = worded_knowledge()
    followed = {(kind, name) for kind, names in wording.FIELDS.items() for name in names}
    followed |= {
        (kind, f"i18n.en.{name}")
        for kind in wording.FIELDS
        if kind not in ("meaning",)
        for name in ("label", "description", "synonyms")
        # A relation has a name alone, and a column's or a table's description no synonyms.
        if kind != "relation" or name == "label"
    }
    marked = set()
    for target, kind, item in wording.items(known):
        for name, texts in wording.said(kind, item).items():
            if not words.get(target, {}).keys().isdisjoint(texts):
                marked.add((kind, name))
    assert followed <= marked


KEPT = DataScope(tables=TABLES)
GRANTED = DataScope(tables=TABLES, documents=frozenset({GUIDE}))


def test_no_text_of_a_documents_is_in_the_view_of_a_member_kept_from_it():
    known, words = worded_knowledge()
    seen = visible(known, KEPT, words=words)
    assert MARK not in seen.model_dump_json().casefold()
    kept = {target: wording.said(kind, item) for target, kind, item in wording.items(seen)}
    whole = {target: wording.said(kind, item) for target, kind, item in wording.items(known)}
    assert set(whole) - set(kept) == {t for t in whole if theirs(t)}
    for target, said in kept.items():
        left = {(name, m) for name, texts in said.items() for m in texts}
        # A part that says nothing free (an aggregation, what a rule points at) either.
        document = words.get(target, {})
        assert not {m for _, m in left} & document.keys(), target
        # Beside it, the item says what the shop's own people say of it: but for what is
        # written from the text left out, its words in another language, or waits beside it.
        own = {
            (name, m)
            for name, texts in whole[target].items()
            for m in texts
            if m not in document and not name.startswith(("i18n.", "proposed.", "declined."))
        }
        assert {name for name, _ in own - left} <= WITH_IT.get(target, set()), target


def test_and_all_of_it_is_in_the_view_of_who_may_read_the_document():
    known, words = worded_knowledge()
    for scope in (GRANTED, EVERYTHING):
        seen = visible(known, scope, words=words)
        assert {t for t, _, _ in wording.items(seen)} == {t for t, _, _ in wording.items(known)}
        assert MARK in seen.model_dump_json().casefold()
