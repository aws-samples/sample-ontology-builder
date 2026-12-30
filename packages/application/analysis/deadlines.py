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

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from application.analysis.analysis_store import AnalysisRun
from application.projects.source_store import CsvConfig, Source, as_before
from application.questions.question_store import Question
from core.documents.model import Document
from core.query.answer import MOST_PARTS

# The platform's limits, as the infra sets them (infra test: stacks.test.ts).
WORKER_TIMEOUT_SECONDS = 900  # the AnalysisWorker Lambda: questions and comparisons
API_TIMEOUT_SECONDS = 29  # the API Lambda: a request, as a knowledge change's decision
PIPELINE_TIMEOUT_SECONDS = 7200  # one analysis, CSV import or document
# One stage of a collection import (preparing it, queuing its documents, finishing it):
# a worker run or two (app-stack.ts DocumentCollection).
COLLECTION_TIMEOUT_SECONDS = 3600
# One turn of the analysis queue: a document's analysis and the turn's own begin and end
# (app-stack.ts DocumentQueue).
QUEUE_TURN_TIMEOUT_SECONDS = 9000
# How long a document may wait its turn in the analysis queue: the queue's own message
# retention (SQS's most, 14 days). Documents are analyzed one at a time, so a
# collection's analysis lasts as long as its documents' turns.
QUEUE_TIMEOUT_SECONDS = 1209600
# An analysis's link and its publish, each run again while it says "continue"
# (round_reads.py), one worker invocation a round: this many rounds at most of each. Both
# fit the pipeline's timeout with a quarter hour left for the stages around them (prepare,
# profile, interpret, the graph, finalize), as one link and six publish rounds did before
# the link ran in rounds.
LINK_ROUNDS = 2
PUBLISH_ROUNDS = 5
# A web source's crawl, one worker invocation a round (application.documents.web_sources:
# each round fetches for WEB_ROUND_SECONDS, then writes what it fetched): this many rounds
# at most, within the collection machine's run beside the import's own stages.
WEB_ROUNDS = 3
WEB_ROUND_SECONDS = 600
# Its summary, a round a run likewise: sections summarized until the round's time is up.
WEB_SUMMARY_ROUNDS = 3

QUESTION_DEADLINE = timedelta(seconds=WORKER_TIMEOUT_SECONDS) + timedelta(minutes=1)
# A split question's parts answered at once: this many, or more where the deployment says so
# (Settings.parts_at_once); one question asks the model no more at a time than that many
# questions would. Each part is its own worker run, and one waiting its turn is started
# when any part before it ends.
PARTS_AT_ONCE = 2
# A part not yet handed to a run waits, from its question's asking, for its question's
# run and each turn of the parts before it: its deadline is that many runs and its own.
PART_WAITING_DEADLINE = QUESTION_DEADLINE * (2 + (MOST_PARTS - 1) // PARTS_AT_ONCE)
PIPELINE_DEADLINE = timedelta(seconds=PIPELINE_TIMEOUT_SECONDS) + timedelta(minutes=10)
QUEUE_DEADLINE = timedelta(seconds=QUEUE_TIMEOUT_SECONDS) + timedelta(minutes=10)
# A document's upload URL lasts an hour (documents.URL_TTL_S).
UPLOAD_DEADLINE = timedelta(hours=1) + timedelta(minutes=10)

# The error of a job read past its deadline, and of one that could not be started: codes
# the screen says in its own words.
DEADLINE_PASSED = "job.deadline_passed"
START_FAILED = "job.start_failed"
# A queued document whose collection import was cancelled or failed before its turn.
CANCELLED = "job.cancelled"
# A queued document whose import's model spend reached its budget before its turn: not
# read; the documents read before it are kept and published.
BUDGET_REACHED = "job.budget_reached"

log = logging.getLogger(__name__)


def _past(since: datetime, deadline: timedelta, now: datetime) -> bool:
    return now - since > deadline


def question(found: Question, now: datetime) -> Question:
    """The question, its comparison through the other engine and the file of its whole result,
    each failed when past."""
    since = found.started_at or found.asked_at
    waiting = found.parent_id and found.started_at is None  # a part not yet handed on
    deadline = PART_WAITING_DEADLINE if waiting else QUESTION_DEADLINE
    if waiting and found.part_index is not None:
        deadline = max(
            PART_WAITING_DEADLINE,
            QUESTION_DEADLINE * (2 + found.part_index // PARTS_AT_ONCE),
        )
    if found.status == "running" and _past(since, deadline, now):
        found = found.model_copy(
            update={
                "status": "failed",
                "error": DEADLINE_PASSED,
                "stage": "",
                "step": "",
                "tried": [],
                "pending_calculation": None,
                "calculation_preview": None,
            }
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
    whole = found.full_result
    making = whole is not None and whole.status == "running"
    if whole is not None and making and _past(whole.started_at, QUESTION_DEADLINE, now):
        ended = {"status": "failed", "error": DEADLINE_PASSED, "ended_at": now}
        found = found.model_copy(update={"full_result": whole.model_copy(update=ended)})
    return found


def run(found: AnalysisRun, now: datetime) -> AnalysisRun:
    if found.status == "running" and _past(found.started_at, PIPELINE_DEADLINE, now):
        return found.model_copy(update={"status": "failed", "error": DEADLINE_PASSED})
    return found


def document(found: Document, now: datetime) -> Document:
    """A document processing past its deadline, or never completed after its upload."""
    since = found.started_at or found.uploaded_at
    # Waiting its turn, it has not begun: its deadline is the queue's.
    deadline = PIPELINE_DEADLINE if found.queue_ticket is None else QUEUE_DEADLINE
    processing = found.status == "processing" and _past(since, deadline, now)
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
            # A table imported again stays as it was, in the warehouse and the knowledge
            # (csv_import.CsvImportPipeline._reimported reads which one is there).
            as_before(t)
            if t.replaces
            else t.model_copy(update={"status": "failed", "error": error})
            if t.status == "importing"
            else t
            for t in found.config.tables
        ]
        if any(t.replaces for t in found.config.tables) and found.capture:
            update["status"] = "ready"
        update["config"] = found.config.model_copy(update={"tables": tables})
    return found.model_copy(update=update)


class Overdue:
    """`repository`, each record it reads (`reads`) as `settle` finds it now: past its
    deadline, failed. Everything else is the repository's own.

    `keep`: what it settles is written back too, guarded (the repository's
    settle_overdue: a question by the rev read, a run or a document by the status and
    start read), so a result that came late between the read and the write is not taken
    back as failed. Only where the role writes those records (the API, the worker); a
    reader whose role does not (the steward, an operator's script) reads without."""

    def __init__(
        self,
        repository: Any,
        settle: Callable[[Any, datetime], Any],
        reads: tuple[str, ...] = ("get", "get_many", "list", "in_conversation"),
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        keep: bool = False,
    ) -> None:
        self._repository = repository
        self._settle = settle
        self._reads = reads
        self._clock = clock
        self._keep = keep

    def __getattr__(self, name: str) -> Any:
        found = getattr(self._repository, name)
        if name not in self._reads:
            return found

        def read(*args: Any, **kwargs: Any) -> Any:
            got = found(*args, **kwargs)
            now = self._clock()
            if isinstance(got, list):
                return [self._settled(item, now) for item in got]
            return None if got is None else self._settled(got, now)

        return read

    def _settled(self, item: Any, now: datetime) -> Any:
        settled = self._settle(item, now)
        if settled is item or not self._keep:
            return settled
        kind = type(item).__name__
        try:
            if not self._repository.settle_overdue(item, settled):
                log.info("overdue.raced kind=%s", kind)  # a result came late: read it next
        except Exception as error:
            # Kept or not, the read is what it settled: a write-back never fails a read.
            log.warning("overdue.keep_failed kind=%s error=%s", kind, type(error).__name__)
        return settled
