"""Where a question's SQL runs and what of the data it may read: the source a table's data
lies in, the member's scope (the firewall's, and the engine's policy beside it), the rules
a member may not see applied unseen.
"""

import logging
import os
import re
import threading
from collections.abc import Callable
from typing import Any

from application.analysis.analysis import QueryFactory, ScopedQuery, Stop
from application.artifacts import ArtifactStore
from application.projects import current_account
from application.projects.csv_warehouse import project_output
from application.projects.source_access import copy_output
from application.projects.source_store import (
    CsvConfig,
    Source,
    SourceRepository,
    WarehouseCopyConfig,
    load_catalog,
)
from application.questions.calculation_reuse import current_reuse, deterministic
from application.settings import get_settings
from core.analysis.athena import QueryFailed, QueryResult
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.sql import hidden_rule_reads, row_rules, with_row_rules
from core.query.alike_tables import execution_selection, selected_conflict
from core.query.data_availability import ensure_sql_available
from core.query.execution_trace import fingerprint, in_context, span
from core.query.firewall import EVERYTHING, DataScope, Refused, guard_sql, source_columns
from core.query.retry_policy import SelectionMismatch
from core.query.row_cap import at_most
from core.query.row_policy import has_row_policies, require_row_policies
from core.query.row_scope import fenced_tables, restricted_sql, restrictions, rule_reads
from core.query.spec import ROWS_SHOWN
from core.sources import scope_policy
from core.sources.athena_glue import AthenaGlueConfig
from core.stopping import Cancelled
from core.stopping import check as check_stopped

log = logging.getLogger(__name__)


def readable_under(snapshot: KnowledgeSnapshot, scope: DataScope) -> set[str]:
    """What a scoped person's session policy lets them read: their tables, and what the
    rules they cannot see read for them (rows no figure counts, the rows they may read);
    every table for a person with no table scope."""
    if scope.tables is None:
        return {t.id for t in snapshot.tables}
    return {*scope.tables, *hidden_rule_reads(snapshot), *rule_reads(snapshot, scope.rows)}


def later_sql(sql: str) -> str:
    """SQL a path after the QuerySpec wrote, as it runs: it reads what it says, so one row
    beyond those shown, and the answer says it was cut only when there were more."""
    return at_most(sql, ROWS_SHOWN + 1)


# A table the engine refused under a scope's session policy, as Athena says it: named as
# not there (TABLE_NOT_FOUND), and said to the person as outside their scope when it is.
OUT_OF_SCOPE = "source.out_of_scope"

# The table Athena says is not there: [catalog.]database.table, quoted or not.
_NOT_THERE = re.compile(r"Table '?(?:[\w-]+\.)?([\w-]+\.[\w-]+)'? does not exist", re.I)


class Billed:
    """What a question's queries were billed, answered or not (a query stopped at its cap,
    one that failed, a check, a later path's): added from every thread they run on."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.bytes = 0

    def add(self, scanned: int) -> None:
        with self._lock:
            self.bytes += scanned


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
    from core.knowledge.sql import execution_tables
    from core.query.firewall import SourceColumns

    locations = {
        t.id: (t.database, t.name)
        for t in execution_tables(snapshot).values()
        if t.source_id == source_id and t.id in widened
    }
    return SourceColumns(widened, locations, snapshot.table_aliases), DataScope(
        tables=None if scope.tables is None else scope.tables | set(reads),
        denied_columns=frozenset(c for c in scope.denied_columns if c not in allowed),
        no_star=frozenset(reads),
        rows=scope.rows,
    )


class ScopedSql:
    """QuestionRunner's SQL runners over a member's scope (scoped_sql): mixed into the runner."""

    # What it reads of the runner it is mixed into (question_runner.QuestionRunner).
    artifacts: ArtifactStore
    sources: SourceRepository
    query_factory: QueryFactory
    scoped_query: ScopedQuery | None
    _places: dict[str, list[scope_policy.Located]]
    scopes: Callable[[str, str], DataScope]
    snapshot: Callable[..., KnowledgeSnapshot]

    def later_runner(
        self,
        project_id: str,
        scope: DataScope,
        billed: Billed | None = None,
        stop: Stop | None = None,
    ) -> Callable[[KnowledgeSnapshot], Callable[..., QueryResult]]:
        """The runner of SQL the paths after the QuerySpec write (Ontop, the model): over
        the knowledge given, capped to one row beyond those shown (later_sql)."""

        def run_sql(snapshot: KnowledgeSnapshot) -> Callable[..., QueryResult]:
            run = self.sql_runner(project_id, snapshot, scope, billed, stop)

            def limited(table: str, sql: str, *rest: Any, **options: Any) -> QueryResult:
                return run(table, later_sql(sql), *rest, **options)

            return limited

        return run_sql

    def sql_runner(
        self,
        project_id: str,
        snapshot: KnowledgeSnapshot,
        scope: DataScope = EVERYTHING,
        billed: Billed | None = None,
        stop: Stop | None = None,
    ) -> Callable[..., QueryResult]:
        """`run(table, sql)` runs `sql` where the source of `table` lives, if it only
        reads that source's tables and what `scope` lets the person see; stopped past
        `max_scanned_bytes` or `timeout_s` when given, within the question's own limits. A plan
        (`EXPLAIN <query>`) only with `plan`: a verification's, never SQL a model or a
        steward wrote. What each query was billed, answered or not, is added to
        `billed`. `stop`: the question they run for; stopped by its asker, a query is not
        begun, and one running is stopped (Cancelled, its scan billed)."""
        policies = has_row_policies(snapshot)
        if policies:
            snapshot = with_row_rules(snapshot)
        scope = scope.translated(snapshot.table_aliases)
        stopping = {"stop": stop} if stop is not None else {}
        reuse = current_reuse()
        selection = execution_selection()

        def run(*asked: Any, **options: Any) -> QueryResult:
            check_stopped(stop.requested if stop is not None else None)
            try:
                with span("sql", request_hash=fingerprint([asked, options])) as timing:
                    result = read(*asked, **options)
                    timing["scanned_bytes"] = getattr(result, "scanned_bytes", None)
            except (QueryFailed, Cancelled) as error:
                if billed is not None:
                    billed.add(error.scanned_bytes)
                raise
            if billed is not None:
                billed.add(result.scanned_bytes)
            return result

        def read(
            table: str,
            sql: str,
            checked: str | None = None,
            *,
            max_scanned_bytes: int | None = None,
            timeout_s: float | None = None,
            plan: bool = False,
            measure_data_clock: bool = False,
        ) -> QueryResult:
            source_id = snapshot.table(table).source_id
            within: dict[str, Any] = {"timeout_s": timeout_s} if timeout_s is not None else {}
            source = self.sources.get(project_id, source_id)
            if source is None:
                raise LookupError(f"{table}의 소스 {source_id}가 없습니다.")
            columns = source_columns(snapshot, source_id)
            read = guard_sql(checked or sql, columns, scope, plan=plan)
            if scope.rows and set(read) & fenced_tables(snapshot, scope.rows):
                # A row scope: a table it cannot say whose rows are is out of the
                # person's view (row_scope.restrictions), whoever wrote the SQL.
                raise Refused("볼 수 있는 행이 정해지지 않은 테이블이라 읽지 않습니다.")
            if not plan:
                ensure_sql_available(snapshot, sql, source_id)
            if selection is not None and selection[1]:
                conflict = selected_conflict(snapshot, selection[0], set(read), selection[1])
                if conflict is not None:
                    raise SelectionMismatch()
            hidden = policies and any(row_rules(snapshot, snapshot.table(t)).hidden for t in read)
            if checked is None and hidden:
                # SQL written for this person (by a model, a steward) cannot leave out the
                # rows a rule they may not see excludes: it does not run over that table.
                raise Refused(
                    "볼 수 없는 규칙이 있는 테이블은 직접 쓴 SQL로 읽지 않습니다. "
                    "질문으로 물어 주세요."
                )
            if checked is not None:
                # `checked` is `sql` without the row rules, and the project's default filters,
                # that the person may not see: what they asked is theirs to read; the rules may
                # read those columns too.
                guard_sql(sql, *_with_rules(snapshot, source_id, columns, scope), plan=plan)
            if not plan and not hidden and (checked is not None or not measure_data_clock):
                require_row_policies(snapshot, sql, source_id)
            if scope.rows and not plan:
                # Checked as written; run with each ruled table read as the rows its rules
                # keep (row_scope.restricted_sql), by tables out of their view where those
                # say whose the rows are. A plan shows no rows.
                unseen = {
                    t: (database, name)
                    for t, (of, database, name) in rule_reads(snapshot, scope.rows).items()
                    if of == source_id
                }
                sql = restricted_sql(
                    sql,
                    {**columns.locations, **unseen},
                    restrictions(snapshot, scope.rows)[0],
                )

            def execute() -> QueryResult:
                if self.scoped_query is not None:
                    try:
                        policy = self._scope_policy(source, snapshot, scope)
                    except scope_policy.PolicyRefused as error:
                        log.warning("%s source=%s", error.code, source.id)
                        raise Refused(str(error)) from error
                    if policy is not None:
                        try:
                            return self.scoped_query(
                                source, policy, max_scanned_bytes, **stopping, **within
                            )(sql)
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
                    return self.query_factory(
                        source, lambda _: None, max_scanned_bytes, **stopping, **within
                    )(sql)
                return self.query_factory(source, lambda _: None, **stopping, **within)(sql)

            if reuse is not None and not plan and deterministic(sql):
                return reuse.run(
                    [table, sql, checked, max_scanned_bytes, plan],
                    lambda: self.sources.get(project_id, source_id),
                    execute,
                )
            return execute()

        return in_context(run)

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
        if (
            source.config.catalog
            or source.config.table_bucket
            or (
                source.config.account_mode == "external"
                and source.config.connection not in (None, "glue")
            )
        ):
            log.info("scope.engine_unenforced source_kind=%s", source.config.connection)
            return None
        role = source.config.role_arn
        if source.config.account_mode == "current":
            role = current_account.reader_role(source.config, source.project_id, get_settings())
            if not role:
                raise scope_policy.PolicyRefused(
                    "scope.reader_missing", "현재 계정의 제한된 조회 권한이 설정되지 않았습니다."
                )
        return scope_policy.session_policy(
            account=scope_policy.account_of(role),
            region=source.config.region,
            workgroup=source.config.workgroup,
            output_location=source.config.output_location,
            readable=readable,
            known=self._located(source),
            captured_at=source.capture.captured_at if source.capture else None,
        )

    def _scope_policy(
        self, source: Source, snapshot: KnowledgeSnapshot, scope: DataScope
    ) -> str | None:
        """The session policy a scoped person's queries of `source` are held to; None
        for a person with no table scope, or a source the engine cannot hold (not a Glue
        catalog: JDBC, a connector, S3 Tables), which the firewall alone guards.
        PolicyRefused, coded, when the scope cannot be held within what AWS takes."""
        if scope.tables is None:
            return None
        if snapshot.identifier_format == "legacy":
            return self.policy_for(source, readable_under(snapshot, scope))
        allowed = readable_under(snapshot, scope.translated(snapshot.table_aliases))
        from core.knowledge.sql import execution_tables

        physical = {
            f"{t.database}.{t.name}"
            for t in execution_tables(snapshot).values()
            if t.source_id == source.id and t.id in allowed
        } | {
            f"{database}.{name}"
            for of, database, name in rule_reads(snapshot, scope.rows).values()
            if of == source.id
        }
        return self.policy_for(source, physical)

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
