"""Read-only rule diagnosis and answer-free generator inputs, over frozen cases."""

import json
import re
from collections import defaultdict
from typing import Any, cast

from application.artifacts import ArtifactStore
from application.knowledge.evaluation_improvement_models import (
    Certainty,
    Diagnosis,
    GeneratorCase,
    ImprovementReport,
    Kind,
    Observation,
    SplitManifest,
)
from application.knowledge.evaluation_models import EvaluationRun
from core.query.execution_trace import fingerprint


def split_cases(
    run: EvaluationRun, source_identities: dict[str, list[str]] | None = None
) -> SplitManifest:
    # Connected components: sharing either a source OR a question template means
    # sharing a partition. A different source cannot make a duplicate independent.
    parents: dict[str, str] = {}
    identities: dict[str, list[str]] = {}
    sources = source_identities or {}

    def root(key: str) -> str:
        parents.setdefault(key, key)
        while parents[key] != key:
            parents[key] = parents[parents[key]]
            key = parents[key]
        return key

    for case in run.cases:
        template = re.sub(r"(['\"`]).*?\1|\d+", "?", case.question.casefold())
        keys = ["question:" + re.sub(r"\s+", " ", template).strip()]
        if case.origin_document:
            keys.append("source:" + case.origin_document)
            keys.extend(sources.get(case.origin_document, []))
        identities[case.id] = keys
        for key in keys[1:]:
            parents[root(key)] = root(keys[0])
    groups: dict[str, list[str]] = defaultdict(list)
    for case in run.cases:
        groups[root(identities[case.id][0])].append(case.id)
    tokens = {
        fingerprint(sorted({key for id in ids for key in identities[id]})): sorted(
            {
                fingerprint(identity)
                for id in ids
                for key in identities[id]
                for identity in (key, key.partition(":")[2])
            }
        )
        for ids in groups.values()
    }
    groups = {
        fingerprint(sorted({key for id in ids for key in identities[id]})): ids
        for ids in groups.values()
    }
    seed = fingerprint([run.project_id, run.id, [(c.id, c.revision) for c in run.cases]])
    order = sorted(groups, key=lambda key: fingerprint([seed, key]))
    held = set(order[1::2]) if len(order) > 1 else set()
    return SplitManifest(
        seed=seed,
        case_revisions={c.id: c.revision for c in run.cases},
        generation=sorted(c for key in order if key not in held for c in groups[key]),
        holdout=sorted(c for key in order if key in held for c in groups[key]),
        groups=dict(groups),
        exposure_keys=tokens,
        source_identities=sources,
        unresolved_sources=sorted(
            {
                c.origin_document
                for c in run.cases
                if c.origin_document
                and not any(key.startswith("sha256:") for key in sources.get(c.origin_document, []))
            }
        ),
        independent_groups=len(held),
    )


def checked_artifact(artifacts: ArtifactStore, project: str, run: str, ref: str) -> dict[str, Any]:
    prefix = f"projects/{project}/reference-evaluations/{run}/diagnostics/"
    if not ref.startswith(prefix) or not ref.endswith(".json") or ".." in ref:
        raise ValueError("진단 근거의 범위가 맞지 않습니다.")
    body = json.loads(artifacts.get_json(ref))
    digest = ref.rsplit("/", 1)[-1].removesuffix(".json")
    if (
        fingerprint(body) != digest
        or body.get("project_id") != project
        or body.get("run_id") != run
    ):
        raise ValueError("진단 근거의 지문이 맞지 않습니다.")
    return cast(dict[str, Any], body)


def diagnose(
    run: EvaluationRun, split: SplitManifest, artifacts: ArtifactStore
) -> ImprovementReport:
    results = {r.case_id: r for r in run.results}
    diagnoses, generator = [], []
    costs: dict[str, Any] = {"known": [], "missing": []}
    for case in run.cases:
        result = results.get(case.id)
        answer = (result.after or result.before) if result else None
        ref = getattr(answer, "diagnostic_ref", "") if answer else ""
        observation: list[Observation] = []
        raw: dict[str, Any] = {}
        if ref:
            try:
                raw = checked_artifact(artifacts, run.project_id, run.id, ref)
                if raw.get("case_id") != case.id or raw.get("case_revision") != case.revision:
                    raise ValueError("문항 revision이 다릅니다.")
            except ValueError, KeyError:
                raw = {}
        record = raw.get("answers", [{}])[-1] if raw.get("answers") else {}
        status = record.get("status") or (answer.status if answer else "not_run")
        observation.append(
            Observation(code=f"answer.{status}", evidence_ref=ref or "preview.status")
        )
        codes = {str(n.get("code")) for n in record.get("notes", []) if n.get("code")} | {
            str(f.get("code")) for f in record.get("fallthrough", []) if f.get("code")
        }
        if record.get("refusal", {}).get("code") if record.get("refusal") else False:
            codes.add(record["refusal"]["code"])
        observation += [Observation(code=c, evidence_ref=ref) for c in sorted(codes)]
        cause = "other"
        certainty: Certainty = "insufficient_evidence"
        kind: Kind = "product"
        reason = "저장된 실행 근거만으로 원인을 확정할 수 없습니다."
        if "scope.selection_mismatch" in codes:
            cause, certainty = "scope.selection_mismatch", "confirmed"
            reason = "서버가 선택 범위와 실제 실행 참조의 불일치를 기록했습니다."
        elif status == "needs_clarification":
            certainty = "hypothesis"
            if "table.alike" in codes:
                cause = "alike.family_unresolved"
            elif (record.get("clarification") or {}).get("kind") == "term":
                cause, kind = "term.service_ambiguous", "knowledge"
            reason = "되묻기가 발생했습니다. 필요한 선택인지 독립 업무 근거로 확인해야 합니다."
        elif answer and any(c.verdict == "unverified" for c in answer.checks):
            cause, certainty, kind = "grader.limit", "hypothesis", "reference"
            reason = "판정하지 못한 검사가 있습니다. 답변 오류와 채점 한계를 구분해야 합니다."
        elif answer and answer.verdict == "failed":
            reason = "평가 기준을 통과하지 못했습니다. 독립 업무 근거로 원인을 확인하세요."
        missing = [] if raw else ["full_execution_evidence"]
        if raw and not raw.get("answers"):
            missing.append("actual_answer_missing")
        if missing:
            certainty = "insufficient_evidence"
        diagnoses.append(
            Diagnosis(
                case_id=case.id,
                case_revision=case.revision,
                question=case.question,
                observations=observation,
                primary_cause=cause,
                certainty=certainty,
                kind=kind,
                rationale=reason,
                missing_evidence=missing,
                evidence_manifest=ref if raw else "",
            )
        )
        if case.id in split.generation:
            # No diagnosis rationale or grader-derived cause is copied here.
            generator.append(
                GeneratorCase(
                    id=case.id,
                    question=case.question,
                    failed=bool(answer and answer.verdict == "failed"),
                    observations=observation,
                )
            )
        for side, response in (
            ("before", result.before if result else None),
            ("after", result.after if result else None),
        ):
            if response is None:
                continue
            try:
                data = (
                    checked_artifact(artifacts, run.project_id, run.id, response.diagnostic_ref)
                    if response.diagnostic_ref
                    else {}
                )
            except ValueError, KeyError:
                data = {}
            if data.get("trace"):
                costs["known"].append(
                    {
                        "case_id": case.id,
                        "side": side,
                        "trace": data["trace"],
                        "child_traces": data.get("child_traces", []),
                    }
                )
            else:
                costs["missing"].append({"case_id": case.id, "side": side})
    costs["scan_bytes"] = run.scanned_bytes
    costs["scan_unknown_bytes"] = run.unknown_bytes + run.reserved_bytes
    costs["model_spent_micros"] = run.model_spent_micros
    costs["model_unknown_micros"] = run.model_unknown_micros + run.model_reserved_micros
    return ImprovementReport(
        run_id=run.id,
        run_revision=run.revision,
        fingerprint=fingerprint(run.model_dump(mode="json")),
        split=split,
        diagnoses=diagnoses,
        generation_cases=generator,
        costs=costs,
    )
