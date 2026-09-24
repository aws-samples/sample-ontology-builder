"""The Ontop path end to end: model writes SPARQL, Ontop writes SQL, the runner executes."""

import json
from datetime import datetime

import boto3

from knoria_api.evaluation import OntopEngine
from knoria_api.questions import LOCAL_ZONE, QuestionRunner
from knoria_core.analysis.athena import QueryFailed, QueryResult
from knoria_core.knowledge.model import KnowledgeSnapshot
from knoria_core.query.evaluate import NotReadOnly, read_only_tables
from knoria_core.query.sparql import to_sparql


def ontop_engine(runner: QuestionRunner, project_id: str, translator: str) -> OntopEngine:
    functions = boto3.client("lambda")

    def run(question: str, snapshot: KnowledgeSnapshot):
        written, _ = to_sparql(
            question,
            snapshot,
            runner.model_client(),
            runner.model_id,
            datetime.now(LOCAL_ZONE).date(),
        )
        if not written.answerable:
            return "not_answerable", "", "", None, written.reason
        response = functions.invoke(
            FunctionName=translator, Payload=json.dumps({"sparql": written.sparql}).encode()
        )
        translated = json.loads(response["Payload"].read())
        if "sql" not in translated:
            return "failed", written.sparql, "", None, translated.get("error", str(translated))
        sql = translated["sql"]
        if not sql:
            return "answered", written.sparql, "", QueryResult([], [], 0), "Ontop: 빈 결과"
        try:
            tables = sorted(read_only_tables(sql))
            found = runner.sql_runner(project_id, snapshot)(tables[0], sql)
        except (NotReadOnly, QueryFailed, IndexError, LookupError, StopIteration) as error:
            return "failed", written.sparql, sql, None, f"실행 실패: {error}"
        return "answered", written.sparql, sql, found, written.reason

    return run
