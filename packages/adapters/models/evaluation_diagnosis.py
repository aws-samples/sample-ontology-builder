"""One explicitly requested diagnosis call with no access to reference/grader data."""

import json
from typing import Any

from botocore.config import Config
from pydantic import BaseModel, ConfigDict, Field

from adapters.models.bedrock import model_client
from application.knowledge.evaluation_improvement_models import GeneratorCase
from core.bedrock import price_of, tokens_of, usd
from core.query.execution_trace import fingerprint

RUNS_AS = {"diagnose_cases": ("api",)}
PROMPT = "evaluation-diagnosis-1"
CAUSES = [
    "alike.family_unresolved",
    "scope.selection_mismatch",
    "scope.asker_unknown",
    "scope.policy_mismatch",
    "term.service_ambiguous",
    "definition.mismatch",
    "time.basis",
    "documents.unused",
    "data.discovery_missing",
    "data.missing",
    "answer.detail",
    "other",
]


class ModelDiagnosis(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: str
    primary_cause: str
    rationale: str = Field(max_length=1000)
    evidence_codes: list[str] = []
    missing_evidence: list[str] = []


class ModelDiagnoses(BaseModel):
    model_config = ConfigDict(extra="forbid")
    diagnoses: list[ModelDiagnosis] = Field(max_length=5)


def request_for(cases: list[GeneratorCase], model: str) -> dict[str, Any]:
    schema = ModelDiagnoses.model_json_schema()
    properties = schema["$defs"]["ModelDiagnosis"]["properties"]
    properties["case_id"]["enum"] = [c.id for c in cases]
    properties["primary_cause"]["enum"] = CAUSES
    return {
        "modelId": model,
        "system": [
            {
                "text": (
                    "Diagnose recorded execution observations, not hidden answer correctness. "
                    "You have no expected answers or grader feedback. Propose hypotheses only; "
                    "do not "
                    "invent customer identities, default regions, missing data or SQL changes. "
                    "Use only supplied evidence_codes, list missing evidence explicitly. "
                    "Keep each rationale to two short sentences. "
                    f"Allowed causes: {', '.join(CAUSES)}. Reply in Korean."
                )
            }
        ],
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "text": json.dumps(
                            [c.model_dump(mode="json") for c in cases], ensure_ascii=False
                        )
                    }
                ],
            }
        ],
        "toolConfig": {
            "tools": [
                {
                    "toolSpec": {
                        "name": "record_diagnoses",
                        "description": "Record hypotheses, not approved rules",
                        "inputSchema": {"json": schema},
                    }
                }
            ],
            "toolChoice": {"tool": {"name": "record_diagnoses"}},
        },
        "inferenceConfig": {"maxTokens": 1600},
    }


def cost_bound(request: dict[str, Any]) -> float:
    price = price_of(request["modelId"])
    if price is None:
        raise ValueError("선택한 모델의 비용 상한을 계산할 수 없습니다.")
    # UTF-8 bytes bound input tokens conservatively; reserve a cold write.
    return (
        len(json.dumps(request, ensure_ascii=False).encode()) * max(price.input, price.write)
        + 1600 * price.output
    ) / 1_000_000


def diagnose_cases(cases: list[GeneratorCase], model: str, client: Any = None) -> dict:
    body = request_for(cases, model)
    provider = client or model_client(Config(read_timeout=18, retries={"total_max_attempts": 1}))
    response = provider.converse(**body)
    if response.get("stopReason") == "max_tokens":
        raise ValueError("진단 응답이 잘렸습니다. 일부를 완료로 처리하지 않았습니다.")
    blocks = response.get("output", {}).get("message", {}).get("content", [])
    payload = next((b["toolUse"]["input"] for b in blocks if "toolUse" in b), None)
    found = ModelDiagnoses.model_validate(payload)
    allowed = {c.id: {o.code for o in c.observations} for c in cases}
    if len({d.case_id for d in found.diagnoses}) != len(found.diagnoses):
        raise ValueError("진단 문항이 중복됐습니다.")
    for diagnosis in found.diagnoses:
        if (
            diagnosis.case_id not in allowed
            or diagnosis.primary_cause not in CAUSES
            or not set(diagnosis.evidence_codes) <= allowed[diagnosis.case_id]
        ):
            raise ValueError("제공하지 않은 문항이나 근거가 진단에 포함됐습니다.")
    return {
        "diagnoses": [d.model_dump() | {"certainty": "hypothesis"} for d in found.diagnoses],
        "unprocessed": sorted(set(allowed) - {d.case_id for d in found.diagnoses}),
        "model_id": model,
        "prompt_version": PROMPT,
        "input_digest": fingerprint(body),
        "usage": response.get("usage"),
        "usd": usd(tokens_of(response["usage"]), model) if response.get("usage") else None,
    }
