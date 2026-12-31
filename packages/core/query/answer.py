"""Answer a question: spec, SQL, execution, and results with code names."""

import hashlib
import itertools
import json
import logging
import pathlib
import re
import threading
import time
import traceback
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar, copy_context
from dataclasses import dataclass, field, replace
from datetime import date
from functools import partial
from typing import Any, Self

import sqlglot
from pydantic import BaseModel, Field, PrivateAttr, ValidationInfo, field_validator, model_validator
from pydantic.json_schema import SkipJsonSchema

from core.analysis.athena import QueryFailed, QueryResult, ScanStopped
from core.documents.evidence import DocumentEvidence
from core.knowledge.chosen_dates import among_of, chosen_column
from core.knowledge.forms import asked_in
from core.knowledge.identifiers import canonical_tables, on_source, physical_ids
from core.knowledge.json_columns import with_field_columns
from core.knowledge.labels import labelled, note_names, table_families, table_label
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge, TermRef
from core.query import (
    asked_outputs,
    blank_figures,
    codes_said,
    empty_items,
    figure_twice,
    given_numbers,
    joined_text,
    kept_units,
    one_of_dates,
    other_date,
    own_limits,
    path_progress,
    period_as_condition,
    period_coverage,
    repeated_rows,
    roster_kinds,
    second_look,
    spec_edit,
    told_parts,
    uncounted_rows,
    unheld_names,
    whole_list,
    whose_date,
    withheld_defaults,
)
from core.query import plan as plan_compiler
from core.query.alike_tables import chosen_notes, family_asked, family_choice, family_gate
from core.query.asked_outputs import AskedOutput
from core.query.asked_words import asked as asked_sentence
from core.query.assumed_words import (
    READ_AS,
    READ_BY,
    assumed_asked,
    by_own_limits,
    person_said,
    read_as,
)
from core.query.catalog_lacks import Found, lacks_all
from core.query.catalog_lacks import found as found_held
from core.query.chosen_relationship import as_chosen
from core.query.claims import attempt_shown, held_note, held_spec_reason, held_to_sql
from core.query.code_set_choice import code_set_choice
from core.query.column_schema import ColumnRole, ColumnSchema, read_schema, unknown_schema
from core.query.computed_terms import as_asked
from core.query.context import UNANSWERED, ContextTooLarge, ModelBusy
from core.query.counted_days import asked_on
from core.query.data_dates import held_to_days, measured_days
from core.query.default_filter import (
    DEFAULT_UNAPPLIED,
    counted_without,
    default_filter_notes,
    left_behind,
    placed_refs,
    required_conditions,
    spec_scope,
    sql_scope,
    unapplied_defaults,
    unapplied_notes,
    uncovered_reason,
    uncovered_tables,
    with_default_filters,
    without_placed,
)
from core.query.defined_rows_said import defined_rows_unsaid
from core.query.definition_choice import (
    compares_columns,
    definition_choice,
    document_definition_notes,
    formula_question,
    formula_repair,
    uncomputed_formulas,
    used_definition_notes,
)
from core.query.definition_notes import definition_notes
from core.query.definitions_read import read_with
from core.query.engines import Authored, ModelSpecEngine, ReplayEngine, SpecEngine
from core.query.evaluate import NotReadOnly, read_only_tables
from core.query.exact_numbers import as_told
from core.query.execution_trace import mark, span
from core.query.explored import Explored
from core.query.grounding import MissingEvidence
from core.query.grounding import check as grounding_check
from core.query.headings import headed
from core.query.in_force import rows_before
from core.query.intent import IntentError
from core.query.key_names import named_keys
from core.query.knowledge_use import used as knowledge_used
from core.query.lean import askable
from core.query.left_out import left_out_notes
from core.query.like_named import spec_misread
from core.query.log_base import base_notes
from core.query.meant_definitions import meant_asked
from core.query.metric_choice import (
    answered_namesake,
    asks_service,
    metric_asked,
    metric_choice,
    namesake_choice,
    threshold_choice,
)
from core.query.notes import TRUNCATED, Note, note, plain, texts
from core.query.outside_default import Copy, Outside
from core.query.part_unmet import unmet_note, without_figures
from core.query.partial_ids import prefix_reading
from core.query.path import (
    UNCHANGED,
    Fallthrough,
    Path,
    PathAnswer,
    StatedPeriod,
    Undefined,
    parallel_types,
    stated_periods,
    types_for,
)
from core.query.paths_apart import paths_apart
from core.query.paths_apart import repair as paths_apart_repair
from core.query.per_subject import not_a_choice
from core.query.period_calendar import calendar_asked, calendar_guessed
from core.query.plan import binding
from core.query.plan.bound import BoundRoster
from core.query.plan.chosen_dates import chosen_text, with_chosen_of
from core.query.plan.crash import digest, unplanned_field
from core.query.plan.errors import ResolveError
from core.query.plan.resolve_tables import DATA_UNMET, dead_joins, scope_orphans
from core.query.plan_only import chooses_a_role, plan_only, with_paths_of
from core.query.previous_answer import FOLLOWS_ELSEWHERE
from core.query.proposals import (
    SPEC_ASK_UNASKED,
    asked_again,
    asked_before,
    left_unasked,
    options_of,
    rest_asked,
    unasked_clarification,
    unasked_repair,
)
from core.query.read import Read, ReadJoin, ReadMembership, answer_read
from core.query.refusals import KO, UNRESOLVED_EMPTY
from core.query.relative_days import (
    PeriodAsked,
    as_carried,
    carried,
    carried_said,
    days_not_stated,
    month_last_weeks,
    resolved,
    told_lengths,
)
from core.query.requested_service import requested_service
from core.query.restated_rows import answer_notes
from core.query.restricting_words import Unkept
from core.query.result_types import same_copy_column_types
from core.query.result_window import (
    ORDER_UNPROVED_MESSAGE,
    WINDOW_MISMATCH,
    ResultWindow,
    WindowMismatch,
    canonical_sql_hash,
    trim_window,
)
from core.query.retry_policy import SelectionMismatch, semantic_failure
from core.query.review import (
    REFUSED_KINDS,
    Review,
    read_of,
    review,
    rules_applied,
    same_column,
)
from core.query.row_cap import at_most, count_of, counting, limit_of
from core.query.row_keys import with_row_keys
from core.query.rules_beside import unfound_notes
from core.query.rules_unheld import RULE_SHAPE, RULE_UNHELD, RuleUnheld
from core.query.said import Said, without_sentences
from core.query.said import quoted as quoted_in
from core.query.scan_estimate import (
    QUESTION_SCAN_BUDGET_BYTES,
    Estimate,
    ReadEstimate,
    estimate,
    fits,
    read_estimate,
)
from core.query.scope_selection import (
    EXPLICIT_PARTS,
    PART_CHARACTERS,
    ScopeSelection,
    scope_selection,
)
from core.query.sentences import without
from core.query.service_choice import (
    SERVICE_OPTIONS,
    empty_elsewhere,
    held_apart,
    person_words,
    service_choice,
    service_gate,
    spec_columns,
)
from core.query.settle import (
    NO_TIME,
    SenseReading,
    by_sense,
    on_which_date,
    row_dates,
    settle,
    stated_on,
)
from core.query.shared_names import shared_name_notes
from core.query.shown_reason import shown_clarification, shown_reason
from core.query.shown_values import (
    NO_VALUE,
    column_labels,
    document_label_notes,
    label_identifier,
    label_name,
    no_value_notes,
)
from core.query.sparql import CONSTRUCT_MISSING, construct_refusal
from core.query.spec import (
    ROWS_SHOWN,
    Clarification,
    Condition,
    ConditionTree,
    Measure,
    Option,
    Period,
    QuerySpec,
    column_leaves,
    condition_columns,
    left_for_its_shape,
)
from core.query.spec_attempt import ROLES_KEPT, SENT_BACK, AttemptState
from core.query.spec_result import all_empty as _all_empty
from core.query.spec_result import says_nothing as _says_nothing
from core.query.spec_result import zero as _zero
from core.query.spec_running import plans, spec_runs
from core.query.terms import grounded_options
from core.query.unread_conditions import CONDITION_UNREAD, UNREAD_SAID, unread
from core.query.untold_values import Given
from core.query.value_gaps import unnumbered, with_said
from core.query.value_probe import (
    PROBE_BYTES,
    Probe,
    literals,
    options_holding,
    probing,
    quoted,
    resolved_by_value,
)
from core.query.whose_ids import Mixed, of_another
from core.sources.athena_glue import SourceUnreachable
from core.sqltree import UNREAD
from core.stopping import Stopped, heeding, set_aside, unless_unwanted
from core.stopping import check as check_stopped

log = logging.getLogger(__name__)

# The knowledge given, with each table's newest data as measured now (answer's `fresh`).
Fresh = Callable[[KnowledgeSnapshot], KnowledgeSnapshot]


def _fresh_for_plan(
    fresh: Fresh,
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    question: str,
    today: date,
    chosen: Sequence[str] = (),
) -> KnowledgeSnapshot:
    """Measure a proven dependency subset while retaining the full execution catalog."""
    from core.query.clock_tables import clock_tables

    needed = clock_tables(snapshot, spec, question, today, chosen=chosen)
    known = {table.id for table in snapshot.tables}
    if needed is None or not needed <= known:
        return fresh(snapshot)
    selected = snapshot.model_copy(
        update={"tables": [table for table in snapshot.tables if table.id in needed]}
    )
    found = {table.id: table for table in fresh(selected).tables}
    return snapshot.model_copy(
        update={"tables": [found.get(table.id, table) for table in snapshot.tables]}
    )


class Refusal(BaseModel):
    """Why a spec was not answered: a code of query/refusals.py and its values, for the
    screen to say in the person's language (the answer's `message` says it in the reader's,
    answer.answer: what a release that does not know the code shows, and what a reader of
    the API, MCP or the agent chat reads)."""

    code: str
    params: dict[str, str | int | float] = {}


def _refusal(code: str, params: dict[str, Any]) -> Refusal:
    if code in {"membership.time", "membership.unsupported", "membership.unverified"}:
        # These messages have no public placeholders. Verification diagnostics may
        # name a private rule dependency, even when the selected axis is visible.
        params = {}
    return Refusal(
        code=code,
        params={k: v if isinstance(v, str | int | float) else str(v) for k, v in params.items()},
    )


class PlanCrash(BaseModel):
    """A plan.crash of one spec: what was compiled, the exception's type and words, and the
    frames of the plan compiler it passed through (file:function:line), to reproduce it."""

    spec_hash: str
    spec: QuerySpec
    error: str
    frames: list[str] = []


class Answer(BaseModel):
    question: str
    # answered | needs_clarification | not_answerable | failed | chat | split | cancelled
    status: str
    coverage: dict[str, Any] = Field(default_factory=dict, exclude_if=lambda value: not value)
    spec: QuerySpec | None = None
    # The path that wrote the SQL: the QuerySpec, compiled to SQL here; or a later path.
    engine: str = "queryspec"
    # The spec engine that wrote the QuerySpec (engines.py).
    spec_engine: str = ""
    # The model its calls were made to (QuestionRunner.ask); "": an answer kept before it
    # was said, or made by no model (a greeting replied to).
    model_id: str = ""
    sql: str = ""
    # The same SQL laid out for reading.
    sql_pretty: str = ""
    columns: list[str] = []
    # Each column's type as the engine said it (decimal(38,2), bigint, varchar, date), in
    # the columns' order; a code's name looked up from its code list after the SQL is
    # text, varchar. "" at a position: that column's type is not known, shown as text.
    # Empty: none known (an answer stored before types were kept), all shown as text.
    column_types: list[str] = []
    # Metadata belongs to this exact rendered result. Absence is a legacy/unknown
    # contract, never permission to reconstruct roles from labels or an old spec.
    column_schema: ColumnSchema | None = Field(default=None, exclude_if=lambda value: value is None)
    # How each column reads (readings.py), in the columns' order: "percent" a share of a
    # whole, "percentage_points" a difference between fractions, "usd" a dollar amount,
    # "number", or "" when unknown.
    # Display metadata never changes the raw returned cells.
    column_readings: list[str] = []
    # Of the columns, those that show what the question asks for, by their positions in the order
    # it asks for them (asked_outputs.asked_at); the others are beside them to read them by. Empty:
    # every column as it stands, or not known (an answer stored before this was kept).
    asked_columns: list[int] = Field(default=[], exclude_if=lambda value: not value)
    # What a person reads over a column its query named for itself alone (a SPARQL's variable), by
    # its name in `columns` (headings.headed), which stays the one its SQL returns it by. Empty:
    # each is read by its name, or none was kept (an answer stored before this was).
    headings: dict[str, str] = Field(default={}, exclude_if=lambda value: not value)
    rows: list[list[str | None]] = []
    # Of rows cut at those shown (answer.truncated): how many its SQL returns in all, as
    # counted (_row_total). None: rows not cut (all shown are all there are), or cut and
    # not counted, only known to be more than shown (answer.rows_uncounted).
    total_rows: int | None = Field(default=None, exclude_if=lambda value: value is None)
    # How it was computed, each a code with its values (notes.py); the screen says them.
    notes: list[Note] = []
    # How the spec read the question, in the person's words (shown_reason): the spec's
    # reason without its fields' names, the catalog's names as their labels. Empty: none,
    # or an answer stored before it was kept (its spec's reason is shown then).
    reason_shown: str = ""
    message: str = ""
    # The spec's refusal when it is the answer (not_answerable by a compiler's code).
    refusal: Refusal | None = None
    knowledge_version: int
    # Asked back: a word the knowledge does not know, with candidates to choose from.
    clarification: Clarification | None = None
    # A host-generated form for explicitly choosing saved queries beyond automatic splitting.
    scope_selection: ScopeSelection | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    # Split (status split): the independent questions it asks, each answered on its own.
    parts: list[str] = []
    elapsed_ms: dict[str, int] = {}
    tokens: dict[str, int] = {}
    # What the answering query scanned (a scan floor's sample beside `estimate`).
    scanned_bytes: int = 0
    # What every query the question ran was billed, answered or not: the answer's, a
    # query stopped at its cap or failed, a check, a later path's (QuestionRunner.ask).
    billed_bytes: int = 0
    # What the QuerySpec path's estimate said its SQL scans, beside what it scanned: a
    # sample of the table's scan floor (knowledge/scan_floor.py). None: not answered by it.
    estimate: ReadEstimate | None = None
    # What a path wrote before its SQL when that is not the SQL (Ontop's SPARQL).
    source: str = ""
    # The paths that did not answer, and why, before the one that did.
    fallthrough: list[Fallthrough] = []
    # What the project's documents say about what the answer is about (from the graph).
    evidence: list[DocumentEvidence] = []
    # What the answering path read (read.py); None: not recorded (an answer stored before
    # it was, or one that did not answer).
    read: Read | None = None
    # What the answering path's writer looked at before its SQL, learned and rests it on
    # (explore.py); None: it looked at nothing.
    explored: Explored | None = Field(default=None, exclude_if=lambda value: value is None)
    # The plan compiler's crash on this question's spec (plan.crash), kept with the answer
    # so one occurrence is read back by its spec_hash (knoria_ops fallthroughs): the spec as it was
    # compiled, never in the logs. Never served either (its frames are the server's): the
    # question store writes it (question_store.stored_json). None: no crash, or an answer
    # stored before this was.
    plan_crash: PlanCrash | None = Field(default=None, exclude=True)
    # The spec as its writer wrote it for the reading that gave this answer, the person's
    # replies applied, before the code found its days, placed its definitions and default
    # filters: what a confirmed answer is shown as to a later question's writer
    # (application/questions/verified_examples.py). Never served: the question store
    # writes it (question_store.stored_json). None: not answered by a written spec (a
    # later path's SQL answered), or an answer stored before this was kept.
    written: QuerySpec | None = Field(default=None, exclude=True)
    # The definitions of its conversation in hand when it was answered, each word's digest
    # (worked_examples.conversation_definitions): a confirmed answer is shown to another
    # conversation only where it defines each alike. Never served, written as `written` is.
    conversation_definitions: dict[str, str] = Field(default={}, exclude=True)
    # The documents' definitions its question and SQL were read with, each key's digest
    # (definitions_read.read_with): a confirmed answer is shown to a later question only
    # while they are read alike. Never served, written as `written` is. None: it did not
    # answer, or it was stored before they were recorded.
    document_definitions: dict[str, str] | None = Field(default=None, exclude=True)
    # A whole-report replacement belongs to the clarification chain. Its positive wording
    # identifies what was computed if a person later confirms the answer as an example.
    corrected_request: SkipJsonSchema[str] = Field(default="", exclude=True, repr=False)
    # What the words of every model that wrote this answer's texts claim, quoted (said.py:
    # the spec's, a later path's and the attempts' before it): held to the SQL, the
    # measured days and the rows once the answer is whole. In-process only: never stored,
    # served or sent to a model.
    said: SkipJsonSchema[list[Said]] = Field(default=[], exclude=True, repr=False)
    # The relative periods the QuerySpec path found the days of, for the paths after it
    # (said to them as facts); not stored or shown.
    _periods: tuple[StatedPeriod, ...] = PrivateAttr(default=())
    # What the question asked the result to show, as the later path's writer recorded it
    # (asked_outputs.py): the columns a key's name may go beside (key_names); not stored.
    _outputs: tuple[AskedOutput, ...] = PrivateAttr(default=())
    # What that writer says a person reads over its columns (headings.by_variable); not stored.
    _headings: dict[str, str] = PrivateAttr(default_factory=dict)
    # Of rows cut at those shown: the count of all of them its SQL returns (_row_total),
    # run once on the answer kept (_rows_said), never on a reading set aside.
    _count_rows: Callable[[], int | None] | None = PrivateAttr(default=None)
    # Of an answer held to a default filter that holds whose rows they are: the same
    # query counted without it (outside_default), run only when the answer kept says
    # nothing or looks one entity up (_outside_asked), never on a reading set aside.
    _count_outside: Outside | None = PrivateAttr(default=None)
    # The SQL as it ran, where that is not the one shown: it held the project's default filters
    # that the person may not read (query/withheld_defaults). In-process only.
    _ran: str = PrivateAttr(default="")
    # The specifications it was stored with that this release cannot read, by field
    # (application/questions/later_specs.py): not the answer's here, written back with it.
    _unread: dict[str, Any] = PrivateAttr(default_factory=dict)

    @property
    def ran(self) -> str:
        """The SQL whose rows these are: what is counted beside them is counted on it."""
        return (self._ran or self.sql) if self.sql else ""

    @field_validator("column_schema", mode="before")
    @classmethod
    def _read_column_schema(cls, value: object, info: ValidationInfo) -> ColumnSchema | None:
        return read_schema(info.data.get("columns", []), value)

    @model_validator(mode="after")
    def _types_parallel(self) -> Self:
        parallel_types(self.columns, self.column_types)
        if self.status != "answered":
            self.column_schema = None
        if not {*self.asked_columns} <= {*range(len(self.columns))}:
            self.asked_columns = []
        return self

    def model_copy(self, *, update: Mapping[str, Any] | None = None, deep: bool = False) -> Self:
        """Prevent Pydantic's unchecked copy from attaching old roles to a new result.

        Even equal-width columns can have different roles after a projection, SQL,
        producer or calculation change. Such replacements must supply their own
        schema; wording-only corrections can retain the existing one. Revalidate
        explicitly supplied metadata too, without making legacy answers unreadable.
        """
        result = super().model_copy(update=update, deep=deep)
        if "asked_columns" not in (update or {}) and result.columns != self.columns:
            result.asked_columns = []  # positions among other columns
        if result.status != "answered":
            result.column_schema = None
            return result
        if update is not None and "column_schema" not in update:
            replaced = any(
                name in update and update[name] != getattr(self, name)
                for name in ("columns", "sql", "source", "engine")
            )
            if "spec" in update and update["spec"] is not self.spec:
                other = update["spec"]
                if isinstance(self.spec, QuerySpec) and isinstance(other, QuerySpec):
                    # Final wording may be corrected without replacing the executed
                    # computation. Every other spec change needs its own metadata.
                    prose = {"reason", "assumed_terms"}
                    replaced |= self.spec.model_dump(exclude=prose) != other.model_dump(
                        exclude=prose
                    )
                else:
                    replaced = True
            if replaced:
                result.column_schema = None
        result.column_schema = read_schema(result.columns, result.column_schema)
        return result

    @model_validator(mode="after")
    def _legacy_scope_selection(self) -> Self:
        """Restore only the exact old host overflow shape from its saved query parts.

        This adds read metadata without changing the historical wording or storage.
        The old limit is deliberately literal: a future automatic limit must not
        change which historical answers qualify. Redacted answers lack this shape.
        """
        spec, asked = self.spec, self.clarification
        if (
            self.scope_selection is not None
            or self.status != "needs_clarification"
            or spec is None
            or spec.answerable
            or spec.clarify is not None
            or len(spec.parts) <= 4
            or self.parts
            or asked is None
            or asked.kind != "choice"
            or asked.options
            or asked.term != self.question
        ):
            return self
        legacy = (
            "한 번에 4가지까지 나눠 답합니다. 먼저 알고 싶은 것을 "
            "4가지 이하로 물어 주세요: " + " / ".join(spec.parts)
        )
        if self.message == legacy and asked.question == legacy:
            self.scope_selection = scope_selection(
                self.question, self.knowledge_version, spec.parts
            )
        return self


def _logical_reads(snapshot: KnowledgeSnapshot, sql: str) -> set[str]:
    """The knowledge's tables a compiled SQL reads, by id, as the direct path checks its
    own (a physical name two sources share is no table of either: not counted, so a
    term's own table is not found read by it). Asked of a compiled spec, which has no
    `reads`, the check would crash every QuerySpec answer of a project with connection
    descriptions into the later paths."""
    known = physical_ids(snapshot)
    try:
        return {known[t.lower()] for t in read_only_tables(sql) if t.lower() in known}
    except NotReadOnly:
        return set()


@dataclass(frozen=True)
class _Ready:
    """A compiled spec as the answer path runs and reads it, whichever compiler wrote it."""

    sql: str
    checked_sql: str
    base_table: str
    notes: list[Note]
    rows: Callable[[list[list[Any]]], tuple[list[list[Any]], list[Note]]]
    # How many columns after the answer's own `rows` takes off (what they say is a note).
    carried: int = 0
    name_columns: dict[str, str] = field(default_factory=dict)
    kind_columns: dict[str, str] = field(default_factory=dict)
    code_columns: dict[str, str] = field(default_factory=dict)
    # A query whose rows are not the spec's breakdown and measures (a funnel's steps).
    labels: list[str] = field(default_factory=list)
    column_schema: ColumnSchema | None = None
    newest_kept: bool = False
    points: tuple[plan_compiler.PointCheck, ...] = ()
    # How it was computed (the plan's basis notes): said in the answer's read, not its notes.
    basis: list[Note] = field(default_factory=list)
    membership_read: ReadMembership | None = None
    membership_joins: tuple[ReadJoin, ...] = ()
    # What registers the things a breakdown lists every one of (Dimension.fill).
    roster: BoundRoster | None = None


def _planned(compiled: plan_compiler.PlanCompiled) -> _Ready:
    from core.query.membership_read import from_plan

    funnel = compiled.bound is not None and bool(compiled.bound.steps)
    membership, joins = from_plan(compiled)
    return _Ready(
        sql=compiled.sql,
        checked_sql=compiled.checked_sql,
        base_table=compiled.base_table,
        notes=[*compiled.head, *compiled.notes],
        basis=list(compiled.basis),
        rows=lambda rows: plan_compiler.answer_rows(compiled, rows),
        carried=len(compiled.carried),
        name_columns=compiled.name_columns,
        kind_columns=compiled.kind_columns,
        code_columns=compiled.code_columns,
        labels=list(compiled.labels) if funnel else [],
        column_schema=compiled.column_schema,
        newest_kept=compiled.newest_kept,
        points=compiled.points,
        membership_read=membership,
        membership_joins=joins,
        roster=compiled.bound.roster if compiled.bound is not None else None,
    )


@dataclass(frozen=True)
class _Compile:
    """A spec compiled to what runs, or why not: `told` is said to the model's retry
    ("[code] words"), `said` to the person, `refusal` coded; `ended`: no retry reads it
    again (the plan's own mistake, plan.crash or plan.render_mismatch: a later path tries,
    the crash kept in `crash`)."""

    ready: _Ready | None = None
    told: str = ""
    said: str = ""
    refusal: Refusal | None = None
    ended: bool = False
    crash: PlanCrash | None = None
    # Refused for one drill-across part the data does not link (plan PartUnmet): the
    # spec's figures that part aggregates (part_unmet.py).
    figures: tuple[int, ...] = ()


# The plan's own mistake on a spec (plan.crash, plan.render_mismatch): said, and a later
# path tries; for a construct only the plan answers (plan_only.py), none does, and these
# words are the answer: an internal error, kept with the question (answer.plan_crash). Not
# a reason of the question's own (a code set's crash is never said to be "a count per
# period bucket", the one construct the words were first written for).
# These words are asked_words' plan_failed and plan_crashed, in the reader's language.


# Refusals no other spec of the question answers: a later path does. A date of rows met on their
# newest day alone is read so as a condition too; and the one row a definition keeps of each thing
# (spec OneRow) is the code's: its writer could only leave the definition out.
_NO_OTHER_SPEC = frozenset(
    {"period.column_one_day", "condition.one_row_order", "condition.one_row_period"}
)


def _compiled(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    question: str,
    today: date,
    sense_read: tuple[int, ...] = (),
) -> _Compile:
    """The spec compiled by the plan compiler: its SQL, or its refusal as the reason it is
    not answered (the model's retry told it, coded), or the plan's own mistake. A crash,
    or a result the answer cannot lay out, is logged at ERROR by its digest (never the
    spec), coded, its record kept with the answer, and ends the path for a later one."""
    from core.query.parent_figures import parent_over_child
    from core.query.ratio_keys import counted_apart_ratio
    from core.query.refusals import KO

    if (apart := counted_apart_ratio(snapshot, spec)) is not None:
        # A ratio of its own counting two things (query/ratio_keys.py): told, read again.
        code, params = apart
        text = KO[code].format(**params)
        return _Compile(told=f"[{code}] {text}", said=text, refusal=_refusal(code, params))
    try:
        planned = plan_compiler.compile_plan(
            snapshot, spec, today_is=today, question=question, sense_read=sense_read
        )
    except plan_compiler.PlanRefusal as error:
        params = dict(error.params)
        record_shape = error.code == "plan.unplanned" and params.get("field") == "records_from"
        if record_shape:
            from core.query.record_source import UNVERIFIED, public_message
        told = f"[{error.code}] {error.text}"
        if error.code == "metric.unknown":
            from core.query.unknown_metric import near

            # Only the model's retry reads it, never the person (refusal and said stay).
            if hint := near(snapshot, str(params.get("metric", ""))):
                told = f"{told}\n{hint}"
        if error.code == "time.ambiguous" and (
            hint := one_of_dates.offered(snapshot, spec, str(params.get("table", "")))
        ):
            told = f"{told}\n{hint}"
        return _Compile(
            told=told,
            said=public_message() if record_shape else error.text,
            refusal=_refusal(UNVERIFIED, {}) if record_shape else _refusal(error.code, params),
            ended=record_shape
            or error.code in _NO_OTHER_SPEC
            or (error.code == "plan.unplanned" and _kept_whole(spec, str(params.get("field")))),
            figures=error.figures if isinstance(error, plan_compiler.PartUnmet) else (),
        )
    except Exception as error:  # the plan's mistake: coded, kept, a later path tries
        spec_hash = digest(spec.model_dump_json())
        log.exception("plan.crash %s", json.dumps({"spec_hash": spec_hash, **failure_of(error)}))
        return _failed("plan.crash", spec, _crash(spec_hash, spec, error))
    if not _plan_fits(spec, planned):
        spec_hash = digest(spec.model_dump_json())
        log.error("plan.render_mismatch %s", json.dumps({"spec_hash": spec_hash}))
        return _failed("plan.render_mismatch", spec)
    if planned.bound is not None and (over := parent_over_child(planned.bound)) is not None:
        # An average, a middle or a spread of a parent's columns over its child's rows
        # (query/parent_figures.py): told, read again; read so again, a later path answers.
        code, params = over
        text = KO[code].format(**params)
        return _Compile(told=f"[{code}] {text}", said=text, refusal=_refusal(code, params))
    return _Compile(ready=_planned(planned))


def _told_of_two(state: AttemptState, spec: QuerySpec, attempt: int) -> AttemptState | None:
    """A reading that holds its rows to two things, where a document says they have one, sent
    back as it was written, told as the compiler refuses two values asked of one column
    (route_rules.held_to_two): it may have kept a condition of the question before. None where it
    holds them to none, or to those it was told of already."""
    from core.query.contradiction import SPEC_CODE
    from core.query.refusals import KO
    from core.query.route_rules import held_to_two

    before = {two.said for two in state.of_two}
    new = (two for two in held_to_two(state.snapshot, spec) if two.said not in before)
    if (found := next(new, None)) is None:
        return None
    params = {"column": f"{found.rule.table}.{found.rule.column}"}
    said = KO[SPEC_CODE].format(**params)
    written = state.written or spec
    told = state.mend(
        attempt,
        written,
        f"[{SPEC_CODE}] {said}",
        "compile",
        SPEC_CODE,
        may_leave=found.without(canonical_tables(written, state.snapshot.table_aliases)),
    )
    of_two = (*state.of_two, found)
    return replace(told, of_two=of_two, last_refusal=_refusal(SPEC_CODE, params), last_said=said)


# What a question asks of a figure that no other shape of the spec says.
_ASKED_OF_A_FIGURE = (".repeats", ".when_missing")


def _kept_whole(spec: QuerySpec, field: str) -> bool:
    """Whether the writer, told that `field` is not planned, could only leave out what was
    asked: how a repeated subject counts, the one row kept of each thing and what a row's
    thing has elsewhere (the code's to say, never the writer's: spec Repeats, OneRow,
    ConditionTree.thing_rows), a figure unknown where one of its values is, a figure of every
    registered thing. A later path answers it as asked. Every bucket of a period is read again
    (it may be written another way), and so is a list, whose rows are all it shows."""
    counted = [level for level in (spec, spec.over) if level is not None and level.measures]
    every = (d for level in counted for d in level.dimensions if d.fill and d.time_grain is None)
    ours = {"one_row", "thing_rows"}.intersection(field.split("."))
    return field.endswith(_ASKED_OF_A_FIGURE) or bool(ours) or any(every)


def _more_compiled(
    snapshot: KnowledgeSnapshot,
    more: QuerySpec,
    question: str,
    today: date,
    sense_read: tuple[int, ...],
    added: str,
) -> _Compile | None:
    """A spec with what the code adds to it (`added`: the other keys of its rows,
    query/row_keys.py; every one of the things it is by, query/whole_list.py) compiled, None
    where it is not: the spec it is added to compiled, so a plan refusing the addition, or
    failing on it, leaves the spec as written (said at INFO, never as the plan's crash on the
    person's question)."""
    try:
        plan_compiler.compile_plan(
            snapshot, more, today_is=today, question=question, sense_read=sense_read
        )
    except Exception as error:
        said = {"spec_hash": digest(more.model_dump_json()), "error": type(error).__name__}
        code = getattr(error, "code", "")
        log.info("%s.uncompiled %s", added, json.dumps({**said, "code": code}))
        return None
    made = _compiled(snapshot, more, question, today, sense_read=sense_read)
    return made if made.ready is not None else None


def _failed(code: str, spec: QuerySpec, crash: PlanCrash | None = None) -> _Compile:
    said = asked_sentence("plan_crashed" if plan_only(spec) else "plan_failed", options="")
    return _Compile(told=said, said=said, refusal=_refusal(code, {}), ended=True, crash=crash)


def _rest_compiled(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    made: _Compile,
    question: str,
    today: date,
    reading: SenseReading,
) -> tuple[QuerySpec, _Compile, SenseReading, Note] | None:
    """The spec without the figures of its part the data does not link, compiled, with
    the note naming them: None when its figures are not each its own, or the rest does
    not compile either."""
    rest = without_figures(snapshot, spec, made.figures)
    if rest is None or made.refusal is None:
        return None
    kept = [i for i in range(len(spec.measures)) if i not in made.figures]
    at = {old: new for new, old in enumerate(kept)}
    read = tuple(at[i] for i in reading.read if i in at)
    compiled = _compiled(snapshot, rest, question, today, sense_read=read)
    if compiled.ready is None:
        return None
    said = unmet_note(spec, made.figures, made.refusal.params)
    return rest, compiled, replace(reading, spec=rest, read=read), said


# The independent queries a person's question is answered as, all of them, without
# asking which (asked for both, both queries are run); more are offered. Twice as many as
# are run at once: a report asked for item by item came to five, and was asked which of
# what it had just asked for to run (2026-12-31; four until then).
MOST_PARTS = 8


def as_parts(result: Answer, parts: Sequence[str], language: Any = None) -> Answer:
    """`result` answered as `parts`, each asked as a question of its own."""
    from core.query.asked_words import asked as ask_reader

    said = ask_reader("selected_scopes", options="", count=str(len(parts)), language=language)
    return result.model_copy(
        update={
            "status": "split",
            "parts": list(parts),
            "scope_selection": None,
            "clarification": None,
            "message": said,
        }
    )


def _split(result: Answer, parts: list[str], split: bool, part: bool = False) -> Answer:
    """A question asking independent computations is answered as all of them: up to
    MOST_PARTS, each asked as a question of its own (status split), which asks back only
    what of it is undecided (a service, a period, a definition). Splitting is how it is
    executed, not a choice the person makes: two requests that do not contradict are both
    run. More than that is offered as a saved selection first, so that no unbounded fan-out
    starts, and so is a part splitting again, which does not know how many its question
    already runs: its runner does (question_runner._in_its_place). Disabled splitting and
    unbounded proposals never fall through to a path that could execute just one query
    under the whole question's label.
    """
    from core.query.asked_words import asked as ask_reader

    listed = " / ".join(parts)
    if (
        split
        and not part
        and 1 < len(parts) <= MOST_PARTS
        and scope_selection(result.question, result.knowledge_version, parts) is not None
    ):
        return as_parts(result, parts)
    if not split and not part:
        said = ask_reader("split_disabled", options=listed)
        return result.model_copy(
            update={
                "status": "not_answerable",
                "parts": [],
                "scope_selection": None,
                "message": said,
            }
        )
    selection = (
        scope_selection(result.question, result.knowledge_version, parts)
        if len(parts) > 1
        else None
    )
    if selection is not None:
        question = ask_reader(
            "split_item" if part else "split_question", options=listed, count=str(len(parts))
        )
    elif not split:
        said = ask_reader("split_again", options=listed)
        return result.model_copy(
            update={
                "status": "not_answerable",
                "parts": [],
                "scope_selection": None,
                "message": said,
            }
        )
    elif len(parts) > EXPLICIT_PARTS:
        question = ask_reader("split_too_many", options=listed, count=str(EXPLICIT_PARTS))
    else:
        # Not too many: a part empty or longer than one saved query holds (scope_selection).
        question = ask_reader("split_invalid", options=listed, count=str(PART_CHARACTERS))
    asked = Clarification(kind="choice", term=result.question, question=question)
    return result.model_copy(
        update={
            "status": "needs_clarification",
            "parts": [],
            "clarification": asked,
            "scope_selection": selection,
            "message": asked.question,
        }
    )


def _by_spec(
    question: str,
    hinted: KnowledgeSnapshot,
    *,
    engine: SpecEngine,
    client: Any,
    model_id: str,
    run_sql: Callable[[str, str], QueryResult],
    today: date,
    history: list[dict[str, str]] | None,
    answered: list[dict[str, str]] | None,
    check: bool,
    on_step: Callable[[str], None],
    split: bool = True,
    part: bool = False,
    chosen: Sequence[str] = (),
    fresh: Fresh | None = None,
    look_again: bool = False,
) -> tuple[Answer, Fallthrough | None]:
    """The QuerySpec path, and why a later path should try when it did not answer.
    `chosen`: the members of a family (one per game) the person picked earlier in the
    conversation, for a question that names none (alike_tables.family_choice).
    `fresh`: the knowledge with each table's newest data as measured now, while the model
    reads `hinted` (the newest data as kept): the spec's days, its compile and its answer
    read the fresh one, so the days are code's whatever the model was shown. A JSON
    column's fields are columns of their table on this path (knowledge/json_columns.py)."""
    hinted = with_field_columns(hinted)
    result = Answer(
        question=question,
        status="failed",
        knowledge_version=hinted.version,
        spec_engine=engine.name,
    )
    sent_back: list[Note] = []
    stands: list[Answer] = []
    try:
        found, fell = _spec_path(
            result,
            question,
            hinted,
            engine=engine,
            client=client,
            model_id=model_id,
            run_sql=run_sql,
            today=today,
            history=history,
            answered=answered,
            check=check,
            on_step=on_step,
            split=split,
            part=part,
            chosen=chosen,
            fresh=fresh,
            look_again=look_again,
            sent_back=sent_back,
            stands=stands,
        )
        if stands and _gives_none(found, fell, stands[-1]):
            found, fell = _standing(stands[-1], result)
        # What a reading was sent back for, said on what the path gave (coded notes).
        if sent_back:
            found = found.model_copy(update={"notes": [*found.notes, *sent_back]})
        return found, fell
    except Exception as error:  # the path's mistake fails it, not the question
        if isinstance(error, plan_compiler.PlanRefusal) and error.code in {
            "path.ambiguous",
            "path.invalid",
        }:
            # Preparatory checks may resolve a relationship before _compiled does.
            return _ambiguous_path(result, hinted, _refusal(error.code, error.params), error.text)
        log.warning("answer.spec_path_failed %s", json.dumps(failure_of(error)))
        if stands:
            return _standing(stands[-1], result)
        said = asked_sentence("path_failed", options="")
        return result.model_copy(update={"message": said}), _fell("crash", said)


def _missed_dates(
    snapshot: KnowledgeSnapshot,
    written: QuerySpec,
    spec: QuerySpec,
    question: str,
    today: date,
    run_sql: Callable[..., QueryResult],
) -> list[other_date.Missed]:
    """Compare the writer's date conditions after the answer compiles. Count by the defaults and
    document exclusions settled for that answer, including any exception for this question."""
    lifted = counted_without(snapshot, spec)
    terms = [t for t in snapshot.terms if t.term not in lifted]
    held = snapshot.model_copy(update={"terms": terms})
    rows = _spec_rows(snapshot, question, today, (), run_sql, PROBE_BYTES)

    def count(asked: QuerySpec) -> list[list[str | None]] | None:
        probe = with_default_filters(held, asked, question)
        kept = uncounted_rows.for_probe(snapshot, probe, spec)
        return rows(withheld_defaults.beside(kept, spec)) if kept is not None else None

    return other_date.missed(snapshot, written, count)


def _gives_none(found: Answer, fell: Fallthrough | None, before: Answer) -> bool:
    """Whether the reading after one that answered (`before`) gives no answer in its place: it
    refuses, fails, or shows no row or no figure where that one did. A question it asks is the
    person's to answer, and what the review doubts of it is a later path's."""
    if found.status == "answered":
        return (fell is not None and fell.kind == "empty") or bool(before.rows and not found.rows)
    return found.status != "needs_clarification"


def _standing(answer: Answer, result: Answer) -> tuple[Answer, None]:
    """An answer read again for what it leaves out, as the path's: with what was spent since."""
    spent = {"tokens": result.tokens, "elapsed_ms": result.elapsed_ms}
    return answer.model_copy(update=spent), None


# A terminal refusal when no route in a genuine choice can be disclosed.
ACCESS_CONDITION = "access.condition"


def _ambiguous_path(
    result: Answer, snapshot: KnowledgeSnapshot, refusal: Refusal, said: str
) -> tuple[Answer, Fallthrough | None]:
    """A relationship's meaning cannot be chosen by retrying or writing different SQL."""
    from core.query.join_choice import NoVisibleRoute, offer

    result = result.model_copy(
        update={"sql": "", "rows": [], "columns": [], "column_types": [], "read": None}
    )
    asking = None
    lost = False
    if result.spec is not None:
        try:
            asking = offer(
                snapshot,
                result.spec,
                refusal.params,
                replace_invalid=refusal.code == "path.invalid",
            )
        except NoVisibleRoute:
            # No reply can settle a hidden choice. Discard the draft, including
            # its path names, and stop before document suggestions or fallback.
            message = asked_sentence(ACCESS_CONDITION, options="")
            blocked = Answer(
                question=result.question,
                status="not_answerable",
                message=message,
                knowledge_version=result.knowledge_version,
                elapsed_ms=result.elapsed_ms,
                tokens=result.tokens,
            )
            return blocked, _fell("not_answerable", message, code=ACCESS_CONDITION)
        except Exception as error:
            # Losing the choice UI must not allow another SQL path to guess a role.
            log.warning("answer.relationship_choices_failed %s", type(error).__name__)
            lost = True
    if asking is not None:
        return _asked_back(result.model_copy(update={"refusal": None}), snapshot, asking)
    refused = result.model_copy(
        update={
            "status": "not_answerable",
            "message": said,
            "refusal": refusal,
            "sql": "",
            "rows": [],
        }
    )
    # No route to ask (2026-12-05 ruling): a relationship the spec could not write is a
    # failure of its form, so the later paths read the question with joins of their own;
    # this refusal is the answer only when none of them answers (ROUTE_UNWRITTEN).
    kind = "not_answerable" if lost else ROUTE_UNWRITTEN
    return refused, _fell(kind, said).model_copy(update={"code": refusal.code})


# The QuerySpec path failing on its own mistake: said so (asked_words' path_failed), a
# later path tries.


# Where knoria's own packages sit: the folder holding core (packages/ in the repo,
# /var/task in a Lambda, where the libraries sit beside them).
_ROOT = pathlib.Path(__file__).resolve().parents[2]
_OWN = frozenset({"core", "application", "adapters", "mcp_contract"})


def _own_file(filename: str) -> str | None:
    """A traceback frame's file as a path from knoria's own packages (core/query/answer.py,
    knoria_worker/handler.py), or None for a library's or Python's own."""
    parts = pathlib.PurePath(filename).parts
    if "site-packages" in parts or "dist-packages" in parts:
        return None
    try:
        under = pathlib.Path(filename).resolve().relative_to(_ROOT).parts
    except OSError, ValueError:
        under = ()
    if under and under[0] in _OWN:
        return "/".join(under)
    # An app's package (knoria_api, knoria_worker, ...): under packages/apps/*/src in the
    # repo, beside core in a Lambda.
    for at, part in enumerate(parts):
        if part.startswith("knoria_"):
            return "/".join(parts[at:])
    return None


def failure_of(error: BaseException) -> dict[str, Any]:
    """An unexpected exception as a log can keep it: its type and where it was raised in
    knoria's code (file:function:line), never its message, which may hold the data."""
    frames = [
        f"{own}:{f.name}:{f.lineno}"
        for f in traceback.extract_tb(error.__traceback__)
        if (own := _own_file(f.filename)) is not None
    ]
    return {"error": type(error).__name__, "frames": frames}


def _combined_scope_tables(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> set[str] | None:
    """The combined family members, only when each has the same registered row scope.

    A family marker expands one reference to several tables. It can be acknowledged
    before refreshing dates only when no member adds a different customer/owner view.
    The actual query still refreshes and compiles every member after the person picks.
    """
    from core.knowledge.partitions import confirmed
    from core.query.alike_tables import _read
    from core.query.default_filter import default_filters
    from core.query.default_reading import scope_kind

    if not spec.combined:
        return set()
    families = confirmed(snapshot)
    read = set(_read(snapshot, spec, scope_refs=True))
    if any(table not in read or table not in families for table in spec.combined):
        return None
    members = {member for table in spec.combined for member in families[table]}
    scopes: dict[str, set[tuple[object, ...]]] = {member: set() for member in members}
    owners: set[str] = set()
    for term, ref in default_filters(snapshot):
        if ref.table is None or ref.table not in members:
            continue
        kind = scope_kind(snapshot, ref)
        bindings = [
            (concept.name, binding)
            for concept in snapshot.concepts
            for binding in concept.bindings
            if binding.table == ref.table and binding.columns == [ref.column]
        ]
        if any(not binding.aligned for _, binding in bindings):
            return None
        domains = frozenset((name, binding.identity_scope) for name, binding in bindings)
        scopes[ref.table].add(
            (
                term.term,
                term.source,
                term.meaning,
                ref.column,
                tuple(sorted(set(ref.values))),
                kind,
                domains,
            )
        )
        if kind is not None:
            owners.add(ref.table)
    for table in spec.combined:
        if any(
            member not in owners or scopes[member] != scopes[table] for member in families[table]
        ):
            return None
    return members


def _row_scope_before_fresh(
    result: Answer,
    spec: QuerySpec,
    snapshot: KnowledgeSnapshot,
    question: str,
    today: date,
    chosen: Sequence[str],
    *,
    split: bool,
    part: bool,
    replayed: bool,
    answered: list[dict[str, str]] | None,
) -> tuple[Answer, Fallthrough | None] | None:
    """A plain row listing can ask whose rows before measuring the data's dates.

    Earlier family/service/definition gates keep their order. Only a confirmed
    family expansion with identical row scopes may change the combined markers;
    probes, questions and other rewrites keep the normal fresh-data path.
    This preflight never executes SQL or skips refresh for an approved query.
    """
    from core.query.alike_tables import _read as spec_tables
    from core.query.data_availability import DataUnavailable, ensure_available
    from core.query.scope_choice import scope_choice
    from core.query.settle import _dated
    from core.query.words import contained_term

    if (
        not spec.answerable
        or not spec.dimensions
        or spec.measures
        or spec.time_sense != "unstated"
        or any(
            (
                spec.period,
                spec.period_relative,
                spec.over,
                spec.funnel,
                spec.during,
                spec.windows,
                spec.rows_in,
                spec.top,
                spec.top_per_group,
                spec.top_share,
                spec.compare,
                spec.offset,
                spec.clarify,
                spec.parts,
                spec.chat,
                spec.unsupported,
            )
        )
        or any(d.rows_in or d.bins is not None or d.time_grain or d.fill for d in spec.dimensions)
        or any(
            not isinstance(c, Condition)  # a tree (any_of, none_of, compared): no shortcut
            or c.code_set
            or c.reading
            or c.op not in {"=", "in", "like"}
            or (c.op == "like" and (not isinstance(c.value, str) or contained_term(c.value)))
            for c in spec.filters
        )
    ):
        return None
    candidate = canonical_tables(spec.model_copy(deep=True), snapshot.table_aliases)
    tables = {table.id: table for table in snapshot.tables}
    references = [(d.table, d.column) for d in candidate.dimensions]
    references.extend((c.table, c.column) for c in column_leaves(candidate.filters))
    for table_id, column_name in references:
        table = tables.get(table_id)
        column = next((c for c in table.columns if c.name == column_name), None) if table else None
        if column is None or _dated(column):
            return None
    service = requested_service(snapshot, question, chosen)
    if service is not None and service.mismatch(snapshot, candidate):
        return None
    if not replayed and (
        days_not_stated(question, candidate)
        or calendar_guessed(snapshot, candidate, answered, question)
        or period_coverage.unheld(snapshot, question, candidate)
    ):
        return None
    try:
        dated, period_said = resolved(snapshot, candidate, today, question, chosen)
    except PeriodAsked, ResolveError:
        return None
    if dated != candidate or period_said:
        return None
    reading = by_sense(snapshot, settle(snapshot, candidate))
    if reading.refused or reading.spec != candidate:
        return None
    scratch = result.model_copy(deep=True)
    needed_data = False

    def would_probe(_table: str, _column: str, _value: str) -> None:
        nonlocal needed_data
        needed_data = True

    deferred: list[bool] = []
    prepared, ended = _what_it_asks(
        scratch,
        candidate,
        snapshot,
        question,
        chosen,
        split,
        part,
        would_probe,
        [],
        deferred,
    )
    if ended is not None or needed_data:
        return None
    prepared, ended, _said = _service_asks(
        scratch, prepared, snapshot, question, chosen, would_probe
    )
    if ended is not None or needed_data:
        return None
    if deferred:
        prepared, ended = _metric_asks(scratch, prepared, snapshot, question, chosen)
    if (
        ended is not None
        or prepared.model_copy(update={"combined": candidate.combined}) != candidate
    ):
        return None
    combined = _combined_scope_tables(snapshot, prepared)
    if combined is None:
        return None
    try:
        ensure_available(snapshot, set(spec_tables(snapshot, prepared, scope_refs=True)) | combined)
    except DataUnavailable:
        return None
    held = with_default_filters(snapshot, prepared, question)
    scope = scope_choice(
        snapshot, held, prepared, [question, person_words() or ""], None, question, remember=False
    )
    if scope is None:
        return None
    scratch.spec = held
    return _asked_back(scratch, snapshot, scope)


def _edit_unkept(
    snapshot: KnowledgeSnapshot,
    authored: Authored,
    spec: QuerySpec,
    question: str,
    today: date,
    chosen: Sequence[str] = (),
    said: Sequence[Condition | ConditionTree] = (),
) -> list[str]:
    """What of the spec shown before the question `spec`, written as its edit, no longer
    holds and its record does not list as changed (spec_edit.unkept), a default filter the code
    places on it no more among it (default_filter.left_behind); none for a question
    with no spec before it, one not said to edit it, or a spec given again, nor for a
    question back or a refusal: it edits nothing, it asks or says why it cannot. Read as an
    edit dropping every part, a question back was sent back to keep them and never asked
    (BIRD-Interact, 2026-12-06/07: 16 follow-ups over five full runs, 15 of them questions
    back, ended "records.source_required", one task's in every run). `said`: the conditions
    it says of the whole question, read as a definition's own (HeldReading.conditions). Its days
    are compared, however each says them: the answer before is kept with its days, and a
    follow-up that says "in May" again was told that it had dropped 1 to 31 May (2026-12-31)."""
    from core.query.held import held_in
    from core.query.relative_days import in_days

    edit, edited = authored.edit, _spec_edited(authored)
    if edit is None or edited is None or authored.replayed or not spec.answerable:
        return []
    behind = {term.term for term, _ in left_behind(snapshot, edited, spec, question)}
    before = without_placed(snapshot, uncounted_rows.as_written(snapshot, edited), behind)
    before, spec = (in_days(snapshot, s, today, question, chosen) for s in (before, spec))
    return spec_edit.unkept(before, spec, edit.changed, held_in(snapshot), said, snapshot)


def _period_unmoved(
    snapshot: KnowledgeSnapshot, authored: Authored, spec: QuerySpec, question: str
) -> bool:
    """Whether its writer says that an edit is of another period than the answer shown before the
    question, and wrote the days of that one (spec_edit.unmoved), which the question does not say.
    Days beside a period it lists as the question's are sent back as such (days_not_stated,
    Unheld.beside)."""
    from core.query.relative_days import says_its_days

    edit, edited = authored.edit, _as_shown(snapshot, authored)
    if edit is None or edited is None or authored.replayed or not spec.answerable:
        return False
    if says_its_days(question, spec) or days_not_stated(question, spec, edit):
        return False
    return spec_edit.unmoved(edited, spec, edit.changed, snapshot)


def _left_out_notes(
    snapshot: KnowledgeSnapshot,
    authored: Authored,
    spec: QuerySpec,
    said: Sequence[Condition | ConditionTree],
) -> list[Note]:
    """What kept the rows of the answer shown before the question and keeps those of `spec`, its
    edit, no more: said where nothing is in its place (left_out). The default filters the code
    places are said by themselves (default_filter)."""
    from core.query.held import held_in

    before = _as_shown(snapshot, authored)
    return left_out_notes(before, spec, held_in(snapshot), said, snapshot) if before else []


def _as_shown(snapshot: KnowledgeSnapshot, authored: Authored) -> QuerySpec | None:
    """The spec its writer edits (_spec_edited) as it was shown it: without the default filters
    and the documents' rules the code placed."""
    edited = _spec_edited(authored)
    if edited is None:
        return None
    return without_placed(snapshot, uncounted_rows.as_written(snapshot, edited))


def _dated_as_before(
    snapshot: KnowledgeSnapshot,
    authored: Authored,
    spec: QuerySpec,
    question: str,
    today: date,
    chosen: Sequence[str] = (),
) -> QuerySpec:
    """`spec`, an edit of the answer shown before the question over the days that one counted, by
    the date it counted them by (spec_edit.dated_as_before)."""
    from core.query.relative_days import in_days

    edited = _as_shown(snapshot, authored)
    if edited is None or authored.edit is None or authored.replayed or not spec.answerable:
        return spec
    days = in_days(snapshot, spec, today, question, chosen)
    return spec_edit.dated_as_before(edited, spec, days, authored.edit.changed, snapshot)


def _spec_edited(authored: Authored) -> QuerySpec | None:
    """The spec of the answer shown before this question, where its writer edits it."""
    from core.query.previous_answer import previous_answer

    previous = previous_answer()
    if previous is None or authored.edit is None or not authored.edit.edits_previous:
        return None
    return previous.spec


def _settled_of_rows(authored: Authored, said: Iterable[str] = ()) -> uncounted_rows.Behind:
    """What was settled before a reading of the rows its documents leave out of every figure: by
    the answer it edits, and by its writer when it was asked of them (`said`: the rules whose rows
    it said this question is of)."""
    changed = authored.edit.changed if authored.edit is not None else []
    return uncounted_rows.behind(_spec_edited(authored), [c.previous for c in changed], said)


def _redefined_notes(
    snapshot: KnowledgeSnapshot, said: Sequence[Note], spec: QuerySpec
) -> list[Note]:
    """A definition the answer shown before applied as it was then, applied by this one as
    the person redefined it since (spec_edit.redefined): said, once."""
    from core.query.held import held_in
    from core.query.previous_answer import previous_answer

    previous = previous_answer()
    if previous is None or previous.spec is None:
        return []
    already = {n.params.get("term") for n in said if n.code == "held.changed"}
    # As that answer read it, with a number its own question gave a value of it.
    held = with_said(held_in(snapshot), [previous.spec], snapshot)
    return [
        note("held.changed", term=term)
        for term in spec_edit.redefined(previous.spec, spec, held)
        if term not in already
    ]


def _spec_path(
    result: Answer,
    question: str,
    hinted: KnowledgeSnapshot,
    *,
    engine: SpecEngine,
    client: Any,
    model_id: str,
    run_sql: Callable[[str, str], QueryResult],
    today: date,
    history: list[dict[str, str]] | None,
    answered: list[dict[str, str]] | None,
    check: bool,
    on_step: Callable[[str], None],
    split: bool,
    part: bool,
    chosen: Sequence[str],
    fresh: Fresh | None,
    look_again: bool,
    sent_back: list[Note],
    stands: list[Answer],
) -> tuple[Answer, Fallthrough | None]:
    """_by_spec's path: `result` the answer it fills in, kept with its spec when the path
    fails on a mistake of its own. `sent_back`: the notes of what a reading was sent back
    for, filled in as it is (said on the answer by _by_spec). `stands`: an answer its writer
    was told of and asked to write again, which stands where no reading after it gives one
    (_gives_none)."""
    from core.query.membership_intent import failed_authoring, historical
    from core.query.membership_intent import refused as membership_refused
    from core.query.previous_answer import previous_answer
    from core.query.refusals import KO
    from core.query.spec_attempt import (
        UNWRITTEN,
        FinishedReading,
        RetryReading,
        StoppedReading,
        author_reading,
        execute_query,
        own_rows,
        read_held,
        read_matches,
        read_meaning,
        read_period,
        read_scope,
        read_values,
    )
    from core.query.spec_compilation import after_compile
    from core.query.spec_result import after_review, check_rows

    state = AttemptState(hinted)

    def stop_membership(spec: QuerySpec) -> tuple[Answer, None]:
        code = "membership.time" if historical(spec) else "membership.unsupported"
        return result.model_copy(
            update={
                "spec": spec,
                "status": "not_answerable",
                "message": KO[code],
                "refusal": _refusal(code, {}),
            }
        ), None

    def record_spec(spec: QuerySpec) -> None:
        result.spec = spec

    def spend(more: dict[str, int]) -> None:
        result.tokens = _added(result.tokens, more)

    def no_ones(spec: QuerySpec, again: bool = False) -> list[told_parts.Unheld]:
        """The column's values `spec` reads as numbers no one gave (told_parts); `again`: as
        written once more by a writer told so."""
        reader = given_numbers.reader(client, model_id, state.snapshot, spend)
        return told_parts.spec_unsourced(state.snapshot, spec, reader, again)

    def refused_via() -> tuple[Answer, Fallthrough | None]:
        assert state.via_refused is not None
        refused, failure = state.via_refused
        return refused.model_copy(
            update={"tokens": result.tokens, "elapsed_ms": result.elapsed_ms}
        ), failure

    def read(state: AttemptState) -> Authored:
        return author_reading(engine, state, question, hinted, today, history, answered, chosen)

    def not_of_the_period(words: Sequence[str]) -> tuple[Answer, Fallthrough | None]:
        if state.doubted:
            return state.doubted
        said = note("period.unheld", words=", ".join(words))
        return result.model_copy(update={"message": said.text}), _fell("period.unheld", said.text)

    unsaid_spent = 0
    # The reading spent asking the rest of a question answered whose one figure was asked
    # already and cannot be computed (proposals.asked_again): it takes no other check's turn.
    partial_spent = 0
    # The reading spent on a refusal for want of what the catalog or this conversation
    # holds (_missing_found), or of the date a period is stated on where the rows counted have
    # one (settle.on_which_date): once, taking no other check's turn.
    missing_spent = 0
    # Whether a reading was sent back for a value the person's answers quote that its labels
    # do not write (told_parts.spec_quotes_unheld): once, whichever reading it was.
    quotes_sent = False
    # Whether one was for a period the dates of no figure hold, and the figures made of two
    # that one was for (period_coverage): once each, whichever reading it was. And the reading
    # sent back for those figures alone, till the next is read. It asks which of its questions
    # was meant, as one for what is said of a definition's rows does (restated_rows), so it
    # takes no other check's turn (`which_spent`).
    periods_sent = False
    # The ends by themselves it was asked of, whether each is a period of the question's: written
    # so again, it is.
    asked_ends: set[period_coverage.End] = set()
    sides_told: list[period_coverage.OneSided] = []
    sides_asked: Authored | None = None
    dated_by: QuerySpec | None = None  # the one whose periods the readings after it are of
    which_spent = 0
    # Whether one was for a column left on the nearest relationship where the same table is read
    # by a named one (paths_apart): once, whichever reading it was.
    apart_sent = False
    # Whether one was for the date rows are counted by: left unsaid beside the one the period is
    # named on (whose_date), or one of those its figures choose among (one_of_dates): once,
    # whichever reading it was.
    dates_sent = False
    # And whether it was for the first of them: a number made of rows of two dates that still says
    # neither is not answered as the one asked.
    whose_told = False
    # Whether one was for days the question does not state (relative_days): once, whichever
    # reading it was.
    days_sent = False
    # Whether the writer was told of a condition on a part of a date that no row meets by that
    # date and some do by another (other_date): once, whichever reading it was.
    dates_told = False
    # Whether a reading was sent back for a formula the question says that it does not
    # compute (the formula gate, _what_it_asks): once, in the readings' own turns. And the
    # definitions its writer was asked of, whether it counts one or the person's own limit in
    # its place (own_limits), and those it was told of (Uncomputed.once): what it writes then
    # stands.
    formula_sent = False
    own_asked: set[str] = set()
    formulas_told: set[str] = set()
    # Whether the writer was told of an answer that leaves rows out of a sum one item of which
    # they lack (empty_items), or shows a figure empty in every row (blank_figures): once,
    # whichever reading it was, the reading after it (`lacking_spent`) no other check's.
    lacking_told = False
    lacking_spent = 0
    names_told: list[unheld_names.Unheld] = []  # those of them that are names held nowhere
    # The reading spent on one not in shape (a field no spec has, a list with a bracket too
    # few): it says nothing of the question, so the one after it is read as this one would have
    # been, once, whichever reading it was (2026-12-27: a follow-up whose first was such a one,
    # its second right but for a period that quoted no words, was refused for the period: no
    # reading was left to tell it so).
    unread_spent = 0
    # The reading its writer gave of its own question back, shown to it before the person is
    # (second_look), or by the date it moved a condition to (other_date): read next in place of
    # one written anew, once each, whichever reading it was (`look_spent`). It takes no other
    # check's turn, and is checked as the one before it was.
    looked_at: Authored | None = None
    look_spent = 0
    # Whether its writer was asked of the rows a document leaves out of every figure and its spec
    # counts (uncounted_rows.asked_back): once, whichever reading it was. The rules whose rows it
    # said the question is of, for the readings after it too. And the reading it wrote when asked,
    # where that is read in place of the first (`rows_spent`), as one looked at again is.
    rows_asked = False
    rows_of_them: set[str] = set()
    rows_spent = 0
    # The words it read in its own way that it has shown to be settled by what it was given:
    # asked of no one after that, and said with the answer.
    settled: frozenset[str] = frozenset()
    from core.query import measurement_source

    source_review = measurement_source.SourceReview()
    # The restricting words sent back to be kept by what is given or asked (_sent_word_asked).
    sent_words: list[str] = []
    for attempt in itertools.count():
        # The readings spent on corrections, the one a value or a restricting word nothing
        # given says took aside (untold_values, restricting_words) or a column no path is said
        # of (paths_apart), and those asked which of two numbers was meant: they take no other
        # check's turn, each still sends its reading back once.
        tries = attempt - unsaid_spent - partial_spent - missing_spent - which_spent
        tries -= lacking_spent + unread_spent + look_spent + rows_spent
        second = looked_at is not None
        if not (second or state.can_read(attempt)):
            break
        if not second:
            on_step("retry" if attempt else "interpret")
        started = time.monotonic()
        try:
            if looked_at is not None:
                authored, looked_at = looked_at, None
            else:
                authored = read(state)
                result.tokens = _added(result.tokens, authored.tokens)
        except (ContextTooLarge, ModelBusy) as error:
            if state.via_repair is not None:
                return refused_via()
            if held_membership := failed_authoring(
                question, error.code, membership_writer=engine.name == "llm_membership"
            ):
                return stop_membership(held_membership)
            # Not asked (the knowledge it reads is past the budget), or not answered (the
            # model is busy): a later path, reading less or asked a moment later, may be.
            return result.model_copy(update={"message": str(error)}), _fell(error.code, str(error))
        except IntentError as error:
            if state.via_repair is not None:
                return refused_via()
            if held_membership := failed_authoring(
                question, error.code, membership_writer=engine.name == "llm_membership"
            ):
                return stop_membership(held_membership)
            if unread_spent or not error.raw:
                if state.doubted:
                    return state.doubted
                from core.query.record_source import REQUIRED, public_message

                if error.code == REQUIRED:
                    message = public_message(REQUIRED)
                    # Which fields of the reading failed, their paths and kinds and never
                    # their values (intent._validation_diagnostic): the record list it
                    # wrote may have failed on any field (BIRD-Interact 2026-12-06/07: 8
                    # of the 30 record-source endings over five full runs held no
                    # question back, their reason unrecorded).
                    log.warning(
                        "records.source_required fields=%s",
                        "; ".join(
                            line[2:]
                            for line in error.retry.diagnostic.splitlines()
                            if line.startswith("- ")
                        ),
                    )
                    return result.model_copy(
                        update={"message": message, "refusal": _refusal(REQUIRED, {})}
                    ), _fell(REQUIRED, message)
                # Stepping aside for the path that wrote the answer edited, or a reading the
                # model did not give in shape: why is the cascade's (the fall-through's
                # reason), never the reader's words. Said nothing, no later path answering
                # says it refused or failed in the reader's language (answer, _refusal_said;
                # BIRD-Interact s2d: the step-aside's Korean reason ended an English
                # follow-up; s2f: "모델이 질문을 해석하지 못했습니다." an English first turn).
                return result, _fell(error.code, str(error))
            # An answer out of shape is sent back once, as a spec that does not compile is:
            # the call it made and an error result. The call's bare template too
            # ({"$PARAMETER_NAME": "answerable"}): asked afresh, the same request, it came
            # back a template again in half the runs; sent back so, in none.
            unread_spent, state = 1, state.unread(attempt, error.retry)
            continue
        finally:
            result.elapsed_ms["intent"] = result.elapsed_ms.get("intent", 0) + int(
                (time.monotonic() - started) * 1000
            )
        # What reads this one knows the dates it chooses among those a row holds (chosen_dates).
        state = replace(state, snapshot=with_chosen_of(state.snapshot, authored.spec))
        if not authored.replayed:
            # A relationship its asker chose when this question asked which is not asked again.
            authored = replace(authored, spec=as_chosen(state.snapshot, authored.spec))
        if state.via_repair is not None:
            candidate = authored.spec
            if (grounded := _grounded_asked(candidate)) is not None:
                # Only a grounded question is adopted. The original executable spec
                # and its plan-only relationship remain; no probe or later engine runs.
                return _asked_back(result, state.snapshot, grounded)
            if authored.replayed or not state.via_repair.accepts(candidate):
                return refused_via()
        moved: tuple[str, ...] = ()
        if sides_asked is not None:
            # Asked about those figures alone, its writer was to leave the one of the period
            # be: held against the reading asked about (read_again). With nothing else new,
            # that one is answered, which lists the period its days are said by; and this is
            # no reading that left a part of the question out.
            again_read = period_coverage.read_again(
                state.snapshot, question, sides_asked.spec, authored.spec
            )
            if again_read.first or again_read.same:
                log.info("spec.first_reading_kept figures=%d", len(sides_told))
                authored = sides_asked
                state = replace(state, failed=None, why="", sent="")
            sides_asked, moved = None, again_read.moved
        if dated_by is not None:
            listed = period_coverage.with_its_periods(question, dated_by, authored.spec)
            authored = replace(authored, spec=listed)
        if state.why == _NAME_UNHELD and state.kept is not None and state.written is not None:
            # Told of a name, it left out what the name as stored says too: put back, its
            # relationship with it.
            whole = unheld_names.with_the_rest(
                state.snapshot, state.written, authored.spec, names_told
            )
            authored = replace(authored, spec=whole)
        if state.kept is not None:
            # Read again to mend one part of a reading whose roles are locked (AttemptState.
            # mend): it runs only if it keeps the relationships that reading selected; a
            # question back offering none is asked. Any other is not run, nor passed on: the
            # answer the reading gave before stands, else the question is refused, why it
            # was read again kept (BIRD-Interact s2u polar_2: a told number sent back under
            # a chosen join was refused with no reason, its repair never read).
            if (grounded := _grounded_asked(authored.spec)) is not None:
                return _asked_back(result, state.snapshot, grounded)
            if state.written is not None:
                kept_paths = with_paths_of(state.written, authored.spec, state.snapshot)
                authored = replace(authored, spec=kept_paths)
            if not state.keeps(authored.spec):
                if state.doubted:
                    return state.doubted
                if state.why == "compile":
                    # The compiler built nothing of the one before it: the relationships it
                    # selected are a later path's to read too (_held).
                    return _not_answered(result, state)
                return _relationship_unkept(result, state)
            if state.may_leave is not None or state.unsaid:
                state = replace(state, kept=None)  # what it selects now is its own to keep
        if moved:
            # The period by other days than the reading asked about: which of the two is right,
            # neither says, so neither is answered here.
            log.info("spec.readings_apart figures=%d", len(sides_told))
            return not_of_the_period(moved)
        # A word read as a computed figure is asked how it is computed (computed_terms).
        # A word read by the writer's own guess, no knowledge or person defining it, is asked
        # back before any answer rests on it (assumed_words), or said with the answer where it
        # is another name of what the data holds; a route a person picked is resumed as it
        # was read.
        person = person_said(question, history, answered)
        limited = by_own_limits(
            state.snapshot,
            question,
            authored.spec,
            partial(_was_given, state.snapshot, question, today, history, answered, chosen),
        )
        written = (
            authored.spec
            if authored.replayed
            else assumed_asked(state.snapshot, authored.spec, answered, person, settled, limited)
        )
        guess_said = read_as(state.snapshot, authored.spec, answered, person, settled)
        # The code's own question is asked as it wrote it, the writer's as the person is asked.
        spec = as_asked(written, answered, second) if written is authored.spec else written
        if (word := asked_again(state.snapshot, written, spec, answered)) is not None:
            if not partial_spent and not authored.replayed and state.via_repair is None:
                # Its one figure asked already and still not computable: the rest of the
                # question is answered, that figure named with what it needs; never a
                # whole refusal for it, never asked a third time (2026-12-05 ruling).
                partial_spent = 1
                state = replace(
                    state,
                    failed=(
                        authored.spec,
                        rest_asked(state.snapshot, word, told_parts.SPEC_ASK_MAPPING),
                    ),
                    why="partial",
                    readings=state.readings + 1,
                )
                continue
            if spec.clarify is not None:
                spec = spec.model_copy(
                    update={
                        "clarify": None,
                        "reason": asked_sentence("mapping_unsaid", options="", word=word),
                    }
                )
        if not authored.replayed and state.via_repair is None:
            from core.query.membership_intent import protected as has_membership

            # A selected relationship or membership stays with its original population.
            if not chooses_a_role(spec, state.snapshot) and not has_membership(spec):
                cases = measurement_source.review(state.snapshot, spec, question, chosen=chosen)
                if cases:
                    spec, asking, usage = source_review.bind(spec, cases, client, model_id)
                    result.tokens = _added(result.tokens, usage)
                    if asking is not None:
                        result.spec = spec
                        return _asked_back(result, state.snapshot, asking)
        spec = _dated_as_before(state.snapshot, authored, spec, question, today, chosen)
        # Asked of a definition (own_asked, formulas_told), or of a period's other end
        # (asked_ends), and written the same again: the first left out nothing.
        asked_of = bool(own_asked or formulas_told or asked_ends)
        # Told of a name its data does not hold, and kept: the question names what is not there.
        told_again = (asked_of and state.why == SENT_BACK) or state.why == _NAME_UNHELD
        same_again = told_again and state.written == spec
        call = canonical_tables(authored.spec, state.snapshot.table_aliases)
        state = replace(state, written=spec, call=call, edit=authored.edit)
        # Kept with the answer this reading gives (a reading doubted keeps its own copy).
        result.written = spec
        # A definition the person gave in this conversation, held (core.query.held): placed
        # by the code right after the spec is written, before anything reads it; written by
        # hand otherwise, or by an id held nowhere, sent back with the reading's other
        # repairs once (below), then applied over or refused, never silent.
        held_checked = (
            attempt == partial_spent + unread_spent + look_spent + rows_spent
            and not authored.replayed
            and state.via_repair is None
        )
        held = read_held(
            state.snapshot,
            spec,
            question,
            may_send_back=held_checked,
            may_tell_rows=state.rows_told is None
            and not authored.replayed
            and state.via_repair is None,
            replayed=authored.replayed,
            rows_told=state.rows_told,
            edits=_spec_edited(authored),
        )
        if held.refused is not None:
            code, params = held.refused
            said = KO[code].format(**params)
            refused = result.model_copy(
                update={
                    "spec": spec,
                    "status": "not_answerable",
                    "message": said,
                    "refusal": _refusal(code, params),
                }
            )
            return refused, _fell("compile", said, code=code) if code in UNWRITTEN else None
        if held.asking is not None:
            # A class its document gives no limit decides this question: asked, never filled in.
            result.spec = spec
            return _asked_back(result, state.snapshot, held.asking)
        if held.unplanned is not None:
            # A definition no figure of this spec computes as its document or its owner says
            # (query/document_pairs.py): written again it is the same, so a later path, told
            # what was settled, writes its own query.
            error = held.unplanned
            field = unplanned_field(error.params.get("field", ""))
            return result.model_copy(
                update={
                    "spec": spec,
                    "message": error.text,
                    "refusal": _refusal(error.code, error.params),
                }
            ), _fell("compile", error.text, shape=field, code=error.code)
        spec = held.spec
        own_asked.update(held.asked)
        held_said = [
            *held.notes,
            *_redefined_notes(state.snapshot, held.notes, spec),
            *([] if held_checked else binding.said(held.misbound)),
        ]
        result.spec = spec
        # Re-authoring could silently change a selected relationship, including a
        # selection supplied by the model itself. Only this exact reading may run. A path
        # named that is the one shortest relationship between its ends is no selection
        # (chooses_a_role): every reading and later path takes that join unasked, so a
        # doubt of its answer is read again and passes on as any other (BIRD-Interact
        # s2n: a transaction's one market join, named, held a doubted answer from the
        # later paths as "relationship unconfirmed").
        from core.query.membership_intent import protected as membership_present

        state = replace(
            state,
            roles_locked=chooses_a_role(spec, state.snapshot, picked=authored.replayed)
            or membership_present(spec),
        )
        if membership_refused(spec):
            return stop_membership(spec)
        if sent_words and (asking := _sent_word_asked(state.snapshot, spec, sent_words, answered)):
            # Sent back to ask a restricting word nothing defines, and read again into a
            # refusal asking nothing (BIRD-Interact s2d: no reason, no question back): the
            # word is asked, as the send-back said, never refused for want of it.
            return _asked_back(result, state.snapshot, asking)
        from core.query.record_source import record_list

        # An answer's record table is held to its shape; a question back's or a refusal's
        # names the records the question lists and reads none (spec._record_source_authored).
        if not authored.replayed and (
            (record_list(spec) and spec.records_from is None)
            or (spec.answerable and not record_list(spec) and spec.records_from is not None)
        ):
            from core.query.record_source import FORBIDDEN, MISSING, REQUIRED, public_message

            if tries:
                message = public_message(REQUIRED)
                log.warning(
                    "records.source_required written=%s",
                    "missing" if record_list(spec) else "outside a record list",
                )
                return result.model_copy(
                    update={"message": message, "spec": spec, "refusal": _refusal(REQUIRED, {})}
                ), _fell(REQUIRED, message)
            state = replace(
                state, failed=(spec, MISSING if record_list(spec) else FORBIDDEN), why="unreadable"
            )
            continue
        from core.query import condition_coverage, restricting_words, untold_values
        from core.query.restricting_words import ASK_CLARIFY

        spent = partial_spent + missing_spent + unread_spent + look_spent + rows_spent
        checked = attempt == spent and not authored.replayed
        # A value the person's answers in hand quote that the spec, writing labels, does not
        # write as told (told_parts.spec_quotes_unheld) is held to whichever reading answers,
        # not to the first written alone: one before it unreadable, or not compiled, never
        # was (BIRD-Interact s2v: a reply's labels written as the question's, on the reading
        # after an unreadable one). Sent back once; never a reading no other can follow (a
        # relationship chosen: only it runs), whose answer says it (told_parts.said).
        quotes_lost = (
            told_parts.spec_quotes_unheld(state.snapshot, spec)
            if not quotes_sent
            and not authored.replayed
            and state.via_repair is None
            and not state.roles_locked
            else []
        )
        # So is a period the question states that the dates of no figure hold (period_coverage),
        # and a figure made of a period's rows and of every date's, which may be read three ways.
        # Not of a spec sent back for what it writes of a held definition: its days are not in it.
        # One of a relationship chosen is read again as well, its relationship kept (mend).
        looked = not authored.replayed and state.via_repair is None and not held.correction
        undated = (
            period_coverage.unheld(state.snapshot, question, spec)
            if looked and not periods_sent
            else None
        )
        rates = (
            period_coverage.one_sided(state.snapshot, question, spec)
            if looked and not sides_told
            else []
        )
        # And a column read by no named relationship, of a table the same rows are read to by one,
        # here or in the answer this one edits.
        apart = (
            paths_apart(state.snapshot, spec, _as_shown(state.snapshot, authored))
            if looked and not apart_sent
            else []
        )
        dated = whose_date.own_dated(state.snapshot, spec) if looked and not dates_sent else None
        one_of = one_of_dates.on_one_of(state.snapshot, spec) if looked and not dates_sent else []
        sent = quotes_lost or undated or rates or held.correction or apart or dated or one_of
        if (checked or sent) and state.via_repair is None:
            # A condition the question states by a number that the spec holds nowhere, or
            # a number of the person's answer to what it asked back (told_parts): read once
            # more, told which. Read so again, it goes on as read: a number the spec says
            # another way (a share, a unit) is not refused for its form.
            in_units = kept_units.numbers_given(state.snapshot, spec) if checked else ()
            lost = condition_coverage.dropped(question, spec, in_units) if checked else []
            told_lost = [
                *(told_parts.spec_unheld(state.snapshot, spec) if checked else []),
                *quotes_lost,
            ]
            # A column's values read as numbers no one gave (value_mappings): read once
            # more, told to ask with proposals or to leave that figure out.
            unsourced = no_ones(spec) if checked else []
            # A figure left out that this conversation never asked for what it needs
            # (proposals.left_unasked): read once more, told to ask it back.
            unasked = _left_unasked(state.snapshot, spec) if checked else []
            # A value its conditions keep rows by that nothing given says, or a word of
            # the question narrowing its rows kept by nothing given (untold_values,
            # restricting_words): in the same turn, once.
            untold, unread = (
                _spec_unsaid(
                    state.snapshot,
                    question,
                    spec,
                    today,
                    history,
                    answered,
                    chosen,
                    restated=held.restated,
                    edit=authored.edit,
                )
                if checked
                else ([], [])
            )
            # A held definition written by hand otherwise, or by an id held nowhere, what is
            # said beside one that may be its own, and a number of one held in parts written
            # elsewhere than it applies (read_held).
            held_repair = held.correction
            misbound = list(held.misbound) if checked else []
            # A follow-up's edit of the spec shown before it that no longer holds a part of
            # it and does not list it as changed (spec_edit).
            edit_lost = (
                _edit_unkept(
                    state.snapshot, authored, spec, question, today, chosen, held.conditions
                )
                if checked
                else []
            )
            # And one that lists the period as changed and is of the days it was: told so where it
            # is not told of the question's own that it does not hold.
            beside = bool(undated and undated.beside)
            unmoved = (
                checked and not beside and _period_unmoved(state.snapshot, authored, spec, question)
            )
            # The question's words for the days of the answer before may write a number ("those 3
            # months"), and be no other period.
            kept_days = _DAYS_KEPT if beside and carried(spec) else ""
            # A code its writer names in saying how it read the question, and reads nowhere
            # (codes_said).
            unread_codes = codes_said.unread(state.snapshot, spec) if checked else []
            if (
                edit_lost
                or unmoved
                or lost
                or undated
                or rates
                or told_lost
                or unsourced
                or unasked
                or untold
                or unread
                or held_repair
                or misbound
                or apart
                or dated
                or one_of
                or unread_codes
            ):
                log.info(
                    "spec.condition_dropped %s periods=%s told=%d mapping=%d unasked=%d "
                    "untold=%d restricting=%d held=%d misbound=%d unkept=%d unmoved=%d apart=%d "
                    "dated=%d one_of=%d codes=%d",
                    json.dumps(lost, ensure_ascii=False),
                    json.dumps(
                        [
                            *((*undated.periods, *dict(undated.ends)) if undated else ()),
                            *(r.label for r in rates),
                        ],
                        ensure_ascii=False,
                    ),
                    len(told_lost),
                    len(unsourced),
                    len(unasked),
                    len(untold),
                    len(unread),
                    int(held_repair is not None),
                    len(misbound),
                    len(edit_lost),
                    int(unmoved),
                    len(apart),
                    int(dated is not None),
                    len(one_of),
                    len(unread_codes),
                )
                rules = state.snapshot._document_rules
                repairs = [
                    *([condition_coverage.repair(lost)] if lost else []),
                    *([period_coverage.repair(undated) + kept_days] if undated else []),
                    *([period_coverage.rate_repair(rates)] if rates else []),
                    *([told_parts.spec_repair(told_lost, spec)] if told_lost else []),
                    *([held_repair] if held_repair else []),
                    *([binding.repair(misbound)] if misbound else []),
                    *([paths_apart_repair(state.snapshot, apart)] if apart else []),
                    *([whose_date.repair(state.snapshot, spec, dated)] if dated else []),
                    *([one_of_dates.repair(state.snapshot, one_of)] if one_of else []),
                    *([spec_edit.unkept_message(edit_lost)] if edit_lost else []),
                    *([spec_edit.UNMOVED] if unmoved else []),
                    *([told_parts.spec_mapping_repair(unsourced)] if unsourced else []),
                    *([unasked_repair(unasked, SPEC_ASK_UNASKED)] if unasked else []),
                    *(
                        [untold_values.repair(untold, ASK_CLARIFY, ruled=bool(rules))]
                        if untold
                        else []
                    ),
                    *([restricting_words.sent_back(unread, ASK_CLARIFY)] if unread else []),
                    *([untold_values.REST_KEPT] if untold or unread else []),
                    *([codes_said.repair(state.snapshot, unread_codes)] if unread_codes else []),
                ]
                # Said on the answer, coded (what was sent back, and its values); a word
                # sent back to be asked if nothing defines it is asked, not refused, when
                # the next reading refuses without asking (_sent_word_asked).
                sent_back += [
                    *(note("sent_back.condition_dropped", words=w) for w in lost),
                    *(
                        note("sent_back.condition_dropped", words=w)
                        for w in (undated.periods if undated else ())
                    ),
                    *(note("sent_back.unkept", part=p) for p in edit_lost),
                    *(told_parts.mapping_sent(u) for u in unsourced),
                    *untold_values.sent_notes(untold),
                    *restricting_words.sent_notes(unread),
                ]
                sent_words += [u.record.words for u in unread]
                # Its first cause, coded as the answer says it: its fall-through's should
                # no reading after it answer (_not_answered), never a compiler's refusal.
                cause = next(
                    (
                        code
                        for code, found in (
                            ("sent_back.condition_dropped", lost or undated or rates),
                            *((u.note().code, told_lost) for u in told_lost[:1]),
                            ("held.unapplied", held_repair),
                            ("told.misbound", misbound),
                            ("path.unsaid", apart),
                            (whose_date.WHOSE_DATE, dated),
                            ("period.one_of_dates", one_of),
                            ("sent_back.unkept", edit_lost),
                            ("period.unstated", unmoved),
                            ("sent_back.mapping_unsourced", unsourced),
                            ("answer.figure_left_out", unasked),
                            ("sent_back.untold_value", untold),
                            *((n.code, unread) for n in restricting_words.sent_notes(unread)[:1]),
                            ("sent_back.code_unread", unread_codes),
                        )
                        if found
                    ),
                    "",
                )
                state = state.mend(
                    attempt,
                    spec,
                    "\n".join(repairs),
                    SENT_BACK,
                    cause,
                    held.rows_told,
                    unsaid=[one.table for one in apart],
                )
                quotes_sent = quotes_sent or bool(quotes_lost)
                periods_sent = periods_sent or bool(undated)
                asked_ends |= {end for _, end in undated.ends} if undated else set()
                apart_sent = apart_sent or bool(apart)
                dates_sent = dates_sent or dated is not None or bool(one_of)
                whose_told = whose_told or dated is not None
                sides_told += rates
                sides_asked = authored if rates and len(repairs) == 1 else None
                if rates or held.rows_told is not None:
                    dated_by = spec
                if undated and dated_by is not None:
                    # Told that no date holds it, a writer that lists it no more says it was none.
                    dated_by = period_coverage.with_periods_held(state.snapshot, question, dated_by)
                if len(repairs) == 1 and (rates or held.rows_told is not None):
                    which_spent += 1
                    state = replace(state, readings=state.readings + 1)
                elif sent:
                    # Sent back on a reading after the first: one reading more for it.
                    state = replace(state, readings=max(state.readings, attempt + 2))
                if (
                    not lost
                    and not undated
                    and not rates
                    and not told_lost
                    and not unsourced
                    and not unasked
                    and not held_repair
                    and not misbound
                    and not edit_lost
                    and not unmoved
                ):
                    unsaid_spent = 1
                    state = replace(state, readings=state.readings + 1)
                continue
        if not authored.replayed and (still := no_ones(spec, again=True)):
            # Read again and still reading values as numbers no one gave: never computed so.
            # A later path, writing its own query, is held to the same (told_parts).
            column = told_parts.column_said(still[0], state.snapshot)
            said = asked_sentence("mapping_unsaid", options="", word=column)
            refused = result.model_copy(
                update={"status": "not_answerable", "message": said, "spec": spec}
            )
            return refused, _fell(MAPPING_UNSOURCED, said)
        if not authored.replayed:
            spec = uncounted_rows.held_by_code(state.snapshot, spec)
            spec = repeated_rows.held_by_code(state.snapshot, spec)
            spec = kept_units.held_by_code(state.snapshot, spec)
        if not authored.replayed and spec.answerable and spec.rules_unheld:
            # What a document says of the figure asked that this spec, by its own word, does
            # not hold: another figure, never answered as the one asked. A later path,
            # writing its own query, may hold it.
            said = asked_sentence("rule_unheld", options="", word=spec.rules_unheld[0])
            refused = result.model_copy(
                update={"status": "not_answerable", "message": said, "spec": spec}
            )
            return refused, _fell("shape", said, shape=RULE_SHAPE, code=RULE_UNHELD)
        if whose_told and (left := whose_date.in_one_number(state.snapshot, spec)):
            # Told that a number of it is made of rows counted by two dates, its writer says
            # neither: maybe another figure than the one asked, never answered as it. A later
            # path, writing its own query, reads which the question or a document means.
            said = asked_sentence(
                "two_dates", options="", word=table_label(state.snapshot, left.table)
            )
            refused = result.model_copy(
                update={"status": "not_answerable", "message": said, "spec": spec}
            )
            return refused, _fell(SENT_BACK, said, code=whose_date.WHOSE_DATE)
        if (
            not authored.replayed
            and state.via_repair is None
            and (unasked := _left_unasked(state.snapshot, spec))
        ):
            # Read again and still leaving out a figure no one was asked for: asked back
            # how it is computed, never answered as a part (proposals.left_unasked).
            return _asked_back(result, state.snapshot, unasked_clarification(unasked[0]))
        if (
            fresh is not None
            and (
                early_scope := _row_scope_before_fresh(
                    result,
                    spec,
                    hinted,
                    question,
                    today,
                    chosen,
                    split=split,
                    part=part,
                    replayed=authored.replayed,
                    answered=answered,
                )
            )
            is not None
        ):
            return early_scope
        spec = canonical_tables(spec, state.snapshot.table_aliases)
        service = requested_service(state.snapshot, question, chosen)
        if service is not None and (service_mismatch := service.mismatch(state.snapshot, spec)):
            if tries:
                from core.query.asked_words import asked as asked_words

                message = asked_words(
                    "service_scope_failed", word=", ".join(service.names), options=""
                )
                return result.model_copy(
                    update={
                        "status": "not_answerable",
                        "spec": spec,
                        "message": message,
                        "refusal": _refusal(
                            "service.scope_mismatch", {"services": list(service.names)}
                        ),
                    }
                ), None
            state = state.mend(attempt, spec, service_mismatch, SENT_BACK, "service.scope_mismatch")
            continue
        # A multi-query plan needs the person's selection first: it never waits for the
        # data clocks. Its saved parts are validated below without executing a query.
        # Nor does a refusal or a reply in words (no question back to probe values for):
        # what it says is the model's reason, no data read (a refusal measured every
        # table's newest data of a 233-table project first, 22 s, 2026-11-28).
        no_data = not spec.answerable and (len(spec.parts) >= 2 or not spec.clarify)
        if fresh is not None and not no_data:
            now = _fresh_for_plan(fresh, hinted, spec, question, today, chosen)
            state = replace(state, snapshot=with_chosen_of(now, spec))
        if state.via_repair is not None and not state.via_repair.still_valid(state.snapshot):
            return refused_via()
        if not authored.replayed:
            # A relative word quoted with the model's own reading of it, the code's days
            # for the word: read as the word (relative_days.as_said).
            from core.query.relative_days import as_named, as_said

            spec = as_said(question, spec, today)
            if days_not_stated(question, spec, authored.edit):
                spec = as_named(state.snapshot, question, spec, today, chosen)
        if not authored.replayed and days_not_stated(question, spec, authored.edit):
            # Days the question does not state (a relative phrase, a date without its
            # year, no quote of its words): code's to find, never the model's
            # (relative_days). Read once more, naming its kind; read so twice, not answered
            # here: the days would be the model's. A reading sent back for something else was
            # told nothing of them (2026-12-28: a question of "that month" whose first reading
            # named no date column wrote the last answer's days in both, the words listed in
            # the second alone, and was refused with no path after it).
            if days_sent or (tries and state.via_repair is not None):
                if state.doubted:
                    return state.doubted
                unstated = note("period.unstated")
                return result.model_copy(update={"message": unstated.text}), _fell(
                    "period.unstated", unstated.text
                )
            days_sent = True
            state = state.mend(
                attempt,
                spec,
                _RELATIVE_DAYS
                + (_DAYS_INNER if spec.over is not None and spec.over.period else "")
                + (_DAYS_KEPT if carried(spec) else ""),
                "relative_days",
            )
            state = replace(state, readings=max(state.readings, attempt + 2))
            continue
        days_said = carried_said(question, spec)
        if not authored.replayed and (
            unheld := period_coverage.still_unheld(
                state.snapshot, question, spec, sides_told, asked_ends
            )
        ):
            # Read again, and still no date holds a period the question states, or a figure
            # made of two is of it on the other side alone: not answered here, for its figures
            # are of other rows, or of all there are.
            return not_of_the_period(unheld)
        if not authored.replayed:
            spec = as_carried(question, spec)
        if not authored.replayed and (
            guessed := calendar_guessed(state.snapshot, spec, answered, question)
        ):
            # A fiscal year or another calendar the data or the project defines, written
            # as days by the writer's own convention (period_calendar): read once more,
            # told to filter on the column defining it or ask back; so again, asked back.
            if tries:
                result.spec = spec
                return _asked_back(result, state.snapshot, calendar_asked(state.snapshot, spec))
            state = state.mend(attempt, spec, guessed, "calendar")
            continue
        try:
            edits = authored.edit is not None and authored.edit.edits_previous
            asks = not authored.replayed
            period = read_period(state.snapshot, spec, today, question, chosen, edits, asks=asks)
        except PeriodAsked as asked:
            # Which year of the data a period said without one means, or how far back a
            # "recently" goes (relative_days).
            result.spec = spec
            return _asked_back(result, state.snapshot, asked.asking)
        except ResolveError as error:
            state = state.mend(attempt, spec, str(error), "relative_days")
            continue
        result._periods = stated_periods(list(period.notes))
        meaning = read_meaning(
            state.snapshot, period, today, question, answered or (), held.restated
        )
        if meaning.asking is not None:
            # A distance a defined concept left unstated: asked, never filled by a default.
            result.spec = meaning.reading.spec
            return _asked_back(result, state.snapshot, meaning.asking)
        if meaning.refused is not None:
            # A defined concept the data cannot decide, or counted outside of in a way the
            # spec cannot say: refused, its parts said; no later path reads the definition.
            result.spec = meaning.reading.spec
            said = meaning.refused
            return result.model_copy(
                update={
                    "status": "not_answerable",
                    "message": KO[said.code].format(**said.params),
                    "refusal": _refusal(said.code, said.params),
                    "notes": list(meaning.notes),
                }
            ), None
        period_said = [*guess_said, *held_said, *days_said, *meaning.notes]
        reading = meaning.reading
        # A sense refused is said after the family and service gates: a question back
        # they allow is asked, never lost to it.
        sense_refused = reading.refused
        sense_refusal = _refusal(reading.code, reading.params) if reading.refused else None
        spec = reading.spec
        # An attribute a document says is read through another relation (route_rules):
        # read so, said as the document's.
        from core.query.route_rules import routed, said_again

        if not authored.replayed:
            spec = said_again(state.snapshot, spec, state.of_two)
            if state.via_repair is None and (told := _told_of_two(state, spec, attempt)):
                if not state.of_two:
                    # Asked which of two it means: once, taking no other check's turn.
                    which_spent += 1
                    told = replace(told, readings=told.readings + 1)
                state = told
                continue
            spec, route_said = routed(state.snapshot, spec)
            period_said = [*period_said, *route_said]
        result.spec = spec
        if not spec.answerable and spec.clarify:
            from core.query.partitioned_scope import resolved_clarification

            scope = resolved_clarification(state.snapshot, question, spec.clarify, chosen)
            if scope:
                if not tries:
                    state = state.mend(attempt, spec, scope, SENT_BACK, "scope.already_resolved")
                    continue
                # The same resolved question is not a new request for user input: refused,
                # said so to the reader (the scope's words are the model's, not theirs).
                said = shown_reason(spec.reason, spec, state.snapshot) or asked_sentence(
                    "refused_not_answerable", options=""
                )
                return result.model_copy(
                    update={"status": "not_answerable", "message": said}
                ), _fell("scope.already_resolved", scope)
            # Ways to aggregate a column of which each subject shown has one value: no
            # choice (per_subject). Read again with the value shown per subject, once;
            # asked as written after that.
            if not tries and (alone := not_a_choice(state.snapshot, spec)) is not None:
                state = state.mend(attempt, spec, alone, SENT_BACK)
                continue
        # A value the question names, found in the table that holds it (value_probe).
        # Not in a question its spec splits: each part, asked on its own, probes for
        # itself; what the whole would measure is dropped with the split.
        splits = not spec.answerable and len(spec.parts) >= 2
        probe = None if splits else probing(state.snapshot, run_sql)
        # The model's own question back among tables a value tells apart: read again in
        # the options holding it (one, or each apart), not asked.
        if (
            not spec.answerable
            and not splits
            and spec.clarify
            and not tries
            and (value_repair := resolved_by_value(state.snapshot, question, spec, probe))
        ):
            state = state.mend(attempt, spec, value_repair, SENT_BACK, "table.picked_by_value")
            continue
        service_said: list[Note] = []
        deferred: list[bool] = []
        spec, ended = _what_it_asks(
            result,
            spec,
            state.snapshot,
            question,
            chosen,
            split,
            part,
            probe,
            service_said,
            deferred,
            narrow=_narrow(hinted, authored),
            own_asked=None if authored.replayed else own_asked,
            formulas_told=None if authored.replayed else formulas_told,
        )
        if (
            ended is not None
            and ended[1] is not None
            and ended[1].code == _gate_code(FORMULA_SHAPE)
            and not formula_sent
            and not authored.replayed
            and state.via_repair is None
            and (uncomputed := uncomputed_formulas(state.snapshot, question, spec))
        ):
            own, uncomputed = own_limits.apart(state.snapshot, question, spec, uncomputed)
            asks = [
                *([formula_repair(uncomputed)] if uncomputed else []),
                *([own_limits.repair(own)] if own else []),
            ]
            # A formula a document defines that the question says, not computed by the reading
            # (the columns it is built on read by no part computing a number or a class, or its
            # use unsaid), or asked back though defined: read once more, told which and what of
            # it (2026-12-06); read so again, a later path, writing SQL with the formula,
            # answers. One reading more for it, whichever this one is: one sent back for
            # something else was told nothing of it (2026-12-28: four follow-ups of a business
            # question refused so, none told).
            if left := [u.definition.word for u in uncomputed if not u.once]:
                sent_back.append(note(FORMULA_SENT_BACK, words=", ".join(left)))
            own_asked.update(own)
            formulas_told.update(u.id for u in uncomputed)
            formula_sent = True
            state = replace(
                state.mend(attempt, spec, "\n".join(asks), SENT_BACK, FORMULA_SENT_BACK),
                readings=max(state.readings, attempt + 2),
            )
            continue
        if (
            ended is not None
            and not missing_spent
            and not authored.replayed
            and state.via_repair is None
            and (named := _missing_found(state.snapshot, spec, ended[1], answered))
        ):
            again = replace(
                state,
                failed=(spec, _missing_repair(named)),
                why="missing_found",
                readings=state.readings + 1,
            )
            if again.can_read(attempt + 1):
                # A refusal for want of data naming what the catalog or this conversation
                # holds (catalog_lacks.found: a column, a JSON field, a metric, a term, a
                # definition the person gave): read once more, told where each is; read so
                # again, it stands as before (BIRD-Interact s2o: fields and columns every
                # one of which the catalog held, refused as missing).
                log.info(
                    "spec.missing_found %s",
                    json.dumps(
                        {"lacks": spec.lacks, "found": {f.name: f.where for f in named}},
                        ensure_ascii=False,
                    ),
                )
                sent_back.append(
                    note("sent_back.missing_found", names=", ".join(f.name for f in named))
                )
                missing_spent, state = 1, again
                continue
        if ended is None:
            # One service's table of several the question did not pick (service_choice):
            # every service apart, or asked back.
            spec, ended, said_of_service = _service_asks(
                result, spec, state.snapshot, question, chosen, probe
            )
            service_said += [said_of_service] if said_of_service else []
            if ended is None and deferred:
                # The service decided without asking: its own metrics asked among now.
                spec, ended = _metric_asks(result, spec, state.snapshot, question, chosen)
        if sense_refused and (ended is None or ended[0].status != "needs_clarification"):
            result.spec = spec
            refused = result.model_copy(
                update={
                    "status": "not_answerable",
                    "message": sense_refused,
                    "refusal": sense_refusal,
                }
            )
            if reading.code != NO_TIME:
                return refused, None
            which = on_which_date(state.snapshot, spec)
            if which and not (missing_spent or authored.replayed or state.via_repair):
                among = one_of_dates.offered(state.snapshot, spec)
                again = replace(
                    state.mend(
                        attempt, spec, f"{which} {among}".rstrip(), SENT_BACK, PERIOD_UNDATED
                    ),
                    readings=state.readings + 1,
                )
                if again.can_read(attempt + 1):
                    # A period of a table's own rows that names none of the dates they have (the
                    # members of March): read once more, told which there are. None is taken for
                    # it, were there one alone: those who joined in March are not its members.
                    sent_back.append(note(PERIOD_UNDATED, measures=reading.params["measure"]))
                    missing_spent, state = 1, again
                    continue
            if not (which or row_dates(state.snapshot, spec)) and stated_on(spec) is None:
                # Rows of no date at all, and none said: refused, for every path.
                return refused, None
            # Read so again, or a total up to a day, or stated on a date these rows do not
            # reach: a later path, told so, writes it in SQL.
            return refused, _fell("compile", sense_refused, code=reading.code)
        if (
            ended is not None
            and look_again
            and not look_spent
            and not authored.replayed
            and _asks_itself(spec, ended[0])
        ):
            # A question back, its writer's own or the code's of the words it guessed
            # (`written`): shown to it before the person sees it, and read as it writes it
            # again, asked or answered; as it was where neither is better.
            started = time.monotonic()
            guessed = written is not authored.spec
            asking = ended[0].clarification or spec.clarify
            told = second_look.guessed_back(asking) if guessed and asking else None
            shown = replace(state, failed=(authored.spec, told or second_look.look_again()))
            look = second_look.looked(ended[0], partial(read, shown), guessed=guessed)
            looked_at, settled = look.authored, look.settled
            for spent in look.tokens:
                result.tokens = _added(result.tokens, spent)
            result.elapsed_ms["intent"] += int((time.monotonic() - started) * 1000)
            if look.aside:
                return result, _fell(FOLLOWS_ELSEWHERE, look.aside)
            if looked_at is None:
                return ended[0].model_copy(
                    update={"tokens": result.tokens, "elapsed_ms": result.elapsed_ms}
                ), ended[1]
            look_spent, state = 1, replace(state, readings=state.readings + 1)
            continue
        if ended is not None:
            return ended
        from core.query.alike_tables import _read as spec_tables
        from core.query.data_availability import (
            DataUnavailable,
            ensure_available,
        )

        try:
            ensure_available(state.snapshot, spec_tables(state.snapshot, spec, scope_refs=True))
        except DataUnavailable as error:
            return result.model_copy(
                update={"status": "not_answerable", "message": str(error), "sql": ""}
            ), None
        rows_of = _spec_rows(state.snapshot, question, today, reading.read, run_sql)
        values = read_values(spec, chosen, rows_of, values_read=state.values_read)
        spec = values.spec
        if values.correction is not None:
            state = state.retry_values(attempt, spec, values.correction)
            continue
        picked_said = values.notes
        scope = read_scope(
            state.snapshot,
            spec,
            question,
            rows_of,
            service_said,
            record_spec,
            _spec_edited(authored),
        )
        undefaulted, spec = scope.original, scope.spec
        if scope.asking is not None:
            return _asked_back(result, state.snapshot, scope.asking)
        scoped = [
            *scope.notes,
            *_left_out_notes(state.snapshot, authored, undefaulted, held.conditions),
        ]
        with span("spec.validate", correction=bool(state.failed)):
            made = _compiled(state.snapshot, spec, question, today, sense_read=reading.read)
            more = partial(
                _more_compiled,
                state.snapshot,
                question=question,
                today=today,
                sense_read=reading.read,
            )
            if (
                made.refusal is not None
                and made.refusal.code == period_as_condition.UNUSED
                and (days := period_as_condition.as_condition(state.snapshot, spec))
                and (beside := more(days.of(spec), added="period_as_condition"))
            ):
                # A period on a date that no figure is counted by, said as the condition its writer
                # would be told to write it as (query/period_as_condition.py).
                spec, undefaulted, made = days.of(spec), days.of(undefaulted), beside
                result.spec = spec
                scoped.append(days.said)
            # A smaller answer after a partial refusal cannot vouch for the whole reading.
            may_tell_dates = made.ready is not None and not (
                dates_told or authored.replayed or state.via_repair
            )
            if state.via_repair is not None and made.ready is None:
                # This episode repairs one reference only. A newly revealed refusal
                # must not offer another role, drop a figure, or open a later engine.
                return refused_via()
            if made.figures and (
                rest := _rest_compiled(state.snapshot, spec, made, question, today, reading)
            ):
                # One part's figures the data does not link: the others answered, those
                # named (part_unmet.py), never all refused nor any dropped unsaid.
                spec, made, reading, left_out = rest
                result.spec = spec
                scoped.append(left_out)
            added_keys: tuple[str, ...] = ()
            if (
                made.ready is not None
                and (keyed := with_row_keys(state.snapshot, spec, question))
                and (beside := more(keyed, added="row_keys"))
            ):
                # The other keys of each row whose id was asked, shown beside it
                # (query/row_keys.py); the spec as written where those do not compile.
                added_keys = tuple(d.label for d in keyed.dimensions[len(spec.dimensions) :])
                spec, made = keyed, beside
                result.spec = spec
            earlier = previous_answer()
            as_before = whole_list.kept_empty(spec, earlier.spec if earlier else None)
            if (
                made.ready is not None
                and as_before is not spec
                and (beside := more(as_before, added="listing"))
            ):
                # What the answer before it shows of one with nothing, kept where it lists the
                # same things.
                spec, made = as_before, beside
                result.spec = spec
            unmet = made.refusal is not None and made.refusal.code in DATA_UNMET
            refused_by_default = False
            if made.ready is None and not made.ended and spec.defaulted and not unmet:
                plain = _compiled(
                    state.snapshot, undefaulted, question, today, sense_read=reading.read
                )
                refused_by_default = plain.ready is not None
        if made.ready is not None:
            # What the documents say of which rows are counted, held by code where this spec counts
            # them: those in no figure left out (query/uncounted_rows.py), of those that are one
            # thing written again one counted (query/repeated_rows.py). What is not certain to be
            # held is another figure: a later path is given the rule's words.
            before = _settled_of_rows(authored, rows_of_them)
            may_ask = not (rows_asked or authored.replayed or state.via_repair)
            if left_open := may_ask and uncounted_rows.asked_back(state.snapshot, spec, before):
                # Its writer is asked once whether the question is of those rows themselves: what
                # it says of that is taken, and what else it writes otherwise is not.
                rows_asked, started = True, time.monotonic()
                told_of_rows = second_look.LookAgain(uncounted_rows.asking(left_open))
                heard = uncounted_rows.heard(
                    state.snapshot,
                    spec,
                    partial(read, replace(state, failed=(authored.spec, told_of_rows))),
                    left_open,
                    before,
                    keeps=state.same_roles,
                )
                result.tokens = _added(result.tokens, heard.tokens)
                result.elapsed_ms["intent"] += int((time.monotonic() - started) * 1000)
                if heard.instead is not None:
                    looked_at, rows_spent = heard.instead, 1
                    state = replace(state, readings=state.readings + 1)
                    continue
                rows_of_them = {*heard.spec.excluded_terms} - {*spec.excluded_terms}
                before = _settled_of_rows(authored, rows_of_them)
            # And in which unit its figures are given, of columns kept in another
            # (query/kept_units.py): before those rows, whose conditions are in the one kept.
            try:
                # (A spec given again to be answered for the first time was told of them.)
                held_to, made, said_of_units = _with_units_given(
                    state.snapshot,
                    spec,
                    made,
                    question,
                    more,
                    before=authored.replayed and not authored.resumed,
                )
                held_to, made, said_of_rows = _with_rows_held(
                    state.snapshot, held_to, made, before, more
                )
            except RuleUnheld as unheld:
                return _rule_unheld(result, spec, unheld)
            if held_to is not spec:
                spec = result.spec = held_to
            scoped += [*said_of_units, *said_of_rows]
            if may_tell_dates and (
                missed := _missed_dates(state.snapshot, undefaulted, spec, question, today, run_sql)
            ):
                # No row meets a condition on a day of the week, a month or an hour by the date it
                # names, and some do by another date of that table: its writer is told, and the
                # reading is read again by the date it moves it to (query/other_date.py).
                dates_told, started = True, time.monotonic()
                shown = replace(state, failed=(authored.spec, other_date.told(missed)))
                again_by = other_date.asked(state.snapshot, missed, authored, partial(read, shown))
                result.tokens = _added(result.tokens, again_by.tokens)
                result.elapsed_ms["intent"] += int((time.monotonic() - started) * 1000)
                if (looked_at := again_by.reading) is not None:
                    look_spent, state = look_spent + 1, replace(state, readings=state.readings + 1)
                    continue
        decision = after_compile(
            result,
            state,
            spec,
            made,
            attempt=tries,
            reading=attempt,
            replayed=authored.replayed,
            refused_by_default=refused_by_default,
            ambiguous=partial(_ambiguous_path, result, state.snapshot),
            breakdown=partial(_breakdown_apart, state.snapshot, spec),
            unlinked_diagnostic=_UNLINKED,
        )
        if isinstance(decision, FinishedReading):
            return decision.outcome
        if isinstance(decision, RetryReading):
            state = decision.state
            continue
        if isinstance(decision, StoppedReading):
            state = decision.state
            break
        compiled = made.ready
        assert compiled is not None
        state = replace(state, previous_sql=compiled.sql)
        if state.snapshot._source_context and (
            missing := grounding_check(
                state.snapshot,
                question,
                _logical_reads(state.snapshot, compiled.sql),
                tuple(spec.used_terms),
            )
        ):
            return result.model_copy(
                update={
                    "status": "not_answerable",
                    "message": missing.message,
                    "refusal": _refusal(missing.code, {"term": missing.term}),
                }
            ), None
        # An unnamed JSON output cannot acquire a column from the returned rows.
        # Keep user-selected routes, partial answers and named JSON fields on
        # their normal path. Never send a plan-only choice to another engine, but for
        # the relationships the model wrote unasked, which go on as they are (_held).
        if (
            not compiled.labels
            and not authored.replayed
            and state.via_repair is None
            and any(
                o.form in ("list", "object") and not o.column.strip() and not o.needs.strip()
                for o in spec.outputs
            )
            and not plan_only(_routes_unchosen(spec), state.snapshot)
        ):
            sized = estimate(
                on_source(state.snapshot, state.snapshot.table(compiled.base_table).source_id),
                compiled.sql,
            )
            if sized.refusing_bytes > QUESTION_SCAN_BUDGET_BYTES:
                return _over_budget(result, spec, sized)
            unnamed = [o for o in spec.outputs if not o.column.strip()]
            # What an earlier reading of the question ran is not this one's: nothing ran.
            unrun = result.model_copy(update={"sql": "", "sql_pretty": "", "read": None})
            return _missing_outputs(unrun, asked_outputs.unshown(unnamed, []))
        said_before = result.said
        shown = _shown(result, spec, compiled, state.snapshot, period_said, reading, scoped)
        # What it is about to compute, told before the step that runs it (spec_running).
        # Relationship notes normally join the answer after the query succeeds
        # (_found). The current plan needs those same labels before SQL starts,
        # without adding them to the answer early or duplicating its final notes.
        from core.query.join_choice import selected_notes

        relationships = selected_notes(
            state.snapshot, uncounted_rows.as_written(state.snapshot, spec)
        )
        plans(spec, [*result.notes, *relationships])
        on_step("query")
        spec_runs(spec)
        sized = estimate(
            on_source(state.snapshot, state.snapshot.table(compiled.base_table).source_id),
            compiled.sql,
        )
        if sized.refusing_bytes > QUESTION_SCAN_BUDGET_BYTES:
            # Measured by the columns it reads (scan_estimate): over the question's budget
            # before it runs; the answer, said with what fits, not a scan to stop.
            return _over_budget(result, spec, sized)
        started = time.monotonic()
        try:
            rows = execute_query(
                state.snapshot, compiled.base_table, compiled.sql, compiled.checked_sql, run_sql
            )
        except DataUnavailable as error:
            return result.model_copy(
                update={"status": "not_answerable", "message": str(error), "sql": ""}
            ), None
        except ScanStopped as error:
            # Stopped by the scan cap: not a failure to read again or pass on (a later
            # path scans as much), but the answer, said with what it read and spent.
            return _capped(result, spec, error)
        except QueryFailed as error:
            if isinstance(error, SelectionMismatch):
                result.refusal = Refusal(code=error.code)
                state = replace(state, mismatched=result.refusal)
            detail = asked_sentence("path_failed", options="") if state.roles_locked else str(error)
            state = replace(
                state,
                failed=(spec, f"쿼리 실행 실패: {detail}"),
                why="run",
                semantic_run=semantic_failure(error),
            )
            continue
        except SourceUnreachable as error:
            # The source not reached: no reading again runs it (source.unreachable).
            return _unreachable(result, error)
        finally:
            result.elapsed_ms["query"] = result.elapsed_ms.get("query", 0) + int(
                (time.monotonic() - started) * 1000
            )
        if state.mismatched is not None and result.refusal is state.mismatched:
            result.refusal = None
            state = replace(state, mismatched=result.refusal)
        rows, said = own_rows(rows, compiled.rows, compiled.carried)
        # The compiler proved these requested days are beyond the data's coverage.
        # NULL is the correct outcome, not evidence of conflicting query conditions.
        # Still review the SQL against the question below; only the empty-result retry
        # and fallback are unnecessary.
        unavailable = any(n.code in _NO_DATA for n in result.notes)
        # The rows a sum of its SQL leaves out for want of one item of it, and what its writer
        # is told of them.
        may_tell = not (lacking_told or authored.replayed)
        lost = (
            empty_items.emptied(state.snapshot, result.ran, run_sql, rows.scanned_bytes)
            if not unavailable
            else []
        )
        lacking = empty_items.sent_back(state.snapshot, lost) if may_tell else ""
        # A name it filters by that the column holds nowhere: the answer's nothing is how the
        # name was written, and its writer is told what the column holds.
        nowhere = (
            unheld_names.unheld(
                state.snapshot,
                canonical_tables(authored.spec, state.snapshot.table_aliases),
                spec,
                run_sql,
            )
            if not unavailable and _says_nothing(rows.rows, len(spec.measures))
            else []
        )
        unnamed_told = unheld_names.sent_back(state.snapshot, nowhere) if may_tell else ""
        checked_rows = check_rows(
            result,
            state,
            spec,
            rows,
            question,
            attempt=tries,
            unavailable=unavailable,
            quoted_absent=partial(_quoted_absent, state.snapshot, spec, question, probe),
            picked_none=partial(
                _picked_none, compiled, rows, len(spec.measures), run_sql, state.snapshot
            ),
            unlike_diagnostic=lambda unlike: _UNLIKE.format(said=", ".join(unlike)),
            empty_diagnostic="" if nowhere and not authored.replayed else lacking or _EMPTY,
            nowhere={f"{n.table}.{n.column}" for n in nowhere},
        )
        if isinstance(checked_rows, FinishedReading):
            return checked_rows.outcome
        if isinstance(checked_rows, RetryReading):
            state = checked_rows.state
            lacking_told = lacking_told or state.failed == (spec, lacking)
            continue
        shown_before = authored.replayed and not authored.resumed
        if not (unavailable or shown_before or state.via_repair or client is None):
            # A table of figures by registered things, where a document says which of them such a
            # table lists: every one, if it does, though no row counts it (query/whole_list.py).
            # One that lists only some of them is a later path's, given the rule's words. And of
            # one that lists every one, by that or as its writer has it, those of another kind
            # registered beside them, which it is no table of (query/roster_kinds.py).
            ruled: list[Note] = []
            for listed_again, reads in (
                (_every_listed, whole_list.read_listing),
                (_of_its_kinds, roster_kinds.read_kinds),
            ):
                try:
                    listed = listed_again(
                        result,
                        state.snapshot,
                        spec,
                        compiled,
                        rows,
                        partial(more, added="listing"),
                        run_sql,
                        partial(reads, client, model_id, question, answered),
                    )
                except RuleUnheld as unheld:
                    return _rule_unheld(result, spec, unheld)
                if listed is None:
                    continue
                # What this plan says of a rule's condition the rule's own note says, as before.
                noted = repeated_rows.left_said(listed.ready.notes, compiled.notes)
                compiled = replace(listed.ready, notes=noted) if spec.counted_once else listed.ready
                spec, rows, said = listed.spec, listed.rows, listed.said
                result.spec, result.said = spec, said_before
                shown = _shown(result, spec, compiled, state.snapshot, period_said, reading, scoped)
                ruled.append(listed.ruled)
                result.notes += ruled
        if attempt and state.failed:
            if not same_again:
                result.notes.append(note(f"answer.retried_{state.why}"))
            _log_retried(question, state.why, str(state.failed[1]))
        found, rows = _found(
            result,
            spec,
            compiled,
            rows,
            said,
            state.snapshot,
            shown,
            sized,
            authored,
            relationships,
        )
        found._count_rows = _spec_counter(state.snapshot, spec, compiled, run_sql, found)
        found._count_outside = _spec_outside(
            state.snapshot, spec, question, today, reading.read, run_sql
        )
        # A name it filtered by that several rows hold (two playlists named "Music"): said.
        held = withheld_defaults.with_conditions(state.snapshot, spec)
        found.notes += shared_name_notes(
            state.snapshot, spec, run_sql, held=held[1] if held is not None else None
        )
        matched_reading = read_matches(spec, rows_of, values_read=state.values_read)
        matched, asking = matched_reading.notes, matched_reading.asking
        if matched_reading.correction is not None:
            state = state.retry_values(attempt, spec, matched_reading.correction)
            continue
        if asking is not None:
            asked = result.model_copy(
                update={
                    "status": "needs_clarification",
                    "clarification": asking,
                    "message": asking.question,
                    "rows": [],
                    "columns": [],
                    "column_types": [],
                }
            )
            return asked, None
        if matched or picked_said:
            found = found.model_copy(update={"notes": [*found.notes, *picked_said, *matched]})
        from core.query.row_text import projected as row_text_projected

        found, display_spec = row_text_projected(
            found, state.snapshot, spec, rows, added_keys=added_keys
        )
        from core.query.delimited_output import confirmed_text_spec

        corrected = confirmed_text_spec(display_spec, question)
        if corrected is not display_spec:
            display_spec = corrected
            found = found.model_copy(update={"spec": display_spec})

        if (unshown_by := _spec_unshown(display_spec, compiled, found)) is not None:
            # An output the question asks that its result does not show as asked: a
            # column it named that is not there is sent back once (this refusal kept should
            # the reading after fail); one no field shows, or still not shown, passes on,
            # the answer never served.
            refused_unshown, fell_unshown, resend = unshown_by
            if resend and not tries:
                state = replace(
                    state,
                    doubted=(refused_unshown, fell_unshown),
                    failed=(spec, resend),
                    why="unshown",
                )
                continue
            return refused_unshown, fell_unshown
        blank = blank_figures.of_spec(rows.rows, spec) if not unavailable else []
        of_none = blank_figures.rates_of_none(rows.rows, spec) if not unavailable else []
        left_empty = [
            *empty_items.said(state.snapshot, lost),
            *blank_figures.said(blank),
            *unheld_names.said(state.snapshot, nowhere),
        ]
        if left_empty:
            found = found.model_copy(update={"notes": [*found.notes, *left_empty]})
        rendered = found.rows
        nothing = bool(rendered) and not unavailable and _all_empty(rendered, len(spec.measures))
        no_value = blank_figures.sent_back(blank), blank_figures.none_sent_back(of_none)
        # Two figures of two names made in one way, a condition that told them apart lost.
        twice = (
            figure_twice.pairs(state.snapshot, spec, rows.rows)
            if not unavailable and not authored.replayed
            else []
        )
        told_of = (lacking, unnamed_told, *no_value, figure_twice.sent_back(twice))
        told_empty = [t for t in told_of if t] if may_tell and (unnamed_told or not nothing) else []
        if told_empty:
            why = "figure_blank" if blank else "rate_zero" if of_none else "figure_twice"
            why = "items_empty" if lacking else _NAME_UNHELD if unnamed_told else why
            again = replace(
                state.mend(attempt, spec, "\n\n".join(told_empty), why),
                readings=state.readings + 1,
            )
            if again.can_read(attempt + 1):
                # Read once more, told what it leaves out or shows none of: written otherwise,
                # or kept as the right reading of it. This answer stands should it give none.
                if not nothing:
                    stands.append(found)
                names_told = nowhere
                lacking_told, lacking_spent, state = True, 1, again
                continue
        if nothing:
            return found, _fell("empty", "행은 있지만 수치가 모두 비어 있습니다.", sql=result.sql)
        if twice:
            # Told of it, or of something else in its place, it shows one number under two names.
            return found, _one_twice(twice[0], result.sql)
        constant = constant_figure(rows.rows, spec)
        if constant is not None:
            label, value = constant
            kept = note("answer.constant_figure_kept", measure=label, value=value)
            found = found.model_copy(update={"notes": [*found.notes, kept]})
            if not tries:
                # Read once more (never refused): a condition or window that tells no rows
                # apart leaves a figure so. The first answer stands if the second fails.
                stands.append(found)
                retry = _CONSTANT.format(measure=label, groups=len(rows.rows), value=value)
                state = replace(state, failed=(spec, retry), why="constant_figure")
                continue
        mark("answer.ready", path="queryspec")
        if not check:
            return found, None
        # Compiled and run is not yet answered: read what the SQL computes against the question.
        on_step("review")
        found, verdict = _reviewed(
            result,
            found,
            question,
            display_spec,
            state.snapshot,
            client,
            model_id,
            told=answered,
            display_sql=found.sql if display_spec is not spec else None,
        )
        if verdict.answers:
            mark("answer.checked", path="queryspec")
            return found, None
        doubt = _doubted("queryspec", verdict, result.sql)
        reviewed = after_review(
            state,
            spec,
            found,
            doubt,
            attempt=tries,
            reading=attempt,
            replayed=authored.replayed,
            # What the review doubts is said, and only where it names no difference of its own
            # that the relationship was not confirmed: a drop of 23.3 points read as 0.2 was
            # refused as a relationship not kept (2026-12-30).
            refusal=refused_by_doubt(doubt, found.read)
            or _refusal("review.relationship_unconfirmed", {}),
            diagnostic=_DOUBTED.format(problem=verdict.problem)
            + (ROLES_KEPT if state.roles_locked else ""),
        )
        if isinstance(reviewed, FinishedReading):
            return reviewed.outcome
        state = reviewed.state
    if state.doubted:
        return state.doubted
    return _not_answered(result, state)


# What the spec writer is told beside what its result does not show (asked_outputs.sent_back).
_SPEC_UNSHOWN = (
    "출력 이름은 dimensions·measures의 label입니다. 이 스펙의 필드로 보일 수 없는 것이면 "
    "나머지는 그대로 두고 그 column을 비우세요: 코드가 질문을 다른 경로로 넘깁니다."
)


def _said_flat(words: str) -> str:
    """Words as they are compared: their spaces and case aside."""
    return "".join(words.casefold().split())


def _spec_unshown(
    spec: QuerySpec, compiled: _Ready, found: Answer
) -> tuple[Answer, Fallthrough, str] | None:
    """What the spec's result does not show of what its writer recorded the question asks
    (asked_outputs.unshown on its columns, as a later path's result is held, and on what
    each output joins its values by: joined_text.in_spec): the answer refused saying so,
    its rows not shown, the fall-through passing the question on, and what to send back.
    Never served: of 45 such answers over four BIRD-Interact full runs (2026-12-06/07) 2
    were right, a later path's answer or none is the answer. Sent back only for an output
    the writer named a column for that is not there (a label written otherwise, a figure
    left out), or joined text its list measure joins by another separator than recorded;
    one it left without a column (no field here shows it), asked as a JSON array or an
    object (no spec shows one), or asked as joined text no list measure shows, is passed
    on as it is. Joined text a list measure shows by its separator is shown (2026-12-10:
    held to a JSON array before, a list measure's joined text was never the spec's
    answer). None when every recorded output is shown, or when the query names its own
    columns (a funnel)."""
    if not spec.outputs or compiled.labels:
        return None
    # The days a question asks of are held by its period, and are no column of theirs: "show me
    # March, by branch" was passed on for want of a column "March" (2026-12-31).
    days = {_said_flat(x.quote) for x in spec.stated if x.kind == "period"} if spec.period else ()
    missed = asked_outputs.unshown(
        [o for o in spec.outputs if o.column.strip() or _said_flat(o.asked) not in days],
        found.columns,
        found.column_types,
        found.rows,
        joined=joined_text.in_spec(spec),
    )
    if not missed:
        return None
    refused, fell = _missing_outputs(found, missed)
    named = [u for u in missed if u.why in ("missing", "separator") and u.output.column.strip()]
    resend = f"{asked_outputs.sent_back(named)}\n{_SPEC_UNSHOWN}" if named else ""
    return refused, fell, resend


def _missing_outputs(
    found: Answer, missed: list[asked_outputs.Unshown]
) -> tuple[Answer, Fallthrough]:
    """`found` refused for the asked outputs it does not show, and its fall-through: said of
    how the result is shown, never as a shape (a calculation no spec can say: a later
    path's answer is refused for one, _shape_refused). It carries the SQL that ran: none
    when no column could show the output and nothing was run."""
    params = {"outputs": ", ".join(asked_outputs.said(missed))}
    refused = found.model_copy(
        update={
            "status": "not_answerable",
            "message": KO[ASKED_UNSHOWN].format(**params),
            "refusal": _refusal(ASKED_UNSHOWN, params),
            "columns": [],
            "column_types": [],
            "rows": [],
        }
    )
    fell = Fallthrough(
        engine="queryspec",
        kind=ASKED_UNSHOWN,
        code=ASKED_UNSHOWN,
        reason=note(ASKED_UNSHOWN, **params).text,
        sql=found.sql,
    )
    return refused, fell


def _spec_rows(
    snapshot: KnowledgeSnapshot,
    question: str,
    today: date,
    sense_read: tuple[int, ...],
    run_sql: Callable[..., QueryResult],
    at_most: int | None = None,
) -> Callable[[QuerySpec], list[list[str | None]] | None]:
    """A spec compiled and run as the answer's is, the person's rules applied: its rows
    as the answer shows them; None when it is not compiled or not run, or where it is not
    known to read `at_most` bytes. A spec read once is not read again (the probe before the
    compile and the check after it)."""
    from core.query.row_policy import certified_sql
    from core.query.scan_estimate import upper_bound

    read_before: dict[str, list[list[str | None]] | None] = {}

    def run(spec: QuerySpec) -> list[list[str | None]] | None:
        key = spec.model_dump_json()
        if key not in read_before:
            read_before[key] = read_spec(spec)
        return read_before[key]

    def read_spec(spec: QuerySpec) -> list[list[str | None]] | None:
        read = sense_read if spec.time_sense != "unstated" else ()
        try:
            ready = _compiled(snapshot, spec, question, today, sense_read=read).ready
            if ready is None:
                return None
            if at_most is not None:
                bound = upper_bound(snapshot, ready.sql)
                if bound is None or bound > at_most:
                    return None
            checked = [ready.checked_sql] if ready.checked_sql else []
            found = run_sql(
                ready.base_table, certified_sql(snapshot, ready.sql, ready.base_table), *checked
            )
            own, _ = ready.rows(found.rows)
        except Exception:  # what was matched is read when it can be, never required
            log.warning("filter.matched_unread")
            return None
        return [list(r) for r in own]

    return run


def _asks_through_self_join(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> bool:
    """Whether the spec's question back, of one reading (no choice), names a column a join
    of its table to itself leaves from (an employee's reports_to): it asks how to read
    the role, the parent row of it, which no spec reads ("who reports to Nancy" would ask
    which employee Nancy is, where SQL joining the table to itself answers)."""
    if spec.clarify is None or len(spec.clarify.options) >= 2:
        # Two readings or more are a choice for the person (one of two employees named
        # Nancy): asked, whatever column they name.
        return False
    named = {
        (ref.table, ref.column)
        for option in spec.clarify.options
        for ref in option.refers
        if ref.column
    }
    return any(
        (join.child_table, child) in named
        for join in snapshot.joins
        if join.child_table == join.parent_table
        for child, _ in join.pairs
    )


# A reading still reading a column's values as numbers no one gave, after it was told
# (value_mappings): not computed; a later path, held to the same, tries.
MAPPING_UNSOURCED = "told.mapping_unsourced"


def _left_unasked(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[AskedOutput]:
    """The figures an answerable spec leaves out that this conversation never asked for
    what they need (proposals.left_unasked)."""
    if not spec.answerable:
        return []
    return left_unasked(snapshot, spec.outputs, told_parts.formulas_asked())


# The shape of the formula gate's fall-through (_what_it_asks), and the code a reading it
# stops is sent back by once, naming what it does not compute (_spec_path), before a later
# path writes the SQL.
FORMULA_SHAPE = "definition.formula"
FORMULA_SENT_BACK = "sent_back.formula_uncomputed"
# The code a reading is sent back by whose period names no date of the rows it counts.
PERIOD_UNDATED = "sent_back.period_undated"


def _asks_itself(spec: QuerySpec, given: Answer) -> bool:
    """Whether a spec's question back, as `given` asks it, is of its writer's own words: not
    of a service, which the code asks for it (service_before_definition)."""
    asked = given.status == "needs_clarification" and not spec.answerable
    return asked and spec.clarify is not None and not asks_service(spec.clarify)


def _gate_code(shape: str) -> str:
    """The code of a fall-through of one of the code's own gates before any SQL
    (_what_it_asks), by the shape it names (gate.definition.formula): which gate stepped
    aside for a later path, told from a writer's own refusal of a shape (no code, its
    shape the writer's words)."""
    return f"gate.{shape}"


def _gate_refused(result: Answer, shape: str) -> tuple[Answer, Fallthrough]:
    """A question one of the code's own gates leaves to a later path writing SQL: refused
    in the words of a shape the spec cannot say, its fall-through coded by the gate."""
    said = asked_sentence("refused_shape", options="")
    refused = result.model_copy(update={"status": "not_answerable", "message": said})
    return refused, _fell("shape", said, shape=shape, code=_gate_code(shape))


def _what_it_asks(
    result: Answer,
    spec: QuerySpec,
    snapshot: KnowledgeSnapshot,
    question: str,
    chosen: Sequence[str],
    split: bool,
    part: bool,
    probe: Probe | None = None,
    said: list[Note] | None = None,
    deferred: list[bool] | None = None,
    narrow: bool = False,
    own_asked: set[str] | frozenset[str] | None = frozenset(),
    formulas_told: set[str] | frozenset[str] | None = frozenset(),
) -> tuple[QuerySpec, tuple[Answer, Fallthrough | None] | None]:
    """What a spec read and settled asks for before any SQL: a reply (a greeting), its
    parts, a question back, a refusal, the answer then (no path after tries but a refusal
    of its kind); or the spec to compile, with the family member and the code set the
    question picked (kept in `result` too). The metric choices left for after the service
    question are marked in `deferred` (_metric_asks). `narrow`: the catalog the spec was
    written over is narrower than a later path reads (_narrow), so its refusal for want of
    something goes on (SPEC_NARROW). `own_asked`: the definitions its writer was asked of, whether
    it counts one or the person's own limit in its place (own_limits), and `formulas_told` those it
    was told of (Uncomputed.once); None: any, of a spec kept."""
    if (resolved_metric := answered_namesake(snapshot, spec, question)) is not spec:
        spec = resolved_metric
        result.spec = spec
    if not spec.answerable and spec.chat.strip() and not spec.clarify:
        # Not a question about the data (a greeting): replied to, no path after tries.
        return spec, (
            result.model_copy(update={"status": "chat", "message": plain(spec.chat)}),
            None,
        )
    if not spec.answerable and len(spec.parts) >= 2:
        from core.query.service_choice import service_split

        # A question naming no service split in one part a service: which service is
        # asked back once, every service holding it an option (service_split).
        if (by_service := service_split(snapshot, question, spec.parts, chosen)) is not None:
            asking = grounded_options(by_service, snapshot, SERVICE_OPTIONS)
            return spec, (
                result.model_copy(
                    update={
                        "status": "needs_clarification",
                        "clarification": asking,
                        "message": asking.question,
                    }
                ),
                None,
            )
        return spec, (_split(result, spec.parts, split, part), None)
    # The formulas a document defines that the question says and the spec does not compute
    # (definition_choice.uncomputed_formulas): of an answerable spec, or of one asking back
    # the word a document defines; never of a refusal, its parts or a question back about
    # another word, the writer's, honoured as written (2026-12-06).
    uncomputed = uncomputed_formulas(snapshot, question, spec)
    if uncomputed:
        own, others = own_limits.apart(snapshot, question, spec, uncomputed)
        if own_asked is None or own.keys() <= own_asked:
            uncomputed = others
        # One that says what a thing is stands once its writer was told, and untold where the
        # question does not say the word itself.
        uncomputed = [
            u
            for u in uncomputed
            if not u.once or (u.itself and formulas_told is not None and u.id not in formulas_told)
        ]
    if not spec.answerable and uncomputed:
        # A question back about a word a document defines as a formula (CCS = (1 -
        # FalsePosProb) x DecodeConf ...): never asked; sent back once (_spec_path), then a
        # later path, writing SQL with the formula, answers (2026-12-03: BIRD-Interact lite
        # asked back every formula of its knowledge base).
        return spec, _gate_refused(result, FORMULA_SHAPE)
    if not spec.answerable and spec.clarify and _asks_through_self_join(snapshot, spec):
        # A question back about a row of a table a column of the same table names (a
        # manager in the employee table): the plan reads no such role, so the person is
        # never asked about it; a later path, writing SQL, answers.
        return spec, _gate_refused(result, "join.self_role")
    if not spec.answerable and spec.clarify:
        from core.query.service_choice import service_before_definition

        service = service_before_definition(snapshot, spec.clarify, question, chosen)
        if service is not None:
            spec = spec.model_copy(update={"clarify": service})
            result.spec = spec
        # The model's question back, said in labels (shown_clarification).
        clarification = shown_clarification(
            grounded_options(
                spec.clarify, snapshot, SERVICE_OPTIONS if asks_service(spec.clarify) else 4
            ),
            spec,
            snapshot,
        )
        asked = result.model_copy(
            update={
                "status": "needs_clarification",
                "clarification": clarification,
                "message": clarification.question,
            }
        )
        return spec, (asked, None)
    if not spec.answerable:
        # A calculation these fields cannot say, the data holding every input, goes on to a
        # later path, however wide the catalog it was written over; what the catalog lacks is
        # final.
        kind = "shape" if left_for_its_shape(spec) else "not_answerable"
        # Said to the person in their words; a reason all of the spec's own words is
        # never an empty refusal: the refusal's kind is said then.
        said = shown_reason(spec.reason, spec, snapshot) or asked_sentence(
            f"refused_{kind}", options=""
        )
        refused = result.model_copy(update={"status": "not_answerable", "message": said})
        fell = _fell(kind, said, shape=spec.unsupported)
        if kind == "not_answerable" and narrow:
            # What it says is missing may be what it was not shown: a later path, reading
            # more of the catalog, tries (BIRD-Interact s2b: a told field inside a JSON
            # column, a column a definition maps, refused here and never tried after).
            fell = fell.model_copy(update={"code": SPEC_NARROW})
        elif kind == "not_answerable" and not lacks_all(snapshot, spec.lacks):
            # What is missing, unnamed or named as something the catalog holds, is not
            # what the knowledge lacks as the code finds it: a later path, writing its
            # own query, tries (BIRD-Interact s2d: refusals of no kind, of none named, of
            # fields a JSON column holds, ended answers SQL had given before).
            fell = fell.model_copy(update={"code": SPEC_UNVERIFIED})
        return spec, (refused, fell)
    if uncomputed:
        # A formula the question says (a document's: CCS = (1 - FalsePosProb) x DecodeConf
        # ...) this answerable spec does not compute: no part of it computing a number or a
        # class reads each column the formula is built on, or, of one naming no column, it
        # does not say it read it. Never answered by an approximation: sent back once
        # naming it (_spec_path), then a later path, writing SQL with the formula, answers
        # (2026-12-03: BIRD-Interact lite turns refused "a spec aggregates one column").
        # One it computes is compiled, its compile's checks holding it (2026-12-05).
        return spec, _gate_refused(result, FORMULA_SHAPE)
    if compares_columns(snapshot, question):
        # A document's definition the question is read with compares two columns of a row:
        # no condition of a spec says it, so a later path, writing SQL, answers.
        return spec, _gate_refused(result, "definition.column_comparison")
    if spec_misread(snapshot, question, spec):
        # A figure a document defines by a formula the question names, read by the spec as
        # a stored column of a like name: not the document's figure, so a later path,
        # writing SQL with the formula (sent back if it reads the column too), answers.
        return spec, _gate_refused(result, "definition.like_named_column")
    # A table one of a family (one per game) the question did not pick: the member it
    # names, else the family's default, else asked back; never one picked silently.
    spec, asking = family_choice(snapshot, spec, question, chosen, probe=probe, said=said)
    if asking is None:
        # Of the code sets one name calls, the one the question named (code_set_choice).
        spec, asking = code_set_choice(snapshot, spec, question)
    # A service the question leaves open (service_choice would ask it) is asked first: a
    # metric's question back among several services' figures waits for it, then asks
    # among the chosen service's alone (_metric_asks after _service_asks; O review 0, 4).
    later = False
    if asking is None:
        chose, asking = _metric_choices(snapshot, spec, question, chosen)
        later = (
            asking is not None
            and service_choice(snapshot, spec, question, chosen, person_words())[1] is not None
        )
        if later:
            asking = None
        else:
            spec = chose
    if asking is None:
        # A document's definition of its word, undecided against the data's (definition_choice).
        asking = definition_choice(snapshot, spec, question)
    result.spec = spec
    if asking is not None:
        return spec, _asked_back(result, snapshot, asking)
    if later and deferred is not None:
        deferred.append(True)
    return spec, None


def _shape_refused(
    given: Answer, unpicked: Fallthrough, asked: Clarification, tables: set[str]
) -> Answer | None:
    """For an answer a later path gave that read one table of a family the question did not pick
    beside other tables, after the spec said the question's shape cannot be computed: which member
    is no question to ask a person (picking the side table the later path joined does not make the
    shape computable), so the spec's reason, not answerable. None when the spec said no such thing,
    or the member is all the answer read (its figure's own table: which one is the question)."""
    members = {r.table for o in asked.options for r in o.refers if r.table}
    if not tables - members:
        return None
    shape = next(
        (f for f in given.fallthrough if f.engine == "queryspec" and f.kind == "shape"), None
    )
    if shape is None:
        return None
    return given.model_copy(
        update={
            "status": "not_answerable",
            "clarification": None,
            "message": shape.reason,
            "sql": "",
            "sql_pretty": "",
            "source": "",
            "columns": [],
            "column_types": [],
            "rows": [],
            "notes": [],
            "read": None,
            "fallthrough": [*given.fallthrough, unpicked],
        }
    )


def _metric_choices(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str, chosen: Sequence[str]
) -> tuple[QuerySpec, Clarification | None]:
    """Of the metrics one word names apart, the one the question means (metric_choice);
    then the spec's metric beside others of its table the question names too: the one a
    decided pair or a term picks, else asked, its readings compared before asking
    (namesake_choice, _options_agree). Not within a reading's own run: it reads the
    metric its reading names."""
    spec, asking = metric_choice(snapshot, spec, question, chosen)
    if asking is None and not _COMPARING.get():
        spec, asking, _ = namesake_choice(snapshot, spec, question)
    if asking is None and not _COMPARING.get():
        from core.query.asked_words import READER

        spec, asking = threshold_choice(snapshot, spec, question, reader=READER.get())
    return spec, asking


def _asked_back(
    result: Answer, snapshot: KnowledgeSnapshot, asking: Clarification
) -> tuple[Answer, Fallthrough | None]:
    limit = 8 if any(option.join_path for option in asking.options) else 4
    if (
        asking.term.strip()
        and not asks_service(asking)
        and not any(option.join_path for option in asking.options)
        and not asking.documents_shown()  # a document's own words are asked of already
    ):
        from core.query.definition_choice import document_options

        # A document's definition the term is about, though not its word: offered first.
        offered = document_options(snapshot, asking.term)
        if offered:
            asking = asking.model_copy(update={"options": [*offered, *asking.options]})
            limit += len(offered)
    options = grounded_options(asking, snapshot, SERVICE_OPTIONS if asks_service(asking) else limit)
    asked = result.model_copy(
        update={
            "status": "needs_clarification",
            "clarification": options,
            "message": options.question,
        }
    )
    return asked, None


def _metric_asks(
    result: Answer,
    spec: QuerySpec,
    snapshot: KnowledgeSnapshot,
    question: str,
    chosen: Sequence[str],
) -> tuple[QuerySpec, tuple[Answer, Fallthrough | None] | None]:
    """The metric choices _what_it_asks left for after the service, once it is decided
    without asking (a value one service holds, every service apart): among the figures of
    the service the spec now reads (its tables, the latest picks)."""
    from core.query.alike_tables import _read as spec_tables

    spec, asking = _metric_choices(
        snapshot, spec, question, [*chosen, *spec_tables(snapshot, spec)]
    )
    result.spec = spec
    if asking is None:
        return spec, None
    return spec, _asked_back(result, snapshot, asking)


def _service_asks(
    result: Answer,
    spec: QuerySpec,
    snapshot: KnowledgeSnapshot,
    question: str,
    chosen: Sequence[str],
    probe: Probe | None = None,
) -> tuple[QuerySpec, tuple[Answer, Fallthrough | None] | None, Note | None]:
    """service_choice for a settled spec: the spec to compile and what it says, or the
    question asked back. Before asking, a value the question quotes or writes as an id
    is looked for in each service's table (value_probe): held by one, that one; by
    none, said so; else asked."""
    spec, asking, said = service_choice(snapshot, spec, question, chosen, person_words())
    result.spec = spec
    if asking is not None or said is None:
        # An id several services' own tables hold: each apart, or which (held_apart).
        held = _held_by(snapshot, spec, question, asking, probe) if asking else None
        if held is None:
            apart, among, each = held_apart(snapshot, spec, question, probe)
            if apart is not None:
                result.spec = apart
                return apart, None, each
            if among is not None:
                asking = among
    if asking is None:
        return spec, None, said
    held = _held_by(snapshot, spec, question, asking, probe)
    if held is not None and held[0]:
        [table], column, value = held[0], held[1], held[2]
        spec, again, said = service_choice(
            snapshot, spec, question, [*chosen, table], person_words()
        )
        result.spec = spec
        if again is None:
            return (
                spec,
                None,
                note(
                    "table.picked_by_value",
                    table=note_names(snapshot)[table],
                    others=", ".join(
                        o.label for o in asking.options if table not in {r.table for r in o.refers}
                    ),
                    column=column,
                    value=value,
                ),
            )
    elif held is not None:
        value = held[2]
        said_none = (
            f"'{value}'은(는) {', '.join(o.label for o in asking.options)} 어디에도 없습니다."
        )
        refused = result.model_copy(update={"status": "not_answerable", "message": said_none})
        return spec, (refused, _fell("not_answerable", said_none)), None
    options = grounded_options(asking, snapshot, SERVICE_OPTIONS)
    asked = result.model_copy(
        update={
            "status": "needs_clarification",
            "clarification": options,
            "message": options.question,
        }
    )
    return spec, (asked, None), None


def _value_picked(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec | None,
    question: str,
    asking: Clarification,
    probe: Probe | None,
    tables: set[str],
) -> bool:
    """Whether the option an answer read is the one alone holding a value the spec
    compares (_held_by): the service it read was picked by that value."""
    if spec is None:
        return False
    held = _held_by(snapshot, spec, question, asking, probe)
    if held is None or len(held[0]) != 1:
        return False
    [holder] = held[0]
    return any(
        tables & {r.table for r in o.refers if r.table}
        for o in asking.options
        if holder in {r.table for r in o.refers}
    )


def _held_by(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    question: str,
    asking: Clarification,
    probe: Probe | None,
) -> tuple[list[str], str, str] | None:
    """For a value the question quotes or writes as an id that the spec compares a column
    with: the option tables holding it, measured (one, or none), with the column and the
    value; None when no such value, or not every option measured, or several hold it.
    An option table one of a family (a region's copy) holds it when any member does: the
    service's rows are all of its members' (alike_tables then picks or combines them)."""
    if probe is None:
        return None
    # The asker's own scope (a default filter's values) is held by every option: it never
    # decides, so it is not probed (as held_apart leaves it out; review S, C).
    defaults = {v for t in snapshot.terms if t.default_filter for r in t.refers for v in r.values}
    said = set(literals(question)) - defaults
    if not said:
        return None
    tables = [r.table for o in asking.options for r in o.refers if r.table]

    for c in column_leaves([*spec.filters, *(f for m in spec.measures for f in m.filters)]):
        values = c.value if isinstance(c.value, list) else [c.value]
        if c.op not in ("=", "in") or not (set(values) & said):
            continue
        value = next(v for v in values if v in said)
        # Each option table measured on its own column for the condition's (another
        # service's own name for it: counterpart), lazily, in parallel, stopped once two
        # hold it (nothing decided then) or one is not told (never "held by none").
        held = options_holding(
            snapshot, {t: [t] for t in dict.fromkeys(tables)}, c.table, c.column, value, probe
        )
        if not held:
            continue
        yes = [t for t, h in held.items() if h]
        if len(yes) <= 1:
            return yes, c.column, value
    return None


def _quoted_absent(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str, probe: Probe | None
) -> str | None:
    """For a value the question quotes that the spec compares a column with (=, in): what
    to say when its table (any of its region's copies) is measured not to hold it; None
    when every such value is held or not told (never "held by none" on no measure)."""
    said = set(quoted(question))
    if not said or probe is None:
        return None
    shown = note_names(snapshot)
    for c in column_leaves([*spec.filters, *(f for m in spec.measures for f in m.filters)]):
        values = c.value if isinstance(c.value, list) else [c.value]
        if c.op not in ("=", "in"):
            continue
        for value in (v for v in values if v in said):
            held = options_holding(snapshot, {c.table: [c.table]}, c.table, c.column, value, probe)
            if held is not None and held.get(c.table) is False:
                where = shown.get(c.table, c.table)
                return (
                    f"'{value}'은(는) {where}의 {labelled(snapshot, c.table, c.column)}에 없습니다."
                )
    return None


def _shown_said(said: Sequence[Said], spec: QuerySpec, snapshot: KnowledgeSnapshot) -> list[Said]:
    """`said` quoting the words as a person is shown them (shown_reason: the catalog's names
    as their labels), where those differ from the model's own."""
    found = []
    for item in said:
        shown = shown_reason(item.quote, spec, snapshot)
        if shown and shown != item.quote:
            found.append(item.model_copy(update={"quote": shown}))
    return found


def _shown(
    result: Answer,
    spec: QuerySpec,
    compiled: _Ready,
    snapshot: KnowledgeSnapshot,
    period_said: list[Note],
    reading: SenseReading,
    scoped: Sequence[Note] = (),
) -> str:
    """The SQL shown, kept in `result` with how the spec read the question and the notes
    so far; the SQL shown is what the person asked for: a rule they may not see is
    applied, and neither its column nor its table is shown to them."""
    shown = compiled.checked_sql or compiled.sql
    result._ran = compiled.sql if withheld_defaults.names(spec) else ""
    result.sql = shown
    result.sql_pretty = sqlglot.parse_one(shown, dialect="trino").sql(dialect="trino", pretty=True)
    # What the model said of a denominator the plan narrowed (D32 ratio.defined), as counted.
    narrowed = defined_rows_unsaid(spec, snapshot, list(compiled.notes))
    # Its sentences denying a step the SQL takes go (claims.held_to_sql), as its own
    # claims quote them (said.py); and those claims are held to the shown words too, each
    # quote in the words it is shown in.
    result.said = [*result.said, *spec.said, *_shown_said(spec.said, narrowed, snapshot)]
    result.reason_shown = held_to_sql(
        shown_reason(narrowed.reason, narrowed, snapshot), result.said, shown
    )
    # The cover of a period by name is the compiler's where it says one (its newest
    # day is of the tables it reads), else the one resolved said (relative_days).
    covers = {n.code for n in compiled.notes} & _COVERS
    result.notes = [
        *([Note.model_validate(result.reason_shown)] if result.reason_shown else []),
        *(n for n in period_said if not (covers and n.code in _COVERS)),
        *reading.notes,
        *default_filter_notes(snapshot, spec),
        *uncounted_rows.left_out_notes(snapshot, spec),
        *repeated_rows.once_notes(snapshot, spec),
        # A document's definition of a word the question says, compared with none yet.
        *document_definition_notes(snapshot, spec, result.question),
        *scoped,
        *compiled.notes,
        # The base its logarithms used where a definition in hand writes none.
        *base_notes(told_parts.in_hand(snapshot), compiled.sql),
    ]
    return shown


def _found(
    result: Answer,
    spec: QuerySpec,
    compiled: _Ready,
    rows: QueryResult,
    said: list[Note],
    snapshot: KnowledgeSnapshot,
    shown: str,
    sized: Estimate,
    authored: Authored,
    relationships: list[Note],
) -> tuple[Answer, QueryResult]:
    from core.query.membership_read import attach as membership_read

    """The rows run as the answer: its notes (`said`: the compiled rows'), the rows past
    the spec's limit cut, rendered with their columns; and the rows as cut."""
    result.notes += relationships
    if authored.linked:
        result.notes.append(note("answer.catalog_linked"))
    if authored.trimmed:
        # Written over a cut catalog (trim.py): a reader knows not all of it was shown.
        result.notes.append(note("answer.catalog_trimmed"))
    result.notes += said
    # A figure asked that the spec left out for want of what no one gave: named, with what
    # it needs, before the review reads the notes (a figure left out so is no difference).
    result.notes += [n for n in left_out_said(spec.outputs) if n not in result.notes]
    if len(rows.rows) > spec.limit:
        # Read one row beyond those shown: cut only when there were more. A series
        # keeps its newest rows, the one beyond them read first.
        kept = rows.rows[-spec.limit :] if compiled.newest_kept else rows.rows[: spec.limit]
        rows = replace(rows, rows=kept)
        cut = "answer.truncated_newest" if compiled.newest_kept else "answer.truncated"
        result.notes.append(note(cut, limit=spec.limit))
    columns, column_types, rendered, schema = _render(spec, compiled, rows, snapshot)
    result.notes += no_value_notes(columns, rendered) + document_label_notes(
        snapshot, [(d.label, d.table, d.column) for d in spec.dimensions]
    )
    if not rows.rows and (elsewhere := empty_elsewhere(snapshot, spec, result.question)):
        # None in one service's binding of a role others hold: said where else it is.
        result.notes.append(elsewhere)
    found = result.model_copy(
        update={
            "status": "answered",
            "columns": columns,
            "column_types": column_types,
            "column_schema": schema,
            "rows": rendered,
            "scanned_bytes": rows.scanned_bytes,
            "estimate": read_estimate(snapshot, compiled.sql, sized),
            "read": membership_read(
                answer_read(
                    snapshot,
                    shown,
                    [*result.notes, *compiled.basis],
                    source_id=snapshot.table(compiled.base_table).source_id,
                ),
                compiled.membership_read,
                compiled.membership_joins,
            ),
        }
    )
    return found, rows


def _rule_unheld(result: Answer, spec: QuerySpec, unheld: RuleUnheld) -> tuple[Answer, Fallthrough]:
    """A question whose answer a document's rule decides that code is not certain to hold:
    refused in the rule's words, its fall-through to a later path, which is given them."""
    log.info("answer.rule_unheld %s", json.dumps({"why": unheld.why}))
    said = asked_sentence("rule_unheld", options="", word=unheld.said)
    refused = result.model_copy(update={"status": "not_answerable", "message": said, "spec": spec})
    return refused, _fell("shape", said, shape=RULE_SHAPE, code=RULE_UNHELD)


def _with_units_given(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    made: _Compile,
    question: str,
    more: Callable[..., _Compile | None],
    *,
    before: bool,
) -> tuple[QuerySpec, _Compile, list[Note]]:
    """A spec that compiled (`made`) with its figures in the units its documents give them in, its
    plan, and what is said of those (query/kept_units.py). As it was where it reads no column of
    one. `before`: it was kept from before. Raises RuleUnheld where no plan gives them so: its
    writer was told that they are."""
    if not kept_units.carried(snapshot):
        return spec, made, []
    replies = (told.words for told in told_parts.in_hand(snapshot, documents=False))
    words = [question, *told_parts.asked_words(), *replies]
    units = kept_units.with_units(snapshot, spec, words, before=before)
    said = kept_units.notes(snapshot, units)
    if units.spec is spec:
        return spec, made, said
    beside = more(units.spec, added="units")
    if beside is None:
        raise RuleUnheld("no plan gives it so", units.quote)
    return units.spec, beside, said


def _with_rows_held(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    made: _Compile,
    before: uncounted_rows.Behind,
    more: Callable[..., _Compile | None],
) -> tuple[QuerySpec, _Compile, list[Note]]:
    """A spec that compiled (`made`) with what its documents say of the rows it counts held by
    code, its plan, and what is said of the rules whose rows its question is of. As it was where
    no rule touches it. Raises RuleUnheld where one does and is not certain to be held."""
    left = uncounted_rows.with_left_out(snapshot, spec, before)
    once = repeated_rows.with_once(snapshot, left.spec)
    said = [
        *uncounted_rows.aside_notes(snapshot, left.aside),
        *repeated_rows.aside_notes(snapshot, once.aside),
    ]
    if not (left.placed or once.placed):
        return left.spec, made, said
    beside = more(once.spec, added="rows_held")
    if beside is None or beside.ready is None:
        rules = [*(x.repeats for x in once.placed), *(x.rule for x in left.placed)]
        raise RuleUnheld("no plan holds it", rules[0].quote)
    differs = repeated_rows.differs_in(snapshot, once.placed, beside.ready.sql)
    if differs is not None:
        raise repeated_rows.Unheld(*differs)
    # What a plan says of the spec without the rules: one given again, or that a follow-up keeps,
    # holds what the code put in the answer before.
    written = uncounted_rows.as_written(snapshot, left.spec)
    plain = made if written == spec else more(written, added="rows_held") or made
    said_before = plain.ready.notes if plain.ready is not None else []
    notes = repeated_rows.left_said(beside.ready.notes, said_before)
    return once.spec, replace(beside, ready=replace(beside.ready, notes=notes)), said


def _every_listed(
    result: Answer,
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    compiled: _Ready,
    rows: QueryResult,
    more: Callable[[QuerySpec], _Compile | None],
    run_sql: Callable[..., QueryResult],
    read: Callable[..., tuple[whole_list.Listing | None, dict[str, int]]],
) -> whole_list.Whole[_Ready] | None:
    """A spec's answer with every registered thing its figures are by, where a document has such
    a table list them (whole_list.every_listed), None where the answer stands. The second query
    is run within the question's budget and what it may read; one that fails is no failure of
    the answer. The time and the tokens it takes are the answer's. Raises RuleUnheld where the
    rule has only some of them listed."""

    def reading(rules: list[Mapping[str, Any]]) -> whole_list.Listing | None:
        by = [d.label for d in spec.dimensions]
        with _timed(result, "review"):
            found, spent = read(by, _layout(spec, compiled, snapshot)[0], rules)
        result.tokens = _added(result.tokens, spent)
        return found

    def ready(asked: QuerySpec) -> _Ready | None:
        made = more(asked)
        return made.ready if made is not None else None

    run = partial(_run_beside, result, snapshot, run_sql)
    return whole_list.every_listed(snapshot, spec, rows, read=reading, compiled=ready, run=run)


def _of_its_kinds(
    result: Answer,
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    compiled: _Ready,
    rows: QueryResult,
    more: Callable[..., _Compile | None],
    run_sql: Callable[..., QueryResult],
    read: Callable[..., tuple[roster_kinds.Left | None, dict[str, int]]],
) -> whole_list.Whole[_Ready] | None:
    """The answer of a spec that lists every registered thing it is by, without those of a kind
    its table is not of (roster_kinds.of_its_kinds), None where the answer stands. Its queries are
    run as the listing's is, and what they and the reading take is the answer's."""

    def measure(asked: QuerySpec) -> list[roster_kinds.Group] | None:
        made = more(asked, sense_read=())
        if made is None or made.ready is None:
            return None
        ran = _run_beside(result, snapshot, run_sql, made.ready)
        # A group more than are shown was cut: what is not among them is not known.
        if ran is None or len(ran[0].rows) > asked.limit:
            return None
        return _as_groups(asked, made.ready, ran[0].rows)

    def reading(roster: BoundRoster, apart: list[roster_kinds.Kinds]) -> roster_kinds.Left | None:
        by = [d.label for d in spec.dimensions]
        shown = _layout(spec, compiled, snapshot)[0]
        with _timed(result, "review"):
            found, spent = read(snapshot, roster, by, shown, apart)
        result.tokens = _added(result.tokens, spent)
        return found

    def ready(asked: QuerySpec) -> _Ready | None:
        made = more(asked)
        if made is None or made.ready is None:
            return None
        # What its SQL leaves out the answer says with why (roster.never_named), once.
        notes = [n for n in made.ready.notes if n.code != "roster.unlisted"]
        return replace(made.ready, notes=notes)

    return roster_kinds.of_its_kinds(
        snapshot,
        spec,
        rows,
        compiled.roster,
        measure=measure,
        read=reading,
        compiled=ready,
        run=partial(_run_beside, result, snapshot, run_sql),
    )


def _run_beside(
    result: Answer, snapshot: KnowledgeSnapshot, run_sql: Callable[..., QueryResult], asked: _Ready
) -> tuple[QueryResult, list[Note]] | None:
    """The rows of a query run beside the answer's own, and what is said of them: held to the
    question's budget and to what may be read, its time the answer's. None where it is not run
    or fails, which is no failure of the answer."""
    from core.query.data_availability import DataUnavailable
    from core.query.spec_attempt import execute_query, own_rows

    source = on_source(snapshot, snapshot.table(asked.base_table).source_id)
    if estimate(source, asked.sql).refusing_bytes > QUESTION_SCAN_BUDGET_BYTES:
        return None
    try:
        with _timed(result, "query"):
            found = execute_query(snapshot, asked.base_table, asked.sql, asked.checked_sql, run_sql)
    except (DataUnavailable, ScanStopped, QueryFailed, SourceUnreachable) as error:
        log.info("listing.not_run error=%s", type(error).__name__)
        return None
    return own_rows(found, asked.rows, asked.carried)


def _as_groups(
    spec: QuerySpec, compiled: _Ready, rows: list[list[Any]]
) -> list[roster_kinds.Group]:
    """The rows of a compiled measuring query (one figure, how many there are), each breakdown's
    value apart from what its SQL shows beside it (_layout): which identifier it is, its name."""
    at = 0
    places: list[tuple[int, int | None]] = []
    for index in range(len(spec.dimensions)):
        beside = at + 1 + (f"d{index}" in compiled.kind_columns)
        named = f"d{index}" in compiled.name_columns
        places.append((at, beside if named else None))
        at = beside + named
    return [
        roster_kinds.Group(
            values=tuple(row[value] for value, _ in places),
            names=tuple(row[name] if name is not None else None for _, name in places),
            number=int(str(row[at])),
        )
        for row in rows
    ]


@contextmanager
def _timed(result: Answer, step: str) -> Iterator[None]:
    """The time what is done within takes, among the answer's own of `step`."""
    started = time.monotonic()
    try:
        yield
    finally:
        spent = int((time.monotonic() - started) * 1000)
        result.elapsed_ms[step] = result.elapsed_ms.get(step, 0) + spent


def _spec_counter(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    compiled: _Ready,
    run_sql: Callable[..., QueryResult],
    found: Answer,
) -> Callable[[], int | None] | None:
    """How the rows of a spec's answer cut at those shown are counted: its compiled SQL
    without its cap, counted (row_cap.counting), with the rules it was certified with.
    None: not cut; cut by the first n asked (the answer is those n); or its cap is not
    the SQL's own top level (a series' newest rows: the SQL returns the cap's rows)."""
    from core.query.row_policy import certified_sql

    if found.status != "answered" or not any(n.code in TRUNCATED for n in found.notes):
        return None
    cap = spec.limit + 1
    if spec.top is not None or spec.offset or limit_of(compiled.sql) != cap:
        return None
    sql = counting(compiled.sql, cap)
    checked = counting(compiled.checked_sql, cap) if compiled.checked_sql else None
    if sql is None or (compiled.checked_sql and checked is None):
        return None
    table = compiled.base_table
    return partial(
        _row_total,
        run_sql,
        table,
        certified_sql(snapshot, sql, table),
        *([checked] if checked else []),
    )


def _row_total(run_sql: Callable[..., QueryResult], table: str, *sql: str) -> int | None:
    """The count a counting query (row_cap.counting) returns; None when it does not run
    (refused, stopped at its scan cap, failed): the rows are then only known to be more
    than those shown. A stopped question stops it (Cancelled is not caught)."""
    try:
        found = run_sql(table, *sql)
    except (QueryFailed, SourceUnreachable, LookupError, ValueError) as error:
        log.info("rows.uncounted %s", type(error).__name__)
        return None
    value = found.rows[0][0] if found.rows and found.rows[0] else None
    try:
        return int(str(value))
    except ValueError:
        return None


def _spec_outside(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    question: str,
    today: date,
    sense_read: tuple[int, ...],
    run_sql: Callable[..., QueryResult],
) -> Outside | None:
    """How a spec's answer held to a default holding whose rows they are is counted
    without it (outside_default): the spec with that default's conditions taken off and
    every other default kept (with_default_filters over the knowledge without it as a
    default), compiled as the answer's, run with the rules it is certified with: its
    rows counted (row_cap.counting), or a spec of one row its figure. None: no such
    default held."""
    from core.query.alike_tables import _retarget
    from core.query.default_filter import without_default
    from core.query.outside_default import (
        copies_of,
        scope_defaults,
        spec_lookup_at,
        without_term,
    )

    if not spec.defaulted:
        return None
    scoped = scope_defaults(snapshot, placed_refs(snapshot, spec))
    if not scoped:
        return None
    term, ref, kind = scoped[0]

    def compiled(known: KnowledgeSnapshot, read_as: QuerySpec) -> _Ready | None:
        read = sense_read if read_as.time_sense != "unstated" else ()
        return _compiled(known, read_as, question, today, sense_read=read).ready

    def count() -> int | str | None:
        lifted = without_term(snapshot, term)
        every = with_default_filters(lifted, without_default(spec, term), question)
        ready = compiled(lifted, every)
        return _ready_counted(lifted, every, ready, run_sql) if ready is not None else None

    value, looked_in = spec_lookup_at(snapshot, spec, question)

    def copies() -> list[Copy]:
        """The lookup in each other copy of its table, within the default: the spec
        read there (alike_tables._retarget), compiled and counted as the answer's."""
        found = []
        for member in copies_of(snapshot, looked_in, term) if value else []:
            moved = _retarget(snapshot, spec, looked_in, member) or _retarget(
                snapshot, _inlined(snapshot, spec, looked_in), looked_in, member
            )
            ready = compiled(snapshot, moved) if moved is not None else None
            if moved is None or ready is None:
                continue
            held = _ready_counted(snapshot, moved, ready, run_sql)
            rows = held if isinstance(held, int) else int(bool(held) and not _zero(held))
            if rows:
                found.append(
                    Copy(member, rows, partial(_spec_read, snapshot, moved, ready, run_sql))
                )
        return found

    return Outside(term, ref, kind, value, _guarded(count), _guarded_copies(copies))


def _inlined(snapshot: KnowledgeSnapshot, spec: QuerySpec, table: str) -> QuerySpec:
    """`spec` with each figure of a metric of `table` written as the metric computes it
    (its aggregation, column and conditions), so the same figure reads another copy of
    the table whose metric of it is named otherwise (a sum of the remaining count named
    remaining_quantity_total in one region's copy, remaining_quantity in the other). A
    metric dividing by another, or of its own time, is kept."""
    metrics = {m.id: m for m in snapshot.metrics}

    def inline(measure: Measure) -> Measure:
        metric = metrics.get(measure.metric or "")
        if metric is None or metric.table != table or metric.divide_by or metric.time_column:
            return measure
        conditions = [
            Condition(table=table, column=f.column, op=f.op, value=f.value) for f in metric.filters
        ]
        return measure.model_copy(
            update={
                "metric": None,
                "table": table,
                "aggregation": metric.aggregation,
                "column": metric.target_column,
                "filters": [*measure.filters, *conditions],
            }
        )

    return spec.model_copy(update={"measures": [inline(m) for m in spec.measures]})


def _ready_counted(
    known: KnowledgeSnapshot, spec: QuerySpec, ready: _Ready, run_sql: Callable[..., QueryResult]
) -> int | str | None:
    """The rows a compiled spec returns, counted (row_cap.counting) with the rules it is
    certified with; of a spec of one row, its figure."""
    from core.query.row_policy import certified_sql

    table = ready.base_table
    checked = [ready.checked_sql] if ready.checked_sql else []
    if not spec.dimensions:
        found = run_sql(table, certified_sql(known, ready.sql, table), *checked)
        own, _ = ready.rows(found.rows)
        return (own[0][-1] or "") if own and own[0] else ""
    cap = spec.limit + 1
    sql = counting(ready.sql, cap) if limit_of(ready.sql) == cap else None
    counted = counting(ready.checked_sql, cap) if sql and ready.checked_sql else None
    if sql is None or (ready.checked_sql and counted is None):
        found = run_sql(table, certified_sql(known, ready.sql, table), *checked)
        return len(ready.rows(found.rows)[0])
    return _row_total(
        run_sql, table, certified_sql(known, sql, table), *([counted] if counted else [])
    )


def _spec_read(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, ready: _Ready, run_sql: Callable[..., QueryResult]
) -> dict[str, Any] | None:
    """A compiled spec's rows as the answer shows them (_render), with its SQL and spec."""
    from core.query.row_policy import certified_sql

    table = ready.base_table
    checked = [ready.checked_sql] if ready.checked_sql else []
    found = run_sql(table, certified_sql(snapshot, ready.sql, table), *checked)
    own, _ = ready.rows(found.rows)
    typed = len(found.types) - ready.carried
    rows = replace(found, rows=own[: spec.limit], types=found.types[:typed] if typed > 0 else ())
    columns, types, rendered, schema = _render(spec, ready, rows, snapshot)
    shown = ready.checked_sql or ready.sql
    return {
        "sql": shown,
        "sql_pretty": _pretty(shown),
        "columns": columns,
        "column_types": types,
        "column_schema": schema,
        "rows": rendered,
        "spec": spec,
        "read": answer_read(snapshot, shown, None, source_id=snapshot.table(table).source_id),
        "notes": default_filter_notes(snapshot, spec),
        "ran": ready.sql if withheld_defaults.names(spec) else "",
    }


def _later_outside(
    snapshot: KnowledgeSnapshot,
    question: str,
    got: PathAnswer,
    used: list[str],
    run_sql: Callable[..., QueryResult],
) -> Outside | None:
    """How a later path's answer whose SQL held a default holding whose rows they are
    is counted without it (outside_default): its SQL with that default's conditions
    taken off (default_filter.sql_without_defaults), the rules the person's knowledge
    holds applied (row_policy.protect_row_policies), run where a table it read lives,
    through the same runner: its rows counted (row_cap.count_of), or a query of one row
    its figure. None: no such default held."""
    from core.query.default_filter import held_defaults, sql_without_defaults
    from core.query.outside_default import (
        copies_of,
        moved_sql,
        one_figure,
        scope_defaults,
        sql_lookup,
    )
    from core.query.row_policy import protect_row_policies

    window = got.result_window
    if window is not None and (not isinstance(window, ResultWindow) or not window.matches(got.sql)):
        return None
    if got._ran:
        return None  # held to one they may not read too: read again, its condition would be shown
    tables = _tables_of(got.read) if got.read is not None else _logical_reads(snapshot, got.sql)
    held = held_defaults(snapshot, question, tables, got.sql, used)
    scoped = scope_defaults(snapshot, held)
    if not scoped or not tables:
        return None
    term, ref, kind = scoped[0]
    where = sorted(tables)[0]

    def count() -> int | str | None:
        if window is not None and not window.countable_from_sql:
            # The latest N+1 window or a reduced authored slice is not the full
            # population outside the default either. Leave that count unknown.
            return None
        lifted = sql_without_defaults(got.sql, [(t, r) for t, r in held if t.term == term.term])
        if lifted is None:
            return None
        lifted = protect_row_policies(snapshot, lifted)
        if one_figure(lifted):
            found = run_sql(where, at_most(lifted, 2))
            return (found.rows[0][-1] or "") if found.rows and found.rows[0] else ""
        counted = counting(lifted, window.limit + 1) if window is not None else count_of(lifted)
        return _row_total(run_sql, where, counted) if counted is not None else None

    value = sql_lookup(snapshot, got.sql, tables, question)
    physical = {logical: name for name, logical in physical_ids(snapshot).items()}

    def copies() -> list[Copy]:
        """The lookup in each other copy of a table it read, within the default: its SQL
        reading the copy for the table (outside_default.moved_sql), the default still
        held there, the person's rules applied, counted through the same runner."""
        found = []
        for base in sorted(tables) if value else []:
            for member in copies_of(snapshot, base, term):
                if window is not None and not same_copy_column_types(
                    got.sql, snapshot, base, member
                ):
                    continue
                moved = moved_sql(got.sql, physical.get(base, ""), physical.get(member, ""))
                if moved is None or not held_defaults(snapshot, question, {member}, moved, used):
                    continue
                moved = protect_row_policies(snapshot, moved)
                # Only the existing validated copy substitution and mandatory
                # row policies may rebind this producer's window to another SQL.
                moved_window = (
                    replace(
                        window,
                        sql_sha256=canonical_sql_hash(at_most(moved, window.limit + 1)),
                    )
                    if window is not None
                    else None
                )
                if one_figure(moved):
                    figure = run_sql(member, at_most(moved, 2)).rows
                    rows = int(bool(figure and figure[0]) and not _zero(figure[0][-1]))
                else:
                    # This bounded count is only presence evidence for Copy.found;
                    # it is never published as the copy's total number of rows.
                    counted = count_of(moved)
                    rows = (_row_total(run_sql, member, counted) or 0) if counted else 0
                if rows:
                    found.append(
                        Copy(
                            member,
                            rows,
                            partial(_sql_read, snapshot, member, moved, run_sql, moved_window),
                        )
                    )
        return found

    return Outside(term, ref, kind, value, _guarded(count), _guarded_copies(copies))


def _sql_read(
    snapshot: KnowledgeSnapshot,
    table: str,
    sql: str,
    run_sql: Callable[..., QueryResult],
    window: ResultWindow | None = None,
) -> dict[str, Any] | None:
    """SQL a path wrote, read again in another copy of its table: its rows as shown."""
    executed = at_most(sql, ROWS_SHOWN + 1)
    if window is not None and not window.matches(executed):
        return None
    found = run_sql(table, executed)
    notes = unapplied_notes(snapshot, "", {table}, sql)
    rows = found.rows[:ROWS_SHOWN]
    if window is not None:
        rendered, window_notes = _later_window(
            PathAnswer(status="answered", sql=executed, rows=found.rows, result_window=window)
        )
        if rendered.status != "answered":
            return None
        rows = rendered.rows
        notes = [*notes, *window_notes]
    return {
        "sql": sql,
        "sql_pretty": _pretty(sql),
        "columns": found.columns,
        "column_types": types_for(found.columns, found.types),
        "column_schema": unknown_schema(len(found.columns)),
        "rows": rows,
        "read": answer_read(snapshot, sql, None, source_id=snapshot.table(table).source_id),
        "notes": notes,
    }


def _guarded_copies(copies: Callable[[], list[Copy]]) -> Callable[[], list[Copy]]:
    """`copies`, a failure of it read as none found: asked as before."""

    def found() -> list[Copy]:
        try:
            return copies()
        except Exception as error:
            log.info("outside_default.copies_unread %s", type(error).__name__)
            return []

    return found


def _in_copies(
    snapshot: KnowledgeSnapshot, given: Answer, outside: Outside, part: bool
) -> Answer | None:
    """An empty lookup found within the default in another copy of its table (a region's table of
    the same columns: outside_default.copies_of), never asked whose rows (a license held in the EU
    copy is not answered "0건 / 전체 1건" of the US copy): one copy holding it answers from there,
    said so; several are asked which (alike_tables' question back of a family's members). A part of
    a split question (its siblings read the other copies) says where it was found, its own nothing
    kept. None: found in no copy."""
    from core.query.alike_tables import _ask

    held = [c for c in outside.copies() if c.found]
    if not held:
        return None
    shown = note_names(snapshot)
    where = ", ".join(shown.get(c.table, c.table) for c in held)
    if part:
        said = note("scope.lookup_found_in_copy", value=outside.lookup, tables=where)
        return given.model_copy(update={"notes": [*given.notes, said]})
    if len(held) > 1:
        asking = grounded_options(_ask(outside.lookup, [c.table for c in held], shown), snapshot)
        return _asked_after(given, asking)
    read = held[0].read()
    if read is None:
        return None
    said = note("scope.lookup_in_copy", value=outside.lookup, table=where)
    # The scope it was read in is the copy's: the first table's default said no more.
    of_scope = ("scope.default_filter", withheld_defaults.APPLIED)
    kept = [n for n in given.notes if not n.code.startswith(of_scope)]
    notes, ran = [*kept, *read.pop("notes", []), said], read.pop("ran", "")
    found = given.model_copy(update={**read, "notes": notes, "total_rows": None})
    found._ran = ran
    found._count_outside = None
    return found


def _same_figure(left: str, right: str | None) -> bool:
    """Whether two figures say one number, whichever way each is written ("1,428", "1428")."""
    if right is None:
        return False
    try:
        return float(left.replace(",", "")) == float(right.replace(",", ""))
    except ValueError:
        return left == right


def _guarded(count: Callable[[], int | str | None]) -> Callable[[], int | str | None]:
    """`count`, a failure of it read as not counted (None): the answer then stands as it
    is. A stopped question stops it (Cancelled is no Exception)."""

    def counted() -> int | str | None:
        try:
            return count()
        except Exception as error:
            log.info("outside_default.uncounted %s", type(error).__name__)
            return None

    return counted


def _outside_asked(
    snapshot: KnowledgeSnapshot, question: str, given: Answer, part: bool = False
) -> Answer:
    """An answer held to a default holding whose rows they are, asked back when rows lie
    outside it (outside_default): one that says nothing, or looks one entity up, has the
    same query counted without the default once; more rows there than in the answer (or
    another figure) is the person's to choose between, each with its count. The answer
    as it is otherwise: nothing counted, nothing more there, the default named in the
    question, or a reading picked. A person who said who they are is asked so too."""
    from core.query.asker import asker
    from core.query.outside_default import OUTSIDE, asked_back, asks

    outside = given._count_outside
    if outside is None or given.status != "answered":
        return given
    rows = given.rows
    empty = not rows or (len(rows) == 1 and all(v is None or v == "" or _zero(v) for v in rows[0]))
    # An entity looked up and found within the default is the answer, however many rows
    # of it lie outside (a license found in one region's table is not asked back of
    # another's). Who the person said they are (asker: "I am <user>") may be someone
    # whose own rows are not the default's: asked whatever the answer holds.
    if not (empty or asker()) or not asks(snapshot, outside, question):
        return given
    if empty and outside.lookup and (elsewhere := _in_copies(snapshot, given, outside, part)):
        return elsewhere
    every = outside.count()
    if every is None:
        return given
    inside: int | str | None
    if isinstance(every, int):
        inside = 0 if empty else given.total_rows or len(rows)
        more = every > inside
    else:
        inside = rows[0][-1] if rows and rows[0] else None
        more = bool(every) and not _zero(every) and not _same_figure(every, inside)
    if not more:
        return given
    asking = asked_back(outside, question, inside, every)
    found = given.model_copy(
        update={
            "status": "needs_clarification",
            "clarification": asking,
            "message": asking.question,
            "sql": "",
            "sql_pretty": "",
            "source": "",
            "columns": [],
            "column_types": [],
            "column_readings": [],
            "rows": [],
            "total_rows": None,
            "notes": [],
            "read": None,
            "fallthrough": [
                *given.fallthrough,
                Fallthrough(
                    engine=given.engine, kind=OUTSIDE, reason=asking.question, sql=given.sql
                ),
            ],
        }
    )
    found._count_outside = None
    return found


def _rows_said(given: Answer) -> Answer:
    """An answer whose rows were cut at those shown, with how many there are: counted (total_rows,
    answer.rows_counted), else said to be more than shown, never their number
    (answer.rows_uncounted): 14,181 rows cut at 1,000 are never said as "1,000건입니다"."""
    cut = next((n for n in given.notes if n.code in TRUNCATED), None)
    if given.status != "answered" or cut is None or given.total_rows is not None:
        return given
    shown = len(given.rows)
    counter, started = given._count_rows, time.monotonic()
    total = counter() if counter is not None else None
    elapsed = dict(given.elapsed_ms)
    if counter is not None:
        elapsed["query"] = elapsed.get("query", 0) + int((time.monotonic() - started) * 1000)
    if total is not None and total > shown:
        said = note("answer.rows_counted", total=f"{total:,}", limit=f"{shown:,}")
        update: dict[str, Any] = {"total_rows": total}
    else:
        said = note("answer.rows_uncounted", limit=f"{shown:,}")
        update = {}
    found = given.model_copy(
        update={**update, "notes": [*given.notes, said], "elapsed_ms": elapsed}
    )
    found._count_rows = None
    return found


def _reviewed(
    result: Answer,
    found: Answer,
    question: str,
    spec: QuerySpec,
    snapshot: KnowledgeSnapshot,
    client: Any,
    model_id: str,
    told: list[dict[str, str]] | None = None,
    display_sql: str | None = None,
) -> tuple[Answer, Review]:
    """What the SQL computes read against the question as the dialogue settled it (review,
    `told`: the person's answers to what was asked back): the answer with the review's
    time and tokens added, and its verdict."""
    from core.query.readings import spec_readings

    started = time.monotonic()
    verdict, used = review(
        question,
        read_of(spec, snapshot, found.read, spec_scope(snapshot, spec)),
        as_told(display_sql if display_sql is not None else result.sql),
        # (A reading its writer said is its own is the reader's to judge, as read_of leaves it.)
        texts([n for n in result.notes if n.code not in (READ_AS, READ_BY)]),
        found.columns,
        found.rows,
        client=client,
        model_id=model_id,
        told=told,
        readings=spec_readings(snapshot, spec, found.columns) if spec.measures else (),
        documents=snapshot._document_rules,
    )
    result.elapsed_ms["review"] = result.elapsed_ms.get("review", 0) + int(
        (time.monotonic() - started) * 1000
    )
    result.tokens = _added(result.tokens, used)
    found = found.model_copy(update={"elapsed_ms": result.elapsed_ms, "tokens": result.tokens})
    return found, verdict


def _not_answered(result: Answer, state: AttemptState) -> tuple[Answer, Fallthrough]:
    """No reading answered: the last one's reason, and the compiler's refusal when that
    is why (its code, and the shape an unplanned field is), for a later path to try. One
    sent back before it compiled (SENT_BACK) ends with what it was sent back for: its
    code (AttemptState.sent) and what it was told, never a compiler's refusal it never
    had. Its reason is never none while the reading was told one; what the writer was
    told stays the fall-through's, never the reader's words."""
    told = str(state.failed[1]) if state.failed else ""
    why = state.why if state.failed else ""
    # A run's failure is known by why the reading failed (set with it), not its words.
    kind = why if why in ("run", SENT_BACK) else "compile"
    if why == "compile":
        refusal, message = state.last_refusal, state.last_said
    elif why == SENT_BACK:
        refusal, message = result.refusal, ""
    else:
        refusal, message = result.refusal, told
    fell = _fell(kind, message or told, sql=result.sql)
    if refusal is not None:
        field = refusal.params.get("field", "") if refusal.code == "plan.unplanned" else ""
        shape = unplanned_field(field) if field else ""
        fell = fell.model_copy(update={"code": refusal.code, "shape": shape})
    elif why == SENT_BACK:
        fell = fell.model_copy(update={"code": state.sent})
    return result.model_copy(update={"message": message, "refusal": refusal}), fell


# A reading read again to mend one part of one whose roles were locked, into other
# relationships than that one selected (answer._spec_path, AttemptState.mend).
RELATIONSHIP_UNKEPT = "spec.relationship_unkept"


def _relationship_unkept(result: Answer, state: AttemptState) -> tuple[Answer, Fallthrough]:
    """A reading of locked roles read again to mend another part of it, into other
    relationships than it selected (plan_only.relationship): refused, never run nor
    passed on. The reading it mends stays the answer's spec (its relationship held from
    every later path: plan_refused, by the construct that locked it), and why it was read
    again its fall-through's code and reason."""
    kept = state.written
    refused = result.model_copy(
        update={
            "status": "not_answerable",
            "spec": kept,
            "message": KO[RELATIONSHIP_UNKEPT],
            "refusal": _refusal(RELATIONSHIP_UNKEPT, {}),
        }
    )
    held = Fallthrough(
        engine="queryspec",
        kind="plan_refused",
        reason=str(state.failed[1]) if state.failed else "",
        code=state.sent or state.why,
        held_by=(plan_only(kept, state.snapshot) or "") if kept is not None else "",
    )
    return refused, held


def _grounded_asked(spec: QuerySpec) -> Clarification | None:
    """The question back a reading read again under locked roles may ask: one offering
    no relationship to choose (no option's join path)."""
    asking = spec.clarify
    if spec.answerable or asking is None or any(o.join_path for o in asking.options):
        return None
    return asking


def _render(
    spec: QuerySpec, compiled: _Ready, rows: QueryResult, snapshot: KnowledgeSnapshot
) -> tuple[list[str], list[str], list[list[str | None]], ColumnSchema | None]:
    """The answer's columns, their types and rows: the SQL returns each dimension, then
    its name column when one was joined, then the measures. Code names from code lists
    are added here, text (varchar). The types are none when the SQL's are not
    one for each column it returned."""
    domains = {d.id: d.values for d in snapshot.code_domains}
    columns, layout, schema = _layout(spec, compiled, snapshot)
    labels = _value_labels(snapshot, spec)
    rendered = []
    for row in rows.rows:
        out: list[str | None] = []
        values = iter(row)
        for kind, domain in layout:
            if kind == "code":
                out.append(domains.get(domain or "", {}).get(out[-1] or "", None))
            elif kind == "label":
                out.append(labels.get(domain or "", {}).get(out[-1] or "", None))
            else:
                out.append(next(values))
        out += list(values)
        rendered.append(out)
    # A group of no value (NULL or empty) is said as such, never a blank cell.
    keys = [i for i, (_, tag) in enumerate(layout) if tag == "key"]
    for out in rendered:
        for i in keys:
            if out[i] is None or out[i] == "":
                out[i] = NO_VALUE
    return columns, _types_of(layout, rows.types, len(columns)), rendered, schema


def _value_labels(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> dict[str, dict[str, str]]:
    """Each dimension column's value labels by table.column: a code table's, a comment
    code list's, or a document's."""
    found = {}
    for d in spec.dimensions:
        if labels := column_labels(snapshot, d.table, d.column):
            found[f"{d.table}.{d.column}"] = labels
    return found


def _layout(
    spec: QuerySpec, compiled: _Ready, snapshot: KnowledgeSnapshot | None = None
) -> tuple[list[str], list[tuple[str, str | None]], ColumnSchema | None]:
    """The answer's columns and how each dimension's are read from a row (kind, code
    domain): its value, then which identifier it is and its joined name when the SQL
    returns them (each a value), a code's name from its list (none), or, of a column with
    value labels and no other name, its label (none); the measures after."""
    columns: list[str] = []
    layout: list[tuple[str, str | None]] = []
    # Each final column either consumes one compiled output or is a name added here.
    # Keep their positions while making the actual layout, rather than reading roles
    # back from its labels or the cells.
    source_positions: list[int | None] = []
    added_names: dict[int, int] = {}
    source_index = 0

    def consumed() -> None:
        nonlocal source_index
        source_positions.append(source_index)
        source_index += 1

    labelled = _value_labels(snapshot, spec) if snapshot is not None else {}
    for index, dimension in enumerate(spec.dimensions):
        dimension_index = len(columns)
        columns.append(dimension.label)
        layout.append(("value", "key"))
        consumed()
        if f"d{index}" in compiled.kind_columns:
            # Which identifier the value is (the definition table's id.per_group).
            columns.append(label_identifier(dimension.label))
            layout.append(("value", None))
            consumed()
        if f"d{index}" in compiled.name_columns:
            columns.append(label_name(dimension.label))
            layout.append(("value", None))
            consumed()
        if f"d{index}" in compiled.code_columns:
            columns.append(label_name(dimension.label))
            layout.append(("code", compiled.code_columns[f"d{index}"]))
            added_names[len(source_positions)] = dimension_index
            source_positions.append(None)
        elif (
            f"d{index}" not in compiled.name_columns
            and f"{dimension.table}.{dimension.column}" in labelled
        ):
            # A code with labels (a code table's, a comment's, a document's) and no name
            # joined: its label beside it, read from the knowledge after the SQL.
            columns.append(label_name(dimension.label))
            layout.append(("label", f"{dimension.table}.{dimension.column}"))
            added_names[len(source_positions)] = dimension_index
            source_positions.append(None)
    columns += [m.label for m in spec.measures]
    for _ in spec.measures:
        consumed()
    if compiled.labels:
        # A query of its own shape (a funnel's steps) names its columns itself.
        columns, layout = list(compiled.labels), []
        return columns, layout, read_schema(columns, compiled.column_schema)
    raw = read_schema(range(source_index), compiled.column_schema)
    if raw is None:
        return columns, layout, None
    positions = {
        source: final for final, source in enumerate(source_positions) if source is not None
    }
    roles = []
    for final, source in enumerate(source_positions):
        if source is None:
            roles.append(ColumnRole(role="dimension_label", of=added_names[final]))
        else:
            role = raw.columns[source]
            roles.append(
                ColumnRole(role=role.role, of=positions[role.of] if role.of is not None else None)
            )
    return columns, layout, ColumnSchema(columns=tuple(roles))


def _plan_fits(spec: QuerySpec, compiled: plan_compiler.PlanCompiled) -> bool:
    """Whether the plan's result is the row _render reads: its outputs (the carried
    apart) one for each value the layout takes and each measure; a funnel names its own."""
    ready = _planned(compiled)
    if ready.labels:
        return True
    _, layout, _ = _layout(spec, ready)
    return len(compiled.labels) == sum(k == "value" for k, _ in layout) + len(spec.measures)


def _types_of(layout: list[tuple[str, str | None]], told: tuple[str, ...], width: int) -> list[str]:
    """The SQL's column types laid out as _render lays out its values: each value column
    its own, a code's name varchar (a code list's names are text), the rest (the
    measures, a funnel's columns) theirs in turn. None when the SQL's types are not one
    for each column it returned."""
    read = sum(kind not in ("code", "label") for kind, _ in layout)
    if not told or len(told) - read != width - len(layout):
        return []
    types = iter(told)
    return [
        *("varchar" if kind in ("code", "label") else next(types) for kind, _ in layout),
        *types,
    ]


def _added(tokens: dict[str, int], more: dict[str, int]) -> dict[str, int]:
    return {k: tokens.get(k, 0) + more.get(k, 0) for k in {*tokens, *more}}


def _log_retried(question: str, why: str, reason: str) -> None:
    """The first reading's reason, kept for debugging where the answer never shows it:
    the question by a hash of its words, the reason capped."""
    line = {
        "question_hash": hashlib.sha256(question.encode()).hexdigest()[:12],
        "why": why,
        "reason": reason[:500],
    }
    log.info("answer.retried %s", json.dumps(line, ensure_ascii=False))


_DOUBTED = (
    "실행은 됐지만, 결과를 질문과 대조해 보니 질문과 다른 것을 계산했습니다: {problem} "
    "질문이 묻는 계산으로 다시 답하세요."
)

# Why the QuerySpec did not answer that no later path answers better: the engine read the
# knowledge and found the answer is not in it. A later path reads the same knowledge; it
# would write SQL for what the knowledge does not hold.
# A construct only the plan answers that it did not (plan_only.py, _held): a later path
# would answer it by the reading ruled wrong, so the plan's refusal is the answer.
# A source not reached (source.unreachable): a later path runs its SQL on the same source.
# What no path writes past (goes_on). DATA among them: a fact measured of the data (two
# tables it does not link for the question, DATA_UNMET), which no other reading of the
# question, and no other path's SQL, changes; a failure of how a path expressed the
# question (a shape, a compile, an empty answer, a doubt) goes on to the next path.
DATA = "data"
# A question using a concept a person defined that the QuerySpec did not answer (_held).
DEFINITION_HELD = "definition_held"
# The QuerySpec's own refusal for want of something, over a catalog narrower than a later
# path reads (_narrow): a claim of what it was shown, not of what the knowledge holds, so
# it goes on. Over the whole catalog the same refusal stays final (not_answerable).
SPEC_NARROW = "spec.narrow_view"
# The QuerySpec's own refusal for want of something the code did not find absent from the
# catalog (catalog_lacks: nothing named, or something it holds): a claim, not a fact
# measured of the knowledge, so it goes on. Final only when every name it gave is absent.
SPEC_UNVERIFIED = "spec.absence_unverified"
# The QuerySpec not asked: it asked again a choice the person had answered in their own
# words (application question_runner). A later path, writing its own SQL with those words
# as told, reads the question instead (_cascade, `spec_aside`).
SPEC_ASIDE = "spec.choice_answered_in_words"
# A relationship of the spec (path.invalid, path.ambiguous) it could not write, with no
# route offered to ask (join_choice.offer: none to choose between, or not one reference):
# a failure of the spec's form, so it goes on (2026-12-05 ruling; BIRD-Interact full1 and
# s2i: a list of fans with their idols, sites with their risk category, ended "the
# relationship specified is not valid"). A route that can be asked is still asked first.
ROUTE_UNWRITTEN = "spec.route_unwritten"
_FINAL = {
    "not_answerable",
    "records.source_required",
    "plan_refused",
    DEFINITION_HELD,
    "cost.cap",
    "cost.estimate",
    "source.unreachable",
    DATA,
}
# A later path not started because the question's time was spent (answer's start_by).
OUT_OF_TIME = "question.out_of_time"


def _over_budget(result: Answer, spec: QuerySpec, sized: Estimate) -> tuple[Answer, Fallthrough]:
    """A question measured to scan past its budget before it runs (cost.estimate)."""
    size = f"{sized.refusing_bytes / 1024**3:.1f}GB"
    limit = f"{QUESTION_SCAN_BUDGET_BYTES / 1024**3:.0f}GB"
    days = fits(sized, QUESTION_SCAN_BUDGET_BYTES)
    said = (
        note("cost.estimate_fits", size=size, limit=limit, n=days)
        if days is not None
        else note("cost.estimate", size=size, limit=limit)
    )
    refused = result.model_copy(
        update={"status": "not_answerable", "message": said.text, "notes": [*result.notes, said]}
    )
    return refused, _fell("cost.estimate", said.text, sql=result.sql)


def _capped(result: Answer, spec: QuerySpec, error: ScanStopped) -> tuple[Answer, Fallthrough]:
    """A question the workgroup's scan cap stopped: the period it read, the bytes spent,
    and that a narrower period is the way (cost.cap; final, no later path)."""
    spent = f"{error.scanned_bytes / 1024**3:.1f}GB"
    period = spec.period
    said = (
        note("cost.cap", spent=spent, start=str(period.start), end=str(period.end))
        if period is not None
        else note("cost.cap_whole", spent=spent)
    )
    message = said.text
    stopped = result.model_copy(
        update={"status": "not_answerable", "message": message, "notes": [*result.notes, said]}
    )
    return stopped, _fell("cost.cap", message, sql=result.sql)


def _unreachable(result: Answer, error: SourceUnreachable) -> tuple[Answer, Fallthrough]:
    """A question whose query could not reach its source (its role, its catalog): said in
    the error's own words, coded, and final (source.unreachable). Raised past the path, it
    would be a crash, said as the path's own mistake (an AssumeRole denied)."""
    said = note("source.unreachable", reason=str(error))
    failed = result.model_copy(
        update={"status": "failed", "message": said.text, "notes": [*result.notes, said]}
    )
    return failed, _fell("source.unreachable", said.text, sql=result.sql)


def _held(
    first: Answer, fell: Fallthrough | None, snapshot: KnowledgeSnapshot, question: str
) -> tuple[Answer, Fallthrough | None]:
    """A plan-only construct (plan_only.py) goes to no later path, whatever stopped the
    plan's answer: refused, failed to run, empty, or doubted. A later path would read it
    the way ruled wrong. An answer it gave stands, said why; none is not answerable. A
    relationship named that is the only one between its tables is none (PlanOnly.apart): it
    is the join a later path takes too, whatever stopped the answer (2026-12-26: three turns
    of businesses unseen before ended with no answer, each naming the one join of two tables,
    two of them run and doubted, one read again into no spec at all).

    So does a question using a concept a person defined (query/defined_concepts.py): only
    the QuerySpec counts it as defined; Ontop's SQL and the model's read no definition and
    would count something else, unsaid. Its refusal says which concepts and why."""
    if fell is None or not goes_on(fell):
        return first, fell
    # A relationship chosen among several is the plan's to read, but where the plan gave the
    # question no reading of its rows, it is the later paths' too: a spec it never read (its
    # shape is one no spec says, or what was read again is no spec at all: "intent"), one the
    # compiler refused to build (across.unreachable: no join reaches a table, BIRD-Interact
    # s2d, a two-hop join the SQL writer had answered by), one sent back before it compiled
    # (SENT_BACK), and one an output no column shows kept from answering, whether it was run
    # first or not (_missing_outputs): the plan read the question and can only not show it so
    # (BIRD-Interact m1: seven of thirty turns left unanswered had a constant, a route written
    # as one text or a total row asked for beside a relationship the model wrote unasked). One
    # the plan built, ran and did not answer otherwise keeps the relationship it chose the
    # plan's (a repaired relationship opens no later engine). Held, it says by which construct,
    # its code and reason the failure's (a cause kept, never none).
    unread = fell.kind in (ASKED_UNSHOWN, "shape", "intent", "compile", SENT_BACK)
    read = first.spec
    if read is not None and (fell.kind == ROUTE_UNWRITTEN or (unread and _routes_its_own(first))):
        # Its relationships are the model's, one of them none it could write: no choice of
        # a person's or of the plan's a later path would read otherwise (2026-12-05 ruling).
        # So are the roles a spec the plan never read wrote unasked: the later paths read
        # the words it read them from (BIRD-Interact s2, 2026-12-06: 46 refusals over eight
        # runs ended so, 13 of their 22 turns answered right by the model's SQL in another).
        read = _routes_unchosen(read)
    picked = not _routes_its_own(first)
    if read is not None and (construct := plan_only(read, snapshot, picked=picked)):
        held = fell.model_copy(update={"kind": "plan_refused", "held_by": construct})
        if first.status == "answered":
            return first, held
        # Refused with its own words, or said refused when it had none (a run that came
        # back empty or doubted says nothing of its own).
        said = _refusal_said("not_answerable", first.message)
        return first.model_copy(update={"status": "not_answerable", "message": said}), held
    from core.query.defined_concepts import named

    terms = named(snapshot, first.spec, question)
    if not terms:
        return first, fell
    held = fell.model_copy(update={"kind": DEFINITION_HELD})
    if first.status == "answered":
        return first, held
    params = {"terms": ", ".join(terms), "reason": fell.reason}
    return first.model_copy(
        update={
            "status": "not_answerable",
            "message": KO["defined.paths"].format(**params),
            "refusal": _refusal("defined.paths", params),
        }
    ), held


def _routes_its_own(first: Answer) -> bool:
    """Whether the relationships of the spec that gave `first` are the model's own, written
    unasked: not the route a person picked from those offered, whose spec is resumed as it
    was (join_selection.selected_spec, ReplayEngine), a choice no later path is told."""
    return first.spec_engine != ReplayEngine.name


def _routes_unchosen(spec: QuerySpec) -> QuerySpec:
    """`spec` with no relationship path named on any of its references (every `via`
    empty): what is left of it once its routes are the later paths' to take."""

    def cleared(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: [] if k == "via" else cleared(v) for k, v in value.items()}
        if isinstance(value, list):
            return [cleared(v) for v in value]
        return value

    return QuerySpec.model_validate(cleared(spec.model_dump(mode="json")))


def goes_on(fell: Fallthrough) -> bool:
    """Whether a question the QuerySpec did not answer for this reason goes to a later path."""
    if fell.code in (SPEC_NARROW, SPEC_UNVERIFIED):
        return True
    return fell.kind not in _FINAL and (
        fell.kind == ROUTE_UNWRITTEN or fell.code not in {"path.ambiguous", "path.invalid"}
    )


def _narrow(snapshot: KnowledgeSnapshot, authored: Authored) -> bool:
    """Whether the catalog a spec was written over is narrower than a later path reads:
    cut to fit (trim.py), or linked to the question's tables (linking.py); or the knowledge
    holds a JSON text column, whose fields the spec reads only as a sample profiled them
    and its lists never (json_columns.py), where a later path reads the column itself."""
    return (
        bool(authored.trimmed)
        or authored.linked
        or any(c.json_fields for t in snapshot.tables for c in t.columns)
    )


_CONSTANT = (
    "{measure}의 값이 모든 그룹({groups}개)에서 {value}(으)로 같은데, 다른 수치는 그룹마다 "
    "다릅니다. 이 수치의 조건이나 창이 행을 가르지 못하는지(행의 날짜를 그 자신과 비교하는 등) "
    "확인하고 질문이 묻는 계산으로 다시 답하세요."
)
# Why a reading was sent back for a name no value of its column is (unheld_names).
_NAME_UNHELD = "name_unheld"
_NO_DATA = frozenset({"period.no_data", "period.no_data_before"})
_COVERS = frozenset({"period.covered_until", *_NO_DATA})
# What the spec writer is told of what it said is missing and the code found held
# (_missing_found): each name and where it is.
_MISSING_FOUND = (
    "lacks에 카탈로그에 없다고 적은 것 중 다음은 카탈로그나 이 대화에 있습니다:\n{found}\n"
    "그것을 읽어 질문에 다시 답하세요. 이 대화에서 정의된 것은 그 정의대로 계산합니다. "
    "카탈로그에도 이 대화에도 정말 없는 값만 lacks에 남기세요."
)


def _missing_found(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    fell: Fallthrough | None,
    answered: Sequence[Mapping[str, str]] | None,
) -> list[Found]:
    """What a refusal for want of data (_what_it_asks: kind not_answerable) names in
    `lacks` that the catalog, or a definition the person gave, holds (catalog_lacks.found);
    none for any other end."""
    if fell is None or fell.kind != "not_answerable" or spec.answerable or not spec.lacks:
        return []
    return found_held(snapshot, spec.lacks, answered or ())


def _missing_repair(held: Sequence[Found]) -> str:
    return _MISSING_FOUND.format(found="\n".join(f"- {f.name}: {'; '.join(f.where)}" for f in held))


_RELATIVE_DAYS = (
    "질문이 연도와 함께 날짜로 말하지 않은 기간의 날짜를 period에 적었습니다. period에는 질문이 "
    "연도와 함께 말한 날짜만 적고, 그 말을 quote에 질문 그대로 적으세요. 상대로 말한 기간(어제, "
    "지난주, 최근 N일·N주·N개월, 올해)이나 연도 없는 날짜(7월, 7월 3일)는 날짜를 쓰지 말고 "
    "period_relative에 그 종류만 적으세요(period는 null)."
)
# Told beside it where they are an inner query's, which has no field for the kind.
_DAYS_INNER = (
    " 이 날짜는 안쪽 질의의 것(over.period)입니다. 종류는 바깥의 period_relative에 적으면 안쪽 "
    "질의의 행도 그 기간으로 셉니다. over를 다시 적는다면 그 period는 null로 두세요."
)
# Told beside it where the days are the last answer's: right, but the words for them were lost.
_DAYS_KEPT = (
    " 직전 답의 기간을 그대로 두라는 말이라면 period의 날짜는 그대로 두고, quote에 이 질문이 그 "
    "기간을 가리킨 말을 질문 그대로 적으세요."
)
_UNLIKE = (
    "결과에 맞는 행이 없는데, 조건 값의 모양이 그 컬럼에 저장된 값과 다릅니다: {said}. 카탈로그의 "
    "값 표기(예: 날짜·시각의 형식)대로 다시 적거나, 날짜라면 period로 적어 다시 답하세요."
)
_EMPTY = (
    "행은 나왔지만 수치가 모두 비었습니다. 조건끼리 어긋나지 않았는지, 카탈로그에서 보지 못한 "
    "id나 값을 추측해 걸지 않았는지 확인하고 다시 답하세요."
)


_UNLINKED = (
    "수치를 읽는 테이블과 나누는 기준(dimensions)의 테이블이 다르고, 데이터에서 이 범위의 두 "
    "테이블 행이 하나도 이어지지 않는다고 측정됐습니다. 같은 뜻의 수치가 나누는 기준의 "
    "테이블에 있으면 그것을 쓰고, 아니면 수치의 테이블에 있는 컬럼으로 나눠 다시 답하세요."
)


def _breakdown_apart(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> bool:
    """Whether the spec breaks its figures down only by columns of tables none of its
    figures is read on (a figure of one table, a breakdown of another)."""
    if not spec.dimensions or not spec.measures:
        return False
    metrics = {m.id: m.table for m in snapshot.metrics}
    figures = {metrics.get(m.metric or "", m.table or "") for m in spec.measures} - {""}
    return bool(figures) and not figures & {d.table for d in spec.dimensions}


# What the spec's refusal says when its reason has nothing for a reader (shown_reason),
# in Korean: said in the reader's language (asked_words, refused_{kind}).
REFUSED_BY_SPEC = {
    kind: asked_sentence(f"refused_{kind}", options="", language="ko")
    for kind in ("not_answerable", "shape")
}


def _fell(kind: str, reason: str, *, shape: str = "", sql: str = "", code: str = "") -> Fallthrough:
    return Fallthrough(
        engine="queryspec", kind=kind, reason=reason, shape=shape, sql=sql, code=code
    )


def _doubted(engine: str, verdict: Review, sql: str) -> Fallthrough:
    return Fallthrough(
        engine=engine,
        kind="doubted",
        reason=plain(verdict.problem),
        sql=sql,
        difference=verdict.kind or "",
        stated=verdict.stated,
        column=verdict.column,
    )


# A doubt that an answer shows another thing's ids than its heading says (whose_ids).
ID_OF_ANOTHER = "answer.id_of_another"
# And that it shows one calculation under two names (figure_twice).
FIGURE_TWICE = "answer.figure_twice"


def _of_another(engine: str, mixed: Mixed, sql: str) -> Fallthrough:
    """The doubt of an answer that shows another thing's ids under a word of the request
    (whose_ids), in the reader's words: another figure than asked where the two ids go by two
    words, else what its writer is asked of it."""
    log.info("answer.id_of_another path=%s apart=%s", engine, bool(mixed.apart))
    word, kind = mixed.shown.heading, "id_apart" if mixed.apart else "id_of_another"
    return Fallthrough(
        engine=engine,
        kind="doubted",
        code=ID_OF_ANOTHER,
        reason=asked_sentence(kind, options="", word=word, own=mixed.apart),
        sql=sql,
        difference="figure" if mixed.apart else "other",
        stated=word,
    )


def _one_twice(names: tuple[str, str], sql: str) -> Fallthrough:
    """The doubt of an answer that shows one calculation under two names (figure_twice), in the
    reader's words: another figure than one of them says."""
    log.info("answer.figure_twice")
    return Fallthrough(
        engine="queryspec",
        kind="doubted",
        code=FIGURE_TWICE,
        reason=asked_sentence("figure_twice", options="", word=names[0], own=names[1]),
        sql=sql,
        difference="figure",
        stated=names[1],
    )


def refused_by_doubt(doubt: Fallthrough | None, read: Read | None) -> Refusal | None:
    """An answer doubted in a difference no doubted answer was found right in (review.py's
    REFUSED_KINDS: a condition missing or extra, another figure) is refused with its
    doubt, not served. An extra condition that is a rule the answer applied is the
    project's own definition; one the gate cannot tell from such a rule (no column named,
    a hidden rule, SQL that says nothing of its rules) is served with its doubt."""
    if doubt is None or doubt.difference not in REFUSED_KINDS:
        return None
    if doubt.difference == "condition_extra" and not _not_a_rule(doubt.column, read):
        return None
    return _refusal(
        f"review.{doubt.difference}", {"stated": doubt.stated, "problem": _doubt_said(doubt)}
    )


def _doubt_said(doubt: Fallthrough) -> str:
    """The review's doubt as the reader reads it: its words, written in the reader's
    language (review, reader_payload); written in another (BIRD-Interact s2f: a Korean
    doubt ended an English answer), the question's own words it names, else the catalog's
    pointer to the query shown. A text whose script tells no language is kept."""
    from core.query.asked_words import READER

    reader = READER.get()
    if _written_in(doubt.reason) in (None, reader):
        return doubt.reason
    if doubt.stated.strip() and _written_in(doubt.stated) in (None, reader):
        return doubt.stated.strip()
    return asked_sentence("doubt_unsaid", options="", language=reader)


def _written_in(text: str) -> str | None:
    """The language most of a text's words are written in, by script (label_language): a
    value quoted in another script is one word of the sentence. None: none tells."""
    from collections import Counter

    from core.knowledge.semantics import label_language

    told = Counter(found for word in text.split() if (found := label_language(word)))
    return told.most_common(1)[0][0] if told else None


def _not_a_rule(column: str, read: Read | None) -> bool:
    """Whether a condition on `column` (database.table.column, or its tail) is surely none
    of the rules the answer applied, by every name their tables are written by: the review
    writes the SQL's, a rule is kept with the table's id."""
    if not column or read is None or read.rules is None:
        return False
    if any(rule.how == "hidden" for rule in read.rules):
        return False
    return not any(same_column(column, named) for named in read.rule_columns())


def unresolved_empty_answer(answer: Answer) -> Answer:
    """An empty result whose own SQL is still doubted is not confirmed absence.

    This read-only projection also protects stored answers written before this gate.
    Earlier engines or different SQL are diagnostics, not doubts about this result.
    Keep the SQL, evidence and other diagnostics; never choose or rerun another path.
    """
    if (
        answer.status != "answered"
        or answer.rows
        or not answer.sql.strip()
        or not answer.engine
        or answer.refusal is not None
    ):
        return answer
    doubt = next(
        (
            failed
            for failed in reversed(answer.fallthrough)
            if failed.kind == "doubted"
            and failed.engine == answer.engine
            and failed.sql == answer.sql
        ),
        None,
    )
    if doubt is None:
        return answer
    refusal = _refusal(UNRESOLVED_EMPTY, {"stated": doubt.stated, "problem": doubt.reason})
    return answer.model_copy(
        update={
            "status": "not_answerable",
            "message": KO[refusal.code].format(**refusal.params),
            "refusal": refusal,
            "total_rows": None,
        }
    )


def _gated(answer: Answer, doubt: Fallthrough | None) -> Answer:
    """`answer` served, or, doubted in a difference refused_by_doubt refuses, not answerable
    with the doubt's words: its SQL kept, its rows not shown."""
    refusal = refused_by_doubt(doubt, answer.read) if answer.status == "answered" else None
    if refusal is None:
        return unresolved_empty_answer(answer)
    return answer.model_copy(
        update={
            "status": "not_answerable",
            "message": KO[refusal.code].format(**refusal.params),
            "refusal": refusal,
            "columns": [],
            "column_types": [],
            "rows": [],
        }
    )


def constant_figure(rows: list[list[str | None]], spec: QuerySpec) -> tuple[str, str] | None:
    """(the label, the value) of a figure of rows of its own (a window, conditions, rows
    elsewhere) that is 0 in every one of five or more groups while another figure of the
    answer varies; None otherwise. Its own selection is what can tell no rows apart; a
    figure 1 in each of fine groups, or a single figure all 0 (nothing happened), is an
    answer, left alone. One empty in every group is told of as that (blank_figures)."""
    width = len(spec.measures)
    if width < 2 or len(rows) < 5:
        return None
    columns = [{row[-width + i] for row in rows} for i in range(width)]
    if not any(len(c) > 1 for c in columns):
        return None
    for i, values in enumerate(columns):
        m = spec.measures[i]
        own = m.derive is None and bool(m.window or m.filters or m.rows_in)
        nothing = values <= {"0", "0.0"}
        if own and len(values) == 1 and nothing:
            return m.label, str(next(iter(values)))
    return None


def _picked_none(
    compiled: _Ready,
    ran: QueryResult,
    measures: int,
    run_sql: Callable[..., QueryResult],
    snapshot: KnowledgeSnapshot | None = None,
) -> str | None:
    """Why no date could be picked, when the answer's rows say nothing of some figure (no
    rows, or it is empty or 0 in all of them) and a date it picks among another table's
    rows has no row to be picked from (compiled.points); None otherwise. A check that
    fails to run is no reason.

    A check reads the rows the answer's own pick read (the same table, conditions and
    rules, fewer columns): it scans no more than the answer did, and is stopped past it."""
    if not compiled.points or not _says_nothing(ran.rows, measures):
        return None
    limit = {"max_scanned_bytes": ran.scanned_bytes} if ran.scanned_bytes else {}
    for point in compiled.points:
        checked = [point.checked_sql] if point.checked_sql else []
        try:
            from core.query.row_policy import certified_sql

            sql = (
                certified_sql(snapshot, point.sql, point.table)
                if snapshot is not None
                else point.sql
            )
            found = run_sql(point.table, sql, *checked, **limit)
        except QueryFailed:
            log.warning("point check failed: %s", point.table)
            continue
        log.info(
            "point check %s scanned %d bytes (answer %d)",
            point.table,
            found.scanned_bytes,
            ran.scanned_bytes,
        )
        if not found.rows or found.rows[0][0] in (None, "0"):
            return point.said.text
    return None


def _answer(question: str, snapshot: KnowledgeSnapshot, **options: Any) -> Answer:
    """The cascade's answer (_cascade, its options), held to the one gate every path's
    answer passes: an answer read from one table of a family (one per game) that the
    question did not pick, and that is not the family's default, is asked back instead,
    whichever path gave it, the path's answer kept as a fall-through; one read from the
    default says so. The QuerySpec path decided it before compiling (family_choice): for
    its answers this is the backstop. A figure with another definition says which
    (definition_notes), whichever path counted it. A question back of a word nothing
    defines, whichever path asked it, first offers the document's definition the word may
    be in other words, to confirm (_meant).

    A question in another of the knowledge's languages reads each item's form in it beside
    its base words (forms.asked_in: its label and synonyms as more synonyms), so a
    question in Korean, English or Japanese meets the same metric, column and term; one
    in the base language reads the knowledge as it is."""
    snapshot = asked_in(snapshot, question)
    # early_missing's check, on the snapshot already read in the question's language.
    if missing := grounding_check(snapshot, question):
        return Answer(
            question=question,
            knowledge_version=snapshot.version,
            status="needs_clarification" if missing.clarify else "not_answerable",
            message=missing.message,
            clarification=(
                Clarification(term=missing.term, question=missing.message)
                if missing.clarify
                else None
            ),
            refusal=_refusal(missing.code, {"term": missing.term}),
        )
    if (asked := early_choice(snapshot, question, options.get("chosen") or ())) is not None:
        said = grounded_options(asked, snapshot)
        return Answer(
            question=question,
            knowledge_version=snapshot.version,
            status="needs_clarification",
            clarification=said,
            message=said.question,
        )
    agree = options.pop("agree", True)
    given = _cascade(question, snapshot, **options)
    if agree and (agreed := _options_agree(question, snapshot, given, options)) is not None:
        return agreed
    if given.status == "needs_clarification":
        return _meant(question, snapshot, given, options)
    if given.status != "answered" or not given.sql:
        return given
    if given.read is not None:
        tables = {t.id for t in given.read.tables}
    else:
        try:
            tables = read_only_tables(given.sql)
        except NotReadOnly:
            tables = set()
    used = given.spec.used_terms if given.spec else []
    if missing := grounding_check(snapshot, question, tables, tuple(used)):
        return given.model_copy(
            update={
                "status": "not_answerable",
                "message": missing.message,
                "refusal": _refusal(missing.code, {"term": missing.term}),
                "sql": "",
                "sql_pretty": "",
                "source": "",
                "columns": [],
                "column_types": [],
                "rows": [],
                "read": None,
                "notes": [],
                "evidence": [],
            }
        )
    chosen = tuple(options.get("chosen") or ())
    # Decided as family_choice decided it: the spec's values (its path's), the defaults
    # the question keeps, a value one member alone holds (measured again if need be).
    own_spec = given.spec if given.engine == "queryspec" else None
    probe = probing(snapshot, options.get("run_sql"))
    asked, said = family_gate(snapshot, question, tables, used, chosen, spec=own_spec, probe=probe)
    if asked is not None:
        asked = grounded_options(asked, snapshot)
        unpicked = Fallthrough(
            engine=given.engine,
            kind="family.unpicked",
            reason=f"질문이 고르지 않은 {asked.term}을(를) 읽었습니다.",
            sql=given.sql,
        )
        if (refused := _shape_refused(given, unpicked, asked, tables)) is not None:
            return refused
        return given.model_copy(
            update={
                "status": "needs_clarification",
                "clarification": asked,
                "message": asked.question,
                "sql": "",
                "sql_pretty": "",
                "source": "",
                "columns": [],
                "column_types": [],
                "rows": [],
                "notes": [],
                "read": None,
                "fallthrough": [*given.fallthrough, unpicked],
            }
        )
    if asked is None and (said is None or said.code != "table.partition_part"):
        # One service's table of several the question did not pick, whichever path read it
        # (service_choice.service_gate); an agent's own pick of one is said.
        asked, assumed = service_gate(
            snapshot,
            question,
            tables,
            used,
            chosen,
            person_words(),
            _columns_read(snapshot, given, tables),
        )
        if asked is not None and _value_picked(snapshot, own_spec, question, asked, probe, tables):
            # The service read is the one alone holding the value the spec compares (as
            # _service_asks picked it): decided, not asked again.
            asked = None
        if asked is not None:
            asked = grounded_options(asked, snapshot, SERVICE_OPTIONS)
            unpicked = Fallthrough(
                engine=given.engine,
                kind="service.unpicked",
                reason=f"질문이 고르지 않은 서비스의 {asked.term}을(를) 읽었습니다.",
                sql=given.sql,
            )
            return given.model_copy(
                update={
                    "status": "needs_clarification",
                    "clarification": asked,
                    "message": asked.question,
                    "sql": "",
                    "sql_pretty": "",
                    "source": "",
                    "columns": [],
                    "column_types": [],
                    "rows": [],
                    "notes": [],
                    "read": None,
                    "fallthrough": [*given.fallthrough, unpicked],
                }
            )
    else:
        assumed = None
    if said is not None and said.code == "table.partition_part":
        # One part of a population a person confirmed is in parts, for a question naming
        # none: not the figure asked (alike_tables.family_gate), kept as a fall-through.
        part = Fallthrough(
            engine=given.engine, kind="family.partial", reason=said.text, sql=given.sql
        )
        return given.model_copy(
            update={
                "status": "not_answerable",
                "message": said.text,
                "sql": "",
                "sql_pretty": "",
                "source": "",
                "columns": [],
                "column_types": [],
                "rows": [],
                "notes": [],
                "read": None,
                "fallthrough": [*given.fallthrough, part],
            }
        )
    picked_words = frozenset(t.term for t in snapshot.terms if t.source.startswith("conversation:"))
    prefixed, prefix_asks = prefix_reading(question, given.sql, given.rows, picked_words)
    if prefix_asks is not None:
        return _asked_after(given, prefix_asks)
    # A value a scale it reads gives no number, held by rows it read (query/value_gaps.py).
    number_asked, uncounted = unnumbered(
        snapshot, given.ran, options.get("run_sql"), given.scanned_bytes
    )
    if number_asked is not None:
        unread = Fallthrough(
            engine=given.engine,
            kind="value.unnumbered",
            reason=f"{number_asked.term}에 정해진 수가 없어 그 행들이 계산에서 빠졌습니다.",
            sql=given.sql,
        )
        asked_first = given.model_copy(update={"fallthrough": [*given.fallthrough, unread]})
        return _asked_after(asked_first, number_asked)
    # Rows from before the day a definition is counted from (query/in_force.py).
    days_asked, earlier = rows_before(
        snapshot,
        own_spec,
        given.ran,
        options.get("run_sql"),
        given.scanned_bytes,
        options.get("today"),
    )
    if days_asked is not None:
        unsaid = Fallthrough(
            engine=given.engine,
            kind="definition.before_day",
            reason=f"{days_asked.term}인 행을 어떻게 세는지 문서에 적혀 있지 않습니다.",
            sql=given.sql,
        )
        asked_first = given.model_copy(update={"fallthrough": [*given.fallthrough, unsaid]})
        return _asked_after(asked_first, days_asked)
    # A key another path grouped by, shown with its entity's name as the plan shows it
    # (query/key_names.py).
    given = named_keys(snapshot, given, options.get("run_sql"))
    # The figure's other definition, when it has one (query/definition_notes.py).
    defined = definition_notes(
        snapshot,
        spec=given.spec,
        sql=given.sql,
        read=given.read,
        by_spec=given.engine == "queryspec",
    )
    notes = chosen_notes(snapshot, given.notes, tables, chosen)
    # A path that wrote its own SQL is not rewritten: whether it held the column to a
    # person's default filter is said (query/default_filter.py).
    scoped = (
        []
        if given.engine == "queryspec"
        else [
            *unapplied_notes(snapshot, question, tables, given.sql, used),
            *([note(withheld_defaults.APPLIED)] if given._ran else []),
        ]
    )
    # A document's definition the question was read with: whose, source-based.
    by_spec = given.spec if given.engine == "queryspec" else None
    documented = used_definition_notes(snapshot, question, by_spec) if given.sql else []
    # Of the rules its document says of the word, those a person given its sentence alone was told
    # of and nothing in the SQL is what they say (query/rules_beside.py).
    documented += unfound_notes(snapshot, by_spec, given.sql) if given.sql else []
    notes, documented = own_limits.said_once(notes, documented)
    # Its calculation, counted on the rows the question says beside it.
    if given.engine == "queryspec":
        documented += answer_notes(snapshot, given.spec, given.columns, given.rows)
    # A compiled plan already warns for each row-producing join. Its read also
    # lists key comparisons inside EXISTS, where repeated matches add no rows.
    repeated = [] if own_spec is not None else parent_repeat_notes(snapshot, given.read)
    added = [
        n
        for n in [
            *([said] if said else []),
            *([assumed] if assumed else []),
            *defined,
            *scoped,
            *documented,
            *repeated,
            *prefixed,
            *uncounted,
            *earlier,
        ]
        if n not in notes
    ]
    if added or notes != given.notes:
        return given.model_copy(update={"notes": [*notes, *added]})
    return given


def _meant(
    question: str, snapshot: KnowledgeSnapshot, given: Answer, options: dict[str, Any]
) -> Answer:
    """A question back, whichever path asked it, with the document's definition its word
    may be (said in other words) offered to confirm first (meant_definitions); as it was
    where none is, while the readings of a question back are compared (_COMPARING: those
    runs make no model call), and once the question's time to start a model call is spent
    (`start_by`, as a later path's)."""
    asking = given.clarification
    if asking is None or _COMPARING.get():
        return given
    start_by = options.get("start_by")
    if start_by is not None and time.monotonic() > start_by:
        return given
    meant, tokens = meant_asked(
        snapshot,
        question,
        asking,
        client=options.get("client"),
        model_id=str(options.get("model_id") or ""),
        answered=options.get("answered"),
    )
    update: dict[str, Any] = {"tokens": _added(given.tokens, tokens)} if tokens else {}
    if meant is not asking:
        update |= {"clarification": meant, "message": meant.question}
    return given.model_copy(update=update) if update else given


def parent_repeat_notes(snapshot: KnowledgeSnapshot, read: Read | None) -> list[Note]:
    """join.parent_repeats for each near-unique join (JoinKnowledge.parent_repeats) the
    answer's SQL matched rows on, every pair of it: whatever path wrote the SQL (the plan
    says it from its join node; SQL a model wrote, or Ontop's, by what it read)."""
    if read is None:
        return []
    matched = {frozenset((j.child.lower(), j.parent.lower())) for j in read.joins}
    found = []
    for join in snapshot.joins:
        if not join.parent_repeats:
            continue
        pairs = {
            frozenset(
                (f"{join.child_table}.{child}".lower(), f"{join.parent_table}.{parent}".lower())
            )
            for child, parent in join.pairs
        }
        if pairs and pairs <= matched:
            parent = snapshot.table(join.parent_table)
            found.append(
                note(
                    "join.parent_repeats",
                    table=parent.label or parent.name,
                    keys=join.parent_repeats,
                )
            )
    return found


def _columns_read(
    snapshot: KnowledgeSnapshot, given: Answer, tables: set[str]
) -> dict[str, set[str]]:
    """Table -> the columns an answer reads of it, as the service gate needs them (the same
    a spec decided by, service_choice.spec_columns): its spec's on the QuerySpec path, and
    every column its SQL names that one table read alone has."""
    found: dict[str, set[str]] = {}
    if given.engine == "queryspec" and given.spec is not None:
        for table, columns in spec_columns(snapshot, given.spec).items():
            found.setdefault(table, set()).update(columns)
    try:
        parsed = sqlglot.parse_one(given.sql, dialect="trino")
    except UNREAD:
        return found
    held = {
        t: {c.name.lower(): c.name for c in snapshot.table(t).columns}
        for t in tables
        if any(k.id == t for k in snapshot.tables)
    }
    for column in parsed.find_all(sqlglot.exp.Column):
        owners = [t for t, names in held.items() if column.name.lower() in names]
        if len(owners) == 1:
            found.setdefault(owners[0], set()).add(held[owners[0]][column.name.lower()])
    return found


# The options of a model's own question back measured against each other, at most.
AGREE_OPTIONS = 3
# Set while one reading of a question back is run (_options_agree): that run reads the
# metric the reading names, and asks no namesake choice of it again.
_COMPARING: ContextVar[bool] = ContextVar("comparing_readings", default=False)


def _edited(snapshot: KnowledgeSnapshot, spec: QuerySpec, option: Option) -> QuerySpec | None:
    """The spec read as the option says, by an edit of it alone (no model), every one of
    its own conditions and members kept: another metric (one valid metric id its meaning
    names), another member or twin of a table it reads (a table alone it refers to), and
    each term bound (a column of a table it reads, held to the values it refers to), all
    the option says together. None: no edit says it, or not all of it."""
    if not spec.measures:
        return None
    edited = spec.model_copy(update={"answerable": True, "clarify": None})
    valid = {m.id: m for m in snapshot.metrics if m.status == "valid"}
    # Ids said as whole ids: one is no other's that it begins (a.rate in a.rate_at_15).
    # "… ÷ id": the metric the option's figure divides by (metric_choice._threshold_asked).
    meaning, _, over = (option.meaning or "").partition(" ÷ ")
    over = over.strip()
    if over and over not in valid:
        return None
    named = [i for i in valid if re.search(rf"(?<![\w.]){re.escape(i)}(?![\w.])", meaning)]
    changed = False
    if len(named) == 1:
        if len(edited.measures) != 1 or not edited.measures[0].metric:
            return None
        [m] = edited.measures
        metric = valid[named[0]]
        edited = edited.model_copy(
            update={
                "measures": [
                    m.model_copy(
                        update={"metric": metric.id, **({"divide_by": over} if over else {})}
                    )
                ]
            }
        )
        changed = True
    elif len(named) > 1 and len(named) == len(edited.measures):
        # An option naming one metric a measure (each side of one measure at one reading:
        # metric_choice._both_sides), in the order it says them.
        if not all(m.metric for m in edited.measures):
            return None
        ordered = sorted(named, key=lambda i: meaning.index(i))
        edited = edited.model_copy(
            update={
                "measures": [
                    m.model_copy(update={"metric": i})
                    for m, i in zip(edited.measures, ordered, strict=True)
                ]
            }
        )
        changed = True
    refs = [r for r in option.refers if r.table]
    if named:
        # A ref naming the metric's own column with no value is the metric, said again.
        refs = [r for r in refs if r.values or not r.column]
    from core.query.alike_tables import _read, _retarget

    members = [r for r in refs if not r.column]
    bound = [r for r in refs if r.column]
    if len(members) > 1:
        return None
    for ref in members:
        read = _read(snapshot, edited, scope_refs=True)
        if ref.table not in read:
            families = [{t.id for t in f} for f in table_families(snapshot.tables)]
            old = next((t for t in read if any({t, ref.table} <= f for f in families)), None)
            moved = _retarget(snapshot, edited, old, ref.table) if old else None
            if moved is None:
                return None
            edited = moved
        changed = True
    read = _read(snapshot, edited, scope_refs=True)
    if any(not r.values or r.table not in read for r in bound):
        return None
    bound = _scope_refs(valid, edited, bound, valid.get(named[0]) if len(named) == 1 else None)
    if bound is None:
        return None
    if bound:
        edited = edited.model_copy(
            update={
                "filters": [
                    *edited.filters,
                    *(
                        Condition(
                            table=r.table or "", column=r.column or "", op="in", value=r.values
                        )
                        for r in bound
                    ),
                ]
            }
        )
        changed = True
    if changed and _lost_conditions(snapshot, spec, edited):
        return None
    return edited if changed else None


def _metric_conditions(
    valid: dict[str, MetricKnowledge], metric: MetricKnowledge
) -> list[tuple[str, str, str, frozenset[str]]]:
    """A metric's own conditions, its numerator's and, a ratio, its denominator's: each
    (table, column, op, values)."""
    found = []
    for m in [metric, valid.get(metric.divide_by or "")]:
        if m is None:
            continue
        for f in m.filters:
            values = f.value if isinstance(f.value, list) else [f.value]
            found.append((m.table, f.column, f.op, frozenset(values)))
    return found


def _scope_refs(
    valid: dict[str, MetricKnowledge],
    edited: QuerySpec,
    bound: list[TermRef],
    named: MetricKnowledge | None,
) -> list[TermRef] | None:
    """The option's column refs that keep the spec's rows (its WHERE), apart from those describing a
    metric's own conditions (an option names a metric and refers to its numerator's condition; held
    as the spec's, that keeps the denominator's rows to it too, and ratios over different rows read
    alike). A ref saying the named metric's own condition is the metric, said again: no condition of
    the spec. None when a ref would keep the rows by a column a ratio the spec reads conditions its
    numerator or denominator by: the ratio would be another figure, so the reading is not compared
    (asked back)."""
    own = {
        (table, column, values)
        for table, column, op, values in (_metric_conditions(valid, named) if named else [])
        if op in ("=", "in")
    }
    ratios = {
        (table, column)
        for m in edited.measures
        if (metric := valid.get(m.metric or "")) is not None and metric.divide_by
        for table, column, _, _ in _metric_conditions(valid, metric)
    }
    kept = []
    for ref in bound:
        key = (ref.table or "", ref.column or "")
        if (*key, frozenset(ref.values)) in own:
            continue
        if key in ratios:
            return None
        kept.append(ref)
    return kept


def _lost_conditions(snapshot: KnowledgeSnapshot, before: QuerySpec, after: QuerySpec) -> bool:
    """Whether a reading edited (_edited) counts a figure without a condition the spec had
    on a table the reading still reads (kept_conditions.unkept), each measure against the
    one it was edited from. A condition on a table the reading moved to its member or twin
    is that edit's own (alike_tables._retarget)."""
    from core.query.alike_tables import _read
    from core.query.kept_conditions import unkept

    if len(before.measures) != len(after.measures):
        return True
    read = set(_read(snapshot, after, scope_refs=True))

    def on_read(c: Condition | ConditionTree) -> bool:
        return any(t in read for t, _ in condition_columns(c))

    def lost(items: list[Condition | ConditionTree], a: Measure) -> bool:
        # A tree is kept only as written (among the measure's or the spec's own); a
        # condition as unkept reads one.
        held = [*a.filters, *after.filters]
        conditions = [c for c in items if isinstance(c, Condition)]
        trees = [c for c in items if not isinstance(c, Condition)]
        return bool(unkept(snapshot, conditions, after, a)) or any(t not in held for t in trees)

    shared = [f for f in before.filters if on_read(f)]
    return any(
        lost([*(f for f in b.filters if on_read(f)), *shared], a)
        for b, a in zip(before.measures, after.measures, strict=True)
    )


def _readings(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, options: Sequence[Option]
) -> list[QuerySpec | None]:
    """The spec read as each option says (_edited), each in the place of the others: the reading
    its writer took is a condition of the spec already, and gives way to the one read
    (kept_conditions.without_readings). None for one no edit says; for all of them where what the
    spec holds of the word cannot be told from the rest of it."""
    from core.query.kept_conditions import without_readings

    edits = [_edited(snapshot, spec, o) for o in options]
    # What an option keeps the rows by is written after the spec's own conditions (_edited).
    own = len(spec.filters)
    held = [c for e in edits if e for c in e.filters[own:] if isinstance(c, Condition)]
    apart = without_readings(snapshot, spec, held)
    if apart is None:
        return [None for _ in options]
    return edits if apart == spec else [_edited(snapshot, apart, o) for o in options]


def _options_agree(
    question: str, snapshot: KnowledgeSnapshot, given: Answer, options: dict[str, Any]
) -> Answer | None:
    """For a question the spec asked back itself (its own clarify, a reading of a word),
    the answer when every option reads the same rows, the first said
    (clarify.options_agree). Each reading is the spec edited as it says (_readings),
    compiled and run on the QuerySpec path alone: no model call, no later path, each run
    within its own scan caps. A reading no edit says, or a spec with no figure to edit,
    is not compared: asked back. Nor is one that says itself that its fields hold less than
    was asked (left to a later path for its shape): what its readings agree on is a part of
    the answer, not the answer, and a later path's reading of the word could still differ by
    the rest. Logged: clarify.options_compared."""
    asked = given.clarification
    if (
        given.status != "needs_clarification"
        or asked is None
        or given.spec is None
        or given.spec.answerable
        or given.spec.clarify is None
        or given.spec.unsupported
        or given.spec.refused_for
        or not given.spec.measures
        or not 2 <= len(asked.options) <= AGREE_OPTIONS
    ):
        return None
    edits = _readings(snapshot, given.spec, asked.options)
    if None in edits:
        log.info(
            "clarify.options_compared options=%d edited=%d outcome=unedited elapsed_ms=0",
            len(asked.options), len(edits) - edits.count(None),
        )  # fmt: skip
        return None
    started = time.monotonic()
    found: list[Answer] = []
    outcome = "agree"
    for edit in edits:
        comparing = _COMPARING.set(True)
        try:
            got = answer(
                question, snapshot,
                **{**options, "engine": ReplayEngine(edit), "later": (), "check": False,
                   "agree": False},
            )  # fmt: skip
        finally:
            _COMPARING.reset(comparing)
        if got.status != "answered":
            outcome = "unanswered"
            break
        found.append(got)
    if outcome == "agree" and any(
        n.code.startswith("answer.truncated") for f in found for n in f.notes
    ):
        # Rows cut to what is shown are no whole result: never judged the same.
        outcome = "truncated"
    if outcome == "agree":
        rows = [sorted(map(tuple, f.rows)) for f in found]
        if any(len(f.columns) != len(found[0].columns) for f in found) or any(
            r != rows[0] for r in rows
        ):
            outcome = "differ"
    log.info(
        "clarify.options_compared options=%d edited=%d outcome=%s elapsed_ms=%d",
        len(asked.options), len(edits), outcome, int((time.monotonic() - started) * 1000),
    )  # fmt: skip
    if outcome != "agree":
        return None
    first = found[0]
    agreed = note(
        "clarify.options_agree",
        term=asked.term,
        options=", ".join(o.label for o in asked.options),
    )
    return first.model_copy(update={"notes": [*first.notes, agreed]})


def early_missing(snapshot: KnowledgeSnapshot, question: str) -> MissingEvidence | None:
    """What a word of the question needs that the knowledge alone says is missing, before
    any spec is written or table linked (no model call): a registered term whose source is
    not bound, or whose definition is still to choose (grounding.check without tables).
    `snapshot` read in the question's language (asked_in), as _answer reads it."""
    return grounding_check(asked_in(snapshot, question), question)


def early_choice(
    snapshot: KnowledgeSnapshot, question: str, chosen: Sequence[str] = ()
) -> Clarification | None:
    """The question to ask back that the knowledge alone decides, before any spec is
    written (no model call): a family named with none of its members (family_asked), a
    word naming metrics apart said with nothing telling them apart (metric_asked). The
    checks after the spec (_what_it_asks) stay, for what only a spec decides."""
    return family_asked(snapshot, question, chosen) or metric_asked(snapshot, question)


def _cascade(
    question: str,
    snapshot: KnowledgeSnapshot,
    *,
    later: Sequence[Path] = (),
    on_step: Callable[[str], None] | None = None,
    start_by: float | None = None,
    spec_aside: bool = False,
    lean: bool = False,
    **options: Any,
) -> Answer:
    """The paths' answer, each asked in its turn (_in_turn).

    A question that follows an answer one of the later paths wrote is most often an edit of it,
    and the QuerySpec hands it to the path that wrote it: 96 of 100 such questions measured
    (2026-12-29), the path waiting for a word that told it nothing (5 s at the median, 8 on
    average). So its later paths are begun beside the QuerySpec, and read after it as they are.
    What it answers or asks back itself is the answer, and they are told they are wanted no
    longer; what it read in the question that they were not begun with (a period, other paths)
    has them begun again."""
    asked = partial(
        _in_turn,
        question,
        snapshot,
        later=later,
        on_step=on_step,
        start_by=start_by,
        spec_aside=spec_aside,
        lean=lean,
        **options,
    )
    if spec_aside or not _wrote_the_last(later):
        return asked()
    with _Begun(
        later, question, snapshot, (), start_by, lean=lean, observer=on_step, early=True
    ) as early:
        found = asked(early=early)
        return found if early.taken else early.unread(found)


def _wrote_the_last(later: Sequence[Path]) -> bool:
    """Whether one of these paths wrote the answer shown before this question."""
    from core.query.previous_answer import previous_answer

    previous = previous_answer()
    return previous is not None and previous.engine in {path.engine for path in later}


def _in_turn(
    question: str,
    snapshot: KnowledgeSnapshot,
    *,
    client: Any,
    model_id: str,
    run_sql: Callable[[str, str], QueryResult],
    today: date,
    history: list[dict[str, str]] | None = None,
    answered: list[dict[str, str]] | None = None,
    later: Sequence[Path] = (),
    on_path: Callable[[str], None] | None = None,
    on_step: Callable[[str], None] | None = None,
    check: bool = False,
    engine: SpecEngine | None = None,
    start_by: float | None = None,
    split: bool = True,
    part: bool = False,
    chosen: Sequence[str] = (),
    fresh: Fresh | None = None,
    stopped: Stopped | None = None,
    spec_aside: bool = False,
    lean: bool = False,
    look_again: bool = False,
    early: _Begun | None = None,
) -> Answer:
    """`run_sql(base_table, sql)` runs where the base table's source lives. `answered`:
    what the user already said about this question's words when it asked back.

    The QuerySpec answers first, its spec written by `engine` (the model by default).
    When it cannot say the question, cannot compile or run it, or its figures come back
    empty, each of the `later` paths tries in turn (Ontop, then SQL the model writes),
    over the same knowledge and the same firewall; the answer says which path gave it and
    why the ones before did not. A question the knowledge does not hold goes no further
    (`goes_on`). `on_path` hears each path as it starts, `on_step` each step within it:
    the QuerySpec path's interpret, query, review (retry: reading the question again), a
    later path's review (the path itself reads and runs in one step). `check`: an answer
    is read once more against the question; a QuerySpec answer found to compute another
    thing is written again once with that doubt, and goes on like the others only if
    doubted again. So is the SQL path's, where its doubt would have it refused: its writer
    is told, once, and may keep its SQL. `start_by` (time.monotonic()): a later path not
    started by then is not started (question.out_of_time), nor one written again, so the
    question ends inside the worker's time with the reasons it has. A question asking independent
    computations is split (status split, `parts`), each asked on its own by the runner;
    `split` false (a part being answered) does not split it again. `fresh`: the
    knowledge with the newest data refreshed for its execution (_by_spec): every
    step after it reads that. `stopped`: whether the question's asker stopped it, asked
    before each path (a query its run_sql runs asks it too): Cancelled is raised.
    `spec_aside`: the QuerySpec is not asked (SPEC_ASIDE): the later paths read the
    question, and none answering, it ends as a choice not applied (choice_repeated).
    `lean`: a later path with no value of a form the QuerySpec read the question as asking
    for is not asked, and why is said (lean.askable). `look_again`: a question back the
    QuerySpec's writer asks is read once more by it before the person is asked (second_look).
    `early`: the later paths, begun before the QuerySpec was asked (_cascade).
    """
    step = on_step or (lambda _: None)
    check_stopped(stopped)
    if spec_aside:
        said = asked_sentence("choice_repeated", options="")
        first = Answer(
            question=question,
            status="not_answerable",
            message=said,
            knowledge_version=snapshot.version,
        )
        fell: Fallthrough | None = Fallthrough(
            engine="queryspec", kind=SPEC_ASIDE, code=SPEC_ASIDE, reason=said
        )
    else:
        if on_path:
            on_path("queryspec")
        with span("path", path="queryspec") as run:
            first, fell = _by_spec(
                question,
                snapshot,
                engine=engine or ModelSpecEngine(client, model_id),
                client=client,
                model_id=model_id,
                run_sql=run_sql,
                today=today,
                history=history,
                answered=answered,
                check=check,
                on_step=step,
                split=split,
                part=part,
                chosen=chosen,
                fresh=fresh,
                look_again=look_again,
            )
            run["outcome"] = first.status
    first, fell = _held(first, fell, snapshot, question)
    if first.status == "answered" and first.engine == "queryspec" and first.sql:
        # What its SQL left out of a definition in hand, said (told_parts): its columns
        # outputs by the labels they are shown by (its SQL names them d0, m0); a number told
        # that its spec holds nowhere, whatever numbers of the code's own its SQL writes.
        told_said = told_parts.said(
            snapshot,
            first.sql,
            mappings=False,
            shown=first.columns,
            spec=first.spec,
            lengths=told_lengths(first.notes),
            percentages="percent" in _read_as(snapshot, first).column_readings,
        )
        first = first.model_copy(update={"notes": [*first.notes, *told_said]})
    if fell is None or not goes_on(fell) or not later:
        mark("answer.chosen", path=first.engine, outcome=first.status, running=[])
        return _gated(first.model_copy(update={"fallthrough": [fell] if fell else []}), fell)
    population = None
    from core.query.record_source import lists_records

    # The record table a refusal names is held as an answer's is: the records the question
    # lists, the base the paths after it are checked against (record_source); one naming it
    # outside a record list goes on as a refusal naming none does.
    if (
        first.spec is not None
        and first.spec.records_from is not None
        and (first.spec.answerable or lists_records(first.spec))
    ):
        if not lists_records(first.spec):
            return _gated(first.model_copy(update={"fallthrough": [fell]}), fell)
        from core.query.record_source import (
            UNVERIFIED,
            PopulationUnverified,
            population_for,
            population_paths,
        )

        try:
            population = population_for(snapshot, first.spec)
        except PopulationUnverified as error:
            return first.model_copy(
                update={
                    "status": "not_answerable",
                    "message": error.public_message,
                    "refusal": _refusal(UNVERIFIED, {}),
                    "fallthrough": [fell],
                }
            )
        later = population_paths(later, snapshot.project_id, population.anchor, population.tables)
        if not later:
            return _gated(first.model_copy(update={"fallthrough": [fell]}), fell)
    passed = [fell]
    if lean and first.spec is not None:
        later, unasked = askable(later, first.spec.outputs)
        passed += unasked
    tokens = dict(first.tokens)
    elapsed = dict(first.elapsed_ms)
    # The paths asked, in turn: the later ones, then the last again where its writer can be
    # told the doubt its answer would be refused for (PathAnswer._again).
    asking = [*later]
    kept: tuple[Path, PathAnswer, list[Note]] | None = None
    kept_doubt: Fallthrough | None = None
    # The doubt of an answer reviewed as right that its writer alone can settle (_of_another).
    unsure: Fallthrough | None = None
    data_refusal: Refusal | None = None
    scope_refused = False
    # The first later answer whose SQL held the default and found nothing: the answer
    # when none after it finds rows, never "no path held the default" (the model's SQL
    # held the asker's customer and came back empty: that is the answer, not only that
    # no path answered within the default).
    held_empty: tuple[Path, PathAnswer, list[Note]] | None = None
    held_at = 0
    # Whether the spec's own answer is given should none after it answer: not where it found
    # nothing by a query its review doubts (unresolved_empty_answer).
    stands = unresolved_empty_answer(first.model_copy(update={"fallthrough": passed}))
    given_first = stands.status == "answered"
    # The SQL path's answer that found nothing by conditions its review could not confirm to
    # be the question's.
    unconfirmed: tuple[Path, PathAnswer, list[Note]] | None = None
    # What the later paths said they could not answer for want of (Undefined).
    undefined: list[Undefined] = []
    # What the words of the paths asked so far claim (said.py): an attempt's reason is
    # held by its own path's claims.
    tried: list[Said] = []

    def by(path: Path, got: PathAnswer, cut: list[Note]) -> Answer:
        """The answer a later path gave, with why each before it did not answer. Its
        reason is its own words held to its SQL (claims.held_to_sql), never the QuerySpec's
        that did not answer (never "60,000으로 나누면 됩니다" beside a SQL that divides by
        60,000)."""
        # What the words of the spec, this path and each attempt before it claim (said.py).
        said = [*first.said, *(first.spec.said if first.spec else []), *tried]
        notes = [held_note(Note.model_validate(n), said, got.sql) for n in got.notes]
        notes = [n for n in notes if n is not None]
        if got.unshown:
            # What the question asked to be shown and the result does not show as asked.
            notes.append(note(ASKED_UNSHOWN, outputs=", ".join(got.unshown)))
        # A figure left out for want of what no one gave: named, with what it needs.
        notes += left_out_said(got.outputs)
        own = next((n.text for n in notes if n.code == "text"), "")
        # The attempts before it, as shown: one whose words deny a step this SQL takes is
        # a neutral word on the attempt (its reason kept for the fall-through report).
        shown = [
            f.model_copy(update={"shown": neutral})
            if (neutral := attempt_shown(f.reason, said, got.sql)) is not None
            else f
            for f in passed
        ]
        spec = (
            first.spec.model_copy(
                update={"reason": held_spec_reason(first.spec.reason, said, got.sql)}
            )
            if first.spec is not None
            else None
        )
        answered = first.model_copy(
            update={
                "status": "answered",
                "engine": path.engine,
                "sql": got.sql,
                "sql_pretty": got.sql,
                "source": got.source,
                "columns": got.columns,
                "column_types": got.column_types,
                "column_schema": got.column_schema,
                "rows": got.rows,
                # What its SQL left out of a definition in hand, said (told_parts).
                "notes": [*notes, *told_parts.said(seen, got.sql, got.told), *cut],
                "reason_shown": own,
                "message": "",
                "refusal": None,
                "clarification": None,
                "fallthrough": shown,
                "spec": spec,
                # The spec that failed is no reading of what this SQL computed.
                "written": None,
                "tokens": tokens,
                "elapsed_ms": elapsed,
                "scanned_bytes": got.scanned_bytes,
                "read": got.read,
                "explored": got.explored,
                "said": said,
            }
        )
        answered._ran = got._ran
        answered._count_rows = _later_counter(run_sql, got) if cut else None
        answered._count_outside = _later_outside(seen, question, got, used, run_sql)
        answered._outputs = tuple(got.outputs)
        answered._headings = got.headings
        return answered

    # A later path reads the newest data as measured (fresh), as the QuerySpec compiled.
    seen = fresh(snapshot) if fresh is not None else snapshot
    was_given = partial(_was_given, seen, question, today, history, answered, chosen)
    used = first.spec.used_terms if first.spec else []
    periods, stated = _periods_on(snapshot, first, question, today)
    from core.query.fallback_columns import clarified_outputs

    def runs(clarified: frozenset[str]) -> _Begun:
        """The later paths' runs: those begun beside the QuerySpec, where what it said of the
        question gives them nothing else to read."""
        if early is not None and early.take(later, seen, periods, clarified):
            return early
        return _Begun(later, question, seen, periods, start_by, lean=lean, observer=on_step)

    # What every path begun spent is billed to the question it ran for: one the answer did
    # not wait for once it ended, all of them before a stopped or failed question is kept.
    with clarified_outputs(question, first.spec) as clarified, runs(clarified) as begun:
        for i, path in enumerate(asking):
            check_stopped(stopped)
            once_more = i >= len(later)
            if start_by is not None and time.monotonic() > start_by:
                if not once_more:
                    reason = "질문에 쓸 수 있는 시간이 지나 이 경로는 묻지 않았습니다."
                    passed.append(Fallthrough(engine=path.engine, kind=OUT_OF_TIME, reason=reason))
                break
            if once_more:
                step("retry")
            elif on_path:
                on_path(path.engine)
            got, refused, took = begun.read(i)
            elapsed[path.engine] = took + (elapsed[path.engine] if once_more else 0)
            tried.extend(got.said)
            if got.status == "not_answerable":
                undefined += got.undefined
            # The producer's proved window determines where its extra row is.
            # Legacy paths still keep their first rows under the existing cap.
            got, cut = _later_window(got)
            tokens = {k: tokens.get(k, 0) + got.tokens.get(k, 0) for k in {*tokens, *got.tokens}}
            if got.status == UNCHANGED:
                if kept is not None and unsure is not None and kept_doubt is unsure:
                    # Its writer says the word means what it shows: the answer, as reviewed.
                    passed.remove(unsure)
                    return begun.settled(by(*kept))
                continue  # told the doubt, its writer keeps the SQL: the doubt stands
            # A fallback cannot silently replace an explicit record population.
            if got.status == "answered" and population is not None:
                from core.query.record_source import (
                    UNVERIFIED,
                    PopulationUnverified,
                    verify_population,
                )

                try:
                    verify_population(seen, got.sql, population.anchor, population.tables)
                except PopulationUnverified as error:
                    passed.append(
                        Fallthrough(
                            engine=path.engine,
                            kind=UNVERIFIED,
                            code=UNVERIFIED,
                            reason=error.public_message,
                            sql=got.sql,
                        )
                    )
                    continue
            # Check before any route can keep this answer (including a period or
            # review fallback). Read metadata is optional; the SQL is authoritative.
            if got.failure_code == DEFAULT_UNAPPLIED:
                scope_refused = True
                passed.append(
                    Fallthrough(
                        engine=path.engine,
                        kind=DEFAULT_UNAPPLIED,
                        code=DEFAULT_UNAPPLIED,
                        reason=got.message,
                        sql=got.sql,
                    )
                )
                continue
            if got.status == "answered" and (
                unreached := uncovered_tables(seen, question, _logical_reads(seen, got.sql), used)
            ):
                # A table the asker's default filter does not reach, counted unscoped by
                # this path: not kept, asked or refused by the spec path.
                scope_refused = True
                passed.append(
                    Fallthrough(
                        engine=path.engine,
                        kind=DEFAULT_UNAPPLIED,
                        code=DEFAULT_UNAPPLIED,
                        reason=uncovered_reason(seen, unreached),
                        sql=got.sql,
                    )
                )
                continue
            if got.status == "answered" and (
                default_missed := unapplied_defaults(
                    seen, question, _logical_reads(seen, got.sql), got.sql, used
                )
            ):
                scope_refused = True
                passed.append(
                    Fallthrough(
                        engine=path.engine,
                        kind=DEFAULT_UNAPPLIED,
                        code=DEFAULT_UNAPPLIED,
                        reason=required_conditions(seen, default_missed),
                        sql=got.sql,
                    )
                )
                continue
            if got.status == "answered" and withheld_defaults.unheld_in(
                seen, question, _logical_reads(seen, got.ran), got.ran, used
            ):
                # One of those they may not read, that no path is told of: what ran holds it.
                scope_refused = True
                passed.append(
                    Fallthrough(
                        engine=path.engine,
                        kind=DEFAULT_UNAPPLIED,
                        code=DEFAULT_UNAPPLIED,
                        reason=note(withheld_defaults.UNREACHED).text,
                        sql=got.sql,
                    )
                )
                continue
            # SPARQL that relates no rows cannot compute a figure the question relates them
            # for (a running total, the top n in each group): it answers another question.
            missed = construct_refusal(first.spec, got.source) if got.source else ""
            if got.status == "answered" and missed:
                passed.append(
                    Fallthrough(
                        engine=path.engine, kind=CONSTRUCT_MISSING, reason=missed, sql=got.sql
                    )
                )
                continue
            # An SQL reading nowhere a condition the QuerySpec path read in the question counts
            # the rows the question leaves out: never the answer, whether or not a path after it
            # answers.
            if (
                got.status == "answered"
                and path.engine == "ontop"
                and first.spec is not None
                and (left_out := unread(seen, first.spec, fell, was_given, got.sql, got.source))
            ):
                log.info("answer.condition_unread conditions=%s", len(left_out))
                passed.append(
                    Fallthrough(
                        engine=path.engine,
                        kind=CONDITION_UNREAD,
                        code=CONDITION_UNREAD,
                        reason=UNREAD_SAID,
                        sql=got.sql,
                    )
                )
                continue
            if got.status == "answered" and first.spec is not None and first.spec.period:
                # The period's column as the SQL that ran holds it, said in the answer's words;
                # one other than the column stated passes to the next path, kept, said, when
                # none answers (the due date held to a quarter of order dates).
                got, differs = _period_column_read(snapshot, got, first.spec.period, stated)
                if differs is not None and path is not asking[-1]:
                    passed.append(
                        Fallthrough(
                            engine=path.engine, kind=PERIOD_COLUMN, reason=differs, sql=got.sql
                        )
                    )
                    if kept is None:
                        kept, kept_doubt = (path, got, cut), None
                    continue
            if got.status == "answered" and got.unshown and path is not asking[-1]:
                # Its result does not show what the question asked, sent back once
                # already: the next path is asked; this answer kept should none answer.
                passed.append(
                    Fallthrough(
                        engine=path.engine,
                        kind=ASKED_UNSHOWN,
                        code=ASKED_UNSHOWN,
                        reason=note(ASKED_UNSHOWN, outputs=", ".join(got.unshown)).text,
                        sql=got.sql,
                    )
                )
                if kept is None:
                    kept, kept_doubt = (path, got, cut), None
                continue
            if got.status == "answered" and _has_result_values(got):
                mark("answer.ready", path=path.engine)
                doubt = None
                mixed = of_another(snapshot, question, got.sql, got.columns)
                if mixed is not None and mixed.apart:
                    # Another thing's ids under a word of the request: nothing to review yet.
                    doubt = _of_another(path.engine, mixed, got.sql)
                elif check:
                    step("review")
                    read = _tables_of(got.read) if got.read is not None else set()
                    scope = sql_scope(snapshot, question, read, got.sql, used)
                    doubt, spent = _later_doubt(
                        question,
                        path,
                        got,
                        cut,
                        scope,
                        client,
                        model_id,
                        told=answered,
                        documents=snapshot._document_rules,
                    )
                    tokens = {k: tokens.get(k, 0) + spent.get(k, 0) for k in {*tokens, *spent}}
                if doubt is None and mixed is not None and got._again:
                    # It may mean what it shows: its writer says which, once.
                    doubt = unsure = _of_another(path.engine, mixed, got.sql)
                if doubt is None:
                    if check:
                        mark("answer.checked", path=path.engine)
                    return begun.settled(by(path, got, cut))
                passed.append(doubt)
                # Kept for want of a better one: better than none when no path after answers.
                if kept is None or doubt is unsure:
                    kept, kept_doubt = (path, got, cut), doubt
                refused_as_is = refused_by_doubt(doubt, got.read) is not None
                if got._again and (refused_as_is or doubt is unsure):
                    # As it is it would be refused, or it is not told: its writer is asked, once.
                    of_ids = mixed if doubt.code == ID_OF_ANOTHER else None
                    again = partial(got._again, of_ids.said if of_ids else doubt.reason)
                    asking.append(Path(path.engine, lambda *_, again=again: again()))
                    begun.add(asking[-1])
                continue
            if got.status == "answered" and (unmet := _unmet_read(snapshot, question, got, used)):
                # Empty along a join measured to meet none of the rows it read (dead_joins): the
                # data, not the SQL; no path after links it either.
                passed.append(
                    Fallthrough(
                        engine=path.engine,
                        kind=DATA,
                        reason=KO[unmet.code].format(**unmet.params),
                        sql=got.sql,
                        code=unmet.code,
                    )
                )
                data_refusal = unmet
                break
            if held_empty is None and got.status == "answered":
                scope = sql_scope(seen, question, _logical_reads(seen, got.sql), got.sql, used)
                confirmed = bool(scope) and first.status != "answered"
                if (
                    not confirmed
                    and not given_first
                    and check
                    and path.engine == "direct"
                    and _none_met(got)
                ):
                    step("review")
                    verdict, spent = review(
                        question,
                        {"path": path.engine, "empty_result": True},
                        got.sql,
                        [*texts([Note.model_validate(n) for n in got.notes]), *texts(cut)],
                        got.columns,
                        got.rows,
                        client=client,
                        model_id=model_id,
                        told=answered,
                        require_confirmation=True,
                        documents=snapshot._document_rules,
                    )
                    tokens = {k: tokens.get(k, 0) + spent.get(k, 0) for k in {*tokens, *spent}}
                    confirmed = verdict.answers
                    if not confirmed and verdict.problem.strip():
                        passed.append(_doubted(path.engine, verdict, got.sql))
                        unconfirmed = path, got.model_copy(update={"rows": []}), cut
                        continue
                if confirmed:
                    held_empty, held_at = (path, got, cut), len(passed)
            kind = {"not_answerable": "not_answerable", "answered": "empty"}.get(
                got.status, "failed"
            )
            kind = refused or kind
            reason = got.message or ("결과가 비어 있습니다." if got.status == "answered" else "")
            passed.append(
                Fallthrough(
                    engine=path.engine,
                    kind=kind,
                    reason=reason,
                    sql=got.sql,
                    code=got.failure_code,
                    refused_for=got.refused_for,
                    lacks=got.lacks,
                )
            )
        if first.status != "answered" and kept is not None:
            # Doubted, yet the only answer: it stands, with every reason, its own doubt too,
            # unless its doubt refuses it. So over a QuerySpec answer refused for leaving
            # out an output the question asks (_spec_unshown): never served, whatever after.
            return begun.settled(_gated(by(*kept), kept_doubt))
        if held_empty is not None and not given_first:
            # Held to the default and empty: that answer, said scoped (the default's note,
            # _answer), and asked back when rows lie outside it (_outside_asked). Or empty
            # and confirmed to hold what was asked: there is none, and that is the answer.
            del passed[held_at]  # the answer itself, not a path before it
            return begun.settled(by(*held_empty))
        if scope_refused and first.status != "answered":
            from core.query.asked_words import asked as asked_words

            return begun.settled(
                first.model_copy(
                    update={
                        "status": "not_answerable",
                        "message": asked_words("default_scope_failed", options=""),
                        "refusal": _refusal(DEFAULT_UNAPPLIED, {}),
                        "sql": "",
                        "sql_pretty": "",
                        "source": "",
                        "columns": [],
                        "column_types": [],
                        "column_readings": [],
                        "rows": [],
                        "read": None,
                        "reason_shown": "",
                        "fallthrough": passed,
                        "tokens": tokens,
                        "elapsed_ms": elapsed,
                    }
                )
            )
        if population is not None and first.status == "failed":
            # A record list no path could keep its population for is refused, as the
            # compiler's own refusal of it says, not a failure to retry.
            from core.query.record_source import UNVERIFIED as UNKEPT

            kept_code = first.refusal is not None and first.refusal.code in KO
            data_refusal = first.refusal if kept_code else _refusal(UNKEPT, {})
        if data_refusal is not None:
            return begun.settled(
                first.model_copy(
                    update={
                        "status": "not_answerable",
                        "message": KO[data_refusal.code].format(**data_refusal.params),
                        "refusal": data_refusal,
                        "fallthrough": passed,
                        "tokens": tokens,
                        "elapsed_ms": elapsed,
                    }
                )
            )
        asked = _asked_undefined(seen, undefined) if first.status != "answered" else None
        if asked is not None and not _data_lacks_it(first, passed, asked):
            # No path answered, one for want of a word's meaning: asked back, not refused.
            return begun.settled(
                first.model_copy(
                    update={
                        "status": "needs_clarification",
                        "clarification": asked,
                        "message": asked.question,
                        "refusal": None,
                        "fallthrough": passed,
                        "tokens": tokens,
                        "elapsed_ms": elapsed,
                    }
                )
            )
        if unconfirmed is not None and first.status != "answered":
            # It ran and found nothing: said so, with what could not be told of it, never as
            # a question that could not be computed.
            return begun.settled(unresolved_empty_answer(by(*unconfirmed)))
        if why := _refused_by_the_last(first, passed):
            # Refused, not failed. What the first path wrote is no part of it: a SQL of its that
            # did not run is on its fall-through.
            return begun.settled(
                first.model_copy(
                    update={
                        "status": "not_answerable",
                        "message": why,
                        "said": tried,
                        "refusal": None,
                        "sql": "",
                        "sql_pretty": "",
                        "reason_shown": "",
                        "notes": [],
                        "fallthrough": passed,
                        "tokens": tokens,
                        "elapsed_ms": elapsed,
                    }
                )
            )
        said = _said_by_a_later_path(first, passed)
        return begun.settled(
            _gated(
                first.model_copy(
                    update={
                        "fallthrough": passed,
                        "tokens": tokens,
                        "elapsed_ms": elapsed,
                        **({"message": said} if said else {}),
                    }
                ),
                fell,
            )
        )


def _was_given(
    snapshot: KnowledgeSnapshot,
    question: str,
    today: date,
    history: list[dict[str, str]] | None,
    answered: list[dict[str, str]] | None,
    chosen: Sequence[str],
) -> Given:
    """What the writer of a spec was given to read a question by (untold_values.Given): the
    question as it read it, the person's answers, the conversation's turns, the answer before it,
    the terms, the metrics' definitions and the documents' statements."""
    from core.query import untold_values
    from core.query.intent import question_payload
    from core.query.previous_answer import payload as previous_payload

    beside = {
        **question_payload(question, snapshot, today, answered, tuple(chosen)),
        **previous_payload("spec", for_literals=True),
        **({"history": history} if history else {}),
        **({"chosen": list(chosen)} if chosen else {}),
    }
    return untold_values.given(
        snapshot, question, [json.dumps(beside, ensure_ascii=False, default=str)]
    )


def _spec_unsaid(
    snapshot: KnowledgeSnapshot,
    question: str,
    spec: QuerySpec,
    today: date,
    history: list[dict[str, str]] | None,
    answered: list[dict[str, str]] | None,
    chosen: Sequence[str],
    restated: Sequence[str] = (),
    edit: spec_edit.SpecEdit | None = None,
) -> tuple[list[str], list[Unkept]]:
    """Of an answerable spec as its writer wrote it: the conditions on a text value nothing
    it was given says (untold_values, _was_given), and the question's restricting words it
    does not keep by what was given (restricting_words: carried by a term or a metric only
    where the spec uses it, a term among `restated` where the definition it refers to does,
    and by a definition whose rows it keeps by id), but for those of a condition a follow-up
    takes out (`edit`)."""
    from core.query import restricting_words, untold_values
    from core.query.held import held_in, names_of
    from core.query.plan.held import rows_kept
    from core.query.previous_answer import previous_answer

    if not spec.answerable:
        return [], []
    given = _was_given(snapshot, question, today, history, answered, chosen)
    conditions = untold_values.spec_conditions(snapshot, spec)
    measures = [*spec.measures, *(spec.over.measures if spec.over else ())]
    used = [
        *spec.used_terms,
        *spec.excluded_terms,
        *(t for m in measures for t in (*m.used_terms, *m.excluded_terms)),
        *(m.metric for m in measures if m.metric),
        *restated,
    ]
    previous = previous_answer()
    shown = previous.spec if previous is not None else None
    records = spec.restricting
    if edit is not None and edit.edits_previous and shown is not None:
        gone = [c.previous for c in edit.changed if c.previous and not c.now.strip()]
        records = restricting_words.taken_out(records, gone, shown.restricting)
    return untold_values.untold_in(given, conditions), restricting_words.unkept(
        snapshot,
        given,
        records,
        [*conditions, *untold_values.kept_unwritten(snapshot, spec)],
        used,
        partial(restricting_words.term_applied, snapshot, spec, conditions),
        names_of(held_in(snapshot), rows_kept(spec)),
    )


def _refused_by_the_last(first: Answer, passed: Sequence[Fallthrough]) -> str:
    """Why the question is refused, in the words of the path asked last, where that path read the
    question over the data and refused it, and the first one failed of itself: its model gave no
    reading, its spec did not compile or run, it crashed, or it stepped aside for the path whose
    SQL a follow-up edits. A path that failed so found nothing out about the question, and shown as
    the answer its failure hid what the others had found (2026-12-28: "an error occurred", with a
    button to ask again, where two paths had said that no column records what was asked). None
    where the path asked last did not finish, where the product refused what it wrote (a coded
    refusal), or where only its query language cannot say the calculation (shape): what the data
    holds is not known from any of these, and asked again the question may be answered."""
    if first.status != "failed" or not passed:
        return ""
    last = passed[-1]
    if last.kind != "not_answerable" or last.code or last.refused_for == "shape":
        return ""
    return last.reason.strip()


def _said_by_a_later_path(first: Answer, passed: list[Fallthrough]) -> str:
    """Why no path answered, said by the last one that read the data and refused it, where
    the first stopped only at what its spec can express (a shape): its words are about
    the data and the question, the first's about its own form (2026-12-03: answers ending
    "this question's calculation cannot be expressed yet" though the SQL writer had said
    which formula was missing). A refusal the product itself coded (a failure_code: Ontop
    proving the graph empty, a projection lost in translation) is about the path's own
    mechanics, never said to the reader in its place (2026-12-04: "[ontop.proved_empty]
    Ontop이 매핑만으로 …" ended English answers). So where it stepped aside for the path
    that wrote the answer a follow-up edits, refused for a want the code did not find
    (SPEC_UNVERIFIED), or was not asked (SPEC_ASIDE): its words are of its own routing, a
    claim of the catalog, or none. Where none refused it so and the path asked last did not
    finish (cut off, out of time, no query, a failed run), that is why (unanswered.py)."""
    if first.status == "answered" or not passed:
        return ""
    if passed[0].kind not in ("shape", FOLLOWS_ELSEWHERE) and passed[0].code not in (
        SPEC_UNVERIFIED,
        SPEC_ASIDE,
    ):
        return ""
    from core.query.unanswered import ended_words

    unfinished = ended_words(passed[-1])
    for fell in reversed(passed[1:]):
        if fell.kind == "not_answerable" and not fell.code and fell.reason.strip():
            if unfinished and fell.refused_for == "shape":
                continue  # what its own query language cannot say, not what the data lacks
            return fell.reason.strip()
    return unfinished


def _sent_word_asked(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    words: Sequence[str],
    answered: list[dict[str, str]] | None,
) -> Clarification | None:
    """The first restricting word sent back to be kept by what is given or asked
    (restricting_words.sent_back), asked back, when the reading after it refused asking
    nothing: no question back, no parts, no reply in words, no shape it cannot say, and
    nothing it names found absent from the catalog (catalog_lacks: then the refusal is
    the answer). A word the person answered already is not asked again. None otherwise."""
    if (
        spec.answerable
        or spec.clarify is not None
        or spec.parts
        or spec.chat.strip()
        or spec.unsupported
        or spec.refused_for == "shape"
        or lacks_all(snapshot, spec.lacks)
    ):
        return None
    told = {str(given.get("term", "")).strip().casefold() for given in answered or ()}
    for word in dict.fromkeys(w.strip() for w in words):
        if word and word.casefold() not in told:
            return Clarification(
                kind="term",
                term=word,
                question=asked_sentence("restricting", options="", word=word),
                reads_as="condition",
            )
    return None


def _data_lacks_it(first: Answer, passed: Sequence[Fallthrough], asked: Clarification) -> bool:
    """Whether the meaning a later path would ask for gives no figure either: the QuerySpec's
    writer and a later path each said that the data holds no value the question needs, and named
    it (a margin where no cost is kept). That is the answer then, and the person is told what is
    missing instead of being asked for a formula over it. A word that is itself among what they
    miss is asked: its definition is what they lack. So is one with ways to pick from, or numbers
    only the person has (`mapping`)."""
    later = [f.lacks for f in passed[1:] if f.refused_for == "data" and f.lacks]
    spec = first.spec
    if spec is None or spec.refused_for != "data" or not spec.lacks or not later:
        return False
    word = asked.term.strip().casefold()
    named = [name.strip().casefold() for name in itertools.chain(spec.lacks, *later)]
    return (
        not asked.options
        and asked.reads_as != "mapping"
        and not any(word in name or name in word for name in named if name)
    )


def _asked_undefined(
    snapshot: KnowledgeSnapshot, undefined: list[Undefined]
) -> Clarification | None:
    """The piece a later path could not answer for want of, asked back: the first said
    that this conversation was not already taught (a term of source conversation:,
    question_terms), so a piece once answered is not asked again; None when there is none.
    A word the knowledge names in words that define nothing is asked too. A word's
    meaning (Undefined kind meaning: a formula, a threshold) is the asker's to tell, asked
    with no options, whatever the writer offered. A value the data gives in ways the
    person picks (kind derivable) is asked with those ways (_derived_ways), an option
    picked being the term's meaning (terms.term_from_option). A number for each value of
    a column no one gave (kind mapping) is asked with the writer's concrete proposals,
    none applied until the person picks or agrees to one, even of a word they answered
    before without giving it ("use whatever you use"); proposed once, never again: the
    answer names the figure as left out (proposals). A figure the code found left out that
    no one was asked for (reads_as computed: proposals.left_unasked) is asked how it is
    computed, even of a word answered before in other terms."""
    for word in undefined:
        term, question = word.term.strip(), word.question.strip()
        if not term or not question:
            continue
        if word.reads_as is None and asked_before(snapshot, term, word.kind, word.options):
            continue
        if word.kind == "mapping":
            options = options_of(snapshot, term, word.options)
            return Clarification(
                kind="term", term=term, question=question, options=options, reads_as="mapping"
            )
        ways = _derived_ways(snapshot, word) if word.kind == "derivable" else []
        return Clarification(
            kind="term",
            term=term,
            question=question,
            options=ways,
            reads_as=word.reads_as or "stored",
        )
    return None


def _derived_ways(snapshot: KnowledgeSnapshot, word: Undefined) -> list[Option]:
    """The ways a derivable piece is asked with: each one whose columns are all the
    catalog's (a way reading a column the catalog lacks, or none, is the writer's own,
    dropped), its columns said as the catalog names them; none when fewer than two are
    left, one way being no choice to ask."""
    tables = {t.id: t for t in snapshot.tables} | {
        f"{t.database}.{t.name}": t for t in snapshot.tables
    }
    ways: list[Option] = []
    for derived in word.options:
        label = derived.way.strip()
        refs: list[TermRef] = []
        for ref in derived.refers:
            table = tables.get(ref.table or "")
            if table is None or ref.column not in {c.name for c in table.columns}:
                refs = []
                break
            refs.append(TermRef(table=table.id, column=ref.column))
        if label and refs and label not in {w.label for w in ways}:
            columns = ", ".join(dict.fromkeys(f"{r.table}.{r.column}" for r in refs))
            ways.append(Option(label=label, description=columns, meaning=label, refers=refs))
    return ways if len(ways) >= 2 else []


# A later path's SQL holding the period's days to another column than the one stated.
PERIOD_COLUMN = "period.column_differs"
# A later path's result not showing what the question asked (asked_outputs.py).
ASKED_UNSHOWN = "answer.asked_unshown"
# A figure the question asks that its writer left out for want of what no one gave.
FIGURE_LEFT_OUT = "answer.figure_left_out"


def left_out_said(outputs: Sequence[AskedOutput]) -> list[Note]:
    """Each asked figure left out for want of what no one gave (asked_outputs.left_out),
    named with what it needs: the answer is the rest, never shown as if complete."""
    return [
        note(FIGURE_LEFT_OUT, figure=o.asked.strip(), needs=plain(o.needs, 300))
        for o in asked_outputs.left_out(outputs)
    ]


def _later_window(got: PathAnswer) -> tuple[PathAnswer, list[Note]]:
    window = got.result_window
    if window is not None and got.status == "answered":
        try:
            rows, truncated = trim_window(got.sql, got.rows, window)
        except WindowMismatch:
            return got.model_copy(
                update={
                    "status": "not_answerable",
                    "message": ORDER_UNPROVED_MESSAGE,
                    "failure_code": WINDOW_MISMATCH,
                    "rows": [],
                    "result_window": None,
                }
            ), []
        if not truncated:
            return got, (
                [note("answer.selection_uncounted")]
                if window.kind == "authored" and len(rows) == window.limit
                else []
            )
        code = "answer.truncated_newest" if window.newest_kept else "answer.truncated"
        return got.model_copy(update={"rows": rows}), [note(code, limit=window.limit)]
    cut = [note("answer.truncated", limit=ROWS_SHOWN)] if _cut(got) else []
    return (got.model_copy(update={"rows": got.rows[:ROWS_SHOWN]}) if cut else got), cut


def _cut(got: PathAnswer) -> bool:
    """Whether a later path's rows are cut at those shown: more than shown came back (the
    runner reads one beyond), or as many as shown under a limit of its own of just that
    many, the screen's cap the writer copied, not a top n the question asked (LIMIT 1000
    come back 1,000 rows: said "at least 1,000", never counted)."""
    shown = len(got.rows)
    return shown > ROWS_SHOWN or (shown == ROWS_SHOWN and limit_of(got.sql) == ROWS_SHOWN)


def _later_counter(
    run_sql: Callable[..., QueryResult], got: PathAnswer
) -> Callable[[], int | None] | None:
    """How a later path's rows cut at those shown are counted: its SQL as it wrote it
    (the runner capped it), counted (row_cap.counting) where a table it read lives,
    through the same firewall; a limit of its own at the rows shown (_cut) taken off too.
    None: no table read known, or no count of it to write."""
    tables = sorted(_tables_of(got.read)) if got.read is not None else []
    window = got.result_window
    if window is not None:
        if (
            not isinstance(window, ResultWindow)
            or not window.matches(got.sql)
            or not window.countable_from_sql
        ):
            return None
        cap = window.limit + 1
    else:
        cap = ROWS_SHOWN if limit_of(got.sql) == ROWS_SHOWN else ROWS_SHOWN + 1
    sql = counting(got.ran, cap) if tables else None
    return partial(_row_total, run_sql, tables[0], sql) if sql is not None else None


@dataclass(frozen=True)
class _DateStated:
    """The date the QuerySpec path stated a period on: its table "database.table" and its name in
    lower case, the names of those it is chosen among where it is no column of its own
    (core.knowledge.chosen_dates), and its label."""

    table: str
    names: frozenset[str]
    label: str


def _periods_on(
    snapshot: KnowledgeSnapshot, first: Answer, question: str = "", today: date | None = None
) -> tuple[tuple[StatedPeriod, ...], _DateStated | None]:
    """The periods a later path is told, each with the date column the QuerySpec path
    stated the period on, and that column: a stated period with a
    column is told too, its days and quote, so that every path holds that column. A
    month's last week the question names is told even when the QuerySpec path found no
    days (its spec not answerable): code's week, never the writer's (eval P case 2)."""
    from core.query.asked_words import READER

    periods = first._periods
    if not periods and today is not None:
        periods = stated_periods(month_last_weeks(first.spec, today))
    period = first.spec.period if first.spec is not None else None
    if period is None or period.column is None:
        return periods, None
    on = period.column
    table = next((t for t in snapshot.tables if t.id == on.table), None)
    if table is None:
        return periods, None
    of = f"{table.database}.{table.name}"
    if (among := among_of(table, on.column)) is not None:
        names, label = [c.name for c in among[1]], chosen_column(*among, READER.get()).label
        physical = chosen_text(among[0], of)
    else:
        column = next((c for c in table.columns if c.name == on.column), None)
        names, label = [on.column], (column.label if column is not None else "") or on.column
        physical = f"{of}.{on.column}"
    told = tuple(replace(p, column=physical) for p in periods) or (
        StatedPeriod(said=period.quote or "", start=period.start, end=period.end, column=physical),
    )
    return told, _DateStated(of.lower(), frozenset(name.lower() for name in names), label)


def _period_column_read(
    snapshot: KnowledgeSnapshot,
    got: PathAnswer,
    period: Any,
    stated: _DateStated | None,
) -> tuple[PathAnswer, str | None]:
    """`got` with the column its SQL holds to the period said (period.on, from the SQL
    that ran), and, when that is not the column stated, why (None when it is, or when
    no column was stated or the SQL's is not read). A column is its table's: another
    table's of the same name is another column."""
    from core.query.period_columns import period_columns

    tables: dict[str, dict[str, list[str]]] = {}
    for t in snapshot.tables:
        tables.setdefault(t.database, {})[t.name] = [c.name for c in t.columns]
    found = period_columns(got.sql, period.start, period.end, tables)
    if not found:
        return got, None
    labels: dict[tuple[str, str], str] = {}
    for t in snapshot.tables:
        for c in t.columns:
            key = (f"{t.database}.{t.name}".lower(), c.name.lower())
            if key in found:
                labels[key] = f"{t.label or t.name}.{c.label or c.name}"
            labels.setdefault(("", c.name.lower()), c.label or c.name)
    used = ", ".join(sorted({labels.get(k, k[1]) for k in found}))
    if not any(Note.model_validate(n).code == "period.on" for n in got.notes):
        said = note("period.on", column=used).model_dump(mode="json")
        got = got.model_copy(update={"notes": [*got.notes, said]})
    if stated is None:
        return got, None
    label = stated.label
    named = {k for k in found if k[1] in stated.names}
    elsewhere = {k for k in named if k[0] not in ("", stated.table)}
    untold = {k for k in named if not k[0]}
    if named >= {(stated.table, name) for name in stated.names} and not (elsewhere or untold):
        return got, None
    if untold and not elsewhere:
        # A column of that name the SQL does not tell the table of (lineage lost in a
        # derived table it cannot follow) is no confirmation of the stated one: another
        # table's created_at reads alike.
        return got, f"기간을 건 {used}이(가) {label}인지 SQL에서 확인하지 못했습니다."
    return got, f"기간을 {label} 대신 {used}에 걸었습니다."


def _none_met(result: PathAnswer) -> bool:
    """Whether a query found no row, or the one row of a figure over none, by conditions of
    its own: what it read is known whole, each join one the catalog holds. Whether those
    conditions are the question's is the review's to confirm."""
    read = result.read
    nothing = not result.rows or (
        len(result.rows) == 1 and all(value is None for value in result.rows[0])
    )
    return bool(
        nothing
        and result.sql
        and result.columns
        and not result.unshown
        and read
        and read.tables
        and read.joins_complete
        and all(j.join or j.child == j.parent for j in read.joins)
        and sqlglot.parse_one(result.sql, dialect="trino").find(
            sqlglot.exp.Where, sqlglot.exp.Having, sqlglot.exp.Qualify
        )
    )


def _has_result_values(result: PathAnswer) -> bool:
    """Use declared measure roles when available. SQL paths can return columns in any order."""
    if result.column_schema:
        roles = result.column_schema.columns
        measures = [i for i, col in enumerate(roles) if col.role == "measure"]
        if measures and all(col.role != "unknown" for col in roles):
            return any(i < len(row) and row[i] is not None for row in result.rows for i in measures)
    return any(value is not None for row in result.rows for value in row)


def _unmet_read(
    snapshot: KnowledgeSnapshot, question: str, got: PathAnswer, used: list[str]
) -> Refusal | None:
    """Why a later path's answer came back empty when the data says so: a join its SQL
    read that was measured to meet none of the rows it counts (dead_joins: under the
    default filters the SQL holds, or none at all); None when no such join was read, or
    rows came back."""
    if got.read is None or _has_result_values(got):
        return None
    tables = _tables_of(got.read)
    held = [s["term"] for s in sql_scope(snapshot, question, tables, got.sql, used)]
    dead = dead_joins(snapshot, held)
    unmet = [j.join for j in got.read.joins if j.join and j.join in dead]
    if not unmet:
        return None
    joins = {j.id: j for j in snapshot.joins}
    first = joins[unmet[0]]
    scoped = any(j in scope_orphans(snapshot, held) for j in unmet)
    labels = {t.id: t.label or t.id for t in snapshot.tables}
    return _refusal(
        "data.join_unmet_scope" if scoped else "data.join_unmet",
        {
            "start": first.child_table,
            "goal": first.parent_table,
            "start_label": labels.get(first.child_table, first.child_table),
            "goal_label": labels.get(first.parent_table, first.parent_table),
            "joins": ", ".join(dict.fromkeys(unmet)),
        },
    )


def _tables_of(read: Read) -> set[str]:
    return {t.id for t in read.tables}


class _Begun:
    """Each later path's run (_ran), read in the paths' order. A path reads only the
    question and the knowledge (Path.run), never what a path before it said, so all are
    begun at once and each is read in its turn: the last waits on its own run, not on
    every run before it (run one after the other, the slow paths' times add up). The
    first runs on this thread when it is read. None is begun once the question's time to
    start them is spent (`start_by`): the paths are then not asked at all.

    A path begun beside one that answered (or ended the paths) is wanted no longer: told
    so (`settled`), it begins no model call and no query after, and a query it runs is
    stopped. The answer does not wait for it to end: what it spent is billed to the
    question then, by whoever takes the runs set aside (stopping.setting_aside).

    `lean`: the first is told when one begun beside it has answered (stopping.heeding). It
    is read first all the same, and what it has begun ends; what it wrote is not written
    over again while an answer is in hand.

    `early`: all of them are begun, the first too, before the QuerySpec has said whether it
    answers (_cascade). They are read where it goes on to them with what they were begun with
    (`take`); where it does not, they are wanted no longer (`unread`)."""

    def __init__(
        self,
        later: Sequence[Path],
        question: str,
        seen: KnowledgeSnapshot,
        periods: tuple[StatedPeriod, ...],
        start_by: float | None,
        *,
        lean: bool = False,
        observer: path_progress.Observer | None = None,
        early: bool = False,
    ) -> None:
        self.taken = False
        self._begun_with = [*later], seen, periods
        self._read: set[int] = set()
        self._engines = [path.engine for path in later]
        self._looked: dict[str, Explored] = {}
        self._runs: list[Callable[[], tuple[PathAnswer, str, int]]] = []
        self._begun: dict[int, Future[tuple[PathAnswer, str, int]]] = {}
        self._unwanted = threading.Event()
        answered = threading.Event()

        def run(
            path: Path, tell: path_progress.Observer | None = observer
        ) -> tuple[PathAnswer, str, int]:
            with path_progress.hearing(tell), span("path", path=path.engine) as record:
                ran = _ran(path, question, seen, periods)
                record["outcome"] = ran[0].status
                return ran

        def beside(path: Path, tell: path_progress.Observer) -> tuple[PathAnswer, str, int]:
            with unless_unwanted(self._unwanted):
                ran = run(path, tell)
            if ran[0].status == "answered":
                answered.set()
            return ran

        def ahead(
            path: Path, tell: path_progress.Observer | None = observer
        ) -> tuple[PathAnswer, str, int]:
            with heeding(answered) if lean else nullcontext():
                return run(path, tell)

        def ahead_beside(path: Path, tell: path_progress.Observer) -> tuple[PathAnswer, str, int]:
            with unless_unwanted(self._unwanted):
                return ahead(path, tell)

        self._run = run
        in_time = start_by is None or time.monotonic() <= start_by
        threads = len(later) if early else len(later) - 1
        if threads < 1 or not in_time:
            self._runs = [partial(run, path) for path in later]
            return
        pool = ThreadPoolExecutor(max_workers=threads, thread_name_prefix="later-path")
        for i, path in enumerate(later):
            if i == 0 and not early:
                self._runs.append(partial(ahead, path))
                continue
            events = path_progress.Beside(observer)
            begin = beside if i else ahead_beside
            self._begun[i] = pool.submit(copy_context().run, begin, path, events.record)
            self._runs.append(partial(events.wait, self._begun[i]))
        pool.shutdown(wait=False)

    def take(
        self,
        later: Sequence[Path],
        seen: KnowledgeSnapshot,
        periods: tuple[StatedPeriod, ...],
        clarified: frozenset[str],
    ) -> bool:
        """Whether these runs, begun early, are of the question as the QuerySpec went on with
        it: the same paths over the same knowledge, told no period of its reading and no output
        its asker made clear. Else they are wanted no longer: each is begun again."""
        paths, known, told = self._begun_with
        self.taken = (
            not clarified
            and paths == [*later]
            and told == periods
            and (known is seen or known == seen)
        )
        if not self.taken:
            self._unwanted.set()
        mark("paths.early", taken=self.taken)
        return self.taken

    def add(self, path: Path) -> None:
        """A path asked after these, for what one of them said: run when it is read."""
        self._engines.append(path.engine)
        self._runs.append(partial(self._run, path))

    def __len__(self) -> int:
        return len(self._runs)

    def __enter__(self) -> _Begun:
        return self

    def __exit__(self, kind: object, error: object, trace: object) -> None:
        # An answer returned has settled every run (settled); one ending otherwise (the
        # question stopped: Cancelled, or a failure) waits for each begun run to end, so
        # its queries are billed before the stopped question is kept.
        if error is not None:
            self._ended()

    def _ended(self) -> None:
        self._unwanted.set()
        for i, begun in self._begun.items():
            if i in self._read:
                continue
            try:
                begun.result()
            except BaseException:  # its own stop or failure: ended all the same
                log.info("later path %d ended without an answer", i)
        self._read |= set(self._begun)

    def read(self, i: int) -> tuple[PathAnswer, str, int]:
        self._read.add(i)
        found = self._runs[i]()
        if found[0].explored is not None:
            self._looked[self._engines[i]] = found[0].explored
        return found

    def settled(self, answer: Answer) -> Answer:
        """`answer` as the question is given it, with what each path that did not give it
        looked at (explore.py), on why it did not, and the tokens of every path that ended
        unread. One still running is told it is wanted no longer and set aside; with
        nobody to bill it once it ends (stopping.setting_aside), it is waited for."""
        self._unwanted.set()
        running = self._running()
        mark(
            "answer.chosen",
            path=answer.engine,
            outcome=answer.status,
            running=[self._engines[i] for i in running],
        )
        return self._billed(_with_looks(answer, self._looked), running)

    def unread(self, answer: Answer) -> Answer:
        """`answer`, given with none of these runs read: begun early, of a question the
        QuerySpec ended itself or went on with otherwise. Billed as those a path's answer did
        not wait for are."""
        self._unwanted.set()
        return self._billed(answer, self._running())

    def _running(self) -> list[int]:
        return [i for i, b in self._begun.items() if i not in self._read and not b.done()]

    def _billed(self, answer: Answer, running: Sequence[int]) -> Answer:
        aside = set_aside()
        tokens = dict(answer.tokens)
        for i, begun in self._begun.items():
            if i in self._read:
                continue
            if aside is not None and i in running:
                aside.add(begun)
                continue
            try:
                got, _, _ = begun.result()
            except BaseException:  # stopped (Cancelled) or failed: no answer to read
                log.info("later path %d ended without an answer", i)
                continue
            for key, value in got.tokens.items():
                tokens[key] = tokens.get(key, 0) + value
        self._read |= set(self._begun)
        if tokens == answer.tokens:
            return answer
        return answer.model_copy(update={"tokens": tokens})


def _with_looks(answer: Answer, looked: dict[str, Explored]) -> Answer:
    given = answer.engine if answer.status == "answered" else ""
    left = {engine: found for engine, found in looked.items() if engine != given}
    if not left:
        return answer
    # On the last of its reasons: the one its looks ended in.
    passed = [
        f.model_copy(update={"explored": left.pop(f.engine)}) if f.engine in left else f
        for f in reversed(answer.fallthrough)
    ]
    return answer.model_copy(update={"fallthrough": passed[::-1]})


def _ran(
    path: Path, question: str, seen: KnowledgeSnapshot, periods: tuple[StatedPeriod, ...]
) -> tuple[PathAnswer, str, int]:
    """A later path run over `seen`: its answer, a failure its own (a refusal's code for
    the knowledge past its budget or the model busy, else ""), and its milliseconds. A
    later path failing is reported as its answer, not raised."""
    started = time.monotonic()
    refused = ""
    try:
        got = path.run(question, seen, periods)
        refused = got.failure_code if got.failure_code in UNANSWERED else ""
    except (ContextTooLarge, ModelBusy) as error:
        got, refused = PathAnswer(status="failed", message=str(error)), error.code
    except Exception as error:  # a later path failing is reported, not raised
        log.exception("answer failed")
        got = PathAnswer(status="failed", message=f"{type(error).__name__}: {error}"[:500])
    return got, refused, int((time.monotonic() - started) * 1000)


def _later_doubt(
    question: str,
    path: Path,
    got: PathAnswer,
    cut: list[Note],
    default_scope: list[dict[str, Any]],
    client: Any,
    model_id: str,
    told: list[dict[str, str]] | None = None,
    documents: Sequence[Mapping[str, Any]] = (),
) -> tuple[Fallthrough | None, dict[str, int]]:
    """A later path's answer read against the question as the dialogue settled it (review,
    `told`: the person's answers to what was asked back; `documents`: what the documents
    state of it, as every path was given it), told the default filters its SQL holds
    (default_filter.sql_scope): its doubt, None when it answers, and the review's tokens."""
    from core.query.readings import sql_readings

    verdict, used = review(
        question,
        {
            "path": path.engine,
            **({"sparql": got.source} if got.source else {}),
            **({"rules_applied": r} if (r := rules_applied(got.read)) else {}),
            **({"default_scope": default_scope} if default_scope else {}),
        },
        got.sql,
        # A path's notes are its own words or notes the code made (PathAnswer.notes): the
        # reader reads them all as words (2026-12-06: a coded note left the payload
        # unwritable and the review of 13 to 20 answers a run was skipped).
        [
            *texts([Note.model_validate(n) for n in got.notes]),
            *texts(cut),
            *texts(left_out_said(got.outputs)),
        ],
        got.columns,
        got.rows,
        client=client,
        model_id=model_id,
        told=told,
        readings=sql_readings(got.sql, len(got.columns)),
        documents=documents,
    )
    return (None if verdict.answers else _doubted(path.engine, verdict, got.sql)), used


def _crash(spec_hash: str, spec: QuerySpec, error: Exception) -> PlanCrash:
    """The record of a plan.crash: the spec compiled and the plan's frames it raised in."""
    frames = [
        f"{f.filename.rsplit('/', 1)[-1]}:{f.name}:{f.lineno}"
        for f in traceback.extract_tb(error.__traceback__)
        if "/query/plan/" in f.filename
    ]
    return PlanCrash(
        spec_hash=spec_hash,
        spec=spec,
        error=f"{type(error).__name__}: {error}"[:500],
        frames=frames,
    )


def _asked_after(given: Answer, asking: Clarification) -> Answer:
    """An answer any path gave, turned into the question back `asking` (a cut identifier
    read as a prefix whose rows show several values: partial_ids)."""
    return given.model_copy(
        update={
            "status": "needs_clarification",
            "clarification": asking,
            "message": asking.question,
            "sql": "",
            "sql_pretty": "",
            "source": "",
            "columns": [],
            "column_types": [],
            "rows": [],
            "notes": [],
            "read": None,
        }
    )


def answer(question: str, snapshot: KnowledgeSnapshot, **options: Any) -> Answer:
    """The answer (_answer), said of the data as it is measured, whichever path gave it:
    the dates its words claim as the data's newest or first day are the measured ones
    (data_dates: a sentence claiming another is dropped); a period wholly outside the data
    is not answerable, said in words (period.no_data), never a blank figure or a 0, which
    it is not known to be; and a relative period past the data's newest day is counted
    once more up to that day, said apart and labelled (period.data_clock)."""
    # Whether a relative period past the data's newest day is counted to it too (another
    # pass of the paths): the question runner's, not every caller's (a replay, a test).
    to_the_data = bool(options.pop("count_to_the_data", False))
    # The code's own questions back are said in the question's language (asked_words).
    from core.knowledge.forms import question_language
    from core.query.asked_words import READER

    reader = options.pop("response_language", None) or question_language(
        question, snapshot.base_language
    )
    # The words among `answered` told in the turns before it (the question runner's, as
    # told): in hand to read with, never held to its spec as its own replies are
    # (told_parts.spec_unheld).
    earlier = options.pop("told_earlier", None) or ()
    reading = READER.set(reader)
    # A default the person picked every one of its kind for, asked back of this question
    # (outside_default): lifted on every path, only it.
    from core.query.outside_default import lifting
    from core.query.previous_answer import unanswered_words
    from core.query.stated_scopes import question_read

    try:
        with (
            question_read(),
            told_parts.told_with(
                options.get("answered"),
                [
                    question,
                    # The request before it that got no answer is no turn of the history.
                    *unanswered_words(),
                    *(str(t.get("question", "")) for t in options.get("history") or ()),
                ],
                earlier=earlier,
            ),
            asked_on(options.get("today")),
            lifting(snapshot, question) as (snapshot, chosen_all),
        ):
            given = _rows_said(_answer(question, snapshot, **options))
            given = _outside_asked(snapshot, question, given, bool(options.get("part")))
            if given.status == "answered" and given.sql:
                knowledge_used(given.engine, snapshot, given.sql, given.spec)
            formula_words = (
                formula_question(snapshot, question, given.spec)
                if given.engine == "queryspec" and given.sql
                else question
            )
            if not options.get("part") and not person_words():
                from core.query.month_display import displayed

                given = displayed(given, snapshot, question)
    finally:
        READER.reset(reading)
    if chosen_all and given.status == "answered":
        given = given.model_copy(update={"notes": [*given.notes, *chosen_all]})
    # The data's ends are those of the tables the answer read (its period's own column's
    # table among them), not another table's: a model said a detail table's newest day as
    # the header's whose order date the period was on.
    read = {t.id for t in given.read.tables} if given.read is not None else set()
    if given.spec is not None and given.spec.period is not None and given.spec.period.column:
        read.add(given.spec.period.column.table)
    measured = measured_days(snapshot, read or None)
    # What the words claim of the data's ends, as their writers said (said.py).
    claimed = [*given.said, *(given.spec.said if given.spec is not None else [])]

    def checked(text: str) -> str:
        return held_to_days(text, claimed, measured)

    notes = [
        n if n.code != "text" else note("text", text=checked(str(n.params.get("text", ""))))
        for n in given.notes
    ]
    notes = [n for n in notes if n.code != "text" or str(n.params.get("text", "")).strip()]
    message = given.message
    if given.status != "answered" and given.refusal is not None:
        # A refusal said as the screen says it, in the reader's language (refusals.SAID):
        # one the model was to mend in the person's words, never the spec's fields it was
        # sent back with (refusals.PERSON).
        from core.query.refusals import to_person

        message = to_person(given.refusal.code, given.refusal.params, reader) or message
    from core.query.worked_examples import conversation_definitions

    update: dict[str, Any] = {
        "notes": notes,
        "message": _refusal_said(given.status, checked(message), reader),
        # Every model-written text shown is held to the measured days alike: the reason
        # shown beside the answer, its question back.
        "reason_shown": checked(given.reason_shown),
        "conversation_definitions": conversation_definitions(snapshot),
    }

    def made() -> Answer:
        """The answer as `update` makes it, with the documents' definitions it was read
        with when it answered with SQL (definitions_read): what a confirmed case of it is
        held to (application/questions/verified_examples)."""
        sql = update.get("sql", given.sql)
        if update.get("status", given.status) == "answered" and sql:
            held = getattr(snapshot, "_document_definitions", None) or []
            spec = update.get("spec", given.spec)
            update["document_definitions"] = read_with(snapshot, held, formula_words, sql, spec)
            if formula_words != question:
                update["corrected_request"] = formula_words
        from core.query.display_outputs import requested

        found = _read_as(snapshot, _said_of_rows(given.model_copy(update=update)))
        if snapshot._row_view is not None and found.read is not None and found.read.joins:
            from core.query.row_values import join_values_kept

            allowed = {j.id for j in snapshot.joins if join_values_kept(snapshot._row_view, j)}
            found = found.model_copy(update={"read": found.read.with_join_ids(allowed)})
        if found.spec is None or not found.spec.outputs:
            return _with_asked_columns(snapshot, found)
        words = [
            *(str(t.get("question", "")) for t in options.get("history") or ()),
            person_words() or found.question,
        ]
        words.extend(
            told_parts.reply_of(str(a.get("meaning", ""))) for a in options.get("answered") or ()
        )
        return _with_asked_columns(snapshot, requested(found, words))

    if given.clarification is not None:
        update["clarification"] = _clarification_checked(given.clarification, checked)
    if given.spec is not None and (given.spec.reason or given.spec.assumed_terms):
        reason = checked(given.spec.reason)
        assumed = [
            a.model_copy(update={"meaning": checked(a.meaning)}) for a in given.spec.assumed_terms
        ]
        update["spec"] = given.spec.model_copy(update={"reason": reason, "assumed_terms": assumed})
    if given.status == "answered" and not any(n.code in _COVERS for n in notes):
        # A later path's SQL holding a table's date to a range: its cover said as the
        # compiler's is (knowledge.sql.coverage), the one rule.
        notes.extend(_read_cover(snapshot, given))
    empty = next((n for n in notes if n.code in _NO_DATA), None)
    if given.status == "answered" and empty is not None and _none_known(snapshot, given):
        said = [empty.text]
        relative = next((n for n in notes if n.code == "period.relative"), None)
        counted = None
        if to_the_data and empty.code == "period.no_data":
            counted = (
                _to_the_data(question, snapshot, options, given, empty, relative)
                if relative is not None and given.engine == "queryspec"
                else _sql_to_the_data(snapshot, options, given, empty)
            )
        # No figure is known for days the data does not hold: not answerable, in the
        # note's words, on every path (eval No 49: answered with the note alone was
        # graded as an answer), coded as every refusal is and said in the reader's
        # language (refusals.SPEC; BIRD-Interact 2026-12-08: seven English questions
        # were told so in Korean over two full runs). Counted again to the data's newest
        # day, the answer is that figure, said as such: the asked days have none, these
        # are its days.
        from core.query.refusals import to_person

        refused = _refusal(empty.code, empty.params)
        message = to_person(refused.code, refused.params, reader) or " ".join(said)
        update |= {"status": "not_answerable", "rows": [], "message": message, "refusal": refused}
        if counted is not None:
            # The recount is the answer: its SQL, read, columns and rows (its SQL run
            # gives its rows); the first reading, over days the data does not hold, is
            # kept as a fall-through. Said on what basis it counted.
            notes = [n for n in notes if n.code not in _STALE_ON_RECOUNT]
            notes += [counted.basis, counted.note]
            reason = update.get("spec", given.spec).reason if given.spec is not None else ""
            update |= {
                "status": "answered",
                "refusal": None,
                "total_rows": None,
                # The recount's SQL is the code's, no reading's as its writer wrote it.
                "written": None,
                "sql": counted.sql,
                "sql_pretty": _pretty(counted.sql),
                "read": counted.read,
                "columns": counted.columns,
                "column_types": counted.column_types,
                "column_schema": counted.column_schema,
                "rows": counted.rows,
                "message": (
                    f"{counted.basis.text} {counted.note.params['figure']}입니다. {empty.text}"
                ),
                "notes": _off_the_recount(notes, claimed, counted),
                "fallthrough": [
                    *given.fallthrough,
                    Fallthrough(
                        engine=given.engine,
                        kind="period.data_clock",
                        reason=empty.text,
                        sql=given.sql,
                    ),
                ],
            }
            if given.spec is not None:
                current = update.get("spec", given.spec)
                # Its days are those counted: a question after it is asked of them, never of
                # days the data does not hold (2026-12-28: "which three had the most?" after
                # such an answer was, and found none).
                days = (
                    {"period": _on_counted_days(current.period, counted)}
                    if given.engine == "queryspec" and current.period is not None
                    else {}
                )
                update["spec"] = current.model_copy(
                    update={
                        **days,
                        "reason": _off_the_days(reason, claimed, counted),
                        "assumed_terms": [
                            # A meaning is what the word is read as: kept whole where
                            # nothing of it is left (the person confirms it as a term).
                            a.model_copy(
                                update={
                                    "meaning": _off_the_days(a.meaning, claimed, counted)
                                    or a.meaning
                                }
                            )
                            for a in current.assumed_terms
                        ],
                    }
                )
            # The reason shown beside it (written for the first reading) held to the
            # recount: its sentences of the first reading's days or outcome dropped.
            update["reason_shown"] = _off_the_days(
                update.get("reason_shown", given.reason_shown), claimed, counted
            )
            recounted = made()
            recounted._ran = counted.ran
            return recounted
        update["notes"] = notes
    return made()


def _refusal_said(status: str, message: str, language: str | None = None) -> str:
    """A refusal's words, never none: a path that refused or failed without saying why (a
    question back already settled asked again, a plan-only hold of an answer that said
    nothing, a claim the measured days took out whole) is said refused in the reader's
    language. Any other answer's words as they are."""
    if status not in ("not_answerable", "failed") or message.strip():
        return message
    kind = "path_failed" if status == "failed" else "refused_not_answerable"
    return asked_sentence(kind, options="", language=language)


def _read_as(snapshot: KnowledgeSnapshot, found: Answer) -> Answer:
    """The answer with how each of its columns reads (readings.py): a spec's by its
    measures, another path's by its SQL, with any supported monetary display."""
    from core.query.money_display import usd_columns, with_usd
    from core.query.readings import spec_readings, sql_readings

    if found.status != "answered" or not found.columns:
        return found
    if found.engine == "queryspec" and found.spec is not None and found.spec.measures:
        readings = spec_readings(snapshot, found.spec, found.columns)
    else:
        readings = sql_readings(found.sql, len(found.columns))
    dollars = usd_columns(snapshot, found.sql, found.columns)
    if "percent" not in readings and "percentage_points" not in readings and not dollars:
        return found
    return found.model_copy(
        update={"column_readings": with_usd(readings, len(found.columns), dollars)}
    )


def _with_asked_columns(snapshot: KnowledgeSnapshot, found: Answer) -> Answer:
    """The answer with which of its columns the question asks for, as its writer recorded it: the
    spec's, or that of the later path that answered. And with what heads those a SPARQL named."""
    if found.status != "answered":
        return found.model_copy(update={"asked_columns": []})
    own = found.spec.outputs if found.spec is not None else []
    outputs = own if found.engine == "queryspec" else found._outputs
    headings: dict[str, str] = {}
    if found.engine == "ontop":
        headings = headed(snapshot, found.sql, found.columns, outputs, found._headings)
    asked_for = asked_outputs.asked_at(outputs, found.columns)
    return found.model_copy(update={"asked_columns": asked_for, "headings": headings})


def _clarification_checked(asked: Clarification, checked: Callable[[str], str]) -> Clarification:
    """A question back's words held to the measured days (data_dates.held_to_days)."""
    options = [o.model_copy(update={"description": checked(o.description)}) for o in asked.options]
    return asked.model_copy(update={"question": checked(asked.question), "options": options})


def _said_of_rows(found: Answer) -> Answer:
    """The answer's words held to its rows (result_claims): a clause saying its rows may
    repeat beside rows none of which does, distinct beside repeated ones, or another
    number of rows, dropped."""
    from core.query.result_claims import held_to_rows

    if found.status != "answered" or not found.rows:
        return found
    whole = not any(n.code in TRUNCATED for n in found.notes)
    said = [*found.said, *(found.spec.said if found.spec is not None else [])]

    def held(text: str) -> str:
        # Of rows cut at those shown, their number is never said as how many there are.
        return held_to_rows(text, said, found.rows, whole=whole, total=found.total_rows)

    notes = []
    for n in found.notes:
        if n.code == "text":
            text = held(str(n.params.get("text", "")))
            if not text.strip():
                continue
            n = note("text", text=text)
        notes.append(n)
    update: dict[str, Any] = {
        "notes": notes,
        "reason_shown": held(found.reason_shown),
        "message": held(found.message),
    }
    if found.spec is not None and (found.spec.reason or found.spec.assumed_terms):
        assumed = [
            a.model_copy(update={"meaning": held(a.meaning) or a.meaning})
            for a in found.spec.assumed_terms
        ]
        update["spec"] = found.spec.model_copy(
            update={"reason": held(found.spec.reason), "assumed_terms": assumed}
        )
    return found.model_copy(update=update)


# A recount's answer drops what was said of the first reading's days alone.
_STALE_ON_RECOUNT = {"period.relative", "empty.after_newest"}


@dataclass(frozen=True)
class _Recount:
    """An answer counted once more to the data's newest day: what it is shown as."""

    note: Note
    basis: Note
    sql: str
    read: Any
    columns: list[str]
    column_types: list[str]
    rows: list[list[str | None]]
    start: date
    end: date
    column_schema: ColumnSchema | None = None
    # As it ran, where `sql` is not that (Answer._ran).
    ran: str = ""


def _on_counted_days(period: Period, counted: _Recount) -> Period:
    """The days a recount counted, on the date `period` was read on, quoting no words: the
    question's are of the days it asked."""
    return Period(start=counted.start, end=counted.end, column=period.column)


def _pretty(sql: str) -> str:
    try:
        return sqlglot.parse_one(sql, dialect="trino").sql(dialect="trino", pretty=True)
    except UNREAD:
        return sql


_ISO_DAY = re.compile(r"(?<!\d)(\d{4}-\d{2}-\d{2})(?!\d)")


def _off_the_days(text: str, said: Sequence[Said], counted: _Recount) -> str:
    """`text` (the model's reason, written for the first reading's days) without the
    sentences that name a day outside the recount's, or that its writer said are of the
    first reading's outcome (`said`, first_reading: its days counted from today, no data,
    a figure that may be 0): claims the rows it shows do not hold."""
    first = [s for s in quoted_in(text, said) if s.kind == "first_reading"]
    text = without_sentences(text, first) if first else text

    def of_another_day(sentence: str) -> bool:
        for found in _ISO_DAY.findall(sentence):
            try:
                day = date.fromisoformat(found)
            except ValueError:
                continue
            if not counted.start <= day <= counted.end:
                return True
        return False

    return without(text, of_another_day)


def _off_the_recount(notes: list[Note], said: Sequence[Said], counted: _Recount) -> list[Note]:
    """The model's text notes held to the recount's days (_off_the_days); one left empty
    is dropped."""
    out = []
    for n in notes:
        if n.code == "text":
            text = _off_the_days(str(n.params.get("text", "")), said, counted)
            if not text:
                continue
            n = note("text", text=text)
        out.append(n)
    return out


def _none_known(snapshot: KnowledgeSnapshot, given: Answer) -> bool:
    """Whether no figure of the answer is known: decided per figure. A figure of a table
    that holds its period (another table's, a shifted period's) has its value; a figure
    of none is blank (the compiler's NULL), or a 0 a later path's SQL counted over days
    its table does not hold. Only when every figure is so is the answer its no-data
    words alone; else its rows stay beside the note."""
    from core.knowledge.sql import coverage, table_cover

    if given.engine == "queryspec" and given.spec is not None:
        width = len(given.spec.measures)
        if not width:
            # Rows listed, no figure: they are what the data holds, never blank figures.
            return not given.rows
        return all(v in (None, "") for row in given.rows for v in row[-width:])
    ranges = _read_ranges(snapshot, given)
    if not ranges:
        return True  # the path's own period said no data: its figures are of it
    tables = {t.id: t for t in snapshot.tables}
    return all(
        (
            c := coverage(
                r.start, r.end, table_cover(tables[r.table])[1], table_cover(tables[r.table])[0]
            )
        )
        is not None
        and c[0] in _NO_DATA
        for r in ranges
    )


def _clock_columns(snapshot: KnowledgeSnapshot, table: Any) -> set[str]:
    """The columns a table's cover (table_cover) is measured on: its dated partition's
    keys when it has one, else the one column its newest day is measured on
    (days.clock_column). A range on another date of its rows (a licence's expiry) is no
    period of its data: never judged against that cover (a metric counting by the expiry
    would make it a second axis)."""
    from core.knowledge.days import clock_column

    if table.latest_partition and table.temporal_partition_keys:
        return set(table.temporal_partition_keys)
    column = clock_column(snapshot.metrics, table)
    return {column} if column else set()


@dataclass(frozen=True)
class _ReadRange:
    """A plain date range a path's SQL put on a table's time column (its read)."""

    table: str
    column: str
    start: date
    end: date
    # The literals the SQL compares the column with, as written.
    low: str
    high: str


def _read_ranges(snapshot: KnowledgeSnapshot, given: Answer) -> list[_ReadRange]:
    """The date ranges of the read on a time column of a table the knowledge has: a
    lower and an upper bound, each one literal."""
    from datetime import timedelta

    if given.read is None:
        return []
    bounds: dict[tuple[str, str], dict[str, tuple[date, str]]] = {}
    for f in given.read.filters:
        if f.op not in (">=", ">", "<", "<=") or len(f.values) != 1:
            continue
        literal = str(f.values[0])
        try:
            day = date.fromisoformat(literal[:10])
        except ValueError:
            continue
        side = bounds.setdefault((f.table, f.column), {})
        if f.op in (">=", ">"):
            side["low"] = (day, literal)
        else:
            # "< next midnight" holds the day before; "<= day" holds the day.
            whole = f.op == "<" and literal[10:].strip(" T0:.") == ""
            side["high"] = (day - timedelta(days=1) if whole else day, literal)
    tables = {t.id: t for t in snapshot.tables}
    found = []
    for (table_id, column), side in bounds.items():
        table = tables.get(table_id)
        if table is None or "low" not in side or "high" not in side:
            continue
        if column in _clock_columns(snapshot, table):
            (start, low), (end, high) = side["low"], side["high"]
            found.append(_ReadRange(table_id, column, start, end, low, high))
    return found


def _read_cover(snapshot: KnowledgeSnapshot, given: Answer) -> list[Note]:
    """What a path's SQL (its read: the conditions it put on each table) says of the
    data's cover: a date range on a table's time column wholly before its first day or
    after its newest (period.no_data_before, period.no_data). One note at most."""
    from core.knowledge.sql import coverage, table_cover

    tables = {t.id: t for t in snapshot.tables}
    for r in _read_ranges(snapshot, given):
        since, until = table_cover(tables[r.table])
        covered = coverage(r.start, r.end, until, since)
        if covered is not None and covered[0] in _NO_DATA:
            return [note(covered[0], **covered[1])]
    return []


def _day_label(snapshot: KnowledgeSnapshot, table_id: str, column: str) -> str:
    """The time column's name as the person reads it (주문일), else its own."""
    table = next((t for t in snapshot.tables if t.id == table_id), None)
    found = next((c for c in table.columns if c.name == column), None) if table else None
    return (found.label if found is not None and found.label else column) or column


def _sql_to_the_data(
    snapshot: KnowledgeSnapshot, options: dict[str, Any], given: Answer, empty: Note
) -> _Recount | None:
    """A later path's SQL run once more with its date range moved to end at the data's
    newest day (the same length), its literals alone rewritten: one figure (a row), said
    as such; else nothing. Only a plain range (two literals the SQL holds once each) on
    a time column whose newest day is measured."""

    from datetime import timedelta

    from core.knowledge.sql import table_cover
    from core.query.relative_days import current_month_anchor

    if current_month_anchor(given.question, snapshot) or (
        given.spec is not None and given.spec.period is not None and given.spec.period.quote
    ):
        return None
    run_sql = options.get("run_sql")
    if run_sql is None or given.engine == "queryspec":
        return None
    newest = date.fromisoformat(str(empty.params["newest"]))
    tables = {t.id: t for t in snapshot.tables}
    for r in _read_ranges(snapshot, given):
        if table_cover(tables[r.table])[1] != newest or r.end <= newest:
            continue
        quoted = [f"'{r.low}'", f"'{r.high}'"]
        if any(given.sql.count(q) != 1 for q in quoted) or r.low == r.high:
            continue
        back = r.end - newest

        def moved(literal: str, back: timedelta = back) -> str:
            day = date.fromisoformat(literal[:10]) - back
            return f"'{day.isoformat()}{literal[10:]}'"

        sql, runs = (
            s.replace(quoted[0], moved(r.low)).replace(quoted[1], moved(r.high))
            for s in (given.sql, given.ran)
        )
        try:
            found = run_sql(r.table, runs)
        except Exception:
            log.exception("answer.data_clock_unread")
            return None
        if len(found.rows) != 1:
            return None
        figure = ", ".join(
            f"{c} {v}" for c, v in zip(given.columns, found.rows[0], strict=False) if v is not None
        )
        if not figure:
            return None
        asked = note("text", text="같은 길이의 기간")
        start, end = r.start - back, newest
        source_id = tables[r.table].source_id
        counted = _Recount(
            note=note(
                "period.data_clock",
                newest=str(newest),
                asked=asked,
                start=str(start),
                end=str(end),
                figure=figure,
            ),
            basis=note(
                "period.counted_to_data",
                column=next(
                    (
                        f.column_label
                        for f in (given.read.filters if given.read is not None else [])
                        if (f.table, f.column) == (r.table, r.column) and f.column_label
                    ),
                    _day_label(snapshot, r.table, r.column),
                ),
                newest=str(newest),
                asked=asked,
                start=str(start),
                end=str(end),
            ),
            sql=sql,
            read=answer_read(snapshot, sql, None, source_id=source_id),
            columns=list(given.columns),
            column_types=list(given.column_types),
            # Only literals changed in this recount. A displayed layout that differs
            # from the newly read raw output cannot carry its old metadata.
            column_schema=(
                read_schema(given.columns, given.column_schema)
                if list(found.columns) == given.columns
                else None
            ),
            rows=[list(found.rows[0])],
            start=start,
            end=end,
            ran=runs if runs != sql else "",
        )
        if given.engine == "ontop" and counted.column_schema is not None:
            # This recount keeps the proven output layout and changes date literals
            # alone. Connect its final SQL to the original projection decision using
            # hashes, so a private receipt can validate that same production chain.
            with span(
                "answer.columns.recount",
                producer="ontop",
                source_sha256=hashlib.sha256(given.source.encode()).hexdigest(),
                old_sql_sha256=hashlib.sha256(given.sql.encode()).hexdigest(),
                new_sql_sha256=hashlib.sha256(sql.encode()).hexdigest(),
                columns_preserved=True,
                schema_preserved=True,
                knowledge_version=snapshot.version,
                reason="date_literals_shifted",
            ):
                pass
        return counted
    return None


def _data_clock(kind: Any, newest: date, question: str) -> tuple[date, date]:
    """The days of relative period `kind` found as if asked the day after the data's
    newest (a period that ends the day before today: yesterday, the last N days), or on
    that day where the period holds today itself (today, this week, this month): ending
    on the newest day either way, never after it."""
    from datetime import timedelta

    from core.query.plan.periods import clock_from, relative_days

    start, end = relative_days(kind, clock_from(kind, newest + timedelta(days=1), question))
    if end > newest:
        start, end = relative_days(kind, clock_from(kind, newest, question))
    return start, end


def _to_the_data(
    question: str,
    snapshot: KnowledgeSnapshot,
    options: dict[str, Any],
    given: Answer,
    empty: Note,
    relative: Note,
) -> _Recount | None:
    """The answer's own spec counted once more with its relative period found back from
    the data's newest day instead of today, said as such: one figure (a row), else
    nothing. The same spec, compiled and run as it was (no model call: the figure is
    the one asked, over the days the data holds)."""
    from datetime import timedelta

    from core.query.row_policy import certified_sql
    from core.query.spec import RelativePeriod

    spec, run_sql = given.spec, options.get("run_sql")
    if given.engine != "queryspec" or spec is None or spec.period is None or run_sql is None:
        return None
    asked = relative.params.get("asked")
    if not isinstance(asked, Note) or not asked.code.startswith("relative."):
        return None
    from core.query.relative_days import current_month_anchor

    if asked.code == "relative.last_month" and current_month_anchor(question, snapshot):
        return None
    newest = date.fromisoformat(str(empty.params["newest"]))
    try:
        kind = RelativePeriod.model_validate(
            {"relative": asked.code.removeprefix("relative."), **asked.params}
        )
        start, end = _data_clock(kind, newest, question)
    except Exception:
        return None
    shifted = spec.model_copy(
        update={"period": Period(start=start, end=end, column=spec.period.column)}
    )
    # Read in time as the answer was (by_sense: the measures its time sense settled), so
    # the plan consumes the spec as it did.
    reading = by_sense(snapshot, shifted)
    if reading.refused:
        return None
    compiled = _compiled(
        snapshot, reading.spec, question, newest + timedelta(days=1), sense_read=reading.read
    )
    ready = compiled.ready
    if ready is None or any(n.code in _NO_DATA for n in ready.notes):
        return None
    try:
        checked = [ready.checked_sql] if ready.checked_sql else []
        found = run_sql(
            ready.base_table, certified_sql(snapshot, ready.sql, ready.base_table), *checked
        )
        own, _ = ready.rows(found.rows)
    except Exception:
        log.exception("answer.data_clock_unread")
        return None
    if len(own) != 1:
        return None
    columns, column_types, rendered, schema = _render(
        reading.spec, ready, replace(found, rows=own), snapshot
    )
    figure = ", ".join(
        f"{c} {v}" for c, v in zip(columns, rendered[0], strict=False) if v is not None
    )
    if not figure:
        return None
    shown = ready.checked_sql or ready.sql
    read = answer_read(
        snapshot,
        shown,
        [*ready.notes, *ready.basis],
        source_id=snapshot.table(ready.base_table).source_id,
    )
    # The day column it counted on: the period's, else the one its read holds to the days.
    period_column = spec.period.column
    day = (
        _day_label(snapshot, period_column.table, period_column.column)
        if period_column is not None
        else next(
            (
                f.column_label or f.column
                for f in read.filters
                if any(str(v).startswith(str(start)) for v in f.values)
            ),
            "날짜",
        )
    )
    return _Recount(
        note=note(
            "period.data_clock",
            newest=str(newest),
            asked=asked,
            start=str(start),
            end=str(end),
            figure=figure,
        ),
        basis=note(
            "period.counted_to_data",
            column=day,
            newest=str(newest),
            asked=asked,
            start=str(start),
            end=str(end),
        ),
        sql=shown,
        read=read,
        columns=columns,
        column_types=column_types,
        column_schema=schema,
        rows=rendered,
        start=start,
        end=end,
        ran=ready.sql if withheld_defaults.names(reading.spec) else "",
    )
