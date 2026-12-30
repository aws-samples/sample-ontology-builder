"""Every row of an answer the screen cut, as a file the person who asked downloads.

An answer keeps its first 1,000 rows (spec.ROWS_SHOWN), and so had the screen's CSV: a question
asking for every row was answered in part, with no way to the rest. Asked for here, the answer's
SQL runs once more without the screen's cap, where the screen alone is proved to have cut it
(evaluation_results.full_sql), and its rows are laid out as the shown ones were
(core.query.whole_result) in a CSV kept beside the question for an hour.

It is a run of its own in the worker, as a comparison is: a query and a million rows outlast a
request. Its state is the question's (question_store.FullResult), and one run holds it at a time.
Asked for again while it runs, or while its file stands, it costs nothing more.

Who may read the answer is asked when the file is asked for, when it is made, and each time its
address is given. It is made as its asker reads the data at that moment (their tables, their rows,
the scan cap: QuestionRunner.sql_runner), and is given within that very scope alone."""

import json
import logging
import tempfile
import time
from base64 import b64encode
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from functools import partial
from hashlib import sha256
from typing import IO, Any, Literal, Protocol

from pydantic import BaseModel

from application.analysis.analysis import QueryFactory, ScopedQuery, Stop
from application.knowledge.evaluation_results import full_sql, runs_again, whole_rows
from application.questions.answer_scope import within_scope
from application.questions.question_runner import FINISH_TRIES, QuestionRunner
from application.questions.question_store import (
    AnsweredScope,
    FullResult,
    Question,
    QuestionChanged,
    QuestionRepository,
    new_id,
    question_folder,
    update,
)
from application.questions.scoped_sql import Billed
from application.questions.verified_reference import asked_on
from core.analysis.athena import (
    QueryFailed,
    QueryResult,
    QueryTimedOut,
    RowsRefused,
    RowTaker,
    ScanStopped,
    handing,
)
from core.knowledge.document_definitions import with_document_labels
from core.knowledge.model import KnowledgeSnapshot
from core.query.answer import Answer
from core.query.csv_cells import BOM, holds_numbers, line
from core.query.data_availability import DataUnavailable
from core.query.firewall import DataScope, Refused
from core.query.key_names import NAMES_BYTES, every_name
from core.query.notes import TRUNCATED
from core.query.whole_result import Named, ShownColumn, Unproved, returned_by, shown_columns
from core.stopping import Cancelled

log = logging.getLogger(__name__)

# The most rows a file is made of. A spreadsheet's sheet holds 1,048,576: past that the file opens
# without its end, and the one who opened it is not always told.
ROWS_MOST = 1_000_000
# The most it may weigh: the worker's own disk (4 GB) holds it until it is stored.
BYTES_MOST = 1 << 30
# How long a file is given again, and a failure that would only cost the same again is told again
# (LASTING), before the data is asked once more.
KEPT = timedelta(hours=1)
# How long an address given opens the file: enough to begin a download, which then goes on.
ADDRESS_S = 300
# How long a run reads: the worker has 900 s, and has to store the file and say how it ended.
READING_S = 720.0
# The most names a key's table is read for, as many as there can be rows.
NAMES_MOST = ROWS_MOST

# Why there is no file, as a job's error is kept: a code, then its words. The screen says the words
# in its reader's language (apps/web i18n/locales/*/server.ts).
NOT_CUT = "[full_result.not_cut] 이 답은 모든 행을 이미 보여 줍니다."
SELECTED = (
    "[full_result.selected] 정한 개수나 가장 최근 행만 고른 답이라 전체 결과를 따로 만들지 "
    "않습니다."
)
UNPROVED = (
    "[full_result.unproved] 이 답의 SQL로 모든 행을 빠짐없이 다시 조회할 수 있다고 확인하지 못해 "
    "전체 결과를 만들지 않습니다."
)
UNLIKE = (
    "[full_result.unlike] 화면과 같은 열과 이름으로 만들 수 있다고 확인하지 못해 전체 결과를 "
    "만들지 않습니다."
)
TOO_LARGE = (
    "[full_result.too_large] 결과가 1,000,000행이나 1GB를 넘어 파일로 만들지 않습니다. 기간이나 "
    "조건을 좁혀 다시 물어 주세요."
)
NOT_READABLE = (
    "[full_result.not_readable] 지금 권한과 지식으로는 이 답의 전체 결과를 다시 조회할 수 없습니다."
)
SCAN_STOPPED = (
    "[full_result.scan_stopped] 데이터를 너무 많이 읽어 조회를 멈췄습니다. 기간이나 조건을 좁혀 "
    "다시 물어 주세요."
)
TIMED_OUT = (
    "[full_result.timed_out] 정해진 시간 안에 끝나지 않아 조회를 멈췄습니다. 기간이나 조건을 좁혀 "
    "다시 물어 주세요."
)
FAILED = "[full_result.failed] 전체 결과를 만들지 못했습니다. 잠시 뒤 다시 시도해 주세요."
# A run that would end the same if it were made again at once, and cost as much.
LASTING = frozenset({TOO_LARGE, SCAN_STOPPED, TIMED_OUT})


class NotGiven(Exception):
    """There is no whole result to give, and why (one of the words above)."""


class FullResultFiles(Protocol):
    """Where the files are kept (adapters.persistence.full_result_files)."""

    def put(self, key: str, file: IO[bytes]) -> None: ...

    def address(self, key: str, filename: str, expires_s: int) -> str:
        """An address that downloads the file as `filename` for `expires_s` seconds, to whoever
        holds it."""

    def delete_prefix(self, prefix: str) -> None:
        """Every version of every file under the folder."""


class InMemoryFullResultFiles:
    """Local development and tests: an address that is the file itself."""

    def __init__(self) -> None:
        self.items: dict[str, bytes] = {}

    def put(self, key: str, file: IO[bytes]) -> None:
        self.items[key] = file.read()

    def address(self, key: str, filename: str, expires_s: int) -> str:
        return f"data:text/csv;charset=utf-8;base64,{b64encode(self.items[key]).decode()}"

    def delete_prefix(self, prefix: str) -> None:
        self.items = {k: v for k, v in self.items.items() if not k.startswith(prefix)}


class FullResultState(BaseModel):
    """What the one who asked is told of an answer's whole result."""

    # none: not asked for yet, or what was made of it is given no longer.
    status: Literal["none", "running", "ready", "failed", "cancelled"]
    # Ready: the rows the file holds, its size, and an address that downloads it for a while.
    rows: int | None = None
    size_bytes: int | None = None
    url: str = ""
    filename: str = ""
    # Failed: why, "[code] words".
    error: str = ""


def folder(project_id: str, question_id: str, run: str = "") -> str:
    """Where a question's whole results are kept, or one run's."""
    return f"{question_folder(project_id, question_id)}full/{run + '/' if run else ''}"


def _key(question: Question, run: str) -> str:
    return f"{folder(question.project_id, question.id, run)}rows.csv"


def _digest(answer: Answer) -> str:
    return sha256(answer.sql.encode()).hexdigest()


def refusal(answer: Answer) -> str:
    """Why an answer has no whole result to give, read from the answer alone; "": it may."""
    codes = {n.code for n in answer.notes}
    if not codes & TRUNCATED:
        return NOT_CUT
    chosen = answer.engine == "queryspec" and answer.spec is not None and answer.spec.top
    if chosen or "answer.truncated_newest" in codes:
        return SELECTED
    if full_sql(answer) is None:
        return UNPROVED
    return TOO_LARGE if (answer.total_rows or 0) > ROWS_MOST else ""


def _is_of(made: FullResult, answer: Answer | None, scope: DataScope) -> bool:
    """Whether it is this answer's, read as `scope` reads the data: no wider, no narrower."""
    of_answer = answer is not None and made.sql_sha256 == _digest(answer)
    return of_answer and made.within == AnsweredScope.of(scope)


def _stands(made: FullResult | None, wanted: FullResult, now: datetime) -> bool:
    """Whether what there is answers `wanted` still: running, made within the hour, or failed in
    a way that running it again would only repeat."""
    if made is None or (made.sql_sha256, made.titles, made.within) != (
        wanted.sql_sha256,
        wanted.titles,
        wanted.within,
    ):
        return False
    if made.status == "running":
        return True
    kept = made.status == "ready" or made.error in LASTING
    return kept and _recent(made, now)


def _recent(made: FullResult, now: datetime) -> bool:
    return now - (made.ended_at or made.started_at) < KEPT


def ask(
    questions: QuestionRepository,
    question: Question,
    scope: DataScope,
    titles: Sequence[str] = (),
    now: datetime | None = None,
) -> tuple[Question, bool]:
    """The whole result of `question`'s answer asked for by the one who asked it, who reads the
    data within `scope`: the question as it is now, and whether a run is to be started for it.
    `titles`: its columns' as the screen titles them for its reader, where they are other than
    the answer's own. Raises NotGiven."""
    answer = question.answer
    if answer is None or answer.status != "answered":
        raise NotGiven(NOT_READABLE)
    if said := refusal(answer):
        raise NotGiven(said)
    now = now or datetime.now(UTC)
    wanted = FullResult(
        id=new_id("full"),
        started_at=now,
        sql_sha256=_digest(answer),
        titles=[] if list(titles) == answer.columns else list(titles),
        within=AnsweredScope.of(scope),
    )

    def recorded(current: Question) -> Question | None:
        if not _is_of(wanted, current.answer, scope) or _stands(current.full_result, wanted, now):
            return None
        return current.model_copy(update={"full_result": wanted})

    written = update(questions, question.project_id, question.id, recorded)
    if written is not None:
        return written, True
    return questions.get(question.project_id, question.id) or question, False


def _ended(
    questions: QuestionRepository, question: Question, run: str, how: Mapping[str, Any]
) -> Question | None:
    """The question with the run's end written on it; None: it is this run's no longer (asked for
    anew, or gone). One its asker stopped stays stopped: only what it was billed is added."""

    def written(current: Question) -> Question | None:
        made = current.full_result
        if made is None or made.id != run:
            return None
        said = dict(how) if made.status == "running" else {"billed_bytes": how["billed_bytes"]}
        said = {"ended_at": datetime.now(UTC), **said}
        return current.model_copy(update={"full_result": made.model_copy(update=said)})

    return update(questions, question.project_id, question.id, written, tries=FINISH_TRIES)


def not_started(questions: QuestionRepository, question: Question, error: str) -> None:
    """The run recorded for `question` could not be started."""
    made = question.full_result
    if made is not None:
        _ended(
            questions, question, made.id, {"status": "failed", "error": error, "billed_bytes": 0}
        )


def stop(questions: QuestionRepository, question: Question) -> Question:
    """Its asker wants it no longer: stopped at once for them, and its query as soon as its run
    looks (Stop)."""

    def stopped(current: Question) -> Question | None:
        made = current.full_result
        if made is None or made.status != "running":
            return None
        ended = {"status": "cancelled", "ended_at": datetime.now(UTC)}
        return current.model_copy(update={"full_result": made.model_copy(update=ended)})

    changed = update(questions, question.project_id, question.id, stopped)
    return changed or questions.get(question.project_id, question.id) or question


def state_of(
    question: Question, scope: DataScope, files: FullResultFiles, now: datetime | None = None
) -> FullResultState:
    """What its asker, seen to read the answer still and held to `scope` now, is told of its
    whole result."""
    made = question.full_result
    now = now or datetime.now(UTC)
    if made is None or not _is_of(made, question.answer, scope):
        return FullResultState(status="none")
    if made.status == "running":
        return FullResultState(status="running")
    if not _recent(made, now):
        return FullResultState(status="none")
    if made.status != "ready":
        return FullResultState(status=made.status, error=made.error)
    filename = f"{question.question[:40].strip() or 'knoria'}.csv"
    return FullResultState(
        status="ready",
        rows=made.rows,
        size_bytes=made.size_bytes,
        url=files.address(_key(question, made.id), filename, ADDRESS_S),
        filename=filename,
    )


class _CsvFile:
    """A RowTaker that writes the rows into the file as they come, laid out as the screen's."""

    def __init__(
        self,
        file: IO[bytes],
        titles: Sequence[str],
        laid_out: Callable[[list[str]], tuple[ShownColumn, ...]],
        numbers: Callable[[tuple[ShownColumn, ...], tuple[str, ...]], list[bool]],
        until: float,
    ) -> None:
        self._file, self._titles, self._until = file, titles, until
        self._laid_out, self._numbers_of = laid_out, numbers
        self._columns: tuple[ShownColumn, ...] = ()
        self._numbers: list[bool] = []
        self.rows = self.size = 0

    def begin(self, columns: list[str], types: tuple[str, ...]) -> None:
        try:
            self._columns = self._laid_out(columns)
        except Unproved as error:
            raise RowsRefused(UNLIKE) from error
        self._numbers = self._numbers_of(self._columns, types)
        self._write(BOM + line(self._titles, [False] * len(self._titles)))

    def take(self, row: list[str | None]) -> None:
        if self.rows == ROWS_MOST:
            raise RowsRefused(TOO_LARGE)
        self._write("\n" + line([c.of(row) for c in self._columns], self._numbers))
        self.rows += 1
        if self.rows % 1000 == 0 and time.monotonic() > self._until:
            raise RowsRefused(TIMED_OUT)

    def _write(self, text: str) -> None:
        written = text.encode("utf-8", "replace")
        self.size += len(written)
        if self.size > BYTES_MOST:
            raise RowsRefused(TOO_LARGE)
        self._file.write(written)


@dataclass
class _Names:
    """A RowTaker of a key and its name."""

    names: dict[str, str] = field(default_factory=dict)

    def begin(self, columns: list[str], types: tuple[str, ...]) -> None: ...

    def take(self, row: list[str | None]) -> None:
        key, name = row
        if key is not None and name is not None:
            self.names.setdefault(key, name)
            if len(self.names) > NAMES_MOST:
                raise RowsRefused(TOO_LARGE)


@dataclass(frozen=True)
class FullResults:
    """Makes the files: the worker's part of it (in the API's own process where it has none)."""

    runner: QuestionRunner
    files: FullResultFiles
    # The runner's queries with their rows handed over as they are read (adapters.warehouse.
    # analysis); None: the runner's own, which hold the rows they return.
    handing_over: Callable[[RowTaker], tuple[QueryFactory, ScopedQuery]] | None = None

    def run(self, event: Mapping[str, Any]) -> dict[str, Any]:
        """Make the file of the run `event` names, once: delivered again (an async invoke is at
        least once), or asked for anew since, it does nothing."""
        questions, run = self.runner.questions, str(event["run"])

        def begun(current: Question) -> Question | None:
            made = current.full_result
            if made is None or made.id != run or made.status != "running" or made.begun:
                return None
            # Its deadline counts from now (deadlines.question).
            now = {"begun": True, "started_at": datetime.now(UTC)}
            return current.model_copy(update={"full_result": made.model_copy(update=now)})

        question = update(
            questions, event["project_id"], event["question_id"], begun, tries=FINISH_TRIES
        )
        if question is None:
            return {"status": "skipped"}
        started, billed = time.monotonic(), Billed()
        how: dict[str, Any]
        try:
            rows, size = self._make(question, run, billed)
            how = {"status": "ready", "rows": rows, "size_bytes": size}
        except Cancelled:
            how = {"status": "cancelled"}
        except Exception as error:
            how = {"status": "failed", "error": _said_of(error)}
        how["billed_bytes"] = billed.bytes
        try:
            kept = _ended(questions, question, run, how)
        except QuestionChanged:
            kept = None
            log.error("full_result.lost question=%s", question.id)
        made = kept.full_result if kept is not None else None
        if how["status"] == "ready" and (made is None or made.status != "ready"):
            # Stopped or asked for anew once it was stored, or its question gone.
            self.files.delete_prefix(folder(question.project_id, question.id, run))
        said = {
            "question_hash": sha256(question.id.encode()).hexdigest()[:12],
            "code": how.get("error", "").partition("]")[0].lstrip("["),
            "ms": int((time.monotonic() - started) * 1000),
            **{k: how[k] for k in ("status", "rows", "size_bytes", "billed_bytes") if k in how},
        }
        log.info("full_result.ended %s", json.dumps(said, sort_keys=True))
        return {"status": how["status"]}

    def _make(self, question: Question, run: str, billed: Billed) -> tuple[int, int]:
        """The file made and stored: how many rows it holds, and its size."""
        runner, answer, asked = self.runner, question.answer, question.full_result
        project_id, user = question.project_id, question.asked_by
        scope = runner.scopes(project_id, user)
        seen = within_scope(question, scope, runner.relations(project_id))
        if answer is None or asked is None or seen.withheld or seen.answer is None:
            raise NotGiven(NOT_READABLE)
        if not _is_of(asked, answer, scope):
            raise NotGiven(NOT_READABLE)  # what they may read changed since they asked

        def wanted_no_longer() -> bool:
            found = runner.questions.get(project_id, question.id)
            made = found.full_result if found is not None else None
            return made is None or made.id != run or made.status != "running"

        def over(rows: RowTaker) -> Callable[..., QueryResult]:
            stop = Stop(project_id, question.id, wanted_no_longer)
            return self._handing(rows).sql_runner(project_id, snapshot, scope, billed, stop)

        snapshot = runner.snapshot(project_id, user, scope)
        laid_out = self._laid_out(question, answer, snapshot, scope, over)
        until = time.monotonic() + READING_S
        # What an earlier run left: its file is given no longer.
        self.files.delete_prefix(folder(project_id, question.id))
        with tempfile.TemporaryFile() as file:
            rows = _CsvFile(
                file, asked.titles or answer.columns, laid_out, partial(_numbers, answer), until
            )
            again = runs_again(answer, snapshot, over(rows), asked_on(question))
            if whole_rows(answer, again) is None:
                raise NotGiven(UNPROVED)
            file.seek(0)
            self.files.put(_key(question, run), file)
        return rows.rows, rows.size

    def _handing(self, rows: RowTaker) -> QuestionRunner:
        """The runner with every row of its queries given to `rows`: what it refuses, whom it
        asks as and where it runs them stay its own."""
        if self.handing_over is not None:
            query, scoped = self.handing_over(rows)
        else:
            query, scoped = (
                _held_first(made, rows)
                for made in (self.runner.query_factory, self.runner.scoped_query)
            )
        held = self.runner.scoped_query is not None
        return replace(self.runner, query_factory=query, scoped_query=scoped if held else None)

    def _laid_out(
        self,
        question: Question,
        answer: Answer,
        snapshot: KnowledgeSnapshot,
        scope: DataScope,
        over: Callable[[RowTaker], Callable[..., QueryResult]],
    ) -> Callable[[list[str]], tuple[ShownColumn, ...]]:
        """Each shown column by the names of the columns the engine returns. Read before the rows
        are where the SQL says those names, so that one that cannot be laid out costs no query;
        so are the names of a key, from the table that has them."""
        known = self._answered_with(question, answer, snapshot, scope)
        told = returned_by(answer.sql)
        columns = shown_columns(answer, known, told) if told is not None else None
        named = {c.named_by for c in columns or () if c.named_by is not None}
        names = {each: _names_in(each, snapshot, over) for each in named}

        def laid_out(returned: list[str]) -> tuple[ShownColumn, ...]:
            if columns is None or told is None:
                found = shown_columns(answer, known, returned)
                if any(c.named_by is not None for c in found):
                    raise Unproved("a key named by a table")
                return found
            if [x.casefold() for x in returned] != [x.casefold() for x in told]:
                raise Unproved("columns other than the SQL says")
            return tuple(
                c.naming(names[c.named_by]) if c.named_by is not None else c for c in columns
            )

        return laid_out

    def _answered_with(
        self, question: Question, answer: Answer, snapshot: KnowledgeSnapshot, scope: DataScope
    ) -> KnowledgeSnapshot:
        """The knowledge the answer was made with, as its asker sees it: the names of its codes
        are that version's, a document's among them. One not kept is read as it is now: the
        names are held to those shown either way."""
        if answer.knowledge_version != snapshot.version:
            then = self.runner.at(answer.knowledge_version)
            try:
                snapshot = then.snapshot(question.project_id, question.asked_by, scope)
            except LookupError:
                log.info("full_result.version_not_kept version=%s", answer.knowledge_version)
        return with_document_labels(snapshot, question.question)


def _held_first(factory: Any, rows: RowTaker) -> Any:
    """`factory`'s queries, which hold the rows they return, handing them over then."""
    return lambda *asked, **options: handing(factory(*asked, **options), rows)


def _names_in(
    named: Named,
    snapshot: KnowledgeSnapshot,
    over: Callable[[RowTaker], Callable[..., QueryResult]],
) -> dict[str, str]:
    """Every key's name in the table that names it, read as the answer's own names were."""
    sql = every_name(snapshot, named.table, named.key, named.name)
    if sql is None:
        raise Unproved("names too many to read")
    taken = _Names()
    over(taken)(named.table, sql, max_scanned_bytes=NAMES_BYTES)
    return taken.names


def _numbers(
    answer: Answer, columns: tuple[ShownColumn, ...], types: tuple[str, ...]
) -> list[bool]:
    """Which columns hold numbers, as the screen tells them: by the engine's type, else a spec's
    figures. A number is written as it is where text that starts like one is not (csv_cells)."""
    told = [types[c.source] if c.source < len(types) else "" for c in columns]
    told = [kind or shown for kind, shown in zip(told, answer.column_types or told, strict=True)]
    figures = len(answer.spec.measures) if answer.spec and answer.engine == "queryspec" else 0
    return [
        c.names is None and (holds_numbers(kind) if kind else place >= len(columns) - figures)
        for place, (c, kind) in enumerate(zip(columns, told, strict=True))
    ]


def _said_of(error: Exception) -> str:
    """What the one who asked is told of a run that failed. What the engine or the firewall said
    is logged by its kind alone: it may name what they may not see."""
    if isinstance(error, NotGiven | RowsRefused):
        return str(error)
    log.warning("full_result.failed %s", type(error).__name__, exc_info=_unforeseen(error))
    if isinstance(error, Unproved):
        return UNLIKE
    if isinstance(error, ScanStopped):
        return SCAN_STOPPED
    if isinstance(error, QueryTimedOut) and not error.transient:
        return TIMED_OUT
    if isinstance(error, Refused | DataUnavailable | LookupError):
        return NOT_READABLE
    return FAILED


def _unforeseen(error: Exception) -> bool:
    return not isinstance(error, Unproved | QueryFailed | LookupError)
