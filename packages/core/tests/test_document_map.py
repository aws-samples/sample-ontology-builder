"""The project's documents as one map (core.project_graph.document_map): who names what,
and what connects two documents. The synthetic graph of test_document_links."""

from test_document_links import graph

from core.project_graph.document_map import document_map


def test_the_map_holds_each_document_the_data_they_name_and_what_connects_them():
    found = document_map(graph())
    assert [(d["document_id"], d["differs"]) for d in found["documents"]] == [
        ("a", True),
        ("b", True),
        ("c", True),  # its term is worded otherwise than b's
    ]
    [row] = found["data"]
    assert row["label"] == "계정 123456789" and row["documents"] == ["a", "b"]
    links = {(e["a"], e["b"]): e for e in found["links"]}
    # a and b: the same row, and the term worded otherwise; a and c: a namesake and the
    # term in the same words; b and c: the term worded otherwise.
    assert links[("a", "b")]["kinds"] == {"shared_data": 1, "term_different": 1}
    assert links[("a", "b")]["differs"]
    assert links[("a", "c")]["kinds"] == {"namesake": 1, "term_same": 1}
    assert links[("b", "c")]["kinds"] == {"term_different": 1}
    assert not found["truncated"]


def test_the_map_keeps_the_strongest_connections_of_many(monkeypatch):
    import core.project_graph.document_map as module

    monkeypatch.setattr(module, "MOST_LINKS", 2)
    found = document_map(graph())
    # Of three pairs: the two whose term is worded otherwise, the one sharing a row first.
    assert [(e["a"], e["b"]) for e in found["links"]] == [("a", "b"), ("b", "c")]
    assert found["truncated"]
