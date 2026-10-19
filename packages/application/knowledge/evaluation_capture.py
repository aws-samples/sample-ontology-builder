"""Keep actual answers before grading. A small reference survives preview truncation."""

import inspect
import json
import logging
from collections.abc import Callable
from contextlib import suppress
from contextvars import ContextVar
from dataclasses import replace
from functools import wraps
from typing import Any

from application.knowledge.evaluation_control import PrivateArtifacts
from application.questions.calculation_reuse import data_revision
from core.model_budget import using_budget
from core.query.answer import Answer
from core.query.execution_trace import Trace, fingerprint, span, tracing

log = logging.getLogger(__name__)
_answers: ContextVar[list[dict[str, Any]] | None] = ContextVar("evaluation_actuals", default=None)
_traces: ContextVar[list[dict[str, Any]] | None] = ContextVar(
    "evaluation_child_traces", default=None
)


def record_child_trace(trace: Trace | dict[str, Any]) -> None:
    traces = _traces.get()
    if traces is not None:
        traces.append(trace.payload() if isinstance(trace, Trace) else trace)


class CaseArtifacts(PrivateArtifacts):
    """Keep this case's nested question traces with its diagnostic evidence."""

    def put_json(self, key: str, body: str) -> None:
        super().put_json(key, body)
        if "/traces/" in key:
            record_child_trace(json.loads(body))


def record_actual(answer: Answer) -> None:
    actuals = _answers.get()
    if actuals is not None:
        actuals.append(answer.model_dump(mode="json"))


def observed_answer(function: Callable[..., Answer], *args: Any, **kwargs: Any) -> Answer:
    with span("evaluation.answer"):
        return function(*args, **kwargs)


def capture_case[**P, R](function: Callable[P, R]) -> Callable[P, R]:
    signature = inspect.signature(function)

    @wraps(function)
    def run(*args: P.args, **kwargs: P.kwargs) -> R:
        bound = signature.bind(*args, **kwargs)
        runner, evaluation, case = (bound.arguments[k] for k in ("runner", "run", "case"))
        candidate = bound.arguments.get("candidate", False)
        trace = Trace(
            {
                "project_id": evaluation.project_id,
                "run_id": evaluation.id,
                "case_id": case.id,
                "side": "after" if candidate else "before",
            }
        )
        token = _answers.set([])
        trace_token = _traces.set([])
        bound.arguments["runner"] = replace(runner, artifacts=CaseArtifacts(runner.artifacts))
        artifacts = runner.artifacts
        while isinstance(artifacts, PrivateArtifacts):
            artifacts = artifacts.source
        cleanup = bound.arguments["control"].diagnostic_cleanup or artifacts.delete

        def data_basis() -> dict:
            try:
                return {s.id: data_revision(s) for s in runner.sources.list(evaluation.project_id)}
            except Exception:
                return {}

        before = data_basis()
        try:
            with tracing(trace), using_budget(bound.arguments["control"]):
                result = function(*bound.args, **bound.kwargs)
            after = data_basis()
            basis = {
                key: before.get(key) if before.get(key) == after.get(key) else None
                for key in before.keys() | after.keys()
            }
            body = {
                "schema": 1,
                "project_id": evaluation.project_id,
                "run_id": evaluation.id,
                "case_id": case.id,
                "case_revision": case.revision,
                "side": trace.identity["side"],
                "base_version": evaluation.base_version,
                "runtime": evaluation.runtime,
                "pins": bound.arguments["pins"].model_dump(mode="json"),
                "actor": {"user": evaluation.requested_by, "scope": "EVERYTHING"},
                "data_basis": basis,
                "answers": _answers.get(),
                "trace": trace.payload(),
                "child_traces": _traces.get(),
                "full_result_preserved": False,  # Answer itself can have a display row cap.
            }
            ref = (
                f"projects/{evaluation.project_id}/reference-evaluations/{evaluation.id}/"
                f"diagnostics/{fingerprint(body)}.json"
            )
            try:
                if runner.project_open(evaluation.project_id):
                    artifacts.put_json(ref, json.dumps(body, ensure_ascii=False))
                    if runner.project_open(evaluation.project_id):
                        result.diagnostic_ref = ref
                    else:
                        cleanup(ref)
            except Exception:
                with suppress(Exception):
                    cleanup(ref)
                log.exception(
                    "evaluation.diagnostic_missing run=%s case=%s", evaluation.id, case.id
                )
            return result
        finally:
            _answers.reset(token)
            _traces.reset(trace_token)

    return run
