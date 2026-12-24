"""A document's rules as they are registered (application/knowledge/document_definitions.
register): one the document names defines that name, and one that says what codes mean names
them. Synthetic tables and wording; what the model reads is given."""

from datetime import UTC, datetime

from application.artifacts import InMemoryArtifactStore
from application.knowledge.document_definitions import Comparer, pending, register
from application.knowledge.expansion_registry import ExpansionRegistry
from application.knowledge.expansion_store import InMemoryExpansionRepository
from core.analysis.json_text import JsonField
from core.documents.model import (
    Document,
    DocumentAnalysis,
    DocumentStatement,
    Evidence,
    StatementShape,
)
from core.knowledge.definition_structure import StructuredDefinition
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge

NOW = datetime(2026, 12, 24, tzinfo=UTC)
GUESTS = "stay.guests"
RHYTHM = ["Weekly", "Monthly", "Rarely"]


def column(name, label="", type_="string", **more):
    return ColumnKnowledge(name=name, type=type_, label=label, **more)


KNOWN = KnowledgeSnapshot(
    project_id="p",
    version=1,
    created_at=NOW,
    analysis_runs=[],
    tables=[
        TableKnowledge(
            id=GUESTS,
            database="stay",
            name="guests",
            label="Guests",
            description="Guests and their stays, visits, points and scores",
            source_id="s",
            key_columns=["guest_id"],
            columns=[
                column("guest_id"),
                column("visits", "Visit rhythm", values=RHYTHM),
                column("logins", "Login rhythm", values=[*RHYTHM, "Daily"]),
                column("nights", "Nights", "bigint"),
                column("points", "Points", "double"),
                column("country", "Country"),
                column(
                    "extras",
                    "Extras",
                    json_fields=[JsonField(path=["view"], kind="text", seen=2, values=["7", "8"])],
                ),
            ],
        )
    ],
    joins=[],
    code_domains=[],
    concepts=[],
    metrics=[],
)


def of(name, value, op="="):
    return {"table": GUESTS, "column": name, "op": op, "value": value}


def left(words, what, column=""):
    return {"words": words, "what": what, "of": column}


def counted(*conditions, **more):
    return {
        "mapped": True,
        "table": GUESTS,
        "aggregation": "count",
        "conditions": list(conditions),
        **more,
    }


def labels(name, **meant):
    codes = [{"table": GUESTS, "column": name, "value": v, "label": m} for v, m in meant.items()]
    return {"mapped": True, "code_labels": codes}


def unread(*parts):
    return {"mapped": False, "unmapped": [p["words"] for p in parts], "left_out": list(parts)}


def said(kind, term, text, segment=1, items=(), formula=""):
    return (kind, term, text, segment, list(items), formula)


def registered(readings, *statements, known=KNOWN):
    """The definitions of a document stating `statements`, by word, each read as `readings`
    has it: by its word, a rule by its words as it is asked."""
    asked = []

    def structure(_snapshot, _tables, word, meaning):
        asked.append((word, meaning))
        found = readings.get(word or meaning)
        return StructuredDefinition.model_validate(found) if found is not None else None

    document = Document(
        id="guide",
        project_id="p",
        name="Guide.pdf",
        media_type="application/pdf",
        uploaded_by="alice",
        uploaded_at=NOW,
        status="analyzed",
        analysis_version=1,
        sha256="guide" * 8,
    )
    analysis = DocumentAnalysis(
        project_id="p",
        document_id="guide",
        version=1,
        created_at=NOW,
        model="synthetic",
        prompt_version="1",
        knowledge_version=1,
        statements=[
            DocumentStatement(
                id=f"s{i}",
                kind=kind,
                term=term,
                text=text,
                formula=formula,
                shape=StatementShape(negated=False, items=items, complement_of=""),
                evidence=Evidence(segment=segment, quote=text, start=0, end=len(text)),
            )
            for i, (kind, term, text, segment, items, formula) in enumerate(statements)
        ],
    )
    registry = ExpansionRegistry(InMemoryExpansionRepository(), InMemoryArtifactStore())
    register(registry, document, analysis, known, Comparer(structure=structure))
    return {d.word: d for d in pending(registry.records, "p")}, asked


# Rules.
LONG = "From the 14th night on, a stay is a long one."


def test_a_rule_the_document_names_defines_the_name():
    rule = said("rule", "Long stay", LONG)
    asked_as = f"Long stay: {LONG}"
    held, asked = registered(
        {asked_as: counted(of("nights", "14", ">="), assigns="long one")}, rule
    )
    assert asked == [("", asked_as)]
    assert held["Long stay"].usable and held["Long stay"].meaning == LONG
    # Not read whole, its words are the name's, with what was read of them.
    parted = counted(assigns="long one") | unread(left(LONG, "condition"))
    held, _ = registered({asked_as: parted}, rule)
    assert not held["Long stay"].usable and held["Long stay"].partial["unmapped"] == [LONG]
    # A procedure puts no rows in a class: no definition, whatever it is called.
    held, _ = registered({asked_as: unread(left(LONG, "condition"))}, rule)
    assert held == {}


def test_a_rules_name_is_no_word_where_it_heads_several_or_is_defined_already():
    by_one = "Over 100 nights, the manager signs."
    by_two = "Over 200 nights, the owner signs."
    held, _ = registered(
        {
            f"Approval: {by_one}": counted(of("nights", "100", ">"), assigns="Manager approval"),
            f"Approval: {by_two}": counted(of("nights", "200", ">"), assigns="Owner approval"),
        },
        said("rule", "Approval", by_one),
        said("rule", "Approval", by_two),
    )
    assert set(held) == {"Manager approval", "Owner approval"}
    # The document's own definition, read whole, is what the word means.
    defined = said("definition", "Long stay", "A stay of 14 nights or more.")
    held, _ = registered(
        {
            "Long stay": counted(of("nights", "14", ">=")),
            f"Long stay: {LONG}": counted(of("nights", "13", ">"), assigns="Long night"),
        },
        defined,
        said("rule", "Long stay", LONG),
    )
    assert held["Long stay"].structure["conditions"][0]["value"] == "14"
    assert "Long night" in held
    # One statement read as a rule and as a definition is the definition.
    held, asked = registered(
        {"Long stay": counted(of("nights", "14", ">="))},
        said("rule", "Long stay", LONG),
        said("definition", "Long stay", LONG),
    )
    assert asked == [("Long stay", LONG)] and held["Long stay"].usable


def test_a_rule_saying_what_codes_mean_names_them():
    sea = "Rooms of view 7 face the sea."
    reading = labels("extras.view", **{"7": "faces the sea"})
    held, _ = registered({sea: reading}, said("rule", "", sea))
    [(word, codes)] = held.items()
    assert word == "Extras: view: 7" and codes.usable
    assert codes.structure["code_labels"][0]["label"] == "faces the sea"
    assert codes.structure["table"] is None and codes.structure["conditions"] == []
    # Under the rule's own name, where it has one.
    held, _ = registered({f"Sea side: {sea}": reading}, said("rule", "Sea side", sea))
    assert set(held) == {"Sea side"}
    # One that only counts the codes' weights says no meaning of them.
    weights = "View 7 counts 2 points, view 8 one."
    weighed = labels("extras.view", **{"7": "7", "8": "8"})
    assert registered({weights: weighed}, said("rule", "", weights))[0] == {}
