"""Durable scan accounting: only dispatched reads with unknown billing lock retries."""

import fcntl
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import Lock
from typing import IO, Any
from uuid import uuid4

from application.knowledge.identifier_verification import MigrationVerification


class BudgetLedger:
    def __init__(self, stream: IO[str], state: dict[str, Any]):
        self.stream, self.state = stream, state
        self.remaining = state["limit_bytes"] - state["used_bytes"]
        self.lock = Lock()
        self.reported = 0
        self.state.setdefault("reads", {})

    def write(self) -> None:
        self.stream.seek(0)
        json.dump(self.state, self.stream, indent=2)
        self.stream.truncate()
        self.stream.flush()
        os.fsync(self.stream.fileno())

    def settle(self, report: MigrationVerification) -> None:
        actual = sum(result.scanned_bytes for result in report.results)
        # Reads were checkpointed individually, even if verify later failed to save its report.
        # A mismatch needs reconciliation; never free unknown work from a partial report.
        if actual != self.reported:
            self.state["pending"] = True
        self.state["runs"].append(
            {
                "project": report.project_id,
                "verification": report.key,
                "reported_bytes": actual,
                "unknown_billing": self.state["pending"],
            }
        )
        self.write()

    def begin_read(self) -> str:
        with self.lock:
            ticket = uuid4().hex
            self.state["reads"][ticket] = {"status": "pending", "scanned_bytes": 0}
            self.state["pending"] = True
            self.write()
            return ticket

    def finish_read(self, ticket: str, scanned: int, *, known: bool) -> None:
        with self.lock:
            record = self.state["reads"][ticket]
            if record["status"] != "pending":
                raise ValueError("A read can only be settled once")
            if scanned < 0:
                scanned, known = 0, False
            record.update(status="known" if known else "unknown", scanned_bytes=scanned)
            self.state["used_bytes"] += scanned
            self.reported += scanned
            self.state["pending"] = any(
                read["status"] != "known" for read in self.state["reads"].values()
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
        ledger.write()
        yield ledger
