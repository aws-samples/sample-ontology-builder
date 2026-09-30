"""How long each job may run, and a job past it read as failed.

A job ends by writing its end: the worker writes the answer, the state machine's last
task writes the run. A worker cut off by its timeout or its memory, a state machine
timed out or stopped, or a failure task that fails itself writes nothing, and the record
stays running: the source could never be analyzed again, nor the document, the CSV
source or the project deleted.

Every deadline is longer than the platform lets the job live: the worker Lambda's
timeout (it retries no async invoke) counted from when the worker began the question,
the state machines' own timeout from when the run, import or analysis started. A job
read past it has stopped for certain. Read past it, the record is failed with
DEADLINE_PASSED: where it is shown, and by every check that waits for it to end. An
invoke that waited in Lambda's queue past its deadline reads failed to the worker too,
which then does not answer it. A document never completed after its upload URL expired
can never be: it is failed too.

What is stored is not written, and still says running. Read without Overdue (as the
API, the question worker and the steward read it) it says so: the analysis, CSV and
document pipelines read their own record (within its deadline, as they run),
scripts/knoria_ops.py and rollback_check.py read it as stored.
"""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from knoria_api.analysis_store import AnalysisRun
from knoria_api.question_store import Question
from knoria_api.source_store import CsvConfig, Source
from knoria_core.documents.model import Document

# The platform's limits, as the infra sets them (infra test: stacks.test.ts).
WORKER_TIMEOUT_SECONDS = 900  # the AnalysisWorker Lambda: questions and comparisons
API_TIMEOUT_SECONDS = 29  # the API Lambda: a request, as a knowledge change's decision
PIPELINE_TIMEOUT_SECONDS = 7200  # every state machine: analysis, CSV import, documents

QUESTION_DEADLINE = timedelta(seconds=WORKER_TIMEOUT_SECONDS) + timedelta(minutes=1)
PIPELINE_DEADLINE = timedelta(seconds=PIPELINE_TIMEOUT_SECONDS) + timedelta(minutes=10)
# A document's upload URL lasts an hour (documents.URL_TTL_S).
UPLOAD_DEADLINE = timedelta(hours=1) + timedelta(minutes=10)

# The error of a job read past its deadline, and of one that could not be started: codes
# the screen says in its own words.
DEADLINE_PASSED = "job.deadline_passed"
START_FAILED = "job.start_failed"


def _past(since: datetime, deadline: timedelta, now: datetime) -> bool:
    return now - since > deadline


def question(found: Question, now: datetime) -> Question:
    """The question, and its comparison through the other engine, failed when past."""
    since = found.started_at or found.asked_at
    if found.status == "running" and _past(since, QUESTION_DEADLINE, now):
        found = found.model_copy(
            update={"status": "failed", "error": DEADLINE_PASSED, "stage": "", "step": ""}
        )
    compared = found.ontop
    if compared is not None and compared.status == "running":
        since = compared.started_at or found.finished_at or found.asked_at
        if _past(since, QUESTION_DEADLINE, now):
            found = found.model_copy(
                update={
                    "ontop": compared.model_copy(
                        update={"status": "failed", "message": DEADLINE_PASSED}
                    )
                }
            )
    return found


def run(found: AnalysisRun, now: datetime) -> AnalysisRun:
    if found.status == "running" and _past(found.started_at, PIPELINE_DEADLINE, now):
        return found.model_copy(update={"status": "failed", "error": DEADLINE_PASSED})
    return found


def document(found: Document, now: datetime) -> Document:
    """A document processing past its deadline, or never completed after its upload."""
    since = found.started_at or found.uploaded_at
    processing = found.status == "processing" and _past(since, PIPELINE_DEADLINE, now)
    unfinished = found.status == "uploaded" and _past(found.uploaded_at, UPLOAD_DEADLINE, now)
    if processing or unfinished:
        return found.model_copy(update={"status": "failed", "error": DEADLINE_PASSED})
    return found


def source(found: Source, now: datetime) -> Source:
    """A CSV source importing past its deadline, with the tables it was importing."""
    if found.status == "importing" and _past(found.updated_at, PIPELINE_DEADLINE, now):
        return failed_import(found, DEADLINE_PASSED)
    return found


def failed_import(found: Source, error: str) -> Source:
    """`found` failed with `error`, and each table it was importing."""
    update: dict[str, Any] = {"status": "failed", "last_error": error}
    if isinstance(found.config, CsvConfig):
        tables = [
            t.model_copy(update={"status": "failed", "error": error})
            if t.status == "importing"
            else t
            for t in found.config.tables
        ]
        update["config"] = found.config.model_copy(update={"tables": tables})
    return found.model_copy(update=update)


class Overdue:
    """`repository`, each record it reads (`reads`) as `settle` finds it now: past its
    deadline, failed. Everything else is the repository's own.

    What it settles is not written back, on purpose. The repositories' puts are
    unconditional, so a write-back would race a result that came late after all
    (test_what_is_read_through_overdue_is_settled_and_what_is_stored_is_not): written
    between the read and the put, it would be overwritten as failed, and lost in silence.
    The readers of stored records read through it instead (scripts/knoria_ops.py,
    rollback_to.running_candidates). Once puts can be conditional, a guarded write-back
    is possible: ConditionExpression status = running AND started_at = the one read."""

    def __init__(
        self,
        repository: Any,
        settle: Callable[[Any, datetime], Any],
        reads: tuple[str, ...] = ("get", "list", "in_conversation"),
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._repository = repository
        self._settle = settle
        self._reads = reads
        self._clock = clock

    def __getattr__(self, name: str) -> Any:
        found = getattr(self._repository, name)
        if name not in self._reads:
            return found

        def read(*args: Any, **kwargs: Any) -> Any:
            got = found(*args, **kwargs)
            now = self._clock()
            if isinstance(got, list):
                return [self._settle(item, now) for item in got]
            return None if got is None else self._settle(got, now)

        return read
