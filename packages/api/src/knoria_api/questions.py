"""Questions: asked through the API, answered in the worker.

A question takes a model call and an Athena query, often longer than an HTTP request
may last, so POST records it and starts the worker; the client polls GET.
Each question is answered against the knowledge version active when it runs, with
the words its asker taught that still wait for review: a word taught in a
conversation is a pending change for everyone else, applied with others as one
version by an editor.
"""

import contextlib
import json
import logging
import os
import re
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from functools import cache
from typing import Annotated, Any, Protocol
from zoneinfo import ZoneInfo

import boto3
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, StringConstraints
from sqlglot import exp

from knoria_api import cost_metrics, lambdas
from knoria_api.access import Role, require
from knoria_api.analysis import QueryFactory, ScopedQuery, source_query
from knoria_api.analysis_store import profile_path
from knoria_api.artifacts import ArtifactStore
from knoria_api.auth import CurrentPrincipal
from knoria_api.change_store import (
    ChangeRepository,
    InMemoryChangeRepository,
    new_change_set,
)
from knoria_api.csv_warehouse import project_output
from knoria_api.deadlines import PARTS_AT_ONCE, START_FAILED
from knoria_api.evidence import Evidence
from knoria_api.fallthroughs import FallthroughReport, report
from knoria_api.knowledge import Knowledge
from knoria_api.knowledge_store import (
    KnowledgeRepository,
    find_version,
    load_snapshot,
    version_prefix,
)
from knoria_api.paths import Translate, sparql_path
from knoria_api.projects import Repository as ProjectRepo
from knoria_api.question_store import (
    Conversation,
    ConversationRepository,
    KnowledgeAdded,
    OntopRun,
    Question,
    QuestionChanged,
    QuestionRepository,
    TermAnswer,
    update,
)
from knoria_api.settings import get_settings
from knoria_api.small_talk import reply as small_talk_reply
from knoria_api.source_access import copy_output
from knoria_api.source_store import (
    CsvConfig,
    Source,
    SourceRepository,
    WarehouseCopyConfig,
    load_catalog,
)
from knoria_api.verified_store import (
    InMemoryVerifiedRepository,
    VerifiedQuery,
    VerifiedRepository,
    similar,
)
from knoria_core.analysis.athena import QueryFailed, QueryResult, every_row
from knoria_core.analysis.profile import TEMPORAL_PARTITION
from knoria_core.bedrock import question_client
from knoria_core.knowledge.edit import TermAdd, apply_changes
from knoria_core.knowledge.model import KnowledgeSnapshot, TableKnowledge, TermKnowledge
from knoria_core.knowledge.sql import hidden_rule_reads, row_rules
from knoria_core.knowledge.steward import Check, MeasureInput, measure
from knoria_core.query import linking
from knoria_core.query.alike_tables import EACH
from knoria_core.query.answer import Answer, answer
from knoria_core.query.compiler.dates import as_day
from knoria_core.query.direct import answer_directly
from knoria_core.query.engines import DEFAULT_ENGINE, SpecEngine, spec_engine
from knoria_core.query.evaluate import NotReadOnly, read_only_tables
from knoria_core.query.firewall import (
    EVERYTHING,
    DataScope,
    Refused,
    guard_sql,
    source_columns,
    visible,
)
from knoria_core.query.notes import note
from knoria_core.query.path import Fallthrough, Path, PathAnswer, PathRun, StatedPeriod
from knoria_core.query.plan.shadow import OFF, PlanUse
from knoria_core.query.row_cap import at_most
from knoria_core.query.shapes import merge_shapes
from knoria_core.query.spec import ROWS_SHOWN
from knoria_core.query.terms import (
    term_from_assumption,
    term_from_option,
    term_from_text,
)
from knoria_core.sources import scope_policy
from knoria_core.sources.athena_glue import AthenaGlueConfig
from knoria_core.sqltree import all_of, any_of, cast, fragment, render, string, subquery
from knoria_core.sqltree import column as col
from knoria_core.sqltree import table as table_ref

# Who runs each AWS call made here (packages/api/tests/test_aws_calls.py): worker, api,
# steward, customer (in a customer's session), none (a name the scan matches, not a call).
RUNS_AS = {
    "LambdaQuestionStarter": ("api",),
}


log = logging.getLogger(__name__)
# An answer's write, read again as often as others write between: the paths it took
# cost more than waiting (a person's edit reads again the store's three times).
FINISH_TRIES = 6

# How many answers to one question's clarifications are followed back.
_MOST_REPLIES = 6

# Relative dates ("어제") are the users' days.
LOCAL_ZONE = ZoneInfo("Asia/Seoul")


def history_of(turns: list[Question], question: Question) -> list[dict[str, str]]:
    """The conversation's turns before `question` it is read in the light of, the last
    four answered or clarified: a turn that says nothing is left out, since the model
    refuses a request holding an empty text block."""
    return [
        turn
        for q in turns
        if q.asked_at < question.asked_at and q.status in {"answered", "clarified"}
        for turn in [{"question": q.question, "summary": _summary(q)}]
        if turn["summary"].strip() and turn["question"].strip()
    ][-4:]


def chosen_of(turns: list[Question], question: Question) -> list[str]:
    """The tables the person picked, oldest first, answering a choice asked back earlier in
    this conversation (an option referring to one table): a later question naming no
    member of that family is answered from it (alike_tables.family_choice), said so.
    Conversation state, never knowledge; and only a table of the view the question is
    read with is ever taken (the snapshot is the person's)."""
    asked = {q.id: q for q in turns}
    found: list[str] = []
    for q in sorted(turns, key=lambda t: t.asked_at):
        reply = q.term_answer
        if q.asked_at > question.asked_at or reply is None or reply.option is None:
            continue
        before = asked.get(reply.question_id)
        clarification = before.answer.clarification if before and before.answer else None
        if clarification is None or clarification.kind != "choice":
            continue
        if not 0 <= reply.option < len(clarification.options):
            continue
        tables = [r.table for r in clarification.options[reply.option].refers if r.table]
        if len(tables) == 1:
            found.append(tables[0])
        elif tables:
            # "범위마다 따로 보기": every member apart (alike_tables.EACH).
            found.append(EACH + ",".join(sorted(tables)))
    return found


def _summary(question: Question) -> str:
    """What an earlier turn answered, for reading the next question in its light."""
    found = question.answer
    if found is None or found.spec is None:
        # A turn with no spec (a later path's answer, a clarified one): its words, else what
        # it showed; "" when it said nothing, and the turn is left out (_earlier).
        said = (found.message if found else question.error).strip()
        if said or found is None:
            return said
        shown = (
            f"답: 컬럼 {', '.join(found.columns)} / {len(found.rows)}행" if found.columns else ""
        )
        return shown
    spec = found.spec
    parts = [
        "측정: " + ", ".join(m.label for m in spec.measures),
        *(["기준: " + ", ".join(d.label for d in spec.dimensions)] if spec.dimensions else []),
        *([f"기간: {spec.period.start}~{spec.period.end}"] if spec.period else []),
        *([f"가정: {spec.reason}"] if spec.reason else []),
    ]
    return " / ".join(parts)


class TablePin(BaseModel):
    """A table's newest data as a question read it: its dated partition, its newest day,
    and why its newest day was not measured (too large, no profile says its size)."""

    latest_partition: dict[str, str] = {}
    newest_date: str | None = None
    too_large: int | None = None
    unsized: bool = False


class Pins(BaseModel):
    """The data clock a question was answered on: the day relative dates count from, and
    the newest data of each table it read. Kept with an evaluation's case, a replay reads
    exactly these."""

    today: date
    tables: dict[str, TablePin] = {}

    def only(self, tables: set[str]) -> Pins:
        return self.model_copy(
            update={"tables": {t: p for t, p in self.tables.items() if t in tables}}
        )

    def unmeasured(self) -> dict[str, dict[str, Any]]:
        """As `_newest` says it, for the notes of an answer read with these pins."""
        return {
            t: {"too_large": p.too_large} if p.too_large else {"unsized": True}
            for t, p in self.tables.items()
            if p.too_large or p.unsized
        }


def tables_read(sql: str) -> set[str]:
    """The tables (database.table) `sql` reads; none when there is no SQL to read."""
    try:
        return read_only_tables(sql) if sql else set()
    except NotReadOnly:
        return set()


def pinned(snapshot: KnowledgeSnapshot, pins: Pins) -> KnowledgeSnapshot:
    """`snapshot` with the pinned tables' newest data exactly as pinned; a table not
    pinned is as the knowledge holds it."""
    tables = [
        t.model_copy(
            update={
                "latest_partition": pins.tables[t.id].latest_partition,
                "newest_date": pins.tables[t.id].newest_date,
            }
        )
        if t.id in pins.tables
        else t
        for t in snapshot.tables
    ]
    return snapshot.model_copy(update={"tables": tables})


def readable_under(snapshot: KnowledgeSnapshot, scope: DataScope) -> set[str]:
    """What a scoped person's session policy lets them read: their tables, and what the
    rules they cannot see read for them; every table for a person with no table scope."""
    if scope.tables is None:
        return {t.id for t in snapshot.tables}
    return set(scope.tables) | set(hidden_rule_reads(snapshot))


def later_sql(sql: str) -> str:
    """SQL a path after the QuerySpec wrote, as it runs: it reads what it says, so one row
    beyond those shown, and the answer says it was cut only when there were more."""
    return at_most(sql, ROWS_SHOWN + 1)


# A table the engine refused under a scope's session policy, as Athena says it: named as
# not there (TABLE_NOT_FOUND), and said to the person as outside their scope when it is.
OUT_OF_SCOPE = "source.out_of_scope"
# The table Athena says is not there: [catalog.]database.table, quoted or not.
_NOT_THERE = re.compile(r"Table '?(?:[\w-]+\.)?([\w-]+\.[\w-]+)'? does not exist", re.I)

# A later path starts only this long after the question began to be answered: one more
# model call's every try (bedrock.QUESTION_CONFIG) still fits in the worker's 900 s.
LATER_PATHS_BY = 480

# A linked question's statuses that may be its tables' fault: linked once more, wider.
_LINKING_MISSES = {"not_answerable", "needs_clarification", "failed"}


@dataclass
class QuestionRunner:
    questions: QuestionRepository
    knowledge: KnowledgeRepository
    artifacts: ArtifactStore
    sources: SourceRepository
    model_id: str
    model_client: Callable[[], Any] = question_client
    query_factory: QueryFactory = source_query
    # A scoped person's SQL is run in a session held to their tables by the engine
    # (knoria_core.sources.scope_policy): our firewall's check, and AWS's beside it.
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
    # Questions answered and confirmed, with their SQL: examples for SQL the model writes.
    verified: VerifiedRepository = field(default_factory=InMemoryVerifiedRepository)
    # Whether a question the earlier paths cannot answer goes on to SQL the model writes.
    direct: bool = True
    # Whether an answer the QuerySpec gave is read once more against its question.
    review: bool = True
    # Who writes the QuerySpec (knoria_core.query.engines).
    spec_engine: str = DEFAULT_ENGINE
    # Whether a question asking independent computations is answered as its parts
    # (Settings.split_questions); off: it is not answered, its parts named.
    split_questions: bool = False
    # How a part is started as a question of its own (the worker invokes itself); None:
    # answered here (local development and tests).
    start_part: Callable[[Question], None] | None = None
    # The plan compiler beside phase 1: compiled and logged, answering the shapes it
    # switches (knoria_core.query.plan.shadow). Off: phase 1 alone.
    plan: PlanUse = OFF
    # What the documents say about an answer, from the graph; None: no graph here.
    evidence: Evidence | None = None
    # Whether the question's project is not deleted: its answer is not written after it.
    project_open: Callable[[str], bool] = lambda _project: True
    # The knowledge version questions are read with; None: the active one. Another is
    # an operator's (a candidate evaluated before it is promoted): see `at`.
    version: int | None = None

    def at(self, version: int | None) -> QuestionRunner:
        """This runner over knowledge version `version` (None: the active one)."""
        return replace(self, version=version)

    def run(self, event: dict[str, Any]) -> dict[str, Any]:
        question = self.questions.get(event["project_id"], event["question_id"])
        if question is None:
            raise LookupError(f"question {event['question_id']} not found")
        try:
            return self._run(question)
        finally:
            # A part, however its run ended, starts the one PARTS_AT_ONCE after it: the
            # line goes on (not in a deleted project).
            if question.parent_id and self.project_open(question.project_id):
                self._next_part(question)

    def _run(self, question: Question) -> dict[str, Any]:
        if question.status != "running":
            # Delivered again (an async invoke is at least once), or read past its deadline
            # after waiting in Lambda's queue: answered once, or not at all.
            return {"status": question.status}
        # Its deadline counts from now (deadlines.py): read within it, it is not past.
        begun = datetime.now(UTC)
        started = update(
            self.questions,
            question.project_id,
            question.id,
            lambda q: q.model_copy(update={"started_at": begun}) if q.status == "running" else None,
        )
        if started is None:
            return {"status": "skipped"}  # no longer running: another write settled it
        question = started
        try:
            finished = self._answer(question)
        except Exception as error:
            log.exception("run failed")
            # Recorded, not raised: a retried question would run its query twice.
            finished = {"status": "failed", "error": str(error)[:1000]}
        # What the answer's step owns, and nothing else: what the person did meanwhile
        # (remembered, confirmed, compared) is theirs, read again as it is.
        finished |= {"finished_at": datetime.now(UTC), "stage": "", "step": "", "tried": []}
        said = finished.get("answer")
        if isinstance(said, Answer):
            # Spent whether or not it is kept: said once, by the path that answered.
            cost_metrics.question(said.tokens, said.engine if said.status == "answered" else "")
        if not self.project_open(question.project_id):
            log.info("question.project_deleted")  # deleted while it was answered
            return {"status": "skipped"}
        parts = self._parts(question, said) if finished["status"] == "split" and said else []
        if parts:
            finished["parts"] = [p.id for p in parts]
        try:
            self._finish(question, finished)
        except QuestionChanged:
            self._drop_parts(parts, "question.finish_lost")
            return {"status": "lost"}  # said by _finish: question.finish_lost
        except Exception as error:
            # An answer that cannot be kept leaves the question failed, not running.
            log.exception("answer not stored")
            finished = {
                "status": "failed",
                "error": f"답을 저장하지 못했습니다: {error}"[:1000],
                "finished_at": finished["finished_at"],
                "stage": "",
                "step": "",
                "tried": [],
            }
            self._finish(question, finished)
            self._drop_parts(parts, finished["error"])
            parts = []
        # The first parts start now; each part, done, starts the one PARTS_AT_ONCE after it.
        for part in parts[:PARTS_AT_ONCE]:
            self._start_part(part)
        return {"status": finished["status"]}

    def _parts(self, question: Question, answer: Answer) -> list[Question]:
        """The questions a split question asks, written before it (each held by the
        conversation in the same write): asked at its time, in its conversation, by its
        person. Each is new: its first write names no rev (none is stored)."""
        found = []
        for text in answer.parts:
            part = Question(
                id=_new_id("question"),
                project_id=question.project_id,
                conversation_id=question.conversation_id,
                question=text,
                asked_by=question.asked_by,
                asked_at=question.asked_at,
                status="running",
                parent_id=question.id,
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

    def _next_part(self, part: Question) -> None:
        """The part PARTS_AT_ONCE after this one, started: each waiting part has one part
        before it in the line to start it, and a part started twice is not (_start_part)."""
        try:
            parent = self.questions.get(part.project_id, part.parent_id)
            if parent is None or part.id not in parent.parts:
                return
            at = parent.parts.index(part.id) + PARTS_AT_ONCE
            if at < len(parent.parts):
                waiting = self.questions.get(part.project_id, parent.parts[at])
                if waiting is not None:
                    self._start_part(waiting)
        except Exception:
            # Its own answer is kept; the part after it is read failed past its deadline.
            log.exception("question.next_part_failed question=%s", part.id)

    def _start_part(self, part: Question) -> None:
        """A part answered as a question of its own: in its own worker run where there is
        one (start_part), each with a question's time; here, before this returns. Handed
        on once: the part is claimed with the time it was handed (its deadline counts from
        it) while it waits, so a second hand (a run delivered again) finds it claimed."""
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
            if self.start_part is not None:
                self.start_part(claimed)
            else:
                self.run({"project_id": part.project_id, "question_id": part.id})
        except Exception:
            log.exception("question.part_start_failed question=%s", part.id)
            self._drop_parts([claimed], START_FAILED)
            self._next_part(claimed)  # the line goes on past it

    def _finish(self, question: Question, finished: dict[str, Any]) -> None:
        """The answer's own fields written over the question as it is now: read again as
        often as others write between (FINISH_TRIES), for an answer costs its paths to
        compute again. Not written in the end: said, never dropped in silence."""
        try:
            update(
                self.questions,
                question.project_id,
                question.id,
                lambda q: q.model_copy(update=finished),
                tries=FINISH_TRIES,
            )
        except QuestionChanged:
            log.error("question.finish_lost question=%s", question.id)
            raise

    def _answer(self, question: Question) -> dict[str, Any]:
        """The fields the answer sets, computed for `question`."""
        snapshot = self.snapshot(question.project_id, question.asked_by)
        added = applied = None
        answered: list[TermKnowledge] = []
        if question.term_answer:
            snapshot, found, answered = self._learn(question, snapshot)
            if question.term_answer.remember:
                added = self.learn(snapshot, found)
            else:
                applied = KnowledgeAdded(term=found.term, meaning=found.meaning)
        turns = self.questions.in_conversation(question.project_id, question.conversation_id)
        earlier = history_of(turns, question)
        # A member of a family the person picked earlier in the conversation (a choice
        # asked back): kept for the questions after it that name none.
        chosen = chosen_of(turns, question)
        scope = self.scopes(question.project_id, question.asked_by)

        # The path now trying and its step, for the person watching the question run, and
        # the paths tried before it that did not answer.
        live: dict[str, Any] = {"stage": "", "step": "", "tried": []}

        def shown() -> None:
            # The path and step alone, read again once: a step seen late is no loss.
            try:
                update(
                    self.questions,
                    question.project_id,
                    question.id,
                    lambda q: q.model_copy(update=live),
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
            shown()

        def on_step(step: str) -> None:
            live["step"] = step
            shown()

        result = self.ask(
            question.project_id,
            question.question,
            snapshot,
            earlier,
            scope,
            answered=[{"term": t.term, "meaning": t.meaning} for t in answered],
            later=self.later(question.project_id, scope, earlier),
            on_path=on_path,
            on_step=on_step,
            # A part reads the day its question was asked on, and is not split again.
            today=question.asked_at.astimezone(LOCAL_ZONE).date() if question.parent_id else None,
            split=self.split_questions and not question.parent_id,
            part=bool(question.parent_id),
            chosen=chosen,
        )
        # The question as the spec read it (its words, the instances it picked), whichever
        # path wrote the SQL: what the documents say is most wanted where the paths differ.
        # Documents describe every table: a member kept to part of the data is not shown them.
        whole = scope == EVERYTHING
        if self.evidence and whole and result.status == "answered" and result.spec is not None:
            result.evidence = self.evidence(question.project_id, snapshot, result.spec)
        return {
            "status": result.status,
            "answer": result,
            "error": result.message,
            "knowledge_added": added,
            "applied_answer": applied,
        }

    def _replies(self, question: Question) -> list[tuple[Question, Question]]:
        """The answers given to this question's clarifications, oldest first: each as
        (the question asked again with it, the one that asked)."""
        chain: list[tuple[Question, Question]] = []
        current = question
        while current.term_answer and len(chain) < _MOST_REPLIES:
            asked = self.questions.get(current.project_id, current.term_answer.question_id)
            if asked is None:
                break
            chain.append((current, asked))
            current = asked
        return chain[::-1]

    def _term(
        self, holder: Question, asked: Question, snapshot: KnowledgeSnapshot, *, now: bool
    ) -> TermKnowledge | None:
        """One answer read as a term. An earlier one read in words is taken as it was
        read then, not read again."""
        reply = holder.term_answer
        clarification = asked.answer.clarification if asked.answer else None
        if reply is None or clarification is None:
            return None
        source = f"conversation:{holder.conversation_id}"
        if reply.option is not None and 0 <= reply.option < len(clarification.options):
            return term_from_option(
                clarification,
                clarification.options[reply.option],
                source=source,
                added_by=holder.asked_by,
            )
        if now:
            return term_from_text(
                clarification,
                reply.text or "",
                snapshot,
                self.model_client(),
                self.model_id,
                source=source,
                added_by=holder.asked_by,
            )
        kept = holder.applied_answer or holder.knowledge_added
        if kept is None:
            return None
        return TermKnowledge(
            term=kept.term,
            meaning=kept.meaning,
            source=source,
            added_by=holder.asked_by,
            added_at=holder.asked_at,
        )

    def _learn(
        self, question: Question, snapshot: KnowledgeSnapshot
    ) -> tuple[KnowledgeSnapshot, TermKnowledge, list[TermKnowledge]]:
        """The user's answers to this question's clarifications, read as terms: the
        knowledge this question is answered with. Answers about one word add up (the
        game, then which of its patches). Whether the newest is kept is the caller's to
        decide; it is returned alone, with every word as answered."""
        terms: dict[str, TermKnowledge] = {}
        found: TermKnowledge | None = None
        for holder, asked in self._replies(question):
            now = holder is question
            term = self._term(holder, asked, snapshot, now=now)
            if term is None:
                if now:
                    raise LookupError("되물은 질문을 찾을 수 없습니다.")
                continue
            if now:
                found = term
            before = terms.get(term.term)
            if before:
                term = term.model_copy(
                    update={
                        "meaning": f"{before.meaning} · {term.meaning}",
                        "refers": [
                            *before.refers,
                            *(r for r in term.refers if r not in before.refers),
                        ],
                    }
                )
            terms[term.term] = term
        if found is None:
            raise LookupError("되물은 질문을 찾을 수 없습니다.")
        answered = list(terms.values())
        return apply_changes(snapshot, [TermAdd(term=t) for t in answered]), found, answered

    def learn(self, snapshot: KnowledgeSnapshot, term: TermKnowledge) -> KnowledgeAdded:
        """`term` as a pending change: its teacher uses it now, everyone once it is applied."""
        change = new_change_set(
            snapshot.project_id,
            [TermAdd(term=term)],
            title=f"대화에서 배운 용어: {term.term}",
            author=term.added_by,
            base_version=snapshot.version,
            origin=term.source,
        )
        self.changes.put(change)
        return KnowledgeAdded(term=term.term, meaning=term.meaning, change_id=change.id)

    def snapshot(self, project_id: str, user: str | None = None) -> KnowledgeSnapshot:
        """The active knowledge; for `user`, as their scope lets them see it, with the
        words they taught that wait for review."""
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
        snapshot = load_snapshot(self.artifacts, version)
        if user is None:
            return snapshot
        snapshot = visible(snapshot, self.scopes(project_id, user))
        taught = [
            change
            for pending in reversed(self.changes.pending_by(project_id, user))
            for change in pending.changes
            if isinstance(change, TermAdd)
        ]
        return apply_changes(snapshot, taught) if taught else snapshot

    def measure(self, project_id: str, user: str, request: MeasureInput) -> Check:
        """A steward's measurement over the knowledge its person sees."""
        snapshot = self.snapshot(project_id, user)
        scope = self.scopes(project_id, user)
        return measure(snapshot, request, self.sql_runner(project_id, snapshot, scope))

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
    ) -> Answer:
        """`today`: the day relative dates count from; None: today where the users are.
        `engine`: who writes the spec; None: the deployment's (a replay gives one).
        `pins`: the day and each table's newest data to read with, as they were (`pin`):
        nothing is measured, so a spec compiles as it did then."""
        fresh: Callable[[KnowledgeSnapshot], KnowledgeSnapshot] | None = None
        if pins is None:
            # The model reads the newest data as kept; what is due is measured beside it,
            # and the spec's days, its compile and its answer read that (answer's `fresh`):
            # the days are code's, measured, whatever the model was shown.
            kept = self._kept_newest(project_id)
            measured = self._measured_beside(project_id, snapshot, kept)
            if measured is not None:
                fresh = lambda over: _with_newest(over, measured())  # noqa: E731
            snapshot = _with_newest(snapshot, kept)
        else:
            snapshot, newest, today = pinned(snapshot, pins), pins.unmeasured(), pins.today
        client = self.model_client()
        start_by = time.monotonic() + LATER_PATHS_BY

        def asked(over: KnowledgeSnapshot) -> Answer:
            return answer(
                text,
                over,
                client=client,
                model_id=self.model_id,
                engine=engine
                or spec_engine(self.spec_engine, client=client, model_id=self.model_id),
                run_sql=self.sql_runner(project_id, snapshot, scope),
                today=today or datetime.now(LOCAL_ZONE).date(),
                history=history,
                answered=answered,
                later=later,
                on_path=on_path,
                on_step=on_step,
                check=self.review,
                plan=self.plan,
                start_by=start_by,
                split=split,
                part=part,
                chosen=chosen,
                fresh=fresh,
            )

        def unmeasured(found: Answer) -> Answer:
            # An answer that read no data (a reply in words, one asked back, a refusal)
            # says nothing of the newest data: it never waits for it to be measured.
            if not found.sql:
                return found
            if pins is not None:
                return _with_unmeasured(found, snapshot, newest)
            return _with_unmeasured(found, snapshot, measured() if measured else kept)

        if not linking.needed(snapshot):
            return unmeasured(asked(snapshot))
        # Past the target the prompt is the question's tables in full (linking.py): the
        # person's view is what is linked, so no table they may not see is named. A
        # question those tables do not answer is linked once more with twice as many,
        # then said a miss; its answer is compiled and checked on the whole view.
        chosen = linking.link(text, snapshot, client, self.model_id)
        found = asked(linking.linked(snapshot, chosen))
        # What the question cost is every call it made: the tables picked, each answer.
        spent = [chosen.tokens, found.tokens]
        if found.status in _LINKING_MISSES:
            wider = linking.link(text, snapshot, client, self.model_id, most=2 * linking.MOST)
            found = asked(linking.linked(snapshot, wider))
            spent += [wider.tokens, found.tokens]
            if found.status in _LINKING_MISSES:
                said = {"most": wider.most, "status": found.status}
                log.warning("linking.miss %s", json.dumps(said))
                missed = Fallthrough(
                    engine="linking",
                    kind="linking.miss",
                    reason=f"{len(wider.tables)}개 테이블로도 답하지 못했습니다.",
                )
                found = found.model_copy(update={"fallthrough": [*found.fallthrough, missed]})
        tokens = {k: sum(s.get(k, 0) for s in spent) for k in {k for s in spent for k in s}}
        found = found.model_copy(update={"tokens": tokens})
        return unmeasured(found)

    def pin(self, project_id: str, snapshot: KnowledgeSnapshot, today: date | None = None) -> Pins:
        """What a question asked now reads besides its spec and the knowledge: the day
        (`today`, or today where the users are) and each table's newest data, measured
        as a question measures them; with `today` given (an evaluation's case asked on
        that day), none later than it. Given to `ask`, they are what it reads."""
        newest = self._newest(project_id, snapshot)
        seen = _with_newest(snapshot, newest)
        if today is not None:
            # Asked on that day: the data as it stood then, so a later load moves no
            # 어제 (relative dates count from the newest data, not from `today`).
            seen = _as_of(seen, today)
        return Pins(
            today=today or _now().astimezone(LOCAL_ZONE).date(),
            tables={
                t.id: TablePin(
                    latest_partition=t.latest_partition,
                    newest_date=t.newest_date,
                    too_large=newest.get(t.id, {}).get("too_large"),
                    unsized=bool(newest.get(t.id, {}).get("unsized")),
                )
                for t in seen.tables
            },
        )

    def with_newest(self, project_id: str, snapshot: KnowledgeSnapshot) -> KnowledgeSnapshot:
        """`snapshot` with each table's newest data as it is now: a dated table's newest
        partition, another's newest day, measured at most once an hour (NEWEST_TTL) and
        kept beside the project. Only a date no later than today is the newest, and it
        never moves back: not to the one analysed, nor to one older than kept. A dated
        table's oldest partition is read in the same query, as it is now."""
        return _with_newest(snapshot, self._newest(project_id, snapshot))

    def _newest_key(self, project_id: str) -> str:
        # Another version's is kept beside it: the active version's is not measured again
        # for it, nor its tables measured with the active version's.
        return (
            f"projects/{project_id}/knowledge/newest.json"
            if self.version is None
            else f"{version_prefix(project_id, self.version)}/newest.json"
        )

    def _kept_newest(self, project_id: str) -> dict[str, dict[str, Any]]:
        """table -> what was last measured newest of it, as kept, measuring nothing."""
        with contextlib.suppress(Exception):  # not measured yet
            kept: dict[str, dict[str, Any]] = json.loads(
                self.artifacts.get_json(self._newest_key(project_id))
            )["tables"]
            return kept
        return {}

    def _measured_beside(
        self, project_id: str, snapshot: KnowledgeSnapshot, kept: dict[str, dict[str, Any]]
    ) -> Callable[[], dict[str, dict[str, Any]]] | None:
        """The newest data of `snapshot`'s tables measured in a thread of its own, when
        any is due, to be waited for when it is read; None: nothing is due, the kept is
        the newest (2026-10-05: measured before the model was asked, it held a greeting
        5 seconds)."""
        if not any(_due(kept.get(t.id), snapshot.version) for t in snapshot.tables):
            return None
        pool = ThreadPoolExecutor(max_workers=1)
        measuring = pool.submit(self._newest, project_id, snapshot)
        pool.shutdown(wait=False)

        @cache
        def measured() -> dict[str, dict[str, Any]]:
            try:
                return measuring.result()
            except Exception:
                log.warning("newest data of project %s not measured", project_id, exc_info=True)
                return kept

        return measured

    def _newest(self, project_id: str, snapshot: KnowledgeSnapshot) -> dict[str, dict[str, Any]]:
        """table -> what was measured newest of it, for the tables of `snapshot` (the ones
        its question may read), each measured again once stale: by one question at a
        time, the others reading what it measured."""
        key = self._newest_key(project_id)

        def stored() -> dict[str, dict[str, Any]]:
            return self._kept_newest(project_id)

        kept = stored()
        if not any(_due(kept.get(t.id), snapshot.version) for t in snapshot.tables):
            return kept
        with _measuring(project_id):
            kept = stored()  # measured while this question waited
            due = {t.id for t in snapshot.tables if _due(kept.get(t.id), snapshot.version)}
            if not due:
                return kept
            # What profiling each table scanned, as kept for this version of the knowledge.
            profiled = {
                t: e["profiled"]["bytes"]
                for t, e in kept.items()
                if t in due and e.get("profiled", {}).get("version") == snapshot.version
            }
            try:
                measured = self._measure_newest(project_id, due, profiled)
            except Exception:
                log.warning("newest data of project %s not measured", project_id, exc_info=True)
                measured = {t: {"failed": True} for t in due}
            now = _now()
            today = now.astimezone(LOCAL_ZONE).date()
            kept = dict(kept)
            for table in due:
                before, got = kept.get(table, {}), measured.get(table, {})
                entry = {
                    "version": snapshot.version,
                    "measured_at": now.isoformat(),
                    **{
                        k: got[k]
                        for k in ("failed", "scanned_bytes", "too_large", "unsized")
                        if k in got
                    },
                }
                if "profiled_bytes" in got:
                    entry["profiled"] = {
                        "version": snapshot.version,
                        "bytes": got["profiled_bytes"],
                    }
                if day := _newer_day(before.get("date"), got.get("date"), today):
                    entry["date"] = day
                if found := _newer_partition(before.get("partition"), got.get("partition"), today):
                    entry["partition"] = found
                if oldest := _kept_earliest(before.get("earliest"), got.get("earliest"), today):
                    entry["earliest"] = oldest
                # The oldest day: now's, as the oldest partition (it moves either way).
                if first := got.get("earliest_date") or before.get("earliest_date"):
                    entry["earliest_date"] = first
                kept[table] = entry
            with contextlib.suppress(Exception):  # measured again next time
                self.artifacts.put_json(key, json.dumps({"tables": kept}))
            return kept

    def _measure_newest(
        self, project_id: str, only: set[str], profiled: dict[str, int | None]
    ) -> dict[str, dict[str, Any]]:
        """table -> the newest data of each table in `only`: its `partition` or `date`, the
        bytes that scanned, or `failed`. A table with no dated partition is scanned only
        when profiling it scanned no more than NEWEST_DAY_MAX_SCAN (`profiled_bytes`, read
        from its profile unless `profiled` holds it): else `too_large`, or `unsized`
        when no profile says."""
        whole = self.snapshot(project_id)
        run = self.sql_runner(project_id, whole)
        timed = {
            m.table: m.time_column for m in whole.metrics if m.time_column and m.status == "valid"
        }
        today = _now().astimezone(LOCAL_ZONE).date()

        def newest_partition(table: TableKnowledge) -> dict[str, Any]:
            # The newest and the oldest partition the table has now, read from its
            # metadata (the partitions table) in one query: each dated partition ranked
            # by the time it names both ways, the first of either kept. A query the
            # system writes itself, not a person's.
            source = self.sources.get(project_id, table.source_id)
            keys = _dated_keys(table)
            if not keys or source is None:
                return {}
            values = [cast(col(None, k), "VARCHAR") for k in keys]
            digits = [fragment("regexp_replace(:v, '[^0-9]', '')", v=v) for v in values]
            dated = [
                fragment(
                    "regexp_like(:v, :format) AND substr(:d, 1, 8) <= :today",
                    v=v,
                    d=d,
                    format=string(_DATED),
                    today=string(today.strftime("%Y%m%d")),
                )
                for v, d in zip(values, digits, strict=True)
            ]

            def ranked(desc: bool) -> exp.Expr:
                order = [exp.Ordered(this=d.copy(), desc=desc) for d in digits]
                return exp.Window(this=exp.RowNumber(), order=exp.Order(expressions=order))

            partitions = (
                exp.select(
                    *(exp.alias_(v, k, quoted=True) for v, k in zip(values, keys, strict=True)),
                    exp.alias_(ranked(True), _NEWEST_RANK, quoted=True),
                    exp.alias_(ranked(False), _OLDEST_RANK, quoted=True),
                )
                .from_(table_ref(table.database, f"{table.name}$partitions"))
                .where(all_of(dated))
            )
            first = [exp.EQ(this=col(None, r), expression=exp.Literal.number(1)) for r in _RANKS]
            sql = render(
                exp.select(*(col(None, k) for k in keys))
                .from_(subquery(partitions, "p"))
                .where(any_of(first))
            )
            try:
                # Every partition's rank is read: a cut result would name a wrong newest.
                result = every_row(self.query_factory(source, lambda _: None))(sql)
            except Exception as error:
                log.warning(
                    "newest partition of %s not measured (an Iceberg table's $partitions "
                    "holds its keys in a row, not as columns): %s",
                    table.id,
                    error,
                )
                return {"failed": True}
            log.info(
                "newest partition of %s measured: %d bytes scanned", table.id, result.scanned_bytes
            )
            found = [
                tuple(str(v) for v in row)
                for row in result.rows
                if len(row) == len(keys) and all(v is not None for v in row)
            ]
            dated_rows = [r for r in found if _dated_tuple(r, today)]
            newest = max(dated_rows, key=_order, default=None)
            oldest = min(dated_rows, key=_order, default=None)
            return {
                "scanned_bytes": result.scanned_bytes,
                **({"partition": dict(zip(keys, newest, strict=True))} if newest else {}),
                **({"earliest": dict(zip(keys, oldest, strict=True))} if oldest else {}),
            }

        def newest_day(table: TableKnowledge) -> dict[str, Any]:
            column = timed.get(table.id) or next(
                (c.name for c in table.columns if c.role == "time"), None
            )
            if column is None:
                return {}
            size = (
                profiled[table.id] if table.id in profiled else self._profiled_bytes(whole, table)
            )
            if size is None:
                log.info("newest day of %s not measured: no profile says its size", table.id)
                return {"unsized": True, "profiled_bytes": None}
            if size > NEWEST_DAY_MAX_SCAN:
                log.info(
                    "newest day of %s not measured: its profile scanned %d bytes", table.id, size
                )
                return {"too_large": size, "profiled_bytes": size}
            day = as_day(table, column, col(None, column))
            latest = exp.cast(exp.Max(this=day), "VARCHAR", dialect="trino")
            # Its oldest in the same read: where the data's cover begins (§2.3).
            oldest = exp.cast(exp.Min(this=day.copy()), "VARCHAR", dialect="trino")
            sql = render(
                exp.select(exp.alias_(latest, "newest"), exp.alias_(oldest, "earliest"))
                .from_(table_ref(table.database, table.name))
                .where(exp.LTE(this=day.copy(), expression=cast(string(today.isoformat()), "DATE")))
            )
            try:
                result = run(table.id, sql)
            except Exception as error:
                log.warning("newest day of %s not measured: %s", table.id, error)
                return {"failed": True}
            log.info("newest day of %s measured: %d bytes scanned", table.id, result.scanned_bytes)
            row = result.rows[0] if result.rows else []
            found = row[0] if row else None
            first = row[1] if len(row) > 1 else None
            return {
                "scanned_bytes": result.scanned_bytes,
                "profiled_bytes": size,
                **({"date": found} if found else {}),
                **({"earliest_date": first} if first else {}),
            }

        def newest(table: TableKnowledge) -> tuple[str, dict[str, Any]]:
            return table.id, newest_partition(table) if table.latest_partition else newest_day(
                table
            )

        with ThreadPoolExecutor(max_workers=4) as pool:
            return dict(pool.map(newest, [t for t in whole.tables if t.id in only]))

    def _profiled_bytes(self, snapshot: KnowledgeSnapshot, table: TableKnowledge) -> int | None:
        """What profiling `table` scanned: every column it could read, so at least what
        reading one of them again costs. None: no profile of it is kept."""
        for run in snapshot.analysis_runs:
            key = profile_path(
                snapshot.project_id, table.source_id, run, table.database, table.name
            )
            with contextlib.suppress(Exception):  # another source's run
                profile = json.loads(self.artifacts.get_json(key))
                # A profile that failed read nothing of the table: it says no size.
                if profile.get("status") in {"profiled", "partial"}:
                    return int(profile["scanned_bytes"])
                return None
        return None

    def later(
        self,
        project_id: str,
        scope: DataScope,
        history: list[dict[str, str]] | None = None,
        today: date | None = None,
    ) -> list[Path]:
        """The paths after the QuerySpec, each over the person's scope: Ontop where it is
        deployed, then SQL the model writes. `today`: the day relative dates count from
        (an evaluation's run day); None: today where the users are."""
        today = today or datetime.now(LOCAL_ZONE).date()
        run_sql = self.later_runner(project_id, scope)

        def shown(run: PathRun) -> PathRun:
            """The path, its answer showing the SQL as it ran: capped."""

            def answered(
                text: str, snapshot: KnowledgeSnapshot, periods: tuple[StatedPeriod, ...]
            ) -> PathAnswer:
                got = run(text, snapshot, periods)
                return got.model_copy(update={"sql": later_sql(got.sql)}) if got.sql else got

            return answered

        paths = []
        if self.translate is not None:
            ontop = sparql_path(
                project_id=project_id,
                client=self.model_client(),
                model_id=self.model_id,
                today=today,
                translate=self.translate,
                run_sql=run_sql,
            )
            paths.append(Path("ontop", shown(ontop)))
        if self.direct:

            def direct(
                text: str, snapshot: KnowledgeSnapshot, periods: tuple[StatedPeriod, ...]
            ) -> PathAnswer:
                # Examples read only tables SQL written for this person may read.
                seen = {
                    f"{t.database}.{t.name}"
                    for t in snapshot.tables
                    if not row_rules(snapshot, t).hidden
                }
                examples = similar(self.verified.list(project_id), text, seen)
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
                )

            paths.append(Path("direct", shown(direct)))
        return paths

    def later_runner(
        self, project_id: str, scope: DataScope
    ) -> Callable[[KnowledgeSnapshot], Callable[..., QueryResult]]:
        """The runner of SQL the paths after the QuerySpec write (Ontop, the model): over
        the knowledge given, capped to one row beyond those shown (later_sql)."""

        def run_sql(snapshot: KnowledgeSnapshot) -> Callable[..., QueryResult]:
            run = self.sql_runner(project_id, snapshot, scope)

            def limited(table: str, sql: str, *rest: Any, **options: Any) -> QueryResult:
                return run(table, later_sql(sql), *rest, **options)

            return limited

        return run_sql

    def sql_runner(
        self, project_id: str, snapshot: KnowledgeSnapshot, scope: DataScope = EVERYTHING
    ) -> Callable[..., QueryResult]:
        """`run(table, sql)` runs `sql` where the source of `table` lives, if it only
        reads that source's tables and what `scope` lets the person see; stopped past
        `max_scanned_bytes` when given, within the question's own limit. A plan
        (`EXPLAIN <query>`) only with `plan`: a verification's, never SQL a model or a
        steward wrote."""

        def run(
            table: str,
            sql: str,
            checked: str | None = None,
            *,
            max_scanned_bytes: int | None = None,
            plan: bool = False,
        ) -> QueryResult:
            source_id = snapshot.table(table).source_id
            source = self.sources.get(project_id, source_id)
            if source is None:
                raise LookupError(f"{table}의 소스 {source_id}가 없습니다.")
            columns = source_columns(snapshot, source_id)
            read = guard_sql(checked or sql, columns, scope, plan=plan)
            if checked is None and any(row_rules(snapshot, snapshot.table(t)).hidden for t in read):
                # SQL written for this person (by a model, a steward) cannot leave out the
                # rows a rule they may not see excludes: it does not run over that table.
                raise Refused(
                    "볼 수 없는 규칙이 있는 테이블은 직접 쓴 SQL로 읽지 않습니다. "
                    "질문으로 물어 주세요."
                )
            if checked is not None:
                # `checked` is `sql` without the row rules the person may not see: what
                # they asked is theirs to read; the rules may read those columns too.
                guard_sql(sql, *_with_rules(snapshot, source_id, columns, scope), plan=plan)
            if self.scoped_query is not None:
                try:
                    policy = self._scope_policy(source, snapshot, scope)
                except scope_policy.PolicyRefused as error:
                    log.warning("%s source=%s", error.code, source.id)
                    raise Refused(str(error)) from error
                if policy is not None:
                    try:
                        return self.scoped_query(source, policy, max_scanned_bytes)(sql)
                    except QueryFailed as error:
                        # Under the session's policy Athena says a table outside it does
                        # not exist (scope-probe): it is there, and not the person's. One
                        # inside what the policy was built from is missing, as it says.
                        named = _NOT_THERE.search(str(error))
                        if named and named.group(1).lower() not in {
                            t.lower() for t in readable_under(snapshot, scope)
                        }:
                            log.warning("%s source=%s", OUT_OF_SCOPE, source.id)
                            raise Refused(
                                f"[{OUT_OF_SCOPE}] 읽을 수 있는 범위 밖의 테이블입니다."
                            ) from error
                        raise
            if max_scanned_bytes is not None:
                return self.query_factory(source, lambda _: None, max_scanned_bytes)(sql)
            return self.query_factory(source, lambda _: None)(sql)

        return run

    def _scope_policy(
        self, source: Source, snapshot: KnowledgeSnapshot, scope: DataScope
    ) -> str | None:
        """The session policy a scoped person's queries of `source` are held to; None
        for a person with no table scope, or a source the engine cannot hold (not a Glue
        catalog: JDBC, a connector, S3 Tables), which the firewall alone guards.
        PolicyRefused, coded, when the scope cannot be held within what AWS takes."""
        if scope.tables is None:
            return None
        return self.policy_for(source, readable_under(snapshot, scope))

    def policy_for(self, source: Source, readable: set[str]) -> str | None:
        """The session policy a session reading `readable` alone of `source` is held to,
        by its kind (as a scoped person's questions are, and the operator's scope probe);
        None where the engine cannot hold one."""
        if isinstance(source.config, CsvConfig):
            return self._csv_policy(source, readable)
        if isinstance(source.config, WarehouseCopyConfig):
            return self._copy_policy(source, readable)
        if not isinstance(source.config, AthenaGlueConfig):
            return None
        if source.config.connection not in (None, "glue"):
            log.info("scope.engine_unenforced source_kind=%s", source.config.connection)
            return None
        return scope_policy.session_policy(
            account=scope_policy.account_of(source.config.role_arn),
            region=source.config.region,
            workgroup=source.config.workgroup,
            output_location=source.config.output_location,
            readable=readable,
            known=self._located(source),
            captured_at=source.capture.captured_at if source.capture else None,
        )

    def _csv_policy(self, source: Source, readable: set[str]) -> str | None:
        """The policy a scoped member's CSV questions are read under, as the CSV reader
        role (ours); None where no reader is deployed (locally): the firewall's alone."""
        settings = get_settings()
        role = settings.csv_scoped_reader_role_arn
        if not role:
            return None
        return scope_policy.session_policy(
            account=scope_policy.account_of(role),
            region=os.environ.get("AWS_REGION", "ap-northeast-2"),
            workgroup=settings.csv_workgroup,
            output_location=project_output(settings.csv_query_output, source.project_id),
            readable=readable,
            known=self._located(source),
            captured_at=source.capture.captured_at if source.capture else None,
        )

    def _copy_policy(self, source: Source, readable: set[str]) -> str | None:
        """The policy a scoped member's questions of a copied warehouse are read under, as
        the copy reader (ours); None where none is deployed: the firewall's alone."""
        settings = get_settings()
        role = settings.copy_scoped_reader_role_arn
        if not role:
            return None
        return scope_policy.session_policy(
            account=scope_policy.account_of(role),
            region=os.environ.get("AWS_REGION", "ap-northeast-2"),
            workgroup=settings.copy_workgroup,
            output_location=project_output(copy_output(settings), source.project_id),
            readable=readable,
            known=self._located(source),
            captured_at=source.capture.captured_at if source.capture else None,
        )

    def engine_holds(self, project_id: str, sub: str) -> dict[str, str]:
        """For each source, whether the engine holds this member's scope on it: held, a
        refusal's code (their questions of it are refused), or firewall_only (a source
        Glue does not guard). Told to the owner who set the scope."""
        scope = self.scopes(project_id, sub)
        if scope.tables is None:
            return {}
        try:
            view = self.snapshot(project_id, sub)
        except LookupError:  # no knowledge yet: nothing to hold
            return {}
        said: dict[str, str] = {}
        for source in self.sources.list(project_id):
            try:
                held = self._scope_policy(source, view, scope)
            except scope_policy.PolicyRefused as error:
                said[source.id] = error.code
                continue
            said[source.id] = "held" if held is not None else "firewall_only"
        return said

    def _located(self, source: Source) -> list[scope_policy.Located]:
        """Every table the source's last capture found (Glue's list, whole), where its
        data lies: what a database's `*` would match."""
        if source.capture is None:
            return []
        key = source.capture.catalog_key
        if key not in self._places:
            catalog = load_catalog(self.artifacts, key)
            self._places[key] = [
                scope_policy.Located(t.database, t.name, t.location) for t in catalog.tables
            ]
        return self._places[key]


# How long the newest data measured of a project's tables is taken as it is; a
# measurement that failed, only until it is tried again.
NEWEST_TTL = timedelta(hours=1)
NEWEST_RETRY = timedelta(minutes=5)
# A table with no dated partition is read whole for its newest day, once an hour: past
# this (what profiling it scanned), it is not, and an answer reading it says so.
NEWEST_DAY_MAX_SCAN = 10 * 1024**3

# A temporal partition value (profile.py's), as a regular expression Athena reads.
_DATED = TEMPORAL_PARTITION.pattern.replace("\\d", "[0-9]")
# A dated partition's rank by the time it names, newest and oldest first: names no
# catalog column can have ($ is not a character Glue allows in one).
_NEWEST_RANK, _OLDEST_RANK = "$newest", "$oldest"
_RANKS = (_NEWEST_RANK, _OLDEST_RANK)

_measurements: dict[str, threading.Lock] = {}
_measurements_lock = threading.Lock()


def _now() -> datetime:
    return datetime.now(UTC)


def today_here() -> date:
    """Today where the users are, by the clock every question reads (`_now`)."""
    return _now().astimezone(LOCAL_ZONE).date()


def _due(entry: dict[str, Any] | None, version: int) -> bool:
    """Whether a table's newest is to be measured now: never measured, measured for
    another version, an hour ago, or a few minutes after it failed."""
    if not entry or entry.get("version") != version or not entry.get("measured_at"):
        return True
    age = _now() - datetime.fromisoformat(entry["measured_at"])
    return age >= (NEWEST_RETRY if entry.get("failed") else NEWEST_TTL)


def _measuring(project_id: str) -> threading.Lock:
    """The lock one measurement of a project's newest data holds at a time."""
    with _measurements_lock:
        return _measurements.setdefault(project_id, threading.Lock())


def _with_newest(
    snapshot: KnowledgeSnapshot, newest: dict[str, dict[str, Any]]
) -> KnowledgeSnapshot:
    today = _now().astimezone(LOCAL_ZONE).date()
    tables = []
    for table in snapshot.tables:
        entry = newest.get(table.id, {})
        update: dict[str, Any] = {}
        day = entry.get("date")
        if day and _not_after(day, today):
            update["newest_date"] = day
            first = entry.get("earliest_date")
            if first and first <= day:
                update["earliest_date"] = first
        keys = _dated_keys(table)
        found = _partition(entry.get("partition") or {}, keys, today)
        if found and _order(found) > _order([table.latest_partition[k] for k in keys]):
            update["latest_partition"] = {
                **table.latest_partition,
                **dict(zip(keys, found, strict=True)),
            }
        latest = update.get("latest_partition", table.latest_partition)
        oldest = _partition(entry.get("earliest") or {}, keys, today)
        if oldest and _order(oldest) <= _order([latest[k] for k in keys]):
            update["earliest_partition"] = dict(zip(keys, oldest, strict=True))
        tables.append(table.model_copy(update=update) if update else table)
    return snapshot.model_copy(update={"tables": tables})


def _with_unmeasured(
    found: Answer, snapshot: KnowledgeSnapshot, newest: dict[str, dict[str, Any]]
) -> Answer:
    """`found`, saying which table it read had its newest day not measured: too large,
    or of a size no profile says."""
    try:
        read = read_only_tables(found.sql) if found.sql else set()
    except NotReadOnly:
        return found
    said = []
    for table in snapshot.tables:
        entry = newest.get(table.id, {})
        if table.id not in read:
            continue
        name = table.label or table.name
        if entry.get("too_large"):
            size = str(round(entry["too_large"] / 1024**3))
            said.append(note("period.newest_unmeasured", table=name, size=size))
        elif entry.get("unsized"):
            said.append(note("period.newest_unsized", table=name))
    return found.model_copy(update={"notes": [*found.notes, *said]}) if said else found


def _on(value: str, day: date) -> str | None:
    """`day` written as `value` writes a date (2026-07-29, 20260729, 2026.7.29); None for
    a form not one of these."""
    if re.match(r"^\d{4}-\d{2}-\d{2}$", value):
        return day.isoformat()
    if re.match(r"^\d{8}$", value):
        return day.strftime("%Y%m%d")
    if re.match(r"^\d{4}\.\d{1,2}\.\d{1,2}$", value):
        return f"{day.year}.{day.month}.{day.day}"
    return None


def _as_of(snapshot: KnowledgeSnapshot, day: date) -> KnowledgeSnapshot:
    """Each table's newest data as it stood on `day`: a newest partition (of one dated
    key) or newest date later than it is `day` itself, in the table's own form. A form
    not read as a date is left as it is."""
    tables = []
    for table in snapshot.tables:
        update: dict[str, Any] = {}
        keys = _dated_keys(table)
        value = table.latest_partition[keys[0]] if len(keys) == 1 else None
        if value and not _not_after(value, day) and (moved := _on(value, day)) is not None:
            update["latest_partition"] = {**table.latest_partition, keys[0]: moved}
        newest = table.newest_date
        if newest and not _not_after(newest, day) and (moved := _on(newest, day)) is not None:
            update["newest_date"] = moved
        tables.append(table.model_copy(update=update) if update else table)
    return snapshot.model_copy(update={"tables": tables})


def _dated_keys(table: TableKnowledge) -> list[str]:
    return [k for k in table.temporal_partition_keys if k in table.latest_partition]


def _order(values: Sequence[str]) -> tuple[str, ...]:
    """Partition values as the times they name, whether written with separators or not."""
    return tuple(re.sub(r"\D", "", v) for v in values)


def _not_after(value: str, today: date) -> bool:
    """A date or time written with or without separators, no later than `today`."""
    return re.sub(r"\D", "", value)[:8] <= today.strftime("%Y%m%d")


def _dated_tuple(values: Sequence[str], today: date) -> bool:
    return all(TEMPORAL_PARTITION.match(v) and _not_after(v, today) for v in values)


def _partition(kept: dict[str, str], keys: list[str], today: date) -> tuple[str, ...] | None:
    """The partition kept over `keys`, if it names each and is a date no later than today."""
    if not keys or any(k not in kept for k in keys):
        return None
    found = tuple(kept[k] for k in keys)
    return found if _dated_tuple(found, today) else None


def _newer_day(before: str | None, now: str | None, today: date) -> str | None:
    """The newer of two newest days, of the ones no later than today."""
    days = [d for d in (before, now) if d and _not_after(d, today)]
    return max(days, key=lambda d: re.sub(r"\D", "", d)) if days else None


def _newer_partition(
    before: dict[str, str] | None, now: dict[str, str] | None, today: date
) -> dict[str, str] | None:
    """The newer of two newest partitions over the same keys, of the ones that are dated
    no later than today; a partition over other keys (a table analysed again) is now's."""
    keys = list(now or before or {})
    kept = [p for p in (before, now) if p and list(p) == keys and _partition(p, keys, today)]
    return max(kept, key=lambda p: _order(list(p.values()))) if kept else None


def _kept_earliest(
    before: dict[str, str] | None, now: dict[str, str] | None, today: date
) -> dict[str, str] | None:
    """The oldest partition to keep: now's, when it was measured dated no later than
    today (it moves either way: old partitions expire, older ones are loaded), else the
    one measured before."""
    for found in (now, before):
        if found and _partition(found, list(found), today):
            return found
    return None


def _with_rules(
    snapshot: KnowledgeSnapshot,
    source_id: str,
    columns: dict[str, set[str]],
    scope: DataScope,
) -> tuple[dict[str, set[str]], DataScope]:
    """What a compiled query may read beyond the person's scope: the columns and tables
    its row rules read, on its own source, and nothing else."""
    reads = {t: cs for t, (s, cs) in hidden_rule_reads(snapshot).items() if s == source_id}
    widened = {t: set(cs) for t, cs in columns.items()}
    for table, read in reads.items():
        widened.setdefault(table, set()).update(read)
    allowed = {f"{t}.{c}" for t, cs in reads.items() for c in cs}
    return widened, DataScope(
        tables=None if scope.tables is None else scope.tables | set(reads),
        denied_columns=frozenset(c for c in scope.denied_columns if c not in allowed),
        no_star=frozenset(reads),
    )


def graph_loader(function_name: str) -> Callable[[str, int], None]:
    """Start loading a version into the graph without waiting: an answer does not need it."""

    def load(project_id: str, version: int) -> None:
        if function_name:
            lambdas.start(function_name, {"project_id": project_id, "version": version})

    return load


class QuestionStarter(Protocol):
    def start(self, question: Question) -> None: ...
    def compare(self, question: Question) -> None:
        """Answer the question through Ontop too, beside the answer it has."""


class LambdaQuestionStarter:
    def __init__(self, function_name: str) -> None:
        self._name = function_name
        self._lambda = boto3.client("lambda")

    def start(self, question: Question) -> None:
        self._lambda.invoke(
            FunctionName=self._name,
            InvocationType="Event",
            Payload=json.dumps(
                {"action": "ask", "project_id": question.project_id, "question_id": question.id}
            ),
        )

    def compare(self, question: Question) -> None:
        self._lambda.invoke(
            FunctionName=self._name,
            InvocationType="Event",
            Payload=json.dumps(
                {"action": "compare", "project_id": question.project_id, "question_id": question.id}
            ),
        )


def comparing(question: Question) -> bool:
    """Whether its comparison through Ontop is under way."""
    return question.ontop is not None and question.ontop.status == "running"


class InlineQuestionStarter:
    """Answers before returning. Local development and tests."""

    def __init__(self, runner: QuestionRunner) -> None:
        self._runner = runner

    def start(self, question: Question) -> None:
        self._runner.run({"project_id": question.project_id, "question_id": question.id})

    def compare(self, question: Question) -> None:
        none = OntopRun(status="failed", message="이 환경에는 Ontop이 없습니다.")
        update(
            self._runner.questions,
            question.project_id,
            question.id,
            lambda q: q.model_copy(update={"ontop": none}),
        )


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class QuestionInput(BaseModel):
    question: Text
    conversation_id: str | None = None


class ClarificationReply(BaseModel):
    """One of the offered options, or the user's own words."""

    option: int | None = None
    text: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] | None = None
    # Keep the answer as a term of the knowledge (waiting for review), for everyone.
    remember: bool = False


class QuestionList(BaseModel):
    questions: list[Question]


class ConversationList(BaseModel):
    conversations: list[Conversation]


def _questions(request: Request) -> QuestionRepository:
    return request.app.state.questions


def _conversations(request: Request) -> ConversationRepository:
    return request.app.state.conversations


def _starter(request: Request) -> QuestionStarter:
    return request.app.state.question_starter


Questions = Annotated[QuestionRepository, Depends(_questions)]
Conversations = Annotated[ConversationRepository, Depends(_conversations)]
Starter = Annotated[QuestionStarter, Depends(_starter)]
router = APIRouter(prefix="/projects/{project_id}", tags=["questions"])


def _new_id(kind: str) -> str:
    # Microseconds: two questions of one second still sort in the order they were asked.
    return f"{kind}-{datetime.now(UTC):%Y%m%d%H%M%S%f}-{uuid.uuid4().hex[:6]}"


def _start(questions: QuestionRepository, starter: QuestionStarter, question: Question) -> Question:
    questions.put(question)
    try:
        starter.start(question)
    except Exception:
        log.exception("_start failed")
        update(
            questions,
            question.project_id,
            question.id,
            lambda q: q.model_copy(update={"status": "failed", "error": START_FAILED}),
        )
        raise
    return questions.get(question.project_id, question.id) or question


def _conversation_or_404(
    conversations: ConversationRepository, project_id: str, conversation_id: str, user: str
) -> Conversation:
    conversation = conversations.get(project_id, conversation_id)
    if conversation is None or conversation.created_by != user:
        raise HTTPException(404, "대화를 찾을 수 없습니다.")
    return conversation


@router.get("/conversations")
def list_conversations(
    project_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    conversations: Conversations,
) -> ConversationList:
    require(projects, project_id, principal.sub, Role.VIEWER)
    return ConversationList(conversations=conversations.of_user(project_id, principal.sub))


@router.get("/conversations/{conversation_id}/questions")
def conversation_questions(
    project_id: str,
    conversation_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    conversations: Conversations,
    questions: Questions,
) -> QuestionList:
    require(projects, project_id, principal.sub, Role.VIEWER)
    _conversation_or_404(conversations, project_id, conversation_id, principal.sub)
    return QuestionList(questions=questions.in_conversation(project_id, conversation_id))


@router.post("/questions", status_code=202)
def ask(
    project_id: str,
    body: QuestionInput,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    knowledge: Knowledge,
    questions: Questions,
    conversations: Conversations,
    starter: Starter,
) -> Question:
    require(projects, project_id, principal.sub, Role.VIEWER)
    if knowledge.active(project_id) is None:
        raise HTTPException(409, "아직 적용된 지식이 없습니다. 소스 분석이 끝난 뒤 질문하세요.")
    now = datetime.now(UTC)
    if body.conversation_id:
        conversation = _conversation_or_404(
            conversations, project_id, body.conversation_id, principal.sub
        )
    else:
        conversation = Conversation(
            id=_new_id("conversation"),
            project_id=project_id,
            title=body.question[:60],
            created_by=principal.sub,
            created_at=now,
            updated_at=now,
        )
    conversations.put(conversation.model_copy(update={"updated_at": now}))
    question = Question(
        id=_new_id("question"),
        project_id=project_id,
        conversation_id=conversation.id,
        question=body.question,
        asked_by=principal.sub,
        asked_at=now,
        status="running",
    )
    said = small_talk_reply(body.question)
    if said is not None:
        # A greeting or a thanks alone: replied to here, no worker, no model, no catalog.
        active = knowledge.active(project_id)
        replied = Answer(
            question=body.question,
            status="chat",
            message=said,
            knowledge_version=active.version if active else 0,
        )
        question = question.model_copy(
            update={"status": "chat", "answer": replied, "error": said, "finished_at": now}
        )
        questions.put(question)
        return question
    return _start(questions, starter, question)


@router.post("/questions/{question_id}/reply", status_code=202)
def reply(
    project_id: str,
    question_id: str,
    body: ClarificationReply,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    questions: Questions,
    conversations: Conversations,
    starter: Starter,
) -> Question:
    """Answer a clarification: the answer becomes a term, and the question is asked again.

    The term waits for an editor's review before anyone else's questions use it, so a
    viewer may teach one too.
    """
    require(projects, project_id, principal.sub, Role.VIEWER)
    asked = questions.get(project_id, question_id)
    if asked is None or asked.asked_by != principal.sub:
        raise HTTPException(404, "질문을 찾을 수 없습니다.")
    clarification = asked.answer.clarification if asked.answer else None
    if asked.status != "needs_clarification" or clarification is None:
        raise HTTPException(409, "되묻는 중인 질문이 아닙니다.")
    if body.option is None and not body.text:
        raise HTTPException(422, "선택지를 고르거나 직접 입력하세요.")
    if body.option is not None and not 0 <= body.option < len(clarification.options):
        raise HTTPException(422, "없는 선택지입니다.")
    now = datetime.now(UTC)
    clarified = update(
        questions,
        project_id,
        question_id,
        lambda q: (
            q.model_copy(update={"status": "clarified"})
            if q.status == "needs_clarification"
            else None
        ),
    )
    if clarified is None:
        raise HTTPException(409, "되묻는 중인 질문이 아닙니다.")
    conversation = conversations.get(project_id, asked.conversation_id)
    if conversation:
        conversations.put(conversation.model_copy(update={"updated_at": now}))
    again = Question(
        id=_new_id("question"),
        project_id=project_id,
        conversation_id=asked.conversation_id,
        question=asked.question,
        asked_by=principal.sub,
        asked_at=now,
        status="running",
        term_answer=TermAnswer(
            question_id=asked.id, option=body.option, text=body.text, remember=body.remember
        ),
    )
    return _start(questions, starter, again)


class RememberInput(BaseModel):
    assumption: int


def _runner(request: Request) -> QuestionRunner:
    return request.app.state.question_runner


@router.post("/questions/{question_id}/remember")
def remember(
    project_id: str,
    question_id: str,
    body: RememberInput,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    questions: Questions,
    runner: Annotated[QuestionRunner, Depends(_runner)],
) -> Question:
    """Confirm how an answer read one of the question's words: it becomes a term, for review."""
    require(projects, project_id, principal.sub, Role.VIEWER)
    question = questions.get(project_id, question_id)
    if question is None or question.asked_by != principal.sub:
        raise HTTPException(404, "질문을 찾을 수 없습니다.")
    spec = question.answer.spec if question.answer else None
    assumed = spec.assumed_terms if spec else []
    if not 0 <= body.assumption < len(assumed):
        raise HTTPException(422, "없는 판단입니다.")
    if body.assumption in question.remembered:
        return question
    snapshot = runner.snapshot(project_id)
    term = term_from_assumption(
        assumed[body.assumption],
        snapshot,
        source=f"conversation:{question.conversation_id}",
        added_by=principal.sub,
    )
    learned = runner.learn(snapshot, term)  # once: it proposes the term for review
    remembered = update(
        questions,
        project_id,
        question_id,
        lambda q: (
            None
            if body.assumption in q.remembered
            else q.model_copy(
                update={
                    "remembered": [*q.remembered, body.assumption],
                    "knowledge_added": learned,
                }
            )
        ),
    )
    return remembered or questions.get(project_id, question_id) or question


@router.post("/questions/{question_id}/compare", status_code=202)
def compare(
    project_id: str,
    question_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    questions: Questions,
    starter: Starter,
) -> Question:
    """Answer an answered question through Ontop as well, to see the two engines side by side."""
    require(projects, project_id, principal.sub, Role.VIEWER)
    question = questions.get(project_id, question_id)
    if question is None or question.asked_by != principal.sub:
        raise HTTPException(404, "질문을 찾을 수 없습니다.")
    if question.status != "answered":
        raise HTTPException(409, "답이 나온 질문만 비교할 수 있습니다.")
    if comparing(question):
        return question
    asked = OntopRun(status="running", started_at=datetime.now(UTC))
    running = update(
        questions,
        project_id,
        question_id,
        lambda q: None if comparing(q) else q.model_copy(update={"ontop": asked}),
    )
    if running is None:
        return questions.get(project_id, question_id) or question
    try:
        starter.compare(running)
    except Exception:
        log.exception("compare failed to start")
        failed = OntopRun(status="failed", message=START_FAILED)
        update(questions, project_id, question_id, lambda q: q.model_copy(update={"ontop": failed}))
        raise
    return questions.get(project_id, question_id) or running


@router.post("/questions/{question_id}/verify")
def verify(
    project_id: str,
    question_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    questions: Questions,
    runner: Annotated[QuestionRunner, Depends(_runner)],
) -> Question:
    """An editor confirms an answer is right: its question and SQL become an example that
    questions alike are answered with, when the model writes their SQL."""
    require(projects, project_id, principal.sub, Role.EDITOR)
    question = questions.get(project_id, question_id)
    if question is None:
        raise HTTPException(404, "질문을 찾을 수 없습니다.")
    found = question.answer
    if question.status != "answered" or found is None or not found.sql:
        raise HTTPException(409, "SQL로 답한 질문만 예시로 남깁니다.")
    if question.verified_id:
        return question
    try:
        tables = sorted(read_only_tables(found.sql))
    except NotReadOnly as error:
        raise HTTPException(409, f"예시로 남길 수 없는 SQL입니다: {error}") from error
    kept = VerifiedQuery(
        id=_new_id("verified"),
        project_id=project_id,
        question=question.question,
        sql=found.sql,
        tables=tables,
        engine=found.engine,
        question_id=question.id,
        confirmed_by=principal.sub,
        confirmed_at=datetime.now(UTC),
        knowledge_version=found.knowledge_version,
    )
    runner.verified.put(kept)
    confirmed = update(
        questions,
        project_id,
        question_id,
        lambda q: None if q.verified_id else q.model_copy(update={"verified_id": kept.id}),
    )
    return confirmed or questions.get(project_id, question_id) or question


class VerifiedList(BaseModel):
    verified: list[VerifiedQuery]


@router.get("/verified")
def list_verified(
    project_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    runner: Annotated[QuestionRunner, Depends(_runner)],
) -> VerifiedList:
    require(projects, project_id, principal.sub, Role.EDITOR)
    return VerifiedList(verified=runner.verified.list(project_id))


@router.delete("/verified/{verified_id}", status_code=204)
def delete_verified(
    project_id: str,
    verified_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    runner: Annotated[QuestionRunner, Depends(_runner)],
) -> None:
    """An example that no longer holds (the knowledge changed under it) is taken away."""
    require(projects, project_id, principal.sub, Role.EDITOR)
    if runner.verified.get(project_id, verified_id) is None:
        raise HTTPException(404, "예시를 찾을 수 없습니다.")
    runner.verified.delete(project_id, verified_id)


# The newest questions a report of the ones passed on reads.
_REPORTED = 500


@router.get("/fallthroughs")
def fallthroughs(
    project_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    questions: Questions,
    runner: Annotated[QuestionRunner, Depends(_runner)],
    merge: bool = False,
) -> FallthroughReport:
    """The questions the QuerySpec passed on, gathered by why. Editors: it shows other
    members' questions. `merge`: shape names that mean one shape gathered by the model."""
    require(projects, project_id, principal.sub, Role.EDITOR)
    return report(
        questions.list(project_id, _REPORTED),
        merge=(lambda shapes: merge_shapes(shapes, runner.model_client(), runner.model_id))
        if merge
        else None,
    )


@router.get("/questions/{question_id}")
def get_question(
    project_id: str,
    question_id: str,
    principal: CurrentPrincipal,
    projects: ProjectRepo,
    questions: Questions,
) -> Question:
    require(projects, project_id, principal.sub, Role.VIEWER)
    question = questions.get(project_id, question_id)
    if question is None or question.asked_by != principal.sub:
        raise HTTPException(404, "질문을 찾을 수 없습니다.")
    return question
