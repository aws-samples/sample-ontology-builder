"""The paths after the QuerySpec, as a question's person may take them: Ontop (the
model writes SPARQL over the mapping, Ontop writes the SQL) and SQL the model writes.

Each runs its SQL through `run_sql`, the runner's firewall over the person's scope.
"""

import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from hashlib import sha256
from typing import Any

from application.questions.answer_metrics import ontop_projection_unread
from application.questions.scoped_sql import later_sql
from application.questions.translation import Translate as Translate
from application.questions.translation_preparation import Preparation, begin
from core.analysis.athena import QueryFailed, QueryResult
from core.knowledge.identifiers import physical_ids
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.ontop_rows import ExpandError, TableAsk, expand
from core.knowledge.sql import row_rules, without_hidden_rules
from core.query import given_numbers, path_progress
from core.query.asked_outputs import (
    UNWRITTEN_FORM,
    labelled,
    unshown,
    unwritten_forms,
    unwritten_said,
)
from core.query.asked_outputs import said as unshown_said
from core.query.asked_words import asked as asked_sentence
from core.query.column_schema import unknown_schema
from core.query.default_filter import DEFAULT_UNAPPLIED, required_conditions, unapplied_defaults
from core.query.evaluate import NotReadOnly, read_only_tables
from core.query.exact_numbers import column_types, exact_numbers
from core.query.execution_trace import mark, span
from core.query.grounding import check as grounding_check
from core.query.headings import by_variable
from core.query.lean import Lean
from core.query.like_named import sql_misread
from core.query.notes import note, plain, texts
from core.query.ontop_averages import without_filled_averages
from core.query.ontop_depth import TooDeep, shallower
from core.query.ontop_head import (
    PROJECTION_UNREAD,
    ProjectedResult,
    Unread,
    projected,
    projected_with_schema,
)
from core.query.ontop_order import (
    ProjectionAnalysis,
    analyze_projection,
    calendar_window,
    checked_ordinary_keys,
    default_order,
)
from core.query.path import PathAnswer, StatedPeriod, types_for
from core.query.proposals import left_unasked, unasked_undefined
from core.query.read import answer_read
from core.query.result_window import (
    ORDER_UNPROVED,
    ORDER_UNPROVED_MESSAGE,
    TIME_AXIS_REPAIR,
    TIME_AXIS_UNPROVED,
    ResultWindow,
    TimeAxisUnproved,
    WindowUnsupported,
    authored_slice,
    authored_window,
    ordered_window,
    unproved_cut,
)
from core.query.rules_unheld import RULE_UNHELD
from core.query.shown_values import shown_with_schema
from core.query.sparql import (
    ANSWERED_AFTER,
    ANSWERED_AFTER_SAID,
    PROJECTION_DROPPED,
    UNGROUPED,
    SparqlAnswer,
    Unreadable,
    aggregates_through_unmapped,
    asked_periods,
    dropped_projection,
    fitted_vocabulary,
    named_keys,
    rule_notes,
    rules_said,
    same_query_structure,
    to_sparql,
    ungrouped,
    unmapped_namesakes,
)
from core.query.sparql_kinds import NEVER_COMPUTED, as_held, never_computed
from core.query.text_match import insensitive_like
from core.query.told_parts import Unheld, formulas_asked, in_hand, sparql_repair, sql_unheld
from core.query.unrequired_properties import made_optional
from core.query.withheld_defaults import Unreached, held_sql
from core.stopping import Stopped, answered_after
from core.stopping import check as check_stopped

log = logging.getLogger(__name__)

# The code a path refusal is counted by (the fallthrough log) and said with.
PROVED_EMPTY = "ontop.proved_empty"
# A column's values read as numbers no one gave, still after the SPARQL was told so.
MAPPING_UNSOURCED = "told.mapping_unsourced"


def _proved_empty(sparql: str, tokens: dict[str, int]) -> PathAnswer:
    """Ontop proved the answer empty from the mapping alone (EMPTY, or a query of no
    table): the SPARQL asks what no triple holds (a class as a property, a typed date
    against text). Not answered here; the SQL the model writes takes the question. An
    answer whose SQL runs and finds no rows stays an answer."""
    return PathAnswer(
        status="not_answerable",
        source=sparql,
        message=(
            f"[{PROVED_EMPTY}] Ontop이 매핑만으로 빈 결과를 증명했습니다: "
            "질의가 그래프에 없는 것을 묻습니다."
        ),
        failure_code=PROVED_EMPTY,
        tokens=tokens,
    )


def sparql_path(
    *,
    project_id: str,
    client: Any,
    model_id: str,
    today: date,
    translate: Translate,
    run_sql: Callable[[KnowledgeSnapshot], Callable[..., QueryResult]],
    stopped: Stopped | None = None,
    lean: Lean | None = None,
) -> Callable[[str, KnowledgeSnapshot, tuple[StatedPeriod, ...]], PathAnswer]:
    """`run_sql(snapshot)`: the runner for the knowledge the question is read with. `lean`:
    its writer records why it refuses by kind (core.query.lean)."""

    def run(
        question: str, snapshot: KnowledgeSnapshot, periods: tuple[StatedPeriod, ...] = ()
    ) -> PathAnswer:
        if missing := grounding_check(snapshot, question):
            return PathAnswer(
                status="not_answerable", message=f"[{missing.code}] {missing.message}"
            )
        preparation = begin(translate, project_id, snapshot.version, stopped)
        try:
            return prepared_run(question, snapshot, periods, preparation)
        finally:
            if preparation is not None:
                preparation.close()

    def prepared_run(
        question: str,
        snapshot: KnowledgeSnapshot,
        periods: tuple[StatedPeriod, ...],
        preparation: Preparation | None,
    ) -> PathAnswer:
        fitted = fitted_vocabulary(snapshot)
        first = written_and_run(question, snapshot, periods, fitted, None, preparation)
        if first.status == "answered" and first.source and first.sql:
            return held_to_told(question, snapshot, periods, fitted, first, preparation)
        if first.failure_code not in {DEFAULT_UNAPPLIED, TIME_AXIS_UNPROVED} or not first.source:
            return first
        if answered_after():
            mark("path.yielded", path="ontop")
            return first
        # Its SQL missing the person's default filter: the SPARQL written again once,
        # told the condition required (as the model's SQL is: direct.py); missed again,
        # passed on, never run.
        diagnosis = TIME_AXIS_REPAIR if first.failure_code == TIME_AXIS_UNPROVED else first.message
        again = written_and_run(
            question, snapshot, periods, fitted, (first.source, diagnosis), preparation
        )
        spent = {
            k: first.tokens.get(k, 0) + again.tokens.get(k, 0)
            for k in {*first.tokens, *again.tokens}
        }
        return again.model_copy(update={"tokens": spent})

    def held_to_told(
        question: str,
        snapshot: KnowledgeSnapshot,
        periods: tuple[StatedPeriod, ...],
        fitted: Any,
        first: PathAnswer,
        preparation: Preparation | None,
    ) -> PathAnswer:
        """An answer whose SQL leaves out parts of a definition in hand (told_parts): its
        SPARQL written again once, told exactly what is missing (as the model's SQL is:
        direct.py). The answer holding fewer of them missing is kept, the first on a tie
        or when the second is no answer; what is still missing is said in its notes
        (answer.py, told_parts.said)."""

        reading: dict[str, int] = {}

        def spend(more: dict[str, int]) -> None:
            reading.update({k: reading.get(k, 0) + n for k, n in more.items()})

        reads_numbers = given_numbers.reader(client, model_id, snapshot, spend)

        def with_reading(tokens: dict[str, int]) -> dict[str, int]:
            return {k: tokens.get(k, 0) + reading.get(k, 0) for k in {*tokens, *reading}}

        def lacking(sql: str) -> list[Unheld]:
            # A document's formula the question names read as a like-named column too.
            return [
                *sql_unheld(snapshot, sql, reads_numbers),
                *sql_misread(snapshot, question, sql, in_hand(snapshot)),
            ]

        missing = lacking(first.sql)
        first = first.model_copy(update={"tokens": with_reading(first.tokens)})
        reading.clear()
        if not missing:
            return first
        if answered_after():
            # An answer in hand is not kept waiting for this one to be written again, nor is
            # this one, a part of a definition left out, read before it.
            mark("path.yielded", path="ontop")
            return PathAnswer(
                status="failed",
                source=first.source,
                message=plain(f"[{ANSWERED_AFTER}] {ANSWERED_AFTER_SAID}"),
                failure_code=ANSWERED_AFTER,
                tokens=first.tokens,
            )
        log.info("ontop.told_unheld %d", len(missing))
        again = written_and_run(
            question,
            snapshot,
            periods,
            fitted,
            (first.source, sparql_repair(missing)),
            preparation,
        )
        better = (
            again.status == "answered"
            and bool(again.sql)
            and len(lacking(again.sql)) < len(missing)
        )
        kept = again if better else first
        invented = [u for u in lacking(kept.sql) if u.kind == "mapping"]
        spent = with_reading(
            {
                k: first.tokens.get(k, 0) + again.tokens.get(k, 0)
                for k in {*first.tokens, *again.tokens}
            }
        )
        if invented:
            # Told, and still reading a column's values as numbers no one gave: never
            # answered so; the model's SQL, held to the same, tries (value_mappings).
            return PathAnswer(
                status="not_answerable",
                source=kept.source,
                message=asked_sentence("mapping_unsaid", options="", word=invented[0].term),
                failure_code=MAPPING_UNSOURCED,
                tokens=spent,
            )
        return kept.model_copy(update={"tokens": spent})

    def written_and_run(
        question: str,
        snapshot: KnowledgeSnapshot,
        periods: tuple[StatedPeriod, ...],
        fitted: Any,
        repair: tuple[str, str] | None,
        preparation: Preparation | None,
    ) -> PathAnswer:
        path_progress.doing("ontop_write")
        written, tokens = to_sparql(
            question,
            snapshot,
            client,
            model_id,
            today,
            fitted=fitted,
            periods=periods,
            repair=repair,
            lean=lean is not None,
        )
        if written._failure:
            # Refused by the loop itself (a repair that came back wrong again, an answer
            # cut off): the path failed, coded, so the next path runs and its words are
            # never the refusal shown (answer._said_by_a_later_path; BIRD-Interact s2g:
            # "[sparql.repair_failed] SPARQL을 …" ended an English answer).
            return PathAnswer(
                status="failed",
                message=plain(written.reason),
                failure_code=written._failure,
                tokens=tokens,
            )
        if not written.answerable:
            return PathAnswer(
                status="not_answerable",
                message=plain(written.reason),
                undefined=written.undefined,
                refused_for=written.refused_for,
                lacks=written.lacks,
                said=written.said,
                tokens=tokens,
            )
        if written.rules_unheld:
            # What a document says of the figure asked that the SPARQL, by its writer's own
            # word, does not hold: another figure (rules_unheld), passed on to the SQL the
            # model writes, which may hold it.
            return PathAnswer(
                status="not_answerable",
                source=written.sparql,
                message=asked_sentence("rule_unheld", options="", word=written.rules_unheld[0]),
                failure_code=RULE_UNHELD,
                said=written.said,
                tokens=tokens,
            )
        if unasked := left_unasked(snapshot, written.outputs, formulas_asked()):
            # A figure left out that no one was asked for: never answered as a part
            # (proposals.left_unasked). Passed on to the SQL the model writes, which is
            # sent back once to ask it, and asks it back if left out so again.
            asking = unasked_undefined(unasked[0])
            return PathAnswer(
                status="not_answerable",
                source=written.sparql,
                message=asking.question,
                undefined=[asking],
                said=written.said,
                tokens=tokens,
            )
        if forms := unwritten_forms(written.outputs):
            # Asked as a JSON array or an object in one cell: no SPARQL 1.1 value is either
            # (a GROUP_CONCAT is a string); asked as the values joined into one text: a
            # GROUP_CONCAT joins them in no set order. Passed on to the SQL the model writes.
            return PathAnswer(
                status="not_answerable",
                source=written.sparql,
                message=unwritten_said(forms),
                failure_code=UNWRITTEN_FORM,
                outputs=written.outputs,
                tokens=tokens,
            )
        # A key the SELECT writes out again is read by its name, as SPARQL 1.1 asks; a
        # true or false is written as its column holds it (sparql_kinds); a column nothing
        # requires is read under OPTIONAL, so a row without it is kept
        # (unrequired_properties).
        held = as_held(snapshot, named_keys(written.sparql))
        written = written.model_copy(update={"sparql": made_optional(snapshot, held)})
        if (
            repair is not None
            and repair[1] == TIME_AXIS_REPAIR
            and not same_query_structure(written.sparql, repair[0])
        ):
            return PathAnswer(
                status="not_answerable",
                source=repair[0],
                message=ORDER_UNPROVED_MESSAGE,
                failure_code=TIME_AXIS_UNPROVED,
                tokens=tokens,
            )
        try:
            namesakes = unmapped_namesakes(snapshot, written.sparql)
            through = aggregates_through_unmapped(snapshot, written.sparql)
            # What it asks of each dated table's days: the partitions each is read on.
            asked = asked_periods(snapshot, written.sparql)
            loose = ungrouped(written.sparql)
        except Unreadable as error:
            # Which figure it computes cannot be told: not answered here, passed on.
            return PathAnswer(
                status="not_answerable",
                source=written.sparql,
                message=f"SPARQL이 계산하는 지표를 읽지 못했습니다: {error}"[:500],
                tokens=tokens,
            )
        if loose:
            # Not SPARQL 1.1, and Ontop fails on it: passed on before it is asked.
            return PathAnswer(
                status="not_answerable",
                source=written.sparql,
                message=(
                    f"[{UNGROUPED}] {', '.join('?' + v for v in loose)}: GROUP BY가 두지 않는 "
                    "값을 SELECT가 읽습니다(묶는 식은 GROUP BY (식 AS ?v)로 이름 붙여야 합니다)."
                ),
                failure_code=UNGROUPED,
                tokens=tokens,
            )
        if never := never_computed(snapshot, written.sparql):
            # An error on every row: its FILTER keeps none, its value is empty, and an IF
            # or a COALESCE over it gives every row its other side. Nothing would fail,
            # and what comes back is not what was asked.
            return PathAnswer(
                status="not_answerable",
                source=written.sparql,
                message=(
                    f"[{NEVER_COMPUTED}] {'; '.join(never)}: 종류가 다른 값의 비교나 셈이라 "
                    "SPARQL에서는 어느 행에서도 값이 되지 않습니다."
                )[:500],
                failure_code=NEVER_COMPUTED,
                tokens=tokens,
            )
        if through:
            # A row of such a table, reached through a join, stands for the rows joined.
            return PathAnswer(
                status="not_answerable",
                source=written.sparql,
                message=(
                    f"{', '.join(through)}: 이 경로에서는 조인으로 닿은 행을 세거나 더하지 "
                    "않습니다(그 테이블의 행이 아니라 조인된 행입니다)."
                ),
                tokens=tokens,
            )
        if namesakes:
            # Its figure has a namesake Ontop cannot read: the SQL the model writes can.
            return PathAnswer(
                status="not_answerable",
                source=written.sparql,
                message=(
                    f"{', '.join(namesakes)}: 같은 이름의 지표가 이 경로로 읽을 수 없는 "
                    "테이블에도 있어, 어느 것을 묻는지 여기서 정하지 않습니다."
                ),
                tokens=tokens,
            )
        # Translated on the mapping of the version the question is read with.
        check_stopped(stopped)
        if preparation is not None and (failure := preparation.failure(stopped)) is not None:
            return PathAnswer(
                status="failed",
                source=written.sparql,
                message=failure,
                failure_code="ontop.preparation_failed",
                tokens=tokens,
            )
        path_progress.doing("ontop_translate")
        translated = translate(project_id, snapshot.version, written.sparql)
        if "sql" not in translated:
            message = translated.get("error", str(translated))
            return PathAnswer(
                status="failed", source=written.sparql, message=str(message)[:500], tokens=tokens
            )
        # Even a translation the first parser read can exhaust the stack when
        # its projections or row limit are checked. At most one local retry,
        # always from the native SQL and original head, before any warehouse read.
        started = False
        scanned = 0

        def read(*args: str) -> QueryResult:
            nonlocal started, scanned
            started = True
            found = run_sql(snapshot)(*args)
            scanned = found.scanned_bytes
            return found

        sql, head = translated["sql"], translated.get("head")
        for retry in (False, True):
            try:
                if retry:
                    sql, _ = shallower(sql)
                return checked_translation(
                    question, snapshot, fitted, written, tokens, asked, sql, head, read
                )
            except TooDeep:
                break
            except RecursionError:
                if started:
                    break
        # Preserve charges without logging a parser traceback or returning
        # unchecked SQL. The next path can still answer the question.
        return PathAnswer(
            status="failed",
            message="Ontop이 만든 SQL의 중첩이 너무 깊어 검증할 수 없습니다.",
            failure_code="ontop.sql_depth",
            tokens=tokens,
            scanned_bytes=scanned,
        )

    def checked_translation(
        question: str,
        snapshot: KnowledgeSnapshot,
        fitted: Any,
        written: SparqlAnswer,
        tokens: dict[str, int],
        asked: dict[str, TableAsk],
        sql: str,
        head: str | None,
        read: Callable[..., QueryResult],
    ) -> PathAnswer:
        if sql:
            # An average of no value is none, not the 0 Ontop writes for it.
            sql, head = without_filled_averages(written.sparql, sql, head)
            # A text's containment whatever its letters' case, as the compiler reads it.
            sql = insensitive_like(sql)
        if sql and snapshot._source_context:
            try:
                missing = grounding_check(snapshot, question, read_only_tables(sql))
            except NotReadOnly:
                missing = None  # The existing SQL firewall below handles this.
            if missing:
                return PathAnswer(
                    status="not_answerable",
                    message=f"[{missing.code}] {missing.message}",
                    tokens=tokens,
                )
        if not sql:
            # Proved empty from the mapping before any data is read: a query that asks
            # what the graph cannot hold, not an answer of no rows. Passed on.
            return _proved_empty(written.sparql, tokens)
        if not head and dropped_projection(written.sparql, sql):
            # A variable lost in translation (a breakdown's key with its GROUP BY): the
            # rows would be another figure's. Passed on before it runs. A head says so
            # itself, variable by variable (one native column may make two of them).
            return PathAnswer(
                status="not_answerable",
                source=written.sparql,
                sql=sql,
                message=(
                    f"[{PROJECTION_DROPPED}] Ontop의 SQL이 SPARQL이 고른 값보다 적은 "
                    "컬럼을 돌려줍니다: 묶는 기준이 번역에서 빠졌습니다."
                ),
                failure_code=PROJECTION_DROPPED,
                tokens=tokens,
            )
        try:
            # Ontop's SQL reads the mapping's relations: each is its table's rows view, the
            # rows its rules keep (knowledge/ontop_rows.py).
            expanded = expand(sql, snapshot, asked)
            # The same without the rules the person may not see is what their scope is
            # checked against; the rules may read the columns they read, no more.
            hidden = any(row_rules(snapshot, t).hidden for t in expanded.tables)
            checked = expand(sql, without_hidden_rules(snapshot), asked).sql if hidden else None
            # Compared and ordered unrounded, rounded as decimals (exact_numbers): Ontop
            # writes the rounding SPARQL asks wherever the variable is read.
            expanded = replace(expanded, sql=exact_numbers(expanded.sql, snapshot))
            checked = exact_numbers(checked, snapshot) if checked is not None else None
        except ExpandError as error:
            return PathAnswer(
                status="failed",
                source=written.sparql,
                sql=sql,
                message=f"실행 실패: {error}"[:500],
                tokens=tokens,
            )
        # The SPARQL's own columns, in its order and names, as Ontop's head makes each
        # from the native SQL's. A translator that sends no head: the native columns.
        analysis = ProjectionAnalysis(status="invalid", invalid_reason="missing_head")
        projection_result: ProjectedResult | None = None
        result_window: ResultWindow | None = None
        if written.time_axis is not None and not head:
            return PathAnswer(
                status="not_answerable",
                source=written.sparql,
                message=ORDER_UNPROVED_MESSAGE,
                failure_code=TIME_AXIS_UNPROVED,
                tokens=tokens,
            )
        if head:
            try:
                analysis = analyze_projection(
                    written.sparql, head, snapshot, time_axis=written.time_axis
                )
                types = column_types(snapshot)
                projection_result = projected_with_schema(
                    head,
                    expanded.sql,
                    analysis.outputs if analysis.status == "supported" else None,
                    types,
                )
                projection = projection_result.query
                latest = calendar_window(projection, analysis, snapshot)
                if latest is not None:
                    public = (
                        calendar_window(projected(head, checked, types), analysis, snapshot)
                        if checked
                        else None
                    )
                    if checked is not None and public is None:
                        raise WindowUnsupported("calendar window differs across rule projections")
                    expanded = replace(expanded, sql=latest.sql)
                    checked = public.sql if public is not None else None
                    result_window = public.window if public is not None else latest.window
                else:
                    order = (
                        checked_ordinary_keys(projection, analysis, snapshot)
                        if projection.args.get("order") is None
                        else ()
                    )
                    public_projection = (
                        projected(head, checked, types) if checked is not None else None
                    )
                    if public_projection is not None:
                        public_order = (
                            checked_ordinary_keys(public_projection, analysis, snapshot)
                            if public_projection.args.get("order") is None
                            else ()
                        )
                        if order != public_order:
                            raise WindowUnsupported("ordering differs across rule projections")
                    expanded = replace(
                        expanded,
                        sql=default_order(projection, order).sql("trino"),
                    )
                    checked = (
                        default_order(public_projection, order).sql("trino")
                        if public_projection is not None
                        else None
                    )
            except TimeAxisUnproved:
                return PathAnswer(
                    status="not_answerable",
                    source=written.sparql,
                    message=ORDER_UNPROVED_MESSAGE,
                    failure_code=TIME_AXIS_UNPROVED,
                    tokens=tokens,
                )
            except (Unread, WindowUnsupported) as error:
                # A variable not read from one native column: not shown by position.
                ontop_projection_unread()
                return PathAnswer(
                    status="not_answerable",
                    source=written.sparql,
                    sql=sql,
                    message=(
                        f"[{PROJECTION_UNREAD}] Ontop이 SPARQL의 값을 SQL의 컬럼 하나로 "
                        f"만들지 않습니다: {error}"
                    )[:500],
                    failure_code=PROJECTION_UNREAD,
                    tokens=tokens,
                )
        if result_window is None and authored_slice(sql):
            # A model-authored top/offset is a population selection. Preserve it
            # and do not later mistake LIMIT 1000 for the host's display cap.
            preserved = authored_window(expanded.sql)
            public_preserved = authored_window(checked) if checked is not None else None
            expanded = replace(expanded, sql=preserved.sql)
            checked = public_preserved.sql if public_preserved is not None else None
            result_window = (
                public_preserved.window if public_preserved is not None else preserved.window
            )
        elif result_window is None:
            try:
                ordered = ordered_window(expanded.sql)
            except WindowUnsupported:
                ordered = None
            if ordered is not None:
                try:
                    public_ordered = ordered_window(checked) if checked is not None else None
                except WindowUnsupported:
                    return PathAnswer(
                        status="not_answerable",
                        source=written.sparql,
                        message=ORDER_UNPROVED_MESSAGE,
                        failure_code=ORDER_UNPROVED,
                        tokens=tokens,
                    )
                expanded = replace(expanded, sql=ordered.sql)
                checked = public_ordered.sql if public_ordered is not None else None
                result_window = (
                    public_ordered.window if public_ordered is not None else ordered.window
                )
        # What the person asked for: a rule they may not see is applied, not shown.
        shown = checked or expanded.sql
        try:
            tables = sorted(read_only_tables(expanded.sql))
            if not tables:
                # A query of no table (SELECT 1 AS uselessVariable FROM (SELECT 1) tdummy):
                # Ontop's way of saying the answer is empty.
                return _proved_empty(written.sparql, tokens)
            # Where it runs: the source of a table the person reads (a rule may read one
            # they may not).
            # A physical name read is the table's id only in legacy knowledge.
            where = (
                expanded.tables[0].id
                if expanded.tables
                else physical_ids(snapshot).get(tables[0].lower(), tables[0])
            )
            physical = physical_ids(snapshot)
            logical = {physical[t.lower()] for t in tables if t.lower() in physical}
            if defaults := unapplied_defaults(snapshot, question, logical, expanded.sql):
                return PathAnswer(
                    status="not_answerable",
                    source=written.sparql,
                    sql=shown,
                    message=required_conditions(snapshot, defaults),
                    failure_code=DEFAULT_UNAPPLIED,
                    tokens=tokens,
                )
            try:
                # A default filter the person may not read is added to what runs alone
                # (query/withheld_defaults).
                runs = held_sql(snapshot, question, logical, expanded.sql)
            except Unreached as error:
                return PathAnswer(
                    status="not_answerable",
                    source=written.sparql,
                    sql=shown,
                    message=note(error.args[0]).text,
                    failure_code=DEFAULT_UNAPPLIED,
                    tokens=tokens,
                )
            path_progress.doing("ontop_run")
            found = read(where, runs, *([checked] if checked else []))
            if (result_window is None or result_window.kind == "authored") and unproved_cut(
                expanded.sql, len(found.rows), authored_sql=sql
            ):
                # An unread shape may still return a complete small result. Once
                # its cap can have discarded groups, never publish an arbitrary
                # subset or infer the intended measure from values/column order.
                return PathAnswer(
                    status="not_answerable",
                    source=written.sparql,
                    sql=shown,
                    message=ORDER_UNPROVED_MESSAGE,
                    failure_code=ORDER_UNPROVED,
                    tokens=tokens,
                    scanned_bytes=found.scanned_bytes,
                )
            status = analysis.status
            reason = analysis.invalid_reason or analysis.unsupported_reason
            schema = unknown_schema(len(found.columns))
            if projection_result is not None:
                if tuple(found.columns) != projection_result.columns:
                    status, reason = "invalid", "result_columns_mismatch"
                elif projection_result.invalid_reason:
                    status, reason = "invalid", projection_result.invalid_reason
                else:
                    schema = projection_result.schema
            with span(
                "answer.columns",
                producer="ontop",
                analysis_status=status,
                reason=reason,
                source_sha256=sha256(written.sparql.encode()).hexdigest(),
                sql_sha256=sha256(later_sql(shown).encode()).hexdigest(),
                knowledge_version=snapshot.version,
            ):
                pass
            headings = by_variable(found.columns, written.headings)
            # Its groups of no value and the code labels shown beside codes.
            found, values, shown_schema = shown_with_schema(
                snapshot,
                expanded.sql,
                found,
                schema,
                # A label beside a column only where it shows an asked thing.
                labelled(written.outputs, found.columns),
            )
            missed = unshown(written.outputs, found.columns, found.types, found.rows)
        except (NotReadOnly, QueryFailed, LookupError) as error:
            from core.query.retry_policy import SelectionMismatch

            return PathAnswer(
                status="failed",
                source=written.sparql,
                sql=shown,
                message=f"실행 실패: {error}"[:500],
                tokens=tokens,
                failure_code=error.code if isinstance(error, SelectionMismatch) else "",
            )
        period_notes = [note(code, **dict(params)) for code, params in expanded.notes]
        source_id = next((table.source_id for table in snapshot.tables if table.id == where), None)
        answered = PathAnswer(
            status="answered",
            source=written.sparql,
            sql=shown,
            read=answer_read(
                snapshot,
                shown,
                [*rules_said(snapshot, expanded.tables), *period_notes],
                source_id=source_id,
            ),
            columns=found.columns,
            column_types=types_for(found.columns, found.types),
            column_schema=shown_schema,
            result_window=result_window,
            rows=found.rows,
            notes=[
                *([plain(written.reason)] if plain(written.reason) else []),
                *rule_notes(snapshot, expanded.tables),
                # How its periods were read, as the compiler says it (period.latest, …).
                *texts(period_notes),
                *texts(values),
                *(texts([note("answer.catalog_linked")]) if fitted.linked else []),
                *(texts([note("answer.catalog_trimmed")]) if fitted.dropped else []),
                # What its first SPARQL was sent back for, coded (untold, restricting).
                *written._sent_back,
            ],
            outputs=written.outputs,
            unshown=unshown_said(missed),
            headings=headings,
            said=written.said,
            tokens=tokens,
            scanned_bytes=found.scanned_bytes,
        )
        answered._ran = runs if runs != expanded.sql else ""
        return answered

    return run
