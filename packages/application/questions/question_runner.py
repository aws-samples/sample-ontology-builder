"""A question answered: the knowledge its asker sees, the paths in turn (QuerySpec, Ontop,
SQL the model writes), each step shown as it runs, the answer and its parts kept.
"""

import contextvars
import json
import logging
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from copy import copy
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from functools import partial
from typing import Any

from application.analysis.analysis import QueryFactory, ScopedQuery, Stop
from application.analysis.deadlines import PARTS_AT_ONCE, QUESTION_DEADLINE, START_FAILED
from application.artifacts import ArtifactStore
from application.knowledge.change_store import ChangeRepository, InMemoryChangeRepository
from application.knowledge.knowledge_search import KnowledgeSearch, hidden
from application.knowledge.knowledge_store import (
    KnowledgeRepository,
    find_version,
    load_snapshot,
    same_knowledge,
)
from application.knowledge.views import spoken_of, view_of, words_in
from application.projects.document_access import sources_of
from application.projects.source_context_objects import load_revisions
from application.projects.source_store import SourceRepository
from application.questions import answer_metrics, cost_metrics
from application.questions.answer_scope import (
    QuestionReads,
    Relations,
    field_receipts,
    lazily,
    read_of,
    within_scope,
)
from application.questions.calculation_reuse import CalculationReuse, reusing
from application.questions.conversation_state import (
    chosen_of,
    defined_in_conversation,
    entity_replies,
    history_of,
    metric_reply_of,
    previous_of,
    unanswered_before,
    with_documents,
)
from application.questions.evidence import EarlyEvidence, Evidence, partial_note
from application.questions.execution_trace import keep as keep_trace
from application.questions.local_time import LOCAL_ZONE
from application.questions.newest_data import NewestData, _with_newest, _with_unmeasured
from application.questions.ontop_guard import guarded, ontop_turn, skipping
from application.questions.paths import Translate, sparql_path
from application.questions.pins import Pins, pinned
from application.questions.question_models import Picked, picked
from application.questions.question_store import (
    AnsweredScope,
    KnowledgeAdded,
    LeaseLost,
    PlannedCalculation,
    Question,
    QuestionChanged,
    QuestionRepository,
    QuestionSpend,
    RunLease,
    claim,
    holds,
    new_id,
    planned_of,
    update,
    with_progress,
)
from application.questions.question_terms import (
    TermLearning,
    answered_words,
    as_offered,
    still_asked,
)
from application.questions.scoped_sql import Billed, later_sql
from application.questions.verified_examples import (
    Asker,
    Current,
    Deadline,
    ExampleIndex,
    Once,
    PickedCases,
    Picking,
    Reader,
    VerifiedExamples,
    ending_picks,
    on_linked,
    picked_now,
    picking,
    sql_examples,
    worked,
)
from application.questions.verified_reference import asked_on
from application.questions.verified_store import (
    InMemoryVerifiedRepository,
    VerifiedQuery,
    VerifiedRepository,
)
from application.refusals import Refused
from core.documents.model import Document
from core.knowledge.document_definitions import (
    DocumentDefinition,
    as_shown,
    documents_in,
    held_in_view,
    read_unread,
)
from core.knowledge.edit import TermAdd, apply_changes
from core.knowledge.model import KnowledgeSnapshot, TermKnowledge
from core.knowledge.steward import Check, MeasureInput, measure
from core.knowledge.wording import Words, as_read, read_in
from core.query import asked_words, linking
from core.query.alike_tables import selected_scope
from core.query.answer import MOST_PARTS, Answer, answer, as_parts, early_choice, early_missing
from core.query.asker import asked_as_person
from core.query.choices import decision_key
from core.query.chosen_relationship import Chosen, chosen_by_asker
from core.query.definition_choice import words_to_find_by
from core.query.definitions_read import field_sources
from core.query.direct import answer_directly
from core.query.engines import DEFAULT_ENGINE, ReplayEngine, SpecEngine, spec_engine
from core.query.execution_trace import Trace, annotate, fingerprint, mark, span, tracing
from core.query.explore import Explore, Limits
from core.query.firewall import EVERYTHING, DataScope
from core.query.lean import Lean
from core.query.metric_choice import metric_reply
from core.query.notes import Note
from core.query.path import Fallthrough, Path, PathAnswer, PathRun, StatedPeriod
from core.query.previous_answer import (
    following,
    preferred,
    previous_answer,
    unanswered_words,
)
from core.query.repeated_rows import computed_whole
from core.query.requested_entity import entity_reply_words
from core.query.row_scope import unheld
from core.query.scope_selection import scope_selection, selected_parts
from core.query.seeds import Seeds
from core.query.service_choice import asked_by_person
from core.query.spec import Condition, ConditionTree, QuerySpec
from core.query.spec_running import hearing_plans, hearing_specs
from core.query.table_pick_cache import TablePickCache
from core.query.told_parts import replies_of
from core.query.whose_ids import answers_beside
from core.query.worked_examples import WorkedExample, showing
from core.response_language import ResponseLanguage, ResponseLanguageClient
from core.source_context.field_descriptions import SourceWords, with_field_descriptions
from core.source_context.project import runtime_view
from core.sources import scope_policy
from core.stopping import Cancelled, SetAside, Spent, StoppedClient, setting_aside
from core.stopping import check as check_stopped

log = logging.getLogger(__name__)
# An answer's write, read again as often as others write between: the paths it took
# cost more than waiting (a person's edit reads again the store's three times).
FINISH_TRIES = 6

# A later path starts only this long after the question began to be answered: one more
# model call's every try (adapters.models.bedrock.QUESTION_CONFIG) still fits in the worker's 900 s.
LATER_PATHS_BY = 480

# A run's lease on the question it answers (question_store.claim) holds as long as the
# question may run (deadlines.QUESTION_DEADLINE, from the same moment, its claim): no
# run outlives it, and a question still running past it reads failed where Overdue
# reads it; read without, it is claimed again.
RUN_HOLDS = QUESTION_DEADLINE

# A split question answers its first parts in its own run (parts_here) only when it was
# split within this: a part has what is left of the run's time there, and a later path of
# its own begun as late as LATER_PATHS_BY still fits in it.
PARTS_HERE_WITHIN = timedelta(seconds=60)

# How many answers of its conversation a question's ids are held to, beside those of its own
# request's other parts (_beside): the newest.
ANSWERS_BEFORE = 4

# What a delivery of a question another run holds says: nothing run, nothing started.
HELD = "held"

# A linked question's statuses that may be its tables' fault: linked once more, wider.
# The attribute a failure of _answer carries what the question spent on (tokens, bytes).
SPENT = "knoria_spent"

_LINKING_MISSES = {"not_answerable", "needs_clarification", "failed"}
# The QuerySpec's refusals of a relationship it cannot write: several routes it did not
# choose between, or one that is no relationship of the knowledge (answer._ambiguous_path).
_ROUTE_REFUSED = frozenset({"path.ambiguous", "path.invalid"})

# How long a project's document definitions read for its questions are kept at most, while
# their source's revision stays the one they were read at (_definitions_held): a bound for a
# write whose revision never moved (the process writing it gone between the two).
DEFINITIONS_KEPT_S = 30.0
# How long a run waits, once its question is kept, for its model calls still answered (a
# reading of its cases past their time, verified_examples.Deadline) to bill them to it: a
# call's own bound and more (adapters/models/bedrock.QUESTION_CONFIG: 120 s, three tries).
LATE_CALLS_S = 400.0

# What a stopped question says (its error, its answer's message), in the person's words.
CANCELLED = "질문을 중지했습니다."

# Who watches a question being answered: told the path now trying, its step and the
# paths tried before it (stage, step, tried), each time they change, as the question's
# record is (the answerer streams them).
Watch = Callable[[dict[str, Any]], None]


# How long a question waits for the knowledge search before it is linked without it.
KNOWLEDGE_SEARCH_S = 3.0
# What a model had read of the documents, where nothing tells which: one nobody can name.
UNREAD = frozenset({"document:"})
_SEARCHES = ThreadPoolExecutor(max_workers=4, thread_name_prefix="knowledge-search")


@dataclass
class QuestionRunner(TermLearning, NewestData):
    questions: QuestionRepository
    knowledge: KnowledgeRepository
    artifacts: ArtifactStore
    sources: SourceRepository
    model_id: str
    # The model client its calls go through, as the app assembles it (adapters.models.bedrock
    # question_client: bounded waits, adaptive retries; or a test's own).
    model_client: Callable[[], Any] = field(kw_only=True)
    # Shared by this runner's shallow per-model/per-language views; every entry is
    # separately keyed by exact provider request, project and current permission scope.
    table_pick_cache: TablePickCache | None = field(
        default_factory=TablePickCache, repr=False, compare=False, kw_only=True
    )
    # The models a person may pick for a question beside model_id, the default
    # (Settings.model_choices); a question names its own (Question.model_id).
    models: tuple[str, ...] = ()
    # Where its SQL runs, as the app assembles it (adapters.warehouse.analysis source_query or
    # capped_query, adapters.execution.analysis worker_query, or a test's own).
    query_factory: QueryFactory = field(kw_only=True)
    # A scoped person's SQL is run in a session held to their tables by the engine
    # (core.sources.scope_policy): our firewall's check, and AWS's beside it.
    # None: the firewall's alone (locally, in tests).
    scoped_query: ScopedQuery | None = None
    # Each capture's tables and where their data lies, read once (a catalog is immutable).
    _places: dict[str, list[scope_policy.Located]] = field(default_factory=dict)
    # Where a word someone taught waits for review.
    changes: ChangeRepository = field(default_factory=InMemoryChangeRepository)
    # What of the data each member may read: (project, user) -> scope.
    scopes: Callable[[str, str], DataScope] = lambda _project, _user: EVERYTHING
    # SPARQL -> SQL through Ontop, where it is deployed: the path after the QuerySpec.
    translate: Translate | None = None
    # A turn whose Ontop translation failed on Ontop's side asks it nothing more
    # (ontop_guard.py); off: every question asks it.
    ontop_skip_after_error: bool = True
    # Questions answered and confirmed, with their SQL: examples for SQL the model writes.
    verified: VerifiedRepository = field(default_factory=InMemoryVerifiedRepository)
    # Whether a question the earlier paths cannot answer goes on to SQL the model writes.
    direct: bool = True
    # Whether an answer the QuerySpec gave is read once more against its question.
    review: bool = True
    # Whether a question back its writer asks is read once more by it before the person is
    # asked (core.query.second_look, settings.second_look).
    second_look: bool = False
    # Who writes the QuerySpec (core.query.engines).
    spec_engine: str = DEFAULT_ENGINE
    membership_writes: bool = False
    # Whether a question asking independent computations is answered as its parts
    # (Settings.split_questions); off: it is not answered, its parts named.
    split_questions: bool = False
    # How a part is started as a question of its own (the worker invokes itself); None:
    # answered here (local development and tests).
    start_part: Callable[[Question], None] | None = None
    # How many parts are answered at once (Settings.parts_at_once): the rest wait for one
    # to end.
    parts_at_once: int = PARTS_AT_ONCE
    # With start_part: whether a split question's first parts are answered in its own run,
    # at once, on threads of their own (Settings.parts_here). Each waits on models and
    # queries and needs little of the process, while a run of its own first waited for one
    # to start (4 to 7 s where none was idle). The parts after them are runs of their own.
    parts_here: bool = False
    # Without start_part: the parts answered here parts_at_once at a time, each line in a
    # thread of its own, as the worker runs them (an evaluation measures what the product
    # does); off: one after another (local development and tests).
    parts_together: bool = False
    # What the documents say about an answer, from the graph; None: no graph here.
    evidence: Evidence | None = None
    # What the documents state about the question and its tables, read before it is
    # written (adapters.execution.evidence.graph_rules): (project, snapshot, tables best
    # first, what is asked: the question, then the one it follows) -> rules. None: written
    # without them.
    graph_rules: (
        Callable[[str, KnowledgeSnapshot, list[str], Sequence[str]], list[dict[str, str]]] | None
    ) = None
    # The rules of a document the question names, as what its name means
    # (adapters.execution.named_rules, settings.named_rules): (project, snapshot, question)
    # -> definitions. None: a document's name means nothing of its own.
    named_rules: Callable[[str, KnowledgeSnapshot, str], list[DocumentDefinition]] | None = None
    # Whether the question's project is not deleted: its answer is not written after it.
    project_open: Callable[[str], bool] = lambda _project: True
    # The knowledge version questions are read with; None: the active one. Another is
    # an operator's (a candidate evaluated before it is promoted): see `at`.
    version: int | None = None
    # The documents' definitions of words the data defines otherwise, undecided
    # (application/knowledge/document_definitions.pending): a whole-data reader's
    # question saying one is asked which it means. None here: none read.
    definitions: Callable[[str], list[DocumentDefinition]] | None = None
    # The project's documents that may be read now (VisibleDocuments.list): whose words a
    # question's model may have been given beside the knowledge's (read_by). None: not known
    # here, and what such a model wrote is taken to be in any document's.
    documents: Callable[[str], Iterable[Document]] | None = None
    field_dictionaries: (
        Callable[
            [KnowledgeSnapshot, KnowledgeSnapshot, str | None, DataScope],
            dict[tuple[str, str], set[SourceWords]],
        ]
        | None
    ) = None
    # What moves whenever `definitions` may read otherwise, read as it is now in any process
    # (document_definitions.pending_revision); None: none to read, and they are read anew
    # each time a question reads them.
    definitions_revision: Callable[[str], object] | None = None
    # Each project's read of them, at the revision it was read at: a question reads its
    # knowledge more than once (a part, a later path, a reply, its cases checked), not the
    # registry each time, while nothing of it moved.
    _definitions_read: dict[str, tuple[float, object, list[DocumentDefinition]]] = field(
        default_factory=dict, repr=False
    )
    # Whether its runs are said in the operational metrics (each answer's cost and time,
    # cost_metrics and answer_metrics); off: its owner says them (a private evaluation
    # counts every model call of an answer and says it once, as evaluation).
    operational: bool = True
    # The knowledge index (knowledge_search.py): searched for a question's items when its
    # tables are linked; None: linked by approved names and BM25 alone.
    knowledge_search: KnowledgeSearch | None = None
    # Asks for the index to be brought to a project's active version (a worker run of
    # its own); None: where this runs cannot, and an operator does (knoria_ops).
    request_index: Callable[[str], None] | None = None
    # "all": every question sent a selection of the knowledge, not only those past the
    # target (settings.knowledge_selection).
    select_always: bool = False
    # Lean linking for the first try (settings.knowledge_linking); a retry links wide.
    lean_linking: bool = False
    # Whether the later paths are asked for less (core.query.lean, settings.lean_paths).
    lean_paths: bool = False
    # Whether the model writing the SQL itself is told what the analysis found of what its
    # catalog names (core.query.findings, settings.sql_findings); one that may look always is.
    sql_findings: bool = False
    # How far the model writing the SQL itself may look at the data first (core.query.explore,
    # settings.explore_sql); None: it writes at once.
    explore: Limits | None = None
    # What those looks and its final SQL may scan in all: one query's limit where it runs
    # (settings.question_scan_limit_bytes); None: each query within that limit alone.
    explore_scan_bytes: int | None = None
    # The client of its calls, whose answers are waited for longer (adapters.models.bedrock
    # exploring_client); None: model_client.
    patient_client: Callable[[], Any] | None = None
    _index_requested: dict[str, int] = field(default_factory=dict, repr=False)

    def at(self, version: int | None) -> QuestionRunner:
        """This runner over knowledge version `version` (None: the active one)."""
        return replace(self, version=version)

    @property
    def choices(self) -> tuple[str, ...]:
        """The models a question may be answered with: the default first."""
        return (self.model_id, *(m for m in self.models if m != self.model_id))

    def pick(self, asked: str | None) -> Picked:
        """The model a question asking for `asked` is answered with (question_models)."""
        return picked(self.choices, asked)

    def with_model(self, model_id: str) -> QuestionRunner:
        """This runner making its model calls to `model_id`, when it is one of its
        choices; else to its default."""
        chosen = self.pick(model_id).model_id
        return self if chosen == self.model_id else replace(self, model_id=chosen)

    def stop_of(self, project_id: str, question_id: str, lease: RunLease | None = None) -> Stop:
        """The question's stop: whether its asker stopped it, read from its record; with
        the `lease` of the run asking, whether another run holds it now (its lease was
        taken again): a run that no longer holds its question stops too."""

        def requested() -> bool:
            found = self.questions.get(project_id, question_id)
            if found is None:
                return False
            return found.cancel_requested or (lease is not None and not holds(found, lease))

        return Stop(project_id, question_id, requested)

    def run(self, event: dict[str, Any], watch: Watch | None = None) -> dict[str, Any]:
        """Answer the question `event` names and keep its answer: the one answer loop, the
        worker's (an async invoke) and the answerer's (streamed, `watch` told each step)."""
        from application.questions.calculation_preview import observing

        # Final persistence happens inside _run_observed. Optional preview I/O
        # cannot delay that write, but remains owned and drained before we return.
        with observing(enabled=event.get("calculation_previews", True) is not False):
            return self._run_observed(event, watch)

    def _run_observed(self, event: dict[str, Any], watch: Watch | None = None) -> dict[str, Any]:
        question = self.questions.get(event["project_id"], event["question_id"])
        if question is None:
            raise LookupError(f"question {event['question_id']} not found")
        held = False
        # Its parts answered in this run (parts_here): waited for only once what it did
        # itself is measured and kept.
        here: list[Future[None]] = []
        try:
            trace = Trace(
                {
                    "project_id": question.project_id,
                    "conversation_id": question.conversation_id,
                    "turn_id": question.agent_turn_id,
                    "question_id": question.id,
                    "accepted_at": question.asked_at.isoformat(),
                    "logical_task_id": question.parent_id
                    or (question.term_answer.question_id if question.term_answer else question.id),
                    "parent_question_id": (
                        question.term_answer.question_id
                        if question.term_answer
                        else question.parent_id
                    ),
                }
            )
            with tracing(trace):
                try:
                    with span("question") as record:
                        try:
                            ran = self._run(question, watch, here)
                        except Exception:
                            # Claim failures precede _run's ordinary answer-error
                            # handling. Never leave unowned work looking in progress.
                            held = self._fail_unstarted(question)
                            raise
                        record["outcome"] = ran["status"]
                finally:
                    if self.project_open(question.project_id):
                        keep_trace(self.artifacts, trace)
            held = ran["status"] == HELD
            return ran
        finally:
            # A process whose run returned stops: none of them would be answered.
            for part in here:
                part.result()
            # A part, however its run ended, leaves room for one that waits: the line goes on
            # (not in a deleted project). A delivery of a part another run holds starts
            # none: that run, ended, does.
            if question.parent_id and not held and self.project_open(question.project_id):
                self._next_part(question)

    def _fail_unstarted(self, question: Question) -> bool:
        """Close an escaped start failure only when no live runner owns the record.

        True leaves the lane with a live owner (or an unavailable store); its next
        part must not be started by this failed delivery. The original error is
        still raised, so unsupported/permission failures are never reclassified.
        """
        held = False

        def failed(current: Question) -> Question | None:
            nonlocal held
            if current.status != "running":
                return None
            now = datetime.now(UTC)
            if (
                current.asked_by != question.asked_by
                or current.conversation_id != question.conversation_id
                or (current.lease is not None and current.lease.until > now)
            ):
                held = True
                return None
            cancelled = current.cancel_requested
            return current.model_copy(
                update={
                    "status": "cancelled" if cancelled else "failed",
                    "error": CANCELLED if cancelled else START_FAILED,
                    "finished_at": now,
                    "stage": "",
                    "step": "",
                    "tried": [],
                    "planned": None,
                    "lease": None,
                    "pending_calculation": None,
                    "calculation_preview": None,
                }
            )

        try:
            if not self.project_open(question.project_id):
                return True
            update(
                self.questions,
                question.project_id,
                question.id,
                failed,
                tries=FINISH_TRIES,
            )
        except Exception as error:
            log.error(
                "question.start_failure_not_saved question=%s error=%s",
                question.id,
                type(error).__name__,
            )
            return True
        return held

    def _run(
        self, question: Question, watch: Watch | None, here: list[Future[None]]
    ) -> dict[str, Any]:
        """The question answered and kept. `here`: given the parts of it answered in this
        run, which go on after this returns."""
        if question.status != "running":
            # Delivered again after it ended, or read past its deadline after waiting in
            # Lambda's queue: answered once, or not at all.
            return {"status": question.status}
        # Claimed for this run alone (question_store.claim), whichever path delivers it:
        # the API's inline start, the worker's async invoke (at least once), the
        # answerer's stream, a part's start. Its deadline counts from the claim
        # (deadlines.py): read within it, it is not past.
        claimed = claim(self.questions, question.project_id, question.id, RUN_HOLDS)
        if claimed is None:
            found = self.questions.get(question.project_id, question.id)
            if found is not None and found.status == "running":
                # Delivered again while another run answers it: no model call, no query.
                log.info("question.held question=%s", question.id)
                return {"status": HELD}
            return {"status": "skipped"}  # no longer running: another write settled it
        question = claimed
        # The run's start, as the claim wrote it: what answer_metrics times it from.
        begun = claimed.started_at or datetime.now(UTC)
        crashed = False
        # Every model call the question makes and every query it runs, on every path, counted
        # as each ends (_answer): what still runs when it is kept is billed to it after
        # (_billed_late).
        calls, scans, aside = Spent(), Billed(), SetAside()
        # The scope it is answered within, read once before anything else: its knowledge,
        # its queries and all it says (an answer, or an error) are held to this one. One
        # read again for the error would be a narrower scope's, not what the run read.
        scope: DataScope | None = None
        try:
            scope = self.scopes(question.project_id, question.asked_by)
            with setting_aside(aside):
                finished = self._answer(question, scope, watch, spent=calls, billed=scans)
        except Exception as error:
            log.exception("run failed")
            crashed = True
            # Recorded, not raised: a retried question would run its query twice.
            why = error.detail if isinstance(error, Refused) else str(error)
            finished = {"status": "failed", "error": why[:1000]}
            # What it spent before it failed is kept with the failure (_answer's Spent).
            # Beside its error, not as an answer: every reader still reads it as a failure.
            spent = getattr(error, SPENT, None)
            if spent is not None and (spent[0] or spent[1]):
                finished["spent"] = QuestionSpend(tokens=spent[0], billed_bytes=spent[1])
        # Held to that scope, failed or not (the answer's own may be narrower: cancelled,
        # of no data). Unread (its read failed), it is unheld: withheld from a member kept
        # to part of the data.
        within = {"answered_within": AnsweredScope.of(scope)} if scope is not None else {}
        finished = within | finished
        # What the answer's step owns, and nothing else: what the person did meanwhile
        # (remembered, confirmed, compared) is theirs, read again as it is.
        finished |= {
            "finished_at": datetime.now(UTC),
            "stage": "",
            "step": "",
            "tried": [],
            "planned": None,
        }
        # A spend kept beside a failure is this run's alone: none from an earlier one.
        finished = {"spent": None} | finished
        said = finished.get("answer")
        # The model it was answered with: the answer's, or (none kept) the one it picked.
        model_id = (
            said.model_id
            if isinstance(said, Answer) and said.model_id
            else self.pick(question.model_id).model_id
        )
        engine = said.engine if isinstance(said, Answer) and said.status == "answered" else ""
        # What it is billed as it ends: its answer's, or what it spent beside a failure.
        failed_spend = finished.get("spent")
        billed = (
            QuestionSpend(tokens=said.tokens, billed_bytes=said.billed_bytes)
            if isinstance(said, Answer)
            else failed_spend
            if isinstance(failed_spend, QuestionSpend)
            else QuestionSpend()
        )
        if isinstance(said, Answer) and self.operational:
            # Spent whether or not it is kept: said once, by the path that answered, and
            # the model it was answered with.
            cost_metrics.spent(said.tokens, model_id, engine)
        elif isinstance(finished.get("spent"), QuestionSpend) and self.operational:
            cost_metrics.spent(finished["spent"].tokens, model_id, "")

        def ended(status: str) -> dict[str, Any]:
            """The run's end, said once (answer_metrics): as it is kept, from its start."""
            ms = int((finished["finished_at"] - begun).total_seconds() * 1000)
            if self.operational:
                asking = said.clarification if isinstance(said, Answer) else None
                answer_metrics.finished(
                    status,
                    crashed=crashed,
                    ms=ms,
                    model_id=model_id,
                    relationship_asked=asking is not None
                    and any(option.join_path for option in asking.options),
                )
            return {"status": status}

        def late(kept: bool) -> None:
            self._billed_late(question, calls, scans, aside, billed, model_id, engine, kept=kept)

        if not self.project_open(question.project_id):
            log.info("question.project_deleted")  # deleted while it was answered
            late(kept=False)
            return ended("skipped")
        if (
            finished["status"] == "split"
            and self.stop_of(question.project_id, question.id, question.lease).requested()
        ):
            # Stopped after its last path, before its parts are written: none is asked. (A
            # stop that comes later still is kept by _finish.)
            finished = _stopped(question, finished)
        parts = self._parts(question, said.parts) if finished["status"] == "split" and said else []
        # The parts that may start now; each part, done, starts one that waits (_next_part).
        room = self.parts_at_once
        if finished["status"] == "needs_clarification" and isinstance(said, Answer):
            parts, room = self._in_its_place(question, said)
            if parts:
                texts = [part.question for part in parts]
                finished["status"] = "split"
                finished["answer"] = said = as_parts(said, texts, question.response_language)
        if parts:
            finished["parts"] = [p.id for p in parts]
        try:
            kept = self._finish(question, finished)
        except QuestionChanged:
            self._drop_parts(parts, "question.finish_lost")
            late(kept=False)
            return ended("lost")  # said by _finish: question.finish_lost
        except Exception as error:
            # An answer that cannot be kept leaves the question failed, not running.
            log.exception("answer not stored")
            crashed = True
            finished = {
                "status": "failed",
                "error": f"답을 저장하지 못했습니다: {error}"[:1000],
                "finished_at": finished["finished_at"],
                "stage": "",
                "step": "",
                "tried": [],
                **within,
            }
            kept = self._finish(question, finished)
            self._drop_parts(parts, finished["error"])
            parts = []
        if kept is not None and kept.status == "cancelled" and parts:
            # Stopped between its parts' writes and its own: the parts are not asked.
            self._drop_parts(parts, CANCELLED)
            parts = []
        if kept is not None:
            finished["status"] = kept.status
            # Where its asker reads it: what it still spends is billed after (late).
            mark("answer.kept", outcome=finished["status"])
        first = parts[:room]
        if self.start_part is not None:
            # Neither they nor a part waiting for this one's end waits for what this run
            # still spends.
            if self.parts_here and datetime.now(UTC) - begun <= PARTS_HERE_WITHIN:
                here.extend(self._answer_together(first))
            else:
                for part in first:
                    self._start_part(part)
            if question.parent_id and self.project_open(question.project_id):
                self._next_part(question)
            late(kept=kept is not None)
            return ended(finished["status"])
        late(kept=kept is not None)
        if self.parts_together and len(first) > 1:
            # Each line answers its part, then one that waits (_next_part), all done before
            # this returns.
            for done in self._answer_together(first):
                done.result()
        else:
            for part in first:
                self._start_part(part)
        return ended(finished["status"])

    def _billed_late(
        self,
        question: Question,
        spent: Spent,
        scans: Billed,
        aside: SetAside,
        billed: QuestionSpend,
        model_id: str,
        engine: str,
        *,
        kept: bool,
    ) -> None:
        """What the question spent past what it was billed as it ended: a later path its
        answer did not wait for (answer._Begun), a reading of its cases still answered when
        it was (verified_examples.Deadline). Both are waited for LATE_CALLS_S at most once
        it is kept, then billed to it: in the cost said (no use counted again), in its
        trace, and, `kept`, on its record (its answer's tokens and bytes, else what it spent
        beside its failure). What ends past the wait is logged, never counted."""
        by = time.monotonic() + LATE_CALLS_S
        ended = aside.ended(LATE_CALLS_S)
        if not (spent.idle(max(0.0, by - time.monotonic())) and ended):
            log.warning("question.calls_unsettled question=%s", question.id)
        late = {
            kind: count - billed.tokens.get(kind, 0)
            for kind, count in spent.tokens.items()
            if count > billed.tokens.get(kind, 0)
        }
        scanned = max(0, scans.bytes - billed.billed_bytes)
        if not late and not scanned:
            return
        annotate(late_tokens=late, late_bytes=scanned)
        if late:
            log.info("question.late_tokens question=%s %s", question.id, json.dumps(late))
        if scanned:
            log.info("question.late_bytes question=%s %d", question.id, scanned)
        if late and self.operational:
            cost_metrics.spent(late, model_id, engine, uses=0)
        if not kept:
            return

        def more(current: Question) -> Question:
            if (said := current.answer) is not None:
                said = _with_tokens(said, late).model_copy(
                    update={"billed_bytes": said.billed_bytes + scanned}
                )
                return current.model_copy(update={"answer": said})
            held = current.spent or QuestionSpend()
            tokens = {k: held.tokens.get(k, 0) + late.get(k, 0) for k in {*held.tokens, *late}}
            spend = QuestionSpend(tokens=tokens, billed_bytes=held.billed_bytes + scanned)
            return current.model_copy(update={"spent": spend})

        try:
            update(self.questions, question.project_id, question.id, more)
        except Exception:
            log.exception("question.late_tokens_unkept question=%s", question.id)

    def _in_its_place(self, question: Question, said: Answer) -> tuple[list[Question], int]:
        """The queries a part is itself several of, put among its question's parts where it
        stood, and how many of them may start now. Its question is what the person asked, and
        up to MOST_PARTS of its queries are run without asking which, however they were first
        divided: with two of its items left together in one part, the person was asked which
        of the two to run while the rest ran (2026-12-31). None, and the part asks as before,
        where they would be more, or its question no longer waits for it."""
        offered = said.scope_selection
        if not question.parent_id or offered is None or not self.split_questions:
            return [], 0
        texts = [part.question for part in offered.parts]

        def fits(parent: Question | None) -> bool:
            return (
                parent is not None
                and parent.status == "split"
                and not parent.cancel_requested
                and parent.answer is not None
                and len(parent.answer.parts) == len(parent.parts)
                and question.id in parent.parts
                and 1 < len(texts) <= MOST_PARTS - (len(parent.parts) - 1)
            )

        parent = self.questions.get(question.project_id, question.parent_id)
        if parent is None or not fits(parent):
            return [], 0
        parts = self._parts(question, texts, parent_id=question.parent_id)

        def placed(current: Question) -> Question | None:
            if not fits(current) or current.answer is None:
                return None
            at = current.parts.index(question.id)
            asked = [*current.answer.parts[:at], *texts, *current.answer.parts[at + 1 :]]
            return current.model_copy(
                update={
                    "parts": [
                        *current.parts[:at],
                        *(p.id for p in parts),
                        *current.parts[at + 1 :],
                    ],
                    "answer": as_parts(current.answer, asked, current.response_language),
                }
            )

        # Its question lists them before this part ends: whoever waits for the parts reads
        # that list again once one of them says it was divided.
        try:
            kept = update(self.questions, question.project_id, question.parent_id, placed)
        except QuestionChanged:
            kept = None
        if kept is None:
            self._drop_parts(parts, CANCELLED)
            return [], 0
        others = [self.questions.get(question.project_id, id) for id in parent.parts]
        running = sum(
            q is not None
            and q.id != question.id
            and q.status == "running"
            and q.started_at is not None
            for q in others
        )
        return parts, max(1, self.parts_at_once - running)

    def _parts(
        self, question: Question, texts: Sequence[str], parent_id: str = ""
    ) -> list[Question]:
        """The questions a split question asks, written before it (each held by the
        conversation in the same write): asked at its time, in its conversation, by its
        person. Each is new: its first write names no rev (none is stored). `parent_id`:
        the question they are parts of, when that is another (_in_its_place)."""
        found = []
        for index, text in enumerate(texts):
            part = Question(
                id=new_id("question"),
                project_id=question.project_id,
                conversation_id=question.conversation_id,
                question=text,
                asked_by=question.asked_by,
                asked_at=question.asked_at,
                status="running",
                parent_id=parent_id or question.id,
                part_index=index if len(texts) > MOST_PARTS else None,
                agent_turn_id=question.agent_turn_id,
                # The selected saved query is now the person's explicit choice,
                # not an agent's assumed service. Identity remains separately pinned.
                person_words=(
                    "\n".join([question.person_words or question.question, text])
                    if question.term_answer and question.term_answer.selected_parts is not None
                    else question.person_words
                ),
                asked_as=question.asked_as,
                reference_day=question.reference_day,
                response_language=question.response_language,
                model_id=question.model_id,
            )
            self.questions.put(part)
            found.append(part)
        return found

    def _drop_parts(self, parts: list[Question], error: str) -> None:
        """Parts written for a question whose split could not be kept: failed with why,
        never left waiting for a start that does not come."""
        for part in parts:
            update(
                self.questions,
                part.project_id,
                part.id,
                lambda q: (
                    q.model_copy(update={"status": "failed", "error": error[:1000]})
                    if q.status == "running"
                    else None
                ),
            )

    def _beside(
        self,
        question: Question,
        turns: Sequence[Question],
        seen: Callable[[Question], Question],
    ) -> list[Answer]:
        """The answers shown beside a question's: those there are by now to the other parts of its
        request, each as its person may see it now (`seen`), and the newest ANSWERS_BEFORE of its
        conversation before it (`turns`, seen so already)."""

        def shown(others: Iterable[Question]) -> list[Answer]:
            return [
                q.answer
                for q in others
                if q.id != question.id
                and q.asked_by == question.asked_by
                and q.status == "answered"
                and not q.withheld
                and q.answer is not None
                and q.answer.status == "answered"
                and q.answer.sql.strip()
            ]

        project, asked = question.project_id, question.asked_at
        parent = self.questions.get(project, question.parent_id) if question.parent_id else None
        ids = parent.parts if parent is not None else []
        parts = [seen(q) for id in ids if (q := self.questions.get(project, id)) is not None]
        before = [q for q in turns if q.id not in ids and q.asked_at < asked]
        newest = sorted(before, key=lambda q: q.asked_at, reverse=True)
        return [*shown(parts), *shown(newest)[:ANSWERS_BEFORE]]

    def _next_part(self, part: Question) -> None:
        """This part ended: the parts of its question that wait are started, in their order,
        while fewer than parts_at_once run. Whichever part ends first makes the room, and
        each reads the others once its own end is kept, so the last to end finds any left; a
        part started twice is not (_start_part)."""
        try:
            parent = self.questions.get(part.project_id, part.parent_id)
            if parent is None or part.id not in parent.parts:
                return
            others = [self.questions.get(part.project_id, id) for id in parent.parts]
            going = [q for q in others if q is not None and q.status == "running"]
            waiting = [q for q in going if q.started_at is None]
            running = sum(q.started_at is not None and q.id != part.id for q in going)
            for found in waiting[: max(0, self.parts_at_once - running)]:
                self._start_part(found)
        except Exception:
            # Its own answer is kept; the part after it is read failed past its deadline.
            log.exception("question.next_part_failed question=%s", part.id)

    def _answer_together(self, parts: Sequence[Question]) -> list[Future[None]]:
        """`parts` answered here at once, each on a thread of its own and in this run's
        context (its trace, its policy); each is done when its future is."""
        if not parts:
            return []
        pool = ThreadPoolExecutor(max_workers=len(parts), thread_name_prefix="question-part")
        try:
            return [
                pool.submit(contextvars.copy_context().run, self._start_part, part, here=True)
                for part in parts
            ]
        finally:
            pool.shutdown(wait=False)  # each thread ends with its part

    def _start_part(self, part: Question, *, here: bool = False) -> None:
        """A part answered as a question of its own: in its own worker run where there is
        one (start_part), each with a question's time; `here`, or where there is none,
        before this returns. Handed on once: the part is claimed with the time it was handed
        (its deadline counts from it) while it waits, so a second hand (a run delivered
        again) finds it claimed."""
        handed = datetime.now(UTC)
        claimed = update(
            self.questions,
            part.project_id,
            part.id,
            lambda q: (
                q.model_copy(update={"started_at": handed})
                if q.status == "running" and q.started_at is None
                else None
            ),
        )
        if claimed is None:
            return
        try:
            if self.start_part is not None and not here:
                self.start_part(claimed)
            else:
                self.run({"project_id": part.project_id, "question_id": part.id})
        except Exception:
            log.exception("question.part_start_failed question=%s", part.id)
            self._drop_parts([claimed], START_FAILED)
            self._next_part(claimed)  # the line goes on past it

    def _finish(self, question: Question, finished: dict[str, Any]) -> Question | None:
        """The answer's own fields written over the question as it is now: read again as
        often as others write between (FINISH_TRIES), for an answer costs its paths to
        compute again. Not written in the end: said, never dropped in silence. A question
        its asker stopped meanwhile is kept stopped (_stopped). The question as kept."""
        try:
            return update(
                self.questions,
                question.project_id,
                question.id,
                lambda q: self._kept(q, question.lease, finished),
                tries=FINISH_TRIES,
            )
        except LeaseLost:
            # Another run claimed it again (this one ran past its lease): its answer is
            # that run's to write.
            log.error("question.lease_lost question=%s", question.id)
            raise
        except QuestionChanged:
            log.error("question.finish_lost question=%s", question.id)
            raise

    @staticmethod
    def _kept(current: Question, lease: RunLease | None, finished: dict[str, Any]) -> Question:
        """The answer's fields over the question as it is now, while this run holds it;
        the lease let go with them (the question no longer runs)."""
        if lease is not None and not holds(current, lease):
            raise LeaseLost(current.project_id, current.id)
        wrote = (
            _stopped(current, finished)
            if current.cancel_requested and finished["status"] != "cancelled"
            else finished
        )
        return current.model_copy(
            update=wrote | {"lease": None, "pending_calculation": None, "calculation_preview": None}
        )

    def _answer(
        self,
        question: Question,
        scope: DataScope,
        watch: Watch | None = None,
        spent: Spent | None = None,
        billed: Billed | None = None,
    ) -> dict[str, Any]:
        """The fields the answer sets, computed for `question`, with the model it names
        (one of the choices; else the default). Stopped by its asker, it is cancelled:
        what its queries were billed so far is kept on its answer."""
        runner = self.with_model(question.model_id) if question.model_id else self
        if question.response_language is not None:
            language = question.response_language
            runner = runner.through(lambda client: ResponseLanguageClient(client, language))
        stop = self.stop_of(question.project_id, question.id, question.lease)
        # Every model call the question makes, on every path, counted as it returns: what a
        # question ending without an answer of its own is billed (the run's, `spent`).
        spent = spent if spent is not None else Spent()
        runner = runner.through(lambda client: StoppedClient(client, stop.requested, spent))
        # Every query the question runs, on every path, billed to its answer (the run's, too).
        billed = billed if billed is not None else Billed()
        try:
            finished = runner._answered(question, scope, watch, stop, billed)
            # Its tokens are every model response the question received, on every path,
            # counted as each came (Spent): a path that failed, was refused for its
            # form or was ended by a stop spent them too.
            said = finished.get("answer")
            if isinstance(said, Answer):
                finished["answer"] = said.model_copy(update={"tokens": spent.tokens})
            return finished
        except Cancelled:
            # What a query it stopped scanned is billed already (sql_runner), every path's
            # run begun ended first (answer._Begun).
            log.info("question.cancelled question=%s", question.id)
            return {
                "status": "cancelled",
                "answer": Answer(
                    question=question.question,
                    status="cancelled",
                    message=CANCELLED,
                    knowledge_version=0,
                    model_id=runner.model_id,
                    billed_bytes=billed.bytes,
                    tokens=spent.tokens,
                ),
                "error": CANCELLED,
                # Its words are the runner's own, of no data: within any reader's scope.
                "answered_within": AnsweredScope(tables=[], documents=[]),
            }
        except Exception as error:
            # Failed: what it spent so far goes with the failure to _run, which keeps it.
            setattr(error, SPENT, (spent.tokens, billed.bytes))
            raise

    def wake(self, event: dict[str, Any]) -> dict[str, Any]:
        """What every question of the project reads first, read before one is asked: the
        process that answers it has started, its clients are made and their connections
        open, and the knowledge is kept (artifacts). It asks no model and queries no data,
        and what it cannot read the question reads for itself."""
        project_id = event["project_id"]
        self.model_client()
        if self.knowledge_search is not None:
            self.knowledge_search.warm(project_id)
        try:
            version = self.snapshot(project_id).version
        except LookupError:  # no knowledge in use yet
            return {"awake": True}
        return {"awake": True, "version": version}

    def through(self, wrap: Callable[[Any], Any]) -> QuestionRunner:
        """This runner, every model client it makes wrapped by `wrap`."""
        made, asked, patient = copy(self), self.model_client, self.patient_client
        made.model_client = lambda: wrap(asked())
        made.patient_client = None if patient is None else lambda: wrap(patient())
        return made

    def _reference_day(self, question: Question | None = None) -> date:
        return asked_on(question) if question is not None else datetime.now(LOCAL_ZONE).date()

    def _answered(
        self,
        question: Question,
        scope: DataScope,
        watch: Watch | None,
        stop: Stop,
        billed: Billed,
    ) -> dict[str, Any]:
        check_stopped(stop.requested)  # stopped before it began (waiting in the queue)
        if self.knowledge_search is not None and self.version is None:
            # The collection scales to nothing when idle; one question's search woken now
            # is awake by the time its tables are linked (a cold search's three 4 s reads
            # all timed out, a warm one answers in 0.3 s).
            _SEARCHES.submit(self.knowledge_search.warm, question.project_id)
        # The path now trying and its step, for the person watching the question run, and
        # the paths tried before it that did not answer.
        live: dict[str, Any] = {"stage": "", "step": "", "tried": []}
        # What its calculation is about to compute, kept on it with its step (planned_of).
        plan: list[PlannedCalculation | None] = [None]
        attempt = sum(p.step in {"interpret", "retry"} for p in question.progress)

        def shown() -> None:
            if watch is not None:
                # A watcher gone (its stream closed) is no loss to the answer.
                try:
                    watch({**live, "tried": list(live["tried"])})
                except Exception:
                    log.exception("question.watch_failed")
            # The path and step alone, read again once: a step seen late is no loss. Only
            # while this run holds the question: one claimed again is the other run's.
            lease = question.lease
            try:
                update(
                    self.questions,
                    question.project_id,
                    question.id,
                    lambda q: (
                        with_progress(q, **live, planned=plan[0]).model_copy(
                            update={"answered_within": AnsweredScope.of(scope)}
                        )
                        if (
                            q.status == "running"
                            and not q.cancel_requested
                            and (lease is None or holds(q, lease))
                        )
                        else None
                    ),
                    tries=2,
                )
            except QuestionChanged:
                log.info("question.step_unshown")

        def on_path(engine: str) -> None:
            # The QuerySpec begins every cascade: one begun again (a wider table pick) has
            # tried nothing yet.
            tried: list[str]
            if engine == "queryspec":
                tried = []
            else:
                tried = [*live["tried"], live["stage"]] if live["stage"] else live["tried"]
            live.update(stage=engine, step="", tried=tried)
            plan[0] = None
            shown()

        def on_step(step: str) -> None:
            nonlocal attempt
            if step in {"interpret", "retry"}:
                attempt += 1
            if step in {"prepare", "search", "interpret", "retry", "data_clock"}:
                plan[0] = None
            live["step"] = step
            shown()

        def planned(spec: QuerySpec, notes: Sequence[Note]) -> None:
            # Written with the query step that follows it (answer._spec_path).
            plan[0] = planned_of(spec, notes, attempt=attempt)

        on_step("prepare")
        with span(
            "knowledge.prepare", scope_hash=fingerprint(AnsweredScope.of(scope).model_dump())
        ):
            snapshot = self.snapshot(question.project_id, question.asked_by, scope)
        if question.term_answer and question.term_answer.selected_parts is not None:
            return self._selected_scopes(question, snapshot, scope, stop)
        # The turns before it as its person may see them now (answer_scope): an answer
        # that read data their scope no longer covers says nothing to the model.
        current_sources = field_sources(snapshot)
        names = QuestionReads(self.relations(question.project_id), lambda: current_sources)
        seen = partial(within_scope, scope=scope, names=names)
        turns = [
            seen(q)
            for q in self.questions.in_conversation(question.project_id, question.conversation_id)
        ]
        if question.term_answer and any(
            t.id == question.term_answer.question_id and t.withheld == "source.access"
            for t in turns
        ):
            raise Refused(
                409, "답변에 사용한 자료의 버전이나 판단이 바뀌었습니다. 다시 질문해 주세요."
            )
        # One that asked back within more than its person may see now, the last of them or one
        # before it, is not there to answer (question_intake.replied, where the reply comes after
        # that). A model is told what each asked and what they replied, which was read by what it
        # asked: "yes" says that, and says nothing without it.
        if not all(
            still_asked(within_scope(asked, scope, names))
            for _, asked in self._replies(question, snapshot)
        ):
            raise LookupError("되물은 질문을 찾을 수 없습니다.")
        from application.questions.join_selection import selected_spec

        selected_relationship = selected_spec(question, turns, snapshot)
        if selected_relationship is not None and self.operational:
            answer_metrics.relationship_chosen()
        added = applied = None
        found: TermKnowledge | None = None
        chose: list[Chosen] = []
        snapshot, answered = self._inherited_terms(question, snapshot, turns)
        # The words defined earlier in the conversation: read as told, not asked again.
        snapshot, told = self._told(question, snapshot, turns, {t.term for t in answered})
        if question.term_answer and selected_relationship is None:
            snapshot, found, answered = self._learn(question, snapshot, answered)
            # The spec it is written into names a relationship chosen in words no more than
            # the one that asked did: the code keeps it (core.query.chosen_relationship).
            chose = self._relationships(question, snapshot, found)
            # An answer to Knoria's proposals is this conversation's assumption: never
            # taught to the knowledge, whatever the reply asked (2026-12-05 ruling).
            if question.term_answer.remember and found.assumption is None:
                read = (
                    []
                    if as_offered(question, found, turns)
                    else self.read_by(question.project_id, turns, scope, [snapshot.version])
                )
                added = self.learn(snapshot, found, read)
            else:
                applied = KnowledgeAdded.of(found)
        elif selected_relationship is not None:
            snapshot, answered = self._answered_before(question, snapshot, answered)
        own_words = {t.term for t in answered}
        # Told in a turn before it: read with, never held to its reading as its own replies
        # are (told_parts.spec_unheld).
        told_earlier = [t.term for t in told if t.term not in own_words]
        answered = [*(t for t in told if t.term not in own_words), *answered]
        earlier = history_of(turns, question)
        # The answer shown before it: what a follow-up edits (core.query.previous_answer). And the
        # request after it, or before any, that got none.
        previous = previous_of(turns, question)
        chain = self._replies(question, snapshot) if question.term_answer else []
        unanswered = unanswered_before(turns, question, chain, after=previous)
        # A member of a family the person picked earlier in the conversation (a choice
        # asked back): kept for the questions after it that name none.
        chosen = chosen_of(turns, question, found)
        # A definition the person picked earlier in it, of a word a document defines
        # otherwise than the data: the conversation's choice (not asked again in it).
        snapshot = defined_in_conversation(turns, question, snapshot)
        # A document's definition of a word the question says that no metric holds, or the
        # person said when asked back, and its code labels on the columns nothing else
        # labels (with_documents); the rules of a document it names before them.
        snapshot = self.read_with(
            question.project_id,
            scope,
            snapshot,
            question.question,
            prior=previous.spec if previous is not None else None,
            replies=[
                *_own_words(term.meaning for term in answered),
                *(unanswered.said if unanswered is not None else ()),
            ],
        )

        replied = self._replied_before(question, snapshot, turns) if told else []
        entity_words = entity_replies(turns, question, chain)
        logical_task = question.agent_turn_id or (
            chain[0][1].id if chain else question.parent_id or question.id
        )
        reference_day = self._reference_day(question)
        reuse = (
            CalculationReuse(
                self.artifacts,
                question.project_id,
                question.asked_by,
                logical_task,
                fingerprint(AnsweredScope.of(scope).model_dump()),
                fingerprint(
                    [
                        snapshot.model_dump(mode="json"),
                        str(reference_day),
                        *([current_sources] if current_sources else []),
                    ]
                ),
                authorized=lambda: (
                    not stop.requested()
                    and self.project_open(question.project_id)
                    and self.scopes(question.project_id, question.asked_by) == scope
                    and (
                        # A translation of the knowledge it runs on is the same knowledge.
                        same_knowledge(self.knowledge, question.project_id, snapshot.version)
                        if self.version is None
                        else (
                            basis := find_version(self.knowledge, question.project_id, self.version)
                        )
                        is not None
                        and basis.version == snapshot.version
                    )
                ),
            )
            if isinstance(snapshot, KnowledgeSnapshot)
            else None
        )
        # The documents' evidence is for an answer read on the whole knowledge: begun as
        # each spec runs, read once the answer is done.
        whole = scope == EVERYTHING
        early = (
            EarlyEvidence(self.evidence, question.project_id, snapshot)
            if self.evidence and whole
            else None
        )

        def asking(aside: bool = False) -> Answer:
            # Set aside, the QuerySpec is not asked, and the model's SQL alone reads it.
            later = self.later(
                question.project_id,
                scope,
                earlier,
                today=reference_day,
                billed=billed,
                stop=stop,
            )
            with (
                metric_reply.set(metric_reply_of(turns, question, snapshot, found)),
                following(previous, unanswered=unanswered),
                answers_beside(partial(self._beside, question, turns, seen)),
                entity_reply_words(
                    None if question.agent_turn_id or question.parent_id else entity_words,
                    question=question.question,
                ),
                reusing(reuse),
                selected_scope(question.question, chosen),
                chosen_by_asker(chose),
                asked_by_person(question.person_words),
                asked_as_person(question.asked_as),
                ontop_turn(question.project_id, logical_task),
                hearing_specs(early.begin if early is not None else None),
                hearing_plans(planned),
            ):
                # The path that wrote the answer before it, first: it edits what it wrote. Told
                # here alone, where the answer it edits is in hand (`following`).
                later = preferred(later)
                return self.ask(
                    question.project_id,
                    question.question,
                    snapshot,
                    earlier,
                    scope,
                    answered=answered_words(answered, chain, replied, turns),
                    told_earlier=told_earlier,
                    later=[p for p in later if p.engine == "direct"] if aside else later,
                    on_path=on_path,
                    on_step=on_step,
                    today=reference_day,
                    split=self.split_questions and not question.parent_id,
                    part=bool(question.parent_id),
                    chosen=chosen,
                    billed=billed,
                    stop=stop,
                    response_language=question.response_language,
                    engine=ReplayEngine(selected_relationship, resumed=True)
                    if selected_relationship
                    else None,
                    relationship_replay=selected_relationship is not None,
                    spec_aside=aside,
                )

        result = asking()
        if (
            question.term_answer
            and selected_relationship is None
            and self.direct
            and result.status == "not_answerable"
            and _route_unread(result)
            # Not when the model's SQL already read it (a refusal with no route to ask goes
            # on to the later paths in the cascade itself: answer.ROUTE_UNWRITTEN).
            and not any(f.engine == "direct" for f in result.fallthrough)
            and _route_told_in_words(self._replies(question, snapshot))
        ):
            # A relationship asked back and answered in the person's own words, then refused
            # by the QuerySpec as a relationship it cannot write (its own route ambiguous or
            # none), or one its query did not run by: the route is no longer the paths' to
            # guess, it is told. The model's SQL alone reads the question with those words
            # (BIRD-Interact full1: "use the first option: patient to assessment to diagnosis"
            # ended "the relationship specified is not valid"). Its refusal stands when that
            # path does not answer either.
            aside = asking(aside=True)
            spent = {
                k: result.tokens.get(k, 0) + aside.tokens.get(k, 0)
                for k in {*result.tokens, *aside.tokens}
            }
            result = (aside if aside.status == "answered" else result).model_copy(
                update={"tokens": spent}
            )
        if question.term_answer and result.clarification is not None:
            from core.knowledge.forms import question_language
            from core.query.asked_words import asked

            repeated = decision_key(result.clarification)
            for reply, original in self._replies(question, snapshot):
                # Named apart from `previous`, the answer shown before it, which asking()
                # reads when it runs (2026-12-06 s2u/s2v: rebound to the question asked back,
                # the follow-up read it as that answer and crashed on its tables).
                asked_before = original.answer.clarification if original.answer else None
                if asked_before is None or not repeated or repeated != decision_key(asked_before):
                    continue
                told = reply.term_answer
                if self.direct and told and told.option is None and (told.text or "").strip():
                    # Answered in the person's own words (none of the options, or a
                    # definition of its own) and asked again: the spec did not take them.
                    # The question is read again by the model's SQL alone, the words told
                    # as the term they define (_learn), not ended (BIRD-Interact s2f/s2g: a
                    # definition told in words ended "the choice could not be applied").
                    spent = result.tokens
                    result = asking(aside=True)
                    result = result.model_copy(
                        update={
                            "tokens": {
                                k: spent.get(k, 0) + result.tokens.get(k, 0)
                                for k in {*spent, *result.tokens}
                            }
                        }
                    )
                    again = result.clarification
                    if again is None or decision_key(again) != repeated:
                        break
                result = result.model_copy(
                    update={
                        "status": "not_answerable",
                        "clarification": None,
                        "message": asked(
                            "choice_repeated",
                            options="",
                            language=question.response_language
                            or question_language(question.question, snapshot.base_language),
                        ),
                        "rows": [],
                        "columns": [],
                        "column_types": [],
                        "column_schema": None,
                    }
                )
                break
        # The final SQL, refusal or clarification may all have read these raw field
        # descriptions. A stored answer, reply or preview rechecks its source edition.
        if sources := field_sources(snapshot):
            result = result.model_copy(
                update={"document_definitions": {**(result.document_definitions or {}), **sources}}
            )
        # The question as the spec read it (its words, the instances it picked), whichever
        # path wrote the SQL: what the documents say is most wanted where the paths differ.
        # Documents describe every table: a member kept to part of the data is not shown them.
        if early is not None and result.status == "answered" and result.spec is not None:
            from application.questions.calculation_preview import defer, publish

            def waiting_for_evidence() -> None:
                # Own every mutable collection while late evidence and final spend
                # are attached to the worker's answer.
                observed = result.model_copy(deep=True)

                def record() -> None:
                    if self.project_open(question.project_id):
                        publish(self.questions, question, observed, scope)

                defer(record)

            evidence_read = early.read(result.spec, on_wait=waiting_for_evidence)
            result.evidence = evidence_read.found
            if result.evidence:
                from core.query.money_display import usd_columns, with_usd

                # Some formatting rules arrive with final, authorized document evidence.
                dollars = usd_columns(snapshot, result.sql, result.columns, result.evidence)
                if dollars:
                    result.column_readings = with_usd(
                        result.column_readings, len(result.columns), dollars
                    )
            result.notes += partial_note(evidence_read)
        elif early is not None:
            early.close()
        return {
            "status": result.status,
            "answer": result,
            "error": result.message,
            "knowledge_added": added,
            "applied_answer": applied,
            # What it was computed within: all it says is held to it when shown again.
            "answered_within": AnsweredScope.of(scope),
        }

    def _selected_scopes(
        self, question: Question, snapshot: KnowledgeSnapshot, scope: DataScope, stop: Stop
    ) -> dict[str, Any]:
        """Apply the person's exact saved query choices without interpreting or teaching them."""
        reply = question.term_answer
        assert reply is not None and reply.selected_parts is not None
        original = self.questions.get(question.project_id, reply.question_id)
        if (
            original is None
            or original.asked_by != question.asked_by
            or original.conversation_id != question.conversation_id
            or original.question != question.question
        ):
            raise Refused(404, "조회 범위를 선택한 질문을 찾을 수 없습니다.")
        if (
            not self.split_questions
            or question.parent_id
            or original.status not in {"needs_clarification", "clarified"}
        ):
            raise Refused(409, "이 질문의 조회 범위를 이어 실행할 수 없습니다.")
        shown = within_scope(original, scope, self.relations(question.project_id))
        offered = shown.answer.scope_selection if shown.answer and not shown.withheld else None
        if offered is None or original.answer is None:
            raise Refused(409, "현재 권한으로 선택한 조회 범위를 사용할 수 없습니다.")
        expected = scope_selection(
            original.question,
            original.answer.knowledge_version,
            [part.question for part in offered.parts],
        )
        if (
            expected is None
            or expected.id != offered.id
            or not same_knowledge(
                self.knowledge,
                question.project_id,
                original.answer.knowledge_version,
                snapshot.version,
            )
        ):
            raise Refused(409, "지식 또는 조회 범위 선택지가 바뀌었습니다. 다시 질문해 주세요.")
        if reply.option is not None or reply.text is not None or reply.remember:
            raise Refused(422, "조회 범위 선택은 용어 학습과 함께 처리할 수 없습니다.")
        try:
            parts = selected_parts(offered, reply.scope_selection_id or "", reply.selected_parts)
        except ValueError as error:
            raise Refused(409, "저장된 조회 범위 선택을 확인할 수 없습니다.") from error
        check_stopped(stop.requested)
        if self.scopes(question.project_id, question.asked_by) != scope or not same_knowledge(
            self.knowledge, question.project_id, snapshot.version
        ):
            raise Refused(409, "접근 범위 또는 지식이 바뀌었습니다. 다시 질문해 주세요.")
        from core.query.asked_words import asked

        result = Answer(
            question=question.question,
            status="split",
            parts=parts,
            message=asked(
                "selected_scopes",
                options="",
                count=str(len(parts)),
                language=question.response_language,
            ),
            knowledge_version=snapshot.version,
            model_id=self.model_id,
            document_definitions=field_receipts(original.answer.document_definitions) or None,
        )
        return {
            "status": result.status,
            "answer": result,
            "error": result.message,
            "knowledge_added": None,
            "applied_answer": None,
            "answered_within": AnsweredScope.of(scope),
        }

    def relations(self, project_id: str) -> Relations:
        """How the project's whole knowledge, the version questions are answered on, names
        the tables a stored answer's SQL read (answer_scope.within_scope): read when a
        relation is first asked, as its reader may see none of it. With it, what of the
        knowledge an answer was read with is a document's (QuestionReads)."""
        names = lazily(lambda: self._whole(project_id), artifacts=self.artifacts)
        told: dict[tuple[int, DataScope], bool] = {}

        def spoken(version: int, scope: DataScope) -> bool:
            """Of the version an answer was made on, and the definitions held now; taken to
            be a document's where either cannot be read, as by a runner given no definitions
            to read. Read once a version."""
            if (version, scope) not in told:
                try:
                    whole = self.whole_at(project_id, version)
                    held = self._definitions_held(project_id) if self.definitions else None
                    told[version, scope] = (
                        whole is None
                        or held is None
                        or spoken_of(self.artifacts, whole, held, scope)
                    )
                except Exception:
                    log.exception("question.documents_unread project=%s", project_id)
                    told[version, scope] = True
            return told[version, scope]

        def sources() -> dict[str, str]:
            if self.field_dictionaries is None:
                return {}
            try:
                whole = self._whole(project_id)
                if whole is None:
                    return {}
                revisions = load_revisions(self.artifacts, whole) if whole.source_context else []
                ordinary = self.field_dictionaries(whole, whole, None, EVERYTHING)
                view = with_field_descriptions(whole, revisions, whole.edits, ordinary=ordinary)
                return field_sources(view)
            except Exception as error:
                log.warning("question.field_sources_unavailable type=%s", type(error).__name__)
                return {}

        return QuestionReads(names, sources, spoken)

    def _whole(self, project_id: str) -> KnowledgeSnapshot | None:
        """The project's whole knowledge, the version questions are answered on."""
        version = (
            self.knowledge.active(project_id)
            if self.version is None
            else find_version(self.knowledge, project_id, self.version)
        )
        return load_snapshot(self.artifacts, version) if version is not None else None

    def whole_at(self, project_id: str, version: int) -> KnowledgeSnapshot | None:
        """The project's whole knowledge of `version`; None when it is not kept."""
        found = find_version(self.knowledge, project_id, version)
        return load_snapshot(self.artifacts, found) if found is not None else None

    def words(self, project_id: str, version: int, scope: DataScope) -> Words | None:
        """Whose each text of `version`'s knowledge is that is a document's, as a person of
        `scope` reads it (views.words_in); None where the version is not kept."""
        whole = self.whole_at(project_id, version)
        return words_in(self.artifacts, whole, scope) if whole is not None else None

    def read_by(
        self,
        project_id: str,
        turns: Iterable[Question],
        scope: DataScope,
        versions: Iterable[int] = (),
    ) -> list[str]:
        """What the models had read of the documents (document:<id>, collection:<id>:<import>)
        that answered `turns`, a conversation's as a person of `scope` may see them, or were
        given the knowledge of `versions`: all that each knowledge says in a document's words,
        and with a question any document of theirs. What one of them wrote, a choice it asked
        back with or what it took a word to mean, may be in those words, said otherwise or in
        another language, and nothing tells which: it is theirs to read who may read them
        all."""
        answers = [turn.answer for turn in turns if turn.answer is not None]
        read = {source for answer in answers for source in read_of(answer)}
        try:
            if answers:
                # Their definitions waiting for review, the rules they state of its tables and
                # their evidence are given with a question, and nothing keeps whose they were.
                read |= sources_of(self.documents(project_id), scope) if self.documents else UNREAD
            for version in sorted({*versions, *(a.knowledge_version for a in answers)} - {0}):
                words = self.words(project_id, version, scope)
                read = read_in(words, words, read) if words is not None else read | UNREAD
        except Exception:
            log.exception("question.documents_unread project=%s", project_id)
            read |= UNREAD
        return as_read(read)

    def conversation_read(
        self,
        project_id: str,
        conversation_id: str,
        scope: DataScope,
        versions: Iterable[int] = (),
    ) -> list[str]:
        """`read_by` of a conversation, as a person of `scope` may see it now."""
        names = self.relations(project_id)
        turns = [
            within_scope(q, scope, names)
            for q in self.questions.in_conversation(project_id, conversation_id)
        ]
        return self.read_by(project_id, turns, scope, versions)

    def cases(
        self,
        project_id: str,
        text: str,
        snapshot: KnowledgeSnapshot,
        scope: DataScope,
        engine: SpecEngine | None,
        client: Any,
        searched: Seeds | None = None,
        deadline: Deadline | None = None,
    ) -> PickedCases:
        """The confirmed cases the question is written with (verified_examples), for the
        person asking in `snapshot` (their view, their conversation's definitions), and what
        reading them spent: none for a replay, which writes nothing, or without the
        knowledge index. Each is checked on the project's whole knowledge and the documents'
        definitions as the question is read with them (_definitions_held: the same reading);
        those unread, none holds. Those that pass are read for the question by its own model
        (`client`, core.query.relevant_cases), against the definitions its words have in
        hand and the metrics its knowledge search found (`searched`; None: none ran); all by
        `deadline` (VerifiedExamples.picked)."""
        if isinstance(engine, ReplayEngine) or self.knowledge_search is None:
            return PickedCases()
        from core.query.worked_examples import conversation_definitions

        whole: list[Current] = []

        def now() -> Current:
            if not whole:
                found = self._whole(project_id)
                knowledge = found if found is not None else snapshot
                if scope == EVERYTHING and field_sources(snapshot):
                    knowledge = snapshot
                held = self._definitions_held(project_id) if self.definitions is not None else []
                definitions = None if held is None else read_unread(knowledge, held)
                seen = partial(view_of, self.artifacts, asking=True)
                whole.append(Current(knowledge, definitions, seen, scope.collected))
            return whole[0]

        found = None if searched is None else frozenset(searched.metrics)
        reader = Reader(client, self.model_id, snapshot, text, found)
        tables, _ = snapshot._hidden or (frozenset(), frozenset())
        try:
            index = ExampleIndex(self.knowledge_search.index_records, self.knowledge_search.embed)
            names = lazily(lambda: now().knowledge, artifacts=self.artifacts)
            asker = Asker(scope, names, conversation_definitions(snapshot))
            with span("search.examples"):
                return VerifiedExamples(self.verified, index).picked(
                    project_id, text, asker, now, reader, hidden_tables=tables, deadline=deadline
                )
        except Exception as error:  # a help: the question is written without cases
            log.warning("verified_examples.failed error=%s", type(error).__name__)
            return PickedCases()

    def snapshot(
        self, project_id: str, user: str | None = None, scope: DataScope | None = None
    ) -> KnowledgeSnapshot:
        """The active knowledge; for `user`, as their scope (`scope`, read once by the run
        asking; else read now) lets them see it, with the words they taught that wait for
        review."""
        version = (
            self.knowledge.active(project_id)
            if self.version is None
            else find_version(self.knowledge, project_id, self.version)
        )
        if version is None:
            raise LookupError(
                "아직 적용된 지식이 없습니다."
                if self.version is None
                else f"지식 v{self.version}이(가) 없습니다."
            )
        whole = load_snapshot(self.artifacts, version)
        within = (
            scope if scope is not None else self.scopes(project_id, user) if user else EVERYTHING
        )
        if lost := unheld(whole, within.translated(whole.table_aliases).rows):
            # No row is theirs to read until their owner sets it again, who is shown which
            # rules (the members' list): the person is told so, and no model is asked.
            log.warning("scope.rows_unheld project=%s rules=%d", project_id, len(lost))
            raise LookupError(
                "볼 수 있는 행을 정한 규칙이 가리키던 대상을 지금 지식에서 찾을 수 없어 데이터를 "
                "읽지 않습니다. 프로젝트 소유자에게 데이터 범위를 다시 정해 달라고 해 주세요."
            )
        snapshot = view_of(self.artifacts, whole, within, asking=True)
        if within != EVERYTHING:
            tables, columns = hidden(whole, snapshot)
            snapshot._hidden = (frozenset(tables), frozenset(columns))
        if user is not None:
            # One in a document's words is theirs while they may read the document.
            taught = [
                change
                for pending in reversed(self.changes.pending_by(project_id, user))
                if all(map(within.reads_source, pending.documents_read()))
                for change in pending.changes
                if isinstance(change, TermAdd)
                and all(map(within.reads_source, documents_in(change.term)))
            ]
            if taught:
                snapshot = apply_changes(snapshot, taught)
        if self.definitions is not None:
            # One its document's analysis had no knowledge to read on (the document analysed
            # before the tables) read on the whole knowledge, as had the tables come first.
            held = read_unread(whole, self._definitions(project_id))
            # Held against the knowledge as it is now (a metric since changed asks nothing),
            # and those adopted as terms; a person of a scope reads those of the documents
            # they may read and of what their view holds alone (held_in_view). A confirmed
            # case is checked on the same reading.
            snapshot, found = held_in_view(
                snapshot, held, whole=within == EVERYTHING, reads=within.reads_document
            )
            snapshot._document_definitions = found
        elif within != EVERYTHING:
            # What nothing holds to the documents they may read is not told them (the knowledge
            # chat's runner reads no definitions).
            snapshot = as_shown(snapshot)
        revisions = load_revisions(self.artifacts, snapshot) if snapshot.source_context else []
        ordinary = (
            self.field_dictionaries(whole, snapshot, user, within)
            if self.field_dictionaries is not None and user is not None
            else None
        )
        snapshot = with_field_descriptions(snapshot, revisions, whole.edits, ordinary=ordinary)
        if snapshot.source_context:
            snapshot._source_context = runtime_view(snapshot, revisions, whole=within == EVERYTHING)
        return snapshot

    def _linked_view(
        self,
        project_id: str,
        scope: DataScope,
        snapshot: KnowledgeSnapshot,
        tables: Any,
        texts: Sequence[str],
        resumed: bool = False,
    ) -> KnowledgeSnapshot:
        """The knowledge an attempt over the linked `tables` is written with: those tables,
        and what the documents state about them and what is asked (`texts`: the question, the
        replies to what it asked back, then the one it follows). Every attempt is made
        through it, the widened retry as the first, and one written before that is `resumed`:
        a retry without the rules computed what they ruled out."""
        view = linking.linked(snapshot, tables)
        return self._with_rules(project_id, scope, view, tables, texts, resumed)

    def _with_rules(
        self,
        project_id: str,
        scope: DataScope,
        view: KnowledgeSnapshot,
        tables: Any,
        texts: Sequence[str],
        resumed: bool = False,
    ) -> KnowledgeSnapshot:
        """`view` with what the documents state about its tables and what is asked
        (graph_rules), for a person who reads the whole data alone (as the documents'
        evidence is): a read that fails or is late leaves it as it was. A definition that
        counts on one of them that is not there is given as its words (computed_whole), but
        with a spec that computes it already (`resumed`), which is handed on (with_once)."""
        if self.graph_rules is not None and scope == EVERYTHING:
            order = [*tables.ranked, *sorted(set(tables.tables) - set(tables.ranked))]
            try:
                view._document_rules = self.graph_rules(project_id, view, order, texts)
            except Exception:
                log.exception("graph rules for %s could not be read", project_id)
        return view if resumed else computed_whole(view)

    def read_with(
        self,
        project_id: str,
        scope: DataScope,
        snapshot: KnowledgeSnapshot,
        question: str,
        *,
        prior: QuerySpec | None = None,
        replies: Sequence[str] = (),
    ) -> KnowledgeSnapshot:
        """The snapshot a question is read with beside the documents (with_documents), the
        rules of one it names among them: every path that asks reads it so, a person's
        question, its parts, an evaluation's case. `prior`: the spec of the answer a
        follow-up changes. `replies`: what the person answered when asked back."""
        told = "\n".join([question, *replies])
        named = self._with_named_rules(project_id, scope, snapshot, told)
        return with_documents(named, question, prior=prior, replies=replies)

    def _with_named_rules(
        self, project_id: str, scope: DataScope, snapshot: KnowledgeSnapshot, question: str
    ) -> KnowledgeSnapshot:
        """`snapshot` with the rules of a document the question (or a reply to what it asked
        back) names among the documents' definitions, in place of that document's own words
        of its name: for a person who reads the whole data alone, as the documents' other
        rules are (_with_rules). A read that fails leaves it as it was."""
        if self.named_rules is None or scope != EVERYTHING:
            return snapshot
        try:
            found = self.named_rules(project_id, snapshot, question)
        except Exception:
            log.exception("named rules for %s could not be read", project_id)
            return snapshot
        if not found:
            return snapshot
        held: list[DocumentDefinition] = snapshot._document_definitions
        own = {(d.document_id, d.word.casefold()) for d in found}
        kept = snapshot.model_copy()
        kept._document_definitions = [
            *(d for d in held if (d.document_id, d.word.casefold()) not in own),
            *found,
        ]
        return kept

    def _ask_index(self, project_id: str, version: int) -> None:
        """Ask the knowledge index to be brought up to `version`, once a version."""
        if self.request_index is None or self._index_requested.get(project_id) == version:
            return
        self._index_requested[project_id] = version
        try:
            self.request_index(project_id)
        except Exception as error:
            log.warning("knowledge_search.request_failed error=%s", type(error).__name__)

    def index_current(self, project_id: str, version: int) -> None:
        """A reader of the index other than a question (a definition's words looked up): the
        index behind the active version is asked up, as a question asks it (once a
        version), and searched as it is meanwhile."""
        if self.knowledge_search is None or self.version is not None:
            return
        try:
            indexed = self.knowledge_search.indexed_version(project_id)
        except Exception as error:
            log.warning("knowledge_search.ledger_unread error=%s", type(error).__name__)
            return
        if indexed != version:
            self._ask_index(project_id, version)

    def _searched(self, project_id: str, snapshot: KnowledgeSnapshot, text: str) -> Seeds | None:
        """The items the knowledge index finds for the question in the person's view; None
        when there is no index for the project yet. An index behind the active version, or
        whose records were not all found when it was written, is asked to be brought up
        (once a version) and searched as it is: the view decides what a hit of the version
        before still names."""
        if self.knowledge_search is None:
            return None
        try:
            indexed, unseen = self.knowledge_search.standing(project_id)
        except Exception as error:  # a help: linked without it
            log.warning("knowledge_search.ledger_unread error=%s", type(error).__name__)
            return None
        behind = indexed != snapshot.version and self.version is None
        if behind or (unseen and self.version is None):
            self._ask_index(project_id, snapshot.version)
        if indexed is None:
            return None
        tables, columns = snapshot._hidden or (frozenset(), frozenset())
        with span(
            "search.knowledge",
            behind=behind,
            version=snapshot.version,
            indexed=indexed,
            unseen=unseen,
        ) as record:
            # A help, never a wait: past its budget the question is linked without it
            # (over a large project's questions: p50 0.45 s, the slowest 6.3 s).
            running = _SEARCHES.submit(
                self.knowledge_search.find,
                snapshot,
                text,
                hidden_tables=tables,
                hidden_columns=columns,
            )
            try:
                return running.result(timeout=KNOWLEDGE_SEARCH_S)
            except FutureTimeout:
                record["outcome"] = "over_budget"
                log.warning("knowledge_search.over_budget s=%s", KNOWLEDGE_SEARCH_S)
                return None

    def _definitions(self, project_id: str) -> list[DocumentDefinition]:
        """The pending definitions; none when they cannot be read (the question is
        answered as it was before them, and the miss is logged)."""
        found = self._definitions_held(project_id)
        return [] if found is None else found

    def _definitions_held(self, project_id: str) -> list[DocumentDefinition] | None:
        """The pending definitions as their source holds them now: the read kept, while
        their source's revision read now (definitions_revision, the same in every process)
        is the one it was read at and it is under DEFINITIONS_KEPT_S old; else read again,
        kept at the revision read before it (a write between the two is read again next
        time). No revision to read, or it cannot be read: read again. None when they
        cannot be read (logged): no confirmed case holds then (cases)."""
        assert self.definitions is not None
        revision: object = None
        if self.definitions_revision is not None:
            try:
                revision = self.definitions_revision(project_id)
            except Exception:
                log.exception(
                    "question.document_definitions_revision_unread project=%s", project_id
                )
        kept = self._definitions_read.get(project_id)
        if (
            revision is not None
            and kept is not None
            and kept[1] == revision
            and time.monotonic() - kept[0] < DEFINITIONS_KEPT_S
        ):
            return kept[2]
        try:
            found = self.definitions(project_id)
        except Exception:
            log.exception("question.document_definitions_unread project=%s", project_id)
            return None
        if revision is not None:
            self._definitions_read[project_id] = (time.monotonic(), revision, found)
        return found

    def measure(self, project_id: str, user: str, request: MeasureInput) -> Check:
        """A steward's measurement over the knowledge its person sees."""
        from application.questions.membership_writes import admit_spec

        # This tool hides Membership in its schema and its Check has no membership
        # basis notes/Read. v1 admission stays closed even when the question writer is on.
        admit_spec(
            QuerySpec(
                answerable=True,
                measures=request.measures,
                dimensions=request.dimensions,
                filters=list[Condition | ConditionTree](request.filters),
                period=request.period,
            ),
            enabled=False,
        )
        snapshot = self.snapshot(project_id, user)
        scope = self.scopes(project_id, user)
        return measure(snapshot, request, self.sql_runner(project_id, snapshot, scope))

    @ending_picks
    def ask(
        self,
        project_id: str,
        text: str,
        snapshot: KnowledgeSnapshot,
        history: list[dict[str, str]] | None = None,
        scope: DataScope = EVERYTHING,
        answered: list[dict[str, str]] | None = None,
        later: Sequence[Path] = (),
        on_path: Callable[[str], None] | None = None,
        on_step: Callable[[str], None] | None = None,
        today: date | None = None,
        engine: SpecEngine | None = None,
        pins: Pins | None = None,
        split: bool = True,
        part: bool = False,
        chosen: Sequence[str] = (),
        billed: Billed | None = None,
        stop: Stop | None = None,
        response_language: ResponseLanguage | None = None,
        relationship_replay: bool = False,
        spec_aside: bool = False,
        told_earlier: Sequence[str] = (),
    ) -> Answer:
        """`today`: the day relative dates count from; None: today where the users are.
        `engine`: who writes the spec; None: the deployment's (a replay gives one).
        `pins`: the day and each table's newest data to read with, as they were (`pin`):
        nothing is measured, so a spec compiles as it did then. `billed`: where the
        queries are billed, the later paths' too when they are given it; the answer says
        the sum (billed_bytes). `stop`: the question it answers; stopped by its asker,
        Cancelled is raised at the next path or query, a running query stopped.
        `spec_aside`: the QuerySpec is not asked, only `later` (answer.SPEC_ASIDE).
        `told_earlier`: the terms of `answered` told in the turns before it (answer's)."""
        billed = billed if billed is not None else Billed()
        stopped = stop.requested if stop is not None else None
        fresh: Callable[[KnowledgeSnapshot], KnowledgeSnapshot] | None = None
        from application.questions.membership_writes import (
            MembershipWritesDisabled,
            admit_spec,
        )
        from application.questions.membership_writes import (
            writer as membership_writer,
        )
        from core.query.membership_intent import protected as membership_present
        from core.query.plan_only import chooses_a_role, selected_join_paths

        if isinstance(engine, ReplayEngine):
            admit_spec(engine.spec, enabled=self.membership_writes)
        elif engine is None and self.spec_engine == "llm_membership" and not self.membership_writes:
            raise MembershipWritesDisabled

        # Only the server's selected_spec path opts in, after validating the saved
        # choice and relationship signature. Other replays keep their usual path.
        resumed = engine.spec if relationship_replay and isinstance(engine, ReplayEngine) else None
        replay_selected = resumed is not None and bool(selected_join_paths(resumed))
        if relationship_replay and not replay_selected:
            raise ValueError("A verified relationship replay requires its selected spec")
        if pins is None:
            # Plan against the cached knowledge. Only a plan that needs to execute
            # refreshes its clocks; choices and proposals start no background scans.
            kept = self._kept_newest(project_id)
            measured = self._measure_on_demand(project_id, snapshot, kept)
            if measured is not None:

                def fresh(over: KnowledgeSnapshot) -> KnowledgeSnapshot:
                    if on_step is not None:
                        on_step("data_clock")
                    return _with_newest(over, measured(over))

            snapshot = _with_newest(snapshot, kept)
        else:
            snapshot, newest, today = pinned(snapshot, pins), pins.unmeasured(), pins.today
        client = self.model_client()
        start_by = time.monotonic() + LATER_PATHS_BY

        attempts: list[Answer] = []
        # What its knowledge search found, past the target alone (none ran: none), which
        # the confirmed cases are read against.
        searched: list[Seeds | None] = []
        # The confirmed cases it is written with, picked once (Picking) as soon as what they
        # are read against is in hand: at once within the target (nothing is searched
        # before its writer), past it once its knowledge search has found its metrics,
        # beside its tables' linking. None for a question past the target its knowledge
        # decides before any model call.
        picks = Picking(
            lambda deadline: self.cases(
                project_id,
                text,
                snapshot,
                scope,
                engine,
                client,
                searched[0] if searched else None,
                deadline=deadline,
            ),
            stopped,
        )

        def asked(over: KnowledgeSnapshot, *, alone: bool = False) -> Answer:
            """The question answered over `over`; `alone`: by the QuerySpec, no path after."""

            def linked_cases() -> tuple[list[VerifiedQuery], list[WorkedExample]]:
                # Of them, those of the tables this reading's prompt sends (on_linked).
                here = on_linked(picks.get(), over)
                return here, worked(here)

            here = Once(linked_cases)
            with (
                selected_scope(text, chosen),
                showing(lambda: here()[1]),
                picking(lambda: here()[0]),
                span(
                    "attempt",
                    attempt=len(attempts) + 1,
                    knowledge_version=over.version,
                    selected_hash=fingerprint(
                        sorted(over._linked.tables) if over._linked else None
                    ),
                    choices_hash=fingerprint(chosen),
                ) as attempt,
            ):
                found = answer(
                    text,
                    over,
                    client=client,
                    model_id=self.model_id,
                    engine=membership_writer(
                        engine
                        or spec_engine(self.spec_engine, client=client, model_id=self.model_id),
                        enabled=self.membership_writes,
                    ),
                    run_sql=self.sql_runner(project_id, snapshot, scope, billed, stop),
                    today=today or self._reference_day(),
                    history=history,
                    answered=answered,
                    told_earlier=told_earlier,
                    later=() if alone else later,
                    on_path=on_path,
                    on_step=on_step,
                    check=self.review,
                    start_by=start_by,
                    split=split,
                    part=part,
                    chosen=chosen,
                    fresh=fresh,
                    stopped=stopped,
                    # A relative period past the data's newest day, counted to it too: under
                    # pins as well, by the pinned newest days.
                    count_to_the_data=True,
                    response_language=response_language,
                    spec_aside=spec_aside,
                    lean=self.lean_paths,
                    look_again=self.second_look,
                )
                attempt["outcome"] = found.status
                attempt["failures"] = [
                    {"path": f.engine, "kind": f.kind, "code": f.code}
                    | ({"refused_for": f.refused_for} if f.refused_for else {})
                    for f in found.fallthrough
                ]
                if alone:
                    attempt["alone"] = "queryspec"
                attempt["spec_hash"] = (
                    fingerprint(found.spec.model_dump(mode="json")) if found.spec else None
                )
                if (read := here.known()) is not None and read[0]:
                    # The cases it was written with, and how many the spec's writer was shown.
                    attempt["cases"] = [c.id for c in read[0]]
                    attempt["worked"] = len(read[1])
                attempts.append(found)
                return found

        def unmeasured(found: Answer) -> Answer:
            found = found.model_copy(
                update={"billed_bytes": billed.bytes, "model_id": self.model_id}
            )
            # An answer that read no data (a reply in words, one asked back, a refusal)
            # says nothing of the newest data: it never waits for it to be measured.
            if not found.sql:
                return found
            if pins is not None:
                return _with_unmeasured(found, snapshot, newest)
            return _with_unmeasured(found, snapshot, kept)

        # The words the person taught it, replying to its questions back: in every prompt,
        # and what the knowledge defines of those their replies say.
        replies = _own_words(given["meaning"] for given in answered or ())
        # What the documents say of a reply's words is of what is asked too. And a follow-up is
        # about what the answer before it was: "and by region?" says nothing of its figure; and
        # about the request since then that got none.
        before, since = previous_answer(), unanswered_words()
        about = [text, *replies, *([] if before is None else [before.question]), *since]
        # A question back or a refusal the knowledge alone decides is said before any
        # model call, the tables' linking too (answer.early_choice, answer.early_missing).
        # Past the target the model also picks the tables (linking.link `pick`).
        past_target = linking.needed(snapshot)
        by_its_tables = self.select_always or past_target
        straight = replay_selected or not by_its_tables
        if straight:
            # Its cases are picked now, beside what is read before its writer's first
            # request (a question its knowledge decides first spends that pick, unread).
            picks.begin()
        if (
            straight
            or early_choice(snapshot, text, chosen) is not None
            or early_missing(snapshot, text) is not None
        ):
            view = snapshot
            if resumed is not None and by_its_tables:
                # Its tables are those its spec reads. What the documents state of them was given
                # to the one who wrote it, and what code keeps of that is not in the spec.
                tables = linking.of_spec(snapshot, resumed, text)
                view = self._linked_view(project_id, scope, snapshot, tables, about, True)
            # What reading its cases spent is its too, once it is read (none picked, none
            # spent; one still being read when it is answered is not waited for).
            return unmeasured(_with_tokens(asked(view), picks.tokens()))
        # Past the target the prompt is the question's tables in full (linking.py): the
        # person's view is what is linked, so no table they may not see is named. A
        # question those tables do not answer is linked once more with twice as many,
        # then said a miss; its answer is compiled and checked on the whole view.
        # Its own name: `chosen` is what the person picked before, which every answer reads.
        check_stopped(stopped)
        if on_step is not None:
            on_step("search")
        link_scope = fingerprint(
            {"project": project_id, "scope": AnsweredScope.of(scope).model_dump()}
        )
        find_by = words_to_find_by(snapshot, text)
        found_items = self._searched(project_id, snapshot, find_by)
        # Its cases are picked beside its tables' linking (a model's pick of the tables):
        # their search and reading wait while it does, not after it.
        searched.append(found_items)
        picks.begin()
        taught = [given["term"] for given in answered or ()]
        with span("search.tables", attempt=1):
            tables = linking.link(
                find_by,
                snapshot,
                client,
                self.model_id,
                cache=self.table_pick_cache,
                scope_key=link_scope,
                found=found_items,
                lean=self.lean_linking,
                pick=past_target,
                taught=taught,
                replies=replies,
                since=since,
            )
        if before is not None and before.tables - tables.tables:
            # A follow-up edits the answer before it: the tables that answer read are its
            # too, whatever its own words name.
            from core.query.prompt_knowledge import needed_tables

            tables = replace(
                tables,
                tables=frozenset(needed_tables(snapshot, tables.tables | before.tables, text)),
            )
        found = asked(self._linked_view(project_id, scope, snapshot, tables, about))
        # What the question cost is every call it made: the tables picked, each answer.
        spent = [tables.tokens, found.tokens]
        # A new authoring episode would forget this relationship, even if the first
        # episode refused its repair. Keep that relationship boundary across retries.
        relationship_failed = found.spec is not None and (
            chooses_a_role(found.spec, snapshot, picked=replay_selected)
            or membership_present(found.spec)
        )
        choice_failure = (
            found.status == "needs_clarification"
            or (found.refusal is not None and found.refusal.code == "scope.selection_mismatch")
            or any(f.code == "scope.selection_mismatch" for f in found.fallthrough)
        )
        from core.query.replanning import repair_for, within_budget

        repair = repair_for(snapshot, found, lean=self.lean_paths, opened=self.explore is not None)
        if repair.simpler and spec_aside:
            # A simpler way is the QuerySpec's to say, and this question is not asked of it.
            repair = replace(repair, simpler=False, kept="failed")
        if found.status in _LINKING_MISSES and repair.kept and not choice_failure:
            # Not a gap in the knowledge (replanning.py): its SQL ran and was doubted or
            # came back empty, or no path said anything of the tables. Wider tables would
            # only make the prompt larger; the first answer stands with its reasons.
            log.info("linking.kept %s", json.dumps({"why": repair.kept, "status": found.status}))
        elif (
            found.status in _LINKING_MISSES
            and not relationship_failed
            and not (choice_failure or repair.terminal)
        ):
            check_stopped(stopped)
            if on_step is not None:
                on_step("search")
            why = "simpler_way" if repair.simpler else "catalog_miss"
            with span("search.tables", attempt=2, reason=why):
                from core.query.prompt_knowledge import needed_tables

                if repair.codes and not repair.missing:
                    wider = replace(
                        tables,
                        tables=frozenset(
                            needed_tables(snapshot, tables.tables | repair.tables, text)
                        ),
                        tokens={},
                        repair=repair.codes,
                        ranked=tuple(sorted(repair.tables - tables.tables)),
                    )
                else:
                    wider = linking.link(
                        find_by,
                        snapshot,
                        client,
                        self.model_id,
                        most=2 * linking.MOST,
                        cache=self.table_pick_cache,
                        scope_key=link_scope,
                        found=found_items,
                        taught=taught,
                        replies=replies,
                        since=since,
                    )
                    if repair.codes or repair.tables:
                        # A name the tables shown lack (MISSING) lives on a table not
                        # linked: linked wider, with the tables the repair names first.
                        named = sorted(repair.tables - tables.tables)
                        wider = replace(
                            wider,
                            tables=frozenset(
                                needed_tables(snapshot, wider.tables | repair.tables, text)
                            ),
                            repair=repair.codes,
                            ranked=tuple(dict.fromkeys([*named, *wider.ranked])),
                        )
            spent.append(wider.tokens)
            first, picked = found, len(wider.tables)
            budget = _retry_budget()
            bounded = within_budget(snapshot, tables, wider, self._fits(text), budget)
            # A retry's reason is read beside the answer: in the asker's language too.
            from core.knowledge.forms import question_language

            reader = response_language or question_language(text, snapshot.base_language)
            if bounded is None:
                # Not even the tables asked before fit with room to spare: asked again,
                # the prompt would be refused before the model, so it is not asked.
                over = Fallthrough(
                    engine="linking",
                    kind="linking.over_budget",
                    reason=asked_words.asked(
                        "retry_over_budget",
                        options="",
                        language=reader,
                        asked=str(len(tables.tables)),
                        picked=str(picked),
                        budget=f"{budget:,}",
                    ),
                )
                found = found.model_copy(update={"fallthrough": [*found.fallthrough, over]})
            else:
                wider, left_out = bounded
                # A repeated selection gives the same model the same input and no new
                # evidence. Keep the first result and all its timings instead.
                if wider.tables != tables.tables or wider.repair:
                    view = self._linked_view(project_id, scope, snapshot, wider, about)
                    found = asked(view, alone=repair.simpler)
                    spent.append(found.tokens)
                if repair.simpler:
                    found = _simpler(first, found, tables, wider, reader)
                elif found.status in _LINKING_MISSES:
                    found = _retry_missed(first, found, wider, picked, left_out, reader)
        # And what reading its cases spent, read once they are picked.
        spent.append(picks.tokens())
        tokens = {k: sum(s.get(k, 0) for s in spent) for k in {k for s in spent for k in s}}
        elapsed = {
            key: sum(a.elapsed_ms.get(key, 0) for a in attempts)
            for key in {k for a in attempts for k in a.elapsed_ms}
        }
        found = found.model_copy(update={"tokens": tokens, "elapsed_ms": elapsed})
        return unmeasured(found)

    def _fits(self, question: str = "") -> tuple[Callable[[KnowledgeSnapshot], object], ...]:
        """Each path's catalog as it is fitted to its prompt (trim.fit), for the paths this
        runner asks: a widened retry is sent only as all of them fit (within_budget)."""
        from core.query import direct, intent, sparql

        return (
            (
                partial(intent.fitted_catalog, membership=True, question=question)
                if self.spec_engine == "llm_membership"
                else partial(intent.fitted_catalog, question=question)
            ),
            *(
                (
                    partial(
                        direct.fitted_catalog,
                        question=question,
                        **({"findings": True} if self._findings else {}),
                    ),
                )
                if self.direct
                else ()
            ),
            *((sparql.fitted_vocabulary,) if self.translate is not None else ()),
        )

    @property
    def _findings(self) -> bool:
        """What is known is told before the data is looked at for it."""
        return self.sql_findings or self.explore is not None

    def later(
        self,
        project_id: str,
        scope: DataScope,
        history: list[dict[str, str]] | None = None,
        today: date | None = None,
        billed: Billed | None = None,
        stop: Stop | None = None,
    ) -> list[Path]:
        """The paths after the QuerySpec, each over the person's scope: Ontop where it is
        deployed, then SQL the model writes. `today`: the day relative dates count from
        (an evaluation's run day); None: today where the users are. `billed`: where their
        queries are billed (the question's). `stop`: the question they answer."""
        today = today or self._reference_day()
        run_sql = self.later_runner(project_id, scope, billed, stop)
        # No look, nor one writing more, is begun once no later path would be.
        until = time.monotonic() + LATER_PATHS_BY
        lean = Lean(until) if self.lean_paths else None
        explore = None
        if self.explore is not None:
            explore = Explore(
                self.explore,
                self.explore_scan_bytes,
                self.patient_client() if self.patient_client is not None else None,
                until=until,
            )

        def shown(run: PathRun) -> PathRun:
            """The path, its answer showing the SQL as it ran: capped."""

            def capped(got: PathAnswer) -> PathAnswer:
                if not got.sql:
                    return got
                # The runner applied this same row cap; it changes no output columns.
                kept = got.model_copy(
                    update={"sql": later_sql(got.sql), "column_schema": got.column_schema}
                )
                kept._ran = later_sql(got._ran) if got._ran else ""
                if (again := got._again) is not None:
                    kept._again = lambda doubt: capped(again(doubt))
                return kept

            def answered(
                text: str, snapshot: KnowledgeSnapshot, periods: tuple[StatedPeriod, ...]
            ) -> PathAnswer:
                return capped(run(text, snapshot, periods))

            return answered

        paths = []
        if self.translate is not None:
            guard = self.ontop_skip_after_error
            ontop = sparql_path(
                project_id=project_id,
                client=self.model_client(),
                model_id=self.model_id,
                today=today,
                translate=guarded(self.translate)
                if self.ontop_skip_after_error
                else self.translate,
                run_sql=run_sql,
                stopped=stop.requested if stop is not None else None,
                lean=lean,
            )
            if guard:
                ontop = skipping(ontop)
            paths.append(Path("ontop", shown(ontop)))
        if self.direct:

            def direct(
                text: str, snapshot: KnowledgeSnapshot, periods: tuple[StatedPeriod, ...]
            ) -> PathAnswer:
                # The confirmed cases picked for this question (ask), for this person.
                examples = sql_examples(picked_now(), checks=explore is not None)
                return answer_directly(
                    text,
                    snapshot,
                    client=self.model_client(),
                    model_id=self.model_id,
                    run_sql=run_sql(snapshot),
                    today=today,
                    history=history,
                    examples=examples,
                    periods=periods,
                    explore=explore,
                    lean=lean,
                    findings=self._findings,
                )

            paths.append(Path("direct", shown(direct)))
        return paths


def _with_tokens(found: Answer, more: Mapping[str, int]) -> Answer:
    """`found` with `more` tokens added to its own."""
    if not more:
        return found
    tokens = {k: found.tokens.get(k, 0) + more.get(k, 0) for k in {*found.tokens, *more}}
    return found.model_copy(update={"tokens": tokens})


def _retry_budget() -> int:
    """The tokens a widened retry's prompts are fitted toward (replanning.py)."""
    from core.query import trim
    from core.query.replanning import RETRY_MARGIN_TOKENS

    return trim.TARGET_TOKENS - RETRY_MARGIN_TOKENS


def _own_words(meanings: Iterable[str]) -> list[str]:
    """What the person replied to what their question asked back, each reply once: of the
    meanings of the words they defined, their own words alone (told_parts.replies_of). A
    name only a model's reading of a reply says is none they said."""
    return list(dict.fromkeys(said for m in meanings for said in replies_of(m) if said))


def _route_unread(result: Answer) -> bool:
    """Whether the QuerySpec did not answer for a relationship: one it cannot write, or the one
    it was written by, which keeps the question from every later path (answer._held)."""
    if result.refusal is not None and result.refusal.code in _ROUTE_REFUSED:
        return True
    return any(fell.held_by == "join.via" for fell in result.fallthrough)


def _route_told_in_words(replies: Sequence[tuple[Question, Question]]) -> bool:
    """Whether a relationship this question asked back (a choice of routes, its options'
    join_path) was answered in the person's own words, not picked from the options."""
    for reply, original in replies:
        told = reply.term_answer
        asking = original.answer.clarification if original.answer else None
        if (
            told is not None
            and told.option is None
            and (told.text or "").strip()
            and asking is not None
            and any(option.join_path for option in asking.options)
        ):
            return True
    return False


def _ran(found: Answer) -> bool:
    """Whether any path of `found` ran SQL (kept on the answer or on a fall-through)."""
    return bool(found.sql) or any(f.sql for f in found.fallthrough)


def _retry_missed(
    first: Answer,
    retry: Answer,
    wider: linking.Linked,
    picked: int,
    left_out: int,
    reader: str,
) -> Answer:
    """A widened retry that did not answer either, said as such: which attempt failed and
    why, and by its kind whether it was for data it lacked. A retry that ran nothing
    (refused before any SQL) does not replace a first attempt whose SQL ran: that answer,
    its SQL and its reasons stand, the retry's after."""
    from core.query.replanning import says_missing

    kind = "linking.miss" if says_missing(retry) else "linking.retry_failed"
    said = {"most": wider.most, "status": retry.status, "left_out": left_out, "kind": kind}
    log.warning("linking.miss %s", json.dumps(said))
    within = "_within" if left_out else ""
    if retry is first:
        # Nothing new to send: the tables that fit are those it was asked with.
        reason = asked_words.asked(
            f"retry_same_tables{within}", options="", language=reader, picked=str(picked)
        )
    else:
        reason = asked_words.asked(
            f"retry_failed{within}",
            options="",
            language=reader,
            tables=str(len(wider.tables)),
            picked=str(picked),
            why=f": {retry.message.splitlines()[0]}" if retry.message else "",
        )
    missed = Fallthrough(engine="linking", kind=kind, reason=reason)
    if (
        retry is not first
        and retry.status != "needs_clarification"
        and _ran(first)
        and not _ran(retry)
    ):
        kept = [*first.fallthrough, *retry.fallthrough, missed]
        return first.model_copy(update={"fallthrough": kept})
    return retry.model_copy(update={"fallthrough": [*retry.fallthrough, missed]})


def _simpler(
    first: Answer,
    again: Answer,
    asked_with: linking.Linked,
    wider: linking.Linked,
    reader: str,
) -> Answer:
    """Of a question whose computation no path could say (replanning.Repair.simpler), what
    the QuerySpec alone made of it over wider tables: its answer when it reads one of the
    tables they added (a metric, a table that holds the figure counted), the computation
    it said it could not say still beyond it otherwise. Else the first answer stands, its
    reasons and that no simpler way was found."""
    if again is first:
        return first  # the tables wider linking gives are those it was asked with
    could_not = any(f.engine == "queryspec" and f.kind == "shape" for f in first.fallthrough)
    read = {t.id for t in again.read.tables} if again.read is not None else set()
    if again.status == "answered" and (read - asked_with.tables or not could_not):
        return again
    log.info("linking.no_simpler_way %s", json.dumps({"tables": len(wider.tables)}))
    said = Fallthrough(
        engine="linking",
        kind="linking.no_simpler_way",
        reason=asked_words.asked(
            "no_simpler_way", options="", language=reader, tables=str(len(wider.tables))
        ),
    )
    return first.model_copy(update={"fallthrough": [*first.fallthrough, said]})


def _stopped(question: Question, finished: dict[str, Any]) -> dict[str, Any]:
    """`finished`, an answer its asker stopped before it was kept, kept cancelled: what its
    queries were billed and its model's calls spent stay on its answer; nothing else of
    it is shown."""
    found = finished.get("answer")
    said = found if isinstance(found, Answer) else None
    # A failure's spend (no answer of its own) goes on the cancelled answer instead.
    spend = finished.get("spent") if isinstance(finished.get("spent"), QuestionSpend) else None
    return finished | {
        "status": "cancelled",
        "answer": Answer(
            question=question.question,
            status="cancelled",
            message=CANCELLED,
            knowledge_version=said.knowledge_version if said else 0,
            model_id=said.model_id if said else question.model_id,
            tokens=said.tokens if said else (spend.tokens if spend else {}),
            billed_bytes=said.billed_bytes if said else (spend.billed_bytes if spend else 0),
        ),
        "spent": None,
        "error": CANCELLED,
        "parts": [],
    }
