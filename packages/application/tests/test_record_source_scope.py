from datetime import UTC, datetime

from application.questions.answer_scope import SAID_SPEC, within_scope
from application.questions.question_store import AnsweredScope, Question
from core.query.answer import Answer
from core.query.firewall import DataScope
from core.query.spec import Dimension, QuerySpec, RecordSource


def test_author_requested_population_is_not_disclosed_after_scope_narrows():
    now = datetime(2026, 11, 1, tzinfo=UTC)
    public = "dw.public_records"
    secret = "dw.private_records"
    spec = QuerySpec(
        answerable=True,
        records_from=RecordSource(table=secret),
        dimensions=[Dimension(table=public, column="n", label="Value")],
    )
    question = Question(
        id="q",
        project_id="p",
        conversation_id="c",
        question="List records",
        asked_by="u",
        asked_at=now,
        status="answered",
        answered_within=AnsweredScope.of(DataScope(tables=frozenset({public, secret}))),
        answer=Answer(
            question="List records",
            status="answered",
            sql=f"SELECT n FROM {public}",
            columns=["n"],
            rows=[["1"]],
            knowledge_version=1,
            spec=spec,
        ),
    )
    narrow = within_scope(
        question, DataScope(tables=frozenset({public})), lambda relation: relation
    )
    assert narrow.answer is not None and narrow.answer.rows == [["1"]]
    assert narrow.answer.spec is not None and narrow.answer.spec.records_from is None
    assert secret not in narrow.model_dump_json()
    whole = within_scope(
        question, DataScope(tables=frozenset({public, secret})), lambda relation: relation
    )
    assert whole.answer.spec.records_from.table == secret
    assert "records_from" in SAID_SPEC
