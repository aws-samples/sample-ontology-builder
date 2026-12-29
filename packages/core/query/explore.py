"""Looking at the data before the final SQL.

The SQL writer (direct.py) answers from the approved knowledge: the tables, their measured
keys and joins, the metrics and terms as defined, the rules, the person's replies. Some
questions turn on a fact of the data none of that holds: how large the groups a
calculation goes through get, whether a join repeats the rows it counts, how a value is
written. Here the writer may ask the data for it, a few times, see what came back and
choose how to compute. A question the knowledge settles is answered at once, with no look
and no further model call.

What a look gives is an observation of the data as it is now, never a definition: what a
word of the business means still comes from the knowledge or the person. What was looked
at, what was learned and what the final SQL rests on are kept with the answer (Explored),
each learned fact by its kind, for an analysis to take up as a candidate; nothing is
approved here.

The knowledge comes first. A question's prompt holds the tables linked to it in full and
the others by name (trim.fit): one of those, its columns, joins and metrics, is opened from
the knowledge itself (`inspect_schema`), with no query and no second pass of every path.

A look is held to everything the final SQL is: read only, the person's tables, columns and
rows, the tables' rules, the default filters, the data's availability. It draws on a
budget shared with the final SQL. SQL that is right only while something seen stays so
says it (`rests_on`), each with a check the host runs with the answer: an answer whose
premise does not hold, or could not be checked, is no answer."""

import json
import logging
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass, field
from typing import Any

import sqlglot
from pydantic import BaseModel, Field, ValidationError

from core.analysis.athena import QueryFailed, QueryResult
from core.knowledge.identifiers import physical_ids
from core.knowledge.model import KnowledgeSnapshot
from core.prompts import text
from core.query import path_progress
from core.query.context import estimated_tokens
from core.query.default_filter import required_conditions, unapplied_defaults
from core.query.evaluate import NotReadOnly, read_only_tables
from core.query.execution_trace import span
from core.query.explored import Explored, ExploredFields, Held, Learned, Looked, Premise
from core.query.firewall import Refused, guard_sql, source_columns
from core.query.grounding import check as grounding_check
from core.query.result_window import canonical_sql_hash
from core.query.row_cap import at_most
from core.query.scan_estimate import upper_bound
from core.query.tooluse import decoded
from core.query.withheld_defaults import Unreached, held_sql, to_writer

log = logging.getLogger(__name__)

EXPLORE = "explore_sql"
INSPECT = "inspect_schema"


class LookAsked(BaseModel):
    why: str = Field(
        description=(
            "지식(카탈로그, 지표, 용어, 앞선 답)에 없는 어떤 사실이 필요한지, 그 사실에 따라 최종 "
            "SQL이 어떻게 달라지는지 한 문장"
        )
    )
    sql: str = Field(
        description="그 사실만 구하는 Trino SELECT 한 문장(건수, 최소·최대, 분포, 몇 개의 예)"
    )


class InspectAsked(BaseModel):
    tables: list[str] = Field(
        default=[], description="자세히 볼 테이블들, TABLES나 카탈로그에 적힌 이름 그대로"
    )
    words: str = Field(
        default="",
        description=(
            "어느 테이블인지 모를 때 찾을 말(지표, 용어, 값, 컬럼의 뜻): 그 말이 있는 "
            "테이블들을 보여 준다"
        ),
    )


@dataclass(frozen=True)
class Limits:
    """How far one question may look: the queries run, the turns they are asked in, what of
    each is shown (rows, a cell's characters, tokens in all), how long they may take in
    all, and their share of the question's scan; and the tables one call opens from the
    knowledge, in how many tokens."""

    looks: int = 3
    turns: int = 3
    rows: int = 50
    cell: int = 200
    shown: int = 4_000
    seconds: float = 90.0
    scan_share: float = 0.25
    tables: int = 4
    described: int = 20_000


@dataclass(frozen=True)
class Explore:
    """That a question's SQL writer may look, and with what: `limits`, the bytes the looks
    and the final SQL may scan in all (None: the runner's own limit holds each query
    alone), the client a longer answer is waited for with (None: the question's), and the
    moment (time.monotonic) past which no look is begun, nor a longer second writing."""

    limits: Limits = field(default_factory=Limits)
    scan_bytes: int | None = None
    client: Any = None
    until: float | None = None


class PremiseUnmet(Exception):
    """The final SQL rests on something the data does not hold, or that was not checked."""


def _tool(name: str, description: str, form: type[BaseModel]) -> dict[str, Any]:
    schema = form.model_json_schema()
    schema.pop("title", None)
    return {
        "toolSpec": {
            "name": name,
            "description": description,
            "inputSchema": {"json": schema},
        }
    }


def tools(*, inspect: bool) -> list[dict[str, Any]]:
    """The tools an exploring writer has beside record_sql. `inspect`: whether its prompt
    leaves tables out that it may open."""
    return [
        _tool(
            EXPLORE,
            "Run one read-only SELECT and see its first rows, before the final SQL: for a "
            "fact of the data the final SQL depends on that nothing given settles.",
            LookAsked,
        ),
        *(
            [
                _tool(
                    INSPECT,
                    "Open tables of TABLES the catalog does not show in full: their columns, "
                    "rules, joins, metrics and terms, from the approved knowledge.",
                    InspectAsked,
                )
            ]
            if inspect
            else []
        ),
    ]


def with_explored_fields(tool: dict[str, Any]) -> dict[str, Any]:
    """record_sql with what an exploring writer records beside the SQL. A copy."""
    spec = tool["toolSpec"]
    schema = dict(spec["inputSchema"]["json"])
    fields = ExploredFields.model_json_schema()
    schema["properties"] = {**schema.get("properties", {}), **fields["properties"]}
    schema["$defs"] = {**schema.get("$defs", {}), **fields.get("$defs", {})}
    return {"toolSpec": {**spec, "inputSchema": {"json": schema}}}


def rules(limits: Limits, *, inspect: bool) -> str:
    """What the writer is told of looking (query/direct/explore), and of opening tables its
    prompt leaves out (query/direct/inspect) when it may."""
    said = text("query/direct/explore").format(
        looks=limits.looks, turns=limits.turns, rows=limits.rows
    )
    return "\n".join([said, text("query/direct/inspect")]) if inspect else said


def admitted(
    snapshot: KnowledgeSnapshot, question: str, sql: str, *, defaults: bool = True
) -> tuple[str, str, set[str]]:
    """`sql` as it may run, the table whose source it runs on and the tables it reads: the
    gates the final SQL passes before it runs, in its order. QueryFailed (Refused) or
    NotReadOnly, saying why, when it may not. `defaults`: whether a person's default
    filter must be in it (a premise's check restates the final SQL, held to it already)."""
    from core.query.data_availability import ensure_sql_available
    from core.query.recursive_with import recursion_listed
    from core.query.row_policy import protect_row_policies
    from core.query.text_match import insensitive_like
    from core.query.truth_tests import truth_tests

    known = physical_ids(snapshot)
    tables = read_only_tables(sql)
    if not tables:
        raise NotReadOnly("it reads no table (write each as database.table)")
    if unknown := sorted(t for t in tables if t.lower() not in known):
        raise NotReadOnly(f"not a table of the catalog: {', '.join(unknown)}")
    sql = insensitive_like(recursion_listed(truth_tests(sql), snapshot))
    source_id = snapshot.table(known[min(tables).lower()]).source_id
    guard_sql(sql, source_columns(snapshot, source_id))
    sql = protect_row_policies(snapshot, sql)
    physical = read_only_tables(sql)
    logical = {known[t.lower()] for t in physical if t.lower() in known}
    if missing := grounding_check(snapshot, question, logical):
        raise Refused(f"[{missing.code}] {missing.message}")
    if defaults and (missed := unapplied_defaults(snapshot, question, logical, sql)):
        raise Refused(required_conditions(snapshot, missed))
    base = known[min(t for t in physical if t.lower() in known).lower()]
    ensure_sql_available(snapshot, sql, snapshot.table(base).source_id)
    return sql, base, logical


def _held(snapshot: KnowledgeSnapshot, question: str, tables: set[str], sql: str) -> str:
    """SQL past the gates as it runs: of the rows the final SQL counts, where a default filter
    that its person may not read says which (withheld_defaults), and never told to its writer."""
    try:
        return held_sql(snapshot, question, tables, sql)
    except Unreached as error:
        raise Refused(to_writer(snapshot, tables)) from error


_BESIDE = "not taken: the final SQL was recorded in the same turn"
_CLOSED = "no look is left: record the final SQL now, with record_sql"


class Conversation:
    """A writer's turns with its tools, only ever added to: the model's own turns go back
    exactly as they came, as its reasoning is read only in the conversation it was
    written in."""

    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []

    @property
    def begun(self) -> bool:
        return bool(self.messages)

    def begin(self, messages: Sequence[dict[str, Any]]) -> None:
        self.messages = list(messages)

    def wrote(self, message: dict[str, Any]) -> None:
        # An empty text block is refused whole when it is sent back, and says nothing.
        content = [
            b for b in message.get("content", []) if "text" not in b or str(b["text"]).strip()
        ]
        self.messages.append({**message, "role": "assistant", "content": content})

    def _calls(self) -> list[dict[str, Any]]:
        if not self.messages or self.messages[-1].get("role") != "assistant":
            return []
        return [b["toolUse"] for b in self.messages[-1]["content"] if "toolUse" in b]

    def told(self, said: str, results: dict[str, tuple[str, bool]] | None = None) -> None:
        """The person's turn after the model's: the result of each call it made (`results`,
        by its id: what it says and whether it is a failure). The SQL it recorded is told
        `said`, as is a turn that made no call; a look asked beside it was not taken."""
        found = results or {}
        blocks: list[dict[str, Any]] = []
        for call in self._calls():
            beside = call.get("name") in (EXPLORE, INSPECT)
            words, failed = found.get(call["toolUseId"], (_BESIDE if beside else said, True))
            blocks.append(
                {
                    "toolResult": {
                        "toolUseId": call["toolUseId"],
                        "content": [{"text": words}],
                        **({"status": "error"} if failed else {}),
                    }
                }
            )
        self.messages.append({"role": "user", "content": blocks or [{"text": said}]})


@dataclass
class _Job:
    """A look past its gates: the call it answers, its record, and what runs."""

    call: str
    looked: Looked
    sql: str
    base: str


class Explorer:
    """One question's looks at the data, the tables it opened, what it learned, and the
    conversation its writer holds with them. `describe`: the catalog's entries of the
    tables named, in full (direct.described); None when its prompt leaves no table out."""

    def __init__(
        self,
        question: str,
        snapshot: KnowledgeSnapshot,
        run_sql: Callable[..., QueryResult],
        explore: Explore,
        describe: Callable[[set[str]], dict[str, Any]] | None = None,
    ) -> None:
        self.question, self.snapshot = question, snapshot
        self.limits, self.scan_bytes = explore.limits, explore.scan_bytes
        self.client, self._until = explore.client, explore.until
        self.talk = Conversation()
        self.looks: list[Looked] = []
        self.inspected: list[str] = []
        self.learned: list[Learned] = []
        self.held: list[Held] = []
        self.turns = 0
        self.scanned = 0
        # The tokens what it is told may still add to its prompt; None: not held.
        self.room: int | None = None
        self._run, self._describe = run_sql, describe
        self._seconds = 0.0
        self._seen: dict[str, int] = {}
        self._checked: dict[str, Held] = {}

    @property
    def inspects(self) -> bool:
        return self._describe is not None

    def rules(self) -> str:
        return rules(self.limits, inspect=self.inspects)

    def tools(self) -> list[dict[str, Any]]:
        return tools(inspect=self.inspects)

    # What is left of the budgets.

    def open(self) -> bool:
        """Whether a further turn may ask to see more."""
        return (
            self.in_time()
            and self.turns < self.limits.turns
            and self._seconds < self.limits.seconds
        )

    def in_time(self) -> bool:
        return self._until is None or time.monotonic() < self._until

    def left(self) -> int | None:
        """The bytes the question may still scan; None: each query is held alone."""
        return None if self.scan_bytes is None else max(0, self.scan_bytes - self.scanned)

    def options(self) -> dict[str, Any]:
        """What the final SQL may still scan, as its runner takes it."""
        left = self.left()
        return {} if left is None else {"max_scanned_bytes": max(1, left)}

    # A turn: what the model asked to see, read together and told to it.

    def turn(self, calls: Sequence[dict[str, Any]]) -> bool:
        """What the model asked for in one turn, its results told to it as that turn's.
        False when it had no turn left: each call is told so, and nothing is read."""
        opened = self.open()
        self.turns += 1
        results: dict[str, tuple[str, bool]] = {}
        jobs: list[_Job] = []
        room = self.limits.looks - sum(look.status != "refused" for look in self.looks)
        for call in calls:
            if not opened:
                results[call["toolUseId"]] = _CLOSED, True
            elif call.get("name") == INSPECT and self.inspects:
                results[call["toolUseId"]] = self._inspected(call)
            elif call.get("name") == EXPLORE:
                got = self._asked(call, closed=len(jobs) >= room)
                if isinstance(got, _Job):
                    jobs.append(got)
                else:
                    results[call["toolUseId"]] = got, True
            else:
                results[call["toolUseId"]] = "no such tool", True
        for job, said in zip(jobs, self._read(jobs), strict=True):
            results[job.call] = said
        self.talk.told("", results)
        return opened

    def _asked(self, call: dict[str, Any], *, closed: bool) -> _Job | str:
        """A look past every gate, ready to run; or why it is not run."""
        try:
            asked = LookAsked.model_validate(decoded(call["input"]))
        except ValidationError as error:
            return f"the call is not in the tool's form: {error}"
        looked = Looked(
            number=len(self.looks) + 1, why=asked.why.strip(), sql=asked.sql, status="refused"
        )
        self.looks.append(looked)
        try:
            if closed:
                raise Refused(_CLOSED)
            sql, base, tables = admitted(self.snapshot, self.question, asked.sql)
            runs = _held(self.snapshot, self.question, tables, sql)
            key = canonical_sql_hash(sql)
            if key in self._seen:
                raise Refused(f"the same SQL as look {self._seen[key]}: read its result above")
            share = self._share()
            if share is not None:
                bound = upper_bound(self.snapshot, sql)
                if share <= 0 or (bound is not None and bound > share):
                    raise Refused(
                        "it would read more than the looks may: keep it to fewer partitions "
                        "or days, or ask for the fact another way"
                    )
        except (QueryFailed, NotReadOnly, sqlglot.errors.SqlglotError) as error:
            looked.reason = str(error)[:500]
            return f"look {looked.number} was not run: {looked.reason}"
        self._seen[key] = looked.number
        looked.sql, looked.tables, looked.status = sql, sorted(tables), "failed"
        return _Job(call["toolUseId"], looked, at_most(runs, self.limits.rows + 1), base)

    def _share(self) -> int | None:
        """What the looks may still scan of the question's bytes."""
        if self.scan_bytes is None:
            return None
        return max(0, int(self.scan_bytes * self.limits.scan_share) - self.scanned)

    def read_count(self) -> int:
        """Only completed intermediate reads, never refusals, failures or schema lookups."""
        return sum(look.status == "read" for look in self.looks)

    def _read(self, jobs: list[_Job]) -> list[tuple[str, bool]]:
        """Each look run, all at once, and what the model is told of it."""
        if not jobs:
            return []
        share = self._share()
        options: dict[str, Any] = {"timeout_s": max(1.0, self.limits.seconds - self._seconds)}
        if share is not None:
            options["max_scanned_bytes"] = max(1, share // len(jobs))

        def read(job: _Job) -> QueryResult | QueryFailed:
            started = time.monotonic()
            with span("look", number=job.looked.number) as record:
                try:
                    found: QueryResult | QueryFailed = self._run(job.base, job.sql, **options)
                except QueryFailed as error:
                    found = error
                record["answered"] = not isinstance(found, QueryFailed)
            job.looked.ms = int((time.monotonic() - started) * 1000)
            return found

        path_progress.doing("direct_explore", read=self.read_count(), running=len(jobs))
        with ThreadPoolExecutor(max_workers=len(jobs), thread_name_prefix="look") as pool:
            running = [pool.submit(copy_context().run, read, job) for job in jobs]
            found = [r.result() for r in running]
        self._seconds += max(job.looked.ms for job in jobs) / 1000
        return [self._told(job.looked, got) for job, got in zip(jobs, found, strict=True)]

    def _told(self, looked: Looked, got: QueryResult | QueryFailed) -> tuple[str, bool]:
        """What the model is told of a look that ran, its record filled."""
        looked.scanned_bytes = got.scanned_bytes
        self.scanned += got.scanned_bytes
        if isinstance(got, QueryFailed):
            looked.reason = str(got)[:500]
            return f"look {looked.number} failed: {looked.reason}", True
        looked.status = "read"
        rows = [[self._cell(v) for v in row] for row in got.rows[: self.limits.rows]]
        looked.more = len(got.rows) > len(rows)

        def said() -> str:
            body: dict[str, Any] = {"look": looked.number, "columns": got.columns, "rows": rows}
            if looked.more:
                body["more_rows"] = True
            return json.dumps(body, ensure_ascii=False)

        while rows and not self._fits(said(), self.limits.shown):
            rows = rows[: len(rows) // 2]
            looked.more = True
        looked.rows = len(rows)
        return self._taken(said()), False

    def _fits(self, said: str, most: int) -> bool:
        return estimated_tokens(said) <= (most if self.room is None else min(most, self.room))

    def _taken(self, said: str) -> str:
        if self.room is not None:
            self.room -= estimated_tokens(said)
        return said

    def _cell(self, value: str | None) -> str | None:
        if value is None or len(value) <= self.limits.cell:
            return value
        return value[: self.limits.cell] + "…"

    # Tables opened from the knowledge.

    def _inspected(self, call: dict[str, Any]) -> tuple[str, bool]:
        """The catalog's entries of the tables asked for, or of those holding the words."""
        assert self._describe is not None
        try:
            asked = InspectAsked.model_validate(decoded(call["input"]))
        except ValidationError as error:
            return f"the call is not in the tool's form: {error}", True
        by_name: dict[str, str] = {}
        for t in self.snapshot.tables:
            by_name[t.id.casefold()] = t.id
            by_name.setdefault(f"{t.database}.{t.name}".casefold(), t.id)
        named = [by_name[n] for a in asked.tables if (n := a.strip().casefold()) in by_name]
        if asked.words.strip():
            from core.query.linking import index_for

            ranked = index_for(self.snapshot).rank(asked.words)
            named += [table for table, score in ranked if score > 0 and table not in self.inspected]
        chosen = list(dict.fromkeys(named))[: self.limits.tables]
        if not chosen:
            return "no table of the knowledge has that name or those words", True
        said = ""
        while chosen:
            said = json.dumps(self._describe(set(chosen)), ensure_ascii=False, default=str)
            if self._fits(said, self.limits.described):
                break
            chosen.pop()
        if not chosen:
            return "too long to show here: answer from what is shown", True
        self.inspected += [t for t in chosen if t not in self.inspected]
        return self._taken(said), False

    # The final SQL's premises.

    def check(self, premises: Sequence[Premise]) -> list[Held]:
        """Whether the data holds each of `premises` now (held_now), within what the
        question may still scan; one answered for it already is not asked again."""
        new = {p.check: p for p in premises if p.check not in self._checked}
        if new:
            path_progress.doing("direct_check", read=self.read_count())
        held, scanned = held_now(
            list(new.values()), self.snapshot, self.question, self._run, self.left()
        )
        self.scanned += scanned
        found = self._checked | dict(zip(new, held, strict=True))
        self._checked = {check: h for check, h in found.items() if h.holds is not None}
        said = {p.check: p.said.strip() for p in premises}
        return [found[check].model_copy(update={"said": words}) for check, words in said.items()]

    def explored(self) -> Explored | None:
        """What is kept with the answer; None when nothing was looked at, opened or rested
        on. A learned fact is kept as said of a look that ran, and of what the catalog
        holds."""
        if not self.looks and not self.inspected and not self.held:
            return None
        read = {look.number for look in self.looks if look.status == "read"}
        names = {
            name.casefold(): name
            for t in self.snapshot.tables
            for name in (
                f"{t.database}.{t.name}",
                *(f"{t.database}.{t.name}.{c.name}" for c in t.columns),
            )
        }
        return Explored(
            knowledge_version=self.snapshot.version,
            looks=self.looks,
            inspected=self.inspected,
            learned=[
                fact.model_copy(
                    update={
                        "about": [
                            names[a.strip().casefold()]
                            for a in fact.about
                            if a.strip().casefold() in names
                        ]
                    }
                )
                for fact in self.learned
                if fact.look in read and fact.fact.strip()
            ],
            rests_on=self.held,
        )


# How an engine writes a boolean.
_TRUTH = {"true": True, "false": False, "1": True, "0": False}


def held_now(
    premises: Sequence[Premise],
    snapshot: KnowledgeSnapshot,
    question: str,
    run: Callable[..., QueryResult],
    left: int | None = None,
) -> tuple[list[Held], int]:
    """Whether the data holds each of `premises` now, and the bytes read to know it: each
    check past the gates (admitted) and run, all at once, each within its share of `left`
    bytes when that is given. Not known (`holds` None), with why, where one could not be
    asked."""
    if not premises:
        return [], 0
    options = {} if left is None else {"max_scanned_bytes": max(1, left // (len(premises) + 1))}

    def held(premise: Premise) -> tuple[Held, int]:
        found, scanned = Held(said=premise.said.strip(), check=premise.check), 0
        with span("premise") as record:
            try:
                sql, base, tables = admitted(snapshot, question, premise.check, defaults=False)
                found.check = sql
                got = run(base, at_most(_held(snapshot, question, tables, sql), 2), **options)
                scanned = got.scanned_bytes
                cells = [v for row in got.rows for v in row]
                value = str(cells[0]).strip().lower() if len(cells) == 1 else ""
                if value not in _TRUTH:
                    raise Refused("a check gives one row with one boolean column")
                found.holds = _TRUTH[value]
            except QueryFailed as error:
                scanned = scanned or error.scanned_bytes
                found.reason = str(error)[:500]
            except (NotReadOnly, sqlglot.errors.SqlglotError) as error:
                found.reason = str(error)[:500]
            record["holds"] = found.holds
        return found, scanned

    with ThreadPoolExecutor(max_workers=len(premises), thread_name_prefix="premise") as pool:
        jobs = [pool.submit(copy_context().run, held, p) for p in premises]
        done = [job.result() for job in jobs]
    return [found for found, _ in done], sum(scanned for _, scanned in done)
