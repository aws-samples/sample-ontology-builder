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

    view, d = extracted(record(), record() | {"repeat_weight": "unchanged"})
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


@pytest.mark.parametrize(
    "terms",
    [
        ("en", "Catalog item", "Stock room", "Count every Catalog item once per Stock room."),
        ("ko", "자재 식별자", "창고 번호", "'창고 번호'별로 '자재 식별자'를 한 번만 반영한다."),
        ("ja", "商品番号", "倉庫番号", "「倉庫番号」ごとに「商品番号」を一度だけ数える。"),
    ],
)
def test_confirmed_pair_by_catalog_names(terms):
    from test_calculation_reading import Writes

    from core.knowledge.forms import basis
    from core.knowledge.model import TextForm
    from core.query.document_calculation import read
    from core.query.pair_evidence import identifies

    lang, a, b, q = terms
    view, d, _ = example()
    d = d.model_copy(update={"quotes": [q], "calculation": None})
    left, right = view.tables[1].columns
    left.synonyms = [a]
    right.label = "Storage identifier"
    translated = TextForm(label=b, origin="edited", basis=basis(right.label, "", []))
    right.i18n[lang] = translated
    item = record(q)
    read_back = read(
        Writes(item, item | {"repeat_weight": "unchanged"}), "m", view, d, [], "catalog"
    )
    assert read_back.pair is not None
    pair = read_back.pair.words
    assert identifies(view, "shop.items", pair)
    translated.needs_review = True
    assert not identifies(view, "shop.items", pair)
    translated.needs_review = False
    right.description = "Updated"
    assert not identifies(view, "shop.items", pair)


def test_ambiguous_aliases_and_overlapping_names_do_not_prove_two_keys():
    from core.knowledge.document_definitions import PairWords
    from core.query.pair_evidence import identifies

    view, _, _ = example()
    left, right = view.tables[1].columns
    left.label = "Part code"
    right.label = "Part code group"
    w = PairWords.model_validate(record("Count each Part code group once.")["pair"])
    assert not identifies(view, "shop.items", w)
    w.quote = "Count each Part code only once per Part code group."
    assert identifies(view, "shop.items", w)
    view.tables[1].columns.append(
        column("other", "string", "identifier", synonyms=["Part code group"])
    )
    assert not identifies(view, "shop.items", w)
    view.tables[1].columns.pop()
    view.tables.append(table("shop.returns", [left, right]))
    view.joins.append(join("shop.returns", "shop.items", ("item", "sku")))
    assert not identifies(view, "shop.items", w)


def test_second_reading_tests_repetition_without_disclosing_first_answer():
    import json

    from test_calculation_reading import Writes

    from core.query.document_calculation import read

    view, d, _ = example()
    d = d.model_copy(update={"quotes": [QUOTE], "calculation": None})
    first = record()
    ordinary = {k: v for k, v in first.items() if k != "pair"}
    client = Writes(first, ordinary)
    result = read(client, "m", view, d, [], "catalog")
    assert result.why == "readings_apart" and result.held is None
    a, b = client.asked
    one, two = (json.loads(req[0]["content"][0]["text"]) for req in [a, b])
    assert two.pop("check_repeats") is True
    assert one == two and "pair" not in two
    client = Writes(ordinary, ordinary)
    result = read(client, "m", view, d, [], "catalog")
    assert result.held and result.pair is None
    assert client.asked[0] == client.asked[1]


def test_hidden_group_keys_remove_the_document_and_changed_pair_expires_cached_answers():
    from core.knowledge.document_definitions import within_view
    from core.query.definitions_read import definition_digest

    view, d = extracted(record(), record() | {"repeat_weight": "unchanged"})
    assert within_view(view, d)
    no_pair = d.model_copy(deep=True)
    no_pair.calculation.pair = None
    assert definition_digest(d) != definition_digest(no_pair)
    assert definition_digest(no_pair) == definition_digest(
        d.model_copy(update={"calculation": None})
    )
    view.tables[1].columns.pop()
    assert not within_view(view, d)
    assert within_view(view, no_pair)
    view, d = extracted(record(), record() | {"repeat_weight": "unchanged"})
    view.joins.clear()
    assert not within_view(view, d)
    view, d = extracted(record(), record() | {"repeat_weight": "unchanged"})
    view.tables[0].columns.pop()
    assert not within_view(view, d)


@pytest.mark.parametrize("effect", [None, "increases", "unspecified"])
def test_repeating_the_first_choice_does_not_verify_weight(effect):
    quote = "Count each stock.item for every record in stock.location, do not deduplicate."
    wrong = record(quote)
    second = wrong if effect is None else wrong | {"repeat_weight": effect}
    _, d = extracted(wrong, second, quote=quote)
    assert d.calculation.held is None and d.calculation.why == "pair_weight_unconfirmed"


def local_average():
    from core.knowledge.model import Concept, ConceptBinding

    view, d, _ = example()
    parent, child = view.tables
    child.columns.append(column("units", "double", "measure"))
    child.columns[0].source_description = "References items (SKU)."
    view.concepts = [
        Concept(
            name="product",
            label="Product",
            synonyms=["Article"],
            bindings=[
                ConceptBinding(
                    table=parent.id, columns=["sku"], identity=True, identity_scope="issuer"
                ),
                ConceptBinding(
                    table=child.id, columns=["item"], join=view.joins[0].id, identity_scope="issuer"
                ),
            ],
        )
    ]
    d.quotes = ["Average quantity per article."]
    d.formula = ""
    h = HeldDefinition.model_validate(d.calculation.held)
    h.table = child.id
    h.measures = [Measure(table=child.id, aggregation="avg", column="units", label=h.term)]
    d.calculation.held = h.model_dump(mode="json")
    view._document_definitions = [d]
    return view, d, h


def test_local_hint_needs_no_physical_names_in_the_document():
    from core.query.group_evidence import group_hint

    view, d, h = local_average()
    before = h.model_dump_json()
    assert group_hint(view, h) == {
        "group_key_if_requested": {"entity": "product", "table": "shop.stock", "column": "item"}
    }
    assert h.model_dump_json() == before
    d.formula = "AVG(units) by location"
    assert group_hint(view, h) == {}


@pytest.mark.parametrize(
    "change",
    [
        lambda v, d: setattr(
            v.tables[1].columns[0], "source_description", "References other_items (sku)."
        ),
        lambda v, d: setattr(
            v.tables[1].columns[0], "source_description", "References items (sku2)."
        ),
        lambda v, d: setattr(v.joins[0].verification, "child_sampled", True),
        lambda v, d: setattr(v.concepts[0].bindings[1], "identity_scope", "elsewhere"),
        lambda v, d: setattr(v.concepts[0].bindings[0], "aligned", False),
        lambda v, d: setattr(d, "quotes", ["Average quantity per subarticle."]),
        lambda v, d: v.tables.pop(0),
        lambda v, d: v.tables[1].columns.pop(0),
        lambda v, d: setattr(d.calculation, "why", "open"),
    ],
)
def test_local_hint_fails_closed(change):
    from core.query.group_evidence import group_hint

    view, d, h = local_average()
    change(view, d)
    assert group_hint(view, h) == {}


def test_two_sound_references_to_one_entity_are_not_interchangeable():
    from core.query.group_evidence import group_hint

    view, _, h = local_average()
    edge = view.joins[0].model_copy(deep=True)
    edge.id = "alternative"
    edge.pairs = [("location", "sku")]
    edge.verification.signature = signature(edge.pairs, [])
    edge.verification.child_types = {"location": "string"}
    view.joins.append(edge)
    view.tables[1].columns[1].source_description = "References items (sku)."
    bindings = view.concepts[0].bindings
    bindings.append(bindings[1].model_copy(update={"columns": ["location"], "join": edge.id}))
    assert group_hint(view, h) == {}


def entity_link():
    from core.knowledge.model import ConceptBinding

    view, _, _ = local_average()
    facts, child = view.tables
    child.columns[1].label = "Warehouse"
    owner = table(
        "shop.registry",
        [column("code", "string", "identifier")],
        key_columns=["code"],
        key_verified=True,
    )
    view.tables.append(owner)
    facts.columns[0].source_description = "Key matching code from registry (FK)."
    child.columns[0].source_description = "References registry(code)."
    for left, right, a, b in (
        (child, owner, "item", "code"),
        (facts, owner, "sku", "code"),
        (owner, facts, "code", "sku"),
    ):
        edge = join(left.id, right.id, (a, b))
        edge.parent_unique = True
        if left != child:
            edge.cardinality = "1:1"
        edge.verification = view.joins[0].verification.model_copy(
            update={
                "signature": signature(edge.pairs, []),
                "child_types": {a: "string"},
                "parent_types": {b: "string"},
            }
        )
        view.joins.append(edge)
    bindings = view.concepts[0].bindings
    bindings[1].join = view.joins[1].id
    bindings[1].identity_scope = "registry"
    bindings.append(
        ConceptBinding(table=owner.id, columns=["code"], identity=True, identity_scope="registry")
    )
    return view


def test_subject_entity_in_a_separate_table_survives_only_while_verified():
    from test_calculation_reading import Writes

    from core.query.document_calculation import read
    from core.query.document_pairs import bind_pair

    view = entity_link()
    _, d, _ = example()
    quote = "Count each article once per warehouse even if its links repeat."
    d.quotes = [quote]
    item = record(quote)
    d.calculation = read(
        Writes(item, item | {"repeat_weight": "unchanged"}), "m", view, d, [], "catalog"
    )
    pair = d.calculation.pair
    assert pair is not None and pair.relation == view.joins[0].id
    assert bind_pair(view, d, [], pair.words) == pair
    view.tables.pop()
    assert bind_pair(view, d, [], pair.words) is None


@pytest.mark.parametrize(
    "change",
    [
        lambda v: v.joins.pop(0),
        lambda v: v.joins.pop(1),
        lambda v: v.joins.pop(2),
        lambda v: v.joins.pop(3),
        lambda v: setattr(v.joins[3].verification, "child_sampled", True),
        lambda v: setattr(v.joins[2], "cardinality", "N:1"),
        lambda v: setattr(
            v.tables[0].columns[0], "source_description", "code from registry (not an FK)"
        ),
        lambda v: setattr(
            v.tables[1].columns[0], "source_description", "References registry(other)."
        ),
        lambda v: setattr(v.concepts[0].bindings[1], "identity_scope", "issuer"),
        lambda v: setattr(v.concepts[0].bindings[0], "aligned", False),
    ],
)
def test_coincident_keys_cannot_replace_evidence_of_the_entity(change):
    from core.knowledge.document_definitions import PairWords
    from core.query.pair_evidence import identifies

    view = entity_link()
    pair = PairWords.model_validate(record("Each product once per warehouse.")["pair"])
    assert identifies(view, "shop.items", pair)
    change(view)
    assert not identifies(view, "shop.items", pair)


def test_subject_name_does_not_choose_between_two_foreign_keys():
    from core.knowledge.document_definitions import PairWords
    from core.query.pair_evidence import identifies

    view, _, _ = local_average()
    child = view.tables[1]
    child.columns[1].label = "Warehouse"
    pair = PairWords.model_validate(record("Each product once per warehouse.")["pair"])
    assert identifies(view, "shop.items", pair)
    child.columns.append(child.columns[0].model_copy(update={"name": "replacement"}))
    edge = view.joins[0].model_copy(deep=True)
    edge.pairs = [("replacement", "sku")]
    edge.id = "alternate"
    edge.verification.signature = signature(edge.pairs, [])
    edge.verification.child_types = {"replacement": "string"}
    view.joins.append(edge)
    bindings = view.concepts[0].bindings
    bindings.append(bindings[1].model_copy(update={"columns": ["replacement"], "join": edge.id}))
    assert not identifies(view, "shop.items", pair)


def review_example():
    from core.knowledge.model import Concept, ConceptBinding

    view = entity_link()
    _, d, _ = example()
    child = view.tables[1]
    warehouse = table(
        "shop.warehouses",
        [column("id", "string", "identifier")],
        key_columns=["id"],
        key_verified=True,
    )
    view.tables.append(warehouse)
    edge = join(child.id, warehouse.id, ("location", "id"))
    edge.parent_unique = True
    edge.verification = view.joins[0].verification.model_copy(
        update={
            "signature": signature(edge.pairs, []),
            "child_types": {"location": "string"},
            "parent_types": {"id": "string"},
        }
    )
    view.joins.append(edge)
    view.concepts.append(
        Concept(
            name="warehouse",
            label="Warehouse",
            bindings=[
                ConceptBinding(
                    table=child.id, columns=["location"], join=edge.id, identity_scope="warehouse"
                ),
                ConceptBinding(
                    table=warehouse.id, columns=["id"], identity=True, identity_scope="warehouse"
                ),
            ],
        )
    )
    d.word = "Average item value per warehouse"
    d.quotes = ["The average of product values at a warehouse."]
    d.calculation.held.update(id=document_id(d.document_id, d.word), term=d.word)
    child.columns.append(column("link_id", "string", "identifier"))
    child.key_columns = ["link_id"]
    child.key_verified = True
    d.read_as_words = True
    d.kind = "metric"
    d.meaning = d.quotes[0]
    d.calculation.held["words"] = d.meaning
    return view, d


def test_review_asks_about_weight_only_for_a_possible_repeated_pair():
    from core.query.calculation_review import questions

    view, d = review_example()
    child, edge = view.tables[1], view.joins[-1]
    before = d.model_dump_json()
    assert questions(view, d) == [
        {"kind": "repeat_weight", "subject": "item", "group": "Warehouse"}
    ]
    assert d.model_dump_json() == before
    child.key_columns = ["item", "location"]
    child.key_verified = True
    assert not questions(view, d)
    child.key_verified = False
    edge.verification.child_sampled = True
    assert not questions(view, d)
    edge.verification.child_sampled = False
    d.quotes = ["The average of product values."]
    assert not questions(view, d)


def test_reviewed_grouping_replays_only_the_approved_grain():
    from core.knowledge.document_definitions import ReviewedWeight, for_questions
    from core.query.calculation_review import grouping
    from core.query.definitions_read import definition_digest, held_digest
    from core.query.document_pairs import paired_request
    from core.query.plan.held import HeldRefused
    from core.query.spec import Dimension, QuerySpec

    view, d = review_example()
    route, _, _ = grouping(view, d)
    h = HeldDefinition.model_validate(d.calculation.held)
    held = {h.id: h}
    plain = QuerySpec(answerable=True, measures=[Measure(definition=h.id, label="Cost")])
    request = plain.model_copy(
        update={
            "dimensions": [Dimension(table=route.table, column=route.group_key, label="Warehouse")]
        }
    )
    rows = {
        "shop.items": [("a", 2), ("b", 8), ("c", None)],
        "shop.stock": [
            ("a", "x", 0, "1"),
            ("b", "x", 1, "2"),
            ("b", "x", 2, "3"),
            ("c", "z", 1, "4"),
        ],
        "shop.registry": [("a",), ("b",), ("c",)],
        "shop.warehouses": [("x",), ("z",)],
    }
    prior = None
    digests = set()
    for policy, expected in (("once", 5), ("each", 6)):
        d._weight = ReviewedWeight(route=route, policy=policy)
        view._document_definitions = for_questions(view, [d])
        assert view._document_definitions
        assert paired_request(view, plain, held) == (plain, held)
        spec, values = paired_request(view, request, held)
        expanded = placed(spec, values).spec
        assert dict(run(view, expanded, rows)) == {"x": expected, "z": None}
        assert paired_request(view, expanded, held)[0] == spec
        assert definition_digest(d) not in digests and held_digest([d]) not in digests
        digests.update((definition_digest(d), held_digest([d])))
        if prior:
            with pytest.raises(HeldRefused):
                paired_request(view, prior, held)
        prior = expanded
        assert not for_questions(view.model_copy(update={"version": 2}), [d])
        assert not for_questions(view.model_copy(update={"tables": view.tables[:-1]}), [d])
        assert DocumentDefinition.model_validate_json(d.model_dump_json())._weight is None
    d._weight = None
    view._document_definitions = [d]
    with pytest.raises(HeldRefused):
        paired_request(view, prior, held)


def test_grouped_reading_keeps_writer_declarations_without_swallowing_filters():
    from core.query.spec import QuerySpec
    from core.query.spec_attempt import read_held

    view, request = linked()
    fields = {
        "reason": "Average item value for each location",
        "outputs": [{"asked": "mean value", "column": "Value"}],
        "used_terms": ["Average item value"],
        "scopes": [
            {"reading": "every", "of": "location", "quote": "each location", "kind": "value"}
        ],
    }
    request = QuerySpec.model_validate(request.model_dump() | fields)
    first = read_held(view, request, "Average item value for each location", may_send_back=False)
    assert first.spec.over and not first.refused
    for name in fields:
        assert getattr(first.spec, name) == getattr(request, name)
    assert read_held(view, first.spec, "", may_send_back=False, replayed=True).spec == first.spec
    filtered = QuerySpec.model_validate(
        request.model_dump()
        | {"filters": [{"table": "shop.stock", "column": "location", "op": "=", "value": "x"}]}
    )
    assert read_held(view, filtered, "", may_send_back=False).refused


@pytest.mark.parametrize("policy,expected", [("once", 5), ("each", 6)])
def test_reviewed_group_owner_key_keeps_its_join_and_grain(policy, expected):
    from core.knowledge.document_definitions import ReviewedWeight
    from core.query.calculation_review import grouping
    from core.query.document_pairs import paired_request
    from core.query.plan.held import HeldRefused
    from core.query.spec import Dimension, QuerySpec

    view, d = review_example()
    route, _, _ = grouping(view, d)
    d._weight = ReviewedWeight(route=route, policy=policy)
    view._document_definitions = [d]
    h = HeldDefinition.model_validate(d.calculation.held)
    held = {h.id: h}
    dim = Dimension(table="shop.warehouses", column="id", label="Warehouse")
    request = QuerySpec(
        answerable=True, measures=[Measure(definition=h.id, label="Value")], dimensions=[dim]
    )
    rows = {
        "shop.items": [("a", 2), ("b", 8), ("c", None)],
        "shop.stock": [
            ("a", "x", 0, "1"),
            ("b", "x", 1, "2"),
            ("b", "x", 2, "3"),
            ("c", "z", 1, "4"),
        ],
        "shop.registry": [("a",), ("b",), ("c",)],
        "shop.warehouses": [("x",), ("z",)],
    }
    for path in ([], [route.group_relation]):
        dim.via = path
        spec, values = paired_request(view, request, held)
        assert spec.over
        group = spec.over.dimensions[1]
        assert (group.table, group.column, group.via) == (
            dim.table,
            dim.column,
            [route.group_relation],
        )
        expanded = placed(spec, values).spec
        assert dict(run(view, expanded, rows)) == {"x": expected, "z": None}
        assert paired_request(view, expanded, held)[0] == spec
    dim.via = [route.relation]
    with pytest.raises(HeldRefused):
        paired_request(view, request, held)
    dim.via = []
    view.joins[-1].verification.child_sampled = True
    with pytest.raises(HeldRefused):
        paired_request(view, request, held)


def test_unique_code_offers_a_reviewed_measure_without_turning_it_into_a_rule():
    from core.knowledge.document_definitions import ReviewedWeight
    from core.query.calculation_review import grouping, suggested_average
    from core.query.definition_choice import document_term, formulas_of

    view, d = review_example()
    d.word = "Mean VT-04 value per warehouse"
    view.tables[0].columns[1].name = "vt04_value"
    d.calculation.held.update(id=document_id(d.document_id, d.word), term=d.word)
    d.calculation.held["measures"][0]["column"] = "vt04_value"
    view._document_definitions = [d]
    assert not suggested_average(view, "VT-04")
    route, _, _ = grouping(view, d)
    d._weight = ReviewedWeight(route=route, policy="once")
    for text in ("VT-04 평균", "Mean vt04", "各施設のVT\u201104値"):
        assert suggested_average(view, text) == [d]
        assert not formulas_of(view, text)
    for text in ("VT-4", "AVT04", "VT-04B", "VT-040", "VT-04 and VT-05", "Mean value"):
        assert not suggested_average(view, text)
    view._document_definitions.append(d.model_copy(update={"word": "Other VT04"}))
    assert not suggested_average(view, "VT-04")
    view._document_definitions.pop()
    view.terms.append(document_term(view, d, added_by="user", at=view.created_at, said="Approved"))
    assert not suggested_average(view, "VT04")
    view.terms.clear()
    d.calculation.held["measures"][0]["column"] = "value"
    view.tables[0].columns[1].name = "value"
    d._weight = ReviewedWeight(route=grouping(view, d)[0], policy="once")
    assert not suggested_average(view, "VT04")
