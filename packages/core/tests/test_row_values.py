"""What a person kept to some rows is told of the others (core.query.row_values): of the
column a rule is of, what it keeps; of any other column of those tables no sampled value, nor
the names of their rows; no definition, term or named thing that counts one of the others,
nor a document's words on such a thing that name one."""

import time
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest
from test_query_semantics import column, join, snapshot, table

from core.analysis.json_text import JsonField
from core.knowledge import document_definitions
from core.knowledge.document_definitions import (
    DocumentDefinition,
    ReadCalculation,
    with_document_labels,
)
from core.knowledge.model import (
    CodeDomain,
    CodeSet,
    Concept,
    ConceptBinding,
    DefinitionCondition,
    DefinitionRelation,
    DefinitionStructure,
    Filter,
    Individual,
    KnowledgeSnapshot,
    Meaning,
    MeaningDecision,
    MetricComputation,
    MetricKnowledge,
    NameCollision,
    RelationType,
    TermKnowledge,
    TermRef,
    TextForm,
    ValueDynamics,
    ValueLabel,
)
from core.query.firewall import EVERYTHING, DataScope, visible
from core.query.intent import catalog
from core.query.row_scope import RowScope

NOW = datetime(2026, 12, 24, tzinfo=UTC)
STORES = "2 is the Harbour store, 1 the Hill store"


def scoped(view, held):
    """Of a person granted every document: what is read of them here is what the rows leave."""
    return document_definitions.scoped(view, held, reads=lambda _document: True)


def form(said: str) -> TextForm:
    return TextForm(description=said, origin="generated", basis="b")


SHOP = table(
    "d.shop",
    [
        column(
            "shop_id", "string", "identifier", values=["1", "2"], description=STORES,
            source_description="the store's number", i18n={"ko": form(STORES)},
            value_labels={"1": ValueLabel(meaning="Hill"), "2": ValueLabel(display="Harbour")},
        ),
        column("manager", "string", "attribute", values=["Kim", "Lee"]),
    ],
    role="dimension", key_columns=["shop_id"], description="Our two stores, Hill and Harbour",
)  # fmt: skip
CLERK = table(
    "d.clerk",
    [
        column("clerk_id", "string", "code", values=["C1", "C2"],
               value_labels={"C1": ValueLabel(meaning="Ann"), "C2": ValueLabel(meaning="Bob")}),
        column("shop_id", "string", "identifier", values=["1", "2"]),
    ],
    role="dimension", key_columns=["clerk_id", "dt"], temporal_partition_keys=["dt"],
)  # fmt: skip
SALE = table(
    "d.sale",
    [
        column("sale_id", "string", "identifier"),
        column("shop_id", "string", "identifier", values=["2", "1"]),
        column("clerk_id", "string", "code", values=["C1", "C2"], code_domain="clerks",
               value_labels={"C2": ValueLabel(meaning="Bob")}),
        column("partner", "string", "dimension", values=["Hanbit", "Acme Defense"]),
        column("stage", "string", "code", values=["W", "L", "X9"],
               value_labels={"W": ValueLabel(meaning="won"), "L": ValueLabel(meaning="lost")},
               value_dynamics={v: ValueDynamics(kind="sticky") for v in ("W", "X9")}),
        column("note", "string", "attribute", json_fields=[
            JsonField(path=["city"], kind="text", seen=9, values=["Busan"], values_complete=True)]),
        column("product_id", "string", "identifier", values=["P1"]),
    ],
)  # fmt: skip
PRODUCT = table(
    "d.product",
    [
        column("product_id", "string", "identifier", values=["P1", "P2"]),
        column("name", "string", "attribute", values=["Kettle", "Lamp"]),
    ],
    role="dimension",
)
JOINS = [
    join("d.clerk", "d.shop", ("shop_id", "shop_id")),
    join("d.sale", "d.shop", ("shop_id", "shop_id")),
    join("d.sale", "d.clerk", ("clerk_id", "clerk_id")),
    join("d.sale", "d.product", ("product_id", "product_id")),
]


def term(word: str, *refers: TermRef, **more: Any) -> TermKnowledge:
    said = {"meaning": word, "source": "person", "added_by": "kim", "added_at": NOW} | more
    return TermKnowledge(term=word, refers=list(refers), **said)


def shop(value: str | list[str], op: str = "=") -> DefinitionStructure:
    held = DefinitionCondition(table="d.sale", column="shop_id", op=op, value=value)
    return DefinitionStructure(table="d.sale", conditions=[held])


WHOLE: KnowledgeSnapshot = snapshot(
    [SHOP, CLERK, SALE, PRODUCT],
    JOINS,
    terms=[
        term("harbour sales", structure=shop("2")),
        term("all but harbour", structure=shop(["2"], "not in")),
        term("made of it", structure=DefinitionStructure(uses=["harbour sales"])),
        term("hill sales", structure=shop("1")),
        term("seaside", TermRef(table="d.shop", column="shop_id", values=["2"])),
        term("own stores", TermRef(table="d.shop", column="shop_id", values=["1", "2"])),
        term("Bob's", TermRef(table="d.sale", column="clerk_id", values=["C2"])),
        term("won deals", TermRef(table="d.sale", column="stage", values=["W"]), meaning_id="m1"),
        term("ours", TermRef(table="d.sale", column="shop_id", values=["2"]), default_filter=True),
    ],
    individuals=[
        Individual(name="Hill", kind_of="shop"),
        Individual(name="Pier", kind_of="shop"),
        Individual(name="harbour", kind_of=None),
        Individual(name="Spring sale", kind_of=None),
    ],
    meanings=[
        Meaning(
            id=i,
            labels={"en": f"meaning {i}"},
            broader=broader,
            decision=MeaningDecision(decided_by="kim", decided_at=NOW, evidence=["said"]),
        )
        for i, broader in (("m1", "m2"), ("m2", None))
    ],
    code_sets=[
        CodeSet(id=i, name=i, table=t, code_column=c, key=[("grp", "1")], codes=codes, columns=on)
        for i, t, c, codes, on in (
            ("team", "d.clerk", "clerk_id", ["C1", "C2"], ["d.sale.clerk_id"]),
            ("flagships", "d.shop", "shop_id", ["1", "2"], ["d.sale.shop_id", "d.gone.shop_id"]),
            ("kitchen", "d.product", "product_id", ["P1"], ["d.sale.product_id"]),
        )
    ],
).model_copy(
    update={
        "concepts": [
            Concept(
                name="shop",
                label="Store",
                bindings=[
                    ConceptBinding(table="d.shop", columns=["shop_id"], identity=True),
                    ConceptBinding(table="d.clerk", columns=["shop_id"]),
                    ConceptBinding(table="d.sale", columns=["shop_id"]),
                ],
            )
        ],
        "code_domains": [
            CodeDomain(
                id="clerks", table="d.clerk", code_column="clerk_id", label_column="name",
                values={"C1": "Ann", "C2": "Bob"},
            )
        ],
    }
)  # fmt: skip
HILL = DataScope(rows=(RowScope(concept="shop", values=frozenset({"1"})),))


def told(seen: KnowledgeSnapshot, table_id: str, name: str):
    return next(c for c in seen.table(table_id).columns if c.name == name)


def test_a_column_a_rule_is_of_tells_what_it_keeps_alone():
    seen = visible(WHOLE, HILL)
    own = told(seen, "d.shop", "shop_id")
    assert own.values == ["1"] and set(own.value_labels) == {"1"}
    # Its description names the other store; its comment names none.
    assert own.description == "" and own.source_description == "the store's number"
    assert own.i18n["ko"].description == "" and seen.table("d.shop").description == ""
    assert told(seen, "d.sale", "shop_id").values == ["1"]
    # The knowledge itself, and a person's of all of it, are as they were.
    assert visible(WHOLE, EVERYTHING) is WHOLE and told(WHOLE, "d.shop", "manager").values


def test_any_other_column_of_their_tables_tells_no_sampled_value_nor_whose_rows():
    seen = visible(WHOLE, HILL)
    assert told(seen, "d.shop", "manager").values == []
    assert told(seen, "d.sale", "partner").values == []
    # What a code means is not whose it is; a code nobody says the meaning of is a value.
    stage = told(seen, "d.sale", "stage")
    assert stage.values == [] and set(stage.value_labels) == set("WL")
    assert set(stage.value_dynamics) == {"W"}
    # The names of a restricted table's own rows are its rows': by its key (a daily copy's
    # beside the day), by a column referring to it, and by the dictionary read from it.
    assert told(seen, "d.clerk", "clerk_id").value_labels == {}
    assert told(seen, "d.sale", "clerk_id").value_labels == {}
    assert seen.code_domains[0].values == {}
    [city] = told(seen, "d.sale", "note").json_fields
    assert city.values == [] and city.values_complete is None and city.path == ["city"]
    # A table no rule reaches is read whole, and told whole.
    assert told(seen, "d.product", "name").values == ["Kettle", "Lamp"]
    said = str(catalog(seen))
    for kept_from_them in ("Harbour", "Lee", "Acme", "Bob", "X9", "Busan"):
        assert kept_from_them not in said, kept_from_them
    assert "Hill" in said and "Kettle" in said and "Bob" in str(catalog(WHOLE))


def test_a_set_of_codes_is_the_person_s_part_of_it():
    seen = visible(WHOLE, HILL)
    assert {s.id: (s.codes, s.columns) for s in seen.code_sets} == {
        "flagships": (["1"], ["d.sale.shop_id"]),
        "kitchen": (["P1"], ["d.sale.product_id"]),
    }
    # One of a table kept from a person whole is none of theirs either.
    some = DataScope(tables=frozenset({"d.sale", "d.product"}))
    assert [s.id for s in visible(WHOLE, some).code_sets] == ["kitchen"]


def test_a_term_naming_the_others_is_none_of_theirs_nor_one_made_of_it():
    seen = {t.term: t for t in visible(WHOLE, HILL).terms}
    assert set(seen) == {"hill sales", "own stores", "won deals", "ours"}
    assert seen["own stores"].refers[0].values == ["1"]
    # A default is the project's for everyone: a figure without it would be another.
    assert seen["ours"].refers[0].values == ["2"]


def test_a_named_thing_of_a_ruled_concept_is_theirs_by_a_name_of_what_they_keep():
    assert [i.name for i in visible(WHOLE, HILL).individuals] == ["Hill", "Spring sale"]


def test_a_business_meaning_is_theirs_by_an_item_they_see():
    [linked] = visible(WHOLE, HILL).meanings
    assert linked.id == "m1" and linked.broader is None
    assert visible(WHOLE, DataScope(tables=frozenset({"d.product"}))).meanings == []


def test_a_rule_names_its_column_in_any_case():
    """The SQL reads it in any case; what the knowledge holds of it is found by its name."""
    rule = RowScope(table="d.sale", column="SHOP_ID", values=frozenset({"1"}))
    assert told(visible(WHOLE, DataScope(rows=(rule,))), "d.sale", "shop_id").values == ["1"]


def _metric(name: str, *filters: tuple[str, str, str | list[str]], **more: Any) -> MetricKnowledge:
    said = {"label": name.replace("_", " "), "aggregation": "count"} | more
    held = [Filter(column=c, op=op, value=v) for c, op, v in filters]
    return MetricKnowledge(
        id=f"d.sale.{name}", name=name, table="d.sale", target_column=None, time_column=None,
        filters=held, **said,
    )  # fmt: skip


def _with_metrics(*metrics: MetricKnowledge, **more: Any) -> KnowledgeSnapshot:
    return WHOLE.model_copy(update={"metrics": list(metrics), **more})


def test_a_metric_of_the_others_is_none_of_theirs_nor_one_over_it():
    of_2 = ("shop_id", "=", "2")
    kept = [
        _metric("sales", synonyms=["sold"]),
        _metric("own", ("shop_id", "=", "1"), synonyms=["sold"]),
        _metric("own_part", divide_by="d.sale.own"),
        _metric("won", ("stage", "=", "W")),
        _metric("returned", ("note", "is not null", "")),
    ]
    left = [
        _metric("special", of_2, synonyms=["sold"]),
        _metric("rest", ("shop_id", "not in", ["2"])),
        _metric("bobs", ("clerk_id", "=", "C2")),
        _metric("part", divide_by="d.sale.special"),
        _metric("part_of_part", divide_by="d.sale.part"),
    ]
    # What it is called is no reason: it counts the rows they read.
    kept += [
        _metric("harbour_sales"),
        _metric("quayside", label="Sales of the Harbour store"),
        _metric("seaside", synonyms=["HARBOUR takings"]),
    ]
    collide = [
        NameCollision(word="part", metrics=["d.sale.part", "d.sale.own_part"]),
        NameCollision(word="sold", metrics=["d.sale.sales", "d.sale.own", "d.sale.special"]),
    ]
    seen = visible(_with_metrics(*kept, *left, name_collisions=collide), HILL)
    assert [m.name for m in seen.metrics] == [m.name for m in kept]
    assert [(c.word, c.metrics) for c in seen.name_collisions] == [
        ("sold", ["d.sale.sales", "d.sale.own"])
    ]
    # A person of every row has them all.
    assert len(visible(_with_metrics(*kept, *left), DataScope(denied_columns=frozenset(
        {"d.product.name"})
    )).metrics) == len(kept) + len(left)  # fmt: skip


def test_a_metric_s_words_and_what_waits_on_it_name_none_of_the_others():
    told_of = "Sales, the Harbour store closing in March"
    hidden = MetricComputation(
        aggregation="count", target_column=None, time_column=None,
        filters=[Filter(column="shop_id", op="=", value="2")],
    )  # fmt: skip
    plain = hidden.model_copy(update={"filters": []})
    metric = _metric(
        "sales",
        description=told_of,
        i18n={"ko": TextForm(label="매출", description="Harbour 폐점", origin="edited", basis="b")},
        proposed=_metric("sales", ("shop_id", "=", "2")), proposed_by="run-2",
        declined=[hidden, plain],
        unknowns=["Is the Harbour store counted?", "Are returns counted?"],
        unknown_forms={
            "Is the Harbour store counted?": {"ko": form("Harbour?")},
            "Are returns counted?": {"ko": form("반품?")},
        },
        problems=["no row of Harbour", "slow"],
    )  # fmt: skip
    [seen] = visible(_with_metrics(metric), HILL).metrics
    assert (seen.label, seen.description, seen.i18n["ko"].label) == ("sales", "", "매출")
    assert seen.i18n["ko"].description == "" and seen.proposed is None and not seen.proposed_by
    assert seen.declined == [plain] and seen.problems == ["slow"]
    assert seen.unknowns == ["Are returns counted?"] == list(seen.unknown_forms)
    # What is proposed of the person's own rows waits as it did.
    own = metric.model_copy(update={"proposed": _metric("sales", ("shop_id", "=", "1"))})
    [seen] = visible(_with_metrics(own), HILL).metrics
    assert seen.proposed is not None and seen.proposed_by == "run-2"


def test_no_item_s_words_name_the_others_wherever_they_are_kept():
    """The name in each text of each item: what is left of it is what an item is called."""
    says = "The Harbour store closes in March"
    words = {"synonyms": ["Harbour", "Hill"], "description": says}
    forms = {"ko": TextForm(label="가게", **words, origin="generated", basis="b")}
    texts = {**words, "i18n": forms}
    bare = {"description": says, "i18n": {"ko": form(says)}}
    [shop_concept] = WHOLE.concepts

    def table_with(table_id: str, name: str = "", **more: Any) -> list:
        return [
            t.model_copy(
                update=more
                if not name
                else {
                    "columns": [
                        c.model_copy(update=more) if c.name == name else c for c in t.columns
                    ]
                }
            )
            if t.id == table_id
            else t
            for t in WHOLE.tables
        ]

    named = {
        "a ruled column": {"tables": table_with("d.sale", "shop_id", **texts)},
        "another column": {"tables": table_with("d.sale", "stage", **bare)},
        "its comment": {"tables": table_with("d.sale", "stage", source_description=says)},
        "a table of all": {"tables": table_with("d.product", description=says, grain=says)},
        "its column": {"tables": table_with("d.product", "name", **bare)},
        "a concept": {"concepts": [shop_concept.model_copy(update=texts)]},
        "a relation": {"relation_types": [
            RelationType(name="near", label="near", description=says, domain="shop", range="")]},
        "a thing": {"individuals": [
            Individual(name="Spring sale", **bare)]},
        "a term's word": {"terms": [term("HARBOUR"), term("quay", i18n={"en": TextForm(
            label="Harbour", origin="generated", basis="b")})]},
        "a term's synonym": {"terms": [term("stock", meaning="rest", synonyms=["Harbour"])]},
    }  # fmt: skip
    for what, more in named.items():
        whole = WHOLE.model_copy(update={"individuals": [], "terms": [], "metrics": [], **more})
        assert "Harbour" in whole.model_dump_json(exclude={"terms": {"__all__": {"source"}}})
        seen = visible(whole, HILL)
        assert "harbour" not in seen.model_dump_json().lower(), what
        assert "harbour" not in str(catalog(seen)).lower(), what
    # The other words of it stay, and what does not name one is as it was.
    concept = visible(WHOLE.model_copy(update=named["a concept"]), HILL).concepts[0]
    assert (concept.label, concept.synonyms) == ("Store", ["Hill"])
    [thing] = visible(WHOLE.model_copy(update=named["a thing"]), HILL).individuals
    assert (thing.name, thing.description) == ("Spring sale", "")
    [left] = visible(WHOLE.model_copy(update=named["a term's synonym"]), HILL).terms
    assert (left.term, left.synonyms) == ("stock", [])


def _of_rows(whole: KnowledgeSnapshot, *places: str) -> KnowledgeSnapshot:
    """The knowledge with the concept the tests' definitions are of: its key in the columns
    given, its rows those of the first one's table."""
    [home, *others] = [p.rsplit(".", 1) for p in places]
    bound = [ConceptBinding(table=home[0], columns=[home[1]], identity=True)]
    bound += [ConceptBinding(table=t, columns=[c]) for t, c in others]
    return whole.model_copy(
        update={"concepts": [Concept(name="shop", label="Store", bindings=bound)]}
    )


def test_a_column_referring_to_a_ruled_one_holds_what_that_keeps():
    """A rule of the stores' table by its key: a sale's store is told by the same values."""
    rule = RowScope(table="d.shop", column="shop_id", values=frozenset({"1"}))
    whole = _with_metrics(
        _metric("hill_sales", ("shop_id", "=", "1")), _metric("others", ("shop_id", "=", "2"))
    )
    seen = visible(whole, DataScope(rows=(rule,)))
    assert [m.name for m in seen.metrics] == ["hill_sales"]
    assert told(seen, "d.sale", "shop_id").values == ["1"]
    assert {t.term for t in seen.terms} >= {"hill sales"}
    assert not {t.term for t in seen.terms} & {"harbour sales", "all but harbour", "seaside"}
    # Which clerks are of the store is not said by their number.
    assert told(seen, "d.sale", "clerk_id").value_labels == {}


def test_names_kept_in_a_column_of_their_own_are_all_told_as_another_s():
    """Which store "Hill" is, the knowledge does not say: what names either is not shown, the
    person's own with it; what names none is."""
    bare = [column("shop_id", "string", "identifier", values=["1", "2"]),
            column("shop_name", "string", "attribute", values=["Hill", "Harbour"])]  # fmt: skip
    shops = table("d.shop", bare, role="dimension", names={"shop_id": "shop_name"})
    keys = [column(name, "string", "identifier") for name in ("sale_id", "shop_id")]
    sale = table("d.sale", keys)
    whole = snapshot([shops, sale], [join("d.sale", "d.shop", ("shop_id", "shop_id"))])
    whole = _of_rows(whole, "d.shop.shop_id", "d.sale.shop_id")
    held = [
        _definition("closing discount", "The Harbour store's closing discount, 5,000 won each"),
        _definition("own discount", "The Hill store's opening discount"),
        _definition("sales", "The number of sales"),
        _definition("returns", "Sales brought back within 14 days"),
        _definition("per store", structure={"table": "d.sale", "column": "shop_id"}),
    ]
    for place in ("d.shop", "d.sale"):
        rule = RowScope(table=place, column="shop_id", values=frozenset({"1"}))
        _, kept = scoped(visible(whole, DataScope(rows=(rule,))), held)
        assert [d.word for d in kept] == ["sales", "returns", "per store"], place
    # Said beside the key itself, each name is of a value: the person's own is theirs.
    labels = {"1": ValueLabel(meaning="Hill"), "2": ValueLabel(meaning="Harbour")}
    keyed = table("d.shop", [column("shop_id", "string", "identifier", value_labels=labels)],
                  role="dimension")  # fmt: skip
    listed = whole.model_copy(update={"tables": [keyed, sale]})
    for place in ("d.shop", "d.sale"):
        rule = RowScope(table=place, column="shop_id", values=frozenset({"1"}))
        _, kept = scoped(visible(listed, DataScope(rows=(rule,))), held)
        assert [d.word for d in held if d not in kept] == ["closing discount"], place
    # Or in a document.
    names = _definition("names", structure={"code_labels": [_label("d.shop.shop_id", "1", "Hill")]})
    rule = RowScope(table="d.shop", column="shop_id", values=frozenset({"1"}))
    _, kept = scoped(visible(whole, DataScope(rows=(rule,))), [names, *held])
    assert "own discount" in {d.word for d in kept}
    assert "closing discount" not in {d.word for d in kept}


def _definition(word: str, meaning: str = "", **more: Any) -> DocumentDefinition:
    """A document's definition of the shops, read by no table unless its structure says one."""
    structure = {"mapped": True, **more.pop("structure", {})}
    more = {"concepts": ["shop"]} | more
    return DocumentDefinition(
        word=word, meaning=meaning or word, document_id="plan", document_name="plan.md",
        candidate_id=word, citations=["document:plan#analysis-1/segment-0"], usable=True,
        structure=structure, **more,
    )  # fmt: skip


def _label(place: str, value: str, said: str, *aliases: str) -> dict[str, Any]:
    table_id, name = place.rsplit(".", 1)
    return {
        "table": table_id, "column": name, "value": value, "label": said, "aliases": [*aliases],
    }  # fmt: skip


def _is(place: str, value: str | list[str], op: str = "=") -> dict[str, Any]:
    table_id, name = place.rsplit(".", 1)
    return {"table": table_id, "column": name, "op": op, "value": value}


CLOSING = _definition(
    "store names",
    structure={
        "code_labels": [
            _label("d.shop.shop_id", "1", "Hill", "Upper"),
            _label("d.shop.shop_id", "2", "Harbour, closing in March", "Quay"),
        ]
    },
)


def _read_with(*held: DocumentDefinition, scope: DataScope = HILL) -> set[str]:
    return {d.word for d in scoped(visible(WHOLE, scope), [CLOSING, *held])[1]}


def test_a_document_s_definition_naming_the_others_is_not_read_with():
    of_stage = {"code_labels": [_label("d.sale.stage", "W", "won")]}
    either = _is("d.sale.shop_id", ["1", "2"], "in")
    related = {"related_rows": [{"table": "d.sale", "conditions": [either]}]}
    kept = [
        _definition("won", structure={"conditions": [_is("d.sale.stage", "W")]}),
        _definition("hill's", structure={"conditions": [_is("d.sale.shop_id", "1")]}),
        _definition("stage names", structure=of_stage),
        _definition("per store", structure={"table": "d.sale", "column": "shop_id"}),
        _definition("upper hill", "Sales of the Hill store, also called Upper"),
    ]
    left = [
        _definition("harbour's", structure={"conditions": [_is("d.sale.shop_id", "2")]}),
        _definition("not harbour's", structure={"conditions": [_is("d.sale.shop_id", "2", "!=")]}),
        _definition("both", structure=related),
        _definition("clerks", structure={"code_labels": [_label("d.clerk.clerk_id", "C1", "Ann")]}),
        # By no condition: in its words, by the name a document gives it.
        _definition("closing stock", "What is left in the Quay store"),
        _definition("closing stock 2", "Stock", i18n={"ko": form("QUAY 재고")}),
        _definition("closing stock 3", "Stock", quotes=["the harbour, closing in march"]),
    ]
    assert _read_with(*kept, *left) == {d.word for d in kept}
    # Kept to some tables and to no rows, or to nothing: as they were.
    tables = DataScope(tables=frozenset(t.id for t in WHOLE.tables))
    assert _read_with(*kept, *left, scope=tables) == {d.word for d in [CLOSING, *kept, *left]}


def _in_words(word: str, meaning: str, left: str = "", **read: Any) -> DocumentDefinition:
    """One held in its document's words: what a reading made of it (`read`) is not all of it."""
    part = {"mapped": False, "table": "d.sale", "aggregation": "count", **read}
    part["left_out"] = [{"words": left or meaning, "what": "condition"}]
    words = {"structure": None, "usable": False, "read_as_words": True, "partial": part}
    named = [("d.sale", "stage")] if "stage" in meaning else []
    return _definition(word, meaning).model_copy(update=words | {"named": named})


# A definition said by a day no column marks, and what the document says of such a day: read
# whole to a stage of some store's sales, it is given in its words (figures_named.built_on).
BUSY = [
    (
        ("busy day", "A busy day is one the manager marks.", "the manager marks"),
        ("pier sales", "Sales of a busy day at stage W, where the pier is being rebuilt."),
    ),
    (
        ("바쁜 날", "바쁜 날은 지점장이 표시한 날이다.", "지점장이 표시한"),
        ("부두 매출", "바쁜 날의 매출 가운데 부두를 다시 짓는 곳의 stage W 건이다."),
    ),
    (
        ("繁忙日", "繁忙日とは、店長が印を付けた日をいう。", "店長が印を付けた"),
        ("桟橋売上", "繁忙日の売上のうち、桟橋を建て替えている所の stage W の件である。"),
    ),
]


@pytest.mark.parametrize(("day", "sales"), BUSY)
def test_what_a_definition_was_read_to_decides_whose_it_is_where_its_words_alone_are_given(
    day, sales
):
    """2026-12-25: a definition of the other store's rows, or by a column kept from a person,
    was none of theirs until a question was given its words in place of its structure."""
    won = _is("d.sale.stage", "W")
    whole = {"table": "d.sale", "aggregation": "count"}
    busy, (word, meaning) = _in_words(*day), sales

    def told(scope: DataScope, *conditions: dict[str, Any], **more: Any) -> list[bool]:
        """Whether they are given it: turned to its words by the other as it is asked, and
        held in them from its registration."""
        read = {"conditions": [won, *conditions], **more}
        asked = _definition(word, meaning, structure=whole | read)
        found = [
            scoped(visible(WHOLE, scope), [busy, d])[1]
            for d in (asked, _in_words(word, meaning, day[0], **read))
        ]
        for d in (d for each in found for d in each):
            assert d.word == word and d.structure is None and d.partial is None
        return [bool(each) for each in found]

    no_partner = DataScope(denied_columns=frozenset({"d.sale.partner"}))
    no_clerk = DataScope(tables=frozenset({"d.sale", "d.shop"}))
    assert told(HILL, _is("d.sale.shop_id", "2")) == [False, False]
    assert told(HILL, _is("d.sale.shop_id", ["1", "2"], "in")) == [False, False]
    assert told(no_partner, _is("d.sale.partner", "Hanbit")) == [False, False]
    clerks = [{"table": "d.clerk", "conditions": [_is("d.clerk.clerk_id", "C1")]}]
    assert told(no_clerk, related_rows=clerks) == [False, False]
    # What is theirs is told them, in its words.
    assert told(HILL, _is("d.sale.shop_id", "1")) == [True, True]
    assert told(no_partner) == told(no_clerk) == told(HILL) == [True, True]


def test_words_read_in_part_are_still_asked_whose_name_they_say():
    """What is read of some of its words says nothing of the rest: a table it names is not
    what it counts, as a structure's is."""
    ours = _in_words("own stock", "What is left at stage W in the Hill store")
    theirs = _in_words("closing stock", "What is left at stage W in the Quay store")
    assert _read_with(ours, theirs) == {"own stock"}
    # A name is another's by whatever list of the document gives it, one read in part too.
    labels = [_label("d.shop.shop_id", "2", "Pier Nine")]
    names = _in_words("piers", "What we call each store", code_labels=labels)
    said = _in_words("pier stock", "What is left at stage W on Pier Nine")
    assert _read_with(said) == {"pier stock"}
    assert _read_with(names, said) == set()


# What stands beside a definition read whole to the person's own rows: said of any store, of
# another's, of their own.
BESIDE = [
    ("open deal", "most of them close within a week", "most of them are of the Quay store", "Hill"),
    ("열린 거래", "대부분 한 주 안에 닫힌다", "대부분 Quay 매장의 것이다", "Hill 매장"),
    ("未決取引", "多くは一週間で終わる", "多くは Quay 店のものである", "Hill 店"),
]


def _computed(
    word: str, said: str, held: dict[str, Any], left_out: Sequence[str] = ()
) -> DocumentDefinition:
    read = ReadCalculation(held=held, left_out=[*left_out])
    words = {"structure": None, "read_as_words": True, "calculation": read}
    words["named"] = [("d.sale", "stage")]
    return _definition(word, f"{word}: {said}").model_copy(update=words)


@pytest.mark.parametrize(("word", "any_store", "another_s", "own"), BESIDE)
def test_the_words_beside_what_a_definition_was_read_to_are_asked_whose_name_they_say(
    word, any_store, another_s, own
):
    """2026-12-25: a structure keeps beside it the words that are no part of it, and they
    reached a person of another store with it."""
    won = {"table": "d.sale", "conditions": [_is("d.sale.stage", "W")]}

    def beside(said: str, **more: Any) -> DocumentDefinition:
        left = [{"words": said, "what": "remark"}]
        read = {"aggregation": "count", **won, "left_out": left}
        return _definition(word, f"{word}: {said}", structure=read, **more)

    def computed(said: str) -> DocumentDefinition:
        held = {"kind": "measures", "table": "d.sale", "measures": [won | {"aggregation": "count"}]}
        return _computed(word, said, held, [said])

    for made in (beside, computed):
        assert _read_with(made(any_store)) == {word}
        assert _read_with(made(f"{any_store}, {own}")) == {word}
        assert _read_with(made(another_s)) == set()
        assert _read_with(made(another_s), scope=EVERYTHING) >= {word}
    # Of no thing whose rows the rules keep, a name in it is an ordinary word.
    assert _read_with(beside(another_s, concepts=["season"])) == {word}


@pytest.mark.parametrize(("word", "any_store", "another_s", "own"), BESIDE)
def test_one_whose_rows_or_classes_alone_are_computed_is_asked_by_all_its_words(
    word, any_store, another_s, own
):
    won, quays = _is("d.sale.stage", "W"), _is("d.sale.shop_id", "2")

    def rows(said: str, condition: dict[str, Any]) -> DocumentDefinition:
        held = {"kind": "condition", "table": "d.sale", "condition": condition}
        return _computed(word, said, held)

    def classes(said: str, condition: dict[str, Any]) -> DocumentDefinition:
        labels = {"branches": [{"when": condition, "label": "A"}], "otherwise": "B"}
        return _computed(word, said, {"kind": "classes", "table": "d.sale", "labels": labels})

    for made in (rows, classes):
        assert _read_with(made(any_store, won)) == {word}
        assert _read_with(made(f"{any_store}, {own}", won)) == {word}
        # Nothing of what it says of the rows was left out with it, and it says whose they are.
        assert _read_with(made(another_s, won)) == set()
        assert _read_with(made(another_s, won), scope=EVERYTHING) >= {word}
        # Nor is one theirs that another store's rows are counted by.
        assert _read_with(made(any_store, quays)) == set()


def test_a_term_adopted_from_a_definition_naming_the_others_leaves_their_view():
    taken = [
        term(word, document_definition=_definition(word, meaning).model_dump(mode="json"))
        for word, meaning in (("quay stock", "Stock of the Quay store"), ("stock", "What is left"))
    ]
    whole = WHOLE.model_copy(update={"terms": taken})
    granted = replace(HILL, documents=frozenset({"document:plan"}))
    view, _ = scoped(visible(whole, granted), [CLOSING])
    assert [t.term for t in view.terms] == ["stock"]
    # Not granted the document it was adopted from: neither is theirs.
    assert scoped(visible(whole, HILL), [CLOSING])[0].terms == []


def test_no_name_a_document_gives_another_store_is_shown_beside_a_code():
    bare = WHOLE.model_copy(
        update={
            "tables": [
                t.model_copy(
                    update={
                        "columns": [
                            c.model_copy(update={"value_labels": {}, "description": ""})
                            for c in t.columns
                        ]
                    }
                )
                for t in WHOLE.tables
            ]
        }
    )
    for scope, expected in ((EVERYTHING, {"1", "2"}), (HILL, set())):
        view = visible(bare, scope)
        view._document_definitions = (
            [CLOSING] if scope == EVERYTHING else scoped(view, [CLOSING])[1]
        )
        assert set(told(with_document_labels(view), "d.shop", "shop_id").value_labels) == expected


def test_a_short_code_is_named_as_it_is_written_and_a_name_in_any_letters():
    """In small letters a country's code is a word of any sentence ("in", "is", "no")."""
    codes = ["KR", "JP", "IN", "IS", "NO"]
    called = {"JP": ValueLabel(meaning="Japan"), "IN": ValueLabel(meaning="IN", display="IN")}
    of_order = "Where the order is placed in, as an ISO code"
    order = table(
        "d.order",
        [
            column("order_id", "string", "identifier"),
            column("country", "string", "code", values=codes, value_labels=called,
                   description=of_order, source_description="IN orders only since March"),
        ],
        description="One row an order that is placed in the shop",
    )  # fmt: skip
    scope = DataScope(rows=(RowScope(table="d.order", column="country", values=frozenset({"KR"})),))
    seen = visible(_of_rows(snapshot([order], []), "d.order.order_id"), scope)
    country = told(seen, "d.order", "country")
    assert country.description == of_order and country.source_description == ""
    assert seen.table("d.order").description == "One row an order that is placed in the shop"
    kept = [
        _definition("net sales", "The amount of orders that is paid in full, no return counted"),
        _definition("kr sales", "Sales in KR"),
    ]
    left = [
        _definition("one market", "Sales of IN, the market of the south"),
        _definition("japan's", "Sales in JAPAN"),
        _definition("japanese", "Sales the Japan office books"),
    ]
    assert {d.word for d in scoped(seen, [*kept, *left])[1]} == {d.word for d in kept}


def test_a_longer_value_of_no_label_is_named_in_any_letters_as_a_word():
    """Stored in small letters and called nothing else, it is written as a name is."""
    cities = column("city", "string", "code", values=["seoul", "busan", "North", "IN"])
    shops = table("d.shop", [column("shop_id", "string", "identifier"), cities])
    rule = RowScope(table="d.shop", column="city", values=frozenset({"seoul"}))
    whole = _of_rows(snapshot([shops], []), "d.shop.shop_id")
    seen = visible(whole, DataScope(rows=(rule,)))
    kept = [
        _definition("coast", "Shops of the northern coast"),
        _definition("own", "Seoul opens in March"),
    ]
    left = [
        _definition("closing", "Busan closes in March"),
        _definition("north's", "Sales of the north"),
        _definition("in's", "Sales of IN"),
    ]
    assert {d.word for d in scoped(seen, [*kept, *left])[1]} == {d.word for d in kept}


def test_a_thousand_names_are_looked_for_at_one_pass_of_each_definition():
    """998 names over 4,000 definitions took 8.8 s of every question, read one by one."""
    labels = {f"S{i:03d}": ValueLabel(meaning=f"제{i}호 매장") for i in range(1, 501)}
    shops = table(
        "d.shop", [column("shop_id", "string", "identifier", value_labels=labels)]
    )  # fmt: skip
    rule = RowScope(table="d.shop", column="shop_id", values=frozenset({"S001"}))
    whole = _of_rows(snapshot([shops], []), "d.shop.shop_id")
    seen = visible(whole, DataScope(rows=(rule,)))
    said = "번 구역에 두는 재고의 수로, 제품은 매장 안에서 옮긴 것을 다시 세지 않는다."
    held = [_definition(f"용어 {i} 재고", f"{i}{said}") for i in range(4000)]
    held.append(_definition("폐점 재고", "제 77호 매장에 남은 재고"))
    begun = time.process_time()
    found = {d.word for d in scoped(seen, held)[1]}
    assert time.process_time() - begun < 3
    assert {d.word for d in held} - found == {"폐점 재고"}


FIRST = DataScope(rows=(RowScope(table="d.dept", column="dept_id", values=frozenset({"1"})),))


def _departments(*labels: str, sale: dict[str, Any] | None = None, **more: Any) -> Any:
    """Sales by department, no. 1 the person's, the names of all given."""
    numbers = {str(i): ValueLabel(meaning=x) for i, x in enumerate(labels, 1)}
    key = {"values": [*numbers], "value_labels": numbers}
    depts = table(
        "d.dept",
        [column("dept_id", "string", "identifier", **key)],
        role="dimension",
        key_columns=["dept_id"],
    )
    sold = [column(x, "string", "identifier") for x in ("sale_id", "dept_id")]
    sales = table("d.sale", [*sold, column("day", "date", "time")], **(sale or {}))
    whole = snapshot([depts, sales], [join("d.sale", "d.dept", ("dept_id", "dept_id"))])
    return _of_rows(whole, "d.dept.dept_id", "d.sale.dept_id").model_copy(update=more)


def _shown(whole: KnowledgeSnapshot, *held: DocumentDefinition) -> dict[str, Any]:
    view, read = scoped(visible(whole, FIRST), held)
    return {
        "metrics": {m.label: m.description for m in view.metrics},
        "terms": {t.term: t.meaning for t in view.terms},
        "definitions": [d.word for d in read],
        "table": next(t for t in view.tables if t.id == "d.sale").description,
    }


@pytest.mark.parametrize(
    ("departments", "metrics", "terms", "definition", "table_of", "closing"),
    [
        (
            ("인사", "영업", "생산"),
            {"영업이익": "영업이익은 매출에서 비용을 뺀 금액이다", "생산량": "만든 제품의 수"},
            {"영업일": "주말과 공휴일을 뺀 날"},
            ("영업이익률", "영업이익을 매출로 나눈 비율", ["영업이익률은 영업이익 / 매출이다"]),
            "영업일마다 한 행",
            "영업 부서는 3월에 없어진다",
        ),
        (
            ("East", "West", "Sales"),
            {"Lowest price": "The lowest price of the day", "Net sales": "Net sales of the day"},
            {"Northwestern route": "A way across"},
            ("Lowest price held", "The lowest price kept a week", ["Lowest price / days"]),
            "One row per lowest price",
            "West closes in March",
        ),
    ],
)
def test_an_ordinary_word_a_department_goes_by_hides_no_longer_name_that_holds_it(
    departments, metrics, terms, definition, table_of, closing
):
    """ "영업" (a department) is in "영업이익" (an amount) as a part of another word, "West" in
    "Lowest" as nothing: of what is said of the departments, only what says it is kept."""
    word, meaning, quotes = definition
    whole = _departments(
        *departments,
        sale={"description": table_of},
        metrics=[
            _metric(f"m{i}", label=label, description=said)
            for i, (label, said) in enumerate(metrics.items())
        ],
        terms=[term(w, meaning=said) for w, said in terms.items()],
    )
    ratio = _definition(word, meaning, quotes=quotes)
    assert _shown(whole, ratio) == {
        "metrics": metrics, "terms": terms, "definitions": [word], "table": table_of,
    }  # fmt: skip
    # What says it, beside a longer name too, is none of theirs, wherever it is said.
    for said in (closing, f"{next(iter(metrics))}. {closing}"):
        whole = _departments(
            *departments,
            sale={"description": said},
            metrics=[_metric("m0", label=next(iter(metrics)), description=said)],
            terms=[term(next(iter(terms)), meaning=said)],
        )
        assert _shown(whole, _definition(word, said)) == {
            "metrics": {next(iter(metrics)): ""}, "terms": {next(iter(terms)): said},
            "definitions": [], "table": "",
        }  # fmt: skip


def test_the_person_s_own_name_holding_another_s_is_their_own():
    """One's own 제주공항점, beside another's 제주."""
    whole = _departments(
        "제주공항점",
        "제주",
        metrics=[_metric("stock", ("dept_id", "=", "1"), label="제주공항점 재고")],
        terms=[term("제주공항점 할인", meaning="제주공항점의 할인"), term("제주")],
    )
    held = [_definition("제주공항점 마감"), _definition("마감", "제주는 3월에 닫는다")]
    assert _shown(whole, *held) == {
        "metrics": {"제주공항점 재고": ""}, "terms": {"제주공항점 할인": "제주공항점의 할인"},
        "definitions": ["제주공항점 마감"], "table": "",
    }  # fmt: skip


def test_what_a_term_points_at_decides_not_the_words_it_is_said_in():
    says = "영업 부서도 세는 수"
    of_mine = DefinitionStructure(
        table="d.sale",
        conditions=[DefinitionCondition(table="d.sale", column="dept_id", op="=", value="1")],
    )
    mine = TermRef(table="d.dept", column="dept_id", values=["1"])
    both = TermRef(table="d.dept", column="dept_id", values=["1", "2"])
    kept = [
        term("우리 매출", meaning=says, structure=of_mine, i18n={"en": form("영업 too")}),
        term("우리 부서", mine, meaning=says),
        term("매출표", TermRef(table="d.sale"), meaning=says),
        term("영업", mine, meaning="우리 것"),
        # Of its words alone, as an ordinary word is said in any: the project's own.
        term("성수기", meaning="영업이 가장 바쁜 달"),
    ]
    left = [
        # Of a part of what it was, its words of the rest; pointing at nothing, another's name.
        term("두 부서", both, meaning=says),
        term("영업", meaning="물건을 파는 부서"),
        term("옆 부서", structure=DefinitionStructure(table="d.sale", relations=[
            DefinitionRelation(relation="beside", target_kind="individual", target="영업")])),
    ]  # fmt: skip
    whole = _departments("인사", "영업", terms=kept)
    assert visible(whole, FIRST).terms == kept
    assert not visible(_departments("인사", "영업", terms=left), FIRST).terms
    # Its words of no other: told of the person's own part.
    [own] = visible(_departments("인사", "영업", terms=[term("두 부서", both)]), FIRST).terms
    assert own.refers == [mine]


def test_what_a_definition_counts_decides_not_the_words_it_is_said_in():
    """A department's name is a word of any sentence: of a definition read onto the tables, or
    of no department, it says nothing of the rows of one."""
    whole = _departments("HR", "Sales", "Quality", metrics=[_metric("made", label="Output")])
    said = "Sales minus the cost of goods, once the quality check is passed"
    counted = {"structure": {"table": "d.sale", "aggregation": "count"}}
    held = [
        _definition("Gross margin", said, **counted),
        _definition("Sales", "All that was sold", **counted),
        # Read by nothing, of nothing whose rows the rules keep.
        _definition("Peak season", "The months when sales are highest", concepts=["season"]),
        _definition("Repeat rate", said, concepts=[]),
        # A figure of its name is a figure.
        _definition("Quality", "Units passing, over units made", concepts=[], kind="metric"),
    ]
    assert _shown(whole, *held)["definitions"] == [d.word for d in held]
    others = [
        _definition("Closing", "The Sales department closes in March"),
        _definition("Sales team", "Who sells"),
        _definition("Sales", "Who sells", concepts=[]),
        _definition("Selling", "Who sells", concepts=[], i18n={"en": TextForm(
            label="Sales", origin="generated", basis="b")}),
        _definition("of 2", "Sold", structure={
            "table": "d.sale", "conditions": [_is("d.sale.dept_id", "2")]}, concepts=[]),
    ]  # fmt: skip
    assert _shown(whole, *others)["definitions"] == []
    # A word something the person sees is called by is that thing's: a condition alone is not.
    called = whole.model_copy(update={"metrics": [_metric("sold", label="Sales")]})
    assert _shown(called, *others)["definitions"] == [d.word for d in others[:-1]]


def test_a_rule_of_what_a_thing_has_is_of_that_thing():
    """A rule of the stores' city keeps stores: what a document says of one is of theirs."""
    cities = column("city", "string", "code", values=["Seoul", "Busan"])
    shops = table("d.shop", [column("shop_id", "string", "identifier"), cities])
    sale = table("d.sale", [column(x, "string", "identifier") for x in ("sale_id", "shop_id")])
    whole = snapshot([shops, sale], [join("d.sale", "d.shop", ("shop_id", "shop_id"))])
    whole = _of_rows(whole, "d.shop.shop_id", "d.sale.shop_id")
    sales = ConceptBinding(table="d.sale", columns=["sale_id"], identity=True)
    whole.concepts.append(Concept(name="sale", label="Sale", bindings=[sales]))
    closing = _definition("closing", "The Busan store closes in March")
    of_sales = _definition("shipping", "Sales sent by way of Busan", concepts=["sale"])
    for place, value in (("d.shop.city", "Seoul"), ("d.sale.shop_id", "1")):
        table_id, name = place.rsplit(".", 1)
        rule = RowScope(table=table_id, column=name, values=frozenset({value}))
        view = visible(whole, DataScope(rows=(rule,)))
        assert view._row_view.names.of_rows == {"shop"}, place
        read = {d.word for d in scoped(view, [closing, of_sales])[1]}
        assert read == ({"shipping"} if name == "city" else {"closing", "shipping"}), place


def test_a_name_that_may_be_another_s_covers_no_sentence_of_theirs():
    """The other words of a column that holds their names may be those names; so may a term's
    that says one as a word of its own, and one of a term kept from the person as well."""
    closing = "제주점 할인은 3월에 끝난다"
    held = [_definition("행사", closing), _definition("행사 2", "제주점할인은 3월에 끝난다")]

    def read(**more: Any) -> list[str]:
        return _shown(_departments("강남점", "제주점", **more), *held)["definitions"]

    assert read() == []
    # Said by a metric's name, an amount, it is one: the longer name is what the text says.
    assert read(metrics=[_metric("off", label="제주점 할인")]) == ["행사", "행사 2"]
    assert read(terms=[term("제주점 할인", meaning="깎아 준 금액")]) == []
    assert read(terms=[term("제주점할인", meaning="깎아 준 금액")]) == ["행사", "행사 2"]
    of_2 = DefinitionCondition(table="d.sale", column="dept_id", op="=", value="2")
    made_of_another_s = [
        term("그 매출", structure=DefinitionStructure(table="d.sale", conditions=[of_2])),
        term("제주점할인", meaning="깎아 준 금액", structure=DefinitionStructure(uses=["그 매출"])),
    ]
    assert read(terms=made_of_another_s) == []
    # The other words of the rule's column, against those of one that holds no name.
    for name, expected in (("dept_id", []), ("day", ["행사 3"])):
        whole = _departments("강남점", "제주점")
        [depts, sales] = whole.tables
        columns = [
            c.model_copy(update={"synonyms": ["제주점"]}) if c.name == name else c
            for c in sales.columns
        ]
        whole.tables = [depts, sales.model_copy(update={"columns": columns})]
        assert _shown(whole, _definition("행사 3", "제주점은 3월"))["definitions"] == expected


def test_what_is_read_beside_a_kept_word_is_read_once_more_and_no_further():
    """영업월, said by 영업일, which is theirs; 영업연도, said by 영업월, not known in time."""
    words = {"영업일": "쉬지 않는 날", "영업월": "영업일의 달", "영업연도": "영업월의 해"}
    both = TermRef(table="d.dept", column="dept_id", values=["1", "2"])
    terms = [term(w, both, meaning=x) for w, x in words.items()]
    assert list(_shown(_departments("인사", "영업", terms=terms))["terms"]) == ["영업일", "영업월"]
    held = [_definition(w, x) for w, x in words.items()]
    assert _shown(_departments("인사", "영업"), *held)["definitions"] == ["영업일", "영업월"]


def test_three_thousand_names_beside_four_thousand_longer_ones_are_read_within_a_second():
    """Every definition says one of the others' names, within a longer one or by itself."""
    names = [f"구역{i:04d}" for i in range(3000)]
    held = [
        _definition(f"{names[i % 3000]}번대 {i}", f"{names[i % 3000]}번대에 두는 재고의 수 {i}")
        for i in range(1, 4000)
    ]
    held.append(_definition("폐점 재고", "구역0077 매장에 남은 재고"))
    terms = [term(f"{x}번대", meaning="두는 곳") for x in names[1:]]
    seen = visible(_departments(*names, terms=terms), FIRST)
    begun = time.process_time()
    found = {d.word for d in scoped(seen, held)[1]}
    assert time.process_time() - begun < 3
    assert {d.word for d in held} - found == {"폐점 재고"}
