"""The knowledge of a small shop in which each text a document's words can be in is in them
once, alone in its item, beside what the shop's own people say of it: what one person's view,
the routes and the prompts are read on (test_visible_fields, test_document_leaks).

What the document says holds MARK, where the field is free to say anything; a figure's
aggregation or what a term's rule points at is one of a few, told by its mark alone."""

from datetime import UTC, datetime
from typing import Any

from core.knowledge import wording
from core.knowledge.forms import basis
from core.knowledge.model import (
    ColumnKnowledge,
    Concept,
    ConceptRelation,
    DefinitionStructure,
    Individual,
    KnowledgeSnapshot,
    Meaning,
    MeaningDecision,
    MetricComputation,
    MetricKnowledge,
    RelationParameter,
    RelationType,
    TableKnowledge,
    TermKnowledge,
    TermRef,
    TextForm,
)

MARK = "zqx"
GUIDE = "document:guide"
NOW = datetime(2026, 12, 24, tzinfo=UTC)
SAID = ("label", "description", "synonyms")
# An item for each of what it says, in its own language and another.
EACH = (*SAID, *(f"i18n.en.{name}" for name in SAID))
CALCULATION = wording.CALCULATION
TABLES = frozenset(f"shop.{name}" for name in (*(f"t{i}" for i in range(12)), "sale", "store"))


def _says(item: str, field: str) -> dict[str, Any]:
    """What the shop says of an item, but for the one field that is the document's."""
    ours = {
        "label": f"Our {item}",
        "description": f"What {item} is to us",
        "synonyms": [f"house {item}"],
    }
    document = {
        "label": f"Zqx {item}",
        "description": f"zqx: {item} as the guide has it",
        "synonyms": [f"house {item}", f"zqx other {item}"],
    }
    base = {name: (document if field == name else ours)[name] for name in SAID}
    form = {name: (document if field == f"i18n.en.{name}" else ours)[name] for name in SAID}
    written_for = basis(base["label"], base["description"], base["synonyms"])
    return base | {"i18n": {"en": TextForm(**form, origin="edited", basis=written_for)}}


def _metric(name: str, field: str = "", **more: Any) -> MetricKnowledge:
    counted = {"aggregation": "count", "target_column": None, "time_column": None}
    said = _says(name, field) | counted | {"id": f"shop.sale.{name}", "table": "shop.sale"}
    return MetricKnowledge(name=name, **said | more)


# What a document may say a figure computes, each part beside an otherwise plain count.
COMPUTED: dict[str, dict[str, Any]] = {
    "aggregation": {"aggregation": "sum", "target_column": "amount"},
    "target_column": {"aggregation": "sum", "target_column": "amount"},
    "filters": {"filters": [{"column": "status", "op": "=", "value": "zqx-approved"}]},
    "time_column": {"time_column": "sold_at"},
    "divide_by": {"divide_by": "shop.sale.sales"},
}


def _metrics() -> list[MetricKnowledge]:
    made = [_metric("sales"), *(_metric(f"m_{n}", field) for n, field in enumerate(EACH))]
    made += [_metric(f"by_{part}", **more) for part, more in COMPUTED.items()]
    for n, field in enumerate(EACH):
        waits = _metric(f"waits_{n}", field)
        made.append(_metric(waits.name, proposed=waits, proposed_by="analysis"))
    for part, more in COMPUTED.items():
        waits = _metric(f"waits_{part}", **more)
        made.append(_metric(waits.name, proposed=waits, proposed_by="analysis"))
        declined = {"aggregation": "count", "target_column": None, "time_column": None} | more
        made.append(_metric(f"declined_{part}", declined=[MetricComputation(**declined)]))
    return made


def _terms() -> list[TermKnowledge]:
    flagged = [TermRef(table="shop.sale", column="status", values=["open"])]

    def term(name: str, field: str = "", **more: Any) -> TermKnowledge:
        said = _says(name, field)
        ours = {"meaning": said["description"], "synonyms": said["synonyms"], "i18n": said["i18n"]}
        return TermKnowledge(
            term=name,
            **{"refers": flagged} | ours | more,
            source="kim",
            added_by="kim",
            added_at=NOW,
        )

    spoken = ("description", "synonyms", *(f"i18n.en.{name}" for name in SAID))
    held = DefinitionStructure(table="shop.sale", unmapped=["zqx: of a site we run"])
    return [
        *(term(f"word {n}", field) for n, field in enumerate(spoken)),
        term(
            "word refers",
            refers=[TermRef(table="shop.sale", column="status", values=["zqx-held"])],
        ),
        term("word structure", structure=held),
        term("word default scope", refers=[TermRef(table="shop.sale")], default_scope=True),
        term("word default filter", default_filter=True),
    ]


def _meanings() -> tuple[list[Meaning], list[MetricKnowledge]]:
    ours: dict[str, Any] = {
        "labels": {"en": "All we sold"},
        "alt_labels": {"en": ["takings"]},
        "definition": "What our shops took",
        "scope_note": "Of every year",
        "services": ["shops"],
        "evidence": ["agreed in the March review"],
    }
    document: dict[str, Any] = {
        "labels": {"en": "Zqx spend"},
        "alt_labels": {"en": ["zqx outlay"]},
        "definition": "zqx: all we paid",
        "scope_note": "zqx: of the fiscal year",
        "services": ["zqx desks"],
        "evidence": ["agreed in the March review", "zqx: the guide says they are one"],
    }
    meanings, linked = [], []
    for n, field in enumerate(ours):
        said = {name: (document if name == field else ours)[name] for name in ours}
        id_ = f"meaning_{n:016x}"
        decided = MeaningDecision(decided_by="kim", decided_at=NOW, evidence=said.pop("evidence"))
        meanings.append(Meaning(id=id_, **said, decision=decided))
        linked.append(_metric(f"meant_{field}", meaning_id=id_))
    return meanings, linked


def worded_knowledge(document: str = GUIDE) -> tuple[KnowledgeSnapshot, wording.Words]:
    """The knowledge, and whose its texts are (EvidenceLedger.words) that are `document`'s."""

    def table(n: int) -> TableKnowledge:
        said = _says(f"table {n}", EACH[n] if n < len(EACH) else "")
        columns = [ColumnKnowledge(name="id", type="string", role="identifier", label="Number")]
        return TableKnowledge(
            id=f"shop.t{n}",
            database="shop",
            name=f"t{n}",
            source_id="s",
            columns=columns,
            key_columns=["id"],
            key_verified=True,
            role="dimension",
            **{name: text for name, text in said.items() if name != "synonyms"},
        )

    plain = [
        ColumnKnowledge(name=name, type=type_, role=role, label=f"Our {name}")
        for name, type_, role in (
            ("sale_id", "string", "identifier"),
            ("status", "string", "dimension"),
            ("amount", "double", "measure"),
            ("sold_at", "date", "time"),
        )
    ]
    # The column a relation is named by, and one whose relation has a name in another language.
    points = [
        ColumnKnowledge(name=name, type="string", role="identifier", label=label)
        for name, label in (("buyer_id", "Zqx approving buyer"), ("store_id", "Our store number"))
    ]
    columns = [
        ColumnKnowledge(name=f"c{n}", type="string", role="dimension", **_says(f"column {n}", f))
        for n, f in enumerate(EACH)
    ]
    sale = TableKnowledge(
        id="shop.sale",
        database="shop",
        name="sale",
        source_id="s",
        label="Our sales",
        columns=[*plain, *points, *columns],
        key_columns=["sale_id"],
        key_verified=True,
        role="dimension",
    )
    store = sale.model_copy(
        update={
            "id": "shop.store",
            "name": "store",
            "label": "Our stores",
            "columns": [
                ColumnKnowledge(name="store_id", type="string", role="identifier", label="Store")
            ],
            "key_columns": ["store_id"],
        }
    )

    def concept(name: str, field: str = "", **more: Any) -> Concept:
        return Concept(name=name, **_says(name, field) | more)

    kinds = [
        concept(f"kind_{n}", field, identifiers=[f"shop.t{n}.id"]) for n, field in enumerate(EACH)
    ]
    kinds += [
        concept("kind_broader", identifiers=["shop.t6.id"], broader=["zqx_party"]),
        concept("zqx_party").model_copy(
            update=_says("party", "description") | {"source": document}
        ),
        concept("sold", identifiers=["shop.sale.sale_id"]),
        concept("buyer", identifiers=["shop.t7.id", "shop.sale.buyer_id"]),
        concept("shop", identifiers=["shop.store.store_id", "shop.sale.store_id"]),
    ]
    named = TextForm(label="Zqx outlet", origin="edited", basis="b")
    relations = [
        ConceptRelation(
            id=f"sold>{object_}:shop.sale.{column}",
            subject="sold",
            object=object_,
            table="shop.sale",
            columns=[column],
            label=label,
            i18n=forms,
        )
        for object_, column, label, forms in (
            ("buyer", "buyer_id", "Zqx approving buyer", {}),
            ("shop", "store_id", "Our store number", {"en": named}),
        )
    ]
    types = [
        RelationType(name=f"rel_{n}", **ends, **_without_synonyms(_says(f"relation {n}", field)))
        for n, field in enumerate(EACH)
        for ends in ({"domain": "sold", "range": "shop"},)
        if field != "synonyms"
    ]
    types.append(
        RelationType(
            name="rel_parameter",
            domain="sold",
            range="shop",
            **_without_synonyms(_says("relation parameter", "")),
            parameter=RelationParameter(name="zqx distance", unit="zqx miles"),
        )
    )
    things = [
        Individual(
            name=f"Thing {n}",
            added_by="kim",
            **{name: text for name, text in _says(f"thing {n}", field).items() if name != "label"},
        )
        for n, field in enumerate(EACH)
        if field != "label"
    ]
    things.append(Individual(name="Thing kind", description="One of ours", kind_of="shop"))
    meanings, linked = _meanings()
    known = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=NOW,
        analysis_runs=[],
        tables=[*(table(n) for n in range(12)), sale, store],
        joins=[],
        code_domains=[],
        concepts=kinds,
        concept_relations=relations,
        relation_types=types,
        individuals=things,
        metrics=[*_metrics(), *linked],
        terms=_terms(),
        meanings=meanings,
    )
    return known, worded_by(known, document)


def _without_synonyms(said: dict[str, Any]) -> dict[str, Any]:
    return {name: text for name, text in said.items() if name != "synonyms"}


# Of the items whose document's part says nothing free, that part.
_RULED = {
    **{f"metric:shop.sale.by_{part}": (part,) for part in COMPUTED},
    **{f"metric:shop.sale.waits_{part}": (f"proposed.{part}",) for part in COMPUTED},
    **{f"metric:shop.sale.declined_{part}": (f"declined.{part}",) for part in COMPUTED},
    "term:word refers": ("refers",),
    "term:word structure": ("structure",),
    "term:word default scope": ("default_scope",),
    "term:word default filter": ("default_filter",),
    "concept:kind_broader": ("broader",),
    "relation_type:rel_parameter": ("parameter",),
    "individual:Thing kind": ("kind_of",),
}


def worded_by(known: KnowledgeSnapshot, document: str) -> wording.Words:
    """Whose each text of `worded_knowledge` is that is the document's."""
    words: wording.Words = {}
    for target, kind, item in wording.items(known):
        ruled = _RULED.get(target, ())
        for field, texts in wording.said(kind, item).items():
            for mark, text in texts.items():
                if field in ruled or (not ruled and MARK in text.casefold()):
                    words.setdefault(target, {})[mark] = [[document]]
    return words


def theirs(target: str) -> bool:
    """Whether an item is no more than what the document says: a figure it computes, a word it
    says the meaning of, a kind of thing it introduced and no table holds."""
    part = target.rpartition(".by_")[2] if ".by_" in target else ""
    return part in COMPUTED or target in ("term:word 0", "concept:zqx_party")


# What goes with the text left out of an item that is the shop's own: a rule is held to whole.
WITH_IT = {"term:word structure": {"refers"}}
