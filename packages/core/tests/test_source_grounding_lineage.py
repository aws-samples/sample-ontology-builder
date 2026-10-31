"""Owned flattened arrays satisfy source identity, never substitute for lifetime proof."""

import json
from datetime import UTC, datetime

import pytest

from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.firewall import DataScope, visible
from core.query.grounding import check
from core.query.prompt_knowledge import detail
from core.source_context.model import (
    Binding,
    BoundContext,
    Citation,
    Claim,
    Collection,
    Dataset,
    Revision,
    Target,
    TermChoice,
)
from core.source_context.project import apply_context, runtime_view

NOW = datetime(2026, 10, 1, tzinfo=UTC)
REGISTRY = Collection(id="registry", name="devices", service="Registry")
OTHER = Collection(id="other", name="devices", service="Telemetry")
NAMES = ["registry", "registry_uploads", "registry_hashes", "other", "other_refs", "foreign"]


@pytest.fixture(params=["legacy", "scoped-v1"])
def case(request):
    scoped = request.param == "scoped-v1"
    ids = {
        name: f"table_{index:032x}" if scoped else f"db.{name}"
        for index, name in enumerate(NAMES, start=1)
    }
    snapshot = KnowledgeSnapshot(
        project_id="project",
        version=1,
        created_at=NOW,
        analysis_runs=[],
        identifier_format=request.param,
        identifier_manifest="first-version:scoped-v1" if scoped else "",
        table_aliases={f"db.{name}": id for name, id in ids.items()} if scoped else {},
        tables=[
            TableKnowledge(
                id=ids[name],
                source_id="foreign-source" if name == "foreign" else "source",
                database="db",
                name=name,
                columns=[
                    ColumnKnowledge(name="id", type="string", role="identifier"),
                    ColumnKnowledge(name="value", type="string", role="attribute"),
                    ColumnKnowledge(name="first_at", type="timestamp", role="time"),
                ],
            )
            for name in NAMES
        ],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )
    revision = Revision(
        id="a" * 64,
        project_id=snapshot.project_id,
        source_id="source",
        created_at=NOW,
        created_by="editor",
        context=BoundContext(
            source_id="source",
            catalog_key="approved-capture",
            materials=[],
            collections=[REGISTRY, OTHER],
            datasets=[
                Dataset(
                    id="registry-export",
                    source_id="source",
                    root_table="db.registry",
                    tables=["db.registry", "db.registry_uploads", "db.registry_hashes"],
                    collection_id=REGISTRY.id,
                ),
                Dataset(
                    id="other-export",
                    source_id="source",
                    root_table="db.other",
                    tables=["db.other", "db.other_refs"],
                    collection_id=OTHER.id,
                ),
            ],
            bindings=[
                Binding(
                    id="first-event",
                    material="doc",
                    collection=REGISTRY,
                    status="exact",
                    accepted=True,
                    claim=Claim(
                        id="first-event-claim",
                        collection=REGISTRY.id,
                        path=["k:first_at"],
                        description="Reviewed first event for this device",
                        citation=Citation(segment=0, quote="first event", start=0, end=11),
                    ),
                    targets=[
                        Target(
                            dataset="registry-export",
                            table="db.registry",
                            column="first_at",
                            path=["k:first_at"],
                            type="timestamp",
                        )
                    ],
                )
            ],
            terms=[
                TermChoice(
                    term="Registry",
                    meaning="The registry service's device records",
                    collections=[REGISTRY.id],
                    requirement="resource",
                )
            ],
        ),
    )
    return snapshot, revision, ids


def projected(snapshot, revision):
    found = apply_context(snapshot, revision)
    found._source_context = runtime_view(found, [revision], whole=True)
    return found


def test_exact_owned_array_reads_satisfy_the_same_source_requirement(case):
    snapshot, revision, ids = case
    before = revision.model_dump_json()
    found = projected(snapshot, revision)
    view = found._source_context
    assert view["terms"][0]["tables"] == [ids["registry"]]
    for name in ("registry_uploads", "registry_hashes"):
        assert view["tables"][ids[name]]["root_table"] == ids["registry"]
        assert check(found, "Registry upload history", {ids[name]}) is None
    assert check(found, "Registry upload history", {ids[n] for n in NAMES[1:3]}) is None
    assert "root_table" not in view["tables"][ids["registry"]]
    assert revision.model_dump_json() == before


def test_same_named_collection_and_reference_ids_are_not_the_requested_source(case):
    snapshot, revision, ids = case
    found = projected(snapshot, revision)
    assert found._source_context["tables"][ids["other_refs"]]["collection"] == "devices"
    assert found._source_context["tables"][ids["other_refs"]]["root_table"] == ids["other"]
    for names in (("other_refs",), ("other", "other_refs"), ("foreign",)):
        refusal = check(found, "Registry upload history", {ids[n] for n in names})
        assert refusal is not None and refusal.code == "grounding.reference_only"


def test_prompt_trimming_keeps_the_exact_root_of_a_selected_child(case):
    snapshot, revision, ids = case
    found = projected(snapshot, revision)
    shown = detail(found, {ids["registry_uploads"]}, "Registry upload history")
    assert shown._source_context["tables"][ids["registry_uploads"]]["root_table"] == ids["registry"]
    assert check(shown, "Registry upload history", {ids["registry_uploads"]}) is None


def test_hidden_root_is_not_exposed_by_its_visible_child(case):
    snapshot, revision, ids = case
    found = projected(snapshot, revision)
    seen = visible(found, DataScope(tables=frozenset({ids["registry_uploads"]})))
    view = runtime_view(seen, [revision], whole=False)
    assert "root_table" not in view["tables"].get(ids["registry_uploads"], {})
    assert json.dumps(ids["registry"]) not in json.dumps(view)
    assert ids["registry_hashes"] not in str(view)


def test_hidden_child_cannot_supply_the_visible_root(case):
    snapshot, revision, ids = case
    found = projected(snapshot, revision)
    seen = visible(found, DataScope(tables=frozenset({ids["registry"]})))
    seen._source_context = runtime_view(seen, [revision], whole=False)
    assert ids["registry_uploads"] not in str(seen._source_context)
    refusal = check(seen, "Registry upload history", {ids["registry_uploads"]})
    assert refusal is not None and refusal.code == "grounding.reference_only"


@pytest.mark.parametrize("mismatch", ["project", "revision", "context_source", "dataset_source"])
def test_mismatched_provenance_does_not_establish_child_ownership(case, mismatch):
    snapshot, revision, ids = case
    found = apply_context(snapshot, revision)
    if mismatch == "project":
        revision = revision.model_copy(update={"project_id": "another-project"})
    elif mismatch == "revision":
        found.source_context = {"source": "b" * 64}
    elif mismatch == "context_source":
        revision.context.source_id = "another-source"
    else:
        revision.context.datasets[0].source_id = "another-source"
    view = runtime_view(found, [revision], whole=True)
    assert "root_table" not in view["tables"].get(ids["registry_uploads"], {})


def test_another_source_table_cannot_be_attached_to_an_owned_dataset(case):
    snapshot, revision, ids = case
    revision.context.datasets[0].tables.append("db.foreign")
    found = projected(snapshot, revision)
    assert "root_table" not in found._source_context["tables"].get(ids["foreign"], {})
    refusal = check(found, "Registry upload history", {ids["foreign"]})
    assert refusal is not None and refusal.code == "grounding.reference_only"


def test_ambiguous_dataset_roots_establish_no_ownership(case):
    snapshot, revision, ids = case
    revision.context.datasets[1].tables.append("db.registry_uploads")
    found = projected(snapshot, revision)
    assert "root_table" not in found._source_context["tables"][ids["registry_uploads"]]
    refusal = check(found, "Registry upload history", {ids["registry_uploads"]})
    assert refusal is not None and refusal.code == "grounding.reference_only"


def test_lifetime_proof_still_requires_reading_the_actual_evidence_table(case):
    snapshot, revision, ids = case
    revision.context.terms[0] = revision.context.terms[0].model_copy(
        update={
            "requirement": "lifetime",
            "proof": "first_event",
            "evidence_bindings": ["first-event"],
        }
    )
    found = projected(snapshot, revision)
    refusal = check(found, "Registry lifetime history", {ids["registry_uploads"]})
    assert refusal is not None and refusal.code == "grounding.history_unverified"
    assert (
        check(found, "Registry lifetime history", {ids["registry_uploads"], ids["registry"]})
        is None
    )


def _defined_on_the_root(revision):
    """A term defined by a condition on the root table's own column."""
    revision.context.bindings.append(
        Binding(
            id="active-flag",
            material="doc",
            collection=REGISTRY,
            status="exact",
            accepted=True,
            claim=Claim(
                id="active-claim",
                collection=REGISTRY.id,
                path=["k:value"],
                description="A device is active when its value is on",
                citation=Citation(segment=0, quote="active", start=0, end=6),
            ),
            targets=[
                Target(
                    dataset="registry-export",
                    table="db.registry",
                    column="value",
                    path=["k:value"],
                    type="string",
                )
            ],
        )
    )
    revision.context.terms.append(
        TermChoice(
            term="Active device",
            meaning="A registry device whose value is on",
            collections=[REGISTRY.id],
            requirement="definition",
            evidence_bindings=["active-flag"],
        )
    )


def test_a_term_defined_on_the_root_is_not_read_through_its_child_alone(case):
    """04ad3d533 review 4: the child is the root's data for the term's records, never for
    a condition the term is defined by on the root's own columns."""
    snapshot, revision, ids = case
    _defined_on_the_root(revision)
    found = projected(snapshot, revision)
    refusal = check(found, "Active device uploads", {ids["registry_uploads"]})
    assert refusal is not None and refusal.code == "grounding.definition_unread"
    # Joined to the root it is defined on: grounded.
    assert check(found, "Active device uploads", {ids["registry_uploads"], ids["registry"]}) is None
    assert check(found, "Active device", {ids["registry"]}) is None
    # The identity-only term is still read through the child.
    assert check(found, "Registry upload history", {ids["registry_uploads"]}) is None
