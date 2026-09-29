"""The paths after the QuerySpec, as a question's person may take them: Ontop (the
model writes SPARQL over the mapping, Ontop writes the SQL) and SQL the model writes.

Each runs its SQL through `run_sql`, the runner's firewall over the person's scope.
"""

from collections.abc import Callable
from datetime import date
from typing import Any

from knoria_api import lambdas
from knoria_core.analysis.athena import QueryFailed, QueryResult
from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.knowledge.ontop_rows import ExpandError, expand
from knoria_core.knowledge.sql import row_rules, without_hidden_rules
from knoria_core.query.evaluate import NotReadOnly, read_only_tables
from knoria_core.query.notes import note, texts
from knoria_core.query.path import PathAnswer
from knoria_core.query.sparql import (
    Unreadable,
    aggregates_through_unmapped,
    asked_periods,
    rule_notes,
    to_sparql,
    unmapped_namesakes,
)

# (project, knowledge version, SPARQL) -> {"sql": ...} or {"error": ...}: Ontop's SQL
# over that version's mapping.
Translate = Callable[[str, int, str], dict[str, Any]]


def lambda_translator(function_name: str) -> Translate:
    def translate(project_id: str, version: int, sparql: str) -> dict[str, Any]:
        return lambdas.call(
            function_name, {"project_id": project_id, "version": version, "sparql": sparql}
        )

    return translate


def sparql_path(
    *,
    project_id: str,
    client: Any,
    model_id: str,
    today: date,
    translate: Translate,
    run_sql: Callable[[KnowledgeSnapshot], Callable[..., QueryResult]],
) -> Callable[[str, KnowledgeSnapshot], PathAnswer]:
    """`run_sql(snapshot)`: the runner for the knowledge the question is read with."""

    def run(question: str, snapshot: KnowledgeSnapshot) -> PathAnswer:
        written, tokens = to_sparql(question, snapshot, client, model_id, today)
        if not written.answerable:
            return PathAnswer(status="not_answerable", message=written.reason, tokens=tokens)
        try:
            namesakes = unmapped_namesakes(snapshot, written.sparql)
            through = aggregates_through_unmapped(snapshot, written.sparql)
            # What it asks of each dated table's days: the partitions each is read on.
            asked = asked_periods(snapshot, written.sparql)
        except Unreadable as error:
            # Which figure it computes cannot be told: not answered here, passed on.
            return PathAnswer(
                status="not_answerable",
                source=written.sparql,
                message=f"SPARQL이 계산하는 지표를 읽지 못했습니다: {error}"[:500],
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
        translated = translate(project_id, snapshot.version, written.sparql)
        if "sql" not in translated:
            message = translated.get("error", str(translated))
            return PathAnswer(
                status="failed", source=written.sparql, message=str(message)[:500], tokens=tokens
            )
        sql = translated["sql"]
        if not sql:
            return PathAnswer(
                status="answered", source=written.sparql, message="Ontop: 빈 결과", tokens=tokens
            )
        try:
            # Ontop's SQL reads the mapping's relations: each is its table's rows view, the
            # rows its rules keep (knowledge/ontop_rows.py).
            expanded = expand(sql, snapshot, asked)
            # The same without the rules the person may not see is what their scope is
            # checked against; the rules may read the columns they read, no more.
            hidden = any(row_rules(snapshot, t).hidden for t in expanded.tables)
            checked = expand(sql, without_hidden_rules(snapshot), asked).sql if hidden else None
        except ExpandError as error:
            return PathAnswer(
                status="failed",
                source=written.sparql,
                sql=sql,
                message=f"실행 실패: {error}"[:500],
                tokens=tokens,
            )
        # What the person asked for: a rule they may not see is applied, not shown.
        shown = checked or expanded.sql
        try:
            tables = sorted(read_only_tables(expanded.sql))
            if not tables:
                # A query of no table (SELECT 1 AS uselessVariable FROM (SELECT 1) tdummy):
                # Ontop's way of saying the answer is empty.
                return PathAnswer(
                    status="answered",
                    source=written.sparql,
                    message="Ontop: 빈 결과",
                    tokens=tokens,
                )
            # Where it runs: the source of a table the person reads (a rule may read one
            # they may not).
            where = expanded.tables[0].id if expanded.tables else tables[0]
            found = run_sql(snapshot)(where, expanded.sql, *([checked] if checked else []))
        except (NotReadOnly, QueryFailed, LookupError) as error:
            return PathAnswer(
                status="failed",
                source=written.sparql,
                sql=shown,
                message=f"실행 실패: {error}"[:500],
                tokens=tokens,
            )
        return PathAnswer(
            status="answered",
            source=written.sparql,
            sql=shown,
            columns=found.columns,
            rows=found.rows,
            notes=[
                *([written.reason] if written.reason else []),
                *rule_notes(snapshot, expanded.tables),
                # How its periods were read, as the compiler says it (period.latest, …).
                *texts([note(code, **dict(params)) for code, params in expanded.notes]),
            ],
            tokens=tokens,
            scanned_bytes=found.scanned_bytes,
        )

    return run
