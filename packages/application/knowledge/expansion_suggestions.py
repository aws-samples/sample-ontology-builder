"""Explainable recommendations and labelled evaluation; suggestions never merge knowledge."""

import re
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from math import log

from application.knowledge.expansion_models import Candidate, Suggestion
from core.knowledge.proposal_identity import fingerprint

MATCHER_VERSION = "candidate-bm25-2"


def business_text(value) -> str:
    if isinstance(value, dict):
        return " ".join(
            business_text(item)
            for key, item in value.items()
            if key not in {"kind", "source", "added_by", "added_at", "project_id", "table", "id"}
        )
    if isinstance(value, list):
        return " ".join(business_text(item) for item in value)
    return "" if value is None or isinstance(value, bool) else str(value)


def words(value: str) -> list[str]:
    return re.findall(r"[^\W_]+", value.casefold())


@dataclass(frozen=True)
class LabelledPair:
    left: str
    right: str
    expected: str
    reason: str
    split: str = "validation"


class CandidateIndex:
    def __init__(self, candidates: list[Candidate], text: Callable[[Candidate], str]):
        self.items = {candidate.id: candidate for candidate in candidates}
        self.tokens = {
            candidate.id: Counter(words(text(candidate))[:256]) for candidate in candidates
        }
        self.postings: dict[str, set[str]] = defaultdict(set)
        for id, tokens in self.tokens.items():
            for token in tokens:
                self.postings[token].add(id)
        self.average = sum(sum(tokens.values()) for tokens in self.tokens.values()) / max(
            1, len(candidates)
        )

    def suggest(self, candidate_id: str, limit: int = 10) -> list[Suggestion]:
        candidate = self.items[candidate_id]
        tokens = self.tokens[candidate_id]
        found: set[str] = set()
        for token in tokens:
            found.update(self.postings[token])
        scored = []
        for id in found - {candidate_id}:
            other = self.items[id]
            if other.kind != candidate.kind:
                continue
            score = 0.0
            total = sum(self.tokens[id].values())
            for token in tokens:
                frequency = self.tokens[id][token]
                if frequency:
                    inverse = log(
                        1
                        + (len(self.items) - len(self.postings[token]) + 0.5)
                        / (len(self.postings[token]) + 0.5)
                    )
                    score += (
                        inverse
                        * frequency
                        * 2.2
                        / (frequency + 1.2 * (0.25 + 0.75 * total / max(self.average, 1)))
                    )
            shared = sorted(set(tokens) & set(self.tokens[id]))
            if candidate.scope != other.scope:
                relation = "different_scope"
                reasons = ["적용 범위가 다릅니다. 같은 정의로 합치지 않습니다."]
            elif (
                candidate.target == other.target and candidate.canonical_key != other.canonical_key
            ):
                relation = "conflict"
                reasons = ["같은 대상과 범위에 다른 정의가 있습니다."]
            else:
                relation = "related"
                reasons = ["표현이 겹치는 후보입니다. 동일성은 확인되지 않았습니다."]
            reasons.append("공통 표현: " + ", ".join(shared[:12]))
            scored.append(
                Suggestion(
                    candidate_id=candidate.id,
                    other_candidate_id=other.id,
                    relation=relation,
                    score=score,
                    reasons=reasons,
                    basis=fingerprint(
                        [
                            MATCHER_VERSION,
                            candidate.canonical_key,
                            candidate.semantic_revision,
                            other.canonical_key,
                            other.semantic_revision,
                            candidate.scope,
                            other.scope,
                        ]
                    ),
                )
            )
        return sorted(scored, key=lambda item: (-item.score, item.other_candidate_id))[:limit]


def evaluate(
    index: CandidateIndex,
    labels: list[LabelledPair],
    limit: int = 10,
    judge: Callable[[Candidate, Candidate], Suggestion] | None = None,
) -> dict:
    checked = [pair for pair in labels if pair.split == "validation"]
    correct = retrieved = positives = false_same = predicted_same = true_same = 0
    failures = []
    for pair in checked:
        suggestions = {item.other_candidate_id: item for item in index.suggest(pair.left, limit)}
        result = suggestions.get(pair.right)
        if result is not None and judge is not None:
            result = judge(index.items[pair.left], index.items[pair.right])
        positives += pair.expected == "possible_same"
        if result is not None:
            retrieved += 1
            correct += result.relation == pair.expected
            predicted_same += result.relation == "possible_same"
            false_same += result.relation == "possible_same" and pair.expected != "possible_same"
            true_same += result.relation == pair.expected == "possible_same"
        if result is None or result.relation != pair.expected:
            failures.append(
                {
                    "left": pair.left,
                    "right": pair.right,
                    "expected": pair.expected,
                    "actual": result.relation if result else "not_retrieved",
                    "reason": pair.reason,
                }
            )
    return {
        "matcher": MATCHER_VERSION,
        "dataset": fingerprint([vars(pair) for pair in checked]),
        "labelled": len(checked),
        "retrieved": retrieved,
        "correct": correct,
        "precision": (predicted_same - false_same) / predicted_same if predicted_same else 0.0,
        "positive_labels": positives,
        "predicted_same": predicted_same,
        "same_recall": true_same / positives if positives else 0.0,
        "retrieval_recall": retrieved / len(checked) if checked else 0.0,
        "false_same": false_same,
        "failures": failures,
        "automatic_merges": 0,
    }
