"""The Ontop path for an operator's evaluation: every table, no person's scope."""

from datetime import date, datetime

from adapters.execution.paths import lambda_translator
from application.questions.evaluation import Engine
from application.questions.local_time import LOCAL_ZONE
from application.questions.paths import sparql_path
from application.questions.question_runner import QuestionRunner
from application.questions.scoped_sql import Billed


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
