"""A reviewer's explicit subject/group choice for a document average."""

from dataclasses import replace

import pytest
from test_query_semantics import column, join, run, snapshot, table

from core.knowledge.document_definitions import DocumentDefinition, ReadCalculation
from core.query.document_calculation import as_read
from core.query.document_held import document_id
from core.query.document_pairs import PairScope, definition_basis, preview_average
from core.query.held import HeldDefinition
from core.query.join_contract import JoinVerification, signature
from core.query.plan.held import placed
from core.query.spec import Measure


def example():
    parent = table(
        "shop.items",
        [column("sku", "string", "identifier"), column("value", "double", "measure")],
        key_columns=["sku"],
        key_verified=True,
    )
    child = table(
        "shop.stock",
        [column("item", "string", "identifier"), column("location", "string", "identifier")],
    )
    edge = join(child.id, parent.id, ("item", "sku"))
    view = snapshot([parent, child], [edge])
    edge.parent_unique = True
    edge.verification = JoinVerification(
        measured_at=view.created_at,
        project_id=view.project_id,
        source_id=child.source_id,
        signature=signature(edge.pairs, []),
        child_sampled=False,
        all_child_rows_matched=True,
        child_types={"item": "string"},
        parent_types={"sku": "string"},
    )
    word = "Average item value"
    held = HeldDefinition(
        id=document_id("guide", word),
        term=word,
        kind="measures",
        table=parent.id,
        measures=[Measure(table=parent.id, column="value", aggregation="avg", label=word)],
        words="Average each item's value once per location.",
        whole=True,
    )
    d = DocumentDefinition(
        word=word,
        meaning=held.words,
        document_id="guide",
        calculation=ReadCalculation(held=held.model_dump(mode="json")),
    )
    return (
        view,
        d,
        PairScope("p", 1, definition_basis(d), edge.id, child.id, "item", "sku", "location"),
    )


def test_pair_preview_counts_subjects_not_events_or_distinct_values():
    view, d, decision = example()
    before = d.model_dump_json()
    preview = preview_average(view, d, [], decision)
    assert preview is not None
    held = as_read(view, preview.definition, [])
    assert held is not None
    spec = placed(preview.request, {held.id: held}).spec
    rows = {
        "shop.items": [("a", 2), ("b", 2), ("c", 8), ("d", None)],
        "shop.stock": [("a", "x"), ("b", "x"), ("c", "x"), ("a", "y"), ("d", "z")],
    }
    expected = {"x": 4.0, "y": 2.0, "z": None}
    assert dict(run(view, spec, rows)) == expected
    rows["shop.stock"].extend([("c", "x"), ("c", "x"), ("d", "x")])
    assert dict(run(view, spec, rows)) == expected
    assert d.model_dump_json() == before


@pytest.mark.parametrize(
    "changes",
    [
        {"project": "other"},
        {"version": 2},
        {"definition_basis": "stale"},
        {"subject_key": "value"},
        {"relation": "other"},
        {"group_key": "item"},
        {"group_key": "absent"},
        {"subject_reference": "location"},
    ],
)
def test_scope_is_specific(changes):
    view, d, decision = example()
    assert preview_average(view, d, [], replace(decision, **changes)) is None


@pytest.mark.parametrize(
    "change",
    ["wording", "evidence", "filtered", "hidden", "duplicate", "sampled", "renamed", "key"],
)
def test_modified_inputs_cannot_reuse_a_decision(change):
    view, d, decision = example()
    if change == "wording":
        d.meaning = "Average over all events."
    elif change == "evidence":
        d.citations = ["a revised edition"]
    elif change == "filtered":
        d.calculation.held["measures"][0]["filters"] = [
            dict(table="shop.items", column="value", op=">", value="1")
        ]
        decision = replace(decision, definition_basis=definition_basis(d))
    elif change == "hidden":
        view.tables[1].columns.pop()
    elif change == "duplicate":
        view.joins[0].parent_repeats = 1
    elif change == "sampled":
        view.joins[0].verification.child_sampled = True
    elif change == "renamed":
        view.joins[0].pairs = [("location", "sku")]
    else:
        view.tables[0].key_verified = False
    assert preview_average(view, d, [], decision) is None


@pytest.mark.parametrize(
    "change", ["missing", "scope", "other_source", "mismatch", "stale_type", "incomplete"]
)
def test_link_requires_current_evidence(change):
    view, d, decision = example()
    proof = view.joins[0].verification
    if change == "missing":
        view.joins[0].verification = None
    elif change == "scope":
        proof.child_scope = "subset"
    elif change == "other_source":
        proof.source_id = "other"
    elif change == "mismatch":
        proof.signature = signature([("other", "sku")], [])
    elif change == "stale_type":
        proof.parent_types["sku"] = "integer"
    else:
        proof.all_child_rows_matched = False
    assert preview_average(view, d, [], decision) is None


@pytest.mark.parametrize("reason", ["open", "readings_apart"])
def test_diagnostics_are_never_executable(reason):
    view, d, decision = example()
    d.calculation.why = reason
    decision = replace(decision, definition_basis=definition_basis(d))
    assert preview_average(view, d, [], decision) is None


QUOTE = (
    "Average item value counts each stock.item once per stock.location, even for repeated links."
)


def record(quote=QUOTE):
    return dict(
        kind="measures",
        measures=[dict(table="shop.items", column="value", aggregation="avg", label="Mean")],
        pair=dict(table="shop.stock", subject_reference="item", group_key="location", quote=quote),
    )


def extracted(*records, quote=QUOTE):
    from test_calculation_reading import Writes

    from core.query.document_calculation import read

    view, original, _ = example()
    d = original.model_copy(update={"calculation": None, "quotes": [quote]})
    client = Writes(*records)
    d.calculation = read(client, "m", view, d, [], "catalog")
    return view, d


def linked():
    from test_held_answer import TODAY

    from core.knowledge.model import TermKnowledge
    from core.query.spec import Dimension, QuerySpec

    view, d = extracted(record(), record())
    assert d.calculation.pair and d.calculation.pair.words.quote == QUOTE
    view._document_definitions = [DocumentDefinition.model_validate_json(d.model_dump_json())]
    view.terms = [
        TermKnowledge(
            term=d.word,
            meaning=d.meaning,
            source="document:guide",
            added_by="owner",
            added_at=TODAY,
            held=d.calculation.held,
        )
    ]
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(definition=d.calculation.held["id"], label="Value")],
        dimensions=[Dimension(table="shop.stock", column="location", label="Location")],
    )
    return view, spec


def test_from_document_to_answer_without_manually_constructing_a_scope():
    from test_held_answer import TODAY, NoModel, Writes
    from test_query_semantics import on_duck

    from core.query.answer import answer

    view, spec = linked()
    rows = {
        "shop.items": [("a", 2), ("b", 2), ("c", 8)],
        "shop.stock": [("a", "x"), ("b", "x"), ("c", "x"), ("c", "x"), ("a", "y")],
    }
    result = answer(
        "Average item value by location",
        view,
        client=NoModel(),
        model_id="m",
        engine=Writes([spec.model_dump()]),
        run_sql=on_duck(view, rows),
        today=TODAY,
        answered=[],
        later=(),
        check=False,
    )
    assert result.status == "answered", result.message
    assert result.spec.over
    assert {r[0]: float(r[1]) for r in result.rows} == {"x": 4, "y": 2}


def test_readings_must_agree_on_grain_and_quote():
    other = record()
    del other["pair"]
    _, d = extracted(record(), other)
    assert d.calculation.held is None and d.calculation.why == "readings_apart"
    for quote in ("Fabricated item location", "Each item once per relocation", "x" * 300):
        _, d = extracted(
            record(quote), quote=quote if not quote.startswith("Fabricated") else QUOTE
        )
        assert d.calculation.held is None and d.calculation.why == "pair_unverified"


def test_pair_replay_and_other_requests():
    from core.query.spec_attempt import read_held

    view, spec = linked()

    def expand(asked):
        return read_held(view, asked, "Average item value by location", may_send_back=False)

    result = expand(spec)
    assert result.spec.over
    assert expand(result.spec).spec == result.spec
    assert not expand(spec.model_copy(update={"dimensions": []})).spec.over
    assert expand(spec.model_copy(update={"measures": spec.measures * 2})).refused
    view.joins[0].verification.child_sampled = True
    assert expand(spec).refused
    assert expand(result.spec).refused


def test_previous_pair_cannot_fall_back_to_an_unscoped_average():
    from core.query.spec_attempt import read_held

    view, spec = linked()
    previous = read_held(view, spec, "Average item value by location", may_send_back=False).spec
    assert previous.over
    view._document_definitions[0].calculation.pair = None
    assert read_held(view, previous, "", may_send_back=False, replayed=True).refused
    view._document_definitions = []
    assert read_held(view, previous, "", may_send_back=False, replayed=True).refused


@pytest.mark.parametrize(
    "quote",
    [
        "Count each item once per location",
        "Count each other.item once per stock.location",
        "Count each stock.item once per stock.locations",
    ],
)
def test_names_alone_do_not_establish_a_link(quote):
    _, d = extracted(record(quote), quote=quote)
    assert d.calculation.held is None


def test_conflicting_binding_and_extra_filter_are_not_ignored():
    from core.query.spec import Condition
    from core.query.spec_attempt import read_held

    view, spec = linked()
    filtered = spec.model_copy(
        update={"filters": [Condition(table="shop.items", column="value", op=">", value="5")]}
    )
    assert read_held(view, filtered, "", may_send_back=False).refused
    d = view._document_definitions[0]
    view._document_definitions.append(d.model_copy(update={"calculation": None}))
    assert read_held(view, spec, "", may_send_back=False).refused
