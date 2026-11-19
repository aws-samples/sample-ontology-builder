"""Bounded model comparison of retrieved candidates; output is a review suggestion only."""

import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from application.knowledge.expansion_models import Candidate, Suggestion
from core.knowledge.proposal_identity import fingerprint
from core.prompts import text

RUNS_AS = {"compare_candidates": ("api",)}


class SemanticComparison(BaseModel):
    model_config = ConfigDict(extra="forbid")
    relation: Literal["possible_same", "related", "different_scope", "conflict"]
    score: float = Field(ge=0, le=1)
    reasons: list[str] = Field(min_length=1, max_length=5)


def compare_candidates(
    client: Any,
    model_id: str,
    left: Candidate,
    right: Candidate,
    left_payload: dict,
    right_payload: dict,
) -> Suggestion:
    if left.project_id != right.project_id:
        raise ValueError("Candidate comparison cannot cross projects")
    if left.scope != right.scope:
        result = SemanticComparison(
            relation="different_scope",
            score=1,
            reasons=["적용 범위가 다릅니다. 동일성으로 합치지 않습니다."],
        )
    else:
        response = client.converse(
            modelId=model_id,
            system=[{"text": text("knowledge/expansion/compare")}],
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "text": json.dumps(
                                {
                                    "left": {"scope": left.scope, "definition": left_payload},
                                    "right": {"scope": right.scope, "definition": right_payload},
                                },
                                ensure_ascii=False,
                            )
                        }
                    ],
                }
            ],
            toolConfig={
                "tools": [
                    {
                        "toolSpec": {
                            "name": "compare_candidates",
                            "description": "Explain a review recommendation.",
                            "inputSchema": {"json": SemanticComparison.model_json_schema()},
                        }
                    }
                ],
                "toolChoice": {"tool": {"name": "compare_candidates"}},
            },
            inferenceConfig={"maxTokens": 800},
        )
        tool = next(
            (
                block["toolUse"]
                for block in response["output"]["message"]["content"]
                if "toolUse" in block
            ),
            None,
        )
        if tool is None:
            raise ValueError("The comparison model returned no structured recommendation")
        result = SemanticComparison.model_validate(tool["input"])
    return Suggestion(
        candidate_id=left.id,
        other_candidate_id=right.id,
        relation=result.relation,
        score=result.score,
        reasons=result.reasons,
        basis=fingerprint(
            [
                model_id,
                left.canonical_key,
                left.semantic_revision,
                right.canonical_key,
                right.semantic_revision,
                left.scope,
                right.scope,
            ]
        ),
    )
