"""The ontology tags each text with the language it is written in: the base words with the
knowledge's base language, each item's form (knowledge/forms.py) with its own."""

from datetime import UTC, datetime

from rdflib import RDFS, Literal
from rdflib.namespace import SKOS

from core.knowledge.edit import FormSet, recorded
from core.knowledge.model import (
    ColumnKnowledge,
    Concept,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)
from core.knowledge.rdf import column_property, concept_class, ontology_graph, table_class

AT = datetime(2026, 10, 1, tzinfo=UTC)


def knowledge(base: str = "ko") -> KnowledgeSnapshot:
    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=AT,
        analysis_runs=[],
        base_language=base,
        tables=[
            TableKnowledge(
                id="dw.sales",
                source_id="s",
                database="dw",
                name="sales",
                label="매출" if base == "ko" else "Sales",
                columns=[ColumnKnowledge(name="amt", type="double", label="금액")],
            )
        ],
        joins=[],
        code_domains=[],
        concepts=[Concept(name="user", label="유저")],
        metrics=[
            MetricKnowledge(
                id="dw.sales.revenue",
                name="revenue",
                label="매출",
                table="dw.sales",
                aggregation="sum",
                target_column="amt",
                time_column=None,
            )
        ],
    )


def labels(graph, node, predicate) -> set[tuple[str, str | None]]:
    return {(str(o), o.language) for o in graph.objects(node, predicate) if isinstance(o, Literal)}


def test_each_form_is_a_label_of_its_own_language_beside_the_base_one():
    snapshot = recorded(
        knowledge(),
        [
            FormSet(target="concept", id="user", lang="en", label="User", synonyms=["member"]),
            FormSet(target="concept", id="user", lang="ja", label="ユーザー"),
            FormSet(target="column", id="dw.sales.amt", lang="en", label="Amount"),
        ],
    )
    graph = ontology_graph(snapshot)
    user = concept_class(snapshot, "user")
    named = {("유저", "ko"), ("User", "en"), ("ユーザー", "ja")}
    assert labels(graph, user, SKOS.prefLabel) == named
    assert labels(graph, user, SKOS.altLabel) == {("member", "en")}
    amount = column_property(snapshot, "dw.sales", "amt")
    assert labels(graph, amount, RDFS.label) == {("금액", "ko"), ("Amount", "en")}


def test_the_base_words_carry_the_knowledges_base_language():
    snapshot = knowledge("en")
    graph = ontology_graph(snapshot)
    assert labels(graph, table_class(snapshot, "dw.sales"), RDFS.label) == {("Sales", "en")}
    assert not any(
        o.language == "ko" for o in graph.objects() if isinstance(o, Literal) and o.language
    )
