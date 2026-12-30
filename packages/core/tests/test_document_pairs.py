"""A document's average over rows that repeat its subjects: as the document says each counts,
or as its owner decided."""

import pytest
from test_query_semantics import column, join, run, snapshot, table

from core.knowledge.document_definitions import (
    CalculationLack,
    DocumentDefinition,
    ReadCalculation,
)
from core.query.document_held import document_id
from core.query.document_pairs import average_over_links, computes
from core.query.held import HeldDefinition
from core.query.join_contract import JoinVerification, signature
from core.query.plan.held import placed
from core.query.spec import Condition, Dimension, Measure, QuerySpec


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
        kind="metric",
        document_id="guide",
        calculation=ReadCalculation(held=held.model_dump(mode="json")),
    )
    return view, d, dict(relation=edge.id, link=child.id, subject="item", group="location")


def over_links(view, d, route, count="once"):
    return average_over_links(view, d, [], count=count, **route)


def by_group(average):
    """The average asked for each of its groups, as the code expands it."""
    asked = QuerySpec(
        answerable=True,
        measures=[Measure(definition=average.counted.id, label="Mean")],
        dimensions=[Dimension(table=average.link, column=average.group, label="Group")],
    )
    return placed(asked, {average.counted.id: average.counted}).spec


def test_each_subject_counts_once_not_each_event_or_distinct_value():
    view, d, route = example()
    before = d.model_dump_json()
    average = over_links(view, d, route)
    assert average is not None and computes(view, average)
    spec = by_group(average)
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
        {"relation": "other"},
        {"link": "shop.items"},
        {"group": "item"},
        {"group": "absent"},
        {"subject": "location"},
    ],
)
def test_a_route_of_other_columns_is_none(changes):
    view, d, route = example()
    assert over_links(view, d, route | changes) is None


@pytest.mark.parametrize(
    "change", ["filtered", "dated", "hidden", "duplicate", "sampled", "renamed", "key", "metric"]
)
def test_modified_inputs_are_no_average_over_links(change):
    view, d, route = example()
    if change == "filtered":
        d.calculation.held["measures"][0]["filters"] = [
            dict(table="shop.items", column="value", op=">", value="1")
        ]
    elif change == "dated":
        view.tables[0].columns.append(column("made", "date", "time"))
        day = dict(table="shop.items", column="made", op=">=", value="2031-05-01")
        d.calculation.held["since"] = dict(rows=day, says="From 1 May 2031.")
    elif change == "hidden":
        view.tables[1].columns.pop()
    elif change == "duplicate":
        view.joins[0].parent_repeats = 1
    elif change == "sampled":
        view.joins[0].verification.child_sampled = True
    elif change == "renamed":
        view.joins[0].pairs = [("location", "sku")]
    elif change == "metric":
        d.metrics = ["mean_value"]
    else:
        view.tables[0].key_verified = False
    assert over_links(view, d, route) is None


def test_each_link_counts_only_where_a_key_tells_it_from_the_others():
    view, d, route = example()
    link = view.tables[1]
    assert over_links(view, d, route, "each") is None
    link.columns.append(column("link_id", "string", "identifier"))
    link.key_columns = ["link_id"]
    assert over_links(view, d, route, "each") is None
    link.key_verified = True
    assert over_links(view, d, route, "each") is not None
    link.key_columns = ["item"]
    assert over_links(view, d, route, "each") is None


@pytest.mark.parametrize(
    "change", ["missing", "scope", "other_source", "mismatch", "stale_type", "incomplete"]
)
def test_link_requires_current_evidence(change):
    view, d, route = example()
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
    assert over_links(view, d, route) is None


@pytest.mark.parametrize("reason", ["open", "readings_apart"])
def test_diagnostics_are_never_executable(reason):
    view, d, route = example()
    d.calculation.why = reason
    assert over_links(view, d, route) is None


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
    assert result.spec.measures[0].repeats.count == "once"
    assert {r[0]: float(r[1]) for r in result.rows} == {"x": 4, "y": 2}
    said = next(n for n in result.notes if n.code == "figure.repeated_once")
    assert said.params["group"] == "location" and said.params["subject"] == "item"
    assert said.params["by"].code == "figure.repeated_by_document"


def test_readings_must_agree_on_grain_and_quote():
    other = record()
    del other["pair"]
    # Whose weight a repeated one is of is no majority's to say: no third is asked.
    _, d = extracted(record(), other)
    assert d.calculation.held is None and d.calculation.why == "readings_apart"
    for quote in ("Fabricated item location", "Each item once per relocation", "x" * 300):
        _, d = extracted(
            record(quote), quote=quote if not quote.startswith("Fabricated") else QUOTE
        )
        assert d.calculation.held is None and d.calculation.why == "pair_unverified"


def test_an_average_counted_once_a_group_is_read_of_words_kept_as_no_figure():
    """A reading of a document keeps some figures as definitions: what they say of how often
    each one counts is of an average, never one column as it stands."""
    from test_calculation_reading import Writes

    from core.query.document_calculation import read

    view, original, _ = example()
    d = original.model_copy(
        update={"calculation": None, "quotes": [QUOTE], "kind": "definition", "formula": ""}
    )
    asks = Writes(record(), record() | {"repeat_weight": "unchanged"})
    found = read(asks, "m", view, d, [], "catalog")
    assert found.held is not None and found.pair is not None
    # What is said of its sizes beside that is read past, and makes it no column alone.
    d = d.model_copy(update={"quotes": [QUOTE, "Above 40 is dear."]})
    dear = record() | {"left_out": [{"quote": "Above 40 is dear.", "why": "note"}]}
    asks = Writes(dear, dear | {"repeat_weight": "unchanged"})
    found = read(asks, "m", view, d, [], "catalog")
    assert found.held is not None and found.pair is not None
    # An average of a column those words are left out of is that column as it stands.
    alone = {k: v for k, v in dear.items() if k != "pair"}
    found = read(Writes(*[alone] * 4), "m", view, d, [], "catalog")
    assert found.held is None and found.why == "column"


def test_pair_replay_and_other_requests():
    from core.query.plan import PlanRefusal, compile_plan
    from core.query.spec_attempt import read_held

    view, spec = linked()

    def expand(asked):
        return read_held(view, asked, "Average item value by location", may_send_back=False).spec

    result = expand(spec)
    assert result.measures[0].repeats.count == "once" and result.dimensions == spec.dimensions
    assert expand(result) == result
    # Another question of it is the document's own average, one row a subject.
    whole = expand(spec.model_copy(update={"dimensions": []}))
    assert whole.measures[0].table == "shop.items" and whole.measures[0].repeats is None
    twice = expand(spec.model_copy(update={"measures": spec.measures * 2}))
    assert [m.repeats.count for m in twice.measures] == ["once", "once"]
    # A link no longer proven: never its groups' average counted another way.
    view.joins[0].verification.child_sampled = True
    for asked in (spec, result):
        again = expand(asked)
        assert again.measures[0].repeats is None
        with pytest.raises(PlanRefusal):
            compile_plan(view, again)


def test_an_average_once_a_group_beside_a_documents_classes_is_never_counted_another_way():
    """Divided by the classes of its subjects as well, two aggregations do not tell it: read
    as a breakdown by labels is, whether it is written by the labels or by their id."""
    from test_held_answer import TODAY

    from core.knowledge.model import TermKnowledge
    from core.query.plan import PlanRefusal, compile_plan
    from core.query.spec import LabelBranch, Labels
    from core.query.spec_attempt import read_held

    view, spec = linked()
    dear = Condition(table="shop.items", column="value", op=">", value="5")
    band = HeldDefinition(
        id=document_id("guide", "Price band"),
        term="Price band",
        kind="classes",
        table="shop.items",
        labels=Labels(branches=[LabelBranch(label="dear", when=dear)], otherwise="cheap"),
        words="Above 5 is dear, all else cheap.",
        whole=True,
    )
    view.terms = [
        *view.terms,
        TermKnowledge(
            term=band.term,
            meaning=band.words,
            source="document:guide",
            added_by="owner",
            added_at=TODAY,
            held=band.model_dump(mode="json"),
        ),
    ]
    by_id = Dimension(table="shop.items", label="Band", definition=band.id)
    by_hand = Dimension(table="shop.items", label="Band", labels=band.labels)
    for by in (by_id, by_hand):
        asked = spec.model_copy(update={"dimensions": [*spec.dimensions, by]})
        found = read_held(view, asked, "Average item value by location", may_send_back=False)
        assert found.spec.measures[0].repeats.count == "once"
        [dear_ones] = found.spec.dimensions[1].labels.branches
        assert (dear_ones.label, dear_ones.when.value) == ("dear", "5")
        with pytest.raises(PlanRefusal) as refused:
            compile_plan(view, found.spec)
        assert refused.value.code == "plan.unplanned"


def test_a_kept_answer_is_never_counted_as_nothing_settled_it():
    from core.query.plan import PlanRefusal, compile_plan
    from core.query.spec_attempt import read_held

    view, spec = linked()
    kept = read_held(view, spec, "Average item value by location", may_send_back=False).spec
    view._document_definitions[0].calculation.pair = None
    again = read_held(view, kept, "", may_send_back=False, replayed=True)
    assert "held.changed" in [n.code for n in again.notes]
    with pytest.raises(PlanRefusal):
        compile_plan(view, again.spec)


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


def test_a_second_reading_of_the_word_does_not_hide_what_the_document_said():
    from core.query.spec_attempt import read_held

    view, spec = linked()
    d = view._document_definitions[0]
    view._document_definitions.append(d.model_copy(update={"calculation": None}))
    for held in (view._document_definitions, view._document_definitions[::-1]):
        view._document_definitions = held
        found = read_held(view, spec, "", may_send_back=False).spec
        assert found.measures[0].repeats.count == "once"


@pytest.mark.parametrize(
    "terms",
    [
        ("en", "Catalog item", "Stock room", "Count every Catalog item once per Stock room."),
        ("ko", "자재 식별자", "창고 번호", "'창고 번호'별로 '자재 식별자'를 한 번만 반영한다."),
        ("ja", "商品番号", "倉庫番号", "「倉庫番号」ごとに「商品番号」を一度だけ数える。"),
        # Named in a sentence, a particle right after each.
        ("ko", "자재", "창고", "자재는 창고마다 한 번만 반영한다."),
        ("ja", "商品", "倉庫", "商品は倉庫ごとに一度だけ数える。"),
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
    facts.columns[0].source_description = "An item's own number: the registry's code."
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
        lambda v: setattr(v.tables[0].columns[0], "source_description", "An item's own code."),
        lambda v: setattr(v.tables[0].columns[0], "source_description", "As the registry says."),
        lambda v: setattr(v.tables[0].columns[0], "source_description", "code from registrations"),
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


def decision(view, d, policy):
    """What the owner decided of the one grouping asked about."""
    from core.knowledge.document_definitions import ReviewedWeight
    from core.query.calculation_review import grouping, wordings

    route, _, _ = grouping(view, d)
    return ReviewedWeight(route=route, policy=policy, wordings=wordings(d))


def test_a_decision_holds_whether_or_not_a_rule_s_rows_are_known_since():
    """Which of its rules' rows it was told is known once those are read: nothing of it is other."""
    from core.knowledge.document_definitions import RuleLeft
    from core.query.calculation_review import _computed
    from core.query.document_pairs import definition_basis

    _, d = review_example()
    was = definition_basis(d), _computed(d)
    for told in ([], [RuleLeft(says="Spares are in no figure.")]):
        d.calculation.rows_told = told
        assert (definition_basis(d), _computed(d)) == was
    d.calculation.grounds = ["Spares are in no figure.: items.spare = true"]
    assert definition_basis(d) != was[0] and _computed(d) != was[1]


def test_review_asks_about_weight_only_for_a_possible_repeated_pair():
    from core.query.calculation_review import questions

    view, d = review_example()
    child, edge = view.tables[1], view.joins[-1]
    before = d.model_dump_json()
    assert questions(view, d) == [
        {"kind": "repeat_weight", "subject": "item", "group": "Warehouse"}
    ]
    assert d.model_dump_json() == before
    # What it asks still comes after it: an answer to the one is none to the other.
    d.calculation.still_asks = [CalculationLack(name="spare", why="which_rows", asks="Spares too?")]
    assert questions(view, d) == [
        {"kind": "repeat_weight", "subject": "item", "group": "Warehouse"},
        {"kind": "missing", "ask": "Spares too?"},
    ]
    d.calculation.still_asks = []
    day = {"table": "shop.items", "column": "value", "op": ">=", "value": "2031-05-01"}
    d.calculation.held["since"] = {"rows": day, "says": "From 1 May 2031."}
    assert not questions(view, d)  # nor of one counted from a day on, which is no such average
    del d.calculation.held["since"]
    child.key_columns = ["item", "location"]
    child.key_verified = True
    assert not questions(view, d)
    child.key_verified = False
    edge.verification.child_sampled = True
    assert not questions(view, d)
    edge.verification.child_sampled = False
    d.quotes = ["The average of product values."]
    assert not questions(view, d)


def test_grouped_reading_keeps_writer_declarations():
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
    assert first.spec.measures[0].repeats and not first.refused
    for name in fields:
        assert getattr(first.spec, name) == getattr(request, name)
    assert read_held(view, first.spec, "", may_send_back=False, replayed=True).spec == first.spec


def test_unique_code_offers_a_reviewed_measure_without_turning_it_into_a_rule():
    from core.query.calculation_review import suggested_average
    from core.query.definition_choice import document_term, formulas_of

    view, d = review_example()
    d.word = "Mean VT-04 value per warehouse"
    view.tables[0].columns[1].name = "vt04_value"
    d.calculation.held.update(id=document_id(d.document_id, d.word), term=d.word)
    d.calculation.held["measures"][0]["column"] = "vt04_value"
    view._document_definitions = [d]
    assert not suggested_average(view, "VT-04")
    d._weight = decision(view, d, "once")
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
    d._weight = decision(view, d, "once")
    assert not suggested_average(view, "VT04")
