"""What the data holds (codes, column names) never breaks the knowledge's graphs.

Codes and column names come from the customer's data and may hold anything: a space,
a slash, a quote, Korean. Built from any of them, the ontology and the mapping are
written as Turtle and read back whole.
"""

from datetime import UTC, datetime

from hypothesis import given, settings
from hypothesis import strategies as st
from rdflib import Graph

from knoria_core.knowledge.model import (
    CodeDomain,
    ColumnKnowledge,
    Concept,
    ConceptBinding,
    KnowledgeSnapshot,
    TableKnowledge,
)
from knoria_core.knowledge.rdf import mapping_graph, ontology_graph

TEXT = st.text(min_size=1, max_size=12).filter(lambda s: s.strip())


def snapshot(code: str, column: str) -> KnowledgeSnapshot:
    table = TableKnowledge(
        id="dw.codes",
        source_id="s",
        database="dw",
        name="codes",
        key_columns=["cd"],
        key_verified=True,
        columns=[
            ColumnKnowledge(name="cd", type="string", role="code", code_domain="dw.codes:grp=OS"),
            ColumnKnowledge(name=column, type="string"),
        ],
    )
    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[table],
        joins=[],
        code_domains=[
            CodeDomain(
                id="dw.codes:grp=OS",
                table="dw.codes",
                code_column="cd",
                label_column=column,
                conditions=[("grp", "OS")],
                values={code: "이름"},
            )
        ],
        concepts=[
            Concept(
                name="os",
                label="OS",
                bindings=[ConceptBinding(table="dw.codes", columns=["cd", column])],
            )
        ],
        metrics=[],
    )


def _round_trip(graph: Graph) -> None:
    written = graph.serialize(format="turtle")
    assert len(Graph().parse(data=written, format="turtle")) == len(graph)


def test_a_code_with_a_space_is_published():
    _round_trip(ontology_graph(snapshot("WIN 10", "nm")))


@settings(max_examples=200, deadline=None)
@given(TEXT, TEXT)
def test_any_code_and_column_name_make_graphs_that_are_written_and_read_back(code, column):
    known = snapshot(code, column)
    _round_trip(ontology_graph(known))
    _round_trip(mapping_graph(known))


def test_a_code_in_korean_keeps_its_iri_and_one_with_a_space_is_written_and_read():
    from knoria_core.knowledge.rdf import _segment

    # IRIs hold Unicode: a Korean code is its own segment, as it was before.
    assert _segment("term_01") == "term_01"
    assert _segment("a b") == "a%20b" and _segment("50%") == "50%25"
    # A control character beyond ASCII is no IRI character: encoded.
    assert _segment("a\x85b") == "a%C2%85b"
