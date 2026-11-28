"""A search page shows each document's best passage before any document's next one."""

from types import SimpleNamespace

from application.documents.document_search import by_document_turns


def passage(score: float, document: str, segment: int):
    return (score, SimpleNamespace(id=document), {"segment": segment})


def test_each_document_s_best_comes_before_any_document_s_next():
    ranked = [
        passage(0.9, "sheet", 1),
        passage(0.8, "sheet", 2),
        passage(0.7, "sheet", 3),
        passage(0.6, "spec", 1),
        passage(0.5, "guide", 1),
        passage(0.4, "spec", 2),
    ]
    order = [(c[1].id, c[2]["segment"]) for c in by_document_turns(ranked)]
    assert order == [
        ("sheet", 1), ("spec", 1), ("guide", 1),
        ("sheet", 2), ("spec", 2),
        ("sheet", 3),
    ]  # fmt: skip
    assert by_document_turns([]) == []
