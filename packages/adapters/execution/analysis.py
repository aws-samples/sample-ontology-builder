"""An analysis run on Step Functions, and a source's queries run in the worker Lambda
(application.analysis.analysis's Starter, QueryFactory and ScopedQuery)."""

import json
from collections.abc import Callable

import boto3

from adapters.execution import lambdas
from adapters.warehouse.analysis import _within
from application.analysis.analysis import QueryFactory, ScopedQuery, Stop, run_ids
from application.analysis.analysis_store import (
    AnalysisRun,
)
from application.projects.source_store import Source
from core.analysis.athena import (
    QueryFailed,
    QueryResult,
    ScanStopped,
)
from core.stopping import Cancelled

# Who runs each AWS call made here (packages/adapters/tests/test_aws_calls.py).
RUNS_AS = {
    "StepFunctionsStarter": ("api",),
}


def worker_scoped_query(function_name: str, max_scanned_bytes: int | None = None) -> ScopedQuery:
    """scoped_query, run in the worker (the API's own role cannot reach customer accounts)."""
    run = worker_query(function_name, max_scanned_bytes)

    def factory(
        source: Source,
        policy: str,
        asked: int | None = None,
        /,
        *,
        stop: Stop | None = None,
        timeout_s: float | None = None,
    ) -> Callable[[str], QueryResult]:
        return run(source, lambda _: None, asked, policy, stop=stop, timeout_s=timeout_s)

    return factory


def worker_query(
    function_name: str,
    max_scanned_bytes: int | None = None,
    *,
    expected_catalog: str | None = None,
) -> QueryFactory:
    """source_query, run in the worker: the API's own role cannot reach customer accounts.
    A query for a question (`stop`) names it: the worker reads whether it was stopped."""

    def factory(
        source: Source,
        consume: Callable[[int], None],
        asked: int | None = None,
        policy: str | None = None,
        /,
        *,
        stop: Stop | None = None,
        timeout_s: float | None = None,
    ) -> Callable[[str], QueryResult]:
        def query(sql: str) -> QueryResult:
            body = lambdas.call(
                function_name,
                {
                    "action": "source_query",
                    "project_id": source.project_id,
                    "source_id": source.id,
                    "sql": sql,
                    "max_scanned_bytes": _within(max_scanned_bytes, asked),
                    **({"policy": policy} if policy else {}),
                    **({"question_id": stop.question_id} if stop is not None else {}),
                    **({"timeout_s": timeout_s} if timeout_s is not None else {}),
                    **(
                        {"expected_catalog": expected_catalog}
                        if expected_catalog is not None
                        else {}
                    ),
                },
                read_timeout=300,
            )
            if body.get("cancelled"):  # its question stopped: billed though it answered nothing
                consume(body.get("scanned_bytes", 0))
                raise Cancelled(
                    body.get("scanned_bytes", 0), billing_known=body.get("billing_known", False)
                )
            if "failed" in body:
                if "stopped_bytes" in body:  # stopped at its cap: billed though it answered nothing
                    consume(body["stopped_bytes"])
                    raise ScanStopped(
                        body["failed"],
                        body["stopped_bytes"],
                        billing_known=body.get("billing_known", False),
                    )
                # Failed or stopped at its time: what it scanned is billed too.
                billed = body.get("scanned_bytes", 0)
                consume(billed)
                # A worker of an earlier release says no kind: read from its words.
                raise QueryFailed(
                    body["failed"],
                    transient=body.get("transient"),
                    scanned_bytes=billed,
                    billing_known=body.get("billing_known", False),
                )
            result = QueryResult(
                body["columns"],
                body["rows"],
                body["scanned_bytes"],
                truncated=body.get("truncated", False),
                # Absent from a worker before types were said: none.
                types=tuple(body.get("types", ())),
                billing_known=body.get("billing_known") is True,
            )
            consume(result.scanned_bytes)
            return result

        return query

    return factory


class StepFunctionsStarter:
    def __init__(self, state_machine_arn: str) -> None:
        self._arn = state_machine_arn
        self._sfn = boto3.client("stepfunctions")

    def start(self, run: AnalysisRun) -> None:
        self._sfn.start_execution(
            stateMachineArn=self._arn, name=run.id, input=json.dumps(run_ids(run))
        )
