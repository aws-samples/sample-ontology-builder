"""The Ontop path for an operator's evaluation: every table, no person's scope."""

from datetime import date, datetime

from knoria_api.evaluation import Engine
from knoria_api.local_time import LOCAL_ZONE
from knoria_api.paths import lambda_translator, sparql_path
from knoria_api.question_runner import QuestionRunner
from knoria_api.scoped_sql import Billed


def ontop_engine(
    runner: QuestionRunner,
    project_id: str,
    translator: str,
    today: date | None = None,
    billed: Billed | None = None,
) -> Engine:
    return sparql_path(
        project_id=project_id,
        client=runner.model_client(),
        model_id=runner.model_id,
        today=today or datetime.now(LOCAL_ZONE).date(),
        translate=lambda_translator(translator),
        run_sql=lambda snapshot: runner.sql_runner(project_id, snapshot, billed=billed),
    )
