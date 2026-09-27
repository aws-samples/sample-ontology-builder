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
from knoria_core.query.evaluate import NotReadOnly, read_only_tables
from knoria_core.query.path import PathAnswer
from knoria_core.query.sparql import to_sparql

# (project, SPARQL) -> {"sql": ...} or {"error": ...}
Translate = Callable[[str, str], dict[str, Any]]


def lambda_translator(function_name: str) -> Translate:
    def translate(project_id: str, sparql: str) -> dict[str, Any]:
        return lambdas.call(function_name, {"project_id": project_id, "sparql": sparql})

    return translate


def sparql_path(
    *,
    project_id: str,
    client: Any,
    model_id: str,
    today: date,
    translate: Translate,
    run_sql: Callable[[KnowledgeSnapshot], Callable[[str, str], QueryResult]],
) -> Callable[[str, KnowledgeSnapshot], PathAnswer]:
    """`run_sql(snapshot)`: the runner for the knowledge the question is read with."""

    def run(question: str, snapshot: KnowledgeSnapshot) -> PathAnswer:
        written, tokens = to_sparql(question, snapshot, client, model_id, today)
        if not written.answerable:
            return PathAnswer(status="not_answerable", message=written.reason, tokens=tokens)
        translated = translate(project_id, written.sparql)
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
            tables = sorted(read_only_tables(sql))
            if not tables:
                # A query of no table (SELECT 1 AS uselessVariable FROM (SELECT 1) tdummy):
                # Ontop's way of saying the answer is empty.
                return PathAnswer(
                    status="answered",
                    source=written.sparql,
                    message="Ontop: 빈 결과",
                    tokens=tokens,
                )
            found = run_sql(snapshot)(tables[0], sql)
        except (NotReadOnly, QueryFailed, LookupError) as error:
            return PathAnswer(
                status="failed",
                source=written.sparql,
                sql=sql,
                message=f"실행 실패: {error}"[:500],
                tokens=tokens,
            )
        return PathAnswer(
            status="answered",
            source=written.sparql,
            sql=sql,
            columns=found.columns,
            rows=found.rows,
            notes=[written.reason] if written.reason else [],
            tokens=tokens,
            scanned_bytes=found.scanned_bytes,
        )

    return run
