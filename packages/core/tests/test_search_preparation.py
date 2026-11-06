"""Optimization equivalence: ranking, visible text changes and cache ownership."""

import random

from core.query.linking import Bm25, documents, index_for, tokens
from core.tests.test_linking import KNOWLEDGE


def reference_rank(index, question):
    """The former exhaustive scorer, retained independently of postings."""
    asked = set(tokens(question))
    scored = []
    for id_ in index.ids:
        score = 0.0
        for term in asked:
            frequency = index.counts[id_].get(term, 0)
            if frequency:
                norm = frequency + 1.2 * (
                    1 - 0.75 + 0.75 * index.lengths[id_] / (index.average or 1)
                )
                score += index.idf[term] * frequency * 2.2 / norm
        scored.append((id_, score))
    return sorted(scored, key=lambda item: -item[1])


def test_postings_preserve_exact_scores_ties_zeroes_and_all_result_rows():
    rng = random.Random(5011)
    words = ["매출", "가입", "user_id", "revenue", "한국", "US", "pc"]
    for size in (0, 1, 10, 200):
        docs = {
            f"t{i}": tokens(" ".join(rng.choices(words, k=rng.randrange(40)))) for i in range(size)
        }
        index = Bm25(docs)
        for question in ["", "全運航の比率", "unmatched", *words, "매출 매출 한국 user_id"]:
            assert index.rank(question) == reference_rank(index, question)


def test_prepared_documents_are_equivalent_and_callers_cannot_poison_them():
    before = documents(KNOWLEDGE)
    poisoned = documents(KNOWLEDGE)
    poisoned[next(iter(poisoned))].append("injected")
    assert documents(KNOWLEDGE) == before
    assert index_for(KNOWLEDGE).rank("매출") == Bm25(before).rank("매출")


def test_same_version_mutation_and_restricted_view_do_not_reuse_old_tokens():
    changed = KNOWLEDGE.model_copy(deep=True)
    index_for(changed)
    changed.tables[0].columns[0].synonyms = ["new_unique_date"]
    assert "new_unique_date" in documents(changed)[changed.tables[0].id]
    assert "new_unique_date" not in documents(KNOWLEDGE)[changed.tables[0].id]
    restricted = changed.model_copy(update={"tables": changed.tables[1:]})
    assert changed.tables[0].id not in documents(restricted)
    assert changed.tables[0].id not in dict(index_for(restricted).rank("new_unique_date"))


def test_warm_index_skips_tokenization_but_changed_scope_and_project_do_not(monkeypatch):
    from core.query import linking

    linking._index.cache_clear()
    calls = []
    original = linking.tokens

    def tokenize(text):
        calls.append(text)
        return original(text)

    monkeypatch.setattr(linking, "tokens", tokenize)
    first = index_for(KNOWLEDGE)
    assert len(calls) == len(KNOWLEDGE.tables)
    assert index_for(KNOWLEDGE) is first
    assert len(calls) == len(KNOWLEDGE.tables)
    changed = KNOWLEDGE.model_copy(update={"project_id": "another"})
    assert index_for(changed) is not first
    assert len(calls) == 2 * len(KNOWLEDGE.tables)
    linking._index.cache_clear()
