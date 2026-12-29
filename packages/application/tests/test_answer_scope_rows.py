"""An answer made over some rows is shown to a reader whose rows those cover: one made
over store 3's to a reader of store 3's, not to one of store 4's, nor one made over
every row to a reader kept to store 3's (answer_scope._covers, B2)."""

import pytest

from application.questions.answer_scope import _covers
from application.questions.question_store import AnsweredScope
from core.query.firewall import EVERYTHING, DataScope
from core.query.row_scope import RowScope


def _of(*values, concept="store"):
    return DataScope(rows=(RowScope(values=frozenset(values), concept=concept),))


@pytest.mark.parametrize(
    "now, then, shown",
    [
        (_of("3"), _of("3"), True),
        (_of("3", "4"), _of("3"), True),
        (_of("3"), _of("3", "4"), False),
        (_of("4"), _of("3"), False),
        (_of("3"), EVERYTHING, False),
        (EVERYTHING, _of("3"), True),
        (_of("3"), _of("3", concept="region"), False),
        (
            DataScope(rows=(RowScope(values=frozenset({"1"}), table="DW.Sales", column="Staff"),)),
            DataScope(rows=(RowScope(values=frozenset({"1"}), table="dw.sales", column="staff"),)),
            True,
        ),
    ],
)
def test_rows_made_within_are_shown_to_a_reader_they_are_within(now, then, shown):
    assert _covers(now, then) is shown


def test_a_pinned_scope_keeps_its_rows():
    scope = DataScope(tables=frozenset({"dw.sales"}), rows=_of("3", "4").rows)
    pinned = AnsweredScope.of(scope)
    assert AnsweredScope.model_validate_json(pinned.model_dump_json()).as_scope() == scope
    assert "rows" not in AnsweredScope.of(EVERYTHING).model_dump()


def _knowledge():
    from datetime import UTC, datetime

    from core.knowledge.model import (
        ColumnKnowledge,
        JoinKnowledge,
        KnowledgeSnapshot,
        TableKnowledge,
    )

    def table(name, *columns):
        return TableKnowledge(
            id="db." + name,
            source_id="s",
            database="db",
            name=name,
            columns=[ColumnKnowledge(name=c, type="string") for c in columns],
        )

    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime.now(UTC),
        analysis_runs=[],
        tables=[table("jobs", "id", "kind"), table("notes", "ref", "region")],
        joins=[
            JoinKnowledge(
                id="by_region",
                child_table="db.jobs",
                parent_table="db.notes",
                pairs=[("id", "ref")],
                parent_conditions=[("region", "West")],
                cardinality="1:1",
                inner_safe=False,
            )
        ],
        metrics=[],
        code_domains=[],
        concepts=[],
    )


def _region(*values):
    return DataScope(rows=(RowScope(values=frozenset(values), table="db.notes", column="region"),))


def _sql(on):
    return "SELECT COUNT(*) FROM db.jobs j JOIN db.notes n ON j.id=n.ref AND " + on


def _question(sql, scope):
    from datetime import UTC, datetime

    from application.questions.question_store import Question
    from core.query.answer import Answer

    return Question(
        id="q",
        project_id="p",
        conversation_id="c",
        question="Count",
        asked_by="v",
        asked_at=datetime.now(UTC),
        status="answered",
        answered_within=AnsweredScope.of(scope),
        answer=Answer(
            question="Count",
            status="answered",
            sql=sql,
            columns=["n"],
            rows=[["0"]],
            knowledge_version=1,
            document_definitions={},
        ),
    )


@pytest.mark.parametrize(
    "on,readable",
    [
        ("n.region = 'West'", False),
        ("'West' = n.region", False),
        ("n.region = CAST('West' AS VARCHAR)", False),
        ("n.region IN ('East', 'West')", False),
        ("n.region = 'East'", True),
        ("j.kind = 'West'", True),
        ("j.id='42'", True),
        ("n.region IS NOT NULL", True),
    ],
)
def test_sql_evidence_obeys_the_readers_row_values_on_reuse(on, readable):
    from application.questions.answer_scope import (
        QuestionReads,
        batch_reads,
        case_readable,
        lazily,
        within_scope,
    )

    knowledge = _knowledge()
    east = _region("East")
    names = batch_reads(QuestionReads(QuestionReads(lazily(lambda: knowledge), dict), dict))
    query = _question(_sql(on), east)
    shown = within_scope(query, east, names)
    assert (shown.answer is not None) is readable
    assert case_readable(query.answer.sql, query.answered_within, east, names) is readable
    assert within_scope(query, _region("East", "West"), names).answer == query.answer
    assert within_scope(query, EVERYTHING, names) is query


def test_a_join_condition_in_saved_sql_remains_private_after_the_join_is_removed():
    from datetime import timedelta

    from application.questions.answer_scope import NARROWED, relations, within_scope
    from application.questions.conversation_state import history_of, previous_of
    from application.questions.question_store import Question, stored_json

    scope = _region("East")
    names = relations(_knowledge().model_copy(update={"joins": []}))
    sql = _sql("n.region='West'")
    saved = stored_json(_question(sql, scope))
    query = Question.model_validate_json(saved)
    shown = within_scope(query, scope, names)
    assert shown.withheld == NARROWED and shown.answer is None
    assert "West" not in shown.model_dump_json()
    following = query.model_copy(
        update={"id": "next", "asked_at": query.asked_at + timedelta(seconds=1)}
    )
    assert history_of([shown], following) == []
    assert previous_of([shown], following) is None
    with pytest.raises(ValueError):
        stored_json(shown)
    assert query.answer.sql == sql
    assert within_scope(query, _region("East", "West"), names).answer.sql == sql


def test_private_conditions_are_not_shown_in_a_comparison_preview_or_earlier_path():
    from datetime import timedelta

    from application.questions.answer_scope import relations, within_scope
    from application.questions.question_store import OntopRun, PendingCalculation, RunLease
    from core.query.path import Fallthrough

    scope = _region("East")
    names = relations(_knowledge())
    public = _question(_sql("n.region='East'"), scope)
    private = _question(_sql("n.region='West'"), scope).answer
    comparison = OntopRun(
        status="answered", sql=private.sql, compared_within=public.answered_within
    )
    shown = within_scope(public.model_copy(update={"ontop": comparison}), scope, names)
    assert shown.withheld and "West" not in shown.model_dump_json()
    path = Fallthrough(engine="queryspec", kind="refused", reason="West", sql=private.sql)
    prior = public.answer.model_copy(update={"fallthrough": [path]})
    settled = within_scope(public.model_copy(update={"answer": prior}), scope, names)
    assert settled.answer.sql == public.answer.sql
    assert not settled.answer.fallthrough[0].sql
    assert "West" not in settled.model_dump_json()
    pretty = public.answer.model_copy(update={"sql_pretty": private.sql})
    assert within_scope(public.model_copy(update={"answer": pretty}), scope, names).withheld
    lease = RunLease(token="worker", until=public.asked_at + timedelta(minutes=5))
    pending = PendingCalculation(
        id="preview",
        revision=1,
        created_at=public.asked_at,
        expires_at=lease.until,
        run_token=lease.token,
        answer=private,
    )
    running = public.model_copy(
        update={"answer": None, "lease": lease, "status": "running", "pending_calculation": pending}
    )
    assert within_scope(running, scope, names).calculation_preview is None
    again = within_scope(running, _region("East", "West"), names)
    assert again.calculation_preview.answer.sql == private.sql


@pytest.mark.parametrize(
    "sql, readable",
    [
        (
            "WITH d AS (SELECT region AS label FROM db.notes) SELECT * FROM d WHERE label='West'",
            False,
        ),
        ("SELECT * FROM (SELECT region AS label FROM db.notes) d WHERE d.label='West'", False),
        (
            "SELECT * FROM db.notes n WHERE n.region='West' AND EXISTS (SELECT 1 FROM db.jobs n)",
            False,
        ),
        (
            "WITH d AS (SELECT ref AS region FROM db.notes) SELECT * FROM d WHERE region='West'",
            True,
        ),
        ("SELECT COUNT(CASE WHEN n.region='West' THEN 1 END) FROM db.notes n", False),
        ("SELECT COUNT(*) FROM db.notes n WHERE CAST(n.region AS VARCHAR)='West'", False),
    ],
)
def test_sql_evidence_follows_the_column_through_aliases(sql, readable):
    from application.questions.answer_scope import relations, within_scope

    scope = _region("East")
    item = _question(sql, scope)
    shown = within_scope(item, scope, relations(_knowledge()))
    assert (shown.answer is not None) is readable


def test_a_value_in_the_request_does_not_grant_access_to_a_private_relationship():
    from application.questions.answer_scope import relations, within_scope

    scope = _region("East")
    item = _question(_sql("n.region='West'"), scope)
    item.question = "Count records excluding West"
    shown = within_scope(item, scope, relations(_knowledge()))
    assert shown.question == item.question
    assert shown.withheld and shown.answer is None
