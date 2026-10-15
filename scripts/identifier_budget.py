"""One local scan budget across projects and retries; an interrupted run stays charged."""

import fcntl
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO, Any

from application.knowledge.identifier_verification import MigrationVerification


class BudgetLedger:
    def __init__(self, stream: IO[str], state: dict[str, Any]):
        self.stream, self.state = stream, state
        self.remaining = state["limit_bytes"] - state["used_bytes"]

    def write(self) -> None:
        self.stream.seek(0)
        json.dump(self.state, self.stream, indent=2)
        self.stream.truncate()
        self.stream.flush()
        os.fsync(self.stream.fileno())

    def settle(self, report: MigrationVerification) -> None:
        actual = sum(result.scanned_bytes for result in report.results)
        uncertain = any(result.outcome == "error" for result in report.results)
        self.state["used_bytes"] += max(self.remaining, actual) if uncertain else actual
        self.state["pending"] = False
        self.state["runs"].append(
            {
                "project": report.project_id,
                "verification": report.key,
                "reported_bytes": actual,
                "unknown_billing": uncertain,
            }
        )
        self.write()


@contextmanager
def verification_budget(path: Path, limit: int, initial_spent: int = 0) -> Iterator[BudgetLedger]:
    if limit <= 0 or not 0 <= initial_spent < limit:
        raise ValueError("The initial spend must fit the positive global budget")
    path.parent.mkdir(parents=True, exist_ok=True)
    with os.fdopen(os.open(path, os.O_CREAT | os.O_RDWR, 0o600), "r+") as stream:
        # Separate CLI processes cannot each spend the same remaining global budget.
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        stream.seek(0)
        text = stream.read()
        state = (
            json.loads(text)
            if text
            else {
                "limit_bytes": limit,
                "used_bytes": initial_spent,
                "pending": False,
                "runs": [],
            }
        )
        if (
            state["limit_bytes"] != limit
            or state["pending"]
            or not isinstance(state["used_bytes"], int)
            or not 0 <= state["used_bytes"] < limit
        ):
            raise ValueError(
                "Budget changed, exhausted, or a previous run needs billing reconciliation"
            )
        ledger = BudgetLedger(stream, state)
        state["pending"] = True
        ledger.write()  # Written before the first query; do not refund unknown work.
        yield ledger
        if state["pending"]:
            raise RuntimeError("Verification did not settle its scan budget")
