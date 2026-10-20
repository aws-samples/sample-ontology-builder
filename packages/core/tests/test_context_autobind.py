"""Collections are chosen for raw files without a person where name and fields agree well
ahead of any other; namesakes, look-alikes and other services' files are left to one."""

from collections import Counter

import pytest
from synthetic_context import AMBIGUOUS, EXPECTED, case, collection_key

from core.source_context.bind import bind_matched
from core.source_context.match import (
    MARGIN,
    Matcher,
    _Name,
    decide,
    decisive,
    relation,
    relevant,
    score,
)
from core.source_context.model import (
    Citation,
    Claim,
    Collection,
    CollectionChoice,
    CollectionEvidence,
    Dataset,
    Material,
    MaterialRef,
    PhysicalField,
    TableOrigin,
)


@pytest.fixture(scope="module")
def synthetic():
    material, datasets, origins = case()
    context, matches = bind_matched("files", "capture", [material], datasets, origins)
    stems = {d.id: d.file_name.removesuffix(".jsonl") for d in datasets}
    return material, datasets, origins, context, matches, stems


def test_most_files_bind_by_themselves_and_none_wrongly(synthetic):
    material, _, _, context, matches, stems = synthetic
    assert len(material.collections) == 39 and len(matches) == 44
    assert Counter(m.basis for m in matches) == {"auto": 37, "ambiguous": 3, "none": 4}
    for match in matches:
        stem = stems[match.dataset]
        if match.basis == "auto":
            assert collection_key(material, match.collection) == EXPECTED[stem], stem
        else:
            assert match.collection is None, stem
            # Every file a dictionary collection describes is chosen, or left to a person
            # because two collections fit it alike.
            assert EXPECTED[stem] is None
    assert {stems[m.dataset] for m in matches if m.basis == "ambiguous"} == set(AMBIGUOUS)
    chosen = {d.id: d.collection_id for d in context.datasets}
    assert chosen == {m.dataset: m.collection for m in matches}


def test_an_automatic_choice_carries_its_evidence(synthetic):
    material, _, _, _, matches, stems = synthetic
    by_stem = {stems[m.dataset]: m for m in matches}
    errors = by_stem["aiready_kai_agent_errors"]
    first = errors.candidates[0]
    assert first.collection == errors.collection
    assert first.name == "service"
    assert 0 < first.matched <= first.declared
    # LUMI's `errors` ends the name too, but the file names another service.
    rival = next(
        e for e in errors.candidates[1:] if collection_key(material, e.collection) == "LUMI.errors"
    )
    assert rival.other_service
    assert by_stem["aiready_moa_orders_2026_09"].candidates[0].name == "prefix"
    # Namesakes stay with the person, both offered.
    devices = by_stem["aiready_devices"]
    assert {collection_key(material, e.collection) for e in devices.candidates[:2]} == {
        "KAI.devices",
        "MOA.devices",
    }
    # Fields of both kinds of log, neither name: both offered, neither chosen.
    logs = by_stem["aiready_lumi_logs"]
    assert {e.name for e in logs.candidates} == {"none"}


def test_another_services_file_named_like_a_collection_is_not_bound(synthetic):
    _, _, _, _, matches, stems = synthetic
    found = next(m for m in matches if stems[m.dataset] == "aiready_moa_agent_errors")
    assert found.basis == "none"
    assert all(e.other_service for e in found.candidates)


def test_binding_an_automatic_choice_keeps_every_physical_type(synthetic):
    _, _, origins, context, _, _ = synthetic
    physical = {(f.table, f.column): f.type for o in origins for f in o.fields}
    assert context.bindings
    for binding in context.bindings:
        for target in binding.targets:
            if target.column:
                assert target.type == physical[target.table, target.column]
    # A declared date over a text column is not passed as exact.
    assert any(b.status == "conflict" and b.claim.declared_type == "Date" for b in context.bindings)


@pytest.mark.parametrize(
    ("file", "name", "service", "expected"),
    [
        ("agent_errors", "agent_errors", "KAI", "exact"),
        ("AgentErrors", "agent_errors", "KAI", "exact"),
        ("aiready_kai_agent_errors", "agent_errors", "KAI", "service"),
        ("aiready_kai_agent_errors", "agent_errors", "", "suffix"),
        ("aiready_kai_agent_errors", "errors", "KAI", "suffix"),
        ("aiready_kai_agent_errors_archive", "agent_errors", "KAI", "prefix"),
        ("agent_errors_2026", "agent_errors", "", "prefix"),
        ("order_items", "orders", "MOA", "none"),
        ("kai_reorders", "orders", "KAI", "none"),
        ("kai_orders_v2_items", "orders", "", "none"),
    ],
)
def test_names_relate_on_word_boundaries(file, name, service, expected):
    tags = {service.casefold()} if service else set()
    assert relation(_Name(file), _Name(name).text, tags)[0] == expected


def evidence(**values) -> CollectionEvidence:
    found = CollectionEvidence(collection=values.pop("collection", "c"), **values)
    found.score = score(found)
    return found


def test_score_adds_name_and_type_compatible_fields():
    assert score(CollectionEvidence(collection="c", name="exact")) == 1.0
    full = evidence(name="none", matched=10, declared=10, covered=10, fields=10)
    assert full.score == 1.0
    typed = evidence(name="none", matched=10, declared=10, covered=10, fields=10, incompatible=5)
    assert typed.score == pytest.approx(0.65)
    assert evidence(name="service", matched=5, declared=10, covered=5, fields=10).score == 1.5


def test_what_is_decisive_alone():
    # A name of its own, the fields not contradicting it (or none to compare).
    assert decisive(evidence(name="exact"))
    assert decisive(evidence(name="service", matched=3, declared=10, covered=3, fields=12))
    assert not decisive(evidence(name="service", matched=2, declared=10, covered=2, fields=12))
    # A name at one end needs most of the fields, explaining much of the file.
    assert decisive(evidence(name="suffix", matched=6, declared=10, covered=6, fields=12))
    assert not decisive(evidence(name="suffix", matched=2, declared=2, covered=2, fields=12))
    # Fields alone, however many, and another service never decide.
    assert not decisive(evidence(name="none", matched=10, declared=10, covered=10, fields=10))
    assert not decisive(evidence(name="exact", other_service=True))


def test_fields_most_collections_declare_propose_nothing():
    generic = evidence(name="none", matched=4, declared=5, covered=4, fields=9, distinct_matched=0)
    assert not relevant(generic)
    own = evidence(
        name="none",
        matched=8,
        declared=10,
        covered=8,
        fields=10,
        distinct_matched=6,
        distinct_declared=8,
    )
    assert relevant(own)


def test_the_chosen_one_needs_a_margin_over_every_other():
    best = evidence(collection="a", name="service", matched=8, declared=10, covered=8, fields=10)
    behind = evidence(collection="b", name="suffix", matched=1, declared=10, covered=1, fields=10)
    assert best.score - behind.score >= MARGIN
    assert decide("d", [best, behind]).basis == "auto"
    assert decide("d", [best, behind]).collection == "a"
    close = evidence(collection="b", name="exact", matched=7, declared=10, covered=7, fields=10)
    assert 0 < best.score - close.score < MARGIN
    tied = decide("d", [best, close])
    assert (tied.basis, tied.collection) == ("ambiguous", None)
    assert [e.collection for e in tied.candidates] == ["a", "b"]
    # One with only some evidence is proposed, not chosen.
    alone = decide(
        "d",
        [
            evidence(
                name="none",
                matched=8,
                declared=10,
                covered=8,
                fields=10,
                distinct_matched=6,
                distinct_declared=8,
            )
        ],
    )
    assert (alone.basis, alone.collection) == ("suggested", None)
    assert decide("d", []).basis == "none"


def _claim(collection: str, path: str, kind: str = "String") -> Claim:
    return Claim(
        id=f"{collection}:{path}",
        collection=collection,
        path=[f"k:{path}"],
        declared_type=kind,
        citation=Citation(segment=0, quote="q", start=0, end=1),
    )


def _small():
    material = Material(
        ref=MaterialRef(document_id="doc", purpose="schema", analysis_version=1),
        collections=[
            Collection(id="kai", service="KAI", name="devices"),
            Collection(id="moa", service="MOA", name="devices"),
        ],
        claims=[
            *(_claim("kai", p) for p in ["deviceId", "platform", "model"]),
            *(_claim("moa", p) for p in ["deviceId", "platform", "model"]),
        ],
    )
    origin = TableOrigin(
        table="db.t",
        fields=[
            PhysicalField(table="db.t", column=p.casefold(), type="string", path=[f"k:{p}"])
            for p in ["deviceId", "platform", "model"]
        ],
    )

    def dataset(name: str) -> Dataset:
        return Dataset(id=name, source_id="s", root_table="db.t", tables=["db.t"], file_name=name)

    return material, origin, dataset


def test_a_persons_choice_wins_over_the_evidence_and_the_scope_alone_does_not_pin():
    material, origin, dataset = _small()
    files = [dataset("aiready_kai_devices.jsonl"), dataset("aiready_devices.jsonl")]
    _, matches = bind_matched("s", "k", [material], files, [origin])
    assert [(m.basis, m.collection) for m in matches] == [("auto", "kai"), ("ambiguous", None)]
    choices = [
        CollectionChoice(dataset="aiready_kai_devices.jsonl", collection=None),
        CollectionChoice(dataset="aiready_devices.jsonl", collection="moa"),
    ]
    context, matches = bind_matched("s", "k", [material], files, [origin], choices)
    assert [(m.basis, m.collection) for m in matches] == [("person", None), ("person", "moa")]
    assert [d.collection_id for d in context.datasets] == [None, "moa"]
    # The chosen one is shown with its evidence too.
    assert matches[1].candidates[0].collection == "moa"
    # A range given to an automatic choice leaves the collection to the evidence.
    scoped = [
        CollectionChoice(
            dataset="aiready_kai_devices.jsonl", collection=None, region="kr", pin=False
        )
    ]
    context, matches = bind_matched("s", "k", [material], files, [origin], scoped)
    assert (matches[0].basis, matches[0].collection) == ("auto", "kai")
    assert context.datasets[0].origin.region == "kr"


def test_an_upload_of_another_service_rules_a_collection_out():
    material, origin, dataset = _small()
    upload = dataset("devices.jsonl").model_copy(
        update={"origin": dataset("x").origin.model_copy(update={"service": "MOA"})}
    )
    found, _ = Matcher([material]).match(upload, [origin])
    assert (found.basis, found.collection) == ("auto", "moa")


def test_a_dictionarys_term_is_suggested_on_the_collection_it_is_declared_in(synthetic):
    from core.source_context.terms import definitions, suggest_terms

    material = synthetic[0]
    terms = {t.term: t for t in suggest_terms([material])}
    assert [collection_key(material, c) for c in terms["KAI 활성"].collections] == [
        "KAI.agent_errors"
    ]
    assert definitions(list(terms.values())) == {}
    other = material.model_copy(
        update={
            "claims": [
                c.model_copy(update={"description": "다르게 정의한 뜻"})
                for c in material.claims
                if c.term == "KAI 활성"
            ]
        }
    )
    joined = suggest_terms([material, other])
    assert definitions(joined) == {"KAI 활성": ["KAI 사용", "다르게 정의한 뜻"]}
    assert next(t for t in joined if t.term == "KAI 활성").requirement == "definition_required"


def test_repeated_terms_keep_all_collections_and_citations_without_repeating_alternatives(
    synthetic,
):
    from core.source_context.terms import definitions, suggest_terms

    first = synthetic[0]
    claim = next(c for c in first.claims if c.term == "KAI 활성")
    first = first.model_copy(update={"claims": [claim]})
    another = next(c for c in first.collections if c.id != claim.collection)
    second_claim = claim.model_copy(
        update={
            "collection": another.id,
            "citation": claim.citation.model_copy(update={"document_id": "second"}),
        }
    )
    second = first.model_copy(update={"claims": [second_claim]})
    # Beside the documented term, the services and groups the dictionary names.
    [term] = [t for t in suggest_terms([first, second, second]) if t.term == "KAI 활성"]
    assert term.collections == [claim.collection, another.id]
    assert term.citations == [claim.citation, second_claim.citation]
    assert term.citation == claim.citation
    from core.source_context.terms import resolve_terms

    [narrowed] = resolve_terms(
        [first, second], [term.model_copy(update={"collections": [claim.collection]})]
    )
    assert narrowed.collections == [claim.collection]
    third = first.model_copy(
        update={
            "claims": [
                second_claim.model_copy(update={"description": "다른 뜻"}),
            ]
        }
    )
    [conflict] = [t for t in suggest_terms([first, third, third, second]) if t.term == claim.term]
    assert definitions([conflict]) == {claim.term: [claim.description, "다른 뜻"]}
    assert conflict.collections == [] and conflict.citations == []

    from core.source_context.terms import term_alternatives

    alternatives = term_alternatives([first, third, third, second])[claim.term]
    assert [(a.meaning, a.collections) for a in alternatives] == [
        (claim.description, [claim.collection, another.id]),
        ("다른 뜻", [another.id]),
    ]
    for scope in [[], [claim.collection], [another.id], [another.id, claim.collection]]:
        selected = conflict.model_copy(update={"meaning": claim.description, "collections": scope})
        [narrowed] = resolve_terms([first, third, second], [selected])
        assert narrowed.collections == scope
    chosen = conflict.model_copy(update={"meaning": "다른 뜻", "collections": term.collections})
    [resolved] = resolve_terms([first, third, second], [chosen])
    assert resolved.collections == [another.id]
    assert resolved.citations == [second_claim.citation]


def test_synonyms_follow_confirmation_normalization_and_preserve_first_spelling(synthetic):
    from core.source_context.bind import normalized
    from core.source_context.terms import suggest_terms

    material = synthetic[0]
    claim = next(c for c in material.claims if c.term == "KAI 활성")
    first = material.model_copy(
        update={
            "claims": [
                claim.model_copy(update={"synonyms": ["Customer", claim.term]}),
            ]
        }
    )
    second = material.model_copy(
        update={
            "claims": [
                claim.model_copy(update={"synonyms": ["customer", "  CUSTOMER ", "Client"]}),
            ]
        }
    )
    [choice] = [t for t in suggest_terms([first, second]) if t.term == claim.term]
    assert choice.synonyms == ["Customer", "Client"]
    words = [choice.term, *choice.synonyms]
    assert len(words) == len({normalized(word) for word in words})
